"""GeoTIFF lesen — so viel, wie ein Höhenmodell braucht, und keine Zeile mehr.

Geobasis NRW liefert das DGM1 seit 2024 nur noch als GeoTIFF; die frühere
XYZ-Variante gibt es nicht mehr. Ohne Höhenmodell nähert das Kontextmodell die
Geländehöhe aus den umliegenden LoD2-Firsthöhen — brauchbar, aber eine Näherung
an einer Stelle, an der später eine Gebäudehöhe über einem Bezugspunkt
gemessen wird.

Bewusst kein GDAL: Das wäre eine schwere Abhängigkeit für einen Dateityp, von
dem wir eine einzige Ausprägung brauchen. Unterstützt wird deshalb genau das,
was die amtlichen Kacheln enthalten, und alles andere bricht mit einer Ansage
ab statt mit einer falschen Zahl:

* unkomprimiert, **LZW** oder Deflate
* 32-Bit-Gleitkomma, ein Kanal (SampleFormat 3, BitsPerSample 32)
* streifen- oder kachelweise organisiert
* Predictor 1 (keiner) — der Gleitkomma-Predictor 3 wird erkannt und abgelehnt

Georeferenziert wird über ModelTiepoint und ModelPixelScale; das reicht für
achsparallele Rasterdaten, und etwas anderes liefert das DGM1 nicht.

Nur Standardbibliothek (zlib für Deflate ist Teil davon). Apache-2.0.
"""
from __future__ import annotations

import struct
import zlib
from pathlib import Path

# TIFF-Tags, die hier gebraucht werden
BREITE, HOEHE, BITS, KOMPRESSION = 256, 257, 258, 259
STREIFEN_OFFSET, ZEILEN_JE_STREIFEN, STREIFEN_BYTES = 273, 278, 279
KANAELE, PLANAR, PREDICTOR = 277, 284, 317
KACHEL_BREITE, KACHEL_HOEHE, KACHEL_OFFSET, KACHEL_BYTES = 322, 323, 324, 325
SAMPLEFORMAT, PIXELSCALE, TIEPOINT, NODATA = 339, 33550, 33922, 42113

_TYPGROESSE = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 6: 1, 7: 1, 8: 2, 9: 4, 10: 8, 11: 4, 12: 8}
_TYPCODE = {1: "B", 2: "c", 3: "H", 4: "I", 6: "b", 8: "h", 9: "i", 11: "f", 12: "d"}


def _lzw(daten: bytes) -> bytes:
    """TIFF-Variante von LZW: MSB-first, Codebreite 9 bis 12, Early Change.

    Die Tücke steckt im 'Early Change': Die Codebreite wächst schon **ein**
    Code vor dem rechnerischen Überlauf. Wer das übersieht, liest die ersten
    paar hundert Pixel richtig und danach Rauschen — der Fehler sieht wie ein
    kaputtes Bild aus, nicht wie ein Programmierfehler.
    """
    CLEAR, EOI = 256, 257
    raus = bytearray()
    tabelle: list[bytes] = []
    breite = 9
    naechster = 258
    vorher: bytes | None = None
    bitpos = 0
    gesamtbits = len(daten) * 8

    def code_lesen() -> int:
        nonlocal bitpos
        wert = 0
        for _ in range(breite):
            byte = daten[bitpos >> 3]
            wert = (wert << 1) | ((byte >> (7 - (bitpos & 7))) & 1)
            bitpos += 1
        return wert

    def zuruecksetzen() -> None:
        nonlocal tabelle, breite, naechster, vorher
        tabelle = [bytes([i]) for i in range(256)] + [b"", b""]
        breite, naechster, vorher = 9, 258, None

    zuruecksetzen()
    while bitpos + breite <= gesamtbits:
        code = code_lesen()
        if code == EOI:
            break
        if code == CLEAR:
            zuruecksetzen()
            continue
        if code < len(tabelle) and (code < 256 or tabelle[code]):
            eintrag = tabelle[code]
        elif vorher is not None:
            eintrag = vorher + vorher[:1]
        else:
            raise ValueError("LZW-Strom beginnt mit einem unbekannten Code")
        raus += eintrag
        if vorher is not None:
            tabelle.append(vorher + eintrag[:1])
            naechster += 1
            if naechster + 1 >= (1 << breite) and breite < 12:
                breite += 1
        vorher = eintrag
    return bytes(raus)


def _entpacken(rohdaten: bytes, kompression: int) -> bytes:
    if kompression == 1:
        return rohdaten
    if kompression == 5:
        return _lzw(rohdaten)
    if kompression in (8, 32946):
        return zlib.decompress(rohdaten)
    raise SystemExit(f"GeoTIFF-Kompression {kompression} wird nicht unterstuetzt — "
                     f"erwartet 1 (keine), 5 (LZW) oder 8/32946 (Deflate). "
                     f"Umwandeln: gdal_translate -co COMPRESS=LZW <datei> <neu>")


def _eintraege(fh, ordnung: str, offset: int) -> dict:
    fh.seek(offset)
    anzahl = struct.unpack(ordnung + "H", fh.read(2))[0]
    roh = fh.read(anzahl * 12)
    felder = {}
    for i in range(anzahl):
        tag, typ, zahl = struct.unpack(ordnung + "HHI", roh[i * 12:i * 12 + 8])
        rest = roh[i * 12 + 8:i * 12 + 12]
        groesse = _TYPGROESSE.get(typ, 1) * zahl
        if groesse > 4:
            (wo,) = struct.unpack(ordnung + "I", rest)
            merker = fh.tell()
            fh.seek(wo)
            nutzdaten = fh.read(groesse)
            fh.seek(merker)
        else:
            nutzdaten = rest[:groesse]
        if typ in _TYPCODE and typ != 2:
            felder[tag] = list(struct.unpack(ordnung + _TYPCODE[typ] * zahl, nutzdaten))
        elif typ == 2:
            felder[tag] = nutzdaten.split(b"\x00")[0].decode("latin-1")
        else:
            felder[tag] = nutzdaten
    return felder


def lies_raster(pfad: Path) -> dict:
    """Höhenraster mit Georeferenz: Werte, Ursprung, Pixelgröße, NoData."""
    with pfad.open("rb") as fh:
        kopf = fh.read(8)
        if kopf[:2] not in (b"II", b"MM"):
            raise SystemExit(f"{pfad.name}: keine TIFF-Datei")
        ordnung = "<" if kopf[:2] == b"II" else ">"
        magie, erstes_ifd = struct.unpack(ordnung + "HI", kopf[2:8])
        if magie != 42:
            raise SystemExit(f"{pfad.name}: BigTIFF wird nicht unterstuetzt")
        f = _eintraege(fh, ordnung, erstes_ifd)

        breite, hoehe = f[BREITE][0], f[HOEHE][0]
        if f.get(KANAELE, [1])[0] != 1:
            raise SystemExit(f"{pfad.name}: erwartet einen Kanal, gefunden {f[KANAELE][0]}")
        if f.get(BITS, [32])[0] != 32 or f.get(SAMPLEFORMAT, [3])[0] != 3:
            raise SystemExit(f"{pfad.name}: erwartet 32-Bit-Gleitkomma "
                             f"(BitsPerSample 32, SampleFormat 3), gefunden "
                             f"{f.get(BITS)} / {f.get(SAMPLEFORMAT)}")
        if f.get(PREDICTOR, [1])[0] != 1:
            raise SystemExit(f"{pfad.name}: Predictor {f[PREDICTOR][0]} wird nicht "
                             f"unterstuetzt (nur 1 = keiner)")
        kompression = f.get(KOMPRESSION, [1])[0]

        werte = [None] * (breite * hoehe)
        if KACHEL_OFFSET in f:
            kb, kh = f[KACHEL_BREITE][0], f[KACHEL_HOEHE][0]
            je_zeile = (breite + kb - 1) // kb
            for i, (off, laenge) in enumerate(zip(f[KACHEL_OFFSET], f[KACHEL_BYTES])):
                fh.seek(off)
                roh = _entpacken(fh.read(laenge), kompression)
                px = struct.unpack(ordnung + "f" * (len(roh) // 4), roh)
                kx, ky = (i % je_zeile) * kb, (i // je_zeile) * kh
                for zz in range(kh):
                    zeile = ky + zz
                    if zeile >= hoehe:
                        break
                    for ss in range(kb):
                        spalte = kx + ss
                        if spalte < breite:
                            werte[zeile * breite + spalte] = px[zz * kb + ss]
        else:
            zjs = f.get(ZEILEN_JE_STREIFEN, [hoehe])[0]
            pos = 0
            for off, laenge in zip(f[STREIFEN_OFFSET], f[STREIFEN_BYTES]):
                fh.seek(off)
                roh = _entpacken(fh.read(laenge), kompression)
                px = struct.unpack(ordnung + "f" * (len(roh) // 4), roh)
                werte[pos:pos + len(px)] = px
                pos += len(px)
            if pos < breite * hoehe:
                raise SystemExit(f"{pfad.name}: nur {pos} von {breite * hoehe} Pixeln "
                                 f"gelesen — die Datei ist unvollstaendig oder anders "
                                 f"organisiert als erwartet")

    if PIXELSCALE not in f or TIEPOINT not in f:
        raise SystemExit(f"{pfad.name}: keine Georeferenz (ModelPixelScale/ModelTiepoint) — "
                         f"ohne sie laesst sich kein Punkt verorten")
    sx, sy = f[PIXELSCALE][0], f[PIXELSCALE][1]
    tp = f[TIEPOINT]
    nodata = None
    if NODATA in f:
        try:
            nodata = float(f[NODATA])
        except ValueError:
            nodata = None
    return {"breite": breite, "hoehe": hoehe, "werte": werte,
            "ursprung_e": tp[3] - tp[0] * sx, "ursprung_n": tp[4] + tp[1] * sy,
            "pixel_e": sx, "pixel_n": sy, "nodata": nodata,
            "kompression": kompression}


def lies_dgm_geotiff(pfade, mitte: tuple[float, float], umkreis: float,
                     raster: float) -> list[dict]:
    """Wie lies_dgm_xyz, nur aus GeoTIFF-Kacheln — gleiche Ausgabe, gleiches Raster."""
    mx, my = mitte
    punkte: dict[tuple[int, int], float] = {}
    for pfad in ([pfade] if isinstance(pfade, (str, Path)) else pfade):
        r = lies_raster(Path(pfad))
        # Nur die Zeilen und Spalten anfassen, die im Umkreis liegen: eine
        # 1000x1000-Kachel hat eine Million Punkte, gebraucht wird ein Bruchteil.
        s0 = max(0, int((mx - umkreis - r["ursprung_e"]) / r["pixel_e"]))
        s1 = min(r["breite"] - 1, int((mx + umkreis - r["ursprung_e"]) / r["pixel_e"]))
        z0 = max(0, int((r["ursprung_n"] - (my + umkreis)) / r["pixel_n"]))
        z1 = min(r["hoehe"] - 1, int((r["ursprung_n"] - (my - umkreis)) / r["pixel_n"]))
        for zeile in range(z0, z1 + 1):
            n = r["ursprung_n"] - (zeile + 0.5) * r["pixel_n"]
            basis = zeile * r["breite"]
            for spalte in range(s0, s1 + 1):
                z = r["werte"][basis + spalte]
                if z is None or (r["nodata"] is not None and abs(z - r["nodata"]) < 1e-6):
                    continue
                e = r["ursprung_e"] + (spalte + 0.5) * r["pixel_e"]
                schluessel = (int((e - mx) // raster), int((n - my) // raster))
                punkte.setdefault(schluessel, z)
    return [{"x": round(kx * raster, 1), "y": round(ky * raster, 1), "z": round(z, 2)}
            for (kx, ky), z in sorted(punkte.items())]
