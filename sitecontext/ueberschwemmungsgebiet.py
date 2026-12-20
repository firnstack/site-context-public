#!/usr/bin/env python3
"""Überschwemmungsgebiete NRW — liegt hier ein Bauverbot?

Das erste K.-o.-Kriterium im Werkzeug. Bis hierher hat es gerechnet, was ein
Grundstück kosten darf; es hat nie gefragt, ob dort überhaupt gebaut werden
darf. In einem festgesetzten Überschwemmungsgebiet ist die Errichtung
baulicher Anlagen nach **§ 78 Absatz 4 WHG untersagt**.

**Untersagt heißt nicht unmöglich.** § 78 Absatz 5 WHG lässt die Genehmigung
im Einzelfall zu, wenn das Vorhaben die Hochwasserrückhaltung nicht
beeinträchtigt und hochwasserangepasst ausgeführt wird — oder Nachteile durch
Auflagen ausgeglichen werden können. Dieses Modul benennt den Befund und
entscheidet ihn nicht; das tut die Untere Wasserbehörde. Deshalb bleibt die
Zahl stehen und der Befund tritt davor, statt sie zu ersetzen.

Fünf Ebenen mit drei verschiedenen Gewichten:

* **festgesetzt** (§ 76 Abs. 2 WHG, mindestens HQ100) — rot, § 78 Abs. 4.
* **vorläufig gesichert** (§ 76 Abs. 3 WHG) — rot. § 78 Abs. 8 stellt diese
  Gebiete den festgesetzten gleich; wer sie als „noch nicht so schlimm" liest,
  liest das Gesetz falsch.
* **ermittelt** — gelb. Keine Rechtsfolge aus § 78, aber § 78b WHG
  (Risikogebiete außerhalb von Überschwemmungsgebieten) verlangt eine
  angepasste Bauweise, und § 78 Abs. 3 die Berücksichtigung in der Abwägung.
  Ermittelt heißt: jemand hat gerechnet. Ob und wann festgesetzt wird, sagt
  dieser Datensatz nicht. Die ermittelte Fläche kann *größer* sein als die
  festgesetzte — in Köln liegt dort „Rhein HQ200", das Land setzt HQ100 fest.
* **rückgewinnbare Rückhalteflächen** (§ 77 WHG) und **überflutetes Gebiet** —
  Kontext, kein Verbot. Das eine ist eine planerische Absicht, das andere ein
  Gedächtnis: hier stand schon einmal Wasser.

Die **preußische Aufnahme** wird bewusst nicht ausgewertet. Sie ist eine
historische Kartierung ohne Rechtsfolge, und ein Befund, der keiner ist,
richtet in einer Auskunft mehr Schaden an als eine Leerstelle.

Zwei Wege, wie bei BORIS:

    python3 ueberschwemmungsgebiet.py --kontext kontext.json \\
        --ordner ../daten/uesg    # aus den Dateien — festgesetzt, gehasht
    python3 ueberschwemmungsgebiet.py --kontext kontext.json --wms
                                      # aus dem Dienst — abgeleitet, tagesaktuell
    python3 ueberschwemmungsgebiet.py --felder ../daten/uesg
                                      # welche Felder die Dateien wirklich führen

Eine Probe, die am 27.09.2026 auf beiden Wegen dasselbe liefert (Rhein,
linksrheinisch in Köln, Verordnung Amt_11_2015_Rhein.pdf):

    --punkt 356900,5643800

Der Dateiweg ist der nachweistaugliche: er ist hashbar, kommt ohne Netz aus
und hinterlässt beim Land keine Aufzeichnung darüber, nach welchem Grundstück
gefragt wurde — dasselbe Argument, mit dem ALKIS nicht zwischengespeichert
wird, nur andersherum.

Quelle: Ministerium für Umwelt, Naturschutz und Verkehr NRW, Datenlizenz
Deutschland – Zero – Version 2.0. Nur Standardbibliothek.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path

from . import punktauskunft as pa
from .behoerden import bezirksregierung
from . import herkunft as HK
from .belege import sha256
from .shapefile import ShapefileFehler, punkt_abfragen

FORMAT = "firn-ueberschwemmungsgebiet"
VERSION = "0.1"
CRS_QUELLE = "EPSG:25832"
WMS = "https://www.wms.nrw.de/umwelt/wasser/uesg"
# Herausgeber belegt am 15.11.2026 (Chat 08): Metadaten im Geoportal.NRW
# (ISO 01cbea15-f591-4030-ad33-cb59ce2e9ded), Rolle publisher: LANUK. Bis dahin
# stand hier das Umweltministerium — eine Angabe ohne Beleg.
QUELLE = "Landesamt für Natur, Umwelt und Klima Nordrhein-Westfalen"
LIZENZ = "Datenlizenz Deutschland – Zero – Version 2.0"
FUNDSTELLE = ("https://www.opengeodata.nrw.de/produkte/umwelt_klima/wasser/"
              "hochwasser/uesg/")
ARCHIV = FUNDSTELLE + "uesg_EPSG25832_Shape.zip"

# Die Ebenen des Dienstes heissen "1" bis "6". Diese Nummern sind keine
# Zusage: ein Dienst darf sie umsortieren, und dann fragt ein Werkzeug, das
# sie festschreibt, still die falsche Ebene ab. Gesucht wird deshalb ueber den
# Titel, und die Nummer ist nur das, was dabei herauskommt.
#
# `dateimuster` sind die Stammnamen der Shapefiles im Archiv. Nachgesehen am
# 27.09.2026: das Archiv enthaelt vier Dateien, nicht fuenf —
# festgesetzte_, vorlaeufig_gesicherte_, ermittelte_Ueberschwemmungsgebiete
# und Ueberschwemmungsgebiete_preussische_Aufnahme.
#
# Die **Rueckhalteflaechen und die ueberfluteten Gebiete gibt es nur im
# Dienst**, nicht im Archiv. Das ist keine Luecke im Bestand des Anwenders,
# sondern eine im Bestand des Landes — und der Unterschied gehoert in die
# Auskunft, sonst sucht jemand nach einer Datei, die es nicht gibt.
# `nur_dienst` sagt das; diese Ebenen erscheinen im Dateiweg nicht als
# "nicht geprueft", sondern als "nur ueber --wms erreichbar".
EBENEN = [
    {"schluessel": "festgesetzt",
     "titel": "Festgesetzte Überschwemmungsgebiete",
     "dateimuster": ("festgesetzt", "fest"),
     "ampel": "rot",
     "rechtsfolge": "§ 78 Absatz 4 WHG — die Errichtung und Erweiterung "
                    "baulicher Anlagen ist untersagt",
     "ausnahme": "§ 78 Absatz 5 WHG — die zuständige Behörde kann im "
                 "Einzelfall genehmigen, wenn die Hochwasserrückhaltung nicht "
                 "beeinträchtigt wird und hochwasserangepasst gebaut wird "
                 "oder Nachteile durch Auflagen ausgeglichen werden",
     "grundlage": "§ 76 Absatz 2 WHG — festgesetzt wird mindestens das "
                  "Gebiet eines hundertjährlichen Hochwassers (HQ100)"},
    {"schluessel": "vorlaeufig_gesichert",
     "titel": "vorläufig gesicherte Überschwemmungsgebiete",
     "dateimuster": ("vorlaeufig", "vorl", "gesichert"),
     "ampel": "rot",
     "rechtsfolge": "§ 78 Absatz 8 in Verbindung mit Absatz 4 WHG — für "
                    "vorläufig gesicherte Gebiete gilt dasselbe Verbot wie "
                    "für festgesetzte",
     "ausnahme": "§ 78 Absatz 8 in Verbindung mit Absatz 5 WHG — dieselbe "
                 "Genehmigungsmöglichkeit im Einzelfall",
     "grundlage": "§ 76 Absatz 3 WHG — noch nicht festgesetzte Gebiete sind "
                  "zu ermitteln, kartenförmig darzustellen und vorläufig zu "
                  "sichern"},
    {"schluessel": "ermittelt",
     "titel": "Ermittelte Überschwemmungsgebiete",
     "dateimuster": ("ermittelt",),
     "ampel": "gelb",
     "rechtsfolge": "kein Verbot aus § 78 WHG. § 78b Absatz 1 Nummer 2 WHG "
                    "verlangt eine dem Hochwasserrisiko angepasste Bauweise, "
                    "§ 78 Absatz 3 WHG die besondere Berücksichtigung in der "
                    "Abwägung der Gemeinde",
     "ausnahme": "",
     "grundlage": "Ermittelt heißt: jemand hat gerechnet. Ob und wann daraus "
                  "eine Festsetzung wird, sagt dieser Datensatz nicht. Die "
                  "ermittelte Fläche kann größer sein als die festgesetzte — "
                  "wird ein HQ200 geführt, geht es über das hinaus, was § 76 "
                  "Absatz 2 WHG verlangt"},
    {"schluessel": "rueckhalteflaeche",
     "titel": "Rückgewinnbare Rückhalteflächen",
     "dateimuster": (), "nur_dienst": True,
     "ampel": "hinweis",
     "rechtsfolge": "kein Verbot. § 77 WHG — Überschwemmungsgebiete sind in "
                    "ihrer Funktion zu erhalten, frühere Gebiete "
                    "zurückzugewinnen, soweit es dem Wohl der Allgemeinheit "
                    "dient",
     "ausnahme": "",
     "grundlage": "Eine planerische Absicht, kein geltendes Baurecht — aber "
                  "einer der Gründe, aus denen eine Fläche später festgesetzt "
                  "werden kann"},
    {"schluessel": "ueberflutet",
     "titel": "Überflutetes Gebiet",
     "dateimuster": (), "nur_dienst": True,
     "ampel": "hinweis",
     "rechtsfolge": "kein Verbot",
     "ausnahme": "",
     "grundlage": "Ein Gedächtnis, keine Prognose: hier stand bei einem "
                  "tatsächlich eingetretenen Hochwasser Wasser. Sagt nichts "
                  "über die statistische Häufigkeit"},
]
# Bewusst nicht dabei: „Überschwemmungsgebiet preuss. Aufnahme". Historische
# Kartierung ohne Rechtsfolge — ein Befund, der keiner ist, richtet in einer
# Auskunft mehr Schaden an als eine Leerstelle.
NICHT_AUSGEWERTET = {"Überschwemmungsgebiet preuss. Aufnahme":
                     "historische Kartierung ohne Rechtsfolge"}

# Welches Attribut welche Angabe traegt. Beide Schreibungen sind nachgesehen,
# keine geraten:
#
#   Dienst (GetFeatureInfo am Rhein bei Koeln, 27.09.2026):
#       OBJECTID Typ gewkz name uesg_pdf datum BR erstellt geaendert
#   Archiv (--felder auf dem entpackten Bestand, 27.09.2026):
#       festgesetzte           761 Saetze   GEWKZ NAME UESG_PDF DATUM BR
#       vorlaeufig_gesicherte  126 Saetze   GEWKZ NAME BR
#       ermittelte               7 Saetze   GEWKZ NAME DATUM BR
#
# Die Felder sind also **nicht in allen Ebenen dieselben**: eine vorlaeufige
# Sicherung fuehrt weder Verordnung noch Datum, und das ist richtig so — sie
# ist keine. Ein Modul, das UESG_PDF ueberall erwartet, wuerde hier eine
# Luecke melden, wo eine Rechtslage steht.
FELDER = {
    "gewaesser": ["name", "NAME", "gewaesser"],
    "gewaesserkennzahl": ["gewkz", "GEWKZ"],
    "verordnung": ["uesg_pdf", "UESG_PDF"],
    "datum": ["datum", "DATUM"],
    "bezirksregierung": ["BR", "br"],
}

# Das DATUM-Feld der ermittelten Gebiete enthaelt „NaT" — kein Datum,
# sondern die Schreibweise des Datensatzes fuer „keines". Es faellt heraus;
# im rohen Attributsatz bleibt es als Beleg stehen.
PRUEFER = {"datum": pa.als_datum}


# ------------------------------------------------------------------- Dienst --

def ebenen_des_dienstes(dienst: str = WMS) -> dict[str, str]:
    """Titel → technischer Name. Liegt in punktauskunft, weil zwei Module
    denselben Dienst-Typ fragen."""
    return pa.ebenen_des_dienstes(dienst)


def _felder_aus_esri(roh: bytes) -> list[dict]:
    return pa.felder_aus_esri(roh)


def aus_wms(punkt: tuple[float, float], dienst: str = WMS,
            umkreis_m: float = 1.0) -> dict:
    """Jede der fuenf Ebenen einmal fragen. Fuenf Antworten, kein Urteil."""
    angeboten = pa.ebenen_des_dienstes(dienst)
    lagen, fehlend = {}, []
    for ebene in EBENEN:
        name = angeboten.get(ebene["titel"])
        if name is None:
            fehlend.append(ebene["titel"])
            continue
        lagen[ebene["schluessel"]] = pa.frage_ebene(dienst, name, punkt,
                                                    umkreis_m)
    if fehlend:
        raise SystemExit(
            "Der Dienst fuehrt diese Ebenen nicht mehr unter dem erwarteten "
            "Titel: " + "; ".join(fehlend) + ".\n  Angeboten wird:\n"
            + "\n".join(f"    {t}  (Ebene {n})" for t, n in sorted(angeboten.items()))
            + "\n  Die Titel in EBENEN sind der Vertrag mit dem Dienst, nicht "
              "die Nummern. Bitte dort nachziehen, statt eine Nummer zu raten.")
    return {"lagen": lagen,
            "quelle": {"art": "wms", "dienst": dienst,
                       "ebenen": {e["schluessel"]: angeboten[e["titel"]]
                                  for e in EBENEN},
                       "abgefragt_am": date.today().isoformat()},
            # Eine Dienstauskunft ist nicht hashbar und morgen eine andere.
            # Sie belegt, dass am Abfragetag etwas dastand — nicht mehr.
            "herkunft": "abgeleitet"}


# ------------------------------------------------------------------ Dateien --

def dateien_im_ordner(ordner: Path) -> dict[str, Path]:
    """Die fuenf Shapefiles im entpackten Archiv finden.

    Zugeordnet wird ueber den Stammnamen, und was sich nicht eindeutig
    zuordnen laesst, bleibt liegen: eine Datei, die versehentlich als
    „festgesetzt" gelesen wird, erzeugt ein Bauverbot, das es nicht gibt.
    """
    ordner = Path(ordner)
    vorhanden = sorted(ordner.rglob("*.shp"))
    if not vorhanden:
        raise SystemExit(
            f"{ordner}: keine .shp-Datei gefunden. Das Archiv liegt unter\n"
            f"    {ARCHIV}\n  und muss vor der Abfrage entpackt werden.")
    raus: dict[str, Path] = {}
    mehrdeutig: list[str] = []
    for ebene in EBENEN:
        if not ebene["dateimuster"]:
            continue
        passend = [p for p in vorhanden
                   if any(m in p.stem.lower() for m in ebene["dateimuster"])]
        if len(passend) == 1:
            raus[ebene["schluessel"]] = passend[0]
        elif len(passend) > 1:
            mehrdeutig.append(f"{ebene['titel']}: "
                              + ", ".join(p.name for p in passend))
    if mehrdeutig:
        raise SystemExit(
            "Mehrere Dateien passen auf dieselbe Ebene:\n    "
            + "\n    ".join(mehrdeutig)
            + "\n  Zugeordnet wird hier nicht auf Verdacht — eine falsch "
              "gelesene Datei erzeugt ein Bauverbot, das es nicht gibt. "
              "Bitte das Muster in EBENEN schaerfen.")
    return raus


def aus_ordner(ordner: Path, punkt: tuple[float, float]) -> dict:
    dateien = dateien_im_ordner(ordner)
    lagen, belege, ohne_datei, nur_dienst = {}, {}, [], []
    for ebene in EBENEN:
        if ebene.get("nur_dienst"):
            nur_dienst.append(ebene["titel"])
            continue
        shp = dateien.get(ebene["schluessel"])
        if shp is None:
            ohne_datei.append(ebene["titel"])
            continue
        try:
            treffer = punkt_abfragen(shp, punkt)
        except ShapefileFehler as e:
            raise SystemExit(f"{shp.name}: {e}")
        lagen[ebene["schluessel"]] = [t["attribute"] for t in treffer]
        belege[ebene["schluessel"]] = {
            "datei": shp.name, "sha256": f"sha256:{sha256(shp)}",
            "dbf_sha256": f"sha256:{sha256(shp.with_suffix('.dbf'))}"}
    # Registerwert aus gehashten Dateien: amtlich (DR-0020 Nachtrag IV, #160).
    # Ohne gelesene Datei kein Beleg, also keine Aussage.
    return HK.mit_beleg({"lagen": lagen,
            "quelle": {"art": "dateien", "ordner": str(ordner),
                       "belege": belege,
                       # Eine Ebene ohne Datei ist keine Ebene ohne Treffer.
                       # Der Unterschied steht in der Auskunft, damit ihn
                       # niemand fuer ein „nichts gefunden" haelt. Und eine
                       # Ebene, die es im Archiv gar nicht gibt, ist wieder
                       # etwas anderes als eine fehlende Datei.
                       "ohne_datei": ohne_datei,
                       "nur_im_dienst": nur_dienst,
                       "abgefragt_am": date.today().isoformat()},
            }, HK.NICHT_ABLEITBAR)


# ------------------------------------------------------------------ Auskunft --

def _beschreibe(ebene: dict, attribute: dict) -> dict:
    werte, zuordnung = pa.lies_felder(attribute, FELDER, PRUEFER)
    return {"ebene": ebene["schluessel"], "bezeichnung": ebene["titel"],
            "werte": werte, "gelesen_aus": zuordnung,
            "attribute": attribute}


def ergebnis(rohtreffer: dict, punkt: tuple[float, float]) -> dict:
    lagen = rohtreffer["lagen"]
    treffer, befunde = [], []
    for ebene in EBENEN:
        for attribute in lagen.get(ebene["schluessel"]) or []:
            t = _beschreibe(ebene, attribute)
            treffer.append(t)
            gewaesser = t["werte"].get("gewaesser")
            wo = f" ({gewaesser})" if gewaesser else ""
            befund = {"art": ebene["ampel"], "regel": "Überschwemmungsgebiet",
                      "ebene": ebene["schluessel"],
                      "text": f"Das Grundstück liegt im Bereich "
                              f"„{ebene['titel']}\"{wo}.",
                      "rechtsfolge": ebene["rechtsfolge"],
                      "grundlage": ebene["grundlage"]}
            if ebene["ausnahme"]:
                befund["ausnahme"] = ebene["ausnahme"]
            if t["werte"].get("verordnung"):
                befund["verordnung"] = t["werte"]["verordnung"]
            if t["werte"].get("datum"):
                befund["stand"] = t["werte"]["datum"]
            # Der Datensatz sagt, welche Bezirksregierung die Verordnung
            # erlassen hat — bisher wurde das Feld gelesen und weggeworfen.
            # Es ist die Stelle, an die eine Voranfrage geht.
            amt = bezirksregierung(t["werte"].get("bezirksregierung"))
            if amt:
                befund["behoerde"] = amt
            befunde.append(befund)
    schwerste = ("rot" if any(b["art"] == "rot" for b in befunde)
                 else "gelb" if any(b["art"] == "gelb" for b in befunde)
                 else "gruen")
    return {
        "format": FORMAT, "version": VERSION, "datenklasse": "K1",
        "punkt": {"utm32_e": round(punkt[0], 2), "utm32_n": round(punkt[1], 2),
                  "crs": CRS_QUELLE},
        "bebaubarkeit": schwerste,
        "bauverbot": any(b["art"] == "rot" for b in befunde),
        "treffer": treffer,
        "befunde": befunde,
        "geprueft": [e["titel"] for e in EBENEN
                     if e["titel"] not in (rohtreffer["quelle"].get("nur_im_dienst") or [])
                     and e["titel"] not in (rohtreffer["quelle"].get("ohne_datei") or [])],
        "nicht_geprueft": NICHT_AUSGEWERTET,
        "quelle": {**rohtreffer["quelle"], "herausgeber": QUELLE,
                   "lizenz": LIZENZ, "fundstelle": FUNDSTELLE},
        "herkunft": rohtreffer["herkunft"],
        "vorbehalt":
            "Eine Punktauskunft aus einer Flächendatei, kein Bescheid. Ein "
            "Verbot nach § 78 Absatz 4 WHG ist kein Bauverbot ohne Ausweg: "
            "§ 78 Absatz 5 WHG lässt die Genehmigung im Einzelfall zu. "
            "Entschieden wird das von der zuständigen Wasserbehörde, nicht "
            "hier. Umgekehrt heißt „kein Treffer\" nicht hochwasserfrei — "
            "außerhalb festgesetzter Gebiete können Risikogebiete nach "
            "§ 78b WHG liegen, und Starkregen kennt überhaupt kein "
            "Überschwemmungsgebiet.",
    }


def bericht(e: dict) -> str:
    z = ["Ueberschwemmungsgebiete NRW",
         "=" * 60,
         f"  Punkt {e['punkt']['utm32_e']:.2f} / {e['punkt']['utm32_n']:.2f} "
         f"({e['punkt']['crs']})",
         f"  Herkunft: {e['herkunft']}  —  {e['quelle']['art']}", ""]
    if not e["befunde"]:
        z += ["  Kein Treffer in den geprueften Ebenen:",
              *[f"    - {t}" for t in e["geprueft"]], ""]
    for b in e["befunde"]:
        marke = {"rot": "[!]", "gelb": "[~]", "hinweis": "[i]"}[b["art"]]
        z.append(f"  {marke} {b['text']}")
        z.append(f"      {b['rechtsfolge']}")
        if b.get("ausnahme"):
            z.append(f"      Ausnahme: {b['ausnahme']}")
        if b.get("verordnung"):
            z.append(f"      Verordnung: {b['verordnung']}"
                     + (f" vom {b['stand']}" if b.get("stand") else ""))
        if b.get("behoerde"):
            # „Erlassen hat sie" braucht eine Verordnung. Ein ermitteltes
            # Gebiet hat keine — dort ist die Bezirksregierung die Stelle,
            # die den Eintrag fuehrt, und mehr sagt der Datensatz nicht.
            z.append(f"      Erlassen hat sie: {b['behoerde']}"
                     if b.get("verordnung") else
                     f"      Im Datensatz geführt von: {b['behoerde']}")
        z.append("")
    nur_dienst = (e["quelle"].get("nur_im_dienst") or [])
    if nur_dienst:
        z += ["  Diese Ebenen fuehrt das Archiv nicht — sie gibt es nur im",
              "  Kartendienst (--wms). Beide tragen kein Bauverbot:",
              *[f"    - {t}" for t in nur_dienst], ""]
    fehlend = (e["quelle"].get("ohne_datei") or [])
    if fehlend:
        z += ["  ACHTUNG — zu diesen Ebenen lag keine Datei vor, sie sind also",
              "  nicht geprueft und nicht etwa ohne Treffer:",
              *[f"    - {t}" for t in fehlend], ""]
    z += [f"  {e['vorbehalt']}", "",
          f"  Quelle: {e['quelle']['herausgeber']}", f"  {e['quelle']['lizenz']}"]
    return "\n".join(z)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--kontext", help="kontext.json — liefert den Punkt")
    p.add_argument("--punkt", help="E,N in EPSG:25832 statt --kontext")
    p.add_argument("--ordner", help="Ordner mit den entpackten Shapefiles")
    p.add_argument("--wms", action="store_true",
                   help="statt der Dateien den Dienst fragen (abgeleitet)")
    p.add_argument("--ebenen", action="store_true",
                   help="nur zeigen, was der Dienst anbietet")
    p.add_argument("--felder", metavar="ORDNER",
                   help="die Feldnamen der Dateien zeigen statt abzufragen")
    p.add_argument("--output", help="Ergebnis als JSON")
    args = p.parse_args(argv)

    if args.ebenen:
        for titel, name in sorted(ebenen_des_dienstes().items()):
            gewertet = next((e["schluessel"] for e in EBENEN
                             if e["titel"] == titel), None)
            print(f"  {name:>3}  {titel}"
                  + (f"   -> {gewertet}" if gewertet
                     else f"   -> nicht ausgewertet"))
        return 0

    if args.felder:
        # Nachsehen statt vermuten. Was hier herauskommt, gehoert nach FELDER
        # und in die Pruefung — nicht in eine Annahme.
        dateien = dateien_im_ordner(Path(args.felder))
        alle = sorted(Path(args.felder).rglob("*.shp"))
        zugeordnet = {v.name for v in dateien.values()}
        for schluessel, shp in dateien.items():
            with open(shp.with_suffix(".dbf"), "rb") as fh:
                from .shapefile import dbf_felder
                kopf = dbf_felder(fh, shp.with_suffix(".cpg")
                                  if shp.with_suffix(".cpg").exists() else None)
            namen = [f["name"] for f in kopf["felder"]]
            print(f"  {schluessel:<22} {shp.name}")
            print(f"      {kopf['saetze']} Saetze, Felder: " + ", ".join(namen))
        offen = [p.name for p in alle if p.name not in zugeordnet]
        if offen:
            print("\n  Keiner Ebene zugeordnet (und damit nicht abgefragt):")
            for n in offen:
                print(f"      {n}")
            print("      Wenn eine davon gebraucht wird, gehoert ihr Stammname "
                  "in EBENEN['dateimuster'].")
        return 0

    if args.punkt:
        teile = args.punkt.replace(";", ",").split(",")
        punkt = (float(teile[0]), float(teile[1]))
    elif args.kontext:
        punkt, _ = pa.punkt_aus_kontext(Path(args.kontext))
    else:
        raise SystemExit("Ohne --kontext oder --punkt gibt es keinen Ort.")

    if args.ordner and args.wms:
        raise SystemExit("--ordner und --wms zugleich: das eine ist der "
                         "nachweistaugliche Weg, das andere der schnelle. "
                         "Bitte einen waehlen.")
    if args.ordner:
        roh = aus_ordner(Path(args.ordner), punkt)
    elif args.wms:
        roh = aus_wms(punkt)
    else:
        raise SystemExit(
            "Weder --ordner noch --wms. Der Dateiweg ist der belegbare:\n"
            f"    {ARCHIV}\n"
            "  entpacken und mit --ordner darauf zeigen. --wms fragt den "
            "Dienst und liefert eine abgeleitete Auskunft.")
    e = ergebnis(roh, punkt)
    print(bericht(e))
    if args.output:
        Path(args.output).write_text(json.dumps(e, ensure_ascii=False, indent=1),
                                     encoding="utf-8")
        print(f"\n{args.output} geschrieben")
    return 0


if __name__ == "__main__":
    sys.exit(main())
