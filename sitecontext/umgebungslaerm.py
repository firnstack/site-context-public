#!/usr/bin/env python3
"""Umgebungslärm NRW — was der Lärm kostet, nicht was er verbietet.

Lärm ist das erste Kriterium dieser Reihe, das **nichts verbietet**. Ein
festgesetztes Überschwemmungsgebiet trägt ein Bauverbot im Gesetz, eine
Wasserschutzzone eines in der Verordnung. Lärm trägt keines. Er macht die
Fassade teurer, zwingt eine Lüftung in die Schlafräume und ordnet den
Grundriss — und ab einer bestimmten Höhe wird er zur Frage, ob an dieser
Stelle überhaupt gesunde Wohnverhältnisse herzustellen sind (§ 1 Absatz 6
Nummer 1 BauGB, im unbeplanten Innenbereich § 34 Absatz 1 BauGB).

**Was dieses Modul nicht liefert — und das ist der wichtigste Satz hier:**
den Lärmpegelbereich nach DIN 4109. Die Versuchung ist groß, denn aus einem
Lärmpegelbereich fällt unmittelbar das erforderliche Schalldämm-Maß der
Außenbauteile und damit ein Preis je Quadratmeter Fassade. Nur ist der Pegel
dieser Karten nicht der Pegel, den die DIN meint:

* Die DIN 4109-2 braucht den **Beurteilungspegel tags**. Die Umgebungs-
  lärmkartierung veröffentlicht LDEN und LNight — einen über Tag, Abend und
  Nacht gewichteten 24-Stunden-Index und einen Nachtindex. Der Tagwert
  existiert in diesen Karten nicht.
* Die Karten rechnen in **4 m über Gelände**, nicht in der Höhe des
  Aufenthaltsraums, um den es geht.
* Gerechnet wird nach dem europäischen Verfahren der Umgebungslärmrichtlinie,
  nicht nach RLS-19 und DIN 18005, auf die die DIN 4109-2 verweist.
* Außerhalb der Ballungsräume sind nur Hauptverkehrsstraßen ab rund 8.200
  Fahrzeugen am Tag kartiert. Eine ruhige Karte kann eine nicht kartierte
  Straße bedeuten.

Wer aus LDEN einen Lärmpegelbereich macht, rechnet mit einer Zahl, die etwas
anderes misst, und bekommt eine Fassade, die zu dünn oder zu teuer ist. Die
Karten taugen für die Frage „laut oder leise, und woher" — und genau die
beantwortet dieses Modul. Das ist kein kleines Ergebnis: sie entscheidet,
ob ein schalltechnisches Gutachten in die Kostenplanung gehört, bevor jemand
eines bezahlt hat.

Die Schwellen, an denen gemessen wird, sind deshalb solche, die **auf LDEN
und LNight selbst definiert sind** — dieselbe Größe, die die Karte führt:

* die Empfehlungen der WHO (Environmental Noise Guidelines for the European
  Region, 2018), je Quelle verschieden und als „strong recommendation"
  eingestuft;
* das kurzfristige Umwelthandlungsziel, das das Umweltbundesamt für die
  Lärmaktionsplanung empfiehlt (60 dB LDEN / 50 dB LNight; Seite
  „Lärmaktionsplanung“, Stand 14.11.2025). Bis 21.11.2026 stand hier
  65/55 — der ältere Stand (UBA-Texte 81/2015, dort als Tag-/Nachtpegel),
  und der war milder (DR-0032). Eine Empfehlung, kein Grenzwert;
  Fundstelle in stack-spec/nachweis/fundstellen.yaml.
Eine Stufe 70/60 gibt es nicht mehr: ihre Quelle, der Runderlass NRW von
2008, ist seit 25.10.2024 aufgehoben (#204).

    python3 umgebungslaerm.py --kontext kontext.json --wms
    python3 umgebungslaerm.py --punkt 356900,5643800 --wms
    python3 umgebungslaerm.py --ebenen
    python3 umgebungslaerm.py --felder ../daten/laerm

**Was der Dienst wirklich antwortet** — am 04.10.2026 an fünf Punkten in
NRW nachgesehen, nicht vermutet. Es ist eine Rasterauskunft mit zwei
Feldern: einer Klassennummer und einem Pixelwert. Drei Eigenheiten, die
eine Kandidatenliste nach Gefühl nicht getroffen hätte — „NoData" ist der
Normalfall, „Klasse 0" ist kein Treffer, und der Pixelwert sieht aus wie
siebzig Millionen. Die Einzelheiten stehen beim Leser weiter unten.

Noch nicht in der Kette. Der Dienstweg heißt: jede Auskunft fragt zur
Laufzeit bei `wms.nrw.de` nach — eine `abgeleitete` Herkunft, die morgen
eine andere sein kann, und eine Spur beim Land, nach welchem Punkt gefragt
wurde. Ein Dateiweg wäre der belegbare, aber die Archive sind zusammen über
600 MB groß und gehören nicht zu den Beständen, die automatisch auf einen
Dienst wandern. Welcher der beiden Wege es wird, ist keine technische
Frage.

Ein Dateiweg ist aus demselben Grund nicht gebaut. Die Archive gehören auch
nicht zu den Beständen, die automatisch auf einen Dienst wandern: 361 MB für
die Straßen-Tagpegel und 275 MB für die Nachtpegel sind keine Beilage.

Quelle: Landesamt für Natur, Umwelt und Verbraucherschutz Nordrhein-Westfalen
(so nennt sich der Dienst selbst), Datenlizenz Deutschland – Namensnennung –
Version 2.0, Namensnennung „Land NRW". Nur Standardbibliothek.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import date
from pathlib import Path

from . import punktauskunft as pa
from . import herkunft as HK
from .belege import sha256
from .shapefile import ShapefileFehler, punkt_abfragen

FORMAT = "firn-umgebungslaerm"
VERSION = "0.1"
CRS_QUELLE = "EPSG:25832"
WMS = "https://www.wms.nrw.de/umwelt/laerm_stufe4"
# Behördenname: Entscheid Chat 01 vom 13.11.2026 (Einbauliste Nr. 24) — der
# heutige Name, dazu der Name, den der Datensatz selbst noch führt (GetCapabilities
# des Lärmdienstes: „Landesamt für Natur, Umwelt und Verbraucherschutz“). Die
# verlangte Namensnennung ist „Land NRW“ (LIZENZ). Derselbe Wortlaut steht in
# der B-Fassung (B 3, § 8); stack-suite Block 101 hält beide gleich.
QUELLE = ("Landesamt für Natur, Umwelt und Klima NRW; im Datensatz noch: "
          "Landesamt für Natur, Umwelt und Verbraucherschutz")
LIZENZ = "Datenlizenz Deutschland – Namensnennung – Version 2.0 (Land NRW)"
FUNDSTELLE = ("https://www.opengeodata.nrw.de/produkte/umwelt_klima/laerm/"
              "umgebungslaerm2022/")

# Nur die Namen. Pfad, Groesse und Stand stehen im Verzeichnis des
# Produkts. Abgeschrieben am 04.10.2026; Industrie- und Fluglaerm fuehrt
# die Abgabe nicht, die Schiene nicht getrennt nach Bund und sonstigen.
DATEIEN = {
    "strasse_den": "2022-Strasse24h-Pegel_EPSG25832_Shape.zip",
    "strasse_ngt": "2022-StrasseNachtpegel_EPSG25832_Shape.zip",
    "schiene": "2022-Schienen_EPSG25832_Shape.zip",
}
# Was die Abgabe nicht hergibt — vier der zehn Ebenen des Kartendienstes.
NUR_IM_DIENST = ("IND_DEN", "IND_NGT", "FLG_DEN", "FLG_NGT")

# Die Quellen, die der Dienst getrennt führt. Die WHO-Werte sind auf LDEN
# und LNight definiert — dieselbe Groesse, die die Karte fuehrt; deshalb
# duerfen sie hier ueberhaupt verwendet werden. Fuer Industrie- und
# Gewerbelaerm gibt die WHO 2018 keine Empfehlung ab; dort bleibt es bei den
# Auslesekriterien der Laermaktionsplanung, und die Beurteilung im
# Genehmigungsverfahren laeuft ohnehin ueber die TA Laerm.
QUELLEN = {
    "STR": {"name": "Straßenverkehr", "who_den": 53, "who_ngt": 45,
            "regelwerk": "RLS-19"},
    "SCB": {"name": "Schienenverkehr (Bundesschienenwege)",
            "who_den": 54, "who_ngt": 44,
            "regelwerk": "Schall 03"},
    "SCS": {"name": "Schienenverkehr (sonstige Strecken)",
            "who_den": 54, "who_ngt": 44,
            "regelwerk": "Schall 03"},
    "IND": {"name": "Industrie und Gewerbe", "who_den": None, "who_ngt": None,
            "regelwerk": "TA Lärm"},
    "FLG": {"name": "Flugverkehr", "who_den": 45, "who_ngt": 40,
            "regelwerk": "AzB"},
}

# Die Ebenen des Dienstes, nachgesehen am 03.10.2026 an den Capabilities.
# Zehn abfragbare: fuenf Quellen, je LDEN und LNight.
INDIZES = {
    "DEN": {"name": "LDEN", "lang": "Tag-Abend-Nacht-Pegel (24 Stunden)",
            "zeit": "tag"},
    "NGT": {"name": "LNight", "lang": "Nachtpegel (22 bis 6 Uhr)",
            "zeit": "nacht"},
}

EBENEN = [{"schluessel": f"{q}_{i}".lower(), "name": f"{q}_{i}",
           "quelle": q, "index": i}
          for q in QUELLEN for i in INDIZES]

# Die Karten beginnen nicht bei null. Dargestellt wird ab 55 dB LDEN und ab
# 50 dB LNight, in 5-dB-Schritten (LAI-Hinweise zur Laermkartierung; die
# Nachtklasse 45-49 ist freiwillig). Ein Treffer heisst deshalb schon etwas,
# auch wenn die Klasse nicht lesbar ist — aber nur das, und das sagt die
# Auskunft dann auch so.
KARTENBEGINN = {"DEN": 55, "NGT": 50}

# Schwellen, alle auf LDEN/LNight definiert. Absteigend geprueft.
# Nur noch eine (Chat 01, 21.11.2026): das kurzfristige Umwelthandlungsziel
# des Umweltbundesamts (Seite „Lärmaktionsplanung“, Stand 14.11.2025,
# Bildtabelle „Umweltbundesamt 2022“). Die Stufe 70/60 stützte sich auf den
# Runderlass NRW vom 07.02.2008 — der ist seit 25.10.2024 aufgehoben (MBl.
# NRW. 2024 S. 987). Bis eine heutige Landesquelle gelesen ist (#204), steht
# keine Aussage zu 70/60 im Dienst. „Auslösewert“ heißt es nicht: das ist
# eine Empfehlung, kein Grenzwert (verbindlich: false).
UBA_ZIEL = {"den": 60, "ngt": 50}
SCHWELLEN = [
    {"stufe": "uba_ziel_kurzfristig", "den": UBA_ZIEL["den"], "ngt": UBA_ZIEL["ngt"],
     "ampel": "gelb",
     "satz": (f"Hier liegt der Pegel über dem kurzfristigen Umwelthandlungsziel "
              f"des Umweltbundesamts ({UBA_ZIEL['den']} dB LDEN, {UBA_ZIEL['ngt']} dB "
              f"LNight). Das ist eine Empfehlung für die Lärmaktionsplanung, kein "
              f"Grenzwert für Ihr Vorhaben. Ein schalltechnisches Gutachten gehört "
              f"ab hier in die Kostenplanung, nicht in die Hoffnung.")},
]


# ----------------------------------------------------------------- Pegel --

# Am 04.10.2026 am Dienst nachgesehen, an fuenf Punkten in NRW. Die Antwort
# ist eine ESRI-Rasterauskunft mit zwei Feldern:
#
#     <FIELDS Classify.PixelValue="70315000" Classify.Classvalue="4"/>
#     <FIELDS Classify.PixelValue="NoData"/>
#
# Drei Dinge daran, die eine Kandidatenliste nach Gefuehl nicht getroffen
# haette:
#
# 1. **NoData ist der Normalfall.** Der Dienst antwortet auf jede Ebene,
#    auch wo nichts kartiert ist. Wer jeden Satz als Treffer zaehlt, meldet
#    an jedem Punkt in NRW zehn Laermquellen.
# 2. **Classvalue 0 ist kein Treffer.** Er steht da, wo der Pixelwert unter
#    der ersten dargestellten Klasse liegt — beobachtet bei einem DEN-Layer
#    mit Pixelwert 50 (die DEN-Darstellung beginnt bei 55).
# 3. **Der Pixelwert ist keine Zahl, die man einfach liest.** „70315000"
#    sieht aus wie 70 Millionen. Eine Suche nach „Zahl zwischen 30 und 100"
#    haette ihn verworfen und „nicht lesbar" gemeldet.
#
# Die Klassennummer ist der Hauptweg: Klasse 1 ist die erste dargestellte,
# jede weitere liegt 5 dB hoeher. Beobachtet, beide Indizes:
#
#     STR_DEN  Klasse 1 -> 55   Klasse 3 -> 65   Klasse 4 -> 70
#     STR_NGT  Klasse 1 -> 50   Klasse 2 -> 55   Klasse 3 -> 60
#
# Der Pixelwert ist die Gegenprobe: durch eine Million geteilt und
# abgerundet ergab er in jedem beobachteten Fall genau dieselbe untere
# Grenze. Was „315000" bedeutet, weiss ich nicht — deshalb traegt der
# Pixelwert hier auch keine Auskunft, sondern nur ein Veto. Weichen beide
# Wege voneinander ab, wird keine Klasse behauptet.
# Der Dateiweg antwortet ganz anders — und freundlicher. Die Abgabe liefert
# je Gemeinde und Index eine Datei:
#
#     05154004_STR_ISOF_DEN.shp     <AGS>_<Quelle>_ISOF_<Index>
#
# Darin **ein** Feld, `category`, und es traegt alles, was gebraucht wird:
#
#     Lden5559  Lden6064  Lden6569  Lden7074  LdenAb75
#     Lnight5054  Lnight5559  Lnight6064  Lnight6569
#
# Index und beide Klassengrenzen stehen im Wert. Der Satz ordnet sich also
# selbst ein, wie die Flaechen der Gefahrenkarten — nur die **Quelle**
# (Strasse, Schiene) steht ausschliesslich im Dateinamen. Am 04.10.2026 am
# entpackten Landesbestand nachgesehen, nicht vermutet.
_SCHRITT_DB = 5
_KATEGORIE = re.compile(r"^L(den|night)\s*(?:(\d{2})(\d{2})|Ab(\d{2}))$", re.I)
FELDER = {
    "klasse": ["Classify.Classvalue", "Classify.ClassValue", "classvalue"],
    "pixelwert": ["Classify.PixelValue", "Classify.Pixelvalue", "pixelvalue"],
    "kategorie": ["category", "CATEGORY", "kategorie"],
}
OHNE_WERT = {"nodata", "no data", "", "null", "none"}


def _aus_kategorie(roh: str, index: str) -> dict:
    """`Lden6064` lesen. Der Wert sagt Index und Grenzen selbst."""
    treffer = _KATEGORIE.match(roh.strip())
    if not treffer:
        return {}
    gelesen = "DEN" if treffer.group(1).lower() == "den" else "NGT"
    if gelesen != index:
        # Die Datei heisst _DEN, der Satz sagt Lnight (oder umgekehrt).
        # Dann stimmt eines von beiden nicht, und welches, sagt hier
        # niemand.
        return {"unstimmig": True, "roh": roh, "feld": "category"}
    if treffer.group(4):
        von = int(treffer.group(4))
        return {"von": von, "bis": None, "offen": True, "roh": roh,
                "feld": "category", "gegengeprueft": True}
    von, bis = int(treffer.group(2)), int(treffer.group(3))
    return {"von": von, "bis": bis + 1, "roh": roh, "feld": "category",
            "gegengeprueft": True}


def pegel_aus_satz(attribute: dict, index: str = "DEN") -> dict:
    """Die Pegelklasse aus einem Attributsatz — oder nichts.

    Zwei Wege, zwei Antwortformen: der Kartendienst schickt eine
    Rasterauskunft mit Klassennummer und Pixelwert, die Datei ein Feld
    `category`, das sich selbst erklaert. Gibt `{}` zurueck, wenn sich
    nichts lesen laesst oder der Satz keinen Treffer traegt. Das ist ein
    Ergebnis und kein Fehler: eine erfundene Zahl waere hier schlimmer als
    keine, weil an ihr eine Fassade haengt.
    """
    werte, woher = pa.lies_felder(attribute, FELDER)
    if werte.get("kategorie"):
        return _aus_kategorie(werte["kategorie"], index)
    if not woher:
        # Keins der bekannten Felder. Das ist etwas anderes als „nichts
        # kartiert" — hier hat sich der Dienst geaendert, und das gehoert
        # gesagt statt stillschweigend als Leere verbucht.
        return {"unlesbar": True, "felder": sorted(attribute)}
    roh_klasse = (werte.get("klasse") or "").strip()
    roh_pixel = (werte.get("pixelwert") or "").strip()
    if roh_pixel.lower() in OHNE_WERT and not roh_klasse:
        # NoData. Der Dienst antwortet auf jede Ebene, auch wo nichts
        # kartiert ist — das ist der Normalfall und kein Treffer.
        return {}
    try:
        klasse = int(float(roh_klasse))
    except ValueError:
        return {"unlesbar": True, "felder": sorted(attribute)}
    if klasse <= 0:
        # Unterhalb der ersten dargestellten Klasse. Der Dienst antwortet,
        # aber er sagt nichts.
        return {}
    von = KARTENBEGINN[index] + (klasse - 1) * _SCHRITT_DB
    # Gegenprobe am Pixelwert. Er stammt aus derselben Antwort, aber aus
    # einer anderen Spalte — und zwei Spalten, die dasselbe sagen, sind
    # mehr wert als eine, der man glaubt.
    gegen = None
    try:
        gegen = int(float(roh_pixel) // 1_000_000)
    except ValueError:
        gegen = None
    if gegen is not None and gegen != von:
        return {"unstimmig": True, "klasse": klasse, "roh": roh_pixel,
                "feld": woher.get("pixelwert")}
    return {"von": von, "bis": von + _SCHRITT_DB, "klasse": klasse,
            "feld": woher.get("klasse"), "roh": roh_klasse,
            "gegengeprueft": gegen is not None}


def klasse_text(pegel: dict | None) -> str:
    """„50 bis 54 dB“ oder „ab 75 dB“. `bis` ist ausschließlich (Klasse
    Lden6064 → von 60, bis 65); angezeigt wird die letzte enthaltene Zahl,
    damit niemand 65 liest, wo 60 bis 64 gemeint ist (Chat 01, 21.11.2026)."""
    if not pegel or pegel.get("unstimmig") or pegel.get("von") is None:
        return ""
    if pegel.get("offen") or pegel.get("bis") is None:
        return f"ab {pegel['von']:.0f} dB"
    if pegel["bis"] - pegel["von"] <= 1:
        return f"{pegel['von']:.0f} dB"
    return f"{pegel['von']:.0f} bis {pegel['bis'] - 1:.0f} dB"


def _letzte_zahl(pegel: dict | None) -> float | None:
    """Die letzte in der Klasse enthaltene Zahl (Lden6064 → 64); offen oder unstimmig: None."""
    if not pegel or pegel.get("unstimmig") or pegel.get("von") is None:
        return None
    if pegel.get("offen") or pegel.get("bis") is None:
        return None
    return float(pegel["von"]) if pegel["bis"] - pegel["von"] <= 1 else float(pegel["bis"] - 1)


def _untergrenze(pegel: dict) -> float | None:
    """Der Wert, mit dem gerechnet werden darf: die untere Klassengrenze.

    Eine Klasse „65 bis 70" heisst mindestens 65. Mit der Mitte zu rechnen
    waere bequemer und waere geraten.
    """
    if pegel and not pegel.get("unstimmig"):
        return float(pegel["von"])
    return None


# ----------------------------------------------------------------- Datei --

# Die Quelle steht **nur** im Dateinamen; der Satz traegt sie nicht. Also
# wird sie dort gelesen — und was sich nicht zuordnen laesst, wird gemeldet
# und nicht geraten. 05154004_STR_ISOF_DEN.shp -> STR.
_DATEINAME = re.compile(
    r"^(?P<ags>\d{8})_(?P<quelle>STR|SCS|SCB|IND|FLG)_ISOF_(?P<index>DEN|NGT)$",
    re.I)


def _aus_dateiname(stamm: str) -> dict | None:
    """Kreis, Quelle und Index aus dem Dateinamen — oder nichts."""
    treffer = _DATEINAME.match(stamm)
    if not treffer:
        return None
    return {"kreis": treffer.group("ags")[:5],
            "quelle": treffer.group("quelle").upper(),
            "index": treffer.group("index").upper()}


def abdeckung(ordner: Path) -> set[str]:
    """Welche Kreise dieser Bestand fuehrt — aus den Dateinamen gelesen.

    Das ist die wichtigste Zahl dieses Moduls, und sie stand am 04.10.2026
    beinahe nirgends: der Landesbestand fuehrt **32 Kreise und eine
    kreisfreie Stadt**. Die uebrigen 21 kreisfreien Staedte fehlen —
    Duesseldorf, Koeln, Dortmund, Essen, Duisburg, Bochum, Wuppertal,
    Bielefeld, Bonn, Muenster und die anderen.

    Der Grund steht im Gesetz: nach § 47c BImSchG kartieren die
    **Ballungsräume selbst**, das Land kartiert die Hauptverkehrsstrassen
    **ausserhalb** davon. Diese Abgabe ist der Landesanteil.

    Fuer dieses Werkzeug heisst das: in genau den Staedten, in denen
    Projektentwicklung stattfindet, findet der Dateiweg nichts. Wer das
    nicht weiss, liest „kein Treffer" als „leise" — und das waere die
    Muenster-Falle noch einmal, diesmal systematisch und in jeder
    Grossstadt.
    """
    raus = set()
    for shp in Path(ordner).rglob("*.shp"):
        zuordnung = _aus_dateiname(shp.stem)
        if zuordnung:
            raus.add(zuordnung["kreis"])
    return raus


def aus_ordner(ordner: Path, punkt: tuple[float, float],
               ags: str | None = None) -> dict:
    """Alle Shapefiles des Bestandes am Punkt befragen.

    Es sind 735 Dateien — je Gemeinde und Index eine. Das klingt nach viel
    und ist es nicht: jedes Shapefile traegt seine Umgrenzung im Kopf, und
    `suche` steigt nach hundert gelesenen Byte wieder aus, wenn der Punkt
    nicht darin liegt. Gelesen wird also fast nichts.

    Gezaehlt wird trotzdem mit, wie viele Dateien angesehen wurden. Eine
    Auskunft, die sagt „kein Treffer", muss belegen koennen, dass sie
    nachgesehen hat — in Muenster stand genau dieser Satz, nachdem der Code
    keine einzige Datei geoeffnet hatte.
    """
    ordner = Path(ordner)
    dateien = sorted(ordner.rglob("*.shp"))
    if not dateien:
        raise SystemExit(
            f"{ordner}: keine .shp-Datei gefunden. Die Archive liegen unter\n"
            f"    {FUNDSTELLE}\n  und muessen entpackt werden "
            f"(python3 holen.py --umgebungslaerm).")
    lagen: dict[str, list[dict]] = {}
    belege: dict[str, dict] = {}
    unbekannt: list[str] = []
    quellen_da: set[str] = set()
    kreise_da: set[str] = set()
    angesehen = 0
    for shp in dateien:
        zuordnung = _aus_dateiname(shp.stem)
        if zuordnung is None:
            unbekannt.append(shp.name)
            continue
        quelle, index = zuordnung["quelle"], zuordnung["index"]
        quellen_da.add(quelle)
        kreise_da.add(zuordnung["kreis"])
        angesehen += 1
        try:
            treffer = punkt_abfragen(shp, punkt)
        except ShapefileFehler as e:
            raise SystemExit(f"{shp.name}: {e}")
        if not treffer:
            continue
        schluessel = f"{quelle}_{index}".lower()
        lagen.setdefault(schluessel, []).extend(t["attribute"] for t in treffer)
        belege[shp.stem] = {"datei": shp.name,
                            "sha256": f"sha256:{sha256(shp)}"}
    # Welche der zehn Ebenen dieser Bestand ueberhaupt fuehrt. Industrie-
    # und Fluglaerm gibt es in der Abgabe nicht, und ob die Schiene nach
    # Bund und sonstigen getrennt ist, zeigt sich erst an den Dateinamen.
    ohne_datei = [e["name"] for e in EBENEN if e["quelle"] not in quellen_da]
    # Liegt der Punkt ueberhaupt in einem Kreis, den dieser Bestand fuehrt?
    # Ohne Gemeindeschluessel laesst sich das nicht sagen — und dann wird
    # es auch nicht behauptet.
    kreis = (ags or "")[:5]
    ausserhalb = bool(kreis) and kreis not in kreise_da
    # Registerwert aus gehashten Dateien: amtlich (DR-0020 Nachtrag IV, #160).
    # Ohne gelesene Datei kein Beleg, also keine Aussage.
    return HK.mit_beleg({"lagen": lagen,
            "quelle": {"art": "dateien", "ordner": str(ordner),
                       "belege": belege, "dateien_angesehen": angesehen,
                       "quellen_im_bestand": sorted(quellen_da),
                       "kreise_im_bestand": sorted(kreise_da),
                       "kreis_des_punktes": kreis or None,
                       "ausserhalb_des_bestandes": ausserhalb,
                       "abdeckung_unbekannt": not kreis,
                       "ohne_ebene": ohne_datei,
                       "nicht_zugeordnet": unbekannt,
                       "abgefragt_am": date.today().isoformat()},
            }, HK.NICHT_ABLEITBAR)


# ---------------------------------------------------------------- Dienst --

def ebenen_des_dienstes(dienst: str = WMS) -> dict[str, str]:
    return pa.ebenen_des_dienstes(dienst)


def aus_wms(punkt: tuple[float, float], dienst: str = WMS,
            umkreis_m: float = 1.0) -> dict:
    """Alle zehn Ebenen am Punkt abfragen."""
    angeboten = pa.ebenen_des_dienstes(dienst)
    # Der Dienst fuehrt die technischen Namen; die Titel sind Prosa und
    # aendern sich. Gesucht wird deshalb nach dem Namen.
    vorhanden = {n for n in angeboten.values()}
    lagen, fehlend = {}, []
    for ebene in EBENEN:
        if ebene["name"] not in vorhanden:
            fehlend.append(ebene["name"])
            continue
        lagen[ebene["schluessel"]] = pa.frage_ebene(dienst, ebene["name"],
                                                    punkt, umkreis_m)
    return {"lagen": lagen,
            "quelle": {"art": "wms", "dienst": dienst,
                       "ohne_ebene": fehlend,
                       # Der sichere Vorgabewert. Der Dienst **allein** kann
                       # nicht zusichern, dass der Punkt in einem Gebiet
                       # liegt, das er fuehrt — er antwortet ueberall, auch
                       # wo nichts kartiert ist. Wer es besser weiss
                       # (`aus_beidem` kennt den Bestand), ueberschreibt es.
                       "abdeckung_unbekannt": True,
                       "abgefragt_am": date.today().isoformat()},
            "herkunft": "abgeleitet"}


def aus_beidem(ordner: Path | None, punkt: tuple[float, float],
               ags: str | None = None, dienst: str = WMS) -> dict:
    """Der Datei folgen, wo sie reicht — und sonst dem Dienst.

    Die beiden Wege sind nicht gleichwertig, und zwar in beide Richtungen:

        Datei   32 Kreise, keine Ballungsräume, nur Strasse und Schiene.
                Belegbar, mit SHA-256, ohne Netz, ohne Spur beim Land.
        Dienst  **dieselben** 32 Kreise, aber alle zehn Ebenen. Abgeleitet,
                zur Laufzeit, und das Land sieht, nach welchem Punkt
                gefragt wurde.

    **Berichtigt am 05.10.2026.** Hier stand, der Dienst fuehre „ganz NRW".
    Das war eine Annahme, und sie war falsch: drei Punkte in Koeln
    (Innere Kanalstrasse B9, Nord-Sued-Fahrt, A3 Koeln-Ost) liefern
    NoData, waehrend dieselbe Abfrage in Erkrath Klasse 3 liefert. Das
    Land schreibt es selbst — die Ballungsraeume entscheiden ueber ihre
    Veroeffentlichung selbst, und dieser Dienst ist der Landesanteil.

    Die Folge war eine gruene Ampel in jeder Grossstadt: der Dienst sagte
    NoData, und daraus wurde „in keiner Laermkarte". Seitdem traegt auch
    der Dienstweg die Abdeckungsgrenze, und ausserhalb lautet der Zustand
    `nicht_kartiert`.

    Gewaehlt wird weiter nach dem amtlichen Gemeindeschluessel: liegt der
    Punkt in einem gefuehrten Kreis, antwortet die Datei mit
    `amtlich`. Sonst der Dienst mit `abgeleitet` — und sagt dazu, dass
    er diesen Kreis ebenfalls nicht fuehrt.

    Dass die Auskunft dann je nach Ort eine andere Herkunft traegt, ist
    kein Makel — es ist genau das, was DR-0020 abbilden soll. Welcher Weg
    es war und warum, steht in der Quelle.
    """
    kreis, ausserhalb, unbekannt = None, False, True
    if ordner is not None and ags:
        kreis = ags[:5]
        unbekannt = False
        if kreis in abdeckung(ordner):
            roh = aus_ordner(ordner, punkt, ags)
            roh["quelle"]["weg"] = "datei"
            roh["quelle"]["warum"] = (
                f"Kreis {kreis} wird vom Landesbestand gefuehrt")
            return roh
        # Der Dienst ist hier **kein** Ersatz: am 05.10.2026 nachgemessen.
        # Drei Punkte in Koeln (Innere Kanalstrasse B9, Nord-Sued-Fahrt,
        # A3 Koeln-Ost) liefern NoData; dieselbe Abfrage an der
        # Immermannstrasse in Erkrath liefert Klasse 3 / Pixelwert 65158004.
        # Die Abfrage stimmt also, und der Dienst fuehrt dieselben 32 Kreise
        # wie die Dateien.
        ausserhalb = True
        grund = (f"Kreis {kreis} fehlt im Landesbestand — nach § 47c "
                 f"BImSchG kartieren die Ballungsräume selbst; der "
                 f"Kartendienst des Landes führt sie ebenso wenig")
    elif ordner is not None:
        grund = ("ohne amtlichen Gemeindeschluessel laesst sich nicht "
                 "sagen, ob der Landesbestand diesen Kreis fuehrt")
    else:
        # #216 (Chat 01, 28.11.2026): `warum` steht in der oeffentlichen
        # Auskunft. Der Befehl zum Nachladen gehoert dem Betreiber
        # (betreiber_muss in stack-suite), nicht dem Besucher.
        grund = ("Landesbestand hier nicht ausgewertet — mit ihm trüge die "
                 "Auskunft in 32 Kreisen `amtlich` statt `abgeleitet`")
    roh = aus_wms(punkt, dienst)
    roh["quelle"]["weg"] = "dienst"
    roh["quelle"]["warum"] = grund
    # Die Abdeckungsgrenze gilt fuer **beide** Wege und muss deshalb auch
    # dann dastehen, wenn der Dienst geantwortet hat. Ohne sie wurde aus
    # "der Dienst sagt NoData" ein gruenes "in keiner Laermkarte" — in
    # jeder Grossstadt.
    roh["quelle"]["kreis_des_punktes"] = kreis
    roh["quelle"]["ausserhalb_des_bestandes"] = ausserhalb
    roh["quelle"]["abdeckung_unbekannt"] = unbekannt
    return roh


# -------------------------------------------------------------- Auskunft --

def _bewerten(quelle: str, index: str, wert: float | None) -> dict:
    """Was der Pegel bedeutet — oder was ein Treffer ohne Pegel bedeutet."""
    q = QUELLEN[quelle]
    schluessel = "den" if index == "DEN" else "ngt"
    who = q[f"who_{schluessel}"]
    if wert is None:
        return {"ampel": "hinweis", "stufe": "unbekannt", "ueber_who": None,
                "satz": f"Der Punkt liegt in der Lärmkarte für "
                        f"{q['name']}. Welche Pegelklasse, sagt die Antwort "
                        f"des Dienstes nicht in einer Form, die hier gelesen "
                        f"werden konnte. Kartiert wird ab "
                        f"{KARTENBEGINN[index]} dB "
                        f"{INDIZES[index]['name']} — mehr ist aus diesem "
                        f"Treffer nicht abzulesen."}
    for s in SCHWELLEN:
        if wert >= s[schluessel]:
            return {"ampel": s["ampel"], "stufe": s["stufe"],
                    "ueber_who": None if who is None else wert >= who,
                    "satz": s["satz"]}
    if who is not None and wert >= who:
        return {"ampel": "hinweis", "stufe": "ueber_who", "ueber_who": True,
                "satz": f"Das liegt über der Empfehlung der WHO von "
                        f"{who} dB {INDIZES[index]['name']} für diese "
                        f"Quelle (Environmental Noise Guidelines for the "
                        f"European Region, 2018; dort als starke "
                        f"Empfehlung eingestuft). Eine Rechtsfolge ist das "
                        f"nicht; ein Grund, den Schallschutz früh "
                        f"mitzudenken, schon."}
    # Unterhalb aller Schwellen — aber nicht nichts. Dass der Punkt
    # ueberhaupt in dieser Karte liegt, heisst, dass die Quelle bis hierher
    # reicht. Wer das verschweigt, laesst die Auskunft leiser klingen als
    # die Lage ist; „gruen" bleibt dem Fall ohne jeden Treffer vorbehalten.
    return {"ampel": "hinweis", "stufe": "unter_den_schwellen",
            "ueber_who": False if who is not None else None,
            "satz": ("Unterhalb der Schwellen, an denen hier gemessen wird"
                     + (f", und unterhalb der WHO-Empfehlung von {who} dB "
                        f"{INDIZES[index]['name']} für diese Quelle"
                        if who is not None else "")
                     + ". Dass der Punkt überhaupt in dieser Karte liegt, "
                       "heißt aber: die Quelle ist da und reicht bis "
                       "hierher.")}


def ergebnis(rohtreffer: dict, punkt: tuple[float, float]) -> dict:
    lagen = rohtreffer["lagen"]
    treffer, befunde, ungelesen = [], [], []
    for ebene in EBENEN:
        saetze = lagen.get(ebene["schluessel"]) or []
        if not saetze:
            continue
        quelle, index = ebene["quelle"], ebene["index"]
        gelesen = [pegel_aus_satz(x, index) for x in saetze]
        pegel = next((g for g in gelesen
                      if g and not g.get("unlesbar") and not g.get("unstimmig")),
                     {})
        stumm = next((g for g in gelesen
                      if g.get("unlesbar") or g.get("unstimmig")), {})
        if not pegel and not stumm:
            # Der Dienst hat geantwortet und nichts gesagt: NoData oder eine
            # Klasse unterhalb der Darstellung. Kein Treffer.
            continue
        wert = _untergrenze(pegel)
        if wert is None:
            ungelesen.append({
                "ebene": ebene["name"],
                "grund": ("Pixelwert und Klasse widersprechen sich"
                          if stumm.get("unstimmig") else "unbekannte Felder"),
                "felder": sorted({k for x in saetze for k in x})})
        bewertung = _bewerten(quelle, index, wert)
        t = {"ebene": ebene["schluessel"], "quelle": quelle, "index": index,
             "quelle_name": QUELLEN[quelle]["name"],
             "index_name": INDIZES[index]["name"],
             "pegel": pegel or None, "attribute": saetze}
        treffer.append(t)
        if wert is None:
            kopf = f"{QUELLEN[quelle]['name']}, {INDIZES[index]['name']}"
        else:
            hoehe = klasse_text(pegel) or f"{wert:.0f} dB"
            kopf = (f"{QUELLEN[quelle]['name']}: "
                    f"{INDIZES[index]['name']} {hoehe}")
        befunde.append({"art": bewertung["ampel"], "regel": "Umgebungslärm",
                        "ebene": ebene["schluessel"], "quelle": quelle,
                        "index": index, "stufe": bewertung["stufe"],
                        "pegel_ab": wert, "klasse_text": klasse_text(pegel),
                        # #205 (b): letzte enthaltene Zahl der Klasse (None: offen nach oben)
                        "pegel_bis": _letzte_zahl(pegel),
                        "text": f"{kopf}. {bewertung['satz']}".strip(),
                        "regelwerk": QUELLEN[quelle]["regelwerk"]})
    # Endet hier der Laerm oder nur der Bestand? Das ist derselbe
    # Unterschied wie in Muenster, nur systematisch: der Landesbestand
    # fuehrt 21 der 22 kreisfreien Staedte nicht, und dort wuerde "kein
    # Treffer" wie "leise" aussehen.
    q = rohtreffer["quelle"]
    if q.get("ausserhalb_des_bestandes"):
        befunde.append({
            "art": "hinweis", "regel": "Umgebungslärm", "ebene": None,
            "quelle": None, "index": None, "stufe": "ausserhalb_des_bestandes",
            "pegel_ab": None, "regelwerk": "",
            "text": f"Dieser Bestand führt den Kreis "
                    f"{q.get('kreis_des_punktes')} nicht. Nach § 47c BImSchG "
                    f"kartieren die Ballungsräume selbst; was hier vorliegt, "
                    f"ist der Landesanteil — die Hauptverkehrsstraßen "
                    f"außerhalb der Ballungsräume. 21 der 22 kreisfreien "
                    f"Städte fehlen darin, darunter Köln, Düsseldorf, "
                    f"Dortmund und Essen. „Kein Treffer\" heißt hier also "
                    f"nicht leise, sondern: hier endet dieser Bestand.\n"
                    f"  Auch der Kartendienst des Landes hilft hier nicht "
                    f"weiter — er führt dieselben Kreise (am 05.10.2026 an "
                    f"drei Punkten in Köln nachgemessen, alle ohne Wert, "
                    f"bei funktionierender Gegenprobe außerhalb). Wer eine "
                    f"Aussage braucht, fragt die Lärmkarte der Stadt."})
    elif q.get("abdeckung_unbekannt"):
        befunde.append({
            "art": "hinweis", "regel": "Umgebungslärm", "ebene": None,
            "quelle": None, "index": None, "stufe": "abdeckung_ungeprueft",
            "pegel_ab": None, "regelwerk": "",
            "text": "Ob der Punkt überhaupt in einem Kreis liegt, den dieser "
                    "Bestand führt, wurde nicht geprüft — dafür fehlt der "
                    "amtliche Gemeindeschlüssel. Der Landesbestand führt "
                    "21 der 22 kreisfreien Städte nicht."})
    # „gruen" heisst **in keiner Laermkarte** — das darf nur sagen, wer
    # nachgesehen hat. Liegt der Punkt ausserhalb des Bestandes oder ist die
    # Abdeckung ungeprueft, ist die richtige Antwort nicht „leise", sondern
    # „hier endet, was dieses Werkzeug weiss".
    ungeprueft = (q.get("ausserhalb_des_bestandes")
                  or q.get("abdeckung_unbekannt"))
    schwerste = ("gelb" if any(b["art"] == "gelb" for b in befunde)
                 else "nicht_kartiert" if ungeprueft and not treffer
                 else "hinweis" if befunde else "gruen")
    return {
        "format": FORMAT, "version": VERSION, "datenklasse": "K1",
        "punkt": {"utm32_e": round(punkt[0], 2), "utm32_n": round(punkt[1], 2),
                  "crs": CRS_QUELLE},
        "bebaubarkeit": schwerste,
        # Laerm verbietet nicht. Dieses Feld steht hier, damit niemand es
        # vermisst und niemand es sich aus "gelb" zusammenreimt.
        "bauverbot": False,
        "treffer": treffer, "befunde": befunde,
        "folgen": folgen(befunde),
        "nicht_gelesen": ungelesen,
        "geprueft": [e["name"] for e in EBENEN],
        "ohne_ebene": rohtreffer["quelle"].get("ohne_ebene") or [],
        "kreise_im_bestand": rohtreffer["quelle"].get("kreise_im_bestand"),
        "kein_laermpegelbereich": KEIN_LAERMPEGELBEREICH,
        "vorbehalt": VORBEHALT,
        "quelle": rohtreffer["quelle"], "herkunft": rohtreffer["herkunft"],
        "weg": rohtreffer["quelle"].get("weg"),
        "quelle_name": QUELLE, "lizenz": LIZENZ, "fundstelle": FUNDSTELLE,
    }


def folgen(befunde: list[dict]) -> list[dict]:
    """Was aus den Befunden fuer das Bauwerk folgt — Kosten, nicht Verbote."""
    raus = []
    nachts = [b for b in befunde
              if b["index"] == "NGT" and b["art"] in ("gelb", "hinweis")]
    schwer = [b for b in befunde if b["art"] == "gelb"]
    if nachts:
        raus.append({
            "schluessel": "lueftung",
            "text": "Nachts belastete Lage. Schlafräume lassen sich dann in "
                    "aller Regel nicht über das geöffnete Fenster lüften — "
                    "eine fensterunabhängige Lüftung ist einzuplanen, und "
                    "zwar als Kostenposition und als Platz im Schacht, nicht "
                    "als Detail am Ende."})
        raus.append({
            "schluessel": "grundriss",
            "text": "Der Grundriss ist betroffen, bevor die Fassade es ist: "
                    "Schlafräume gehören auf die lärmabgewandte Seite. Das "
                    "begrenzt, wie ein Riegel an dieser Stelle orientiert "
                    "werden kann."})
    if schwer:
        raus.append({
            "schluessel": "gutachten",
            "text": "Ein schalltechnisches Gutachten nach dem einschlägigen "
                    "Regelwerk ("
                    + ", ".join(sorted({b["regelwerk"] for b in schwer}))
                    + ") wird gebraucht. Erst daraus fällt der maßgebliche "
                      "Außenlärmpegel und mit ihm das erforderliche "
                      "Schalldämm-Maß der Außenbauteile — und erst daraus "
                      "ein belastbarer Fassadenpreis."})
    return raus


KEIN_LAERMPEGELBEREICH = (
    "Aus diesen Karten folgt kein Lärmpegelbereich nach DIN 4109 und kein "
    "erforderliches Schalldämm-Maß. Die DIN 4109-2 rechnet mit dem "
    "Beurteilungspegel tags; kartiert sind LDEN und LNight, und einen "
    "Tageswert gibt es hier nicht. Gerechnet wird außerdem in 4 m über "
    "Gelände und nach dem Verfahren der Umgebungslärmrichtlinie, nicht nach "
    "RLS-19 und DIN 18005. Wer aus LDEN einen Lärmpegelbereich macht, "
    "bemisst eine Fassade mit einer Zahl, die etwas anderes misst.")

# Was kartiert ist, steht im Dienst selbst — abgeschrieben aus seinen
# Capabilities am 04.10.2026, nicht aus zweiter Hand:
#
#   „für Hauptverkehrsstraßen über 3 Mio. Kfz. pro Jahr,
#    Haupteisenbahnstrecken mit mehr als 30.000 Züge/Jahr, Großflughäfen
#    mit mehr als 50.000 Flüge pro Jahr […] dazu werden in Ballungsräume
#    mit mehr als 100.000 Einwohnern zusätzlich sonstige lärmrelevante
#    Straßen, Schiene und Flughäfen sowie Industrie einschließlich den
#    Häfen und andere Lärmquellen […] dargestellt."
#
# Daraus folgt beides: die Schwelle, unterhalb derer eine Strasse in
# keiner Karte steht — und dass es Industrie- und Fluglaerm ueberhaupt
# nur in den Ballungsräumen gibt.
VORBEHALT = (
    "Eine Punktauskunft aus einer strategischen Lärmkarte, kein Gutachten. "
    "Lärm trägt kein Bauverbot — er trägt Kosten, einen Grundriss und ab "
    "70 dB LDEN beziehungsweise 60 dB LNight die Frage nach gesunden "
    "Wohnverhältnissen. Umgekehrt heißt „kein Treffer\" nicht leise: "
    "kartiert wird ab 55 dB LDEN und 50 dB LNight, und nur was die "
    "Richtlinie 2002/49/EG verlangt — Hauptverkehrsstraßen über 3 Millionen "
    "Kfz im Jahr (rund 8.200 am Tag), Haupteisenbahnstrecken über 30.000 "
    "Züge und Großflughäfen über 50.000 Flüge im Jahr. Sonstige Straßen, "
    "Industrie und kleinere Flugplätze stehen nur in den Ballungsräumen "
    "über 100.000 Einwohnern. Eine laute Straße vor der Tür, die diese "
    "Zahlen nicht erreicht, steht in keiner dieser Karten.")


def bericht(e: dict) -> str:
    z = ["Umgebungslärm NRW",
         "=" * 60,
         f"  Punkt {e['punkt']['utm32_e']:.2f} / {e['punkt']['utm32_n']:.2f} "
         f"({e['punkt']['crs']})",
         f"  Herkunft: {e['herkunft']}  —  {e['quelle']['art']}"
         + (f"  ({e['quelle']['warum']})" if e["quelle"].get("warum") else ""),
         ""]
    if not e["befunde"]:
        z += ["  Kein Treffer in den geprüften Ebenen.", ""]
    for b in e["befunde"]:
        marke = {"gelb": "[~]", "hinweis": "[i]"}[b["art"]]
        z.append(f"  {marke} {b['text']}")
        z.append("")
    for f in e["folgen"]:
        z += [f"  -> {f['text']}", ""]
    if e["nicht_gelesen"]:
        z += ["  ACHTUNG — in diesen Ebenen gab es einen Treffer, aber keine",
              "  lesbare Pegelklasse. Was dastand:"]
        for n in e["nicht_gelesen"]:
            z.append(f"    - {n['ebene']}: " + (", ".join(n["felder"])
                                                or "keine Attribute"))
        z.append("")
    if e["ohne_ebene"]:
        z += ["  Diese Ebenen führt dieser Weg nicht — sie sind also",
              "  nicht geprüft und nicht etwa ohne Treffer:",
              *[f"    - {n}" for n in e["ohne_ebene"]],
              "  Industrie- und Fluglärm kartiert die Richtlinie ohnehin nur",
              "  in den Ballungsräumen über 100.000 Einwohnern.", ""]
    if e.get("kreise_im_bestand"):
        z += [f"  Der Bestand führt {len(e['kreise_im_bestand'])} Kreise "
              f"beziehungsweise kreisfreie Städte von 53.", ""]
    z += ["  " + e["kein_laermpegelbereich"], "",
          "  " + e["vorbehalt"], "",
          f"  Quelle: {e['quelle_name']}", f"  {e['lizenz']}"]
    return "\n".join(z)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--kontext")
    p.add_argument("--punkt")
    p.add_argument("--ordner", help="Ordner mit dem entpackten Landesbestand")
    p.add_argument("--ags", help="amtlicher Gemeindeschluessel des Punktes — "
                                 "ohne ihn bleibt ungeprueft, ob der Bestand "
                                 "diesen Kreis ueberhaupt fuehrt")
    p.add_argument("--wms", action="store_true")
    p.add_argument("--ebenen", action="store_true")
    p.add_argument("--felder", metavar="ORDNER")
    p.add_argument("--output")
    args = p.parse_args(argv)

    if args.ebenen:
        angeboten = pa.ebenen_des_dienstes(WMS)
        gewertet = {e["name"] for e in EBENEN}
        for titel, name in sorted(angeboten.items()):
            print(f"  {titel}  [{name}]"
                  + ("   -> ausgewertet" if name in gewertet
                     else "   -> nicht ausgewertet"))
        fehlt = sorted(gewertet - set(angeboten.values()))
        if fehlt:
            print("  NICHT ANGEBOTEN: " + ", ".join(fehlt))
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
            print(f"      {kopf['saetze']} Sätze, Felder: "
                  + ", ".join(f["name"] for f in kopf["felder"]))
        return 0

    if args.punkt:
        teile = args.punkt.replace(";", ",").split(",")
        punkt = (float(teile[0]), float(teile[1]))
    elif args.kontext:
        punkt, _ = pa.punkt_aus_kontext(Path(args.kontext))
    else:
        raise SystemExit("Ohne --kontext oder --punkt gibt es keinen Ort.")

    if args.wms:
        # Der kombinierte Weg, auch ohne Ordner: dann antwortet der Dienst,
        # und die Auskunft sagt **warum**. Vorher lief hier `aus_wms` pur,
        # und in der Begruendung stand nur „Lärmkarten der Runde 4 (2022)" —
        # wahr, aber keine Auskunft. Dass die staerkere Herkunft nur deshalb
        # fehlt, weil der Bestand nicht da ist, sah man nicht.
        roh = aus_beidem(Path(args.ordner) if args.ordner else None,
                         punkt, args.ags)
    elif args.ordner:
        roh = aus_ordner(Path(args.ordner), punkt, args.ags)
    else:
        raise SystemExit(
            "Weder --ordner noch --wms. Der Dateiweg ist der belegbare, aber\n"
            "er fuehrt 21 der 22 kreisfreien Staedte nicht — dort antwortet\n"
            "nur der Kartendienst. Beide zusammen waehlen je Ort den Weg:\n"
            "    --ordner ../daten/laerm --wms --ags <schluessel>\n"
            f"    {FUNDSTELLE}")
    e = ergebnis(roh, punkt)
    print(bericht(e))
    if args.output:
        Path(args.output).write_text(json.dumps(e, ensure_ascii=False, indent=1),
                                     encoding="utf-8")
        print(f"\n{args.output} geschrieben")
    return 0


if __name__ == "__main__":
    sys.exit(main())
