#!/usr/bin/env python3
"""Welcher Bauleitplan gilt hier — und wo er nachzulesen ist.

`rechtsfall` ist in jedem bisherigen Lauf dieselbe offene, tragende Größe
gewesen: das Werkzeug nimmt § 34 an, weil es nichts Besseres weiß, und schreibt
„Anfrage Bauamt" daneben. Das Land veröffentlicht die Bauleitpläne inzwischen
landesweit als GeoPackage — damit wird aus der Annahme eine Auskunft.

**Was dieses Modul feststellt:** ob an diesem Punkt ein Geltungsbereich liegt,
welcher, in welchem Verfahrensstand, und wo der Plan zu finden ist.

**Was es ausdrücklich nicht feststellt:** die Festsetzungen. GRZ, GFZ,
Vollgeschosse, Baugrenzen stehen in der Planurkunde, nicht in diesem Datensatz.
Wer sie braucht, liest sie dort und trägt sie in die Rechtsdatei ein — dann
sind sie `festgesetzt` statt aus der Umgebung abgeleitet. Das Modul verkürzt
den Weg dorthin; es ersetzt ihn nicht.

**Mehrere Pläne an einem Punkt sind der Normalfall**, nicht die Ausnahme:
Ursprungsplan, Änderungen, darüber der Flächennutzungsplan. Hier wird deshalb
nicht ausgewählt und nicht gewichtet — es werden alle genannt, mit Stand und
Fundstelle. Welcher gilt, ist eine Rechtsfrage.

Nur Standardbibliothek.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

if __package__:
    from . import geopackage as gpkg
    from . import punktauskunft as pa
    from .belege import CRS_QUELLE
else:
    import geopackage as gpkg                            # type: ignore
    import punktauskunft as pa                           # type: ignore
    from belege import CRS_QUELLE                        # type: ignore

VERZEICHNIS = ("https://www.opengeodata.nrw.de/produkte/"
               "infrastruktur_bauen_wohnen/bauleitplanung/index.json")

# Nicht die Lizenz aus belege.py. Die gilt fuer ALKIS und Co. (zero), fuer die
# Bauleitplaene ist sie nicht belegt: das offene Datenportal des Landes fuehrt
# Datensatz und GeoPackage als "andere geschlossene Lizenz", die Ressource der
# OGC-API nennt dl-de/by-2-0 mit Quellenvermerk "Land NRW, Abrufdatum"
# (ckan.open.nrw, abgefragt 24.10.2026). Bis das geklaert ist, gilt die
# strengere der beiden belegten Nutzungsangaben — nie "zero".
LIZENZ_BPLAN = "dl-de/by-2-0"
LIZENZ_BPLAN_VERMERK = ("Quellenvermerk Pflicht: „Land NRW, Abrufdatum“. Die Metadaten "
                        "des Landes widersprechen sich (Portal: andere geschlossene "
                        "Lizenz; Dienst: dl-de/by-2-0) — vor einer Weitergabe klären.")
# Der Satz fuer Fuss und Impressum des Dienstes — hier, neben der Lizenz, und
# nirgends sonst. Bis zum 27.10.2026 nannten Fuss und Impressum die Plaene
# unter "Datenlizenz Deutschland Zero 2.0", waehrend diese Datei seit dem
# 24.10. "nie zero" sagte: zwei Stellen, zwei Aussagen (#142).
LIZENZ_BPLAN_SATZ = ("Bauleitpläne: „INSPIRE Daten Bauleitpläne NRW“, Land NRW — die Lizenz "
                     "ist nicht geklärt (der Dienst nennt dl-de/by-2-0, das Datenportal des "
                     "Landes eine geschlossene Lizenz). Verwendet wird nur, ob am Grundstück "
                     "ein Geltungsbereich liegt, und seine Bezeichnung, als Hinweis mit "
                     "Quellenangabe; Plangeometrie und Planurkunden gibt das Werkzeug nicht aus.")

# Die Spaltennamen des Landesdatensatzes sind hier nicht belegt — geprüft wird
# gegen Kandidaten, und was gefunden wurde, steht als `feldzuordnung` im
# Ergebnis. `--felder` zeigt, was die Datei wirklich führt.
# Gegen die echte Datei geprueft am 26.09.2026 (bplan.gpkg, Ebene
# PlaeneNachBauGB, Stand 25.03.2026). Drei geratene Namen waren falsch:
# `stand`, `scanurl` und `besch`.
FELDER = {
    "nummer": ["nr", "planNummer", "nummer", "plan_nr", "planid", "bplan_nr"],
    "kennung": ["planid"],
    "name": ["name", "planName", "bezeichnung", "titel", "plan_name"],
    "planart": ["planart", "planArt", "typ", "art", "planTyp"],
    "plantyp": ["plantyp"],
    "gemeinde": ["kommune", "gemeinde", "gemeindeName", "gemeinde_name", "gemnam"],
    "gemeindeschluessel": ["gkz", "gemeindeschluessel", "ags", "gemschl"],
    "verfahrensstand": ["stand", "rechtsstand", "verfahrensstand", "status",
                        "planstatus", "rechtsstandName"],
    "verfahren": ["verfahren"],
    "datum": ["datum", "rechtsverordnungsdatum", "inkrafttreten",
              "satzungsbeschluss", "wirksamkeitsdatum"],
    "beleg_url": ["scanurl", "url", "internetLink", "link", "planUrl"],
    # Die Festsetzungen stehen nicht in diesem Datensatz, sondern in der
    # Urkunde. Diese vier Verweise fuehren dorthin — sie sind deshalb das
    # Wertvollste, was der Datensatz ueber den Geltungsbereich hinaus hat.
    "text_url": ["texturl"],
    "legende_url": ["legendeurl"],
    "begruendung_url": ["begruendurl"],
    "umweltbericht_url": ["umweltberurl"],
    "beschreibung": ["besch", "beschreibung", "bemerkung", "hinweis"],
}
ZAHLENFELDER: tuple[str, ...] = ()

VORBEHALT = (
    "Dieser Datensatz führt Geltungsbereiche, nicht Festsetzungen. Ob hier "
    "gebaut werden darf und in welchem Maß, steht in der Planurkunde — GRZ, GFZ, "
    "Vollgeschosse und Baugrenzen sind dort nachzulesen und in die Rechtsdatei "
    "einzutragen. Mehrere Pläne an einem Punkt sind normal (Ursprungsplan, "
    "Änderungen, Flächennutzungsplan); welcher gilt, ist eine Rechtsfrage und "
    "wird hier nicht entschieden.")


def beschriften(w: dict) -> str:
    teile = [t for t in (w.get("nummer"), w.get("name")) if t]
    rest = [t for t in (w.get("planart"), w.get("verfahrensstand"), w.get("datum")) if t]
    return " · ".join([" ".join(teile) or "ohne Bezeichnung"] + rest)


def am_punkt(datei: Path, punkt: tuple[float, float],
             ebene: str | None = None) -> dict:
    """Alle Geltungsbereiche, die den Punkt überdecken — ohne Auswahl."""
    roh = gpkg.punkt_abfragen(datei, punkt, ebene)
    plaene = []
    for t in roh["treffer"]:
        gelesen = pa.lies(t["attribute"], FELDER, ZAHLENFELDER)
        plaene.append({**gelesen["werte"],
                       "beschriftung": beschriften(gelesen["werte"]),
                       "feldzuordnung": gelesen["feldzuordnung"],
                       "nicht_zugeordnet": gelesen["nicht_zugeordnet"]})
    return {"ebene": roh["ebene"], "weg": roh["weg"], "geprueft": roh["geprueft"],
            "plaene": plaene}


def ergebnis(gefunden: dict, punkt: tuple[float, float], herleitung: str,
             datei: Path) -> dict:
    plaene = gefunden["plaene"]
    return {
        "format": "firn-bauleitplan",
        "version": "0.2",
        "datenklasse": "K2",
        "hinweis": ("Bezieht sich auf einen konkreten Punkt — Projektdatum nach "
                    "DR-0012. Die Pläne selbst sind öffentlich."),
        "punkt_utm32": [round(punkt[0], 3), round(punkt[1], 3)],
        "herleitung": herleitung,
        # Kein Rechtsfall, nur ein Hinweis (Chat 01, 24.10.2026, #98.4).
        # Bis zum 24.10.2026 stand hier "30" mit Herkunft "abgeleitet" bei
        # jedem Treffer — auch bei Plaenen im Verfahren, aufgehobenen und
        # Veraenderungssperren — und "34" ohne Treffer, obwohl rund ein
        # Viertel der Gemeinden im Landesdatensatz fehlt
        # (Pruefbericht #103/#98.4). Beides beweist den Rechtsfall nicht.
        "rechtsfall_hinweis": (
            "kein Plan im Landesdatensatz — der Datensatz ist lückenhaft; weder "
            "§ 34 noch § 35 ist damit belegt" if not plaene else
            f"{len(plaene)} Geltungsbereich(e) am Punkt — Rechtsfall nicht gesetzt, "
            f"Planurkunde prüfen (Verfahrensstand, Planart, Aufhebung)"),
        "rechtsfall_herkunft": "nicht_ableitbar",
        "anzahl": len(plaene),
        "plaene": plaene,
        "ebene": gefunden["ebene"]["tabelle"],
        "suchweg": gefunden["weg"],
        "geprueft": gefunden["geprueft"],
        "vorbehalt": VORBEHALT,
        "quelle": {"datei": Path(datei).name, "dienst": VERZEICHNIS,
                   "lizenz": LIZENZ_BPLAN, "lizenz_vermerk": LIZENZ_BPLAN_VERMERK,
                   "crs": CRS_QUELLE,
                   "verfahren": "Punkt-in-Fläche im GeoPackage"},
        "abgerufen_am": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }


def bericht(e: dict) -> str:
    z = ["Bauleitplanung am Punkt", "=" * 60,
         f"  Punkt        : {e['punkt_utm32'][0]:.2f} / {e['punkt_utm32'][1]:.2f} "
         f"({CRS_QUELLE})",
         f"  Herleitung   : {e['herleitung']}",
         f"  Ebene        : {e['ebene']} ({e['suchweg']}, {e['geprueft']} Kandidaten)"]
    if not e["plaene"]:
        z += ["", "  Kein Geltungsbereich im Landesdatensatz.",
              "  Der Datensatz ist lueckenhaft (nicht jede Gemeinde liefert ein) —",
              "  das ist weder ein Beleg fuer § 34 noch fuer § 35."]
    else:
        z.append(f"  Geltungsbereiche: {e['anzahl']}")
        for p in e["plaene"]:
            z.append(f"    · {p['beschriftung']}")
            if p.get("gemeinde"):
                z.append(f"        Gemeinde {p['gemeinde']}")
            if p.get("beleg_url"):
                z.append(f"        {p['beleg_url']}")
        offen = sorted({f for p in e["plaene"] for f in p["nicht_zugeordnet"]})
        if offen:
            z.append(f"  Nicht gelesen: {', '.join(offen[:8])}"
                     + (" …" if len(offen) > 8 else ""))
    z += ["", f"  Lizenz       : {LIZENZ_BPLAN}", f"  {LIZENZ_BPLAN_VERMERK}",
          "  " + e["vorbehalt"]]
    return "\n".join(z)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--gpkg", required=True, metavar="DATEI",
                   help="Bauleitplan-GeoPackage (holen.py --bauleitplaene)")
    p.add_argument("--kontext", metavar="DATEI",
                   help="kontext.json — Punkt ist der Schwerpunkt des Grundstuecks")
    p.add_argument("--punkt", metavar="X,Y", help="Punkt in EPSG:25832 statt --kontext")
    p.add_argument("--ebene", help="Tabelle im GeoPackage, wenn es mehrere gibt")
    p.add_argument("--ebenen", action="store_true",
                   help="nur zeigen, welche Ebenen die Datei fuehrt, und beenden")
    p.add_argument("--felder", metavar="EBENE",
                   help="nur zeigen, welche Spalten diese Ebene fuehrt, und beenden")
    p.add_argument("--output", metavar="DATEI", help="Ergebnis als JSON schreiben")
    args = p.parse_args(argv)

    datei = Path(args.gpkg)
    if args.ebenen:
        v = gpkg.oeffnen(datei)
        for e in gpkg.ebenen(v):
            print(f"{e['tabelle']:<28} {e['geometrieart'] or '?':<16} "
                  f"EPSG:{e['srs_id']}  {e['bezeichnung'] or ''}")
        return 0
    if args.felder:
        print("\n".join(gpkg.felder(gpkg.oeffnen(datei), args.felder)))
        return 0

    if args.kontext:
        punkt, herleitung = pa.punkt_aus_kontext(Path(args.kontext))
    elif args.punkt:
        x, y = (float(t) for t in args.punkt.split(","))
        punkt, herleitung = (x, y), "Punkt von Hand angegeben"
    else:
        raise SystemExit("Entweder --kontext oder --punkt angeben.")

    try:
        e = ergebnis(am_punkt(datei, punkt, args.ebene), punkt, herleitung, datei)
    except gpkg.GeoPackageFehler as fehler:
        raise SystemExit(str(fehler))
    print(bericht(e))
    if args.output:
        Path(args.output).write_text(json.dumps(e, ensure_ascii=False, indent=1))
        print(f"\n{args.output} geschrieben.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
