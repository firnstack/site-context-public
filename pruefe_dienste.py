#!/usr/bin/env python3
"""Rauchtest gegen die echten Dienste — läuft nur mit Netz, lädt fast nichts.

`pruefe.py` prüft die Leser gegen selbst gebaute Fälle und braucht kein Netz.
Dieser Lauf prüft das andere Ende: **antworten die amtlichen Dienste so, wie das
Werkzeug es erwartet?** Er fragt vier Dienste mit einer bekannten Adresse ab
(Kölner Dom, Domkloster 4) und lädt dabei zusammen weniger als ein Megabyte —
das BORIS-Archiv wird nur im Verzeichnis nachgeschlagen, nicht geholt.

    python3 pruefe_dienste.py

Schlägt etwas fehl, steht die Ursache dabei: kein Netz, Dienst umgebaut, oder
das Werkzeug erwartet etwas Falsches. Das sind drei verschiedene Probleme, und
sie brauchen drei verschiedene Antworten.
"""
from __future__ import annotations

import json
import sys
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from sitecontext import adresse as ad                             # noqa: E402
from sitecontext import bodenrichtwert as brw                     # noqa: E402
from sitecontext import holen as holen_modul                      # noqa: E402
from sitecontext import ueberschwemmungsgebiet as uesg_modul       # noqa: E402
from sitecontext import wasserschutzgebiet as wsg_modul            # noqa: E402

# Kölner Dom. Öffentlich, eindeutig, und bewusst kein Projektgrundstück —
# dieser Lauf liegt in einem öffentlichen Repo (K1).
PROBE = "Domkloster 4, Köln"
PUNKT_SOLL = (356481.784, 5645284.496)          # geprüft am 12.09.2026

# Ein Punkt im festgesetzten Überschwemmungsgebiet des Rheins, linksrheinisch
# in Köln — geprüft am 27.09.2026 gegen Datei **und** Dienst: beide melden
# dieselbe Verordnung (Amt_11_2015_Rhein.pdf). Öffentlich und kein
# Projektgrundstück, wie der Dom.
PUNKT_IM_UESG = (356900.0, 5643800.0)

# Ein Punkt in der Zone III B des Wasserschutzgebiets „Weiler", Köln-Worringen
# — geprüft am 03.10.2026 am Dienst. Öffentlich und kein Projektgrundstück.
PUNKT_IM_WSG = (351000.0, 5651000.0)
FEHLER: list[str] = []


def ok(name: str, text: str = "") -> None:
    print(f"  ok    {name}" + (f"  — {text}" if text else ""))


def fehlt(name: str, text: str) -> None:
    print(f"  FEHLT {name}\n          {text}")
    FEHLER.append(name)


def main() -> int:
    print("Rauchtest gegen die amtlichen Dienste")
    print("=" * 66)
    print(f"Probe: {PROBE}\n")

    # 1 ------------------------------------------------ Gebäudereferenz ----
    print("1 · Gebäudereferenz (ogc-api.nrw.de/gebref)")
    try:
        treffer = ad.suchen(PROBE)
    except (ad.AdressFehler, SystemExit) as e:
        fehlt("Adresse auflösen", str(e))
        treffer = None
    if treffer:
        dx = abs(treffer["punkt"][0] - PUNKT_SOLL[0])
        dy = abs(treffer["punkt"][1] - PUNKT_SOLL[1])
        if dx < 0.5 and dy < 0.5:
            ok("Punkt stimmt mit dem Sollwert",
               f"{treffer['punkt'][0]:.3f} / {treffer['punkt'][1]:.3f}")
        else:
            fehlt("Punkt weicht ab",
                  f"{treffer['punkt'][0]:.3f} / {treffer['punkt'][1]:.3f} statt "
                  f"{PUNKT_SOLL[0]} / {PUNKT_SOLL[1]} — Abweichung {dx:.2f} / {dy:.2f} m.\n"
                  f"          Entweder liefert der Dienst ein anderes CRS, oder die "
                  f"Gebäudereferenz wurde fortgeschrieben.")
        ok("amtliche Schreibweise gelesen",
           f"{treffer['strasse']} {treffer['hausnummer']}, {treffer['gemeinde']} "
           f"(Qualität {treffer['qualitaet']}, Stand {treffer['stand']})")

    # 2 ------------------------------------------- Liegenschaftskataster ---
    print("\n2 · Liegenschaftskataster (ogc-api.nrw.de/lika)")
    flurstueck = None
    if not treffer:
        print("  ...   übersprungen — ohne Punkt aus Schritt 1 gibt es nichts abzufragen")
    else:
        try:
            flurstueck = ad.flurstueck_zu_punkt(treffer["punkt"], 25.0)
        except (ad.AdressFehler, SystemExit) as e:
            fehlt("Flurstück zum Punkt", str(e))
    if flurstueck:
        ok("genau ein Flurstück enthält den Punkt",
           f"{flurstueck['kennung']}, Gemarkung {flurstueck['gemarkung']} "
           f"{flurstueck['gemarkungsschluessel']}, Flur {flurstueck['flur']}")
        if flurstueck["flaeche_amtlich_m2"]:
            ok("amtliche Fläche geliefert",
               f"{flurstueck['flaeche_amtlich_m2']} m2 — Lage: "
               f"{flurstueck['lagebezeichnung']}")
        else:
            fehlt("amtliche Fläche fehlt",
                  "Das Feld 'flaeche' kam nicht mit. Ohne es bleibt die Fläche "
                  "eine aus der Geometrie gerechnete Zahl.")
        if PROBE.split(",")[0] in (flurstueck["lagebezeichnung"] or ""):
            ok("Lagebezeichnung nennt die gesuchte Adresse")
        else:
            print(f"  hinw  Lagebezeichnung nennt die Adresse nicht wörtlich "
                  f"({flurstueck['lagebezeichnung']}) — das ist zulässig, "
                  f"Adresspunkt und Flurstück sind zwei Dinge.")

    # 2b ------------------------------- Flurstück als Eingabe (#103) ----
    # Gegenprobe auf einem anderen Weg (Leitlinie B7): dasselbe Flurstück,
    # einmal über den Adresspunkt, einmal über Gemarkung, Flur und Nummer.
    print("\n2b · Flurstück als Eingabe (#103) — derselbe Fund auf dem anderen Weg")
    if not flurstueck:
        print("  ...   übersprungen — ohne Flurstück aus Schritt 2 keine Gegenprobe")
    else:
        flur_kurz = str(int(flurstueck["flur"]))          # "030" -> "30": die Auffüllung prüfen
        text = (f"Gemarkung {flurstueck['gemarkungsschluessel']}, Flur {flur_kurz}, "
                f"Flurstück {flurstueck['kennung']}")
        try:
            zweit = ad.flurstueck_suchen(ad.flurstueck_lesen(text))
            if zweit["objektkennung"] == flurstueck["objektkennung"]:
                ok("über Gemarkung, Flur und Nummer dasselbe Flurstück", text)
            else:
                fehlt("anderes Flurstück", f"{zweit['objektkennung']} statt "
                                           f"{flurstueck['objektkennung']}")
        except (ad.AdressFehler, SystemExit) as e:
            fehlt("Flurstück über Gemarkung, Flur und Nummer", str(e))
        zaehler = str(flurstueck["kennung"]).split("/")[0]
        if "/" in str(flurstueck["kennung"]):
            try:
                ad.flurstueck_suchen(ad.flurstueck_lesen(
                    f"Gemarkung {flurstueck['gemarkungsschluessel']}, Flur {flur_kurz}, "
                    f"Flurstück {zaehler}"))
                fehlt("ohne Nenner", "der Dienst lieferte ein Flurstück ohne Nenner — "
                                     "erwartet war die Rückfrage")
            except ad.AdressFehler as e:
                if str(flurstueck["kennung"]) in str(e):
                    ok("ohne Nenner: Rückfrage nennt das Flurstück mit Nenner",
                       str(e).split(". ")[0][:90])
                else:
                    fehlt("ohne Nenner", str(e)[:120])

    # 3 ------------------------------------------------------- ALKIS-WFS ---
    print("\n3 · ALKIS vereinfacht (wfs.nrw.de) — Nachbarschaft für holen.py")
    if not treffer:
        print("  ...   übersprungen — ohne Punkt aus Schritt 1 gibt es nichts abzufragen")
    else:
        x, y = treffer["punkt"]
        try:
            sammlung = holen_modul.wfs_geojson(
                "flurstuecke", (x - 100, y - 100, x + 100, y + 100), nur_anzeigen=False)
            anzahl = len((sammlung or {}).get("features", []))
            if anzahl:
                ok("WFS antwortet mit Flurstücken", f"{anzahl} Objekte im 200-m-Quadrat")
            else:
                fehlt("WFS liefert keine Flurstücke",
                      "Die Antwort war leer. Mitten in Köln kann das nicht stimmen — "
                      "der Dienst ist umgebaut oder der Typname hat sich geändert.")
        except SystemExit as e:
            fehlt("ALKIS-WFS", str(e))

    # 4 ------------------------------------------------------ BORIS-Datei --
    print("\n4 · BORIS-Verzeichnis (opengeodata.nrw.de) — nur nachschlagen")
    try:
        eintrag = holen_modul.boris_datei()
        ok("Bodenrichtwert-Archiv im Verzeichnis",
           f"{eintrag['name']}, {eintrag['groesse'] / 1e6:.0f} MB, Stand {eintrag['stand']}")
        print(f"        Laden mit: python3 holen.py --flurstueck <datei> --boris")
    except SystemExit as e:
        fehlt("BORIS-Verzeichnis", str(e))

    # 5 ---------------------------------------------------------- WMS-T ----
    print("\n5 · BORIS-Kartendienst (wms.nrw.de) — der schnelle, nicht belegbare Weg")
    try:
        ebenen = brw.abfragbare_ebenen()
        ok("Dienst antwortet", f"{len(ebenen)} abfragbare Ebene(n)")
        for e in ebenen:
            print(f"        {e}" + ("   (nur Beschriftung — trägt keine Werte)"
                                    if e.endswith("_label") else ""))
        print(f"        Welche Ebene den Wert trägt, entscheidet nicht dieses Modul.")
        print(f"        Abfragen mit: python3 bodenrichtwert.py --wms "
              f"--punkt {PUNKT_SOLL[0]} {PUNKT_SOLL[1]} --ebene <name>")
    except SystemExit as e:
        fehlt("WMS-T BORIS", str(e))

    # 6 --------------------------------------------- Überschwemmungsgebiete --
    # Die eine Prüfung, die dieses Werkzeug wirklich braucht: sagen Datei und
    # Dienst dasselbe? Der Dateiweg ist der belegbare, der Dienst ist die
    # unabhängige Gegenstimme. Weichen sie ab, ist entweder der Leser falsch
    # oder der Bestand veraltet — und beides will man wissen, bevor jemand
    # eine Auskunft darauf stellt.
    print("\n6 · Überschwemmungsgebiete — Datei gegen Dienst")
    try:
        angeboten = uesg_modul.ebenen_des_dienstes()
        fehlende = [e["titel"] for e in uesg_modul.EBENEN
                    if e["titel"] not in angeboten]
        if fehlende:
            fehlt("Ebenen des Dienstes",
                  "nicht mehr unter diesem Titel: " + "; ".join(fehlende)
                  + "\n          Angeboten: " + ", ".join(sorted(angeboten)))
        else:
            ok("alle erwarteten Ebenen werden angeboten",
               f"{len(angeboten)} abfragbar")
        aus_dienst = uesg_modul.ergebnis(
            uesg_modul.aus_wms(PUNKT_IM_UESG), PUNKT_IM_UESG)
        if aus_dienst["bauverbot"]:
            ok("der Dienst meldet das Bauverbot",
               next(b.get("verordnung", "ohne Verordnung")
                    for b in aus_dienst["befunde"] if b["art"] == "rot"))
        else:
            fehlt("Bauverbot am Probepunkt",
                  "Der Dienst meldet an einem Punkt, der am 27.09.2026 im "
                  "festgesetzten Gebiet des Rheins lag, kein Verbot. "
                  "Entweder wurde die Festsetzung aufgehoben, oder die "
                  "Abfrage stimmt nicht mehr.")
        ordner = Path(__file__).resolve().parents[1] / "daten" / "uesg"
        if not ordner.exists() or not any(ordner.rglob("*.shp")):
            print("        Kein lokaler Bestand — der Vergleich mit den Dateien")
            print("        entfällt. Holen mit: python3 holen.py "
                  "--ueberschwemmungsgebiete")
        else:
            aus_datei = uesg_modul.ergebnis(
                uesg_modul.aus_ordner(ordner, PUNKT_IM_UESG), PUNKT_IM_UESG)
            paare = []
            for e in uesg_modul.EBENEN:
                if e.get("nur_dienst"):
                    continue
                d = any(b["ebene"] == e["schluessel"] for b in aus_dienst["befunde"])
                f = any(b["ebene"] == e["schluessel"] for b in aus_datei["befunde"])
                if d != f:
                    paare.append(f"{e['titel']}: Dienst {d}, Datei {f}")
            if paare:
                fehlt("Datei und Dienst sagen dasselbe", "; ".join(paare)
                      + "\n          Entweder liest das Werkzeug die Datei "
                        "falsch, oder der Bestand ist alt "
                        "(holen.py --ueberschwemmungsgebiete).")
            else:
                ok("Datei und Dienst sagen dasselbe",
                   f"{len(aus_datei['befunde'])} Befund(e) auf beiden Wegen")
    except SystemExit as e:
        fehlt("Überschwemmungsgebiete", str(e))

    # 7 ------------------------------------------- Wasserschutzgebiete --
    # Derselbe Vergleich wie bei den Überschwemmungsgebieten, und er ist
    # hier noch wichtiger: die erste Fassung ordnete Shapefiles über ihren
    # Dateinamen zu und meldete „kein Treffer", wo niemand nachgesehen hatte.
    # Ein Lauf, der Datei gegen Dienst hält, hätte das am ersten Tag gezeigt.
    print("\n7 · Wasserschutzgebiete — Datei gegen Dienst")
    print("    LIZENZ UNGEKLÄRT — dieser Bestand wird erprobt, nicht ausgeliefert.")
    try:
        aus_dienst = wsg_modul.ergebnis(
            wsg_modul.aus_wms(PUNKT_IM_WSG), PUNKT_IM_WSG)
        if aus_dienst["befunde"]:
            b = aus_dienst["befunde"][0]
            ok("der Dienst meldet das Gebiet",
               f"{b.get('gebiet') or '?'}, Zone {b.get('zone') or '?'}")
        else:
            fehlt("Treffer am Probepunkt",
                  "Der Dienst meldet an einem Punkt, der am 03.10.2026 in "
                  "Zone III B des Gebiets „Weiler\" lag, nichts. Entweder "
                  "wurde das Gebiet aufgehoben, oder die Abfrage stimmt "
                  "nicht mehr.")
        ordner = Path(__file__).resolve().parents[1] / "daten" / "wsg"
        if not ordner.exists() or not any(ordner.rglob("*.shp")):
            print("        Kein lokaler Bestand — der Vergleich mit den Dateien")
            print("        entfällt. Holen mit: python3 holen.py "
                  "--wasserschutzgebiete")
        else:
            aus_datei = wsg_modul.ergebnis(
                wsg_modul.aus_ordner(ordner, PUNKT_IM_WSG), PUNKT_IM_WSG)
            d_zonen = sorted(str(b.get("zone")) for b in aus_dienst["befunde"])
            f_zonen = sorted(str(b.get("zone")) for b in aus_datei["befunde"])
            if d_zonen != f_zonen:
                fehlt("Datei und Dienst sagen dasselbe",
                      f"Dienst meldet Zonen {d_zonen}, die Datei {f_zonen}."
                      "\n          Entweder liest das Werkzeug die Datei "
                      "falsch, oder der Bestand ist alt.")
            else:
                ok("Datei und Dienst sagen dasselbe",
                   f"Zonen {f_zonen} auf beiden Wegen")
    except SystemExit as e:
        fehlt("Wasserschutzgebiete", str(e))

    print("\n" + "=" * 66)
    if FEHLER:
        print(f"{len(FEHLER)} Dienst-Prüfung(en) gescheitert: " + ", ".join(FEHLER))
        print("Wenn alle scheitern, fehlt das Netz. Wenn einer scheitert, hat sich "
              "dieser Dienst geändert.")
        return 1
    print("Alle Dienste antworten wie erwartet.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
