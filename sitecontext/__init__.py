"""site-context — amtliche Geobasisdaten als versionierte Kontextartefakte.

Beschaffung und Geometrie, getrennt von der Bewertung: dieses Paket liest
öffentliche Geobasisdaten (CityGML LoD2, DGM1, ALKIS) und legt sie als
gehashtes, reproduzierbares Kontextmodell ab. Was daraus planungsrechtlich
folgt, entscheidet es nicht — das ist bewusst der nächste Schritt und liegt in
einem anderen Repo (DR-0015 15.5: Kontext-Beschaffung ja, Regel-Auslegung nein).

Nur Standardbibliothek. Apache-2.0.
"""
from . import belege, geometrie  # noqa: F401

__version__ = "0.1.0"
