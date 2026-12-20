"""Ausrichtung: wohin eine Fassade zeigt, gezählt vom geografischen Nord.

Das Kontextmodell rechnet in UTM Zone 32. Seine y-Achse zeigt nach
**Gitternord**, nicht nach geografisch Nord. Der Winkel dazwischen, die
Meridiankonvergenz, liegt in NRW zwischen etwa −2,4° (Aachen) und +0,4°
(Ostwestfalen). Bis zum 06.11.2026 stand er nirgends im Code: Sonne und
Azimute zählten nach geografisch Nord, die Geometrie nach Gitternord.

Diese Datei ist die eine Stelle für beides: den Winkel und die Richtung
einer Fassade. Bestandsexport und Kennzahlen der Kubatur lesen hier.
"""
from __future__ import annotations

import math

from .belege import erfunden
from .geometrie import utm32_zu_wgs84

ZENTRALMERIDIAN_GRAD = 9.0          # UTM Zone 32

# Acht Himmelsrichtungen, je 45° breit, mittig auf ihrer Richtung.
HIMMELSRICHTUNGEN = ("N", "NO", "O", "SO", "S", "SW", "W", "NW")


def meridiankonvergenz(utm_e: float, utm_n: float) -> float:
    """Winkel in Grad von geografisch Nord nach Gitternord, im Uhrzeigersinn.

    γ = atan(tan(λ − λ0) · sin φ). Östlich des Zentralmeridians positiv.
    Ein Azimut im Gitter wird geografisch, indem man γ addiert.
    """
    lon, lat = utm32_zu_wgs84(utm_e, utm_n)
    return math.degrees(math.atan(math.tan(math.radians(lon - ZENTRALMERIDIAN_GRAD))
                                  * math.sin(math.radians(lat))))


def himmelsrichtung(azimut_grad: float) -> str:
    return HIMMELSRICHTUNGEN[int(((azimut_grad % 360.0) + 22.5) // 45.0) % 8]


def _flaeche(ring) -> float:
    n = len(ring)
    return 0.5 * sum(ring[i][0] * ring[(i + 1) % n][1] - ring[(i + 1) % n][0] * ring[i][1]
                     for i in range(n))


def fassaden(ring: list, konvergenz_grad: float) -> list[dict]:
    """Je Kante des Umrisses: Länge und die Richtung, in die die Fassade schaut.

    Die Blickrichtung ist die Normale nach außen: bei einem Umriss gegen den
    Uhrzeigersinn liegt das Innere links der Kante, außen ist rechts, also
    Kantenrichtung plus 90°. Ein Umriss im Uhrzeigersinn wird vorher umgedreht.
    Kanten unter 1 cm (Rundungsreste) zählen nicht.
    """
    if _flaeche(ring) < 0:
        ring = list(reversed(ring))
    aus = []
    n = len(ring)
    for i in range(n):
        a, b = ring[i], ring[(i + 1) % n]
        dx, dy = b[0] - a[0], b[1] - a[1]
        laenge = math.hypot(dx, dy)
        if laenge < 0.01:
            continue
        gitter = (math.degrees(math.atan2(dx, dy)) + 90.0) % 360.0
        azimut = (gitter + konvergenz_grad) % 360.0
        aus.append({"kante": f"{i + 1}-{(i + 1) % n + 1}",
                    "von": [round(a[0], 3), round(a[1], 3)], "nach": [round(b[0], 3), round(b[1], 3)],
                    "laenge_m": round(laenge, 2),
                    "azimut_grad": round(azimut, 1),
                    "himmelsrichtung": himmelsrichtung(azimut)})
    return aus


def nordangabe(konvergenz_grad: float, erfunden: bool) -> dict:
    """Was jede Ausgabe über ihre Nordrichtung sagt."""
    if erfunden:
        return {"konvergenz_grad": 0.0,
                "text": "Erfundener Ort: Gitternord gleich geografisch Nord gesetzt."}
    return {"konvergenz_grad": round(konvergenz_grad, 2),
            "text": (f"Azimute vom geografischen Nord im Uhrzeigersinn (0° Nord, 90° Ost). "
                     f"Die y-Achse der Geometrie zeigt nach Gitternord (UTM 32), "
                     f"{abs(konvergenz_grad):.2f}° {'östlich' if konvergenz_grad >= 0 else 'westlich'} "
                     f"des geografischen Nords.")}


def fuer_kontext(kontext: dict) -> dict:
    """Die Nordangabe eines Kontextmodells: Konvergenz an seinem Bezugspunkt."""
    bp = kontext["bezugspunkt"]
    return nordangabe(meridiankonvergenz(bp["utm32_e"], bp["utm32_n"]), bool(erfunden(kontext)))
