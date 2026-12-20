#!/usr/bin/env python3
"""Geodaten selbst holen — Geobasis NRW, offen, ohne Konto.

Alles, was die Kubatur-Studie braucht, ist Open Data unter der Datenlizenz
Deutschland – Zero 2.0. Dieses Modul lädt es anhand der Grundstücksgeometrie:

* **LoD2-Kacheln** (CityGML) — 3D-Gebäudemodell, opengeodata.nrw.de
* **DGM1-Kacheln** (GeoTIFF) — Geländemodell, opengeodata.nrw.de
* **ALKIS** (WFS) — Flurstücke, Gebäudegrundrisse, tatsächliche Nutzung
* **BORIS** (`--boris`) — amtliche Bodenrichtwerte, landesweit, einmalig ~220 MB

Der Download selbst wird zum Beleg: `quellen.json` hält je Datei die URL, den
Stand aus dem amtlichen Verzeichnis, die Größe und den SHA-256 fest.

    python3 holen.py --flurstueck projekt1/grundstueck.geojson --ziel projekt1
    python3 holen.py --flurstueck projekt1/grundstueck.geojson --nur-anzeigen

Nur Standardbibliothek. Braucht Netz — in abgeschotteten Umgebungen scheitert
es mit einer klaren Meldung, statt stillschweigend Altdaten zu verwenden.
"""
from __future__ import annotations

import argparse
import json
import ssl
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from xml.etree import ElementTree

from . import kachelcache
from . import manifest as manifest_modul
from .belege import sha256
from .kontext import lies_flurstueck
from .netzfehler import ist_serverfehler, nicht_erreichbar

BASIS = "https://www.opengeodata.nrw.de/produkte/geobasis"
VERZEICHNIS = {
    "lod2": f"{BASIS}/3dg/lod2_gml/lod2_gml/index.json",
    "dgm1": f"{BASIS}/hm/dgm1_tiff/dgm1_tiff/index.json",
}
# BORIS liegt nicht unter /geobasis/ — eigene Fachschiene, gleiche Lizenz.
BORIS_VERZEICHNIS = ("https://www.opengeodata.nrw.de/produkte/"
                     "infrastruktur_bauen_wohnen/boris/BRW/index.json")
# Dieselbe Quelle, derselbe Gutachterausschuss, dasselbe Dateiformat: die
# Immobilienrichtwerte liegen neben den Bodenrichtwerten. Der eine Wert traegt
# die Grundstuecksseite, der andere die Erloesseite.
IRW_VERZEICHNIS = ("https://www.opengeodata.nrw.de/produkte/"
                   "infrastruktur_bauen_wohnen/boris/IRW/index.json")
# Bauleitplaene: landesweit als GeoPackage, rund 196 MB gepackt. Sie machen aus
# der Annahme "wahrscheinlich Paragraf 34" eine Auskunft — welcher Plan gilt und
# wo er nachzulesen ist.
BPLAN_VERZEICHNIS = ("https://www.opengeodata.nrw.de/produkte/"
                     "infrastruktur_bauen_wohnen/bauleitplanung/index.json")
# Grundstuecksmarktdaten: rund 200 KB CSV fuer ganz NRW — der kleinste
# Datensatz mit dem groessten Hebel auf die Kalkulationsgrundlage.
GMD_VERZEICHNIS = ("https://www.opengeodata.nrw.de/produkte/"
                   "infrastruktur_bauen_wohnen/boris/GMD/index.json")
UESG_VERZEICHNIS = ("https://www.opengeodata.nrw.de/produkte/"
                    "umwelt_klima/wasser/hochwasser/uesg/index.json")
WSG_VERZEICHNIS = ("https://www.opengeodata.nrw.de/produkte/umwelt_klima/"
                   "wasser/trinkwasser/wasserschutzgebiete/index.json")
WSG_ARCHIV = "Wasserschutzgebiete-NRW_EPSG25832_Shape.zip"
HWRM_VERZEICHNIS = ("https://www.opengeodata.nrw.de/produkte/umwelt_klima/"
                    "wasser/hochwasser/hwrm/index.json")
# Umgebungslaerm, Runde 4 (2022). Shape statt ASCII-GRID, obwohl das Raster
# kleiner ist: ein ASCII-Raster fuer ganz NRW laesst sich nicht gezielt an
# einer Zelle lesen, man muesste bis zur Zeile scannen — bei mehreren
# Gigabyte je Abfrage. Die Shapes sind Flaechen mit .sbn-Index, und dafuer
# steht der Leser schon da.
#
# Die Abgabe fuehrt **nur Strasse und Schiene**. Industrie- und Fluglaerm
# gibt es nur im Kartendienst, und die Schiene ist nicht nach Bund und
# sonstigen Strecken getrennt. Das sind vier der zehn Ebenen, und sie
# werden benannt statt verschwiegen.
LAERM_VERZEICHNIS = ("https://www.opengeodata.nrw.de/produkte/umwelt_klima/"
                     "laerm/umgebungslaerm2022/index.json")
WFS = "https://www.wfs.nrw.de/geobasis/wfs_nw_alkis_vereinfacht"
WFS_TYPEN = {
    "flurstuecke": "ave:Flurstueck",
    "gebaeude": "ave:GebaeudeBauwerk",
    "nutzung": "ave:Nutzung",
}
LIZENZ = "dl-de/zero-2-0 (Geobasis NRW)"
KOPF = {"User-Agent": "firn-kubatur/0.2 (+https://github.com/) Python-urllib"}


def _oeffnen(url: str, zeitgrenze: int = 60):
    try:
        return urllib.request.urlopen(
            urllib.request.Request(url, headers=KOPF), timeout=zeitgrenze,
            context=ssl.create_default_context())
    except urllib.error.HTTPError as e:
        # #201: 5xx ist der Dienst, nicht die Anfrage (netzfehler.py).
        if ist_serverfehler(e.code):
            nicht_erreichbar(f"HTTP {e.code} von {urllib.parse.urlparse(url).netloc}: {e.reason}")
        raise SystemExit(f"HTTP {e.code} von {url}\n  {e.reason}")
    except TimeoutError:
        nicht_erreichbar(f"{urllib.parse.urlparse(url).netloc} hat nach {zeitgrenze} s "
                         f"nicht geantwortet.")
    except urllib.error.URLError as e:
        nicht_erreichbar(
            f"Kein Zugriff auf {urllib.parse.urlparse(url).netloc}: {e.reason}\n"
            "  Diese Umgebung hat vermutlich kein Netz. Den Befehl in einem normalen\n"
            "  Terminal ausfuehren — die Daten sind offen, es braucht kein Konto.")


def kacheln_fuer(ring: list[list[float]], umkreis: float) -> list[tuple[int, int]]:
    """Welche 1-km-Kacheln deckt das Grundstueck samt Umkreis ab?"""
    e0 = min(p[0] for p in ring) - umkreis
    e1 = max(p[0] for p in ring) + umkreis
    n0 = min(p[1] for p in ring) - umkreis
    n1 = max(p[1] for p in ring) + umkreis
    return [(e, n)
            for e in range(int(e0 // 1000), int(e1 // 1000) + 1)
            for n in range(int(n0 // 1000), int(n1 // 1000) + 1)]


def _ohne_haengende_kommas(text: str) -> tuple[str, int]:
    """Kommas entfernen, denen nur noch Leerraum und eine Klammer folgt.

    Zeichenweise, mit Buch darueber, ob man gerade in einem String steht:
    ein Dateiname darf ein Komma und eine Klammer enthalten, ohne dass die
    Reparatur ihn zerschiesst.
    """
    raus: list[str] = []
    im_string = flucht = False
    entfernt = 0
    for z in text:
        if im_string:
            raus.append(z)
            if flucht:
                flucht = False
            elif z == "\\":
                flucht = True
            elif z == '"':
                im_string = False
            continue
        if z == '"':
            im_string = True
            raus.append(z)
            continue
        if z in "]}":
            k = len(raus) - 1
            while k >= 0 and raus[k] in " \t\r\n":
                k -= 1
            if k >= 0 and raus[k] == ",":
                del raus[k]
                entfernt += 1
        raus.append(z)
    return "".join(raus), entfernt


def _verzeichnis_json(roh: bytes, woher: str) -> dict:
    """Ein opengeodata-Verzeichnis lesen — auch wenn es kaputt ist.

    Das Verzeichnis des Umgebungslaerms endete am 04.10.2026 so:

            …"timestamp":"2025-12-08T13:34:03"}]
            },
        ]
        }

    Ein Komma vor der schliessenden Klammer. JSON kennt das nicht, und
    json.loads bricht mit "Expecting value" ab — eine Meldung, die nach
    einem Fehler im eigenen Code klingt und keiner ist. Sieben andere
    Verzeichnisse desselben Anbieters waren am selben Tag sauber; es ist
    also ein Fehler dieser einen Abgabe und keine Eigenart des Hauses.

    Repariert wird genau das und sonst nichts. Und nicht still: wer fremde
    Daten zurechtbiegt, sagt es, sonst steht irgendwann eine Auskunft auf
    einer Reparatur, von der niemand weiss.
    """
    text = roh.decode("utf-8")
    try:
        return json.loads(text)
    except json.JSONDecodeError as fehler:
        geflickt, anzahl = _ohne_haengende_kommas(text)
        if not anzahl:
            raise SystemExit(f"{woher}: kein gueltiges JSON — {fehler}")
        try:
            daten = json.loads(geflickt)
        except json.JSONDecodeError as zweiter:
            raise SystemExit(
                f"{woher}: kein gueltiges JSON. Ein haengendes Komma war es "
                f"nicht allein — {zweiter}")
        print(f"  HINWEIS: {woher}\n"
              f"      ist kein gueltiges JSON. {anzahl} haengende(s) Komma "
              f"entfernt und weitergelesen.\n"
              f"      Das ist ein Fehler der Abgabe, nicht des Werkzeugs.")
        return daten


def verzeichnis(produkt: str) -> dict[str, dict]:
    """Dateiverzeichnis des Produkts: Name -> {size, timestamp}."""
    with _oeffnen(VERZEICHNIS[produkt]) as antwort:
        daten = _verzeichnis_json(antwort.read(), VERZEICHNIS[produkt])
    dateien = {}
    for satz in daten.get("datasets", []):
        for f in satz.get("files", []):
            dateien[f["name"]] = f
    return dateien


def passende_dateien(produkt: str, kacheln: list[tuple[int, int]],
                     nur_anzeigen: bool = False) -> list[dict]:
    """Kachelnamen aufloesen. Beim DGM enthaelt der Name das Erfassungsjahr —
    deshalb wird im Verzeichnis gesucht und nicht konstruiert."""
    if nur_anzeigen:
        # Ohne Netz kein Verzeichnis: zeigen, wo gesucht wuerde und wonach.
        print(f"  Verzeichnis: {VERZEICHNIS[produkt]}")
        for e, n in kacheln:
            print(f"    Kachel {e}/{n}: Eintrag mit '_32_{e}_{n}_1_' im Namen")
        return []
    dateien = verzeichnis(produkt)
    raus = []
    for e, n in kacheln:
        marke = f"_32_{e}_{n}_1_"
        treffer = sorted(name for name in dateien if marke in name)
        if not treffer:
            print(f"  Kachel {e}/{n}: im Verzeichnis nicht vorhanden (ausserhalb NRW?)")
            continue
        name = treffer[-1]                       # bei mehreren Jahrgaengen der neueste
        basis = VERZEICHNIS[produkt].rsplit("/", 1)[0]
        raus.append({"produkt": produkt, "name": name, "url": f"{basis}/{name}",
                     "groesse": int(dateien[name].get("size", 0)),
                     "stand": dateien[name].get("timestamp")})
    return raus


def herunterladen(eintrag: dict, ziel: Path, nur_anzeigen: bool,
                  cache: "kachelcache.Cache | None" = None) -> dict | None:
    pfad = ziel / eintrag["name"]
    if nur_anzeigen:
        print(f"  wuerde laden: {eintrag['url']}  "
              + (f"({eintrag['groesse']/1e6:.1f} MB)" if eintrag["groesse"]
                 else "(Groesse laut Verzeichnis)"))
        return None
    aus_cache = False
    if pfad.exists() and pfad.stat().st_size == eintrag["groesse"]:
        print(f"  {eintrag['name']}: liegt schon da")
    elif cache is not None and cache.hole(eintrag["name"], eintrag["groesse"], ziel):
        # Der Unterschied zwischen „liegt schon da" und „aus dem Gebietscache"
        # ist keine Feinheit: das eine heisst, dieser Lauf lief schon einmal,
        # das andere, jemand anders hat dieses Gebiet schon angefragt. Nur das
        # zweite ist der Punkt des Caches, und nur so sieht man, ob er greift.
        print(f"  {eintrag['name']}: aus dem Gebietscache "
              f"({eintrag['groesse']/1e6:.1f} MB nicht geladen)")
        aus_cache = True
    else:
        print(f"  {eintrag['name']}: lade {eintrag['groesse']/1e6:.1f} MB …", flush=True)
        teil = pfad.with_suffix(pfad.suffix + ".teil")
        with _oeffnen(eintrag["url"], 300) as antwort, teil.open("wb") as raus:
            while blockteil := antwort.read(1 << 20):
                raus.write(blockteil)
        teil.replace(pfad)
        if cache is not None:
            cache.lege_ab(pfad)
    return {**eintrag, "datei": eintrag["name"], "sha256": sha256(pfad),
             "aus_cache": aus_cache, "lizenz": LIZENZ,
             "geladen_am": datetime.now(timezone.utc).isoformat(timespec="seconds")}


def irw_datei(jahr: int | None = None) -> dict:
    """Das amtliche Immobilienrichtwert-Shapefile im Verzeichnis finden."""
    return _richtwert_datei(IRW_VERZEICHNIS, "IRW", "immobilienrichtwerte", jahr)


def gmd_datei() -> dict:
    """Das aktuelle Grundstuecksmarktdaten-Archiv im Verzeichnis finden."""
    return _archiv_datei(GMD_VERZEICHNIS, "GMDNRW_CSV.zip", "grundstuecksmarktdaten")


def uesg_datei() -> dict:
    """Das landesweite Ueberschwemmungsgebiets-Archiv im Verzeichnis finden.

    Fuenf Shapefiles in einem Archiv, rund 98 MB. Ein Downloaddienst fuer
    einen Ausschnitt existiert nicht; wer ohne diese Datei auskommen will,
    nimmt den WMS — und bekommt eine `abgeleitete` Auskunft, die morgen eine
    andere sein kann und beim Land eine Spur hinterlaesst, nach welchem Punkt
    gefragt wurde.
    """
    return _archiv_datei(UESG_VERZEICHNIS, "uesg_EPSG25832_Shape.zip", "uesg")


def wsg_datei() -> dict:
    """Trinkwasser- und Heilquellenschutzgebiete, rund 15 MB.

    Datei unter Datenlizenz Deutschland Zero 2.0 (Datensatzseite, 15.11.2026).
    Der Kartendienst hat eigene Bedingungen; gelesen wird nur die Datei.
    """
    return _archiv_datei(WSG_VERZEICHNIS, WSG_ARCHIV, "wsg")


def _vorschau(verzeichnis: str, name: str, produkt: str) -> dict:
    """Was sich ohne Netz ueber eine Datei sagen laesst: Name und Ablage.

    Groesse und Stand stehen im Verzeichnis, und `--nur-anzeigen` fragt
    keines ab. Dann steht hier 0 und nicht eine Zahl aus dem Code: eine
    abgetippte Groesse ist in dem Moment falsch, in dem das Land die Datei
    neu abgibt, und niemand merkt es.
    """
    return {"produkt": produkt, "name": name,
            "url": f"{verzeichnis.rsplit('/', 1)[0]}/{name}",
            "groesse": 0, "stand": None}


def laerm_dateien() -> list[dict]:
    """Die Laermarchive im Verzeichnis des Produkts finden."""
    from .umgebungslaerm import DATEIEN
    dateien = _archiv_dateien(LAERM_VERZEICHNIS)
    return [_archiv_datei(LAERM_VERZEICHNIS, name, f"laerm_{schluessel}",
                          dateien)
            for schluessel, name in DATEIEN.items()]


def hwrm_dateien() -> list[dict]:
    """Die beiden Ueberschwemmungsgrenzen-Archive im Verzeichnis finden.

    Vorher wurde die Adresse gebaut: Basis + Unterordner + Name, mit dem
    Unterordner „HQ100". Den gibt es nicht — die Dateien liegen flach im
    Produktverzeichnis, und der erste echte Datenbezug auf dem Server lief
    in einen 404. Eine gebaute Adresse ist dasselbe wie ein geratener
    Feldname: sie sieht aus wie Wissen und ist eine Annahme. Jetzt kommt
    sie aus dem Verzeichnis, und mit ihr Groesse und Stand.
    """
    from .hochwassergefahr import DATEIEN
    dateien = _archiv_dateien(HWRM_VERZEICHNIS)
    return [_archiv_datei(HWRM_VERZEICHNIS, name, f"hwrm_{szenario}", dateien)
            for szenario, name in DATEIEN.items()]


def bplan_datei() -> dict:
    """Das landesweite Bauleitplan-GeoPackage im Verzeichnis finden."""
    return _archiv_datei(BPLAN_VERZEICHNIS, "bplan_EPSG25832_GeoPackage.zip",
                         "bauleitplaene")


# Bestaende, die an gar nichts haengen: sie gelten fuer ganz NRW. Wer nur die
# holen will, braucht kein Flurstueck — auf einem Server, der noch keine
# einzige Anfrage gesehen hat, ist genau das der erste Schritt.
#
# Diese Liste stand bis zum 27.09.2026 zweimal im Code: einmal als Bedingung
# und einmal als Text in der Fehlermeldung. Beim Hinzufuegen der
# Ueberschwemmungsgebiete habe ich beide vergessen, und der Gruender bekam
# "--flurstueck fehlt" fuer einen landesweiten Bestand. Jetzt gibt es sie
# einmal, und die Meldung wird daraus gebaut.
#
# Zwei Listen, weil es zwei Fragen sind: welche *Bestaende* es gibt, und
# welche *Schalter* ohne Flurstueck durchkommen (die Jahresangaben gehoeren
# dazu, sind aber keine Bestaende).
# Schalter -> Produktschluessel im Manifest. Die beiden heissen nicht ueberall
# gleich (`--ueberschwemmungsgebiete` legt `uesg` ab), und wer das nicht an
# einer Stelle fuehrt, kann nicht sagen, welcher Bestand fehlt.
def _laerm_schluessel() -> tuple[str, ...]:
    """Die Archive des Umgebungslaerms — aus dem Modul, nicht abgetippt."""
    from .umgebungslaerm import DATEIEN
    return tuple(DATEIEN)


def _hwrm_schluessel() -> tuple[str, ...]:
    """Die Szenarien der Gefahrenkarten — aus dem Modul, nicht abgetippt.

    Als das haeufige Hochwasser dazukam, waere eine Liste von Hand hier
    die dritte Stelle gewesen, an der es gefehlt haette.
    """
    from .hochwassergefahr import DATEIEN
    return tuple(DATEIEN)


LANDESWEITE_BESTAENDE = {
    "boris": "boris",
    "immobilienrichtwerte": "immobilienrichtwerte",
    "bauleitplaene": "bauleitplaene",
    "grundstuecksmarktdaten": "grundstuecksmarktdaten",
    "ueberschwemmungsgebiete": "uesg",
    # Seit 15.11.2026 gefuehrt (Entscheid des Gruenders: alle vier Dienste live;
    # Datensatzseite nennt Zero 2.0). Nur die Datei, nie der Kartendienst.
    "wasserschutzgebiete": "wsg",
    # Zwei Archive, also zwei Schluessel. Mit einem gemeinsamen Schluessel
    # "hwrm" hat der zweite Beleg den ersten ueberschrieben: auf dem Server
    # stand am 04.10.2026 nur der SHA-256 von HQextrem im Manifest.
    # 15.11.2026 kurz nach NUR_AUF_ANFORDERUNG verschoben (Beleg Nr. 8: Lizenz
    # „nicht belegt“) und vom Server geloescht; am selben Tag zurueck, weil die
    # Datensatzseite bei OpenGeodata.NRW Zero 2.0 nennt (gelesen von Chat 08)
    # und der Gruender alles behalten will.
    "hochwassergefahrenkarten": tuple(
        f"hwrm_{k}" for k in _hwrm_schluessel()),
    # Stand bis zum 04.10.2026 unter NUR_AUF_ANFORDERUNG, weil es keinen
    # Leser gab: 645 MB auf einen Server zu ziehen, die niemand liest, waere
    # Unfug gewesen. Jetzt gibt es einen — und solange der Bestand fehlt,
    # laeuft Schritt 3f in den 32 Kreisen ueber den Kartendienst und traegt
    # dort `abgeleitet`, obwohl `amtlich` zu haben waere.
    "umgebungslaerm": tuple(f"laerm_{k}" for k in _laerm_schluessel()),
}
# Bewusst NICHT in LANDESWEITE_BESTAENDE: Bestaende, deren Lizenz nicht
# belegt ist. Sie lassen sich von Hand holen (zum Pruefen), wandern aber nicht
# ueber `--fehlende` (daten-holen.sh) automatisch auf einen oeffentlich
# erreichbaren Dienst. Sie brauchen kein Flurstueck (LANDESWEIT) und bleiben
# gefuehrte Produkte (`gefuehrte_produkte`), sonst nennte der Stand ihre
# Manifesteintraege verwaist. Gleiche Form wie LANDESWEITE_BESTAENDE:
# Schalter -> Produktschluessel.
NUR_AUF_ANFORDERUNG: dict = {
    # Seit 15.11.2026 leer: die Wasserschutzgebiete werden gefuehrt. Die Tafel
    # bleibt, damit ein Bestand mit offener Lizenz wieder hierher kann, ohne
    # dass `--fehlende` ihn auf den Dienst traegt.
}
LANDESWEIT = (tuple(LANDESWEITE_BESTAENDE) + tuple(NUR_AUF_ANFORDERUNG)
              + ("boris_jahr", "irw_jahr"))


def gefuehrte_produkte() -> set[str]:
    """Alle Produktschluessel, die holen.py fuehrt — automatisch oder auf Zuruf.

    Stand zweimal von Hand (main und Pruefung): die Tafel plus ein
    angehaengtes "wsg". Jetzt eine Stelle.
    """
    return {p for tafel in (LANDESWEITE_BESTAENDE, NUR_AUF_ANFORDERUNG)
            for w in tafel.values() for p in produktschluessel(w)}


def entferne_bestand(ordner: Path, schalter: str) -> list[str]:
    """Einen Bestand, der nur auf Zuruf gefuehrt wird, loeschen: Dateien und Belege.

    Nur fuer NUR_AUF_ANFORDERUNG — ein automatisch gefuehrter Bestand kaeme
    mit dem naechsten `--fehlende` zurueck. Geloescht wird der Ordner, in dem
    die Shapefiles der Manifesteintraege liegen, und nur innerhalb von
    `ordner`; danach die Eintraege. Ein Manifest, das einen Stand fuer
    Dateien behauptet, die es nicht mehr gibt, waere eine stille
    Falschaussage. Zurueck: die entfernten Produktschluessel.
    """
    import shutil
    if schalter not in NUR_AUF_ANFORDERUNG:
        raise SystemExit(f"--entferne gilt nur fuer Bestaende auf Zuruf: "
                         f"{', '.join(NUR_AUF_ANFORDERUNG)}")
    ordner = Path(ordner).resolve()
    schluessel = produktschluessel(NUR_AUF_ANFORDERUNG[schalter])
    eintraege = manifest_modul.lesen(ordner).get("bestaende") or {}
    for p in schluessel:
        shp = (eintraege.get(p) or {}).get("shapefile")
        if not shp:
            continue
        sitz = Path(shp).resolve().parent
        if sitz != ordner and ordner in sitz.parents and sitz.exists():
            shutil.rmtree(sitz)
    return manifest_modul.entferne(ordner, schluessel)


def landesweit_ziel(args) -> Path:
    """Wohin die landesweiten Bestaende gehoeren.

    Stand viermal wortgleich im Code, und `--fehlende` hat prompt den
    falschen genommen (`args.ziel`, das Arbeitsverzeichnis fuer Kacheln) —
    und dann jeden Bestand als fehlend gemeldet, waehrend er danebenlag.
    """
    if getattr(args, "boris_ziel", None):
        return Path(args.boris_ziel)
    return Path(__file__).resolve().parents[2] / "daten"


def fehlende_bestaende(ordner: Path) -> list[str]:
    """Welche landesweiten Bestaende hier nicht liegen — als Schalternamen.

    Die Frage, die `--pruefe-stand` bisher nicht beantwortet hat. Es zeigte,
    was da ist; dass etwas **fehlt**, sah man nur daran, dass es nicht
    dastand. Auf einem Server merkt das niemand, und der Dienst sagt dann zu
    jeder Anfrage "nicht geprueft".

    Vorhanden heisst: ein Eintrag im Manifest **und** seine Datei (`shapefile`)
    liegt noch da (#197). Am 15.11.2026 war `daten/wsg` beim Aussetzen
    umbenannt worden, der Eintrag blieb, und `--fehlende` holte nichts — der
    Dienst sagte „nicht geprueft“, obwohl der Bestand haette laufen sollen.
    Ein Eintrag ohne Dateiangabe gilt als fehlend: Das kostet hoechstens ein
    erneutes Herunterladen.
    """
    eintraege = manifest_modul.lesen(Path(ordner)).get("bestaende") or {}

    def liegt_da(produkt: str) -> bool:
        datei = (eintraege.get(produkt) or {}).get("shapefile")
        return bool(datei) and Path(datei).exists()

    return [schalter for schalter, produkt in LANDESWEITE_BESTAENDE.items()
            if not all(liegt_da(p) for p in produktschluessel(produkt))]


def produktschluessel(wert) -> tuple[str, ...]:
    """Ein Bestand kann aus mehreren Dateien bestehen — dann aus mehreren
    Belegen. Ein String bleibt ein Schluessel, ein Tupel sind mehrere."""
    return (wert,) if isinstance(wert, str) else tuple(wert)


def landesweit_gewaehlt(args) -> bool:
    return any(getattr(args, n, None) for n in LANDESWEIT)


def _archiv_dateien(verzeichnis: str) -> dict[str, dict]:
    """Das Verzeichnis einmal holen: Name -> Eintrag.

    `laerm_dateien()` rief `_archiv_datei` dreimal und holte das
    Verzeichnis dreimal — und weil dieses eine kaputt ist, stand der
    Hinweis darauf dreimal untereinander. Eine Meldung, die sich
    wiederholt, wird ueberlesen.
    """
    with _oeffnen(verzeichnis) as antwort:
        daten = _verzeichnis_json(antwort.read(), verzeichnis)
    return {f["name"]: f for satz in daten.get("datasets", [])
            for f in satz.get("files", [])}


def _archiv_datei(verzeichnis: str, gesucht: str, produkt: str,
                  dateien: dict | None = None) -> dict:
    """Ein benanntes Archiv aus einem opengeodata-Verzeichnis heraussuchen."""
    dateien = _archiv_dateien(verzeichnis) if dateien is None else dateien
    if gesucht not in dateien:
        raise SystemExit(
            f"{gesucht} steht nicht im Verzeichnis. Angeboten werden: "
            + ", ".join(sorted(n for n in dateien if n.endswith(".zip"))))
    basis = verzeichnis.rsplit("/", 1)[0]
    return {"produkt": produkt, "name": gesucht, "url": f"{basis}/{gesucht}",
            "groesse": int(dateien[gesucht].get("size", 0)),
            "stand": dateien[gesucht].get("timestamp")}


def auspacken(zip_pfad: Path, ziel: Path, endung: str) -> Path | None:
    """Eine Datei mit dieser Endung samt Beiwerk aus dem Archiv holen."""
    import zipfile

    with zipfile.ZipFile(zip_pfad) as archiv:
        treffer = [n for n in archiv.namelist() if n.lower().endswith(endung)]
        if not treffer:
            raise SystemExit(f"{zip_pfad.name}: kein {endung} im Archiv — "
                             f"enthalten sind: {', '.join(archiv.namelist()[:8])} …")
        if len(treffer) > 1:
            print(f"  {len(treffer)} Dateien {endung} im Archiv, entpacke alle")
        stamm = {n.rsplit(".", 1)[0] for n in treffer}
        for name in archiv.namelist():
            if name.rsplit(".", 1)[0] in stamm:
                archiv.extract(name, ziel)
        erstes = ziel / treffer[0]
        print(f"  entpackt: {erstes}")
        return erstes


def _richtwert_datei(verzeichnis: str, stamm: str, produkt: str,
                     jahr: int | None) -> dict:
    """Ein Richtwert-Archiv aus dem opengeodata-Verzeichnis heraussuchen."""
    with _oeffnen(verzeichnis) as antwort:
        daten = _verzeichnis_json(antwort.read(), verzeichnis)
    dateien = {f["name"]: f for satz in daten.get("datasets", [])
               for f in satz.get("files", [])}
    gesucht = (f"{stamm}_{jahr}_EPSG25832_Shape.zip" if jahr
               else f"{stamm}_EPSG25832_Shape.zip")
    if gesucht not in dateien:
        raise SystemExit(
            f"{gesucht} steht nicht im Verzeichnis. Angeboten werden: "
            + ", ".join(sorted(n for n in dateien if n.endswith(".zip"))))
    basis = verzeichnis.rsplit("/", 1)[0]
    return {"produkt": produkt, "name": gesucht, "url": f"{basis}/{gesucht}",
            "groesse": int(dateien[gesucht].get("size", 0)),
            "stand": dateien[gesucht].get("timestamp")}


def boris_datei(jahr: int | None = None) -> dict:
    """Das amtliche Bodenrichtwert-Shapefile im Verzeichnis finden.

    Landesweit eine Datei, rund 220 MB gepackt — ein einmaliger Download, danach
    ist jede Punktabfrage lokal und ohne Netz. Es gibt keinen Downloaddienst für
    einen Ausschnitt; wer den Bodenrichtwert ohne diese Datei will, nimmt die
    WMS-Auskunft, und die ist nur `abgeleitet` (siehe bodenrichtwert.py).
    """
    with _oeffnen(BORIS_VERZEICHNIS) as antwort:
        daten = _verzeichnis_json(antwort.read(), BORIS_VERZEICHNIS)
    dateien = {f["name"]: f for satz in daten.get("datasets", [])
               for f in satz.get("files", [])}
    gesucht = f"BRW_{jahr}_EPSG25832_Shape.zip" if jahr else "BRW_EPSG25832_Shape.zip"
    if gesucht not in dateien:
        raise SystemExit(
            f"{gesucht} steht nicht im Verzeichnis. Angeboten werden: "
            + ", ".join(sorted(n for n in dateien if n.endswith(".zip"))))
    basis = BORIS_VERZEICHNIS.rsplit("/", 1)[0]
    return {"produkt": "boris", "name": gesucht, "url": f"{basis}/{gesucht}",
            "groesse": int(dateien[gesucht].get("size", 0)),
            "stand": dateien[gesucht].get("timestamp")}


def boris_auspacken(zip_pfad: Path, ziel: Path) -> Path | None:
    """Das Shapefile aus dem Archiv holen — punktweise lesbar erst entpackt."""
    return auspacken(zip_pfad, ziel, ".shp")


# --------------------------------------------------------------------------
# ALKIS über WFS
# --------------------------------------------------------------------------
def _lokal(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def wfs_geojson(typ: str, bbox: tuple[float, float, float, float],
                nur_anzeigen: bool) -> dict | None:
    frage = {
        "service": "WFS", "version": "2.0.0", "request": "GetFeature",
        "typeNames": WFS_TYPEN[typ], "srsName": "EPSG:25832",
        "bbox": ",".join(f"{v:.2f}" for v in bbox) + ",EPSG:25832",
        "count": "2000",
    }
    url = WFS + "?" + urllib.parse.urlencode(frage)
    if nur_anzeigen:
        print(f"  wuerde abfragen: {url}")
        return None
    print(f"  ALKIS {typ} ({WFS_TYPEN[typ]}) …", flush=True)
    with _oeffnen(url, 120) as antwort:
        rohdaten = antwort.read()
    baum = ElementTree.fromstring(rohdaten)
    merkmale = []
    for element in baum.iter():
        if _lokal(element.tag) != "member":
            continue
        for objekt in element:
            eigenschaften, ringe = {}, []
            for kind in objekt.iter():
                name = _lokal(kind.tag)
                if name in ("posList", "coordinates") and kind.text:
                    werte = [float(w) for w in kind.text.split()]
                    ringe.append([[werte[i], werte[i + 1]] for i in range(0, len(werte) - 1, 2)])
                elif kind.text and kind.text.strip() and len(list(kind)) == 0:
                    eigenschaften[name] = kind.text.strip()
            if not ringe:
                continue
            aussen = max(ringe, key=len)
            if aussen[0] != aussen[-1]:
                aussen = aussen + [aussen[0]]
            merkmale.append({"type": "Feature", "properties": eigenschaften,
                             "geometry": {"type": "Polygon", "coordinates": [aussen]}})
    print(f"    {len(merkmale)} Objekte")
    return {"type": "FeatureCollection",
            "crs": {"type": "name", "properties": {"name": "urn:ogc:def:crs:EPSG::25832"}},
            "quelle": {"dienst": WFS, "typ": WFS_TYPEN[typ], "abfrage": url,
                       "lizenz": LIZENZ,
                       "abgefragt_am": datetime.now(timezone.utc).isoformat(timespec="seconds")},
            "features": merkmale}


# --------------------------------------------------------------------------
def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--flurstueck",
                   help="GeoJSON-DATEI der Grundstuecksgrenze (EPSG:25832), kein "
                        "Flurstueckskennzeichen — sie entsteht mit adresse.py aus einer "
                        "Adresse oder aus Gemarkung, Flur und Nummer (#103)")
    p.add_argument("--ziel", default=".", help="Ablageordner")
    p.add_argument("--umkreis", type=float, default=250.0,
                   help="Umkreis in Meter, bestimmt die noetigen Kacheln und die WFS-Box")
    p.add_argument("--cache", metavar="ORDNER",
                   help="Gebietscache fuer LoD2- und DGM-Kacheln. Dieselbe Kachel "
                        "wird nicht zweimal geladen — bei mehreren Laeufen in einer "
                        "Gegend ist das der Unterschied zwischen Minuten und Sekunden")
    p.add_argument("--cache-budget", type=float, metavar="MB",
                   default=kachelcache.BUDGET_MB,
                   help=f"Plattenbudget des Gebietscaches (Standard "
                        f"{kachelcache.BUDGET_MB:.0f} MB). Ist es voll, fallen die am "
                        f"laengsten ungenutzten Kacheln heraus")
    p.add_argument("--ohne-dgm", action="store_true")
    p.add_argument("--ohne-alkis", action="store_true")
    p.add_argument("--boris", action="store_true",
                   help="amtliche Bodenrichtwerte mitladen (landesweit, ~220 MB, einmalig)")
    p.add_argument("--boris-ziel", metavar="ORDNER",
                   help="wohin die landesweiten Bodenrichtwerte gehoeren "
                        "(Standard: gemeinsamer Ordner 'daten' neben den Repos)")
    p.add_argument("--boris-jahr", type=int, metavar="JAHR",
                   help="Jahrgang statt des aktuellen Stands (ab 2011)")
    p.add_argument("--immobilienrichtwerte", action="store_true",
                   help="amtliche Immobilienrichtwerte mitladen (landesweit, ~92 MB, "
                        "einmalig) — der Erloeskennwert je m2 Wohnflaeche")
    p.add_argument("--irw-jahr", type=int, metavar="JAHR",
                   help="Jahrgang der Immobilienrichtwerte statt des aktuellen Stands")
    p.add_argument("--fehlende", action="store_true",
                   help="nur die landesweiten Bestaende holen, die noch "
                        "fehlen — billig und beliebig oft wiederholbar")
    p.add_argument("--alle-landesweiten", action="store_true",
                   dest="alle_landesweiten",
                   help="jeden landesweiten Bestand holen — das, was eine "
                        "frische Maschine braucht")
    p.add_argument("--hochwassergefahrenkarten", action="store_true",
                   help="Ueberschwemmungsgrenzen HQhaeufig, HQ100 und HQextrem laden "
                        "(zusammen rund 500 MB)")
    p.add_argument("--entferne", metavar="SCHALTER",
                   help="einen Bestand auf Zuruf loeschen, Dateien und Manifest "
                        "(z. B. wasserschutzgebiete), und enden")
    p.add_argument("--umgebungslaerm", action="store_true",
                   help="Strassen- und Schienenlaerm Runde 4 laden "
                        "(rund 645 MB; Industrie und Flug sind nicht dabei)")
    p.add_argument("--wasserschutzgebiete", action="store_true",
                   help="Trinkwasser- und Heilquellenschutzgebiete laden "
                        "(rund 15 MB)")
    p.add_argument("--ueberschwemmungsgebiete", action="store_true",
                   help="landesweite Ueberschwemmungsgebiete laden (rund 98 MB)")
    p.add_argument("--bauleitplaene", action="store_true",
                   help="landesweite Bauleitplaene als GeoPackage mitladen "
                        "(~196 MB, einmalig) — welcher Plan gilt und wo er steht")
    p.add_argument("--grundstuecksmarktdaten", action="store_true",
                   help="Grundstuecksmarktdaten NRW laden (rund 200 KB): "
                        "Liegenschaftszinssaetze, Mieten, Bewirtschaftungskosten, "
                        "Neubaupreise und Baulandpreise je Gemeinde")
    p.add_argument("--pruefe-stand", action="store_true",
                   help="zeigen, welche amtlichen Bestaende hier liegen und wie alt "
                        "sie sind — und beenden")
    p.add_argument("--nur-anzeigen", action="store_true",
                   help="nur zeigen, was geladen wuerde — nichts schreiben")
    args = p.parse_args(argv)

    if args.entferne:
        ordner = landesweit_ziel(args)
        weg = entferne_bestand(ordner, args.entferne.replace("-", "_"))
        print(f"Entfernt: {', '.join(weg) if weg else 'nichts (kein Eintrag)'}")
        offen = [p for p in produktschluessel(NUR_AUF_ANFORDERUNG[args.entferne.replace('-', '_')])
                 if p in (manifest_modul.lesen(ordner).get("bestaende") or {})]
        return 1 if offen else 0

    if args.pruefe_stand:
        ordner = landesweit_ziel(args)
        # Welche Produkte gefuehrt werden, weiss holen.py — nicht das
        # Manifest. Es bekommt die Liste, damit es Eintraege benennen kann,
        # die zu keinem Bestand mehr gehoeren.
        print(manifest_modul.bericht(ordner, gefuehrte_produkte()))
        # Was da ist, stand schon im Bericht. Was **fehlt**, stand nirgends —
        # und das ist die Frage, mit der jemand hier nachsieht.
        offen = fehlende_bestaende(ordner)
        if offen:
            print("\n  Diese landesweiten Bestaende fehlen:")
            for n in offen:
                print(f"    --{n.replace('_', '-')}")
            print("\n  Nachholen mit: holen.py --fehlende")
        else:
            print("\n  Alle landesweiten Bestaende liegen vor.")
        return 0

    # Zwei Sorten Daten, zwei Bedingungen. Kacheln und ALKIS haengen an einem
    # Gebiet — ohne Flurstueck gibt es keines. Die landesweiten Archive
    # (LANDESWEITE_BESTAENDE) haengen an gar nichts: sie gelten fuer NRW. Auf einem Server, der noch keine einzige
    # Anfrage gesehen hat, ist genau das der erste Schritt — und ein Flurstueck
    # dafuer zu erfinden waere Unfug.
    # Ein Sammelschalter, damit die Liste der Bestaende nicht ein viertes Mal
    # irgendwo von Hand steht — in daten-holen.sh auf dem Server stand sie
    # schon, und die Ueberschwemmungsgebiete fehlten dort.
    if getattr(args, "alle_landesweiten", False):
        for n in LANDESWEITE_BESTAENDE:
            setattr(args, n, True)
    if getattr(args, "fehlende", False):
        offen = fehlende_bestaende(landesweit_ziel(args))
        for n in offen:
            setattr(args, n, True)
        if not offen:
            print("Alle landesweiten Bestaende liegen vor. Nichts zu holen.")
            return 0
        print("Es fehlen: " + ", ".join("--" + n.replace("_", "-")
                                        for n in offen))

    if not args.flurstueck and not landesweit_gewaehlt(args):
        raise SystemExit(
            "--flurstueck fehlt. Ohne Flurstueck gibt es kein Gebiet, fuer das "
            "geladen werden koennte.\n  Landesweite Bestaende gehen auch ohne: "
            + ", ".join("--" + n.replace("_", "-") for n in LANDESWEIT)
            + "\n  Nur nachsehen, was da ist: holen.py --pruefe-stand")

    # `--ziel` ist der Ablageort fuer die **Kacheln** eines Gebiets. Ein Lauf
    # ohne Flurstueck holt keine, und dann hat dieses Verzeichnis hier nichts
    # zu suchen — es wurde trotzdem angelegt. Auf dem Server lief der Dienst-
    # nutzer damit gegen "PermissionError: '.'": er stand in einem Verzeichnis,
    # in dem er nicht schreiben darf, fuer einen Ordner, den niemand braucht.
    ziel = Path(args.ziel)
    if args.flurstueck:
        ziel.mkdir(parents=True, exist_ok=True)
    kacheln, bbox = [], None
    if args.flurstueck:
        ring, kennung = lies_flurstueck(Path(args.flurstueck))
        kacheln = kacheln_fuer(ring, args.umkreis)
        bbox = (min(p[0] for p in ring) - args.umkreis,
                min(p[1] for p in ring) - args.umkreis,
                max(p[0] for p in ring) + args.umkreis,
                max(p[1] for p in ring) + args.umkreis)
        print(f"Flurstueck {kennung} · Umkreis {args.umkreis:.0f} m")
        print(f"  benoetigte 1-km-Kacheln: {', '.join(f'{e}/{n}' for e, n in kacheln)}")
        print(f"  WFS-Box: {bbox[0]:.0f} {bbox[1]:.0f} {bbox[2]:.0f} {bbox[3]:.0f}\n")
    else:
        print("Kein Flurstueck angegeben — nur die landesweiten Bestaende.\n")

    # Der Cache gilt fuer Kacheln, nicht fuer alles, was geladen wird. Die
    # landesweiten Archive (BORIS, IRW, Bauleitplaene) liegen ohnehin nur
    # einmal neben den Repos; die ALKIS-Abfragen bleiben bewusst draussen,
    # weil ihr Schluessel die Bounding Box des Flurstuecks waere — siehe
    # kachelcache.py.
    cache = (kachelcache.Cache(args.cache, args.cache_budget)
             if args.cache and not args.nur_anzeigen else None)

    belege = []
    if kacheln:
        print("LoD2 (3D-Gebaeudemodell, CityGML):")
        for eintrag in passende_dateien("lod2", kacheln, args.nur_anzeigen):
            beleg = herunterladen(eintrag, ziel, args.nur_anzeigen, cache)
            if beleg: belege.append(beleg)

        if not args.ohne_dgm:
            print("\nDGM1 (Gelaendemodell, GeoTIFF):")
            for eintrag in passende_dateien("dgm1", kacheln, args.nur_anzeigen):
                beleg = herunterladen(eintrag, ziel, args.nur_anzeigen, cache)
                if beleg: belege.append(beleg)

        if cache is not None:
            raus = cache.aufraeumen()
            if raus:
                print(f"  Gebietscache: {len(raus)} Kachel(n) ueber Budget, geloescht")
            print(f"  {cache.bericht()}")

    if bbox and not args.ohne_alkis:
        print("\nALKIS (Web Feature Service):")
        for typ, datei in (("flurstuecke", "nachbar-flurstuecke.geojson"),
                           ("gebaeude", "alkis-gebaeude.geojson"),
                           ("nutzung", "alkis-nutzung.geojson")):
            sammlung = wfs_geojson(typ, bbox, args.nur_anzeigen)
            if sammlung is None: continue
            pfad = ziel / datei
            pfad.write_text(json.dumps(sammlung, indent=1, ensure_ascii=False))
            belege.append({"produkt": f"alkis_{typ}", "datei": datei,
                           "url": sammlung["quelle"]["abfrage"], "lizenz": LIZENZ,
                           "sha256": sha256(pfad), "objekte": len(sammlung["features"]),
                           "geladen_am": sammlung["quelle"]["abgefragt_am"]})

    if args.boris or args.boris_jahr:
        # Die Datei gilt fuer ganz NRW, nicht fuer dieses Projekt. Sie gehoert
        # deshalb nicht in den Projektordner, sondern einmal neben die Repos —
        # sonst laedt jedes weitere Projekt dieselben 223 MB erneut.
        boris_ziel = landesweit_ziel(args)
        if not args.nur_anzeigen:   # Anzeigen legt nichts an (#214)
            boris_ziel.mkdir(parents=True, exist_ok=True)
        print(f"\nBORIS (Bodenrichtwerte, landesweites Shapefile) -> {boris_ziel}:")
        eintrag = (boris_datei(args.boris_jahr) if not args.nur_anzeigen
                   else {"produkt": "boris", "name": "BRW_EPSG25832_Shape.zip",
                         "url": BORIS_VERZEICHNIS.rsplit("/", 1)[0]
                                + "/BRW_EPSG25832_Shape.zip", "groesse": 223_000_000,
                         "stand": None})
        beleg = herunterladen(eintrag, boris_ziel, args.nur_anzeigen)
        if beleg:
            shp = boris_auspacken(boris_ziel / eintrag["name"], boris_ziel)
            beleg["shapefile"] = str(shp) if shp else None
            beleg["ablage"] = str(boris_ziel)
            belege.append(beleg)
            manifest_modul.fortschreiben(boris_ziel, beleg, shp)
            print(f"  Abfragen mit: python3 bodenrichtwert.py --kontext kontext.json \\\n"
                  f"      --shape {shp} --geschosse <n>")

    if args.immobilienrichtwerte or args.irw_jahr:
        # Gilt wie BORIS fuer ganz NRW und gehoert deshalb neben die Repos,
        # nicht in den Projektordner.
        irw_ziel = landesweit_ziel(args)
        if not args.nur_anzeigen:   # Anzeigen legt nichts an (#214)
            irw_ziel.mkdir(parents=True, exist_ok=True)
        print(f"\nIRW (Immobilienrichtwerte, landesweites Shapefile) -> {irw_ziel}:")
        eintrag = (irw_datei(args.irw_jahr) if not args.nur_anzeigen
                   else {"produkt": "immobilienrichtwerte",
                         "name": "IRW_EPSG25832_Shape.zip",
                         "url": IRW_VERZEICHNIS.rsplit("/", 1)[0]
                                + "/IRW_EPSG25832_Shape.zip", "groesse": 92_000_000,
                         "stand": None})
        beleg = herunterladen(eintrag, irw_ziel, args.nur_anzeigen)
        if beleg:
            shp = boris_auspacken(irw_ziel / eintrag["name"], irw_ziel)
            beleg["shapefile"] = str(shp) if shp else None
            beleg["ablage"] = str(irw_ziel)
            belege.append(beleg)
            manifest_modul.fortschreiben(irw_ziel, beleg, shp)
            print(f"  Abfragen mit: python3 immobilienrichtwert.py "
                  f"--kontext kontext.json \\\n      --shape {shp} --teilmarkt <n>")

    if args.grundstuecksmarktdaten:
        gmd_ziel = landesweit_ziel(args)
        if not args.nur_anzeigen:   # Anzeigen legt nichts an (#214)
            gmd_ziel.mkdir(parents=True, exist_ok=True)
        print(f"\nGrundstuecksmarktdaten NRW (CSV, landesweit) -> {gmd_ziel}:")
        eintrag = (gmd_datei() if not args.nur_anzeigen
                   else {"produkt": "grundstuecksmarktdaten",
                         "name": "GMDNRW_CSV.zip",
                         "url": GMD_VERZEICHNIS.rsplit("/", 1)[0] + "/GMDNRW_CSV.zip",
                         "groesse": 208_465, "stand": None})
        beleg = herunterladen(eintrag, gmd_ziel, args.nur_anzeigen)
        if beleg:
            # Sieben Dateien, nicht eine: hier wird das ganze Archiv gebraucht,
            # nicht ein Shapefile daraus.
            import zipfile
            with zipfile.ZipFile(gmd_ziel / eintrag["name"]) as archiv:
                namen = [n for n in archiv.namelist() if n.lower().endswith(".csv")]
                archiv.extractall(gmd_ziel, members=namen)
            beleg["dateien"] = namen
            beleg["ablage"] = str(gmd_ziel)
            belege.append(beleg)
            manifest_modul.fortschreiben(gmd_ziel, beleg, gmd_ziel / "schluessel.csv")
            print(f"  {len(namen)} CSV-Dateien entpackt")
            print(f"  Abfragen mit: python3 grundstuecksmarktdaten.py "
                  f"--daten {gmd_ziel} \\\n      --grundstueck grundstueck.geojson")

    if args.hochwassergefahrenkarten:
        import sitecontext.hochwassergefahr as hwg
        hw_ziel = landesweit_ziel(args) / "hwrm"
        if not args.nur_anzeigen:   # Anzeigen legt nichts an (#214)
            hw_ziel.mkdir(parents=True, exist_ok=True)
        print(f"\nHochwassergefahrenkarten NRW, {len(hwg.DATEIEN)} Szenarien "
              f"nach § 74 Absatz 2 WHG -> {hw_ziel}:")
        print("  Nur die Ueberschwemmungsgrenzen — die Flaechennutzungs-")
        print("  karten beantworten eine andere Frage. Wie gross sie sind,")
        print("  sagt das Verzeichnis des Produkts, nicht dieser Code.")
        eintraege = ([_vorschau(HWRM_VERZEICHNIS, n, f"hwrm_{sz}")
                      for sz, n in hwg.DATEIEN.items()]
                     if args.nur_anzeigen else hwrm_dateien())
        for eintrag in eintraege:
            name = eintrag["name"]
            beleg = herunterladen(eintrag, hw_ziel, args.nur_anzeigen)
            if beleg:
                erstes = auspacken(hw_ziel / name, hw_ziel, ".shp")
                beleg["shapefile"] = str(erstes) if erstes else None
                beleg["ablage"] = str(hw_ziel)
                belege.append(beleg)
                manifest_modul.fortschreiben(hw_ziel.parent, beleg, erstes)
        if not args.nur_anzeigen:
            print(f"  Zuordnung pruefen: python3 hochwassergefahr.py "
                  f"--felder {hw_ziel}")

    if args.umgebungslaerm:
        import sitecontext.umgebungslaerm as lrm
        l_ziel = landesweit_ziel(args) / "laerm"
        if not args.nur_anzeigen:   # Anzeigen legt nichts an (#214)
            l_ziel.mkdir(parents=True, exist_ok=True)
        print(f"\nUmgebungslaerm NRW, Runde 4 (2022) -> {l_ziel}:")
        print("  Nur Strasse und Schiene — Industrie- und Fluglaerm fuehrt")
        print("  die Abgabe nicht, und die Schiene ist nicht nach Bund und")
        print("  sonstigen Strecken getrennt. Vier der zehn Ebenen des")
        print("  Kartendienstes gibt es hier also nicht.")
        eintraege = ([_vorschau(LAERM_VERZEICHNIS, n, f"laerm_{k}")
                      for k, n in lrm.DATEIEN.items()]
                     if args.nur_anzeigen else laerm_dateien())
        for eintrag in eintraege:
            beleg = herunterladen(eintrag, l_ziel, args.nur_anzeigen)
            if beleg:
                erstes = auspacken(l_ziel / eintrag["name"], l_ziel, ".shp")
                beleg["shapefile"] = str(erstes) if erstes else None
                beleg["ablage"] = str(l_ziel)
                # Lärmkarten: Namensnennung „Land NRW“, nicht Zero (13.11.2026).
                from .umgebungslaerm import LIZENZ as LIZENZ_LAERM
                beleg["lizenz"] = LIZENZ_LAERM
                belege.append(beleg)
                manifest_modul.fortschreiben(l_ziel.parent, beleg, erstes)
        if not args.nur_anzeigen:
            print(f"  Was wirklich darin steht, zeigt: python3 "
                  f"umgebungslaerm.py --felder {l_ziel}")

    if args.wasserschutzgebiete:
        wsg_ziel = landesweit_ziel(args) / "wsg"
        if not args.nur_anzeigen:   # Anzeigen legt nichts an (#214)
            wsg_ziel.mkdir(parents=True, exist_ok=True)
        print(f"\nWasserschutzgebiete NRW -> {wsg_ziel}:")
        eintrag = (wsg_datei() if not args.nur_anzeigen
                   else _vorschau(WSG_VERZEICHNIS, WSG_ARCHIV, "wsg"))
        beleg = herunterladen(eintrag, wsg_ziel, args.nur_anzeigen)
        if beleg:
            erstes = auspacken(wsg_ziel / eintrag["name"], wsg_ziel, ".shp")
            beleg["shapefile"] = str(erstes) if erstes else None
            beleg["ablage"] = str(wsg_ziel)
            from .wasserschutzgebiet import LIZENZ as LIZENZ_WSG
            beleg["lizenz"] = LIZENZ_WSG
            belege.append(beleg)
            manifest_modul.fortschreiben(wsg_ziel.parent, beleg, erstes)
            print(f"  Felder pruefen: python3 wasserschutzgebiet.py "
                  f"--felder {wsg_ziel}")
            print(f"  Abfragen mit:   python3 wasserschutzgebiet.py "
                  f"--kontext kontext.json \\\n      --ordner {wsg_ziel}")

    if args.ueberschwemmungsgebiete:
        ue_ziel = landesweit_ziel(args)
        ue_ziel = ue_ziel / "uesg"
        if not args.nur_anzeigen:   # Anzeigen legt nichts an (#214)
            ue_ziel.mkdir(parents=True, exist_ok=True)
        print(f"\nUeberschwemmungsgebiete NRW (landesweit, 4 Shapefiles) -> {ue_ziel}:")
        eintrag = (uesg_datei() if not args.nur_anzeigen
                   else {"produkt": "uesg", "name": "uesg_EPSG25832_Shape.zip",
                         "url": UESG_VERZEICHNIS.rsplit("/", 1)[0]
                                + "/uesg_EPSG25832_Shape.zip",
                         "groesse": 98_000_000, "stand": None})
        beleg = herunterladen(eintrag, ue_ziel, args.nur_anzeigen)
        if beleg:
            # Hier wird nicht *ein* Shapefile gebraucht, sondern alle: die
            # Rechtsfolge haengt daran, in welcher Ebene der Punkt liegt, und
            # eine fehlende Ebene ist keine Ebene ohne Treffer.
            erstes = auspacken(ue_ziel / eintrag["name"], ue_ziel, ".shp")
            beleg["shapefile"] = str(erstes) if erstes else None
            beleg["ablage"] = str(ue_ziel)
            belege.append(beleg)
            # Das Manifest gehoert zu den anderen Bestaenden, auch wenn die
            # Dateien in einem Unterordner liegen: ein Bestand, der seinen
            # Stand woanders fuehrt, taucht im Standbericht nie auf.
            manifest_modul.fortschreiben(ue_ziel.parent, beleg, erstes)
            print(f"  Ebenen pruefen: python3 -m sitecontext.ueberschwemmungsgebiet "
                  f"--ordner {ue_ziel} \\\n      --punkt 356900,5643800")
            print(f"  Abfragen mit:   python3 -m sitecontext.ueberschwemmungsgebiet "
                  f"--kontext kontext.json \\\n      --ordner {ue_ziel}")

    if args.bauleitplaene:
        bp_ziel = landesweit_ziel(args)
        if not args.nur_anzeigen:   # Anzeigen legt nichts an (#214)
            bp_ziel.mkdir(parents=True, exist_ok=True)
        print(f"\nBauleitplaene (landesweites GeoPackage) -> {bp_ziel}:")
        eintrag = (bplan_datei() if not args.nur_anzeigen
                   else {"produkt": "bauleitplaene",
                         "name": "bplan_EPSG25832_GeoPackage.zip",
                         "url": BPLAN_VERZEICHNIS.rsplit("/", 1)[0]
                                + "/bplan_EPSG25832_GeoPackage.zip",
                         "groesse": 196_000_000, "stand": None})
        beleg = herunterladen(eintrag, bp_ziel, args.nur_anzeigen)
        if beleg:
            gpkg = auspacken(bp_ziel / eintrag["name"], bp_ziel, ".gpkg")
            beleg["shapefile"] = str(gpkg) if gpkg else None
            beleg["ablage"] = str(bp_ziel)
            # Nicht die Geobasis-Lizenz: für die Bauleitpläne ist sie nicht
            # geklärt (#142). Bis 13.11.2026 stand hier wie überall Zero.
            from .bauleitplan import LIZENZ_BPLAN, LIZENZ_BPLAN_VERMERK
            beleg["lizenz"] = f"{LIZENZ_BPLAN} — {LIZENZ_BPLAN_VERMERK}"
            belege.append(beleg)
            manifest_modul.fortschreiben(bp_ziel, beleg, gpkg)
            print(f"  Ebenen zeigen: python3 bauleitplan.py --gpkg {gpkg} --ebenen")
            print(f"  Abfragen mit:  python3 bauleitplan.py --kontext kontext.json "
                  f"\\\n      --gpkg {gpkg}")

    if belege:
        # Wohin die Belegdatei gehoert, haengt daran, worueber sie Auskunft
        # gibt. Mit Flurstueck beschreibt sie einen Projektbestand und liegt
        # beim Projekt. Ohne Flurstueck beschreibt sie die landesweiten
        # Archive — dann liegt sie bei ihnen, und nicht in irgendeinem
        # Arbeitsverzeichnis, das zufaellig gerade offen war. (Im Betrieb
        # aufgefallen: `sudo -u firn` aus /root, und das Ergebnis war ein
        # Traceback nach 500 MB erfolgreichem Download.)
        beleg_ordner = ziel if args.flurstueck else (
            Path(args.boris_ziel) if args.boris_ziel
            else Path(__file__).resolve().parents[2] / "daten")
        beleg_datei = beleg_ordner / "quellen.json"
        try:
            beleg_datei.write_text(json.dumps(
                {"format": "firn-quellenbelege", "version": "0.1",
                 "flurstueck": kennung if args.flurstueck else None,
                 "umkreis_m": args.umkreis if args.flurstueck else None,
                 "belege": belege}, indent=1, ensure_ascii=False))
        except OSError as fehler:
            # Die Dateien liegen da, nur der Beleg nicht. Das ist ein Mangel,
            # kein Grund, einen erfolgreichen Download als Absturz zu melden.
            print(f"\n{len(belege)} Datei(en) geladen, aber {beleg_datei} laesst "
                  f"sich nicht schreiben: {fehler.strerror}.\n  Die Bestaende sind "
                  f"vollstaendig; der Stand steht im Manifest "
                  f"(holen.py --pruefe-stand). Fuer die Belegdatei einen "
                  f"beschreibbaren Ordner mit --ziel angeben.")
            return 0
        print(f"\n{len(belege)} Datei(en) belegt in {beleg_datei}")
        if not args.flurstueck:
            return 0
        print("Naechster Schritt:")
        gml = " ".join(f"{ziel}/{b['datei']}" for b in belege if b["produkt"] == "lod2")
        print(f"  python3 kontext.py --flurstueck {args.flurstueck} \\\n"
              f"      --lod2 {gml} \\\n"
              f"      --nachbar-flurstuecke {ziel}/nachbar-flurstuecke.geojson \\\n"
              f"      --alkis-gebaeude {ziel}/alkis-gebaeude.geojson \\\n"
              f"      --alkis-nutzung {ziel}/alkis-nutzung.geojson \\\n"
              f"      --umkreis 150 --output {ziel}/kontext.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
