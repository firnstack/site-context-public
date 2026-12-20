"""Das Netz der Bestands- und Nachbarkörper für die 3D-Seite (#202 G1, „ein Netz“).

Bis 21.11.2026 zeichnete die 3D-Seite Bestand und Nachbarn mit eigener Regel
im Browser (`traufeVon`, `schuerzenVon`): ein Prisma bis zur Traufe und von
jeder freien Dachkante eine Wand bis zur Traufe. Das war die alte Regel —
Wände an Gauben und Stufen, die es nicht gibt, und keine Wand bis zum
Dachrand in Rücksprüngen. Der Export rechnete seit G1 anders als das Bild.

Jetzt rechnet Python das Netz einmal, beim Bau der Seite, und die Seite
zeichnet nur noch:
- **Bestand** aus `bestand_export.netz_je_koerper` — dasselbe Netz wie OBJ,
  gbXML und Maßblatt, mit Heften (Chat 01: Bild und Export aus einer Quelle).
- **Nachbarn** aus `obj._gebaeude` — dasselbe Netz wie das Renderpaket. Ein
  Heften gibt es dort nicht, weil Nachbarn nicht exportiert werden.

Koordinaten wie im Netz: x Osten, y Norden, z über dem Bezugspunkt des
Grundstücks (nicht über dem eigenen Gelände des Körpers). Auf Zentimeter
gerundet; das Bild braucht nicht mehr, und die Seite wird kleiner.
Der Boden (SlabOnGrade) fehlt: ihn sieht niemand.

**Umgezogen am 20.12.2026** aus `stack-suite/kubatur/netz3d.py` (Roadmap C5, DR-Kandidat
Schnitt machbarkeit/energieberatung Abschnitt 4): machbarkeit und energieberatung brauchen
dieselben Netze für die 3D-Seite, und kein Dienst soll aus dem anderen importieren. Inhalt unverändert.
Lizenz jetzt Apache-2.0 wie das ganze Repo; vorher EUPL-1.2, vom Rechteinhaber für den Umzug
umlizenziert (wie `graphpost.py` und `pv_kern.solarpflicht` am 19.12.2026).
"""
from __future__ import annotations

from sitecontext import bestand_export as BX
from sitecontext import obj as OBJ

FORMAT = "firn-netz-3d"
VERSION = "0.1"


def _r(poly) -> list:
    return [[round(p[0], 2), round(p[1], 2), round(p[2], 2)] for p in poly]


def _bestand(kontext: dict) -> dict:
    liste = BX.koerper(kontext)
    _, je = BX.netz_je_koerper(kontext, liste)
    raus = {}
    for g, flaechen in zip(liste, je):
        raus[g["id"]] = {
            "waende": [_r(f["poly"]) for f in flaechen if f["art"] == "ExteriorWall"],
            "daecher": [_r(f["poly"]) for f in flaechen if f["art"] == "Roof"],
        }
    return raus


def _nachbarn(kontext: dict) -> dict:
    null = kontext["bezugspunkt"]["gelaende_m_nhn"]
    raus = {}
    for g in kontext.get("nachbarbebauung") or []:
        netz = OBJ.Netz()
        if not g.get("id") or not OBJ._gebaeude(netz, [g], null, "nachbarn", "nachbarn", "nachbardach"):
            continue
        fuss = (g.get("gelaende_m_nhn") or null) - null
        waende, daecher = [], []
        for ecken, _, material in netz.flaechen:
            poly = [netz.punkte[e - 1] for e in ecken]
            if material == "nachbardach":
                daecher.append(_r(poly))
            elif not all(abs(p[2] - fuss) < 1e-6 for p in poly):
                waende.append(_r(poly))
        raus[g["id"]] = {"waende": waende, "daecher": daecher}
    return raus


def nicht_gezeichnet(kontext: dict, netz: dict) -> list[dict]:
    """Gebäude mit Umriss, die die 3D-Seite nicht als Körper zeichnet.

    Chat 01, 21.11.2026 (sechstes Blatt § 5): Ein nicht gezeichneter Nachbar
    verschattet und verdeckt nichts, der Entwurf wirkt freier — die Seite
    sagt die Zahl, statt dass er still fehlt. Bestand nur aus LoD2 (ein
    ALKIS-Umriss ohne Körper wird flach gezeichnet und steht im Maßblatt
    unter „Ohne Körper“).
    """
    raus = []
    for art, liste in (("nachbarn", kontext.get("nachbarbebauung") or []),
                       ("bestand", [g for g in ((kontext.get("bestand") or {}).get("gebaeude") or [])
                                    if g.get("quelle") == "lod2"])):
        for g in liste:
            if not g.get("ring_lokal") or (netz[art].get(g.get("id")) or {}).get("waende"):
                continue
            grund = "ohne Höhe" if not g.get("hoehe_m") else "ohne Netz"
            raus.append({"art": art, "id": g.get("id"), "grund": grund})
    return raus


def wand_unter_dach(kontext: dict) -> list[str]:
    """Körper, deren Dach mehr als HOEHE_NAHE über der Gebäudehöhe liegt.

    Dort endet die Wand bei der gemessenen Höhe, und im Bild schwebt das Dach
    (Chat 01, 22.11.2026, siebtes Blatt § 6: nicht im Bild schließen, sondern
    in der Legende sagen; #205). Bestand wie im Export (`wandoberkante`),
    Nachbarn mit derselben Grenze.
    """
    raus = [g["id"] for g in BX.koerper(kontext) if g["_oberkante"].get("zu_hoch")]
    for g in kontext.get("nachbarbebauung") or []:
        dach = g.get("dachflaechen_lokal") or []
        if g.get("id") and g.get("hoehe_m") and dach:
            if max(q[2] for f in dach for q in f) - float(g["hoehe_m"]) > BX.HOEHE_NAHE:
                raus.append(g["id"])
    return raus


def fuer_3d(kontext: dict) -> dict:
    """Je Körperkennung seine Wände und Dächer, getrennt nach Bestand und Nachbarn."""
    netz = {"bestand": _bestand(kontext), "nachbarn": _nachbarn(kontext)}
    return {"format": FORMAT, "version": VERSION, **netz,
            "nicht_gezeichnet": nicht_gezeichnet(kontext, netz),
            "wand_unter_dach": wand_unter_dach(kontext)}
