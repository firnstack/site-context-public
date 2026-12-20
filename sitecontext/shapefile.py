"""Shapefile lesen — nur Standardbibliothek, punktgenau, ohne alles zu laden.

Die amtlichen Bodenrichtwerte kommen als Shapefile: für NRW rund 220 MB
gepackt. Wer daraus einen einzigen Wert für ein Grundstück braucht, will weder
GDAL installieren noch eine Gigabyte-Datei in den Speicher holen.

Deshalb liest dieses Modul sequenziell und verwirft früh: jeder Datensatz im
`.shp` trägt seine eigene Bounding Box vor den Stützpunkten. Liegt der gesuchte
Punkt nicht darin, werden die Stützpunkte übersprungen, ohne sie zu entpacken.
Erst die wenigen Kandidaten werden wirklich ausgewertet, und nur für den Treffer
wird der zugehörige Attributsatz aus dem `.dbf` geholt.

Unterstützt sind die Typen, die hier vorkommen: Polygon (5), PolygonZ (15),
PolygonM (25), Punkt (1). Alles andere bricht mit einer Ansage ab statt still
ein falsches Ergebnis zu liefern — dieselbe Regel wie im GeoTIFF-Leser.

Formatgrundlage: ESRI Shapefile Technical Description (Juli 1998), dBASE III+.
"""
from __future__ import annotations

import struct
from pathlib import Path
from typing import BinaryIO, Iterator

POLYGONTYPEN = {5: "Polygon", 15: "PolygonZ", 25: "PolygonM"}
PUNKTTYPEN = {1: "Point", 11: "PointZ", 21: "PointM"}


class ShapefileFehler(Exception):
    """Kein brauchbares Shapefile — mit Begründung, was erwartet wurde."""


# ----------------------------------------------------------------- Geometrie

def _kopf(fh: BinaryIO) -> dict:
    roh = fh.read(100)
    if len(roh) < 100:
        raise ShapefileFehler("Datei kürzer als der 100-Byte-Kopf — kein Shapefile.")
    code, = struct.unpack(">i", roh[0:4])
    if code != 9994:
        raise ShapefileFehler(f"Dateikennung {code} statt 9994 — das ist kein .shp.")
    laenge_worte, = struct.unpack(">i", roh[24:28])
    version, typ = struct.unpack("<ii", roh[28:36])
    if version != 1000:
        raise ShapefileFehler(f"Shapefile-Version {version}, erwartet 1000.")
    xmin, ymin, xmax, ymax = struct.unpack("<4d", roh[36:68])
    return {"typ": typ, "bytes": laenge_worte * 2,
            "bbox": (xmin, ymin, xmax, ymax)}


def _ringe_lesen(inhalt: bytes) -> list[list[tuple[float, float]]]:
    """Stützpunkte eines Polygon-Datensatzes, ab Byte 0 des Inhalts."""
    teile, punkte = struct.unpack("<ii", inhalt[36:44])
    grenzen = list(struct.unpack(f"<{teile}i", inhalt[44:44 + 4 * teile]))
    ab = 44 + 4 * teile
    xy = struct.unpack(f"<{2 * punkte}d", inhalt[ab:ab + 16 * punkte])
    grenzen.append(punkte)
    ringe = []
    for i in range(teile):
        a, b = grenzen[i], grenzen[i + 1]
        ringe.append([(xy[2 * j], xy[2 * j + 1]) for j in range(a, b)])
    return ringe


def _im_ring(punkt: tuple[float, float], ring: list[tuple[float, float]]) -> bool:
    """Strahlensatz-Test. Kanten, die den Punkt genau treffen, zählen als innen."""
    x, y = punkt
    drin = False
    n = len(ring)
    for i in range(n):
        x1, y1 = ring[i]
        x2, y2 = ring[(i + 1) % n]
        if (y1 > y) != (y2 > y):
            schnitt = x1 + (y - y1) * (x2 - x1) / (y2 - y1)
            if schnitt > x:
                drin = not drin
    return drin


def im_polygon(punkt: tuple[float, float], ringe: list[list[tuple[float, float]]]) -> bool:
    """Gerade-ungerade über alle Ringe — damit sind Löcher richtig behandelt."""
    treffer = 0
    for ring in ringe:
        if _im_ring(punkt, ring):
            treffer += 1
    return treffer % 2 == 1


def suche(shp: Path | BinaryIO, punkt: tuple[float, float],
          hoechstens: int = 0) -> list[dict]:
    """Alle Datensätze, deren Fläche den Punkt enthält. Index ist 0-basiert.

    `hoechstens` bricht nach n Treffern ab (0 = alle). Für Bodenrichtwertzonen
    ist ein Treffer der Normalfall; überlappende Zonen gibt es aber, deshalb
    wird nicht stillschweigend der erste genommen.
    """
    fh = shp.open("rb") if isinstance(shp, Path) else shp
    schliessen = isinstance(shp, Path)
    try:
        kopf = _kopf(fh)
        if kopf["typ"] not in POLYGONTYPEN:
            raise ShapefileFehler(
                f"Shape-Typ {kopf['typ']} ({PUNKTTYPEN.get(kopf['typ'], 'unbekannt')}) — "
                f"dieser Leser sucht in Flächen. Erwartet: "
                + ", ".join(f"{k} ({v})" for k, v in POLYGONTYPEN.items()))
        x, y = punkt
        xmin, ymin, xmax, ymax = kopf["bbox"]
        if not (xmin <= x <= xmax and ymin <= y <= ymax):
            return []
        treffer: list[dict] = []
        index = -1
        while True:
            satzkopf = fh.read(8)
            if len(satzkopf) < 8:
                break
            index += 1
            _, laenge_worte = struct.unpack(">ii", satzkopf)
            inhalt = fh.read(laenge_worte * 2)
            if len(inhalt) < 44:
                continue
            typ, = struct.unpack("<i", inhalt[0:4])
            if typ == 0:               # Nulldatensatz, zulässig
                continue
            bx1, by1, bx2, by2 = struct.unpack("<4d", inhalt[4:36])
            if not (bx1 <= x <= bx2 and by1 <= y <= by2):
                continue               # früh verworfen, ohne Stützpunkte
            if im_polygon(punkt, _ringe_lesen(inhalt)):
                treffer.append({"index": index, "bbox": (bx1, by1, bx2, by2)})
                if hoechstens and len(treffer) >= hoechstens:
                    break
        return treffer
    finally:
        if schliessen:
            fh.close()


# ---------------------------------------------------------------- Attribute

def dbf_felder(fh: BinaryIO, cpg: Path | None = None) -> dict:
    """Kopf und Feldliste einer dBASE-Datei.

    Die Kodierung steht im Zweifel **nicht** im dBASE-Kopf, sondern in einer
    `.cpg`-Datei daneben — so gibt die amtliche BORIS-Abgabe ihre UTF-8-Kodierung
    an. Wer nur den Sprachtreiber-Byte liest, macht aus „Köln" ein „KÃ¶ln" und
    merkt es erst, wenn es jemand vorgelesen bekommt.
    """
    roh = fh.read(32)
    if len(roh) < 32:
        raise ShapefileFehler("Datei kürzer als der 32-Byte-dBASE-Kopf — kein .dbf.")
    saetze, kopflaenge, satzlaenge = struct.unpack("<IHH", roh[4:12])
    sprachtreiber = roh[29]
    felder = []
    while True:
        f = fh.read(32)
        if not f or f[0:1] in (b"\r", b"\x00"):
            break
        name = f[0:11].split(b"\x00")[0].decode("ascii", "replace")
        felder.append({"name": name, "typ": f[11:12].decode("ascii", "replace"),
                       "laenge": f[16], "nachkomma": f[17]})
    kodierung, woher = _kodierung(sprachtreiber, cpg)
    return {"saetze": saetze, "kopflaenge": kopflaenge, "satzlaenge": satzlaenge,
            "felder": felder, "kodierung": kodierung, "kodierung_quelle": woher}


# Schreibweisen, die in .cpg-Dateien vorkommen, auf Python-Namen abgebildet.
CPG_NAMEN = {"utf-8": "utf-8", "utf8": "utf-8", "utf_8": "utf-8",
             "iso-8859-1": "latin-1", "iso8859-1": "latin-1", "latin1": "latin-1",
             "ansi": "cp1252", "windows-1252": "cp1252", "cp1252": "cp1252",
             "1252": "cp1252", "65001": "utf-8", "850": "cp850", "cp850": "cp850"}


def _kodierung(sprachtreiber: int, cpg: Path | None) -> tuple[str, str]:
    if cpg is not None and cpg.exists():
        roh = cpg.read_text(errors="replace").strip().lower()
        name = CPG_NAMEN.get(roh)
        if name:
            return name, f"{cpg.name} ({roh})"
        try:                                   # unbekannt, aber Python kennt es?
            "x".encode(roh)
            return roh, f"{cpg.name} ({roh})"
        except LookupError:
            pass
    # 0x57/0x58/0x59 usw. sind Windows-Codepages; ohne .cpg bleibt es eine Annahme.
    if sprachtreiber in (0x03, 0x57):
        return "cp1252", "dBASE-Sprachtreiber"
    if sprachtreiber == 0x00:
        return "utf-8", "keine Angabe — utf-8 angenommen"
    return "cp850", "dBASE-Sprachtreiber"


def dbf_satz(dbf: Path | BinaryIO, index: int, kopf: dict | None = None) -> dict:
    """Einen Attributsatz nach Index lesen — ohne die Datei durchzugehen."""
    fh = dbf.open("rb") if isinstance(dbf, Path) else dbf
    schliessen = isinstance(dbf, Path)
    try:
        if kopf is None:
            fh.seek(0)
            kopf = dbf_felder(fh, dbf.with_suffix(".cpg") if isinstance(dbf, Path) else None)
        if index >= kopf["saetze"]:
            raise ShapefileFehler(
                f"Datensatz {index} angefragt, die .dbf hat {kopf['saetze']} — "
                f"passen .shp und .dbf zusammen?")
        fh.seek(kopf["kopflaenge"] + index * kopf["satzlaenge"])
        roh = fh.read(kopf["satzlaenge"])
        raus, ab = {}, 1                       # Byte 0: Löschmarke
        for f in kopf["felder"]:
            text = roh[ab:ab + f["laenge"]].decode(kopf["kodierung"], "replace").strip()
            ab += f["laenge"]
            raus[f["name"]] = _wandeln(text, f["typ"])
        return raus
    finally:
        if schliessen:
            fh.close()


def _wandeln(text: str, typ: str):
    if text == "":
        return None
    if typ in ("N", "F"):
        try:
            return int(text) if "." not in text and "," not in text else float(
                text.replace(",", "."))
        except ValueError:
            return text
    if typ == "L":
        return text.upper() in ("T", "Y", "1")
    if typ == "D" and len(text) == 8:
        return f"{text[0:4]}-{text[4:6]}-{text[6:8]}"
    return text


def punkt_abfragen(shp: Path, punkt: tuple[float, float]) -> list[dict]:
    """Treffer samt Attributen. Erwartet .shp und .dbf mit gleichem Stamm."""
    dbf = shp.with_suffix(".dbf")
    if not dbf.exists():
        nachbarn = sorted(p.name for p in shp.parent.glob("*.shp")
                          if p.with_suffix(".dbf").exists())
        hinweis = ("\n  Vollstaendig liegen hier: " + ", ".join(nachbarn)
                   if nachbarn else "")
        if not shp.exists():
            raise ShapefileFehler(
                f"{shp.name} gibt es nicht.{hinweis}\n  Das amtliche Archiv packt die "
                f"Datei unter ihrem eigenen Namen aus — der steht in der Ausgabe von "
                f"holen.py in der Zeile 'entpackt: …'.")
        raise ShapefileFehler(
            f"{dbf.name} fehlt — ohne Attributdatei gibt es nur Geometrie.{hinweis}")
    treffer = suche(shp, punkt)
    if not treffer:
        return []
    with dbf.open("rb") as fh:
        kopf = dbf_felder(fh, shp.with_suffix(".cpg"))
        for t in treffer:
            t["attribute"] = dbf_satz(fh, t["index"], kopf)
    return treffer
