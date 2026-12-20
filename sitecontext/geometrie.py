"""Geometrie und Koordinaten — die nachrechenbare Grundlage.

Diese Funktionen sind bewusst klein, ohne Abhängigkeiten und einzeln prüfbar:
Flächenformel, Ringorientierung, Schwerpunkt, Streifenintegration und die
Rücktransformation von UTM32 nach WGS84. Eine Flächenberechnung, die niemand
nachrechnen kann, taugt nicht als Grundlage für einen Nachweis — deshalb liegt
sie hier und nicht im Innern eines größeren Moduls.

Nur Standardbibliothek. Keine Datei-, Netz- oder Formatabhängigkeit.
"""
from __future__ import annotations

import math

_A = 6378137.0
_F = 1 / 298.257223563
_E2 = _F * (2 - _F)
_K0 = 0.9996


def utm32_zu_wgs84(easting: float, northing: float) -> tuple[float, float]:
    """UTM-Koordinate (Zone 32N) in (lon, lat) in Grad."""
    x = easting - 500000.0
    y = northing
    e2, a = _E2, _A
    ep2 = e2 / (1 - e2)
    m = y / _K0
    mu = m / (a * (1 - e2 / 4 - 3 * e2**2 / 64 - 5 * e2**3 / 256))
    e1 = (1 - math.sqrt(1 - e2)) / (1 + math.sqrt(1 - e2))
    phi1 = (
        mu
        + (3 * e1 / 2 - 27 * e1**3 / 32) * math.sin(2 * mu)
        + (21 * e1**2 / 16 - 55 * e1**4 / 32) * math.sin(4 * mu)
        + (151 * e1**3 / 96) * math.sin(6 * mu)
        + (1097 * e1**4 / 512) * math.sin(8 * mu)
    )
    c1 = ep2 * math.cos(phi1) ** 2
    t1 = math.tan(phi1) ** 2
    n1 = a / math.sqrt(1 - e2 * math.sin(phi1) ** 2)
    r1 = a * (1 - e2) / (1 - e2 * math.sin(phi1) ** 2) ** 1.5
    d = x / (n1 * _K0)
    lat = phi1 - (n1 * math.tan(phi1) / r1) * (
        d**2 / 2
        - (5 + 3 * t1 + 10 * c1 - 4 * c1**2 - 9 * ep2) * d**4 / 24
        + (61 + 90 * t1 + 298 * c1 + 45 * t1**2 - 252 * ep2 - 3 * c1**2) * d**6 / 720
    )
    lon = math.radians(9.0) + (
        d
        - (1 + 2 * t1 + c1) * d**3 / 6
        + (5 - 2 * c1 + 28 * t1 - 3 * c1**2 + 8 * ep2 + 24 * t1**2) * d**5 / 120
    ) / math.cos(phi1)
    return math.degrees(lon), math.degrees(lat)



def flaeche(ring: list[list[float]]) -> float:
    """Polygonfläche nach Gauß (Schnürsenkelformel), immer positiv."""
    s = 0.0
    for i in range(len(ring)):
        x1, y1 = ring[i]
        x2, y2 = ring[(i + 1) % len(ring)]
        s += x1 * y2 - x2 * y1
    return abs(s) / 2



def ring_ccw(ring: list[list[float]]) -> list[list[float]]:
    """Ring gegen den Uhrzeigersinn orientieren.

    LoD2-Grundflaechen kommen in beiden Umlaufrichtungen vor. Ohne
    Normalisierung zeigt die Deckflaeche im 3D-Renderer nach innen und
    verschwindet. Einmal hier normalisiert, gilt es fuer alle Verbraucher.
    """
    s = 0.0
    for i in range(len(ring)):
        x1, y1 = ring[i]
        x2, y2 = ring[(i + 1) % len(ring)]
        s += x1 * y2 - x2 * y1
    return ring if s >= 0 else list(reversed(ring))



def schwerpunkt(ring: list[list[float]]) -> tuple[float, float]:
    a = flaeche(ring)
    if a == 0:
        return ring[0][0], ring[0][1]
    cx = cy = 0.0
    for i in range(len(ring)):
        x1, y1 = ring[i]
        x2, y2 = ring[(i + 1) % len(ring)]
        kreuz = x1 * y2 - x2 * y1
        cx += (x1 + x2) * kreuz
        cy += (y1 + y2) * kreuz
    s = 0.0
    for i in range(len(ring)):
        x1, y1 = ring[i]
        x2, y2 = ring[(i + 1) % len(ring)]
        s += x1 * y2 - x2 * y1
    return cx / (3 * s), cy / (3 * s)



def _intervalle(polygone: list[list[list[float]]], x: float) -> list[list[float]]:
    """Vereinigte y-Abschnitte, die eine Senkrechte bei x in den Polygonen schneidet."""
    roh = []
    for poly in polygone:
        treffer = []
        n = len(poly)
        for i in range(n):
            ax, ay = poly[i]
            bx, by = poly[(i + 1) % n]
            if (ax <= x < bx) or (bx <= x < ax):
                treffer.append(ay + (x - ax) / (bx - ax) * (by - ay))
        treffer.sort()
        for i in range(0, len(treffer) - 1, 2):
            roh.append([treffer[i], treffer[i + 1]])
    roh.sort()
    zusammen: list[list[float]] = []
    for a, b in roh:
        if zusammen and a <= zusammen[-1][1]:
            zusammen[-1][1] = max(zusammen[-1][1], b)
        else:
            zusammen.append([a, b])
    return zusammen



def _bbox(polygone: list[list[list[float]]]) -> tuple[float, float, float, float]:
    xs = [p[0] for poly in polygone for p in poly]
    ys = [p[1] for poly in polygone for p in poly]
    return min(xs), min(ys), max(xs), max(ys)



def schnitt_flaeche(a: list[list[list[float]]], b: list[list[list[float]]],
                    schritt: float = 0.05) -> float:
    """Gemeinsame Fläche zweier Polygonmengen — Streifenintegration.

    Gebraucht für die überbaute Fläche je Nachbargrundstück: ein Gebäude kann
    über die Flurstücksgrenze reichen (Reihenhaus, Doppelhaus), und dann wäre
    die Zuordnung über den Schwerpunkt falsch. Fehler bei 5-cm-Streifen: wenige
    Zehntel Quadratmeter.
    """
    if not a or not b:
        return 0.0
    ax0, ay0, ax1, ay1 = _bbox(a)
    bx0, by0, bx1, by1 = _bbox(b)
    if ax1 <= bx0 or bx1 <= ax0 or ay1 <= by0 or by1 <= ay0:
        return 0.0                                  # Umgebende Rechtecke berühren sich nicht
    x0, x1 = max(ax0, bx0), min(ax1, bx1)
    gesamt = 0.0
    x = x0 + schritt / 2
    while x < x1:
        ia, ib = _intervalle(a, x), _intervalle(b, x)
        if ia and ib:
            for u0, u1 in ia:
                for v0, v1 in ib:
                    unten, oben = max(u0, v0), min(u1, v1)
                    if oben > unten:
                        gesamt += (oben - unten) * schritt
        x += schritt
    return gesamt




# Namen, die anderswo gebraucht werden, ohne Unterstrich:
intervalle = _intervalle
bbox = _bbox
