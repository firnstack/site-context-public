"""Belege: Prüfsummen und Lizenzangaben der Geobasisdaten.

Ein Kontextmodell ohne Prüfsumme ist eine Momentaufnahme ohne Beweiswert.
Diese beiden Zeilen sind der Grund, warum eine Studie später noch
nachvollziehbar ist — deshalb stehen sie sichtbar in einem eigenen Modul und
nicht als Hilfsfunktion irgendwo unten.
"""
from __future__ import annotations

import hashlib
from pathlib import Path

CRS_QUELLE = "EPSG:25832"          # ETRS89 / UTM Zone 32N, amtlich in NRW
LIZENZ = "dl-de/zero-2-0"          # Datenlizenz Deutschland Zero 2.0

# Der Ort jedes erfundenen Kontexts: Pruefbeispiel (kontext.py --beispiel)
# und Demo-Datensatz "Musterweg" (#134). Die Koordinate liegt auf einer
# Wasserflaeche (ALKIS: Flurstueck zu 98 % stehendes Gewaesser, geprueft am
# 26.10.2026), damit unter einem erfundenen Grundstueck kein reales liegt
# (DR-0027 Nachtrag 27.10.2026 Ziff. 1 und 2). Sie dient dem Sonnenstand und
# sonst nichts. Eine Stelle (Leitlinie B11): Das alte Beispiel lag bis zum
# 02.11.2026 auf einer runden Koordinate im Koelner Stadtgebiet (#141 j),
# weil es seinen Ort selbst festlegte.
ERFUNDENER_ORT = (435000.0, 5704300.0)


def sha256(pfad: Path) -> str:
    h = hashlib.sha256()
    with pfad.open("rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()




def erfunden(kontext: dict) -> str | None:
    """Ist das Kontextmodell erfunden? Dann die Warnung der Quelle, sonst None.

    Die eine Stelle fuer diese Frage (Leitlinie B11). Vorher stand
    `any(q["typ"] == "synthetisch" …)` in drei Modulen, und Lizenzzeile und
    Beipackzettel fragten gar nicht — ein erfundener Kontext hiess dort
    "gemessen" (Fund am Demo-Datensatz #134, 26.10.2026).
    """
    for q in kontext.get("quellen") or []:
        if q.get("typ") == "synthetisch":
            return q.get("warnung") or "ERFUNDENE DATEN"
    return None
