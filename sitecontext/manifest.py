"""Welche amtlichen Datenbestände hier liegen — und wie alt sie sind.

Ein Werkzeug, das mit sieben Datensätzen aus fünf Quellen rechnet, hat kein
Integrationsproblem, sondern ein **Pflegeproblem**. Bodenrichtwerte und
Immobilienrichtwerte erscheinen jährlich zum 1. Januar, Bauleitpläne laufend,
Grundstücksmarktdaten jährlich. Ohne ein Verzeichnis weiß in einem Jahr
niemand mehr, ob im Bericht der Stand von 2026 oder von 2024 steht — und bei
einem Werkzeug, dessen Verkaufsargument Herkunftsführung heißt, ist das kein
Schönheitsfehler.

Das Manifest liegt neben den Daten, nicht im Repo: es beschreibt, was auf
*diesem* Rechner liegt. Es führt je Bestand Quelle, Stand, Hash, Lizenz und
Aktualisierungszyklus. `holen.py` schreibt es fort, `--pruefe-stand` liest es.

Fällig heißt nicht veraltet. Ob es neuere Daten gibt, weiß nur das Verzeichnis
beim Anbieter — das Manifest sagt, wann zuletzt nachgesehen wurde, und ab wann
sich das Nachsehen lohnt. Eine Behauptung über Daten, die niemand geprüft hat,
wäre genau der Fehler, den dieses Werkzeug sonst vermeidet.

Nur Standardbibliothek.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

FORMAT = "firn-datenmanifest"
VERSION = "0.1"
NAME = "manifest.json"

# Wie oft der Anbieter den Bestand neu herausgibt. Daraus folgt, ab wann sich
# das Nachsehen lohnt — nicht, dass die vorhandene Datei falsch wäre.
def _zyklus(produkt: str) -> tuple:
    """Der Zyklus eines Bestandes — auch wenn er aus mehreren Dateien
    besteht. "hwrm_hq100" und "hwrm_hqextrem" sind dieselbe Abgabe und
    folgen derselben Frist; sie zweimal einzutragen hiesse, sie zweimal
    zu pflegen."""
    if produkt in ZYKLUS:
        return ZYKLUS[produkt]
    return ZYKLUS.get(produkt.split("_", 1)[0], ("unbekannt", 0, ""))


ZYKLUS = {
    "boris": ("jaehrlich", 365, "Bodenrichtwerte, Stichtag 1. Januar"),
    "immobilienrichtwerte": ("jaehrlich", 365, "Immobilienrichtwerte, Stichtag 1. Januar"),
    "grundstuecksmarktdaten": ("jaehrlich", 365, "Grundstücksmarktbericht"),
    "bauleitplaene": ("laufend", 30, "Bauleitpläne, laufend fortgeschrieben"),
    # Das Land gibt den Bestand täglich neu heraus. Täglich nachsehen wäre
    # trotzdem Unfug: eine Festsetzung ist eine Rechtsverordnung und kommt
    # nicht über Nacht. 30 Tage ist die Frist, ab der sich das Nachsehen
    # lohnt — nicht die, ab der die Datei falsch wäre.
    "uesg": ("taeglich fortgeschrieben", 30,
             "Überschwemmungsgebiete, laufend fortgeschrieben"),
    # Die Gefahrenkarten werden im Zyklus der HWRM-Richtlinie fortgeschrieben
    # — alle sechs Jahre, zuletzt 2025. Ein Jahr ist die Frist, ab der sich
    # das Nachsehen lohnt.
    "hwrm": ("sechsjaehriger Zyklus der HWRM-RL", 365,
             "Hochwassergefahrenkarten, Zyklus der Richtlinie"),
    "wsg": ("laufend", 180, "Wasserschutzgebiete, laufend fortgeschrieben"),
    # Artikel 7 Absatz 5 der Richtlinie 2002/49/EG und § 47c Absatz 3
    # BImSchG: die Laermkarten werden alle fuenf Jahre ueberprueft und
    # noetigenfalls ueberarbeitet. Runde 4 ist von 2022, Runde 5 faellt auf
    # 2027. Ein Jahr ist die Frist, ab der sich das Nachsehen lohnt.
    "laerm": ("fuenfjaehriger Zyklus der Umgebungslaermrichtlinie", 365,
              "Umgebungslaermkartierung, Zyklus der Richtlinie"),
}


def pfad(ordner: Path) -> Path:
    return Path(ordner) / NAME


def lesen(ordner: Path) -> dict:
    p = pfad(ordner)
    if not p.exists():
        return {"format": FORMAT, "version": VERSION, "bestaende": {}}
    d = json.loads(p.read_text())
    if d.get("format") != FORMAT:
        raise SystemExit(f"{p}: erwartet format {FORMAT!r}, gefunden {d.get('format')!r}")
    d.setdefault("bestaende", {})
    return d


def fortschreiben(ordner: Path, beleg: dict, shapefile: Path | None = None) -> dict:
    """Einen geladenen Bestand ins Manifest eintragen oder auffrischen."""
    d = lesen(ordner)
    produkt = beleg.get("produkt") or beleg.get("name", "unbekannt")
    d["bestaende"][produkt] = {
        "produkt": produkt,
        "datei": beleg.get("datei") or beleg.get("name"),
        "shapefile": str(shapefile) if shapefile else beleg.get("shapefile"),
        "quelle": beleg.get("url"),
        "stand_beim_anbieter": beleg.get("stand"),
        "groesse_bytes": beleg.get("groesse"),
        "sha256": beleg.get("sha256"),
        "lizenz": beleg.get("lizenz"),
        "geholt_am": beleg.get("geladen_am")
                     or datetime.now(timezone.utc).isoformat(timespec="seconds"),
        # Der Zyklus steht **nicht** hier. Er ist keine Angabe ueber diesen
        # Abruf, sondern ueber das Produkt — und er aendert sich, wenn
        # ZYKLUS ergaenzt wird. Als Abschrift im Manifest blieb er stehen:
        # `laerm` und `wsg` meldeten am 04.10.2026 „Zyklus unbekannt",
        # obwohl beide in der Tabelle standen, weil die Eintraege aelter
        # waren als die Tabellenzeile. Gelesen wird er jetzt in `stand()`.
    }
    d["geschrieben_am"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    pfad(ordner).write_text(json.dumps(d, ensure_ascii=False, indent=1))
    return d


def _tage_her(zeitpunkt: str | None) -> int | None:
    if not zeitpunkt:
        return None
    try:
        t = datetime.fromisoformat(zeitpunkt.replace("Z", "+00:00"))
    except ValueError:
        return None
    if t.tzinfo is None:
        t = t.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - t).days


def stand(ordner: Path) -> list[dict]:
    """Je Bestand: wie lange her, und ob sich das Nachsehen lohnt."""
    raus = []
    for b in lesen(ordner).get("bestaende", {}).values():
        zyklus, tage, was = _zyklus(b["produkt"])
        alter = _tage_her(b.get("geholt_am"))
        raus.append({**b, "zyklus": zyklus,
                     "beschreibung": was, "alter_tage": alter,
                     "faellig_nach_tagen": tage,
                     "nachsehen": bool(tage and alter is not None and alter >= tage)})
    return sorted(raus, key=lambda b: b["produkt"])


def ohne_eintrag(ordner: Path) -> list[str]:
    """Dateien, die hier liegen, aber im Manifest fehlen — Stand unbekannt.

    Der haeufigste Fall ist der aelteste: etwas wurde geladen, bevor es das
    Manifest gab. Eine Datei ohne Eintrag ist nicht schlimm, aber ihr Stand ist
    eine Vermutung, und Vermutungen gehoeren benannt.
    """
    ordner = Path(ordner)
    if not ordner.exists():
        return []
    bekannt = set()
    for b in lesen(ordner).get("bestaende", {}).values():
        for feld in ("datei", "shapefile"):
            if b.get(feld):
                bekannt.add(Path(b[feld]).name)
    return sorted(p.name for p in ordner.iterdir()
                  if p.suffix.lower() in (".shp", ".zip", ".gpkg", ".csv")
                  and p.name not in bekannt)


def verwaist(ordner: Path, bekannt) -> list[str]:
    """Eintraege im Manifest, die zu keinem gefuehrten Produkt mehr gehoeren.

    Als die Gefahrenkarten von einem Schluessel auf drei umgestellt wurden,
    blieb der alte `hwrm`-Eintrag stehen. Er wird nie wieder
    aktualisiert, behauptet aber weiter einen Stand und zaehlt bei
    „Kein Bestand ist ueber seinen Zyklus hinaus" mit — eine stille
    Falschaussage, die mit jedem Tag falscher wird.

    Geloescht wird hier nichts: ein Manifest ist ein Beleg, und Belege
    raeumt niemand im Vorbeigehen auf. Benannt wird es.
    """
    gefuehrt = set(bekannt)
    return sorted(p for p in lesen(ordner).get("bestaende", {})
                  if p not in gefuehrt)


def entferne(ordner: Path, produkte) -> list[str]:
    """Eintraege bewusst entfernen — nur wenn auch die Dateien weg sind.

    `verwaist` loescht nichts im Vorbeigehen. Dies ist das Gegenstueck fuer
    den ausdruecklichen Fall (holen.py --entferne): Der Bestand wird geloescht,
    und sein Beleg darf dann keinen Stand mehr behaupten.
    """
    d = lesen(ordner)
    weg = [p for p in produkte if p in d.get("bestaende", {})]
    for p in weg:
        del d["bestaende"][p]
    if weg:
        d["geschrieben_am"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        pfad(ordner).write_text(json.dumps(d, ensure_ascii=False, indent=1))
    return weg


def bericht(ordner: Path, bekannt=None) -> str:
    z = [f"Datenbestände in {ordner}", "=" * 60]
    saetze = stand(ordner)
    fremd = ohne_eintrag(ordner)
    if not saetze and not fremd:
        return "\n".join(z + ["  (leer — noch nichts geladen)", "",
                              "  Laden mit: python3 holen.py --boris "
                              "--immobilienrichtwerte"])
    if not saetze:
        z += ["  Kein Bestand im Manifest."]
    for b in saetze:
        alter = f"{b['alter_tage']} Tage" if b["alter_tage"] is not None else "unbekannt"
        marke = "[!]" if b["nachsehen"] else "[ok]"
        z += [f"  {marke} {b['produkt']:<24} {b.get('datei') or '?'}",
              f"        geholt vor {alter}, "
              f"Zyklus {b.get('zyklus') or 'unbekannt'}"
              + (f", Stand beim Anbieter {b['stand_beim_anbieter']}"
                 if b.get("stand_beim_anbieter") else ""),
              f"        {b.get('sha256', 'ohne Hash')}"]
    if bekannt is not None:
        alt = verwaist(ordner, bekannt)
        if alt:
            z += ["", "  Im Manifest, aber kein gefuehrtes Produkt mehr —",
                  "  diese Eintraege werden nie wieder aktualisiert:"]
            z += [f"    {n}" for n in alt]
            z.append("    Sie sind Belege von frueher und werden hier nicht "
                     "geloescht.")
    if fremd:
        z += ["", "  Ohne Eintrag im Manifest (Stand unbekannt):"]
        z += [f"    {n}" for n in fremd[:10]]
        if len(fremd) > 10:
            z.append(f"    … und {len(fremd) - 10} weitere")
        z.append("    Noch einmal mit holen.py laden schreibt sie fort.")
    # Nicht jeder amtliche Bestand ist eine Datei. Die Normalherstellungskosten
    # und der Baupreisindex stehen als Tabelle im Code des Kubatur-Werkzeugs —
    # sie tauchen hier nie auf und altern deshalb unbemerkt. Das Manifest kann
    # ihren Stand nicht kennen (anderes Repo), aber es kann sagen, wo er steht.
    z += ["", "  Nicht geladen, sondern eingebaut (Tabellen im Code):",
          "    NHK 2010 und Baupreisindex — Stand:",
          "    stack-suite/kubatur/normalherstellungskosten.py --stand"]
    faellig = [b["produkt"] for b in saetze if b["nachsehen"]]
    z += [""]
    if faellig:
        z.append(f"  Nachsehen lohnt sich bei: {', '.join(faellig)}. Ob es neuere "
                 f"Daten gibt,")
        z.append(f"  sagt nur das Verzeichnis beim Anbieter — holen.py fragt es.")
    elif saetze:
        z.append("  Kein Bestand ist ueber seinen Zyklus hinaus.")
    return "\n".join(z)
