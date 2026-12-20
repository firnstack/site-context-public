#!/usr/bin/env python3
"""Woher ein Wert kommt — das Vokabular aus DR-0020, an einer Stelle.

Jeder Wert im Stack traegt seine Herkunft. Das ist kein Schmuck: Die
Verwechslung von Festsetzung und Annahme gilt als haeufigster Fehler in
Machbarkeitsstudien, und das Werkzeug macht sie sichtbar, statt sie zu
glaetten.

**Warum dieses Modul existiert.** Bis zum 18.10.2026 stand das Vokabular an
vierzehn Stellen im Stack — vier Rangtabellen in Python, eine fuenfte in
JavaScript, drei Listen, ein Enum im Schema, zwei Prosa-Abbildungen, zwei
Schwellen und eine Regel im Validator. Keine verwies auf eine andere. Sie
waren zeichengleich, und das war kein Entwurf, sondern Glueck. Zweimal ist
das Glueck ausgegangen:

* `recht.HERKUNFT_KANONISCH` kannte die eigenen Prosa-Konstanten nicht;
  "nicht ableitbar" wurde ueber den Rueckfall zu `platzhalter` — eine
  Annahme, wo es gar keinen Wert gibt.
* `config.HERKUNFT_JE_TEXT` fuehrte den Klartext von vor dem 27.09.2026 und
  haette die Werte nach Paragraph 34 als `abgeleitet` gefuehrt, also als
  belegt. Dann greift die Regel `absorbierte_platzhalter` nicht mehr.

Beide Male fiel es nicht beim Rechnen auf, sondern beim Nachsehen.

**Die Rangfolge ist die Reihenfolge.** `ZUSTAENDE` ist geordnet: vorne der
staerkste Beleg, hinten die schwaechste Aussage. `RANG` wird daraus
abgeleitet und nicht danebengeschrieben — sonst waeren es wieder zwei
Listen.

**Ein neuer Zustand kommt hierher und nirgendwo sonst** — dazu das Enum im
Schema. `nutzer_gesetzt` kam am 19.10.2026 (#100), `amtlich` am 07.11.2026
(#160, DR-0020 Nachtrag IV mit Konkretisierungen I und II). Der Prueflauf
sagt, welche Abbildungen ihn noch nicht kennen (stack-suite Block 84).

**`festgesetzt` und `amtlich` sind nicht dasselbe.** Bis zum 07.11.2026 hiess
beides `festgesetzt`: die Festsetzung eines Bebauungsplans und der Wert aus
einem amtlichen Register. Wer „festgesetzt · Kataster“ las, las eine
Festsetzung. Jetzt gehoert `festgesetzt` allein dem Planwert (§ 30 BauGB,
abgeschrieben, mit Fundstelle) und wird nur auf dem Planweg vergeben
(`recht.py`); `amtlich` traegt seinen Beleg mit — Datei oder Antwort eines
amtlichen Dienstes mit Pruefsumme, oder bei einer Rechtsnorm die Fundstelle
mit Fassung und Abrufdatum. Ohne Beleg ist ein Wert nicht `amtlich`
(`amtlich_belegt`).

**Was hier NICHT steht:** die Abbildung von Prosa auf einen Zustand. Die ist
modulabhaengig — `recht.py` schreibt andere Klartexte als `config.py` —, und
eine gemeinsame Tabelle waere eine Scheinvereinheitlichung. Was beide
verbindet, ist diese Liste: Was sie herausgeben, muss darin vorkommen, und
das prueft der Prueflauf.
"""
from __future__ import annotations

# Geordnet vom staerksten Beleg zur schwaechsten Aussage. Die Reihenfolge
# IST die Rangfolge.
FESTGESETZT = "festgesetzt"
AMTLICH = "amtlich"
ABGELEITET = "abgeleitet"
NUTZER_GESETZT = "nutzer_gesetzt"
PLATZHALTER = "platzhalter"
NICHT_ABLEITBAR = "nicht_ableitbar"

ZUSTAENDE = (FESTGESETZT, AMTLICH, ABGELEITET, NUTZER_GESETZT, PLATZHALTER,
             NICHT_ABLEITBAR)

#: Rang 0 ist der staerkste. Abgeleitet aus der Reihenfolge, nicht daneben
#: geschrieben.
RANG = {z: i for i, z in enumerate(ZUSTAENDE)}

#: Belegt heisst: steht in einem Dokument oder ist aus Daten gerechnet.
#: Nicht: unersetzbar. Ein abgeleiteter Wert laesst sich gerade durch eine
#: Auskunft ersetzen.
#: `amtlich` steht ausdruecklich hier: SCHWACH folgt aus BELEGT, und ein
#: vergessener Eintrag haette jeden Registerwert vorbehaltspflichtig gemacht.
BELEGT = (FESTGESETZT, AMTLICH, ABGELEITET)

#: Eine Begruendung am Entwurfswert (Dachangabe, Regler) zaehlt erst ab dieser
#: Laenge ohne Leerraum (Chat 01, 08.11.2026); darunter ist sie keine und der
#: Wert bleibt platzhalter. Hoechstlaenge: Freitext ist Datenhaltung (T1), er
#: wird laut abgewiesen statt abgeschnitten.
BEGRUENDUNG_MIN_ZEICHEN = 10
BEGRUENDUNG_MAX_ZEICHEN = 300


def begruendung_zaehlt(text) -> bool:
    """Ist das eine Begruendung — oder nur ein Zeichen im Feld?"""
    return len("".join(str(text or "").split())) >= BEGRUENDUNG_MIN_ZEICHEN


#: Steht so in einem Plan oder Register — da ist nichts zu ersetzen, ein
#: Ersetzungshinweis waere eine Verunsicherung (annahmen.OHNE_ERSATZ).
UEBERNOMMEN = (FESTGESETZT, AMTLICH)

#: Pflichtfelder eines `nutzer_gesetzt`-Werts (DR-0020 Nachtrag 12.10.2026,
#: Ziff. 2). Fehlt eines, ist der Wert **ungueltig** — er wird nicht still zum
#: Platzhalter herabgestuft (Nachtrag II, Ziff. 6).
PFLICHTFELDER_NUTZER_GESETZT = ("urheber", "datum", "begruendung")

#: Schwach genug, dass eine Ausgabe einen Vorbehalt braucht. Die Schwelle
#: stand bisher an zwei Stellen als Paar ("platzhalter", "nicht_ableitbar")
#: im Code; sie folgt jetzt aus BELEGT und kann nicht mehr auseinanderlaufen.
SCHWACH = tuple(z for z in ZUSTAENDE if z not in BELEGT)

BESCHREIBUNG = {
    FESTGESETZT: ("Festsetzung eines Bebauungsplans (§ 30 BauGB), abgeschrieben, "
                  "mit Fundstelle"),
    AMTLICH: ("aus einem amtlichen Register, einer amtlichen Datei oder einer "
              "Rechtsnorm übernommen, mit Prüfsumme oder Fundstelle"),
    ABGELEITET: "aus Daten gerechnet oder genaehert (LoD2, DGM, Typologie)",
    NUTZER_GESETZT: ("vom Nutzer gesetzt, mit Begruendung, aber ohne Beleg "
                     "— in der Ausgabe \u201eIhre Annahme\u201c"),
    PLATZHALTER: "angenommen, ohne Beleg",
    NICHT_ABLEITBAR: "keine Aussage moeglich — und das ist ein Befund, kein Fehler",
}

#: Zeichen vor jeder Zahl in der Oberflaeche (Leitstand, Postfach
#: thema-kubatur-design an Bauen, 11.12.2026): gefuellt = belegt, offen = ohne
#: Beleg. Es steht hier, damit keine zweite Zuordnung im Code entsteht. Das
#: Zeichen ersetzt das Wort nicht, es steht davor.
ZEICHEN = {
    FESTGESETZT: "\u25a0",      # ■
    AMTLICH: "\u25c6",          # ◆
    ABGELEITET: "\u25cf",       # ●
    NUTZER_GESETZT: "\u25cb",   # ○
    PLATZHALTER: "\u25cc",      # ◌
    NICHT_ABLEITBAR: "\u00d7",  # ×
}


#: Tore, die `nutzer_gesetzt` nicht als Festsetzung annehmen (Nachtrag II,
#: Ziff. 3). Die Vorpruefung darf damit rechnen, muss den Wert aber auf einer
#: eigenen Zeile als "Ihre Annahme" nennen.
GESCHUETZTE_TORE = ("nachweis", "bank", "gutachter", "zertifizierung",
                    "bauvoranfrage")


#: Beleg einer Rechtsnorm (DR-0020 Nachtrag IV, Konkretisierung 07.11.2026
#: II Ziff. 1): Norm mit Absatz oder Anlage, Fassung, Abrufdatum, Quelle —
#: und der **Stand**: Fassung heisst der am Abrufdatum geltende Stand, belegt
#: durch eine Gesamtausgabe mit Stand-Zeile oder einen Aenderungsnachweis
#: (Klarstellung zu Konkretisierung III Ziff. 2, 08.11.2026). Das Datum des
#: Gesetzes und seiner letzten bekannten Aenderung belegt den Wortlaut, nicht
#: den Stand. Ohne `stand` ist ein Rechtsnormwert nicht `amtlich`.
PFLICHTFELDER_RECHTSNORM = ("norm", "fassung", "stand", "abgerufen_am", "quelle")


def amtlich_belegt(beleg: dict | None) -> bool:
    """Traegt dieser Beleg, was `amtlich` verlangt?

    Entweder eine Pruefsumme (`sha256: "sha256:…"`) der amtlichen Datei oder
    der Antwort des amtlichen Dienstes — oder die vollstaendige Fundstelle
    einer Rechtsnorm. Ein Wert, dessen Beleg das nicht hergibt, ist nicht
    `amtlich`; der Aufrufer stuft ihn herab, statt ihn so zu nennen.
    """
    b = beleg or {}
    if str(b.get("sha256") or "").startswith("sha256:"):
        return True
    # Mehrere Dateien (Gefahrenkarten, Laerm): jede gelesene mit Pruefsumme,
    # und mindestens eine. Kein Beleg ist kein Beleg.
    belege = b.get("belege")
    if isinstance(belege, dict) and belege:
        return all(str((x or {}).get("sha256") or "").startswith("sha256:")
                   for x in belege.values())
    return all(str(b.get(f) or "").strip() for f in PFLICHTFELDER_RECHTSNORM)


def amtlich_oder(beleg: dict | None, sonst: str = ABGELEITET) -> str:
    """`amtlich`, wenn der Beleg traegt — sonst der schwaechere Zustand."""
    return AMTLICH if amtlich_belegt(beleg) else pruefe(sonst)


def mit_beleg(ergebnis: dict, sonst: str = ABGELEITET) -> dict:
    """Die Herkunft eines Ergebnisses aus seinem Beleg (`ergebnis["quelle"]`)."""
    ergebnis["herkunft"] = amtlich_oder(ergebnis.get("quelle"), sonst)
    return ergebnis


def gueltig(zustand: str) -> bool:
    return zustand in RANG


def pruefe(zustand: str, wo: str = "") -> str:
    """Den Zustand zurueckgeben — oder sagen, dass es ihn nicht gibt."""
    if zustand not in RANG:
        ort = f"{wo}: " if wo else ""
        raise ValueError(f"{ort}Herkunft {zustand!r} unbekannt — erlaubt: "
                         + ", ".join(ZUSTAENDE))
    return zustand


def schwaechste(zustaende, leer: str = PLATZHALTER) -> str:
    """Die schwaechste beteiligte Herkunft schlaegt durch (DR-0020).

    Ein geschaetzter Wert wird nicht belastbar, weil daneben ein belegter
    steht. `leer` ist die Antwort fuer eine leere Liste — die Module
    unterscheiden sich darin, und wer nichts angibt, bekommt `platzhalter`.
    """
    beteiligt = [pruefe(z) for z in zustaende]
    if not beteiligt:
        return leer
    return max(beteiligt, key=lambda z: RANG[z])


def braucht_vorbehalt(zustand: str) -> bool:
    """Ist dieser Zustand schwach genug, dass die Ausgabe es sagen muss?"""
    return pruefe(zustand) in SCHWACH


def fuer_tor_zulaessig(zustand: str, tor: str) -> bool:
    """Darf dieser Wert durch dieses Tor als Festsetzung gelten?

    Die Schutzregel aus DR-0020 Nachtrag II Ziff. 3: Nachweis, Bank,
    Gutachter, Zertifizierung und Bauvoranfrage nehmen `nutzer_gesetzt`
    nicht an. Das ist ausdruecklich **kein** Rangthema — `platzhalter` ist
    schwaecher und trotzdem nicht gesperrt, weil er sich nicht als Beleg
    ausgibt. Gesperrt ist der Zustand, der aussieht wie eine Festsetzung und
    keine ist.
    """
    pruefe(zustand)
    return not (zustand == NUTZER_GESETZT and tor in GESCHUETZTE_TORE)


def nutzer_gesetzt_vollstaendig(eintrag: dict) -> list[str]:
    """Welche Pflichtfelder fehlen? Leere Liste heisst: gueltig.

    Gilt nur fuer `nutzer_gesetzt`; fuer alles andere ist die Liste leer.
    """
    if (eintrag or {}).get("herkunft") != NUTZER_GESETZT:
        return []
    return [f for f in PFLICHTFELDER_NUTZER_GESETZT
            if not str((eintrag or {}).get(f) or "").strip()]


def aus_wert(eintrag: dict) -> str:
    """Die Herkunft eines Wert-Eintrags — am WERT, nicht am Text.

    DR-0020 Nachtrag II Ziff. 6: Ein Wert ohne Herkunftsangabe gilt als
    `platzhalter`, **kein** Wert als `nicht_ableitbar`. Bis zum 19.10.2026
    entschied das die Textform: `recht.py` las eine leere Herkunft als
    `nicht_ableitbar`, `config.py` als `platzhalter` — beide ohne den Wert
    zu sehen, und beide konnten nicht gleichzeitig recht haben.
    """
    e = eintrag or {}
    angegeben = str(e.get("herkunft") or "").strip()
    if angegeben:
        return pruefe(angegeben)
    return PLATZHALTER if e.get("wert") is not None else NICHT_ABLEITBAR


def fuer_javascript() -> str:
    """Die Rangfolge als JavaScript-Literal — fuer die Browser-Oberflaeche.

    Die Oberflaeche fuehrte bis zum 18.10.2026 ihre eigene Rangtabelle. Das
    ist genau der Fall, den die Pruefleitlinie seit dem Walmdach meint: zwei
    Implementierungen sind keine zwei Quellen. Jetzt wird die Tabelle in die
    Seite geschrieben, statt sie dort zu wiederholen.
    """
    paare = ", ".join(f"{z}: {RANG[z]}" for z in ZUSTAENDE)
    return "{" + paare + "}"
