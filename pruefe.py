#!/usr/bin/env python3
"""Regressionslauf für site-context — prüft die Leser, nicht die Netzdienste.

Geobasisdaten kommen in Formaten, die niemand von Hand nachrechnet: GeoTIFF,
Shapefile, dBASE. Genau deshalb müssen die Leser geprüft sein. Der Lauf baut
sich seine Prüffälle selbst — ein Shapefile mit Loch, ein zu kurzer Kopf, ein
falscher Typ — und braucht kein Netz und keine 220-MB-Kachel.

    python3 pruefe.py
"""
from __future__ import annotations

import json
import re
import struct
import sys
import tempfile
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from sitecontext import shapefile as sf                       # noqa: E402
from sitecontext.bodenrichtwert import aus_shapefile, ergebnis, punkt_aus_kontext  # noqa: E402
from sitecontext import bodenrichtwert as brw_modul             # noqa: E402
from sitecontext import adresse as ad                          # noqa: E402
from sitecontext import kontext as kx                          # noqa: E402

FEHLER: list[str] = []
# Mitgezaehlt wird, damit die Schlusszeile eine Zahl nennt. Der
# Fassungsstempel (stack-suite/kubatur/fassung.py) liest sie aus dem
# Protokoll; ein "bestanden" ohne Zahl sagt nicht, wovon.
GEZAEHLT = [0]


def pruefe(name: str, ist, soll) -> None:
    GEZAEHLT[0] += 1
    if ist == soll:
        print(f"  ok    {name}")
    else:
        print(f"  FEHLT {name}\n          ist : {ist!r}\n          soll: {soll!r}")
        FEHLER.append(name)


def _bricht_als_json(text: str) -> bool:
    """Ist diese Vorlage wirklich kaputt? Sonst prueft der Test nichts."""
    try:
        json.loads(text)
    except json.JSONDecodeError:
        return True
    return False


def pruefe_fehler(name: str, fn, text: str) -> None:
    GEZAEHLT[0] += 1
    try:
        fn()
    except BaseException as e:                       # SystemExit zaehlt mit
        if text.lower() in str(e).lower():
            print(f"  ok    {name}")
            return
        print(f"  FEHLT {name}\n          Meldung: {e}\n          erwartet: …{text}…")
    else:
        print(f"  FEHLT {name} — kein Fehler ausgeloest, erwartet: …{text}…")
    FEHLER.append(name)


# ------------------------------------------------------- Pruefdaten bauen ---

def _polygon(nr: int, ringe: list[list[tuple[float, float]]]) -> bytes:
    xs = [p[0] for r in ringe for p in r]
    ys = [p[1] for r in ringe for p in r]
    teile, versatz = [], 0
    for r in ringe:
        teile.append(versatz)
        versatz += len(r)
    inhalt = struct.pack("<i", 5) + struct.pack("<4d", min(xs), min(ys), max(xs), max(ys))
    inhalt += struct.pack("<ii", len(ringe), versatz)
    inhalt += struct.pack(f"<{len(teile)}i", *teile)
    for r in ringe:
        for x, y in r:
            inhalt += struct.pack("<2d", x, y)
    return struct.pack(">ii", nr, len(inhalt) // 2) + inhalt


def baue_shapefile(ziel: Path, zonen: list) -> Path:
    """Ein Shapefile mit Bodenrichtwertzonen — Format wie das amtliche."""
    zonen = [(z + ("",))[:4] for z in zonen]           # GEZ ist freiwillig
    saetze = b"".join(_polygon(i + 1, r[0]) for i, r in enumerate(zonen))
    xs = [p[0] for z in zonen for r in z[0] for p in r]
    ys = [p[1] for z in zonen for r in z[0] for p in r]
    kopf = (struct.pack(">i", 9994) + b"\x00" * 20
            + struct.pack(">i", (100 + len(saetze)) // 2)
            + struct.pack("<ii", 1000, 5)
            + struct.pack("<4d", min(xs), min(ys), max(xs), max(ys))
            + struct.pack("<4d", 0, 0, 0, 0))
    (ziel.with_suffix(".shp")).write_bytes(kopf + saetze)

    felder = [(b"BRW", b"N", 8, 2), (b"BEM", b"C", 12, 0), (b"STAG", b"D", 8, 0),
              (b"NUTA", b"C", 4, 0), (b"GEZ", b"C", 4, 0), (b"BRWZNR", b"C", 6, 0)]
    satzlaenge = 1 + sum(f[2] for f in felder)
    kopflaenge = 32 + 32 * len(felder) + 1
    h = bytes([3, 126, 1, 1]) + struct.pack("<IHH", len(zonen), kopflaenge, satzlaenge)
    h += b"\x00" * 20
    for n, t, laenge, dez in felder:
        h += n.ljust(11, b"\x00") + t + b"\x00" * 4 + bytes([laenge, dez]) + b"\x00" * 14
    h += b"\x0d"
    for nr, (_, brw, name, gez) in enumerate(zonen, 1):
        h += (b" " + f"{brw:8.2f}".encode("ascii")
              + name.encode("utf-8").ljust(12) + b"20260101" + b"W   "
              + gez.encode("ascii").ljust(4) + f"50401{nr}".encode("ascii").ljust(6))
    (ziel.with_suffix(".dbf")).write_bytes(h + b"\x1a")
    (ziel.with_suffix(".cpg")).write_text("UTF-8")
    return ziel.with_suffix(".shp")


def baue_irw_shapefile(ziel: Path, zonen: list) -> Path:
    """Ein Immobilienrichtwert-Shapefile mit den **echten** Feldnamen.

    Hier stand bis zum 26.09.2026 etwas anderes: die Namen, die ich fuer die
    richtigen gehalten hatte (IRW_WERT, IRW_STICHT, L_GEBAEUDE). Die Regression
    war gruen, weil Fixture und Modul dieselbe Annahme teilten — und in der
    echten Datei heisst der Richtwert IMRW. Schritt 7b der Kette hat nie einen
    Wert gefunden.

    Eine Pruefung, die die eigene Annahme wiederholt, prueft nichts. Die Namen
    hier stammen jetzt aus IRW_2026_Polygon.dbf (19.388 Saetze, Stand
    01.01.2026), nachgesehen statt vermutet.
    """
    saetze = b"".join(_polygon(i + 1, z[0]) for i, z in enumerate(zonen))
    xs = [p[0] for z in zonen for r in z[0] for p in r]
    ys = [p[1] for z in zonen for r in z[0] for p in r]
    kopf = (struct.pack(">i", 9994) + b"\x00" * 20
            + struct.pack(">i", (100 + len(saetze)) // 2)
            + struct.pack("<ii", 1000, 5)
            + struct.pack("<4d", min(xs), min(ys), max(xs), max(ys))
            + struct.pack("<4d", 0, 0, 0, 0))
    (ziel.with_suffix(".shp")).write_bytes(kopf + saetze)

    felder = [(b"IMRW", b"N", 6, 0), (b"STAG", b"C", 10, 0),
              (b"NUMZ", b"N", 7, 0), (b"TEILMA", b"N", 2, 0),
              (b"GART", b"N", 2, 0), (b"GENA", b"C", 12, 0)]
    satzlaenge = 1 + sum(f[2] for f in felder)
    kopflaenge = 32 + 32 * len(felder) + 1
    h = bytes([3, 126, 1, 1]) + struct.pack("<IHH", len(zonen), kopflaenge, satzlaenge)
    h += b"\x00" * 20
    for n, t, laenge, dez in felder:
        h += n.ljust(11, b"\x00") + t + b"\x00" * 4 + bytes([laenge, dez]) + b"\x00" * 14
    h += b"\x0d"
    for _, wert, teilmarkt, art, nummer, gemeinde in zonen:
        h += (b" " + f"{wert:6.0f}".encode("ascii")
              + b"01.01.2026"
              + f"{nummer:7.0f}".encode("ascii")
              + f"{teilmarkt:2.0f}".encode("ascii")
              + f"{art:2.0f}".encode("ascii")
              + gemeinde.encode("utf-8").ljust(12))
    (ziel.with_suffix(".dbf")).write_bytes(h + b"\x1a")
    (ziel.with_suffix(".cpg")).write_text("UTF-8")
    return ziel.with_suffix(".shp")


def baue_uesg_shapefile(ziel: Path, flaechen: list,
                        felder: tuple = ("GEWKZ", "NAME", "UESG_PDF",
                                         "DATUM", "BR")) -> Path:
    """Ein Ueberschwemmungsgebiets-Shapefile mit den **echten** Feldnamen.

    Nachgesehen am 27.09.2026 mit `--felder` am entpackten Landesbestand,
    nicht vermutet:

        festgesetzte_Ueberschwemmungsgebiete       761  GEWKZ NAME UESG_PDF DATUM BR
        vorlaeufig_gesicherte_...                  126  GEWKZ NAME BR
        ermittelte_...                               7  GEWKZ NAME DATUM BR

    Die Ebenen fuehren also **nicht dieselben Felder**. Eine vorlaeufige
    Sicherung hat weder Verordnung noch Datum — sie ist keine. Deshalb ist
    `felder` hier einstellbar: eine Fixture, die ueberall dieselben fuenf
    Spalten schreibt, wuerde genau den Fall verdecken, in dem ein Modul eine
    Luecke meldet, wo eine Rechtslage steht.
    """
    # Zwei Schreibweisen: die alte Tupelform (GEWKZ, NAME, UESG_PDF, DATUM,
    # BR) und die allgemeine (ringe, {Spalte: Wert}). Die zweite kam dazu,
    # als die Hochwassergefahrenkarten voellig andere Spalten fuehrten —
    # „ueberflutu" und „szenario" — und die eingebaute Breitentabelle nicht
    # mehr passte.
    tupel = ("GEWKZ", "NAME", "UESG_PDF", "DATUM", "BR")
    # Tupelform mit eigenen Spalten: die Werte landen unter den fünf festen
    # Namen, die eigenen Spalten blieben still leer (Block 114, 21.11.2026).
    fremd = [n for n in felder if n not in tupel]
    if fremd and any(not isinstance(f[1], dict) for f in flaechen):
        raise ValueError(f"Tupelform kennt nur {tupel}, nicht {fremd} — Werte als Wörterbuch geben")
    flaechen = [f if isinstance(f[1], dict)
                else (f[0], dict(zip(tupel, f[1:])))
                for f in flaechen]
    saetze = b"".join(_polygon(i + 1, f[0]) for i, f in enumerate(flaechen))
    xs = [p[0] for f in flaechen for r in f[0] for p in r]
    ys = [p[1] for f in flaechen for r in f[0] for p in r]
    kopf = (struct.pack(">i", 9994) + b"\x00" * 20
            + struct.pack(">i", (100 + len(saetze)) // 2)
            + struct.pack("<ii", 1000, 5)
            + struct.pack("<4d", min(xs), min(ys), max(xs), max(ys))
            + struct.pack("<4d", 0, 0, 0, 0))
    (ziel.with_suffix(".shp")).write_bytes(kopf + saetze)

    # Die Attribute: ein dbf mit genau den Spalten, die der echte Bestand
    # fuehrt. Die Spaltennamen kommen von aussen, nicht aus einer Liste hier
    # — jeder Bestand fuehrt andere, und eine fest eingebaute Tabelle waere
    # die naechste Stelle, an der eine Annahme ueber die Quelle einzieht.
    werte = [{n: str(f[1].get(n, "")) for n in felder} for f in flaechen]
    breite = {n: max(10, max((len(w[n].encode("utf-8")) for w in werte),
                             default=0)) for n in felder}
    # Ein DBF-Feldname hat höchstens 10 Zeichen. Länger verschob er den Kopf,
    # und die Datei war still unlesbar (Fixture mit „zone_roemisch“, 21.11.2026).
    zu_lang = [n for n in felder if len(n.encode("ascii")) > 10]
    if zu_lang:
        raise ValueError(f"DBF-Feldname länger als 10 Zeichen: {zu_lang}")
    spalten = [(n.encode("ascii"), b"C", breite[n], 0) for n in felder]
    satzlaenge = 1 + sum(f[2] for f in spalten)
    kopflaenge = 32 + 32 * len(spalten) + 1
    h = bytes([3, 126, 1, 1]) + struct.pack("<IHH", len(flaechen), kopflaenge, satzlaenge)
    h += b"\x00" * 20
    for n, typ, laenge, dez in spalten:
        h += n.ljust(11, b"\x00") + typ + b"\x00" * 4 + bytes([laenge, dez]) + b"\x00" * 14
    h += b"\x0d"
    for w in werte:
        h += b" " + b"".join(w[n].encode("utf-8").ljust(breite[n])
                             for n in felder)
    (ziel.with_suffix(".dbf")).write_bytes(h + b"\x1a")
    (ziel.with_suffix(".cpg")).write_text("UTF-8")
    return ziel.with_suffix(".shp")


def baue_geopackage(ziel: Path, zeilen: list, mit_rtree: bool = True) -> Path:
    """Ein GeoPackage wie das amtliche — Verwaltungstabellen inklusive.

    Gebaut wird mit `sqlite3` aus der Standardbibliothek, weil ein GeoPackage
    genau das ist: eine SQLite-Datei mit festgelegten Verwaltungstabellen.
    `mit_rtree=False` prueft den Weg ohne Index — langsam, aber er muss dieselben
    Treffer liefern.
    """
    import sqlite3

    def wkb(ringe):
        b = b"\x01" + struct.pack("<I", 3) + struct.pack("<I", len(ringe))
        for r in ringe:
            b += struct.pack("<I", len(r))
            for x, y in r:
                b += struct.pack("<2d", x, y)
        return b

    def blob(ringe):
        xs = [q[0] for r in ringe for q in r]
        ys = [q[1] for r in ringe for q in r]
        kopf = b"GP" + bytes([0, 0x03]) + struct.pack("<i", 25832)
        kopf += struct.pack("<4d", min(xs), max(xs), min(ys), max(ys))
        return kopf + wkb(ringe)

    v = sqlite3.connect(ziel)
    v.executescript("""
        CREATE TABLE gpkg_contents(table_name TEXT PRIMARY KEY, data_type TEXT,
          identifier TEXT, description TEXT, last_change TEXT, min_x REAL, min_y REAL,
          max_x REAL, max_y REAL, srs_id INT);
        CREATE TABLE gpkg_geometry_columns(table_name TEXT, column_name TEXT,
          geometry_type_name TEXT, srs_id INT, z TINYINT, m TINYINT);
        -- Echte Spaltennamen aus bplan.gpkg, Ebene PlaeneNachBauGB
        -- (Stand 25.03.2026). Vorher standen hier geratene: planNummer,
        -- gemeinde, rechtsstand, internetLink — drei davon gibt es nicht.
        CREATE TABLE bplan(fid INTEGER PRIMARY KEY, geom BLOB, name TEXT,
          nr TEXT, planid TEXT, kommune TEXT, gkz TEXT, stand TEXT,
          planart TEXT, datum TEXT, scanurl TEXT, texturl TEXT,
          besch TEXT, sonstiges TEXT);
    """)
    v.execute("INSERT INTO gpkg_contents VALUES('bplan','features','Bebauungsplaene',"
              "'Geltungsbereiche','2026-03-25',0,0,1000,1000,25832)")
    v.execute("INSERT INTO gpkg_geometry_columns "
              "VALUES('bplan','geom','MULTIPOLYGON',25832,0,0)")
    kaesten = []
    for i, (ringe, *rest) in enumerate(zeilen, 1):
        v.execute("INSERT INTO bplan VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                  (i, blob(ringe), *rest))
        xs = [q[0] for r in ringe for q in r]
        ys = [q[1] for r in ringe for q in r]
        kaesten.append((i, min(xs), max(xs), min(ys), max(ys)))
    if mit_rtree:
        v.executescript("CREATE VIRTUAL TABLE rtree_bplan_geom "
                        "USING rtree(id, minx, maxx, miny, maxy);")
        v.executemany("INSERT INTO rtree_bplan_geom VALUES(?,?,?,?,?)", kaesten)
    v.commit()
    v.close()
    return ziel


def dienst_attrappe(tabelle):
    """Ein gebref, das den CQL2-Filter wirklich auswertet — ohne Netz.

    Eine Attrappe, die nur "leer" oder "voll" kennt, kann nicht zeigen, ob eine
    Praefixsuche oder eine Enthaelt-Suche gestellt wurde. Diese hier kann es.
    """
    def holen(url):
        filt = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)["filter"][0]
        def passt(satz):
            s, h, z, g, _k, _p = satz
            for teil in filt.split(" AND "):
                m = re.match(r"(\w+) (LIKE|=) '(.*)'$", teil)
                feld, op, wert = m.group(1), m.group(2), m.group(3).replace("''", "'")
                ist = {"str": s, "hnr": h, "adz": z, "gmd": g}[feld] or ""
                if op == "=":
                    if ist != wert:
                        return False
                elif not re.match("^" + re.escape(wert).replace("%", "\x00")
                                  .replace("\x00", ".*") + "$", ist):
                    return False
            return True
        return json.dumps({"type": "FeatureCollection", "features": [
            {"type": "Feature", "geometry": {"type": "Point", "coordinates": list(p)},
             "properties": {"str": s, "hnr": h, "adz": z, "gmd": g, "kreis": k,
                            "datum": "2026-01-01"}}
            for s, h, z, g, k, p in tabelle if passt((s, h, z, g, k, p))]}).encode()
    return holen


# ------------------------------------------------------------------ Laeufe --

def main() -> int:
    ordner = Path(tempfile.mkdtemp(prefix="sitecontext-pruefe-"))
    print("Regressionslauf site-context")
    print("=" * 62)

    # Zone 1: Quadrat 0..100 mit Loch 40..60.  Zone 2: Quadrat 200..300.
    zone1 = [[(0.0, 0.0), (0.0, 100.0), (100.0, 100.0), (100.0, 0.0), (0.0, 0.0)],
             [(40.0, 40.0), (60.0, 40.0), (60.0, 60.0), (40.0, 60.0), (40.0, 40.0)]]
    zone2 = [[(200.0, 200.0), (200.0, 300.0), (300.0, 300.0), (300.0, 200.0), (200.0, 200.0)]]
    shp = baue_shapefile(ordner / "brw", [(zone1, 1250.0, "Zone Nord", "III"),
                                          (zone2, 310.5, "Zone Süd", "II")])

    print("\n1 · Shapefile-Leser")
    pruefe("Punkt in der Flaeche findet die Zone",
           [t["attribute"]["BEM"] for t in sf.punkt_abfragen(shp, (10.0, 10.0))],
           ["Zone Nord"])
    pruefe("Punkt im Loch findet nichts", sf.punkt_abfragen(shp, (50.0, 50.0)), [])
    pruefe("Punkt in der zweiten Zone",
           [t["attribute"]["BRW"] for t in sf.punkt_abfragen(shp, (250.0, 250.0))], [310.5])
    pruefe("Punkt zwischen den Zonen", sf.punkt_abfragen(shp, (150.0, 150.0)), [])
    pruefe("Punkt ausserhalb der Gesamt-Bounding-Box",
           sf.punkt_abfragen(shp, (9e5, 9e5)), [])
    pruefe("Punkt auf dem Rand zaehlt als innen",
           len(sf.punkt_abfragen(shp, (0.0, 50.0))), 1)
    pruefe("dBASE-Typen gewandelt (N, C, D)",
           sf.punkt_abfragen(shp, (10.0, 10.0))[0]["attribute"],
           {"BRW": 1250.0, "BEM": "Zone Nord", "STAG": "2026-01-01", "NUTA": "W",
            "GEZ": "III", "BRWZNR": "504011"})

    print("\n2 · Fehlermeldungen statt falscher Zahlen")
    kaputt = ordner / "kaputt.shp"
    kaputt.write_bytes(b"nicht viel")
    pruefe_fehler("zu kurze Datei", lambda: sf.suche(kaputt, (0.0, 0.0)),
                  "kürzer als der 100-Byte-Kopf")
    falsch = ordner / "falsch.shp"
    falsch.write_bytes(struct.pack(">i", 1234) + b"\x00" * 96)
    pruefe_fehler("falsche Dateikennung", lambda: sf.suche(falsch, (0.0, 0.0)),
                  "kein .shp")
    punktdatei = ordner / "punkte.shp"
    punktdatei.write_bytes(struct.pack(">i", 9994) + b"\x00" * 20 + struct.pack(">i", 50)
                           + struct.pack("<ii", 1000, 1) + struct.pack("<4d", 0, 0, 1, 1)
                           + struct.pack("<4d", 0, 0, 0, 0))
    pruefe_fehler("Punkt-Shapefile statt Flaechen", lambda: sf.suche(punktdatei, (0.5, 0.5)),
                  "sucht in Flächen")
    ohne_dbf = ordner / "ohne.shp"
    ohne_dbf.write_bytes(shp.read_bytes())
    pruefe_fehler("fehlende Attributdatei", lambda: sf.punkt_abfragen(ohne_dbf, (0.0, 0.0)),
                  "ohne Attributdatei")

    print("\n3 · Bodenrichtwert aus dem Shapefile")
    e = ergebnis(aus_shapefile(shp, (10.0, 10.0)), (10.0, 10.0), "Pruefpunkt")
    pruefe("Format", e["format"], "firn-bodenrichtwert")
    pruefe("Datenklasse K1", e["datenklasse"], "K1")
    pruefe("Wert", e["brw_eur_je_m2"], 1250.0)
    pruefe("Stichtag", e["stichtag"], "2026-01-01")
    pruefe("Herkunft der Datei-Abfrage ist amtlich", e["herkunft"], "amtlich")
    pruefe("Feldzuordnung offengelegt", e["feldzuordnung"]["brw_eur_je_m2"], "BRW")
    pruefe("Zonennummer statt Gemeindename als Zone", e["zone"], "504011")
    mit_vorwert = ergebnis({"attribute": {"BRW": "1000", "HBRW": "1250",
                                          "HTAG": "2022-01-01", "STAG": "2026-01-01"},
                            "herkunft": "amtlich", "quelle": {"art": "test"}},
                           (0.0, 0.0), "Pruefpunkt")
    pruefe("Vorwert wird zur Veraenderung verrechnet",
           (mit_vorwert["veraenderung_eur_je_m2"], mit_vorwert["veraenderung_anteil"]),
           (-250.0, -0.2))
    pruefe("Pruefsumme der Quelle liegt bei",
           e["quelle"]["sha256"].startswith("sha256:") and len(e["quelle"]["sha256"]), 71)
    pruefe("Lizenz genannt", e["lizenz"], "dl-de/zero-2-0")
    # In BORIS ueberlappen Zonen planmaessig: gleiche Lage, verschiedene
    # Geschossigkeit, verschiedener Wert. An einem Pilotgrundstueck waren es
    # zwei Zonen fuer zwei und drei Geschosse (Werte hier erfunden).
    doppelt = baue_shapefile(ordner / "doppelt",
                             [(zone1, 1000.0, "A", "II"), (zone1, 1050.0, "B", "III")])
    pruefe_fehler("ohne Angabe wird unter mehreren Zonen nicht gewaehlt",
                  lambda: aus_shapefile(doppelt, (10.0, 10.0)),
                  "Richtwertzonen liegen an diesem Punkt")
    pruefe("Geschosszahl der Studie waehlt die Zone",
           aus_shapefile(doppelt, (10.0, 10.0), geschosse=3)["attribute"]["BRW"], 1050.0)
    pruefe("dieselbe Datei, zwei Geschosse, anderer Wert",
           aus_shapefile(doppelt, (10.0, 10.0), geschosse=2)["attribute"]["BRW"], 1000.0)
    pruefe("die Wahl wird im Ergebnis vermerkt",
           "Geschosszahl" in aus_shapefile(doppelt, (10.0, 10.0), geschosse=3)["zonenwahl"],
           True)
    pruefe_fehler("unbekannte Zonennummer wird gemeldet",
                  lambda: aus_shapefile(doppelt, (10.0, 10.0), zone="999999"),
                  "liegt nicht an diesem Punkt")
    pruefe("roemische Geschosszahl gelesen", [brw_modul._geschosse({"GEZ": r})
                                              for r in ("II", "III", "4")], [2, 3, 4])
    pruefe("Kodierung kommt aus der .cpg-Datei",
           sf.dbf_felder(open(shp.with_suffix(".dbf"), "rb"),
                         shp.with_suffix(".cpg"))["kodierung"], "utf-8")
    pruefe_fehler("Punkt ohne Zone meldet sich",
                  lambda: aus_shapefile(shp, (150.0, 150.0)), "kein Bodenrichtwert")

    print("\n4 · Punkt aus dem Kontextmodell")
    kontext = {"format": "firn-kubatur-kontext", "crs_quelle": "EPSG:25832",
               "bezugspunkt": {"utm32_e": 355000.0, "utm32_n": 5654000.0},
               "grundstueck": {"kennung": "pruef-1",
                               "ring_lokal": [[-10, -10], [10, -10], [10, 10], [-10, 10]]}}
    kpfad = ordner / "kontext.json"
    kpfad.write_text(json.dumps(kontext))
    punkt, herleitung = punkt_aus_kontext(kpfad)
    pruefe("Schwerpunkt auf den Bezugspunkt zurueckgerechnet",
           (round(punkt[0], 3), round(punkt[1], 3)), (355000.0, 5654000.0))
    pruefe("Herleitung benennt das Flurstueck", "pruef-1" in herleitung, True)
    kontext["crs_quelle"] = "EPSG:4326"
    kpfad.write_text(json.dumps(kontext))
    pruefe_fehler("fremdes Koordinatensystem wird nicht stillschweigend benutzt",
                  lambda: punkt_aus_kontext(kpfad), "ohne Umprojektion")

    print("\n5 · Adresse zerlegen und abfragen")
    # Die amtliche Schreibweise kuerzt ab ("Beispieler Str."), die Eingabe
    # meist nicht. Beide muessen denselben Filter erzeugen. Die Hausnummer hier
    # ist frei gewaehlt — geprueft wird das Zerlegen, nicht die Existenz.
    fuer_beide = {ad.filter_bauen(ad.zerlegen(t))
                  for t in ("Beispieler Straße 15, 50667 Köln",
                            "Beispieler Str. 15, Köln",
                            "Beispieler Strasse 15, Köln")}
    pruefe("ausgeschrieben und abgekuerzt ergeben denselben Filter", len(fuer_beide), 1)
    pruefe("Filter benutzt den Stamm, nicht den vollen Namen", fuer_beide.pop(),
           "str LIKE 'Beispieler%' AND hnr = '15' AND gmd LIKE 'Köln%'")
    pruefe("PLZ wird von der Gemeinde getrennt",
           ad.zerlegen("Domkloster 4, 50667 Köln")["gemeinde"], "Köln")
    pruefe("einteiliger Name bleibt ganz",
           ad.zerlegen("Hauptstr. 1, Düsseldorf")["stamm"], "Haupt")
    pruefe("Hausnummer-Zusatz erkannt",
           [ad.zerlegen("Musterweg 12b, Ahlen")[k] for k in ("hausnummer", "zusatz")],
           ["12", "b"])
    pruefe("Apostroph wird fuer CQL2 verdoppelt",
           "''" in ad.filter_bauen(ad.zerlegen("O'Brien-Weg 3, Ahlen")), True)
    pruefe_fehler("Adresse ohne Hausnummer wird zurueckgewiesen",
                  lambda: ad.zerlegen("Beispieler Straße, Köln"), "keine Hausnummer")
    pruefe_fehler("leere Eingabe", lambda: ad.zerlegen("   "), "leere Adresse")
    # Der Stamm findet beide Strassen, die Normalform trennt sie wieder — genau
    # der Fall, der am 12.09.2026 am echten Dienst auftrat: "Beispieler Str. 7"
    # fand auch "Beispieler Hauptstr. 7".
    pruefe("Normalform macht Schreibweisen gleich",
           ad._normal("Beispieler Straße") == ad._normal("Beispieler Str.")
           == ad._normal("Beispieler Strasse"), True)
    pruefe("Normalform trennt Strasse und Hauptstrasse",
           ad._normal("Beispieler Str.") != ad._normal("Beispieler Hauptstr."), True)
    pruefe("Normalform bei einteiligem Namen",
           ad._normal("Hauptstraße"), ad._normal("Hauptstr."))
    pruefe("Normalform laesst Namen ohne Endung unberuehrt",
           ad._normal("Domkloster"), "domkloster")
    pruefe("URL traegt EPSG:25832 und cql2-text",
           all(t in ad.gebref_url(ad.zerlegen("Domkloster 4, Köln"))
               for t in ("EPSG%2F0%2F25832", "cql2-text")), True)

    # Antwort des echten Dienstes vom 12.09.2026, gekuerzt auf die Felder,
    # die dieses Modul liest. Damit ist das Auswerten ohne Netz pruefbar.
    antwort = json.dumps({"type": "FeatureCollection", "numberMatched": 1,
                          "features": [{"type": "Feature",
                                        "geometry": {"type": "Point",
                                                     "coordinates": [356481.784, 5645284.496]},
                                        "properties": {"str": "Domkloster", "hnr": "4",
                                                       "adz": None, "gmd": "Köln",
                                                       "kreis": "Köln", "gmdschl": "000",
                                                       "qua": "A",
                                                       "datum": "2026-07-01T00:00:00Z"}}]})
    t = ad.auswerten(antwort.encode())
    pruefe("Antwort ergibt genau einen Treffer", len(t), 1)
    pruefe("Punkt in UTM32 uebernommen", t[0]["punkt"], (356481.784, 5645284.496))
    pruefe("Qualitaet und Stand mitgefuehrt",
           (t[0]["qualitaet"], t[0]["stand"]), ("A", "2026-07-01T00:00:00Z"))

    # Der Fall vom 12.09.2026 mit erfundenen Namen und Punkten (die echte Adresse
    # stand bis 06.11.2026 hier): zwei amtliche Adressen, 4 km auseinander.
    zwei = [{"strasse": "Beispieler Str.", "hausnummer": "7", "zusatz": None,
             "gemeinde": "Köln", "kreis": "Köln", "punkt": (435000.0, 5704300.0)},
            {"strasse": "Beispieler Hauptstr.", "hausnummer": "7", "zusatz": None,
             "gemeinde": "Köln", "kreis": "Köln", "punkt": (435200.0, 5708450.0)}]
    pruefe("aus zwei Strassen mit gleichem Stamm wird die exakte gewaehlt",
           ad.eindeutig(zwei, ad.zerlegen("Beispieler Str. 7, Köln"))["strasse"],
           "Beispieler Str.")
    pruefe("die ausgeschriebene Eingabe waehlt dieselbe",
           ad.eindeutig(zwei, ad.zerlegen("Beispieler Straße 7, Köln"))["strasse"],
           "Beispieler Str.")
    pruefe("die andere Strasse ist genauso ansprechbar",
           ad.eindeutig(zwei, ad.zerlegen("Beispieler Hauptstr. 7, Köln"))["strasse"],
           "Beispieler Hauptstr.")
    pruefe_fehler("bleibt es mehrdeutig, wird abgebrochen statt geraten",
                  lambda: ad.eindeutig(zwei, ad.zerlegen("Beispieler Weg 7, Köln")),
                  "amtliche Adressen passen")
    # Die erste Zeile muss die Begruendung tragen: Protokolle und Oberflaechen
    # zeigen oft nur sie. Am 12.09.2026 stand deshalb auf dem Schirm nur
    # "Nicht eindeutig:" — die Kandidaten kamen nie an.
    try:
        ad.eindeutig(zwei, ad.zerlegen("Beispieler Weg 7, Köln"))
    except ad.AdressFehler as fehler:
        pruefe("erste Zeile nennt die Kandidaten",
               "Beispieler Str. 7" in str(fehler).splitlines()[0], True)
        pruefe("Kandidaten liegen als Daten bei",
               [k["eingabe"] for k in fehler.kandidaten],
               ["Beispieler Str. 7, Köln", "Beispieler Hauptstr. 7, Köln"])

    # "Beispielweg 8" meint die 8, nicht die 8a — der Dienst liefert beide, weil
    # der Zusatz ein eigenes Feld ist. Der Strassenname ist hier bewusst einer,
    # den es nicht gibt: eine erfundene Adresse, die echt aussieht, landet sonst
    # irgendwann als Eingabe im Werkzeug (siehe "Beispieler Str. 15").
    zusaetze = [{"strasse": "Beispielweg", "hausnummer": "8", "zusatz": z,
                 "gemeinde": "Köln", "kreis": "Köln", "punkt": (float(i), 0.0)}
                for i, z in enumerate((None, "a", "b"))]
    pruefe("ohne Zusatz gewinnt die blanke Hausnummer",
           ad.eindeutig(zusaetze, ad.zerlegen("Beispielweg 8, 50769 Köln"))["zusatz"], None)
    pruefe("mit Zusatz gewinnt der genannte",
           ad.eindeutig(zusaetze, ad.zerlegen("Beispielweg 8a, Köln"))["zusatz"], "a")
    pruefe_fehler("gibt es die blanke Nummer nicht, wird gefragt",
                  lambda: ad.eindeutig(zusaetze[1:], ad.zerlegen("Beispielweg 8, Köln")),
                  "amtliche Adressen passen")

    # Findet der Dienst nichts, sind drei Faelle zu unterscheiden. Geprueft wird
    # ohne Netz, indem _holen durch eine Attrappe ersetzt wird, die auf den
    # Filter in der URL antwortet — genau wie der Dienst es taete.
    def antworten(mit_gmd, mit_hnr, nur_name):
        def holen(url):
            treffer = (mit_gmd if "gmd" in url
                       else mit_hnr if "hnr" in url else nur_name)
            return json.dumps({"type": "FeatureCollection", "features": [
                {"type": "Feature",
                 "geometry": {"type": "Point", "coordinates": [1.0, 2.0]},
                 "properties": {"str": s, "hnr": h, "adz": None, "gmd": g,
                                "kreis": k, "datum": "2026-01-01"}}
                for s, h, g, k in treffer]}).encode()
        return holen

    echt = ad._holen
    try:
        woanders = [("Königsweg", "8", "Fröndenberg/Ruhr", "Unna"),
                    ("Königsweg", "8", "Bielefeld", "Bielefeld"),
                    ("Königsweg", "8", "Borken", "Borken")]
        ad._holen = antworten([], woanders, woanders)
        try:
            ad.suchen("Königsweg 8, Köln")
            pruefe("Strasse in anderer Gemeinde bricht ab", "kein Abbruch", "Abbruch")
        except ad.AdressFehler as fehler:
            erste = str(fehler).splitlines()[0]
            pruefe("erste Zeile nennt den wahren Grund",
                   "gibt es in NRW, aber nicht in 'Köln'" in erste, True)
            pruefe("die anderen Gemeinden stehen in der ersten Zeile",
                   all(o in erste for o in ("Bielefeld", "Borken")), True)
            pruefe("Kandidaten liegen als Daten bei",
                   [k["eingabe"] for k in fehler.kandidaten][:1],
                   ["Königsweg 8, Fröndenberg/Ruhr"])

        ad._holen = antworten([], [], [("Königsweg", "3", "Bielefeld", "Bielefeld")])
        pruefe_fehler("Strasse ja, Hausnummer nein",
                      lambda: ad.suchen("Königsweg 8, Köln"),
                      "weder in 'Köln' noch mit der Hausnummer 8")

        ad._holen = antworten([], [], [])
        pruefe_fehler("Strassenname nirgendwo in NRW",
                      lambda: ad.suchen("Quarkweg 8, Köln"),
                      "nirgendwo in NRW")

        # Ab hier eine Attrappe, die den Dienst wirklich nachbildet: sie wertet
        # den CQL2-Filter gegen eine kleine Tabelle aus. Nur so sind Praefix-
        # und Enthaelt-Suche voneinander unterscheidbar pruefbar.
        ad._holen = dienst_attrappe([
            ("Am Königsweg", "8", None, "Köln", "Köln", (353733.061, 5657595.537)),
            ("Königsweg", "8", None, "Bielefeld", "Bielefeld", (1.0, 2.0)),
            ("Domkloster", "4", None, "Köln", "Köln", (356481.784, 5645284.496))])

        pruefe("Ortsteil als Ortsangabe wird gelesen",
               ad.suchen("Am Königsweg 8, Chorweiler in Köln")["gemeinde"], "Köln")
        pruefe("Bindestrich-Schreibweise ebenso",
               ad.suchen("Am Königsweg 8, Köln-Chorweiler")["punkt"],
               (353733.061, 5657595.537))
        pruefe("das Lesen der Ortsangabe steht im Ergebnis",
               ad.suchen("Am Königsweg 8, Köln-Chorweiler")["ortsangabe_gelesen"],
               {"eingegeben": "Köln-Chorweiler", "gemeinde": "Köln"})
        pruefe("wörtliche Gemeinde bleibt unvermerkt",
               "ortsangabe_gelesen" in ad.suchen("Domkloster 4, Köln"), False)

        # Der Fall vom 13.09.2026: die Strasse heisst "Am Königsweg".
        try:
            ad.suchen("Königsweg 8, Köln")
            pruefe("fehlende Praeposition bricht ab", "kein Abbruch", "Abbruch")
        except ad.AdressFehler as fehler:
            erste = str(fehler).splitlines()[0]
            pruefe("erste Zeile nennt den amtlichen Namen",
                   "'Am Königsweg'" in erste, True)
            pruefe("die Enthaelt-Suche entscheidet nicht, sie fragt",
                   [k["eingabe"] for k in fehler.kandidaten], ["Am Königsweg 8, Köln"])
        pruefe_fehler("aehnlicher Name, aber falsche Hausnummer",
                      lambda: ad.suchen("Königsweg 3, Köln"),
                      "nicht die Hausnummer 3")
    finally:
        ad._holen = echt

    # Ein Netzabbruch ist kein Befund ueber die Adresse — und darf auch nicht so
    # aussehen. urlopen wickelt nur den Verbindungsaufbau in URLError; bricht die
    # Leseseite ab, kommt der nackte OSError durch.
    echt_auf = ad.urllib.request.urlopen
    try:
        def wirf(fehler):
            def auf(*_a, **_k):
                raise fehler
            return auf

        ad.urllib.request.urlopen = wirf(TimeoutError("timed out"))
        pruefe_fehler("Zeitueberschreitung wird ein Satz",
                      lambda: ad._holen("https://ogc-api.nrw.de/x", 60, 2),
                      "nicht zu Ende geantwortet")
        ad.urllib.request.urlopen = wirf(ConnectionResetError("reset by peer"))
        pruefe_fehler("abgebrochene Verbindung wird ein Satz",
                      lambda: ad._holen("https://ogc-api.nrw.de/x"),
                      "kein Befund über die Adresse")

        versuche = []

        def einmal_daneben(*_a, **_k):
            versuche.append(1)
            if len(versuche) == 1:
                raise TimeoutError("timed out")
            class Antwort:
                def __enter__(self_):
                    return self_
                def __exit__(self_, *_):
                    return False
                def read(self_):
                    return b'{"type": "FeatureCollection", "features": []}'
            return Antwort()

        ad.urllib.request.urlopen = einmal_daneben
        pruefe("eine Zeitueberschreitung wird einmal wiederholt",
               ad.auswerten(ad._holen("https://ogc-api.nrw.de/x")), [])
        pruefe("und zwar genau einmal", len(versuche), 2)
    finally:
        ad.urllib.request.urlopen = echt_auf

    pruefe_fehler("keine JSON-Antwort wird ein Satz",
                  lambda: ad._json(b"<html>Wartung</html>", "Das Kataster"),
                  "keine verwertbare Antwort")

    print("\n6 · Flurstueck aus dem Adresspunkt")
    # Feldnamen und Werte aus der echten Antwort von ogc-api.nrw.de/lika vom
    # 12.09.2026 (Bounding Box um den Koelner Dom, drei Treffer). Die Geometrien
    # sind hier vereinfacht — geprueft wird die Auswahl, nicht der Dienst.
    def flst(zae, nen, flaeche, lage, ring):
        return {"type": "Feature",
                "properties": {"flstnrzae": zae, "flstnrnen": nen, "flaeche": flaeche,
                               "gemarkung": "Köln", "gemaschl": "054958", "flur": "030",
                               "lagebeztxt": lage, "tntxt": "Platz;57",
                               "objid": f"DENW37AL1000q{zae}FL",
                               "aktualit": "2025-08-01T10:04:41Z"},
                "geometry": {"type": "MultiPolygon", "coordinates": [[ring]]}}

    sammlung = {"features": [
        flst(309, None, 57.0, "Domkloster",
             [[0, 0], [0, 100], [100, 100], [100, 0], [0, 0]]),
        flst(351, None, 9997.0, "Domkloster; Roncalliplatz",
             [[100, 0], [100, 100], [200, 100], [200, 0], [100, 0]]),
        flst(344, 17, 9678.0, "Roncalliplatz; Domkloster 4",
             [[200, 0], [200, 100], [300, 100], [300, 0], [200, 0]])]}

    pruefe("Punkt-in-Flaeche entscheidet, nicht die Naehe zur Box-Mitte",
           ad.flurstueck_waehlen(sammlung, (250.0, 50.0), 25.0)["kennung"], "344/17")
    pruefe("Zaehler ohne Nenner bleibt einteilig",
           ad.flurstueck_waehlen(sammlung, (10.0, 50.0), 25.0)["kennung"], "309")
    pruefe("amtliche Flaeche wird uebernommen",
           ad.flurstueck_waehlen(sammlung, (250.0, 50.0), 25.0)["flaeche_amtlich_m2"], 9678.0)
    pruefe("Gemarkung, Schluessel und Flur mitgefuehrt",
           [ad.flurstueck_waehlen(sammlung, (250.0, 50.0), 25.0)[k]
            for k in ("gemarkung", "gemarkungsschluessel", "flur")],
           ["Köln", "054958", "030"])
    pruefe("MultiPolygon wird gelesen",
           len(ad._ringe(sammlung["features"][0]["geometry"])), 1)
    pruefe_fehler("Punkt ausserhalb aller Flurstuecke",
                  lambda: ad.flurstueck_waehlen(sammlung, (500.0, 500.0), 25.0),
                  "liegt in keinem")
    doppelt = {"features": [sammlung["features"][0],
                            flst(999, None, 57.0, "doppelt",
                                 [[0, 0], [0, 100], [100, 100], [100, 0], [0, 0]])]}
    pruefe_fehler("zwei Flurstuecke am selben Punkt werden nicht aufgeloest",
                  lambda: ad.flurstueck_waehlen(doppelt, (10.0, 50.0), 25.0),
                  "gleichzeitig")

    e = ad.geojson({**t[0], "eingabe": "Domkloster 4, Köln",
                    "quelle": {"dienst": "test", "stand_der_daten": "2026-07-01"}},
                   ad.flurstueck_waehlen(sammlung, (250.0, 50.0), 25.0))
    pruefe("Ergebnis ist als K2 gekennzeichnet", e["datenklasse"], "K2")
    pruefe("Hinweis nennt DR-0012", "DR-0012" in e["hinweis"], True)
    pruefe("CRS im GeoJSON benannt", e["crs"]["properties"]["name"],
           "urn:ogc:def:crs:EPSG::25832")
    pruefe("kontext.py findet die Kennung im erwarteten Feld",
           e["features"][0]["properties"]["flurstueckskennzeichen"], "344/17")
    pruefe("amtliche Flaeche traegt Herkunft amtlich",
           e["flurstueck_herkunft"]["flaeche_amtlich_m2"], "amtlich")
    pruefe("Vorbehalt trennt Adresspunkt und Grundstuecksschwerpunkt",
           "nicht der Schwerpunkt" in e["adresse"]["vorbehalt"], True)

    # Flurstueck als Eingabe (#103). Vorfall: ein unbebautes Flurstueck hat
    # keine Hausnummer; die Adresssuche landet auf dem Nachbarn. Befunde des
    # Pruefberichts vom 24.10.2026 als Pruefdaten: Flur dreistellig, Nenner
    # nur mit IS NULL eindeutig, Mehrfachtreffer an numberMatched.
    print("\n4b · Flurstück als Eingabe (#103)")

    def lika_attrappe(bestand):
        """Ein lika, das den CQL2-Filter wirklich auswertet — =, IS NULL, AND."""
        def holen(url, *a, **k):
            filt = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)["filter"][0]

            def passt(props):
                for teil in filt.split(" AND "):
                    # (a = 'x' OR a = 'y'): eine der Formen muss passen
                    m_oder = re.match(r"\((.*)\)$", teil)
                    if m_oder:
                        if not any(str(props.get(m.group(1))) == m.group(2)
                                   for m in (re.match(r"(\w+) = '(.*)'$", t.strip())
                                             for t in m_oder.group(1).split(" OR "))):
                            return False
                        continue
                    m_null = re.match(r"(\w+) IS NULL$", teil)
                    if m_null:
                        if props.get(m_null.group(1)) is not None:
                            return False
                        continue
                    m = re.match(r"(\w+) = '(.*)'$", teil)
                    if str(props.get(m.group(1))) != m.group(2).replace("''", "'"):
                        return False
                return True
            treffer = [f for f in bestand if passt(f["properties"])]
            return json.dumps({"type": "FeatureCollection", "numberMatched": len(treffer),
                               "numberReturned": len(treffer), "features": treffer}).encode()
        return holen

    def lika_flst(gem, schl, flur, zae, nen, gmd, gmdschl, x0):
        props = {"gemarkung": gem, "gemaschl": schl, "flur": flur, "flstnrzae": zae,
                 "flaeche": 400.0, "lagebeztxt": "Beispielweg", "tntxt": "Wohnbau",
                 "gemeinde": gmd, "gmdschl": gmdschl, "objid": f"DENW-{schl}-{zae}-{nen}",
                 "aktualit": "2026-08-01"}
        if nen is not None:
            props["flstnrnen"] = nen   # wie der Dienst: ohne Nenner fehlt das Feld
        return {"type": "Feature", "properties": props, "geometry": {
            "type": "Polygon", "coordinates": [[[x0, 0], [x0 + 20, 0], [x0 + 20, 20],
                                                [x0, 20], [x0, 0]]]}}
    _lika = [lika_flst("Musterhausen", "059999", "030", "344", "17", "Beispielstadt",
                       "05399000", 0),
             lika_flst("Musterhausen", "059999", "030", "309", None, "Beispielstadt",
                       "05399000", 20),
             lika_flst("Musterhausen", "059999", "030", "400", None, "Beispielstadt",
                       "05399000", 100),
             # derselbe Gemarkungsname in einer anderen Gemeinde
             # Eine Gemarkung, die die Flur ohne führende Nullen führt (wie Erkrath).
             lika_flst("Kurzflur", "057777", "18", "289", None, "Beispielstadt",
                       "05999000", 900.0),
             lika_flst("Musterhausen", "058888", "030", "309", None, "Andersdorf",
                       "05388000", 200),
             # #215 (c): dieselbe Flur in zwei Schreibweisen in einer Gemarkung
             # (in der Stichprobe nie gesehen, aber abgefangen)
             lika_flst("Doppelflur", "056666", "7", "50", None, "Beispielstadt",
                       "05999000", 1000.0),
             lika_flst("Doppelflur", "056666", "007", "50", None, "Beispielstadt",
                       "05999000", 1100.0)]
    _holen_vorher = ad._holen
    ad._holen = lika_attrappe(_lika)
    try:
        pruefe("Flurstueck: Eingabe als Text erkannt, Flur dreistellig",
               ad.flurstueck_lesen("Gemarkung Musterhausen, Flur 30, Flurstück 344/17"),
               {"gemarkung": "Musterhausen", "flur": "030", "zaehler": "344", "nenner": "17"})
        pruefe("Flurstueck: eine Adresse bleibt eine Adresse",
               [ad.flurstueck_lesen(t) for t in ("Domkloster 4, Köln", "Flurweg 5, Köln")],
               [None, None])
        pruefe_fehler("Flurstueck: keine Nummer, keine Flur",
                      lambda: ad.flurstueck_angabe("Musterhausen", "30a", "344"), "keine Flur")
        # Sichtprüfung am Dienst 22.11.2026: Erkrath führt die Flur als „18“,
        # die Suche fragte nur nach „018“ und fand nichts.
        pruefe("Flurstueck: Flur ohne führende Nullen im Kataster wird gefunden",
               ad.flurstueck_suchen(ad.flurstueck_lesen("Gemarkung Kurzflur, Flur 18, Flurstück 289"))["kennung"],
               "289")
        pruefe("Flurstueck: dreistellig im Kataster weiter gefunden (beide Formen gefragt)",
               ad.flurstueck_filter({"gemarkung": "Köln", "flur": "030", "zaehler": "344", "nenner": "17"}).count("flur ="),
               2)
        pruefe("Flurstueck: per Schluessel gefunden",
               ad.flurstueck_suchen(ad.flurstueck_lesen("059999 Flur 30 Flst. 344/17"))["kennung"],
               "344/17")
        pruefe_fehler("Flurstueck: '344' ohne Nenner nennt 344/17, statt still zu raten",
                      lambda: ad.flurstueck_suchen(
                          ad.flurstueck_lesen("Gemarkung 059999, Flur 30, Flurstück 344")),
                      "344/17")
        try:
            ad.flurstueck_suchen(ad.flurstueck_lesen("Gemarkung 059999, Flur 30, Flurstück 344"))
            _kn = []
        except ad.AdressFehler as _f:
            _kn = getattr(_f, "kandidaten", [])
        pruefe("Flurstueck: '344' ohne Nenner -> 344/17 als Auswahl, nicht nur als Satz",
               [k["eingabe"] for k in _kn], ["Gemarkung 059999, Flur 030, Flurstück 344/17"])
        try:
            ad.flurstueck_suchen(ad.flurstueck_lesen("Gemarkung Musterhausen, Flur 30, Flurstück 309"))
            _kand = []
        except ad.AdressFehler as _f:
            _kand = getattr(_f, "kandidaten", [])
        pruefe("Flurstueck: Gemarkungsname in zwei Gemeinden -> Auswahl, nicht raten",
               sorted(k["eingabe"] for k in _kand),
               ["Gemarkung 058888, Flur 030, Flurstück 309",
                "Gemarkung 059999, Flur 030, Flurstück 309"])
        pruefe("Flurstueck: jede Auswahl fuehrt genau zu einem",
               [ad.flurstueck_suchen(ad.flurstueck_lesen(k["eingabe"]))["gemeinde"]
                for k in sorted(_kand, key=lambda k: k["eingabe"])],
               ["Andersdorf", "Beispielstadt"])
        pruefe_fehler("Flurstueck: nicht vorhanden",
                      lambda: ad.flurstueck_suchen(ad.flurstueck_lesen(
                          "Gemarkung 059999, Flur 31, Flurstück 344/17")), "nichts gefunden")
        # #215 (d): „nicht gefunden“, nie „gibt es nicht“ — nach dem Muster
        # in jeder Meldung der Flurstückssuche, nicht an einem Satz (B11).
        _meld215 = []
        for _e215 in ("Gemarkung 059999, Flur 31, Flurstück 344/17",
                      "Gemarkung Kurzflur, Flur 18, Flurstück 999",
                      "Gemarkung Doppelflur, Flur 7, Flurstück 50"):
            try:
                ad.flurstueck_suchen(ad.flurstueck_lesen(_e215))
            except ad.AdressFehler as _f:
                _meld215.append(str(_f))
        pruefe("Flurstueck: keine Meldung behauptet, es gebe das Flurstück nicht (#215 d)",
               [m for m in _meld215 if re.search(r"(?i)kein Flurstück|gibt es nicht|existiert nicht", m)], [])
        pruefe("Flurstueck: null Treffer nennt den Rat und die Adresssuche",
               "habe ich im Liegenschaftskataster nichts gefunden" in _meld215[0]
               and "oder suchen Sie über die Adresse" in _meld215[0]
               and "führende Nullen" not in _meld215[0], True)
        # #215 (c): beide Schreibweisen in einer Gemarkung → keine Wahl, keine Auswahl
        try:
            _dop215 = ad.flurstueck_suchen(ad.flurstueck_lesen("Gemarkung Doppelflur, Flur 7, Flurstück 50"))
            _dopk215 = None
        except ad.AdressFehler as _f:
            _dop215, _dopk215 = str(_f), getattr(_f, "kandidaten", None)
        pruefe("Flurstueck: dieselbe Flur in zwei Schreibweisen -> nennt beide, waehlt keins",
               [isinstance(_dop215, str) and "zwei Schreibweisen (007, 7)" in _dop215, _dopk215],
               [True, []])
        # #215 (b): Zähler mit führenden Nullen in der Eingabe — das Kataster
        # führt den Zähler ohne (Stichprobe: 6869 von 6869).
        pruefe("Flurstueck: Zaehler mit fuehrenden Nullen wird gefunden",
               ad.flurstueck_suchen(ad.flurstueck_lesen("Gemarkung Kurzflur, Flur 018, Flurstück 00289"))["kennung"],
               "289")
        # Ueber die Kommandozeile, wie machbarkeit.py es aufruft (B8).
        _g4b = ordner / "flst-grundstueck.geojson"
        _rc4b = ad.main(["Gemarkung 059999, Flur 30, Flurstück 344/17", "--output", str(_g4b)])
        _e4b = json.loads(_g4b.read_text()) if _g4b.exists() else {}
        pruefe("Flurstueck: Grundstuecksdatei ohne Adresse, Gemeindeschluessel aus ALKIS",
               [_rc4b, (_e4b.get("adresse") or {}).get("art"),
                (_e4b.get("adresse") or {}).get("gemeindeschluessel"),
                (_e4b.get("flurstueck") or {}).get("kennung"), _e4b.get("datenklasse")],
               [0, "flurstueck", "05399000", "344/17", "K2"])
        pruefe("Flurstueck: der Punkt ist der Schwerpunkt, gerechnet",
               [(_e4b.get("adresse") or {}).get("punkt_utm32"),
                "Schwerpunkt" in ((_e4b.get("adresse") or {}).get("vorbehalt") or "")],
               [[10.0, 10.0], True])
        from sitecontext import grundstuecksmarktdaten as _gmd4b
        pruefe("Flurstueck: die Marktdaten finden ihren Gemeindeschluessel",
               _gmd4b.gemeindeschluessel(_g4b), "05399000")
        _g4c = ordner / "flst-grundstueck2.geojson"
        pruefe("Flurstueck: dieselbe Abfrage ueber --gemarkung/--flur/--nummer",
               [ad.main(["--gemarkung", "059999", "--flur", "30", "--nummer", "344/17",
                         "--nummer", "309", "--output", str(_g4c)]),
                (json.loads(_g4c.read_text()).get("flurstueck") or {}).get("kennungen")
                if _g4c.exists() else None],
               [0, ["344/17", "309"]])
        pruefe("Flurstueck: nicht zusammenhaengend -> Meldung, kein Traceback",
               ad.main(["--gemarkung", "059999", "--flur", "30", "--nummer", "344/17",
                        "--nummer", "400"]), 2)
        pruefe("Flurstueck: Schalter halb gesetzt bricht ab",
               ad.main(["--gemarkung", "059999", "--flur", "30"]), 2)
    finally:
        ad._holen = _holen_vorher

    print("\n5 · Datenmanifest — welcher Bestand liegt hier, und wie alt ist er")
    from sitecontext import manifest as mf
    from datetime import datetime, timedelta, timezone
    mordner = ordner / "daten"
    mordner.mkdir(exist_ok=True)
    pruefe("leerer Ordner sagt es", "noch nichts geladen" in mf.bericht(mordner), True)
    beleg = {"produkt": "boris", "name": "BRW_EPSG25832_Shape.zip",
             "datei": "BRW_EPSG25832_Shape.zip", "url": "https://example.invalid/BRW.zip",
             "stand": "2026-02-25T00:00:00", "groesse": 223_000_000,
             "sha256": "sha256:abc", "lizenz": "dl-de/zero-2-0",
             "geladen_am": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    mf.fortschreiben(mordner, beleg, mordner / "BRW_2026_Polygon.shp")
    s5 = mf.stand(mordner)
    pruefe("Bestand steht im Manifest", [b["produkt"] for b in s5], ["boris"])
    pruefe("Zyklus wird gefuehrt", s5[0]["zyklus"], "jaehrlich")
    pruefe("frisch geholt heisst kein Nachsehen", s5[0]["nachsehen"], False)
    # Ein Jahr zurueckdatieren: dann lohnt das Nachsehen.
    d5 = mf.lesen(mordner)
    d5["bestaende"]["boris"]["geholt_am"] = (
        datetime.now(timezone.utc) - timedelta(days=400)).isoformat(timespec="seconds")
    mf.pfad(mordner).write_text(json.dumps(d5, ensure_ascii=False))
    pruefe("nach dem Zyklus lohnt das Nachsehen", mf.stand(mordner)[0]["nachsehen"], True)
    pruefe("und der Bericht sagt es",
           "Nachsehen lohnt sich bei: boris" in mf.bericht(mordner), True)
    # Eine Datei ohne Eintrag ist nicht schlimm, aber ihr Stand ist eine Vermutung.
    (mordner / "IRW_2026_Polygon.shp").write_bytes(b"")
    pruefe("Datei ohne Eintrag wird genannt",
           mf.ohne_eintrag(mordner), ["IRW_2026_Polygon.shp"])
    pruefe("und steht im Bericht",
           "Stand unbekannt" in mf.bericht(mordner), True)

    print("\n5c · Bauleitplan aus dem GeoPackage")
    from sitecontext import bauleitplan as blp
    from sitecontext import geopackage as gpkg
    klein = [[(0.0, 0.0), (100.0, 0.0), (100.0, 100.0), (0.0, 100.0), (0.0, 0.0)]]
    weit = [[(-500.0, -500.0), (500.0, -500.0), (500.0, 500.0), (-500.0, 500.0),
             (-500.0, -500.0)]]
    # Spaltenfolge wie in der echten Datei: name, nr, planid, kommune, gkz,
    # stand, planart, datum, scanurl, texturl, besch, sonstiges
    zeilen = [(klein, "Wohngebiet Nord", "4711", "DE_05999999_4711", "Musterstadt",
               "05999999", "4000", "10000", "2019-04-02",
               "https://example.invalid/4711", "https://example.invalid/4711-text",
               "Beispielplan", "egal"),
              (weit, "Aenderung 1", "4711-1", "DE_05999999_4711-1", "Musterstadt",
               "05999999", "3000", "10001", "2024-01-01", None, None, None, "egal")]
    gpfad = baue_geopackage(ordner / "bplan.gpkg", zeilen)
    e_blp = blp.ergebnis(blp.am_punkt(gpfad, (50.0, 50.0)), (50.0, 50.0), "x", gpfad)
    pruefe("beide Geltungsbereiche werden genannt", e_blp["anzahl"], 2)
    pruefe("der R-Baum wird benutzt", e_blp["suchweg"], "R-Baum")
    pruefe("Nummer und Name gelesen",
           [p["nummer"] for p in e_blp["plaene"]], ["4711", "4711-1"])
    # Der Stand steht in der echten Datei als Zahlencode (4000, 3000), nicht
    # als Wort. Was die Codes bedeuten, sagt der Datensatz nicht mit — und
    # dieses Modul erfindet es nicht, sondern gibt sie weiter. Wer es wissen
    # muss, liest die verlinkte Planurkunde.
    pruefe("Verfahrensstand als Code gelesen, nicht gedeutet",
           [p["verfahrensstand"] for p in e_blp["plaene"]], ["4000", "3000"])
    pruefe("Fundstelle gelesen",
           e_blp["plaene"][0]["beleg_url"], "https://example.invalid/4711")
    pruefe("unbekannte Spalten werden genannt",
           e_blp["plaene"][0]["nicht_zugeordnet"], ["fid", "sonstiges"])
    # Bis zum 24.10.2026 verlangte diese Pruefung ("30", "abgeleitet") — der
    # Fehler als Soll. Ein Treffer im Landesdatensatz setzt keinen Rechtsfall
    # (Chat 01, 24.10.2026, #98.4; Richtungsregel DR-0032).
    pruefe("ein Geltungsbereich setzt keinen Rechtsfall, er verweist auf die Urkunde",
           (e_blp["rechtsfall_herkunft"], "Planurkunde" in e_blp["rechtsfall_hinweis"],
            any(z in e_blp["rechtsfall_hinweis"] for z in ('"30"', "§ 30"))),
           ("nicht_ableitbar", True, False))
    pruefe("der Vorbehalt nennt die Festsetzungen",
           "Festsetzungen" in e_blp["vorbehalt"] and "Planurkunde" in e_blp["vorbehalt"],
           True)
    leer = blp.ergebnis(blp.am_punkt(gpfad, (900.0, 900.0)), (900.0, 900.0), "x", gpfad)
    # Kein Treffer ist kein § 34: rund ein Viertel der Gemeinden fehlt im
    # Landesdatensatz (Pruefbericht #103/#98.4).
    pruefe("ausserhalb jedes Plans: kein Plan im Landesdatensatz, nicht § 34",
           (leer["anzahl"], "lückenhaft" in leer["rechtsfall_hinweis"],
            leer["rechtsfall_hinweis"].startswith("34")), (0, True, False))
    pruefe("die Lizenz der Bauleitplaene ist nicht zero, und der Vermerk sagt es",
           (e_blp["quelle"]["lizenz"], "Land NRW" in e_blp["quelle"]["lizenz_vermerk"]),
           ("dl-de/by-2-0", True))
    pruefe("der Bericht sagt nicht mehr 'spricht fuer § 34'",
           "spricht fuer" in blp.bericht(leer), False)
    pruefe("und auch das ist nur ein Hinweis",
           leer["rechtsfall_herkunft"], "nicht_ableitbar")
    # Ohne Index muss dasselbe herauskommen — nur langsamer.
    ohne = baue_geopackage(ordner / "bplan-ohne.gpkg", zeilen, mit_rtree=False)
    e_ohne = blp.ergebnis(blp.am_punkt(ohne, (50.0, 50.0)), (50.0, 50.0), "x", ohne)
    pruefe("ohne R-Baum dieselben Treffer",
           (e_ohne["suchweg"], e_ohne["anzahl"]), ("voller Durchlauf", 2))
    pruefe("Ebenen und Spalten sind abfragbar",
           (len(gpkg.ebenen(gpkg.oeffnen(gpfad))),
            "nr" in gpkg.felder(gpkg.oeffnen(gpfad), "bplan")), (1, True))
    (ordner / "keins.gpkg").write_text("{\"type\": \"FeatureCollection\"}")
    pruefe_fehler("was kein GeoPackage ist, wird gemeldet",
                  lambda: gpkg.punkt_abfragen(ordner / "keins.gpkg", (0.0, 0.0)),
                  "kein GeoPackage")
    pruefe_fehler("eine Datei, die es nicht gibt, ebenso",
                  lambda: gpkg.punkt_abfragen(ordner / "fehlt.gpkg", (0.0, 0.0)),
                  "gibt es nicht")

    print("\n5a · Die gemeinsame Punktauskunft")
    from sitecontext import punktauskunft as pa
    attribute = {"IRW_WERT": "3450", "GENA": "Musterstadt", "LEER": "", "EXTRA": "x"}
    pruefe("Kandidat wird gefunden, Schreibweise egal",
           pa.hole(attribute, ["irw_wert"]), ("3450", "IRW_WERT"))
    pruefe("leere Felder zaehlen nicht als Treffer",
           pa.hole(attribute, ["LEER", "GENA"]), ("Musterstadt", "GENA"))
    pruefe("kein Kandidat passt", pa.hole(attribute, ["GIBTSNICHT"]), (None, None))
    pruefe("Zahl aus deutschem Text", pa.zahl("1.234,50"), 1234.5)
    pruefe("Zahl bleibt Zahl", pa.zahl(42), 42.0)
    pruefe("was keine Zahl ist, wird keine", pa.zahl("k. A."), None)
    gelesen = pa.lies(attribute, {"wert": ["IRW_WERT"], "ort": ["GENA"]}, ("wert",))
    pruefe("Werte benannt und getypt", gelesen["werte"], {"wert": 3450.0, "ort": "Musterstadt"})
    pruefe("was nicht gelesen wurde, wird genannt",
           gelesen["nicht_zugeordnet"], ["EXTRA", "LEER"])
    pruefe("ein Eintrag braucht keine Auswahl",
           pa.eindeutig(["a"], str, "Richtwert"), "a")
    pruefe_fehler("kein Eintrag wird gemeldet",
                  lambda: pa.eindeutig([], str, "Richtwert"), "Kein Richtwert")
    pruefe_fehler("mehrere Eintraege werden aufgelistet",
                  lambda: pa.eindeutig(["a", "b"], str, "Richtwert", "so waehlen"),
                  "entscheidet nicht dieses Werkzeug")
    pruefe("Tausenderpunkt und Dezimalkomma", pa.tsd(1234567.5, 2), "1.234.567,50")

    print("\n5b · Immobilienrichtwert — der Erloeskennwert aus amtlicher Quelle")
    from sitecontext import immobilienrichtwert as irw
    viereck = [[(0.0, 0.0), (60.0, 0.0), (60.0, 60.0), (0.0, 60.0), (0.0, 0.0)]]
    gross = [[(-20.0, -20.0), (80.0, -20.0), (80.0, 80.0), (-20.0, 80.0), (-20.0, -20.0)]]
    irw_shp = baue_irw_shapefile(ordner / "irw", [
        (viereck, 3450, 1, 13, 4711, "Musterstadt"),
        (gross, 2890, 2, 13, 4712, "Musterstadt")])

    pruefe("abgeschnittene Feldnamen werden gefunden",
           sorted(irw.felder_der_datei(irw_shp)),
           ["GART", "GENA", "IMRW", "NUMZ", "STAG", "TEILMA"])
    pruefe_fehler("zwei Richtwerte am Punkt werden nicht geraten",
                  lambda: irw.aus_shapefile(irw_shp, (30.0, 30.0)),
                  "entscheidet nicht dieses Werkzeug")
    g = irw.aus_shapefile(irw_shp, (30.0, 30.0), teilmarkt=1)
    e_irw = irw.ergebnis(g, (30.0, 30.0), "Punkt von Hand")
    pruefe("Teilmarkt waehlt aus", e_irw["verkaufspreis_eur_je_m2_wfl"], 3450.0)
    pruefe("Herkunft ist amtlich", e_irw["herkunft"], "amtlich")
    pruefe("der Richtwert wird aus IMRW gelesen",
           e_irw["feldzuordnung"].get("wert_eur_je_m2"), "IMRW")
    pruefe("der Stichtag aus STAG", e_irw["feldzuordnung"].get("stichtag"), "STAG")
    pruefe("die Gebaeudeart aus GART",
           e_irw["feldzuordnung"].get("gebaeudeart"), "GART")
    pruefe("nichts bleibt unbemerkt liegen", e_irw["nicht_zugeordnet"], [])
    pruefe("die Beschriftung nennt Nummer und Teilmarkt",
           "Nr. 4711" in e_irw["beschriftung"] and "Teilmarkt 1" in e_irw["beschriftung"], True)
    pruefe("der Vorbehalt nennt das Standardobjekt",
           "Standardobjekt" in e_irw["vorbehalt"] and "Neubau" in e_irw["vorbehalt"], True)
    pruefe_fehler("ein Teilmarkt, den es hier nicht gibt, wird gemeldet",
                  lambda: irw.aus_shapefile(irw_shp, (30.0, 30.0), teilmarkt=5),
                  "Geführt werden hier")
    pruefe_fehler("ausserhalb jeder Zone wird gesagt, dass nichts da ist",
                  lambda: irw.aus_shapefile(irw_shp, (500.0, 500.0), teilmarkt=1),
                  "An dieser Stelle gibt es keinen Immobilienrichtwert")
    # Die Meldung landet auf einer oeffentlichen Seite und in einem Protokoll.
    # Die Koordinate beantwortet die Frage nicht und schreibt die genaue Lage
    # des Grundstuecks in beides hinein.
    try:
        irw.aus_shapefile(irw_shp, (500.0, 500.0), teilmarkt=1)
        ohne_text = ""
    except irw.OhneTreffer as fehler:
        ohne_text = str(fehler)
    pruefe("und nennt dabei keine Koordinate",
           "500" not in ohne_text and "/" not in ohne_text, True)
    # Nur eine Zone am Punkt: dann braucht es keine Auswahl.
    einzeln = irw.aus_shapefile(irw_shp, (-10.0, -10.0))
    pruefe("eindeutige Lage braucht keine Auswahl",
           irw.ergebnis(einzeln, (-10.0, -10.0), "x")["verkaufspreis_eur_je_m2_wfl"], 2890.0)

    print("\n6b · Mehrere Flurstuecke zu einem Grundstueck")
    from sitecontext.vereinigen import VereinigungFehler, probe, umring
    from sitecontext.geometrie import flaeche as _flaeche

    # Zwei Quadrate mit gemeinsamer Kante — der Normalfall im Kataster.
    # In UTM-Groessenordnung, damit die Datei am Ende auch durch kontext.py geht:
    # kleine Zahlen liest der Leser zu Recht als WGS84 und weist sie zurueck.
    OX, OY = 353000.0, 5657000.0
    def hier(punkte):
        return [[OX + x, OY + y] for x, y in punkte]
    links = hier([[0, 0], [10, 0], [10, 10], [0, 10]])
    rechts = hier([[10, 0], [20, 0], [20, 10], [10, 10]])
    u = umring([links, rechts])
    pruefe("zwei Quadrate ergeben ein Rechteck", len(u), 4)
    pruefe("die Flaeche ist die Summe", round(_flaeche(u), 1), 200.0)
    pruefe("die Kreuzprobe stimmt", probe([links, rechts], u)["stimmig"], True)

    # Ein Punkt mehr auf der gemeinsamen Kante: das Kataster fuehrt die Grenze
    # nicht immer mit denselben Punkten. Die Kanten muessen trotzdem aufgehen.
    rechts_fein = hier([[10, 0], [20, 0], [20, 10], [10, 10], [10, 4]])
    u2 = umring([links, rechts_fein])
    pruefe("zusaetzlicher Punkt auf der gemeinsamen Kante stoert nicht",
           round(_flaeche(u2), 1), 200.0)

    # Umgekehrte Reihenfolge und im Uhrzeigersinn gefuehrte Ringe: dasselbe.
    pruefe("Reihenfolge und Drehsinn sind egal",
           round(_flaeche(umring([rechts[::-1], links])), 1), 200.0)

    # Ein Ring bleibt, was er ist.
    pruefe("ein einzelner Ring bleibt unveraendert", len(umring([links])), 4)

    fern = hier([[30, 0], [40, 0], [40, 10], [30, 10]])
    pruefe_fehler("getrennte Flurstuecke werden nicht zusammengerechnet",
                  lambda: umring([links, fern]), "nicht")
    ecke = hier([[10, 10], [20, 10], [20, 20], [10, 20]])
    pruefe_fehler("Beruehrung in einem Punkt reicht nicht",
                  lambda: umring([links, ecke]), "Grenzpunkt")
    ueber = hier([[5, 0], [15, 0], [15, 10], [5, 10]])
    pruefe_fehler("ueberlappende Flurstuecke werden gemeldet",
                  lambda: umring([links, ueber]), "überlappen")

    # Und das Ganze in der erzeugten Datei: Umring vorn, Teile dahinter.
    def teil(ring, kennung, flaeche_m2, lage):
        return {"feature": {"type": "Feature", "properties": {"flstnrzae": kennung},
                            "geometry": {"type": "Polygon",
                                         "coordinates": [ring + [ring[0]]]}},
                "kennung": kennung, "gemarkung": "Beispielheim",
                "gemarkungsschluessel": "000000", "flur": "001",
                "flaeche_amtlich_m2": flaeche_m2, "lagebezeichnung": lage,
                "tatsaechliche_nutzung": "Wohnbauflaeche", "objektkennung": "X" + kennung,
                "stand": "2026-01-01T00:00:00Z", "quelle": {"dienst": ad.LIKA}}

    a2 = {**t[0], "eingabe": "Weg 1, Beispielheim",
          "quelle": {"dienst": "test", "stand_der_daten": "2026-07-01"}}
    zwei = ad.geojson([a2, a2], [teil(links, "1", 100.2, "Weg 1"),
                                 teil(rechts, "2", 99.9, "Weg 3")])
    pruefe("Umring steht vorn", zwei["features"][0]["properties"]["teilflurstuecke"],
           ["1", "2"])
    pruefe("Umring ist als gerechnet gekennzeichnet",
           zwei["features"][0]["properties"]["herkunft"], "abgeleitet")
    pruefe("die Teile stehen dahinter", len(zwei["features"]), 3)
    pruefe("die amtliche Flaeche ist die Summe",
           zwei["flurstueck"]["flaeche_amtlich_m2"], 200.1)
    pruefe("die Kennung nennt beide", zwei["flurstueck"]["kennung"], "1 + 2")
    pruefe("der Vorbehalt nennt die Einzelflaechen",
           "100.2 m²" in zwei["flurstueck_herkunft"]["vorbehalt"], True)
    kpfad3 = ordner / "grundstueck-zwei.geojson"
    kpfad3.write_text(json.dumps(zwei, ensure_ascii=False))
    from sitecontext.kontext import lies_amtliche_angaben, lies_flurstueck as lf3
    ring3, kennung3 = lf3(kpfad3)
    pruefe("kontext.py liest den Umring", (kennung3, len(ring3)), ("1 + 2", 4))
    pruefe("kontext.py liest die Summe",
           lies_amtliche_angaben(kpfad3)["flaeche_m2"], 200.1)

    print("\n7 · Die erzeugte Datei passt in kontext.py")
    kpfad2 = ordner / "grundstueck.geojson"
    kpfad2.write_text(json.dumps(e, ensure_ascii=False))
    from sitecontext.kontext import lies_flurstueck
    ring, kennung = lies_flurstueck(kpfad2)
    pruefe("kontext.py liest die Kennung", kennung, "344/17")
    pruefe("kontext.py liest den Ring", len(ring), 4)

    print("\n8 · Gebietscache — dieselbe Kachel nicht zweimal laden")
    import os as _os
    import time as _zeit8
    from sitecontext import kachelcache
    c_ordner = ordner / "cache"
    arbeits = ordner / "lauf1"
    arbeits.mkdir()
    cache = kachelcache.Cache(c_ordner, budget_mb=0.001)
    kachel = arbeits / "LoD2_32_355_5645_1_NW.gml"
    kachel.write_bytes(b"x" * 500)

    pruefe("leerer Cache bedient nicht",
           cache.hole(kachel.name, 500, arbeits / "leer"), False)
    pruefe("Ablegen gelingt", cache.lege_ab(kachel), True)
    pruefe("die Kachel liegt im Cache", (c_ordner / kachel.name).is_file(), True)

    lauf2 = ordner / "lauf2"
    lauf2.mkdir()
    pruefe("zweiter Lauf wird aus dem Cache bedient",
           cache.hole(kachel.name, 500, lauf2), True)
    pruefe("der zweite Lauf hat die Kachel", (lauf2 / kachel.name).is_file(), True)
    # Harter Verweis: derselbe Inhalt, nicht zweimal auf der Platte. Auf einem
    # Dateisystem ohne harte Verweise wird kopiert — dann stimmt der Inhalt,
    # nicht die Inode. Geprueft wird deshalb beides zusammen.
    gleich = ((lauf2 / kachel.name).stat().st_ino == (c_ordner / kachel.name).stat().st_ino
              or (lauf2 / kachel.name).read_bytes() == b"x" * 500)
    pruefe("Inhalt kommt an (Verweis oder Kopie)", gleich, True)

    lauf3 = ordner / "lauf3"
    lauf3.mkdir()
    pruefe("falsche Groesse ist ein Fehlschlag, kein Treffer",
           cache.hole(kachel.name, 999, lauf3), False)
    pruefe("dann liegt dort auch nichts", (lauf3 / kachel.name).exists(), False)
    pruefe("unbekannte Kachel ist ein Fehlschlag",
           cache.hole("gibtsnicht.gml", 10, lauf3), False)

    # Budget: 0,001 MB = 1000 Byte. Zwei Kacheln zu 500 Byte passen genau,
    # die dritte draengt die aelteste heraus.
    for i, name in enumerate(("LoD2_32_355_5646_1_NW.gml", "LoD2_32_355_5647_1_NW.gml")):
        w = arbeits / name
        w.write_bytes(b"y" * 500)
        cache.lege_ab(w)
        _os.utime(c_ordner / name, (1000 + i, 1000 + i))
    _os.utime(c_ordner / kachel.name, (500, 500))       # die aelteste
    anzahl, groesse = cache.bestand()
    pruefe("drei Kacheln im Cache", (anzahl, groesse), (3, 1500.0))
    raus = cache.aufraeumen()
    pruefe("die aelteste faellt heraus", raus, [kachel.name])
    pruefe("das Budget ist wieder eingehalten", cache.bestand()[1] <= 1000.0, True)

    # Ein Treffer macht eine Kachel jung — sonst wirft der Cache genau das
    # heraus, was gerade alle brauchen.
    jung = "LoD2_32_355_5646_1_NW.gml"
    _os.utime(c_ordner / jung, (500, 500))
    vorher8 = (c_ordner / jung).stat().st_mtime
    cache.hole(jung, 500, lauf3)
    pruefe("ein Treffer setzt die Nutzungszeit neu",
           (c_ordner / jung).stat().st_mtime > vorher8, True)

    print("\n9 · Grundstücksmarktdaten NRW")
    from sitecontext import grundstuecksmarktdaten as gmd
    g_ordner = ordner / "gmd"
    g_ordner.mkdir()

    # Die Zahlen sind die echten aus dem Datensatz (Stand 2026-09-15,
    # Berichtsjahr 2025) für Köln und eine erfundene Gemeinde ohne Werte.
    # Erfunden wird hier nur, was leer ist — nicht, was eine Zahl trägt.
    def schreib(name, kopf, zeilen):
        (g_ordner / name).write_text(
            "\n".join([";".join(f'"{x}"' for x in kopf)] + zeilen) + "\n",
            encoding="latin-1")

    schreib("schluessel.csv",
            ["ags", "name", "kreis_kreisfreiestadt", "gaa_kennz", "gaa_name",
             "region_kuerzel", "region_name"],
            ['"05315000";"Köln";"Köln";"11400";'
             '"Der Gutachterausschuss für Grundstückswerte in der Stadt Köln";'
             '"RKN";"Region Köln"',
             '"05999999";"Beispielstadt";"Beispielkreis";"99999";'
             '"Beispielausschuss";"RBX";"Region Beispiel"'])
    schreib("we.csv",
            ["ags", "name", "gaa_kennz", "region_kuerzel", "berichtsjahr",
             "we_a_neu", "we_wf_neu", "we_euqm_neu"],
            ['"05315000";"Köln";"11400";"RKN";"2025";"26";"83";"6490"',
             '"05999999";"Beispielstadt";"99999";"RBX";"2025";"*";;'])
    schreib("baulandpreise.csv",
            ["ags", "name", "gaa_kennz", "region_kuerzel", "berichtsjahr",
             "mfh20_gu_euqm", "mfh20_mi_euqm", "mfh20_ma_euqm"],
            ['"05315000";"Köln";"11400";"RKN";"2025";"1130";"1030";"810"',
             '"05999999";"Beispielstadt";"99999";"RBX";"2025";"-";"-";"-"'])
    schreib("lzs.csv",
            ["ags", "name", "gaa_kennz", "region_kuerzel", "berichtsjahr",
             "mfh_lzs_unsicher", "mfh_lzs", "mfh_anz", "mfh_kp", "mfh_miete",
             "mfh_bwk", "mfh_rnd", "mfh_gnd",
             "efh_lzs_unsicher", "efh_lzs", "efh_anz", "efh_kp", "efh_miete",
             "efh_bwk", "efh_rnd", "efh_gnd"],
            ['"05315000";"Köln";"11400";"RKN";"2025";;"2,9";"98";"2978";"11,7";'
             '"17,4";"36";"80";"ja";"3,1";"7";"3400";"10,0";"20,0";"40";"80"'])

    e9 = gmd.ergebnis(g_ordner, "05315000")
    pruefe("die Gemeinde wird benannt", e9["gemeinde"], "Köln")
    pruefe("der Gutachterausschuss steht dabei",
           "Stadt Köln" in e9["gutachterausschuss"], True)
    pruefe("Neubaupreis Eigentumswohnung",
           e9["verkaufspreis_eur_je_m2_wfl"], 6490.0)
    pruefe("mit Fallzahl", e9["erloes"]["faelle"], 26.0)
    pruefe("Bauland gute Lage",
           e9["boden"]["geschosswohnungsbau_eur_je_m2"]["gu"]["wert"], 1130.0)
    pruefe("Liegenschaftszinssatz mit Komma gelesen",
           e9["ertrag"]["liegenschaftszinssatz_prozent"]["wert"], 2.9)
    pruefe("Bewirtschaftungskosten", e9["ertrag"]["bewirtschaftungskosten_prozent"]["wert"], 17.4)
    pruefe("Restnutzungsdauer", e9["ertrag"]["restnutzungsdauer_jahre"]["wert"], 36.0)
    pruefe("Gemeindedurchschnitt ist abgeleitet, nicht festgesetzt",
           e9["herkunft"], "abgeleitet")
    pruefe("der Vorbehalt nennt die fehlende Geometrie",
           "kennt keine Geometrie" in e9["vorbehalt"], True)

    # Was der Ausschuss selbst als unsicher kennzeichnet, muss sichtbar sein.
    e9b = gmd.ergebnis(g_ordner, "05315000", "efh")
    pruefe("statistisch unsicher wird gemeldet",
           e9b["ertrag"]["statistisch_unsicher"], True)
    pruefe("mfh ist nicht unsicher", e9["ertrag"]["statistisch_unsicher"], False)

    # Ein Marker ist keine Null.
    e9c = gmd.ergebnis(g_ordner, "05999999")
    pruefe("ohne Wert kein Preis", e9c["verkaufspreis_eur_je_m2_wfl"], None)
    pruefe("dann ist die Herkunft nicht_ableitbar", e9c["herkunft"], "nicht_ableitbar")
    pruefe("das Zeichen wird weitergegeben, nicht gedeutet",
           e9c["erloes"]["verkaufspreis_eur_je_m2_wfl"]["zeichen"], "*")
    pruefe("und die Deutung ausdruecklich offengelassen",
           "sagt die mitgelieferte Erläuterung nicht"
           in e9c["erloes"]["verkaufspreis_eur_je_m2_wfl"]["grund"], True)
    pruefe("ohne Liegenschaftszinssatz wird das gesagt",
           e9c["ertrag"]["vorhanden"], False)
    pruefe("Marker werden nie zu Null", gmd.zahl("-"), None)
    pruefe("und Komma bleibt Dezimaltrennzeichen", gmd.zahl("2,9"), 2.9)
    pruefe("Tausenderpunkt ebenfalls", gmd.zahl("1.130"), 1130.0)

    pruefe_fehler("fremdes Bundesland wird abgewiesen",
                  lambda: gmd.ergebnis(g_ordner, "09162000"), "Nordrhein-Westfalen")
    pruefe_fehler("unbekannte Objektart wird abgewiesen",
                  lambda: gmd.ergebnis(g_ordner, "05315000", "villa"), "unbekannt")

    # Der Gemeindeschluessel kommt aus dem grundstueck.geojson.
    gpfad9 = ordner / "gs-mit-ags.geojson"
    gpfad9.write_text(json.dumps({"adresse": {"gemeindeschluessel": "05315000"}}))
    pruefe("Gemeindeschluessel aus dem Grundstueck",
           gmd.gemeindeschluessel(gpfad9), "05315000")
    gpfad9b = ordner / "gs-ohne-ags.geojson"
    gpfad9b.write_text(json.dumps({"adresse": {"gemeindeschluessel": "000"}}))
    pruefe_fehler("ein abgeschnittener Schluessel wird erkannt",
                  lambda: gmd.gemeindeschluessel(gpfad9b), "brauchbaren Gemeindeschlüssel")
    pruefe("der Bericht laesst sich erzeugen", "6.490" in gmd.bericht(e9), True)

    print("\n10 · holen.py — landesweite Bestände brauchen kein Flurstück")
    from sitecontext import holen as h10
    import io, contextlib

    def lauf10(argv):
        aus = io.StringIO()
        try:
            with contextlib.redirect_stdout(aus):
                code = h10.main(argv)
        except SystemExit as f:
            return 2, str(f)
        return code, aus.getvalue()

    code10, text10 = lauf10([])
    pruefe("ohne alles bleibt es eine Fehlermeldung", code10, 2)
    pruefe("und sie nennt den Ausweg",
           "--grundstuecksmarktdaten" in text10, True)
    code10b, text10b = lauf10(["--grundstuecksmarktdaten", "--nur-anzeigen"])
    pruefe("landesweit laeuft ohne Flurstueck", code10b, 0)
    pruefe("und sagt das auch",
           "nur die landesweiten Bestaende" in text10b, True)
    pruefe("ohne Flurstueck keine Kachelabfrage",
           "LoD2" not in text10b and "ALKIS" not in text10b, True)

    # Die Belegdatei gehoert dorthin, worueber sie Auskunft gibt — nicht in
    # das Verzeichnis, das zufaellig offen war. Im Betrieb aufgefallen:
    # `sudo -u firn` aus /root, 500 MB erfolgreich geladen, dann Traceback.
    from unittest import mock
    beleg_ordner = ordner / "belegziel"
    beleg_ordner.mkdir()
    arbeitsordner = ordner / "woanders"
    arbeitsordner.mkdir()
    falsch = []

    def tu_nichts(eintrag, ziel10, nur_anzeigen, cache=None):
        return {**eintrag, "datei": eintrag["name"], "sha256": "sha256:x",
                "aus_cache": False, "lizenz": "x", "geladen_am": "x"}

    with mock.patch.object(h10, "herunterladen", tu_nichts), \
         mock.patch.object(h10, "gmd_datei",
                           lambda: {"produkt": "grundstuecksmarktdaten",
                                    "name": "GMDNRW_CSV.zip", "url": "x",
                                    "groesse": 1, "stand": None}), \
         mock.patch.object(h10, "auspacken", lambda *a, **k: None), \
         mock.patch.object(h10.manifest_modul, "fortschreiben",
                           lambda *a, **k: None):
        import zipfile as z10
        with z10.ZipFile(beleg_ordner / "GMDNRW_CSV.zip", "w") as archiv:
            archiv.writestr("schluessel.csv", "ags\n")
        code10c, _ = lauf10(["--grundstuecksmarktdaten", "--ziel",
                             str(arbeitsordner), "--boris-ziel",
                             str(beleg_ordner)])
    pruefe("landesweiter Lauf endet sauber", code10c, 0)
    pruefe("die Belegdatei liegt bei den Bestaenden",
           (beleg_ordner / "quellen.json").exists(), True)
    pruefe("und nicht im Arbeitsverzeichnis",
           (arbeitsordner / "quellen.json").exists(), False)

    print("\n11 · Die vier Befunde vom ersten echten Lauf (26.09.2026)")
    # Alle vier stammen aus einem einzigen Lauf ueber Am Koenigsweg, Koeln.
    # Keinen davon haette die bisherige Regression gefunden.
    from sitecontext.adresse import amtlicher_gemeindeschluessel as ags
    from sitecontext import geopackage as gp11
    from sitecontext import immobilienrichtwert as irw11

    # (1) Der Gemeindeschluessel steht beim Dienst in vier Teilen.
    koeln = {"landschl": "05", "regbezschl": "3", "kreisschl": "15", "gmdschl": "000"}
    pruefe("AGS wird aus vier Teilen gesetzt", ags(koeln), "05315000")
    pruefe("gmdschl allein ist kein AGS", ags(koeln) == koeln["gmdschl"], False)
    pruefe("fehlt ein Teil, gibt es keinen halben Schluessel",
           ags({"landschl": "05", "gmdschl": "000"}), None)
    pruefe("kurze Teile werden aufgefuellt",
           ags({"landschl": "5", "regbezschl": "3", "kreisschl": "1", "gmdschl": "5"}),
           "05301005")

    # (2) Begleittabellen sind keine Frage an den Benutzer.
    echt = {"tabelle": "PlaeneNachBauGB", "geometrieart": "POLYGON",
            "geometriespalte": "geom", "srs_id": 25832}
    beiwerk = [{"tabelle": "PlanDokumente", "geometrieart": None,
                "geometriespalte": "geom", "srs_id": 99999},
               {"tabelle": "PlanDokumente__ATTACH", "geometrieart": None,
                "geometriespalte": "geom", "srs_id": 99999}]
    pruefe("die eine Flaechenebene wird genommen",
           (gp11._einzige_flaechenebene([beiwerk[0], echt, beiwerk[1]]) or {}).get("tabelle"),
           "PlaeneNachBauGB")
    zweite = {**echt, "tabelle": "NochEine"}
    pruefe("zwei Flaechenebenen bleiben eine Frage an den Menschen",
           gp11._einzige_flaechenebene([echt, zweite]), None)
    pruefe("eine einzige Ebene wird immer genommen",
           (gp11._einzige_flaechenebene([beiwerk[0]]) or {}).get("tabelle"),
           "PlanDokumente")

    # ------------------------------------------- Ueberschwemmungsgebiete ---
    # Das erste K.-o.-Kriterium. Geprueft wird nicht, ob die Feldnamen stimmen
    # (siehe baue_uesg_shapefile), sondern was davon unabhaengig ist: welche
    # Lage welche Rechtsfolge traegt.
    from sitecontext import ueberschwemmungsgebiet as U
    from sitecontext import punktauskunft as pa11
    import tempfile as _tf

    def _kasten(x0, y0, breite=100.0):
        return [[(x0, y0), (x0 + breite, y0), (x0 + breite, y0 + breite),
                 (x0, y0 + breite), (x0, y0)]]

    with _tf.TemporaryDirectory() as tmp:
        ordner = Path(tmp)
        # Der Rhein liegt links, das ermittelte HQ200 greift weiter nach
        # rechts — wie in der Wirklichkeit, wo die ermittelte Flaeche groesser
        # ist als die festgesetzte.
        # Dateinamen und Feldsaetze wie im echten Archiv.
        baue_uesg_shapefile(ordner / "festgesetzte_Ueberschwemmungsgebiete",
                            [(_kasten(358000, 5643000), "2", "Rhein",
                              "Amt_11_2015_Rhein.pdf", "16.3.2015", "BR Köln")])
        baue_uesg_shapefile(
            ordner / "vorlaeufig_gesicherte_Ueberschwemmungsgebiete",
            [(_kasten(360000, 5643000), "2718", "Strunder Bach",
              "", "", "BR Köln")],
            felder=("GEWKZ", "NAME", "BR"))
        baue_uesg_shapefile(
            ordner / "ermittelte_Ueberschwemmungsgebiete",
            [(_kasten(358000, 5643000, 300.0), "2",
              "Rhein HQ200 (StEB Köln); Stand 2020", "", "", "BR Köln")],
            felder=("GEWKZ", "NAME", "DATUM", "BR"))
        # Die preussische Aufnahme liegt im Archiv und wird nicht ausgewertet.
        baue_uesg_shapefile(
            ordner / "Ueberschwemmungsgebiete_preussische_Aufnahme",
            [(_kasten(358000, 5643000, 800.0), "2", "Rhein", "", "1890",
              "BR Köln")],
            felder=("GEWKZ", "NAME", "DATUM", "BR"))

        im_fest = (358050.0, 5643050.0)
        nur_ermittelt = (358250.0, 5643250.0)
        daneben = (390000.0, 5643050.0)

        e = U.ergebnis(U.aus_ordner(ordner, im_fest), im_fest)
        pruefe("UESG: festgesetzt ist rot", e["bebaubarkeit"], "rot")
        pruefe("UESG: und heisst Bauverbot", e["bauverbot"], True)
        rot = next(b for b in e["befunde"] if b["art"] == "rot")
        pruefe("UESG: § 78 Abs. 4 benannt",
               "§ 78 Absatz 4 WHG" in rot["rechtsfolge"], True)
        pruefe("UESG: die Ausnahme nach Abs. 5 steht daneben",
               "§ 78 Absatz 5 WHG" in rot.get("ausnahme", ""), True)
        pruefe("UESG: die Verordnung wird genannt",
               rot.get("verordnung"), "Amt_11_2015_Rhein.pdf")
        pruefe("UESG: am selben Punkt greift auch das ermittelte Gebiet",
               sorted(b["ebene"] for b in e["befunde"]),
               ["ermittelt", "festgesetzt"])
        pruefe("UESG: die Dateien sind gehasht",
               e["quelle"]["belege"]["festgesetzt"]["sha256"].startswith("sha256:"),
               True)
        pruefe("UESG: Dateiweg ist amtlich", e["herkunft"], "amtlich")
        # Die preussische Aufnahme liegt ueber demselben Punkt und darf
        # trotzdem in keinem Befund auftauchen.
        pruefe("UESG: die preussische Aufnahme erzeugt keinen Befund",
               [b["ebene"] for b in e["befunde"] if "preuss" in b["ebene"]], [])
        # Zwei Ebenen gibt es nur im Dienst. Das ist keine Luecke im Bestand
        # des Anwenders, sondern eine im Archiv des Landes — und etwas
        # anderes als eine fehlende Datei.
        pruefe("UESG: was nur im Dienst liegt, wird so benannt",
               sorted(e["quelle"]["nur_im_dienst"]),
               ["Rückgewinnbare Rückhalteflächen", "Überflutetes Gebiet"])
        pruefe("UESG: und gilt nicht als geprueft",
               [t for t in e["geprueft"] if "Rückhalt" in t or "Überflutet" in t],
               [])
        # Eine vorlaeufige Sicherung fuehrt keine Verordnung. Das Modul darf
        # daran nicht scheitern und auch keine Luecke daraus machen.
        vg = (357999.0, 5642999.0)
        evg = U.ergebnis(U.aus_ordner(ordner, (360050.0, 5643050.0)),
                         (360050.0, 5643050.0))
        pruefe("UESG: vorlaeufig gesichert ist ebenso rot",
               evg["bebaubarkeit"], "rot")
        bvg = evg["befunde"][0]
        pruefe("UESG: § 78 Abs. 8 stellt sie gleich",
               "§ 78 Absatz 8" in bvg["rechtsfolge"], True)
        pruefe("UESG: ohne Verordnung kein erfundener Eintrag",
               "verordnung" in bvg, False)
        pruefe("UESG: der Gewaessername steht trotzdem da",
               "Strunder Bach" in bvg["text"], True)
        del vg

        e2 = U.ergebnis(U.aus_ordner(ordner, nur_ermittelt), nur_ermittelt)
        pruefe("UESG: ermittelt allein ist gelb", e2["bebaubarkeit"], "gelb")
        pruefe("UESG: und kein Bauverbot", e2["bauverbot"], False)
        pruefe("UESG: § 78b statt § 78 Abs. 4",
               "§ 78b" in e2["befunde"][0]["rechtsfolge"]
               and "§ 78 Absatz 4" not in e2["befunde"][0]["rechtsfolge"], True)

        e3 = U.ergebnis(U.aus_ordner(ordner, daneben), daneben)
        pruefe("UESG: ausserhalb ist gruen", e3["bebaubarkeit"], "gruen")
        pruefe("UESG: kein Treffer heisst nicht hochwasserfrei",
               "§ 78b" in e3["vorbehalt"] and "Starkregen" in e3["vorbehalt"], True)

        # Eine fehlende Datei ist keine Ebene ohne Treffer. Das ist der
        # Unterschied zwischen „hier gilt nichts" und „hier wurde nicht
        # nachgesehen", und er gehoert in die Auskunft.
        for endung in (".shp", ".dbf", ".cpg"):
            (ordner / ("festgesetzte_Ueberschwemmungsgebiete" + endung)).unlink()
        e4 = U.ergebnis(U.aus_ordner(ordner, im_fest), im_fest)
        pruefe("UESG: fehlende Ebene wird benannt",
               e4["quelle"]["ohne_datei"], ["Festgesetzte Überschwemmungsgebiete"])
        pruefe("UESG: und gilt nicht als gruen", e4["bebaubarkeit"], "gelb")

        # Zwei passende Dateien sind eine Frage an den Menschen, keine Wahl
        # auf Verdacht: eine falsch gelesene Datei erzeugt ein Bauverbot.
        baue_uesg_shapefile(ordner / "ermittelte_Ueberschwemmungsgebiete_2024",
                            [(_kasten(358000, 5643000), "2", "Rhein", "", "",
                              "BR")])
        pruefe_fehler("UESG: zwei Dateien auf einer Ebene brechen ab",
                      lambda: U.aus_ordner(ordner, im_fest), "Mehrere Dateien")

    # Die Antwort des Landes steht in Attributen, nicht im Elementtext. Ein
    # Auswerter, der nach Text sucht, meldet hier „kein Treffer" — das
    # Gegenteil dessen, was dasteht. Wortlaut vom 27.09.2026.
    echt = (b'<?xml version="1.0" encoding="UTF-8"?>'
            b'<FeatureInfoResponse xmlns="http://www.esri.com/wms" '
            b'xmlns:esri_wms="http://www.esri.com/wms">'
            b'\t<FIELDS OBJECTID="3112" Typ="1" gewkz="2" name="Rhein" '
            b'uesg_pdf="Amt_11_2015_Rhein.pdf" datum="16.3.2015" '
            b'BR="BR K\xc3\xb6ln" erstellt="Null" geaendert="Null" '
            b'Shape="Polygon" shape_Length="389971,407684" '
            b'shape_Area="62297337,993769"/></FeatureInfoResponse>')
    treffer = U._felder_aus_esri(echt)
    pruefe("UESG: die ESRI-Antwort wird ausgewertet", len(treffer), 1)
    pruefe("UESG: der Gewaessername kommt an", treffer[0].get("name"), "Rhein")
    pruefe("UESG: 'Null' ist kein Wert", "erstellt" in treffer[0], False)
    leer = (b'<?xml version="1.0" encoding="UTF-8"?>'
            b'<FeatureInfoResponse xmlns="http://www.esri.com/wms"/>')
    pruefe("UESG: die leere Antwort ist kein Treffer",
           U._felder_aus_esri(leer), [])

    # Die preussische Aufnahme hat keine Rechtsfolge und wird deshalb nicht
    # ausgewertet — ein Befund, der keiner ist, richtet mehr Schaden an als
    # eine Leerstelle.
    pruefe("UESG: preussische Aufnahme bleibt draussen",
           any("preuss" in e["titel"].lower() for e in U.EBENEN), False)
    pruefe("UESG: und das steht in der Auskunft",
           any("preuss" in t.lower() for t in U.NICHT_AUSGEWERTET), True)

    # Zwei Saetze, abgeschrieben aus den Landesdateien am 03.10.2026 (Punkt
    # 356900/5643800, Koeln). Die Pruefungen oben bauen ihre Saetze selbst —
    # und bauen sie damit nach denselben Annahmen, nach denen der Code liest.
    # Diese beiden nicht: sie stehen so im Archiv, mit allem, was daran
    # unschoen ist.
    echt11 = {"lagen": {
        "festgesetzt": [{"GEWKZ": "2", "NAME": "Rhein",
                         "UESG_PDF": "Amt_11_2015_Rhein.pdf",
                         "DATUM": "2015-03-16 00:00:00", "BR": "3"}],
        # Die ermittelten Gebiete fuehren ein DATUM-Feld ohne Datum darin.
        "ermittelt": [{"GEWKZ": "2",
                       "NAME": "Rhein HQ200 (ermittelt durch StEB Köln); "
                               "Stand 2020",
                       "DATUM": "NaT", "BR": "3"}]},
        "quelle": {"art": "dateien", "belege": {}},
        "herkunft": "amtlich"}
    e11 = U.ergebnis(echt11, (356900.0, 5643800.0))
    fest11 = [b for b in e11["befunde"] if b["ebene"] == "festgesetzt"][0]
    erm11 = [b for b in e11["befunde"] if b["ebene"] == "ermittelt"][0]
    pruefe("UESG: das Verordnungsdatum wird deutsch geschrieben",
           fest11["stand"], "16.03.2015")
    pruefe("UESG: 'NaT' ist kein Stand", "stand" in erm11, False)
    # Im gelesenen Wert hat „NaT" nichts verloren. Im rohen Attributsatz
    # bleibt es stehen — der ist der Beleg und wird nicht geschoent.
    erm_t11 = [t for t in e11["treffer"] if t["ebene"] == "ermittelt"][0]
    pruefe("UESG: und steht auch nicht unter den gelesenen Werten",
           "datum" in erm_t11["werte"], False)
    pruefe("UESG: im Belegsatz bleibt der Rohwert stehen",
           erm_t11["attribute"]["DATUM"], "NaT")
    # Das BR-Feld wurde bisher gelesen und weggeworfen. Es ist die Stelle,
    # an die eine Voranfrage geht.
    pruefe("UESG: die Bezirksregierung wird aus dem BR-Feld aufgeloest",
           fest11["behoerde"], "Bezirksregierung Köln")
    pruefe("UESG: eine blosse Ziffer ist der Schluessel, kein Rateversuch",
           pa11.als_datum("NaT") or U.bezirksregierung("3"),
           "Bezirksregierung Köln")
    text11 = U.bericht(e11)
    pruefe("UESG: zur Verordnung heisst es 'erlassen'",
           "Erlassen hat sie: Bezirksregierung Köln" in text11, True)
    # Ein ermitteltes Gebiet hat keine Verordnung — „erlassen hat sie" waere
    # ein Satz ueber eine Urkunde, die es nicht gibt.
    pruefe("UESG: ohne Verordnung wird nichts erlassen",
           "Im Datensatz geführt von: Bezirksregierung Köln" in text11, True)


    # ------------------------------------------------ Wasserschutzgebiete ---
    from sitecontext import wasserschutzgebiet as W
    from sitecontext import punktauskunft as pa12
    from sitecontext import behoerden as bh12

    # Die Zone entscheidet, nicht das Gebiet. Werte aus der Dienstantwort vom
    # 03.10.2026: zone_ fuehrt "1","2","3A","3B", zone_roemisch "I","II",
    # "III A","III B". Beide Schreibungen muessen auf dieselbe Stufe fallen.
    for roh12, stufe12, ampel12 in [("1", "1", "rot"), ("I", "1", "rot"),
                                    ("2", "2", "rot"), ("II", "2", "rot"),
                                    ("3A", "3", "gelb"), ("III A", "3", "gelb"),
                                    ("3B", "3", "gelb"), ("III B", "3", "gelb"),
                                    ("IV", "4", "gelb"), ("Zone 2", "2", "rot")]:
        z12 = W.zone_einordnen(roh12)
        pruefe(f"WSG: Zone {roh12!r} ist Stufe {stufe12}", z12["stufe"], stufe12)
        pruefe(f"WSG: Zone {roh12!r} ist {ampel12}", z12["ampel"], ampel12)
    # Was sich nicht zuordnen laesst, gilt nicht stillschweigend als harmlos.
    unbekannt12 = W.zone_einordnen("Sonderzone X")
    pruefe("WSG: unbekannte Zone wird nicht fuer harmlos gehalten",
           (unbekannt12["stufe"], unbekannt12["ampel"],
            unbekannt12.get("unbekannt")), (None, "gelb", True))
    pruefe("WSG: und sagt, dass die Verordnung gelesen werden muss",
           "Schutzgebietsverordnung" in unbekannt12["folge"], True)

    # Die Behoerdenkuerzel. Alle fuenf Bezirksregierungen am Dienst belegt
    # (03.10.2026), die Kreise aus der schluessel.csv — geraten wird keines.
    for code12, soll12 in [("BR1", "Bezirksregierung Düsseldorf"),
                           ("BR3", "Bezirksregierung Köln"),
                           ("BR5", "Bezirksregierung Münster"),
                           ("BR7", "Bezirksregierung Detmold"),
                           ("BR9", "Bezirksregierung Arnsberg")]:
        pruefe(f"WSG: {code12} ist aufgeloest", W.behoerde(code12), soll12)
    # Ein Kreiskuerzel ist ein Kreisschluessel: KR758 -> 05758.
    # #214 (Lauf auf frischem Klon, 28.11.2026): die echte schluessel.csv liegt
    # in daten/, ausserhalb des Repos — dort war die Pruefung rot ohne Grund,
    # hier gruen nur durch den Rechner. Jetzt eine eigene Tabelle im selben
    # Format (latin-1, Semikolon, Anfuehrungszeichen), und beide Wege:
    # mit Tabelle aufgeloest, ohne Tabelle der Schluessel genannt.
    import sitecontext.behoerden as BH12
    with tempfile.TemporaryDirectory() as t12:
        tab12 = Path(t12) / "schluessel.csv"
        tab12.write_bytes(('"ags";"name";"kreis_kreisfreiestadt"\n'
                           '"05758004";"Bünde";"Herford, Kreis"\n'
                           '"05758000";"Herford, Kreis";"Herford, Kreis"\n'
                           '"05111000";"Düsseldorf";"Düsseldorf"\n').encode("latin-1"))
        vorher12 = BH12._KREISE
        try:
            BH12._KREISE = None
            kr12 = W.behoerde("KR758", daten=tab12)
            BH12._KREISE = None
            ohne12 = W.behoerde("KR758", daten=Path(t12) / "gibt-es-nicht.csv")
        finally:
            BH12._KREISE = vorher12
    pruefe("WSG: ein Kreiskuerzel wird ueber den Schluessel aufgeloest",
           kr12, "Untere Wasserbehörde Kreis Herford")
    pruefe("WSG: ohne Kreistabelle wird der Schluessel genannt, nicht geraten",
           ohne12, "Kreis oder kreisfreie Stadt mit dem Schlüssel 05758 (Kürzel KR758 des Datensatzes)")
    # Was sich nicht aufloesen laesst, wird genannt und nicht erfunden.
    xy12 = W.behoerde("XY2")
    pruefe("WSG: unbekanntes Kuerzel wird nicht erfunden",
           "XY2" in xy12 and "nicht aufgelöst" in xy12, True)
    pruefe("WSG: kein Kuerzel ist kein Text", W.behoerde(""), "")

    # Die echte Dienstantwort vom 03.10.2026, Gebiet Weiler.
    roh12 = {"saetze": [
        {"OBJECTID": "1831", "zone_": "2", "zone_roemisch": "II",
         "gebiet": "490616", "name": "Weiler", "status": "F", "typ": "T",
         "datum_verordnung": "16.12.1991", "zustaendig": "BR3"}],
        "quelle": {"art": "wms", "ebenen": ["4"],
                   "abgefragt_am": "2026-10-03"},
        "herkunft": "abgeleitet"}
    e12 = W.ergebnis(roh12, (352000.0, 5651000.0))
    pruefe("WSG: Zone II ist ein Bauverbot", e12["bauverbot"], True)
    b12 = e12["befunde"][0]
    # Der eigentliche Mehrwert: nicht "hier gilt ein Verbot", sondern welche
    # Urkunde gelesen werden muss.
    pruefe("WSG: der Befund nennt die Verordnung", b12["verordnung"], "16.12.1991")
    pruefe("WSG: und die Behoerde, die sie erlassen hat",
           b12["behoerde"], "Bezirksregierung Köln")

    # Derselbe Ort, derselbe Satz — aber aus dem Landesdatensatz gelesen.
    # Die Datei fuehrt voellig andere Feldnamen als der Dienst, und genau
    # daran ist die erste Fassung gescheitert: in der Kandidatenliste fuers
    # Verordnungsdatum stand "leg_cd", das Feld enthaelt "D", und die
    # Auskunft lautete "die Schutzgebietsverordnung vom D". Keine Pruefung
    # konnte das zeigen — die Vorlage oben ist die Dienstantwort, und der
    # Dienst fuehrt freundlicherweise ein Feld namens "datum_verordnung".
    # Dieser Satz ist aus Wasserschutzgebiete-NRW.shp abgeschrieben
    # (03.10.2026, Gebiet Weiler), nicht nach eigenem Muster gebaut.
    datei12 = {"template": "ProtectedAreaDrinking",
               "eu_cd_pd": "DE_PD_DENW_490616", "leg_cd": "D",
               "ms_cd_pd": "NW_490616", "name": "Weiler", "prot_type": "T",
               "wsg_zone": "3B", "areastatus": "F", "land_cd": "DENW",
               "delivery": "27.09.2026", "metadata": "parea_d_denw.xml",
               "wbusername": "CDS-DENW", "objekt_nr": "22",
               "gebiet_id": "490616", "guelt_seit": "1991/12/23 00:00:00",
               "guelt_bis": "9999/12/31 00:00:00", "behoerde": "BR Köln",
               "aktual_dat": "2017/05/04 00:00:00"}

    def _aus_datei12(satz12):
        return W.ergebnis({"saetze": [satz12],
                           "quelle": {"art": "dateien", "belege": {},
                                      "dateien": ["Wasserschutzgebiete-NRW.shp"]},
                           "herkunft": "amtlich"},
                          (351000.0, 5651000.0))["befunde"][0]

    bd12 = _aus_datei12(datei12)
    pruefe("WSG: aus der Datei kommt ein Datum, kein Buchstabe",
           bd12["verordnung"], "23.12.1991")
    pruefe("WSG: und es steht so im Satz",
           "Schutzgebietsverordnung vom 23.12.1991" in bd12["text"], True)
    # Faellt das Datumsfeld weg, bleibt "leg_cd" im Satz stehen. Es darf
    # trotzdem nicht einspringen.
    ohne12 = {k: v for k, v in datei12.items() if k != "guelt_seit"}
    bo12 = _aus_datei12(ohne12)
    pruefe("WSG: ohne Datumsfeld wird keines erfunden", bo12["verordnung"], "")
    pruefe("WSG: und der Satz laesst die Angabe weg",
           "Schutzgebietsverordnung vom" in bo12["text"], False)
    # Dienst und Datei schreiben dieselbe Stelle verschieden: "BR3" und
    # "BR Köln". Die erste Fassung haengte an alles, was nicht in der
    # Tabelle stand, "Kürzel des Datensatzes, hier nicht aufgelöst" — und
    # behauptete das auch von "BR Köln", an dem nichts aufzuloesen ist.
    pruefe("WSG: beide Schreibweisen fuehren auf dieselbe Behoerde",
           bd12["behoerde"], b12["behoerde"])
    pruefe("WSG: und zwar auf die ausgeschriebene",
           bd12["behoerde"], "Bezirksregierung Köln")
    # Ausgeschrieben wird nur, was belegt ist. Ein unbekannter Ort bleibt
    # stehen, wie er dasteht.
    pruefe("WSG: ein unbelegter Ort wird nicht erfunden",
           bh12.behoerde("BR Castrop-Rauxel"), "BR Castrop-Rauxel")
    # NRW hat fuenf Regierungsbezirke: 051, 053, 055, 057, 059. Der
    # Landesdurchgang vom 04.10.2026 fand zwei festgesetzte Gebiete mit
    # BR = 0 — die Diemel und die Fossa Eugeniana, beides Grenzgewaesser.
    # Aus der Null ein „BR0" zu bauen hiesse, einen Bezirk zu erfinden,
    # der aussieht wie einer.
    null12 = bh12.bezirksregierung("0")
    pruefe("WSG: eine Null ist kein Regierungsbezirk",
           "BR0" in null12, False)
    pruefe("WSG: und der Satz sagt, was stattdessen gilt",
           "kein Bezirk eingetragen" in null12
           and "Bezirksregierung" in null12, True)
    for ziffer12 in "13579":
        pruefe(f"WSG: die Ziffer {ziffer12} bleibt ein Bezirk",
               bh12.bezirksregierung(ziffer12).startswith("Bezirksregierung"),
               True)
    pruefe("WSG: und der Satz behauptet nicht das Gegenteil",
           "nicht aufgelöst" in bd12["text"], False)
    pruefe("WSG: ein Kuerzel wird weiterhin als solches erkannt",
           "nicht aufgelöst" in W.behoerde("XY2"), True)
    # 9999-12-31 ist kein Datum, sondern die Schreibweise fuer unbefristet.
    pruefe("WSG: unbefristet wird nicht als Datum ausgegeben",
           pa12.als_datum("9999/12/31 00:00:00"), "")
    pruefe("WSG: und ein Nichtdatum faellt heraus", pa12.als_datum("D"), "")
    pruefe("WSG: ein echtes Datum wird deutsch geschrieben",
           pa12.als_datum("1991/12/23 00:00:00"), "23.12.1991")
    # Am 03.10.2026 im Betrieb aufgefallen: der Dateiname ist keine Auskunft.
    # In Muenster passte kein einziger auf die Muster, geprueft wurde nichts
    # — und die Auskunft sagte trotzdem "belegt: in keinem
    # Wasserschutzgebiet". Jetzt werden alle Dateien gelesen, und was
    # geprueft wurde, steht beim Namen.
    leer12 = W.ergebnis({"saetze": [],
                         "quelle": {"art": "dateien", "belege": {},
                                    "dateien": ["wsg_nrw.shp"]},
                         "herkunft": "amtlich"}, (1.0, 2.0))
    pruefe("WSG: ohne Treffer wird die gelesene Datei genannt",
           leer12["geprueft"], ["wsg_nrw.shp"])
    pruefe("WSG: und nicht eine Ebene, die niemand gelesen hat",
           "Datei" in leer12["geprueft_wie"], True)
    # Und ohne eine einzige Datei gibt es keine Auskunft, sondern einen Abbruch.
    import tempfile as _tf12
    pruefe_fehler("WSG: ein leerer Ordner bricht ab",
                  lambda: W.aus_ordner(Path(_tf12.mkdtemp()), (1.0, 2.0)),
                  "keine .shp-Datei")
    pruefe("WSG: und dass das Gesetz die Verbote nicht enthaelt",
           "steht nicht im Gesetz" in b12["text"], True)
    pruefe("WSG: die Befreiung nach § 52 steht daneben",
           "§ 52 Absatz 1 Satz 2 WHG" in b12["ausnahme"], True)

    # Was die Datei sagt, schlaegt den Dateinamen: ein geplantes Gebiet in
    # der Ebene "festgesetzt" ist geplant.
    roh12p = {"saetze": [{"zone_": "2", "name": "Irgendwo", "status": "P"}],
        "quelle": {"art": "wms", "ebenen": ["4"]}, "herkunft": "abgeleitet"}
    e12p = W.ergebnis(roh12p, (1.0, 1.0))
    pruefe("WSG: geplant schlaegt die Ebene und ist nicht rot",
           (e12p["bebaubarkeit"], e12p["bauverbot"]), ("gelb", False))
    pruefe("WSG: und nennt § 52 Absatz 2",
           "§ 52 Absatz 2 WHG" in e12p["befunde"][0]["text"], True)

    # Seit 15.11.2026 belegt (Datensatzseite: Zero 2.0; Metadaten: LANUK).
    # Bis dahin stand hier ein Lizenzvorbehalt, und der Bestand lief nicht.
    pruefe("WSG: Lizenz Zero, Herausgeber LANUK, kein Vorbehalt mehr",
           ("Zero" in e12["quelle"]["lizenz"],
            "Klima" in e12["quelle"]["herausgeber"], "lizenzvorbehalt" in e12),
           (True, True, False))
    import sitecontext.holen as h12
    pruefe("WSG: und --fehlende holt ihn (Datei)",
           "wasserschutzgebiete" in h12.LANDESWEITE_BESTAENDE, True)
    pruefe("WSG: aber er braucht kein Flurstueck",
           "wasserschutzgebiete" in h12.LANDESWEIT, True)

    # ------------------------------------------ Hochwassergefahrenkarten ---
    from sitecontext import hochwassergefahr as HW

    def _hw(lagen, im_uesg=None):
        return HW.ergebnis({"lagen": lagen,
                            "quelle": {"art": "dateien", "belege": {},
                                       "geprueft": ["HQ100.shp", "HQextrem.shp"]},
                            "herkunft": "amtlich"}, (1.0, 2.0), im_uesg)

    # Der Fall, der die Karte erst wertvoll macht: trocken, aber nur wegen
    # eines Bauwerks. Die Duesseldorfer Altstadt liegt deshalb in keinem
    # festgesetzten Ueberschwemmungsgebiet.
    e13 = _hw({"hq100_ohne_schutz": [{}]})
    pruefe("HWRM: hinter dem Deich ist nicht im ueberfluteten Gebiet",
           e13["szenarien"]["hq100"]["nur_bei_versagen"], True)
    pruefe("HWRM: und das steht im Befund",
           "nur wegen einer technischen Hochwasserschutzanlage"
           in e13["befunde"][0]["text"], True)
    pruefe("HWRM: es ist keine Rechtsfolge, und das wird gesagt",
           "keine Rechtsfolge, sondern eine Abhängigkeit"
           in e13["befunde"][0]["text"], True)

    # § 78b gilt ausserhalb festgesetzter Gebiete. Das Werkzeug hat beide
    # Bestaende und kann das deshalb sagen — aber nur, wenn 3c gelaufen ist.
    drin13 = _hw({"hq100_ueberflutet": [{}]}, im_uesg=True)
    pruefe("HWRM: im festgesetzten Gebiet gilt § 78, nicht § 78b",
           "§ 78 WHG und nicht § 78b" in drin13["befunde"][0]["text"], True)
    draussen13 = _hw({"hq100_ueberflutet": [{}]}, im_uesg=False)
    pruefe("HWRM: ausserhalb ist es der Regelfall des § 78b",
           "Regelfall des § 78b WHG" in draussen13["befunde"][0]["text"], True)
    pruefe("HWRM: und die Soll-Vorschrift wird benannt",
           "angepassten Bauweise" in draussen13["befunde"][0]["text"], True)
    offen13 = _hw({"hq100_ueberflutet": [{}]}, im_uesg=None)
    pruefe("HWRM: ungeprueft wird die Frage benannt, nicht beantwortet",
           "nicht geprüft" in offen13["befunde"][0]["text"]
           and "Regelfall" not in offen13["befunde"][0]["text"], True)

    # Nur das Extremereignis ist ein Hinweis, kein gelber Befund.
    nur_extrem13 = _hw({"hqextrem_ueberflutet": [{}]})
    pruefe("HWRM: nur Extremereignis ist ein Hinweis",
           (nur_extrem13["lage"], nur_extrem13["befunde"][0]["art"]),
           ("hinweis", "hinweis"))
    pruefe("HWRM: ohne Treffer ist die Lage gruen",
           _hw({})["lage"], "gruen")
    # Starkregen steht in diesen Karten nicht — das muss dastehen.
    pruefe("HWRM: der Vorbehalt nennt Starkregen",
           "Starkregen" in _hw({})["vorbehalt"], True)

    # Der Dateiname ist hier ausnahmsweise die einzige Auskunft — und genau
    # deshalb wird nicht geraten: fuenffacher Unterschied in der
    # Wahrscheinlichkeit.
    #
    # Die ersten drei Namen unten hatte ich mir ausgedacht; sie passten auf
    # die Muster, nach denen der Code sucht, und konnten deshalb nie etwas
    # zeigen. Die beiden darunter standen am 04.10.2026 wirklich im
    # entpackten Landesbestand — und **keiner** von beiden wurde zugeordnet.
    # Schritt 3e lieferte auf dem Server nichts, mit 370 MB Daten daneben.
    # Die Abgabe benennt ihre Dateien nach § 74 Absatz 2 WHG (mittlere und
    # niedrige Wahrscheinlichkeit); _mw und _nw im Kartendienst sind nur die
    # Abkuerzungen derselben Begriffe.
    for stamm13, soll13 in [("HQ100-Ueberschwemmungsgrenzen", ("hq100", False)),
                            ("HQextrem-Ueberschwemmungsgrenzen",
                             ("hqextrem", False)),
                            ("Grenzen_ohne_technischen_Hochwasserschutz_HQ100",
                             ("hq100", True)),
                            ("ueberflutungsgrenzen_mittlere_wahrscheinlichkeit",
                             ("hq100", False)),
                            ("ueberflutungsgrenzen_niedrige Wahrscheinlichkeit",
                             ("hqextrem", False))]:
        pruefe(f"HWRM: {stamm13[:34]} wird zugeordnet",
               HW._szenario_aus_name(stamm13), soll13)
    pruefe("HWRM: was sich nicht zuordnen laesst, wird nicht geraten",
           HW._szenario_aus_name("Irgendwas_Anderes"), None)
    # Die dritte Wahrscheinlichkeit des § 74 Abs. 2 WHG. Sie wurde bis
    # zum 04.10.2026 nur erkannt, um sie auszuschliessen — mit der
    # Begruendung, die Abgabe fuehre sie nicht. Sie tut es, und es ist
    # der haerteste der drei Faelle: alle zehn bis fuenfzig Jahre.
    pruefe("HWRM: haeufiges Hochwasser wird jetzt ausgewertet",
           HW._szenario_aus_name("ueberflutungsgrenzen_hohe_wahrscheinlichkeit"),
           ("hqhaeufig", False))
    pruefe("HWRM: und auch unter seinem Dateinamen im Archiv",
           HW._szenario_aus_name("HQhaeufig-Ueberschwemmungsgrenzen"),
           ("hqhaeufig", False))
    pruefe("HWRM: es ist das einzige rote Szenario",
           sorted(k for k, v in HW.SZENARIEN.items() if v["ampel"] == "rot"),
           ["hqhaeufig"])
    pruefe("HWRM: der Satz ordnet es auch selbst ein",
           HW._ebene_aus_satz({"szenario": "hohe Wahrscheinlichkeit",
                               "ueberflutu": "ueberflutet (blau)"}),
           "hqhaeufig_ueberflutet")

    # Der Satz entscheidet, nicht die Datei. Beide Werte abgeschrieben aus
    # dem entpackten Landesbestand am 04.10.2026: die HQ100-Datei fuehrt
    # 41.630 Flaechen, davon tragen 31.701 — drei Viertel — den Wert
    # „geschuetzt (gelb)". Bis dahin ordnete dieses Modul jede Flaeche einer
    # Datei zu und jede Datei einer Ebene, und meldete fuer alle drei
    # Viertel „liegt im ueberfluteten Gebiet" samt § 78b. Der Docstring
    # behauptete sogar, die Flaechen truegen ihre Bedeutung nicht im Satz.
    for satz13, soll13 in [
            ({"ueberflutu": "ueberflutet (blau)",
              "szenario": "mittlere Wahrscheinlichkeit"}, "hq100_ueberflutet"),
            ({"ueberflutu": "geschuetzt (gelb)",
              "szenario": "mittlere Wahrscheinlichkeit"}, "hq100_ohne_schutz"),
            ({"ueberflutu": "ueberflutet (blau)",
              "szenario": "niedrige Wahrscheinlichkeit"},
             "hqextrem_ueberflutet"),
            ({"ueberflutu": "geschuetzt (gelb)",
              "szenario": "niedrige Wahrscheinlichkeit"},
             "hqextrem_ohne_schutz")]:
        pruefe(f"HWRM: {satz13['ueberflutu']} / {satz13['szenario'][:8]} "
               f"-> {soll13}", HW._ebene_aus_satz(satz13), soll13)
    pruefe("HWRM: ein Satz ohne diese Felder ordnet sich nicht selbst ein",
           HW._ebene_aus_satz({"OBJECTID": "1"}), None)

    # Der ganze Weg, mit den Dateinamen des Servers.
    import tempfile as _tf13
    with _tf13.TemporaryDirectory() as tmp13:
        hwo13 = Path(tmp13)
        # Zwei Flaechen in **einer** Datei, mit den echten Feldern des
        # Landesbestandes: eine ueberflutet, eine geschuetzt. Genau diese
        # Lage hat das Modul bis zum 04.10.2026 nicht unterscheiden
        # koennen — und sie ist der Regelfall, nicht die Ausnahme.
        baue_uesg_shapefile(
            hwo13 / "ueberflutungsgrenzen_mittlere_wahrscheinlichkeit",
            [(_kasten(358000, 5643000),
              {"ueberflutu": "ueberflutet (blau)",
               "szenario": "mittlere Wahrscheinlichkeit"}),
             (_kasten(359000, 5643000),
              {"ueberflutu": "geschuetzt (gelb)",
               "szenario": "mittlere Wahrscheinlichkeit"})],
            felder=("ueberflutu", "szenario"))
        baue_uesg_shapefile(
            hwo13 / "ueberflutungsgrenzen_niedrige Wahrscheinlichkeit",
            [(_kasten(358000, 5643000, 400.0),
              {"ueberflutu": "ueberflutet (blau)",
               "szenario": "niedrige Wahrscheinlichkeit"})],
            felder=("ueberflutu", "szenario"))
        drin13b = (358050.0, 5643050.0)
        weg13 = (390000.0, 5643050.0)

        roh13 = HW.aus_ordner(hwo13, drin13b)
        pruefe("HWRM: beide Dateien des Landesbestandes werden gelesen",
               len(roh13["quelle"]["geprueft"]), 2)
        pruefe("HWRM: und keine bleibt unzugeordnet",
               roh13["quelle"]["nicht_zugeordnet"], [])
        voll13 = HW.ergebnis(roh13, drin13b, im_uesg=False)
        pruefe("HWRM: im ueberfluteten Gebiet greift § 78b",
               "Regelfall des § 78b WHG" in voll13["befunde"][0]["text"], True)

        # Der Landesbestand fuehrt je Szenario nur die Ueberschwemmungs-
        # grenze. Die Flaeche "ohne technischen Hochwasserschutz" gibt es
        # nur im Kartendienst — und an ihr haengt die einzige Aussage, die
        # man sonst nirgends bekommt.
        pruefe("HWRM: der Dateiweg prueft den Schutz sehr wohl",
               voll13["schutz_geprueft"], True)
        pruefe("HWRM: und ordnet aus dem Satz zu, nicht ueber den Dateinamen",
               (roh13["quelle"]["aus_dem_satz"],
                roh13["quelle"]["ueber_den_dateinamen"]), (2, 0))

        # Der Fall, der die Karte wertvoll macht — und der ohne das
        # Satzfeld unsichtbar war: dieselbe Datei, andere Flaeche.
        deich13 = (359050.0, 5643050.0)
        geschuetzt13 = HW.ergebnis(HW.aus_ordner(hwo13, deich13), deich13,
                                   im_uesg=False)
        pruefe("HWRM: die geschuetzte Flaeche landet nicht im Ueberflutungsgebiet",
               geschuetzt13["szenarien"]["hq100"]["nur_bei_versagen"], True)
        pruefe("HWRM: und der Befund sagt, woran der Schutz haengt",
               "nur wegen einer technischen Hochwasserschutzanlage"
               in geschuetzt13["befunde"][0]["text"], True)
        pruefe("HWRM: § 78b wird dort nicht behauptet",
               "Regelfall des § 78b" in geschuetzt13["befunde"][0]["text"],
               False)

        # Der Rueckfall: eine Abgabe ohne diese Felder. Dann entscheidet
        # der Dateiname, und dann ist die Schutzlage wirklich ungeprueft —
        # und das muss dastehen.
        with _tf13.TemporaryDirectory() as alt13:
            ao13 = Path(alt13)
            baue_uesg_shapefile(
                ao13 / "ueberflutungsgrenzen_mittlere_wahrscheinlichkeit",
                [(_kasten(358000, 5643000), "2", "Rhein", "", "", "3")])
            r13 = HW.aus_ordner(ao13, drin13b)
            pruefe("HWRM: ohne die Felder entscheidet der Dateiname",
                   (r13["quelle"]["aus_dem_satz"],
                    r13["quelle"]["ueber_den_dateinamen"]), (0, 1))
            e13b = HW.ergebnis(r13, drin13b)
            pruefe("HWRM: und dann ist die Schutzlage ungeprueft",
                   e13b["schutz_geprueft"], False)
            pruefe("HWRM: was die Auskunft auch sagt",
                   len(e13b["nur_im_dienst"]), len(HW.SZENARIEN))
            fern13 = HW.ergebnis(HW.aus_ordner(ao13, weg13), weg13)
            pruefe("HWRM: dann ist 'kein Treffer' nicht gruen",
                   fern13["lage"], "hinweis")
            pruefe("HWRM: und der Satz benennt die Abhaengigkeit",
                   "hängt an einem Bauwerk" in fern13["befunde"][0]["text"],
                   True)

    leer13 = Path(_tf13.mkdtemp())
    pruefe_fehler("HWRM: ein leerer Ordner bricht ab",
                  lambda: HW.aus_ordner(leer13, (1.0, 2.0)),
                  "keine .shp-Datei")

    # Jeder Schalter fuer einen landesweiten Bestand muss ohne --flurstueck
    # durchkommen. Die Liste stand vorher zweimal im Code — als Bedingung und
    # als Text — und beim Hinzufuegen eines Bestandes vergisst man beide.
    from sitecontext import holen as holen11

    class _Args11:
        def __init__(self, **kw):
            self.__dict__.update(kw)

    nicht_erkannt = [n for n in holen11.LANDESWEIT
                     if not holen11.landesweit_gewaehlt(_Args11(**{n: True}))]
    pruefe("jeder landesweite Schalter kommt ohne Flurstueck durch",
           nicht_erkannt, [])
    pruefe("ohne Schalter bleibt das Flurstueck noetig",
           holen11.landesweit_gewaehlt(_Args11(flurstueck="x.geojson")), False)
    # Und die Meldung nennt sie alle. Geprueft wird die Meldung, die wirklich
    # herauskommt — sie hier genauso zusammenzusetzen wie der Code waere eine
    # Pruefung, die ihre eigene Annahme wiederholt.
    try:
        holen11.main([])
        meldung11 = ""
    except SystemExit as f11:
        meldung11 = str(f11)
    fehlen11 = [n for n in holen11.LANDESWEIT
                if not n.endswith("_jahr")
                and "--" + n.replace("_", "-") not in meldung11]
    pruefe("die Meldung nennt jeden landesweiten Schalter", fehlen11, [])
    # Ein Sammelschalter, den eine frische Maschine benutzt. Geprueft wird
    # seine Wirkung und nicht seine Liste: --nur-anzeigen laesst main() den
    # ganzen Weg gehen, ohne etwas zu laden, und jeder Bestand muss dabei
    # auftauchen. Sonst faehrt ein Server hoch, dem einer fehlt, und sagt zu
    # jeder Anfrage "uebersprungen" — so stand es in daten-holen.sh auf dem
    # Server, wo die Ueberschwemmungsgebiete fehlten.
    import contextlib as _cl11
    import io as _io11
    puffer11 = _io11.StringIO()
    with _cl11.redirect_stdout(puffer11):
        holen11.main(["--alle-landesweiten", "--nur-anzeigen",
                      "--ziel", tempfile.mkdtemp(), "--boris-ziel", tempfile.mkdtemp()])
    gezeigt11 = puffer11.getvalue()
    # Jeder Bestand nennt beim Anzeigen seine Zieldatei.
    dateien11 = {"boris": "BRW_EPSG25832_Shape.zip",
                 "immobilienrichtwerte": "IRW_EPSG25832_Shape.zip",
                 "bauleitplaene": "bplan_EPSG25832_GeoPackage.zip",
                 "grundstuecksmarktdaten": "GMDNRW_CSV.zip",
                 "ueberschwemmungsgebiete": "uesg_EPSG25832_Shape.zip",
                 "wasserschutzgebiete": "Wasserschutzgebiete-NRW_EPSG25832_Shape.zip",
                 "hochwassergefahrenkarten":
                     "HQ100-Ueberschwemmungsgrenzen_EPSG25832_Shape.zip",
                 "umgebungslaerm":
                     "2022-Strasse24h-Pegel_EPSG25832_Shape.zip"}
    pruefe("jeder Bestand ist in dateien11 erfasst",
           sorted(dateien11), sorted(holen11.LANDESWEITE_BESTAENDE))
    fehlend11 = [n for n, d in dateien11.items() if d not in gezeigt11]
    pruefe("--alle-landesweiten holt jeden Bestand", fehlend11, [])
    # #214 (Lauf auf frischem Klon, 28.11.2026): der Aufruf oben legte ohne
    # --boris-ziel die Ordner hwrm, laerm, uesg, wsg in firnstack/daten an —
    # ausserhalb des Repos, auf dem Arbeitsrechner neben den echten
    # Landesbestaenden. Anzeigen legt nichts an.
    nie11 = Path(tempfile.mkdtemp()) / "gibt-es-nicht"
    with _cl11.redirect_stdout(_io11.StringIO()):
        holen11.main(["--alle-landesweiten", "--nur-anzeigen",
                      "--ziel", tempfile.mkdtemp(), "--boris-ziel", str(nie11)])
    pruefe("--nur-anzeigen legt keinen Ordner an", nie11.exists(), False)

    # Ein landesweiter Lauf darf nicht ins Arbeitsverzeichnis schreiben. Auf
    # dem Server stand der Dienstnutzer in einem Ordner ohne Schreibrecht und
    # bekam "PermissionError: '.'" — fuer ein Kachelverzeichnis, das dieser
    # Lauf gar nicht braucht.
    import contextlib as _cl12
    import os as _os12
    eng11 = Path(tempfile.mkdtemp()) / "nur-lesbar"
    eng11.mkdir()
    _os12.chmod(eng11, 0o500)
    vorher11 = Path.cwd()
    try:
        _os12.chdir(eng11)
        with _cl12.redirect_stdout(_io11.StringIO()):
            code11 = holen11.main(["--boris", "--nur-anzeigen"])
        pruefe("landesweiter Lauf schreibt nicht ins Arbeitsverzeichnis",
               code11, 0)
    except PermissionError as f11:
        pruefe("landesweiter Lauf schreibt nicht ins Arbeitsverzeichnis",
               f"PermissionError: {f11}", 0)
    finally:
        _os12.chdir(vorher11)
        _os12.chmod(eng11, 0o700)

    # --fehlende arbeitet gegen das Manifest. Ein leerer Ordner heisst: alles
    # fehlt; ein volles Manifest: nichts. Dazwischen liegt die Frage, an der
    # ein Server still danebensteht.
    leer11 = Path(tempfile.mkdtemp())
    pruefe("im leeren Ordner fehlt alles",
           sorted(holen11.fehlende_bestaende(leer11)),
           sorted(holen11.LANDESWEITE_BESTAENDE))
    import sitecontext.manifest as man11
    # Seit #197 zaehlt ein Eintrag nur mit seiner Datei: jede Probe bekommt eine.
    def _datei11(p):
        f = leer11 / "dateien" / f"{p}.shp"
        f.parent.mkdir(exist_ok=True)
        f.write_text("x")
        return str(f)
    (leer11 / "manifest.json").write_text(json.dumps({
        "format": man11.FORMAT, "version": man11.VERSION,
        "bestaende": {p: {"datei": "x", "shapefile": _datei11(p)}
                      for w in holen11.LANDESWEITE_BESTAENDE.values()
                      for p in holen11.produktschluessel(w)}}),
        encoding="utf-8")
    pruefe("mit vollem Manifest fehlt nichts",
           holen11.fehlende_bestaende(leer11), [])
    # #197: Eintrag da, Datei weg -> der Bestand fehlt. Vorfall 15.11.2026:
    # `daten/wsg` war umbenannt, der Eintrag blieb, `--fehlende` holte nichts.
    # Geprueft ueber holen.main (der Weg von daten-holen.sh).
    (leer11 / "dateien" / "wsg.shp").unlink()
    pruefe("#197: Eintrag ohne Datei gilt als fehlend",
           holen11.fehlende_bestaende(leer11), ["wasserschutzgebiete"])
    import contextlib as _cl197
    import io as _io197
    _p197 = _io197.StringIO()
    with _cl197.redirect_stdout(_p197):
        _rc197 = holen11.main(["--fehlende", "--nur-anzeigen", "--boris-ziel", str(leer11)])
    _a197 = _p197.getvalue()
    pruefe("#197: --fehlende holt ihn dann",
           (_rc197, "Es fehlen: --wasserschutzgebiete" in _a197,
            "Wasserschutzgebiete-NRW" in _a197), (0, True, True))
    _m197 = json.loads((leer11 / "manifest.json").read_text(encoding="utf-8"))
    _m197["bestaende"]["wsg"].pop("shapefile")
    (leer11 / "manifest.json").write_text(json.dumps(_m197), encoding="utf-8")
    pruefe("#197: Eintrag ohne Dateiangabe gilt als fehlend",
           holen11.fehlende_bestaende(leer11), ["wasserschutzgebiete"])
    _m197["bestaende"]["wsg"]["shapefile"] = _datei11("wsg")
    (leer11 / "manifest.json").write_text(json.dumps(_m197), encoding="utf-8")
    # Ein Bestand aus zwei Dateien fehlt, solange eine von beiden fehlt.
    # Auf dem Server stand am 04.10.2026 "alle landesweiten Bestaende
    # liegen vor", waehrend nur der Beleg von HQextrem im Manifest war:
    # beide Archive trugen denselben Produktschluessel, und der zweite
    # hat den ersten ueberschrieben.
    # (Seit 15.11.2026 steht die Probe am Laerm: die Gefahrenkarten werden
    # nur noch auf Zuruf gefuehrt und fehlen nie.)
    halb11 = json.loads((leer11 / "manifest.json").read_text(encoding="utf-8"))
    del halb11["bestaende"]["laerm_schiene"]
    (leer11 / "manifest.json").write_text(json.dumps(halb11), encoding="utf-8")
    pruefe("ein halber Bestand gilt nicht als vorhanden",
           holen11.fehlende_bestaende(leer11), ["umgebungslaerm"])
    # Der Schalter heisst nicht wie der Produktschluessel — genau daran waere
    # eine Liste von Hand gescheitert.
    pruefe("Schalter und Produktschluessel werden getrennt gefuehrt",
           holen11.LANDESWEITE_BESTAENDE["ueberschwemmungsgebiete"], "uesg")
    # Zwei Dateien, zwei Belege — sonst ueberschreibt der zweite den ersten.
    pruefe("die Gefahrenkarten belegen jede Datei einzeln",
           sorted(holen11.produktschluessel(
               holen11.LANDESWEITE_BESTAENDE["hochwassergefahrenkarten"])),
           ["hwrm_hq100", "hwrm_hqextrem", "hwrm_hqhaeufig"])
    import sitecontext.manifest as man11b
    # Ein Eintrag, der zu keinem gefuehrten Produkt mehr gehoert, wird nie
    # wieder aktualisiert — behauptet aber weiter einen Stand. Als die
    # Gefahrenkarten von einem Schluessel auf drei umgestellt wurden, blieb
    # der alte "hwrm" stehen und zaehlte bei "Kein Bestand ist ueber seinen
    # Zyklus hinaus" mit.
    (leer11 / "manifest.json").write_text(json.dumps({
        "format": man11.FORMAT, "version": man11.VERSION,
        "bestaende": {"hwrm": {"produkt": "hwrm", "datei": "alt.zip"},
                      "hwrm_hq100": {"produkt": "hwrm_hq100",
                                     "datei": "neu.zip"}}}), encoding="utf-8")
    gefuehrt11 = holen11.gefuehrte_produkte()
    pruefe("ein verwaister Manifesteintrag wird benannt",
           man11.verwaist(leer11, gefuehrt11), ["hwrm"])
    bericht11 = man11.bericht(leer11, gefuehrt11)
    pruefe("und steht im Bericht, mit dem Grund",
           "kein gefuehrtes Produkt mehr" in bericht11
           and "nicht geloescht" in bericht11, True)
    pruefe("ohne die Liste schweigt der Bericht darueber",
           "kein gefuehrtes Produkt mehr" in man11.bericht(leer11), False)
    # Ein Manifest aus einer aelteren Fassung fuehrt vielleicht weder
    # Zyklus- noch Datumsfeld. Daran darf der Bericht nicht abbrechen — er
    # ist das Werkzeug, mit dem man so etwas ueberhaupt bemerkt.
    pruefe("ein Eintrag ohne Datum bricht den Bericht nicht",
           "geholt vor unbekannt" in bericht11, True)
    # Der Laerm hat einen Zyklus, und zwar einen belegten: Artikel 7
    # Absatz 5 der Richtlinie 2002/49/EG, fuenf Jahre.
    pruefe("der Laerm steht nicht auf 'unbekannt'",
           man11b._zyklus("laerm_strasse_den")[1], 365)
    pruefe("und nennt die Richtlinie",
           "Umgebungslaermrichtlinie" in man11b._zyklus("laerm_schiene")[0],
           True)
    # Der Zyklus gehoert zum Produkt, nicht zum Abruf. Als er im Manifest
    # mitgeschrieben wurde, blieb die Abschrift stehen: `laerm` und `wsg`
    # meldeten am 04.10.2026 "Zyklus unbekannt", obwohl beide in der Tabelle
    # standen — die Eintraege waren nur aelter als die Tabellenzeile. Der
    # Bericht liest ihn deshalb bei jedem Lauf neu.
    (leer11 / "manifest.json").write_text(json.dumps({
        "format": man11.FORMAT, "version": man11.VERSION,
        "bestaende": {"laerm_schiene": {"produkt": "laerm_schiene",
                                        "datei": "x.zip",
                                        "zyklus": "unbekannt"}}}),
        encoding="utf-8")
    pruefe("ein veralteter Zyklus im Manifest wird ueberschrieben",
           man11.stand(leer11)[0]["zyklus"],
           man11b._zyklus("laerm_schiene")[0])
    pruefe("und der Bericht zeigt den heutigen Zyklus",
           "Zyklus unbekannt" in man11.bericht(leer11), False)
    # Ein Produkt, das die Tabelle wirklich nicht kennt, bleibt unbekannt —
    # sonst waere die Ueberschreibung eine Erfindung statt einer Korrektur.
    (leer11 / "manifest.json").write_text(json.dumps({
        "format": man11.FORMAT, "version": man11.VERSION,
        "bestaende": {"irgendwas": {"produkt": "irgendwas",
                                    "datei": "x.zip"}}}), encoding="utf-8")
    pruefe("ein unbekanntes Produkt bleibt unbekannt",
           man11.stand(leer11)[0]["zyklus"], "unbekannt")

    pruefe("und teilen sich trotzdem einen Zyklus",
           man11b._zyklus("hwrm_hq100"), man11b._zyklus("hwrm_hqextrem"))
    pruefe("der nicht 'unbekannt' heisst",
           man11b._zyklus("hwrm_hq100")[1], 365)
    # Und der Ablageort ist einer, nicht vier.
    class _Z11:
        boris_ziel = None
        ziel = "."
    pruefe("der Ablageort haengt nicht am Arbeitsverzeichnis",
           holen11.landesweit_ziel(_Z11()).name, "daten")

    # Jedes Modul mit einer Befehlszeile hat einen Einstieg im Wurzelordner.
    # Ohne ihn laeuft `python3 sitecontext/x.py` in einen ImportError, weil
    # die relativen Importe kein Paket finden — und die Fehlermeldung redet
    # dann von Importen statt vom falschen Aufruf. Genau so ist am 27.09.2026
    # ein Datenbezug gescheitert, den ich selbst falsch aufgeschrieben hatte.
    wurzel = Path(__file__).resolve().parent
    ohne_einstieg = sorted(
        f.stem for f in (wurzel / "sitecontext").glob("*.py")
        if re.search(r"^def main\(", f.read_text(encoding="utf-8"), re.M)
        and not (wurzel / f.name).exists())
    pruefe("jedes Modul mit main() hat einen Einstieg im Wurzelordner",
           ohne_einstieg, [])

    # Eine Feldliste, die niemand liest, ist die Vorstufe des naechsten
    # geratenen Feldnamens: sie sieht aus wie gepruefte Kenntnis der Daten
    # und ist keine. In hochwassergefahr.py stand eine, die vier Felder
    # benannte, die der Code nie angefasst hat.
    unbenutzt = []
    for f in sorted((wurzel / "sitecontext").glob("*.py")):
        quelle = f.read_text(encoding="utf-8")
        for tabelle in ("FELDER", "PRUEFER"):
            if not re.search(rf"^{tabelle} = ", quelle, re.M):
                continue
            # Einmal die Zuweisung, mindestens einmal die Benutzung.
            if len(re.findall(rf"\b{tabelle}\b", quelle)) < 2:
                unbenutzt.append(f"{f.stem}.{tabelle}")
    pruefe("keine Feldliste, die niemand liest", unbenutzt, [])

    # Adressen werden nicht gebaut. Der Datenbezug der Hochwassergefahren-
    # karten setzte seine Adresse aus Basis + Unterordner + Name zusammen,
    # mit einem Unterordner "HQ100", den es nicht gibt — der erste echte
    # Lauf auf dem Server lief in einen 404. Eine gebaute Adresse ist
    # dasselbe wie ein geratener Feldname: sie sieht aus wie Wissen.
    import contextlib as _ctx14
    from sitecontext import holen as h14

    verzeichnisse14 = [n for n in dir(h14) if n.endswith("_VERZEICHNIS")]
    pruefe("jede Produktadresse zeigt auf ein Verzeichnis",
           sorted(n for n in verzeichnisse14
                  if not str(getattr(h14, n)).endswith("index.json")), [])

    # Die Antwort des echten Verzeichnisses, abgeschrieben am 04.10.2026.
    # Die Dateien liegen flach darin; einen Unterordner fuehrt es nicht.
    echt14 = json.dumps({"metafiles": [], "datasets": [{"files": [
        # Die dritte Wahrscheinlichkeit stand hier bis zum 04.10.2026 nicht
        # in der Vorlage — und deshalb konnte die Pruefung nicht zeigen,
        # dass das Verzeichnis sie sehr wohl fuehrt.
        {"name": "HQhaeufig-Ueberschwemmungsgrenzen_EPSG25832_Shape.zip",
         "size": "149232486", "timestamp": "2026-10-02T11:12:18.172403"},
        {"name": "HQhaeufig-FlaechennutzungHWRK_EPSG25832_Shape.zip",
         "size": "182605207", "timestamp": "2026-10-02T11:12:09.827351"},
        {"name": "HQ100-Ueberschwemmungsgrenzen_EPSG25832_Shape.zip",
         "size": "171227280", "timestamp": "2026-10-02T11:11:32.200116"},
        {"name": "HQextrem-Ueberschwemmungsgrenzen_EPSG25832_Shape.zip",
         "size": "198769371", "timestamp": "2026-10-02T11:14:07.112233"},
        {"name": "HQ100-FlaechennutzungHWRK_EPSG25832_Shape.zip",
         "size": "215888674", "timestamp": "2026-10-02T11:09:01.000000"}]}]})

    @_ctx14.contextmanager
    def _dienst14(*_a, **_k):
        class _A:
            @staticmethod
            def read():
                return echt14.encode("utf-8")
        yield _A()

    echt_oeffnen14 = h14._oeffnen
    h14._oeffnen = _dienst14
    try:
        hw14 = {e["name"]: e for e in h14.hwrm_dateien()}
        pruefe("HWRM: alle drei Szenarien kommen aus dem Verzeichnis",
               len(hw14), 3)
        hq100_14 = hw14["HQ100-Ueberschwemmungsgrenzen_EPSG25832_Shape.zip"]
        pruefe("HWRM: die Adresse ist flach, ohne erfundenen Unterordner",
               hq100_14["url"],
               "https://www.opengeodata.nrw.de/produkte/umwelt_klima/wasser/"
               "hochwasser/hwrm/"
               "HQ100-Ueberschwemmungsgrenzen_EPSG25832_Shape.zip")
        # Groesse und Stand standen vorher im Code beziehungsweise auf None.
        pruefe("HWRM: die Groesse kommt mit", hq100_14["groesse"], 171_227_280)
        pruefe("HWRM: und der Stand auch",
               hq100_14["stand"], "2026-10-02T11:11:32.200116")
        pruefe("HWRM: und das haeufige Hochwasser ist dabei",
               hw14["HQhaeufig-Ueberschwemmungsgrenzen_EPSG25832_Shape.zip"]
               ["groesse"], 149_232_486)
        # Die Flaechennutzungskarte liegt daneben und wird nicht geholt.
        pruefe("HWRM: nur die Ueberschwemmungsgrenzen",
               all("Ueberschwemmungsgrenzen" in n for n in hw14), True)
        # Wird eine Datei umbenannt, sagt die Meldung, was dasteht.
        from sitecontext.hochwassergefahr import DATEIEN as D14
        pruefe_fehler("HWRM: ein fehlender Name nennt das Angebot",
                      lambda: h14._archiv_datei(h14.HWRM_VERZEICHNIS,
                                                "gibtesnicht.zip", "hwrm"),
                      "HQ100-Ueberschwemmungsgrenzen")
        pruefe("HWRM: die Liste fuehrt nur Namen, keine Pfade",
               [v for v in D14.values() if "/" in v], [])
    finally:
        h14._oeffnen = echt_oeffnen14


    # (3) Kein Richtwert am Punkt ist eine Auskunft, kein Abbruch.
    pruefe("OhneTreffer ist kein SystemExit",
           issubclass(irw11.OhneTreffer, Exception)
           and not issubclass(irw11.OhneTreffer, SystemExit), True)

    # ----------------------------------------------- 13 Umgebungslaerm --
    from sitecontext import umgebungslaerm as L13

    def _lage13(lagen, **quelle):
        # Die Vorlage bildet ab, was `aus_wms` **wirklich** liefert —
        # einschliesslich `abdeckung_unbekannt`. Bis zum 05.10.2026 fehlte
        # das Feld hier, und die Vorlage war dadurch optimistischer als der
        # Betrieb: sie liess einen leeren Dienstweg gruen werden.
        q = {"art": "wms", "dienst": L13.WMS, "ohne_ebene": [],
             "abdeckung_unbekannt": True, "abgefragt_am": "2026-10-04"}
        q.update(quelle)
        return L13.ergebnis({"lagen": lagen, "quelle": q,
                             "herkunft": "abgeleitet"},
                            (356900.0, 5643800.0))

    def _satz13(pixel, klasse=None):
        s = {"Classify.PixelValue": pixel}
        if klasse is not None:
            s["Classify.Classvalue"] = klasse
        return [s]

    # Die Ebenen des Dienstes, abgeschrieben aus den Capabilities am
    # 03.10.2026 und am 04.10.2026 abgefragt. Nicht aus einem Muster
    # erzeugt — das Muster steht im Code und kann sich selbst nicht
    # widerlegen.
    pruefe("Laerm: die zehn abfragbaren Ebenen stehen so im Dienst",
           sorted(e["name"] for e in L13.EBENEN),
           ["FLG_DEN", "FLG_NGT", "IND_DEN", "IND_NGT", "SCB_DEN", "SCB_NGT",
            "SCS_DEN", "SCS_NGT", "STR_DEN", "STR_NGT"])
    # Die WHO-Werte sind je Quelle verschieden; eine Zahl fuer alle waere
    # bequem und falsch.
    pruefe("Laerm: WHO-Wert Strasse", (L13.QUELLEN["STR"]["who_den"],
                                       L13.QUELLEN["STR"]["who_ngt"]), (53, 45))
    pruefe("Laerm: WHO-Wert Schiene", (L13.QUELLEN["SCB"]["who_den"],
                                       L13.QUELLEN["SCB"]["who_ngt"]), (54, 44))
    pruefe("Laerm: WHO-Wert Flug", (L13.QUELLEN["FLG"]["who_den"],
                                    L13.QUELLEN["FLG"]["who_ngt"]), (45, 40))
    # Fuer Industrie- und Gewerbelaerm gibt die WHO 2018 keine Empfehlung.
    # Eine hier einzutragen waere eine Erfindung mit Quellenangabe.
    pruefe("Laerm: fuer Industrie wird keine WHO-Empfehlung erfunden",
           L13.QUELLEN["IND"]["who_den"], None)

    # Die Antworten des Dienstes vom 04.10.2026, woertlich abgeschrieben.
    # Vorher stand hier eine ausgedachte Pegelklasse der Form "60 - 65" —
    # die haette der Dienst nie geliefert, und das Modul haette im Betrieb
    # zu jeder Ebene "nicht lesbar" gemeldet.
    for pixel13, klasse13, index13, soll13 in [
            ("70315000", "4", "DEN", 70),     # Koeln, Innenstadtring
            ("65315000", "3", "DEN", 65),     # Autobahnkreuz Koeln-Ost
            ("55315000", "1", "DEN", 55),     # Koeln, linksrheinisch
            ("60315000", "3", "NGT", 60),
            ("55315000", "2", "NGT", 55),
            ("50315000", "1", "NGT", 50),
            ("55515000", "1", "DEN", 55)]:    # Muenster — anderer Rest
        gelesen13 = L13.pegel_aus_satz(
            {"Classify.PixelValue": pixel13, "Classify.Classvalue": klasse13},
            index13)
        pruefe(f"Laerm: {index13} Klasse {klasse13} ist ab {soll13} dB",
               gelesen13.get("von"), soll13)
        pruefe(f"Laerm: und der Pixelwert {pixel13} bestaetigt das",
               gelesen13.get("gegengeprueft"), True)

    # NoData ist der Normalfall: der Dienst antwortet auf jede Ebene, auch
    # wo nichts kartiert ist. Wer das als Treffer zaehlt, meldet an jedem
    # Punkt in NRW zehn Laermquellen.
    pruefe("Laerm: NoData ist kein Treffer",
           L13.pegel_aus_satz({"Classify.PixelValue": "NoData"}, "DEN"), {})
    # Klasse 0 steht da, wo der Pixelwert unter der ersten dargestellten
    # Klasse liegt — am 04.10.2026 bei einem DEN-Layer mit Pixelwert 50.
    pruefe("Laerm: Klasse 0 ist kein Treffer",
           L13.pegel_aus_satz({"Classify.PixelValue": "50315000",
                               "Classify.Classvalue": "0"}, "DEN"), {})
    # Fremde Felder sind etwas anderes als nichts: da hat sich der Dienst
    # geaendert, und das gehoert gesagt.
    fremd13 = L13.pegel_aus_satz({"OBJECTID": "17", "SHAPE_Area": "12"}, "DEN")
    pruefe("Laerm: unbekannte Felder werden nicht fuer Leere gehalten",
           fremd13.get("unlesbar"), True)
    # Zwei Spalten, die dasselbe sagen sollen: wenn nicht, wird nichts
    # behauptet.
    krumm13 = L13.pegel_aus_satz({"Classify.PixelValue": "99315000",
                                  "Classify.Classvalue": "1"}, "DEN")
    pruefe("Laerm: widersprechen sich Klasse und Pixelwert, gilt keine",
           (krumm13.get("unstimmig"), L13._untergrenze(krumm13)), (True, None))

    # Drei echte Punkte, ganze Lagen wie sie am 04.10.2026 zurueckkamen.
    ring13 = _lage13({"str_den": _satz13("70315000", "4"),
                      "str_ngt": _satz13("60315000", "3"),
                      "scb_den": _satz13("NoData"),
                      "scs_den": _satz13("NoData"),
                      "ind_den": _satz13("NoData"),
                      "flg_den": _satz13("NoData")},
                     abdeckung_unbekannt=False)
    pruefe("Laerm: am Innenstadtring steht die Ampel auf gelb",
           ring13["bebaubarkeit"], "gelb")
    pruefe("Laerm: und nur die Strasse traegt einen Befund",
           len(ring13["befunde"]), 2)
    pruefe("Laerm: auch 70 dB sind kein Bauverbot", ring13["bauverbot"], False)
    # Die Stufe 70/60 stützte sich auf den Runderlass NRW 2008 — aufgehoben
    # seit 25.10.2024 (Chat 01, 21.11.2026; #204). Also keine Genehmigungs-
    # aussage und kein Runderlass mehr im Text.
    pruefe("Laerm: keine Aussage aus dem aufgehobenen Runderlass (70/60, Genehmigungsfrage)",
           any("Runderlass" in b["text"] or "§ 34 Absatz 1 BauGB" in b["text"]
               for b in ring13["befunde"]), False)
    pruefe("Laerm: der Befund nennt das UBA-Ziel als Empfehlung, nicht als Auslösewert",
           all("Umwelthandlungsziel" in b["text"] and "kein Grenzwert" in b["text"]
               and "Auslöse" not in b["text"] for b in ring13["befunde"] if b["art"] == "gelb"), True)
    pruefe("Laerm: die Klasse steht mit ihrer letzten enthaltenen Zahl im Befund",
           sorted(b["klasse_text"] for b in ring13["befunde"]), ["60 bis 64 dB", "70 bis 74 dB"])
    # #205 (b): die letzte enthaltene Zahl der Klasse steht im Befund (Abstand zum Ziel).
    pruefe("Laerm: pegel_bis ist die letzte Zahl der Klasse (64, 74)",
           sorted(b.get("pegel_bis") for b in ring13["befunde"]), [64.0, 74.0])
    folgen13 = {f["schluessel"] for f in ring13["folgen"]}
    pruefe("Laerm: nachts belastet heisst Lueftung einplanen",
           "lueftung" in folgen13, True)
    pruefe("Laerm: und der Grundriss steht vor der Fassade",
           "grundriss" in folgen13, True)
    pruefe("Laerm: das Gutachten nennt das Regelwerk",
           any("RLS-19" in f["text"] for f in ring13["folgen"]), True)

    rhein13 = _lage13({"str_den": _satz13("55315000", "1"),
                       "str_ngt": _satz13("50315000", "1"),
                       "scs_den": _satz13("50315000", "0"),
                       "scb_den": _satz13("NoData")},
                      abdeckung_unbekannt=False)
    # Seit 21.11.2026 gilt das aktuelle UBA-Ziel 60/50 statt 65/55: LNight in
    # der Klasse 50–54 erreicht es (Untergrenze, strenge Lesart). Der echte
    # Punkt ist damit gelb — die gewollte Wirkung, keine Lockerung.
    pruefe("Laerm: linksrheinisch erreicht nachts das UBA-Ziel (gelb)",
           rhein13["bebaubarkeit"], "gelb")
    pruefe("Laerm: die Schiene unter der Darstellung zaehlt nicht mit",
           [b["quelle"] for b in rhein13["befunde"]], ["STR", "STR"])
    pruefe("Laerm: mit gelbem Befund wird das Gutachten verlangt",
           any(f["schluessel"] == "gutachten" for f in rhein13["folgen"]),
           True)
    # Gegenstück: ohne gelben Befund kein Gutachten (Klasse 55 LDEN, unter 60).
    still13 = _lage13({"str_den": _satz13("55315000", "1")}, abdeckung_unbekannt=False)
    pruefe("Laerm: und ohne gelben Befund wird kein Gutachten verlangt",
           (still13["bebaubarkeit"], any(f["schluessel"] == "gutachten" for f in still13["folgen"])),
           ("hinweis", False))

    # Abdeckung geklaert: dann — und nur dann — heisst kein Treffer „gruen".
    leer13 = _lage13({k: _satz13("NoData") for k in
                      ("str_den", "str_ngt", "scb_den", "scs_den", "ind_den",
                       "flg_den")}, abdeckung_unbekannt=False)
    pruefe("Laerm: wo nichts kartiert ist, ist die Lage gruen",
           (leer13["bebaubarkeit"], len(leer13["befunde"])), ("gruen", 0))

    # Die Schwelle im Wortlaut der Quelle (nicht aus dem Modul, B1):
    # UBA „Lärmaktionsplanung“ (Stand 14.11.2025, Bildtabelle „UBA 2022“):
    # kurzfristig LDEN 60 / LNight 50 dB(A). Fundstelle in stack-spec.
    pruefe("Laerm: eine Schwelle wie in der Quelle (UBA 60/50), keine 70/60 mehr",
           sorted((x["stufe"], x["den"], x["ngt"]) for x in L13.SCHWELLEN),
           [("uba_ziel_kurzfristig", 60, 50)])

    # Ein Treffer unterhalb aller Schwellen bleibt ein Treffer.
    # Klasse 55–59 LDEN: unter dem UBA-Ziel 60 (seit 21.11.2026; vorher 60–64).
    leise13 = _lage13({"ind_den": _satz13("55315000", "1")},
                      abdeckung_unbekannt=False)
    pruefe("Laerm: ein Treffer unter den Schwellen wird trotzdem genannt",
           (leise13["bebaubarkeit"], len(leise13["befunde"])), ("hinweis", 1))

    # Der Satz, der verhindert, dass aus LDEN eine Fassade bemessen wird.
    pruefe("Laerm: kein Laermpegelbereich, und das steht da",
           "DIN 4109" in leise13["kein_laermpegelbereich"]
           and "Beurteilungspegel tags" in leise13["kein_laermpegelbereich"],
           True)
    pruefe("Laerm: der Vorbehalt sagt, dass kein Treffer nicht leise heisst",
           "8.200" in leise13["vorbehalt"], True)
    pruefe("Laerm: und er steht auch im Bericht",
           "DIN 4109" in L13.bericht(leise13), True)

    # Der Dateiweg. Die Abgabe fuehrt nur Strasse und Schiene — vier der
    # zehn Ebenen gibt es nur im Kartendienst, und das gehoert benannt und
    # nicht verschwiegen.
    import sitecontext.holen as h13
    pruefe("Laerm: die Abgabe fuehrt drei Archive",
           sorted(L13.DATEIEN), ["schiene", "strasse_den", "strasse_ngt"])
    pruefe("Laerm: und keines davon mit Pfad im Namen",
           [v for v in L13.DATEIEN.values() if "/" in v], [])
    pruefe("Laerm: Industrie und Flug gibt es nur im Dienst",
           sorted(L13.NUR_IM_DIENST),
           ["FLG_DEN", "FLG_NGT", "IND_DEN", "IND_NGT"])
    # Seit es einen Leser gibt, gehoert der Bestand auf den Server: wo er
    # fehlt, laeuft Schritt 3f in den 32 Kreisen ueber den Kartendienst und
    # traegt `abgeleitet`, obwohl `amtlich` zu haben waere.
    pruefe("Laerm: --fehlende holt ihn jetzt",
           "umgebungslaerm" in h13.LANDESWEITE_BESTAENDE, True)
    pruefe("Laerm: und zwar alle drei Archive einzeln",
           sorted(h13.produktschluessel(
               h13.LANDESWEITE_BESTAENDE["umgebungslaerm"])),
           ["laerm_schiene", "laerm_strasse_den", "laerm_strasse_ngt"])
    pruefe("Laerm: er braucht kein Flurstueck",
           "umgebungslaerm" in h13.LANDESWEIT, True)
    pruefe("Laerm: und die Adresse kommt aus dem Verzeichnis",
           h13.LAERM_VERZEICHNIS.endswith("index.json"), True)

    # Der Dateiweg. Die Abgabe liefert je Gemeinde und Index eine Datei,
    # und das Feld `category` erklaert sich selbst. Beides am 04.10.2026
    # am entpackten Landesbestand nachgesehen.
    for roh13, index13, soll13 in [("Lden5559", "DEN", (55, 60)),
                                   ("Lden6064", "DEN", (60, 65)),
                                   ("Lden7074", "DEN", (70, 75)),
                                   ("Lnight5054", "NGT", (50, 55)),
                                   ("Lnight6569", "NGT", (65, 70))]:
        g13 = L13.pegel_aus_satz({"category": roh13}, index13)
        pruefe(f"Laerm: {roh13} ist {soll13[0]} bis {soll13[1]} dB",
               (g13.get("von"), g13.get("bis")), soll13)
    offen13 = L13.pegel_aus_satz({"category": "LdenAb75"}, "DEN")
    pruefe("Laerm: die oberste Klasse ist nach oben offen",
           (offen13.get("von"), offen13.get("offen")), (75, True))
    # Die Datei heisst _DEN, der Satz sagt Lnight: dann stimmt eines von
    # beiden nicht, und welches, sagt hier niemand.
    pruefe("Laerm: Dateiname und Satz muessen denselben Index nennen",
           L13.pegel_aus_satz({"category": "Lden6064"}, "NGT").get("unstimmig"),
           True)
    # Die Quelle steht nur im Dateinamen.
    pruefe("Laerm: der Dateiname traegt Kreis, Quelle und Index",
           L13._aus_dateiname("05154004_STR_ISOF_DEN"),
           {"kreis": "05154", "quelle": "STR", "index": "DEN"})
    pruefe("Laerm: was nicht passt, wird nicht geraten",
           L13._aus_dateiname("irgendwas"), None)

    # Der wichtigste Satz dieses Moduls: der Landesbestand fuehrt die
    # Ballungsraeume nicht. Nach § 47c BImSchG kartieren die selbst. Wer
    # das nicht weiss, liest "kein Treffer" als "leise" — und zwar in
    # Koeln, Duesseldorf, Dortmund und Essen.
    def _laerm_datei13(kreise, ausserhalb, unbekannt=False):
        return L13.ergebnis(
            {"lagen": {},
             "quelle": {"art": "dateien", "ordner": "x", "belege": {},
                        "dateien_angesehen": 735,
                        "quellen_im_bestand": ["SCS", "STR"],
                        "kreise_im_bestand": kreise,
                        "kreis_des_punktes": "05315" if not unbekannt else None,
                        "ausserhalb_des_bestandes": ausserhalb,
                        "abdeckung_unbekannt": unbekannt,
                        "ohne_ebene": [], "nicht_zugeordnet": [],
                        "abgefragt_am": "2026-10-04"},
             "herkunft": "amtlich"}, (355800.0, 5645800.0))
    drin13 = _laerm_datei13(["05158"], False)
    pruefe("Laerm: im abgedeckten Kreis ist kein Treffer gruen",
           drin13["bebaubarkeit"], "gruen")
    weg13 = _laerm_datei13(["05158"], True)
    pruefe("Laerm: ausserhalb des Bestandes ist kein Treffer nicht gruen",
           weg13["bebaubarkeit"], "nicht_kartiert")
    pruefe("Laerm: und der Satz nennt § 47c BImSchG",
           "§ 47c BImSchG" in weg13["befunde"][0]["text"], True)
    pruefe("Laerm: und sagt, dass hier der Bestand endet und nicht der Laerm",
           "hier endet dieser Bestand" in weg13["befunde"][0]["text"], True)
    ohne13 = _laerm_datei13(["05158"], False, unbekannt=True)
    pruefe("Laerm: ohne Gemeindeschluessel bleibt die Abdeckung ungeprueft",
           (ohne13["bebaubarkeit"], ohne13["befunde"][0]["stufe"]),
           ("nicht_kartiert", "abdeckung_ungeprueft"))
    # Hier stand bis zum 05.10.2026 das Gegenteil: „Am Dienst gibt es diese
    # Grenze nicht — er fuehrt die Ballungsraeume." Die Pruefung war gruen
    # und hat damit eine Annahme festgeschrieben, die niemand nachgemessen
    # hatte. Nachgemessen ergab sie: drei Punkte in Koeln ohne Wert, bei
    # funktionierender Gegenprobe in Erkrath.
    #
    # Der Dienst antwortet ueberall — auch dort, wo nichts kartiert ist.
    # Aus seiner Antwort allein folgt deshalb nie ein „gruen".
    pruefe("Laerm: der Dienst allein sichert keine Abdeckung zu",
           _lage13({})["bebaubarkeit"], "nicht_kartiert")

    # Die Wegwahl. Beide Wege sind unvollstaendig, und zwar in
    # verschiedene Richtungen: der Datei fehlen die Ballungsraeume, dem
    # Dienst die Belegbarkeit. Also wird je Ort gewaehlt — nach dem
    # Gemeindeschluessel, den die Kette ohnehin hat.
    import tempfile as _tf14
    with _tf14.TemporaryDirectory() as lo14:
        lordner14 = Path(lo14)
        # Zwei leere Shapefiles mit den echten Namensmustern. Der Inhalt
        # ist hier gleichgueltig — gepflegt wird die Abdeckung, und die
        # steht im Dateinamen.
        for name14 in ("05158020_STR_ISOF_DEN", "05158020_STR_ISOF_NGT"):
            baue_uesg_shapefile(lordner14 / name14,
                                [(_kasten(350000, 5670000),
                                  {"category": "Lden6064"})],
                                felder=("category",))
        pruefe("Laerm: die Abdeckung wird aus den Dateinamen gelesen",
               L13.abdeckung(lordner14), {"05158"})

        gerufen14 = []
        echt_wms14 = L13.aus_wms
        L13.aus_wms = lambda punkt, dienst=L13.WMS, umkreis_m=1.0: (
            gerufen14.append(punkt) or
            {"lagen": {}, "quelle": {"art": "wms", "dienst": dienst,
                                     "ohne_ebene": [],
                                     "abgefragt_am": "2026-10-04"},
             "herkunft": "abgeleitet"})
        try:
            drin14 = L13.aus_beidem(lordner14, (350050.0, 5670050.0),
                                    "05158020")
            pruefe("Laerm: im abgedeckten Kreis antwortet die Datei",
                   (drin14["quelle"]["weg"], drin14["herkunft"]),
                   ("datei", "amtlich"))
            pruefe("Laerm: und der Dienst wird dort gar nicht gefragt",
                   gerufen14, [])
            weg14 = L13.aus_beidem(lordner14, (355800.0, 5645800.0),
                                   "05315000")
            pruefe("Laerm: in Koeln antwortet der Dienst",
                   (weg14["quelle"]["weg"], weg14["herkunft"]),
                   ("dienst", "abgeleitet"))
            pruefe("Laerm: und die Quelle sagt, warum",
                   "§ 47c" in weg14["quelle"]["warum"], True)
            ohne14 = L13.aus_beidem(lordner14, (350050.0, 5670050.0), None)
            pruefe("Laerm: ohne Gemeindeschluessel entscheidet der Dienst",
                   ohne14["quelle"]["weg"], "dienst")
            pruefe("Laerm: und auch das wird begruendet",
                   "Gemeindeschluessel" in ohne14["quelle"]["warum"], True)
            # Der Fehler vom 05.10.2026: In Koeln waehlte die Kette den
            # Dienst, der Dienst sagte NoData, und daraus wurde ein gruenes
            # „in keiner Laermkarte". Der Dienst fuehrt die Ballungsraeume
            # aber ebenso wenig wie die Dateien — an drei Punkten in Koeln
            # nachgemessen, mit funktionierender Gegenprobe in Erkrath.
            # „Gruen" heisst: nachgesehen und nichts gefunden. Das darf hier
            # niemand sagen.
            pruefe("Laerm: der Dienstweg traegt die Abdeckungsgrenze mit",
                   (weg14["quelle"]["ausserhalb_des_bestandes"],
                    weg14["quelle"]["kreis_des_punktes"]),
                   (True, "05315"))
            erg14 = L13.ergebnis(weg14, (355800.0, 5645800.0))
            pruefe("Laerm: in Koeln ohne Treffer ist der Zustand nicht gruen",
                   erg14["bebaubarkeit"], "nicht_kartiert")
            pruefe("Laerm: und der Grund steht als Befund da",
                   any(b["stufe"] == "ausserhalb_des_bestandes"
                       for b in erg14["befunde"]), True)
            pruefe("Laerm: der Text verweist nicht mehr auf den Dienst",
                   any("Kartendienst führt die Ballungsräume mit" in b["text"]
                       for b in erg14["befunde"]), False)
            pruefe("Laerm: er nennt die Stadt als Stelle",
                   any("Lärmkarte der Stadt" in b["text"]
                       for b in erg14["befunde"]), True)
            # Ohne Gemeindeschluessel ist die Abdeckung ungeprueft — auch
            # dann ist „gruen" eine Behauptung.
            erg14b = L13.ergebnis(ohne14, (350050.0, 5670050.0))
            pruefe("Laerm: ungepruefte Abdeckung ist auch nicht gruen",
                   erg14b["bebaubarkeit"], "nicht_kartiert")
        finally:
            L13.aus_wms = echt_wms14

    # Das Verzeichnis des Laermprodukts, woertlich abgeschrieben am
    # 04.10.2026. Es endet mit einem Komma vor der schliessenden Klammer
    # und ist damit kein gueltiges JSON — der erste echte Datenbezug brach
    # mit "Expecting value: line 14 column 2" ab, einer Meldung, die nach
    # einem Fehler im eigenen Code klingt und keiner ist. Sieben andere
    # Verzeichnisse desselben Anbieters waren am selben Tag sauber.
    kaputt14 = (
        '{\n\t"datasets": [\n\t\t{ "name":"2022",\n\t\t\t"title":"EU-Umgebungsl\\u00e4rmric'
        'htlinie - Ergebnisdaten Runde 4 Umgebungsl\\u00e4rmkartierung f\\u00fcr NR'
        'W","files": [\n\t\t\t\t{"name":"2022-ErgebnisseBetroffenenstatistiken_EPSG258'
        '32_CSV.zip", "size":"471015", "timestamp":"2025-12-08T12:11:21"},\n\t\t\t\t{"'
        'name":"2022-SchieneFassadenpunkte_EPSG25832_Shape.zip", "size":"1380618"'
        ', "timestamp":"2025-12-08T13:36:29"},\n\t\t\t\t{"name":"2022-Schienen_EPSG258'
        '32_Shape.zip", "size":"8232164", "timestamp":"2025-12-08T12:15:39"},\n\t\t\t'
        '\t{"name":"2022-Strasse+SchieneRaster24h-Pegel_EPSG25832_ASCII-GRID.zip",'
        ' "size":"129006449", "timestamp":"2025-12-08T13:09:17"},\n\t\t\t\t{"name":"20'
        '22-Strasse+SchieneRasterNachtpegel_EPSG25832_ASCII-GRID.zip", "size":"10'
        '3941277", "timestamp":"2025-12-08T13:12:52"},\n\t\t\t\t{"name":"2022-Strasse2'
        '4h-Pegel_EPSG25832_Shape.zip", "size":"361758012", "timestamp":"2025-12-'
        '08T13:21:07"},\n\t\t\t\t{"name":"2022-StrasseFassadenpunkte_EPSG25832_Shape.z'
        'ip", "size":"177730408", "timestamp":"2025-12-08T14:00:15"},\n\t\t\t\t{"name"'
        ':"2022-StrasseNachtpegel_EPSG25832_Shape.zip", "size":"275385573", "time'
        'stamp":"2025-12-08T13:34:03"}]\n\t\t},\n\t]\n}'
    )
    pruefe("Verzeichnis: die Vorlage ist wirklich kein gueltiges JSON",
           _bricht_als_json(kaputt14), True)
    gelesen14 = h13._verzeichnis_json(kaputt14.encode("utf-8"), "Probe")
    namen14 = [f["name"] for s14 in gelesen14["datasets"] for f in s14["files"]]
    pruefe("Verzeichnis: nach der Reparatur stehen alle acht Dateien da",
           len(namen14), 8)
    pruefe("Verzeichnis: und die drei, die geholt werden, sind dabei",
           sorted(n for n in namen14 if n in set(L13.DATEIEN.values())),
           sorted(L13.DATEIEN.values()))
    # Repariert wird genau ein haengendes Komma — keines in einem
    # Dateinamen, und keine andere Kaputtheit.
    pruefe("Verzeichnis: ein Komma im String bleibt stehen",
           h13._ohne_haengende_kommas('{"a": "x, ]", "b": [1,]}'),
           ('{"a": "x, ]", "b": [1]}', 1))
    pruefe("Verzeichnis: gueltiges JSON wird nicht angefasst",
           h13._ohne_haengende_kommas('{"a":1}'), ('{"a":1}', 0))
    pruefe_fehler("Verzeichnis: andere Kaputtheit bricht ab",
                  lambda: h13._verzeichnis_json(b'{"a": }', "Probe"),
                  "kein gueltiges JSON")


    # ------------------------------------------------ Bestand (Welle 4) ---
    # Zweite Lesart: die Flaechen rechnet dieser Test selbst (Schnuersenkel),
    # nicht ueber kontext.flaeche — sonst prueft das Soll das Modul mit sich
    # selbst. Dieselbe Falle hat uns bei Muenster, Weiler, HWRM und zweimal
    # beim Laerm erwischt.
    def _flaeche_selbst(ring):
        n = len(ring)
        return abs(sum(ring[i][0] * ring[(i + 1) % n][1]
                       - ring[(i + 1) % n][0] * ring[i][1]
                       for i in range(n))) / 2.0

    def _rechteck(x0, y0, b, h):
        return [[x0, y0], [x0 + b, y0], [x0 + b, y0 + h], [x0, y0 + h]]

    # Flurstueck 40 x 25 m bei (355000, 5654000) = 1000 m2
    fl = _rechteck(355000.0, 5654000.0, 40.0, 25.0)
    pruefe("Bestand: die Pruefvorlage misst wirklich 1000 m2",
           round(_flaeche_selbst(fl), 1), 1000.0)

    haus   = _rechteck(355005.0, 5654005.0, 12.0, 10.0)   # ganz drin, 120 m2
    garage = _rechteck(355030.0, 5654002.0,  6.0,  5.0)   # ganz drin, 30 m2
    nachbar = _rechteck(355060.0, 5654005.0, 10.0, 10.0)  # ganz draussen
    grenze = _rechteck(355035.0, 5654010.0, 10.0,  8.0)   # halb drueber: 5 von 10 m

    pruefe("Bestand: Haus liegt vollstaendig auf dem Flurstueck",
           round(kx.liegt_auf(haus, fl), 3), 1.0)
    pruefe("Bestand: Nachbargebaeude liegt zu 0 % darauf",
           round(kx.liegt_auf(nachbar, fl), 3), 0.0)
    # 355035..355045, Flurstueck endet bei 355040 -> genau die Haelfte
    pruefe("Bestand: Grenzbebauung wird anteilig gerechnet, nicht ja/nein",
           round(kx.liegt_auf(grenze, fl), 3), 0.5)

    def _g(ring, **rest):
        return {"id": rest.pop("id", "x"), "ring_utm": ring,
                "grundflaeche_m2": round(_flaeche_selbst(ring), 1), **rest}

    # Ohne Schwellwert-Argument — so laeuft es auch im Betrieb. Stuende hier
    # eine Zahl, pruefte der Test eine Schwelle, die das Werkzeug nie benutzt.
    drauf, daneben = kx.trenne_bestand(
        [_g(haus, id="h"), _g(garage, id="g"), _g(nachbar, id="n")], fl)
    pruefe("Bestand: die Betriebsschwelle liegt bei 50 % Ueberdeckung",
           kx._MINDESTDECKUNG, 0.5)
    halb, _ = kx.trenne_bestand([_g(grenze, id="gr")], fl)
    pruefe("Bestand: genau haelftige Grenzbebauung zaehlt noch dazu",
           [d["id"] for d in halb], ["gr"])
    knapp = _rechteck(355036.0, 5654010.0, 10.0, 8.0)   # nur 4 von 10 m drin
    _, raus_ = kx.trenne_bestand([_g(knapp, id="kn")], fl)
    pruefe("Bestand: 40 % Ueberdeckung reicht nicht",
           [d["id"] for d in raus_], ["kn"])
    pruefe("Bestand: zwei Gebaeude auf dem Grundstueck, eines daneben",
           ([d["id"] for d in drauf], [d["id"] for d in daneben]),
           (["h", "g"], ["n"]))

    # Der eigentliche Fehler, den das hier behebt: ein Bestandsgebaeude stand
    # bisher in der Nachbarbebauung und praegte den Paragraph-34-Rahmen,
    # gegen den es geprueft wird.
    pruefe("Bestand: eigenes Gebaeude ist aus der Nachbarbebauung heraus",
           any(d["id"] == "h" for d in daneben), False)

    # --- Herkunft: keine Quelle heisst NICHT unbebaut --------------------
    ohne = kx.fasse_bestand([], [], 1000.0, quelle_alkis=False, quelle_lod2=False)
    pruefe("Bestand: ohne Quelle ist die Auskunft nicht_ableitbar",
           (ohne["bebaut"], ohne["herkunft"]), (None, "nicht_ableitbar"))
    pruefe("Bestand: ohne Quelle wird NICHT 'unbebaut' behauptet",
           ohne["bebaut"] is False, False)

    leer = kx.fasse_bestand([], [], 1000.0, quelle_alkis=True, quelle_lod2=False)
    pruefe("Bestand: mit Quelle und ohne Treffer ist es unbebaut",
           (leer["bebaut"], leer["herkunft"]), (False, "abgeleitet"))

    voll = kx.fasse_bestand(
        [_g(haus, id="h", funktion="Wohngebäude", nutzungsbezeichnung="Gebäude",
            stand="2024-10-19"),
         _g(garage, id="g", funktion="Gebäude zum Parken",
            nutzungsbezeichnung="Gebäude", stand="2025-10-31")],
        [], 1000.0, quelle_alkis=True, quelle_lod2=False)
    pruefe("Bestand: bebaut, zwei Gebaeude, 150 m2 Grundflaeche",
           (voll["bebaut"], voll["anzahl"], voll["grundflaeche_m2"]),
           (True, 2, 150.0))
    pruefe("Bestand: Ueberbauungsgrad 150/1000",
           voll["ueberbauungsgrad"], 0.15)
    pruefe("Bestand: der juengste ALKIS-Stand wird gefuehrt",
           voll["stand_alkis"], "2025-10-31")
    pruefe("Bestand: die Herkunft ist abgeleitet, nie festgesetzt",
           voll["herkunft"], "abgeleitet")

    # Bauteile sind Teile eines Gebaeudes — sie wuerden doppelt zaehlen.
    mit_teil = kx.fasse_bestand(
        [_g(haus, id="h", funktion="Wohngebäude", nutzungsbezeichnung="Gebäude"),
         _g(garage, id="t", funktion="Wohngebäude", nutzungsbezeichnung="Bauteil")],
        [], 1000.0, quelle_alkis=True, quelle_lod2=False)
    pruefe("Bestand: ALKIS-Bauteile zaehlen nicht als eigenes Gebaeude",
           (mit_teil["anzahl"], mit_teil["grundflaeche_m2"]), (1, 120.0))

    # --- Leser: Lagebezeichnung darf nicht nach K1 durchsickern ----------
    with tempfile.TemporaryDirectory() as t:
        gj = Path(t) / "alkis-gebaeude.geojson"
        gj.write_text(json.dumps({"type": "FeatureCollection", "features": [
            {"type": "Feature",
             "properties": {"oid": "DENW123", "funktion": "Wohngebäude",
                            "gebnutzbez": "Gebäude", "aktualit": "2024-10-19Z",
                            "lagebeztxt": "Musterweg 7"},
             "geometry": {"type": "Polygon", "coordinates": [haus + [haus[0]]]}}]}))
        gelesen = kx.lies_alkis_gebaeude(gj)
        pruefe("Bestand: ein Gebaeude gelesen, Flaeche aus der Geometrie",
               (len(gelesen), gelesen[0]["grundflaeche_m2"]), (1, 120.0))
        pruefe("Bestand: das Z des ALKIS-Datums ist abgeschnitten",
               gelesen[0]["stand"], "2024-10-19")
        pruefe("Bestand: die Lagebezeichnung wandert NICHT nach kontext.json",
               any("Musterweg" in str(v) for v in gelesen[0].values()), False)

        wgs = Path(t) / "wgs.geojson"
        wgs.write_text(json.dumps({"type": "FeatureCollection", "features": [
            {"type": "Feature", "properties": {},
             "geometry": {"type": "Polygon",
                          "coordinates": [[[6.9, 50.9], [6.91, 50.9],
                                           [6.91, 50.91], [6.9, 50.9]]]}}]}))
        pruefe_fehler("Bestand: WGS84 bricht ab statt falsch zu rechnen",
                      lambda: kx.lies_alkis_gebaeude(wgs), "EPSG:25832")


    # ------------------------------------- Dachflaechen aus LoD2 ---------
    # Die starke Probe steht am Ende: die PROJIZIERTE Dachflaeche muss die
    # Grundflaeche decken. Diese Zahl kommt nicht aus dem Leser, sondern aus
    # der Grundflaeche, die ein anderer Weg liefert — und sie faellt, sobald
    # eine Flaeche fehlt, doppelt gezaehlt oder falsch projiziert wird.
    _NS = ('xmlns="http://www.opengis.net/citygml/2.0" '
           'xmlns:bldg="http://www.opengis.net/citygml/building/2.0" '
           'xmlns:gml="http://www.opengis.net/gml"')

    def _flaeche_xy(punkte):
        n = len(punkte)
        return abs(sum(punkte[i][0] * punkte[(i + 1) % n][1]
                       - punkte[(i + 1) % n][0] * punkte[i][1]
                       for i in range(n))) / 2.0

    def _poslist(punkte):
        return " ".join(f"{v}" for pt in list(punkte) + [punkte[0]] for v in pt)

    def _gml(grund, daecher, hoehe, grund_zuerst=False):
        flaechen = "".join(
            f'<bldg:boundedBy><bldg:RoofSurface><bldg:lod2MultiSurface>'
            f'<gml:MultiSurface><gml:surfaceMember><gml:Polygon><gml:exterior>'
            f'<gml:LinearRing><gml:posList>{_poslist(d)}</gml:posList>'
            f'</gml:LinearRing></gml:exterior></gml:Polygon>'
            f'</gml:surfaceMember></gml:MultiSurface>'
            f'</bldg:lod2MultiSurface></bldg:RoofSurface></bldg:boundedBy>'
            for d in daecher)
        boden = (f'<bldg:boundedBy><bldg:GroundSurface><bldg:lod2MultiSurface>'
                 f'<gml:MultiSurface><gml:surfaceMember><gml:Polygon><gml:exterior>'
                 f'<gml:LinearRing><gml:posList>{_poslist(grund)}</gml:posList>'
                 f'</gml:LinearRing></gml:exterior></gml:Polygon>'
                 f'</gml:surfaceMember></gml:MultiSurface>'
                 f'</bldg:lod2MultiSurface></bldg:GroundSurface></bldg:boundedBy>')
        # Die Reihenfolge ist nicht beliebig: steht die GroundSurface VORHER,
        # setzt der Leser `in_ground` und sammelt die uebrigen posList-Elemente
        # nicht mehr in `ringe`. Dann haengen Gelaende- und Firsthoehe allein
        # an den Dachflaechen. Beide Reihenfolgen gehoeren geprueft, weil der
        # Landesbestand sie uns nicht garantiert.
        innen = (boden + flaechen) if grund_zuerst else (flaechen + boden)
        return (f'<CityModel {_NS}><cityObjectMember>'
                f'<bldg:Building gml:id="PRUEF1">'
                f'<bldg:measuredHeight>{hoehe}</bldg:measuredHeight>'
                f'<bldg:roofType>3100</bldg:roofType>'
                f'{innen}'
                f'</bldg:Building></cityObjectMember></CityModel>')

    # Satteldach ueber 20 x 10 m bei 355000/5654000, Traufe 46 m, First 50 m NHN.
    _E, _N, _TR, _FI, _GR = 355000.0, 5654000.0, 46.0, 50.0, 42.0
    grundD = [(_E, _N, _GR), (_E+20, _N, _GR), (_E+20, _N+10, _GR), (_E, _N+10, _GR)]
    dachD = [
        [(_E, _N, _TR), (_E+20, _N, _TR), (_E+20, _N+5, _FI), (_E, _N+5, _FI)],
        [(_E, _N+10, _TR), (_E+20, _N+10, _TR), (_E+20, _N+5, _FI), (_E, _N+5, _FI)],
    ]
    with tempfile.TemporaryDirectory() as tD:
        gD = Path(tD) / "LoD2_pruef.gml"
        gD.write_text(_gml(grundD, dachD, 8.0))
        gelesen = kx.lies_lod2(gD, (_E + 10, _N + 5), 500.0)
        pruefe("LoD2: ein Gebaeude gelesen", len(gelesen), 1)
        g0 = gelesen[0]
        pruefe("LoD2: beide Dachflaechen gelesen",
               len(g0.get("dachflaechen_utm") or []), 2)
        pruefe("LoD2: die Dachform steht dabei", g0["dachform"], "3100")
        # Die Probe: projizierte Dachflaeche gegen Grundflaeche.
        proj = sum(_flaeche_xy([[q[0], q[1]] for q in f])
                   for f in g0["dachflaechen_utm"])
        pruefe("LoD2: projizierte Dachflaeche deckt die Grundflaeche",
               round(proj, 1), round(g0["grundflaeche_m2"], 1))
        pruefe("LoD2: die Firsthoehe kommt aus den Dachflaechen",
               g0["firsthoehe_m_nhn"], _FI)
        # Dieselbe Probe mit der Grundflaeche zuerst: dann traegt allein die
        # RoofSurface die Hoehen.
        vorn = Path(tD) / "LoD2_grund_zuerst.gml"
        vorn.write_text(_gml(grundD, dachD, 8.0, grund_zuerst=True))
        gV = kx.lies_lod2(vorn, (_E + 10, _N + 5), 500.0)[0]
        pruefe("LoD2: Grundflaeche zuerst — First kommt aus den Dachflaechen",
               gV["firsthoehe_m_nhn"], _FI)
        pruefe("LoD2: Grundflaeche zuerst — Gelaendehoehe bleibt richtig",
               gV["gelaende_m_nhn"], _GR)
        pruefe("LoD2: Grundflaeche zuerst — beide Dachflaechen trotzdem da",
               len(gV.get("dachflaechen_utm") or []), 2)

        # Ein Gebaeude ohne RoofSurface darf nicht abstuerzen und bekommt None.
        ohneDach = Path(tD) / "LoD2_ohne.gml"
        ohneDach.write_text(_gml(grundD, [], 8.0))
        g1 = kx.lies_lod2(ohneDach, (_E + 10, _N + 5), 500.0)
        pruefe("LoD2: ohne RoofSurface bleibt das Feld leer, kein Absturz",
               (len(g1), g1[0].get("dachflaechen_utm")), (1, None))


    # ------------------------------------------- Horizontprofil ----------
    from sitecontext import horizont as hz
    import math as _mh

    # Ein Wuerfel bekannter Hoehe in bekanntem Abstand: der Hoehenwinkel ist
    # atan(Hoehe / Abstand). Die Zahl rechnet dieser Test selbst.
    def _quader(x, y, b, t, hoehe, grund=0.0):
        return {"ring_lokal": [[x, y], [x + b, y], [x + b, y + t], [x, y + t]],
                "hoehe_m": hoehe, "gelaende_m_nhn": grund}

    # 10 m hoch, Suedkante 20 m suedlich des Punktes (negatives y = Sueden).
    sued = _quader(-5.0, -25.0, 10.0, 5.0, 10.0)
    pr = hz.profil((0.0, 0.0), 0.0, [sued], schritt_grad=2.0)
    soll_winkel = round(_mh.degrees(_mh.atan2(10.0, 20.0)), 2)
    treffer = max(pr["faecher"], key=lambda f: f["hoehenwinkel_grad"])
    pruefe("Horizont: der hoechste Winkel ist atan(Hoehe / Abstand)",
           treffer["hoehenwinkel_grad"], soll_winkel)
    pruefe("Horizont: und er steht im Sueden",
           178.0 <= treffer["azimut_grad"] <= 182.0, True)
    pruefe("Horizont: im Norden ist nichts",
           max(f["hoehenwinkel_grad"] for f in pr["faecher"]
               if f["azimut_grad"] < 60 or f["azimut_grad"] > 300), 0.0)

    # Doppelte Hoehe, doppelter Winkel? Nein — aber atan(20/20) = 45 Grad.
    hoch = hz.profil((0.0, 0.0), 0.0, [_quader(-5.0, -25.0, 10.0, 5.0, 20.0)],
                     schritt_grad=2.0)
    pruefe("Horizont: 20 m hoch in 20 m Abstand sind 45 Grad",
           hoch["hoechster_grad"], 45.0)

    # Die Augenhoehe zaehlt: 10 m ueber dem Boden sieht man ueber ein 10-m-Haus.
    oben = hz.profil((0.0, 0.0), 10.0, [sued], schritt_grad=2.0)
    pruefe("Horizont: auf Traufhoehe des Nachbarn ist er kein Hindernis mehr",
           oben["hoechster_grad"], 0.0)

    # Die Silhouette: ein langes Gebaeude, dessen MITTE hoeher steht als die
    # Ecken. Wer nur Ecken abtastet, sieht an ihr vorbei. Gebaut als
    # Dachflaeche mit einem hohen Punkt in der Kantenmitte.
    spitz = {
        "ring_lokal": [[-30.0, -22.0], [30.0, -22.0], [30.0, -20.0], [-30.0, -20.0]],
        "hoehe_m": 4.0, "gelaende_m_nhn": 0.0,
        "dachflaechen_lokal": [
            [[-30.0, -22.0, 4.0], [0.0, -22.0, 16.0], [30.0, -22.0, 4.0],
             [30.0, -20.0, 4.0], [0.0, -20.0, 16.0], [-30.0, -20.0, 4.0]]],
    }
    sil = hz.profil((0.0, 0.0), 0.0, [spitz], schritt_grad=2.0)
    pruefe("Horizont: die Spitze zwischen zwei Ecken wird gefunden",
           sil["hoechster_grad"], round(_mh.degrees(_mh.atan2(16.0, 20.0)), 2))

    # Gebaeude ohne Dachflaechen gehen als Quader ein — und das steht dabei.
    quellen = {f["quelle"] for f in pr["faecher"] if f["quelle"]}
    pruefe("Horizont: ohne Dachflaechen wird der Quader vermerkt",
           quellen, {"lod2_quader"})
    quellen_s = {f["quelle"] for f in sil["faecher"] if f["quelle"]}
    pruefe("Horizont: mit Dachflaechen stammt der Horizont vom Dach",
           "lod2_dach" in quellen_s, True)

    # Das Dach ist niedriger als der Quader auf Firsthoehe — genau darum geht
    # es: der Quader verschattet mehr, als wirklich dasteht.
    alsquader = hz.profil((0.0, 0.0), 0.0,
                          [{k: v for k, v in spitz.items()
                            if k != "dachflaechen_lokal"} | {"hoehe_m": 16.0}],
                          schritt_grad=2.0)
    ergebnisse_h = sum(1 for a, b in zip(sil["faecher"], alsquader["faecher"])
                       if a["hoehenwinkel_grad"] < b["hoehenwinkel_grad"] - 0.01)
    pruefe("Horizont: das echte Dach verschattet weniger als der Quader",
           ergebnisse_h > 0, True)

    # Gelaende zaehlt mit.
    mit_gel = hz.profil((0.0, 0.0), 0.0, [],
                        gelaende=[{"x": 0.0, "y": -30.0, "z": 15.0}],
                        schritt_grad=2.0)
    pruefe("Horizont: ein Gelaendepunkt hebt den Horizont",
           mit_gel["hoechster_grad"], round(_mh.degrees(_mh.atan2(15.0, 30.0)), 2))
    pruefe("Horizont: und wird als DGM ausgewiesen",
           {f["quelle"] for f in mit_gel["faecher"] if f["quelle"]}, {"dgm1"})

    # Der Gelaendeblock aus kontext.json ist NICHT die Punktliste. Wer ihn
    # verwechselt, soll es sofort erfahren — mir ist genau das passiert.
    pruefe_fehler("Horizont: der Gelaendeblock statt der Punktliste bricht ab",
                  lambda: hz.profil((0.0, 0.0), 0.0, [],
                                    gelaende={"raster_m": 5.0, "punkte": []}),
                  "Punktliste")

    # Leere Umgebung: freier Himmel, kein Absturz.
    leer = hz.profil((0.0, 0.0), 0.0, [], schritt_grad=2.0)
    pruefe("Horizont: ohne Umgebung ist der Himmel ganz frei",
           (leer["hoechster_grad"], leer["median_grad"],
            leer["unter_5_grad_anteil"]), (0.0, 0.0, 1.0))
    # Der Suedsektor ist die Zahl, auf die es ankommt — er muss den Riegel
    # im Sueden sehen und die anderen Sektoren nicht.
    pruefe("Horizont: der Suedsektor sieht den Nachbarn im Sueden",
           pr["sektoren_grad"]["sued"]["hoechster"], soll_winkel)
    pruefe("Horizont: der Nordsektor bleibt leer",
           pr["sektoren_grad"]["nord"]["hoechster"], 0.0)
    pruefe("Horizont: 2-Grad-Schritte ergeben 180 Faecher",
           len(leer["faecher"]), 180)
    for wort_h in ("Baeume", "Besonnungsnachweis", "Quader"):
        pruefe(f"Horizont: der Vorbehalt nennt {wort_h}",
               wort_h in leer["vorbehalt"], True)


    # ------------------------------------------- Besonnung --------------
    from sitecontext import besonnung as bs

    # Der hoechste Sonnenstand laesst sich von Hand rechnen: 90 Grad minus
    # geographische Breite, plus oder minus die Schiefe der Ekliptik. Diese
    # Zahl kommt aus keiner Zeile des Moduls.
    BR_K, LA_K = 50.94, 6.96          # Koeln
    EKLIPTIK = 23.44

    def _hoechster(monat, tag):
        tj = bs._tag_im_jahr(2026, monat, tag)
        return max(bs.sonnenstand(BR_K, LA_K, tj, h / 60.0)[0] for h in range(24 * 60))

    pruefe("Besonnung: Sommersonnenwende — hoechster Stand 90 - Breite + Ekliptik",
           round(_hoechster(6, 21), 1), round(90 - BR_K + EKLIPTIK, 1))
    pruefe("Besonnung: Wintersonnenwende — 90 - Breite - Ekliptik",
           round(_hoechster(12, 21), 1), round(90 - BR_K - EKLIPTIK, 1))
    # ACHTUNG beim Lesen dieser beiden Zeilen: die Faustregel
    # "90 Grad minus Breite plus/minus Schiefe" ist selbst eine Naeherung.
    # Sie setzt den Mittag auf zwoelf Uhr und nimmt an, dass die Sonne am
    # Stichtag genau in der Wende steht. An den Sonnenwenden stimmt das auf
    # ein Hundertstel Grad, zur Tag- und Nachtgleiche nicht: der
    # Maerz-Aequinox 2026 faellt auf den 20.3., am 21.3. steht die Sonne
    # schon ein Drittel Grad noerdlich. Diese Differenz misst die Faustregel,
    # nicht das Modul. Bis zum 18.10.2026 stand hier eine Pruefung, die
    # genau diese Differenz dem Modul als Fehler anschrieb ("Cooper-
    # Naeherung") und damit einen echten Fehler von 0,76 Grad deckte.
    # Was das Modul wirklich trifft, misst Pruefung "Sonnenbahn" weiter
    # unten — an Zahlen, die nicht aus dem Modul stammen.
    abw_tng = abs(_hoechster(3, 21) - (90 - BR_K))
    pruefe("Besonnung: am 21.3. steht die Sonne hoeher als die Faustregel, "
           "weil der Aequinox am 20.3. war",
           0.2 < abw_tng < 0.5, True)

    # ------------------- Sonnenbahn gegen aeussere Zahlen ----------------
    # Keine dieser Zahlen stammt aus besonnung.py:
    #  * JD 2451545,0 ist die Epoche J2000,0 (Definition).
    #  * Die vier Zeitpunkte 2026 stehen im astronomischen Jahrbuch
    #    (Sterngucker.de, abgerufen 18.10.2026): 20.3. 14:46 UT,
    #    21.6. 08:24 UT, 23.9. 00:05 UT, 21.12. 20:50 UT. In diesen
    #    Augenblicken ist die Deklination null bzw. maximal.
    #  * Die Extremwerte der Zeitgleichung (+16,4 min Anfang November,
    #    -14,2 min Mitte Februar) stehen in jedem Lehrbuch zur Analemma.
    pruefe("Sonnenbahn: das julianische Datum trifft die Epoche J2000,0",
           bs._julianisches_datum(2000, 1, 12.0), 2451545.0)
    for _m, _t, _st, _soll, _tol, _was in (
            (3, 20, 14 + 46 / 60, 0.0, 0.01, "Maerz-Aequinox 2026: Deklination null"),
            (9, 23, 0 + 5 / 60, 0.0, 0.01, "September-Aequinox 2026: Deklination null"),
            (6, 21, 8 + 24 / 60, 23.436, 0.01, "Sommersonnenwende 2026: +23,44 Grad"),
            (12, 21, 20 + 50 / 60, -23.436, 0.01, "Wintersonnenwende 2026: -23,44 Grad")):
        _ist = bs._sonnenbahn(2026, bs._tag_im_jahr(2026, _m, _t), _st)[0]
        pruefe(f"Sonnenbahn: {_was}", abs(_ist - _soll) < _tol, True)
    _zgl = [bs.zeitgleichung_min(t) for t in range(1, 366)]
    pruefe("Sonnenbahn: die Zeitgleichung erreicht Anfang November +16,4 min",
           abs(max(_zgl) - 16.4) < 0.2, True)
    pruefe("Sonnenbahn: und Mitte Februar -14,2 min",
           abs(min(_zgl) + 14.2) < 0.2, True)
    pruefe("Sonnenbahn: das groesste Maximum liegt im November",
           bs._tag_im_jahr(2026, 11, 1) <= _zgl.index(max(_zgl)) + 1
           <= bs._tag_im_jahr(2026, 11, 10), True)
    # Ein Jahr weiter ist nicht dasselbe Jahr: ueber den Schaltjahrzyklus
    # wandert die Deklination am selben Tag im Jahr um gut 0,3 Grad
    # (2025: 0,449 Grad, 2028: 0,162 Grad am Tag 80). Wer `jahr` nicht
    # durchreicht, merkt das sonst nie — genau das war bis zum 18.10.2026
    # im Renderpaket der Fall.
    _ueber_zyklus = [bs.deklination_grad(80, j) for j in range(2024, 2032)]
    pruefe("Sonnenbahn: das Jahr geht wirklich ein (Schaltjahrzyklus)",
           max(_ueber_zyklus) - min(_ueber_zyklus) > 0.25, True)

    # Mittags steht die Sonne im Sueden — in Koeln, nicht in Australien.
    tj_juni = bs._tag_im_jahr(2026, 6, 21)
    h_mittag, az_mittag = bs.sonnenstand(BR_K, LA_K, tj_juni, 12.0 + (15.0 - LA_K) / 15.0)
    pruefe("Besonnung: zur wahren Mittagszeit steht die Sonne fast genau im Sueden",
           abs(az_mittag - 180.0) < 2.0, True)
    # Morgens im Osten, abends im Westen.
    pruefe("Besonnung: morgens steht sie oestlich",
           bs.sonnenstand(BR_K, LA_K, tj_juni, 7.0)[1] < 120.0, True)
    pruefe("Besonnung: abends westlich",
           bs.sonnenstand(BR_K, LA_K, tj_juni, 18.0)[1] > 240.0, True)

    # Der Tag ist im Juni laenger als im Dezember — und zwar deutlich.
    frei_profil = {"schritt_grad": 2.0,
                   "faecher": [{"azimut_grad": i * 2.0, "hoehenwinkel_grad": 0.0,
                                "quelle": None} for i in range(180)]}
    juni = bs.dauer(frei_profil, BR_K, LA_K, 6, 21, schritt_min=2.0, konvergenz_grad=0.0)
    dez = bs.dauer(frei_profil, BR_K, LA_K, 12, 21, schritt_min=2.0, konvergenz_grad=0.0)
    pruefe("Besonnung: ohne Horizont ist die Dauer die astronomisch moegliche",
           juni["besonnungsdauer_h"], juni["astronomisch_moeglich_h"])
    pruefe("Besonnung: im Juni ueber 16 Stunden in Koeln",
           juni["besonnungsdauer_h"] > 16.0, True)
    pruefe("Besonnung: im Dezember unter 8 Stunden",
           dez["besonnungsdauer_h"] < 8.0, True)

    # Eine Wand im Sueden nimmt Besonnung weg — und zwar mittags.
    wand = dict(frei_profil)
    wand["faecher"] = [{"azimut_grad": i * 2.0,
                        "hoehenwinkel_grad": 40.0 if 135 <= i * 2.0 <= 225 else 0.0,
                        "quelle": "probe"} for i in range(180)]
    mit_wand = bs.dauer(wand, BR_K, LA_K, 6, 21, schritt_min=2.0, konvergenz_grad=0.0)
    # Die erste Fassung dieses Tests erwartete, dass die Suedwand auch im
    # Juni Stunden kostet. Sie tut es nicht, und das ist richtig: in Koeln
    # steigt die Sonne am 21. Juni auf 62,5 Grad und damit ueber eine
    # 40-Grad-Wand hinweg. Wenn sie tief steht, steht sie im Osten oder
    # Westen, wo diese Wand nicht ist. Genau deshalb ist eine Suedwand ein
    # Winterproblem und kein Sommerproblem — eine Aussage, die ein
    # Projektentwickler braucht und die kein Mittelwert hergibt.
    pruefe("Besonnung: im Juni steigt die Sonne ueber eine 40-Grad-Suedwand hinweg",
           mit_wand["besonnungsdauer_h"], juni["besonnungsdauer_h"])
    # Im Dezember steht die Sonne nie hoeher als 15,6 Grad — dieselbe Wand
    # nimmt dann alles, was durch den Sueden laeuft.
    dez_wand = bs.dauer(wand, BR_K, LA_K, 12, 21, schritt_min=2.0, konvergenz_grad=0.0)
    pruefe("Besonnung: im Dezember nimmt dieselbe Wand fast alles",
           dez_wand["besonnungsdauer_h"] < 1.0, True)
    # Eine Wand im Osten und Westen kostet dagegen auch im Juni: dort laeuft
    # die Sonne morgens und abends flach durch.
    ow = dict(frei_profil)
    ow["faecher"] = [{"azimut_grad": i * 2.0,
                      "hoehenwinkel_grad": 25.0 if (i * 2.0 < 135 or i * 2.0 > 225) else 0.0,
                      "quelle": "probe"} for i in range(180)]
    juni_ow = bs.dauer(ow, BR_K, LA_K, 6, 21, schritt_min=2.0, konvergenz_grad=0.0)
    pruefe("Besonnung: eine Wand in Ost und West kostet auch im Juni Stunden",
           juni_ow["besonnungsdauer_h"] < juni["besonnungsdauer_h"] - 2.0, True)
    ergebnisse_b = juni["besonnungsdauer_h"] - juni_ow["besonnungsdauer_h"]
    pruefe("Besonnung: und zwar an beiden Tagesraendern, nicht nur an einem",
           juni_ow["erste_sonne_ortszeit_h"] > juni["erste_sonne_ortszeit_h"]
           and juni_ow["letzte_sonne_ortszeit_h"] < juni["letzte_sonne_ortszeit_h"], True)

    # Und die Grenze, auf die es ankommt: KEINE Normschwelle im Ergebnis.
    for feld_b in ("erfuellt", "din", "anforderung", "ausreichend"):
        pruefe(f"Besonnung: das Ergebnis behauptet kein '{feld_b}'",
               any(feld_b in str(k).lower() for k in juni), False)
    for wort_b in ("2021-08", "2011-07", "EN 17037",
                   "entscheidet dieses Werkzeug nicht", "Fenstermitte"):
        pruefe(f"Besonnung: der Vorbehalt nennt {wort_b}",
               wort_b in juni["vorbehalt"], True)
    # DR-0028 Auflage 8: KEINE Zahlenwerte im Vorbehalt. Eine Stundenzahl
    # liest sich wie eine Anforderung, auch wenn danebensteht, dass sie
    # zurueckgezogen ist. Die erste Fassung dieses Moduls nannte "4 h" und
    # "1 h" — Chat 01 hat das beanstandet.
    import re as _re_b
    zahlen_b = _re_re = _re_b.findall(r"\b\d+(?:,\d+)?\s*(?:h|Stunde)",
                                      juni["vorbehalt"])
    pruefe("Besonnung: der Vorbehalt nennt keine Stundenzahl als Anforderung",
           zahlen_b, [])
    # Und der Bezugspunkt gehoert hinein: gerechnet wird fuer einen Punkt,
    # die ersetzte Fassung mass an der Fenstermitte.
    mit_bez = bs.dauer(frei_profil, BR_K, LA_K, 6, 21, schritt_min=4.0,
                       bezugspunkt="den Bezugspunkt auf 43,15 m NHN", konvergenz_grad=0.0)
    pruefe("Besonnung: der Bezugspunkt steht im Ergebnis",
           mit_bez["bezugspunkt"], "den Bezugspunkt auf 43,15 m NHN")
    pruefe("Besonnung: und auch im Vorbehaltstext",
           "43,15 m NHN" in mit_bez["vorbehalt"], True)
    # Die Fundstelle nach der Pruefleitlinie — hier mit dem Befund, dass die
    # geltende Ausgabe KEINEN Wert fuehrt.
    for feld_f in ("norm", "ausgabe", "abschnitt", "geprueft_am", "massgeblich"):
        pruefe(f"Besonnung: die Fundstelle fuehrt {feld_f}",
               bool(bs.FUNDSTELLE.get(feld_f)), True)
    pruefe("Besonnung: und sie sagt, dass die geltende Ausgabe keinen Wert hat",
           bs.FUNDSTELLE["wert"], None)

    # ------------------------------- Verkehrsseiten aus ALKIS -----------
    # Welche Grundstuecksseite an einer Strasse liegt, entscheidet die
    # tatsaechliche Nutzung — und zwar DIREKT an der Kante. Der erste
    # Entwurf tastete bis 12 m nach aussen und meldete an einem Pilotgrundstueck drei
    # Seiten an einem Weg; zwei davon lagen hinter dem Nachbargrundstueck.
    # Diese Pruefungen halten die kurze Probe fest.
    def _nf(ringe, nutzart, bez=None):
        return {"id": nutzart, "nutzart": nutzart, "bezeichnung": bez,
                "ringe_utm": ringe}

    # Grundstueck 20 x 20 m, Strasse 8 m breit suedlich davon, dazwischen
    # nichts. Nach Norden liegt in 10 m Entfernung ein Weg — hinter einem
    # fremden Grundstueck, er zaehlt also NICHT.
    gst = kx.ring_ccw([[0, 0], [20, 0], [20, 20], [0, 20]])
    strasse = [[[-10, -8], [30, -8], [30, 0], [-10, 0]]]
    weg_fern = [[[-10, 30], [30, 30], [30, 34], [-10, 34]]]
    wohn = [[[-50, -50], [80, -50], [80, 80], [-50, 80]]]   # flaechendeckend
    seiten = kx.verkehrsseiten(gst, [_nf(strasse, "Straßenverkehr"),
                                     _nf(weg_fern, "Weg"),
                                     _nf(wohn, "Wohnbaufläche")])
    an = [s for s in seiten if s["art"]]
    pruefe("Verkehrsseiten: genau eine Seite liegt an der Strasse",
           (len(seiten), len(an)), (4, 1))
    pruefe("Verkehrsseiten: und zwar die suedliche, ganz",
           (an[0]["kante"], an[0]["art"], an[0]["anteil"]), (0, "strasse", 1.0))
    pruefe("Verkehrsseiten: die Tiefe ist die Breite der Strasse",
           7.0 <= an[0]["tiefe_m"] <= 8.5, True)
    pruefe("Verkehrsseiten: ein Weg hinter fremdem Land zaehlt nicht",
           [s["art"] for s in seiten if s["kante"] == 2], [None])
    pruefe("Verkehrsseiten: die flaechendeckende Wohnbauflaeche macht keine Seite",
           all(s["art"] in (None, "strasse") for s in seiten), True)

    # Eine Kante, die nur zum Teil anliegt: Strasse nur unter der halben
    # Suedkante. Die Haelfte reicht, ein Viertel nicht.
    halb = [[[-10, -8], [10, -8], [10, 0], [-10, 0]]]
    s_halb = kx.verkehrsseiten(gst, [_nf(halb, "Straßenverkehr"), _nf(wohn, "Wohnbaufläche")])
    pruefe("Verkehrsseiten: eine zur Haelfte anliegende Kante zaehlt",
           (s_halb[0]["art"], s_halb[0]["anteil"] >= 0.5), ("strasse", True))
    viertel = [[[-10, -8], [4, -8], [4, 0], [-10, 0]]]
    s_viertel = kx.verkehrsseiten(gst, [_nf(viertel, "Straßenverkehr"), _nf(wohn, "Wohnbaufläche")])
    pruefe("Verkehrsseiten: ein Viertel reicht nicht, der Anteil steht aber da",
           (s_viertel[0]["art"], 0.0 < s_viertel[0]["anteil"] < 0.5), (None, True))

    # Weg und Strasse werden auseinandergehalten.
    s_weg = kx.verkehrsseiten(gst, [_nf(strasse, "Weg"), _nf(wohn, "Wohnbaufläche")])
    pruefe("Verkehrsseiten: ein Weg heisst Weg und nicht Strasse",
           [s["art"] for s in s_weg if s["art"]], ["weg"])

    # Ganz ohne Verkehrsflaeche: alle Seiten None, keine Ausnahme.
    s_ohne = kx.verkehrsseiten(gst, [_nf(wohn, "Wohnbaufläche")])
    pruefe("Verkehrsseiten: ohne Verkehrsflaeche bleibt jede Seite leer",
           [s["art"] for s in s_ohne], [None] * 4)

    # Ein Loch in der Strassenflaeche (Verkehrsinsel) ist keine Strasse.
    mit_loch = [[[-10, -8], [30, -8], [30, 0], [-10, 0]],
                [[2, -3], [18, -3], [18, -0.2], [2, -0.2]]]
    s_loch = kx.verkehrsseiten(gst, [_nf(mit_loch, "Straßenverkehr"),
                                     _nf(wohn, "Wohnbaufläche")])
    pruefe("Verkehrsseiten: ein Loch in der Flaeche ist keine Flaeche",
           s_loch[0]["art"], None)

    # ------------------- Herkunftsvokabular (DR-0020) -------------------
    # Dieses Repo schreibt an rund zwei Dutzend Stellen eine Herkunft in
    # eine Ausgabe — als Zeichenkette, direkt im Code. Das ist in Ordnung:
    # es sind Werte, keine zweite Definition. Ein Tippfehler faellt dabei
    # aber nirgends auf, weil niemand gegen die Liste prueft. Hier wird er
    # gefunden, bevor er in einer kontext.json landet.
    from sitecontext import herkunft as hk
    import re as _re_hk

    _erlaubt = set(hk.ZUSTAENDE)
    # Woerter, die wie ein Zustand aussehen: in Anfuehrungszeichen, nur
    # Kleinbuchstaben und Unterstriche, und einem echten Zustand aehnlich.
    _aehnlich = _re_hk.compile(
        r'"((?:nicht[_-]?ableit\w*|platz?halt\w*|fest[_-]?gesetz\w*|abgeleit\w*))"')
    _falsch = []
    for _d in sorted((Path(__file__).resolve().parent / "sitecontext").glob("*.py")):
        if _d.name == "herkunft.py":
            continue
        for _w in set(_aehnlich.findall(_d.read_text(encoding="utf-8"))):
            if _w not in _erlaubt:
                _falsch.append(f"{_d.name}: {_w!r}")
    pruefe("Herkunft: kein verschriebener Zustand im Repo",
           _falsch or "keiner", "keiner")
    pruefe("Herkunft: die Rangfolge ist die Reihenfolge der Liste",
           hk.RANG, {z: i for i, z in enumerate(hk.ZUSTAENDE)})
    pruefe("Herkunft: die schwaechste beteiligte Herkunft schlaegt durch",
           hk.schwaechste(["festgesetzt", "nicht_ableitbar", "abgeleitet"]),
           "nicht_ableitbar")

    # Besonnung und Bestand (#130). Das Horizontprofil zaehlt den Bestand auf
    # dem Flurstueck nicht; bis Stufe 3 sagt die Ausgabe es (Auftrag Chat 01,
    # 24.10.2026). Unbebaut schweigt sie zu Recht, unbekannt sagt sie es.
    from sitecontext.besonnung import vermerk_bestand as _vb
    pruefe("Besonnung: bebaut -> Vermerk, Bestand fehlt im Horizont",
           "nicht enthalten" in (_vb({"bebaut": True}) or ""), True)
    pruefe("Besonnung: unbebaut -> kein Vermerk", _vb({"bebaut": False}), None)
    pruefe("Besonnung: unbekannt oder ohne Feld -> Vermerk 'unbekannt'",
           ["unbekannt" in (_vb(x) or "") for x in (None, {}, {"bebaut": None})],
           [True, True, True])
    pruefe("Besonnung: der Vermerk nennt keine Stundenzahl (Leitlinie A5)",
           any(c.isdigit() for c in (_vb({"bebaut": True}) or "")), False)

    # ------------- Bestaende auf Zuruf und --entferne (Beleg Nr. 8, 15.11.2026) ---
    # Vorfall (Fund Chat 08, 15.11.2026): Ein Bestand sollte vom Server. Er
    # stand in LANDESWEITE_BESTAENDE, und daten-holen.sh ruft `holen.py
    # --fehlende`: Das Loeschen haette ihn beim naechsten Lauf zurueckgeholt;
    # und ein geloeschter Bestand haette im Manifest weiter einen Stand
    # behauptet. Damals die Gefahrenkarten — am selben Tag zurueck in
    # LANDESWEITE_BESTAENDE (Datensatzseite nennt Zero 2.0, Gruender: alles
    # behalten). Geprueft ueber holen.main (der Weg von daten-holen.sh).
    print("\nBestaende auf Zuruf und --entferne (Nr. 8)")
    import contextlib as _cl8
    import io as _io8
    import shutil as _sh8
    import sitecontext.holen as h8
    import sitecontext.manifest as m8
    pruefe("Nr. 8: Gefahrenkarten wieder gefuehrt (--fehlende holt sie)",
           ("hochwassergefahrenkarten" in h8.LANDESWEITE_BESTAENDE,
            "hochwassergefahrenkarten" in h8.NUR_AUF_ANFORDERUNG), (True, False))
    leer8 = Path(tempfile.mkdtemp())
    puffer8 = _io8.StringIO()
    with _cl8.redirect_stdout(puffer8):
        rc8 = h8.main(["--fehlende", "--nur-anzeigen", "--boris-ziel", str(leer8)])
    aus8 = puffer8.getvalue()
    pruefe("Nr. 8: --fehlende im leeren Ordner holt die Gefahrenkarten mit",
           (rc8, "--hochwassergefahrenkarten" in aus8, "HQ100-" in aus8), (0, True, True))
    pruefe("Nr. 8: --fehlende holt auch die Wasserschutzgebiete (seit 15.11.2026)",
           ("--wasserschutzgebiete" in aus8, "Wasserschutzgebiete-NRW" in aus8), (True, True))
    pruefe("Nr. 8: Belege auf Zuruf bleiben gefuehrt (nicht verwaist)",
           {"wsg", "hwrm_hq100", "hwrm_hqextrem", "hwrm_hqhaeufig"} <= h8.gefuehrte_produkte(), True)
    # --entferne: Dateien und Belege weg, Nachbarn und Fremdes bleiben. Die
    # Tafel der Bestaende auf Zuruf ist seit 15.11.2026 leer; geprueft wird
    # mit einem Probebestand, der fuer die Dauer der Pruefung darin steht.
    d8 = Path(tempfile.mkdtemp())
    (d8 / "probe").mkdir()
    (d8 / "probe" / "a.shp").write_text("x")
    (d8 / "hwrm").mkdir()
    (d8 / "hwrm" / "b.shp").write_text("x")
    fremd8 = Path(tempfile.mkdtemp())
    (fremd8 / "c.shp").write_text("x")
    best8 = {"probe_x": {"produkt": "probe_x", "datei": "x.zip", "shapefile": str(d8 / "probe" / "a.shp")},
             "probe_y": {"produkt": "probe_y", "shapefile": str(fremd8 / "c.shp")},
             "hwrm_hq100": {"produkt": "hwrm_hq100", "shapefile": str(d8 / "hwrm" / "b.shp")}}
    (d8 / "manifest.json").write_text(json.dumps(
        {"format": m8.FORMAT, "version": m8.VERSION, "bestaende": best8}), encoding="utf-8")
    _tafel8 = dict(h8.NUR_AUF_ANFORDERUNG)
    h8.NUR_AUF_ANFORDERUNG["probebestand"] = ("probe_x", "probe_y")
    try:
        with _cl8.redirect_stdout(_io8.StringIO()):
            rc8e = h8.main(["--entferne", "probebestand", "--boris-ziel", str(d8)])
        rest8 = set(m8.lesen(d8).get("bestaende") or {})
        pruefe("Nr. 8: --entferne loescht Ordner und Belege",
               (rc8e, (d8 / "probe").exists(), rest8), (0, False, {"hwrm_hq100"}))
        pruefe("Nr. 8: --entferne laesst Nachbarn und Fremdes ausserhalb stehen",
               ((d8 / "hwrm" / "b.shp").exists(), (fremd8 / "c.shp").exists()), (True, True))
        try:
            with _cl8.redirect_stdout(_io8.StringIO()):
                h8.main(["--entferne", "hochwassergefahrenkarten", "--boris-ziel", str(d8)])
            verweigert8 = False
        except SystemExit:
            verweigert8 = True
        except Exception:                       # Absturz ist keine Verweigerung
            verweigert8 = False
        pruefe("Nr. 8: --entferne verweigert automatisch gefuehrte Bestaende",
               (verweigert8, (d8 / "hwrm").exists()), (True, True))
    finally:
        h8.NUR_AUF_ANFORDERUNG.clear()
        h8.NUR_AUF_ANFORDERUNG.update(_tafel8)
    for _x8 in (leer8, d8, fremd8):
        _sh8.rmtree(_x8, ignore_errors=True)
    # Muster: die gefuehrten Produkte stehen an einer Stelle; keine zweite
    # Zusammenstellung „Tafel | {"wsg"}“ irgendwo in den Modulen.
    _hier8 = Path(__file__).resolve().parent
    zweit8 = sorted(str(q.relative_to(_hier8)) for q in _hier8.rglob("*.py")
                    if q.name != "pruefe.py" and "/." not in str(q)
                    and re.search(r'\|\s*\{\s*"wsg"\s*\}', q.read_text(errors="ignore")))
    pruefe("Nr. 8: keine zweite Liste der gefuehrten Produkte", zweit8, [])

    # Testhilfe: ein DBF-Feldname über 10 Zeichen schrieb still eine
    # unlesbare Datei (Block 114 in stack-suite, Zone galt als unbekannt).
    with tempfile.TemporaryDirectory() as _t_dbf:
        pruefe_fehler("Testhilfe lehnt DBF-Feldnamen über 10 Zeichen ab",
                      lambda: baue_uesg_shapefile(Path(_t_dbf) / "lang", [([[(0, 0), (1, 0), (1, 1), (0, 0)]], {"zone_roemisch": "x"})],
                                                  felder=("zone_roemisch",)),
                      "länger als 10 Zeichen")
        pruefe_fehler("Testhilfe lehnt Tupelform mit eigenen Spalten ab",
                      lambda: baue_uesg_shapefile(Path(_t_dbf) / "tupel", [([[(0, 0), (1, 0), (1, 1), (0, 0)]], "x", "3A")],
                                                  felder=("name", "zone_")),
                      "Tupelform kennt nur")

    # Leitstand (Postfach 11.12.2026): jeder Zustand hat genau ein Zeichen,
    # keines doppelt, kein Wort statt eines Zeichens.
    from sitecontext import herkunft as _hk_z
    pruefe("Herkunft: jedes Zeichen gehört zu genau einem Zustand",
           (tuple(getattr(_hk_z, "ZEICHEN", {})) == _hk_z.ZUSTAENDE,
            len(set(getattr(_hk_z, "ZEICHEN", {}).values())) == len(_hk_z.ZUSTAENDE),
            all(len(z) == 1 for z in getattr(_hk_z, "ZEICHEN", {"": ""}).values())),
           (True, True, True))

    # Graph-Mailversand (Andreas 19.12.2026, Roadmap C3): energieberatung
    # importierte die Graph-Anmeldung aus dem Kontaktformular von stack-suite,
    # Dienst importierte Dienst. Jetzt liegt sie hier und beide Dienste nehmen
    # sie. Geprüft gegen einen Gegendienst auf 127.0.0.1 mit einem frisch
    # erzeugten Schlüssel: die Assertion muss mit dem Zertifikat prüfbar sein,
    # und keine Fehlermeldung darf Adresse oder Inhalt nennen.
    _graphpost_pruefen()

    # Grundstück aus ungenauen Angaben (Andreas 19.12.2026): Flurstücke aus
    # einer Mail (erfunden: „Flurstücke 412 & 415 in der Flur 7“, Straße, Ort, keine
    # Gemarkung), vertippte Schlüsselwörter und Namen, Gemeinde statt
    # Gemarkung. Nur erfundene Orte und Nummern; Kataster und
    # Gebäudereferenz als Attrappe, die den CQL2-Teil auswertet, den
    # `sitecontext.finden` schickt.
    _finden_pruefen()

    # Bestandsgeometrie, Export, Netz und Luftbild (Andreas 19.12.2026,
    # Roadmap C5): energieberatung importierte bestand_export, netz3d und
    # luftbild aus stack-suite/kubatur, Dienst importierte Dienst. Jetzt
    # liegen sie hier. Ihre fachlichen Prüfungen laufen weiter in den
    # Prüfläufen der Dienste; hier steht, was das Repo selbst zusagt: nur
    # Standardbibliothek und sitecontext, kein Aussehen eines Dienstes.
    _umzug_c5_pruefen()

    print("\n" + "=" * 62)
    if FEHLER:
        print(f"{len(FEHLER)} Pruefung(en) gescheitert: " + ", ".join(FEHLER))
        return 1
    print(f"Alle {GEZAEHLT[0]} Pruefungen bestanden.")
    return 0


def _cql_passt(filter_text: str, p: dict) -> bool:
    """Der CQL2-Teil, den adresse.py und finden.py schicken: AND, OR in Klammern, =, LIKE, IS NULL."""
    def teilen(t: str, wort: str) -> list[str]:
        teile, tiefe, start, i = [], 0, 0, 0
        while i < len(t):
            c = t[i]
            if c == "'":
                i = t.index("'", i + 1)
                while t[i + 1:i + 2] == "'":
                    i = t.index("'", i + 2)
            elif c == "(":
                tiefe += 1
            elif c == ")":
                tiefe -= 1
            elif tiefe == 0 and t.startswith(f" {wort} ", i):
                teile.append(t[start:i])
                start = i + len(wort) + 2
                i = start - 1
            i += 1
        return teile + [t[start:]]

    def eins(t: str) -> bool:
        t = t.strip()
        if t.startswith("(") and t.endswith(")"):
            return any(eins(x) for x in teilen(t[1:-1], "OR"))
        m = re.fullmatch(r"(\w+) IS NULL", t)
        if m:
            return p.get(m.group(1)) in (None, "")
        m = re.fullmatch(r"(\w+) (=|LIKE) '(.*)'", t, re.S)
        feld, op, wert = m.group(1), m.group(2), m.group(3).replace("''", "'")
        ist = "" if p.get(feld) is None else str(p.get(feld))
        if op == "=":
            return ist == wert
        return re.fullmatch(re.escape(wert).replace("%", ".*"), ist, re.S) is not None

    return all(eins(x) for x in teilen(filter_text, "AND"))


def _finden_pruefen() -> None:
    from sitecontext import finden as fi

    print("\n-- Grundstück aus ungenauen Angaben (sitecontext.finden)")

    def flst(gem, schl, flur, zae, nen, gmd, lage, x0):
        p = {"gemarkung": gem, "gemaschl": schl, "flur": flur, "flstnrzae": zae, "flaeche": 500.0,
             "lagebeztxt": lage, "tntxt": "Wohnbau", "gemeinde": gmd, "gmdschl": "05999000",
             "objid": f"DENW-{schl}-{zae}-{nen}", "aktualit": "2026-08-01"}
        if nen:
            p["flstnrnen"] = nen
        return {"type": "Feature", "properties": p, "geometry": {
            "type": "Polygon", "coordinates": [[[x0, 0], [x0 + 20, 0], [x0 + 20, 20], [x0, 20], [x0, 0]]]}}

    kataster = [
        flst("Nordhausen", "059101", "007", "412", None, "Beispielstadt", "Am Hang", 0),
        flst("Nordhausen", "059101", "007", "415", None, "Beispielstadt", "Am Hang", 20),
        flst("Nordhausen", "059101", "003", "12", "4", "Beispielstadt", "Am Hang", 100),
        flst("Südfeld", "059102", "7", "412", None, "Beispielstadt", "Talweg", 200),
        flst("Nordhausen", "059201", "007", "412", None, "Andersdorf", "Feldweg", 300),
        flst("Nordhausen", "059201", "007", "415", None, "Andersdorf", "Feldweg", 320),
    ]

    def adr(strasse, hnr, gmd, x):
        return {"type": "Feature", "geometry": {"type": "Point", "coordinates": [x, 10.0]},
                "properties": {"str": strasse, "hnr": hnr, "gmd": gmd, "kreis": "Beispielkreis",
                               "datum": "2026-08-01"}}

    gebref = [adr("Musterstraße", "5", "Beispielstadt", 10.0), adr("Musterweg", "5", "Beispielstadt", 30.0),
              adr("Mühlenweg", "5", "Beispielstadt", 50.0)]
    gefragt: list[str] = []

    def attrappe(url, *a, **k):
        q = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
        filt, grenze = q["filter"][0], int(q["limit"][0])
        gefragt.append(filt)
        bestand = kataster if url.startswith(ad.LIKA) else gebref
        treffer = [f for f in bestand if _cql_passt(filt, f["properties"])]
        return json.dumps({"type": "FeatureCollection", "numberMatched": len(treffer),
                           "numberReturned": min(len(treffer), grenze),
                           "features": treffer[:grenze]}).encode()

    def ohne_treffer(_):
        raise ad.AdressFehler("Keine amtliche Adresse gefunden.")

    def gefunden(text, **k):
        e = fi.finden(text, **k)
        return [e["flurstueck"]["kennungen"], e["flurstueck"]["gemarkungsschluessel"]]

    def auswahl(text, **k):
        try:
            fi.finden(text, **k)
            return None
        except ad.AdressFehler as f:
            return [x["eingabe"] for x in getattr(f, "kandidaten", [])]

    def meldung(text, **k):
        try:
            fi.finden(text, **k)
            return ""
        except ad.AdressFehler as f:
            return str(f)

    vorher = ad._holen
    ad._holen = attrappe
    try:
        pruefe("Finden: Testattrappe versteht OR, LIKE und IS NULL",
               [_cql_passt("(a = 'x' OR b LIKE 'Y%') AND c IS NULL", {"b": "Yz"}),
                _cql_passt("a = 'it''s'", {"a": "it's"}), _cql_passt("a LIKE 'N%'", {"a": "Süd"})],
               [True, True, False])
        pruefe("Finden: liest Flurstücke aus Mail-Text (Liste, Flur, Straße, PLZ, Ort)",
               {k: v for k, v in fi.lesen("Das Grundstück (Flurstücke 412 und 415 in der Flur 7) "
                                          "befindet sich in der Straße Am Hang in 12345 Beispielstadt.").items()
                if k in ("flur", "nummern", "plz", "ort", "strasse")},
               {"flur": "007", "nummern": [("412", None), ("415", None)], "plz": "12345",
                "ort": "Beispielstadt", "strasse": "Am Hang"})
        pruefe("Finden: Schlüsselwörter vertippt und abgekürzt",
               [{k: v for k, v in fi.lesen(t).items() if k in ("gemarkung", "flur", "nummern")}
                for t in ("gemakung nordhausn fulr 3 flurstük 12/4", "Gmk. Nordhausen Fl. 3 Flst. 12, 13 u. 14/2")],
               [{"gemarkung": "nordhausn", "flur": "003", "nummern": [("12", "4")]},
                {"gemarkung": "Nordhausen", "flur": "003", "nummern": [("12", None), ("13", None), ("14", "2")]}])
        pruefe("Finden: Flurstückskennzeichen mit Trennzeichen",
               {k: v for k, v in fi.lesen("059101-003-00012/0004").items() if k in ("gemarkung", "flur", "nummern")},
               {"gemarkung": "059101", "flur": "003", "nummern": [("12", "4")]})
        pruefe("Finden: Adressen bleiben Adressen, auch Flurstraße und Fuhr",
               [fi.lesen(t)["nummern"] for t in ("Flurstraße 5, Beispielstadt", "Fuhr 5, Beispielstadt",
                                                 "Musterweg 5 Beispielstadt")],
               [[], [], []])
        pruefe("Finden: Adresse ohne Komma wird zerlegt",
               [fi.lesen("Musterweg 5a Beispielstadt")[k] for k in ("strasse", "hausnummer", "zusatz", "ort")],
               ["Musterweg", "5", "a", "Beispielstadt"])

        pruefe("Finden: ohne Gemarkung, über Ort und Flur (Mail-Fall)",
               gefunden("Am Hang, 12345 Beispielstadt, Flur 7, Flurstücke 412 & 415"),
               [["412", "415"], "059101"])
        pruefe("Finden: Gemarkung vertippt, eindeutig -> übernommen und gesagt",
               [gefunden("Gemakung Südfelt Fulr 7 Flurstük 412"),
                "'Südfelt' als 'Südfeld'" in fi.finden("Gemakung Südfelt Fulr 7 Flurstük 412")["suche"]["auswahl"]],
               [[["412"], "059102"], True])
        pruefe("Finden: Gemarkung vertippt, zweimal vorhanden -> Auswahl",
               sorted(auswahl("Gemarkung Nordhausn, Flur 7, Flurstück 412") or []),
               ["Gemarkung 059101, Flur 007, Flurstück 412", "Gemarkung 059201, Flur 007, Flurstück 412"])
        pruefe("Finden: jede Auswahl führt genau zu einem",
               [gefunden(k) for k in sorted(auswahl("Gemarkung Nordhausn, Flur 7, Flurstück 412") or [])],
               [[["412"], "059101"], [["412"], "059201"]])
        _gem = fi.finden("Gemarkung Beispielstadt, Flur 7, Flurstück 412 und 415")
        pruefe("Finden: Gemeinde statt Gemarkung -> die Gemarkung, die beide Nummern hat",
               [_gem["flurstueck"]["gemarkungsschluessel"], "ist die Gemeinde" in _gem["suche"]["auswahl"],
                "Gelesen:" in _gem["adresse"]["vorbehalt"]],
               ["059101", True, True])
        pruefe("Finden: Gemeinde statt Gemarkung, eine Nummer in zwei Gemarkungen -> Auswahl",
               sorted(auswahl("Gemarkung Beispielstadt, Flur 7, Flurstück 412") or []),
               ["Gemarkung 059101, Flur 007, Flurstück 412", "Gemarkung 059102, Flur 7, Flurstück 412"])
        pruefe("Finden: die Lage entscheidet zwischen zwei Gemarkungen",
               gefunden("Am Hang, Beispielstadt, Flur 7, Flurstück 412"), [["412"], "059101"])
        pruefe("Finden: nur Flur und Nummer -> Auswahl und Bitte um den Ort",
               [len(auswahl("Flur 7 Flurstück 412") or []),
                "Gemeinde bzw. Gemarkung dazuschreiben" in meldung("Flur 7 Flurstück 412")],
               [3, True])
        pruefe("Finden: ohne Nenner, aber es gibt nur 12/4 -> als Auswahl",
               ["12/4" in meldung("Beispielstadt, Flur 3, Flurstück 12"),
                auswahl("Beispielstadt, Flur 3, Flurstück 12")],
               [True, ["Gemarkung 059101, Flur 003, Flurstück 12/4"]])
        pruefe("Finden: Nummer ohne jeden Ort -> Rat statt Suche",
               "fehlt, wo sie liegt" in meldung("Flurstück 412"), True)
        _nichts = meldung("Beispielstadt, Flur 9, Flurstück 1")
        pruefe("Finden: nicht im Kataster -> nicht gefunden, nie „gibt es nicht“",
               [bool(re.search(r"(?i)gibt es nicht|existiert nicht", _nichts)), "nichts gefunden" in _nichts],
               [False, True])
        _vorher_n = len(gefragt)
        e = fi.finden("Gemarkung 059101, Flur 7, Flurstück 412")
        pruefe("Finden: die genaue Form geht den bisherigen Weg, ohne Lesart",
               [e["flurstueck"]["kennung"], "suche" in e, len(gefragt) - _vorher_n], ["412", False, 1])
        pruefe("Finden: mehrere Flurstücke -> Umring und Summe der Flächen",
               [fi.finden("Gemarkung 059101 Flur 7 Flurstücke 412, 415")["flurstueck"]["flaeche_amtlich_m2"],
                fi.finden("Gemarkung 059101 Flur 7 Flurstücke 412, 415")["features"][0]["properties"]["herkunft"]],
               [1000.0, "abgeleitet"])

        gesehen: list[str] = []

        def suchen_merkt(text):
            gesehen.append(text)
            raise ad.AdressFehler("Keine amtliche Adresse gefunden.")
        pruefe("Finden: Straße vertippt -> Vorschläge, nicht übernommen",
               (auswahl("Musterstrase 5, Beispielstadt", suchen=ohne_treffer) or [])[:1],
               ["Musterstraße 5, Beispielstadt"])
        auswahl("Musterstrase 5 Beispielstadt", suchen=suchen_merkt)
        pruefe("Finden: Adresse ohne Komma geht in genauer Form an die Adresssuche",
               gesehen, ["Musterstrase 5, Beispielstadt"])
        pruefe("Finden: Straße ohne Hausnummer -> Hinweis auf Flur und Flurstück",
               "ohne Hausnummer" in meldung("Am Hang, Beispielstadt", suchen=ohne_treffer), True)
        from sitecontext.netzfehler import NichtErreichbar

        def kein_netz(url, *a, **k):
            raise NichtErreichbar("Kein Zugriff")
        ad._holen = kein_netz
        pruefe("Finden: Dienst weg bei den Vorschlägen -> die eigentliche Meldung bleibt",
               meldung("Musterstrase 5, Beispielstadt", suchen=ohne_treffer), "Keine amtliche Adresse gefunden.")
    finally:
        ad._holen = vorher


def _graphpost_pruefen() -> None:
    import base64
    import hashlib
    import shutil
    import subprocess
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from sitecontext import graphpost as gp

    print("\n-- Graph-Mailversand (sitecontext.graphpost)")
    if not shutil.which("openssl"):
        pruefe("Graph: openssl vorhanden", False, True)
        return

    def b64d(s: str) -> bytes:
        return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))

    gesehen = {"token": [], "mail": [], "code": 202}

    class Gegendienst(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            roh = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            if self.path.endswith("/oauth2/v2.0/token"):
                gesehen["token"].append(urllib.parse.parse_qs(roh.decode()))
                antwort, code = json.dumps({"access_token": "T1", "expires_in": 3600}).encode(), 200
            else:
                gesehen["mail"].append((self.path, self.headers.get("Authorization"), json.loads(roh)))
                antwort, code = b"", gesehen["code"]
            self.send_response(code)
            self.send_header("Content-Length", str(len(antwort)))
            self.end_headers()
            self.wfile.write(antwort)

        def log_message(self, *a):
            pass

    with tempfile.TemporaryDirectory() as t:
        T = Path(t)
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout",
                        str(T / "k.pem"), "-out", str(T / "c.pem"), "-days", "1", "-subj", "/CN=pruef"],
                       capture_output=True, check=True)
        srv = HTTPServer(("127.0.0.1", 0), Gegendienst)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        u = f"http://127.0.0.1:{srv.server_port}"
        (T / "mail.yaml").write_text(
            f"tenant: t-1\nclient_id: c-1\nabsender: absender@example.org\n"
            f"schluessel: {T / 'k.pem'}\nzertifikat: {T / 'c.pem'}\n"
            f"anmeldung: {u}\ngraph: {u}\n", encoding="utf-8")
        try:
            e, grund = gp.lade(T / "mail.yaml")
            pruefe("Graph: Einrichtung gelesen", grund, "eingerichtet")
            _, g2 = gp.lade(T / "mail.yaml", pflicht=gp.PFLICHT + ("empfaenger",))
            pruefe("Graph: zusätzliches Pflichtfeld des Dienstes", g2, "es fehlt: empfaenger")
            (T / "fremd.yaml").write_text((T / "mail.yaml").read_text().replace(
                f"graph: {u}", "graph: http://graph.example.org"), encoding="utf-8")
            pruefe("Graph: Klartext nur zum eigenen Rechner", gp.lade(T / "fremd.yaml")[1], "graph muss https sein")
            pruefe("Graph: fehlende Datei nennt nur den Namen", gp.lade(T / "fehlt.yaml")[1], "fehlt.yaml fehlt")

            v = gp.Versand(e)
            geheim = "https://dienst.example.org/anmelden/GEHEIMER-LINK"
            v.sende(gp.textnachricht("empfaenger@example.org", "Betreff", geheim))
            v.sende(gp.textnachricht("empfaenger@example.org", "Betreff", "zwei", antwort_an="x@example.org"))
            pruefe("Graph: ein Token für zwei Mails", len(gesehen["token"]), 1)
            pfad, kopf, koerper = gesehen["mail"][0]
            pruefe("Graph: sendMail im Absenderpostfach",
                   (pfad, kopf), ("/v1.0/users/absender%40example.org/sendMail", "Bearer T1"))
            pruefe("Graph: Text, ein Empfänger, nicht in Gesendet",
                   (koerper["message"]["body"], koerper["message"]["toRecipients"],
                    koerper["saveToSentItems"], "replyTo" in koerper["message"]),
                   ({"contentType": "Text", "content": geheim},
                    [{"emailAddress": {"address": "empfaenger@example.org"}}], False, False))
            pruefe("Graph: Antwortadresse nur, wenn gesetzt",
                   gesehen["mail"][1][2]["message"].get("replyTo"),
                   [{"emailAddress": {"address": "x@example.org"}}])

            # Die Assertion: Kopf, Inhalt und eine PSS-Signatur, die openssl
            # mit dem Zertifikat bestätigt.
            a = gesehen["token"][0]["client_assertion"][0]
            k_, i_, s_ = a.split(".")
            kopf_j, inhalt_j = json.loads(b64d(k_)), json.loads(b64d(i_))
            der = gp.zertifikat_der((T / "c.pem").read_text())
            pruefe("Graph: Assertion PS256 mit x5t#S256",
                   (kopf_j["alg"], kopf_j["x5t#S256"]),
                   ("PS256", base64.urlsafe_b64encode(hashlib.sha256(der).digest()).rstrip(b"=").decode()))
            pruefe("Graph: aud, iss, sub, höchstens 10 Minuten",
                   (inhalt_j["aud"], inhalt_j["iss"], inhalt_j["sub"], 0 < inhalt_j["exp"] - inhalt_j["nbf"] <= 600),
                   (f"{u}/t-1/oauth2/v2.0/token", "c-1", "c-1", True))
            (T / "sig").write_bytes(b64d(s_))
            (T / "daten").write_bytes(f"{k_}.{i_}".encode())
            pub = subprocess.run(["openssl", "x509", "-in", str(T / "c.pem"), "-pubkey", "-noout"],
                                 capture_output=True, check=True).stdout
            (T / "pub.pem").write_bytes(pub)
            ok = subprocess.run(["openssl", "dgst", "-sha256", "-verify", str(T / "pub.pem"),
                                 "-sigopt", "rsa_padding_mode:pss", "-sigopt", "rsa_pss_saltlen:32",
                                 "-signature", str(T / "sig"), str(T / "daten")], capture_output=True)
            pruefe("Graph: Signatur mit dem Zertifikat prüfbar", ok.returncode, 0)

            gesehen["code"] = 403
            try:
                v.sende(gp.textnachricht("empfaenger@example.org", "Betreff", geheim))
                meldung = "kein Fehler"
            except gp.GraphFehler as f:
                meldung = str(f)
            pruefe("Graph: Ablehnung nennt nur den Code", meldung, "Versand abgelehnt (403)")
        finally:
            srv.shutdown()
        try:
            gp.Versand(dict(e, graph="http://127.0.0.1:9")).sende(
                gp.textnachricht("empfaenger@example.org", "B", "GEHEIM"))
            meldung = "kein Fehler"
        except gp.GraphFehler as f:
            meldung = str(f)
        pruefe("Graph: nicht erreichbar, ohne URL und Inhalt", meldung, "Dienst nicht erreichbar")

    # Allgemein halten (Andreas 19.12.2026: site-context soll öffentlich
    # werden können): kein Postfach, keine Domain des Betreibers, kein
    # Verweis auf Infra-Pfade im Modul.
    text = Path(gp.__file__).read_text(encoding="utf-8")
    pruefe("Graph: Modul nennt kein Postfach und keine Infra",
           re.findall(r"firn\.build|org/infra|[\w.-]+@(?!example\.org)[\w-]+\.[a-z]{2,}", text), [])



def _stdlib_39() -> set:
    """Namen der Standardbibliothek ohne sys.stdlib_module_names (Python 3.9)."""
    import pkgutil
    import sys as _sys
    import sysconfig
    stdlib = Path(sysconfig.get_paths()["stdlib"]).resolve()
    namen = set(_sys.builtin_module_names)
    for m in pkgutil.iter_modules([str(stdlib), str(stdlib / "lib-dynload")]):
        namen.add(m.name)
    return namen


def _umzug_c5_pruefen() -> None:
    import ast
    import sys as _sys
    from sitecontext import bestand_export as bx, netz3d as n3, luftbild as lb  # noqa: F401

    print("\n-- Bestand, Netz und Luftbild (Umzug aus stack-suite, C5)")
    # sys.stdlib_module_names gibt es erst ab 3.10; stack-suite prüft auch
    # mit 3.9 (Vorfall 20.12.2026: dort galt jedes Modul als fremd).
    std = set(getattr(_sys, "stdlib_module_names", ())) or _stdlib_39()
    fremd = {}
    for name in ("bestand_export", "netz3d", "luftbild"):
        baum = ast.parse((Path(__file__).resolve().parent / "sitecontext" / f"{name}.py").read_text(encoding="utf-8"))
        for k in ast.walk(baum):
            mods = ([a.name for a in k.names] if isinstance(k, ast.Import)
                    else [k.module or ""] if isinstance(k, ast.ImportFrom) and not k.level else [])
            for m in mods:
                kopf = m.split(".")[0]
                if kopf not in std and kopf not in ("sitecontext", "__future__"):
                    fremd.setdefault(name, []).append(m)
    pruefe("C5: bestand_export, netz3d, luftbild importieren nur Standardbibliothek und sitecontext", fremd, {})
    import inspect
    sig = inspect.signature(bx.masseblatt)
    pruefe("C5: Maßblatt nimmt Aussehen und Wortmarke vom Dienst (css, marke)",
           ("css" in sig.parameters, "marke" in sig.parameters,
            "css" in inspect.signature(bx.paket).parameters), (True, True, True))
    pruefe("C5: ohne Vorgabe trägt das Maßblatt keine Marke eines Dienstes",
           any(w in bx.CSS_NEUTRAL + inspect.getsource(bx) for w in ("Firn Stack", "import stil")),
           False)

if __name__ == "__main__":
    sys.exit(main())
