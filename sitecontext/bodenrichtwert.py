#!/usr/bin/env python3
"""Bodenrichtwert zum Grundstück — BORIS NRW, offene Daten, mit Herkunft.

Der Bodenrichtwert ist die erste Zahl, nach der ein Projektentwickler fragt, und
die einzige der ganzen Wirtschaftlichkeitsrechnung, die amtlich veröffentlicht
ist: die Gutachterausschüsse ermitteln ihn nach § 196 BauGB, in NRW liegt er als
Open Data unter der Datenlizenz Deutschland – Zero 2.0 vor.

Zwei Wege, dasselbe Ergebnisformat, **unterschiedliche Herkunft**:

* `--shape` — amtliches Shapefile, Punkt-in-Fläche. Die Datei trägt einen
  SHA-256, die Abfrage ist jederzeit identisch wiederholbar. Herkunft:
  `amtlich`. Das ist der Weg für den Nachweis.
* `--wms` — Auskunft des Kartendienstes an einem Bildpunkt. Schnell und ohne
  Download, aber es ist die Antwort eines Renderers zu einem Zeitpunkt, nicht
  eine prüfbare Datei. Herkunft: `abgeleitet`. Das ist der Weg für den schnellen
  Blick, nicht für die Akte. Die Ebene ist dabei anzugeben: der Dienst führt
  mehrere nebeneinander, und die erste ist nicht die gesuchte —
  `brw_verfuegbarkeit` sagt, **ob** ein Richtwert vorliegt, nicht **welcher**.
  `--ebenen` listet sie.

Der Unterschied ist keine Förmelei. Wer einen maximal tragbaren Grundstückspreis
auf einen Bodenrichtwert stützt, muss ein halbes Jahr später zeigen können,
woher die Zahl kam.

    python3 -m sitecontext.bodenrichtwert --kontext projekt1/kontext.json \\
        --shape daten/BRW_EPSG25832.shp --output projekt1/bodenrichtwert.json

Datenklasse K1. Nur Standardbibliothek.
"""
from __future__ import annotations

import argparse
import json
import ssl
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import date
from pathlib import Path
from xml.etree import ElementTree

from . import punktauskunft as pa
from . import herkunft as HK
from .belege import CRS_QUELLE, LIZENZ, sha256
from .shapefile import ShapefileFehler, punkt_abfragen

FORMAT = "firn-bodenrichtwert"
WMS = "https://www.wms.nrw.de/boris/wms-t_nw_brw"
KOPF = {"User-Agent": "firn-site-context/0.2 Python-urllib"}

# Das amtliche Datenmodell (BRW_Datenmodell.pdf) benennt die Felder; die
# Schreibweise unterscheidet sich zwischen Shapefile, WFS und WMS-Auskunft.
# Deshalb wird gesucht, nicht geraten — und was gefunden wurde, steht im
# Ergebnis unter `feldzuordnung`, damit es nachprüfbar bleibt.
# Feldnamen aus dem amtlichen Datenmodell (BRW_Datenmodell.pdf, Abgabe 2026 an
# einem Pilotgrundstück nachgesehen). Die Schreibweise unterscheidet sich zwischen Shapefile,
# WFS und WMS-Auskunft — deshalb wird gesucht, nicht geraten, und was gefunden
# wurde, steht als `feldzuordnung` im Ergebnis.
FELDER = {
    "brw_eur_je_m2": ["BRW", "BODENRICHTWERT", "BRW_EUR", "WERT"],
    "stichtag": ["STAG", "STICHTAG", "JAHR"],
    "zone": ["BRWZNR", "WNUM", "ZONE", "BRZ"],
    "zonenlage": ["BEM", "BRZNAME", "LAGE"],
    "entwicklungszustand": ["ENTW", "ENTWICKLUNGSZUSTAND"],
    "beitragszustand": ["BEIT", "BEITRAGSZUSTAND"],
    "nutzungsart": ["NUTA", "NUTZUNG", "NUTZUNGSART"],
    "nutzungsart_ergaenzend": ["ERGNUTA"],
    "geschossflaechenzahl": ["GFZ", "WGFZ"],
    "geschosszahl": ["GEZ"],
    "bauweise": ["BAUW", "BAUWEISE"],
    "grundstuecksflaeche_m2": ["FLAE"],
    "grundstueckstiefe_m": ["GTIE"],
    "grundstuecksbreite_m": ["GBREI"],
    "ortsteil": ["ORTST"],
    "postleitzahl": ["PLZ"],
    "gemeinde": ["GENA"],
    "gutachterausschuss": ["GABE"],
    "hinweis": ["FREI"],
    "beleg_url": ["UDOK_URL"],
    "vorwert_eur_je_m2": ["HBRW"],
    "vorwert_stichtag": ["HTAG"],
}
# Werte, die als Zahl gelesen werden sollen — der Rest bleibt Text.
ZAHLENFELDER = ("brw_eur_je_m2", "geschossflaechenzahl", "grundstuecksflaeche_m2",
                "grundstueckstiefe_m", "grundstuecksbreite_m", "vorwert_eur_je_m2")

VORBEHALT = (
    "Der Bodenrichtwert ist ein Lagewert für ein fiktives Richtwertgrundstück "
    "(§ 196 BauGB), kein Kaufpreis und kein Verkehrswert. Weicht das Grundstück in "
    "Zuschnitt, Größe, Erschließungszustand oder Ausnutzbarkeit vom Richtwertgrundstück "
    "ab, ist der Wert anzupassen — das leistet dieses Modul nicht.")


# ------------------------------------------------------------------- Punkt --

# Der Punkt kommt aus derselben Stelle wie bei jeder anderen Punktauskunft.
punkt_aus_kontext = pa.punkt_aus_kontext


# ------------------------------------------------------------------- Shape --

def _kennwert(a: dict, feld: str):
    return _finde(a, feld)[0]


def zonenangabe(a: dict) -> dict:
    """Die unterscheidenden Merkmale einer Zone — als Daten, nicht als Text.

    Der Residualwert braucht sie einzeln: wenn mehrere Zonen am Punkt liegen,
    ist der Vergleichsmaßstab eine Spanne und keine Zahl.
    """
    raus = {"zone": _finde(a, "zone")[0],
            "brw_eur_je_m2": _zahl(_finde(a, "brw_eur_je_m2")[0])}
    for feld in ("geschosszahl", "geschossflaechenzahl", "nutzungsart",
                 "entwicklungszustand", "zonenlage"):
        wert = _finde(a, feld)[0]
        if wert not in (None, ""):
            raus[feld] = _zahl(wert) if feld == "geschossflaechenzahl" else wert
    return raus


def _zonenzeile(a: dict | None = None, z: dict | None = None) -> str:
    z = z if z is not None else zonenangabe(a or {})
    teile = [f"Zone {z.get('zone')}", f"{z.get('brw_eur_je_m2')} EUR/m2"]
    for feld, kopf in (("geschosszahl", "Geschosse"), ("geschossflaechenzahl", "GFZ"),
                       ("nutzungsart", "Nutzung"), ("entwicklungszustand", "Entw")):
        if z.get(feld) not in (None, ""):
            teile.append(f"{kopf} {z[feld]}")
    if z.get("zonenlage"):
        teile.append(str(z["zonenlage"]))
    return "  ·  ".join(str(t) for t in teile)


ROEMISCH = {"I": 1, "II": 2, "III": 3, "IV": 4, "V": 5, "VI": 6, "VII": 7, "VIII": 8}


def _geschosse(a: dict) -> int | None:
    roh = _finde(a, "geschosszahl")[0]
    if roh in (None, ""):
        return None
    text = str(roh).strip().upper()
    if text in ROEMISCH:
        return ROEMISCH[text]
    try:
        return int(float(text.replace(",", ".")))
    except ValueError:
        return None


def waehle_zone(treffer: list[dict], zone: str | None = None, gfz: float | None = None,
                geschosse: int | None = None) -> dict:
    """Unter mehreren Richtwertzonen die gemeinte finden — an der Dichte.

    In BORIS überlappen Zonen planmäßig: für dieselbe Lage gibt es verschiedene
    Richtwerte je **wertrelevanter Geschossigkeit** bzw. Geschossflächenzahl. An
    einem Pilotgrundstück sind es zwei — einer für zwei Geschosse, ein höherer
    für drei. Das ist kein Datenfehler, sondern die Aussage: was das Grundstück
    wert ist, hängt daran, wie dicht man darauf bauen darf.

    Damit ist die Auswahl auch keine Geschmacksfrage. Wer eine Studie mit drei
    Geschossen rechnet, nimmt die dreigeschossige Zone — und muss es sagen
    können. Ohne Angabe wird deshalb abgebrochen und aufgelistet, mit Angabe
    gewählt und die Wahl im Ergebnis vermerkt.
    """
    if len(treffer) == 1:
        return {**treffer[0], "zonenwahl": "einzige Zone am Punkt"}

    if zone is not None:
        passend = [t for t in treffer
                   if str(_finde(t["attribute"], "zone")[0]) == str(zone)]
        if len(passend) == 1:
            return {**passend[0], "zonenwahl": f"ausdrücklich gewählt (--zone {zone})"}
        if not passend:
            raise SystemExit(
                f"Zone {zone!r} liegt nicht an diesem Punkt. Hier liegen:\n  "
                + "\n  ".join(_zonenzeile(t["attribute"]) for t in treffer))

    if geschosse is not None:
        passend = [t for t in treffer if _geschosse(t["attribute"]) == geschosse]
        if len(passend) == 1:
            return {**passend[0],
                    "zonenwahl": f"nach Geschosszahl {geschosse} der Studie gewählt"}

    if gfz is not None:
        mit_gfz = [(t, _zahl(_finde(t["attribute"], "geschossflaechenzahl")[0]))
                   for t in treffer]
        mit_gfz = [(t, g) for t, g in mit_gfz if g is not None]
        if mit_gfz:
            naechste = min(mit_gfz, key=lambda p: abs(p[1] - gfz))
            gleichnah = [t for t, g in mit_gfz if abs(g - gfz) == abs(naechste[1] - gfz)]
            if len(gleichnah) == 1:
                return {**naechste[0],
                        "zonenwahl": f"nach GFZ {gfz:.3f} der Studie gewählt "
                                     f"(Zone führt {naechste[1]})"}

    raise SystemExit(
        f"{len(treffer)} Richtwertzonen liegen an diesem Punkt — sie unterscheiden sich "
        f"in der zulässigen Dichte, nicht in der Lage:\n  "
        + "\n  ".join(_zonenzeile(t["attribute"]) for t in treffer)
        + "\n\n  Welche gilt, hängt daran, wie dicht gebaut werden soll. Das entscheidet "
          "die Studie, nicht dieses Modul.\n"
          "  Auswählen mit --zone <Nummer>, oder passend zur Studie mit --geschosse <n> "
          "bzw. --gfz <wert>\n  (beides steht in kennzahlen.json der Variante).")


def aus_shapefile(shp: Path, punkt: tuple[float, float], zone: str | None = None,
                  gfz: float | None = None, geschosse: int | None = None) -> dict:
    try:
        treffer = punkt_abfragen(shp, punkt)
    except ShapefileFehler as e:
        raise SystemExit(f"{shp.name}: {e}")
    if not treffer:
        raise SystemExit(
            f"{shp.name}: kein Bodenrichtwert an {punkt[0]:.2f} / {punkt[1]:.2f} "
            f"({CRS_QUELLE}). Entweder liegt der Punkt außerhalb des Datenbestands, oder "
            f"das Grundstück liegt in keiner Richtwertzone (kommt vor: Gewässer, Verkehr, "
            f"Wald ohne Richtwert).")
    gewaehlt = waehle_zone(treffer, zone, gfz, geschosse)
    quelle = {"art": "shapefile", "datei": shp.name,
              "sha256": f"sha256:{sha256(shp)}",
              "dbf_sha256": f"sha256:{sha256(shp.with_suffix('.dbf'))}"}
    return {"attribute": gewaehlt["attribute"], "index": gewaehlt["index"],
            "zonenwahl": gewaehlt["zonenwahl"],
            "zonen_am_punkt": [zonenangabe(t["attribute"]) for t in treffer],
            "quelle": quelle,
            # Registerwert aus der gehashten Datei: amtlich, nicht festgesetzt
            # (DR-0020 Nachtrag IV, #160).
            "herkunft": HK.amtlich_oder(quelle)}


# --------------------------------------------------------------------- WMS --

def _holen(url: str, zeitgrenze: int = 45) -> bytes:
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=KOPF),
                                    timeout=zeitgrenze,
                                    context=ssl.create_default_context()) as r:
            return r.read()
    except urllib.error.HTTPError as e:
        raise SystemExit(f"HTTP {e.code} von {urllib.parse.urlparse(url).netloc}: {e.reason}")
    except urllib.error.URLError as e:
        raise SystemExit(f"Kein Zugriff auf {urllib.parse.urlparse(url).netloc}: {e.reason}\n"
                         f"  Ohne Netz gibt es hier keinen Ersatzwert — der Weg über "
                         f"--shape kommt ohne Netz aus.")


def _ohne_ns(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def abfragbare_ebenen(dienst: str = WMS) -> list[str]:
    """Was der Dienst an abfragbaren Ebenen anbietet — gefragt, nicht geraten.

    Der Dienst führt mehrere Ebenen nebeneinander, und die erste ist nicht die
    gesuchte: `brw_verfuegbarkeit` sagt, **ob** für eine Fläche ein Richtwert
    vorliegt, nicht **welcher**. Deshalb wählt dieses Modul nicht aus — wer den
    WMS-Weg geht, benennt die Ebene selbst.
    """
    url = f"{dienst}?SERVICE=WMS&VERSION=1.3.0&REQUEST=GetCapabilities"
    baum = ElementTree.fromstring(_holen(url))
    raus = []
    for e in baum.iter():
        if _ohne_ns(e.tag) != "Layer" or e.get("queryable") != "1":
            continue
        name = next((k.text for k in e if _ohne_ns(k.tag) == "Name"), None)
        if name:
            raus.append(name)
    if not raus:
        raise SystemExit(f"{dienst}: keine abfragbare Ebene im Capabilities-Dokument.")
    return raus


def aus_wms(punkt: tuple[float, float], ebene: str | None, jahr: int | None,
            dienst: str = WMS) -> dict:
    """GetFeatureInfo an einem 3x3-Bildausschnitt um den Punkt."""
    ebenen = abfragbare_ebenen(dienst)
    if ebene is None:
        raise SystemExit(
            "Welche Ebene? Der Dienst führt mehrere nebeneinander, und keine davon "
            "ist die naheliegende Wahl — `brw_verfuegbarkeit` sagt, ob ein Richtwert "
            "vorliegt, nicht welcher. Dieses Modul rät hier nicht.\n"
            "  Abfragbar:\n" + "\n".join(f"    {e}" + ("   (nur Beschriftung)"
                                                       if e.endswith("_label") else "")
                                          for e in ebenen)
            + "\n  Mit --ebene auswählen. Der nachweistaugliche Weg ist --shape.")
    if ebene not in ebenen:
        raise SystemExit(f"Ebene {ebene!r} ist im Dienst nicht abfragbar. Angeboten: "
                         + ", ".join(ebenen))
    x, y = punkt
    d = 1.5                                     # Meter je Bildpunkt, 3x3 Bild
    p = {"SERVICE": "WMS", "VERSION": "1.3.0", "REQUEST": "GetFeatureInfo",
         "LAYERS": ebene, "QUERY_LAYERS": ebene, "CRS": CRS_QUELLE,
         "BBOX": f"{x - 3 * d},{y - 3 * d},{x + 3 * d},{y + 3 * d}",
         "WIDTH": "3", "HEIGHT": "3", "I": "1", "J": "1",
         "FEATURE_COUNT": "5", "FORMAT": "image/png"}
    if jahr:
        p["TIME"] = f"{jahr}-01-01"
    letzter = ""
    for form in ("application/json", "text/xml", "application/vnd.ogc.gml", "text/html"):
        roh = _holen(f"{dienst}?" + urllib.parse.urlencode({**p, "INFO_FORMAT": form}))
        attribute = _auswerten(roh, form)
        if attribute:
            return {"attribute": attribute,
                    "quelle": {"art": "wms", "dienst": dienst, "ebene": ebene,
                               "info_format": form, "time": p.get("TIME"),
                               "abgefragt_am": date.today().isoformat()},
                    "herkunft": "abgeleitet"}
        letzter = roh[:200].decode("utf-8", "replace")
    raise SystemExit(
        f"Der Dienst hat an {x:.2f} / {y:.2f} nichts geliefert, was sich auswerten "
        f"ließ. Letzte Antwort:\n  {letzter}")


def _auswerten(roh: bytes, form: str) -> dict:
    """Die Auskunft in ein flaches Attributverzeichnis überführen."""
    if "json" in form:
        try:
            d = json.loads(roh)
        except ValueError:
            return {}
        merkmale = d.get("features") or []
        return dict(merkmale[0].get("properties") or {}) if merkmale else {}
    if "xml" in form or "gml" in form:
        try:
            baum = ElementTree.fromstring(roh)
        except ElementTree.ParseError:
            return {}
        raus = {}
        for e in baum.iter():
            if len(e) == 0 and e.text and e.text.strip():
                raus[_ohne_ns(e.tag)] = e.text.strip()
        return raus
    text = roh.decode("utf-8", "replace")
    if "<" not in text:
        return {}
    try:                                        # einfache Tabellenauskunft
        import html.parser

        class Tabelle(html.parser.HTMLParser):
            def __init__(self):
                super().__init__()
                self.zellen, self.puffer, self.sammelt = [], [], False

            def handle_starttag(self, tag, attrs):
                if tag in ("td", "th"):
                    self.sammelt, self.puffer = True, []

            def handle_endtag(self, tag):
                if tag in ("td", "th") and self.sammelt:
                    self.zellen.append("".join(self.puffer).strip())
                    self.sammelt = False

            def handle_data(self, daten):
                if self.sammelt:
                    self.puffer.append(daten)

        t = Tabelle()
        t.feed(text)
        z = [c for c in t.zellen if c]
        return {z[i]: z[i + 1] for i in range(0, len(z) - 1, 2)} if len(z) >= 2 else {}
    except Exception:
        return {}


# ------------------------------------------------------------------ Ausgabe --

def _finde(attribute: dict, feld: str) -> tuple[object, str | None]:
    """Wert und das Attribut, aus dem er stammt — gesucht ueber die Kandidaten."""
    return pa.hole(attribute, FELDER[feld])


_zahl = pa.zahl


def ergebnis(rohtreffer: dict, punkt: tuple[float, float], herleitung: str) -> dict:
    a = rohtreffer["attribute"]
    zuordnung, werte = {}, {}
    for feld in FELDER:
        wert, quelle = _finde(a, feld)
        if quelle is not None:
            zuordnung[feld] = quelle
            werte[feld] = _zahl(wert) if feld in ZAHLENFELDER else wert
    # Der Vorwert steht im Datensatz und ist die einzige Zeitreihe, die die
    # amtliche Abgabe von sich aus mitliefert. Ihn nicht auszuwerten hiesse,
    # eine Marktbewegung zu uebersehen, die neben dem Wert gedruckt steht.
    vor, akt = werte.get("vorwert_eur_je_m2"), werte.get("brw_eur_je_m2")
    if vor and akt:
        werte["veraenderung_anteil"] = round((akt - vor) / vor, 4)
        werte["veraenderung_eur_je_m2"] = round(akt - vor, 2)
    if werte.get("brw_eur_je_m2") is None:
        raise SystemExit(
            "Im Treffer steht kein Bodenrichtwert. Gesucht wurde nach "
            + ", ".join(FELDER["brw_eur_je_m2"]) + "; vorhanden sind: "
            + ", ".join(sorted(str(k) for k in a))
            + ".\n  Das Feld lässt sich mit --feld-brw benennen.")
    return {
        "format": FORMAT, "version": "0.1", "datenklasse": "K1",
        "erzeugt_am": date.today().isoformat(),
        "punkt": {"ostwert": round(punkt[0], 3), "nordwert": round(punkt[1], 3),
                  "crs": CRS_QUELLE, "herleitung": herleitung},
        **werte,
        "herkunft": rohtreffer["herkunft"],
        "zonenwahl": rohtreffer.get("zonenwahl"),
        "zonen_am_punkt": rohtreffer.get("zonen_am_punkt"),
        "quelle": rohtreffer["quelle"],
        "lizenz": LIZENZ,
        "feldzuordnung": zuordnung,
        "attribute": {str(k): v for k, v in a.items()},
        "vorbehalt": VORBEHALT,
    }


_tsd = pa.tsd


def bericht(e: dict) -> str:
    z = ["Bodenrichtwert", "=" * 54,
         f"  Punkt        : {e['punkt']['ostwert']:.2f} / {e['punkt']['nordwert']:.2f} "
         f"({e['punkt']['crs']}) — {e['punkt']['herleitung']}",
         f"  Bodenrichtwert: {_tsd(e['brw_eur_je_m2'])} EUR/m2",
         f"  Stichtag     : {e.get('stichtag', '—')}"
         + (f"   (Vorwert {_tsd(e['vorwert_eur_je_m2'])} zum "
            f"{e.get('vorwert_stichtag', '?')}, {e['veraenderung_anteil'] * 100:+.1f} %)"
            if e.get("veraenderung_anteil") is not None else ""),
         f"  Zone         : {e.get('zone', '—')}"]
    for feld, zeile in (("zonenlage", "Zonenlage    "),
                        ("ortsteil", "Ortsteil     "),
                        ("entwicklungszustand", "Entwicklung  "),
                        ("beitragszustand", "Beitrag      "),
                        ("nutzungsart", "Nutzungsart  "),
                        ("geschosszahl", "Geschosse    "),
                        ("geschossflaechenzahl", "GFZ          "),
                        ("bauweise", "Bauweise     "),
                        ("gutachterausschuss", "Ermittelt von"),
                        ("beleg_url", "Beleg        ")):
        if e.get(feld) is not None:
            z.append(f"  {zeile}: {e[feld]}")
    if e.get("zonen_am_punkt") and len(e["zonen_am_punkt"]) > 1:
        werte = [x["brw_eur_je_m2"] for x in e["zonen_am_punkt"]
                 if x.get("brw_eur_je_m2") is not None]
        z += ["", f"  {len(e['zonen_am_punkt'])} Zonen am Punkt — gewählt: {e['zonenwahl']}"]
        for angabe in e["zonen_am_punkt"]:
            marke = "->" if str(angabe.get("zone")) == str(e.get("zone")) else "  "
            z.append(f"    {marke} {_zonenzeile(z=angabe)}")
        if len(werte) > 1:
            z.append(f"       Spanne über die Zonen: {_tsd(min(werte))} bis "
                     f"{_tsd(max(werte))} EUR/m2 — der Maßstab ist hier keine Zahl.")
    q = e["quelle"]
    z += ["", f"  Herkunft     : {e['herkunft']}",
          f"  Quelle       : " + (f"{q['datei']} ({q['sha256'][:20]}…)" if q["art"] == "shapefile"
                                  else f"{q['ebene']} @ {q['dienst']}"
                                       + (f", TIME={q['time']}" if q.get("time") else "")),
          f"  Lizenz       : {e['lizenz']}",
          "", "  " + e["vorbehalt"]]
    return "\n".join(z)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    quelle = p.add_mutually_exclusive_group(required=True)
    quelle.add_argument("--shape", metavar="DATEI",
                        help="amtliches Shapefile (BRW_EPSG25832.shp) — nachweistauglich")
    quelle.add_argument("--wms", action="store_true",
                        help="Auskunft des Kartendienstes — schnell, nicht nachweistauglich; "
                             "verlangt --ebene, siehe --ebenen")
    quelle.add_argument("--ebenen", action="store_true",
                        help="abfragbare Ebenen des Dienstes anzeigen und beenden")
    p.add_argument("--kontext", help="kontext.json — Punkt ist der Flurstuecksschwerpunkt")
    p.add_argument("--punkt", nargs=2, type=float, metavar=("OST", "NORD"),
                   help=f"Punkt in {CRS_QUELLE}")
    p.add_argument("--ebene", help="WMS-Ebene — Pflicht bei --wms, Liste mit --ebenen")
    p.add_argument("--jahr", type=int, help="Stichtagsjahr (WMS-T, Standard: aktuell)")
    p.add_argument("--dienst", default=WMS)
    p.add_argument("--zone", help="Richtwertzone ausdruecklich waehlen (Zonennummer)")
    p.add_argument("--gfz", type=float,
                   help="Geschossflaechenzahl der Studie — waehlt die passende Zone")
    p.add_argument("--geschosse", type=int,
                   help="Geschosszahl der Studie — waehlt die passende Zone")
    p.add_argument("--feld-brw", help="Attributname des Bodenrichtwerts, falls abweichend")
    p.add_argument("--output", help="bodenrichtwert.json schreiben")
    args = p.parse_args(argv)

    if args.ebenen:
        for e in abfragbare_ebenen(args.dienst):
            print(f"{e}" + ("   (nur Beschriftung — trägt keine Werte)"
                            if e.endswith("_label") else ""))
        return 0
    if args.feld_brw:
        FELDER["brw_eur_je_m2"].insert(0, args.feld_brw.upper())

    if args.punkt:
        punkt, herleitung = (args.punkt[0], args.punkt[1]), "von Hand gesetzt (--punkt)"
    elif args.kontext:
        punkt, herleitung = punkt_aus_kontext(Path(args.kontext))
    else:
        p.error("--kontext oder --punkt angeben")

    roh = (aus_shapefile(Path(args.shape), punkt, args.zone, args.gfz, args.geschosse)
           if args.shape else aus_wms(punkt, args.ebene, args.jahr, args.dienst))
    e = ergebnis(roh, punkt, herleitung)
    print(bericht(e))
    if args.output:
        Path(args.output).write_text(json.dumps(e, ensure_ascii=False, indent=1))
        print(f"\n{args.output} geschrieben")
    return 0


if __name__ == "__main__":
    sys.exit(main())
