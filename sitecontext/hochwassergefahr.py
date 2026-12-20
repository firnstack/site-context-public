#!/usr/bin/env python3
"""Hochwassergefahrenkarten NRW — was passiert, wo nichts festgesetzt ist.

Der dritte Hochwasserbestand, und er schließt die Lücke, die die beiden
anderen offen lassen. Die Auskunft sagt heute bei einem Punkt ohne Treffer:
*„kein Treffer heißt nicht hochwasserfrei — außerhalb festgesetzter Gebiete
können Risikogebiete nach § 78b WHG liegen."* Das war ehrlich und nutzlos.
Mit diesem Bestand wird daraus eine Aussage.

**§ 78b WHG** knüpft an genau diese Karten an: Risikogebiete außerhalb von
Überschwemmungsgebieten sind Gebiete, für die nach § 74 Absatz 2 WHG
Gefahrenkarten zu erstellen sind und die nicht nach § 76 Absatz 2 oder 3 als
Überschwemmungsgebiet festgesetzt sind. Die Rechtsfolge ist kein Verbot,
sondern eine Soll-Vorschrift: bauliche Anlagen **sollen** nur in einer dem
Hochwasserrisiko angepassten Bauweise errichtet werden (§ 78b Abs. 1 Nr. 2),
und die Gemeinde muss den Schutz von Leben und Gesundheit in der Abwägung
berücksichtigen (Nr. 1).

Zwei Szenarien nach § 74 Absatz 2 WHG:

* **mittlere Wahrscheinlichkeit (HQ100)** — das hundertjährliche Hochwasser.
  Dieselbe Schwelle, die § 76 Absatz 2 WHG für die Festsetzung vorgibt. Wer
  hier liegt und *nicht* in einem festgesetzten Gebiet, ist der Regelfall des
  § 78b.
* **niedrige Wahrscheinlichkeit (> HQ500) / Extremereignis** — was bei einem
  Ereignis jenseits der Bemessung geschieht. Keine eigene Rechtsfolge, aber
  seit 2021 die Frage, die jeder Käufer stellt.

Und je Szenario zwei Flächen, deren Unterschied das Entscheidende ist:

* **überflutetes Gebiet** — was tatsächlich unter Wasser steht, mit den
  vorhandenen Deichen und Mauern.
* **überflutetes Gebiet ohne technischen Hochwasserschutz** — was unter
  Wasser stünde, wenn die Schutzanlage nicht da wäre oder versagt.

Ein Grundstück, das nur in der zweiten Fläche liegt, ist heute trocken und
hängt an einem Bauwerk. Das ist keine juristische Kategorie, aber es ist die
Information, die einen Kaufpreis bewegt — und der Grund, warum die Düsseldorfer
Altstadt in keinem festgesetzten Überschwemmungsgebiet liegt.

    python3 hochwassergefahr.py --kontext kontext.json --ordner ../daten/hwrm
    python3 hochwassergefahr.py --kontext kontext.json --wms
    python3 hochwassergefahr.py --felder ../daten/hwrm
    python3 hochwassergefahr.py --ebenen

**Was die Flächen selbst sagen.** Zwei Felder, am 04.10.2026 am entpackten
Landesbestand nachgesehen — nicht vermutet:

    szenario    „mittlere Wahrscheinlichkeit" | „niedrige Wahrscheinlichkeit"
    ueberflutu  „ueberflutet (blau)" | „geschuetzt (gelb)"

Das zweite ist der Kern. „geschuetzt (gelb)" heißt: die Fläche wäre
überflutet, eine technische Hochwasserschutzanlage verhindert es. Bei HQ100
tragen **31.701 von 41.630 Flächen** diesen Wert — drei Viertel.

Bis zum 04.10.2026 las dieses Modul das nicht. Es ordnete jede Fläche einer
Datei zu und jede Datei einer Ebene, und meldete damit für drei Viertel der
HQ100-Flächen „liegt im überfluteten Gebiet" samt § 78b. Falsch, und zwar an
der Stelle, an der das Modul seinen einzigen eigenen Wert hat. Im Docstring
stand sogar ausdrücklich, der Dateiname sei hier ausnahmsweise die einzige
Auskunft — er war es nie.

Jetzt entscheidet der Satz, und der Dateiname ist nur der Rückfall für eine
Abgabe, die diese Felder nicht führt. `--felder` zeigt, was wirklich dasteht.

Quelle: Landesamt für Natur, Umwelt und Klima NRW, Datenlizenz Deutschland –
Zero – Version 2.0. Nur Standardbibliothek.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path

from . import punktauskunft as pa
from . import herkunft as HK
from .belege import sha256
from .shapefile import ShapefileFehler, punkt_abfragen

FORMAT = "firn-hochwassergefahr"
VERSION = "0.1"
CRS_QUELLE = "EPSG:25832"
WMS = "https://www.wms.nrw.de/umwelt/wasser/HW_Gefahrenkarte"
QUELLE = "Landesamt für Natur, Umwelt und Klima Nordrhein-Westfalen"
LIZENZ = "Datenlizenz Deutschland – Zero – Version 2.0"
FUNDSTELLE = ("https://www.opengeodata.nrw.de/produkte/umwelt_klima/wasser/"
              "hochwasser/hwrm/")

# Die Dateien des Archivs. Nur die Ueberschwemmungsgrenzen — die
# Flaechennutzungskarten (bis 255 MB) beantworten eine andere Frage, die
# Tiefen-GeoTIFFs sind in der Abgabe 22 Byte gross und damit leer.
# Nur die Namen. Pfad, Groesse und Stand stehen im Verzeichnis des
# Produkts und werden dort gelesen — ein hier eingetragener Unterordner
# „HQ100/" hat am 04.10.2026 auf dem Server einen 404 erzeugt, und eine
# zweite Stelle mit derselben Groesse waere die naechste Abweichung.
DATEIEN = {
    "hqhaeufig": "HQhaeufig-Ueberschwemmungsgrenzen_EPSG25832_Shape.zip",
    "hq100": "HQ100-Ueberschwemmungsgrenzen_EPSG25832_Shape.zip",
    "hqextrem": "HQextrem-Ueberschwemmungsgrenzen_EPSG25832_Shape.zip",
}

# Die Ebenen des Dienstes, nachgesehen am 03.10.2026. `_mw` ist die mittlere
# Wahrscheinlichkeit (HQ100), `_nw` die niedrige (Extremereignis).
EBENEN = [
    {"schluessel": "hqhaeufig_ueberflutet",
     "titel": "Grenze_der_ueberfluteten_Gebiete_hw",
     "szenario": "hqhaeufig", "geschuetzt": False},
    {"schluessel": "hqhaeufig_ohne_schutz",
     "titel": "Grenzen_ueberflutete_Gebiete_ohne_technischen_Hochwasserschutz_hw",
     "szenario": "hqhaeufig", "geschuetzt": True, "nur_dienst": True},
    {"schluessel": "hq100_ueberflutet",
     "titel": "Grenze_der_ueberfluteten_Gebiete_mw",
     "szenario": "hq100", "geschuetzt": False},
    {"schluessel": "hq100_ohne_schutz",
     "titel": "Grenzen_ueberflutete_Gebiete_ohne_technischen_Hochwasserschutz_mw",
     "szenario": "hq100", "geschuetzt": True, "nur_dienst": True},
    {"schluessel": "hqextrem_ueberflutet",
     "titel": "Grenze_der_ueberfluteten_Gebiete_nw",
     "szenario": "hqextrem", "geschuetzt": False},
    {"schluessel": "hqextrem_ohne_schutz",
     "titel": "Grenzen_ueberflutete_Gebiete_ohne_technischen_Hochwasserschutz_nw",
     "szenario": "hqextrem", "geschuetzt": True, "nur_dienst": True},
]

SZENARIEN = {
    # Die haeufigsten Ereignisse zuerst — nach ihnen richtet sich, was
    # wirklich passiert, nicht nach dem seltensten.
    "hqhaeufig": {
        "name": "hohe Wahrscheinlichkeit (HQ10 bis HQ50)",
        "ampel": "rot",
        "folge": "Alle zehn bis fünfzig Jahre. Das ist kein Szenario mehr, "
                 "das ist die Nutzungsdauer eines Daches — ein Gebäude, das "
                 "sechzig Jahre stehen soll, erlebt dieses Hochwasser "
                 "mehrfach. Wo diese Fläche liegt, ist die Frage nicht, ob "
                 "angepasst gebaut wird, sondern ob hier gebaut wird.",
        "recht": "§ 78b Absatz 1 Nummer 2 WHG gilt auch hier; praktisch "
                 "wichtiger ist, dass ein Gebiet mit dieser Häufigkeit in "
                 "aller Regel bereits festgesetzt ist — dann greift § 78 "
                 "WHG und nicht § 78b",
    },
    "hq100": {
        "name": "mittlere Wahrscheinlichkeit (HQ100)",
        "ampel": "gelb",
        "folge": "Das hundertjährliche Hochwasser — dieselbe Schwelle, die "
                 "§ 76 Absatz 2 WHG für die Festsetzung eines "
                 "Überschwemmungsgebiets vorgibt.",
        "recht": "§ 78b Absatz 1 Nummer 2 WHG — außerhalb festgesetzter "
                 "Überschwemmungsgebiete sollen bauliche Anlagen nur in "
                 "einer dem Hochwasserrisiko angepassten Bauweise errichtet "
                 "oder erweitert werden; nach Nummer 1 ist der Schutz von "
                 "Leben und Gesundheit in der Abwägung der Gemeinde zu "
                 "berücksichtigen",
    },
    "hqextrem": {
        "name": "niedrige Wahrscheinlichkeit (Extremereignis, > HQ500)",
        "ampel": "hinweis",
        "folge": "Was bei einem Ereignis jenseits der Bemessung geschieht. "
                 "Keine eigene Rechtsfolge — aber die Frage, die seit 2021 "
                 "jeder Käufer und jeder Versicherer stellt.",
        "recht": "keine unmittelbare Rechtsfolge. Die Fläche gehört zu den "
                 "Gefahrenkarten nach § 74 Absatz 2 Nummer 1 WHG",
    },
}

# Attribute, falls die Dateien welche fuehren. Nicht nachgesehen — siehe
# Modulkopf. Was fehlt, fehlt; geraten wird nichts.
# Attributfelder fuehrt dieses Modul bewusst **nicht**. Die Auskunft steckt
# allein darin, ob der Punkt in einer Ebene liegt; welches Gewaesser die
# Flaeche erzeugt, steht hier nirgends in der Antwort. Eine Kandidatenliste
# „gewaessername, gewaesser, GEWAESSER, name, …" stand hier und wurde von
# niemandem gelesen — ein totes Feldverzeichnis ist die Vorstufe des
# naechsten geratenen Feldnamens. Wer das Gewaesser nennen will, sieht
# vorher nach, was wirklich in den Dateien steht:
#
#     python3 hochwassergefahr.py --felder ../daten/hwrm
#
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
            "Der Dienst fuehrt diese Ebenen nicht mehr: " + "; ".join(fehlend)
            + ".\n  Angeboten wird:\n"
            + "\n".join(f"    {t}" for t in sorted(angeboten))
            + "\n  Die Titel in EBENEN sind der Vertrag mit dem Dienst.")
    return {"lagen": lagen,
            "quelle": {"art": "wms", "dienst": dienst,
                       "geprueft": [e["titel"] for e in EBENEN],
                       "abgefragt_am": date.today().isoformat()},
            "herkunft": "abgeleitet"}


# Was im Satz steht, entscheidet. Der Dateiname ist der Rueckfall.
FELDER = {
    "szenario": ["szenario", "SZENARIO"],
    "lage": ["ueberflutu", "UEBERFLUTU", "ueberflutung", "lage"],
}


def _ebene_aus_satz(attribute: dict) -> str | None:
    """Szenario und Schutzlage aus dem Attributsatz — oder nichts.

    Der teuerste Fehler dieses Moduls stand darin, dass es diese Funktion
    nicht gab: „geschuetzt (gelb)" und „ueberflutet (blau)" liegen in
    derselben Datei, und wer nur den Dateinamen liest, macht aus drei
    Vierteln der HQ100-Flaechen ein Ueberschwemmungsgebiet, das keines ist.
    """
    werte, _ = pa.lies_felder(attribute, FELDER)
    sz = (werte.get("szenario") or "").lower()
    szenario = ("hohe" in sz and "hqhaeufig"
                or "mittlere" in sz and "hq100"
                or "niedrige" in sz and "hqextrem"
                or None)
    if szenario is None:
        return None
    lage = (werte.get("lage") or "").lower()
    if "geschuetzt" in lage or "geschützt" in lage:
        return f"{szenario}_ohne_schutz"
    if "ueberflutet" in lage or "überflutet" in lage:
        return f"{szenario}_ueberflutet"
    # Szenario ja, Lage nein: dann ist die Flaeche ueberflutet, denn eine
    # Abgabe ohne Schutzunterscheidung fuehrt nur diese. Geraten wird das
    # nicht — es wird gemeldet.
    return None


def _szenario_aus_name(stamm: str) -> tuple[str, bool] | None:
    """Welches Szenario und ob ohne technischen Schutz — aus dem Dateinamen.

    Nur noch der Rueckfall, wenn der Satz nichts sagt. Bis zum 04.10.2026
    war das der einzige Weg, und der Docstring behauptete, die Flaechen
    truegen ihre Bedeutung nicht im Satz. Sie tun es, in zwei Feldern, die
    nie jemand angesehen hat.
    """
    s = stamm.lower().replace(" ", "_")
    # § 74 Absatz 2 WHG kennt drei Wahrscheinlichkeiten, und die Abgabe
    # benennt ihre Dateien danach: "mittlere Wahrscheinlichkeit" ist HQ100,
    # "niedrige" das Extremereignis. Der Kartendienst kuerzt dieselben
    # Begriffe zu _mw und _nw ab — das haette hier stehen koennen, stand
    # aber nicht: gesucht wurde nur nach den Kuerzeln. Am 04.10.2026 hiessen
    # die entpackten Dateien auf dem Server
    # "ueberflutungsgrenzen_mittlere_wahrscheinlichkeit" und
    # "ueberflutungsgrenzen_niedrige Wahrscheinlichkeit" (ja, mit
    # Leerzeichen und grossem W) — keine davon wurde zugeordnet, und
    # Schritt 3e lieferte nichts.
    wahrscheinlich = "wahrscheinlich" in s
    # Reihenfolge: "hqhaeufig" enthaelt kein "hq100", aber "haeufig" ist
    # eindeutig genug. Geprueft wird vom Eindeutigen zum Allgemeinen.
    if "hqhaeufig" in s or "_hw" in s or (wahrscheinlich and "hohe" in s):
        return "hqhaeufig", _ohne_schutz(s)
    if "hq100" in s or "_mw" in s or (wahrscheinlich and "mittlere" in s):
        return "hq100", _ohne_schutz(s)
    if "extrem" in s or "_nw" in s or (wahrscheinlich and "niedrige" in s):
        return "hqextrem", _ohne_schutz(s)
    return None


def _ohne_schutz(stamm_klein: str) -> bool:
    return "ohne" in stamm_klein and "schutz" in stamm_klein


# Die dritte Wahrscheinlichkeit wurde bis zum 04.10.2026 nur erkannt, um
# sie auszuschliessen — "die Abgabe fuehrt es nicht", stand hier. Sie tut
# es: HQhaeufig-Ueberschwemmungsgrenzen, 149 MB, im selben Verzeichnis.
# Nachgesehen statt angenommen, und es ist der haerteste der drei Faelle.


def aus_ordner(ordner: Path, punkt: tuple[float, float]) -> dict:
    ordner = Path(ordner)
    dateien = sorted(ordner.rglob("*.shp"))
    if not dateien:
        raise SystemExit(
            f"{ordner}: keine .shp-Datei gefunden. Die Archive liegen unter\n"
            f"    {FUNDSTELLE}\n  und muessen entpackt werden.")
    lagen, belege, gelesen, unbekannt = {}, {}, [], []
    aus_satz, aus_name = 0, 0
    for shp in dateien:
        zuordnung = _szenario_aus_name(shp.stem)
        if zuordnung is None:
            unbekannt.append(shp.name)
            continue
        szenario, ohne_schutz = zuordnung
        rueckfall = f"{szenario}_{'ohne_schutz' if ohne_schutz else 'ueberflutet'}"
        try:
            treffer = punkt_abfragen(shp, punkt)
        except ShapefileFehler as e:
            raise SystemExit(f"{shp.name}: {e}")
        for eintrag in treffer:
            # Der Satz entscheidet. Der Dateiname ist der Rueckfall fuer
            # eine Abgabe, die die Felder nicht fuehrt.
            schluessel = _ebene_aus_satz(eintrag["attribute"])
            if schluessel:
                aus_satz += 1
            else:
                schluessel, _unused = rueckfall, None
                aus_name += 1
            lagen.setdefault(schluessel, []).append(eintrag["attribute"])
        belege[shp.stem] = {"datei": shp.name,
                            "sha256": f"sha256:{sha256(shp)}"}
        gelesen.append(shp.name)
    if not gelesen:
        raise SystemExit(
            f"{ordner}: keine der {len(dateien)} Dateien liess sich einem "
            f"Szenario zuordnen:\n    " + "\n    ".join(unbekannt)
            + "\n  Erwartet werden Namen, die HQ100 oder HQextrem nennen "
              "oder die mittlere beziehungsweise niedrige Wahrscheinlichkeit "
              "des § 74 Absatz 2 WHG. Geraten wird hier nicht: eine falsch "
              "zugeordnete Flaeche verschiebt die Wahrscheinlichkeit um den "
              "Faktor fuenf.")
    # Die Abgabe fuehrt die Schutzlage im Satz — solange sie das tut, gibt
    # es hier keine fehlende Ebene. Tut sie es nicht (aeltere Abgabe, andere
    # Felder), lief die Zuordnung ueber den Dateinamen, und dann ist die
    # Unterscheidung ueberflutet/geschuetzt wirklich nicht geprueft.
    ohne_datei = ([e["titel"] for e in EBENEN if e.get("nur_dienst")]
                  if aus_satz == 0 else [])
    # Registerwert aus gehashten Dateien: amtlich (DR-0020 Nachtrag IV, #160).
    # Ohne gelesene Datei kein Beleg, also keine Aussage.
    return HK.mit_beleg({"lagen": lagen,
            "quelle": {"art": "dateien", "ordner": str(ordner),
                       "belege": belege, "geprueft": gelesen,
                       "nicht_zugeordnet": unbekannt,
                       "nur_im_dienst": ohne_datei,
                       "aus_dem_satz": aus_satz,
                       "ueber_den_dateinamen": aus_name,
                       "abgefragt_am": date.today().isoformat()},
            }, HK.NICHT_ABLEITBAR)


# --------------------------------------------------------------- Auskunft --

def ergebnis(rohtreffer: dict, punkt: tuple[float, float],
             im_uesg: bool | None = None) -> dict:
    """Die Lage in den Gefahrenkarten — und was § 78b daraus macht.

    `im_uesg` ist die Antwort des Ueberschwemmungsgebiets-Schritts. § 78b
    gilt **ausserhalb** festgesetzter Gebiete; wer drinliegt, braucht ihn
    nicht, weil dort schon § 78 greift. Das Werkzeug hat beide Bestaende und
    kann das deshalb sagen, statt es offen zu lassen — aber nur, wenn die
    Antwort vorliegt. `None` heisst: nicht geprueft, und dann wird die Frage
    benannt und nicht beantwortet.
    """
    lagen = rohtreffer["lagen"]
    getroffen = {k: bool(v) for k, v in lagen.items() if v}
    # Ebenen, die dieser Weg nicht hat. Der Landesdatensatz fuehrt je
    # Szenario nur die Ueberschwemmungsgrenze; die Flaechen "ohne
    # technischen Hochwasserschutz" gibt es nur im Kartendienst.
    ohne_datei = rohtreffer["quelle"].get("nur_im_dienst") or []
    schutz_geprueft = not ohne_datei
    befunde, szenarien = [], {}
    for sz, angaben in SZENARIEN.items():
        ueberflutet = getroffen.get(f"{sz}_ueberflutet", False)
        ohne_schutz = getroffen.get(f"{sz}_ohne_schutz", False)
        if not (ueberflutet or ohne_schutz):
            continue
        # Nur in der Flaeche "ohne technischen Hochwasserschutz" zu liegen
        # heisst: heute trocken, und das haengt an einem Bauwerk.
        nur_bei_versagen = ohne_schutz and not ueberflutet
        szenarien[sz] = {"ueberflutet": ueberflutet,
                         "ohne_schutz": ohne_schutz,
                         "nur_bei_versagen": nur_bei_versagen}
        teile = []
        if nur_bei_versagen:
            teile.append(
                f"Bei einem Hochwasser {angaben['name']} bleibt das "
                f"Grundstück trocken — aber nur wegen einer technischen "
                f"Hochwasserschutzanlage. Ohne sie läge es im überfluteten "
                f"Gebiet.")
            teile.append("Das ist keine Rechtsfolge, sondern eine Abhängigkeit: "
                         "der Schutz ist so sicher wie das Bauwerk und seine "
                         "Unterhaltung. Wer die Anlage kennt, sollte ihren "
                         "Bemessungsfall und ihren Zustand kennen.")
            art = "hinweis" if sz == "hqextrem" else "gelb"
        else:
            teile.append(f"Das Grundstück liegt im überfluteten Gebiet bei "
                         f"einem Hochwasser {angaben['name']}.")
            teile.append(angaben["folge"])
            art = angaben["ampel"]
            if sz == "hq100":
                if im_uesg is True:
                    teile.append(
                        "Ein festgesetztes oder vorläufig gesichertes "
                        "Überschwemmungsgebiet liegt hier ohnehin — dann "
                        "gilt § 78 WHG und nicht § 78b.")
                elif im_uesg is False:
                    teile.append(
                        "Ein festgesetztes Überschwemmungsgebiet liegt hier "
                        "nicht. Damit ist dies der Regelfall des § 78b WHG: "
                        + angaben["recht"] + ".")
                else:
                    teile.append(
                        "Ob hier zusätzlich ein festgesetztes "
                        "Überschwemmungsgebiet liegt, wurde in dieser "
                        "Auskunft nicht geprüft — davon hängt ab, ob § 78 "
                        "oder § 78b WHG greift.")
        befunde.append({"art": art, "regel": "Hochwassergefahrenkarte",
                        "szenario": sz, "text": " ".join(teile),
                        "schutz_geprueft": schutz_geprueft,
                        "grundlage": "§ 74 Absatz 2 WHG — Gefahrenkarten "
                                     "erfassen die Gebiete, die bei "
                                     "Hochwasser überflutet werden",
                        "nur_bei_versagen": nur_bei_versagen})
    # Wer bei HQ100 nicht im ueberfluteten Gebiet liegt, ist entweder
    # wirklich hoch genug oder steht hinter einer Anlage. Welches von
    # beidem, sagt nur die Ebene "ohne technischen Hochwasserschutz" — und
    # genau die fehlt im Dateiweg. Ohne diesen Satz liest sich das Ergebnis
    # wie "trocken", und das ist die Aussage, wegen der dieser Schritt
    # ueberhaupt gebaut wurde.
    if not schutz_geprueft and not getroffen.get("hq100_ueberflutet"):
        befunde.append({
            "art": "hinweis", "regel": "Hochwassergefahrenkarte",
            "szenario": None, "schutz_geprueft": False,
            "nur_bei_versagen": None,
            "text": "Ob das Grundstück nur deshalb trocken bleibt, weil eine "
                    "technische Hochwasserschutzanlage davorsteht, sagt "
                    "diese Auskunft nicht. Der Landesdatensatz führt die "
                    "Flächen „ohne technischen Hochwasserschutz\" nicht — "
                    "es gibt sie nur im Kartendienst (--wms). Das ist keine "
                    "Nebenebene: an ihr hängt der Unterschied zwischen "
                    "„liegt hoch genug\" und „hängt an einem Bauwerk\".",
            "grundlage": "§ 74 Absatz 2 WHG — Gefahrenkarten erfassen die "
                         "Gebiete, die bei Hochwasser überflutet werden"})
    schwerste = ("rot" if any(b["art"] == "rot" for b in befunde)
                 else "gelb" if any(b["art"] == "gelb" for b in befunde)
                 else "hinweis" if befunde else "gruen")
    q = rohtreffer["quelle"]
    return {
        "format": FORMAT, "version": VERSION, "datenklasse": "K1",
        "punkt": {"utm32_e": round(punkt[0], 2), "utm32_n": round(punkt[1], 2),
                  "crs": CRS_QUELLE},
        "lage": schwerste, "szenarien": szenarien, "befunde": befunde,
        "schutz_geprueft": schutz_geprueft,
        "nur_im_dienst": ohne_datei,
        "im_ueberschwemmungsgebiet": im_uesg,
        "geprueft": q.get("geprueft") or [],
        "quelle": {**q, "herausgeber": QUELLE, "lizenz": LIZENZ,
                   "fundstelle": FUNDSTELLE},
        "herkunft": rohtreffer["herkunft"],
        "vorbehalt":
            "Eine Punktauskunft aus einer Flächendatei, kein Bescheid. Die "
            "Gefahrenkarten beschreiben berechnete Szenarien, keine "
            "Vorhersage: ein Hochwasser hält sich nicht an die Linie, und "
            "Starkregen steht in diesen Karten überhaupt nicht — er kommt "
            "nicht aus dem Gewässer. Umgekehrt ist eine Fläche „ohne "
            "technischen Hochwasserschutz\" kein Mangel des Grundstücks, "
            "sondern die Auskunft, wovon sein Schutz abhängt.",
    }


def bericht(e: dict) -> str:
    z = ["Hochwassergefahrenkarten NRW", "=" * 60,
         f"  Punkt {e['punkt']['utm32_e']:.2f} / {e['punkt']['utm32_n']:.2f} "
         f"({e['punkt']['crs']})",
         f"  Herkunft: {e['herkunft']}  —  {e['quelle']['art']}", ""]
    if not e["befunde"]:
        z += ["  Kein Treffer. Geprueft wurden:",
              *[f"    - {t}" for t in e["geprueft"]], ""]
    for b in e["befunde"]:
        marke = {"rot": "[!]", "gelb": "[~]", "hinweis": "[i]"}[b["art"]]
        z += [f"  {marke} {b['text']}", f"      {b['grundlage']}", ""]
    if e.get("nur_im_dienst"):
        z += ["  Diese Ebenen fuehrt der Landesdatensatz nicht — es gibt sie",
              "  nur im Kartendienst (--wms):",
              *[f"    - {t}" for t in e["nur_im_dienst"]], ""]
    offen = e["quelle"].get("nicht_zugeordnet") or []
    if offen:
        z += ["  Keinem Szenario zugeordnet und damit nicht abgefragt:",
              *[f"    - {n}" for n in offen], ""]
    z += [f"  {e['vorbehalt']}", "",
          f"  Quelle: {e['quelle']['herausgeber']}", f"  {e['quelle']['lizenz']}"]
    return "\n".join(z)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--kontext")
    p.add_argument("--punkt")
    p.add_argument("--ordner")
    p.add_argument("--wms", action="store_true")
    p.add_argument("--ebenen", action="store_true")
    p.add_argument("--felder", metavar="ORDNER")
    p.add_argument("--im-ueberschwemmungsgebiet", dest="im_uesg",
                   choices=("ja", "nein"),
                   help="Ergebnis des Ueberschwemmungsgebiets-Schritts — "
                        "davon haengt ab, ob § 78 oder § 78b greift")
    p.add_argument("--output")
    args = p.parse_args(argv)

    if args.ebenen:
        angeboten = pa.ebenen_des_dienstes(WMS)
        for titel in sorted(angeboten):
            gewertet = next((e["schluessel"] for e in EBENEN
                             if e["titel"] == titel), None)
            print(f"  {titel}" + (f"   -> {gewertet}" if gewertet
                                  else "   -> nicht ausgewertet"))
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
            zu = _szenario_aus_name(shp.stem)
            print(f"  {shp.name}")
            print(f"      {kopf['saetze']} Saetze, Felder: "
                  + ", ".join(f["name"] for f in kopf["felder"]))
            print(f"      -> " + (f"{zu[0]}"
                                  + (", ohne technischen Schutz" if zu[1] else "")
                                  if zu else "KEINEM SZENARIO ZUGEORDNET"))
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
            f"    {FUNDSTELLE}")
    im_uesg = {"ja": True, "nein": False}.get(args.im_uesg)
    e = ergebnis(roh, punkt, im_uesg)
    print(bericht(e))
    if args.output:
        Path(args.output).write_text(json.dumps(e, ensure_ascii=False, indent=1),
                                     encoding="utf-8")
        print(f"\n{args.output} geschrieben")
    return 0


if __name__ == "__main__":
    sys.exit(main())
