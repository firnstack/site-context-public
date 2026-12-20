#!/usr/bin/env python3
"""Adresse → Flurstück — der fehlende erste Schritt der Kette.

Bisher begann alles mit einer Flurstücksgeometrie, die jemand von Hand besorgt
hat. Das ist die unangenehmste Stelle der ganzen Kette: Wer ein Grundstück
bewerten will, hat eine **Adresse**, kein GeoJSON.

Zwei amtliche, offene Dienste schließen die Lücke, beide unter der Datenlizenz
Deutschland – Zero 2.0:

* **Gebäudereferenz (gebref)**, `ogc-api.nrw.de` — 4,5 Millionen punktförmige
  amtliche Hausnummern mit Straßenname, als OGC API Features. Liefert die
  Koordinate zur Adresse, auf Wunsch direkt in EPSG:25832.
* **Liegenschaftskataster (lika)**, `ogc-api.nrw.de` — liefert zur Koordinate
  das Flurstück, in dem sie liegt: Geometrie, Gemarkung, Flur, Flurstücksnummer,
  Lagebezeichnung, tatsächliche Nutzung und die **amtliche Fläche**. Letztere
  ist mehr wert, als sie aussieht: bisher wurde die Fläche aus der Geometrie
  gerechnet (`abgeleitet`), jetzt steht die amtliche daneben (`amtlich`).

Das Ergebnis ist genau die Datei, mit der `holen.py` und `kontext.py` bisher
gefüttert werden mussten — ab hier läuft die Kette von der Adresse durch.

    python3 adresse.py "Domkloster 4, Köln" --output grundstueck.geojson

**Was dieses Modul nicht tut: raten.** Passen mehrere Adressen, werden sie
aufgelistet und der Lauf bricht ab. Liegt der Adresspunkt in keinem Flurstück,
sagt es das. Eine Machbarkeitsstudie auf dem falschen Flurstück ist schlimmer
als keine.

**Datenklasse:** der Code ist K1, das **Ergebnis nicht**. Eine konkrete
Postanschrift mit Flurstückskennzeichen ist Projektdatum (K2, DR-0012) und
gehört ins private `projects`-Repo, nicht neben den Quelltext. Darauf weist der
Lauf beim Schreiben hin.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import ssl
import sys
import traceback
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timezone
from pathlib import Path

from . import herkunft as HK
from .netzfehler import ist_serverfehler, nicht_erreichbar
from .belege import CRS_QUELLE, LIZENZ
from .vereinigen import VereinigungFehler, probe, umring
from .geometrie import schwerpunkt
from .shapefile import im_polygon

GEBREF = "https://ogc-api.nrw.de/gebref/v1/collections/gebref/items"
LIKA = "https://ogc-api.nrw.de/lika/v1/collections/flurstueck/items"
CRS_URI = "http://www.opengis.net/def/crs/EPSG/0/25832"
KOPF = {"User-Agent": "firn-site-context/0.2 Python-urllib"}

# Die amtliche Schreibweise kürzt ab: „Beispieler Str.", nicht „Beispieler
# Straße". Wer die ausgeschriebene Form eingibt, fände sonst nichts. Deshalb
# wird der Straßenname auf seinen Stamm gekürzt und mit LIKE gesucht.
ENDUNGEN = ("strasse", "straße", "str.", "str", "sraße")


class AdressFehler(Exception):
    """Adresse nicht eindeutig auflösbar — mit Begründung und Kandidaten.

    `kandidaten` trägt die passenden Adressen als Daten, damit eine Oberfläche
    sie zur Auswahl stellen kann statt in eine Sackgasse zu führen.
    """

    kandidaten: list[dict] = []


# ------------------------------------------------------------------ Parsen --

def zerlegen(text: str) -> dict:
    """Freitext in Straße, Hausnummer, Zusatz und Gemeinde zerlegen.

    Bewusst einfach und bewusst streng: was nicht sicher erkannt wird, führt zu
    einer Rückfrage, nicht zu einer Annahme.
    """
    roh = " ".join(text.split())
    if not roh:
        raise AdressFehler("leere Adresse")
    teile = [t.strip() for t in roh.split(",") if t.strip()]
    gemeinde, plz = None, None
    if len(teile) >= 2:
        letzte = teile[-1]
        m = re.match(r"^(?P<plz>\d{5})\s+(?P<ort>.+)$", letzte)
        if m:
            plz, gemeinde = m.group("plz"), m.group("ort").strip()
        else:
            gemeinde = letzte
        strassenteil = ", ".join(teile[:-1])
    else:
        strassenteil = teile[0]

    m = re.match(r"^(?P<str>.+?)[\s]+(?P<hnr>\d+)\s*(?P<adz>[A-Za-z](?![A-Za-z]))?$",
                 strassenteil)
    if not m:
        raise AdressFehler(
            f"Aus {strassenteil!r} lässt sich keine Hausnummer lesen. Erwartet wird "
            f"„Straße Hausnummer, Ort“, zum Beispiel „Domkloster 4, Köln“.")
    strasse = m.group("str").strip().rstrip(",")
    return {"strasse": strasse, "stamm": _stamm(strasse), "hausnummer": m.group("hnr"),
            "zusatz": (m.group("adz") or "").strip() or None,
            "gemeinde": gemeinde, "plz": plz, "eingabe": roh}


def _normal(strasse: str) -> str:
    """Straßenname auf eine Form bringen, in der beide Schreibweisen gleich sind.

    „Beispieler Straße", „Beispieler Str." und „Beispieler Strasse" werden
    zu „beispieler str" — „Beispieler Hauptstr." dagegen zu
    „beispieler hauptstr" und bleibt damit unterscheidbar. Genau darauf kommt
    es an: der Stamm findet beide, die Normalform trennt sie wieder.
    """
    text = strasse.lower().replace("ß", "ss").replace(".", " ")
    text = " ".join(text.split())
    return re.sub(r"(strasse|str)$", "str", text)


def _stamm(strasse: str) -> str:
    """Straßenname ohne die Straße-Endung — trägt beide Schreibweisen."""
    klein = strasse.lower()
    for e in ENDUNGEN:
        if klein.endswith(" " + e):
            return strasse[: -(len(e) + 1)].strip()
        if klein.endswith(e) and len(klein) > len(e) + 2:
            return strasse[: -len(e)].strip()
    return strasse


def _cql_text(wert: str) -> str:
    return "'" + wert.replace("'", "''") + "'"


def filter_bauen(a: dict) -> str:
    """CQL2-Text für die Gebäudereferenz. Straße als Stamm, Rest exakt."""
    teile = [f"str LIKE {_cql_text(a['stamm'] + '%')}",
             f"hnr = {_cql_text(a['hausnummer'])}"]
    if a["gemeinde"]:
        teile.append(f"gmd LIKE {_cql_text(a['gemeinde'] + '%')}")
    if a["zusatz"]:
        teile.append(f"adz = {_cql_text(a['zusatz'])}")
    return " AND ".join(teile)


def abfrage_url(filter_text: str, grenze: int = 20, dienst: str = GEBREF) -> str:
    """Eine CQL2-Abfrage an die Gebäudereferenz — der einzige Ort, der die URL baut."""
    return dienst + "?" + urllib.parse.urlencode({
        "f": "json", "limit": str(grenze), "crs": CRS_URI,
        "filter-lang": "cql2-text", "filter": filter_text})


def gebref_url(a: dict, grenze: int = 20, dienst: str = GEBREF) -> str:
    return abfrage_url(filter_bauen(a), grenze, dienst)


# ------------------------------------------------------------------ Abruf ---

def _holen(url: str, zeitgrenze: int = 60, versuche: int = 2) -> bytes:
    """Eine Abfrage holen — und jeden Abbruch als Satz sagen, nicht als Traceback.

    `urlopen` wickelt nur den Verbindungsaufbau in `URLError`. Bricht die
    **Leseseite** ab — Zeitüberschreitung, zurückgesetzte Verbindung, TLS-Fehler
    mitten im Strom — kommt der nackte `OSError` durch. Genau das ist am
    13.09.2026 passiert: die Flurstücksabfrage liefert für eine Wohnstraße 35
    Geometrien, sie dauert länger als die Adressabfrage, und auf dem Bildschirm
    stand am Ende „Traceback (most recent call last):". Ein Netzabbruch ist kein
    Befund über die Adresse, und er darf auch nicht so aussehen.

    Eine Zeitüberschreitung wird einmal wiederholt: sie ist der einzige Fehler
    hier, bei dem derselbe Aufruf beim zweiten Mal gelingen kann.
    """
    ort = urllib.parse.urlparse(url).netloc
    for versuch in range(1, max(versuche, 1) + 1):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=KOPF),
                                        timeout=zeitgrenze,
                                        context=ssl.create_default_context()) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            # #201: 5xx ist der Dienst, nicht die Anfrage — eigener Rückgabewert,
            # ohne URL (sie trägt die Anschrift). 4xx bleibt eine Antwort.
            if ist_serverfehler(e.code):
                nicht_erreichbar(f"HTTP {e.code} von {ort}: {e.reason}")
            raise SystemExit(f"HTTP {e.code} von {ort}: {e.reason}\n  {url}")
        except urllib.error.URLError as e:
            nicht_erreichbar(f"Kein Zugriff auf {ort}: {e.reason}. Dieser Schritt "
                             f"braucht Netz; ohne ihn bleibt nur die "
                             f"Flurstücksgeometrie von Hand.")
        except TimeoutError:
            if versuch < max(versuche, 1):
                continue
            nicht_erreichbar(
                f"{ort} hat nach {zeitgrenze} s nicht zu Ende geantwortet "
                f"({versuche} Versuche). Die Abfrage ist nicht falsch, nur "
                f"unbeantwortet — später noch einmal, oder mit kleinerem --umkreis.")
        except OSError as e:
            nicht_erreichbar(
                f"Verbindung zu {ort} abgebrochen: {type(e).__name__}: {e}. "
                f"Das ist ein Netzfehler, kein Befund über die Adresse.")
    nicht_erreichbar(f"{ort} nicht erreichbar.")


def _json(roh: bytes, ort: str = "der Dienst") -> dict:
    """Antwort lesen — und wenn sie kein JSON ist, das auch so sagen."""
    try:
        return json.loads(roh)
    except json.JSONDecodeError as e:
        raise SystemExit(
            f"{ort} hat keine verwertbare Antwort geliefert ({e}).\n  Die ersten "
            f"200 Zeichen: {roh[:200]!r}")


def _satz_sha(f: dict) -> str:
    """Pruefsumme des amtlichen Datensatzes, wie der Dienst ihn geliefert hat.

    Der Beleg, den `amtlich` verlangt (DR-0020 Nachtrag IV, #160): Bei einer
    Datei ist es ihre Pruefsumme; bei der Antwort eines amtlichen Dienstes die
    des gelieferten Satzes, in fester Schreibweise (Schluessel sortiert).
    """
    roh = json.dumps(f, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(roh.encode("utf-8")).hexdigest()


def auswerten(roh: bytes) -> list[dict]:
    """GeoJSON der Gebäudereferenz in Treffer überführen."""
    d = _json(roh, "Die Gebäudereferenz")
    treffer = []
    for f in d.get("features") or []:
        g = f.get("geometry") or {}
        if g.get("type") != "Point":
            continue
        x, y = g["coordinates"][0], g["coordinates"][1]
        p = f.get("properties") or {}
        treffer.append({
            "punkt": (float(x), float(y)),
            "strasse": p.get("str"), "hausnummer": p.get("hnr"), "zusatz": p.get("adz"),
            "gemeinde": p.get("gmd"), "kreis": p.get("kreis"), "land": p.get("land"),
            "gemeindeschluessel": amtlicher_gemeindeschluessel(p),
            "strassenschluessel": p.get("strschl"),
            "qualitaet": p.get("qua"), "stand": p.get("datum"),
            "satz_sha256": _satz_sha(f),
        })
    return treffer


def amtlicher_gemeindeschluessel(p: dict) -> str | None:
    """Den AGS aus den vier Teilen zusammensetzen, die der Dienst liefert.

    Die Gebaeudereferenz fuehrt den Schluessel zerlegt: `landschl` (2),
    `regbezschl` (1), `kreisschl` (2), `gmdschl` (3). Der amtliche
    Gemeindeschluessel ist ihre Verkettung — fuer Koeln 05 + 3 + 15 + 000 =
    05315000.

    Hier stand bis zum 26.09.2026 nur `gmdschl`, also die letzten drei
    Stellen. Fuer Koeln kam damit "000" heraus, und Schritt 7d der Kette —
    die Grundstuecksmarktdaten, also die ganze Erloesseite — scheiterte an
    einem Schluessel, den es so nirgends gibt. Ein Feldname, der "gmdschl"
    heisst, ist eben noch kein Gemeindeschluessel.
    """
    teile = [(p.get("landschl"), 2), (p.get("regbezschl"), 1),
             (p.get("kreisschl"), 2), (p.get("gmdschl"), 3)]
    if any(t is None or str(t).strip() == "" for t, _ in teile):
        # Lieber nichts als etwas Halbes: ein zu kurzer Schluessel zeigt auf
        # eine andere Gemeinde, und das faellt niemandem auf.
        return None
    ags = "".join(str(t).strip().rjust(n, "0") for t, n in teile)
    return ags if len(ags) == 8 and ags.isdigit() else None


def eindeutig(treffer: list[dict], a: dict) -> dict:
    """Aus den Treffern genau einen machen — oder erklären, warum es nicht geht.

    Das `LIKE` über den Straßenstamm ist die **Suche**, nicht die Entscheidung.
    Wer „Beispieler Str. 7" eingibt, findet damit auch „Beispieler Hauptstr.
    180" — zwei Adressen, vier Kilometer auseinander. Nur eine ist gemeint, und
    das lässt sich sagen, ohne zu raten: die Normalform stimmt genau bei einer
    überein. Bleiben danach mehrere, wird abgebrochen und aufgelistet.
    """
    if len(treffer) > 1:
        genau = [t for t in treffer if _normal(t["strasse"] or "") == _normal(a["strasse"])]
        if len(genau) == 1:
            return {**genau[0], "auswahl": "Straßenname stimmt genau überein"}
        if genau:
            treffer = genau
    # „Königsweg 8" meint die Hausnummer 8, nicht die 8a. Der Filter auf `hnr`
    # trifft beide, weil der Zusatz ein eigenes Feld ist — wer keinen angibt,
    # meint den ohne. Das ist keine Vermutung, sondern die Lesart der Eingabe.
    if len(treffer) > 1:
        if a.get("zusatz"):
            passend = [t for t in treffer
                       if (t.get("zusatz") or "").strip().lower()
                       == a["zusatz"].strip().lower()]
            if len(passend) == 1:
                return {**passend[0], "auswahl": "Hausnummer-Zusatz stimmt überein"}
            if passend:
                treffer = passend
        else:
            ohne_zusatz = [t for t in treffer if not (t.get("zusatz") or "").strip()]
            if len(ohne_zusatz) == 1:
                return {**ohne_zusatz[0],
                        "auswahl": "Hausnummer ohne Zusatz — die Eingabe nannte keinen"}
    strassen = {(t["strasse"], t["gemeinde"]) for t in treffer}
    if len(treffer) > 1 or len(strassen) > 1:
        fehler = AdressFehler(
            f"{len(treffer)} amtliche Adressen passen: "
            + " · ".join(_beschriften(t) for t in treffer[:6])
            + (" · …" if len(treffer) > 6 else "")
            + "\n  "
            + "\n  ".join(f"{_beschriften(t)}  [{t['punkt'][0]:.1f} / {t['punkt'][1]:.1f}]"
                          for t in treffer[:12])
            + ("\n  …" if len(treffer) > 12 else "")
            + "\n  Genauer angeben (Hausnummer-Zusatz, Ortsteil als Gemeinde) oder eine "
              "der obigen wörtlich eingeben.")
        fehler.kandidaten = [
            {"beschriftung": _beschriften(t), "strasse": t["strasse"],
             "hausnummer": t["hausnummer"], "zusatz": t["zusatz"],
             "gemeinde": t["gemeinde"],
             "eingabe": f"{t['strasse']} {t['hausnummer']}{t['zusatz'] or ''}, "
                        f"{t['gemeinde']}"}
            for t in treffer[:12]]
        raise fehler
    return {**treffer[0], "auswahl": "einzige amtliche Adresse"}


def _beschriften(t: dict) -> str:
    return (f"{t['strasse']} {t['hausnummer']}{t['zusatz'] or ''}, "
            f"{t['gemeinde']} ({t['kreis']})")


def gemeinde_varianten(g: str | None) -> list[str]:
    """Die Ortsangabe, wie sie gemeint sein kann — von wörtlich zu weiter.

    „Chorweiler in Köln" ist keine Gemeinde. „Köln-Chorweiler" auch nicht. Beide
    Schreibweisen nennen die Gemeinde aber mit, sie steht nur nicht allein da.
    Sie herauszulesen ist kein Raten: jede Variante ist ein Teilstring der
    Eingabe, und welche davon gilt, entscheidet nicht diese Funktion, sondern
    das amtliche Verzeichnis.
    """
    if not g:
        return []
    reihe = [g]
    for trenner in (" in ", " bei ", " / ", "/"):
        if trenner in g:
            reihe.append(g.split(trenner)[-1].strip())
    if "-" in g:
        links, rechts = g.split("-", 1)
        reihe += [links.strip(), rechts.strip()]
    gesehen, raus = set(), []
    for v in reihe:
        if v and v.lower() not in gesehen:
            gesehen.add(v.lower())
            raus.append(v)
    return raus


def _gemeinde_die_es_gibt(a: dict, dienst: str) -> str:
    """Die erste Variante der Ortsangabe, die die Gebäudereferenz kennt."""
    for ort in gemeinde_varianten(a["gemeinde"]):
        if auswerten(_holen(abfrage_url(
                f"gmd LIKE {_cql_text(ort + '%')}", 1, dienst))):
            return ort
    return a["gemeinde"]


def _heisst_anders(a: dict, dienst: str) -> AdressFehler | None:
    """Gibt es in der Gemeinde eine Straße, die den Namen *enthält*?

    `str LIKE 'Königsweg%'` ist eine Präfixsuche — und deutsche Straßennamen
    fangen oft mit einer Präposition an: „Am Königsweg", „An der Mühle", „Zum
    Hafen". Wer die Präposition wegläßt, findet nichts, obwohl die Adresse
    existiert. Die Suche mit `%…%` findet sie — entscheiden darf sie aber nicht:
    „Königsweg" und „Am Königsweg" sind zwei verschiedene amtliche Namen. Also
    Rückfrage mit Kandidaten, nicht stille Korrektur.
    """
    if not a["gemeinde"]:
        return None
    ort = f" AND gmd LIKE {_cql_text(a['gemeinde'] + '%')}"
    enthalten = f"str LIKE {_cql_text('%' + a['stamm'] + '%')}"
    mit_nr = auswerten(_holen(abfrage_url(
        enthalten + f" AND hnr = {_cql_text(a['hausnummer'])}" + ort, 12, dienst)))
    if mit_nr:
        namen = sorted({t["strasse"] for t in mit_nr if t["strasse"]})
        fehler = AdressFehler(
            f"In {a['gemeinde']} gibt es keine Straße {a['strasse']!r}, aber "
            + " und ".join(f"{n!r}" for n in namen[:3])
            + (" …" if len(namen) > 3 else "")
            + f" — mit Hausnummer {a['hausnummer']}{a['zusatz'] or ''}."
            + "\n  Amtlich ist der volle Name, Präposition inklusive. Eine der "
              "folgenden Adressen wörtlich eingeben:\n  "
            + "\n  ".join(_beschriften(t) for t in mit_nr[:12]))
        fehler.kandidaten = [
            {"beschriftung": _beschriften(t), "strasse": t["strasse"],
             "hausnummer": t["hausnummer"], "zusatz": t["zusatz"],
             "gemeinde": t["gemeinde"],
             "eingabe": f"{t['strasse']} {t['hausnummer']}{t['zusatz'] or ''}, "
                        f"{t['gemeinde']}"}
            for t in mit_nr[:12]]
        return fehler

    ohne_nr = auswerten(_holen(abfrage_url(enthalten + ort, 12, dienst)))
    if ohne_nr:
        namen = sorted({t["strasse"] for t in ohne_nr if t["strasse"]})
        return AdressFehler(
            f"In {a['gemeinde']} gibt es keine Straße {a['strasse']!r}, sondern "
            + " und ".join(f"{n!r}" for n in namen[:3])
            + (" …" if len(namen) > 3 else "")
            + f" — dort aber nicht die Hausnummer {a['hausnummer']}"
            + f"{a['zusatz'] or ''}.")
    return None


def _ohne_ortsangabe(a: dict, dienst: str) -> AdressFehler:
    """Dritter Versuch: die Straße ohne Ortsangabe — sagt, woran es wirklich liegt.

    „Keine amtliche Adresse gefunden" ist wahr und nutzlos. Drei Fälle sehen von
    außen gleich aus und haben verschiedene Antworten: die Straße gibt es, aber
    in einer anderen Gemeinde; es gibt sie, aber nicht mit dieser Hausnummer; es
    gibt den Namen in NRW überhaupt nicht. Eine Abfrage ohne `gmd` trennt sie.
    Der Fall kostet zwei zusätzliche Abfragen — aber nur, wenn ohnehin nichts
    gefunden wurde, also nie im Erfolgsfall.
    """
    stamm = f"str LIKE {_cql_text(a['stamm'] + '%')}"
    landesweit = auswerten(_holen(abfrage_url(
        stamm + f" AND hnr = {_cql_text(a['hausnummer'])}", 12, dienst)))
    if landesweit:
        fehler = AdressFehler(
            f"{a['strasse']} {a['hausnummer']}{a['zusatz'] or ''} gibt es in NRW, "
            f"aber nicht in {a['gemeinde']!r}: "
            + " · ".join(_beschriften(t) for t in landesweit[:6])
            + (" · …" if len(landesweit) > 6 else "")
            + f"\n  In {a['gemeinde']!r} führt die Gebäudereferenz keine Straße "
              f"{a['strasse']!r}. Entweder ist die Gemeinde eine andere als gemeint "
              f"— Ortsteile sind eigene Gemeinden nur dort, wo sie amtlich welche "
              f"sind — oder der Straßenname stimmt nicht.")
        fehler.kandidaten = [
            {"beschriftung": _beschriften(t), "strasse": t["strasse"],
             "hausnummer": t["hausnummer"], "zusatz": t["zusatz"],
             "gemeinde": t["gemeinde"],
             "eingabe": f"{t['strasse']} {t['hausnummer']}{t['zusatz'] or ''}, "
                        f"{t['gemeinde']}"}
            for t in landesweit[:12]]
        return fehler

    nur_name = auswerten(_holen(abfrage_url(stamm, 12, dienst)))
    if nur_name:
        orte = sorted({t["gemeinde"] for t in nur_name if t["gemeinde"]})
        return AdressFehler(
            f"Den Straßennamen {a['strasse']!r} gibt es in NRW, aber weder in "
            f"{a['gemeinde']!r} noch mit der Hausnummer "
            f"{a['hausnummer']}{a['zusatz'] or ''}.\n  Amtlich geführt wird er in: "
            + ", ".join(orte[:8]) + (" …" if len(orte) > 8 else ""))

    return AdressFehler(
        f"Den Straßennamen {a['strasse']!r} führt die Gebäudereferenz nirgendwo in "
        f"NRW.\n  Damit ist es kein Problem der Ortsangabe: Tippfehler, ein anderer "
        f"amtlicher Name, oder die Adresse liegt außerhalb von Nordrhein-Westfalen. "
        f"Dieses Werkzeug kennt nur NRW.")


def suchen(adresse: str, dienst: str = GEBREF) -> dict:
    """Genau eine Adresse auflösen — oder erklären, warum es nicht geht."""
    a = zerlegen(adresse)
    url = gebref_url(a, dienst=dienst)
    treffer = auswerten(_holen(url))

    gelesen = None
    if not treffer and a["gemeinde"]:
        # Erst die Ortsangabe klären: „Chorweiler in Köln" ist Köln. Sonst
        # erklären alle folgenden Meldungen die falsche Gemeinde.
        ort = _gemeinde_die_es_gibt(a, dienst)
        if ort != a["gemeinde"]:
            gelesen = (a["gemeinde"], ort)
            a = {**a, "gemeinde": ort}
            url = gebref_url(a, dienst=dienst)
            treffer = auswerten(_holen(url))

    if not treffer:
        # Zweiter Versuch ohne Hausnummer: gibt es die Straße überhaupt?
        f = [f"str LIKE {_cql_text(a['stamm'] + '%')}"]
        if a["gemeinde"]:
            f.append(f"gmd LIKE {_cql_text(a['gemeinde'] + '%')}")
        url2 = abfrage_url(" AND ".join(f), 5, dienst)
        nachbarn = auswerten(_holen(url2))
        if nachbarn:
            raise AdressFehler(
                f"Die Straße gibt es ({nachbarn[0]['strasse']}, "
                f"{nachbarn[0]['gemeinde']}), die Hausnummer {a['hausnummer']}"
                f"{a['zusatz'] or ''} nicht. Amtlich geführt sind dort unter anderem: "
                + ", ".join(sorted({str(n['hausnummer']) + (n['zusatz'] or '')
                                    for n in nachbarn})) + " …")
        if a["gemeinde"]:
            anders = _heisst_anders(a, dienst)
            raise anders or _ohne_ortsangabe(a, dienst)
        raise AdressFehler(
            f"Keine amtliche Adresse gefunden für {a['strasse']!r} "
            f"{a['hausnummer']}{a['zusatz'] or ''} (ohne Ortsangabe).\n  "
            f"Die Gebäudereferenz führt keine Postleitzahl — die Gemeinde ist die "
            f"Angabe, die zählt. Ohne Ortsangabe ist die Straße landesweit mehrdeutig.")

    t = eindeutig(treffer, a)
    if gelesen:
        t["auswahl"] = (f"{t['auswahl']}; Ortsangabe {gelesen[0]!r} als Gemeinde "
                        f"{gelesen[1]!r} gelesen")
        t["ortsangabe_gelesen"] = {"eingegeben": gelesen[0], "gemeinde": gelesen[1]}
    t["quelle"] = {"dienst": dienst, "abfrage": url, "lizenz": LIZENZ,
                   "abgerufen_am": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                   "stand_der_daten": t["stand"], "crs": CRS_QUELLE,
                   "sha256": t.get("satz_sha256")}
    t["eingabe"] = a["eingabe"]
    return t


# ------------------------------------------------------------- Flurstück ---

def lika_url(punkt: tuple[float, float], umkreis: float, grenze: int = 50,
             dienst: str = LIKA) -> str:
    x, y = punkt
    return dienst + "?" + urllib.parse.urlencode({
        "f": "json", "limit": str(grenze),
        "bbox": f"{x - umkreis:.2f},{y - umkreis:.2f},{x + umkreis:.2f},{y + umkreis:.2f}",
        "bbox-crs": CRS_URI, "crs": CRS_URI}, safe=",")


def _ringe(geom: dict) -> list[list[tuple[float, float]]]:
    """Alle Ringe einer (Multi-)Polygongeometrie, flach."""
    formen = (geom["coordinates"] if geom["type"] == "MultiPolygon"
              else [geom["coordinates"]])
    return [[(float(p[0]), float(p[1])) for p in ring] for teil in formen for ring in teil]


def flurstueck_zu_punkt(punkt: tuple[float, float], umkreis: float = 60.0,
                        dienst: str = LIKA) -> dict:
    """Das Flurstück, in dem der Adresspunkt liegt — aus dem Liegenschaftskataster.

    Die Bounding Box ist nur der Vorfilter des Dienstes; welches Flurstück gilt,
    entscheidet der Punkt-in-Fläche-Test hier, nicht die Nähe. Am Kölner Dom
    liefert eine 25-m-Box drei Flurstücke — genau eins davon enthält den Punkt.
    """
    url = lika_url(punkt, umkreis, dienst=dienst)
    sammlung = _json(_holen(url), "Das Liegenschaftskataster")
    return flurstueck_waehlen(sammlung, punkt, umkreis, url)


def flurstueck_waehlen(sammlung: dict, punkt: tuple[float, float], umkreis: float,
                       url: str = "") -> dict:
    merkmale = sammlung.get("features") or []
    passend = [f for f in merkmale if im_polygon(punkt, _ringe(f["geometry"]))]
    if not passend:
        raise AdressFehler(
            f"Der Adresspunkt liegt in keinem der {len(merkmale)} Flurstücke im Umkreis "
            f"von {umkreis:.0f} m. Das kommt vor, wenn die Gebäudereferenz auf einer "
            f"Verkehrsfläche sitzt — mit --umkreis erweitern oder das Flurstück von Hand "
            f"angeben.")
    if len(passend) > 1:
        raise AdressFehler(
            f"Der Punkt liegt in {len(passend)} Flurstücken gleichzeitig. Das darf nicht "
            f"sein und wird hier nicht stillschweigend aufgelöst: "
            + ", ".join(str(_kennung(f)) for f in passend))
    return _flurstueck_eintrag(passend[0], url)


def _flurstueck_eintrag(f: dict, url: str = "") -> dict:
    """Ein Flurstück des Katasters als Eintrag — derselbe für beide Wege (#103).

    Ob es über den Adresspunkt oder über Gemarkung, Flur und Nummer gefunden
    wurde, ändert nichts an dem, was danach mit ihm geschieht.
    """
    p = f.get("properties") or {}
    return {
        "feature": f,
        "kennung": _kennung(f),
        "gemarkung": p.get("gemarkung"), "gemarkungsschluessel": p.get("gemaschl"),
        "flur": p.get("flur"),
        "flaeche_amtlich_m2": p.get("flaeche"),
        "lagebezeichnung": p.get("lagebeztxt"),
        "tatsaechliche_nutzung": p.get("tntxt"),
        "gemeinde": p.get("gemeinde"), "gemeindeschluessel": p.get("gmdschl"),
        "objektkennung": p.get("objid") or p.get("flurstid"),
        "stand": p.get("aktualit"),
        "quelle": {"dienst": url.split("?")[0] if url else LIKA, "abfrage": url,
                   "lizenz": LIZENZ, "crs": CRS_QUELLE,
                   "abgerufen_am": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                   # Datenstand im Beleg, nicht nur daneben (DR-0020 Nachtrag IV,
                   # Konkretisierung III Ziff. 2: Dienst, Abrufzeit, Datenstand).
                   "stand_der_daten": p.get("aktualit"),
                   "sha256": _satz_sha(f)},
    }


def _kennung(f: dict) -> str | None:
    """Flurstücksnummer als Zähler/Nenner — die Form, die auf der Flurkarte steht."""
    p = f.get("properties") or {}
    zaehler, nenner = p.get("flstnrzae"), p.get("flstnrnen")
    if zaehler is not None:
        return f"{zaehler}/{nenner}" if nenner else str(zaehler)
    for schluessel in ("flurstueckskennzeichen", "kennung", "objid", "gml_id"):
        if p.get(schluessel):
            return str(p[schluessel])
    return None


# ------------------------------------------------- Flurstück als Eingabe ---
#
# #103 (vorgezogen 24.10.2026): Ein unbebautes Flurstück hat keine Hausnummer,
# und die Adresssuche landet dann auf dem Nachbarn. Hier wird das Flurstück
# selbst gesucht — über Gemarkung, Flur und Flurstücksnummer im
# Liegenschaftskataster (`lika`). Befunde aus dem Prüfbericht vom 24.10.2026:
# Die Flur hat drei Stellen mit führenden Nullen ("30" trifft nichts, ohne
# Fehler); der Nenner ist nur mit `IS NULL` eindeutig ("344" träfe sonst auch
# "344/17"); `numberMatched` sagt verlässlich, ob es mehrere gibt — dann wird
# gefragt, nicht geraten.

# Das Beispiel, das die Startseite des Dienstes nennt — hier, damit Text und
# Erkennung nicht auseinanderlaufen (stack-suite Block 78). Das Flurstück des
# Domklosters 4, des öffentlichen Beispiels.
# Erkennbar erfunden (Chat 01, 13.11.2026): vorher stand hier ein echtes
# Kölner Flurstück auf der öffentlichen Startseite. Die Form bleibt, damit
# der Hinweis zeigt, wie man ein Flurstück eingibt.
BEISPIEL_FLURSTUECK = "Gemarkung Musterhausen, Flur 1, Flurstück 123/4"

FLURSTUECK_MUSTER = re.compile(
    r"^\s*(?:Gemarkung\s+)?(?P<gemarkung>[^,]+?)\s*,?\s*Flur\s+(?P<flur>\d{1,3})\s*,?\s*"
    r"(?:Flurst(?:ü|ue)ck|Flst\.?)\s*(?:Nr\.?\s*)?(?P<nummer>\d+(?:\s*/\s*\d+)?)\s*$",
    re.IGNORECASE)


def nummer_zerlegen(nummer: str) -> tuple[str, str | None]:
    """„344/17" → ("344", "17"), „309" → ("309", None). Führende Nullen fallen weg."""
    teile = [t.strip() for t in str(nummer).split("/")]
    if not (1 <= len(teile) <= 2) or not all(t.isdigit() for t in teile):
        raise AdressFehler(f"„{nummer}“ ist keine Flurstücksnummer — erwartet z. B. 344 "
                           f"oder 344/17 (Zähler/Nenner).")
    return str(int(teile[0])), (str(int(teile[1])) if len(teile) == 2 else None)


def flurstueck_angabe(gemarkung: str, flur: str | int, nummer: str) -> dict:
    """Die Angabe eines Flurstücks, geprüft und in die Form des Dienstes gebracht."""
    gemarkung = str(gemarkung or "").strip()
    flur = str(flur or "").strip()
    if not gemarkung:
        raise AdressFehler("Ohne Gemarkung ist eine Flurstücksnummer nicht eindeutig.")
    if not flur.isdigit() or len(flur) > 3:
        raise AdressFehler(f"„{flur}“ ist keine Flur — erwartet eine Zahl mit bis zu drei Stellen.")
    zaehler, nenner = nummer_zerlegen(nummer)
    return {"gemarkung": gemarkung, "flur": flur.zfill(3),
            "zaehler": zaehler, "nenner": nenner}


def flurstueck_lesen(text: str) -> dict | None:
    """Ist die Eingabe ein Flurstück („Gemarkung Musterhausen, Flur 1, Flurstück 123/4“)?

    Sonst None — dann ist sie eine Adresse. Ein Gemarkungsschlüssel (sechs
    Ziffern) geht ebenso wie der Name.
    """
    m = FLURSTUECK_MUSTER.match(text or "")
    if not m:
        return None
    return flurstueck_angabe(m.group("gemarkung"), m.group("flur"), m.group("nummer"))


# #215 (d): Wortlaut bei null Treffern (Chat 01, 28.11.2026). Den Rat
# „Flur ohne führende Nullen“ aus dem Vorschlag lassen wir weg: der Dienst
# fragt beide Schreibweisen selbst (#215 a: 108 von 268 Gemarkungen ohne
# Nullen, 151 dreistellig), der Rat ließe den Nutzer etwas tun, das nichts ändert.
NICHT_GEFUNDEN = "Zu dieser Angabe habe ich im Liegenschaftskataster nichts gefunden."
NICHT_GEFUNDEN_RAT = ("Prüfen Sie Gemarkung (Name oder sechsstelliger Schlüssel), Flur und "
                      "Nummer (mit Nenner, etwa 344/17), oder suchen Sie über die Adresse.")


def _flur_filter(flur: str) -> str:
    """Beide Schreibweisen der Flur: das Kataster führt sie je Gemarkung
    dreistellig („030“, Köln) oder ohne führende Nullen („18“, Erkrath).
    Nur „018“ zu suchen fand in Erkrath kein Flurstück (Sichtprüfung am
    Dienst, 22.11.2026)."""
    kurz = flur.lstrip("0") or "0"
    if kurz == flur:
        return f"flur = {_cql_text(flur)}"
    return f"(flur = {_cql_text(flur)} OR flur = {_cql_text(kurz)})"


def flurstueck_filter(f: dict, mit_nenner: bool = True) -> str:
    """CQL2-Text für `lika`. Der Schlüssel ist eindeutig, der Name nur meist."""
    g = f["gemarkung"]
    teile = [f"gemaschl = {_cql_text(g)}" if (g.isdigit() and len(g) == 6)
             else f"gemarkung = {_cql_text(g)}",
             _flur_filter(f["flur"]),
             f"flstnrzae = {_cql_text(f['zaehler'])}"]
    if mit_nenner:
        teile.append(f"flstnrnen = {_cql_text(f['nenner'])}" if f["nenner"]
                     else "flstnrnen IS NULL")
    return " AND ".join(teile)


def _bezeichnung(t: dict) -> str:
    return (f"Gemarkung {t.get('gemarkung')} ({t.get('gemarkungsschluessel')}), "
            f"Flur {t.get('flur')}, Flurstück {t.get('kennung')}")


def _kandidat(e: dict) -> dict:
    """Ein Flurstück als Auswahl — die Eingabe trifft es über den Schlüssel genau."""
    return {"beschriftung": f"{_bezeichnung(e)} — {e.get('gemeinde')}",
            "eingabe": (f"Gemarkung {e.get('gemarkungsschluessel')}, Flur {e.get('flur')}, "
                        f"Flurstück {e.get('kennung')}")}


def flurstueck_suchen(f: dict, dienst: str = LIKA) -> dict:
    """Genau ein Flurstück zu Gemarkung, Flur und Nummer — oder die Frage, welches."""
    url = abfrage_url(flurstueck_filter(f), 20, dienst)
    sammlung = _json(_holen(url), "Das Liegenschaftskataster")
    treffer = sammlung.get("features") or []
    anzahl = int(sammlung.get("numberMatched", len(treffer)) or 0)
    angabe = (f"Gemarkung {f['gemarkung']}, Flur {f['flur']}, Flurstück "
              f"{f['zaehler']}{'/' + f['nenner'] if f['nenner'] else ''}")
    if anzahl == 0 or not treffer:
        # Wer "344" schreibt und "344/17" meint, bekommt die Antwort, nicht nichts —
        # und zwar als Auswahl, wie bei mehrdeutigen Adressen (am Dienst
        # 27.10.2026: der Satz stand nur unter „Wie weit es kam“).
        andere = []
        if not f["nenner"]:
            rest = _json(_holen(abfrage_url(flurstueck_filter(f, mit_nenner=False), 20,
                                            dienst)), "Das Liegenschaftskataster")
            andere = [_flurstueck_eintrag(x, url) for x in (rest.get("features") or [])[:12]]
        # #215 (d), Chat 01 28.11.2026: „nicht gefunden“, nicht „gibt es nicht“ —
        # gewusst ist nur, dass auf diese Anfrage nichts kam (DR-0032, zweiter Teil).
        fehler = AdressFehler(
            f"{angabe}: {NICHT_GEFUNDEN}"
            + (f" Mit Nenner gibt es: {', '.join(str(e['kennung']) for e in andere)} — "
               f"bitte mit Nenner angeben." if andere else " " + NICHT_GEFUNDEN_RAT))
        if andere:
            fehler.kandidaten = [_kandidat(e) for e in andere]
        raise fehler
    # #215 (c): Dieselbe Flur in zwei Schreibweisen („18“ und „018“) in einer
    # Gemarkung — in der Stichprobe vom 28.11.2026 nie gesehen (268
    # Gemarkungen), aber der Filter fragt beide. Dann wählt der Dienst nicht;
    # eine Auswahl gäbe es nicht, denn die Eingabe sucht wieder beide Formen.
    schreibweisen = {(x.get("properties") or {}).get("flur") for x in treffer}
    schluessel = {(x.get("properties") or {}).get("gemaschl") for x in treffer}
    if len(treffer) > 1 and len(schluessel) == 1 and len(schreibweisen) > 1:
        raise AdressFehler(
            f"{angabe}: Das Liegenschaftskataster führt diese Flur in zwei Schreibweisen "
            f"({', '.join(sorted(str(w) for w in schreibweisen))}), und zu beiden gibt es "
            f"dieses Flurstück. Ich wähle keins; bitte suchen Sie über die Adresse.")
    if anzahl > 1 or len(treffer) > 1:
        eintraege = [_flurstueck_eintrag(x, url) for x in treffer[:12]]
        fehler = AdressFehler(
            f"{angabe}: {anzahl} Flurstücke passen — der Gemarkungsname ist nicht "
            f"eindeutig. Bitte eins auswählen oder den Gemarkungsschlüssel angeben:\n  "
            + "\n  ".join(f"{_bezeichnung(e)} — {e.get('gemeinde')}" for e in eintraege))
        fehler.kandidaten = [_kandidat(e) for e in eintraege]
        raise fehler
    return _flurstueck_eintrag(treffer[0], url)


# ------------------------------------------------------------------ Ausgabe --

def _flurstueck_als_adresse(t: dict, eingabe: str | None) -> dict:
    """Der Block `adresse`, wenn ein Flurstück statt einer Adresse eingegeben wurde.

    Zwei Leser brauchen aus ihm den Gemeindeschlüssel (Lärm, Marktdaten) und
    einer die amtliche Bezeichnung (Auskunft). Beides liefert das Kataster.
    Einen Adresspunkt gibt es nicht; an seiner Stelle steht der Schwerpunkt der
    Flurstücksgeometrie — gerechnet, und so gekennzeichnet.
    """
    ring = [list(q) for q in _ringe(t["feature"]["geometry"])[0]]
    sx, sy = schwerpunkt(ring)
    return {
        "art": "flurstueck",
        "eingabe": eingabe,
        "amtlich": _bezeichnung(t),
        "strasse": None, "hausnummer": None, "zusatz": None,
        "gemeinde": t.get("gemeinde"),
        "gemeindeschluessel": t.get("gemeindeschluessel"),
        "punkt_utm32": [round(sx, 3), round(sy, 3)],
        "qualitaet": None,
        "herkunft": HK.amtlich_oder(t.get("quelle")),
        "vorbehalt": ("Eingegeben als Flurstück, nicht als Adresse (#103). Gemeinde und "
                      "Gemeindeschlüssel stammen aus dem Liegenschaftskataster; der Punkt "
                      "ist der Schwerpunkt der Flurstücksgeometrie, gerechnet, keine "
                      "Hausnummer."),
        "quelle": t.get("quelle"),
        "weitere": [],
    }


def geojson(adresse: dict | list | None, flurstueck: dict | list | None,
            eingabe: str | None = None) -> dict:
    """Genau das Format, das holen.py und kontext.py erwarten — plus Herkunft.

    Mehrere Flurstücke sind der Normalfall, nicht die Ausnahme: ein Baugrundstück
    ist oft ein Doppelhausgrundstück, das im Ganzen verkauft wird. Dann steht
    vorn der **Umring** — die vereinigte Grenze — und dahinter die einzelnen
    Flurstücke. `kontext.py` liest die erste Geometrie und die amtliche Fläche
    aus dem Block `flurstueck`; beide stimmen damit ohne Änderung dort.
    """
    adressen = (adresse if isinstance(adresse, list) else
                [] if adresse is None else [adresse])
    teile = ([] if flurstueck is None else
             flurstueck if isinstance(flurstueck, list) else [flurstueck])
    merkmale, block, herkunft, kreuzprobe = [], None, None, None

    if teile:
        kennungen = [t["kennung"] for t in teile]
        # Ein Flurstueck bleibt, was es war: die amtliche Geometrie, unveraendert.
        # Erst bei mehreren kommt ein gerechneter Umring davor — und der ist als
        # gerechnet gekennzeichnet, nicht als amtlich.
        if len(teile) > 1:
            ringe = []
            for t in teile:
                r = [list(q) for q in _ringe(t["feature"]["geometry"])[0]]
                if len(r) > 1 and r[0] == r[-1]:
                    r = r[:-1]
                ringe.append(r)
            umriss = umring(ringe)
            kreuzprobe = probe(ringe, umriss)
            merkmale.append({
                "type": "Feature",
                "properties": {
                    "flurstueckskennzeichen": " + ".join(str(k) for k in kennungen),
                    "teilflurstuecke": kennungen,
                    "herkunft": "abgeleitet",
                    "hinweis": (f"Vereinigter Umring von {len(teile)} Flurstuecken — "
                                f"gerechnet aus den amtlichen Einzelgeometrien, "
                                f"selbst nicht amtlich.")},
                "geometry": {"type": "Polygon",
                             "coordinates": [[list(q) for q in umriss]
                                             + [list(umriss[0])]]}})
        for t in teile:
            f = dict(t["feature"])
            f["properties"] = {**(f.get("properties") or {}),
                               "flurstueckskennzeichen": t["kennung"]}
            merkmale.append(f)

        flaechen = [t.get("flaeche_amtlich_m2") for t in teile]
        summe = (round(sum(float(x) for x in flaechen), 1)
                 if all(x is not None for x in flaechen) else None)

        def eins(feld):
            werte = {t.get(feld) for t in teile}
            return werte.pop() if len(werte) == 1 else " / ".join(
                str(w) for w in sorted(str(x) for x in werte))

        block = {"kennung": " + ".join(str(k) for k in kennungen),
                 "kennungen": kennungen,
                 "gemarkung": eins("gemarkung"),
                 "gemarkungsschluessel": eins("gemarkungsschluessel"),
                 "flur": eins("flur"),
                 "flaeche_amtlich_m2": summe,
                 "lagebezeichnung": " / ".join(str(t.get("lagebezeichnung"))
                                               for t in teile),
                 "tatsaechliche_nutzung": " / ".join(str(t.get("tatsaechliche_nutzung"))
                                                     for t in teile),
                 "objektkennung": " + ".join(str(t.get("objektkennung")) for t in teile),
                 "stand": eins("stand"),
                 "teile": [{k: t[k] for k in
                            ("kennung", "gemarkung", "gemarkungsschluessel", "flur",
                             "flaeche_amtlich_m2", "lagebezeichnung",
                             "tatsaechliche_nutzung", "objektkennung", "stand")}
                           for t in teile]}
        if kreuzprobe:
            block["umring_kreuzprobe"] = kreuzprobe
        # amtlich nur, wenn jeder beteiligte Katastersatz seinen Beleg traegt.
        herkunft = {"flaeche_amtlich_m2": (HK.AMTLICH if all(
                        HK.amtlich_belegt(t.get("quelle")) for t in teile) else HK.ABGELEITET),
                    "vorbehalt": ("Die amtliche Fläche stammt aus dem "
                                  "Liegenschaftskataster. Eine aus der Geometrie "
                                  "gerechnete Fläche weicht davon regelmäßig ab — "
                                  "maßgeblich ist die amtliche.")}
        if len(teile) > 1:
            einzeln = ", ".join(f"{t.get('flaeche_amtlich_m2')} m²" for t in teile)
            herkunft["vorbehalt"] += (
                f" Bei mehreren Flurstücken ist sie die Summe der amtlichen "
                f"Einzelflächen ({einzeln}); der Umring selbst ist gerechnet, "
                f"nicht amtlich.")

    return {
        "type": "FeatureCollection",
        "crs": {"type": "name", "properties": {"name": "urn:ogc:def:crs:EPSG::25832"}},
        "datenklasse": "K2",
        "hinweis": ("Enthält eine konkrete Postanschrift und ein Flurstückskennzeichen "
                    "— Projektdatum nach DR-0012. Gehört ins private projects-Repo, "
                    "nicht neben den Quelltext."),
        "adresse": _flurstueck_als_adresse(teile[0], eingabe) if not adressen else {
            "eingabe": adressen[0].get("eingabe"),
            "amtlich": " / ".join(_beschriften(a) for a in adressen),
            "strasse": adressen[0]["strasse"], "hausnummer": adressen[0]["hausnummer"],
            "zusatz": adressen[0]["zusatz"], "gemeinde": adressen[0]["gemeinde"],
            "gemeindeschluessel": adressen[0]["gemeindeschluessel"],
            "punkt_utm32": [round(adressen[0]["punkt"][0], 3),
                            round(adressen[0]["punkt"][1], 3)],
            "qualitaet": adressen[0]["qualitaet"],
            "herkunft": HK.amtlich_oder(adressen[0].get("quelle")),
            "vorbehalt": ("Die Gebäudereferenz ist der amtliche Punkt der Hausnummer, "
                          "nicht der Schwerpunkt des Grundstücks. Das Flurstück ergibt "
                          "sich aus dem Punkt-in-Fläche-Test, nicht aus der Nähe."),
            "quelle": adressen[0]["quelle"],
            "weitere": [{"eingabe": a.get("eingabe"), "amtlich": _beschriften(a),
                         "punkt_utm32": [round(a["punkt"][0], 3),
                                         round(a["punkt"][1], 3)],
                         "quelle": a["quelle"]} for a in adressen[1:]],
        },
        "flurstueck": block,
        "flurstueck_herkunft": herkunft,
        "flurstueck_quelle": (teile[0] or {}).get("quelle") if teile else None,
        "features": merkmale,
    }


def bericht(e: dict) -> str:
    a = e["adresse"]
    if a.get("art") == "flurstueck":
        z = ["Flurstück → Grundstück", "=" * 60,
             f"  Eingabe      : {a['eingabe']}",
             f"  Gemeinde     : {a['gemeinde']} ({a['gemeindeschluessel']})",
             f"  Schwerpunkt  : {a['punkt_utm32'][0]:.2f} / {a['punkt_utm32'][1]:.2f} "
             f"({CRS_QUELLE}), gerechnet — keine Hausnummer"]
    else:
        z = ["Adresse → Flurstück", "=" * 60,
             f"  Eingabe      : {a['eingabe']}",
             f"  Amtlich      : {a['amtlich']}",
             f"  Punkt        : {a['punkt_utm32'][0]:.2f} / {a['punkt_utm32'][1]:.2f} "
             f"({CRS_QUELLE}), Qualität {a['qualitaet']}",
             f"  Stand         : {a['quelle'].get('stand_der_daten')}"]
    if e["features"]:
        fs = e["flurstueck"]
        z += [f"  Flurstück    : {fs['kennung']}  (Gemarkung {fs['gemarkung']} "
              f"{fs['gemarkungsschluessel']}, Flur {fs['flur']})",
              f"  Amtl. Fläche : {fs['flaeche_amtlich_m2']} m2   "
              f"[{(e.get('flurstueck_herkunft') or {}).get('flaeche_amtlich_m2', '?')}]",
              f"  Lage         : {fs['lagebezeichnung']}",
              f"  Nutzung      : {fs['tatsaechliche_nutzung']}"]
        if len(fs.get("kennungen") or []) > 1:
            for t in fs["teile"]:
                z.append(f"     davon {t['kennung']:<10} {t['flaeche_amtlich_m2']:>8} m2"
                         f"   {t['lagebezeichnung']}")
            k = fs.get("umring_kreuzprobe") or {}
            z.append(f"  Umring       : gerechnet {k.get('umring_flaeche_m2')} m2 gegen "
                     f"{k.get('summe_teilflaechen_m2')} m2 Teilflaechen "
                     f"({'stimmig' if k.get('stimmig') else 'ABWEICHUNG'}) "
                     f"[abgeleitet, nicht amtlich]")
    else:
        z.append("  Flurstück    : nicht abgefragt (--nur-adresse)")
    z += ["", f"  Lizenz       : {LIZENZ}",
          "  " + a["vorbehalt"]]
    return "\n".join(z)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("adresse", nargs="?",
                   help='z. B. "Domkloster 4, Köln" — oder ein Flurstück: '
                        '"Gemarkung Musterhausen, Flur 1, Flurstück 123/4" (#103)')
    p.add_argument("--gemarkung", help="Flurstück statt Adresse: Gemarkung (Name oder "
                                       "sechsstelliger Schlüssel), mit --flur und --nummer")
    p.add_argument("--flur", help="Flur (bis zu drei Stellen, führende Nullen ergänzt)")
    p.add_argument("--nummer", action="append", default=[],
                   help="Flurstücksnummer, z. B. 344 oder 344/17 (mehrfach möglich, "
                        "dann mehrere Flurstücke derselben Flur)")
    p.add_argument("--dazu", metavar="ADRESSE", action="append", default=[],
                   help="weiteres Flurstueck ueber seine Adresse dazunehmen "
                        "(mehrfach moeglich). Ein Baugrundstueck ist oft mehrere "
                        "Flurstuecke; gerechnet wird dann mit dem Umring und der "
                        "Summe der amtlichen Flaechen.")
    p.add_argument("--nur-adresse", action="store_true",
                   help="nur die Koordinate aufloesen, ALKIS nicht abfragen")
    p.add_argument("--umkreis", type=float, default=60.0,
                   help="Suchradius fuer die ALKIS-Abfrage in Meter (Standard 60)")
    p.add_argument("--output", help="grundstueck.geojson schreiben — Eingang von holen.py")
    p.add_argument("--kandidaten", metavar="DATEI",
                   help="bei Mehrdeutigkeit die passenden Adressen dorthin schreiben, "
                        "damit eine Oberflaeche sie zur Auswahl stellen kann")
    p.add_argument("--zerlegen", action="store_true",
                   help="nur zeigen, wie die Eingabe gelesen wird, und beenden")
    args = p.parse_args(argv)

    try:
        if args.zerlegen:
            a = zerlegen(args.adresse)
            print(json.dumps({**a, "cql2": filter_bauen(a)}, ensure_ascii=False, indent=1))
            return 0
        schalter = [args.gemarkung, args.flur, args.nummer]
        if any(schalter) and not all(schalter):
            raise AdressFehler("--gemarkung, --flur und --nummer gehören zusammen.")
        if any(schalter) and args.adresse:
            raise AdressFehler("Entweder eine Adresse oder --gemarkung/--flur/--nummer.")
        if not any(schalter) and not args.adresse:
            raise AdressFehler("Ohne Adresse und ohne Flurstück gibt es keinen Anfang.")
        # Jede Eingabe ist ein Flurstück oder eine Adresse; gemischt geht auch.
        angaben = ([flurstueck_angabe(args.gemarkung, args.flur, n) for n in args.nummer]
                   if any(schalter) else [])
        eingaben = ([] if any(schalter) else [args.adresse]) + list(args.dazu)
        adressen, flurstuecke = [], []
        for t in eingaben:
            f_ = flurstueck_lesen(t)
            if f_:
                angaben.append(f_)
            else:
                adressen.append(suchen(t))
        flurstuecke = [flurstueck_suchen(f_) for f_ in angaben]
        if adressen and not args.nur_adresse:
            flurstuecke += [flurstueck_zu_punkt(a["punkt"], args.umkreis) for a in adressen]
        eingabe_text = args.adresse or (f"Gemarkung {args.gemarkung}, Flur {args.flur}, "
                                        f"Flurstück {', '.join(args.nummer)}")
        gesehen = set()
        for t in list(flurstuecke):
            if t["kennung"] in gesehen:
                raise AdressFehler(
                    f"Flurstueck {t['kennung']} ist zweimal genannt — zwei der "
                    f"angegebenen Adressen liegen auf demselben Flurstueck. Das "
                    f"waere doppelt gerechnete Flaeche.")
            gesehen.add(t["kennung"])
        adresse, flurstueck = (adressen or None), (flurstuecke or None)
        # Der Umring entsteht erst hier. Stand der Aufruf hinter dem Abfang,
        # endete "die Flurstuecke haengen nicht zusammen" als roher Traceback
        # statt als Meldung (gefunden mit #103, 27.10.2026).
        e = geojson(adresse, flurstueck, eingabe_text)
    except AdressFehler as e:
        if args.kandidaten and getattr(e, "kandidaten", None):
            Path(args.kandidaten).write_text(json.dumps(
                {"format": "firn-adress-kandidaten", "eingabe": args.adresse,
                 "kandidaten": e.kandidaten}, ensure_ascii=False, indent=1))
        print(str(e), file=sys.stderr)
        return 2
    except VereinigungFehler as e:
        print(f"Die Flurstuecke lassen sich nicht zu einem Grundstueck vereinigen: "
              f"{e}", file=sys.stderr)
        return 2
    except SystemExit:
        raise
    except Exception as e:  # noqa: BLE001
        # Ein unerwarteter Fehler ist kein Befund über die Adresse, sondern einer
        # über dieses Werkzeug — und er muss als solcher lesbar sein. Protokolle
        # zeigen die erste Zeile; "Traceback (most recent call last):" als erste
        # Zeile ist die nutzloseste Diagnose, die es gibt. Also zuerst die
        # Ursache in einer Zeile, der vollständige Traceback darunter.
        print(f"Fehler im Werkzeug, nicht an der Adresse: "
              f"{type(e).__name__}: {e}", file=sys.stderr)
        print("  Der vollständige Traceback steht darunter — er gehört in einen "
              "Fehlerbericht, nicht in eine Adresskorrektur.", file=sys.stderr)
        traceback.print_exc(file=sys.stderr)
        return 3

    print(bericht(e))
    if args.output:
        Path(args.output).write_text(json.dumps(e, ensure_ascii=False, indent=1))
        print(f"\n{args.output} geschrieben — Datenklasse K2, nicht in ein "
              f"oeffentliches Repo (DR-0012).")
        print(f"Weiter mit: python3 holen.py --flurstueck {args.output} "
              f"--produkte lod2 dgm1 alkis")
    return 0


if __name__ == "__main__":
    sys.exit(main())
