#!/usr/bin/env python3
"""Kontextmodell für die Kubatur-Studie: Nachbarbebauung, Gelände, Flurstück.

Liest öffentliche NRW-Geobasisdaten (K1) und erzeugt daraus eine schlanke,
gehashte Kontextgeometrie (kontext.json), gegen die im Browser Kubaturen
getestet werden.

Bewusst nur Standardbibliothek: CityGML wird per iterparse gelesen, die
UTM-Rücktransformation ist implementiert statt zugekauft. Damit läuft das
Modul ohne GDAL/pyproj auf jedem Rechner — und die Kette bleibt prüfbar.

Datenklasse K1 (öffentlich). Bewertungen, Wirtschaftlichkeit und
Standortvergleiche gehören NICHT in diese Datei, sondern in eine getrennte
*.k2.json (privat, siehe README).
"""
from __future__ import annotations

import argparse
import json
import math
import random
import sys
from datetime import date
from pathlib import Path
from xml.etree import ElementTree

from . import herkunft
from .belege import CRS_QUELLE, ERFUNDENER_ORT, LIZENZ, erfunden, sha256
from .geotiff import lies_dgm_geotiff
from . import ausrichtung
from .besonnung import STICHTAGE, dauer as besonnungsdauer, vermerk_bestand
from .horizont import profil as horizontprofil
from .geometrie import (_bbox, _intervalle, flaeche, ring_ccw, schnitt_flaeche,
                        schwerpunkt, utm32_zu_wgs84)

FORMAT = "firn-kubatur-kontext"
VERSION = "0.1"

# --------------------------------------------------------------------------
# UTM 32N -> WGS84 (Snyder, inverse transverse Mercator). Nur diese Richtung
# wird gebraucht: gerechnet wird durchgehend metrisch, WGS84 ist reine
# Darstellungskoordinate für die Oberfläche.
# --------------------------------------------------------------------------


# --------------------------------------------------------------------------
# Geometrie-Grundrechnung (dieselben Formeln nutzt kennzahlen.py)
# --------------------------------------------------------------------------
# --------------------------------------------------------------------------
# CityGML LoD2
# --------------------------------------------------------------------------
def _lokal(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _koordinaten(text: str, dim: int = 3) -> list[tuple[float, ...]]:
    werte = [float(w) for w in text.split()]
    return [tuple(werte[i : i + dim]) for i in range(0, len(werte) - dim + 1, dim)]


def lies_lod2(pfad: Path, mitte: tuple[float, float], umkreis: float) -> list[dict]:
    """Gebäude aus einer LoD2-CityGML-Kachel, gefiltert auf den Umkreis.

    Bevorzugt die semantische GroundSurface; fehlt sie, wird der Ring mit der
    niedrigsten mittleren Höhe als Grundfläche genommen. Beides ist eine
    Näherung und im Ergebnis als solche vermerkt.
    """
    gebaeude: list[dict] = []
    mx, my = mitte
    for _, element in ElementTree.iterparse(str(pfad), events=("end",)):
        if _lokal(element.tag) not in ("Building", "BuildingPart"):
            continue
        gml_id = element.get("{http://www.opengis.net/gml}id") or element.get("id") or ""
        hoehe_attr = None
        dachform = None
        grund: list[list[float]] = []
        ringe: list[list[tuple[float, ...]]] = []
        dachflaechen: list[list[list[float]]] = []
        grund_z: list[float] = []
        in_ground = False
        for kind in element.iter():
            name = _lokal(kind.tag)
            if name == "measuredHeight" and kind.text:
                try:
                    hoehe_attr = float(kind.text)
                except ValueError:
                    pass
            elif name in ("roofType", "Dachform") and kind.text:
                dachform = kind.text.strip()
            elif name == "GroundSurface":
                in_ground = True
                for pos in kind.iter():
                    if _lokal(pos.tag) in ("posList", "coordinates") and pos.text:
                        punkte = _koordinaten(pos.text)
                        if len(punkte) >= 4:
                            grund = [[p[0], p[1]] for p in punkte[:-1]]
                            # Die Hoehen der Grundflaeche gehoeren in alle_z.
                            # Sonst haengt die Gelaendehoehe daran, ob die
                            # GroundSurface in der Datei VOR den anderen
                            # Flaechen steht: dann setzt sie `in_ground`, die
                            # uebrigen posList-Elemente landen nicht mehr in
                            # `ringe`, und das tiefste z ist die Traufe statt
                            # des Bodens — im Pruefbeispiel 46 statt 42 m NHN.
                            # Im heutigen Landesbestand steht sie hinten, also
                            # fiel es nicht auf; garantiert ist das nicht.
                            grund_z.extend(p[2] for p in punkte if len(p) > 2)
            elif name == "RoofSurface":
                # LoD2 fuehrt die Dachflaechen semantisch und als echte
                # 3D-Polygone — vermessen, nicht modelliert. Bisher wurden sie
                # verworfen und jedes Nachbargebaeude als Quader gezeichnet.
                # Fuer die Darstellung ist das haesslich, fuer das
                # Horizontprofil falsch: ein Quader auf Firsthoehe verschattet
                # mehr als ein Satteldach.
                for pos in kind.iter():
                    if _lokal(pos.tag) in ("posList", "coordinates") and pos.text:
                        punkte = _koordinaten(pos.text)
                        if len(punkte) >= 4:
                            dachflaechen.append([list(pt[:3]) for pt in punkte[:-1]])
            elif name in ("posList",) and kind.text and not in_ground:
                punkte = _koordinaten(kind.text)
                if len(punkte) >= 4:
                    ringe.append(punkte)
        alle_z = [p[2] for r in ringe for p in r if len(p) > 2]
        alle_z += [pt[2] for f in dachflaechen for pt in f if len(pt) > 2]
        alle_z += grund_z
        if not grund and ringe:
            # niedrigster Ring als Grundfläche
            ringe.sort(key=lambda r: sum(p[2] for p in r if len(p) > 2) / max(len(r), 1))
            grund = [[p[0], p[1]] for p in ringe[0][:-1]]
        element.clear()
        if len(grund) < 3:
            continue
        cx, cy = schwerpunkt(grund)
        if math.dist((cx, cy), (mx, my)) > umkreis:
            continue
        gelaende = min(alle_z) if alle_z else 0.0
        first = max(alle_z) if alle_z else gelaende
        hoehe = hoehe_attr if hoehe_attr else round(first - gelaende, 2)
        grund = ring_ccw(grund)
        gebaeude.append(
            {
                "id": gml_id or f"lod2-{len(gebaeude):04d}",
                "ring_utm": grund,
                "gelaende_m_nhn": round(gelaende, 2),
                "hoehe_m": round(hoehe, 2),
                "firsthoehe_m_nhn": round(first, 2),
                "dachform": dachform,
                "grundflaeche_m2": round(flaeche(grund), 1),
                "hoehe_quelle": "measuredHeight" if hoehe_attr else "aus Geometrie abgeleitet",
                "dachflaechen_utm": dachflaechen or None,
            }
        )
    return gebaeude


def lies_dgm_xyz(pfad: Path, mitte: tuple[float, float], umkreis: float, raster: float) -> list[dict]:
    """DGM1 im XYZ-ASCII-Format, auf Umkreis beschnitten und ausgedünnt."""
    mx, my = mitte
    punkte: dict[tuple[int, int], float] = {}
    with pfad.open() as fh:
        for zeile in fh:
            teile = zeile.split()
            if len(teile) < 3:
                continue
            try:
                e, n, z = float(teile[0]), float(teile[1]), float(teile[2])
            except ValueError:
                continue
            if abs(e - mx) > umkreis or abs(n - my) > umkreis:
                continue
            schluessel = (int((e - mx) // raster), int((n - my) // raster))
            punkte.setdefault(schluessel, z)
    return [
        {"x": round(kx * raster, 1), "y": round(ky * raster, 1), "z": round(z, 2)}
        for (kx, ky), z in sorted(punkte.items())
    ]


def lies_flurstuecke(pfad: Path) -> list[tuple[list[list[float]], str]]:
    """Mehrere Flurstücke aus einer GeoJSON-FeatureCollection (EPSG:25832)."""
    daten = json.loads(pfad.read_text())
    merkmale = daten["features"] if daten.get("type") == "FeatureCollection" else [daten]
    raus = []
    for i, f in enumerate(merkmale):
        geom = f.get("geometry", f)
        eigenschaften = f.get("properties", {}) or {}
        formen = geom["coordinates"] if geom["type"] == "MultiPolygon" else [geom["coordinates"]]
        for teil in formen:
            ring = [[float(p[0]), float(p[1])] for p in teil[0]]
            if ring[0] == ring[-1]:
                ring = ring[:-1]
            if abs(ring[0][0]) <= 180 and abs(ring[0][1]) <= 90:
                raise SystemExit(f"{pfad.name} liegt in WGS84 — bitte in EPSG:25832 exportieren.")
            kennung = str(eigenschaften.get("flurstueckskennzeichen")
                          or eigenschaften.get("id") or f"nachbar-{i + 1:03d}")
            raus.append((ring_ccw(ring), kennung))
    return raus


def lies_amtliche_angaben(pfad: Path) -> dict | None:
    """Amtliche Angaben aus einer von `adresse.py` geschriebenen Datei.

    Die **Fläche** ist der Punkt. Bisher wurde sie aus der Geometrie gerechnet —
    das ist eine Ableitung aus einer digitalisierten Grenze. Das
    Liegenschaftskataster führt daneben eine *festgesetzte* Fläche, und die
    beiden weichen regelmäßig leicht voneinander ab (an einem Pilotgrundstück
    um knapp ein Prozent). Maßgeblich ist die amtliche; die gerechnete bleibt als
    Kreuzprobe stehen, weil eine große Abweichung heißt, dass Geometrie und
    Buchwerk nicht zusammengehören.
    """
    daten = json.loads(pfad.read_text())
    amtlich = daten.get("flurstueck")
    if not isinstance(amtlich, dict) or amtlich.get("flaeche_amtlich_m2") is None:
        return None
    return {
        "flaeche_m2": float(amtlich["flaeche_amtlich_m2"]),
        "gemarkung": amtlich.get("gemarkung"),
        "gemarkungsschluessel": amtlich.get("gemarkungsschluessel"),
        "flur": amtlich.get("flur"),
        "lagebezeichnung": amtlich.get("lagebezeichnung"),
        "tatsaechliche_nutzung": amtlich.get("tatsaechliche_nutzung"),
        "stand": amtlich.get("stand"),
        "quelle": (daten.get("flurstueck_quelle") or {}).get("dienst"),
    }


def lies_flurstueck(pfad: Path) -> tuple[list[list[float]], str]:
    """Flurstücksgrenze aus GeoJSON. Erkennt UTM32 an der Größenordnung."""
    daten = json.loads(pfad.read_text())
    geometrien = []
    if daten.get("type") == "FeatureCollection":
        for f in daten["features"]:
            geometrien.append((f.get("geometry"), f.get("properties", {})))
    elif daten.get("type") == "Feature":
        geometrien.append((daten["geometry"], daten.get("properties", {})))
    else:
        geometrien.append((daten, {}))
    geom, eigenschaften = geometrien[0]
    koordinaten = geom["coordinates"]
    while isinstance(koordinaten[0][0], list):
        koordinaten = koordinaten[0]
    ring = [[float(p[0]), float(p[1])] for p in koordinaten]
    if ring[0] == ring[-1]:
        ring = ring[:-1]
    if abs(ring[0][0]) <= 180 and abs(ring[0][1]) <= 90:
        raise SystemExit(
            "Flurstueck liegt in WGS84. Bitte in ETRS89/UTM32 (EPSG:25832) "
            "exportieren — gerechnet wird metrisch, damit Flaechen stimmen."
        )
    kennung = str(eigenschaften.get("flurstueckskennzeichen") or eigenschaften.get("id") or "flurstueck-1")
    return ring_ccw(ring), kennung


# --------------------------------------------------------------------------
# Beispieldaten (synthetisch, klar gekennzeichnet)
# --------------------------------------------------------------------------
def beispiel(mitte: tuple[float, float]) -> dict:
    """Erzeugt einen plausiblen, aber erfundenen Kontext zum Ausprobieren."""
    rng = random.Random(1904)
    mx, my = mitte
    grundstueck = [[mx - 34, my - 26], [mx + 36, my - 30], [mx + 40, my + 28], [mx - 30, my + 32]]
    nachbarn = []
    plaetze = [
        (-72, 6, 24, 16, 12.4, "Wohnzeile"),
        (-70, -42, 22, 14, 11.8, "Wohnzeile"),
        (12, -74, 46, 22, 8.6, "Gewerbehalle"),
        (78, -18, 30, 34, 17.9, "Buerogebaeude"),
        (74, 44, 26, 18, 12.1, "Wohnhaus"),
        (-14, 78, 38, 20, 15.2, "Wohnhaus"),
        (-84, 62, 20, 20, 9.4, "Nebengebaeude"),
    ]
    for i, (dx, dy, b, t, h, art) in enumerate(plaetze):
        ring = [
            [mx + dx - b / 2, my + dy - t / 2],
            [mx + dx + b / 2, my + dy - t / 2],
            [mx + dx + b / 2, my + dy + t / 2],
            [mx + dx - b / 2, my + dy + t / 2],
        ]
        gelaende = 38.0 + dy * 0.012 + rng.uniform(-0.15, 0.15)
        nachbarn.append(
            {
                "id": f"beispiel-{i:02d}",
                "ring_utm": ring_ccw(ring),
                "gelaende_m_nhn": round(gelaende, 2),
                "hoehe_m": h,
                "firsthoehe_m_nhn": round(gelaende + h, 2),
                "dachform": None,
                "grundflaeche_m2": round(flaeche(ring), 1),
                "hoehe_quelle": "synthetisch",
                "bemerkung": art,
            }
        )
    # Nachbargrundstücke: Gebäude-Umriss zuzüglich Vorgarten und Abstand.
    # Damit ist der § 34 auch ohne echte ALKIS-Daten durchspielbar.
    nachbar_flurstuecke = []
    for i, (dx, dy, b, t, h, art) in enumerate(plaetze):
        rand = 8.0 + (i % 3) * 2.0
        nachbar_flurstuecke.append((ring_ccw([
            [mx + dx - b / 2 - rand, my + dy - t / 2 - rand],
            [mx + dx + b / 2 + rand, my + dy - t / 2 - rand],
            [mx + dx + b / 2 + rand, my + dy + t / 2 + rand],
            [mx + dx - b / 2 - rand, my + dy + t / 2 + rand],
        ]), f"beispiel-nachbar-{i:02d}"))

    gelaende_punkte = []
    for kx in range(-24, 25):
        for ky in range(-24, 25):
            x, y = kx * 5.0, ky * 5.0
            gelaende_punkte.append({"x": x, "y": y, "z": round(38.0 + y * 0.012 + x * 0.004, 2)})
    return {
        "grundstueck": (grundstueck, "beispiel-flurstueck"),
        "nachbarn": nachbarn,
        "nachbar_flurstuecke": nachbar_flurstuecke,
        "gelaende": gelaende_punkte,
    }


# --------------------------------------------------------------------------
# Bestand auf dem eigenen Grundstueck
# --------------------------------------------------------------------------
# Die Kette laedt die amtlichen Gebaeudeumringe (ALKIS) seit jeher mit, hat sie
# aber nie gelesen. Zugleich landeten LoD2-Gebaeude, die auf dem eigenen
# Flurstueck stehen, in der "Nachbarbebauung" — und praegten damit den Rahmen
# nach Paragraph 34, gegen den der eigene Bestand geprueft wird. Fuer die
# Flurstuecke war dieser Fehler abgestellt, fuer die Gebaeude nicht.
#
# Eine fehlende Datei heisst NICHT "unbebaut". Ohne Quelle ist die Auskunft
# `nicht_ableitbar` (DR-0020) — sonst sagt das Werkzeug "Baulücke", weil
# niemand nachgesehen hat.

# Gebaeudeteile ("Bauteil") sind Teile eines Gebaeudes, keine eigenen. Sie
# wuerden die Flaeche doppelt zaehlen.
# Ab diesem Anteil gilt ein Gebaeude als Bestand DIESES Grundstuecks.
# Der Wert gilt im Betrieb; die Pruefungen rufen bewusst ohne Argument
# auf, damit sie ihn mitpruefen und nicht eine eigene Schwelle testen.
_MINDESTDECKUNG = 0.5

ALKIS_KEIN_GEBAEUDE = ("Bauteil",)


def lies_alkis_gebaeude(pfad: Path) -> list[dict]:
    """Amtliche Gebaeudeumringe (ALKIS GebaeudeBauwerk) aus GeoJSON, EPSG:25832.

    Uebernommen werden Umriss, Funktion, Nutzungsbezeichnung und das
    Fortfuehrungsdatum. Die Lagebezeichnung (`lagebeztxt`) bleibt bewusst
    draussen: sie traegt Strasse und Hausnummer, und kontext.json ist K1.
    """
    daten = json.loads(pfad.read_text())
    merkmale = daten["features"] if daten.get("type") == "FeatureCollection" else [daten]
    raus = []
    for i, f in enumerate(merkmale):
        geom = f.get("geometry") or {}
        if not geom.get("coordinates"):
            continue
        eig = f.get("properties", {}) or {}
        formen = geom["coordinates"] if geom["type"] == "MultiPolygon" else [geom["coordinates"]]
        for teil in formen:
            ring = [[float(p[0]), float(p[1])] for p in teil[0]]
            if len(ring) > 1 and ring[0] == ring[-1]:
                ring = ring[:-1]
            if len(ring) < 3:
                continue
            if abs(ring[0][0]) <= 180 and abs(ring[0][1]) <= 90:
                raise SystemExit(f"{pfad.name} liegt in WGS84 — bitte in EPSG:25832 exportieren.")
            raus.append({
                "id": str(eig.get("oid") or eig.get("identifier") or f"alkis-{i + 1:04d}"),
                "ring_utm": ring_ccw(ring),
                "funktion": eig.get("funktion"),
                "nutzungsbezeichnung": eig.get("gebnutzbez"),
                "objektart": eig.get("gfkzshh"),
                "stand": (eig.get("aktualit") or "").rstrip("Z") or None,
                "grundflaeche_m2": round(flaeche(ring_ccw(ring)), 1),
            })
    return raus


# Welche tatsaechliche Nutzung nach ALKIS eine oeffentliche Verkehrsflaeche
# ist — und als was sie benannt wird. Die Unterscheidung ist keine Feinheit:
# "von der Strasse" und "vom Feldweg" sind zwei verschiedene Bilder, und wer
# beides "Strasse" nennt, behauptet etwas ueber den Ort.
VERKEHRSARTEN = {
    "Straßenverkehr": "strasse",
    "Weg": "weg",
    "Platz": "platz",
}

# Wie weit vor die Kante getastet wird. **Kurz, und das ist der Punkt.**
#
# Der erste Entwurf tastete bis 12 m nach aussen und nahm den ersten Treffer.
# An einem Pilotgrundstück meldete er drei Seiten an einem Weg — zwei davon falsch: die
# Probe lief quer ueber das Nachbargrundstueck und landete auf einem Weg
# dahinter. Eine Verkehrsflaeche jenseits fremden Landes ist keine
# Erschliessung dieses Grundstuecks.
#
# Dazu kommt eine Eigenheit der ALKIS-Nutzung: sie ist flaechendeckend. Das
# Grundstueck liegt selbst in einer Wohnbauflaeche, die weit ueber seine
# Grenzen reicht — wer weit tastet, misst die Nutzungsart der Gegend und
# nicht den Nachbarn. Angrenzend heisst deshalb: direkt an der Kante.
_PROBE_M = 0.5
_ABTASTUNG_M = 2.0        # so dicht werden lange Kanten abgetastet
_MIND_ANTEIL = 0.5        # so viel der Kante muss anliegen
_TIEFE_MAX_M = 40.0

def lies_alkis_nutzung(pfad: Path) -> list[dict]:
    """Tatsaechliche Nutzung (ALKIS) aus GeoJSON, EPSG:25832.

    Uebernommen werden Nutzungsart, Bezeichnung und die Ringe — Aussenring
    und Loecher, denn eine Strassenflaeche mit einer Verkehrsinsel darin ist
    an der Insel keine Strasse.
    """
    daten = json.loads(pfad.read_text())
    merkmale = daten["features"] if daten.get("type") == "FeatureCollection" else [daten]
    raus = []
    for i, f in enumerate(merkmale):
        geom = f.get("geometry") or {}
        if not geom.get("coordinates"):
            continue
        eig = f.get("properties", {}) or {}
        formen = geom["coordinates"] if geom["type"] == "MultiPolygon" else [geom["coordinates"]]
        for teil in formen:
            ringe = []
            for roh in teil:
                ring = [[float(q[0]), float(q[1])] for q in roh]
                if len(ring) > 1 and ring[0] == ring[-1]:
                    ring = ring[:-1]
                if len(ring) >= 3:
                    ringe.append(ring)
            if not ringe:
                continue
            if abs(ringe[0][0][0]) <= 180 and abs(ringe[0][0][1]) <= 90:
                raise SystemExit(f"{pfad.name} liegt in WGS84 — bitte in EPSG:25832 exportieren.")
            raus.append({
                "id": str(eig.get("oid") or eig.get("identifier") or f"nutzung-{i + 1:04d}"),
                "nutzart": eig.get("nutzart"),
                "bezeichnung": eig.get("bez"),
                "ringe_utm": ringe,
            })
    return raus


def _im_polygon(x: float, y: float, ringe: list[list[list[float]]]) -> bool:
    """Punkt in Polygon mit Loechern, ungerade-gerade ueber alle Ringe."""
    drin = False
    for ring in ringe:
        n = len(ring)
        for i in range(n):
            ax, ay = ring[i]
            bx, by = ring[(i + 1) % n]
            if (ay > y) != (by > y):
                schnitt = ax + (y - ay) * (bx - ax) / (by - ay)
                if x < schnitt:
                    drin = not drin
    return drin


def _verkehr_unter(x: float, y: float, flaechen: list[dict]) -> dict | None:
    for f in flaechen:
        if VERKEHRSARTEN.get(f.get("nutzart")) and _im_polygon(x, y, f["ringe_utm"]):
            return f
    return None


def verkehrsseiten(grundstueck: list[list[float]], flaechen: list[dict]) -> list[dict]:
    """Welche Grundstuecksseite grenzt an eine oeffentliche Verkehrsflaeche?

    Je Kante wird in Abstaenden von rund zwei Metern entlanggetastet und an
    jeder Stelle einen halben Meter nach **aussen** gesehen — bei einem gegen
    den Uhrzeigersinn umlaufenden Ring zeigt (dy, -dx) nach aussen. Was dort
    liegt, entscheidet die tatsaechliche Nutzung nach ALKIS und nicht eine
    Vermutung aus der Himmelsrichtung.

    Eine Seite zaehlt als angrenzend, wenn mindestens die Haelfte ihrer
    Laenge anliegt. Der Anteil bleibt stehen: eine Kante, die nur auf einem
    Drittel an einen Weg stoesst, ist etwas anderes als eine, die ganz daran
    liegt, und das soll man sehen.

    Zusaetzlich wird gemessen, **wie tief** die Verkehrsflaeche reicht. Das
    ist die Zahl, die ein Standpunkt braucht: ein Bild eines Gebaeudes
    entsteht am gegenueberliegenden Rand, und wie weit der weg ist, sagt
    nicht die Schaetzung, sondern das Kataster.

    Rueckgabe: je Kante ein Eintrag, auch fuer Kanten ohne Verkehrsflaeche —
    wer die Rueckseite sucht, findet sie damit ebenfalls.
    """
    raus = []
    n = len(grundstueck)
    for i in range(n):
        a, b = grundstueck[i], grundstueck[(i + 1) % n]
        dx, dy = b[0] - a[0], b[1] - a[1]
        laenge = math.hypot(dx, dy)
        if laenge < 1e-9:
            continue
        nx, ny = dy / laenge, -dx / laenge          # aussen bei CCW
        # Gerade Anzahl, und zwar mit Absicht: bei ungerader Zahl liegt
        # eine Probe in der Kantenmitte, und eine genau zur Haelfte
        # anliegende Kante kommt auf 5 von 11 statt auf die Haelfte. Das
        # ist ein Artefakt der Abtastung und keine Eigenschaft des
        # Grundstuecks — die Schwelle deswegen zu senken waere das
        # Verstellen der Waage, bis das Gewicht stimmt.
        stellen = max(4, 2 * math.ceil(laenge / (2 * _ABTASTUNG_M)))
        treffer, gesehen = [], []
        for s in range(stellen):
            # Nicht auf den Ecken: dort ist die Zuordnung mehrdeutig.
            anteil_kante = (s + 0.5) / stellen
            px = a[0] + dx * anteil_kante + nx * _PROBE_M
            py = a[1] + dy * anteil_kante + ny * _PROBE_M
            f = _verkehr_unter(px, py, flaechen)
            treffer.append(f)
            if f is not None:
                gesehen.append((anteil_kante, f))
        anteil = len(gesehen) / len(treffer)
        eintrag = {
            "kante": i,
            "laenge_m": round(laenge, 2),
            "art": None, "nutzart": None, "bezeichnung": None,
            "anteil": round(anteil, 2),
            "tiefe_m": None,
            "mitte_utm": [round((a[0] + b[0]) / 2.0, 2),
                          round((a[1] + b[1]) / 2.0, 2)],
            "normale": [round(nx, 4), round(ny, 4)],
        }
        if anteil >= _MIND_ANTEIL:
            # Die haeufigste Flaeche unter den Treffern bestimmt die Art.
            haeufig = max({id(f): f for _, f in gesehen}.values(),
                          key=lambda f: sum(1 for _, g in gesehen if g is f))
            eintrag["art"] = VERKEHRSARTEN[haeufig["nutzart"]]
            eintrag["nutzart"] = haeufig["nutzart"]
            eintrag["bezeichnung"] = haeufig.get("bezeichnung")
            # Tiefe in der Mitte des anliegenden Stuecks messen.
            mittlerer = sorted(g for g, f in gesehen if f is haeufig)
            lage = mittlerer[len(mittlerer) // 2]
            px = a[0] + dx * lage
            py = a[1] + dy * lage
            tiefe = _PROBE_M
            schritt = _PROBE_M + 0.5
            while schritt <= _TIEFE_MAX_M:
                if not _im_polygon(px + nx * schritt, py + ny * schritt,
                                   haeufig["ringe_utm"]):
                    break
                tiefe = schritt
                schritt += 0.5
            eintrag["tiefe_m"] = round(tiefe, 1)
            eintrag["mitte_utm"] = [round(px, 2), round(py, 2)]
        raus.append(eintrag)
    return raus


def liegt_auf(ring: list[list[float]], grundstueck: list[list[float]]) -> float:
    """Anteil des Gebaeudeumrisses, der im Flurstueck liegt (0..1).

    Ein Gebaeude auf der Grenze (Doppelhaus, Reihenhaus, grenzstaendige Garage)
    gehoert anteilig dazu. Der Schwellwert entscheidet, ab wann es als Bestand
    *dieses* Grundstuecks gilt; zurueckgegeben wird der Anteil, damit der
    Grenzfall sichtbar bleibt und nicht in einem ja/nein verschwindet.
    """
    eigen = flaeche(ring)
    if eigen <= 0:
        return 0.0
    return schnitt_flaeche([ring], [grundstueck]) / eigen


def trenne_bestand(gebaeude: list[dict], grundstueck: list[list[float]],
                   mindestdeckung: float | None = None) -> tuple[list[dict], list[dict]]:
    """Teilt eine Gebaeudeliste in (Bestand auf dem Grundstueck, uebrige)."""
    if mindestdeckung is None:
        mindestdeckung = _MINDESTDECKUNG
    drauf, daneben = [], []
    for g in gebaeude:
        anteil = liegt_auf(g["ring_utm"], grundstueck)
        # Gerundet verglichen: die Schnittflaeche wird numerisch bestimmt und
        # liefert fuer ein exakt haelftig ueberbautes Grundstueck 0.499999…
        # statt 0.5. Ohne diese Rundung entschiede bei Grenzbebauung der
        # Fliesskommarest, und derselbe Fall fiele mal so, mal so aus.
        if round(anteil, 6) >= mindestdeckung:
            g = {**g, "deckung_grundstueck": round(anteil, 3)}
            drauf.append(g)
        else:
            daneben.append(g)
    return drauf, daneben


_PAAR_DECKUNG = 0.5


def paare_bestand(aus_alkis: list[dict], aus_lod2: list[dict]) -> None:
    """Dasselbe Haus aus zwei Quellen zusammenfuehren — ueber die Flaeche.

    ALKIS fuehrt Funktion und Fortfuehrungsstand, LoD2 Hoehe und Dachform.
    Gezeichnet werden soll jedes Haus einmal, beschriftet mit beidem.

    Gepaart wird ueber die gegenseitige Ueberdeckung der Umrisse, **nicht**
    ueber die Kennung: in den Daten dieses Projekts traegt die ALKIS-Kennung
    zwar denselben Stamm wie die LoD2-Kennung mit zwei Zeichen mehr, aber das
    ist eine Beobachtung an einem Datensatz und keine zugesicherte Regel. Eine
    Zeichenkette zu zerschneiden, weil sie zweimal passt, ist genau die
    Annahme, die spaeter still danebenliegt.

    Beide Listen werden an Ort und Stelle ergaenzt: das LoD2-Gebaeude bekommt
    Funktion und Stand, das ALKIS-Gebaeude die Kennung seines Koerpers.
    """
    for a in aus_alkis:
        bester, bestwert = None, 0.0
        for l in aus_lod2:
            if l.get("alkis_id"):
                continue
            wert = max(liegt_auf(a["ring_utm"], l["ring_utm"]),
                       liegt_auf(l["ring_utm"], a["ring_utm"]))
            if wert > bestwert:
                bester, bestwert = l, wert
        if bester is not None and round(bestwert, 6) >= _PAAR_DECKUNG:
            a["lod2_id"] = bester["id"]
            bester["alkis_id"] = a["id"]
            # Die Schnittflaeche wird numerisch bestimmt und kann bei
            # deckungsgleichen Umrissen knapp ueber 1 liegen. Ein
            # Verhaeltnis groesser als eins ist keine Zahl, die in eine
            # Datei gehoert.
            bester["deckung_paar"] = min(1.0, round(bestwert, 3))
            for feld in ("funktion", "nutzungsbezeichnung", "stand"):
                if a.get(feld) is not None:
                    bester[feld] = a[feld]
            bester["attribute_quelle"] = "ALKIS"


def fasse_bestand(aus_alkis: list[dict], aus_lod2: list[dict],
                  grundstueck_m2: float, quelle_alkis: bool,
                  quelle_lod2: bool) -> dict:
    """Die Auskunft 'steht hier schon etwas?' mit Herkunft nach DR-0020."""
    if not (quelle_alkis or quelle_lod2):
        return {
            "bebaut": None,
            "herkunft": "nicht_ableitbar",
            "warum": "weder ALKIS-Gebaeudeumringe noch LoD2 geladen — "
                     "ohne Quelle ist unbekannt, ob das Grundstueck bebaut ist",
            "gebaeude": [], "anzahl": 0,
        }

    # ALKIS ist amtlich und fuehrt die Funktion; LoD2 liefert Hoehe und
    # Dachform. Gezaehlt wird nach ALKIS, wo vorhanden — sonst nach LoD2.
    massgeblich = [g for g in aus_alkis
                   if g.get("nutzungsbezeichnung") not in ALKIS_KEIN_GEBAEUDE]         if quelle_alkis else list(aus_lod2)
    grund_m2 = round(sum(g["grundflaeche_m2"] for g in massgeblich), 1)
    staende = sorted({g["stand"] for g in aus_alkis if g.get("stand")})

    # Die Umrisse bleiben drin. Bis hierher warf diese Funktion sie weg, und
    # damit war der Bestand zwar gezaehlt, aber nicht zu sehen: aus der
    # Nachbarbebauung ist er zu Recht heraus (sonst praegt er den Rahmen,
    # gegen den er geprueft wird), und eine eigene Ebene hatte er nie. Wer
    # entscheiden soll, ob angebaut, zurueckgebaut oder neu gebaut wird, muss
    # das Gebaeude sehen. `ring_utm` wird weiter oben in lokale Koordinaten
    # umgerechnet und dort geloescht — hier ueberlebt es nur die Fassung.
    #
    # Jedes Gebaeude sagt, aus welcher Quelle es stammt: ALKIS ist amtlich und
    # fuehrt Funktion und Fortfuehrungsstand, LoD2 fuehrt Hoehe und Dachform.
    # Beide beschreiben dieselben Haeuser aus zwei Richtungen; wer sie zeichnet,
    # muss sie auseinanderhalten koennen, sonst steht jedes Haus doppelt da.
    paare_bestand(massgeblich if quelle_alkis else [], aus_lod2)

    gefuehrt = []
    if quelle_alkis:
        for g in massgeblich:
            gefuehrt.append({**g, "quelle": "alkis"})
    for g in aus_lod2:
        gefuehrt.append({k: v for k, v in g.items()
                         if k not in ("ring_lokal", "ring_wgs84")}
                        | {"quelle": "lod2"})

    bebaut = bool(massgeblich) or bool(aus_lod2)
    quellen_text = " und ".join(
        t for t, an in (("ALKIS-Gebaeudeumringe", quelle_alkis),
                        ("LoD2", quelle_lod2)) if an)
    return {
        "bebaut": bebaut,
        "herkunft": "abgeleitet",
        "warum": (f"aus {quellen_text} durch Verschnitt mit der Flurstuecksgrenze "
                  f"(ab {int(_MINDESTDECKUNG * 100)} % Ueberdeckung als Bestand gezaehlt)"
                  if bebaut else
                  f"{quellen_text} enthalten im Flurstueck kein Gebaeude"),
        "stand_alkis": staende[-1] if staende else None,
        "anzahl": len(massgeblich) if quelle_alkis else len(aus_lod2),
        "grundflaeche_m2": grund_m2 if quelle_alkis else round(
            sum(g["grundflaeche_m2"] for g in aus_lod2), 1),
        "ueberbauungsgrad": (round(grund_m2 / grundstueck_m2, 3)
                             if quelle_alkis and grundstueck_m2 > 0 else None),
        "hoehe_max_m": max((g["hoehe_m"] for g in aus_lod2 if g.get("hoehe_m")), default=None),
        "dachformen": sorted({g["dachform"] for g in aus_lod2 if g.get("dachform")}) or None,
        "funktionen": sorted({g["funktion"] for g in massgeblich
                              if g.get("funktion")}) or None,
        "auf_der_grenze": [
            {"id": g["id"], "deckung_grundstueck": g["deckung_grundstueck"]}
            for g in (massgeblich if quelle_alkis else aus_lod2)
            if 0.0 < g.get("deckung_grundstueck", 1.0) < 0.95
        ] or None,
        "vorbehalt": ("ALKIS fuehrt die Huelle, nicht das Haus: Baujahr, "
                      "Konstruktion, Keller, Zustand und Schadstoffe stehen "
                      "nicht darin. Der Stand kann aelter sein als die "
                      "Wirklichkeit — ein Abriss ist moeglicherweise noch "
                      "nicht fortgefuehrt."),
        "gebaeude": gefuehrt,
    }


# --------------------------------------------------------------------------
def baue_kontext(args: argparse.Namespace) -> dict:
    quellen: list[dict] = []
    mitte = (args.mitte_e, args.mitte_n)

    if args.beispiel:
        daten = beispiel(mitte)
        grundstueck, kennung = ring_ccw(daten["grundstueck"][0]), daten["grundstueck"][1]
        amtlich = None
        nachbarn = daten["nachbarn"]
        nachbar_flurstuecke = daten["nachbar_flurstuecke"]
        gelaende = daten["gelaende"]
        bestand = None          # synthetisch — kein Grundstuecksbezug
        seiten, nutzflaechen = [], []   # keine amtliche Nutzung ringsum
        # Die synthetische Quelle und jede Kennzeichnung setzt als_erfunden()
        # am Ende — dieselbe Stelle wie beim Demo-Datensatz. Vorher schrieb
        # dieser Zweig seine Quelle selbst, und der gemeinsame Teil darunter
        # nannte das erfundene Gelaende "DGM1 … gemessen" (#141 j).
    else:
        if not args.flurstueck:
            raise SystemExit("--flurstueck ist ohne --beispiel erforderlich.")
        grundstueck, kennung = lies_flurstueck(Path(args.flurstueck))
        amtlich = lies_amtliche_angaben(Path(args.flurstueck))
        quellen.append(
            {
                "typ": "flurstueck_geojson",
                "datei": Path(args.flurstueck).name,
                "sha256": sha256(Path(args.flurstueck)),
                "lizenz": LIZENZ,
            }
        )
        mitte = schwerpunkt(grundstueck)
        nachbar_flurstuecke = []
        if args.nachbar_flurstuecke:
            nf = Path(args.nachbar_flurstuecke)
            mx_, my_ = mitte
            eigen_flaeche = flaeche(grundstueck)
            eigenes_dabei = 0
            # Achtung: die Schleifenvariable darf NICHT 'kennung' heissen — das ist
            # die Kennung des eigenen Flurstuecks und wuerde ueberschrieben.
            for ring, kennung_n in lies_flurstuecke(nf):
                cx, cy = schwerpunkt(ring)
                if math.dist((cx, cy), (mx_, my_)) > args.umkreis:
                    continue
                # Der ALKIS-Abzug enthaelt das eigene Flurstueck mit. Es gehoert
                # nicht in die 'naehere Umgebung' — sonst praegt der abzureissende
                # Bestand den Rahmen, gegen den er geprueft wird.
                deckung = schnitt_flaeche([ring], [grundstueck])
                if deckung > 0.8 * min(flaeche(ring), eigen_flaeche):
                    eigenes_dabei += 1
                    continue
                nachbar_flurstuecke.append((ring, kennung_n))
            if eigenes_dabei:
                print(f"  eigenes Flurstueck aus der Nachbarschaft entfernt "
                      f"({eigenes_dabei} Geometrie(n))")
            quellen.append({"typ": "nachbar_flurstuecke_geojson", "datei": nf.name,
                            "sha256": sha256(nf), "lizenz": LIZENZ})
        nachbarn = []
        if args.lod2:
            gesehen = set()
            for kachel in args.lod2:
                kp = Path(kachel)
                for g in lies_lod2(kp, mitte, args.umkreis):
                    # Gebaeude an der Kachelnaht stehen in beiden Dateien.
                    if g["id"] in gesehen:
                        continue
                    gesehen.add(g["id"])
                    g["kachel"] = kp.name
                    nachbarn.append(g)
                quellen.append({
                    "typ": "lod2_citygml",
                    "datei": kp.name,
                    "sha256": sha256(kp),
                    "lizenz": LIZENZ,
                })
        # Gebaeude auf dem eigenen Flurstueck sind kein Kontext, sondern
        # Bestand. Blieben sie in `nachbarn`, praegte der eigene Bestand den
        # Rahmen nach Paragraph 34, gegen den er geprueft wird — derselbe
        # Fehler, der oben fuer die Flurstuecke abgestellt ist.
        bestand_lod2, nachbarn = trenne_bestand(nachbarn, grundstueck)
        if bestand_lod2:
            print(f"  Bestand auf dem Grundstueck: {len(bestand_lod2)} LoD2-Gebaeude "
                  f"(aus der Nachbarbebauung herausgenommen)")

        bestand_alkis = []
        if args.alkis_gebaeude:
            ag = Path(args.alkis_gebaeude)
            alle = lies_alkis_gebaeude(ag)
            bestand_alkis, _ = trenne_bestand(alle, grundstueck)
            print(f"  ALKIS: {len(alle)} Gebaeude gelesen, {len(bestand_alkis)} "
                  f"auf dem Flurstueck")
            quellen.append({"typ": "alkis_gebaeude_geojson", "datei": ag.name,
                            "sha256": sha256(ag), "lizenz": LIZENZ})

        seiten, nutzflaechen = [], []
        if args.alkis_nutzung:
            an = Path(args.alkis_nutzung)
            nutzung = lies_alkis_nutzung(an)
            nutzflaechen = nutzung
            seiten = verkehrsseiten(grundstueck, nutzung)
            mit = [s for s in seiten if s["art"]]
            print(f"  ALKIS-Nutzung: {len(nutzung)} Flaechen gelesen, "
                  f"{len(mit)} von {len(seiten)} Grundstuecksseiten grenzen an "
                  f"eine Verkehrsflaeche"
                  + (" (" + ", ".join(sorted({s['nutzart'] for s in mit})) + ")"
                     if mit else ""))
            quellen.append({"typ": "alkis_nutzung_geojson", "datei": an.name,
                            "sha256": sha256(an), "lizenz": LIZENZ})

        bestand = fasse_bestand(
            bestand_alkis, bestand_lod2,
            (amtlich or {}).get("flaeche_m2") or flaeche(grundstueck),
            quelle_alkis=bool(args.alkis_gebaeude),
            quelle_lod2=bool(args.lod2),
        )

        gelaende = []
        if args.dgm:
            pfade = [Path(d) for d in args.dgm]
            tiffs = [d for d in pfade if d.suffix.lower() in (".tif", ".tiff")]
            xyz = [d for d in pfade if d not in tiffs]
            if tiffs:
                gelaende += lies_dgm_geotiff(tiffs, mitte, args.umkreis, args.gelaende_raster)
            for d in xyz:
                gelaende += lies_dgm_xyz(d, mitte, args.umkreis, args.gelaende_raster)
            for d in pfade:
                quellen.append({
                    "typ": "dgm1_geotiff" if d in tiffs else "dgm1_xyz",
                    "datei": d.name,
                    "sha256": sha256(d),
                    "lizenz": LIZENZ,
                })

    mx, my = mitte
    def nach_lokal(ring):
        return [[round(p[0] - mx, 2), round(p[1] - my, 2)] for p in ring]

    def nach_wgs84(ring):
        return [[round(v, 7) for v in utm32_zu_wgs84(p[0], p[1])] for p in ring]

    # Höhenbezug: bevorzugt aus dem DGM. Fehlt es, liefern die LoD2-Gebäude
    # selbst Geländehöhen mit (Fußpunkt der Grundfläche) — der Median der
    # nächstgelegenen ist ein brauchbarer Näherungswert und allemal besser als
    # eine Null, die jede Höhenrechnung unbrauchbar macht.
    gelaende_am_punkt = 0.0
    gelaende_herkunft = "fehlt"
    if gelaende:
        gelaende_am_punkt = min(gelaende, key=lambda p: p["x"] ** 2 + p["y"] ** 2)["z"]
        gelaende_herkunft = "DGM1, nächstgelegener Rasterpunkt — gemessen, nicht genähert"
    elif nachbarn:
        nah = sorted(nachbarn, key=lambda n: math.dist(schwerpunkt(n["ring_utm"]), (mx, my)))[:9]
        werte = sorted(n["gelaende_m_nhn"] for n in nah)
        gelaende_am_punkt = werte[len(werte) // 2]
        gelaende_herkunft = (f"Median der {len(nah)} nächstgelegenen LoD2-Gebäude "
                             f"(kein DGM geladen) — Näherung")

    for n in nachbarn:
        n["ring_lokal"] = nach_lokal(n["ring_utm"])
        n["ring_wgs84"] = nach_wgs84(n["ring_utm"])
        del n["ring_utm"]
        # Dachflaechen lokal und auf den Dezimeter: in UTM-Vollkoordinaten
        # kostet jede Zahl neun bis dreizehn Zeichen, lokal vier bis sechs.
        # Die Datei faehrt in den Browser des Besuchers — ein Dezimeter ist
        # fuer Darstellung und Horizontprofil genau genug, und die Hoehen
        # stehen ueber dem Gelaende DIESES Gebaeudes, nicht in NHN.
        if n.get("dachflaechen_utm"):
            g0 = n["gelaende_m_nhn"]
            n["dachflaechen_lokal"] = [
                [[round(q[0] - mx, 1), round(q[1] - my, 1), round(q[2] - g0, 1)]
                 for q in flaeche_] for flaeche_ in n["dachflaechen_utm"]]
            del n["dachflaechen_utm"]

    for s in seiten:
        s["mitte_lokal"] = [round(s["mitte_utm"][0] - mx, 2),
                            round(s["mitte_utm"][1] - my, 2)]
        del s["mitte_utm"]

    # Die Nutzungsflaechen selbst — Strassen, Wege, Gewaesser, Gehoelz,
    # Wohn- und Gewerbeflaechen. Sie sind flaechendeckend und beschreiben
    # den Boden ringsum; eine Darstellung, die nur graue Kacheln zeigt,
    # laesst den Ort aussehen wie jeden anderen.
    #
    # Lokal und auf den Dezimeter, wie die Dachflaechen: in UTM kostet jede
    # Zahl neun bis dreizehn Zeichen, lokal vier bis sechs. Beschnitten auf
    # den Umkreis plus einen Rand, damit nicht die halbe Kachel mitreist.
    nutzliste = []
    for f in nutzflaechen:
        ringe = [[[round(q[0] - mx, 1), round(q[1] - my, 1)] for q in ring]
                 for ring in f["ringe_utm"]]
        if not ringe or min(math.hypot(x, y) for x, y in ringe[0]) > args.umkreis + 50.0:
            continue
        nutzliste.append({"nutzart": f["nutzart"],
                          "bezeichnung": f.get("bezeichnung"),
                          "ringe_lokal": ringe})

    for g in (bestand or {}).get("gebaeude", []):
        if "ring_utm" in g:
            g["ring_lokal"] = nach_lokal(g["ring_utm"])
            g["ring_wgs84"] = nach_wgs84(g["ring_utm"])
            del g["ring_utm"]
        # Dachflaechen wie bei den Nachbarn: lokal, auf den Dezimeter, Hoehen
        # ueber dem Gelaende DIESES Gebaeudes.
        if g.get("dachflaechen_utm"):
            g0 = g["gelaende_m_nhn"]
            g["dachflaechen_lokal"] = [
                [[round(q[0] - mx, 1), round(q[1] - my, 1), round(q[2] - g0, 1)]
                 for q in flaeche_] for flaeche_ in g["dachflaechen_utm"]]
            del g["dachflaechen_utm"]

    hoehen = sorted(n["hoehe_m"] for n in nachbarn)
    # Garagen, Schuppen und Nebengebäude prägen die Umgebung nicht. Ohne diese
    # Trennung liegt der Höhenmedian bei realen Daten bei einem Geschoss, und
    # jedes normale Wohnhaus gilt als kontextfremd.
    praegend = sorted(n["hoehe_m"] for n in nachbarn
                      if (n.get("grundflaeche_m2") or 0) >= args.praegend_ab)
    hoehen_p = praegend or hoehen
    lon, lat = utm32_zu_wgs84(mx, my)
    nachbar_liste = [{
        "kennung": kennung,
        "flaeche_m2": round(flaeche(ring), 1),
        "ring_lokal": nach_lokal(ring),
        "ring_wgs84": nach_wgs84(ring),
    } for ring, kennung in nachbar_flurstuecke]

    gerechnet = round(flaeche(grundstueck), 1)
    if amtlich:
        grundstueck_flaeche = {
            "flaeche_m2": round(amtlich["flaeche_m2"], 1),
            # Registerwert, keine Festsetzung (DR-0020 Nachtrag IV, #160).
            "flaeche_herkunft": "amtlich — Liegenschaftskataster",
            "flaeche_gerechnet_m2": gerechnet,
            "flaeche_abweichung_m2": round(gerechnet - amtlich["flaeche_m2"], 1),
            "gemarkung": amtlich["gemarkung"],
            "gemarkungsschluessel": amtlich["gemarkungsschluessel"],
            "flur": amtlich["flur"],
            "tatsaechliche_nutzung": amtlich["tatsaechliche_nutzung"],
            "kataster_stand": amtlich["stand"],
        }
    else:
        grundstueck_flaeche = {
            "flaeche_m2": gerechnet,
            "flaeche_herkunft": "abgeleitet — aus der Geometrie gerechnet",
            "flaeche_gerechnet_m2": gerechnet,
            "flaeche_abweichung_m2": None,
        }

    kontext = {
        "format": FORMAT,
        "version": VERSION,
        "datenklasse": "K1",
        "erzeugt_am": getattr(args, "erzeugt_am", None) or date.today().isoformat(),
        # #128: mit welchem Code (Commit und Commit-Zeit je Repository). Kommt
        # vom Aufrufer (stack-suite/fassung.py), weil nur er Stempel und git
        # beider Repositorien kennt. Fehlt es, sagt entscheide.py
        # "moeglicherweise ueberholt" statt "aktuell".
        **({"erzeugt_mit": json.loads(args.erzeugt_mit)}
           if getattr(args, "erzeugt_mit", None) else {}),
        "crs_quelle": CRS_QUELLE,
        "hinweis": "Laengen und Flaechen sind metrisch in lokalen Koordinaten "
                   "(Meter ab Bezugspunkt). WGS84-Ringe dienen nur der Darstellung.",
        "bezugspunkt": {
            "utm32_e": round(mx, 2),
            "utm32_n": round(my, 2),
            "lon": round(lon, 7),
            "lat": round(lat, 7),
            "gelaende_m_nhn": round(gelaende_am_punkt, 2),
            "gelaende_herkunft": gelaende_herkunft,
        },
        "quellen": quellen,
        "grundstueck": {
            "kennung": kennung,
            **grundstueck_flaeche,
            "ring_lokal": nach_lokal(grundstueck),
            "ring_wgs84": nach_wgs84(grundstueck),
            # Je Kante des Umrings: grenzt sie an eine oeffentliche
            # Verkehrsflaeche, und wie tief reicht die? Ohne gelesene
            # ALKIS-Nutzung bleibt die Liste leer — dann ist die Frage
            # unbeantwortet und nicht etwa mit Nein beantwortet.
            **({"seiten": seiten} if seiten else {}),
        },
        "nachbarbebauung": nachbarn,
        "nachbar_flurstuecke": nachbar_liste,
        "gelaende": {"raster_m": args.gelaende_raster, "punkte": gelaende},
        # Nur wenn gelesen. Eine aeltere kontext.json ohne dieses Feld bleibt
        # lesbar, und die Darstellung faellt auf eine Farbe zurueck.
        **({"nutzung": nutzliste} if nutzliste else {}),
        "statistik": {
            "nachbarn": len(nachbarn),
            "nachbar_flurstuecke": len(nachbar_liste),
            "hoehe_median_m": round(hoehen[len(hoehen) // 2], 2) if hoehen else None,
            "hoehe_max_m": round(max(hoehen), 2) if hoehen else None,
            "hoehe_min_m": round(min(hoehen), 2) if hoehen else None,
            "praegend_ab_m2": args.praegend_ab,
            "gebaeude_praegend": len(praegend),
            "hoehe_median_praegend_m": round(hoehen_p[len(hoehen_p) // 2], 2) if hoehen_p else None,
            "hoehe_max_praegend_m": round(max(hoehen_p), 2) if hoehen_p else None,
        },
    }
    # Horizontprofil: wie hoch steht die Umgebung ringsum? Gerechnet auf
    # Gelaendehoehe am Bezugspunkt — das ist der unguenstigste Fall und die
    # Grundlage, auf der sich spaeter jede Hoehe nachrechnen laesst.
    #
    # Nicht im Beispiel: an beispiel/kontext.json haengt die Hash-Bindung der
    # ganzen Beispielkette (DR-0021). Ein zusaetzliches Feld dort verschiebt
    # den Hash, und der Regressionslauf der Kubatur faellt mit einem Dutzend
    # Fehlern, weil die Beispielstudie gegen den alten Kontext gezeichnet ist.
    # Dasselbe ist beim Bestandsfeld passiert; der synthetische Kontext
    # bekommt deshalb auch dieses Feld nicht.
    if nachbarn and not args.beispiel:
        kontext["horizont"] = horizontprofil(
            (0.0, 0.0), gelaende_am_punkt, nachbarn,
            [{"x": g["x"], "y": g["y"], "z": g["z"]} for g in gelaende],
            schritt_grad=args.horizont_schritt)

    # Besonnungsdauer an den ueblichen Stichtagen. Nur Geometrie — welche
    # Schwelle gilt, entscheidet das Werkzeug nicht (siehe besonnung.py).
    if kontext.get("horizont") and not args.beispiel:
        kontext["besonnung"] = {
            name: besonnungsdauer(
                kontext["horizont"], lat, lon, monat, tag,
                schritt_min=args.besonnung_schritt,
                bezugspunkt=("den Bezugspunkt des Grundstuecks auf "
                             f"{gelaende_am_punkt:.2f} m NHN (Gelaendehoehe)"),
                # Erfunden heisst Konvergenz 0, wie in jeder anderen Ausgabe
                # (ausrichtung.nordangabe); als_erfunden() kommt erst am Ende.
                konvergenz_grad=ausrichtung.nordangabe(
                    ausrichtung.meridiankonvergenz(mx, my),
                    bool(getattr(args, "erfunden", False)))["konvergenz_grad"])
            for name, (monat, tag) in STICHTAGE.items()
        }

    if bestand is not None:
        # Hinter "grundstueck" einsortiert, weil es dazu gehoert — und nur,
        # wenn eine Quelle da war. Eine aeltere kontext.json ohne dieses Feld
        # bleibt lesbar, und die synthetische Beispieldatei unveraendert.
        geordnet = {}
        for schluessel, wert in kontext.items():
            geordnet[schluessel] = wert
            if schluessel == "grundstueck":
                geordnet["bestand"] = bestand
        kontext = geordnet
        kontext["statistik"]["bestand_gebaeude"] = bestand.get("anzahl", 0)
        kontext["statistik"]["bestand_bebaut"] = bestand.get("bebaut")
    if args.beispiel:
        kontext = als_erfunden(kontext, "Prüfbeispiel", BEISPIEL_WARNUNG)
    elif getattr(args, "erfunden", False):
        kontext = als_erfunden(kontext)
    return kontext


ERFUNDEN_WARNUNG = ("ERFUNDENE DATEN (Demo-Datensatz, #134) — die Eingabedateien sind "
                    "in den Formaten der Landesdienste geschrieben, aber erfunden. "
                    "Kein Nachweiswert, keine Aussage zu einem Grundstück.")
BEISPIEL_WARNUNG = ("ERFUNDENE DATEN (Prüfbeispiel) — nur zum Ausprobieren, kein Nachweiswert, "
                    "keine Aussage zu einem Grundstück.")


def als_erfunden(kontext: dict, name: str = "Demo-Datensatz",
                 warnung: str = ERFUNDEN_WARNUNG) -> dict:
    """Einen aus erfundenen Eingabedateien gebauten Kontext auch so nennen.

    Der Demo-Datensatz (#134) laeuft absichtlich durch den ECHTEN Zweig —
    LoD2-, DGM-, ALKIS-Leser, Bestandstrennung, Horizont, Besonnung —,
    damit die Vorfuehrung zeigt, was der Betrieb tut. Die Leser schreiben
    dabei, was fuer echte Dateien stimmt: Lizenz Geobasis NRW, "DGM1 …
    gemessen", "measuredHeight". Fuer erfundene Dateien irrte jede dieser
    Angaben Richtung "belegt" (Fund vom 25.10.2026 am alten Beispiel). Hier
    wird alles davon ueberschrieben, und vorn steht eine synthetische Quelle,
    an der Voranfrage und Auskunft "nicht versandfaehig" erkennen.

    Seit 02.11.2026 auch fuer das Pruefbeispiel (`--beispiel`, `name`
    "Prüfbeispiel"): Es hatte eine eigene Quelle und hiess darunter doch
    "DGM1 … gemessen" (#141 j) — zwei Kennzeichnungen, eine davon luekenhaft.
    """
    for q in kontext["quellen"]:
        q.update({"lizenz": None, "erfunden": True})
    kontext["quellen"].insert(0, {"typ": "synthetisch", "datei": None, "sha256": None,
                                  "lizenz": None, "warnung": warnung})
    # Nach dem MUSTER, nicht Feld fuer Feld (Leitlinie B11): jede Herkunft
    # im Vokabular, die "belegt" sagt, wird platzhalter (die schwaechste
    # Herkunft der Eingaben gewinnt, DR-0020 Nachtrag II Ziff. 2); jede
    # Prosa-Herkunft und jede *_quelle sagt "erfunden". Ein Feld, das
    # kuenftig dazukommt, ist damit erfasst, ohne dass jemand daran denkt.
    # Das Feld "quelle" selbst (lod2/alkis) bleibt: es ist Struktur, keine
    # Behauptung, und neu_gerechnet() waehlt danach.
    def markiere(o):
        if isinstance(o, dict):
            for k, v in o.items():
                if k == "herkunft" and v in herkunft.BELEGT:
                    o[k] = herkunft.PLATZHALTER
                elif k.endswith("_herkunft") and isinstance(v, str):
                    o[k] = f"{herkunft.PLATZHALTER} — erfunden ({name}): {v}"
                elif k.endswith("_quelle") and isinstance(v, str):
                    o[k] = f"erfunden ({name})"
                else:
                    markiere(v)
        elif isinstance(o, list):
            for v in o:
                markiere(v)
    markiere({k: v for k, v in kontext.items() if k != "quellen"})
    kontext["bezugspunkt"]["gelaende_herkunft"] = (
        f"{herkunft.PLATZHALTER} — erfundenes Gelände ({name}), kein Messwert")
    if kontext.get("bestand"):
        kontext["bestand"]["erfunden"] = True
        for g in kontext["bestand"].get("gebaeude") or []:
            g["erfunden"] = True
    return kontext


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--flurstueck", help="GeoJSON der Grundstuecksgrenze in EPSG:25832")
    p.add_argument("--lod2", nargs="+", metavar="GML",
                   help="eine oder mehrere LoD2-CityGML-Kacheln (Geobasis NRW). "
                        "Mehrere sind noetig, wenn das Grundstueck auf einer Kachelgrenze liegt")
    p.add_argument("--alkis-gebaeude", metavar="GEOJSON",
                   help="amtliche Gebaeudeumringe (ALKIS GebaeudeBauwerk, EPSG:25832) — "
                        "erst damit erkennt die Kette, ob das Grundstueck bebaut ist. "
                        "holen.py legt die Datei als alkis-gebaeude.geojson ab")
    p.add_argument("--alkis-nutzung", metavar="GEOJSON",
                   help="tatsaechliche Nutzung (ALKIS) in EPSG:25832. Daraus "
                        "wird bestimmt, welche Grundstuecksseite an Strasse, "
                        "Weg oder Platz grenzt")
    p.add_argument("--nachbar-flurstuecke", metavar="GEOJSON",
                   help="Flurstuecke der naeheren Umgebung (EPSG:25832) — "
                        "erst damit sind GRZ und GFZ der Umgebung im Paragraph 34 bestimmbar")
    p.add_argument("--dgm", nargs="+", metavar="DATEI",
                   help="DGM1 als GeoTIFF (Geobasis NRW liefert nur noch dieses Format) "
                        "oder im aelteren XYZ-ASCII-Format. Mehrere Kacheln sind erlaubt, "
                        "wenn das Grundstueck auf einer Kachelgrenze liegt")
    p.add_argument("--besonnung-schritt", type=float, default=2.0, metavar="MIN",
                   help="Zeitschritt der Besonnungsrechnung in Minuten "
                        "(Standard 2). Feiner heisst genauer und langsamer")
    p.add_argument("--horizont-schritt", type=float, default=2.0, metavar="GRAD",
                   help="Breite eines Fachs im Horizontprofil (Standard 2 Grad). "
                        "Feiner heisst genauer und groesser; 2 Grad sind 180 Werte")
    p.add_argument("--umkreis", type=float, default=250.0, help="Radius in Meter (Standard 250)")
    p.add_argument("--gelaende-raster", type=float, default=5.0, help="Ausduennung des DGM in Meter")
    p.add_argument("--praegend-ab", type=float, default=50.0, metavar="M2",
                   help="ab welcher Grundflaeche ein Gebaeude als praegend gilt "
                        "(Standard 50 m2 — darunter Garagen und Schuppen)")
    p.add_argument("--mitte-e", type=float, default=ERFUNDENER_ORT[0],
                   help="Bezugspunkt East, nur mit --beispiel (Standard: belege.ERFUNDENER_ORT)")
    p.add_argument("--mitte-n", type=float, default=ERFUNDENER_ORT[1],
                   help="Bezugspunkt North, nur mit --beispiel (Standard: belege.ERFUNDENER_ORT)")
    p.add_argument("--beispiel", action="store_true", help="synthetischen Kontext erzeugen")
    p.add_argument("--erfunden", action="store_true",
                   help="die Eingabedateien sind erfunden (Demo-Datensatz, #134): Quellen, "
                        "Gelaende und Hoehen werden so gekennzeichnet")
    p.add_argument("--erzeugt-mit", metavar="JSON",
                   help="Fassung des erzeugenden Codes (#128), von stack-suite/fassung.py")
    p.add_argument("--erzeugt-am", metavar="JJJJ-MM-TT",
                   help="Erzeugungsdatum festschreiben. Ohne Angabe steht dort der heutige Tag "
                        "— dann ist ein neu erzeugtes Kontextmodell nicht byteweise identisch "
                        "mit dem alten, und jede Studie, die es per Hash bindet, gilt als "
                        "gegen einen anderen Kontext gezeichnet. Fuer Testdaten deshalb "
                        "festschreiben.")
    p.add_argument("--output", default="kontext.json")
    args = p.parse_args(argv)

    kontext = baue_kontext(args)
    Path(args.output).write_text(json.dumps(kontext, indent=2, ensure_ascii=False) + "\n")
    st = kontext["statistik"]
    print(f"{args.output} geschrieben")
    g = kontext["grundstueck"]
    print(f"  Grundstueck : {g['flaeche_m2']} m2 ({g['kennung']}) "
          f"[{g['flaeche_herkunft'].split(' —')[0]}]")
    abw = g.get("flaeche_abweichung_m2")
    if abw is not None and g["flaeche_m2"]:
        anteil = abs(abw) / g["flaeche_m2"]
        print(f"                gerechnet aus der Geometrie: {g['flaeche_gerechnet_m2']} m2 "
              f"({abw:+.1f} m2, {anteil * 100:.2f} %)")
        if anteil > 0.02:
            print(f"  BEFUND      : Geometrie und amtliche Flaeche weichen um mehr als 2 % "
                  f"ab. Gerechnet wird mit der amtlichen — aber eine Abweichung dieser "
                  f"Groesse heisst, dass Grenze und Buchwerk nicht zusammengehoeren. "
                  f"Vor jeder Kennzahl klaeren.")
    print(f"  Nachbarn    : {st['nachbarn']} Gebaeude, Hoehe median {st['hoehe_median_m']} m, "
          f"max {st['hoehe_max_m']} m")
    hz_ = kontext.get("horizont")
    if hz_:
        sued = (hz_.get("sektoren_grad") or {}).get("sued") or {}
        print(f"  Horizont    : Median {hz_['median_grad']:.1f} Grad, hoechstens "
              f"{hz_['hoechster_grad']:.1f} Grad"
              + (f" · nach Sueden im Mittel {sued['mittel']:.1f} Grad" if sued else ""))
        ohne_ = hz_["gebaeude_gesamt"] - hz_["gebaeude_mit_dachflaechen"]
        print(f"                {hz_['gebaeude_mit_dachflaechen']} von "
              f"{hz_['gebaeude_gesamt']} Nachbarn mit echten Dachflaechen"
              + (f", {ohne_} als Quader (verschatten dort zu viel)"
                 if ohne_ else " — keiner als Quader"))
    bs_ = kontext.get("besonnung")
    if bs_:
        teile = []
        for name_, nett in (("tagundnachtgleiche", "21.03."), ("17_januar", "17.01."),
                            ("21_juni", "21.06."), ("21_dezember", "21.12.")):
            e_ = bs_.get(name_)
            if e_:
                teile.append(f"{nett} {e_['besonnungsdauer_h']:.1f} von "
                             f"{e_['astronomisch_moeglich_h']:.1f} h")
        print("  Besonnung   : " + " · ".join(teile))
        vb_ = vermerk_bestand(kontext.get("bestand"))
        if vb_:
            print("                " + vb_)
        print("                Geometrie, kein Nachweis — welche Schwelle gilt, "
              "sagt dieses Werkzeug nicht")
    b = kontext.get("bestand") or {}
    if not b:
        pass
    elif b.get("bebaut") is None:
        print("  Bestand     : unbekannt — ohne ALKIS-Gebaeude und ohne LoD2 "
              "laesst sich nicht sagen, ob hier schon etwas steht")
    elif b["bebaut"]:
        grad = b.get("ueberbauungsgrad")
        print(f"  Bestand     : bebaut — {b['anzahl']} Gebaeude, "
              f"{b.get('grundflaeche_m2')} m2 Grundflaeche"
              + (f", Ueberbauungsgrad {grad:.0%}" if grad else "")
              + (f", Stand ALKIS {b['stand_alkis']}" if b.get("stand_alkis") else ""))
        if b.get("funktionen"):
            print(f"                {', '.join(b['funktionen'])}")
        if b.get("auf_der_grenze"):
            print(f"                {len(b['auf_der_grenze'])} Gebaeude stehen "
                  f"auf der Grundstuecksgrenze")
    else:
        print("  Bestand     : unbebaut nach ALKIS/LoD2")
    print(f"  davon praegend (ab {st['praegend_ab_m2']:.0f} m2): {st['gebaeude_praegend']}, "
          f"Hoehe median {st['hoehe_median_praegend_m']} m, max {st['hoehe_max_praegend_m']} m")
    bp = kontext["bezugspunkt"]
    print(f"  Gelaende    : {len(kontext['gelaende']['punkte'])} Punkte im "
          f"{args.gelaende_raster}-m-Raster · Hoehenbezug {bp['gelaende_m_nhn']} m NHN "
          f"({bp['gelaende_herkunft']})")
    nachbar_liste = kontext.get("nachbar_flurstuecke") or []
    if nachbar_liste:
        print(f"  Nachbar-Flurstuecke: {len(nachbar_liste)}")
    else:
        print("  Nachbar-Flurstuecke: keine — im Paragraph 34 bleiben GRZ und GFZ der "
              "Umgebung unbestimmt")
    if erfunden(kontext):
        print("  WARNUNG     : synthetische Daten, kein Nachweiswert")
    return 0


if __name__ == "__main__":
    sys.exit(main())
