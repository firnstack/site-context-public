#!/usr/bin/env python3
"""Der Bestand auf dem Grundstück als Körper mit Maßen: OBJ, gbXML, Maßblatt.

Wunsch des Gründers vom 06.11.2026: Adresse eingeben und den Bestand
exportieren, mit den Maßen, und als gbXML für die Energieberechnung.

**Woher die Geometrie kommt.** Aus `kontext.json`, Feld `bestand.gebaeude`:
je Haus der LoD2-Körper (Umriss, Gelände am Fuß, Firsthöhe, Dachflächen)
und, über die Überdeckung gepaart, das ALKIS-Gebäude (Funktion, Stand,
Grundfläche). Gezeichnet wird mit `sitecontext.obj._gebaeude`, derselben
Stelle, die den Bestand im Renderpaket zeichnet. Ein zweiter Zeichner für
dasselbe Haus wäre die nächste doppelte Definition (Leitlinie B11).

**Das Volumen auf zwei Wegen** (Leitlinie B7), beide für dieselbe Größe:
das Volumen über dem Umriss unter dem Dach. Weg A schneidet jede Dachfläche
analytisch auf den Umriss zu, Weg B integriert in 1-cm-Streifen.
Weichen sie ab, liegen Dachflächen übereinander oder der Code irrt; dann
sagt das Maßblatt es, statt eine Zahl zu wählen. Das Volumen des
gezeichneten Netzes (Satz von Gauß) steht daneben: Es stimmt nur, wenn das
LoD2-Dach genau den Umriss deckt — an echten Daten ragt es 1 bis 3 % darüber
(gesehen am 06.11.2026), dann ist das Netz nicht dicht.

**Was es nicht ist.** LoD2 ist ein Modell aus Laserscan und Kataster, kein
Aufmaß: Gauben, Vorsprünge und Anbauten fehlen oder sind geglättet. Die
Geschosszahl, der Keller, Wandstärken und Innenmaße stehen in keiner der
beiden Quellen. Das Volumen ist das geometrische über dem Gelände, nicht der
Brutto-Rauminhalt nach DIN 277 (der zählt den Keller mit). Eine Wand an einem
angebauten Nachbarhaus heißt im gbXML Außenwand, weil die Quellen das
Nachbarhaus nicht als angebaut kennzeichnen.

Aufruf:

    python3 bestand_export.py LAUFORDNER --output bestand.zip

**Umgezogen am 20.12.2026** aus `stack-suite/kubatur/bestand_export.py` (Roadmap C5, DR-Kandidat
Schnitt machbarkeit/energieberatung Abschnitt 4): machbarkeit und energieberatung brauchen
dieselbe Bestandsgeometrie und denselben Export für die Fachsoftware, und kein Dienst soll aus dem anderen importieren. Inhalt unverändert bis auf das Aussehen des Maßblatts: Farben und Wortmarke gibt jetzt der aufrufende Dienst mit
(`css`, `marke`), ohne sie steht ein neutrales Blatt.
Lizenz jetzt Apache-2.0 wie das ganze Repo; vorher EUPL-1.2, vom Rechteinhaber für den Umzug
umlizenziert (wie `graphpost.py` und `pv_kern.solarpflicht` am 19.12.2026).
"""
from __future__ import annotations

import argparse
import html
import io
import json
import math
import sys
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

from sitecontext import ausrichtung as AR
from sitecontext import adresse as AD
from sitecontext import herkunft as HK
from sitecontext import obj as OBJ
from sitecontext.belege import erfunden

HIER = Path(__file__).resolve().parent

# Dachform nach der Werteliste der AdV für LoD2 (Attribut roofType). Die
# Codes stehen so in den CityGML-Kacheln von Geobasis NRW; der Klartext ist
# aus der Werteliste übernommen und nicht am amtlichen Dokument gegengelesen.
DACHFORM = {
    "1000": "Flachdach", "2100": "Pultdach", "2200": "versetztes Pultdach",
    "3100": "Satteldach", "3200": "Walmdach", "3300": "Krüppelwalmdach",
    "3400": "Mansardendach", "3500": "Zeltdach", "3600": "Kegeldach",
    "3700": "Kuppeldach", "3800": "Sheddach", "3900": "Bogendach",
    "4000": "Turmdach", "5000": "Mischform", "9999": "sonstige Dachform",
}

# Ab wann die zwei Wege zum Volumen "nicht einig" heißen: zwei Promille.
# Die Streifen liegen weit darunter; was darüber liegt, ist ein Fehler im
# Modell (übereinanderliegende Dachflächen) oder im Code.
VOLUMEN_TOLERANZ = 0.002
# Ab welcher Abweichung der Volumenprobe ein Körper nicht ins gbXML geht
# (#199 Absicherung, Chat 01 17.11.2026). Eine Zahl, deren Probe fehlschlägt,
# geht nicht als Messwert hinaus (DR-0032). Gemessen am Objekt des Gründers:
# Körper 02 +180 % (Firstkante, behoben), Körper 04 −2,9 % (Dach 21 cm über der
# Wand). Vorläufig; darunter bleibt der Körper und trägt die Abweichung im
# Raumnamen, damit sie in EVEBI sichtbar ist und nicht nur im Maßblatt.
PROBE_GBXML_GRENZE = 0.10

VORBEHALT = (
    "LoD2 ist ein Modell aus Laserscan und Kataster, kein Aufmaß: Gauben, "
    "Vorsprünge und Anbauten fehlen oder sind geglättet. Geschosszahl, Keller, "
    "Wandstärken und Innenmaße stehen in keiner Quelle. Das Volumen ist das "
    "geometrische über dem Gelände, nicht der Brutto-Rauminhalt nach DIN 277. "
    "Eine Wand an einem angebauten Nachbarhaus ist als Außenwand geführt.")

# Wozu der Export taugt und wozu nicht (Backlog #151, Chat 01 06.11. und
# 07.11.2026): er nennt den Weg zum Energieberater ausdruecklich, und er bleibt
# keine Grundlage fuer Planung, Nachweis oder Abrechnung. Kein Wort wie
# „kompatibel“, „gültig“ oder „konform“ in Texten für Nutzer (Chat 01,
# 16.11.2026): die Schemaprüfung läuft nur an unseren Testdateien (Block 131).
# Was gelesen wurde, steht so, wie es der Importtest A/B am 16.11.2026 zeigte —
# ohne Produktnamen: Bestand-Seite und Maßblatt tragen keinen EVEBI-Satz
# (Chat 01, 07.11.2026; Block 87).
VERWENDUNG = (
    "Verwendung: Ausgangsgeometrie für die Aufnahme durch den Energieberater, der "
    "vor Ort prüft. Fachsoftware liest nicht alles ein; Flächen, Ausrichtung, Zonen "
    "und Standortangaben nach dem Einlesen prüfen. Im Importtest mit einer "
    "Energieberater-Software am 16.11.2026 kamen Flächen, Ausrichtung und Neigung an, "
    "der Standort nicht. "
    "Flächen, die nicht rechteckig sind (Giebel, Dachflächen), sind als "
    "flächengleiche Rechtecke geschrieben: Fläche und Ausrichtung stimmen, die Form "
    "nicht. Bauteilaufbauten stehen nicht in der Datei; in der Software selbst "
    "eingeben, vorbelegte Werte stammen nicht von uns. Für sich allein keine "
    "Grundlage für Planung, Energienachweis oder Abrechnung.")

GBXML_NS = "http://www.gbxml.org/schema"
# Bleibt 7.03 (Chat 01, 16.11.2026): kein Wechsel auf 8.01 ohne Beleg, dass
# EVEBI es braucht.
GBXML_VERSION = "7.03"

# Jede Fläche muss im Schema auf eine Construction verweisen. Der Platzhalter
# trägt **keine Werte** — keine Schicht, kein Material, kein U-Wert, keine
# Dicke (Chat 01, 16.11.2026, Bedingung 1): ein erfundener Aufbau wäre ein
# Rechtswert ohne Quelle (DR-0032). Test C (16.11.2026): Die Software legt
# dazu Aufbauten mit U = 6,0 an; ohne Construction setzte sie unauffällige
# 0,4/0,2/0,6. Der auffällige Wert ist die sichere Seite, der Platzhalter
# bleibt (Nachzug Chat 01), VERWENDUNG sagt, dass vorbelegte Werte nicht von
# uns stammen.
KONSTRUKTION_ID = "konstruktion-nicht-angegeben"
KONSTRUKTION_NAME = "nicht angegeben"

# Körper außerhalb der thermischen Hülle (#199 Nr. 5, Chat 01 16.11.2026):
# Sie kommen nicht ins gbXML (Test C: EVEBI ignoriert `Unconditioned` und
# `Shade`), bleiben in masse.json, Maßblatt und OBJ. Nur ein **ausdrücklicher**
# Schlüssel schließt aus (Bedingung 2) — fehlt er oder passt er nicht genau,
# bleibt der Körper in der Hülle. Schlüssel = ALKIS vereinfacht, Feld gfkzshh
# (`objektart`), Objektart und Funktion mit Unterstrich; Wohngebäude kommen
# dort als „31001_1000“ (Gebäudefunktion 1000 = Wohngebäude).
#   * 31001_2463 Garage — Gebäudefunktion 2463 „Garage“, Werteart N:
#     Datenformatbeschreibung Gebäudereferenzen NRW, Version 3.0 (11/2025),
#     Anhang „Festlegung von Hauptgebäuden“ (Stand 01.04.2015), Tabelle
#     Gebäudefunktion; Bezirksregierung Köln, geobasis_lk_sek_folgeprodukte_
#     dfb_gebref.pdf, gelesen 16.11.2026. Tiefgarage (2465), Parkhaus (2461)
#     und Parkdeck (2462) stehen dort auch und sind bewusst nicht dabei.
#   * 51009_1610 Überdachung — keine Gebäudefunktion; so von ALKIS
#     vereinfacht geliefert (gfkzshh „51009_1610“ mit funktion „Überdachung“,
#     gesehen an einem echten Lauf 16.11.2026). Im AdV-Katalog nicht
#     gegengelesen.
#   * 51009_1611 Carport — keine Gebäudefunktion, sondern wie die
#     Überdachung ein sonstiges Bauwerk (Objektart 51009); so von ALKIS
#     vereinfacht geliefert (gfkzshh „51009_1611“, Nutzung „Sonstiges Bauwerk
#     oder sonstige Einrichtung“, funktion „Carport“), gesehen am Lauf am
#     Objekt des Gründers 17.11.2026 (Chat 01, 17.11.2026). Vorher fehlte er,
#     weil er in der Liste der Gebäudefunktionen nicht steht — und ging als
#     beheizter Raum mit 20 °C in EVEBI. Im AdV-Katalog nicht gegengelesen.
AUSSERHALB_HUELLE = {"31001_2463": "Garage", "51009_1610": "Überdachung", "51009_1611": "Carport"}


def thermische_huelle(g: dict) -> dict:
    """Innerhalb oder außerhalb der thermischen Hülle — angenommen, mit Grund."""
    schluessel = ((g.get("_alkis") or {}).get("objektart") or "").strip()
    if schluessel in AUSSERHALB_HUELLE:
        return {"wert": "außerhalb (angenommen)", "schluessel": schluessel,
                "funktion": AUSSERHALB_HUELLE[schluessel],
                "grund": f"ALKIS {schluessel} {AUSSERHALB_HUELLE[schluessel]}"}
    return {"wert": "innerhalb (angenommen)", "schluessel": schluessel or None, "funktion": None,
            "grund": "keine ausschließende ALKIS-Funktion"}


# Der Satz im Maßblatt, wenn die PLZ fehlt (Chat 01, 16.11.2026, Bedingung 2).
OHNE_PLZ = "Postleitzahl nicht bekannt; die Datei entspricht an dieser Stelle nicht dem Schema."


# --------------------------------------------------------------------------
# Geometrie
# --------------------------------------------------------------------------
def _flaeche_xy(ring) -> float:
    """Vorzeichenbehaftete Fläche eines Rings in der Grundrissebene."""
    n = len(ring)
    return 0.5 * sum(ring[i][0] * ring[(i + 1) % n][1] - ring[(i + 1) % n][0] * ring[i][1]
                     for i in range(n))


def _normale(poly) -> tuple[float, float, float]:
    """Flächennormale nach Newell (Länge = doppelte Fläche)."""
    nx = ny = nz = 0.0
    n = len(poly)
    for i in range(n):
        a, b = poly[i], poly[(i + 1) % n]
        nx += (a[1] - b[1]) * (a[2] + b[2])
        ny += (a[2] - b[2]) * (a[0] + b[0])
        nz += (a[0] - b[0]) * (a[1] + b[1])
    return nx, ny, nz


def flaeche_3d(poly) -> float:
    return 0.5 * math.sqrt(sum(c * c for c in _normale(poly)))


def rechteck_geometrie(poly, konvergenz_grad: float) -> dict:
    """Azimut, Neigung, Breite, Höhe und Ursprung einer ebenen Fläche.

    Für `RectangularGeometry` im gbXML (#199 Punkt 1): Die Fachsoftware des
    Importtests las die Flächen nur von dort (Test A/B, 16.11.2026). Eine
    Stelle für den Export und die Testdateien.

    Neigung: Winkel der Außennormale gegen die Senkrechte (Wand 90°, Boden
    180°). Azimut: Richtung der Außennormale von geografisch Nord im
    Uhrzeigersinn (Gitter plus Konvergenz, wie die Fassaden des Maßblatts);
    waagerechte Flächen 0°. Breite: die längste waagerechte Kante (sonst die
    längste); Höhe: Fläche durch Breite — beim Rechteck genau die zweite
    Seite, bei Dreieck und Vieleck flächengleich (der Satz zur Form steht in
    VERWENDUNG).
    """
    nx, ny, nz = _normale(poly)
    laenge = math.sqrt(nx * nx + ny * ny + nz * nz) or 1.0
    nx, ny, nz = nx / laenge, ny / laenge, nz / laenge
    neigung = math.degrees(math.acos(max(-1.0, min(1.0, nz))))
    waagerecht = math.hypot(nx, ny) < 1e-6
    azimut = 0.0 if waagerecht else (math.degrees(math.atan2(nx, ny)) + konvergenz_grad) % 360.0
    kanten = [(poly[i], poly[(i + 1) % len(poly)]) for i in range(len(poly))]
    flach = [k for k in kanten if abs(k[0][2] - k[1][2]) < 1e-6 and math.dist(k[0], k[1]) > 1e-6]
    a, b = max(flach or kanten, key=lambda k: math.dist(k[0], k[1]))
    breite = math.dist(a, b)
    hoehe = flaeche_3d(poly) / breite if breite > 0 else 0.0
    return {"azimut": azimut, "neigung": neigung, "breite": breite, "hoehe": hoehe, "ursprung": list(a)}


def rechteck_xml(r: dict) -> str:
    """`RectangularGeometry` in der Reihenfolge des Schemas 7.03."""
    return ("<RectangularGeometry>"
            f"<Azimuth>{r['azimut']:.2f}</Azimuth>{_koord(r['ursprung'])}"
            f"<Tilt>{r['neigung']:.2f}</Tilt><Width>{r['breite']:.3f}</Width>"
            f"<Height>{r['hoehe']:.3f}</Height></RectangularGeometry>")


def volumen_huelle(polygone) -> float:
    """Weg 1: Satz von Gauß über die nach außen gerichteten Flächen."""
    v = 0.0
    for poly in polygone:
        p0 = poly[0]
        for i in range(1, len(poly) - 1):
            p1, p2 = poly[i], poly[i + 1]
            v += (p0[0] * (p1[1] * p2[2] - p1[2] * p2[1])
                  - p0[1] * (p1[0] * p2[2] - p1[2] * p2[0])
                  + p0[2] * (p1[0] * p2[1] - p1[1] * p2[0])) / 6.0
    return v


def _clip(subjekt, fenster):
    """Sutherland-Hodgman: Polygon `subjekt` auf das konvexe `fenster` (gegen den Uhrzeigersinn)."""
    aus = list(subjekt)
    n = len(fenster)
    for i in range(n):
        if not aus:
            break
        a, b = fenster[i], fenster[(i + 1) % n]
        innen = lambda p: (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0]) >= 0  # noqa: E731
        ein, aus = aus, []
        for j in range(len(ein)):
            p, q = ein[j], ein[(j + 1) % len(ein)]
            if innen(q):
                if not innen(p):
                    aus.append(_schnitt(p, q, a, b))
                aus.append(q)
            elif innen(p):
                aus.append(_schnitt(p, q, a, b))
    return aus


def _schnitt(p, q, a, b):
    dx, dy = q[0] - p[0], q[1] - p[1]
    ex, ey = b[0] - a[0], b[1] - a[1]
    nenner = dx * ey - dy * ex
    t = ((a[0] - p[0]) * ey - (a[1] - p[1]) * ex) / nenner if nenner else 0.0
    return [p[0] + t * dx, p[1] + t * dy]


def _dreiecke(g: dict):
    """Die Dachflächen als Fächer aus Dreiecken: (Dreieck gegen den
    Uhrzeigersinn, Ebene z = c0 + c1·x + c2·y, Vorzeichen).

    Bei einer nicht konvexen Fläche liegen Fächerdreiecke teils außerhalb;
    sie laufen dann gegen den Umlauf der Fläche und zählen negativ. Zuerst
    wurden sie einfach umgedreht — an echten Daten lagen die zwei Wege dann
    bis 2,5 % auseinander (06.11.2026).
    """
    for f in g.get("dachflaechen_lokal") or []:
        umlauf = 1.0 if _flaeche_xy([p[:2] for p in f]) >= 0 else -1.0
        for i in range(1, len(f) - 1):
            d = [f[0], f[i], f[i + 1]]
            (x0, y0, z0), (x1, y1, z1), (x2, y2, z2) = d
            det = (x1 - x0) * (y2 - y0) - (x2 - x0) * (y1 - y0)
            if abs(det) < 1e-9:
                continue                     # senkrecht oder entartet: deckt keine Fläche
            c1 = ((z1 - z0) * (y2 - y0) - (z2 - z0) * (y1 - y0)) / det
            c2 = ((x1 - x0) * (z2 - z0) - (x2 - x0) * (z1 - z0)) / det
            c0 = z0 - c1 * x0 - c2 * y0
            xy = [p[:2] for p in d]
            vorzeichen = umlauf
            if _flaeche_xy(xy) < 0:
                xy.reverse()
                vorzeichen = -umlauf
            yield xy, (c0, c1, c2), vorzeichen


def _ebenen(g: dict):
    """Die Dachflächen ganz, mit ausgeglichener Ebene (Newell, Schwerpunkt)."""
    for f in g.get("dachflaechen_lokal") or []:
        nx, ny, nz = _normale(f)
        if abs(nz) < 1e-9:
            continue
        mx, my, mz = (sum(p[k] for p in f) / len(f) for k in range(3))
        yield [p[:2] for p in f], (mx, my, mz, -nx / nz, -ny / nz)


def verwindung(g: dict) -> tuple[float, float]:
    """Wie weit die Dachflächen von einer Ebene abweichen.

    LoD2-Flächen sind nicht immer eben (gesehen: bis 2 cm). Weg A rechnet
    mit den exakten Fächerdreiecken, Weg B mit der ausgeglichenen Ebene; bei
    einer verwundenen Fläche dürfen sie sich bis Fläche mal Abweichung
    unterscheiden. Rückgabe: größte Abweichung in m und dieser Spielraum als
    Anteil am Volumen-Bezug (Grundrissfläche mal Firsthöhe).
    """
    groesste = spiel = 0.0
    for f, (xy, (mx, my, mz, ax, ay)) in zip(
            [f for f in g.get("dachflaechen_lokal") or [] if abs(_normale(f)[2]) >= 1e-9],
            _ebenen(g)):
        d = max(abs(p[2] - (mz + ax * (p[0] - mx) + ay * (p[1] - my))) for p in f)
        groesste = max(groesste, d)
        spiel += abs(_flaeche_xy(xy)) * d
    bezug = abs(_flaeche_xy(g["ring_lokal"])) * float(g.get("hoehe_m") or 0) or 1.0
    return groesste, spiel / bezug


def volumen_umriss(g: dict) -> tuple[float, float]:
    """Weg A: Volumen über dem Umriss unter dem Dach, analytisch.

    Jedes Dachdreieck wird auf den Umriss zugeschnitten; über dem Schnitt
    ist das Integral der ebenen Höhe die Fläche mal der Höhe im Schwerpunkt.
    Was kein Dach deckt, zählt mit der Traufhöhe (LoD2 lässt am Rand
    schmale Lücken). Rückgabe: Volumen und Deckungsgrad des Umrisses —
    über 1 heißt, Dachflächen liegen übereinander.
    """
    ring = g["ring_lokal"]
    if _flaeche_xy(ring) < 0:
        ring = list(reversed(ring))
    grund = _flaeche_xy(ring)
    if not g.get("dachflaechen_lokal"):
        return grund * float(g["hoehe_m"]), 1.0
    v = gedeckt = 0.0
    for xy, (c0, c1, c2), vz in _dreiecke(g):
        stueck = _clip(ring, xy)
        if len(stueck) < 3:
            continue
        a = _flaeche_xy(stueck)
        if a <= 0:
            continue
        sx, sy = _schwerpunkt(stueck, a)
        v += vz * a * (c0 + c1 * sx + c2 * sy)
        gedeckt += vz * a
    v += max(grund - gedeckt, 0.0) * OBJ._traufe(g)
    return v, gedeckt / grund if grund else 0.0


def _schwerpunkt(ring, a):
    cx = cy = 0.0
    n = len(ring)
    for i in range(n):
        p, q = ring[i], ring[(i + 1) % n]
        k = p[0] * q[1] - q[0] * p[1]
        cx += (p[0] + q[0]) * k
        cy += (p[1] + q[1]) * k
    return cx / (6 * a), cy / (6 * a)


def _kreuzungen(poly, y):
    """x-Intervalle, in denen die Waagrechte auf Höhe y im Polygon liegt."""
    xs = []
    for i in range(len(poly)):
        (ax, ay), (bx, by) = poly[i][:2], poly[(i + 1) % len(poly)][:2]
        if (ay > y) != (by > y):
            xs.append(ax + (y - ay) * (bx - ax) / (by - ay))
    xs.sort()
    return [(xs[i], xs[i + 1]) for i in range(0, len(xs) - 1, 2)]


def volumen_streifen(g: dict, schritt: float = 0.01) -> float:
    """Weg B: dieselbe Größe, in Streifen quer zur y-Achse integriert.

    Je Streifen: die x-Intervalle des Umrisses und jeder ganzen Dachfläche,
    dazwischen die höchste deckende Fläche, ihre Höhe entlang x exakt
    integriert; wo keine deckt, die Traufhöhe. Ganze Flächen statt Dreiecke,
    kein Zuschnitt, keine Schwerpunkte — ein anderer Weg zur selben Zahl
    (Leitlinie B7), derselbe Ansatz wie `geometrie.schnitt_flaeche`.
    Zuerst stand hier ein Punktraster; es sprang je nach Lage der Punkte auf
    den Kanten um bis zu 2 % (06.11.2026, echte Daten).
    """
    ring = g["ring_lokal"]
    if not g.get("dachflaechen_lokal"):
        return abs(_flaeche_xy(ring)) * float(g["hoehe_m"])
    flaechen = list(_ebenen(g))
    traufe = OBJ._traufe(g)
    ys = [p[1] for p in ring]
    v = 0.0
    y = min(ys) + schritt / 2
    while y < max(ys):
        umriss = _kreuzungen(ring, y)
        je = [(_kreuzungen(xy, y), ebene) for xy, ebene in flaechen]
        punkte = sorted({x for iv in umriss for x in iv}
                        | {x for ivs, _ in je for iv in ivs for x in iv})
        for x0, x1 in zip(punkte, punkte[1:]):
            xm = (x0 + x1) / 2
            if x1 - x0 <= 0 or not any(u0 <= xm <= u1 for u0, u1 in umriss):
                continue
            hoch = None
            for ivs, (mx, my, mz, ax, ay) in je:
                if any(u0 <= xm <= u1 for u0, u1 in ivs):
                    h = mz + ax * (xm - mx) + ay * (y - my)
                    if hoch is None or h > hoch:
                        hoch = h
            # linear in x: der Wert in der Mitte ist der Mittelwert
            v += (traufe if hoch is None else hoch) * (x1 - x0) * schritt
        y += schritt
    return v


def _auf_kante(p, a, b) -> bool:
    """Liegt der Grundrisspunkt p auf der Strecke a–b (auf 1 mm)?"""
    dx, dy = b[0] - a[0], b[1] - a[1]
    laenge2 = dx * dx + dy * dy
    if laenge2 == 0:
        return False
    t = ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / laenge2
    if not -1e-6 <= t <= 1 + 1e-6:
        return False
    return math.hypot(p[0] - (a[0] + t * dx), p[1] - (a[1] + t * dy)) < 0.001


# Wie weit der höchste Dachpunkt über der Gebäudehöhe des LoD2 liegen darf, damit
# die Wand im Export bis ans Dach reicht (#199, Körper 02; Chat 01 16.11.2026).
# Gemessen an fünf echten Körpern: Dach und Gebäudehöhe weichen um 1 bis 4 cm
# voneinander ab, in beide Richtungen. Die Gebäudehöhe ist ein abgeleitetes
# Attribut, die Dachgeometrie die Primärangabe. Endete die Wand an der Höhe,
# blieb bei Körper 02 (Dach 4 cm darüber) oben ein Spalt, das Netz −0,51 %.
# Chat 01, 17.11.2026 (Lauf am Objekt): angeglichen wird bis 30 cm, nicht
# „immer“ — sonst stimmen Netz und Rechnung per Konstruktion, und ein Dach,
# das wirklich zu hoch liegt (Aufbau, Datenfehler), fiele an der Probe nicht
# mehr auf. Gemessen an 9 Körpern (L6 und Objekt): 0, 0, 0, 2, 2, 2,8, 4,4, 7
# und 21 cm (Körper 04, Flachdach; vorher Spalt, ≈ 8,8 m² Wand zu wenig).
# Vorläufig; masse.json führt die Differenz je Körper (`wandoberkante`).
HOEHE_NAHE = 0.30
# Beim Heften folgt die Höhe eines Punkts der Ebene seiner Flächen nur, wenn
# jede dieser Flächen eben ist (kein Eckpunkt weiter als FLAECHE_EBEN neben
# ihrer Ausgleichsebene) und die Flächen sich über die neue Höhe auf
# HOEHE_EINIG einig sind; sonst bleibt die gemessene Höhe (#202 G1, von Chat 01
# bestätigt am 21.11.2026). Vermerke bei jeder Änderung:
# - 21.11.2026: 10 cm / 5 cm, gemessen an den Referenzlagen (Mansarde 71°:
#   feste Höhe 14 cm zu tief; gefaltete Fläche: Ausgleichsebene 2,5 m daneben).
FLAECHE_EBEN = 0.10
HOEHE_EINIG = 0.05
# Ab hier sagt das Maßblatt, dass verlängert wurde (Chat 01, 17.11.2026).
HOEHE_MELDEN = 0.10


def wandoberkante(g: dict, dachflaechen) -> tuple[float, dict]:
    """Bis wohin die Wand im Export reicht: Gebäudehöhe oder höchster Dachpunkt.

    Das Höhere von beidem, wenn das Dach höchstens HOEHE_NAHE darüber liegt.
    Liegt es weiter darüber, wird nicht angeglichen — gezählt, Warnung im
    Maßblatt, die Gegenprobe bleibt rot. Nur im Export, wie das Heften.
    """
    hoehe = float(g["hoehe_m"])
    dach = max((p[2] for f in dachflaechen for p in f), default=hoehe)
    diff = dach - hoehe
    if 0.0 < diff <= HOEHE_NAHE:
        return dach, {"angeglichen": True, "differenz_m": round(diff, 3), "zu_hoch": False,
                      "gemeldet": diff > HOEHE_MELDEN}
    return hoehe, {"angeglichen": False, "differenz_m": round(max(diff, 0.0), 3),
                   "zu_hoch": diff > HOEHE_NAHE, "gemeldet": diff > HOEHE_NAHE}


def dach_an_umriss(ring, dachflaechen) -> tuple[list, dict]:
    """Dachpunkte, die bis `OBJ.UMRISS_NAHE` neben dem Umriss liegen, auf ihn legen.

    #199 (iii), Entscheid Chat 01 16.11.2026. Die Dachkanten im LoD2 sitzen
    einige Zentimeter neben dem Grundriss (gemessen 4 bis 6 cm, Deckung 99,2
    bis 99,8 %). Dann ist das Netz aus Wänden und Dach nicht dicht, und die
    Gegenprobe über das Netz (#199 Nr. 1) wich bis 1,1 % ab. Statt die
    Toleranz der Gegenprobe zu weiten, wird die Ursache behoben: eine
    Geometrie für Volumen und Flächen. Geltungsbereich: nur dieser Export
    (Maßblatt, gbXML, OBJ, Bestand-Seite); Auskunft, Kennzahlen und 3D-Seite
    sehen das LoD2 unverändert.

    Der Punkt rückt waagerecht auf den nächsten Punkt des Umrisses; seine
    Höhe bleibt die gemessene, und ein Punkt, den mehrere Flächen teilen,
    rückt für alle an denselben Ort (seit 21.11.2026, siehe unten).
    Ein Punkt, der weiter als `UMRISS_NAHE` **außerhalb** liegt, wird nicht
    angeglichen — er wird gezählt und steht als Befund im Maßblatt.
    """
    n = len(ring)

    def naechster(x):
        # Erst die Ecken: ein Dachpunkt neben einer Umrissecke gehört auf die
        # Ecke. Auf die nächste Kante gelegt, bliebe ein Dreieck offen.
        ecke = min(((math.hypot(x[0] - c[0], x[1] - c[1]), (c[0], c[1])) for c in ring),
                   key=lambda t: t[0])
        if ecke[0] <= OBJ.UMRISS_NAHE:
            return ecke
        best = (float("inf"), None)
        for i in range(n):
            a, b = ring[i], ring[(i + 1) % n]
            dx, dy = b[0] - a[0], b[1] - a[1]
            l2 = dx * dx + dy * dy
            t = 0.0 if not l2 else max(0.0, min(1.0, ((x[0] - a[0]) * dx + (x[1] - a[1]) * dy) / l2))
            q = (a[0] + t * dx, a[1] + t * dy)
            d = math.hypot(x[0] - q[0], x[1] - q[1])
            if d < best[0]:
                best = (d, q)
        return best

    # Je Punkt einmal, nicht je Fläche (Fund 21.11.2026, Chat 01): Bis dahin
    # folgte die Höhe der Ebene der jeweiligen Fläche — ein Punkt, den zwei
    # Flächen teilen (First, Grat, Ecke), bekam je Fläche eine andere Höhe,
    # die Kante zerfiel, und das Netz zog Wände, die es nicht gibt (Dom +37 %,
    # Turmhelm 63 bis 156 m). Jetzt rückt jeder Punkt waagerecht auf den
    # Umriss, und seine **Höhe bleibt die gemessene** (LoD2 ist die
    # Primärangabe). Die Fläche kann dadurch um Millimeter bis Zentimeter
    # uneben werden; das misst `verwindung` und nennt das Maßblatt.
    # Verfeinert (Mansarde −1,6 % mit fester Höhe): folgt die Höhe der Ebene
    # jeder Fläche, die den Punkt trägt, und sind sich diese Flächen auf
    # DACHKANTE_NAHE einig, gilt ihr Mittel — die Wand trifft das Dach dann
    # dort, wo es am Umriss wirklich ist. Uneinig (der zerfallende First, der
    # Turmhelm mit ungleichem Versatz) bleibt die gemessene Höhe.
    ziel = {}
    for f in dachflaechen:
        for p in f:
            schl = (round(p[0], 4), round(p[1], 4), round(p[2], 4))
            if schl not in ziel:
                ziel[schl] = (naechster(p), p)
    hoehen = {}
    for f in dachflaechen:
        nx, ny, nz = _normale(f)
        mitte = [sum(p[i] for p in f) / len(f) for i in range(3)]
        # Nur eine ebene Fläche hat eine Ebene, der man folgen kann. Eine
        # gefaltete (flach und steil in einem Vieleck) bekäme Höhen aus ihrer
        # Ausgleichsebene — 8,5 statt 6 m am Knick (Referenzlage, 21.11.2026).
        l = math.sqrt(nx * nx + ny * ny + nz * nz) or 1.0
        if max(abs((nx * (p[0] - mitte[0]) + ny * (p[1] - mitte[1]) + nz * (p[2] - mitte[2])) / l)
               for p in f) > FLAECHE_EBEN:
            continue
        for p in f:
            schl = (round(p[0], 4), round(p[1], 4), round(p[2], 4))
            (d, q), _ = ziel[schl]
            if 1e-6 < d <= OBJ.UMRISS_NAHE and abs(nz) > 1e-9:
                hoehen.setdefault(schl, []).append(
                    mitte[2] - (nx * (q[0] - mitte[0]) + ny * (q[1] - mitte[1])) / nz)

    def hoehe_neu(schl, p):
        zs = hoehen.get(schl) or []
        if zs and max(zs) - min(zs) <= HOEHE_EINIG:
            return sum(zs) / len(zs)
        gemessen.add(schl)
        return p[2]
    gemessen = set()
    neu, geheftet, groesste, zu_weit = [], 0, 0.0, 0
    gezaehlt = set()
    for f in dachflaechen:
        g = []
        for p in f:
            schl = (round(p[0], 4), round(p[1], 4), round(p[2], 4))
            (d, q), _ = ziel[schl]
            if 1e-6 < d <= OBJ.UMRISS_NAHE:
                g.append([q[0], q[1], hoehe_neu(schl, p)])
                if schl not in gezaehlt:
                    geheftet += 1
                    groesste = max(groesste, d)
            else:
                if d > OBJ.UMRISS_NAHE and not _im_ring(p, ring) and schl not in gezaehlt:
                    zu_weit += 1
                g.append(list(p))
            gezaehlt.add(schl)
        neu.append(g)
    return neu, {"geheftet_punkte": geheftet, "groesste_verschiebung_m": round(groesste, 3),
                 "zu_weit_aussen_punkte": zu_weit, "grenze_m": OBJ.UMRISS_NAHE,
                 # Chat 01, 21.11.2026: wie oft die gemessene Höhe blieb (Fläche
                 # nicht eben oder Flächen uneinig) — ins Maßblatt.
                 "hoehe_gemessen_punkte": len(gemessen)}


def _im_ring(p, ring) -> bool:
    """Punkt im Polygon (Strahlverfahren), nur x und y."""
    drin = False
    n = len(ring)
    for i in range(n):
        (x1, y1), (x2, y2) = ring[i][:2], ring[(i + 1) % n][:2]
        if (y1 > p[1]) != (y2 > p[1]) and p[0] < x1 + (p[1] - y1) * (x2 - x1) / (y2 - y1):
            drin = not drin
    return drin


def bereinige(ring, dachflaechen) -> tuple[list, list, dict]:
    """#199 Nr. 4: Umrisspunkte zusammenlegen, deckungsgleiche Dachflächen einmal.

    Vorfall 15.11.2026 (Importtest des Gründers): eine Dachfläche von
    30,65 m² stand doppelt im Export, und der Umriss hatte eine Kante von
    2 cm, die im Maßblatt als eigene Fassade erschien. Lokal ließ sich der
    Lauf nicht nachstellen (16.11.2026); beides wirkt deshalb nur dort, wo
    es sicher richtig ist:

    * Zwei Dachflächen mit derselben Punktmenge (auf 1 cm) können nicht
      beide echt sein; die zweite fällt weg.
    * Aufeinanderfolgende Umrisspunkte näher als `OBJ.UMRISS_NAHE` werden
      zu einem (dieselbe Konstante wie bei Nr. 2 und (iii)). Bleiben keine
      drei Punkte, bleibt der Umriss, wie er war.

    Eine Kopie für den Export; der Kontext bleibt unverändert. Was bereinigt
    wurde, steht im Maßblatt, nicht still.
    """
    # Von den zwei Punkten einer zu kurzen Kante fällt der weg, dessen
    # Wegfall die Fläche am wenigsten ändert — der Zwischenpunkt auf der
    # Geraden, nicht die echte Ecke daneben.
    neu, kanten = [list(p) for p in ring], []

    def dreieck(i):
        a, b, c = neu[i - 1], neu[i], neu[(i + 1) % len(neu)]
        return abs((b[0] - a[0]) * (c[1] - a[1]) - (c[0] - a[0]) * (b[1] - a[1])) / 2

    while len(neu) > 3:
        laenge, i = min((math.dist(neu[i][:2], neu[(i + 1) % len(neu)][:2]), i) for i in range(len(neu)))
        if laenge >= OBJ.UMRISS_NAHE:
            break
        j = (i + 1) % len(neu)
        kanten.append(laenge)
        del neu[i if dreieck(i) <= dreieck(j) else j]
    # Deckungsgleich heißt: dieselbe Punktmenge nach Rundung auf 1 cm. Das
    # ist eine Rundung, keine Toleranz — zwei Punkte 0,4 und 0,6 cm
    # auseinander fallen verschieden. Es schadet nicht: dann bleibt eine
    # Doppelfläche stehen, und die Zeile im Maßblatt fehlt (Chat 01, 16.11.).
    gesehen, dach = set(), []
    for f in dachflaechen:
        zeichen = frozenset(tuple(round(c, 2) for c in p) for p in f)
        if zeichen in gesehen:
            continue
        gesehen.add(zeichen)
        dach.append(f)
    return neu, dach, {"umrisspunkte_zusammengelegt": len(kanten),
                       "kuerzeste_kante_m": round(min(kanten), 3) if kanten else None,
                       "doppelte_dachflaechen": len(dachflaechen) - len(dach)}


def koerper(kontext: dict) -> list[dict]:
    """Die Bestandshäuser mit Körper (LoD2) und ihr ALKIS-Partner."""
    alle = (kontext.get("bestand") or {}).get("gebaeude") or []
    alkis = {g["id"]: g for g in alle if g.get("quelle") == "alkis"}
    # Gegen den Uhrzeigersinn, wie kontext.py schreibt — aber nicht darauf
    # verlassen: ohne Dachflächen zeichnet obj._gebaeude ein Prisma, dessen
    # Wände dem Umlauf folgen. Ein Ring im Uhrzeigersinn ergab Wände nach
    # innen und ein negatives Volumen (Block 81, 06.11.2026).
    aus = []
    for g in alle:
        if not (g.get("quelle") == "lod2" and g.get("ring_lokal") and g.get("hoehe_m")):
            continue
        ring = g["ring_lokal"] if _flaeche_xy(g["ring_lokal"]) >= 0 else list(reversed(g["ring_lokal"]))
        # #199 Nr. 4: vor dem Heften bereinigen, damit nichts an einem Punkt
        # haftet, den es gleich nicht mehr gibt.
        ring, dach_roh, bereinigt = bereinige(ring, g.get("dachflaechen_lokal") or [])
        # #199 (iii): das Dach an den Umriss heften — eine Kopie, das LoD2 im
        # Kontext bleibt, wie es ist (Auskunft und 3D-Seite lesen es).
        dach, heftung = dach_an_umriss(ring, dach_roh)
        # Körper 02: die Wand endet am Dach, nicht an der abgeleiteten Höhe.
        oben, oberkante = wandoberkante(g, dach)
        aus.append(dict(g, _alkis=alkis.get(g.get("alkis_id")), ring_lokal=ring,
                        dachflaechen_lokal=dach, _heftung=heftung, _bereinigt=bereinigt,
                        hoehe_m=oben, _hoehe_lod2=g["hoehe_m"], _oberkante=oberkante))
    return aus


def ohne_koerper(kontext: dict) -> list[dict]:
    """ALKIS-Häuser ohne LoD2-Partner: Umriss ja, Höhe nein."""
    alle = (kontext.get("bestand") or {}).get("gebaeude") or []
    return [g for g in alle if g.get("quelle") == "alkis" and not g.get("lod2_id")]


def netz_je_koerper(kontext: dict, liste: list[dict]) -> tuple["OBJ.Netz", list[list[dict]]]:
    """Ein Netz für alle Körper und je Körper seine Flächen mit Art."""
    null = kontext["bezugspunkt"]["gelaende_m_nhn"]
    netz = OBJ.Netz()
    je = []
    for i, g in enumerate(liste, 1):
        gruppe = f"bestand-{i:02d}"
        vorher = len(netz.flaechen)
        # Versprünge im Inneren des Grundrisses (#183) sind Außenwände über dem
        # niedrigeren Dach. Bis 14.11.2026 hier abgeschaltet;
        # Entscheid des Gründers 08.11.2026: ins Maßblatt („Versprung,
        # Richtung, Fläche“) und in die gbXML-Datei. Block 82 hält Fassaden
        # plus Versprünge gegen die ganze Wandfläche.
        OBJ._gebaeude(netz, [g], null, gruppe, "bestand", "bestanddach", innere_stufen=True)
        fuss = round((g.get("gelaende_m_nhn") or null) - null, 3)
        flaechen = []
        for ecken, _, material in netz.flaechen[vorher:]:
            poly = [netz.punkte[e - 1] for e in ecken]
            if material == "bestanddach":
                art = "Roof"
            elif all(abs(p[2] - fuss) < 1e-6 for p in poly):
                art = "SlabOnGrade"
            else:
                art = "ExteriorWall"
            flaechen.append({"art": art, "poly": poly})
        _kennungen(gruppe, g["ring_lokal"], fuss, flaechen)
        je.append(flaechen)
    return netz, je


def _kennungen(gruppe: str, ring, fuss: float, flaechen: list[dict]) -> None:
    """Stabile Kennungen je Fläche (#199 Nr. 3, 16.11.2026).

    Bis dahin zählten die Kennungen über alle Flächen durch (`f017` …); kam
    eine Fläche dazu, hießen alle folgenden anders (Importtest 15.11.2026:
    Dachflächen f019–f024 statt f017–f022), und jede Zuordnung über die
    Kennung brach. Jetzt aus Körper, Art und Lage: Wände nach ihrer Kante
    im Umriss („3-4“ wie im Maßblatt) und ihrer Reihenfolge darauf, Dächer
    und Versprünge in der Reihenfolge ihrer Quelle, der Boden einmal.
    """
    n = len(ring)
    zaehler: dict[str, int] = {}

    def neu(art: str) -> str:
        zaehler[art] = zaehler.get(art, 0) + 1
        return f"{gruppe}-{art}-{zaehler[art]}"
    for f in flaechen:
        unten = [p for p in f["poly"] if abs(p[2] - fuss) < 1e-6]
        if f["art"] == "Roof":
            f["id"] = neu("dach")
        elif f["art"] == "SlabOnGrade":
            f["id"] = neu("boden")
        elif len(unten) >= 2:
            kante = next((i for i in range(n)
                          if all(_auf_kante(p, ring[i], ring[(i + 1) % n]) for p in unten)), None)
            if kante is None:
                f["id"] = neu("wand")
                continue
            a = ring[kante]
            stueck = min(math.dist(p[:2], a) for p in unten)
            f["_kante"], f["_ab"] = f"{kante + 1}-{(kante + 1) % n + 1}", stueck
        else:
            f["id"] = neu("versprung")
    # Wandstücke je Kante nach ihrem Abstand vom Kantenanfang.
    for kante in sorted({f["_kante"] for f in flaechen if "_kante" in f}):
        stuecke = sorted((f for f in flaechen if f.get("_kante") == kante), key=lambda f: f["_ab"])
        for i, f in enumerate(stuecke, 1):
            f["id"] = f"{gruppe}-wand-{kante}-{i}"
    for f in flaechen:
        f.pop("_kante", None)
        f.pop("_ab", None)


# --------------------------------------------------------------------------
# Maße
# --------------------------------------------------------------------------
def _w(wert, einheit: str, herkunft: str, quelle: str) -> dict:
    return {"wert": wert, "einheit": einheit, "herkunft": herkunft, "quelle": quelle}


def plz_aus_eingabe(eingabe: str | None) -> str | None:
    """Die Postleitzahl, wenn der Nutzer sie eingegeben hat — sonst None.

    Nur aus der Eingabe, nie ersetzt, nie aufgefüllt (Chat 01, 16.11.2026,
    Bedingung 2): die Gebäudereferenz führt keine PLZ, und eine aus der
    Umgebung geholte wäre eine erfundene. Zerlegt wird mit derselben Stelle,
    die die Adresse auflöst (`sitecontext.adresse.zerlegen`).
    """
    if not eingabe:
        return None
    try:
        return AD.zerlegen(eingabe.split(";")[0])["plz"]
    except AD.AdressFehler:
        return None


def plz_im_lauf(ordner: Path) -> str | None:
    """Die PLZ aus der Eingabe eines Laufs (`grundstueck.geojson`, Feld adresse.eingabe)."""
    try:
        gd = json.loads((Path(ordner) / "grundstueck.geojson").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return plz_aus_eingabe((gd.get("adresse") or {}).get("eingabe"))


def _dachkanten(g: dict) -> dict:
    """Welche Dachkanten nur mit Toleranz als gemeinsam galten (#199 Fehler 2).

    Nicht still: je Körper die Zahl der Kantenpaare und der größte Abstand,
    damit jeder Lauf die Verteilung misst, auf der `OBJ.DACHKANTE_NAHE` steht.
    """
    _, angl = OBJ.freie_dachkanten(g.get("dachflaechen_lokal") or [])
    return {"kantenpaare": len(angl) // 2,
            "groesster_abstand_m": round(max(angl), 3) if angl else 0.0,
            "grenze_m": OBJ.DACHKANTE_NAHE}


def _wand_fehlt(kontext: dict, g: dict, wand: float) -> dict:
    """Wie viel Wand fehlt, wo sie bei der gemessenen Höhe endet (Dach > HOEHE_NAHE darüber).

    Chat 01, 21.11.2026 (sechstes Blatt § 2 Nr. 1): Das Maßblatt sagt nicht
    nur „zu hoch“, sondern was es heißt — die Wand ist zu klein, der Bedarf
    damit zu klein; das ist die unzulässige Richtung (DR-0032). Gerechnet mit
    demselben Netz, einmal ohne die Deckelung (Wand bis zum Dach): die
    Differenz ist, was die Deckelung wegnimmt. Nur für `zu_hoch`.
    """
    if not g["_oberkante"].get("zu_hoch"):
        return {}
    oben = max(p[2] for f in g["dachflaechen_lokal"] for p in f)
    _, je = netz_je_koerper(kontext, [dict(g, hoehe_m=oben)])
    voll = sum(flaeche_3d(f["poly"]) for f in je[0] if f["art"] == "ExteriorWall")
    fehlt = max(voll - wand, 0.0)
    return {"wand_fehlt_m2": round(fehlt, 2), "wand_fehlt_anteil": round(fehlt / voll, 4) if voll else None}


def wand_zu_klein_satz(m: dict) -> str:
    """Der Klassensatz über allen Körpern (Chat 01, 21. und 22.11.2026).

    Gezählt wird, was im gbXML steht: der Leser fragt, wie falsch sein Import
    sein kann (siebtes Blatt § 3). Körper der Klasse, die nicht im gbXML
    stehen, stehen trotzdem im OBJ des Pakets — dort gilt ihre eigene, oft
    größere Zahl, und der Satz nennt sie dort.
    """
    def pz(liste):
        return str(round(max((o.get("wand_fehlt_anteil") or 0.0) for o in liste) * 100, 1)).replace(".", ",")
    drin, draussen = [], []
    for k in m["koerper"]:
        o = k.get("wandoberkante") or {}
        if o.get("zu_hoch"):
            (drin if im_gbxml(k)[0] else draussen).append(o)
    if not drin and not draussen:
        return ""
    grund = f"weil das Dach mehr als {HOEHE_NAHE * 100:.0f} cm über der Gebäudehöhe liegt"
    teile = []
    if drin:
        n = len(drin)
        teile.append(f"Bei {n} {'Körper' if n == 1 else 'Körpern'} im gbXML endet die Wand bei der gemessenen "
                     f"Höhe, {grund}; die Wandfläche kann dort um bis zu {pz(drin)} % zu klein sein, der "
                     f"Wärmebedarf damit zu klein.")
    if draussen:
        n = len(draussen)
        wer = (("Ein weiterer Körper dieser Klasse" if n == 1 else f"Weitere {n} Körper dieser Klasse") if drin else
               f"Bei {n} Körper{'' if n == 1 else 'n'} endet die Wand bei der gemessenen Höhe, {grund}; "
               f"{'er' if n == 1 else 'sie'}")
        teile.append(f"{wer} {'steht' if n == 1 else 'stehen'} nicht im gbXML (siehe „Nicht im gbXML“), wohl "
                     f"aber im OBJ; dort kann die Wand um bis zu {pz(draussen)} % zu klein sein.")
    return " ".join(teile)


def masse(kontext: dict, plz: str | None = None) -> dict:
    """Maße je Körper, jeder Wert mit Herkunft (DR-0020).

    `plz` nur aus der Eingabe (`plz_aus_eingabe`); sie geht in den Standort
    des gbXML und in den Hinweis des Maßblatts.
    """
    basis = (kontext.get("bestand") or {}).get("herkunft") or HK.NICHT_ABLEITBAR
    if erfunden(kontext):
        basis = HK.PLATZHALTER
    gerechnet = HK.schwaechste([HK.ABGELEITET, basis])
    liste = koerper(kontext)
    _, je = netz_je_koerper(kontext, liste)
    null = kontext["bezugspunkt"]["gelaende_m_nhn"]
    nord = AR.fuer_kontext(kontext)
    aus = []
    for i, (g, flaechen) in enumerate(zip(liste, je), 1):
        q = g.get("hoehe_quelle") or "LoD2"
        ring = g["ring_lokal"]
        # Fassaden je Kante; die Wandfläche sind die Wände des Körpers, deren
        # Fuß auf dieser Kante liegt (Giebel sind in Stücke geteilt).
        fuss = round((g.get("gelaende_m_nhn") or null) - null, 3)
        fassaden = AR.fassaden(ring, nord["konvergenz_grad"])
        for f in fassaden:
            f["wandflaeche_m2"] = round(sum(
                flaeche_3d(w["poly"]) for w in flaechen if w["art"] == "ExteriorWall"
                and all(_auf_kante(p, f["von"], f["nach"]) for p in w["poly"] if abs(p[2] - fuss) < 1e-6)
                and sum(abs(p[2] - fuss) < 1e-6 for p in w["poly"]) >= 2), 2)
        # Versprünge: Außenwände, deren Fuß nicht am Gelände steht — sie
        # stehen auf dem niedrigeren Dach (obj._innere_stufen). Je Wand eine
        # Zeile mit Richtung, wie die Fassaden nach Norden gedreht.
        verspruenge = []
        for w in flaechen:
            if w["art"] != "ExteriorWall" or any(abs(p[2] - fuss) < 1e-6 for p in w["poly"]):
                continue
            nx, ny, _ = _normale(w["poly"])
            az = (math.degrees(math.atan2(nx, ny)) + nord["konvergenz_grad"]) % 360.0
            unten = min(p[2] for p in w["poly"])
            # Nicht „basis“ nennen: das ist hier schon die Herkunft (14.11.2026
            # überschrieben, der Prüflauf fiel am Maßblatt).
            unterkante = [p for p in w["poly"] if abs(p[2] - unten) < 1e-6]
            laenge = max((math.dist(a[:2], b[:2]) for a in unterkante for b in unterkante), default=0.0)
            verspruenge.append({"nr": len(verspruenge) + 1, "laenge_m": round(laenge, 2),
                                "hoehe_m": round(max(p[2] for p in w["poly"]) - unten, 2),
                                "wandflaeche_m2": round(flaeche_3d(w["poly"]), 2),
                                "azimut_grad": round(az, 1), "himmelsrichtung": AR.himmelsrichtung(az)})
        dachrichtungen = []
        for f in g.get("dachflaechen_lokal") or []:
            nx, ny, nz = _normale(f)
            if nz < 0:
                nx, ny, nz = -nx, -ny, -nz
            laenge = math.sqrt(nx * nx + ny * ny + nz * nz) or 1.0
            neigung = math.degrees(math.acos(min(1.0, nz / laenge)))
            eintrag = {"flaeche_m2": round(flaeche_3d(f), 2), "neigung_grad": round(neigung, 1)}
            if neigung >= 1.0:
                az = (math.degrees(math.atan2(nx, ny)) + nord["konvergenz_grad"]) % 360.0
                eintrag.update(azimut_grad=round(az, 1), himmelsrichtung=AR.himmelsrichtung(az))
            dachrichtungen.append(eintrag)
        va, deckung = volumen_umriss(g)
        vb = volumen_streifen(g)
        vn = volumen_huelle([f["poly"] for f in flaechen])
        grund = abs(_flaeche_xy(ring))
        verw_m, verw_anteil = verwindung(g)
        probe = gegenprobe_einig(va, vb, vn, verw_anteil)
        neigungen = []
        for f in g.get("dachflaechen_lokal") or []:
            nx, ny, nz = _normale(f)
            laenge = math.sqrt(nx * nx + ny * ny + nz * nz) or 1.0
            neigungen.append(round(math.degrees(math.acos(min(1.0, abs(nz) / laenge))), 1))
        summe = {art: round(sum(flaeche_3d(f["poly"]) for f in flaechen if f["art"] == art), 2)
                 for art in ("ExteriorWall", "Roof", "SlabOnGrade")}
        huelle = sum(summe.values())
        alk = g.get("_alkis") or {}
        traufe = OBJ._traufe(g)
        dform = g.get("dachform")
        aus.append({
            "id": f"bestand-{i:02d}",
            "lod2_id": g.get("id"), "alkis_id": g.get("alkis_id"),
            "nutzung": g.get("nutzungsbezeichnung"), "funktion": g.get("funktion"),
            "stand_alkis": g.get("stand"),
            "umriss": {"ecken_lokal": ring,
                       "umfang_m": _w(round(sum(f["laenge_m"] for f in fassaden), 2), "m", basis, q)},
            "fassaden": fassaden,
            "verspruenge": verspruenge,
            "bereinigt": g["_bereinigt"],
            "thermische_huelle": thermische_huelle(g),
            "dach_an_umriss": g["_heftung"],
            "dachkanten": _dachkanten(g),
            "wandoberkante": dict(g["_oberkante"], **_wand_fehlt(kontext, g, summe["ExteriorWall"])),
            "dachflaechen": dachrichtungen,
            "grundflaeche_m2": _w(round(grund, 2), "m²", gerechnet, "aus dem LoD2-Umriss gerechnet"),
            "grundflaeche_alkis_m2": (_w(alk.get("grundflaeche_m2"), "m²", basis, "ALKIS")
                                      if alk.get("grundflaeche_m2") is not None else None),
            "gelaende_m_nhn": _w(g.get("gelaende_m_nhn") or null, "m NHN", basis, q),
            "traufhoehe_m": _w(round(traufe, 2), "m über Gelände", basis, q),
            # Angezeigt wird die Höhe aus dem LoD2; die Wandoberkante des
            # Exports steht unter „wandoberkante“ (Körper 02).
            "firsthoehe_m": _w(round(float(g.get("_hoehe_lod2", g["hoehe_m"])), 2), "m über Gelände", basis, q),
            "firsthoehe_m_nhn": _w(g.get("firsthoehe_m_nhn"), "m NHN", basis, q),
            "dachform": _w(DACHFORM.get(str(dform), f"Code {dform} (nicht in der Liste)")
                           if dform else "nicht angegeben", "", basis, q),
            "dachneigung_grad": _w(sorted(set(neigungen)) or [0.0], "Grad", gerechnet,
                                   "aus den Dachflächen gerechnet"),
            "wandflaeche_m2": _w(summe["ExteriorWall"], "m²", gerechnet, "aus dem Körper gerechnet"),
            "dachflaeche_m2": _w(summe["Roof"], "m²", gerechnet, "aus dem Körper gerechnet"),
            "bodenflaeche_m2": _w(summe["SlabOnGrade"], "m²", gerechnet, "aus dem Körper gerechnet"),
            "volumen_m3": _w(round(va, 1), "m³ über Gelände", gerechnet,
                             "über dem Umriss unter dem Dach, analytisch; gegengerechnet in Streifen"),
            "a_v": _w(round(huelle / va, 3) if va > 0 else None, "1/m", gerechnet,
                      "geometrische Hülle durch Volumen, nicht nach GModG"),
            "gegenprobe": {"volumen_analytisch_m3": round(va, 2), "volumen_streifen_m3": round(vb, 2),
                           **probe, "dach_deckt_umriss": round(deckung, 3),
                           "dachflaechen_verwindung_m": round(verw_m, 3),
                           # Das gezeichnete Netz ist nur dicht, wenn das Dach genau
                           # den Umriss deckt; ragt es darüber, weicht dies ab.
                           "volumen_netz_m3": round(vn, 2)},
        })
    return {
        # 0.2 (#199 Punkt 1, 16.11.2026): stabile IDs, Wandoberkante, Dach am
        # Umriss, Standort — einmal erhöht für alles, was seit 0.1 dazukam.
        # 0.3 (#202 G1, 21.11.2026): Heften je Punkt, Netzbau (Wand bis zum
        # Dachrand, T-Stoß, Stufenwand) — Wandflächen ändern sich; dazu
        # dach_an_umriss.hoehe_gemessen_punkte.
        "format": "firn-bestand-masse", "version": "0.3",
        "datenklasse": kontext.get("datenklasse") or "nicht angegeben",
        "erfunden": erfunden(kontext),
        "kontext_erzeugt_am": kontext.get("erzeugt_am"),
        "einheiten": "Meter; x Osten, y Norden, z oben; Nullpunkt Bezugspunkt des Grundstücks",
        "vorbehalt": VORBEHALT,
        "verwendung": VERWENDUNG,
        "nordrichtung": nord,
        # Was die Fachsoftware nicht aus der Datei las (Test A/B, 16.11.2026)
        # und von Hand zu setzen ist (#199 Nr. 6): nur Werte, die die Kette hat.
        "standort": {"plz": plz,
                     "plz_herkunft": "aus der Eingabe" if plz else "nicht angegeben",
                     "hoehe_m_nhn": None if erfunden(kontext)
                     else kontext["bezugspunkt"].get("gelaende_m_nhn")},
        "koerper": aus,
        "ohne_koerper": [{"alkis_id": g["id"], "nutzung": g.get("nutzungsbezeichnung"),
                          "grundflaeche_m2": g.get("grundflaeche_m2"),
                          "grund": "kein LoD2-Körper gepaart — Umriss bekannt, Höhe nicht"}
                         for g in ohne_koerper(kontext)],
    }


# --------------------------------------------------------------------------
# Ausgaben
# --------------------------------------------------------------------------
def gegenprobe_einig(va: float, vb: float, vn: float, verw_anteil: float) -> dict:
    """Sind die Wege zum Volumen einig — **alle drei** (#199 Nr. 1, 16.11.2026)?

    `volumen_umriss` und `volumen_streifen` rechnen dasselbe Modell (Dach über
    dem Umriss) auf zwei Arten: zwei Implementierungen, keine zwei Quellen.
    Der andere Weg ist das Netz (`volumen_huelle` über die geschriebenen
    Flächen). Bis dahin wurde es gerechnet und gespeichert, aber nicht
    ausgewertet — und der Export sagte `einig: true` bei 6 % Abweichung im
    Netz (Importtest 15.11.2026, doppelte Versprünge). Einig heißt jetzt:
    alle drei innerhalb der Toleranz, plus die Verwindung der Dachflächen.
    """
    grenze = VOLUMEN_TOLERANZ + verw_anteil
    streifen = abs(va - vb) <= grenze * max(va, vb, 1e-9)
    netz = abs(va - vn) <= grenze * max(va, vn, 1e-9)
    return {"einig": streifen and netz, "einig_streifen": streifen, "einig_netz": netz}


def probe_abweichung(gp: dict) -> float:
    """Die größere Abweichung von Netz und Streifen gegen das analytische Volumen, mit Vorzeichen."""
    va = gp.get("volumen_analytisch_m3") or 0.0
    if va <= 0:
        return 0.0
    ab = [(gp.get(s) - va) / va for s in ("volumen_netz_m3", "volumen_streifen_m3")
          if gp.get(s) is not None]
    return max(ab, key=abs) if ab else 0.0


def im_gbxml(k: dict) -> tuple[bool, str]:
    """Geht dieser Körper ins gbXML — und wenn nicht, warum? (eine Stelle)

    Nicht hinein: außerhalb der thermischen Hülle (#199 Nr. 5), oder die
    Volumenprobe weicht um PROBE_GBXML_GRENZE oder mehr ab (Absicherung).
    """
    if k["thermische_huelle"]["wert"].startswith("außerhalb"):
        return False, "huelle"
    gp = k.get("gegenprobe") or {}
    if not gp.get("einig", True) and abs(probe_abweichung(gp)) >= PROBE_GBXML_GRENZE:
        return False, "probe"
    return True, ""


def _prozent(x: float) -> str:
    """Vorzeichen und Dezimalkomma: −2,9 %."""
    return (f"{x * 100:+.1f}".replace("-", "\u2212").replace(".", ",")) + " %"


def raumname(k: dict) -> str:
    """Name des Raums im gbXML; mit fehlgeschlagener Probe trägt er die Abweichung (in EVEBI sichtbar)."""
    name = k["id"] + (" · " + k["nutzung"] if k.get("nutzung") else "")
    gp = k.get("gegenprobe") or {}
    if not gp.get("einig", True):
        name += f" (Probe: Volumen {_prozent(probe_abweichung(gp))})"
    return name


def _komma(v: float) -> str:
    return f"{v:.2f}".replace(".", ",")


def _koord(p) -> str:
    return ("<CartesianPoint>" + "".join(f"<Coordinate>{c:.3f}</Coordinate>" for c in p)
            + "</CartesianPoint>")


# Eine Zone je Datei, ohne conditionType und ohne Temperatur (#199 Nr. 8,
# Chat 01 17.11.2026: Test C3). Ohne Zone bilanziert EVEBI nicht (Lauf am
# Objekt: „Es sind keine Zonen vorhanden“, kein Ve, kein A/V). Bis C3
# ausgewertet ist, schreibt der Export keine Zone (zone=False); nur die
# Testdatei C3 setzt sie, über denselben Weg.
ZONE_ID = "zone-bestand"
ZONE_NAME = "Bestand (eine Zone, ohne Temperatur — vom Energieberater zu teilen)"


def gbxml(kontext: dict, m: dict, titel: str, zone: bool = False) -> str:
    """gbXML mit einem Gebäude, einem Raum je Körper und seinen Flächen.

    Koordinaten wie im OBJ: Meter ab dem Bezugspunkt, z = 0 auf dessen
    Geländehöhe, y nach Gitternord. CADModelAzimuth ist der Winkel von
    geografisch Nord zur y-Achse im Uhrzeigersinn, also die Konvergenz
    (sitecontext.ausrichtung). Die Flächen sind so umlaufen, dass die
    Normale nach außen zeigt.
    """
    liste = koerper(kontext)
    _, je = netz_je_koerper(kontext, liste)
    bp = kontext["bezugspunkt"]
    lage = (f"<Latitude>{bp['lat']:.7f}</Latitude><Longitude>{bp['lon']:.7f}</Longitude>"
            f"<Elevation>{bp['gelaende_m_nhn']:.2f}</Elevation>")
    if m["erfunden"]:
        # Ein erfundener Ort bekommt keine Lage: er läge sonst auf einer
        # realen Koordinate (DR-0027 Nachtrag 27.10.2026 Ziff. 2).
        lage = "<Elevation>0</Elevation>"
    # Die PLZ ist im Schema Pflicht und steht vorn in Location. Ohne PLZ aus
    # der Eingabe fehlt sie, und das Maßblatt sagt es (OHNE_PLZ).
    plz = (m.get("standort") or {}).get("plz")
    if plz:
        lage = f"<ZipcodeOrPostalCode>{escape(plz)}</ZipcodeOrPostalCode>{lage}"
    konv = m["nordrichtung"]["konvergenz_grad"]
    raeume, flaechen = [], []
    for k, liste_f in zip(m["koerper"], je):
        # #199 Nr. 5: außerhalb der Hülle nicht ins gbXML; die Wand des Hauses
        # zur Garage bleibt dadurch Außenwand (Bedingung 4). Absicherung: auch
        # nicht, wenn die Volumenprobe um PROBE_GBXML_GRENZE oder mehr abweicht.
        if not im_gbxml(k)[0]:
            continue
        raum = f"raum-{k['id']}"
        raeume.append(
            f'<Space id={quoteattr(raum)}{f" zoneIdRef={quoteattr(ZONE_ID)}" if zone else ""}>'
            f'<Name>{escape(raumname(k))}</Name>'
            f'<Area>{k["grundflaeche_m2"]["wert"]:.2f}</Area>'
            f'<Volume>{k["volumen_m3"]["wert"]:.2f}</Volume></Space>')
        for j, f in enumerate(liste_f, 1):
            flaechen.append(
                f'<Surface id={quoteattr(f["id"])} '
                f'surfaceType="{f["art"]}" constructionIdRef="{KONSTRUKTION_ID}" '
                f'exposedToSun="{"false" if f["art"] == "SlabOnGrade" else "true"}">'
                f'<AdjacentSpaceId spaceIdRef={quoteattr(raum)}/>'
                f'{rechteck_xml(rechteck_geometrie(f["poly"], konv))}'
                f'<PlanarGeometry><PolyLoop>{"".join(_koord(p) for p in f["poly"])}</PolyLoop>'
                f'</PlanarGeometry></Surface>')
    boden = sum(k["grundflaeche_m2"]["wert"] for k in m["koerper"] if im_gbxml(k)[0])
    kommentar = (f"<!-- {escape(titel)} · Datenklasse {escape(m['datenklasse'])} · "
                 f"{escape(rechenstand(m))} · "
                 f"{escape(m['vorbehalt'])}"
                 + (f" · ERFUNDENE DATEN: {escape(m['erfunden'])}" if m["erfunden"] else "")
                 + " -->")
    return (f'<?xml version="1.0" encoding="UTF-8"?>\n{kommentar}\n'
            f'<gbXML xmlns="{GBXML_NS}" version="{GBXML_VERSION}" useSIUnitsForResults="true" '
            f'temperatureUnit="C" lengthUnit="Meters" areaUnit="SquareMeters" '
            f'volumeUnit="CubicMeters">'
            f'<Campus id="campus"><Location>{lage}<CADModelAzimuth>{konv % 360:.2f}</CADModelAzimuth>'
            f'<Name>{escape(titel)}</Name></Location>'
            f'<Building id="bestand" buildingType="Unknown"><Name>Bestand</Name>'
            f'<Area>{boden:.2f}</Area>{"".join(raeume)}</Building>'
            f'{"".join(flaechen)}</Campus>'
            f'<Construction id="{KONSTRUKTION_ID}"><Name>{KONSTRUKTION_NAME}</Name></Construction>'
            + (f'<Zone id="{ZONE_ID}"><Name>{escape(ZONE_NAME)}</Name></Zone>' if zone else "")
            + '</gbXML>\n')


def masse_tabellen(m: dict, ohne: tuple = ()) -> str:
    """Die Tabellen je Körper — dieselben im Maßblatt und auf der Bestand-Seite (Stufe 1, C).

    `ohne`: Schlüssel, die eine Seite nicht zeigt. Die öffentliche Bestand-Seite
    zeigt A/V nicht: der Wert verweist auf die Energieberechnung.
    """
    e = html.escape

    def zeile(name, w):
        if not w:
            return ""
        wert = w["wert"]
        if isinstance(wert, list):
            wert = ", ".join(f"{x:g}" for x in wert)
        elif isinstance(wert, float):
            wert = f"{wert:,.2f}".replace(",", " ").replace(".", ",")
        return (f"<tr><td>{e(name)}</td><td class='z'>{e(str(wert))} {e(w['einheit'])}</td>"
                f"<td>{e(w['herkunft'])}</td><td class='u'>{e(str(w['quelle']))}</td></tr>")

    teile = []
    for k in m["koerper"]:
        kanten = "".join(f"<tr><td>{c['kante']}</td><td class='z'>{c['laenge_m']:.2f} m</td>"
                         f"<td class='z'>{c['wandflaeche_m2']:.2f} m²</td>"
                         f"<td class='z'>{c['azimut_grad']:.1f}°</td><td>{c['himmelsrichtung']}</td></tr>"
                         for c in k["fassaden"])
        daecher = "".join(f"<tr><td>{j}</td><td class='z'>{d['flaeche_m2']:.2f} m²</td>"
                          f"<td class='z'>{d['neigung_grad']:.1f}°</td>"
                          f"<td class='z'>{str(d.get('azimut_grad', '—')).replace('.', ',')}"
                          f"{'°' if 'azimut_grad' in d else ''}</td><td>{d.get('himmelsrichtung', 'flach')}</td></tr>"
                          for j, d in enumerate(k["dachflaechen"], 1))
        gp = k["gegenprobe"]
        probe = ("" if gp["einig"] else
                 f"<p class='warn'>Die Wege zum Volumen sind nicht einig: analytisch "
                 f"{_komma(gp['volumen_analytisch_m3'])} m³, in Streifen {_komma(gp['volumen_streifen_m3'])} m³, aus den "
                 f"Flächen des Modells {_komma(gp['volumen_netz_m3'])} m³ ({_prozent(probe_abweichung(gp))}); das Dach "
                 f"deckt {gp['dach_deckt_umriss'] * 100:.0f} % des Umrisses. Das Modell ist an "
                 f"dieser Stelle lückenhaft; keine dieser Zahlen ist belastbar, auch die Wand- und "
                 f"Dachflächen nicht.</p>")
        # #199 (iii): was am Dach angeglichen wurde, mit dem gemessenen
        # Maximum, nicht der Grenze (Chat 01, 16.11.2026).
        h = k.get("dach_an_umriss") or {}
        heftung = ""
        # #199 Nr. 4: was vor dem Export bereinigt wurde, nicht still.
        b = k.get("bereinigt") or {}
        if b.get("umrisspunkte_zusammengelegt"):
            cm_b = f"{b['kuerzeste_kante_m'] * 100:.1f}".replace(".", ",")
            heftung += (f"<p class='u'>Umrisspunkte zusammengelegt: {b['umrisspunkte_zusammengelegt']} "
                        f"(Kanten unter {OBJ.UMRISS_NAHE * 100:.0f} cm, die kürzeste {cm_b} cm).</p>")
        if b.get("doppelte_dachflaechen"):
            heftung += (f"<p class='u'>Doppelte Dachflächen entfernt: {b['doppelte_dachflaechen']} "
                        f"(deckungsgleich im LoD2-Modell).</p>")
        dk = k.get("dachkanten") or {}
        if dk.get("kantenpaare"):
            cm_k = f"{dk['groesster_abstand_m'] * 100:.1f}".replace(".", ",")
            heftung += (f"<p class='u'>Dachkanten als gemeinsam gezählt, obwohl nicht deckungsgleich: "
                        f"{dk['kantenpaare']} Paare, größter Abstand {cm_k} cm "
                        f"(Grenze {OBJ.DACHKANTE_NAHE * 100:.0f} cm).</p>")
        if h.get("geheftet_punkte"):
            cm = f"{h['groesste_verschiebung_m'] * 100:.1f}".replace(".", ",")
            heftung += (f"<p class='u'>Dachkanten auf den Umriss gelegt: {h['geheftet_punkte']} Punkte, "
                        f"größte Verschiebung {cm} cm"
                        + (f"; bei {h['hoehe_gemessen_punkte']} davon blieb die gemessene Höhe "
                           f"(Dachfläche nicht eben oder die Flächen am Punkt uneinig)"
                           if h.get("hoehe_gemessen_punkte") else "")
                        + ".</p>")
        o = k.get("wandoberkante") or {}
        if o.get("angeglichen") and o["differenz_m"] > HOEHE_MELDEN:
            # Wortlaut Chat 01 (17.11.2026), ab HOEHE_MELDEN.
            cm_o = f"{o['differenz_m'] * 100:.1f}".replace(".", ",")
            heftung += (f"<p class='u'>Wand bis ans Dach verlängert, {cm_o} cm über der Gebäudehöhe "
                        f"aus LoD2.</p>")
        elif o.get("angeglichen"):
            cm_o = f"{o['differenz_m'] * 100:.1f}".replace(".", ",")
            heftung += (f"<p class='u'>Wandoberkante an das Dach angeglichen: Differenz zur "
                        f"Gebäudehöhe {cm_o} cm.</p>")
        if o.get("zu_hoch"):
            cm_o = f"{o['differenz_m'] * 100:.1f}".replace(".", ",")
            fehlt = (f" Die Wand ist hier um {str(o['wand_fehlt_m2']).replace('.', ',')} m² "
                     f"({str(round(o['wand_fehlt_anteil'] * 100, 1)).replace('.', ',')} %) zu klein, "
                     f"der Wärmebedarf damit zu klein." if o.get("wand_fehlt_anteil") is not None else "")
            heftung += (f"<p class='warn'>Das Dach liegt {cm_o} cm über der Gebäudehöhe; die Wand ist "
                        f"nicht angeglichen. Dach und Gebäudehöhe passen hier nicht zusammen.{fehlt}</p>")
        if h.get("zu_weit_aussen_punkte"):
            heftung += (f"<p class='warn'>{h['zu_weit_aussen_punkte']} Dachpunkte liegen mehr als "
                        f"{h['grenze_m'] * 100:.0f} cm außerhalb des Umrisses und sind nicht angeglichen; "
                        f"Dach und Umriss passen hier nicht zusammen.</p>")
        teile.append(
            f"<h2>{e(k['id'])}{' · ' + e(k['nutzung']) if k.get('nutzung') else ''}</h2>{probe}{heftung}"
            "<table><tr><th>Maß</th><th>Wert</th><th>Herkunft</th><th>Quelle</th></tr>"
            + zeile("Grundfläche (Umriss)", k["grundflaeche_m2"])
            + zeile("Grundfläche (ALKIS)", k["grundflaeche_alkis_m2"])
            + zeile("Umfang", k["umriss"]["umfang_m"])
            + zeile("Gelände am Fuß", k["gelaende_m_nhn"])
            + zeile("Traufhöhe", k["traufhoehe_m"])
            + zeile("Firsthöhe", k["firsthoehe_m"])
            + zeile("Firsthöhe", k["firsthoehe_m_nhn"])
            + zeile("Dachform", k["dachform"])
            + zeile("Dachneigung", k["dachneigung_grad"])
            + zeile("Wandfläche", k["wandflaeche_m2"])
            + zeile("Dachfläche", k["dachflaeche_m2"])
            + zeile("Bodenfläche", k["bodenflaeche_m2"])
            + zeile("Volumen", k["volumen_m3"])
            + ("" if "a_v" in ohne else zeile("A/V", k["a_v"]))
            + "</table><h3>Fassaden</h3><table><tr><th>Kante</th><th>Länge</th><th>Wandfläche</th>"
            "<th>Blickrichtung</th><th></th></tr>" + kanten + "</table>"
            + ("<h3>Versprünge</h3><p class='u'>Wände über einem niedrigeren Dachteil, "
               "nicht auf dem Umriss; in der Wandfläche enthalten.</p><table><tr><th>Versprung</th>"
               "<th>Länge</th><th>Höhe</th><th>Fläche</th><th>Blickrichtung</th><th></th></tr>"
               + "".join(f"<tr><td>{v['nr']}</td><td class='z'>{v['laenge_m']:.2f} m</td>"
                         f"<td class='z'>{v['hoehe_m']:.2f} m</td>"
                         f"<td class='z'>{v['wandflaeche_m2']:.2f} m²</td>"
                         f"<td class='z'>{v['azimut_grad']:.1f}°</td><td>{v['himmelsrichtung']}</td></tr>"
                         for v in k.get("verspruenge") or []) + "</table>"
               if k.get("verspruenge") else "")
            + ("<h3>Dachflächen</h3><table><tr><th></th><th>Fläche</th><th>Neigung</th>"
               "<th>Richtung</th><th></th></tr>" + daecher + "</table>" if daecher else ""))
    ohne = "".join(f"<li>{e(g['alkis_id'])} · {e(str(g.get('nutzung')))} · "
                   f"{e(str(g.get('grundflaeche_m2')))} m² — {e(g['grund'])}</li>"
                   for g in m["ohne_koerper"])
    leer = "" if m["koerper"] else "<p class='warn'>Auf dem Grundstück ist kein Bestand mit Körper bekannt.</p>"
    klasse = wand_zu_klein_satz(m)
    klasse = f"<p class='warn'>{e(klasse)}</p>" if klasse else ""
    return f"{leer}{klasse}{''.join(teile)}" + (f'<h2>Ohne Körper</h2><ul>{ohne}</ul>' if ohne else '')


# Der Titel des Maßblatts (T2, Gründer 08.11.2026): ohne Anschrift,
# Flurstück und Koordinaten. Ein <title> landet in Verlauf, Lesezeichen und
# Dateinamen beim Drucken; die Anschrift steht nur im sichtbaren Kopf.
TITEL_MASSBLATT = "Bestand · Maßblatt"


def standort_hinweis(m: dict) -> str:
    """Was nach dem Einlesen von Hand zu setzen ist (#199 Nr. 6), ein Satz für das Maßblatt.

    Im Importtest A/B (16.11.2026) las die Software Standortangaben nicht aus
    der Datei. Ohne Produktnamen (Block 87). Genannt werden nur Werte, die die Kette hat; fehlt die PLZ, sagt der
    Satz es (OHNE_PLZ) — sie wird nie aufgefüllt.
    """
    st = m.get("standort") or {}
    teile = []
    if st.get("hoehe_m_nhn") is not None:
        teile.append(f"Standorthöhe {st['hoehe_m_nhn']:.2f} m NHN".replace(".", ","))
    if st.get("plz"):
        teile.append(f"Postleitzahl {st['plz']}")
    satz = "Standort nach dem Einlesen von Hand setzen" + (": " + " · ".join(teile) + "." if teile else ".")
    return satz if st.get("plz") else f"{satz} {OHNE_PLZ}"


def zaehlung(m: dict) -> dict:
    """Wie viele Körper in der Datei stehen und warum die übrigen nicht (eine Stelle: im_gbxml)."""
    gruende = [im_gbxml(k)[1] for k in m["koerper"]]
    return {"gesamt": len(gruende), "drin": gruende.count(""), "huelle": gruende.count("huelle"),
            "probe": gruende.count("probe")}


def zaehlzeile_massblatt(m: dict) -> str:
    """Zählzeile über „Nicht im gbXML“ (Chat 01, 20.11.2026): n von m, mit den zwei Gründen."""
    z = zaehlung(m)
    raus = z["gesamt"] - z["drin"]
    if not raus:
        return ""
    gruende = [t for t in (f"{z['huelle']} außerhalb der thermischen Hülle" if z["huelle"] else "",
                           f"{z['probe']} wegen der Volumenprobe" if z["probe"] else "") if t]
    return (f"<p><strong>{raus} von {z['gesamt']} Körpern {'steht' if raus == 1 else 'stehen'} nicht in der Datei:</strong> "
            f"{html.escape(', '.join(gruende))}.</p>")


def nicht_im_gbxml(m: dict) -> str:
    """Jeder ausgeschlossene Körper mit Funktion, Grundfläche und Höhe (#199 Nr. 5, Bedingung 3).

    Nur im Maßblatt, nicht in masse_tabellen: die öffentliche Bestand-Seite
    trägt keine Sätze zur Energieberechnung (Block 87).
    """
    raus = [k for k in m["koerper"] if im_gbxml(k)[1] == "huelle"]
    probe = [k for k in m["koerper"] if im_gbxml(k)[1] == "probe"]
    if not raus and not probe:
        return ""
    z = lambda v: f"{v:.2f}".replace(".", ",")
    zeilen = "".join(
        f"<li>{html.escape(k['id'])} · {html.escape(k['thermische_huelle']['funktion'])} "
        f"(ALKIS {html.escape(k['thermische_huelle']['schluessel'])}), Grundfläche "
        f"{z(k['grundflaeche_m2']['wert'])} m², Firsthöhe {z(k['firsthoehe_m']['wert'])} m</li>" for k in raus)
    teil = (f"<p>Angenommen außerhalb der thermischen Hülle, nach der "
            f"ALKIS-Funktion. Bei Heizung von Hand ergänzen.</p><ul>{zeilen}</ul>" if raus else "")
    if probe:
        grenze = f"{PROBE_GBXML_GRENZE * 100:.0f}"
        teil += (f"<p>Volumenprobe fehlgeschlagen (Abweichung {grenze} % oder mehr): Die Flächen dieser "
                 f"Körper sind nicht belastbar und deshalb nicht übernommen. Von Hand ergänzen.</p><ul>"
                 + "".join(f"<li>{html.escape(k['id'])}{' · ' + html.escape(k['nutzung']) if k.get('nutzung') else ''}"
                           f", Volumen {_prozent(probe_abweichung(k['gegenprobe']))}, Grundfläche "
                           f"{z(k['grundflaeche_m2']['wert'])} m²</li>" for k in probe) + "</ul>")
    return f"<h2>Nicht im gbXML</h2>{zaehlzeile_massblatt(m)}{teil}"


# #199 Nr. 7 (Chat 01, 16.11.2026): ein fester Satz statt einer Erkennung der
# Wandpaare, bis am echten Objekt gemessen ist. Wahr, und die vorsichtige
# Seite: zu viel Außenwand, nie zu wenig.
GEMEINSAME_WAENDE = "Wände, die zwei Körper gemeinsam haben, erscheinen bei jedem der Körper als Außenwand."


def gemeinsame_waende(m: dict) -> str:
    """Der Satz, wenn zwei oder mehr Körper in der Hülle stehen — nur im Maßblatt (Block 87)."""
    drin = [k for k in m["koerper"] if im_gbxml(k)[0]]
    return f"<p class='u'>{html.escape(GEMEINSAME_WAENDE)}</p>" if len(drin) >= 2 else ""


def rechenstand(m: dict) -> str:
    """Formatname und Version, wo ein Leser sie sieht (Chat 01, 21.11.2026, fünftes Blatt § 3).

    Zwei Exporte auf dem Tisch sollen sagen, welcher vor #202 G1 entstand und
    welcher danach. Die Zahl steht nur in `masse()` — hier wird sie gelesen.
    """
    return f"Rechenstand {m['format']} {m['version']}"


#: Aussehen ohne Vorgabe des Dienstes: dieselben Namen, die das Blatt unten
#: benutzt, mit ruhigen Werten. Der Dienst gibt seine eigenen mit (`css`).
CSS_NEUTRAL = """:root { --font: system-ui, -apple-system, "Segoe UI", sans-serif; --fg: #1a1a1a;
  --bg: #ffffff; --bg-alt: #f4f4f2; --border: #d6d6d2; --muted: #5c5c58; --radius-dicht: 4px;
  --status-offen: #c99a00; --vermerk: #1a1a1a; --vermerk-auf: #ffffff; }
.marke { font-weight: 700; font-size: 1.05rem; margin: 0 0 1.4rem; }
"""


def masseblatt(m: dict, titel: str, vermerk: str = "", css: str | None = None,
               marke: str = "") -> str:
    """Das Maßblatt als druckbare Seite.

    `css` und `marke` gibt der Dienst mit (seine Farben, seine Wortmarke als
    Text). Ohne sie steht das Blatt neutral und ohne Wortmarke da.
    """
    e = html.escape
    return f"""<!doctype html><html lang="de"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{e(TITEL_MASSBLATT)}</title><style>
{CSS_NEUTRAL if css is None else css}
body {{ font: 15px/1.45 var(--font); max-width: 52rem; margin: 1.5rem auto; padding: 0 1rem;
  color: var(--fg); background: var(--bg); }}
table {{ border-collapse: collapse; width: 100%; margin: .4rem 0 1rem; }}
th, td {{ border-bottom: 1px solid var(--border); padding: .25rem .4rem; text-align: left; vertical-align: top; }}
.z {{ text-align: right; white-space: nowrap; font-variant-numeric: tabular-nums; }}
.u {{ color: var(--muted); font-size: .85rem; }}
.warn {{ background: var(--bg-alt); border: 1px solid var(--border); padding: .5rem .7rem;
  border-radius: var(--radius-dicht); }}
/* #199 Nr. 6: der Vorbehalt gelb wie die gelben Befunde, nicht grau */
.vorbehalt {{ border-left: 4px solid var(--status-offen); padding: .5rem .7rem;
  background: color-mix(in oklch, var(--status-offen) 8%, var(--bg)); border-radius: var(--radius-dicht); }}
.vermerk {{ background: var(--vermerk); color: var(--vermerk-auf); font-weight: 700; padding: .45rem .8rem; border-radius: 4px; }}
</style></head><body>
{f'<p class="vermerk">{e(vermerk)}</p>' if vermerk else ''}
{f'<p class="marke">{e(marke)}</p>' if marke else ''}
<h1>{e(titel)}</h1>
<p class="u">Datenklasse {e(m['datenklasse'])} · Kontext vom {e(str(m['kontext_erzeugt_am']))} · {e(rechenstand(m))} ·
{e(m['einheiten'])}</p>
<p>{e(m.get('verwendung') or VERWENDUNG)}</p>
<p class="vorbehalt">{e(m['vorbehalt'])}</p>
<p class="u">Nordrichtung: {e(m['nordrichtung']['text'])}</p>
<p class="u">{e(standort_hinweis(m))}</p>
{masse_tabellen(m)}
{nicht_im_gbxml(m)}
{gemeinsame_waende(m)}
</body></html>
"""


def paket(kontext: dict, titel: str, vermerk: str = "", plz: str | None = None,
          css: str | None = None, marke: str = "") -> bytes:
    """ZIP mit bestand.obj/.mtl, bestand-gbxml.xml, masse.json und masse.html.

    `plz` nur aus der Eingabe des Laufs (`plz_im_lauf`).
    """
    m = masse(kontext, plz)
    netz, _ = netz_je_koerper(kontext, koerper(kontext))
    # Der Nullpunkt eines erfundenen Orts fällt in obj.kopfzeilen weg (eine Stelle).
    kopf = OBJ.kopfzeilen(kontext, False, "kontext.json")
    kopf = ([vermerk] if vermerk else []) + ["Bestand auf dem Grundstück", rechenstand(m)] + kopf + [VORBEHALT]
    puffer = io.BytesIO()
    with zipfile.ZipFile(puffer, "w", zipfile.ZIP_DEFLATED) as z:
        import tempfile
        with tempfile.TemporaryDirectory() as t:
            ziel = Path(t) / "bestand.obj"
            OBJ.schreibe(netz, ziel, kopf)
            z.write(ziel, "bestand.obj")
            z.write(ziel.with_suffix(".mtl"), "bestand.mtl")
        z.writestr("bestand-gbxml.xml", gbxml(kontext, m, titel))
        z.writestr("masse.json", json.dumps(m, ensure_ascii=False, indent=1))
        z.writestr("masse.html", masseblatt(m, titel, vermerk, css, marke))
    return puffer.getvalue()


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("ordner", help="Laufordner mit kontext.json (oder die Datei selbst)")
    p.add_argument("--output", default="bestand.zip")
    p.add_argument("--titel", default="Bestand")
    a = p.parse_args(argv)
    quelle = Path(a.ordner)
    kontext = json.loads((quelle if quelle.is_file() else quelle / "kontext.json").read_text())
    plz = plz_im_lauf(quelle.parent if quelle.is_file() else quelle)
    Path(a.output).write_bytes(paket(kontext, a.titel, plz=plz))
    m = masse(kontext, plz)
    for k in m["koerper"]:
        print(f"  {k['id']}: {k['grundflaeche_m2']['wert']} m², Traufe {k['traufhoehe_m']['wert']} m, "
              f"First {k['firsthoehe_m']['wert']} m, {k['volumen_m3']['wert']} m³"
              + ("" if k["gegenprobe"]["einig"] else "  (Wege nicht einig)"))
    print(f"{a.output} geschrieben ({len(m['koerper'])} Körper)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
