"""GeoPackage punktweise lesen — ohne GDAL, ohne Abhängigkeit.

Ein GeoPackage ist eine SQLite-Datei mit festgelegten Verwaltungstabellen. Das
ist ein Glücksfall: `sqlite3` liegt in der Standardbibliothek, und der
**Container** ist vollständig spezifiziert. Welche Tabellen es gibt, welche
Spalte die Geometrie führt und in welchem Koordinatenbezug sie liegt, steht in
`gpkg_contents` und `gpkg_geometry_columns` — das muss niemand raten.

Geraten werden muss nur, was in den Fachspalten steht. Deshalb dieselbe
Trennung wie bei Shapefile und Bodenrichtwert: diese Datei kennt das Format,
nicht die Bedeutung.

Zwei Dinge, die den Unterschied zwischen brauchbar und unbrauchbar ausmachen:

* **Der R-Baum.** Die Bauleitpläne des Landes sind 196 MB gepackt. Ein voller
  Durchlauf je Abfrage wäre unbenutzbar. GeoPackage legt für Geometriespalten
  in der Regel einen R-Baum-Index als virtuelle Tabelle an; liegt er vor, ist
  die Vorauswahl eine Indexabfrage. Fehlt er, wird durchgesehen — langsam, aber
  richtig, und es steht im Ergebnis, welcher Weg genommen wurde.
* **Nur lesen.** Die Datei wird schreibgeschützt geöffnet (`mode=ro`). Ein
  amtlicher Datenbestand, den das eigene Werkzeug versehentlich verändert,
  wäre kein Datenbestand mehr.

Nur Standardbibliothek.
"""
from __future__ import annotations

import sqlite3
import struct
from pathlib import Path


class GeoPackageFehler(Exception):
    """Die Datei ist kein lesbares GeoPackage — oder nicht das erwartete."""


# ------------------------------------------------------------------- WKB ----

_FLAECHIG = {3: "Polygon", 6: "MultiPolygon"}


def _wkb_geometrie(daten: bytes, ab: int = 0) -> tuple[list[list[tuple[float, float]]], int]:
    """Ringe einer (Multi-)Polygongeometrie aus WKB. Liefert Ringe und Endposition.

    Andere Geometriearten (Punkt, Linie) liefern keine Ringe — das ist kein
    Fehler, sondern eine Auskunft: an einem Punkt-Layer gibt es keine Fläche,
    in der ein Punkt liegen könnte.
    """
    if len(daten) < ab + 5:
        raise GeoPackageFehler("WKB bricht vor dem Kopf ab")
    klein = daten[ab] == 1
    e = "<" if klein else ">"
    typ = struct.unpack_from(e + "I", daten, ab + 1)[0]
    ab += 5
    # ISO-Varianten (1000 Z, 2000 M, 3000 ZM) und EWKB-Flags abstreifen; die
    # Zusatzmasse interessieren hier nicht, die Stellenzahl je Punkt schon.
    hat_z = bool(typ & 0x80000000) or (typ % 1000) != typ and (typ // 1000) in (1, 3)
    hat_m = bool(typ & 0x40000000) or (typ // 1000) in (2, 3)
    if typ & 0x20000000:            # SRID eingebettet
        ab += 4
    grund = (typ & 0xFFFF) % 1000

    stellen = 2 + (1 if hat_z else 0) + (1 if hat_m else 0)

    def ring(pos: int) -> tuple[list[tuple[float, float]], int]:
        (n,) = struct.unpack_from(e + "I", daten, pos)
        pos += 4
        punkte = []
        for _ in range(n):
            x, y = struct.unpack_from(e + "2d", daten, pos)
            punkte.append((x, y))
            pos += 8 * stellen
        return punkte, pos

    if grund == 3:                                      # Polygon
        (anzahl,) = struct.unpack_from(e + "I", daten, ab)
        ab += 4
        ringe = []
        for _ in range(anzahl):
            r, ab = ring(ab)
            ringe.append(r)
        return ringe, ab
    if grund == 6:                                      # MultiPolygon
        (anzahl,) = struct.unpack_from(e + "I", daten, ab)
        ab += 4
        alle = []
        for _ in range(anzahl):
            teil, ab = _wkb_geometrie(daten, ab)
            alle.extend(teil)
        return alle, ab
    return [], ab


def ringe(blob: bytes) -> list[list[tuple[float, float]]]:
    """Ringe aus einem GeoPackage-Geometrieblob (GP-Kopf plus WKB)."""
    if not blob or len(blob) < 8 or blob[:2] != b"GP":
        raise GeoPackageFehler("kein GeoPackage-Geometrieblob (Kennung 'GP' fehlt)")
    flaggen = blob[3]
    e = "<" if flaggen & 0x01 else ">"
    leer = bool(flaggen & 0x10)
    umschlag = (flaggen >> 1) & 0x07
    laenge = {0: 0, 1: 32, 2: 48, 3: 48, 4: 64}.get(umschlag)
    if laenge is None:
        raise GeoPackageFehler(f"unbekannte Umschlagkennung {umschlag}")
    if leer:
        return []
    return _wkb_geometrie(blob, 8 + laenge)[0]


def umschlag(blob: bytes) -> tuple[float, float, float, float] | None:
    """Die im Blob mitgeführte Bounding Box, falls vorhanden."""
    if not blob or len(blob) < 8 or blob[:2] != b"GP":
        return None
    flaggen = blob[3]
    if (flaggen >> 1) & 0x07 == 0:
        return None
    e = "<" if flaggen & 0x01 else ">"
    minx, maxx, miny, maxy = struct.unpack_from(e + "4d", blob, 8)
    return (minx, miny, maxx, maxy)


# ------------------------------------------------------------- Verwaltung ---

def oeffnen(pfad: Path) -> sqlite3.Connection:
    """Schreibgeschützt und ohne Sperren öffnen.

    `immutable=1` ist mehr als `mode=ro`: SQLite verzichtet dann auf jede
    Sperrdatei und rührt den Bestand überhaupt nicht an. Für einen amtlichen
    Datensatz, der nur durch einen neuen Download ersetzt wird, ist das genau
    die richtige Zusage — und praktisch nötig, weil `mode=ro` allein auf
    manchen Dateisystemen am Sperrversuch scheitert (auf einem eingehängten
    Ordner nachgewiesen, 25.09.2026).

    Die Zusage gilt wörtlich: wird die Datei ersetzt, *während* eine Abfrage
    läuft, ist das Ergebnis undefiniert. Beim Aktualisieren gehört der Dienst
    deshalb angehalten, oder die neue Datei unter neuem Namen abgelegt und
    danach umgeschaltet.
    """
    pfad = Path(pfad)
    if not pfad.exists():
        raise GeoPackageFehler(f"{pfad.name} gibt es nicht.")
    v = sqlite3.connect(f"file:{pfad}?mode=ro&immutable=1", uri=True)
    v.row_factory = sqlite3.Row
    return v


def ebenen(verbindung: sqlite3.Connection) -> list[dict]:
    """Die Feature-Tabellen des GeoPackage, mit Geometriespalte und Bezug."""
    try:
        inhalt = verbindung.execute(
            "SELECT table_name, data_type, identifier, description, srs_id, "
            "min_x, min_y, max_x, max_y FROM gpkg_contents").fetchall()
    except sqlite3.DatabaseError as fehler:
        raise GeoPackageFehler(
            f"Keine Tabelle gpkg_contents — das ist kein GeoPackage ({fehler}).")
    spalten = {}
    try:
        for z in verbindung.execute(
                "SELECT table_name, column_name, geometry_type_name, srs_id "
                "FROM gpkg_geometry_columns"):
            spalten[z["table_name"]] = dict(z)
    except sqlite3.DatabaseError:
        pass
    raus = []
    for z in inhalt:
        if z["data_type"] != "features":
            continue
        g = spalten.get(z["table_name"], {})
        raus.append({
            "tabelle": z["table_name"], "bezeichnung": z["identifier"],
            "beschreibung": z["description"],
            "geometriespalte": g.get("column_name"),
            "geometrieart": g.get("geometry_type_name"),
            "srs_id": g.get("srs_id", z["srs_id"]),
            "umschlag": (z["min_x"], z["min_y"], z["max_x"], z["max_y"]),
        })
    return raus


def felder(verbindung: sqlite3.Connection, tabelle: str) -> list[str]:
    """Die Spalten einer Tabelle — für die Feldzuordnung und für --felder."""
    return [z["name"] for z in
            verbindung.execute(f'PRAGMA table_info("{tabelle}")')]


def _hat_rtree(verbindung: sqlite3.Connection, tabelle: str, geom: str) -> bool:
    name = f"rtree_{tabelle}_{geom}"
    z = verbindung.execute(
        "SELECT 1 FROM sqlite_master WHERE name = ?", (name,)).fetchone()
    return z is not None


def _einzige_flaechenebene(vorhandene: list[dict]) -> dict | None:
    """Die eine Ebene, die Flaechen in einem echten Koordinatensystem fuehrt.

    Eine Punktabfrage braucht Polygone. Ein amtliches GeoPackage fuehrt daneben
    regelmaessig Begleittabellen — das Bauleitplan-Paket etwa `PlanDokumente`
    und `PlanDokumente__ATTACH`, beide ohne Geometrieart und mit EPSG:99999,
    also ohne Bezugssystem. Gegen die kann man nicht abfragen, und dass sie
    dastehen, ist keine Frage an den Benutzer.

    Bleibt danach genau eine uebrig, wird sie genommen — und ihr Name steht im
    Ergebnis, damit die Wahl sichtbar bleibt. Bleiben mehrere, entscheidet
    weiterhin ein Mensch: zwei Flaechenebenen nebeneinander sind eine echte
    Frage, keine technische.

    Bis zum 26.09.2026 verlangte dieses Modul bei mehr als einer Ebene immer
    eine Auswahl. Schritt 3b der Kette uebergibt keine — er ist deshalb an der
    echten Datei jedes Mal gescheitert, waehrend die Regression gruen blieb:
    das Pruef-GeoPackage hatte genau eine Ebene.
    """
    if len(vorhandene) == 1:
        return vorhandene[0]
    flaechig = [e for e in vorhandene
                if "POLYGON" in str(e.get("geometrieart") or "").upper()
                and e.get("geometriespalte")
                and str(e.get("srs_id") or "") not in ("", "0", "99999")]
    return flaechig[0] if len(flaechig) == 1 else None


def punkt_abfragen(pfad: Path, punkt: tuple[float, float],
                   tabelle: str | None = None) -> dict:
    """Alle Flächen einer Ebene, in denen der Punkt liegt.

    Liefert die Treffer **und** wie gesucht wurde — ob über den R-Baum oder im
    vollen Durchlauf. Das gehört ins Ergebnis: es erklärt die Laufzeit und es
    sagt, ob der Datenbestand so indiziert ist, wie er sein sollte.
    """
    from .shapefile import im_polygon

    v = oeffnen(pfad)
    try:
        vorhandene = ebenen(v)
        if not vorhandene:
            raise GeoPackageFehler(f"{Path(pfad).name} führt keine Feature-Tabelle.")
        if tabelle is None:
            ebene = _einzige_flaechenebene(vorhandene)
            if ebene is None:
                namen = ", ".join(
                    f"{e['tabelle']} ({e.get('geometrieart') or '?'}, "
                    f"EPSG:{e.get('srs_id')})" for e in vorhandene)
                raise GeoPackageFehler(
                    f"{len(vorhandene)} Ebenen in {Path(pfad).name}: {namen}.\n"
                    f"  Keine davon ist eindeutig die Flächenebene. Mit --ebene "
                    f"auswählen — welche gemeint ist, entscheidet dann nicht "
                    f"dieses Werkzeug.")
        else:
            ebene = next((e for e in vorhandene if e["tabelle"] == tabelle), None)
            if ebene is None:
                raise GeoPackageFehler(
                    f"Ebene {tabelle!r} gibt es nicht. Vorhanden: "
                    + ", ".join(e["tabelle"] for e in vorhandene))
        geom = ebene["geometriespalte"]
        if not geom:
            raise GeoPackageFehler(
                f"Ebene {ebene['tabelle']!r} nennt keine Geometriespalte in "
                f"gpkg_geometry_columns.")

        x, y = punkt
        weg = "R-Baum"
        if _hat_rtree(v, ebene["tabelle"], geom):
            zeilen = v.execute(
                f'SELECT t.* FROM "{ebene["tabelle"]}" t '
                f'JOIN "rtree_{ebene["tabelle"]}_{geom}" r ON t.rowid = r.id '
                f'WHERE r.minx <= ? AND r.maxx >= ? AND r.miny <= ? AND r.maxy >= ?',
                (x, x, y, y)).fetchall()
        else:
            weg = "voller Durchlauf"
            zeilen = v.execute(f'SELECT * FROM "{ebene["tabelle"]}"').fetchall()

        treffer = []
        for z in zeilen:
            blob = z[geom]
            if not blob:
                continue
            box = umschlag(blob)
            if box and not (box[0] <= x <= box[2] and box[1] <= y <= box[3]):
                continue
            r = ringe(blob)
            if r and im_polygon((x, y), r):
                treffer.append({"attribute": {k: z[k] for k in z.keys() if k != geom},
                                "ringe": r})
        return {"ebene": ebene, "weg": weg, "geprueft": len(zeilen), "treffer": treffer}
    finally:
        v.close()
