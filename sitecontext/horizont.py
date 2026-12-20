#!/usr/bin/env python3
"""Horizontprofil: wie hoch steht die Umgebung in jeder Himmelsrichtung?

Fuer einen Punkt wird je Himmelsrichtung der groesste Hoehenwinkel gesucht,
den Nachbargebaeude und Gelaende dort aufspannen. Daraus folgt spaeter, wann
die Sonne frei steht — aber *das* rechnet dieses Modul nicht. Es liefert
Geometrie: Azimut, Hoehenwinkel, und woher der Wert kommt (DR-0015 15.5,
DR-0028).

Zwei Dinge, die den Wert dieses Profils ausmachen:

* **Die echten Dachflaechen.** Seit die LoD2-Dachflaechen gelesen werden,
  muss ein Nachbar nicht mehr als Quader auf Firsthoehe angenommen werden.
  Ein Quader verschattet mehr als das Satteldach, das dort wirklich steht —
  und zwar umso mehr, je naeher er ist. Das Profil wird dadurch nicht
  optimistischer, sondern richtiger.
* **Der Horizont ist eine Silhouette, keine Punktwolke.** Abgetastet werden
  die KANTEN der Umrisse, nicht nur die Ecken: zwischen zwei Ecken kann eine
  Dachkante hoeher stehen als beide, und wer nur Ecken misst, sieht an ihr
  vorbei.

Azimut: 0 Grad Nord, 90 Ost, 180 Sued, 270 West — dieselbe Zaehlweise wie im
Dachmodul.
"""
from __future__ import annotations

import math

SCHRITT_GRAD = 2.0          # Breite eines Faches
KANTEN_SCHRITT_M = 1.0      # hoechstens so weit liegen Abtastpunkte auf einer Kante auseinander
KANTEN_SCHRITT_MIN_M = 0.02 # und mindestens so weit (naeher als 1,15 m wird es nicht feiner)
# #209 (Chat 01, 22.11.2026): Mit festem 1-m-Schritt lagen bei 25 m Abstand
# die Punkte gut 2 Grad auseinander, ein Fach ist aber 2 Grad breit — einzelne
# Faecher bekamen den hoechsten Punkt nicht, der Horizont lag bis 1,5 Grad zu
# tief, die Besonnung zu lang: ein Fehler zugunsten des Entwurfs (DR-0032).
# Jetzt richtet sich der Schritt nach dem Abstand der Kante zum Messpunkt,
# gemessen im Raum: hoechstens Abstand · tan(Fachbreite / 8). Der Vorschlag
# „halbes Fach“ (Chat 08, angenommen von Chat 01) liess noch 0,94 Grad Fehler,
# weil ein Giebel zwischen zwei Punkten steigt; gemessen gegen das volle Netz
# an zehn Referenzlagen in 25 und 8 m (stack-suite Block 165): halbes Fach
# 0,94, ein Viertel im Raum 0,40, ein Achtel im Raum 0,16 Grad.
# Ein Profil traegt die Fassung (`abtastung`); eines ohne gilt als grob.
ABTASTUNG_FASSUNG = 2
ABTASTUNG_TEILER = 8         # Schritt hoechstens Abstand · tan(Fachbreite / ABTASTUNG_TEILER)
ABTASTUNG_REGEL = ("Abstand zweier Abtastpunkte im Raum hoechstens Abstand zum Messpunkt · "
                   "tan(Fachbreite/8), hoechstens 1 m, mindestens 2 cm (#209)")
MINDESTABSTAND_M = 0.5      # naeher als das ist kein Horizont mehr, sondern innen


def _azimut(dx: float, dy: float) -> float:
    return math.degrees(math.atan2(dx, dy)) % 360.0


def _fach(azimut_grad: float, schritt: float) -> int:
    return int(azimut_grad // schritt) % int(round(360.0 / schritt))


def _entlang(a: list[float], b: list[float], schritt_m: float):
    """Punkte auf der Strecke a-b, hoechstens `schritt_m` auseinander — im Raum,
    wenn die Punkte eine Hoehe tragen (ein steigender Giebel ist laenger als
    sein Grundriss, #209)."""
    laenge = math.dist(a, b) if len(a) == len(b) == 3 else math.dist(a[:2], b[:2])
    n = max(1, int(math.ceil(laenge / schritt_m)))
    for i in range(n + 1):
        t = i / n
        yield [a[j] + t * (b[j] - a[j]) for j in range(len(a))]


def _abstand_zur_strecke(p, a, b) -> float:
    ax, ay, bx, by = a[0], a[1], b[0], b[1]
    l2 = (bx - ax) ** 2 + (by - ay) ** 2
    t = 0.0 if l2 == 0 else max(0.0, min(1.0, ((p[0] - ax) * (bx - ax) + (p[1] - ay) * (by - ay)) / l2))
    return math.hypot(p[0] - (ax + t * (bx - ax)), p[1] - (ay + t * (by - ay)))


def schritt_fuer(a, b, punkt, schritt_grad: float) -> float:
    """Abtastschritt auf der Kante a–b: hoechstens ein halbes Fach, gesehen vom Messpunkt."""
    d = _abstand_zur_strecke(punkt, a, b)
    return max(KANTEN_SCHRITT_MIN_M,
               min(KANTEN_SCHRITT_M, d * math.tan(math.radians(schritt_grad / ABTASTUNG_TEILER))))


def _kanten(ring: list[list[float]], schritt_m: float, punkt=None, schritt_grad: float | None = None):
    for i in range(len(ring)):
        a, b = ring[i], ring[(i + 1) % len(ring)]
        s = schritt_m if punkt is None else schritt_fuer(a, b, punkt, schritt_grad)
        yield from _entlang(a, b, s)
        if punkt is not None:
            # Der Fusspunkt des Lots vom Messpunkt: auf einer waagerechten
            # Kante der hoechste Winkel, und kein Schritt trifft ihn sicher.
            l2 = (b[0] - a[0]) ** 2 + (b[1] - a[1]) ** 2
            if l2 > 0:
                t = ((punkt[0] - a[0]) * (b[0] - a[0]) + (punkt[1] - a[1]) * (b[1] - a[1])) / l2
                if 0.0 < t < 1.0:
                    yield [a[j] + t * (b[j] - a[j]) for j in range(len(a))]


def profil(punkt: tuple[float, float], augenhoehe_m_nhn: float,
           gebaeude: list[dict], gelaende: list[dict] | None = None,
           schritt_grad: float = SCHRITT_GRAD) -> dict:
    """Horizontprofil in lokalen Koordinaten.

    `gebaeude` sind Nachbarn aus `kontext.json` (ring_lokal, hoehe_m,
    gelaende_m_nhn, optional dachflaechen_lokal). `gelaende` sind die
    DGM-Punkte. `punkt` und die Ringe liegen im selben lokalen System;
    `augenhoehe_m_nhn` ist der Bezug, von dem aus gemessen wird.
    """
    faecher = int(round(360.0 / schritt_grad))
    hoehe = [0.0] * faecher
    woher: list[str | None] = [None] * faecher
    px, py = punkt

    def eintragen(x: float, y: float, z_nhn: float, quelle: str) -> None:
        dx, dy = x - px, y - py
        weite = math.hypot(dx, dy)
        if weite < MINDESTABSTAND_M:
            return
        winkel = math.degrees(math.atan2(z_nhn - augenhoehe_m_nhn, weite))
        if winkel <= 0:
            return
        f = _fach(_azimut(dx, dy), schritt_grad)
        if winkel > hoehe[f]:
            hoehe[f] = winkel
            woher[f] = quelle

    # Ein eigener Weg zur Geometrie, neben obj._gebaeude (Export, 3D-Seite,
    # Renderpaket) — bewusst (#202 G1, Chat 01 22.11.2026): Für den Horizont
    # zählt je Richtung nur der höchste Punkt, und der liegt auf einer
    # Dachkante. Wer am Horizont etwas unter den Dachkanten ändert, ändert
    # nichts. Gemessen: Besonnung vor und nach G1 gleich auf die Hundertstel-
    # stunde; geprüft gegen das volle Netz in stack-suite Block 165.
    mit_dach = 0
    for g in gebaeude:
        grund = g.get("gelaende_m_nhn", 0.0)
        daecher = g.get("dachflaechen_lokal")
        if daecher:
            mit_dach += 1
            for flaeche in daecher:
                ring3 = [[q[0], q[1], grund + q[2]] for q in flaeche]
                for p in _kanten(ring3, KANTEN_SCHRITT_M, punkt, schritt_grad):
                    eintragen(p[0], p[1], p[2], "lod2_dach")
            # Die Wand unter der Traufe steht auch im Weg.
            trauf = grund + min(q[2] for f in daecher for q in f)
            for p in _kanten([[q[0], q[1]] for q in g["ring_lokal"]],
                             KANTEN_SCHRITT_M, punkt, schritt_grad):
                eintragen(p[0], p[1], trauf, "lod2_wand")
        else:
            # Ohne Dachflaechen bleibt nur der Quader auf Firsthoehe — die
            # pessimistische Annahme, und sie wird als solche vermerkt.
            first = grund + g.get("hoehe_m", 0.0)
            for p in _kanten([[q[0], q[1]] for q in g["ring_lokal"]],
                             KANTEN_SCHRITT_M, punkt, schritt_grad):
                eintragen(p[0], p[1], first, "lod2_quader")

    # In kontext.json ist `gelaende` ein Block {raster_m, punkte}, keine
    # Punktliste. Wer den Block hereingibt, soll das sofort gesagt bekommen —
    # ohne diese Zeile iteriert Python ueber die Schluessel und bricht erst
    # tief drinnen mit einer Meldung ab, die nichts erklaert.
    if isinstance(gelaende, dict):
        raise SystemExit(
            "Horizont: `gelaende` erwartet die Punktliste, nicht den Block aus "
            "kontext.json — kontext['gelaende']['punkte'] uebergeben.")
    for pt in (gelaende or []):
        eintragen(pt["x"], pt["y"], pt["z"], "dgm1")

    return {
        "schritt_grad": schritt_grad,
        "augenhoehe_m_nhn": round(augenhoehe_m_nhn, 2),
        "faecher": [
            {"azimut_grad": round(i * schritt_grad, 1),
             "hoehenwinkel_grad": round(hoehe[i], 2),
             "quelle": woher[i]}
            for i in range(faecher)
        ],
        "hoechster_grad": round(max(hoehe), 2) if hoehe else 0.0,
        "median_grad": round(sorted(hoehe)[faecher // 2], 2),
        # Der Anteil voellig freier Faecher taugt in bebautem Gebiet nichts:
        # an einem Pilotgrundstueck ist er null, weil in jeder Richtung irgendein Dach
        # ueber dem Horizont steht. Was zaehlt, ist wie TIEF der Horizont ist.
        "unter_5_grad_anteil": round(sum(1 for h in hoehe if h < 5.0) / faecher, 3),
        "unter_15_grad_anteil": round(sum(1 for h in hoehe if h < 15.0) / faecher, 3),
        # Der Suedsektor entscheidet ueber Sonne — fuer PV wie fuer Wohnraeume.
        "sektoren_grad": {
            name: {
                "mittel": round(sum(w) / len(w), 2),
                "hoechster": round(max(w), 2),
            }
            for name, w in (
                (nm, [hoehe[i] for i in range(faecher)
                      if ((von <= i * schritt_grad < bis) if von < bis
                          else (i * schritt_grad >= von or i * schritt_grad < bis))])
                for nm, von, bis in (("nord", 315.0, 45.0), ("ost", 45.0, 135.0),
                                     ("sued", 135.0, 225.0), ("west", 225.0, 315.0))
            ) if w
        },
        "abtastung": {"fassung": ABTASTUNG_FASSUNG, "regel": ABTASTUNG_REGEL},
        "gebaeude_gesamt": len(gebaeude),
        "gebaeude_mit_dachflaechen": mit_dach,
        "herkunft": "abgeleitet",
        "vorbehalt": (
            "Geometrie aus LoD2 und DGM1, kein Besonnungsnachweis. "
            "Baeume, Masten, Aufbauten und Gelaende ausserhalb des geladenen "
            "Umkreises fehlen; das Profil ist damit eher zu niedrig als zu "
            "hoch. Gebaeude ohne gelesene Dachflaechen gehen als Quader auf "
            "Firsthoehe ein und verschatten dort mehr als in Wirklichkeit."),
    }
