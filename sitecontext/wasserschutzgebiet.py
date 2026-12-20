#!/usr/bin/env python3
"""Trinkwasser- und Heilquellenschutzgebiete NRW — was darf hier noch gebaut werden?

Das zweite K.-o.-Kriterium nach den Überschwemmungsgebieten, und es sagt
etwas anderes: dort verbietet ein Gesetz (§ 78 WHG), hier verbietet eine
**Verordnung**, und zwar für jedes Gebiet eine andere.

§ 51 WHG erlaubt der Landesregierung, Wasserschutzgebiete festzusetzen;
§ 52 WHG sagt, dass die Schutzgebietsverordnung Handlungen verbieten oder
einschränken kann. Was genau verboten ist, steht nirgendwo im Gesetz — es
steht in der Verordnung der Bezirksregierung. Deshalb nennt dieses Modul
**die Verordnung**: ihr Datum und die Behörde, die sie erlassen hat. Das ist
die eigentliche Auskunft; alles andere wäre eine Behauptung über einen Text,
den dieses Werkzeug nicht gelesen hat.

Die Zonen, nach fallender Schärfe:

* **Zone I** — der Fassungsbereich, unmittelbar um die Brunnen. Praktisch
  jede bauliche Nutzung ausgeschlossen, oft eingezäunt und im Eigentum des
  Wasserversorgers.
* **Zone II** — die engere Schutzzone, bemessen nach der 50-Tage-Linie des
  Grundwassers. Die Errichtung baulicher Anlagen ist hier in aller Regel
  verboten.
* **Zone III, III A, III B** — die weitere Schutzzone. Einschränkungen statt
  Verbot: Wohnbebauung ist dort häufig zulässig, aber an Auflagen gebunden
  (Abwasserleitungen, Versickerung, wassergefährdende Stoffe, Tiefgründung).
* **Zone IV** — bei Heilquellen die quantitative Schutzzone.

Zwei Dinge, die dieses Modul **nicht** tut: es liest die Verordnung nicht,
und es entscheidet nicht. § 52 Absatz 1 Satz 2 WHG kennt die Befreiung —
die Behörde kann eine Ausnahme erteilen, wenn der Schutzzweck nicht
gefährdet wird, und sie **muss** sie erteilen, wenn sonst eine unzumutbare
Eigentumsbeschränkung entstünde. Wer hier „geht nicht" liest, liest etwas,
das nicht dasteht.

    python3 wasserschutzgebiet.py --kontext kontext.json --ordner ../daten/wsg
    python3 wasserschutzgebiet.py --kontext kontext.json --wms
    python3 wasserschutzgebiet.py --felder ../daten/wsg

ACHTUNG — LIZENZ UNGEKLÄRT (Stand 03.10.2026). Die Überschwemmungsgebiete
stehen ausdrücklich unter Datenlizenz Deutschland – Zero – 2.0. Dieser
Datensatz nennt **keine** Lizenz, weder in der Metadatei noch im
Verzeichnis, und die Nutzungsbedingungen des Kartendienstes sagen:
„Kommerzielle Verwendungen sind kostenpflichtig und erfordern die
Genehmigung des Herausgebers." Für ein Werkzeug, das kommerziell betrieben
werden soll, ist das nicht geklärt. Dieser Bestand gehört deshalb **nicht**
zu den landesweiten Beständen, die `holen.py --fehlende` automatisch auf
einen Server zieht: er wird einzeln geholt, von Hand, zum Prüfen.

Nur Standardbibliothek.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path

from . import punktauskunft as pa
from .behoerden import BEZIRKSREGIERUNGEN, behoerde  # noqa: F401 — Teil
from . import herkunft as HK
from .belege import sha256
from .shapefile import ShapefileFehler, punkt_abfragen

FORMAT = "firn-wasserschutzgebiet"
VERSION = "0.1"
CRS_QUELLE = "EPSG:25832"
WMS = "https://www.wms.nrw.de/umwelt/wasser/wsg"
# Herausgeber und Lizenz belegt am 15.11.2026 (Chat 08, von Chat 01 gegengelesen):
# Metadaten im Geoportal.NRW (ISO 83bde471-df87-4d9c-ab3b-96f50b103a24): verwaltende
# Stelle LANUK, Kontakt die Bezirksregierungen; Datensatzseite (FUNDSTELLE): Datenlizenz
# Deutschland Zero 2.0. Die Lizenz gilt fuer die DATEI. Der Kartendienst (WMS) behaelt
# kommerzielle Nutzung dem Herausgeber vor — der oeffentliche Lauf liest deshalb nur
# die Datei, nie den Kartendienst (Chat 01, 15.11.2026).
QUELLE = "Landesamt für Natur, Umwelt und Klima Nordrhein-Westfalen"
FUNDSTELLE = ("https://www.opengeodata.nrw.de/produkte/umwelt_klima/wasser/"
              "trinkwasser/wasserschutzgebiete/")
ARCHIV = FUNDSTELLE + "Wasserschutzgebiete-NRW_EPSG25832_Shape.zip"
LIZENZ = "Datenlizenz Deutschland – Zero – Version 2.0"

# Die vier Ebenen **des Kartendienstes**. Fuer den Dateiweg sind sie
# bedeutungslos: dort werden alle Dateien gelesen und jeder Satz nach seinem
# eigenen `status` eingeordnet. Ein Dateiname ist keine Auskunft.
#
# `status` F/P steht fuer festgesetzt und
# geplant — dieselbe Unterscheidung wie festgesetzt und vorlaeufig gesichert
# bei den Ueberschwemmungsgebieten, aber mit anderer Rechtsfolge: eine
# geplante Verordnung gilt noch nicht. § 52 Absatz 2 WHG laesst dafuer
# vorlaeufige Anordnungen zu, bis zu drei Jahre und einmal um ein Jahr
# verlaengerbar.
EBENEN = [
    {"schluessel": "trinkwasser_fest", "titel": "Trinkwasser festgesetzt",
     "status": "F",
     "art": "Trinkwasserschutzgebiet",
     "grundlage": "§ 51 Absatz 1 WHG — durch Rechtsverordnung festgesetzt"},
    {"schluessel": "trinkwasser_geplant", "titel": "Trinkwasser geplant",
     "status": "P",
     "art": "Trinkwasserschutzgebiet in Ausweisung",
     "grundlage": "noch nicht festgesetzt. § 52 Absatz 2 WHG lässt bis zur "
                  "Festsetzung vorläufige Anordnungen zu — ob eine gilt, "
                  "sagt die zuständige Behörde"},
    {"schluessel": "heilquelle_fest", "titel": "Heilquellen fest",
     "status": "F",
     "art": "Heilquellenschutzgebiet",
     "grundlage": "§ 53 Absatz 4 WHG in Verbindung mit § 51 WHG"},
    {"schluessel": "heilquelle_geplant", "titel": "Heilquellen geplant",
     "status": "P",
     "art": "Heilquellenschutzgebiet in Ausweisung",
     "grundlage": "noch nicht festgesetzt"},
]

# Die Zone entscheidet, nicht das Gebiet. Werte nachgesehen am 03.10.2026 am
# Dienst (GetFeatureInfo, Gebiete Chorbusch / Weiler / Leverkusen-Hitdorf):
# `zone_` fuehrt "1", "2", "3A", "3B", `zone_roemisch` "I", "II", "III A",
# "III B". Die Metadatei der Shapefile-Abgabe nennt dagegen `wsg_zone` —
# zwei Schemata fuer denselben Bestand, wie schon bei den
# Ueberschwemmungsgebieten. Deshalb beide als Kandidaten, und `--felder`
# zeigt, was wirklich in der Datei steht.
ZONEN = {
    "1": {"ampel": "rot", "name": "Zone I (Fassungsbereich)",
          "folge": "Der Fassungsbereich unmittelbar um die Brunnen. Hier ist "
                   "praktisch jede bauliche Nutzung ausgeschlossen; die "
                   "Fläche steht regelmäßig im Eigentum des Wasserversorgers "
                   "und ist eingezäunt."},
    "2": {"ampel": "rot", "name": "Zone II (engere Schutzzone)",
          "folge": "Bemessen nach der 50-Tage-Linie des Grundwassers. Die "
                   "Errichtung baulicher Anlagen ist hier in aller Regel "
                   "verboten."},
    "3": {"ampel": "gelb", "name": "Zone III (weitere Schutzzone)",
          "folge": "Einschränkungen statt Verbot: Wohnbebauung ist häufig "
                   "zulässig, aber an Auflagen gebunden — dichte "
                   "Abwasserleitungen, Beschränkungen bei Versickerung, "
                   "wassergefährdenden Stoffen und Gründungstiefe."},
    "4": {"ampel": "gelb", "name": "Zone IV",
          "folge": "Bei Heilquellen die quantitative Schutzzone: sie schützt "
                   "die Schüttung, nicht die Beschaffenheit. Eingriffe in "
                   "den Untergrund sind der kritische Punkt."},
}


def zone_einordnen(roh: str) -> dict:
    """Aus „III B", „3B", „Zone 2" die Stufe machen — ohne zu raten.

    Entscheidend ist die Hauptzahl; A und B teilen Zone III nur weiter auf
    und aendern die Rechtsfolge nicht. Was sich nicht zuordnen laesst, wird
    nicht stillschweigend als harmlos behandelt: es bekommt eine gelbe
    Meldung und steht als unbekannt in der Auskunft.
    """
    text = str(roh or "").strip().upper().replace("ZONE", "").strip()
    stufe = None
    if text.startswith("IV") or text.startswith("4"):
        stufe = "4"
    elif text.startswith("III") or text.startswith("3"):
        stufe = "3"
    elif text.startswith("II") or text.startswith("2"):
        stufe = "2"
    elif text.startswith("I") or text.startswith("1"):
        stufe = "1"
    if stufe is None:
        return {"stufe": None, "ampel": "gelb", "roh": str(roh or ""),
                "name": f"Zone {roh}" if roh else "Zone nicht angegeben",
                "folge": "Diese Zonenbezeichnung kennt das Werkzeug nicht. "
                         "Welche Beschränkungen gelten, steht in der "
                         "Schutzgebietsverordnung — hier hilft nur, sie zu "
                         "lesen.",
                "unbekannt": True}
    return {"stufe": stufe, "roh": str(roh or ""), **ZONEN[stufe],
            "unterzone": text if text not in (stufe, ZONEN[stufe]["name"]) else ""}


FELDER = {
    "gebietsname": ["name", "NAME", "gebietsname"],
    "gebietsnummer": ["gebiet", "GEBIET", "ms_cd_pd", "eu_cd_pd"],
    "zone": ["zone_roemisch", "zone_", "wsg_zone", "ZONE", "zone"],
    "status": ["status", "areastatus", "STATUS"],
    "art": ["typ", "prot_type", "TYP"],
    "verordnung_datum": ["datum_verordnung", "guelt_seit",
                         "gueltig_seit", "datum"],
    "zustaendig": ["zustaendig", "behoerde", "BEHOERDE"],
    "gueltig_bis": ["gueltig_bis", "guelt_bis"],
}

PRUEFER = {"verordnung_datum": pa.als_datum,
           "gueltig_bis": pa.als_datum}


# ------------------------------------------------------------------ Lesen --

def aus_wms(punkt: tuple[float, float], dienst: str = WMS,
            umkreis_m: float = 1.0) -> dict:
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
              "die Nummern.")
    saetze = []
    for ebene in EBENEN:
        for a in lagen.get(ebene["schluessel"]) or []:
            # Die Ebene des Dienstes ist eine Zusatzangabe, kein Ersatz fuer
            # das, was im Satz steht — `status` schlaegt sie.
            saetze.append({"_ebene": ebene["schluessel"], **a})
    return {"saetze": saetze,
            "quelle": {"art": "wms", "dienst": dienst,
                       "ebenen": sorted(lagen),
                       "abgefragt_am": date.today().isoformat()},
            "herkunft": "abgeleitet"}


def aus_ordner(ordner: Path, punkt: tuple[float, float]) -> dict:
    """Aus den Dateien lesen — und zwar aus **allen**, die dort liegen.

    Die erste Fassung ordnete Dateien ueber ihren Stammnamen einer Ebene zu
    und uebersprang Ebenen, fuer die sie keine fand. Am 03.10.2026 kam im
    Betrieb heraus, wohin das fuehrt: in Muenster passte kein einziger
    Dateiname auf meine Muster, geprueft wurde deshalb nichts — und die
    Auskunft sagte trotzdem „belegt: in keinem Wasserschutzgebiet".
    Zuversichtlich und falsch, die gefaehrlichste Form.

    Zwei Lehren stecken darin. Erstens: **der Dateiname ist keine Auskunft.**
    Wie das Land seine Dateien nennt, ist seine Sache; was darin steht, sagen
    die Saetze selbst — `status` fuehrt F oder P, und die Zone steht im Satz.
    Zweitens: **eine Ebene ohne Datei ist nicht geprueft.** Was nicht gelesen
    wurde, darf nicht als „kein Treffer" durchgehen, und wenn gar nichts
    gelesen wurde, gibt es keine Auskunft, sondern einen Abbruch.
    """
    ordner = Path(ordner)
    dateien = sorted(ordner.rglob("*.shp"))
    if not dateien:
        raise SystemExit(
            f"{ordner}: keine .shp-Datei gefunden. Das Archiv liegt unter\n"
            f"    {ARCHIV}\n  und muss vor der Abfrage entpackt werden.")
    saetze, belege, gelesen = [], {}, []
    for shp in dateien:
        try:
            treffer = punkt_abfragen(shp, punkt)
        except ShapefileFehler as e:
            raise SystemExit(f"{shp.name}: {e}")
        saetze += [t["attribute"] for t in treffer]
        belege[shp.stem] = {"datei": shp.name,
                            "sha256": f"sha256:{sha256(shp)}",
                            "dbf_sha256": f"sha256:{sha256(shp.with_suffix('.dbf'))}"}
        gelesen.append(shp.name)
    # Registerwert aus gehashten Dateien: amtlich (DR-0020 Nachtrag IV, #160).
    # Ohne gelesene Datei kein Beleg, also keine Aussage.
    return HK.mit_beleg({"saetze": saetze,
            "quelle": {"art": "dateien", "ordner": str(ordner),
                       "belege": belege, "dateien": gelesen,
                       "abgefragt_am": date.today().isoformat()},
            }, HK.NICHT_ABLEITBAR)


# --------------------------------------------------------------- Auskunft --

def _lies(attribute: dict) -> dict:
    werte, woher = pa.lies_felder(attribute, FELDER, PRUEFER)
    return {"werte": werte, "gelesen_aus": woher, "attribute": attribute}


def ergebnis(rohtreffer: dict, punkt: tuple[float, float]) -> dict:
    treffer, befunde = [], []
    for attribute in rohtreffer["saetze"]:
        gelesen = _lies(attribute)
        w = gelesen["werte"]
        zone = zone_einordnen(w.get("zone", ""))
        # Was im Satz steht, entscheidet. Die Ebene des Dienstes und erst
        # recht der Dateiname sind nur Verpackung.
        status = (w.get("status") or "").strip().upper()[:1]
        geplant = status == "P"
        art = w.get("art", "").strip().upper()[:1]
        bezeichnung = {"S": "Heilquellenschutzgebiet",
                       "T": "Trinkwasserschutzgebiet"}.get(art,
                                                           "Wasserschutzgebiet")
        if geplant:
            bezeichnung += " in Ausweisung"
        ampel = "gelb" if (geplant and zone["ampel"] == "rot") else zone["ampel"]
        amt = behoerde(w.get("zustaendig", ""))
        verordnung = w.get("verordnung_datum", "")
        treffer.append({"zone": zone, "status": status or "unbekannt",
                        "bezeichnung": bezeichnung, **gelesen})
        teile = [f"Das Grundstück liegt im {bezeichnung}"
                 + (f" „{w['gebietsname']}\"" if w.get("gebietsname") else "")
                 + f", {zone['name']}.", zone["folge"]]
        if geplant:
            teile.append("Die Verordnung ist noch nicht in Kraft — das Gebiet "
                         "ist in Ausweisung. § 52 Absatz 2 WHG lässt bis "
                         "dahin vorläufige Anordnungen zu.")
        elif not status:
            teile.append("Ob die Verordnung in Kraft ist, sagt dieser Satz "
                         "nicht — das Feld fehlt. Die Behörde weiß es.")
        # „erlassen von der Untere Wasserbehoerde" — der Kasus bricht, sobald
        # die Behoerde kein Kreis ist. Also kasusfrei: Doppelpunkt statt
        # Praeposition.
        teile.append(
            "Was genau verboten oder beschränkt ist, steht nicht im Gesetz, "
            "sondern in der Schutzgebietsverordnung"
            + (f" vom {verordnung}" if verordnung else "")
            + ". Sie ist die Unterlage, die hier gelesen werden muss."
            + (f" Erlassen hat sie: {amt}." if amt else ""))
        befunde.append({
            "art": ampel, "regel": "Wasserschutzgebiet",
            "zone": zone.get("stufe"), "status": status or "unbekannt",
            "text": " ".join(teile),
            "grundlage": "§ 51 Absatz 1 WHG — Wasserschutzgebiete werden "
                         "durch Rechtsverordnung festgesetzt; § 52 Absatz 1 "
                         "WHG erlaubt ihr, Handlungen zu verbieten oder "
                         "einzuschränken",
            "ausnahme":
                "§ 52 Absatz 1 Satz 2 WHG — die zuständige Behörde kann "
                "Ausnahmen zulassen, wenn der Schutzzweck nicht gefährdet "
                "wird, und sie muss befreien, wenn sonst eine unzumutbare "
                "Beschränkung des Eigentums entstünde.",
            "verordnung": verordnung, "behoerde": amt,
            "gebiet": w.get("gebietsname", "")})
    schwerste = ("rot" if any(b["art"] == "rot" for b in befunde)
                 else "gelb" if any(b["art"] == "gelb" for b in befunde)
                 else "gruen")
    q = rohtreffer["quelle"]
    # Was geprueft wurde, wird benannt — und zwar das, was wirklich gelesen
    # wurde, nicht die Ebenen, die dieses Werkzeug sich vorstellt.
    if q["art"] == "dateien":
        geprueft = q.get("dateien") or []
        wie = f"{len(geprueft)} Datei(en) des Landesdatensatzes"
    else:
        geprueft = q.get("ebenen") or []
        wie = f"{len(geprueft)} Ebene(n) des Kartendienstes"
    return {
        "format": FORMAT, "version": VERSION, "datenklasse": "K1",
        "punkt": {"utm32_e": round(punkt[0], 2), "utm32_n": round(punkt[1], 2),
                  "crs": CRS_QUELLE},
        "bebaubarkeit": schwerste,
        "bauverbot": any(b["art"] == "rot" for b in befunde),
        "treffer": treffer, "befunde": befunde,
        "geprueft": geprueft, "geprueft_wie": wie,
        "quelle": {**q, "herausgeber": QUELLE, "lizenz": LIZENZ,
                   "fundstelle": FUNDSTELLE},
        "herkunft": rohtreffer["herkunft"],
        "vorbehalt":
            "Eine Punktauskunft aus einer Flächendatei, kein Bescheid. Die "
            "Verbote stehen in der Schutzgebietsverordnung des jeweiligen "
            "Gebiets und nicht im Gesetz — dieses Werkzeug nennt die "
            "Verordnung, es liest sie nicht. § 52 Absatz 1 Satz 2 WHG kennt "
            "die Ausnahme und die Befreiung; wer hier „geht nicht\" liest, "
            "liest etwas, das nicht dasteht. Umgekehrt heißt „kein Treffer\" "
            "nicht, dass es keine wasserrechtlichen Auflagen gibt.",
    }


def bericht(e: dict) -> str:
    z = ["Wasserschutzgebiete NRW", "=" * 60,
         f"  Punkt {e['punkt']['utm32_e']:.2f} / {e['punkt']['utm32_n']:.2f} "
         f"({e['punkt']['crs']})",
         f"  Herkunft: {e['herkunft']}  —  {e['quelle']['art']}", ""]
    if not e["befunde"]:
        z += [f"  Kein Treffer. Geprueft wurden {e['geprueft_wie']}:",
              *[f"    - {t}" for t in e["geprueft"]], ""]
    for b in e["befunde"]:
        marke = {"rot": "[!]", "gelb": "[~]", "hinweis": "[i]"}[b["art"]]
        z.append(f"  {marke} {b['text']}")
        z.append(f"      {b['grundlage']}")
        z.append(f"      Ausnahme: {b['ausnahme']}")
        z.append("")
    z += [f"  {e['vorbehalt']}", "",
          f"  LIZENZ: {e['quelle']['lizenz']}", "",
          f"  Quelle: {e['quelle']['herausgeber']}"]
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
        for titel, name in sorted(pa.ebenen_des_dienstes(WMS).items()):
            gewertet = next((e["schluessel"] for e in EBENEN
                             if e["titel"] == titel), None)
            print(f"  {name:>3}  {titel}"
                  + (f"   -> {gewertet}" if gewertet else "   -> nicht ausgewertet"))
        return 0

    if args.felder:
        from .shapefile import dbf_felder
        ordner = Path(args.felder)
        dateien = sorted(ordner.rglob("*.shp"))
        if not dateien:
            raise SystemExit(f"{ordner}: keine .shp-Datei gefunden.")
        for shp in dateien:
            cpg = shp.with_suffix(".cpg")
            with open(shp.with_suffix(".dbf"), "rb") as fh:
                kopf = dbf_felder(fh, cpg if cpg.exists() else None)
            print(f"  {shp.name}")
            print(f"      {kopf['saetze']} Saetze, Felder: "
                  + ", ".join(f["name"] for f in kopf["felder"]))
        print("\n  Alle Dateien werden gelesen — die Zuordnung haengt nicht")
        print("  am Dateinamen, sondern am Feld `status` jedes Satzes.")
        return 0

    if args.punkt:
        teile = args.punkt.replace(";", ",").split(",")
        punkt = (float(teile[0]), float(teile[1]))
    elif args.kontext:
        punkt, _ = pa.punkt_aus_kontext(Path(args.kontext))
    else:
        raise SystemExit("Ohne --kontext oder --punkt gibt es keinen Ort.")

    if args.ordner and args.wms:
        raise SystemExit("--ordner und --wms zugleich: bitte einen waehlen.")
    if args.ordner:
        roh = aus_ordner(Path(args.ordner), punkt)
    elif args.wms:
        roh = aus_wms(punkt)
    else:
        raise SystemExit(
            "Weder --ordner noch --wms. Der Dateiweg ist der belegbare:\n"
            f"    {ARCHIV}\n  entpacken und mit --ordner darauf zeigen.")
    e = ergebnis(roh, punkt)
    print(bericht(e))
    if args.output:
        Path(args.output).write_text(json.dumps(e, ensure_ascii=False, indent=1),
                                     encoding="utf-8")
        print(f"\n{args.output} geschrieben")
    return 0


if __name__ == "__main__":
    sys.exit(main())
