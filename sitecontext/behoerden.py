#!/usr/bin/env python3
"""Behoerdenschluessel der NRW-Fachdatensaetze — aufloesen oder durchreichen.

Drei Datenquellen, drei Schreibweisen fuer dieselbe Stelle:

    Kartendienst Wasserschutzgebiete   BEHOERDE = "BR3"
    Landesdatensatz Wasserschutzgeb.   behoerde = "BR Köln"
    Landesdatensatz Ueberschwemmungsg. BR       = "3"

Wer das in jedem Modul neu loest, loest es dreimal verschieden — und eine
Liste, die an zwei Stellen gepflegt wird, geht auseinander. Deshalb steht
sie hier einmal.

Was nicht aufloesbar ist, wird genannt und nicht erfunden: nach einem
Schluessel laesst sich suchen, nach einer erfundenen Behoerde nicht.
"""
from __future__ import annotations

import re
from pathlib import Path


# Die zustaendige Behoerde steht als Kuerzel da, und das Kuerzel ist kein
# Kuerzel, sondern ein amtlicher Schluessel:
#
#   BR<n>    Bezirksregierung, <n> ist die dritte Stelle des
#            Regierungsbezirksschluessels 05<n>
#   KR<nnn>  Kreis oder kreisfreie Stadt, 05<nnn> ist ihr Kreisschluessel
#
# Beides am Dienst nachgesehen am 03.10.2026, nicht hergeleitet:
#
#   BR1  Chorbusch (Rhein-Kreis Neuss)                 -> Duesseldorf
#   BR3  Weiler, Leverkusen-Hitdorf                    -> Koeln
#   BR5  Muenster-Kinderhaus, Hohe Ward                -> Muenster
#   BR7  Bielefeld-Gadderbaum, Hiddenhausen            -> Detmold
#   BR9  Echthausen, Moehnebogen, Arnsberg-Mueschede   -> Arnsberg
#   KR758  Enger-Kernstadt, Herford-Elverdissen        -> Kreis Herford
#   KR958  Stockumer Karweg, Arnsberg-Mueschede        -> Hochsauerlandkreis
#
# Die Kreise werden nicht abgetippt: ihre 54 Schluessel stehen in der
# schluessel.csv der Grundstuecksmarktdaten, und die liegt ohnehin neben den
# anderen Bestaenden. Liegt sie nicht, wird der Schluessel genannt statt
# eines geratenen Namens — danach laesst sich suchen, nach einer erfundenen
# Behoerde nicht.
BEZIRKSREGIERUNGEN = {
    "BR1": "Bezirksregierung Düsseldorf",
    "BR3": "Bezirksregierung Köln",
    "BR5": "Bezirksregierung Münster",
    "BR7": "Bezirksregierung Detmold",
    "BR9": "Bezirksregierung Arnsberg",
}

_KREISE: dict[str, str] | None = None


def _kreise(daten: Path | None = None) -> dict[str, str]:
    """Kreisschluessel -> Name, aus der schluessel.csv der Marktdaten."""
    global _KREISE
    if _KREISE is not None:
        return _KREISE
    _KREISE = {}
    pfade = [daten] if daten else [
        Path(__file__).resolve().parents[2] / "daten" / "schluessel.csv"]
    for pfad in pfade:
        if pfad is None or not Path(pfad).exists():
            continue
        import csv
        try:
            with open(pfad, encoding="latin-1", newline="") as fh:
                for r in csv.DictReader(fh, delimiter=";"):
                    ags = (r.get("ags") or "").strip()
                    name = (r.get("kreis_kreisfreiestadt") or "").strip()
                    if len(ags) >= 5 and name:
                        _KREISE.setdefault(ags[:5], name)
        except (OSError, csv.Error, KeyError):
            pass
        break
    return _KREISE


def _ist_schluessel(wert: str) -> bool:
    """Sieht der Wert aus wie ein Schluessel — oder steht da schon Klartext?

    Die beiden Wege schreiben dieselbe Behoerde verschieden: der Kartendienst
    liefert „BR3", der Landesdatensatz „BR Köln". Die erste Fassung haengte
    an alles, was nicht in der Tabelle stand, „Kürzel des Datensatzes, hier
    nicht aufgelöst" — und behauptete das auch von „BR Köln", an dem nichts
    aufzuloesen ist. Zwei Buchstaben und Ziffern sind ein Schluessel; alles
    mit Leerzeichen oder Kleinbuchstaben ist bereits die Antwort.
    """
    return bool(re.fullmatch(r"[A-Za-z]{2,3}\d{1,4}", wert))


def behoerde(code: str, daten: Path | None = None) -> str:
    """Den Schluessel aufloesen — und sonst ihn selbst nennen.

    Eine geratene Behoerde schickt eine Voranfrage an die falsche Stelle und
    sieht dabei aus wie eine Auskunft. Mein erster Entwurf hatte alle fuenf
    BR-Kuerzel eingetragen und BR2 und BR3 beide auf Koeln gelegt — ohne
    einen einzigen Beleg.
    """
    c = str(code or "").strip()
    if not c:
        return ""
    if c in BEZIRKSREGIERUNGEN:
        return BEZIRKSREGIERUNGEN[c]
    # „BR Köln" ist dieselbe Stelle wie „BR3", nur anders geschrieben — und
    # in einer Auskunft, die beide Datensaetze liest, duerfen nicht zwei
    # Namen fuer dieselbe Behoerde stehen. Ausgeschrieben wird nur, was in
    # der Tabelle oben steht: der Ort muss einer der fuenf belegten sein,
    # sonst bleibt der Wert, wie er ist.
    if c.upper().startswith("BR ") and len(c) > 3:
        ort = c[3:].strip()
        for name in BEZIRKSREGIERUNGEN.values():
            if name.split()[-1].casefold() == ort.casefold():
                return name
    if c.upper().startswith("KR") and c[2:].isdigit():
        schluessel = "05" + c[2:].rjust(3, "0")
        name = _kreise(daten).get(schluessel)
        if name:
            return (f"Untere Wasserbehörde {name}"
                    if "," not in name else
                    f"Untere Wasserbehörde {name.split(',')[1].strip()} "
                    f"{name.split(',')[0].strip()}")
        return (f"Kreis oder kreisfreie Stadt mit dem Schlüssel {schluessel} "
                f"(Kürzel {c} des Datensatzes)")
    if _ist_schluessel(c):
        return f"{c} (Kürzel des Datensatzes, hier nicht aufgelöst)"
    return c                    # Klartext. Da ist nichts aufzuloesen.


def bezirksregierung(wert: object, daten: Path | None = None) -> str:
    """Der BR-Schluessel eines Datensatzes, in welcher Schreibweise auch immer.

    Die Ueberschwemmungsgebiete fuehren ein Feld „BR" und schreiben nur die
    Ziffer hinein. Die Bedeutung steckt im Feldnamen, nicht im Wert — also
    setzt der Aufrufer, der den Feldnamen kennt, das „BR" davor. Raten muss
    dafuer niemand.
    """
    c = str(wert or "").strip()
    if not c:
        return ""
    if c.isdigit() and len(c) == 1:
        # NRW hat fuenf Regierungsbezirke: 051, 053, 055, 057, 059. Eine
        # Null ist keiner davon. Der Landesdurchgang vom 04.10.2026 fand
        # zwei festgesetzte Gebiete mit BR = 0 — die Diemel und die Fossa
        # Eugeniana, beides Grenzgewaesser. Was die Null dort bedeutet,
        # sagt der Datensatz nicht; daraus ein „BR0" zu bauen hiesse, einen
        # Bezirk zu erfinden, der aussieht wie einer.
        if c not in "13579":
            return (f"im Datensatz kein Bezirk eingetragen (Wert „{c}\") — "
                    f"zustaendig ist die Bezirksregierung, in deren Gebiet "
                    f"das Grundstueck liegt")
        c = "BR" + c
    return behoerde(c, daten)
