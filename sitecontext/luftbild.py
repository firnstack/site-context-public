"""Luftbild: Kacheln aus dem Digitalen Orthophoto NRW (Stufe 1, Baustein A2).

Quelle ist genau ein Dienst: der WMS „nw_dop“ der Geobasis NRW, Ebene
`nw_dop_rgb`, und für das Bildflugdatum die Ebene `nw_dop_utm_info`. Die Daten
stehen unter der Datenlizenz Deutschland – Zero 2.0; der Hinweis
„Luftbild: Geobasis NRW“ steht trotzdem neben jedem Bild, weil der Leser
wissen soll, was er sieht und wie alt es ist.

**Kacheln, nie ein Ausschnitt.** Der Server fragt den Dienst nur in festen
250-m-Kacheln im UTM-Raster an (0,2 m je Pixel, 1250 × 1250 JPEG), nie mit dem
Rechteck um ein Grundstück. Begründung wie beim Gebietscache für LoD2 und DGM
(`sitecontext/kachelcache.py`): Eine Kachel enthält Dutzende Grundstücke und
sagt nicht, wer nach welchem gefragt hat; deshalb darf sie über die Sitzung
hinaus im Cache liegen. Ein Ausschnitt um das Flurstück wäre die Notiz, dass
jemand nach genau diesem Grundstück gefragt hat — beim Dienst und im Cache.

**Kein offener Durchreicher.** Der Server liefert nur Kacheln, die ein Lauf
der eigenen Sitzung braucht (`kacheln_fuer`), und keine für einen erfundenen
Ort: Der Vorführlauf liegt auf echten Koordinaten, ein Luftbild dort zeigte
einen echten Ort unter einem erfundenen Grundstück (DR-0027).

**Nichts im Protokoll.** Dieses Modul schreibt nichts aus; Fehlermeldungen
nennen den Dienst, nie Koordinaten oder Kachelnamen.

**Bildflugdatum.** Die Metadaten gelten je 1-km-Kachel; eine 250-m-Kachel
liegt immer in genau einer. Führt der Dienst dort mehrere Bildflüge, gilt das
**ältere** Datum: Die Angabe soll nie jünger wirken, als das Bild ist.

Nur Standardbibliothek. Kein Import aus stack-spec (hochladen.sh).

**Umgezogen am 20.12.2026** aus `stack-suite/kubatur/luftbild.py` (Roadmap C5, DR-Kandidat
Schnitt machbarkeit/energieberatung Abschnitt 4): machbarkeit und energieberatung brauchen
dieselbe Luftbildbeschaffung, und kein Dienst soll aus dem anderen importieren. Inhalt unverändert.
Lizenz jetzt Apache-2.0 wie das ganze Repo; vorher EUPL-1.2, vom Rechteinhaber für den Umzug
umlizenziert (wie `graphpost.py` und `pv_kern.solarpflicht` am 19.12.2026).
"""
from __future__ import annotations

import datetime as dt
import json
import math
import os
import re
import ssl
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from sitecontext.belege import erfunden

DIENST = "https://www.wms.nrw.de/geobasis/wms_nw_dop"
EBENE = "nw_dop_rgb"
INFO_EBENE = "nw_dop_utm_info"
KANTE_M = 250
PIXEL = 1250                      # 0,2 m je Pixel
RAND_M = 40.0                     # so weit über das Grundstück hinaus
HOECHSTENS = 9                    # Kacheln je Lauf; mehr ist kein Grundstück mehr
VERFALL_TAGE = 180                # dann wird neu geholt (neuer Bildflug)
# U1.2 Anflug (Aufwandsmeldung 15.11.2026): ein grobes Übersichtsbild der
# Gegend, von dem die Karte auf das Flurstück zoomt. Ein Abruf beim selben
# Dienst, über den eigenen Server, im Gebietscache. Auf ein 500-m-Raster
# gelegt, damit Läufe in derselben Gegend dasselbe Bild teilen; das
# Grundstück liegt mindestens 250 m vom Rand.
UEBERSICHT_M = 1000
UEBERSICHT_RASTER = 500
UEBERSICHT_PIXEL = 1000           # 1 m je Pixel
UEBERSICHT_WEG = "u.jpg"          # der Pfadteil im Browser, ohne Lage
QUELLE = "Luftbild: Geobasis NRW (DOP, dl-de/zero-2-0)"
# Rechtstexte v0.7, D „Unter dem Luftbild“ (Chat 01, 08.11.2026).
NICHT_HEUTE = "Das Bild zeigt nicht den heutigen Zustand."
KOPF = {"User-Agent": "firn-kubatur/0.2 Python-urllib"}
_WEG = re.compile(r"^([0-9]|[1-9][0-9])\.jpg$")


class KeinLuftbild(Exception):
    """Für diesen Lauf gibt es kein Luftbild (erfunden, kein Kontext, zu groß)."""


# ------------------------------------------------------------- Raster ---

def kachel(e: float, n: float) -> tuple[int, int]:
    return (int(math.floor(e / KANTE_M)) * KANTE_M,
            int(math.floor(n / KANTE_M)) * KANTE_M)


def name(e0: int, n0: int) -> str:
    return f"{e0}_{n0}"


def weg(nummer: int) -> str:
    """Der Pfadteil einer Kachel im Browser: ihre NUMMER im Lauf, nie ihre Lage.

    Bis zum 14.11.2026 stand hier `<Ost>_<Nord>.jpg`. Ein Pfad landet aber im
    Fehlerprotokoll von nginx, sobald eine Anfrage scheitert (502, 504) — und
    B 2 d sagt, dort stehen Pfade, aber keine Koordinaten. Die Lage kennt nur
    der Server, aus dem Kontext des Laufs (`kacheln_fuer`).
    """
    return f"{nummer}.jpg"


def aus_weg(kacheln: list[tuple[int, int]], text: str) -> tuple[int, int]:
    """Die Kachel zu einem Pfadteil — nur eine Nummer dieses Laufs, sonst KeinLuftbild."""
    m = _WEG.match(text)
    if not m or int(m.group(1)) >= len(kacheln):
        raise KeinLuftbild("nicht für diesen Lauf")
    return kacheln[int(m.group(1))]


def kacheln_fuer(kontext: dict) -> list[tuple[int, int]]:
    """Die Kacheln, die Grundstück und Rand abdecken. Wirft KeinLuftbild."""
    if erfunden(kontext):
        raise KeinLuftbild("erfundener Ort")
    bp = kontext.get("bezugspunkt") or {}
    ring = (kontext.get("grundstueck") or {}).get("ring_lokal") or []
    if not ring or "utm32_e" not in bp:
        raise KeinLuftbild("kein Grundstück")
    xs = [p[0] for p in ring]
    ys = [p[1] for p in ring]
    e_lo, n_lo = kachel(bp["utm32_e"] + min(xs) - RAND_M, bp["utm32_n"] + min(ys) - RAND_M)
    e_hi, n_hi = kachel(bp["utm32_e"] + max(xs) + RAND_M, bp["utm32_n"] + max(ys) + RAND_M)
    raus = [(e, n) for n in range(n_lo, n_hi + 1, KANTE_M)
            for e in range(e_lo, e_hi + 1, KANTE_M)]
    if len(raus) > HOECHSTENS:
        raise KeinLuftbild("Grundstück zu groß für die Kartenansicht")
    return raus


# --------------------------------------------------------------- Abruf ---

def uebersicht_fuer(kontext: dict) -> tuple[int, int]:
    """Untere linke Ecke des Übersichtsbilds (U1.2). Wirft KeinLuftbild wie kacheln_fuer."""
    kacheln_fuer(kontext)          # dieselben Gründe: erfunden, kein Grundstück, zu groß
    bp = kontext["bezugspunkt"]
    ring = kontext["grundstueck"]["ring_lokal"]
    cx = bp["utm32_e"] + (min(p[0] for p in ring) + max(p[0] for p in ring)) / 2
    cy = bp["utm32_n"] + (min(p[1] for p in ring) + max(p[1] for p in ring)) / 2
    r, h = UEBERSICHT_RASTER, UEBERSICHT_M / 2
    return int(round((cx - h) / r) * r), int(round((cy - h) / r) * r)


def _url(anfrage: str, e0: int, n0: int, kante: int = KANTE_M, **mehr) -> str:
    teile = {"SERVICE": "WMS", "VERSION": "1.3.0", "REQUEST": anfrage, "STYLES": "",
             "CRS": "EPSG:25832", "BBOX": f"{e0},{n0},{e0 + kante},{n0 + kante}"}
    teile.update(mehr)
    return DIENST + "?" + urllib.parse.urlencode(teile)


def _hole(url: str) -> tuple[bytes, str]:
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=KOPF), timeout=30,
                                    context=ssl.create_default_context()) as r:
            return r.read(), r.headers.get("Content-Type", "")
    except (urllib.error.URLError, OSError) as e:
        # Bewusst ohne URL: in ihr steht die Kachel und damit die Gegend.
        raise KeinLuftbild(f"Luftbilddienst nicht erreichbar ({type(e).__name__})") from None


def _datum(text: str) -> dt.date | None:
    try:
        t, m, j = (int(x) for x in text.strip().split("."))
        return dt.date(j, m, t)
    except (ValueError, AttributeError):
        return None


def info_aus_antwort(roh: str) -> dict:
    """Bildflugdatum und Auflösung aus der Textantwort; bei mehreren das ältere."""
    daten = [d for d in (_datum(x) for x in re.findall(r"Bildflugdatum = '([^']*)'", roh)) if d]
    aufl = re.findall(r"Bodenaufl\S* = '([^']*)'", roh)
    if not daten:
        return {"bildflug": None, "bildfluege": 0, "aufloesung_m": None}
    return {"bildflug": min(daten).isoformat(), "bildfluege": len(set(daten)),
            "aufloesung_m": float(aufl[0]) if aufl else None}


def _abrufen_bild(e0: int, n0: int) -> bytes:
    roh, typ = _hole(_url("GetMap", e0, n0, LAYERS=EBENE, WIDTH=PIXEL, HEIGHT=PIXEL,
                          FORMAT="image/jpeg"))
    if not typ.startswith("image/jpeg") or not roh.startswith(b"\xff\xd8"):
        raise KeinLuftbild("Luftbilddienst lieferte kein Bild")
    return roh


def _abrufen_info(e0: int, n0: int) -> dict:
    roh, _ = _hole(_url("GetFeatureInfo", e0, n0, LAYERS=INFO_EBENE, QUERY_LAYERS=INFO_EBENE,
                        WIDTH=11, HEIGHT=11, I=5, J=5, INFO_FORMAT="text/plain",
                        FEATURE_COUNT=10))
    return info_aus_antwort(roh.decode("utf-8", "replace"))


# --------------------------------------------------------------- Cache ---

def _pfade(cache: Path, e0: int, n0: int) -> tuple[Path, Path]:
    stamm = f"dop20_{name(e0, n0)}"
    return cache / f"{stamm}.jpg", cache / f"{stamm}.json"


def _frisch(meta: Path) -> dict | None:
    try:
        m = json.loads(meta.read_text(encoding="utf-8"))
        alt = dt.date.today() - dt.date.fromisoformat(m["abgerufen_am"])
        return m if alt.days <= VERFALL_TAGE else None
    except (OSError, ValueError, KeyError):
        return None


def _schreibe(ziel: Path, inhalt: bytes) -> None:
    zwischen = ziel.with_name(ziel.name + f".teil{os.getpid()}")
    zwischen.write_bytes(inhalt)
    os.replace(zwischen, ziel)


def hole(e0: int, n0: int, cache: Path | None) -> tuple[bytes, dict]:
    """Bild und Metadaten einer Kachel, aus dem Cache oder vom Dienst."""
    if cache is not None:
        bild, meta = _pfade(cache, e0, n0)
        m = _frisch(meta)
        if m is not None and bild.is_file():
            for p in (bild, meta):
                try:
                    os.utime(p, None)
                except OSError:
                    pass
            return bild.read_bytes(), m
    inhalt = _abrufen_bild(e0, n0)
    m = dict(_abrufen_info(e0, n0), abgerufen_am=dt.date.today().isoformat())
    if cache is not None:
        try:
            _schreibe(bild, inhalt)
            _schreibe(meta, json.dumps(m).encode())
        except OSError:
            pass
    return inhalt, m


def hole_uebersicht(e0: int, n0: int, cache: Path | None) -> bytes:
    """Das Übersichtsbild (U1.2), aus dem Cache oder vom Dienst; ohne eigene Bildflugabfrage."""
    bild = meta = None
    if cache is not None:
        bild, meta = cache / f"dop_uebersicht_{name(e0, n0)}.jpg", cache / f"dop_uebersicht_{name(e0, n0)}.json"
        if _frisch(meta) is not None and bild.is_file():
            return bild.read_bytes()
    roh, typ = _hole(_url("GetMap", e0, n0, UEBERSICHT_M, LAYERS=EBENE, WIDTH=UEBERSICHT_PIXEL,
                          HEIGHT=UEBERSICHT_PIXEL, FORMAT="image/jpeg"))
    if not typ.startswith("image/jpeg") or not roh.startswith(b"\xff\xd8"):
        raise KeinLuftbild("Luftbilddienst lieferte kein Bild")
    if cache is not None:
        try:
            _schreibe(bild, roh)
            _schreibe(meta, json.dumps({"abgerufen_am": dt.date.today().isoformat()}).encode())
        except OSError:
            pass
    return roh


def info(e0: int, n0: int, cache: Path | None) -> dict:
    return hole(e0, n0, cache)[1]


def hinweis(metas: list[dict]) -> str:
    """Der Quellenhinweis mit dem ältesten Bildflug aller gezeigten Kacheln."""
    daten = sorted(m["bildflug"] for m in metas if m.get("bildflug"))
    if not daten:
        return f"{QUELLE}, Bildflugdatum unbekannt. {NICHT_HEUTE}"
    j, mo, t = daten[0].split("-")
    return (f"{QUELLE}, Bildflug {t}.{mo}.{j}" + (" oder später" if daten[-1] != daten[0] else "")
            + f". {NICHT_HEUTE}")
