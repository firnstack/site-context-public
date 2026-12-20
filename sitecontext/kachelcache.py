#!/usr/bin/env python3
"""Gebietscache — dieselbe Kachel nicht für jeden Besucher neu laden.

Ein Lauf braucht je 1-km-Kachel eine LoD2-Datei (5–8 MB) und eine DGM1-Kachel
(rund 8 MB). Örtlich fällt das einmal je Projekt an. Öffentlich fällt es je
**Besucher** an, und zwar bei einem offenen Dienst des Landes NRW, den wir
selbst benutzen. Zehn Leute, die dieselbe Kölner Straße eingeben, laden
dieselben 16 MB zehnmal. Das ist kein Geschwindigkeitsproblem, sondern
schlechtes Benehmen gegenüber einer Quelle, die uns nichts berechnet.

**Warum genau Kacheln und nichts anderes.** Eine 1-km-Kachel ist K1 und sagt
nichts darüber aus, wer sie angefragt hat: in ihr liegen ein paar hundert
Grundstücke. Deshalb darf sie über die Sitzung hinaus liegen bleiben. Eine
ALKIS-Abfrage dagegen wird mit der **Bounding Box des Flurstücks** gestellt —
ein zwischengespeichertes Ergebnis davon wäre die dauerhafte Notiz, dass
jemand nach diesem Grundstück gefragt hat, auch wenn der Inhalt öffentlich
ist. Die kommt deshalb nicht in den Cache. Was gecacht wird, entscheidet nicht
die Dateigröße, sondern die Körnigkeit.

**Kein Index, keine Sperre.** Der Cache ist ein flacher Ordner: der Dateiname
der amtlichen Kachel ist der Schlüssel, und der ist landesweit eindeutig
(Produkt, Kachel und Erfassungsjahr stecken darin). Wann eine Kachel zuletzt
gebraucht wurde, steht in ihrer Änderungszeit, die bei jedem Treffer neu
gesetzt wird. Damit gibt es keine Indexdatei, die zwei gleichzeitige Läufe
gegeneinander schreiben könnten — und nichts, was nach einem Absturz
aufgeräumt werden müsste.

**Harte Verweise statt Kopien.** Eine Kachel wird in den Arbeitsordner
*verlinkt*, nicht kopiert: derselbe Inhalt, kein zweites Mal auf der Platte.
Verfällt die Sitzung, verschwindet der Verweis und die Kachel im Cache bleibt.
Räumt der Cache auf, verschwindet die Kachel dort und die laufende Sitzung
behält ihre Datei. Liegen Cache und Arbeitsordner auf verschiedenen
Dateisystemen, wird kopiert — das kostet Platz, aber keine Bandbreite, und
darum geht es hier.

Nur Standardbibliothek.
"""
from __future__ import annotations

import json
import os
import time
from datetime import date, timedelta
import shutil
from pathlib import Path

BUDGET_MB = 2000.0
# Höchstes Alter einer Datei im Gebietscache, ab ANLAGE gezählt (B 3, B 6,
# Verarbeitungsverzeichnis: „bis zu 180 Tage“; Chat 01, 20.11.2026). Bis dahin
# wurde nur gelöscht, wenn das Budget überlief — der Satz galt nicht streng.
HOECHSTALTER_TAGE = 180
# Begleitdatei mit dem Anlagedatum: Die Änderungszeit taugt nicht, sie wird
# bei jedem Treffer neu gesetzt (Budget nach letzter Nutzung).
ANGELEGT = ".angelegt"


def vermerke_anlage(pfad: Path, tag: date | None = None) -> None:
    """Das Anlagedatum neben die Datei schreiben (einmal, beim Ablegen)."""
    try:
        (pfad.with_name(pfad.name + ANGELEGT)).write_text((tag or date.today()).isoformat())
    except OSError:
        pass


def anlage(pfad: Path) -> date | None:
    """Wann die Datei angelegt wurde — oder None, wenn es niemand vermerkt hat."""
    begleit = pfad.with_name(pfad.name + ANGELEGT)
    kandidaten = [begleit]
    if pfad.suffix == ".json":
        kandidaten.append(pfad)                          # Metadaten selbst
    else:
        kandidaten.append(pfad.with_suffix(".json"))     # Metadaten neben dem Bild
    for k in kandidaten:
        try:
            text = k.read_text(encoding="utf-8").strip()
        except OSError:
            continue
        if k.name.endswith(ANGELEGT):
            try:
                return date.fromisoformat(text[:10])
            except ValueError:
                return None
        try:
            return date.fromisoformat(str(json.loads(text).get("abgerufen_am"))[:10])
        except (ValueError, AttributeError, TypeError):
            continue
    return None


class Cache:
    """Ein Ordner voller Kacheln, mit Plattenbudget."""

    def __init__(self, ordner: Path | str, budget_mb: float = BUDGET_MB):
        self.ordner = Path(ordner)
        self.budget = float(budget_mb) * 1e6
        self.ordner.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------ Zugriff ---

    def pfad(self, name: str) -> Path:
        # Kein Weg, kein Ausbruch: der Name kommt aus einem amtlichen
        # Verzeichnis, aber er kommt aus dem Netz.
        return self.ordner / Path(name).name

    def hole(self, name: str, groesse: int, ziel: Path) -> bool:
        """Die Kachel aus dem Cache in den Arbeitsordner legen.

        Liefert True, wenn sie bedient wurde. Bei jedem Zweifel — falsche
        Größe, verschwundene Datei, Verweis nicht möglich — lieber False:
        eine erneute Ladung kostet Bandbreite, eine falsche Kachel kostet
        das Ergebnis.
        """
        quelle = self.pfad(name)
        try:
            if not quelle.is_file() or quelle.stat().st_size != groesse:
                return False
        except OSError:
            return False
        ziel_datei = ziel / Path(name).name
        if ziel_datei.exists():
            try:
                if ziel_datei.stat().st_size == groesse:
                    self._beruehren(quelle)
                    return True
            except OSError:
                pass
            return False
        try:
            self._verweisen(quelle, ziel_datei)
        except OSError:
            return False
        self._beruehren(quelle)
        return True

    def lege_ab(self, pfad: Path, name: str | None = None) -> bool:
        """Eine frisch geladene Kachel in den Cache uebernehmen."""
        ziel = self.pfad(name or pfad.name)
        if ziel.exists():
            self._beruehren(ziel)
            return True
        # Erst daneben, dann umbenennen: ein abgebrochener Lauf hinterlaesst
        # keine halbe Kachel unter dem richtigen Namen.
        zwischen = ziel.with_name(ziel.name + f".teil{os.getpid()}")
        try:
            self._verweisen(pfad, zwischen)
            os.replace(zwischen, ziel)
            vermerke_anlage(ziel)
        except OSError:
            try:
                zwischen.unlink()
            except OSError:
                pass
            return False
        return True

    @staticmethod
    def _verweisen(quelle: Path, ziel: Path) -> None:
        try:
            os.link(quelle, ziel)
        except OSError as fehler:
            # EXDEV (anderes Dateisystem) und EPERM (Dateisystem ohne harte
            # Verweise) sind kein Fehler, sondern eine Umgebung.
            if getattr(fehler, "errno", None) not in (18, 1, 45):
                raise
            shutil.copy2(quelle, ziel)

    @staticmethod
    def _beruehren(pfad: Path) -> None:
        try:
            os.utime(pfad, None)
        except OSError:
            pass

    # ------------------------------------------------------------ Alter -----

    def veraltetes_loeschen(self, heute: date | None = None,
                            tage: int = HOECHSTALTER_TAGE) -> list[str]:
        """Was älter als `tage` ist (ab Anlage), weg — der Wächter, täglich.

        Das Anlagedatum steht in `<name>.angelegt` (Kacheln) oder im
        `abgerufen_am` der Metadaten neben dem Bild (Luftbild, Übersichtsbild).
        Ohne Datum gilt das Alter als unbekannt, und die Datei geht: lieber
        einmal neu laden als länger halten, als die Texte sagen. Halbe
        Dateien (`.teil…`) jünger als eine Stunde bleiben, sie werden gerade
        geschrieben.
        """
        heute = heute or date.today()
        grenze = heute - timedelta(days=tage)
        weg = []
        dateien = [p for p in self.ordner.glob("*") if p.is_file()]
        for p in dateien:
            if p.name.endswith(ANGELEGT):
                if not p.with_name(p.name[:-len(ANGELEGT)]).exists():
                    weg.append(p)                       # Begleitdatei ohne Datei
                continue
            if ".teil" in p.name:
                try:
                    if time.time() - p.stat().st_mtime < 3600:
                        continue
                except OSError:
                    continue
                weg.append(p)
                continue
            angelegt = anlage(p)
            if angelegt is None or angelegt < grenze:
                weg.append(p)
                begleit = p.with_name(p.name + ANGELEGT)
                if begleit.exists():
                    weg.append(begleit)
        namen = []
        for p in dict.fromkeys(weg):
            try:
                p.unlink()
                namen.append(p.name)
            except OSError:
                pass
        return namen

    # ------------------------------------------------------------ Budget ----

    def bestand(self) -> tuple[int, float]:
        """Anzahl und Groesse in Byte."""
        # Begleitdateien (Anlagedatum) zählen nicht als Kachel.
        dateien = [p for p in self.ordner.glob("*") if p.is_file() and not p.name.endswith(ANGELEGT)]
        return len(dateien), float(sum(p.stat().st_size for p in dateien))

    def aufraeumen(self) -> list[str]:
        """Die aeltesten Kacheln loeschen, bis das Budget wieder passt.

        Aelteste heisst: am laengsten nicht gebraucht. Eine Kachel, die heute
        jemand angefragt hat, ist von heute — auch wenn sie vor einem Monat
        geladen wurde.
        """
        dateien = sorted((p for p in self.ordner.glob("*")
                          if p.is_file() and not p.name.endswith(ANGELEGT)),
                         key=lambda p: p.stat().st_mtime)
        gesamt = sum(p.stat().st_size for p in dateien)
        weg = []
        for p in dateien:
            if gesamt <= self.budget:
                break
            groesse = p.stat().st_size
            try:
                p.unlink()
            except OSError:
                continue
            try:
                p.with_name(p.name + ANGELEGT).unlink()      # die Begleitdatei mit
            except OSError:
                pass
            gesamt -= groesse
            weg.append(p.name)
        return weg

    def bericht(self) -> str:
        anzahl, groesse = self.bestand()
        return (f"Gebietscache {self.ordner}: {anzahl} Kacheln, "
                f"{groesse / 1e6:.0f} von {self.budget / 1e6:.0f} MB")
