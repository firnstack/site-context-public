"""Ein Dienst des Landes ist nicht erreichbar — eindeutig, nicht als Befund (#201).

Am 16.11.2026 gegen 11 UTC antwortete ogc-api.nrw.de mit „HTTP 502 Proxy
Error“. Die Abbruchseite sagte daraufhin „Ohne Flurstück gibt es keine
Auskunft.“ und darunter die technische Zeile — das klang nach einem Fehler des
Nutzers. Ein Schritt, der den Dienst nicht erreicht, endet deshalb mit einem
eigenen Rückgabewert; die Kette setzt dann einen festen Satz (kurztexte).

Nur bei eindeutigem Netz- oder Serverfehler: HTTP 5xx, kein Zugriff,
Zeitüberschreitung. Ein 4xx, eine leere Antwort oder „nicht gefunden“ ist eine
Antwort des Dienstes und behält ihren Text.
"""
from __future__ import annotations

import sys

# sysexits.h: EX_TEMPFAIL — „vorübergehend, später noch einmal“.
NICHT_ERREICHBAR = 75


def ist_serverfehler(http_code: int) -> bool:
    """HTTP 5xx: der Dienst ist gestört, nicht die Anfrage."""
    return 500 <= int(http_code) <= 599


class NichtErreichbar(SystemExit):
    """Endet mit NICHT_ERREICHBAR, trägt aber die Meldung als Text weiter.

    `SystemExit(75)` allein hieße als Text nur „75“; wer die Ausnahme im
    selben Prozess fängt (site-context pruefe.py), liest den Satz.
    """

    def __init__(self, meldung: str):
        super().__init__(NICHT_ERREICHBAR)
        self.meldung = meldung

    def __str__(self) -> str:
        return self.meldung


def nicht_erreichbar(meldung: str) -> None:
    """Die technische Meldung nach stderr, dann Ende mit NICHT_ERREICHBAR.

    Die Meldung trägt keine URL: die Abfrage der Adresssuche enthält die
    Anschrift, und stderr landet im Fehlerprotokoll (Nr. 22).
    """
    print(meldung, file=sys.stderr, flush=True)
    raise NichtErreichbar(meldung)
