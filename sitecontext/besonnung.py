#!/usr/bin/env python3
"""Besonnungsdauer: wie lange steht die Sonne ueber dem Horizontprofil?

Gerechnet wird Geometrie — Sonnenstand aus Ort und Datum, verglichen mit dem
Horizontprofil aus `horizont.py`. Herauskommt eine Dauer in Stunden.

**Was hier bewusst NICHT passiert: der Vergleich mit einer Normschwelle.**

Der Grund ist ein Befund, der eine Ueberraschung war. Die bekannten
Anforderungen — vier Stunden zur Tag- und Nachtgleiche, eine Stunde am
17. Januar, Nachweisort Fenstermitte in Fassadenebene — stehen in
**DIN 5034-1:2011-07**. Die geltende Fassung **DIN 5034-1:2021-08 hat die
Besonnungsdauern gestrichen** (Vorwort, Aenderungen d und g); sie nennt
keine Stundenzahl, kein Stichdatum und keinen Nachweisort fuer Besonnung
mehr. Die Gutachterpraxis arbeitet weiter mit den Werten von 2011, und
DIN EN 17037:2022-05 (Deutsche Fassung EN 17037:2018+AC:2021+A1:2021,
ersetzt DIN EN 17037:2019-03) setzt eigene. Die hier frueher genannten
Stufen stammen aus der ersetzten Ausgabe 2019-03; ob A1:2021 sie geaendert
hat, ist am Normtext noch nicht gegengeprueft (die Norm ist
kostenpflichtig). Deshalb steht hier keine Stundenzahl mehr.

Welche Schwelle gilt, ist damit eine Rechts- und Fachfrage und keine, die
dieses Modul entscheidet (DR-0028: Orientierung und Gutachterhinweis, keine
Regelpruefung). Das Werkzeug liefert die Dauer und die Stichtage, die man
ihm nennt; den Vergleich macht ein Mensch.

Sonnenstand nach Meeus (Astronomical Algorithms, Kapitel 25 und 28):
julianisches Datum, mittlere Laenge und Anomalie, Mittelpunktsgleichung,
Schiefe der Ekliptik, daraus Deklination und Zeitgleichung.

**Warum nicht mehr nach Cooper.** Bis zum 18.10.2026 stand hier die
Naeherung nach Cooper, und im Vorbehalt stand "zur Tag- und Nachtgleiche
auf 0,4 Grad genau". Diese 0,4 Grad waren gegen die Faustregel
"90 Grad minus Breite" gemessen — eine Faustregel, die den Mittag auf
zwoelf Uhr setzt und die Zeitgleichung ignoriert, also selbst eine
Naeherung aus derselben Familie. Die Pruefung mass die Naeherung an einer
Naeherung und war gruen. Der Render-Chat mass gegen das Sun-Position-Add-on
in Blender und fand 0,6 bis 0,8 Grad; eine Gegenrechnung hier fand 0,76.

Was diese Fassung gegen etwas misst, das nicht aus ihr stammt (Pruefung 47):
das julianische Datum der Epoche J2000,0 (2451545,0), die Zeitpunkte der
Aequinoktien und Sonnenwenden 2026 nach dem astronomischen Jahrbuch — dort
muss die Deklination null bzw. +/- 23,44 Grad sein — und die beiden
Extremwerte der Zeitgleichung (+16,4 min Anfang November, -14,2 min Mitte
Februar). Alle vier liegen in der Toleranz; die Deklination trifft die
Aequinoktien auf 0,004 Grad.

Fuer ein Gutachten ist dieses Modul trotzdem nicht gedacht: die Grenze ist
nicht mehr der Sonnenstand, sondern das Horizontprofil (Quader statt
Gebaeude, keine Baeume) und der fehlende Fensterbezug. Das steht im
Vorbehalt jeder Ausgabe.
"""
from __future__ import annotations

import math
from datetime import date

# Stichtage, die in der Praxis vorkommen. Sie sind hier Rechenvorgaben, keine
# Anforderungen: welcher Tag zaehlt, entscheidet nicht dieses Modul.
# Fundstelle nach der Pruefleitlinie: Wert, Ausgabe, Abschnitt, Prueftag.
# Hier steht ausdruecklich, dass die geltende Ausgabe KEINEN Wert fuehrt —
# das ist selbst die gepruefte Tatsache.
FUNDSTELLE = {
    "norm": "DIN 5034-1",
    "ausgabe": "2021-08",
    "ersetzt": "DIN 5034-1:2011-07",
    "abschnitt": "Vorwort, Aenderungen d und g (Besonnungsabschnitt gestrichen)",
    "geprueft_am": "2026-10-16",
    "massgeblich": ("geltende Ausgabe; Ersatzvermerk beim Verlag gegengeprueft "
                    "durch Chat 01 am 16.10.2026"),
    "wert": None,
    "warum_kein_wert": ("Die geltende Ausgabe fuehrt keine Besonnungsdauer. "
                        "Das Werkzeug rechnet deshalb nur die Dauer und "
                        "vergleicht sie mit nichts."),
}

STICHTAGE = {
    "tagundnachtgleiche": (3, 21),
    "17_januar": (1, 17),
    "21_juni": (6, 21),
    "21_dezember": (12, 21),
}


def _tag_im_jahr(jahr: int, monat: int, tag: int) -> int:
    return (date(jahr, monat, tag) - date(jahr, 1, 1)).days + 1


def _julianisches_datum(jahr: int, tag_im_jahr: int, stunde_ut: float) -> float:
    """Julianisches Datum aus Jahr, Tag im Jahr und Weltzeit."""
    # Ueber den "0. Januar": In der Rechnung nach Meeus zaehlt der Januar als
    # 13. Monat des Vorjahres. Der Tag im Monat ist hier NULL, nicht 31 — der
    # 0. Januar ist der Nullpunkt, auf den der Tag im Jahr addiert wird
    # (Tag 1 = 1. Januar). Ein Tag 31 an dieser Stelle verschiebt das ganze
    # Jahr um einen Monat; das war der Fehler, den Pruefung 47 jetzt faengt.
    j, m = jahr - 1, 13
    a = j // 100
    b = 2 - a + a // 4
    jd0 = (int(365.25 * (j + 4716)) + int(30.6001 * (m + 1)) + 0 + b - 1524.5)
    return jd0 + tag_im_jahr + stunde_ut / 24.0


def _sonnenbahn(jahr: int, tag_im_jahr: int, stunde_ut: float) -> tuple[float, float]:
    """(Deklination in Grad, Zeitgleichung in Minuten) nach Meeus.

    `stunde_ut` ist Weltzeit, nicht Ortszeit — die Bahn kennt keine
    Zeitzone. Die Begruendung, warum hier nicht mehr nach Cooper gerechnet
    wird, und die aeusseren Zahlen, an denen diese Fassung gemessen wird,
    stehen oben im Modulkopf.

    Vorzeichen der Zeitgleichung: wahre Sonnenzeit minus mittlere Zeit. Sie
    wird zur buergerlichen Zeit addiert (siehe `sonnenstand`), ist Anfang
    November am groessten (+16,4 min) und Mitte Februar am kleinsten
    (-14,2 min).
    """
    jd = _julianisches_datum(jahr, tag_im_jahr, stunde_ut)
    t_jh = (jd - 2451545.0) / 36525.0
    # Mittlere Laenge und mittlere Anomalie der Sonne.
    l0 = (280.46646 + 36000.76983 * t_jh + 0.0003032 * t_jh * t_jh) % 360.0
    m = 357.52911 + 35999.05029 * t_jh - 0.0001537 * t_jh * t_jh
    mr = math.radians(m)
    # Mittelpunktsgleichung -> wahre Laenge.
    c = ((1.914602 - 0.004817 * t_jh - 0.000014 * t_jh * t_jh) * math.sin(mr)
         + (0.019993 - 0.000101 * t_jh) * math.sin(2 * mr)
         + 0.000289 * math.sin(3 * mr))
    lam = math.radians(l0 + c)
    eps = math.radians(23.439291 - 0.0130042 * t_jh)
    dek = math.degrees(math.asin(math.sin(eps) * math.sin(lam)))
    # Zeitgleichung nach Meeus, Kapitel 28.
    y = math.tan(eps / 2.0) ** 2
    e = 0.016708634 - 0.000042037 * t_jh
    l0r = math.radians(l0)
    zgl = 4.0 * math.degrees(
        y * math.sin(2 * l0r) - 2.0 * e * math.sin(mr)
        + 4.0 * e * y * math.sin(mr) * math.cos(2 * l0r)
        - 0.5 * y * y * math.sin(4 * l0r)
        - 1.25 * e * e * math.sin(2 * mr))
    return dek, zgl


def deklination_grad(tag_im_jahr: int, jahr: int = 2026) -> float:
    """Neigung der Sonne gegen den Himmelsaequator, zur Tagesmitte."""
    return _sonnenbahn(jahr, tag_im_jahr, 12.0)[0]


def zeitgleichung_min(tag_im_jahr: int, jahr: int = 2026) -> float:
    """Differenz zwischen wahrer und mittlerer Sonnenzeit, in Minuten."""
    return _sonnenbahn(jahr, tag_im_jahr, 12.0)[1]


def sonnenstand(breite_grad: float, laenge_grad: float, tag_im_jahr: int,
                stunde_ortszeit: float, zeitzone_stunden: float = 1.0,
                jahr: int = 2026) -> tuple[float, float]:
    """(Hoehenwinkel, Azimut) der Sonne. Azimut 0 Nord, 90 Ost, 180 Sued.

    `stunde_ortszeit` ist die buergerliche Zeit der Zeitzone (MEZ = 1).
    Das Jahr geht mit ein: Deklination und Zeitgleichung wandern im
    Schaltjahrzyklus um bis zu einem halben Grad.
    """
    dek_grad, zgl = _sonnenbahn(jahr, tag_im_jahr,
                                stunde_ortszeit - zeitzone_stunden)
    dek = math.radians(dek_grad)
    phi = math.radians(breite_grad)
    # Wahre Ortszeit aus buergerlicher Zeit: Laengenkorrektur plus Zeitgleichung.
    wahre = (stunde_ortszeit
             + (laenge_grad - 15.0 * zeitzone_stunden) / 15.0
             + zgl / 60.0)
    stundenwinkel = math.radians(15.0 * (wahre - 12.0))
    sin_h = (math.sin(phi) * math.sin(dek)
             + math.cos(phi) * math.cos(dek) * math.cos(stundenwinkel))
    hoehe = math.degrees(math.asin(max(-1.0, min(1.0, sin_h))))
    # Azimut von Norden im Uhrzeigersinn.
    y = -math.sin(stundenwinkel)
    x = math.tan(dek) * math.cos(phi) - math.sin(phi) * math.cos(stundenwinkel)
    azimut = math.degrees(math.atan2(y, x)) % 360.0
    return hoehe, azimut


def _horizont_bei(profil: dict, azimut_grad: float) -> float:
    schritt = profil["schritt_grad"]
    i = int((azimut_grad % 360.0) // schritt) % len(profil["faecher"])
    return profil["faecher"][i]["hoehenwinkel_grad"]


def _liegt_in(x: float, y: float, ring: list[list[float]]) -> bool:
    drin = False
    for i in range(len(ring)):
        (x1, y1), (x2, y2) = ring[i][:2], ring[(i + 1) % len(ring)][:2]
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            drin = not drin
    return drin


# #206 (Chat 01, 22.11.2026): Ein Messpunkt, den die Umgebung umstellt, gibt
# eine Stundenzahl, die rechnerisch stimmt und über ein Vorhaben nichts sagt
# (Domkloster 4: 0,00 h an vier Stichtagen, Punkt zwischen 84 Gebäuden). Die
# Regel hängt an der GEOMETRIE, nicht am Ergebnis — „0 Stunden, also
# umstellt“ kennzeichnete auch echte Verschattung, und das wäre eine Aussage
# zugunsten des Entwurfs. Umstellt heißt: der Punkt liegt in einem Gebäude,
# oder selbst die höchste Sonne des Jahres (21. Juni) steht in mehr als drei
# Vierteln aller Richtungen unter dem Horizont. Geeicht an den Daten
# (22.11.2026): Domkloster mit Bestand 0,95; Vorstadt mit Bestand 0,34 (5,4 h
# am 21. Juni, echte Verschattung); Musterweg 0,00. Je Stichtag statt am
# Juni lag die Vorstadt im Winter bei 0,70 — zu nah an 0,75.
UMSTELLT_ANTEIL = 0.75
UMSTELLT_STICHTAG = "21_juni"
UMSTELLT_SATZ = "Messpunkt von der Umgebung abgeschattet, für das Vorhaben nicht aussagekräftig."


def umstellt(profil: dict, breite_grad: float, laenge_grad: float,
             im_gebaeude: bool, jahr: int = 2026) -> str | None:
    """Grund, warum der Messpunkt umstellt ist — oder None (dann gilt die Stundenzahl)."""
    if im_gebaeude:
        return "der Messpunkt liegt in einem Gebäude"
    monat, tag = STICHTAGE[UMSTELLT_STICHTAG]
    t = _tag_im_jahr(jahr, monat, tag)
    hoechste = max(sonnenstand(breite_grad, laenge_grad, t, h / 10.0, 1.0, jahr)[0]
                   for h in range(30, 220))
    faecher = [f["hoehenwinkel_grad"] for f in profil.get("faecher") or []]
    if not faecher:
        return None
    anteil = sum(1 for w in faecher if w > hoechste) / len(faecher)
    if anteil > UMSTELLT_ANTEIL:
        return (f"der Horizont steht in {round(anteil * 100)} % aller Richtungen höher als die "
                f"Sonne am 21. Juni (höchstens {hoechste:.0f}°)")
    return None


# #206 (c) (Chat 01, 22.11.2026): Liegt der Messpunkt dicht neben einem
# Gebäude, ist die Stundenzahl richtig, gilt aber nur für diesen einen Punkt
# am Boden (Vorstadt: 1,6 m neben einem Bestandskörper, 5,4 h am 21. Juni).
# Ein Satz, keine Kennzeichnung. Schwelle 3 m: an einem Quader gemessen
# (28.11.2026) ändert 1 m Versatz die Stundenzahl in 1 bis 3 m Abstand um
# 1,1 bis 2,9 h; und näher als die Mindesttiefe einer Abstandsfläche
# (3 m, BauO NRW § 6 Abs. 5, Fundstelle bauo-nrw-6-5-abstandsflaeche) steht
# das Fenster eines Vorhabens in der Regel nicht. Der Satz sagt es ohne
# Rechtswert. Gemessen auch: die Spanne bleibt weiter weg nicht klein (8 m:
# bis 4,7 h an der Schattenkante) — der Abstand ist ein schwaches Merkmal,
# besser ist der Messpunkt am Vorhaben (Kandidat).
NAH_M = 3.0


def abstand_zum_gebaeude(gebaeude: list[dict]) -> float | None:
    """Waagerechter Abstand vom Messpunkt (0, 0) zur nächsten Gebäudekante, oder None.

    Gezählt wird, was auch im Horizont steht: Umriss und Höhe. Liegt der
    Punkt in einem Umriss, ist der Abstand 0 (dann gilt ohnehin `umstellt`).
    """
    try:
        from .horizont import _abstand_zur_strecke
    except ImportError:                                    # pragma: no cover
        from horizont import _abstand_zur_strecke          # type: ignore
    beste = None
    for g in gebaeude:
        ring = g.get("ring_lokal") or []
        if len(ring) < 3 or not g.get("hoehe_m"):
            continue
        if _liegt_in(0.0, 0.0, ring):
            return 0.0
        for i in range(len(ring)):
            d = _abstand_zur_strecke((0.0, 0.0), ring[i], ring[(i + 1) % len(ring)])
            beste = d if beste is None else min(beste, d)
    return beste


# #206 (c), Entscheid Chat 01 (28.11.2026, § 5): die Spanne bei 1 m Versatz
# ersetzt im Beipackzettel den Abstandssatz. Acht Punkte sind eine
# Stichprobe, keine Hüllkurve — der Satz sagt „acht Richtungen geprüft“.
# Ein Punkt in einem Gebäude zählt nicht und wird genannt. Augenhöhe wie am
# Messpunkt (das Gelände ändert sich auf 1 m um Zentimeter). Gerechnet, nicht
# gespeichert: keine Hash-Bindung des Beispiels (DR-0021), kein Paketfeld.
VERSATZ_M = 1.0
VERSATZ_RICHTUNGEN = 8


def spanne(gebaeude: list[dict], augenhoehe_m_nhn: float, gelaende: list, schritt_grad: float,
           tage) -> dict:
    """Stundenzahl an acht Punkten 1 m um den Messpunkt: je Stichtag kleinste und größte."""
    try:
        from . import horizont
    except ImportError:                                    # pragma: no cover
        import horizont                                    # type: ignore
    je: dict[str, list[float]] = {n: [] for n in STICHTAGE}
    geprueft = im_gebaeude = 0
    for k in range(VERSATZ_RICHTUNGEN):
        w = 2 * math.pi * k / VERSATZ_RICHTUNGEN          # Nord zuerst, im Uhrzeigersinn
        p = (VERSATZ_M * math.sin(w), VERSATZ_M * math.cos(w))
        if any(_liegt_in(p[0], p[1], g["ring_lokal"]) for g in gebaeude
               if g.get("ring_lokal") and g.get("hoehe_m")):
            im_gebaeude += 1
            continue
        prof = horizont.profil(p, augenhoehe_m_nhn, gebaeude, gelaende, schritt_grad)
        for name, e in tage(prof).items():
            je[name].append(e["besonnungsdauer_h"])
        geprueft += 1
    return {"versatz_m": VERSATZ_M, "richtungen": geprueft, "im_gebaeude": im_gebaeude,
            "je_tag": {n: {"min": min(v), "max": max(v)} for n, v in je.items() if v}}


_ZAHLWORT = {1: "eine", 2: "zwei", 3: "drei", 4: "vier", 5: "fünf", 6: "sechs", 7: "sieben", 8: "acht"}


def spanne_satz(sp: dict | None, tag: str) -> str | None:
    """„1 m daneben, acht Richtungen geprüft: zwischen 3,9 und 6,8 h“ — oder None."""
    if not sp or tag not in (sp.get("je_tag") or {}):
        return None
    e = sp["je_tag"][tag]
    zahl = lambda x: f"{x:.1f}".replace(".", ",")  # noqa: E731
    wort = _ZAHLWORT.get(sp["richtungen"], str(sp["richtungen"]))
    satz = (f"{zahl(sp['versatz_m']).replace(',0', '')} m daneben, {wort} Richtung"
            f"{'en' if sp['richtungen'] != 1 else ''} geprüft: zwischen {zahl(e['min'])} und {zahl(e['max'])} h")
    if sp.get("im_gebaeude"):
        satz += f" ({_ZAHLWORT.get(sp['im_gebaeude'], sp['im_gebaeude'])} weitere läge in einem Gebäude)"
    return satz


def nah_satz(abstand_m: float | None) -> str | None:
    """Der Satz für den Beipackzettel, wenn der Messpunkt näher als NAH_M an einem Gebäude liegt."""
    if abstand_m is None or abstand_m >= NAH_M:
        return None
    zahl = f"{abstand_m:.1f}".replace(".", ",")
    return (f"Messpunkt {zahl} m neben einem Gebäude: die Stundenzahl gilt nur für diesen "
            f"Punkt am Boden; schon einen Meter daneben kann sie um Stunden anders sein.")


def neu_gerechnet(kontext: dict) -> dict | None:
    """Besonnung ohne und mit dem Bestand, beide FRISCH auf dem gespeicherten Profil.

    #130 Stufe 3. Das gespeicherte Horizontprofil rechnet nur die Nachbarn;
    trenne_bestand() hat den Bestand vorher herausgenommen. Bleibt er stehen
    (Ergaenzung, Aufstockung), wirft er Schatten. "mit" nimmt DIESELBEN
    Eingaben wie das gespeicherte Profil — Nachbarn, Gelaende, Augenhoehe,
    Schritt — und dazu die LoD2-Bestandsgebaeude. Ein Gebaeude, in dem der
    Messpunkt selbst liegt, ist ausgenommen und wird genannt.

    **Beide frisch, nicht "ohne" aus der Datei:** die gespeicherte Besonnung
    eines Kontextmodells vom 18.10.2026 stammt noch aus dem Sonnenstand vor
    Meeus und lag 0,03 bis 0,10 h unter der heutigen Rechnung auf demselben
    Profil. Neben eine frische "mit"-Zahl gestellt, sah der Bestand deshalb
    aus, als bringe er Sonne (24.10.2026). Zwei Rechenfassungen sind keine
    zwei Lesarten.

    Bei Bedarf gerechnet (Bruchteile einer Sekunde) statt gespeichert: ein neues
    Feld im Kontextmodell verschoebe die Hash-Bindung des Beispiels
    (DR-0021) und fehlte in jedem aelteren Modell.
    Rueckgabe None, wenn kein Profil da ist.
    """
    try:
        from . import ausrichtung, horizont
    except ImportError:                                    # pragma: no cover
        import ausrichtung, horizont                       # type: ignore
    hz = kontext.get("horizont")
    if not hz or not kontext.get("besonnung"):
        return None
    bp = kontext["bezugspunkt"]
    alt = next(iter(kontext["besonnung"].values()))
    schritt = alt.get("schritt_min", 2.0)
    bezug = alt.get("bezugspunkt") or "den Bezugspunkt"

    gamma = ausrichtung.fuer_kontext(kontext)["konvergenz_grad"]

    def tage(prof):
        return {name: dauer(prof, bp["lat"], bp["lon"], monat, tag,
                            schritt_min=schritt, bezugspunkt=bezug, konvergenz_grad=gamma)
                for name, (monat, tag) in STICHTAGE.items()}

    # #209: Ein Profil ohne Fassung der Abtastung (vor dem 22.11.2026 gerechnet)
    # ist grob abgetastet und liegt bis 1,5 Grad zu tief — es wird nicht still
    # weiterverwendet, sondern aus denselben Eingaben neu gerechnet.
    neu_abgetastet = (hz.get("abtastung") or {}).get("fassung", 1) < horizont.ABTASTUNG_FASSUNG
    if neu_abgetastet:
        hz = horizont.profil((0.0, 0.0), hz["augenhoehe_m_nhn"],
                             list(kontext.get("nachbarbebauung") or []),
                             (kontext.get("gelaende") or {}).get("punkte") or [],
                             hz["schritt_grad"])
    nachbarn = list(kontext.get("nachbarbebauung") or [])
    gelaende = (kontext.get("gelaende") or {}).get("punkte") or []
    raus = {"ohne": tage(hz), "mit": None, "profil_neu_abgetastet": neu_abgetastet,
            "umstellt": {"ohne": umstellt(hz, bp["lat"], bp["lon"], False), "mit": None},
            "abstand_m": {"ohne": abstand_zum_gebaeude(nachbarn), "mit": None},
            "spanne": {"ohne": None, "mit": None}}
    # Nur, wo die Stundenzahl gezeigt wird: ein umstellter Punkt zeigt den Satz.
    if not raus["umstellt"]["ohne"]:
        raus["spanne"]["ohne"] = spanne(nachbarn, hz["augenhoehe_m_nhn"], gelaende,
                                        hz["schritt_grad"], tage)
    b = kontext.get("bestand") or {}
    if not b.get("bebaut"):
        return raus
    lod2 = [g for g in (b.get("gebaeude") or [])
            if g.get("quelle") == "lod2" and g.get("ring_lokal")]
    ausgenommen = [g["id"] for g in lod2 if _liegt_in(0.0, 0.0, g["ring_lokal"])]
    hindernisse = [g for g in lod2 if g["id"] not in ausgenommen]
    ohne_hoehe = sum(1 for g in (b.get("gebaeude") or [])
                     if g.get("quelle") == "alkis" and not g.get("lod2_id"))
    prof = horizont.profil((0.0, 0.0), hz["augenhoehe_m_nhn"],
                           list(kontext.get("nachbarbebauung") or []) + hindernisse,
                           (kontext.get("gelaende") or {}).get("punkte") or [],
                           hz["schritt_grad"])
    raus["umstellt"]["mit"] = umstellt(prof, bp["lat"], bp["lon"], bool(ausgenommen))
    raus["abstand_m"]["mit"] = abstand_zum_gebaeude(nachbarn + hindernisse)
    if not raus["umstellt"]["mit"]:
        raus["spanne"]["mit"] = spanne(nachbarn + hindernisse, hz["augenhoehe_m_nhn"], gelaende,
                                       hz["schritt_grad"], tage)
    raus.update({
        "mit": tage(prof), "bestand_gebaeude": len(hindernisse),
        "ausgenommen": ausgenommen, "ohne_hoehe": ohne_hoehe,
        "hinweis": ("mit dem Bestand auf dem Flurstück als Hindernis"
                    + (f"; {len(ausgenommen)} Gebäude ausgenommen, weil der "
                       f"Messpunkt in ihm liegt" if ausgenommen else "")
                    + (f"; {ohne_hoehe} Bestandsgebäude ohne Höhe fehlen — "
                       f"die Besonnung ist insoweit zu günstig" if ohne_hoehe else ""))})
    return raus


def vermerk_bestand(bestand: dict | None) -> str | None:
    """Was das Horizontprofil ueber den Bestand auf dem Flurstueck NICHT weiss.

    Das Profil wird aus den Nachbarn gerechnet; trenne_bestand() hat den
    Bestand vorher herausgenommen. Fuer einen Ersatzneubau stimmt das. Bleibt
    der Bestand stehen, wirft er Schatten, und die Besonnung ist zu guenstig.
    Bis das Profil nach bestand_umgang unterscheidet (#130, Stufe 3), sagt die
    Ausgabe es (Auftrag Chat 01, 24.10.2026). Keine Zahlen (Pruefleitlinie A5).
    """
    if bestand and bestand.get("bebaut") is False:
        return None
    if not bestand or bestand.get("bebaut") is None:
        return ("Ob auf dem Flurstück schon ein Gebäude steht, ist unbekannt; "
                "im Horizontprofil wäre es nicht enthalten.")
    return ("Der Bestand auf dem Flurstück ist im Horizontprofil nicht "
            "enthalten. Für einen Ersatzneubau stimmt das; bleibt er stehen "
            "(Ergänzung, Aufstockung), wirft er Schatten, und die "
            "Besonnungsdauer ist zu günstig.")


def dauer(profil: dict, breite_grad: float, laenge_grad: float,
          monat: int, tag: int, jahr: int = 2026,
          schritt_min: float = 1.0, zeitzone_stunden: float = 1.0,
          bezugspunkt: str = "einen Punkt, nicht fuer ein Fenster", *,
          konvergenz_grad: float) -> dict:
    """Wie lange steht die Sonne an diesem Tag ueber dem Horizontprofil?

    Gezaehlt wird jeder Zeitschritt, in dem die Sonne hoeher steht als der
    Horizont in ihrer Richtung. Ohne Profil waere es die astronomische
    Sonnenscheindauer; mit Profil die hier moegliche.

    **Zwei Nordrichtungen.** Das Horizontprofil ist in der Geometrie des
    Kontextmodells gerechnet, sein Azimut zaehlt von Gitternord (UTM 32).
    Der Sonnenstand zaehlt vom geografischen Nord. Gesucht wird der Horizont
    deshalb bei Sonnenazimut minus Konvergenz (sitecontext.ausrichtung).
    Bis zum 06.11.2026 fehlte das: Profil und Sonnenbahn lagen in NRW um bis
    zu 2,4 Grad gegeneinander verdreht. Die Konvergenz ist Pflicht und hat
    keinen Vorgabewert — ein vergessenes Argument waere wieder 0.
    """
    tj = _tag_im_jahr(jahr, monat, tag)
    schritte = int(round(24 * 60 / schritt_min))
    frei = ueber_null = 0
    erste = letzte = None
    hoechste = -90.0
    for i in range(schritte):
        stunde = i * schritt_min / 60.0
        h, az = sonnenstand(breite_grad, laenge_grad, tj, stunde,
                            zeitzone_stunden, jahr)
        if h <= 0:
            continue
        ueber_null += 1
        hoechste = max(hoechste, h)
        if h > _horizont_bei(profil, az - konvergenz_grad):
            frei += 1
            if erste is None:
                erste = stunde
            letzte = stunde
    f = schritt_min / 60.0
    return {
        "datum": f"{jahr:04d}-{monat:02d}-{tag:02d}",
        "besonnungsdauer_h": round(frei * f, 2),
        "astronomisch_moeglich_h": round(ueber_null * f, 2),
        "erste_sonne_ortszeit_h": round(erste, 2) if erste is not None else None,
        "letzte_sonne_ortszeit_h": round(letzte, 2) if letzte is not None else None,
        "hoechster_sonnenstand_grad": round(hoechste, 2) if hoechste > -90 else None,
        "schritt_min": schritt_min,
        "herkunft": "abgeleitet",
        "bezugspunkt": bezugspunkt,
        # DR-0028 Auflage 8: Der Vorbehalt nennt die Normen, aber KEINE
        # Zahlenwerte. Eine Stundenzahl im Vorbehalt liest sich wie eine
        # Anforderung, auch wenn danebensteht, dass sie zurueckgezogen ist.
        "vorbehalt": (
            "Geometrie, kein Besonnungsnachweis. DIN 5034-1:2021-08 "
            "(ersetzt DIN 5034-1:2011-07) fuehrt keine Besonnungsdauern mehr; "
            "die in der Praxis angelegten Werte stammen aus der ersetzten "
            "Fassung, und DIN EN 17037:2022-05 setzt eigene. Welche Schwelle gilt und "
            "nach welcher Norm und Fassung, entscheidet dieses Werkzeug nicht. "
            f"Gerechnet wird fuer {bezugspunkt} — die ersetzte Fassung mass an "
            "der Fenstermitte in Fassadenebene; ein Fensterbezug ist hier "
            "nicht gerechnet. Es gilt ausserdem alles, was fuer das "
            "Horizontprofil gilt: Baeume, Masten und Aufbauten fehlen. Der "
            "Sonnenstand ist nach Meeus gerechnet und trifft die "
            "Aequinoktien und Sonnenwenden 2026 auf unter 0,01 Grad; die "
            "Unsicherheit dieser Ausgabe liegt im Horizontprofil, nicht im "
            "Sonnenstand."),
    }
