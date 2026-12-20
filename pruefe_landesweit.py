#!/usr/bin/env python3
"""Landesdurchgang — jede Fläche des Bestandes an ihrem eigenen Punkt.

`pruefe.py` prüft die Leser gegen selbst gebaute Fälle. `pruefe_dienste.py`
hält Datei gegen Dienst, an einer Handvoll bekannter Punkte. Dieser Lauf
schließt die Lücke, die drei Fehler durchgelassen hat:

    Münster   gesucht: Dateinamen nach eigenem Muster  —  da stand: andere
    Weiler    gesucht: ein Feld namens `leg_cd`        —  da stand: „D"
    HWRM      gesucht: `_mw`, `_nw`, `hq100`           —  da stand:
              „mittlere_wahrscheinlichkeit"

Jedes Mal war die Annahme über die Quelle falsch, die Prüfvorlage aus
derselben Annahme gebaut, und der Prüflauf grün. Gefunden hat sie alle drei
derselbe Vorgang: ein echter Lauf gegen echte Daten.

**Das Verfahren.** Zu jeder Fläche des Landesbestandes wird ein Punkt
bestimmt, der sicher in ihr liegt, und dann gefragt: findet das Werkzeug
an diesem Punkt diese Fläche? Die Antwort ist bekannt, bevor gefragt wird
— sie steht in der Geometrie. Wer hier „kein Treffer" meldet, liest die
Datei nicht, egal wie grün `pruefe.py` ist.

**Warum das keine Prüfung ist, die sich selbst bestätigt.** Die Punkte
zieht `geopandas`, der Modulweg liest mit dem eigenen Shapefile-Leser der
Standardbibliothek. Zwei unabhängige Implementierungen auf derselben Datei
— dieselbe Rolle, die sonst der Kartendienst spielt, nur ohne Netz. Fehlt
`geopandas`, wird der Lauf übersprungen und nicht etwa bestanden.

Die Stichprobe ist über das Land verteilt: die Flächen werden nach ihrer
Lage sortiert und gleichmäßig abgegriffen, damit nicht fünfzig Punkte aus
einem Ballungsraum kommen. Wo der Bestand eine Behörde führt (die
Überschwemmungs- und Wasserschutzgebiete tun es), ist zusätzlich jeder
vorkommende Bezirk mindestens einmal dabei.

**Der Lärm zählt anders.** Bei den drei Flächenbeständen ist die Frage, ob
die Fläche gefunden wird. Beim Umgebungslärm wird sie fast immer gefunden —
die Aussage steckt in der **Pegelklasse**, und die Quelle (Straße oder
Schiene) steht ausschließlich im Dateinamen. Deshalb prüft `durchgang_laerm`
alle 735 Dateinamen vollständig gegen eine hier geschriebene zweite Lesart
und vergleicht an jedem Punkt nicht die Ebene, sondern die Klasse. Eine
vertauschte Quelle macht aus 53 dB der WHO 54 und aus RLS-19 Schall 03,
ohne dass eine einzige Fläche verloren ginge.

    python3 pruefe_landesweit.py                    # alle Bestände in ../daten
    python3 pruefe_landesweit.py --je-ebene 40      # dichtere Stichprobe
    python3 pruefe_landesweit.py --daten /opt/firn/daten

Nur Prüfwerkzeug: `geopandas` gehört nicht zu den Abhängigkeiten der
Module. Die lesen weiterhin mit der Standardbibliothek.
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from sitecontext import behoerden                                 # noqa: E402
from sitecontext import hochwassergefahr as hwrm_modul            # noqa: E402
from sitecontext import ueberschwemmungsgebiet as uesg_modul      # noqa: E402
from sitecontext import umgebungslaerm as laerm_modul             # noqa: E402
from sitecontext import wasserschutzgebiet as wsg_modul           # noqa: E402
from sitecontext.shapefile import punkt_abfragen                  # noqa: E402

FEHLER: list[str] = []

# Welcher Bestand wie gelesen wird. `ebene_von` sagt, in welcher Ebene ein
# Treffer stehen muss, wenn der Punkt aus dieser Datei stammt — und das
# entscheidet jeder Bestand anders:
#
#   uesg   jede Datei ist eine Ebene, der Dateiname sagt welche
#   hwrm   dasselbe, nur ueber die Wahrscheinlichkeit des § 74 Abs. 2 WHG
#   wsg    eine Datei, viele Gebiete — hier zaehlt, dass ueberhaupt ein
#          Satz herauskommt, denn die Einordnung macht der Satz selbst
BESTAENDE = {
    "uesg": {
        "name": "Überschwemmungsgebiete",
        "ordner": "uesg",
        "modul": uesg_modul,
        "behoerdenfeld": "BR",
    },
    "wsg": {
        "name": "Wasserschutzgebiete",
        "ordner": "wsg",
        "modul": wsg_modul,
        "behoerdenfeld": "behoerde",
    },
    "hwrm": {
        "name": "Hochwassergefahrenkarten",
        "ordner": "hwrm",
        "modul": hwrm_modul,
        "behoerdenfeld": None,
    },
    # Der Laerm hat einen eigenen Lauf (`durchgang_laerm`), und zwar aus
    # drei Gruenden, die ihn von den drei anderen unterscheiden:
    #
    #   735 Dateien  je Gemeinde und Index eine, zusammen 4,2 GB. Sie alle
    #                ganz zu lesen dauert laenger als der uebrige Lauf.
    #   die Klasse   nicht die Ebene ist hier die Aussage, sondern die
    #                Pegelklasse im Feld `category`. Eine Flaeche „gefunden"
    #                zu haben, aber in der falschen Klasse, waere eine
    #                Fassade mit der falschen Zahl.
    #   die Quelle   steht ausschliesslich im Dateinamen. Genau diese
    #                Konstruktion hat in Muenster versagt.
    "laerm": {
        "name": "Umgebungslärm",
        "ordner": "laerm",
        "modul": laerm_modul,
        "behoerdenfeld": None,
    },
}


def ok(name: str, text: str = "") -> None:
    print(f"  ok    {name}" + (f"  — {text}" if text else ""))


def fehlt(name: str, text: str) -> None:
    print(f"  FEHLT {name}\n          {text}")
    FEHLER.append(name)


# Ab dieser Groesse wird die Datei nicht mehr ganz gelesen. Die
# Hochwassergefahrenkarten sind zusammen 630 MB — sie einmal je Lauf
# vollstaendig durch geopandas zu schicken dauert laenger als der ganze
# uebrige Durchgang.
GANZ_LESEN_BIS = 60_000_000


def _punkte_aus_datei(shp: Path, anzahl: int, behoerdenfeld: str | None):
    """Punkte, die sicher in je einer Fläche liegen — über das Land verteilt.

    `representative_point()` liegt garantiert innerhalb des Polygons, auch
    bei Ringen und Löchern; der Schwerpunkt tut das nicht.

    Kleine Bestände werden ganz gelesen und nach Lage sortiert, dann
    gleichmäßig abgegriffen — sonst kämen alle Punkte aus derselben Ecke
    des Landes. Große werden über ihre Satznummern gestreut: das ist
    gröber, weil die Reihenfolge im Shapefile nicht garantiert räumlich
    ist, aber es liest zwei statt sechshundert Megabyte. Was davon galt,
    steht in der Ausgabe.
    """
    import geopandas as gpd

    gesamt = _anzahl_saetze(shp)
    if gesamt == 0:
        return [], 0, ""
    if shp.stat().st_size <= GANZ_LESEN_BIS:
        g = gpd.read_file(shp)
        g = g[g.geometry.notna() & ~g.geometry.is_empty]
        if g.empty:
            return [], 0, ""
        g = g.assign(_x=g.geometry.bounds["minx"], _y=g.geometry.bounds["miny"])
        g = g.sort_values(["_x", "_y"]).reset_index(drop=True)
        gesamt = len(g)
        art = "nach Lage sortiert"
    else:
        # Eine einzelne Zeile zu lesen kostet Millisekunden. Also wird eine
        # groessere Vorauswahl gestreut und daraus wie oben nach Lage
        # abgegriffen — sonst haengt die Verteilung an der Reihenfolge im
        # Shapefile, und die ist nicht garantiert raeumlich. Der erste Lauf
        # mit dieser Abkuerzung verlor drei der sechs Bezirke.
        vorauswahl = min(gesamt, max(anzahl * 8, 120))
        schritt0 = max(1, gesamt // vorauswahl)
        teile = [gpd.read_file(shp, rows=slice(i, i + 1))
                 for i in range(0, gesamt, schritt0)][:vorauswahl]
        import pandas as pd
        g = pd.concat(teile, ignore_index=True)
        g = g[g.geometry.notna() & ~g.geometry.is_empty]
        g = g.assign(_x=g.geometry.bounds["minx"], _y=g.geometry.bounds["miny"])
        g = g.sort_values(["_x", "_y"]).reset_index(drop=True)
        art = (f"{len(g)} von {gesamt} Saetzen gestreut, davon nach Lage "
               f"abgegriffen")
    schritt = max(1, len(g) // max(1, anzahl))
    gewaehlt = list(range(0, len(g), schritt))[:anzahl]
    # Jede vorkommende Behoerde mindestens einmal — sonst faellt ein
    # Regierungsbezirk aus der Stichprobe, nur weil er wenige Flaechen hat.
    feld = next((s for s in g.columns
                 if behoerdenfeld and s.lower() == behoerdenfeld.lower()), None)
    if feld:
        for wert in sorted({str(v) for v in g[feld].dropna()}):
            erster = g.index[g[feld].astype(str) == wert]
            if len(erster) and erster[0] not in gewaehlt:
                gewaehlt.append(int(erster[0]))
    raus = []
    for i in sorted(set(gewaehlt)):
        zeile = g.loc[i]
        p = zeile.geometry.representative_point()
        raus.append({"punkt": (float(p.x), float(p.y)),
                     "behoerde": str(zeile[feld]) if feld else None,
                     "satz": {k: zeile[k] for k in g.columns
                              if k not in ("geometry", "_x", "_y")},
                     "nummer": int(i)})
    return raus, gesamt, art


def _anzahl_saetze(shp: Path) -> int:
    try:
        import pyogrio
        return int(pyogrio.read_info(str(shp))["features"])
    except Exception:                                    # noqa: BLE001
        import geopandas as gpd
        return len(gpd.read_file(shp))


# Angaben, die bei einem Treffer herauskommen muessen. Nicht „sollten":
# ein Feld, das bei **keinem einzigen** Treffer lesbar ist, ist mit grosser
# Wahrscheinlichkeit falsch benannt. Genau so sah `leg_cd` aus — es lieferte
# bei allen 2522 Wasserschutzgebieten denselben Buchstaben, und niemand hat
# es gemerkt, weil nie jemand ueber mehr als einen Satz gesehen hat.
# Der Wert `None` heisst: immer zu erwarten. Eine Funktion heisst: nur
# unter dieser Bedingung — sonst meldet der Lauf dauerhaft eine Sachlage
# als Mangel, und eine Meldung, die immer kommt, liest bald niemand mehr.
# 748 der 2522 Wasserschutzgebiete fuehren kein Datum; 740 davon sind in
# Ausweisung (areastatus P) und haben noch gar keine Verordnung, die in
# Kraft getreten waere. Das ist kein fehlendes Feld, das ist der Stand.
PFLICHT = {
    "uesg": {"festgesetzt": {"verordnung": None, "datum": None},
             "vorlaeufig_gesichert": {"gewaesser": None},
             "ermittelt": {"gewaesser": None}},
    "wsg": {"treffer": {
        "zone": None, "gebietsname": None, "zustaendig": None,
        "verordnung_datum":
            lambda w: (w.get("status") or "").upper().startswith("F")}},
    "hwrm": {},
}


def _werte_des_treffers(bestand: str, modul, ordner: Path, punkt,
                        soll: str) -> dict[str, tuple[int, int]]:
    """Pflichtangaben je Satz am Punkt: (lesbar, ueberhaupt zu erwarten).

    Gezaehlt wird ueber **Saetze**, nicht ueber Punkte. An einem Punkt
    koennen mehrere Flaechen liegen — Wasserschutzzonen ueberlagern sich
    regelmaessig —, und nur den ersten zu nehmen hiesse, ueber einen
    beliebigen Satz zu urteilen und den Rest nicht anzusehen. Die erste
    Fassung dieses Laufs tat genau das und meldete eine Luecke, die keine
    war.
    """
    felder = PFLICHT.get(bestand, {}).get(soll) or {}
    if not felder:
        return {}
    roh = modul.aus_ordner(ordner, punkt)
    saetze = (roh["saetze"] if bestand == "wsg"
              else roh["lagen"].get(soll) or [])
    raus: dict[str, list[int]] = {f: [0, 0] for f in felder}
    for satz in saetze:
        gelesen, _ = modul.pa.lies_felder(
            satz, modul.FELDER, getattr(modul, "PRUEFER", None))
        for feld, bedingung in felder.items():
            if bedingung is not None and not bedingung(gelesen):
                continue
            raus[feld][1] += 1
            raus[feld][0] += 1 if gelesen.get(feld) else 0
    return {f: (a, b) for f, (a, b) in raus.items() if b}


def _ebenen_des_treffers(bestand: str, modul, ordner: Path, punkt) -> set[str]:
    """Welche Ebenen das Modul an diesem Punkt meldet."""
    if bestand == "wsg":
        roh = modul.aus_ordner(ordner, punkt)
        # Die Wasserschutzgebiete liegen in einer Datei; hier zaehlt, ob
        # ueberhaupt ein Satz herauskommt.
        return {"treffer"} if roh["saetze"] else set()
    roh = modul.aus_ordner(ordner, punkt)
    return {k for k, v in roh["lagen"].items() if v}


def _soll_ebene(bestand: str, modul, shp: Path, satz: dict | None = None):
    """In welcher Ebene ein Treffer stehen muss.

    Bei den Gefahrenkarten entscheidet der **Satz**: „geschuetzt (gelb)"
    und „ueberflutet (blau)" liegen in derselben Datei. Genau das hat
    dieses Modul bis zum 04.10.2026 nicht gelesen — und damit drei Viertel
    der HQ100-Flaechen in die falsche Ebene gelegt.
    """
    if bestand == "wsg":
        return "treffer"
    if bestand == "uesg":
        dateien = modul.dateien_im_ordner(shp.parent)
        for schluessel, pfad in dateien.items():
            if Path(pfad) == shp:
                return schluessel
        return None
    if satz is not None:
        aus_satz = modul._ebene_aus_satz({k: v for k, v in satz.items()})
        if aus_satz:
            return aus_satz
    zuordnung = modul._szenario_aus_name(shp.stem)
    if zuordnung is None:
        return None
    szenario, ohne_schutz = zuordnung
    return f"{szenario}_{'ohne_schutz' if ohne_schutz else 'ueberflutet'}"


def durchgang(bestand: str, ordner: Path, je_ebene: int) -> None:
    angaben = BESTAENDE[bestand]
    modul = angaben["modul"]
    print(f"\n{angaben['name']} — {ordner}")
    dateien = sorted(ordner.rglob("*.shp"))
    if not dateien:
        print("  ...   kein Bestand hier, uebersprungen")
        return
    for shp in dateien:
        soll = _soll_ebene(bestand, modul, shp)
        if soll is None:
            # Nicht jede Datei im Archiv wird ausgewertet (die preussische
            # Aufnahme zum Beispiel). Das ist in Ordnung — aber es wird
            # genannt, damit es niemand fuer einen Treffer haelt.
            print(f"  ...   {shp.name}: keiner Ebene zugeordnet, uebersprungen")
            continue
        try:
            punkte, gesamt, art = _punkte_aus_datei(shp, je_ebene,
                                                    angaben["behoerdenfeld"])
        except Exception as e:                       # noqa: BLE001
            fehlt(f"{shp.name}: Stichprobe", f"{type(e).__name__}: {e}")
            continue
        if not punkte:
            print(f"  ...   {shp.name}: keine Flaeche darin, uebersprungen")
            continue
        daneben, bezirke = [], set()
        lesbar: dict[str, int] = {}
        offen_behoerde: set[str] = set()
        getroffen = 0
        for eintrag in punkte:
            if eintrag["behoerde"]:
                bezirke.add(eintrag["behoerde"])
                # Loest das Werkzeug diesen Schluessel auf? Der Durchgang
                # vom 04.10.2026 fand so die BR = 0 der Diemel und der
                # Fossa Eugeniana — zwei Grenzgewaesser, zwei Werte, die
                # kein Regierungsbezirk sind.
                aufgeloest = behoerden.bezirksregierung(eintrag["behoerde"])
                if "nicht aufgelöst" in aufgeloest or "kein Bezirk" in aufgeloest:
                    offen_behoerde.add(f"{eintrag['behoerde']!r} -> {aufgeloest}")
            # Welche Ebene fuer **diese** Flaeche gilt. Bei den
            # Gefahrenkarten entscheidet das der Satz, nicht die Datei.
            soll_hier = _soll_ebene(bestand, modul, shp, eintrag.get("satz"))
            try:
                gefunden = _ebenen_des_treffers(bestand, modul, ordner,
                                                eintrag["punkt"])
                if soll_hier in gefunden:
                    getroffen += 1
                    for feld, (da, von) in _werte_des_treffers(
                            bestand, modul, ordner, eintrag["punkt"],
                            soll).items():
                        vorher = lesbar.get(feld, (0, 0))
                        lesbar[feld] = (vorher[0] + da, vorher[1] + von)
            except SystemExit as e:
                fehlt(f"{shp.name}: Abfrage bricht ab", str(e))
                break
            if soll_hier not in gefunden:
                x, y = eintrag["punkt"]
                daneben.append(
                    f"Flaeche {eintrag['nummer']} ({soll_hier}) bei {x:.0f}/{y:.0f}"
                    + (f" ({eintrag['behoerde']})" if eintrag["behoerde"] else "")
                    + f" -> gefunden: {sorted(gefunden) or 'nichts'}")
        else:
            wo = (f", Bezirke {sorted(bezirke)}" if bezirke else "") + f", {art}"
            if daneben:
                fehlt(f"{shp.name}: jede Flaeche an ihrem eigenen Punkt",
                      f"{len(daneben)} von {len(punkte)} Punkten finden ihre "
                      f"Ebene nicht:\n          "
                      + "\n          ".join(daneben[:5])
                      + ("\n          …" if len(daneben) > 5 else ""))
            else:
                ok(f"{shp.name}",
                   f"{len(punkte)} von {gesamt} Flaechen geprueft, alle "
                   f"gefunden{wo}")
            # Die Werteprobe. Nie lesbar heisst: falsch benannt. Manchmal
            # lesbar heisst: so ist der Bestand, und das ist kein Fehler
            # des Lesers — es wird nur gesagt.
            nie = sorted(f for f, (n, von) in lesbar.items() if von and n == 0)
            teils = sorted(f"{f} ({n} von {von} Saetzen)"
                           for f, (n, von) in lesbar.items() if 0 < n < von)
            if nie:
                fehlt(f"{shp.name}: Pflichtangaben lesbar",
                      f"in keinem Satz lesbar (bei {getroffen} Treffern): "
                      + ", ".join(nie)
                      + "\n          Ein Feld, das nie etwas liefert, ist in "
                        "aller Regel falsch benannt — so sah `leg_cd` aus.\n"
                        "          Nachsehen mit: python3 "
                      + ("wasserschutzgebiet" if bestand == "wsg"
                         else "ueberschwemmungsgebiet" if bestand == "uesg"
                         else "hochwassergefahr")
                      + f".py --felder {ordner}")
            elif teils:
                print(f"        nicht ueberall gefuehrt: " + ", ".join(teils))
            for offen in sorted(offen_behoerde):
                print(f"        Behoerde nicht aufgeloest: {offen}")


# ------------------------------------------------------------------ Lärm --

# Wie ein Klassenwert **unabhaengig vom Modul** gelesen wird. Das Modul hat
# dafuer einen regulaeren Ausdruck; wuerde dieser Lauf denselben benutzen,
# pruefte er eine Annahme gegen sich selbst — und genau daran sind Muenster,
# Weiler und die Gefahrenkarten gescheitert. Also wird hier anders gelesen:
# Kopf abschneiden, Ziffern zaehlen, Grenzen bilden.
_ZIFFERN = re.compile(r"\d+")


def _laerm_aus_namen(stamm: str) -> dict | None:
    """`05158004_STR_ISOF_DEN` -> Kreis, Quelle, Index — ohne das Modul.

    Dieselbe Auskunft wie `umgebungslaerm._aus_dateiname`, anders gewonnen:
    dort ein regulaerer Ausdruck, hier vier Teile zwischen Unterstrichen.
    Dass beide dasselbe sagen muessen, ist die eigentliche Probe — eine
    vertauschte Quelle macht aus Strassen- Schienenlaerm, und mit ihr aus
    53 dB der WHO 54 und aus RLS-19 Schall 03. Nichts daran faellt auf,
    wenn der Lauf die Quelle beim Modul erfragt.
    """
    teile = stamm.split("_")
    if len(teile) != 4:
        return None
    ags, quelle, mitte, index = teile
    if not (ags.isdigit() and len(ags) == 8) or mitte.upper() != "ISOF":
        return None
    return {"kreis": ags[:5], "quelle": quelle.upper(), "index": index.upper()}


def _klasse_erwartet(roh: str) -> tuple[str, int, int | None] | None:
    """`Lden6064` -> ("DEN", 60, 65), `LnightAb70` -> ("NGT", 70, None)."""
    text = (roh or "").strip()
    klein = text.lower()
    if klein.startswith("lden"):
        index = "DEN"
    elif klein.startswith("lnight"):
        index = "NGT"
    else:
        return None
    ziffern = "".join(_ZIFFERN.findall(text))
    if not ziffern:
        return None
    if "ab" in klein:
        return (index, int(ziffern), None)
    if len(ziffern) == 4:
        return (index, int(ziffern[:2]), int(ziffern[2:]) + 1)
    return None


def durchgang_laerm(ordner: Path, je_ebene: int) -> None:
    """Der Lärmbestand — Dateinamen ganz, Flächen gestreut, Klassen genau.

    Drei Proben, und die erste ist die wichtigste:

    1. **Jeder Dateiname** wird dem Modul vorgelegt — alle 735, nicht eine
       Stichprobe. Die Quelle (Straße, Schiene) steht nirgends sonst. Eine
       Datei, die sich nicht zuordnen lässt, ist stumm und nicht etwa leer.
    2. **Die Abdeckung** aus denselben Namen: 32 Kreise von 53. Fällt sie,
       liest jemand irgendwann „kein Treffer" als „leise" — in genau den
       Städten, in denen gebaut wird.
    3. **Die Flächen**, je Datei einige, über das Land verteilt: liegt an
       einem Punkt aus der Fläche dieselbe **Pegelklasse**, die in ihrem
       Satz steht? Die Ebene allein genügt hier nicht. An einer Klasse
       hängt die Fassade.

    Dazu eine Gegenprobe über den ganzen Ordner: dass `aus_ordner` mit 735
    Dateien dieselbe Fläche findet wie die Einzelabfrage. Sonst prüfte
    dieser Lauf einen Weg, den das Werkzeug im Betrieb nicht geht.
    """
    print(f"\nUmgebungslärm — {ordner}")
    dateien = sorted(ordner.rglob("*.shp"))
    if not dateien:
        print("  ...   kein Bestand hier, uebersprungen")
        return

    # 1 · Die Dateinamen, vollstaendig.
    zuordnung = {shp: laerm_modul._aus_dateiname(shp.stem) for shp in dateien}
    eigene = {shp: _laerm_aus_namen(shp.stem) for shp in dateien}
    anders = sorted(f"{shp.name}: Modul {zuordnung[shp]} — Name sagt "
                    f"{eigene[shp]}"
                    for shp in dateien
                    if eigene[shp] is not None and zuordnung[shp] != eigene[shp])
    if anders:
        fehlt("Laerm: Dateiname und Zuordnung stimmen ueberein",
              f"{len(anders)} von {len(dateien)} Dateien werden anders "
              f"gelesen, als sie heissen:\n          "
              + "\n          ".join(anders[:5])
              + ("\n          …" if len(anders) > 5 else ""))
    stumm = sorted(shp.name for shp, z in zuordnung.items() if z is None)
    if stumm:
        fehlt("Laerm: jede Datei einer Quelle zugeordnet",
              f"{len(stumm)} von {len(dateien)} Dateien nicht zugeordnet: "
              + ", ".join(stumm[:5]) + ("…" if len(stumm) > 5 else "")
              + "\n          Die Quelle steht nur im Dateinamen. Eine Datei, "
                "die sich\n          nicht zuordnen laesst, wird nie "
                "abgefragt — und schweigt.")
    else:
        ok("alle Dateinamen zugeordnet",
           f"{len(dateien)} Dateien, Quellen "
           + ", ".join(sorted({z['quelle'] for z in zuordnung.values()})))

    # 2 · Die Abdeckung, aus denselben Namen — und gegen eine zweite,
    # hier geschriebene Lesart derselben Namen. „Nicht leer" genuege nicht:
    # ein Muster, das 701 der 735 Dateien verliert, laesst immer noch fuenf
    # Kreise uebrig und sieht von aussen gesund aus.
    kreise = laerm_modul.abdeckung(ordner)
    erwartet = {e["kreis"] for e in eigene.values() if e}
    if not kreise:
        fehlt("Laerm: Abdeckung", "kein einziger Kreis aus den Dateinamen")
    elif kreise != erwartet:
        fehlen = sorted(erwartet - kreise)
        zuviel = sorted(kreise - erwartet)
        fehlt("Laerm: Abdeckung",
              f"{len(kreise)} Kreise gemeldet, {len(erwartet)} stehen in den "
              f"Dateinamen"
              + (f"\n          fehlen: {', '.join(fehlen[:8])}"
                 + ("…" if len(fehlen) > 8 else "") if fehlen else "")
              + (f"\n          zuviel: {', '.join(zuviel[:8])}"
                 if zuviel else ""))
    else:
        ok("Abdeckung", f"{len(kreise)} Kreise bzw. kreisfreie Staedte von 53 "
                        f"— die Ballungsraeume kartieren nach § 47c BImSchG "
                        f"selbst")

    # 3 · Die Flaechen. Je Datei weniger als bei den anderen Bestaenden —
    # es sind 735 Dateien, und die Aussage haengt hier an der Klasse, die
    # in jeder Datei mehrfach vorkommt, nicht an der einzelnen Flaeche.
    je_datei = max(2, je_ebene // 5)
    print(f"        {je_datei} Flaechen je Datei, {len(dateien)} Dateien")
    gezaehlt: dict[str, list[int]] = {}        # ebene -> [geprueft, daneben]
    klassen: dict[str, int] = {}               # category-Wert -> wie oft
    schief: list[str] = []                     # Klasse gelesen, aber anders
    ohne_klasse: list[str] = []                # Satz ohne lesbaren Wert
    verfehlt: list[str] = []                   # Flaeche am eigenen Punkt weg
    proben: list[tuple[Path, str, tuple[float, float]]] = []
    for shp in dateien:
        # Soll kommt aus dem Namen, wie ihn dieser Lauf liest — nicht aus
        # dem, was das Modul daraus macht. Sonst prueft die Stichprobe eine
        # Zuordnung gegen sich selbst.
        z = eigene[shp]
        if z is None:
            continue
        ebene = f"{z['quelle']}_{z['index']}".lower()
        try:
            punkte, gesamt, _art = _punkte_aus_datei(shp, je_datei, None)
        except Exception as e:                           # noqa: BLE001
            fehlt(f"{shp.name}: Stichprobe", f"{type(e).__name__}: {e}")
            continue
        for eintrag in punkte:
            roh = str(eintrag["satz"].get("category") or "").strip()
            klassen[roh or "(leer)"] = klassen.get(roh or "(leer)", 0) + 1
            erwartet = _klasse_erwartet(roh)
            zaehler = gezaehlt.setdefault(ebene, [0, 0])
            zaehler[0] += 1
            x, y = eintrag["punkt"]
            wo = f"{shp.name} Flaeche {eintrag['nummer']} bei {x:.0f}/{y:.0f}"
            if erwartet is None:
                ohne_klasse.append(f"{wo}: category = {roh!r}")
                zaehler[1] += 1
                continue
            if erwartet[0] != z["index"]:
                schief.append(f"{wo}: Datei sagt {z['index']}, "
                              f"Satz sagt {erwartet[0]} ({roh})")
                zaehler[1] += 1
                continue
            # Dieselbe Lesart wie im Betrieb, nur ohne die 735
            # uebrigen Dateien — die Gegenprobe unten holt das nach.
            treffer = punkt_abfragen(shp, eintrag["punkt"])
            if not treffer:
                verfehlt.append(wo)
                zaehler[1] += 1
                continue
            gelesen = laerm_modul.pegel_aus_satz(treffer[0]["attribute"],
                                                 z["index"])
            ist = (gelesen.get("von"), gelesen.get("bis"))
            if ist != (erwartet[1], erwartet[2]):
                schief.append(f"{wo}: {roh} -> erwartet "
                              f"{erwartet[1]}/{erwartet[2]}, gelesen "
                              f"{ist[0]}/{ist[1]}")
                zaehler[1] += 1
                continue
        if punkte:
            proben.append((shp, ebene, punkte[0]["punkt"]))

    for ebene in sorted(gezaehlt):
        geprueft, daneben = gezaehlt[ebene]
        if daneben:
            fehlt(f"Laerm {ebene}: Klasse am eigenen Punkt",
                  f"{daneben} von {geprueft} Flaechen stimmen nicht")
        else:
            ok(f"Laerm {ebene}", f"{geprueft} Flaechen, Klasse jedes Mal "
                                 f"dieselbe wie im Satz")
    for zeile in schief[:5]:
        print(f"        schief: {zeile}")
    for zeile in ohne_klasse[:5]:
        print(f"        ohne Klasse: {zeile}")
    for zeile in verfehlt[:5]:
        print(f"        nicht wiedergefunden: {zeile}")

    # Welche Klassen ueberhaupt vorkamen. Ein Lauf, der nur die Mitte der
    # Skala sieht, prueft das offene Ende („LdenAb75") nie — und das ist
    # die einzige Klasse ohne Obergrenze.
    print("        Klassen in der Stichprobe: "
          + ", ".join(f"{k} ({n})" for k, n in sorted(klassen.items())))
    offen = [k for k in klassen if "ab" in k.lower()]
    if not offen:
        print("        Hinweis: keine offene Klasse (…Ab75) in der "
              "Stichprobe — mit --je-ebene hoeher nachsehen.")

    # 4 · Gegenprobe ueber den ganzen Ordner. Die Einzelabfrage oben geht
    # einen Weg, den das Werkzeug im Betrieb nicht geht: dort werden alle
    # 735 Dateien befragt und die Treffer nach Quelle und Index sortiert.
    # Dass dabei dasselbe herauskommt, ist eine eigene Behauptung.
    schritt = max(1, len(proben) // 6)
    gegen = proben[::schritt][:6]
    daneben = []
    for shp, ebene, punkt in gegen:
        roh = laerm_modul.aus_ordner(ordner, punkt)
        if ebene not in roh["lagen"]:
            daneben.append(f"{shp.name} bei {punkt[0]:.0f}/{punkt[1]:.0f}: "
                           f"{ebene} fehlt, gefunden "
                           f"{sorted(roh['lagen']) or 'nichts'}")
    if daneben:
        fehlt("Laerm: derselbe Treffer ueber den ganzen Ordner",
              "\n          ".join(daneben))
    elif gegen:
        ok("derselbe Treffer ueber den ganzen Ordner",
           f"{len(gegen)} Punkte, je 735 Dateien befragt")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--daten", default=None,
                   help="Ordner mit den Landesbestaenden (Vorgabe: ../daten)")
    p.add_argument("--je-ebene", type=int, default=25,
                   help="Wie viele Flaechen je Datei geprueft werden")
    p.add_argument("--bestand", choices=sorted(BESTAENDE),
                   help="nur diesen Bestand pruefen")
    args = p.parse_args(argv)

    try:
        import geopandas                                      # noqa: F401
    except ImportError:
        print("geopandas fehlt — dieser Lauf braucht eine zweite, unabhaengige\n"
              "Lesart derselben Dateien. Ohne sie pruefte er den Leser gegen\n"
              "sich selbst, und das ist keine Pruefung.\n"
              "    pip install geopandas")
        return 2

    wurzel = (Path(args.daten) if args.daten
              else Path(__file__).resolve().parents[1] / "daten")
    print("Landesdurchgang — jede Flaeche an ihrem eigenen Punkt")
    print("=" * 66)
    print(f"Bestaende in {wurzel}, {args.je_ebene} Flaechen je Datei")
    for bestand in sorted(BESTAENDE):
        if args.bestand and bestand != args.bestand:
            continue
        ordner = wurzel / BESTAENDE[bestand]["ordner"]
        if bestand == "laerm":
            durchgang_laerm(ordner, args.je_ebene)
        else:
            durchgang(bestand, ordner, args.je_ebene)

    print("\n" + "=" * 66)
    if FEHLER:
        print(f"{len(FEHLER)} Pruefung(en) gescheitert: " + ", ".join(FEHLER))
        return 1
    print("Jede gepruefte Flaeche wurde an ihrem eigenen Punkt gefunden.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
