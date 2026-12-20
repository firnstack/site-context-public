#!/usr/bin/env python3
"""Grundstücksmarktdaten NRW — die Zahlen, die sonst jeder selbst schätzt.

Der Obere Gutachterausschuss veröffentlicht jährlich, was die Gutachterausschüsse
der Gemeinden aus ihren Kaufpreissammlungen ableiten: Liegenschaftszinssätze,
Mieten, Bewirtschaftungskosten, Nutzungsdauern, Baulandpreise und
Wohnungseigentumspreise. Als CSV, unter dl-de/zero-2-0, rund 200 KB für ganz
Nordrhein-Westfalen.

Zwei Werte daraus sind für unsere Kalkulation mehr wert als alles andere:

* **Der Neubaupreis für Eigentumswohnungen** (`we_euqm_neu`). Der
  Immobilienrichtwert, den wir schon anbinden, ist ein Lagewert für ein
  Standardobjekt — wir schreiben selbst in seinen Vorbehalt, dass er „für einen
  Neubau in der Regel zu niedrig" ist. Hier steht der Durchschnittspreis der
  tatsächlichen **Neubau**-Kauffälle, mit Fallzahl. Für Köln 2025: 6.490 EUR je
  m² Wohnfläche aus 26 Fällen, gegen 3.450 EUR beim Richtwert.
* **Der Liegenschaftszinssatz** samt Miete, Bewirtschaftungskostenanteil und
  Restnutzungsdauer. Das ist die komplette Ertragswertseite für die Variante
  „halten", die bisher aus vier leeren Feldern bestand.

**Der Preis dafür steht im Kopf jeder Auskunft: dieser Datensatz kennt keine
Geometrie.** Er ist nach Gemeinde geschlüsselt (AGS), nicht nach Lage. Ein
Bodenrichtwert gilt für eine Zone, in der der Punkt liegt — deshalb ist er
`amtlich`. Ein Gemeindedurchschnitt gilt für die Gemeinde und wird auf
dieses Grundstück nur **übertragen**. Nach DR-0020 ist das `abgeleitet`, und
zwar auch dann, wenn die Zahl amtlich ist. In Köln liegen zwischen Hahnwald und
Chorweiler Welten, und der Durchschnitt beschreibt keinen von beiden.

**Und die Abdeckung ist dünn.** Von 428 Gemeinden führen nur 160 einen
Neubaupreis für Eigentumswohnungen, nur 76 einen Baulandpreis für den
Geschosswohnungsbau; Liegenschaftszinssätze gibt es überhaupt nur für 72
Berichtseinheiten. Wo nichts steht, steht auch nicht nichts: der Datensatz setzt
statt der Fallzahl eines von drei Zeichen — `-`, `*` oder `.`. Welches was
bedeutet, sagt die mitgelieferte Erläuterung nicht; belegt ist nur, dass dann
kein Wert veröffentlicht wird. Dieses Modul gibt das Zeichen deshalb weiter,
statt es zu deuten.

Nur Standardbibliothek.
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

FORMAT = "firn-grundstuecksmarktdaten"
QUELLE = ("Grundstücksmarktdaten Nordrhein-Westfalen, Oberer Gutachterausschuss "
          "für Grundstückswerte im Land NRW (BORIS NRW)")
FUNDSTELLE = ("https://www.opengeodata.nrw.de/produkte/infrastruktur_bauen_wohnen/"
              "boris/GMD/")
LIZENZ = "dl-de/zero-2-0"

# Die Zeichen stehen in der Fallzahl, nicht im Wert: wo eines von ihnen steht,
# ist die Wertspalte leer. Gedeutet werden sie hier nicht.
MARKER = ("-", "*", ".")

DATEIEN = ("we.csv", "baulandpreise.csv", "lzs.csv", "schluessel.csv")

# Bezeichnungen wörtlich aus der mitgelieferten Erläuterung des Datensatzes.
OBJEKTARTEN = {
    "efh": "Einfamilienhäuser, freistehend",
    "zfh": "Zweifamilienhäuser",
    "rhdhh": "Reihen- und Doppelhäuser",
    "dreifh": "Dreifamilienhäuser",
    "mfh": "Mehrfamilienhäuser (inkl. gewerblicher Anteil bis 20 % des Rohertrages)",
    "ggg": "gemischt genutzte Gebäude (gewerblicher Anteil über 20 % bis 80 % "
           "des Rohertrages)",
    "handel": "Handel",
    "buero": "Büro",
    "gegi": "produzierendes Gewerbe",
    "we_s": "selbstgenutztes Wohnungseigentum",
    "we_v": "vermietetes Wohnungseigentum",
}

LAGEN = {"gu": "gute Lage", "mi": "mittlere Lage", "ma": "mäßige Lage"}


class MarktdatenFehler(Exception):
    """Keine Auskunft — mit Begründung, nicht mit Traceback."""


# ----------------------------------------------------------------- Lesen ---

def _lies(pfad: Path) -> list[dict]:
    """Semikolon, Anführungszeichen, Latin-1 — so liefert es der Ausschuss."""
    if not pfad.exists():
        raise MarktdatenFehler(
            f"{pfad.name} fehlt in {pfad.parent}. Der Datensatz wird mit "
            f"`holen.py --grundstuecksmarktdaten` geladen (rund 200 KB).")
    with pfad.open(encoding="latin-1", newline="") as datei:
        return list(csv.DictReader(datei, delimiter=";", quotechar='"'))


def zahl(roh: str | None) -> float | None:
    """Deutsche Schreibweise in eine Zahl — oder nichts.

    Ein Marker ist keine Null. Wer hier 0 zurückgibt, macht aus „darüber gibt
    es keine Auskunft" ein „der Wert ist null", und das ist die teuerste
    Verwechslung, die ein Auskunftswerkzeug begehen kann.
    """
    if roh is None:
        return None
    t = roh.strip().replace(".", "").replace(",", ".")
    if not t or roh.strip() in MARKER:
        return None
    try:
        return float(t)
    except ValueError:
        return None


def marker(roh: str | None) -> str | None:
    t = (roh or "").strip()
    return t if t in MARKER else None


def gemeindeschluessel(pfad: Path) -> str:
    """Den AGS aus dem grundstueck.geojson holen, das adresse.py schreibt."""
    roh = json.loads(Path(pfad).read_text())
    ags = str(((roh.get("adresse") or {}).get("gemeindeschluessel") or "")).strip()
    if len(ags) != 8 or not ags.isdigit():
        raise MarktdatenFehler(
            f"{Path(pfad).name} führt keinen brauchbaren Gemeindeschlüssel "
            f"({ags!r}). Die Grundstücksmarktdaten sind nach Gemeinde "
            f"geschlüsselt, nicht nach Lage — ohne den Schlüssel gibt es keine "
            f"Zuordnung. Adresse neu auflösen (adresse.py) oder --ags angeben.")
    return ags


def zeile(saetze: list[dict], ags: str) -> dict | None:
    for s in saetze:
        if (s.get("ags") or "").strip() == ags:
            return s
    return None


# --------------------------------------------------------------- Auskunft ---

def _wert(satz: dict, feld: str, fallzahl_feld: str | None = None) -> dict:
    """Ein Wert samt dem, was an seine Stelle getreten ist."""
    w = zahl(satz.get(feld))
    m = marker(satz.get(fallzahl_feld)) if fallzahl_feld else marker(satz.get(feld))
    aus = {"wert": w}
    if w is None:
        aus["kein_wert"] = True
        aus["zeichen"] = m
        aus["grund"] = (
            f"Der Datensatz setzt statt der Fallzahl das Zeichen {m!r}. Welches "
            f"der drei Zeichen (-, *, .) was bedeutet, sagt die mitgelieferte "
            f"Erläuterung nicht; veröffentlicht wird in allen drei Fällen kein "
            f"Wert." if m else
            "Der Datensatz führt zu dieser Gemeinde keinen Wert.")
    return aus


def erloesseite(we: dict) -> dict:
    """Neubau-Eigentumswohnungen: der Preis, den der Richtwert nicht kennt."""
    return {
        "verkaufspreis_eur_je_m2_wfl": _wert(we, "we_euqm_neu", "we_a_neu"),
        "faelle": zahl(we.get("we_a_neu")),
        "mittlere_wohnflaeche_m2": zahl(we.get("we_wf_neu")),
        "bezeichnung": "Wohnungseigentum, Neubau, durchschnittlicher Kaufpreis "
                       "(Euro je m² Wohnfläche)",
    }


def bodenseite(bl: dict) -> dict:
    """Baulandpreise Geschosswohnungsbau — nach Lage, nicht nach Zone."""
    return {
        "geschosswohnungsbau_eur_je_m2": {
            kuerzel: _wert(bl, f"mfh20_{kuerzel}_euqm")
            for kuerzel in LAGEN},
        "lagen": LAGEN,
        "bezeichnung": "Bauland Geschosswohnungsbau (Mehrfamilienhäuser bis 20 WE), "
                       "durchschnittlicher Preis je m² Grundstücksfläche",
        "vorbehalt":
            "Ein Quervergleich zum Bodenrichtwert, kein Ersatz dafür. Der "
            "Bodenrichtwert gilt für eine Zone, in der das Grundstück liegt; "
            "dieser Wert ist ein Gemeindedurchschnitt nach Lagegüte, und "
            "welche Lagegüte hier vorliegt, sagt der Datensatz nicht.",
    }


def ertragsseite(lz: dict | None, objektart: str) -> dict:
    """Liegenschaftszinssatz, Miete, Bewirtschaftungskosten, Nutzungsdauern."""
    if lz is None:
        return {"vorhanden": False,
                "grund": "Für diese Gemeinde führt der Datensatz keine "
                         "Liegenschaftszinssätze. Sie werden nur für 72 "
                         "Berichtseinheiten veröffentlicht, nicht für alle 428 "
                         "Gemeinden."}
    p = objektart
    unsicher = (lz.get(f"{p}_lzs_unsicher") or "").strip().lower() == "ja"
    return {
        "vorhanden": True,
        "objektart": objektart,
        "bezeichnung": OBJEKTARTEN[objektart],
        "liegenschaftszinssatz_prozent": _wert(lz, f"{p}_lzs", f"{p}_lzs"),
        "statistisch_unsicher": unsicher,
        "faelle": zahl(lz.get(f"{p}_anz")),
        "miete_eur_je_m2_monat": _wert(lz, f"{p}_miete"),
        "bewirtschaftungskosten_prozent": _wert(lz, f"{p}_bwk"),
        "restnutzungsdauer_jahre": _wert(lz, f"{p}_rnd"),
        "gesamtnutzungsdauer_jahre": _wert(lz, f"{p}_gnd"),
        "mittlerer_kaufpreis_eur_je_m2_wfl": _wert(lz, f"{p}_kp"),
        "hinweis": ("Der Ausschuss kennzeichnet diesen Liegenschaftszinssatz "
                    "selbst als statistisch unsicher." if unsicher else ""),
    }


def ergebnis(ordner: Path | str, ags: str, objektart: str = "mfh") -> dict:
    if objektart not in OBJEKTARTEN:
        raise MarktdatenFehler(
            f"Objektart {objektart!r} unbekannt — erlaubt: "
            + ", ".join(f"{k} ({v[:40]})" for k, v in OBJEKTARTEN.items()))
    ordner = Path(ordner)
    schluessel = zeile(_lies(ordner / "schluessel.csv"), ags)
    if schluessel is None:
        raise MarktdatenFehler(
            f"Zum Gemeindeschlüssel {ags} führt der Datensatz keine Gemeinde. "
            f"Die Grundstücksmarktdaten decken Nordrhein-Westfalen ab und sonst "
            f"nichts.")
    we = zeile(_lies(ordner / "we.csv"), ags) or {}
    bl = zeile(_lies(ordner / "baulandpreise.csv"), ags) or {}
    lz = zeile(_lies(ordner / "lzs.csv"), ags)

    erloes = erloesseite(we)
    # Die schwaechste beteiligte Herkunft gewinnt (DR-0020). Amtlich ist die
    # Zahl, aber sie gilt fuer die Gemeinde und nicht fuer dieses Grundstueck —
    # die Uebertragung ist die Ableitung. Und was der Ausschuss selbst als
    # unsicher kennzeichnet, ist keine Ableitung mehr, sondern ein Platzhalter.
    herkunft = "abgeleitet"
    if erloes["verkaufspreis_eur_je_m2_wfl"]["wert"] is None:
        herkunft = "nicht_ableitbar"

    return {
        "format": FORMAT,
        "gemeindeschluessel": ags,
        "gemeinde": schluessel.get("name"),
        "kreis": schluessel.get("kreis_kreisfreiestadt"),
        "gutachterausschuss": schluessel.get("gaa_name"),
        "region": schluessel.get("region_name"),
        "berichtsjahr": (we.get("berichtsjahr") or bl.get("berichtsjahr")
                         or (lz or {}).get("berichtsjahr")),
        "quelle": QUELLE, "fundstelle": FUNDSTELLE, "lizenz": LIZENZ,
        "erloes": erloes,
        "boden": bodenseite(bl),
        "ertrag": ertragsseite(lz, objektart),
        "verkaufspreis_eur_je_m2_wfl": erloes["verkaufspreis_eur_je_m2_wfl"]["wert"],
        "herkunft": herkunft,
        "vorbehalt":
            "Dieser Datensatz kennt keine Geometrie. Er ist nach Gemeinde "
            "geschlüsselt, nicht nach Lage: die Zahl gilt für die ganze "
            "Gemeinde und wird auf dieses Grundstück nur übertragen. Deshalb "
            "ist sie nach DR-0020 abgeleitet und nicht festgesetzt, auch wenn "
            "sie amtlich ist. Innerhalb einer Großstadt liegen zwischen guter "
            "und mäßiger Lage Faktoren, die der Durchschnitt nicht abbildet — "
            "ein eigener, belegter Vergleichspreis schlägt ihn immer.",
    }


# ----------------------------------------------------------------- Bericht ---

def _z(x: float | None, n: int = 0, einheit: str = "") -> str:
    if x is None:
        return "—"
    t = f"{x:,.{n}f}".replace(",", "\x00").replace(".", ",").replace("\x00", ".")
    return t + (f" {einheit}" if einheit else "")


def _zeile(titel: str, feld: dict, n: int = 0, einheit: str = "") -> str:
    if feld.get("wert") is None:
        return f"  {titel:<42} —   ({feld.get('grund', '')[:70]})"
    return f"  {titel:<42} {_z(feld['wert'], n, einheit)}"


def bericht(e: dict) -> str:
    z = [f"Grundstücksmarktdaten NRW — {e['gemeinde']} "
         f"({e['gemeindeschluessel']}), Berichtsjahr {e['berichtsjahr']}",
         f"  {e['gutachterausschuss']}", "",
         "  ERLÖSSEITE — Wohnungseigentum, Neubau"]
    er = e["erloes"]
    z.append(_zeile("Kaufpreis je m² Wohnfläche",
                    er["verkaufspreis_eur_je_m2_wfl"], 0, "EUR"))
    if er["faelle"]:
        z.append(f"  {'aus Kauffällen':<42} {_z(er['faelle'])}"
                 f"  (mittlere Wohnfläche {_z(er['mittlere_wohnflaeche_m2'], 0, 'm²')})")
    z += ["", "  BODENSEITE — Bauland Geschosswohnungsbau (Quervergleich)"]
    for kuerzel, name in LAGEN.items():
        z.append(_zeile(name, e["boden"]["geschosswohnungsbau_eur_je_m2"][kuerzel],
                        0, "EUR/m²"))
    t = e["ertrag"]
    z += ["", f"  ERTRAGSSEITE — {t.get('bezeichnung', '')}"]
    if not t["vorhanden"]:
        z.append(f"  {t['grund']}")
    else:
        z.append(_zeile("Liegenschaftszinssatz",
                        t["liegenschaftszinssatz_prozent"], 1, "%"))
        if t["statistisch_unsicher"]:
            z.append("      " + t["hinweis"])
        z.append(_zeile("Miete", t["miete_eur_je_m2_monat"], 2, "EUR/m² im Monat"))
        z.append(_zeile("Bewirtschaftungskosten",
                        t["bewirtschaftungskosten_prozent"], 1, "%"))
        z.append(_zeile("Restnutzungsdauer", t["restnutzungsdauer_jahre"], 0, "Jahre"))
        z.append(_zeile("Gesamtnutzungsdauer", t["gesamtnutzungsdauer_jahre"], 0, "Jahre"))
        if t["faelle"]:
            z.append(f"  {'aus Kauffällen':<42} {_z(t['faelle'])}")
    z += ["", f"  Herkunft: {e['herkunft']}", f"  Quelle:   {e['quelle']}",
          f"            {e['lizenz']}", "", "  VORBEHALT", "  " + e["vorbehalt"]]
    return "\n".join(z)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(
        description="Grundstücksmarktdaten NRW zu einer Gemeinde — "
                    "Liegenschaftszinssatz, Miete, Neubaupreise, Baulandpreise.")
    p.add_argument("--daten", default="daten", metavar="ORDNER",
                   help="Ordner mit den entpackten CSV-Dateien "
                        "(holen.py --grundstuecksmarktdaten)")
    p.add_argument("--grundstueck", metavar="DATEI",
                   help="grundstueck.geojson aus adresse.py — liefert den "
                        "Gemeindeschlüssel")
    p.add_argument("--ags", metavar="SCHLUESSEL",
                   help="Gemeindeschlüssel unmittelbar, z. B. 05315000 für Köln")
    p.add_argument("--objektart", default="mfh", choices=sorted(OBJEKTARTEN),
                   help="Objektart für die Ertragsseite (Standard mfh)")
    p.add_argument("--objektarten", action="store_true",
                   help="die möglichen Objektarten ausgeben")
    p.add_argument("--output", metavar="DATEI", help="Ergebnis als JSON schreiben")
    a = p.parse_args(argv)

    if a.objektarten:
        for k, v in OBJEKTARTEN.items():
            print(f"  {k:<8} {v}")
        return 0
    try:
        ags = a.ags or (gemeindeschluessel(Path(a.grundstueck))
                        if a.grundstueck else None)
        if not ags:
            p.error("--ags oder --grundstueck angeben.")
        e = ergebnis(Path(a.daten), ags, a.objektart)
    except MarktdatenFehler as fehler:
        print(str(fehler), file=sys.stderr)
        return 2
    if a.output:
        Path(a.output).write_text(json.dumps(e, ensure_ascii=False, indent=2))
    print(bericht(e))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
