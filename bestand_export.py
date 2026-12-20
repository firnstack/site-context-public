#!/usr/bin/env python3
"""CLI-Einstieg: python3 bestand_export.py … (= python3 -m sitecontext.bestand_export).

Übergang C5 (20.12.2026): Bis zum Umzug holte energieberatung das Modul als
`import bestand_export` aus stack-suite/kubatur. Liegt dieser Wurzelordner
vorne auf dem Pfad, fände derselbe Import diese Datei. Damit das nicht einen
halben Einstieg statt des Moduls liefert, steht hier beim Import das Modul selbst.
"""
import sys

from sitecontext import bestand_export as _modul

if __name__ == "__main__":
    sys.exit(_modul.main())
else:
    sys.modules[__name__] = _modul
