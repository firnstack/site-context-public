# site-context

**Amtliche Geobasisdaten als versionierte, gehashte Kontextartefakte.**
Beschaffung und Geometrie — getrennt von der Bewertung.

Dieses Repo liest öffentliche Geobasisdaten (in NRW: CityGML LoD2, DGM1, ALKIS)
und legt daraus ein reproduzierbares Kontextmodell ab: Flurstück,
Nachbarbebauung, Gelände, jede Quelle mit URL, Stand, Lizenz und SHA-256. Was
daraus planungsrechtlich **folgt**, entscheidet es nicht — das ist bewusst der
nächste Schritt und liegt woanders (DR-0015 15.5: Kontext-Beschaffung ja,
Regel-Auslegung nein).

Lizenz: **Apache-2.0**. Das ist Absicht, nicht Nachlässigkeit: Diese Schicht
soll maximal barrierefrei verbreitet werden. Sie ist nicht der Teil, der
geschützt werden muss.

## Warum das ein eigenes Repo ist

Drei Gründe, alle nachprüfbar:

1. **Anderer Lebenszyklus.** Geodatenquellen ändern sich unabhängig von jeder
   Auswertung — Geobasis NRW aktualisiert seine Dienste mehrmals im Jahr.
2. **Andere Lizenzlage.** Beschaffung gehört in die offene Schicht; Rechnung,
   Oberfläche und Bewertung liegen unter Copyleft in einem anderen Repo.
3. **Sauber abgrenzbarer Open-Source-Beitrag.** Wer nur ein Kontextmodell
   braucht, soll dieses Repo nehmen können, ohne einen ganzen Stack zu erben.

## Nur Standardbibliothek

Kein GDAL, kein pyproj, keine Abhängigkeit. CityGML wird per `iterparse`
gelesen, die UTM-Rücktransformation ist implementiert statt zugekauft. Das ist
langsamer als eine Bibliothek und dafür überall lauffähig und einzeln prüfbar.


## Die Teile

| Modul | Aufgabe |
|---|---|
| `sitecontext/geometrie.py` | Fläche, Ringorientierung, Schwerpunkt, Streifenintegration, UTM32 → WGS84 — klein, abhängigkeitsfrei, einzeln prüfbar |
| `sitecontext/belege.py` | SHA-256 und Lizenzangabe. Ein Kontextmodell ohne Prüfsumme ist eine Momentaufnahme ohne Beweiswert |
| `sitecontext/adresse.py` | **Adresse → Flurstück**: amtliche Gebäudereferenz und Liegenschaftskataster, schreibt das `grundstueck.geojson`, mit dem alles Weitere beginnt |
| `sitecontext/finden.py` | **Grundstück aus ungenauen Angaben**: Freitext wie aus einer Mail (Flurstücke als Liste, Flur, Straße, Ort, ohne Gemarkung), vertippte Schlüsselwörter und Namen, Gemeinde statt Gemarkung; fragt dieselben Dienste wie `adresse.py`, übernimmt nur Eindeutiges und bietet sonst eine Auswahl |
| `sitecontext/kontext.py` | liest LoD2, DGM1, Flurstücke und die amtlichen Gebäudeumringe, schreibt `kontext.json` — und trennt dabei den **Bestand auf dem eigenen Grundstück** von der Nachbarbebauung |
| `sitecontext/besonnung.py` | **Besonnungsdauer**: Sonnenstand gegen das Horizontprofil — Geometrie, keine Normschwelle (DIN 5034-1:2021-08 führt keine mehr); `FUNDSTELLE` führt Norm, Ausgabe, Abschnitt und Prüfdatum |
| `sitecontext/horizont.py` | **Horizontprofil**: je Himmelsrichtung der größte Höhenwinkel aus LoD2-Dachflächen und DGM1 — Geometrie, kein Besonnungsnachweis |
| `sitecontext/holen.py` | lädt die Daten von den offenen NRW-Diensten, schreibt `quellen.json` mit URL, Stand, Größe und Hash |
| `sitecontext/geotiff.py` | liest amtliche DGM1-Kacheln (LZW, Deflate, float32) ohne GDAL — gemessene Geländehöhe statt Näherung |
| `sitecontext/shapefile.py` | liest Shapefile und dBASE punktgenau und ohne alles zu laden: Bounding-Box-Test je Datensatz, Attribute nur für den Treffer |
| `sitecontext/bodenrichtwert.py` | Bodenrichtwert zum Grundstück aus BORIS NRW — aus der amtlichen Datei (`festgesetzt`) oder aus dem Kartendienst (`abgeleitet`) |
| `sitecontext/grundstuecksmarktdaten.py` | **Grundstücksmarktdaten NRW**: Liegenschaftszinssatz, Miete, Bewirtschaftungskosten, Nutzungsdauern, Neubaupreise und Baulandpreise je Gemeinde — nach AGS, nicht nach Lage |
| `sitecontext/kachelcache.py` | **Gebietscache**: dieselbe 1-km-Kachel nicht für jeden Lauf neu laden — harte Verweise statt Kopien, Plattenbudget, kein Index |
| `sitecontext/graphpost.py` | **Mailversand über Microsoft Graph** (Zertifikat, `sendMail`) für die Dienste, die Mail schicken. Kein Geodatenteil: liegt hier, weil beide Dienste site-context ohnehin mitbringen und ein Dienst nicht aus dem anderen importieren soll (Roadmap C3, 19.12.2026). Kein Postfach, keine Infra im Modul |
| `sitecontext/bestand_export.py` | **Bestandsgeometrie** aus LoD2: Körper, Wand- und Dachflächen, Volumen, Maße, dazu gbXML, OBJ, Maßblatt und Paket für die Fachsoftware. Seit 20.12.2026 hier (aus stack-suite, Roadmap C5), weil machbarkeit und energieberatung sie beide brauchen. Das Maßblatt sieht neutral aus; ein Dienst gibt sein Aussehen über `css` und `marke` mit |
| `sitecontext/netz3d.py` | Wände und Dächer als Dreiecksnetz für die 3D-Ansichten der Dienste (seit 20.12.2026 hier, C5) |
| `sitecontext/luftbild.py` | Luftbild-Kacheln (DOP NRW) mit Cache und Bildflugdatum (seit 20.12.2026 hier, C5) |
| `pruefe.py` | Regressionslauf der Leser gegen selbst gebaute Prüffälle — ohne Netz, ohne 220-MB-Kachel |

## Benutzen

```bash
# ohne Installation, direkt im Repo

# 0 Adresse auflösen — davor gab es keinen Schritt, hier fing die Handarbeit an
python3 adresse.py "Domkloster 4, Köln" --output grundstueck.geojson
# ... oder ein Flurstück ohne Hausnummer (#103); die Gemarkung als Name oder Schlüssel
python3 adresse.py "Gemarkung Köln, Flur 30, Flurstück 344/17" --output grundstueck.geojson
# --flurstueck erwartet unten eine GeoJSON-DATEI mit der Grundstücksgrenze
# (EPSG:25832), kein Flurstückskennzeichen. Sie entsteht in Schritt 0 und ist
# K2 (Projektdatum, DR-0012).

python3 holen.py --flurstueck grundstueck.geojson --boris --cache ~/firnstack/kacheln
python3 kontext.py --flurstueck grundstueck.geojson \
    --lod2 LoD2_32_356_5650_1_NW.gml LoD2_32_357_5650_1_NW.gml \
    --nachbar-flurstuecke nachbar-flurstuecke.geojson \
    --alkis-gebaeude alkis-gebaeude.geojson \
    --alkis-nutzung alkis-nutzung.geojson \
    --output kontext.json

# Bodenrichtwert — zwei Wege, unterschiedliche Herkunft
python3 bodenrichtwert.py --kontext kontext.json \
    --shape BRW_EPSG25832.shp --output bodenrichtwert.json   # nachweistauglich
python3 bodenrichtwert.py --kontext kontext.json --wms        # schneller Blick

# oder als Paket, dann auch von anderen Projekten importierbar
pip install -e .

# Leser prüfen (braucht kein Netz)
python3 pruefe.py
```

Zum Ausprobieren ohne echte Daten: `python3 kontext.py --beispiel
--output kontext.json` erzeugt einen synthetischen Standort. Er ist als solcher
gekennzeichnet und hat keinen Nachweiswert.

## Von der Adresse zum Flurstück

Bisher begann die Kette mit einer Flurstücksgeometrie, die jemand von Hand
besorgt hatte — die unangenehmste Stelle im ganzen Ablauf. Wer ein Grundstück
bewerten will, hat eine **Adresse**, kein GeoJSON. Zwei offene Dienste schließen
die Lücke:

| Dienst | Was er liefert | URL |
|---|---|---|
| Gebäudereferenz (`gebref`) | 4,5 Mio. amtliche Hausnummern als Punkt, OGC API Features | `ogc-api.nrw.de/gebref` |
| Liegenschaftskataster (`lika`) | Flurstück mit Gemarkung, Flur, Nummer, Lage, Nutzung und **amtlicher Fläche** | `ogc-api.nrw.de/lika` |

Drei Dinge, die dabei wichtiger sind, als sie aussehen.

**Die amtliche Schreibweise kürzt ab.** Amtlich heißt es etwa „Beispieler Str.", in
Düsseldorf „Hauptstraße" — dieselbe Datenbank, verschiedene Konvention. Eine
Suche auf Gleichheit findet in einem der beiden Fälle nichts. Deshalb wird der
Straßenname auf seinen Stamm gekürzt und mit `LIKE` gesucht.

**Die Gebäudereferenz führt keine Postleitzahl.** Die Felder sind Land,
Regierungsbezirk, Kreis, Gemeinde, Straße, Hausnummer, Zusatz. Eine PLZ in der
Eingabe wird erkannt und verworfen; was zählt, ist die Gemeinde.

**Die amtliche Fläche ist eine bessere Zahl als die gerechnete.** Bisher kam die
Grundstücksfläche aus der Geometrie (`abgeleitet`). Jetzt steht die amtliche
daneben (`festgesetzt`) — und weicht regelmäßig leicht ab.

Und eine Regel: **es wird nicht geraten**. Passen mehrere Adressen, werden sie
aufgelistet und der Lauf bricht ab. Liegt der Adresspunkt in keinem Flurstück,
sagt es das. Der Adresspunkt ist die amtliche Hausnummer, nicht der Schwerpunkt
des Grundstücks — welches Flurstück gilt, entscheidet der Punkt-in-Fläche-Test,
nicht die Nähe.

**Das Ergebnis ist K2.** Eine konkrete Postanschrift mit Flurstückskennzeichen
ist Projektdatum (DR-0012) und gehört ins private `projects`-Repo. Die
geschriebene Datei sagt das selbst.

## Steht auf dem Grundstück schon etwas?

`holen.py` lud die amtlichen Gebäudeumringe (ALKIS `GebaeudeBauwerk`) seit jeher
mit und legte sie als `alkis-gebaeude.geojson` ab. Gelesen hat sie niemand. Mit
`--alkis-gebaeude` verschneidet `kontext.py` sie mit der Flurstücksgrenze und
schreibt das Ergebnis nach `kontext.json` unter `bestand`:

```json
"bestand": {
  "bebaut": true,
  "herkunft": "abgeleitet",
  "anzahl": 5,
  "grundflaeche_m2": 219.4,
  "ueberbauungsgrad": 0.248,
  "funktionen": ["Wohngebäude", "Überdachung"],
  "stand_alkis": "2024-10-19"
}
```

**Drei Dinge, die hier bewusst so sind.**

*Keine Quelle heißt nicht „unbebaut".* Ohne `--alkis-gebaeude` und ohne `--lod2`
ist `bebaut` gleich `null` und die Herkunft `nicht_ableitbar` (DR-0020). Ein
Werkzeug, das „Baulücke" sagt, weil niemand nachgesehen hat, ist schlimmer als
eines, das schweigt.

*Grenzbebauung wird anteilig gerechnet.* Ein Doppelhaus oder eine grenzständige
Garage liegt nicht ganz drauf und nicht ganz daneben. Ab 50 % Überdeckung zählt
ein Gebäude als Bestand dieses Grundstücks; der Anteil bleibt je Gebäude in
`deckung_grundstueck` stehen, und Gebäude auf der Grenze stehen zusätzlich unter
`auf_der_grenze` — für Abriss oder Erhalt ist der Nachbar dann eine eigene Frage.
Verglichen wird gerundet: die Schnittfläche wird numerisch bestimmt und liefert
für ein exakt hälftig überbautes Grundstück 0,499999… statt 0,5.

*ALKIS führt die Hülle, nicht das Haus.* Baujahr, Konstruktion, Keller, Zustand
und Schadstoffe stehen nicht darin — also gerade das, was Abbruchkosten und die
Sanierungsentscheidung treibt. Und der Stand kann älter sein als die
Wirklichkeit: ein Abriss ist womöglich noch nicht fortgeführt. Beides steht als
`vorbehalt` in der Datei.

**Nebenbei behoben:** LoD2-Gebäude auf dem eigenen Flurstück landeten bisher in
der Nachbarbebauung — der eigene Bestand prägte damit den Rahmen nach § 34
BauGB, gegen den er geprüft wird. Für die *Flurstücke* war dieser Fehler
abgestellt und im Code kommentiert, für die *Gebäude* nicht. Auf einem
Pilotgrundstück verschob er den Höhenmedian der prägenden Bebauung nur um
wenige Zentimeter; bei einer Baulücke am Ortsrand mit wenigen Nachbarn und großem
Bestand wäre er erheblich.


## Wie hoch steht die Umgebung? (Horizontprofil)

`kontext.json` führt unter `horizont` für jede Himmelsrichtung den größten
Höhenwinkel, den Nachbargebäude und Gelände dort aufspannen — in Fächern von
2° (einstellbar mit `--horizont-schritt`), gemessen auf Geländehöhe am
Bezugspunkt.

**Was das Profil besser macht als eine Quaderrechnung.** Seit die
LoD2-Dachflächen gelesen werden, muss kein Nachbar mehr als Kiste auf
Firsthöhe angenommen werden. Eine Kiste verschattet mehr als das Satteldach,
das dort wirklich steht, und zwar umso mehr, je näher sie ist. Gebäude ohne
gelesene Dachflächen gehen weiterhin als Quader ein — das steht je Fach in
`quelle` (`lod2_dach`, `lod2_wand`, `lod2_quader`, `dgm1`), und die
Zusammenfassung sagt, wie viele Nachbarn welchen Weg genommen haben.

**Abgetastet werden Kanten, nicht Ecken.** Zwischen zwei Ecken kann eine
Dachkante höher stehen als beide; wer nur Ecken misst, sieht an ihr vorbei.

An einem Pilotgrundstück in dichter Bebauung stammt der Horizont in fast allen
Fächern aus Dachflächen — das Gelände trägt dort nichts bei.

Geführt werden Median, Maximum, die Anteile unter 5° und unter 15° und die
vier Sektormittel. **Nicht** geführt wird ein „Anteil freier Himmel": In
bebautem Gebiet ist er null, weil in jeder Richtung irgendein Dach über dem
Horizont steht. Was zählt, ist wie *tief* der Horizont ist, nicht ob er
irgendwo ganz verschwindet.

**Kein Besonnungsnachweis.** Bäume, Masten, Aufbauten und alles außerhalb des
geladenen Umkreises fehlen; das Profil ist damit eher zu niedrig als zu hoch.
Was daraus für Sonnenstunden oder Erträge folgt, rechnet dieses Modul nicht
(DR-0028).

## Wie lange scheint die Sonne? (Besonnungsdauer)

`kontext.json` führt unter `besonnung` für vier Stichtage, wie lange die Sonne
über dem Horizontprofil steht — und daneben, wie lange sie astronomisch
überhaupt über dem Horizont wäre, gemessen auf Geländehöhe in der
Grundstücksmitte. Stichtage sind der 21. März, der 17. Januar, der 21. Juni
und der 21. Dezember.

**Kein Besonnungsnachweis, und zwar aus einem handfesten Grund.** Die
geltende Fassung **DIN 5034-1:2021-08 (ersetzt DIN 5034-1:2011-07) hat die
Besonnungsdauern gestrichen** — Vorwort, Änderungen d und g; sie nennt keine
Stundenzahl, kein Stichdatum und keinen Nachweisort für Besonnung mehr. Die
in der Praxis angelegten Werte stammen aus der ersetzten Fassung, DIN EN 17037
setzt eigene. Welche Schwelle gilt und nach welcher Norm und Fassung,
entscheidet nicht das Werkzeug, sondern der Nutzer — als `nutzer_gesetzt` mit
Urheber, Datum und Begründung (DR-0028 Auflage 8).

Zahlenwerte stehen hier und in der Ausgabe bewusst nicht: Eine Stundenzahl
liest sich wie eine Anforderung, auch wenn danebensteht, dass sie
zurückgezogen ist.

**Der Bezugspunkt ist nicht der der Norm.** Gerechnet wird für den
Bezugspunkt des Grundstücks auf Geländehöhe; die ersetzte Fassung maß an der
Fenstermitte in Fassadenebene. Die Zahlen oben lassen sich deshalb **nicht**
gegen die alten Werte halten — ein Fensterbezug wäre eine eigene Ausbaustufe.
Die Ausgabe nennt den Bezugspunkt bei jeder Zahl.

**Der Sonnenstand ist genähert.** Nachgemessen am höchsten Sonnenstand in
Köln, der sich von Hand rechnen lässt (90° − Breite ± Schiefe der Ekliptik):
an den Sonnenwenden stimmt er auf 0,01°, zur Tag- und Nachtgleiche weicht er
um 0,4° ab. In Zeit sind das wenige Minuten je Tagesrand.

Gerechnet wird für **einen Punkt, nicht für ein Fenster**, und es gilt alles,
was schon fürs Horizontprofil gilt: Bäume, Masten und Aufbauten fehlen.

Eine Beobachtung aus den Prüfungen, die in die Beratung gehört: Eine Wand im
Süden ist ein **Winterproblem**. Am 21. Juni steigt die Sonne in Köln auf
62,5° und damit über eine 40°-Wand hinweg; am 21. Dezember erreicht sie
15,6° und kommt gar nicht erst darüber. Wände in Ost und West kosten dagegen
ganzjährig, weil die Sonne dort flach durchläuft.

## Kacheln finden, Projektion, Formate

Wer die Daten von Hand holt (ohne Netz im Werkzeug, oder um zu sehen, was
`holen.py` tut), braucht drei Dinge:

**Der Kachelname ist die Koordinate.** `LoD2_32_355_5654_1_NW.gml` heißt
Rechtswert 355 km, Hochwert 5654 km in UTM32. Die richtige Kachel findet man,
indem man die UTM32-Koordinate des Grundstücks auf ganze Kilometer abrundet.
Liegt das Grundstück auf einer Kachelgrenze, braucht es beide — `--lod2` nimmt
mehrere Dateien.

**DGM1 gibt es nur noch als GeoTIFF.** Die frühere XYZ-Variante wird nicht mehr
angeboten; der Dateiname enthält das Erfassungsjahr
(`dgm1_32_356_5650_1_nw_2022.tif`). `sitecontext/geotiff.py` liest sie — ohne
GDAL, nur Standardbibliothek: unkomprimiert, LZW oder Deflate, 32-Bit-Gleitkomma,
streifen- oder kachelweise. Alles andere bricht mit einer Ansage ab statt mit
einer falschen Zahl. `--dgm` nimmt mehrere Kacheln, wenn das Grundstück auf
einer Kachelgrenze liegt.

Ohne DGM nähert `kontext.py` die Geländehöhe aus den nächstgelegenen
LoD2-Firsthöhen und schreibt das als Herkunft in die Datei. Der Unterschied ist
nicht akademisch: an einem Pilotgrundstück lag die Näherung gut 20 cm neben
der gemessenen Höhe — Zentimeter, die direkt in die Gebäudehöhe über dem
Bezugspunkt durchschlagen.

**WGS84 geht nicht.** Liegt eine GeoJSON-Datei in Grad statt in Metern, bricht
`kontext.py` ab — Flächen wären sonst falsch. Umprojizieren geht in QGIS (Layer
speichern unter, KBS auf EPSG:25832) oder mit `ogr2ogr`.

**Wohin die Dateien gehören:** in den Projektordner, nicht in dieses Repo. Die
Rohkacheln werden nicht versioniert (`.gitignore`): sie sind identisch neu
ladbar, und ihre Herkunft steht mit URL, Stand und SHA-256 in `quellen.json`.
Ein Zeitpunktabzug wie ein WFS-Ergebnis lässt sich dagegen nicht reproduzieren
und wird versioniert — im privaten Projektrepo.

## Gebietscache

```bash
python3 holen.py --flurstueck grundstueck.geojson \
    --cache ~/firnstack/kacheln --cache-budget 2000
```

Ein Lauf braucht je 1-km-Kachel eine LoD2-Datei (5–8 MB) und eine DGM1-Kachel
(rund 8 MB). Für ein Projekt fällt das einmal an. Für einen Dienst, den mehrere
Leute benutzen, fällt es je **Besucher** an — und zwar bei einem offenen Dienst
des Landes NRW, den wir selbst benutzen. Zehn Leute, die dieselbe Kölner Straße
eingeben, laden dieselben 16 MB zehnmal.

Der Cache ist ein flacher Ordner. Der Dateiname der amtlichen Kachel ist der
Schlüssel; er ist landesweit eindeutig, weil Produkt, Kachel und Erfassungsjahr
darin stecken. Wann eine Kachel zuletzt gebraucht wurde, steht in ihrer
Änderungszeit — damit gibt es keine Indexdatei, die zwei gleichzeitige Läufe
gegeneinander schreiben könnten, und nichts, was nach einem Absturz aufzuräumen
wäre. Ist das Budget überschritten, fallen die am längsten ungenutzten Kacheln
heraus.

In den Arbeitsordner wird **verlinkt, nicht kopiert**: derselbe Inhalt, kein
zweites Mal auf der Platte. Verschwindet der Arbeitsordner, bleibt die Kachel im
Cache; räumt der Cache auf, behält ein laufender Vorgang seine Datei. Liegen
beide auf verschiedenen Dateisystemen, wird kopiert.

**Was nicht in den Cache kommt, und warum.** Die ALKIS-Abfragen. Sie werden mit
der Bounding Box des Flurstücks gestellt — ein zwischengespeichertes Ergebnis
wäre die dauerhafte Notiz, dass jemand nach diesem Grundstück gefragt hat, auch
wenn der Inhalt öffentlich ist. Eine 1-km-Kachel enthält ein paar hundert
Grundstücke und sagt nichts darüber aus, wer sie angefragt hat. Was gecacht
wird, entscheidet nicht die Dateigröße, sondern die Körnigkeit.

Offen bleibt damit, dass die drei ALKIS-Abfragen je Lauf an den Landesdienst
gehen. Kachelweise abzufragen wäre der Weg, der dieselbe Körnigkeit hätte —
dafür müsste die Abfrage seitenweise laufen, weil eine dichte Stadtkachel die
Grenze von 2000 Objekten je Antwort reißen kann.

## Grundstücksmarktdaten — amtliche Zahlen ohne Geometrie

```bash
python3 holen.py --flurstueck grundstueck.geojson --grundstuecksmarktdaten
python3 grundstuecksmarktdaten.py --daten ../daten \
    --grundstueck grundstueck.geojson --objektart mfh
```

Rund 200 KB CSV für ganz NRW, jährlich fortgeschrieben, dl-de/zero-2-0. Zwei
Werte daraus sind für eine Machbarkeitsstudie mehr wert als alles andere:

* **Der Neubaupreis für Eigentumswohnungen.** Der Immobilienrichtwert ist ein
  Lagewert für ein Standardobjekt — wir schreiben selbst in seinen Vorbehalt,
  dass er für einen Neubau in der Regel zu niedrig ist. Hier steht der
  Durchschnittspreis der tatsächlichen **Neubau**-Kauffälle, mit Fallzahl.
  Köln 2025: 6.490 €/m² Wohnfläche aus 26 Fällen, gegen 3.450 €/m² beim
  Richtwert.
* **Der Liegenschaftszinssatz** samt Miete, Bewirtschaftungskostenanteil und
  Rest-/Gesamtnutzungsdauer — die komplette Ertragswertseite für die Variante
  „halten".

**Der Preis steht im Kopf jeder Auskunft: dieser Datensatz kennt keine
Geometrie.** Er ist nach Gemeindeschlüssel (AGS) geschlüsselt. Ein
Bodenrichtwert gilt für eine Zone, in der der Punkt liegt — deshalb
`festgesetzt`. Ein Gemeindedurchschnitt wird auf dieses Grundstück nur
**übertragen** — deshalb `abgeleitet`, auch wenn die Zahl amtlich ist. In Köln
liegen zwischen Hahnwald und Chorweiler Welten, und der Durchschnitt beschreibt
keinen von beiden.

**Und die Abdeckung ist dünn.** Von 428 Gemeinden führen nur 160 einen
Neubaupreis für Eigentumswohnungen, nur 76 einen Baulandpreis für den
Geschosswohnungsbau, und Liegenschaftszinssätze gibt es überhaupt nur für 72
Berichtseinheiten. Wo nichts steht, steht statt der Fallzahl eines von drei
Zeichen: `-`, `*` oder `.`. Welches was bedeutet, sagt die mitgelieferte
Erläuterung nicht; belegt ist nur, dass dann kein Wert veröffentlicht wird.
Dieses Modul gibt das Zeichen weiter, statt es zu deuten — und macht daraus
unter keinen Umständen eine Null.

## Prüfen

Drei Läufe, die verschiedene Fragen beantworten.

```bash
python3 pruefe.py            # die Leser — ohne Netz, ohne Download, ~2 Sekunden
python3 pruefe_dienste.py    # die Dienste — braucht Netz, lädt unter 1 MB
python3 pruefe_landesweit.py # die Bestände — braucht die Dateien und geopandas
```

`pruefe.py` baut sich seine Prüffälle selbst: ein Shapefile mit einem Loch, ein
zu kurzer Dateikopf, ein Punkt-Shapefile, wo Flächen erwartet werden,
überlappende Richtwertzonen, drei Schreibweisen derselben Straße. Er prüft, was
**wir** geschrieben haben, und läuft deshalb überall.

`pruefe_dienste.py` prüft das andere Ende: antworten die amtlichen Dienste so,
wie das Werkzeug es erwartet? Er fragt Gebäudereferenz, Liegenschaftskataster,
ALKIS-WFS, das BORIS-Verzeichnis und den BORIS-Kartendienst mit einer bekannten
Adresse ab (Kölner Dom) und vergleicht den Punkt mit einem Sollwert. Das
220-MB-Archiv wird dabei nur nachgeschlagen, nicht geladen.

`pruefe_landesweit.py` schließt die Lücke, durch die drei Fehler gegangen sind:
in Münster passte kein Dateiname auf die erwarteten Muster, bei „Weiler" stand
ein `leg_cd` mit dem Inhalt „D" als Verordnungsdatum, und die
Hochwassergefahrenkarten hießen auf dem Server nach § 74 Abs. 2 WHG und nicht
nach den Kürzeln des Kartendienstes. Jedes Mal war die Annahme über die Quelle
falsch, die Prüfvorlage aus derselben Annahme gebaut, und `pruefe.py` grün.

Der Lauf bestimmt zu jeder Fläche des Landesbestandes einen Punkt, der sicher
in ihr liegt, und fragt: findet das Werkzeug dort diese Fläche? Die Antwort
steht in der Geometrie, bevor gefragt wird. Die Punkte zieht `geopandas`, die
Abfrage läuft über den Shapefile-Leser der Standardbibliothek — zwei
unabhängige Lesarten derselben Datei, dieselbe Rolle, die sonst der
Kartendienst spielt, nur ohne Netz. Zusätzlich wird gezählt, welche
Pflichtangaben lesbar herauskommen: ein Feld, das in keinem einzigen Satz etwas
liefert, ist in aller Regel falsch benannt.

`geopandas` gehört nicht zu den Abhängigkeiten der Module — nur zu denen dieses
Laufs. Fehlt es, wird der Lauf übersprungen und nicht etwa bestanden.

Die Trennung ist Absicht. Scheitert der erste Lauf, ist ein Fehler im Code.
Scheitert nur der zweite, hat sich ein Dienst geändert oder es fehlt das Netz —
und die Ausgabe sagt, welches von beidem. Scheitert der dritte, stimmt die
Annahme über den Bestand nicht mehr.

## Was hier bewusst nicht passiert

* **Keine Regel-Auslegung.** Was eine GRZ von 0,4 für dieses Grundstück
  bedeutet, ob eine Baugrenze gilt, ob sich ein Vorhaben einfügt — das ist
  Rechtsanwendung und gehört zum Menschen, nicht in ein Beschaffungswerkzeug.
* **Kein Live-Abruf zur Laufzeit.** Daten werden einmal geholt und als
  Artefakt mit Abrufdatum und Hash festgeschrieben. Sonst rechnet man morgen
  gegen andere Daten als heute und merkt es nicht.
* **Keine Bewertung.** Kalkulationen, Preise, Restwerte gehören nicht in diese
  Dateien. Der **Bodenrichtwert** ist die Ausnahme, die die Regel bestätigt: er
  ist kein Wert, den wir ermitteln, sondern einer, den der Gutachterausschuss
  nach § 196 BauGB veröffentlicht — Open Data wie das Flurstück daneben. Geholt
  wird die amtliche Angabe samt Stichtag und Herkunft; was sie für *dieses*
  Grundstück bedeutet, entscheidet sie nicht. Die Rückwärtsrechnung auf einen
  tragbaren Kaufpreis liegt in `stack-suite`, nicht hier.

## Herkunft der Zahl, nicht nur die Zahl

Beim Bodenrichtwert hängt die Herkunft am Weg, und zwar so:

| Weg | Was es ist | Herkunft (DR-0020) |
|---|---|---|
| `--shape` | amtliches Shapefile, Punkt-in-Fläche, SHA-256 der Datei im Ergebnis | `festgesetzt` |
| `--wms` | Auskunft eines Kartendienstes an einem Bildpunkt zu einem Zeitpunkt | `abgeleitet` |

Das ist keine Förmelei. Wer einen maximal tragbaren Grundstückspreis auf einen
Bodenrichtwert stützt, muss ein halbes Jahr später zeigen können, woher die Zahl
kam. Ein Screenshot eines Kartendienstes leistet das nicht, eine gehashte Datei
schon. Welche Attributfelder gefunden wurden, steht als `feldzuordnung` im
Ergebnis — das Datenmodell schreibt sie je nach Abgabeform unterschiedlich, also
wird gesucht und offengelegt statt geraten.

## Stand

v0.2 — in Benutzung an einem echten Standort, noch nicht
veröffentlicht. Die Dienste sind gegen die Live-Endpunkte von
`opengeodata.nrw.de` und `wfs.nrw.de` erprobt; andere Bundesländer haben andere
Dienste und sind nicht abgedeckt.
