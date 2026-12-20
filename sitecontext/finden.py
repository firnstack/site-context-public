"""Grundstück finden aus dem, was man in der Hand hat — auch ungenau.

`adresse.py` verlangt eine genaue Form: „Straße Hausnummer, Ort“ oder
„Gemarkung X, Flur N, Flurstück Z/N“. In der Praxis kommt etwas anderes an
(Andreas, 19.12.2026): eine Mail mit „Flurstücke 412 & 415 in der Flur 7“ (erfunden),
dazu Straße und Ort, aber keine Gemarkung und keine Hausnummer. Oder die
Gemarkung ist vertippt, oder statt der Gemarkung steht der Gemeindename da.

Dieses Modul liest solchen Freitext und sucht damit im Kataster. Es fragt
dieselben Dienste wie `adresse.py` und baut kein eigenes Ergebnisformat: am
Ende steht `adresse.geojson(...)`, genau wie bisher.

**Was es tut**

* Schlüsselwörter werden auch vertippt erkannt („Flurstük“, „Gemakung“,
  „Flst.“, „Gmk.“), Zahlenlisten als mehrere Flurstücke („412 & 415“,
  „12, 13 und 14/2“), ein 20-stelliges Flurstückskennzeichen ebenso.
* Fehlt die Gemarkung, wird über Ort und Lage gesucht: Flur und Nummer im
  Kataster, eingegrenzt auf die Gemeinde, und die Lagebezeichnung des
  Flurstücks gegen die angegebene Straße gehalten.
* Ist ein Name vertippt, wird mit gleichem Anfangsbuchstaben breiter gesucht
  und die Namen nach Ähnlichkeit geordnet (`difflib`, Standardbibliothek).

**Was es weiter nicht tut: raten.** Übernommen wird ein Flurstück nur, wenn
es nach der Eingabe genau eins gibt, oder wenn ein Kandidat klar vor allen
anderen liegt (Ähnlichkeit mindestens `KLAR`, Abstand mindestens `ABSTAND`).
Dann steht im Ergebnis unter `suche`, wie die Eingabe gelesen wurde, wie
`ortsangabe_gelesen` in `adresse.suchen`. Sonst gibt es eine Auswahl
(`AdressFehler.kandidaten`), jede davon führt über diese Funktion genau zu
einem Flurstück.

Adressen mit Tippfehlern werden nie still korrigiert, nur vorgeschlagen:
Zwei Straßen einer Gemeinde können sich im Namen so nahe sein wie ein
Tippfehler, und die Hausnummer gibt es in beiden.
"""
from __future__ import annotations

import difflib
import re

from . import adresse as AD
from .adresse import AdressFehler
from .netzfehler import NichtErreichbar

KLAR = 0.85        # so ähnlich muss ein vertippter Name mindestens sein, um übernommen zu werden
ABSTAND = 0.10     # so weit muss er vor dem nächsten liegen
AEHNLICH = 0.75    # ab hier wird ein Name als Vorschlag gezeigt
GRENZE = 200       # Treffer je Abfrage beim breiten Suchen

FLURSTUECK, FLUR, GEMARKUNG, ORT, NR = "⟦FLST⟧", "⟦FLUR⟧", "⟦GEMK⟧", "⟦ORT⟧", "⟦NR⟧"

# Schreibweisen, die genau so vorkommen (nach `_einfach`).
_WOERTER = {
    GEMARKUNG: {"gemarkung", "gemarkg", "gemark", "gmk", "gmkg", "gemkg", "gem", "gemarkungen"},
    FLURSTUECK: {"flurstueck", "flurstuecke", "flurstuecks", "flurstueckes", "flst", "flstk",
                 "flstck", "flstnr", "fst", "flurst", "flurstnr", "flurstuecksnummer",
                 "flurstuecksnummern", "flurstuecksnr", "parzelle", "parzellen"},
    FLUR: {"flur", "fl"},
    ORT: {"gemeinde", "stadt", "ort"},
    NR: {"nr", "nrn", "nummer", "nummern", "no"},
}
# Gegen diese wird ein unbekanntes Wort auf Tippfehler geprüft.
_UNSCHARF = {GEMARKUNG: ["gemarkung"],
             FLURSTUECK: ["flurstueck", "flurstuecke", "flurstuecksnummer"]}

_ZAHL = r"\d{1,5}(?:\s*/\s*\d{1,4})?"
_LISTE = re.compile(
    rf"(?P<erste>{_ZAHL})(?P<rest>(?:\s*(?:,|;|&|\+|\bund\b|\bu\.?|\bsowie\b)\s*{_ZAHL})*)")
_KENNZEICHEN = re.compile(r"(?<!\d)(05\d{4})[\s-]?(\d{3})[\s-]?(\d{5})(?:[\s/-]?(\d{4}))?(?:[\s_-]?(?:__|\d{2}))?(?!\d)")
_PLZ_ORT = re.compile(r"(?<![\d/])(?P<plz>\d{5})\s+(?P<ort>[^\W\d_][\w\-. ]*?)\s*(?=[,;()]|⟦|$)")


def _einfach(s: str) -> str:
    """Für Vergleiche: klein, Umlaute ausgeschrieben, nur Buchstaben und Ziffern."""
    s = (s or "").lower()
    for a, b in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss")):
        s = s.replace(a, b)
    return re.sub(r"[^a-z0-9]", "", s)


def aehnlich(a: str | None, b: str | None) -> float:
    """Ähnlichkeit zweier Namen, 0 bis 1. „Straße“/„Str.“ gelten gleich."""
    x, y = _einfach(a or ""), _einfach(b or "")
    x, y = (re.sub(r"(strasse|str)$", "str", v) for v in (x, y))
    if not x or not y:
        return 0.0
    if x == y:
        return 1.0
    return difflib.SequenceMatcher(None, x, y).ratio()


def _wort_lesen(wort: str, mit_flur_unscharf: bool) -> str | None:
    e = _einfach(wort)
    for marke, menge in _WOERTER.items():
        if e in menge:
            return marke
    if len(e) >= 6:
        for marke, ziele in _UNSCHARF.items():
            if difflib.get_close_matches(e, ziele, n=1, cutoff=0.8):
                return marke
    if mit_flur_unscharf and len(e) == 4 and difflib.SequenceMatcher(None, e, "flur").ratio() >= 0.75:
        return FLUR
    return None


def _marken_setzen(text: str) -> str:
    """Schlüsselwörter durch Marken ersetzen, Tippfehler eingeschlossen.

    „Flur“ wird nur dann unscharf erkannt („Fulr“), wenn die Eingabe auch ein
    Flurstück nennt: sonst würde aus der Straße „Fuhr 5“ eine Flur 5.
    """
    def ersetzen(t: str, flur_unscharf: bool) -> str:
        def eins(m):
            marke = _wort_lesen(m.group(0), flur_unscharf)
            return f" {marke} " if marke else m.group(0)
        return re.sub(r"[^\W\d_]+\.?", eins, t)

    erst = ersetzen(text, False)
    return ersetzen(text, True) if FLURSTUECK in erst else erst


def _nummern(liste: str) -> list[tuple[str, str | None]]:
    raus = []
    for z in re.findall(_ZAHL, liste):
        raus.append(AD.nummer_zerlegen(re.sub(r"\s", "", z)))
    return raus


_FUELL = re.compile(r"(?i)^(?:(?:das|die|der|im|in|bei|grundstücke?|grundstuecke?|lage|adresse|"
                    r"straße|strasse|befindet|sich|liegt|ist|gelegen|nähe|naehe)\b[\s:]*)+")


def lesen(text: str) -> dict:
    """Freitext in seine Teile: Gemarkung, Flur, Flurstücke, PLZ, Ort, Straße, Hausnummer.

    Nichts davon ist Pflicht; was fehlt, bleibt None. `unklar` sammelt Reste,
    die sich keinem Teil zuordnen ließen — die Oberfläche kann sie zeigen.
    """
    roh = " ".join((text or "").split())
    g = {"gemarkung": None, "flur": None, "nummern": [], "plz": None, "ort": None,
         "strasse": None, "hausnummer": None, "zusatz": None, "unklar": [], "eingabe": roh}

    rest = roh
    m = _KENNZEICHEN.search(rest)
    if m:
        schl, flur, zae, nen = m.groups()
        g["gemarkung"], g["flur"] = schl, flur
        g["nummern"].append((str(int(zae)), str(int(nen)) if nen and int(nen) else None))
        rest = rest[:m.start()] + " , " + rest[m.end():]

    rest = _marken_setzen(rest)

    m = re.search(rf"{re.escape(FLURSTUECK)}\s*(?:{re.escape(NR)})?\s*[:.]?\s*{_LISTE.pattern}", rest)
    if m:
        liste = m.group("erste") + (m.group("rest") or "")
        # Eine Postleitzahl mit Ort dahinter ist keine Flurstücksnummer.
        plz = re.search(r"(?:,|;)\s*\d{5}\s*$", liste) and re.match(r"\s+[^\W\d_]", rest[m.end():])
        if plz:
            liste = re.sub(r"\s*(?:,|;)\s*\d{5}\s*$", "", liste)
        g["nummern"] += _nummern(liste)
        ende = m.start("erste") + len(liste)
        rest = rest[:m.start()] + " , " + rest[ende:]

    m = re.search(rf"{re.escape(FLUR)}\s*(?:{re.escape(NR)})?\s*[:.]?\s*(\d{{1,3}})(?!\d)", rest)
    if m:
        if not g["flur"]:
            g["flur"] = m.group(1).zfill(3)
        rest = rest[:m.start()] + " , " + rest[m.end():]

    m = re.search(rf"{re.escape(GEMARKUNG)}\s*[:.]?\s*(\d{{6}}(?!\d)|[^\W\d_][^,;()⟦]*?)\s*(?=[,;()]|⟦|\d{{5}}|$)",
                  rest)
    if m:
        if not g["gemarkung"]:
            g["gemarkung"] = m.group(1).strip(" .-")
        rest = rest[:m.start()] + " , " + rest[m.end():]

    m = _PLZ_ORT.search(rest)
    if m:
        g["plz"], g["ort"] = m.group("plz"), m.group("ort").strip(" .-")
        rest = rest[:m.start()] + " , " + rest[m.end():]

    m = re.search(rf"{re.escape(ORT)}\s*[:.]?\s*([^\W\d_][^,;()⟦]*?)\s*(?=[,;()]|⟦|$)", rest)
    if m:
        g["ort"] = g["ort"] or m.group(1).strip(" .-")
        rest = rest[:m.start()] + " , " + rest[m.end():]

    for marke in (FLURSTUECK, FLUR, GEMARKUNG, ORT, NR):
        rest = rest.replace(marke, " , ")
    teile = []
    for t in re.split(r"[,;()]|\s+in\s+", rest):
        t = _FUELL.sub("", t.strip(" .-:")).strip(" .-:")
        if re.search(r"[^\W\d_]{2}", t):
            teile.append(t)
        elif t:
            g["unklar"].append(t)

    for t in list(teile):
        # „Musterweg 5“ oder, ohne Komma, „Musterweg 5 Musterstadt“
        ma = re.match(r"^(?P<str>.+?)\s+(?P<hnr>\d{1,4})\s*(?P<adz>[A-Za-z](?![A-Za-z]))?"
                      r"(?:\s+(?P<ort>[^\W\d_]{2}.*))?$", t)
        if ma and not g["strasse"]:
            g["strasse"], g["hausnummer"] = ma.group("str").strip(), ma.group("hnr")
            g["zusatz"] = ma.group("adz")
            if ma.group("ort") and not g["ort"]:
                g["ort"] = ma.group("ort").strip()
            teile.remove(t)
    if g["nummern"] and len(teile) == 1 and not (g["ort"] or g["gemarkung"]):
        g["ort"] = teile.pop()   # „Musterstadt, Flur 3, Flurstück 120“: der Name ist der Ort
    if teile and not g["ort"] and (g["strasse"] or len(teile) > 1):
        g["ort"] = teile.pop()
    if teile and not g["strasse"]:
        g["strasse"] = teile.pop(0)
    if teile and not g["ort"] and not g["nummern"]:
        g["ort"] = teile.pop()
    g["unklar"] += teile
    return g


# ------------------------------------------------------------ Kataster ---

def _abfragen(filter_text: str, grenze: int = GRENZE) -> tuple[list[dict], int]:
    url = AD.abfrage_url(filter_text, grenze, AD.LIKA)
    sammlung = AD._json(AD._holen(url), "Das Liegenschaftskataster")
    treffer = sammlung.get("features") or []
    return ([AD._flurstueck_eintrag(f, url) for f in treffer],
            int(sammlung.get("numberMatched", len(treffer)) or 0))


def _anfaenge(name: str) -> list[str]:
    """Anfangsbuchstabe, so wie er im Kataster stehen kann (Ue → Ü)."""
    n = name.strip()
    if not n:
        return []
    a = n[0].upper()
    raus = [a]
    if a in "AOU" and len(n) > 1 and n[1].lower() == "e":
        raus.append({"A": "Ä", "O": "Ö", "U": "Ü"}[a])
    if a in "ÄÖÜ":
        raus.append({"Ä": "A", "Ö": "O", "Ü": "U"}[a])
    return raus


def _raum_filter(namen: list[str], breit: bool) -> str | None:
    """Gemarkung oder Gemeinde: genau beginnend mit dem Namen, oder breit mit dem Anfangsbuchstaben."""
    teile = []
    for n in namen:
        if n.isdigit() and len(n) == 6:
            teile.append(f"gemaschl = {AD._cql_text(n)}")
            continue
        muster = [p + "%" for p in _anfaenge(n)] if breit else [n[:1].upper() + n[1:] + "%"]
        for mu in muster:
            teile += [f"gemarkung LIKE {AD._cql_text(mu)}", f"gemeinde LIKE {AD._cql_text(mu)}"]
    return "(" + " OR ".join(teile) + ")" if teile else None


def _nummer_filter(flur: str | None, zaehler: str, nenner: str | None) -> str:
    teile = [AD._flur_filter(flur)] if flur else []
    teile.append(f"flstnrzae = {AD._cql_text(zaehler)}")
    if nenner:
        teile.append(f"flstnrnen = {AD._cql_text(nenner)}")
    return " AND ".join(teile)


def _passt_nenner(e: dict, nenner: str | None) -> bool:
    k = str(e.get("kennung") or "")
    return ("/" not in k) if nenner is None else k.endswith("/" + nenner)


def _gruppen(g: dict, breit: bool) -> tuple[dict, bool]:
    """Je Gemarkung und Flur die Einträge zu allen genannten Nummern.

    Rückgabe: {(Gemarkungsschlüssel, Flur): {Nummer: [Einträge]}} und ob eine
    Abfrage an die Grenze stieß (dann ist die Liste nicht vollständig).
    """
    namen = [n for n in (g["gemarkung"], g["ort"]) if n]
    raum = _raum_filter(namen, breit)
    gruppen: dict = {}
    voll = False
    for zaehler, nenner in g["nummern"]:
        f = _nummer_filter(g["flur"], zaehler, nenner)
        eintraege, anzahl = _abfragen(f + (" AND " + raum if raum else ""))
        voll = voll or anzahl > len(eintraege)
        for e in eintraege:
            schl = (e.get("gemarkungsschluessel"), str(e.get("flur")))
            gruppen.setdefault(schl, {}).setdefault((zaehler, nenner), []).append(e)
    return gruppen, voll


def _wahl(eintraege: list[dict], nenner: str | None) -> list[dict]:
    """Ohne Nenner ist das Flurstück ohne Nenner gemeint, wenn es eins gibt."""
    genau = [e for e in eintraege if _passt_nenner(e, nenner)]
    return genau or eintraege


def _bewerten(g: dict, teile: list[dict]) -> tuple[float, list[str]]:
    """Wie gut passt eine Gemarkung zur Eingabe — und warum."""
    e = teile[0]
    werte, gruende = [], []
    for was, name in (("Gemarkung", g["gemarkung"]), ("Ort", g["ort"])):
        if not name or (name.isdigit() and len(name) == 6):
            continue
        s_gemk, s_gmd = aehnlich(name, e.get("gemarkung")), aehnlich(name, e.get("gemeinde"))
        s = max(s_gemk, s_gmd)
        werte.append(s)
        if s < 1.0:
            treffer = e.get("gemarkung") if s_gemk >= s_gmd else e.get("gemeinde")
            gruende.append(f"{was} {name!r} als {treffer!r} gelesen")
        elif was == "Gemarkung" and s_gemk < 1.0:
            gruende.append(f"{name!r} ist die Gemeinde; die Gemarkung heißt {e.get('gemarkung')!r}")
    wert = sum(werte) / len(werte) if werte else 1.0
    if g["strasse"]:
        lage = " ".join(str(t.get("lagebezeichnung") or "") for t in teile)
        if _einfach(g["strasse"]) and _einfach(re.sub(r"(?i)(stra(ß|ss)e|str\.?)$", "", g["strasse"])) in _einfach(lage):
            wert += 0.1
            gruende.append(f"Lage {g['strasse']!r} passt")
    return wert, gruende


def _kandidat(gemaschl: str, flur: str, teile: list[dict]) -> dict:
    e = teile[0]
    nummern = ", ".join(str(t.get("kennung")) for t in teile)
    return {"beschriftung": (f"Gemarkung {e.get('gemarkung')} ({gemaschl}), Flur {flur}, "
                             f"Flurstück {nummern} — {e.get('gemeinde')}"
                             + (f", Lage {e.get('lagebezeichnung')}" if e.get("lagebezeichnung") else "")),
            "eingabe": f"Gemarkung {gemaschl}, Flur {flur}, Flurstück {nummern}"}


def _beschreiben(g: dict) -> str:
    teile = []
    if g["gemarkung"]:
        teile.append(f"Gemarkung {g['gemarkung']}")
    if g["ort"]:
        teile.append(f"Ort {g['ort']}")
    if g["strasse"]:
        teile.append(f"Lage {g['strasse']}")
    if g["flur"]:
        teile.append(f"Flur {g['flur']}")
    teile.append("Flurstück " + ", ".join(z + ("/" + n if n else "") for z, n in g["nummern"]))
    return ", ".join(teile)


def flurstuecke_suchen(g: dict) -> tuple[list[dict], str]:
    """Die Flurstücke zu einer gelesenen Eingabe — oder die Auswahl als AdressFehler."""
    if not g["nummern"]:
        raise AdressFehler("Keine Flurstücksnummer gelesen.")
    if not (g["gemarkung"] or g["ort"] or g["flur"]):
        raise AdressFehler(
            "Zur Flurstücksnummer fehlt, wo sie liegt: bitte Flur und Gemeinde oder Gemarkung "
            "dazuschreiben, etwa „Musterstadt, Flur 3, Flurstück 120“.")
    angabe = _beschreiben(g)
    namen = [n for n in (g["gemarkung"], g["ort"]) if n]
    gruppen, voll = _gruppen(g, breit=False)
    vollstaendig = {k: v for k, v in gruppen.items() if len(v) == len(g["nummern"])}
    if not vollstaendig and namen:
        gruppen, voll = _gruppen(g, breit=True)
        vollstaendig = {k: v for k, v in gruppen.items() if len(v) == len(g["nummern"])}

    bewertet = []
    for (schl, flur), je in vollstaendig.items():
        teile = [_wahl(je[n], n[1])[0] for n in g["nummern"]]
        wert, gruende = _bewerten(g, teile)
        if namen and wert < AEHNLICH:
            continue
        bewertet.append((wert, schl, flur, teile, gruende))
    bewertet.sort(key=lambda b: (-b[0], str(b[1])))

    if not bewertet:
        teil = [k for k, v in gruppen.items() if v]
        raise AdressFehler(
            f"{angabe}: {AD.NICHT_GEFUNDEN}"
            + (" Einzelne der Nummern gibt es dort, aber nicht alle in derselben Flur."
               if teil and len(g["nummern"]) > 1 else "")
            + " " + AD.NICHT_GEFUNDEN_RAT)

    erster = bewertet[0]
    zweiter = bewertet[1][0] if len(bewertet) > 1 else None
    eindeutig = zweiter is None and (namen or not voll)
    klar = (zweiter is not None and erster[0] >= KLAR and erster[0] - zweiter >= ABSTAND)
    if eindeutig or klar:
        _, schl, flur, teile, gruende = erster
        if not namen:
            gruende = gruende + ["einziges Flurstück im Kataster zu Flur und Nummer"]
        # „12“ geschrieben, im Kataster gibt es nur „12/4“ (oder 12/4 und 12/5):
        # als Auswahl, wie in `adresse.flurstueck_suchen`, nicht still genommen.
        je = vollstaendig[(schl, flur)]
        for n in g["nummern"]:
            if not any(_passt_nenner(e, n[1]) for e in je[n]):
                andere = [t for t in g["nummern"] if t != n]
                fehler = AdressFehler(
                    f"{angabe}: Flurstück {n[0]} ohne Nenner habe ich dort nicht gefunden, mit "
                    f"Nenner: {', '.join(str(e.get('kennung')) for e in je[n])}. Bitte mit Nenner angeben.")
                fehler.kandidaten = [_kandidat(schl, flur, [e] + [_wahl(je[t], t[1])[0] for t in andere])
                                     for e in je[n][:12]]
                raise fehler
        return teile, "; ".join(gruende) or "Gemarkung, Flur und Nummer stimmen genau"

    fehler = AdressFehler(
        f"{angabe}: {len(bewertet)}{'+' if voll else ''} Möglichkeiten im Kataster. Bitte eine "
        f"auswählen" + ("" if namen else " oder Gemeinde bzw. Gemarkung dazuschreiben") + ":\n  "
        + "\n  ".join(_kandidat(b[1], b[2], b[3])["beschriftung"] for b in bewertet[:12]))
    fehler.kandidaten = [_kandidat(b[1], b[2], b[3]) for b in bewertet[:12]]
    raise fehler


# ------------------------------------------------------------- Adressen ---

def adresse_vorschlagen(g: dict, ursache: AdressFehler) -> AdressFehler:
    """Zu einer Adresse, die nicht gefunden wurde, ähnliche amtliche vorschlagen.

    Gesucht wird mit gleicher Hausnummer und den ersten zwei Buchstaben der
    Straße; geordnet nach Ähnlichkeit von Straße und Ort. Übernommen wird
    nichts, die Auswahl trifft der Mensch.
    """
    if not (g["strasse"] and g["hausnummer"]) or len(_einfach(g["strasse"])) < 3:
        return ursache
    teile = [f"hnr = {AD._cql_text(g['hausnummer'])}",
             "(" + " OR ".join(f"str LIKE {AD._cql_text(a + g['strasse'].strip()[1:2] + '%')}"
                               for a in _anfaenge(g["strasse"])) + ")"]
    if g["ort"]:
        teile.append("(" + " OR ".join(f"gmd LIKE {AD._cql_text(a + '%')}"
                                       for a in _anfaenge(g["ort"])) + ")")
    try:
        treffer = AD.auswerten(AD._holen(AD.abfrage_url(" AND ".join(teile), GRENZE, AD.GEBREF)))
    except SystemExit:
        # Vorschläge sind eine Zugabe: Fällt der Dienst dabei aus, bleibt die
        # eigentliche Meldung stehen, statt von einem Netzfehler verdeckt zu werden.
        return ursache
    bewertet = []
    for t in treffer:
        if g["zusatz"] and (t.get("zusatz") or "").lower() != g["zusatz"].lower():
            continue
        s = aehnlich(g["strasse"], t["strasse"])
        if g["ort"]:
            s = (s + aehnlich(g["ort"], t["gemeinde"])) / 2
        if s >= AEHNLICH:
            bewertet.append((s, t))
    if not bewertet:
        return ursache
    bewertet.sort(key=lambda b: (-b[0], AD._beschriften(b[1])))
    gesehen, vorschlaege = set(), []
    for _, t in bewertet:
        eingabe = f"{t['strasse']} {t['hausnummer']}{t['zusatz'] or ''}, {t['gemeinde']}"
        if eingabe not in gesehen:
            gesehen.add(eingabe)
            vorschlaege.append({"beschriftung": AD._beschriften(t), "strasse": t["strasse"],
                                "hausnummer": t["hausnummer"], "zusatz": t["zusatz"],
                                "gemeinde": t["gemeinde"], "eingabe": eingabe})
    fehler = AdressFehler(f"{ursache}\n  Meinten Sie: "
                          + " · ".join(v["beschriftung"] for v in vorschlaege[:6]))
    fehler.kandidaten = vorschlaege[:12]
    return fehler


# ----------------------------------------------------------------- Ganz ---

def finden(eingabe: str, suchen=None, flurstueck_zu_punkt=None, flurstueck_suchen=None) -> dict:
    """Freitext → `grundstueck.geojson`, wie `adresse.py --output` es schreibt.

    Die genauen Formen gehen den bisherigen Weg (`adresse.flurstueck_lesen`,
    `adresse.suchen`), damit sich für sie nichts ändert. Erst wenn der nichts
    findet oder die Eingabe frei ist, liest und sucht dieses Modul. Die drei
    Abfragen lassen sich für Prüfläufe ersetzen, wie in `energieberatung`.
    """
    suchen = suchen or AD.suchen
    flurstueck_zu_punkt = flurstueck_zu_punkt or AD.flurstueck_zu_punkt
    flurstueck_suchen = flurstueck_suchen or AD.flurstueck_suchen
    text = " ".join((eingabe or "").split())
    if not text:
        raise AdressFehler("Bitte eine Adresse oder ein Flurstück angeben.")

    genau = AD.flurstueck_lesen(text)
    vorher = None
    if genau:
        try:
            return AD.geojson(None, flurstueck_suchen(genau), text)
        except AdressFehler as f:
            if getattr(f, "kandidaten", None) or (genau["gemarkung"].isdigit()):
                raise
            vorher = f   # Gemarkung vertippt oder Gemeinde statt Gemarkung: unten breiter.

    g = lesen(text)
    if g["nummern"]:
        try:
            teile, wie = flurstuecke_suchen(g)
        except AdressFehler as f:
            if vorher is not None and not getattr(f, "kandidaten", None):
                raise vorher from None
            raise
        except SystemExit as f:
            # Die breite Suche fragt mehr als die genaue (LIKE, OR). Lehnt der
            # Dienst das ab, gilt die Antwort der genauen Suche.
            if vorher is None or isinstance(f, NichtErreichbar):
                raise
            raise vorher from None
        e = AD.geojson(None, teile, text)
        e["suche"] = {"gelesen": {k: g[k] for k in ("gemarkung", "ort", "strasse", "flur")}
                      | {"nummern": [z + ("/" + n if n else "") for z, n in g["nummern"]]},
                      "auswahl": wie}
        if wie != "Gemarkung, Flur und Nummer stimmen genau":
            e["adresse"]["vorbehalt"] = f"{e['adresse']['vorbehalt']} Gelesen: {wie}."
        return e

    if g["strasse"] and not g["hausnummer"]:
        raise AdressFehler(
            f"„{g['strasse']}“ ohne Hausnummer: Damit lässt sich kein Flurstück wählen. "
            f"Steht im Lageplan oder in den Unterlagen eine Flur und eine Flurstücksnummer, "
            f"schreiben Sie sie dazu, etwa „{g['strasse']}, {g['ort'] or 'Ort'}, Flur 3, "
            f"Flurstück 120 und 121“.")
    # Ohne Komma („Musterweg 5 Musterstadt“) findet `adresse.zerlegen` den Ort
    # nicht; in die genaue Form gebracht, geht es den gewohnten Weg.
    genaue_form = (f"{g['strasse']} {g['hausnummer']}{g['zusatz'] or ''}"
                   + (f", {g['ort']}" if g["ort"] else "")) if g["hausnummer"] else text
    try:
        a = suchen(genaue_form if "," not in text else text)
    except AdressFehler as f:
        if getattr(f, "kandidaten", None):
            raise
        raise adresse_vorschlagen(g, f) from None
    return AD.geojson(a, flurstueck_zu_punkt(a["punkt"]), text)
