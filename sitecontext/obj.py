#!/usr/bin/env python3
"""Kontextgeometrie als OBJ — fuer Renderings und jedes 3D-Programm.

**Warum OBJ und nicht glTF.** Nicht weil es moderner waere, sondern weil man
eine OBJ-Datei im Texteditor lesen und von Hand nachrechnen kann. Bei einem
Format, dessen Fehler man nur im Bild sieht, haette dieses Projekt kein
Mittel, den Fehler zu finden — und die Erfahrung dieser Wochen ist, dass die
Fehler nicht im Format liegen, sondern in der Geometrie davor. glTF kann
danach kommen.

**Das Koordinatensystem steht im Dateikopf und wird nicht stillschweigend
gedreht.**

* `x` nach Osten, `y` nach Norden, `z` nach oben, in Metern (Z-up).
* Nullpunkt ist der Bezugspunkt des Flurstuecks; `z = 0` liegt auf dessen
  Gelaendehoehe. Der zugehoerige NHN-Wert steht im Kopf, damit sich jeder
  Punkt zurueckrechnen laesst.
* Wer ein Programm benutzt, das Y oben erwartet (three.js, manche
  glTF-Ketten), nimmt `--yup`. Dann werden die Achsen getauscht, und auch
  das steht im Kopf. Eine stille Drehung gibt es nicht.

**Datenklasse.** Die Geometrie eines echten Grundstuecks laesst den Standort
erkennen. Eine Ausgabe aus echten Daten ist damit K2 und traegt das im Kopf
(DR-0012). Nur der synthetische Beispielkontext ist K1.
"""
from __future__ import annotations

import argparse
import math
import json
import sys
from pathlib import Path

try:                                    # als Paket (sitecontext.obj)
    from .belege import erfunden
except ImportError:                     # als Skript (python obj.py)
    from belege import erfunden

try:
    from .belege import erfunden
except ImportError:                                    # pragma: no cover
    from belege import erfunden                        # type: ignore

# Name -> (Farbe, Deckkraft). Bewusst dieselbe Lesart wie in der Oberflaeche:
# Nachbarschaft grau, Bestand warm, Entwurf hell. Wer rendert, tauscht sie
# ohnehin aus; wichtig ist, dass die Gruppen getrennt sind.
# Welche ALKIS-Nutzungsart welches Material bekommt. Was hier nicht steht,
# bleibt `gelaende` — eine Nutzungsart, die niemand eingeordnet hat, wird
# nicht geraten, sondern neutral eingefaerbt.
BODEN_JE_NUTZART = {
    "Straßenverkehr": "gelaende_strasse",
    "Weg": "gelaende_weg",
    "Platz": "gelaende_platz",
    "Fließgewässer": "gelaende_wasser",
    "Stehendes Gewässer": "gelaende_wasser",
    "Hafenbecken": "gelaende_wasser",
    "Schiffsverkehr": "gelaende_wasser",
    "Gehölz": "gelaende_gehoelz",
    "Wald": "gelaende_gehoelz",
    "Sport-, Freizeit- und Erholungsfläche": "gelaende_gruen",
    "Friedhof": "gelaende_gruen",
    "Landwirtschaft": "gelaende_gruen",
    "Grünland": "gelaende_gruen",
    "Wohnbaufläche": "gelaende_bebaut",
    "Fläche gemischter Nutzung": "gelaende_bebaut",
    "Industrie- und Gewerbefläche": "gelaende_bebaut",
    "Fläche besonderer funktionaler Prägung": "gelaende_bebaut",
}

MATERIALIEN = {
    "gelaende":          ((0.62, 0.64, 0.58), 1.0),
    "gelaende_strasse":  ((0.30, 0.30, 0.31), 1.0),
    "gelaende_weg":      ((0.52, 0.50, 0.46), 1.0),
    "gelaende_platz":    ((0.45, 0.45, 0.45), 1.0),
    "gelaende_wasser":   ((0.24, 0.42, 0.56), 1.0),
    "gelaende_gehoelz":  ((0.25, 0.40, 0.22), 1.0),
    "gelaende_gruen":    ((0.44, 0.56, 0.33), 1.0),
    "gelaende_bebaut":   ((0.58, 0.57, 0.52), 1.0),
    "grundstueck":   ((0.10, 0.50, 0.22), 1.0),
    "nachbarn":      ((0.55, 0.58, 0.62), 1.0),
    "nachbardach":   ((0.48, 0.51, 0.55), 1.0),
    "bestand":       ((0.59, 0.46, 0.34), 1.0),
    "bestanddach":   ((0.52, 0.40, 0.28), 1.0),
    "entwurf":       ((0.88, 0.88, 0.86), 1.0),
    "entwurfdach":   ((0.74, 0.74, 0.72), 1.0),
}


class Netz:
    """Punkte und Flaechen, nach Gruppe und Material sortiert."""

    def __init__(self) -> None:
        self.punkte: list[tuple[float, float, float]] = []
        self.flaechen: list[tuple[list[int], str, str]] = []
        self._bekannt: dict[tuple[float, float, float], int] = {}

    def _punkt(self, p) -> int:
        schluessel = (round(float(p[0]), 3), round(float(p[1]), 3),
                      round(float(p[2]), 3))
        if schluessel not in self._bekannt:
            self.punkte.append(schluessel)
            self._bekannt[schluessel] = len(self.punkte)   # OBJ zaehlt ab 1
        return self._bekannt[schluessel]

    def flaeche(self, punkte, gruppe: str, material: str) -> None:
        """Eine Fläche — ohne doppelte Punkte (#199 Nr. 3, 16.11.2026).

        Ein Viereck, dessen Ecke auf der Traufe endet, ist ein Dreieck. Bis
        dahin stand es als `f 77 78 79 77` im OBJ und genauso im gbXML
        (Importtest 15.11.2026: „entartete Flächen“). Aufeinanderfolgende
        gleiche Punkte (auf den Millimeter des Netzes, wie `_punkt`), auch über
        das Ende hinweg, fallen hier weg — an der einen Stelle, an der jede
        Fläche entsteht. Bleiben weniger als drei, ist es keine Fläche.
        """
        ecken = []
        for p in punkte:
            i = self._punkt(p)
            if not ecken or ecken[-1] != i:
                ecken.append(i)
        while len(ecken) > 1 and ecken[0] == ecken[-1]:
            ecken.pop()
        if len(ecken) < 3:
            return
        self.flaechen.append((ecken, gruppe, material))

    def prisma(self, ring, unten: float, oben: float, gruppe: str,
               material: str, deckel: bool = True) -> None:
        """Waende senkrecht hochziehen, oben schliessen.

        Der Boden bleibt offen: er liegt im Gelaende, waere nie zu sehen und
        wuerde dort mit der Gelaendeflaeche um dieselbe Ebene streiten.
        """
        if len(ring) < 3 or oben <= unten:
            return
        n = len(ring)
        for i in range(n):
            a, b = ring[i], ring[(i + 1) % n]
            self.flaeche([[a[0], a[1], unten], [b[0], b[1], unten],
                          [b[0], b[1], oben], [a[0], a[1], oben]], gruppe, material)
        if deckel:
            self.flaeche([[p[0], p[1], oben] for p in ring], gruppe, material)

    def raster(self, punkte, raster_m: float, null: float, gruppe: str,
               material, boden=None) -> int:
        """Ein regelmaessiges Punktraster als Flaeche.

        Gezeichnet wird nur dort, wo alle vier Ecken einer Masche da sind —
        am Rand und in Luecken entsteht kein Dreieck. Eine Luecke zu fuellen
        hiesse, Gelaende zu erfinden, das niemand gemessen hat.
        """
        if not punkte or raster_m <= 0:
            return 0
        feld = {}
        for p in punkte:
            feld[(round(p["x"] / raster_m), round(p["y"] / raster_m))] = p
        gezeichnet = 0
        for (i, j), p in feld.items():
            q = feld.get((i + 1, j))
            r = feld.get((i + 1, j + 1))
            s = feld.get((i, j + 1))
            if not (q and r and s):
                continue
            ecken = [[p["x"], p["y"], p["z"] - null], [q["x"], q["y"], q["z"] - null],
                     [r["x"], r["y"], r["z"] - null], [s["x"], s["y"], s["z"] - null]]
            # Die Masche bekommt das Material der Nutzungsflaeche unter
            # ihrer Mitte. Das ist grob — eine Strasse von sechs Metern
            # liegt im Fuenfmeterraster als ein bis zwei Reihen Kacheln da,
            # mit Treppenstufen am Rand. Dafuer liegt sie richtig auf dem
            # Gelaende, ohne zweite Flaeche und ohne Flimmern.
            art = material
            if boden is not None:
                art = boden((p["x"] + r["x"]) / 2.0, (p["y"] + r["y"]) / 2.0)
            self.flaeche(ecken, gruppe, art)
            gezeichnet += 1
        return gezeichnet


# Wie fein die Wandoberkante dem Dach folgt. Verfeinert wird nur dort, wo
# sie sich wirklich aendert: an einer geraden Traufe bleibt es bei einer
# Flaeche, an einem Giebel entstehen so viele, wie die Schraege braucht.
_GIEBEL_TOLERANZ_M = 0.05
_GIEBEL_TIEFE = 5          # hoechstens 32 Stuecke je Wand


def nach_aussen(punkte: list, innen: tuple[float, float, float]) -> list:
    """Dreht eine Flaeche so, dass ihre Normale vom Koerper weg zeigt.

    Ein Renderer schattiert nach der Normalen. Zeigt sie nach innen, wird
    die Flaeche schwarz oder verschwindet, und das Volumen stimmt nicht —
    beim Satteldach zeigte genau eine der beiden Dachhaelften nach innen,
    weil `dach.geometrie()` die Punkte fuer die Zeichnung reiht und nicht
    fuer einen Koerper. Im Bild faellt das erst im Rendern auf.

    Geprueft wird gegen einen Punkt im Inneren: zeigt die Normale zu ihm
    hin, wird die Reihenfolge umgedreht.
    """
    if len(punkte) < 3:
        return punkte
    nx = ny = nz = 0.0
    cx = cy = cz = 0.0
    n = len(punkte)
    for i in range(n):
        a, b = punkte[i], punkte[(i + 1) % n]
        nx += (a[1] - b[1]) * (a[2] + b[2])
        ny += (a[2] - b[2]) * (a[0] + b[0])
        nz += (a[0] - b[0]) * (a[1] + b[1])
        cx += a[0] / n
        cy += a[1] / n
        cz += a[2] / n
    if (nx * (cx - innen[0]) + ny * (cy - innen[1])
            + nz * (cz - innen[2])) < 0.0:
        return list(reversed(punkte))
    return punkte


def _ebene(flaeche: list[list[float]]) -> tuple[float, float, float] | None:
    """z = a*x + b*y + c fuer eine Dachflaeche. None, wenn sie senkrecht steht."""
    # Newell-Normale. Steht die Flaeche exakt senkrecht, ist sie kein
    # Hoehenfeld und faellt heraus. Fast senkrechte Flaechen bleiben
    # drin — im LoD2-Bestand sind das schmale Streifen an Verspruengen,
    # und sie auszusortieren hinterliesse dort ein Loch. Gegen ihre fast
    # unendliche Steigung hilft nicht das Aussortieren, sondern die
    # Schranke in `_wand_bis_dach`: keine Wand wird hoeher als ihr
    # Gebaeude.
    nx = ny = nz = 0.0
    n = len(flaeche)
    for i in range(n):
        a, b = flaeche[i], flaeche[(i + 1) % n]
        nx += (a[1] - b[1]) * (a[2] + b[2])
        ny += (a[2] - b[2]) * (a[0] + b[0])
        nz += (a[0] - b[0]) * (a[1] + b[1])
    laenge = math.sqrt(nx * nx + ny * ny + nz * nz)
    if laenge < 1e-9:
        return None
    (x1, y1, z1), (x2, y2, z2) = flaeche[0][:3], flaeche[1][:3]
    for q in flaeche[2:]:
        x3, y3, z3 = q[:3]
        nenner = ((y2 - y1) * (x3 - x1) - (y3 - y1) * (x2 - x1))
        if abs(nenner) < 1e-9:
            continue
        b = ((z2 - z1) * (x3 - x1) - (z3 - z1) * (x2 - x1)) / nenner
        a = ((z2 - z1) - b * (y2 - y1)) / (x2 - x1) if abs(x2 - x1) > 1e-9 else \
            ((z3 - z1) - b * (y3 - y1)) / (x3 - x1) if abs(x3 - x1) > 1e-9 else None
        if a is None:
            continue
        return a, b, z1 - a * x1 - b * y1
    return None


def _im_umriss(x: float, y: float, ring: list) -> bool:
    drin = False
    n = len(ring)
    for i in range(n):
        ax, ay = ring[i][0], ring[i][1]
        bx, by = ring[(i + 1) % n][0], ring[(i + 1) % n][1]
        if (ay > y) != (by > y):
            if x < ax + (y - ay) * (bx - ax) / (by - ay):
                drin = not drin
    return drin


def _dach_ueber(x: float, y: float, px: float, py: float,
                ebenen: list, grund: float) -> float:
    """Hoechste Dachflaeche ueber (x, y). Ohne Treffer: `grund`.

    Gesucht wird bei (px, py) — einem Punkt ein paar Zentimeter INNERHALB
    des Gebaeudes —, gerechnet wird an (x, y) auf der Wandlinie selbst.
    Der Grund ist ein Fehler, der genau so aussah, wie er aussehen musste:
    Eine Probe exakt auf der Dachkante faellt im Punkt-in-Polygon-Test mal
    hinein und mal heraus. Am Westgiebel lief sie hinein und die Wand stieg
    bis zum First; am Ostgiebel lief sie heraus und die Wand blieb an der
    Traufe stehen. Dasselbe Haus, zwei verschiedene Giebel.
    """
    hoch = None
    for flaeche, ebene in ebenen:
        if ebene is None or not _im_umriss(px, py, flaeche):
            continue
        z = ebene[0] * x + ebene[1] * y + ebene[2]
        if hoch is None or z > hoch:
            hoch = z
    return grund if hoch is None else max(hoch, grund)


def _wand_bis_dach(netz: "Netz", ring: list, unten: float, traufe: float,
                   dachflaechen: list, gruppe: str, material: str,
                   hoechstens: float | None = None, innere_stufen: bool = True) -> None:
    """Waende bis unter das Dach ziehen — Giebel eingeschlossen.

    Bis zum 18.10.2026 endete jede Wand an der Traufe, und darueber lag das
    Dach: zwischen beidem klaffte an jedem Giebel ein Dreieck. Im Bild sah
    man schwarze Loecher, und ein Renderer sieht durch das Haus hindurch —
    Licht faellt hinein, Schatten stimmen nicht.

    Geschlossen wird es ohne Formwissen: Das Dach ist ein Hoehenfeld, die
    Wandoberkante folgt ihm. Verfeinert wird nur dort, wo sich die Hoehe
    wirklich aendert — eine gerade Traufe bleibt eine Flaeche, ein Giebel
    bekommt so viele, wie die Schraege braucht. Das taugt fuer das
    Satteldach des Entwurfs genauso wie fuer die vermessene LoD2-Form des
    Nachbarn, und es taeuscht keine Genauigkeit vor: wo kein Dach ueber der
    Wand liegt, bleibt es bei der Traufe.
    """
    if not dachflaechen:
        return
    ebenen = [(f, _ebene(f)) for f in dachflaechen if len(f) >= 3]

    # Wie weit die Probe nach innen rueckt. Gross genug, um die Kante
    # sicher zu verlassen, klein genug, um keine Form zu veraendern.
    einrueckung = 0.05
    mitte_x = sum(p[0] for p in ring) / len(ring)
    mitte_y = sum(p[1] for p in ring) / len(ring)
    innen = (mitte_x, mitte_y, (unten + traufe) / 2.0)

    # Die Wand kann nie hoeher werden als das Gebaeude. Ohne diese Schranke
    # schossen einzelne Nachbarn als Nadeln in den Himmel: getestet wird die
    # Zugehoerigkeit zu einer Dachflaeche ein paar Zentimeter neben dem
    # Wandpunkt, gerechnet wird an der Wand — bei einer steilen Flaeche sind
    # das Meter. Die Firsthoehe aus den Daten setzt dem ein Ende.
    deckel = hoechstens if hoechstens is not None else traufe + 1e9

    def hoehe(x, y):
        dx, dy = mitte_x - x, mitte_y - y
        laenge = math.hypot(dx, dy) or 1.0
        return min(deckel,
                   _dach_ueber(x, y, x + dx / laenge * einrueckung,
                               y + dy / laenge * einrueckung, ebenen, traufe))

    def flaeche(ax, ay, az, bx, by, bz):
        if max(az, bz) <= unten + 1e-6:
            return
        netz.flaeche(nach_aussen([[ax, ay, unten], [bx, by, unten],
                                  [bx, by, bz], [ax, ay, az]], innen),
                     gruppe, material)

    def teilstelle(ax, ay, az, bx, by, bz):
        """Wo im Stück a–b die Dachhöhe springt — und die Höhen links und rechts.

        #199 (16.11.2026): Nach der letzten Teilung blieb an einer Höhenstufe
        ein schräges Stück über eine Wandlänge / 32 — an der Fixture (Stufe
        6 → 9 m, Wand 10 m) 0,47 m² je Wand zu viel. Gesucht wird durch
        Halbieren; dort wird geteilt, mit den echten Höhen dicht daneben. Bei
        einem stetigen Verlauf (First) liegen beide gleich, und zwei Trapeze
        sind nie schlechter als eines — eine Unterscheidung braucht es nicht
        (eine Probe, die sie verlangte, konnte nicht rot werden).
        """
        lo, hi = 0.0, 1.0
        for _ in range(40):
            t = (lo + hi) / 2.0
            zt = hoehe(ax + t * (bx - ax), ay + t * (by - ay))
            if abs(zt - az) <= abs(zt - bz):
                lo = t
            else:
                hi = t
        t = (lo + hi) / 2.0
        d = 1e-4 / max(math.hypot(bx - ax, by - ay), 1e-9)
        return (t, hoehe(ax + (t - d) * (bx - ax), ay + (t - d) * (by - ay)),
                hoehe(ax + (t + d) * (bx - ax), ay + (t + d) * (by - ay)))

    def stueck(ax, ay, az, bx, by, bz, tiefe):
        mx, my = (ax + bx) / 2.0, (ay + by) / 2.0
        mz = hoehe(mx, my)
        if abs(mz - (az + bz) / 2.0) > _GIEBEL_TOLERANZ_M:
            if tiefe < _GIEBEL_TIEFE:
                stueck(ax, ay, az, mx, my, mz, tiefe + 1)
                stueck(mx, my, mz, bx, by, bz, tiefe + 1)
                return
            t, links, rechts = teilstelle(ax, ay, az, bx, by, bz)
            sx, sy = ax + t * (bx - ax), ay + t * (by - ay)
            flaeche(ax, ay, az, sx, sy, links)
            flaeche(sx, sy, rechts, bx, by, bz)
            return
        flaeche(ax, ay, az, bx, by, bz)

    n = len(ring)
    for i in range(n):
        a, b = ring[i], ring[(i + 1) % n]
        # #202 G1 (21.11.2026): Liegt der Dachrand über dieser Kante (nach dem
        # Heften genau, roh bis UMRISS_NAHE daneben), ist er die Oberkante der
        # Wand — Stück für Stück, mit den Höhen des Rands. Das schließt das
        # Netz ohne Lücke und trägt gefaltete Flächen (eine Ebene aus den
        # ersten drei Punkten gab dort überall die Höhe des flachen Teils) und
        # Rücksprünge (die Probe zur Gebäudemitte fiel dort neben das Dach,
        # die Wand blieb an der Traufe). Nur wo kein Rand über der Kante
        # liegt, sucht die Höhe wie bisher.
        rand, frei_t = _rand_ueber_kante(a, b, dachflaechen, UMRISS_NAHE)
        for t0, z0, t1, z1 in rand:
            # Kreuzt das Randstück den Deckel, wird es dort geteilt. Beide
            # Enden zu kappen und gerade zu verbinden schnitt am Giebel eine
            # Schräge statt der Spitze ab (Satteldach, Deckel 0,5 m unter dem
            # First: 4,0 statt 0,51 m²; Chat 01, sechstes Blatt, 21.11.2026).
            stuecke = [(t0, z0, t1, z1)]
            if (z0 - deckel) * (z1 - deckel) < 0:
                tm = t0 + (deckel - z0) / (z1 - z0) * (t1 - t0)
                stuecke = [(t0, z0, tm, deckel), (tm, deckel, t1, z1)]
            for u0, w0, u1, w1 in stuecke:
                flaeche(a[0] + u0 * (b[0] - a[0]), a[1] + u0 * (b[1] - a[1]), min(deckel, w0),
                        a[0] + u1 * (b[0] - a[0]), a[1] + u1 * (b[1] - a[1]), min(deckel, w1))
        for t0, t1 in frei_t:
            ax_, ay_ = a[0] + t0 * (b[0] - a[0]), a[1] + t0 * (b[1] - a[1])
            bx_, by_ = a[0] + t1 * (b[0] - a[0]), a[1] + t1 * (b[1] - a[1])
            # Knapp innerhalb der Ecke abgetastet: genau auf der Ecke ist die
            # Zugehoerigkeit zu einer Dachflaeche mehrdeutig.
            stueck(ax_, ay_, hoehe(ax_, ay_), bx_, by_, hoehe(bx_, by_), 0)
    if innere_stufen:
        _innere_stufen(netz, ring, traufe, dachflaechen, gruppe, material, innen)


def _rand_ueber_kante(a, b, dachflaechen: list, toleranz: float):
    """Die Stücke des Dachrands, die über der Umrisskante a–b liegen.

    Eine Dachkante gehört dazu, wenn beide Enden höchstens `toleranz` neben
    der Linie a–b liegen; ihr Stück wird auf a–b projiziert (Parameter 0..1),
    die Höhe linear entlang der Dachkante. Überlappen sich Stücke, gilt das
    höhere. Gibt [(t0, z0, t1, z1)] und die Lücken [(t0, t1)] zurück.
    """
    dx, dy = b[0] - a[0], b[1] - a[1]
    l2 = dx * dx + dy * dy
    if l2 < 1e-12:
        return [], []
    l = math.sqrt(l2)
    stuecke = []
    for f in dachflaechen:
        for i in range(len(f)):
            p, q = f[i], f[(i + 1) % len(f)]
            tp = ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / l2
            tq = ((q[0] - a[0]) * dx + (q[1] - a[1]) * dy) / l2
            dp = abs((p[0] - a[0]) * dy - (p[1] - a[1]) * dx) / l
            dq = abs((q[0] - a[0]) * dy - (q[1] - a[1]) * dx) / l
            if dp > toleranz or dq > toleranz or abs(tq - tp) * l < 1e-3:
                continue
            lo, hi = max(0.0, min(tp, tq)), min(1.0, max(tp, tq))
            if hi - lo < 1e-6:
                continue

            def z_bei(t, p=p, q=q, tp=tp, tq=tq):
                return p[2] + (q[2] - p[2]) * (t - tp) / (tq - tp)
            stuecke.append((lo, z_bei(lo), hi, z_bei(hi)))
    if not stuecke:
        return [], [(0.0, 1.0)]
    # Bruchstellen: alle Enden; je Abschnitt das höchste überdeckende Stück.
    stellen = sorted({0.0, 1.0} | {s[0] for s in stuecke} | {s[2] for s in stuecke})
    raus, luecken = [], []
    for u, v in zip(stellen, stellen[1:]):
        if v - u < 1e-9:
            continue
        m = (u + v) / 2
        decken = [s for s in stuecke if s[0] <= m <= s[2]]
        if not decken:
            if luecken and abs(luecken[-1][1] - u) < 1e-9:
                luecken[-1] = (luecken[-1][0], v)
            else:
                luecken.append((u, v))
            continue

        def z(s, t):
            return s[1] + (s[3] - s[1]) * (t - s[0]) / (s[2] - s[0]) if s[2] > s[0] else s[1]
        best = max(decken, key=lambda s: z(s, m))
        raus.append((u, z(best, u), v, z(best, v)))
    return raus, luecken


# Wie nah am Umriss etwas als „am Umriss“ gilt — für die Versprünge (#199
# Nr. 2) und für das Heften des Dachs im Bestandsexport (#199 iii), eine
# Konstante für beide (Chat 01, 16.11.2026). Gemessen an fünf echten
# LoD2-Körpern: Die Dachkanten sitzen 4 bis 6 cm neben dem Umriss; echte
# Versprünge liegen Meter im Inneren. Bis dahin 5 cm — genau an der Messung —,
# und die Giebeldreiecke kamen als „Versprünge“ doppelt in die Wandfläche
# (Importtest 15.11.2026: +20,6 m², A/V 0,77 statt 0,73). Das Browser-
# Gegenstück (`schuerzenVon`) kennt weder den Test noch das Heften: der
# Körper reicht dort bis zur Traufe, jede freie Dachkante bekommt eine Schürze.
UMRISS_NAHE = 0.10


def _auf_grundriss(p, q, ring, toleranz: float = UMRISS_NAHE) -> bool:
    """Liegt die Dachkante p–q auf ganzer Länge am Grundriss?

    Geprüft an fünf Punkten entlang der Kante gegen den ganzen Umriss, nicht
    nur an den Enden gegen eine Kante. Die Enden allein genügen nicht: Ein
    echter Versprung, der von einer Fassade quer durchs Haus zur anderen
    läuft, hat beide Enden auf dem Umriss und liegt trotzdem innen. Und
    „dieselbe Kante“ war zu eng: Am Giebel endet die Dachkante oft an der
    Nachbarkante, und das Dreieck galt als Versprung.
    """
    n = len(ring)

    def abstand(x, a, b):
        dx, dy = b[0] - a[0], b[1] - a[1]
        l2 = dx * dx + dy * dy
        t = 0.0 if not l2 else max(0.0, min(1.0, ((x[0] - a[0]) * dx + (x[1] - a[1]) * dy) / l2))
        return math.hypot(x[0] - a[0] - t * dx, x[1] - a[1] - t * dy)

    def am_rand(x):
        return min(abstand(x, ring[i], ring[(i + 1) % n]) for i in range(n)) <= toleranz
    return all(am_rand([p[0] + t * (q[0] - p[0]), p[1] + t * (q[1] - p[1])])
               for t in (0.0, 0.25, 0.5, 0.75, 1.0))


# Wie nah zwei Dachkanten aneinander liegen dürfen, um als **eine** gemeinsame
# Kante zu gelten (#199 Fehler 2, Chat 01 17.11.2026). Bis dahin wurden die
# Punkte auf ganze Zentimeter gerundet und gleichgesetzt — eine Rundung, keine
# Toleranz (Chat 01, 16.11.2026): Am Objekt des Gründers lagen die zwei
# Firstpunkte eines Satteldachs 1 und 2 cm auseinander (9,07 gegen 9,09 m),
# beide Firsthälften galten als freie Kante im Inneren, und von jeder ging eine
# Wand bis zur Traufe: +84 m² Außenwand, Netz 1106 statt 395 m³. Gemessen
# (17.11.2026, nur zwei Läufe mit mehreren Dachflächen je Körper): 2 Paare
# deckungsgleich, 2 Paare bei 1–2 cm, keines zwischen 2 und 20 cm. 5 cm
# vorläufig, bis mehr Läufe die Lücke bestätigen; der Bestandsexport meldet
# je Körper, was mit Toleranz zusammengelegt wurde. Ein echter Versprung unter
# 5 cm Höhe fällt dadurch weg — Wandfläche in der Größe von Zentimetern.
DACHKANTE_NAHE = 0.05


def freie_dachkanten(dachflaechen: list, toleranz: float = DACHKANTE_NAHE):
    """Dachkanten(-stücke), die kein anderes Dachstück teilt — mit Toleranz.

    Eine Kante gilt so weit als geteilt, wie Kanten anderer Flächen auf
    derselben Linie im Raum (Abstand ihrer Enden zur Linie höchstens
    `toleranz`) sie überdecken. Bis 21.11.2026 zählte nur eine Kante mit
    paarweise passenden Enden: ein First, den eine Gaube auf der einen Seite
    in drei Stücke teilt (T-Stoß), galt dann ganz als frei, und das Netz zog
    vom First eine Wand bis zur Traufe (Referenzlage Gaube +47 %, #202 G1).
    Gibt die freien Stücke zurück und die Abstände, mit denen Stücke nur mit
    Toleranz (nicht genau) als geteilt galten — damit es nicht still geschieht.
    """
    kanten = []
    for fi, f in enumerate(dachflaechen):
        for i in range(len(f)):
            a, b = f[i], f[(i + 1) % len(f)]
            # Kürzer als 1 cm ist keine Kante (wie zuvor die Rundung).
            if math.dist(a, b) >= 0.01:
                kanten.append((fi, a, b))
    frei, angeglichen = [], []
    for fi, a, b in kanten:
        l = math.dist(a, b)
        u = [(b[k] - a[k]) / l for k in range(3)]
        stuecke = []
        abstand_max = 0.0
        for fj, c, d in kanten:
            if fj == fi:
                continue
            # Abstand der Enden c, d zur Linie a–b und ihre Lage auf ihr
            tc = sum((c[k] - a[k]) * u[k] for k in range(3))
            td = sum((d[k] - a[k]) * u[k] for k in range(3))
            ec = math.dist(c, [a[k] + tc * u[k] for k in range(3)])
            ed = math.dist(d, [a[k] + td * u[k] for k in range(3)])
            if ec > toleranz or ed > toleranz:
                continue
            t0, t1 = max(0.0, min(tc, td)), min(l, max(tc, td))
            if t1 - t0 > 1e-6:
                stuecke.append((t0, t1))
                abstand_max = max(abstand_max, ec, ed)
        stuecke.sort()
        offen, t = [], 0.0
        for t0, t1 in stuecke:
            if t0 > t + toleranz:
                offen.append((t, t0))
            t = max(t, t1)
        if l - t > toleranz:
            offen.append((t, l))
        for t0, t1 in offen:
            if t1 - t0 >= 0.01:
                frei.append(([a[k] + t0 * u[k] for k in range(3)], [a[k] + t1 * u[k] for k in range(3)]))
        if not offen and abstand_max > 0.005:
            angeglichen.append(abstand_max)
    return frei, angeglichen


def _dachhoehe_bei(dachflaechen: list, x: float, y: float, an: tuple) -> float | None:
    """Höchste Dachfläche über (x, y), ihre Ebene an der Stelle `an` ausgewertet."""
    beste = None
    for f in dachflaechen:
        if not _im_umriss(x, y, f):
            continue
        n = [0.0, 0.0, 0.0]
        for p, q in zip(f, f[1:] + f[:1]):
            n[0] += (p[1] - q[1]) * (p[2] + q[2])
            n[1] += (p[2] - q[2]) * (p[0] + q[0])
            n[2] += (p[0] - q[0]) * (p[1] + q[1])
        if abs(n[2]) < 1e-9:
            continue
        m = [sum(p[k] for p in f) / len(f) for k in range(3)]
        z = m[2] - (n[0] * (an[0] - m[0]) + n[1] * (an[1] - m[1])) / n[2]
        beste = z if beste is None else max(beste, z)
    return beste


def _innere_stufen(netz: "Netz", ring: list, traufe: float, dachflaechen: list,
                   gruppe: str, material: str, innen) -> None:
    """Versprünge INNERHALB des Grundrisses schließen (#183, 08.11.2026).

    `_wand_bis_dach` zieht die Wände entlang des Grundrisses bis unters Dach.
    Ein Versprung im Inneren — ein höherer Teil auf einem niedrigeren —
    liegt nicht auf dem Grundriss und blieb offen: gefunden von der
    Kreuzprüfung gegen die 3D-Seite und die Handrechnung (Versprung 54 m²,
    hier 27). Dieselbe Regel wie dort (`schuerzenVon`): jede Dachkante, die
    kein zweites Dachstück teilt (`freie_dachkanten`, mit Toleranz), ist ein Rand des Dachs; liegt sie nicht
    auf dem Grundriss, geht von ihr eine Wand senkrecht bis zur Traufe hinab.
    """
    # Gemeinsam heißt: innerhalb DACHKANTE_NAHE (freie_dachkanten), nicht
    # „auf den Zentimeter gleich gerundet“ (#199 Fehler 2).
    frei, _ = freie_dachkanten(dachflaechen)
    for a, b in frei:
        if max(a[2], b[2]) - traufe < 0.05:
            continue
        if _auf_grundriss(a, b, ring):
            continue                      # Außenwand: steht schon
        # Die Wand reicht bis zur Dachfläche auf der tieferen Seite, nicht bis
        # zur Traufe (21.11.2026: Gaubenstirn 0,77 m, gezogen waren 2,3 m).
        # Geteilt wird nur, wo die tiefere Fläche unter der Kante wechselt
        # (Unterkante nicht linear) — sonst ein Stück, wie bisher.
        l = math.hypot(b[0] - a[0], b[1] - a[1])
        if l < 1e-6:
            continue
        nx, ny = -(b[1] - a[1]) / l, (b[0] - a[0]) / l

        def unten(r):
            seiten = [_dachhoehe_bei(dachflaechen, r[0] + e * nx, r[1] + e * ny, (r[0], r[1]))
                      for e in (0.02, -0.02)]
            tief = [z for z in seiten if z is not None]
            return min(min(tief) if len(tief) == 2 else traufe, r[2])

        def stuecke(p, q, tiefe=0):
            up, uq = unten(p), unten(q)
            m = [(p[j] + q[j]) / 2 for j in range(3)]
            if tiefe < 6 and abs(unten(m) - (up + uq) / 2) > 0.01:
                return stuecke(p, m, tiefe + 1) + stuecke(m, q, tiefe + 1)
            return [(p, q, up, uq)]
        for p, q, up, uq in stuecke(list(a), list(b)):
            if max(p[2] - up, q[2] - uq) < 0.05:
                continue
            ecken = [[p[0], p[1], up], [q[0], q[1], uq], [q[0], q[1], q[2]], [p[0], p[1], p[2]]]
            # Läuft die Wand an einem Ende auf null aus, ist sie ein Dreieck.
            ecken = [e for i, e in enumerate(ecken) if math.dist(e, ecken[i - 1]) > 1e-6]
            netz.flaeche(nach_aussen(ecken, innen), gruppe, material)


def _traufe(g: dict) -> float:
    """Traufhoehe ueber dem eigenen Gelaende: tiefster Punkt der Dachflaechen."""
    flaechen = g.get("dachflaechen_lokal")
    if not flaechen:
        return g.get("hoehe_m") or 0.0
    tief = min(q[2] for f in flaechen for q in f)
    return max(tief, 0.0)


def _gebaeude(netz: Netz, liste, null: float, gruppe: str, mat_wand: str,
              mat_dach: str, innere_stufen: bool = True) -> int:
    gezaehlt = 0
    for g in liste:
        ring = g.get("ring_lokal")
        if not ring or not g.get("hoehe_m"):
            continue
        fuss = (g.get("gelaende_m_nhn") or null) - null
        dach = [[[q[0], q[1], fuss + q[2]] for q in f]
                for f in (g.get("dachflaechen_lokal") or [])]
        if dach:
            # Waende bis unters Dach, Giebel eingeschlossen. Ein Prisma bis
            # zur Traufe liesse an jedem Giebel ein Loch.
            mitte = (sum(p[0] for p in ring) / len(ring),
                     sum(p[1] for p in ring) / len(ring),
                     fuss + _traufe(g) / 2.0)
            _wand_bis_dach(netz, ring, fuss, fuss + _traufe(g), dach,
                           gruppe, mat_wand, fuss + g["hoehe_m"], innere_stufen)
            for f in dach:
                netz.flaeche(nach_aussen(f, mitte), gruppe, mat_dach)
            # Boden, damit der Koerper geschlossen ist: ein Renderer, der
            # durch den Boden sieht, sieht auch das Licht darunter.
            netz.flaeche(nach_aussen([[p[0], p[1], fuss] for p in ring], mitte),
                         gruppe, mat_wand)
        else:
            netz.prisma(ring, fuss, fuss + g["hoehe_m"], gruppe, mat_wand)
            mitte = (sum(p[0] for p in ring) / len(ring),
                     sum(p[1] for p in ring) / len(ring),
                     fuss + g["hoehe_m"] / 2.0)
            netz.flaeche(nach_aussen([[p[0], p[1], fuss] for p in ring], mitte),
                         gruppe, mat_wand)
        gezaehlt += 1
    return gezaehlt


def bodenarten(kontext: dict):
    """Eine Funktion (x, y) -> Materialname aus der ALKIS-Nutzung.

    Ohne gelesene Nutzung gibt es keine: dann bleibt das Gelaende einfarbig,
    und das ist die ehrliche Darstellung eines unbekannten Bodens.
    """
    flaechen = []
    for f in kontext.get("nutzung") or []:
        material = BODEN_JE_NUTZART.get(f.get("nutzart"))
        ringe = f.get("ringe_lokal")
        if not material or not ringe:
            continue
        # Umschliessendes Rechteck vorweg: ohne das werden bei zehntausend
        # Maschen und hundertfuenfzig Flaechen Millionen von Kanten geprueft.
        xs = [q[0] for q in ringe[0]]
        ys = [q[1] for q in ringe[0]]
        flaechen.append((ringe, material, min(xs), max(xs), min(ys), max(ys)))
    if not flaechen:
        return None

    def boden(x: float, y: float) -> str:
        for ringe, material, x0, x1, y0, y1 in flaechen:
            if not (x0 <= x <= x1 and y0 <= y <= y1):
                continue
            drin = False
            for ring in ringe:
                if _im_umriss(x, y, ring):
                    drin = not drin
            if drin:
                return material
        return "gelaende"
    return boden


def aus_kontext(kontext: dict, mit_gelaende: bool = True,
                mit_bestand: bool = True, bestand: list | None = None) -> tuple[Netz, dict]:
    """Bestand, Nachbarn, Grundstuecksflaeche und Gelaende als Netz.

    `bestand`: fertige Bestandskoerper statt der aus dem Kontext (#208,
    22.11.2026). stack-suite gibt die gehefteten aus `bestand_export.koerper`
    hinein, damit Renderpaket, Export und 3D-Seite dasselbe Netz lesen; das
    Heften liegt in stack-suite, und site-context kennt stack-suite nicht.
    """
    netz = Netz()
    null = kontext["bezugspunkt"]["gelaende_m_nhn"]
    zaehlung = {}

    ring = kontext["grundstueck"].get("ring_lokal")
    if ring:
        # Knapp ueber null, damit die Flaeche nicht mit dem Gelaende um
        # dieselbe Ebene streitet.
        netz.flaeche([[p[0], p[1], 0.05] for p in ring], "grundstueck", "grundstueck")
        zaehlung["grundstueck"] = 1

    if not mit_bestand:
        bestand = []
    elif bestand is None:
        bestand = [g for g in ((kontext.get("bestand") or {}).get("gebaeude") or [])
                   if g.get("quelle") != "alkis" or not g.get("lod2_id")]
    zaehlung["bestand"] = _gebaeude(netz, bestand, null, "bestand",
                                    "bestand", "bestanddach")
    zaehlung["nachbarn"] = _gebaeude(netz, kontext.get("nachbarbebauung") or [],
                                     null, "nachbarn", "nachbarn", "nachbardach")
    if mit_gelaende and kontext.get("gelaende"):
        g = kontext["gelaende"]
        boden = bodenarten(kontext)
        zaehlung["gelaende_maschen"] = netz.raster(
            g.get("punkte") or [], g.get("raster_m") or 0.0, null,
            "gelaende", "gelaende", boden)
        zaehlung["boden_eingefaerbt"] = boden is not None
    return netz, zaehlung


def schreibe(netz: Netz, pfad: Path, kopf: list[str], yup: bool = False) -> dict:
    """OBJ und MTL schreiben. Rueckgabe: Zahlen fuer die Ausgabe."""
    mtl = pfad.with_suffix(".mtl")
    benutzt = sorted({m for _, _, m in netz.flaechen})
    mtl.write_text(
        "\n".join(["# " + z for z in kopf] + [""] +
                  [f"newmtl {name}\nKd {MATERIALIEN[name][0][0]:.3f} "
                   f"{MATERIALIEN[name][0][1]:.3f} {MATERIALIEN[name][0][2]:.3f}\n"
                   f"d {MATERIALIEN[name][1]:.2f}\nillum 1\n"
                   for name in benutzt]) + "\n", encoding="utf-8")

    zeilen = ["# " + z for z in kopf]
    zeilen.append(f"mtllib {mtl.name}")
    for p in netz.punkte:
        x, y, z = p
        # Y-oben: Osten bleibt x, Hoehe wird y, Norden wird -z. Das ist die
        # uebliche Drehung; sie steht im Kopf, damit niemand raten muss.
        zeilen.append(f"v {x:.3f} {z:.3f} {-y:.3f}" if yup
                      else f"v {x:.3f} {y:.3f} {z:.3f}")
    gruppe_jetzt = material_jetzt = None
    for ecken, gruppe, material in sorted(netz.flaechen, key=lambda f: (f[1], f[2])):
        if gruppe != gruppe_jetzt:
            # `o` UND `g`: Blender legt aus `o` je ein eigenes Objekt an, und
            # erst damit laesst sich der Bestand mit einem Klick ausblenden.
            # Mit `g` allein entstand ein einziges Objekt, in dem die Teile
            # nur ueber die Materialien ansprechbar waren — der Satz "jede
            # Gruppe ist einzeln ansprechbar" stimmte dort nicht.
            zeilen.append(f"o {gruppe}")
            zeilen.append(f"g {gruppe}")
            gruppe_jetzt, material_jetzt = gruppe, None
        if material != material_jetzt:
            zeilen.append(f"usemtl {material}")
            material_jetzt = material
        zeilen.append("f " + " ".join(str(i) for i in ecken))
    pfad.write_text("\n".join(zeilen) + "\n", encoding="utf-8")
    return {"punkte": len(netz.punkte), "flaechen": len(netz.flaechen),
            "mtl": mtl.name, "bytes": pfad.stat().st_size,
            "materialien": benutzt,
            "gruppen": sorted({g for _, g, _ in netz.flaechen})}


def kopfzeilen(kontext: dict, yup: bool, quelle: str) -> list[str]:
    bp = kontext["bezugspunkt"]
    # Die Datenklasse wird UEBERNOMMEN, nicht hergeleitet. Der erste Entwurf
    # schloss aus "ist es der Beispielkontext?" auf die Klasse und schrieb
    # einem echten Projekt K1 an den Kopf, weil die Bedingung zufaellig
    # stimmte. Was die Klasse ist, steht in der Quelldatei; alles andere ist
    # eine Behauptung ueber fremde Daten.
    klasse = kontext.get("datenklasse") or "nicht angegeben — vor Weitergabe klaeren"
    return [
        f"Firn Stack · Kontextgeometrie aus {quelle}",
        f"Datenklasse: {klasse} (uebernommen aus {quelle})",
        "Die Geometrie laesst den Standort erkennen — wer die Datei "
        "weitergibt, gibt den Standort weiter.",
        f"Flurstueck: {kontext['grundstueck'].get('kennung')}",
        f"erzeugt aus kontext.json vom {kontext.get('erzeugt_am')}",
        ("Achsen: x Osten, y oben, z nach Sueden (Y-up, gedreht)" if yup
         else "Achsen: x Osten, y Norden, z oben (Z-up, ungedreht)"),
        "Einheit: Meter",
        # Bei erfundenem Kontext steht der UTM-Nullpunkt nirgends in einer
        # Datei (DR-0027 Nachtrag 27.10.2026 Ziff. 2): der erfundene Ort liegt
        # auf echten Koordinaten. Vorher ersetzte nur der Bestandsexport die
        # Zeile; das Renderpaket schrieb sie weiter (#150, 08.11.2026).
        ("Nullpunkt: Bezugspunkt des erfundenen Grundstücks" if erfunden(kontext) else
         f"Nullpunkt: Bezugspunkt des Flurstuecks, UTM32 "
         f"{bp['utm32_e']:.2f} / {bp['utm32_n']:.2f}"),
        f"z = 0 entspricht {bp['gelaende_m_nhn']:.2f} m NHN "
        f"({bp.get('gelaende_herkunft')})",
        # Je Eintrag EIN Satz: der Beipackzettel setzt die Kopfzeilen als
        # Aufzaehlung, und ein ueber zwei Eintraege gebrochener Satz steht
        # dort als zwei halbe Punkte.
        "Kein Nachweis, keine Vermessung. Gelaende aus dem DGM1-Raster, "
        "Gebaeude aus LoD2 — beides Modell, nicht Aufmass.",
    ] + lizenzzeilen(kontext)


def lizenzzeilen(kontext: dict) -> list[str]:
    """Die Lizenzen der Quellen, aus denen die Geometrie stammt.

    Eine Datei, die jemand aus der Hand gibt, traegt sie mit. Dass die
    Geobasisdaten unter dl-de/zero-2-0 stehen und damit frei
    weiterverwendbar sind, ist ein Grund mehr, es dazuzuschreiben und nicht
    weniger: wer sie bekommt, soll wissen, dass er sie benutzen darf.
    """
    if erfunden(kontext):
        return ["Lizenz der Quelldaten: keine — die Daten sind erfunden ("
                + erfunden(kontext) + ")"]
    lizenzen = sorted({q.get("lizenz") for q in (kontext.get("quellen") or [])
                       if q.get("lizenz")})
    if not lizenzen:
        return ["Lizenz der Quelldaten: nicht angegeben"]
    return ["Lizenz der Quelldaten: " + lizenz for lizenz in lizenzen]


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--kontext", default="kontext.json")
    p.add_argument("--output", default="kontext.obj")
    p.add_argument("--yup", action="store_true",
                   help="Achsen fuer Programme drehen, die Y oben erwarten")
    p.add_argument("--ohne-gelaende", action="store_true")
    a = p.parse_args(argv)

    kpfad = Path(a.kontext)
    kontext = json.loads(kpfad.read_text(encoding="utf-8"))
    netz, zaehlung = aus_kontext(kontext, mit_gelaende=not a.ohne_gelaende)
    zahlen = schreibe(netz, Path(a.output),
                      kopfzeilen(kontext, a.yup, kpfad.name), a.yup)
    print(f"{a.output} geschrieben ({zahlen['bytes'] // 1024} KB, "
          f"{zahlen['punkte']} Punkte, {zahlen['flaechen']} Flaechen)")
    print(f"  Material   : {zahlen['mtl']}")
    print(f"  Bestand    : {zaehlung.get('bestand', 0)} Gebaeude")
    print(f"  Nachbarn   : {zaehlung.get('nachbarn', 0)} Gebaeude")
    print(f"  Gelaende   : {zaehlung.get('gelaende_maschen', 0)} Maschen")
    print("  Achsen     : " + ("Y oben (gedreht)" if a.yup else "Z oben (ungedreht)"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
