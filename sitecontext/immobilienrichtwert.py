#!/usr/bin/env python3
"""Immobilienrichtwert am Punkt — der Erlöskennwert aus amtlicher Quelle.

Die Erlösseite einer Residualwertrechnung hängt an einer einzigen Zahl: dem
Verkaufspreis je Quadratmeter Wohnfläche. Bisher stand sie als
`nicht_ableitbar` in der Kalkulationsgrundlage und musste eingetragen werden.
Das ist die Stelle, an der ein Werkzeug zum Formular wird.

Der Obere Gutachterausschuss für Grundstückswerte in NRW veröffentlicht
**Immobilienrichtwerte** — ortsbezogene Durchschnittswerte für ein typisches
Standardobjekt der Lage, jährlich zum 1. Januar aus der Kaufpreissammlung
abgeleitet, als landesweites Shapefile unter der Datenlizenz Deutschland
Zero 2.0. Dasselbe Verfahren wie beim Bodenrichtwert, dieselbe Mechanik, und
`shapefile.py` liest die Datei bereits.

**Was dieses Modul nicht leistet.** Der Immobilienrichtwert gilt für ein
Standardobjekt der Lage (§ 193 Abs. 5 BauGB), nicht für das zu bewertende
Gebäude. Er stammt aus der Kaufpreissammlung, also aus dem Bestand — für einen
Neubau ist er in der Regel zu niedrig. Die Anpassung an das Bewertungsobjekt
leistet dieses Modul nicht; sie ist Sache dessen, der die Zahl benutzt. Was das
Modul leistet, ist: die Zahl **festgesetzt** statt geraten, mit Stichtag,
Teilmarkt, Richtwertnummer und Fundstelle.

An einem Punkt liegen regelmäßig **mehrere** Richtwerte übereinander — je
Teilmarkt einer (Eigentumswohnung, Einfamilienhaus, …). Welcher gemeint ist,
entscheidet nicht dieses Modul: bleiben mehrere übrig, bricht es ab und listet
sie. Genau wie bei den überlappenden Bodenrichtwertzonen.

Feldnamen: das amtliche Datenmodell nennt sie ausgeschrieben
(`IRW_STICHTAG`, `L_GEBAEUDEART_ERG_HG`), das dBASE-Format einer Shapefile
erlaubt aber nur zehn Zeichen. Gesucht wird deshalb über Kandidaten, und was
gefunden wurde, steht als `feldzuordnung` im Ergebnis — nachprüfbar, nicht
geraten. `--felder` zeigt, was die Datei wirklich führt.

Nur Standardbibliothek.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

if __package__:
    from . import herkunft as HK
    from . import punktauskunft as pa
    from .belege import CRS_QUELLE, LIZENZ, sha256
    from .shapefile import ShapefileFehler, dbf_felder, punkt_abfragen
else:  # direkter Aufruf
    import herkunft as HK                                      # type: ignore
    import punktauskunft as pa                                 # type: ignore
    from belege import CRS_QUELLE, LIZENZ, sha256              # type: ignore
    from shapefile import ShapefileFehler, dbf_felder, punkt_abfragen   # type: ignore

VERZEICHNIS = ("https://www.opengeodata.nrw.de/produkte/"
               "infrastruktur_bauen_wohnen/boris/IRW/index.json")
DATENMODELL = ("https://www.opengeodata.nrw.de/produkte/"
               "infrastruktur_bauen_wohnen/boris/IRW/IRW_Datenmodell.pdf")

# Kandidaten je Zielfeld. Erst der ausgeschriebene Name aus dem Datenmodell,
# dann die Formen, die das Zehn-Zeichen-Limit einer dBASE-Datei uebrig laesst.
# Gegen die echte Datei geprueft am 26.09.2026 (IRW_2026_Polygon.dbf,
# 19.388 Saetze, Stand 01.01.2026). Davor standen hier geratene Namen, und
# der wichtigste davon war falsch: der Richtwert heisst IMRW, nicht IRW_WERT.
# Schritt 7b der Kette hat damit nie einen Wert gefunden — ohne dass es
# auffiel, weil die Regression gegen selbstgebaute Fixtures lief, in denen
# meine eigenen Namen standen. Eine Prueffassung, die die eigene Annahme
# wiederholt, prueft nichts.
FELDER = {
    "wert_eur_je_m2": ["IMRW", "IRW_WERT", "IRWWERT", "WERT"],
    "stichtag": ["STAG", "IRW_STICHTAG", "IRW_STICHT", "IRWSTICHT", "STICHTAG"],
    "nummer": ["NUMZ", "WNUM", "IRW_NR", "IRWNR", "NR"],
    "teilmarkt": ["TEILMA", "TEILMARKT"],
    "gebaeudeart": ["GART", "GEBAEUDEART"],
    "gemeinde": ["GENA", "GEMEINDE"],
    "ortsteil": ["ORTST", "ORTSTEIL"],
    "gutachterausschuss": ["GABE"],
    # Nur UDOK_URL. UDOK ist ein Zahlencode (1-5) und stand hier als
    # Rueckfall — im Bericht waere daraus "Beleg: 3" geworden, also eine
    # Fundstelle, die keine ist.
    "beleg_url": ["UDOK_URL"],
    # Das Standardobjekt, auf das sich der Richtwert bezieht. Diese drei
    # Felder machen aus dem Vorbehalt eine nachpruefbare Angabe: wer liest,
    # dass der Wert fuer ein Gebaeude von 1988 mit 75 m2 Wohnflaeche gilt,
    # braucht keine Erklaerung mehr, warum er fuer einen Neubau zu niedrig ist.
    "baujahr": ["BJ"],
    "wohnflaeche_m2": ["WHNFL"],
    "gebaeudestandard": ["GSTAND"],
}
# WHNFL steht mal als Zahl ("75"), mal als Klasse ("61-80") — deshalb nicht
# in den Zahlenfeldern, sondern so, wie es dasteht.
ZAHLENFELDER = ("wert_eur_je_m2", "nummer", "teilmarkt", "gebaeudeart",
                "baujahr", "gebaeudestandard")

# Bewusst unvollstaendig: das Datenmodell fuehrt die Schluessel, dieses Modul
# nicht. Was hier nicht steht, bleibt als Zahl stehen — mit Verweis auf die
# Fundstelle. Eine erfundene Schluesselliste waere schlimmer als gar keine.
TEILMARKT = {1: "Eigentumswohnungen"}
GEBAEUDEART = {13: "Einfamilienhaus"}

class OhneTreffer(Exception):
    """An diesem Punkt gibt es keinen Richtwert. Das ist eine Auskunft."""


VORBEHALT = (
    "Der Immobilienrichtwert ist ein Lagewert für ein typisches Standardobjekt "
    "(§ 193 Abs. 5 BauGB), abgeleitet aus der Kaufpreissammlung, also aus dem "
    "Bestand. Er ist kein Kaufpreis für dieses Grundstück und kein Neubaupreis — "
    "für einen Neubau liegt er in der Regel zu niedrig. Die Anpassung an das "
    "Bewertungsobjekt (Baujahr, Ausstattung, Zuschnitt) leistet dieses Modul nicht.")


# ------------------------------------------------------------------ Lesen ---

def felder_der_datei(shp: Path) -> list[str]:
    """Welche Attribute führt die Datei wirklich? Beantwortet Namensfragen."""
    dbf = shp.with_suffix(".dbf")
    if not dbf.exists():
        raise ShapefileFehler(f"{dbf.name} fehlt — ohne Attributdatei gibt es nur Geometrie.")
    cpg = shp.with_suffix(".cpg")
    with dbf.open("rb") as fh:
        kopf = dbf_felder(fh, cpg if cpg.exists() else None)
    return [f["name"] for f in kopf["felder"]]


def _lesen(treffer: dict) -> dict:
    """Rohattribute in benannte Felder überführen, mit Zuordnungsnachweis."""
    return pa.lies(treffer.get("attribute", treffer), FELDER, ZAHLENFELDER)


def beschriften(w: dict) -> str:
    """Eine Zeile, die den Richtwert benennt — ohne zu erfinden, was fehlt."""
    tm = w.get("teilmarkt")
    art = w.get("gebaeudeart")
    teile = [f"Nr. {int(w['nummer'])}" if w.get("nummer") is not None else "ohne Nummer"]
    if tm is not None:
        teile.append(f"Teilmarkt {int(tm)}"
                     + (f" ({TEILMARKT[int(tm)]})" if int(tm) in TEILMARKT else ""))
    if art is not None:
        teile.append(f"Gebäudeart {int(art)}"
                     + (f" ({GEBAEUDEART[int(art)]})" if int(art) in GEBAEUDEART else ""))
    if w.get("wert_eur_je_m2") is not None:
        teile.append(f"{pa.tsd(w['wert_eur_je_m2'], 0)} EUR/m²")
    # Das Standardobjekt benennen, nicht nur den Preis. Ein Richtwert fuer ein
    # Gebaeude von 1988 sagt von selbst, dass er kein Neubaupreis ist.
    objekt = []
    if w.get("baujahr"):
        objekt.append(f"Baujahr {int(w['baujahr'])}")
    if w.get("wohnflaeche_m2"):
        objekt.append(f"{w['wohnflaeche_m2']} m² Wohnfläche")
    if objekt:
        teile.append("Standardobjekt " + ", ".join(objekt))
    if w.get("stichtag"):
        teile.append(f"Stichtag {w['stichtag']}")
    return " · ".join(teile)


def waehle(treffer: list[dict], teilmarkt: int | None = None,
           gebaeudeart: int | None = None) -> dict:
    """Aus den Richtwerten am Punkt genau einen — oder sagen, warum nicht."""
    gelesen = [_lesen(t) for t in treffer]
    passend = gelesen
    if teilmarkt is not None:
        passend = [g for g in passend if g["werte"].get("teilmarkt") == float(teilmarkt)]
        if not passend:
            angeboten = sorted({int(g["werte"]["teilmarkt"]) for g in gelesen
                                if g["werte"].get("teilmarkt") is not None})
            raise SystemExit(
                f"Am Punkt gibt es keinen Richtwert für Teilmarkt {teilmarkt}. "
                f"Geführt werden hier: {', '.join(str(a) for a in angeboten) or 'keiner'}.")
    if gebaeudeart is not None:
        passend = [g for g in passend
                   if g["werte"].get("gebaeudeart") == float(gebaeudeart)]
    try:
        return pa.eindeutig(
            passend, lambda g: beschriften(g["werte"]), "Immobilienrichtwert",
            f"Mit --teilmarkt (und ggf. --gebaeudeart) auswählen. Die Schlüssel "
            f"stehen im Datenmodell: {DATENMODELL}")
    except pa.AuskunftFehler as fehler:
        raise SystemExit(str(fehler))


def aus_shapefile(shp: Path, punkt: tuple[float, float], teilmarkt: int | None = None,
                  gebaeudeart: int | None = None) -> dict:
    treffer = punkt_abfragen(shp, punkt)
    if not treffer:
        # Kein Treffer ist eine Auskunft, kein Fehler. Nicht jede Lage traegt
        # einen Immobilienrichtwert — in Koeln-Chorweiler zum Beispiel keinen.
        # Das als Abbruch zu melden hat Schritt 7b der Kette als "gescheitert"
        # gefuehrt, und ein gescheiterter Schritt liest sich wie eine Stoerung
        # des Werkzeugs. Er war aber in Ordnung; nur die Antwort lautete
        # "hier gibt es keinen".
        # Die Koordinate gehoert nicht in die Meldung: sie beantwortet die
        # Frage nicht und schreibt die genaue Lage des Grundstuecks in einen
        # Text, der auf einer Seite und in einem Protokoll landet.
        raise OhneTreffer(
            "An dieser Stelle gibt es keinen Immobilienrichtwert. Nicht jede "
            "Lage ist mit Richtwerten belegt — dann bleibt der Erlöskennwert "
            "offen und muss eingetragen werden.")
    gewaehlt = waehle(treffer, teilmarkt, gebaeudeart)
    gewaehlt["quelle"] = {"datei": shp.name, "dienst": VERZEICHNIS, "lizenz": LIZENZ,
                          "crs": CRS_QUELLE, "verfahren": "Punkt-in-Fläche",
                          # Beleg fuer `amtlich` (#160); bis dahin ohne Pruefsumme.
                          "sha256": f"sha256:{sha256(shp)}",
                          "dbf_sha256": f"sha256:{sha256(shp.with_suffix('.dbf'))}"}
    return gewaehlt


def ergebnis(gewaehlt: dict, punkt: tuple[float, float], herleitung: str) -> dict:
    w = gewaehlt["werte"]
    return {
        "format": "firn-immobilienrichtwert",
        "version": "0.1",
        "datenklasse": "K2",
        "hinweis": ("Bezieht sich auf einen konkreten Punkt — Projektdatum nach "
                    "DR-0012. Der Richtwert selbst ist öffentlich."),
        "punkt_utm32": [round(punkt[0], 3), round(punkt[1], 3)],
        "herleitung": herleitung,
        "verkaufspreis_eur_je_m2_wfl": w.get("wert_eur_je_m2"),
        "herkunft": (HK.amtlich_oder(gewaehlt.get("quelle"))
                     if w.get("wert_eur_je_m2") is not None else HK.NICHT_ABLEITBAR),
        "beschriftung": beschriften(w),
        "angabe": w,
        "feldzuordnung": gewaehlt["feldzuordnung"],
        "nicht_zugeordnet": gewaehlt["nicht_zugeordnet"],
        "vorbehalt": VORBEHALT,
        "quelle": gewaehlt["quelle"],
        "abgerufen_am": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }


def bericht(e: dict) -> str:
    w = e["angabe"]
    z = ["Immobilienrichtwert", "=" * 60,
         f"  Punkt        : {e['punkt_utm32'][0]:.2f} / {e['punkt_utm32'][1]:.2f} "
         f"({CRS_QUELLE})",
         f"  Herleitung   : {e['herleitung']}",
         f"  Richtwert    : {pa.tsd(w.get('wert_eur_je_m2') or 0, 0)} EUR/m²   "
         f"[{e['herkunft']}]",
         f"  Angabe       : {e['beschriftung']}"]
    if w.get("gemeinde") or w.get("ortsteil"):
        z.append(f"  Lage         : {w.get('gemeinde') or '?'}"
                 f"{', ' + w['ortsteil'] if w.get('ortsteil') else ''}")
    if w.get("beleg_url"):
        z.append(f"  Beleg        : {w['beleg_url']}")
    if e["nicht_zugeordnet"]:
        z.append(f"  Nicht gelesen: {', '.join(e['nicht_zugeordnet'][:8])}"
                 + (" …" if len(e["nicht_zugeordnet"]) > 8 else ""))
    z += ["", f"  Lizenz       : {LIZENZ}", "  " + e["vorbehalt"]]
    return "\n".join(z)


# -------------------------------------------------------------------- CLI ---

def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--shape", required=True, metavar="DATEI",
                   help="IRW-Shapefile (holen.py --immobilienrichtwerte)")
    p.add_argument("--kontext", metavar="DATEI", help="kontext.json — Punkt ist der "
                                                      "Schwerpunkt des Grundstuecks")
    p.add_argument("--punkt", metavar="X,Y", help="Punkt in EPSG:25832 statt --kontext")
    p.add_argument("--teilmarkt", type=int, help="Teilmarkt waehlen, wenn mehrere "
                                                 "Richtwerte am Punkt liegen")
    p.add_argument("--gebaeudeart", type=int, help="Gebaeudeart zusaetzlich einengen")
    p.add_argument("--felder", action="store_true",
                   help="nur zeigen, welche Attribute die Datei fuehrt, und beenden")
    p.add_argument("--output", metavar="DATEI", help="Ergebnis als JSON schreiben")
    args = p.parse_args(argv)

    shp = Path(args.shape)
    if args.felder:
        print("\n".join(felder_der_datei(shp)))
        return 0
    if args.kontext:
        punkt, herleitung = pa.punkt_aus_kontext(Path(args.kontext))
    elif args.punkt:
        x, y = (float(t) for t in args.punkt.split(","))
        punkt, herleitung = (x, y), "Punkt von Hand angegeben"
    else:
        raise SystemExit("Entweder --kontext oder --punkt angeben.")

    try:
        gewaehlt = aus_shapefile(shp, punkt, args.teilmarkt, args.gebaeudeart)
    except OhneTreffer as ohne:
        # Eigener Rueckgabewert: der Aufrufer soll "gibt es hier nicht" von
        # "ging schief" unterscheiden koennen, ohne Text zu lesen.
        print(str(ohne))
        return 3
    e = ergebnis(gewaehlt, punkt, herleitung)
    print(bericht(e))
    if args.output:
        Path(args.output).write_text(json.dumps(e, ensure_ascii=False, indent=1))
        print(f"\n{args.output} geschrieben.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
