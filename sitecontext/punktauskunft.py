"""Was jede Punktauskunft aus einer amtlichen Flächendatei gemeinsam hat.

Bodenrichtwert und Immobilienrichtwert waren das erste Paar. Sie taten in
weiten Teilen dasselbe: den Punkt in eine Fläche legen, Attribute unter
wechselnden Schreibweisen finden, Zahlen aus Text lesen, bei mehreren Treffern
nicht raten, und am Ende sagen, welches Feld woher kam. Mit dem dritten
Datensatz wäre daraus ein Muster zum Kopieren geworden.

Deshalb steht das Gemeinsame hier — und **nur** das Gemeinsame. Was ein
Datensatz fachlich bedeutet, welche Zone gilt und welcher Vorbehalt dazugehört,
bleibt in seinem eigenen Modul. Diese Datei kennt keine Bodenrichtwerte.

Drei Regeln, die alle Punktauskünfte teilen:

* **Feldnamen werden gesucht, nicht geraten.** Amtliche Abgaben schreiben
  dasselbe Feld in Shapefile, WFS und WMS verschieden, und dBASE schneidet nach
  zehn Zeichen ab. Gefunden wird über Kandidaten, und was gefunden wurde, steht
  als `feldzuordnung` im Ergebnis.
* **Was nicht gelesen wurde, wird genannt.** `nicht_zugeordnet` führt jedes
  Attribut, das die Datei hat und dieses Werkzeug nicht kennt. Eine stille
  Auslassung wäre der Anfang eines falschen Ergebnisses.
* **Mehrdeutigkeit ist eine Frage, keine Sackgasse.** Liegen mehrere Flächen
  übereinander, bricht die Auskunft ab und listet sie — mit dem Hinweis, womit
  sich auswählen lässt.

Nur Standardbibliothek.
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from . import geometrie
from .belege import CRS_QUELLE


class AuskunftFehler(Exception):
    """Die Auskunft lässt sich nicht auf einen Wert bringen."""


# --------------------------------------------------------------- Attribute --

def hole(attribute: dict, kandidaten: list[str]) -> tuple[object, str | None]:
    """Der erste Kandidat, den die Datei führt. Groß-/Kleinschreibung egal."""
    oben = {str(k).upper(): k for k in attribute}
    for kandidat in kandidaten:
        k = oben.get(str(kandidat).upper())
        if k is not None and attribute[k] not in (None, ""):
            return attribute[k], k
    return None, None


# Der Feldname sagt, was gemeint ist. Ob der Wert das hergibt, sagt nur der
# Wert. In der Kandidatenliste fuer das Verordnungsdatum stand „leg_cd" —
# ein Feld, das im Landesdatensatz „D" enthaelt. Die Auskunft lautete
# daraufhin: „die Schutzgebietsverordnung vom D". Gefunden im Betrieb, am
# Gebiet Weiler, nicht in einer Pruefung: keine Pruefung hatte je einen
# echten Satz des Landesdatensatzes gesehen.
#
# Seitdem gilt fuer Datumsfelder beides. Der Name waehlt aus, welches Datum
# gemeint ist — es stehen mehrere im Satz (guelt_seit, aktual_dat,
# delivery), und sie bedeuten Verschiedenes. Der Wert entscheidet, ob er
# geglaubt wird.
_DATUMSFORMEN = ("%Y/%m/%d %H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S",
                 "%Y-%m-%d", "%Y/%m/%d", "%d.%m.%Y %H:%M:%S", "%d.%m.%Y")


def als_datum(roh) -> str:
    """Den Wert als Datum lesen — oder leer, wenn er keines ist.

    9999-12-31 ist kein Datum, sondern die Schreibweise des Datensatzes fuer
    „unbefristet". Ein Datum daraus zu machen waere eine Erfindung, also
    faellt es wie jeder andere Nichtwert heraus.
    """
    text = str(roh or "").strip()
    if not text:
        return ""
    for form in _DATUMSFORMEN:
        try:
            d = datetime.strptime(text, form)
        except ValueError:
            continue
        return "" if d.year >= 9999 else d.strftime("%d.%m.%Y")
    return ""


def lies_felder(attribute: dict, felder: dict[str, list[str]],
                pruefer: dict | None = None) -> tuple[dict, dict]:
    """Benannte Felder aus einem Attributsatz lesen: Werte und Herkunft.

    Der Feldname waehlt aus, was gemeint ist — mehrere Datumsfelder in einem
    Satz bedeuten Verschiedenes. Ein Pruefer entscheidet, ob der gefundene
    Wert das auch hergibt; was er verwirft, fehlt, statt falsch dazustehen.
    Der rohe Attributsatz bleibt davon unberuehrt: er ist der Beleg.
    """
    werte, woher = {}, {}
    for feld, kandidaten in felder.items():
        wert, aus = hole(attribute, kandidaten)
        if wert is None or not str(wert).strip():
            continue
        text = str(wert).strip()
        fn = (pruefer or {}).get(feld)
        if fn is not None:
            text = fn(text)
            if not text:
                continue        # Feld da, Wert unbrauchbar — also kein Feld.
        werte[feld] = text
        woher[feld] = aus
    return werte, woher


def zahl(wert) -> float | None:
    """Zahl aus einem Attributwert — amtliche Abgaben liefern sie oft als Text."""
    if wert is None:
        return None
    if isinstance(wert, (int, float)):
        return float(wert)
    text = str(wert).replace(".", "").replace(",", ".").split()
    if not text:
        return None
    try:
        return float(text[0])
    except ValueError:
        return None


def lies(attribute: dict, felder: dict[str, list[str]],
         zahlenfelder: tuple[str, ...] = ()) -> dict:
    """Rohattribute in benannte Felder überführen — mit Zuordnungsnachweis."""
    werte, zuordnung = {}, {}
    for ziel, kandidaten in felder.items():
        wert, gefunden = hole(attribute, kandidaten)
        if gefunden is not None:
            zuordnung[ziel] = gefunden
            werte[ziel] = (zahl(wert) if ziel in zahlenfelder
                           else (str(wert).strip() if wert is not None else None))
    return {"werte": werte, "feldzuordnung": zuordnung,
            "nicht_zugeordnet": sorted(str(k) for k in attribute
                                       if k not in set(zuordnung.values()))}


# ----------------------------------------------------------------- Auswahl --

def eindeutig(eintraege: list, beschriften, was: str, hinweis: str = ""):
    """Genau einen Eintrag — oder abbrechen und alle nennen.

    Geraten wird hier nie. Wer mehrere übereinanderliegende Flächen still auf
    eine reduziert, liefert eine Zahl, die niemand nachvollziehen kann.
    """
    if not eintraege:
        raise AuskunftFehler(f"Kein {was} an diesem Punkt.")
    if len(eintraege) == 1:
        return eintraege[0]
    zeilen = "\n  ".join(beschriften(e) for e in eintraege)
    raise AuskunftFehler(
        f"{len(eintraege)} {was}e am selben Punkt — welcher gilt, entscheidet "
        f"nicht dieses Werkzeug:\n  {zeilen}" + (f"\n  {hinweis}" if hinweis else ""))


# ------------------------------------------------------------------- Punkt --

def punkt_aus_kontext(pfad: Path) -> tuple[tuple[float, float], str]:
    """Schwerpunkt des Flurstücks aus dem Kontextmodell, zurück in EPSG:25832.

    Der Kontext führt das Grundstück in lokalen Metern ab einem Bezugspunkt —
    das ist Rechenhilfsmittel, nicht Koordinate. Für die Abfrage wird der
    Schwerpunkt deshalb auf den Bezugspunkt zurückgerechnet.
    """
    k = json.loads(pfad.read_text())
    if k.get("format") != "firn-kubatur-kontext":
        raise SystemExit(f"{pfad.name}: erwartet format 'firn-kubatur-kontext', "
                         f"gefunden {k.get('format')!r}")
    if k.get("crs_quelle") not in (None, CRS_QUELLE):
        raise SystemExit(f"{pfad.name}: Kontext liegt in {k['crs_quelle']}, erwartet "
                         f"{CRS_QUELLE} — ohne Umprojektion wäre der Punkt falsch.")
    bp = k.get("bezugspunkt") or {}
    ost, nord = bp.get("utm32_e"), bp.get("utm32_n")
    if ost is None or nord is None:
        raise SystemExit(f"{pfad.name}: bezugspunkt.utm32_e/utm32_n fehlen. Ohne sie sind "
                         f"die lokalen Koordinaten nicht verortbar — --punkt benutzen.")
    ring = (k.get("grundstueck") or {}).get("ring_lokal")
    if not ring:
        return (float(ost), float(nord)), f"Bezugspunkt des Kontexts ({pfad.name})"
    cx, cy = geometrie.schwerpunkt(ring)
    return ((float(ost) + cx, float(nord) + cy),
            f"Schwerpunkt des Flurstücks {(k.get('grundstueck') or {}).get('kennung', '?')} "
            f"({pfad.name})")


# ----------------------------------------------------------------- Ausgabe --

def tsd(wert: float, nachkomma: int = 2) -> str:
    """Tausenderpunkt und Dezimalkomma — beide Trenner in einem Durchgang."""
    return f"{wert:,.{nachkomma}f}".replace(",", "\x00").replace(".", ",").replace("\x00", ".")


# ------------------------------------------------------------ Kartendienst --
# Ab dem zweiten Landesdatensatz, der ueber einen ESRI-WMS erreichbar ist
# (Ueberschwemmungsgebiete, Wasserschutzgebiete), stand dieselbe Logik zweimal
# im Repo — und das ist in dieser Sitzung schon dreimal schiefgegangen:
# einmal pro Stelle, an der eine Liste von Hand gepflegt wurde. Also hierher.

import ssl                                                       # noqa: E402
import urllib.error                                              # noqa: E402
import urllib.parse                                              # noqa: E402
import urllib.request                                            # noqa: E402
from xml.etree import ElementTree                                # noqa: E402

KOPF = {"User-Agent": "firn-site-context/0.2 Python-urllib"}


def hole_url(url: str, zeitgrenze: int = 45, ersatzweg: str = "") -> bytes:
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=KOPF),
                                    timeout=zeitgrenze,
                                    context=ssl.create_default_context()) as r:
            return r.read()
    except urllib.error.HTTPError as e:
        raise SystemExit(f"HTTP {e.code} von {urllib.parse.urlparse(url).netloc}: "
                         f"{e.reason}")
    except urllib.error.URLError as e:
        raise SystemExit(
            f"Kein Zugriff auf {urllib.parse.urlparse(url).netloc}: {e.reason}"
            + (f"\n  Ohne Netz gibt es hier keinen Ersatzwert. {ersatzweg}"
               if ersatzweg else ""))


def _ohne_ns(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def ebenen_des_dienstes(dienst: str) -> dict[str, str]:
    """Titel → technischer Name. Gefragt, nicht festgeschrieben.

    Die Ebenen dieser Dienste heissen "1" bis "6". Diese Nummern sind keine
    Zusage: ein Dienst darf sie umsortieren, und dann fragt ein Werkzeug, das
    sie festschreibt, still die falsche Ebene ab.
    """
    roh = hole_url(f"{dienst}?SERVICE=WMS&VERSION=1.3.0&REQUEST=GetCapabilities")
    baum = ElementTree.fromstring(roh)
    raus: dict[str, str] = {}
    for e in baum.iter():
        if _ohne_ns(e.tag) != "Layer" or e.get("queryable") != "1":
            continue
        name = next((k.text for k in e if _ohne_ns(k.tag) == "Name"), None)
        titel = next((k.text for k in e if _ohne_ns(k.tag) == "Title"), None)
        if name and titel:
            raus[titel.strip()] = name.strip()
    if not raus:
        raise SystemExit(f"{dienst}: keine abfragbare Ebene im Capabilities-Dokument.")
    return raus


def felder_aus_esri(roh: bytes) -> list[dict]:
    """Die Antwort eines ArcGIS-Servers auspacken.

        <FeatureInfoResponse xmlns="http://www.esri.com/wms">
          <FIELDS OBJECTID="3112" name="Rhein" datum="16.3.2015" .../>
        </FeatureInfoResponse>

    Die Angaben stehen in den **Attributen** eines leeren Elements, nicht im
    Text. Ein Auswerter, der nach Elementtext sucht, findet hier nichts und
    meldet „kein Treffer" — das Gegenteil dessen, was dasteht.
    """
    try:
        baum = ElementTree.fromstring(roh)
    except ElementTree.ParseError:
        return []
    treffer = []
    for e in baum.iter():
        if _ohne_ns(e.tag) == "FIELDS" and e.attrib:
            treffer.append({k: v for k, v in e.attrib.items()
                            if str(v).strip() and str(v).strip() != "Null"})
    return treffer


def frage_ebene(dienst: str, ebene: str, punkt: tuple[float, float],
                umkreis_m: float = 1.0, anzahl: int = 10) -> list[dict]:
    """GetFeatureInfo an einem 3x3-Bildausschnitt um den Punkt."""
    x, y = punkt
    d = max(umkreis_m, 0.5)
    p = {"SERVICE": "WMS", "VERSION": "1.1.1", "REQUEST": "GetFeatureInfo",
         "LAYERS": ebene, "QUERY_LAYERS": ebene, "SRS": CRS_QUELLE,
         "BBOX": f"{x - 3 * d},{y - 3 * d},{x + 3 * d},{y + 3 * d}",
         "WIDTH": "3", "HEIGHT": "3", "X": "1", "Y": "1",
         "FEATURE_COUNT": str(anzahl), "INFO_FORMAT": "text/xml"}
    return felder_aus_esri(hole_url(f"{dienst}?" + urllib.parse.urlencode(p)))
