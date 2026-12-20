"""Mehrere aneinandergrenzende Flurstücke zu einem Grundstück vereinigen.

Ein Baugrundstück ist selten ein Flurstück. Wird ein Doppelhausgrundstück im
Ganzen verkauft, stehen zwei Flurstücke im Grundbuch — und jede Kennzahl, die
auf die Fläche bezogen ist (GRZ, GFZ, Bodenwert), ist falsch, wenn nur eines
davon gerechnet wird.

Die Vereinigung ist hier **kein allgemeiner Polygon-Verschnitt**. Sie nutzt
aus, dass das Liegenschaftskataster benachbarte Flurstücke deckungsgleich
führt: die gemeinsame Grenze besteht in beiden Ringen aus denselben Punkten,
nur in umgekehrter Reihenfolge. Also:

1. alle Ringe gegen den Uhrzeigersinn orientieren,
2. Punkte auf ein feines Raster fangen, damit „derselbe Punkt" derselbe ist,
3. Kanten, die in beiden Ringen gegenläufig vorkommen, streichen — das ist die
   gemeinsame Grenze,
4. den Rest zu einem Ring zusammensetzen.

Bleibt dabei mehr als ein Ring übrig, grenzen die Flurstücke nicht aneinander
oder sie umschließen ein Loch. Dann wird abgebrochen und gesagt, warum — ein
stillschweigend zusammengesetztes Grundstück wäre eine Flächenangabe, die
niemand nachrechnen kann.

Nur Standardbibliothek.
"""
from __future__ import annotations

from .geometrie import flaeche, ring_ccw

RASTER = 0.005          # 5 mm — feiner als jede Katastergenauigkeit


class VereinigungFehler(Exception):
    """Die Ringe lassen sich nicht zu einem Umring zusammensetzen."""


def _fang(p, raster: float) -> tuple[int, int]:
    """Punkt auf das Raster fangen — als ganzzahliger Schlüssel, exakt vergleichbar."""
    return (round(p[0] / raster), round(p[1] / raster))


def _auf_kante(p, a, b, toleranz: float) -> bool:
    """Liegt p auf der Strecke a–b (ohne die Endpunkte)?"""
    dx, dy = b[0] - a[0], b[1] - a[1]
    laenge2 = dx * dx + dy * dy
    if laenge2 == 0:
        return False
    t = ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / laenge2
    if not (1e-9 < t < 1 - 1e-9):
        return False
    abstand = abs((p[0] - a[0]) * dy - (p[1] - a[1]) * dx) / laenge2**0.5
    return abstand <= toleranz


def _kanten_teilen(ringe: list[list[list[float]]], toleranz: float
                   ) -> list[list[list[float]]]:
    """Fremde Eckpunkte, die auf einer Kante liegen, in diese Kante einfügen.

    Das Kataster führt die gemeinsame Grenze meist mit denselben Punkten. Meist
    heißt nicht immer: hat der Nachbar dort einen Punkt mehr, laufen die Kanten
    sonst aneinander vorbei und nichts streicht sich weg.
    """
    alle = [p for r in ringe for p in r]
    raus = []
    for ring in ringe:
        neu = []
        for i, a in enumerate(ring):
            b = ring[(i + 1) % len(ring)]
            neu.append(a)
            dazwischen = [p for p in alle if _auf_kante(p, a, b, toleranz)]
            dazwischen.sort(key=lambda p: (p[0] - a[0]) ** 2 + (p[1] - a[1]) ** 2)
            for p in dazwischen:
                if _fang(p, toleranz) != _fang(neu[-1], toleranz):
                    neu.append(list(p))
        raus.append(neu)
    return raus


def _gerade(a, b, c, toleranz: float) -> bool:
    """Liegt b auf der Geraden a–c? Dann ist b ein überflüssiger Punkt."""
    flaeche2 = abs((b[0] - a[0]) * (c[1] - a[1]) - (c[0] - a[0]) * (b[1] - a[1]))
    laenge = max(((c[0] - a[0]) ** 2 + (c[1] - a[1]) ** 2) ** 0.5, 1e-12)
    return flaeche2 / laenge <= toleranz


def umring(ringe: list[list[list[float]]], raster: float = RASTER
           ) -> list[list[float]]:
    """Der äußere Umring mehrerer aneinandergrenzender Ringe."""
    if not ringe:
        raise VereinigungFehler("keine Flurstücksgeometrie übergeben")
    if len(ringe) == 1:
        return ring_ccw([list(p) for p in ringe[0]])

    sauber = []
    for r in ringe:
        r = [list(p) for p in r]
        if len(r) > 1 and _fang(r[0], raster) == _fang(r[-1], raster):
            r = r[:-1]
        sauber.append(ring_ccw(r))
    sauber = _kanten_teilen(sauber, raster)

    # Gerichtete Kanten sammeln. Eine Kante, die auch gegenläufig vorkommt, ist
    # eine gemeinsame Grenze und faellt weg — beide Male.
    kanten: dict[tuple, tuple] = {}
    for ring in sauber:
        for i, a in enumerate(ring):
            b = ring[(i + 1) % len(ring)]
            ka, kb = _fang(a, raster), _fang(b, raster)
            if ka == kb:
                continue
            if (kb, ka) in kanten:
                del kanten[(kb, ka)]
            elif (ka, kb) in kanten:
                raise VereinigungFehler(
                    "Dieselbe Kante kommt zweimal gleichgerichtet vor — die "
                    "Flurstücke überlappen sich. Das gehört geprüft, nicht "
                    "zusammengerechnet.")
            else:
                kanten[(ka, kb)] = (list(a), list(b))
    if not kanten:
        raise VereinigungFehler("nach dem Streichen der gemeinsamen Grenzen bleibt "
                                "kein Umring übrig")

    nachfolger: dict[tuple, list[tuple]] = {}
    for (ka, kb) in kanten:
        nachfolger.setdefault(ka, []).append(kb)
    if any(len(v) > 1 for v in nachfolger.values()):
        raise VereinigungFehler(
            "Ein Grenzpunkt hat mehrere Fortsetzungen — die Flurstücke berühren "
            "sich nur in einem Punkt oder sind nicht deckungsgleich erfasst. "
            "Umring von Hand prüfen.")

    start = next(iter(kanten))
    weg, hier = [kanten[start][0]], start[1]
    gesehen = {start}
    while hier != start[0]:
        weiter = nachfolger.get(hier)
        if not weiter:
            raise VereinigungFehler(
                "Der Umring bricht ab — die Flurstücke grenzen nicht lückenlos "
                "aneinander. Umring von Hand prüfen.")
        kante = (hier, weiter[0])
        if kante in gesehen:
            raise VereinigungFehler("Der Umring läuft im Kreis, ohne zu schließen.")
        gesehen.add(kante)
        weg.append(kanten[kante][0])
        hier = weiter[0]
    if len(gesehen) != len(kanten):
        raise VereinigungFehler(
            f"Es bleiben {len(kanten) - len(gesehen)} Kanten übrig — die "
            f"Flurstücke haengen nicht alle zusammen, oder sie umschliessen ein "
            f"Loch. Ein Grundstueck mit Loch rechnet dieses Werkzeug nicht.")

    # Ueberfluessige Punkte auf der frueheren gemeinsamen Grenze entfernen.
    knapp = []
    for i, b in enumerate(weg):
        a, c = weg[i - 1], weg[(i + 1) % len(weg)]
        if not _gerade(a, b, c, raster):
            knapp.append(b)
    return ring_ccw(knapp if len(knapp) >= 3 else weg)


def probe(ringe: list[list[list[float]]], umring_: list[list[float]]) -> dict:
    """Kreuzprobe: Summe der Teilflächen gegen die Fläche des Umrings."""
    teile = sum(flaeche(r) for r in ringe)
    ganz = flaeche(umring_)
    return {"summe_teilflaechen_m2": round(teile, 1),
            "umring_flaeche_m2": round(ganz, 1),
            "abweichung_m2": round(ganz - teile, 1),
            "stimmig": abs(ganz - teile) <= max(0.5, 0.001 * teile)}
