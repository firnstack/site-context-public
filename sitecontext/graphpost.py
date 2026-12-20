"""Eine E-Mail über Microsoft Graph `sendMail` verschicken, angemeldet mit Zertifikat.

Gemeinsamer Baustein für die Dienste, die Mail verschicken. Bis zum
19.12.2026 lag dieser Teil im Kontaktformular eines Dienstes, und ein
zweiter Dienst importierte ihn von dort: Dienst importierte Dienst, beide
Deploys hingen aneinander. Jetzt liegt hier nur, was beide brauchen —
Einrichtung lesen, Anmeldung, Senden. Was in der Nachricht steht, wer sie
bekommt und wie oft jemand senden darf, entscheidet der Dienst.

Lizenz: Apache-2.0 wie das ganze Repo. Der Code stand vorher unter EUPL-1.2
und wurde vom Rechteinhaber für diesen Umzug umlizenziert.

**Anmeldung mit Zertifikat, nicht mit Geheimnis.** Microsoft rät von
Client-Geheimnissen im Betrieb ab und empfiehlt Zertifikate
(Microsoft Learn, „how-to-add-credentials“). Der private Schlüssel bleibt
auf der Maschine des Dienstes; nach Entra geht nur das öffentliche
Zertifikat. Die Anmeldung ist eine kurze, signierte Assertion (Microsoft
Learn, „certificate-credentials“: PS256, `x5t#S256`, aud = Token-Endpunkt,
iss = sub = Client-ID, exp höchstens 10 Minuten nach nbf). Signiert wird mit
`openssl`, weil die Standardbibliothek kein RSA kann.

**Was hier nicht steht:** Postfächer, Mandanten, Pfade. Die Einrichtung ist
eine Datei mit `schluessel: wert` je Zeile, die der Dienst angibt und die
nicht ins Repo gehört. Fehlermeldungen nennen nie Inhalt, Adresse oder URL —
Mailtexte können Anmeldelinks tragen, und Protokolle werden gelesen.

Nur Standardbibliothek und `openssl`.
"""
from __future__ import annotations

import base64
import hashlib
import json
import re
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

#: Ohne diese Felder kann nicht angemeldet und nicht gesendet werden. Ein
#: Dienst verlangt mehr (z. B. einen festen Empfänger) über `lade(pflicht=…)`.
PFLICHT = ("tenant", "client_id", "absender", "schluessel", "zertifikat")
ANMELDUNG = "https://login.microsoftonline.com"
GRAPH = "https://graph.microsoft.com"
ADRESSE = re.compile(r"^[^@\s<>\"',;]{1,64}@[A-Za-z0-9.-]{1,253}\.[A-Za-z]{2,}$")


class GraphFehler(Exception):
    """Anmeldung oder Versand misslungen. Die Meldung nennt nie Inhalt, Adresse oder URL."""


# ------------------------------------------------------------ Einrichtung ---

def lies_einfach(pfad: Path) -> dict:
    """`schluessel: wert` je Zeile; Kommentare mit #. Mehr braucht die Datei nicht."""
    raus = {}
    for zeile in Path(pfad).read_text(encoding="utf-8").splitlines():
        zeile = zeile.split("#", 1)[0].strip()
        if ":" not in zeile:
            continue
        name, _, wert = zeile.partition(":")
        raus[name.strip()] = wert.strip().strip('"').strip("'")
    return raus


def lade(pfad: Path | str | None, pflicht: tuple[str, ...] = PFLICHT,
         adressen: tuple[str, ...] = ("absender",)) -> tuple[dict | None, str]:
    """Die Einrichtung — oder None und der Grund (ohne Werte).

    `pflicht`: Felder, die gesetzt sein müssen. `adressen`: Felder, die eine
    E-Mail-Adresse sein müssen.
    """
    if not pfad:
        return None, "keine Einrichtung angegeben"
    pfad = Path(pfad)
    if not pfad.exists():
        return None, f"{pfad.name} fehlt"
    try:
        k = lies_einfach(pfad)
    except (OSError, UnicodeDecodeError):
        return None, f"{pfad.name} nicht lesbar"
    fehlt = [n for n in pflicht if not k.get(n)]
    if fehlt:
        return None, "es fehlt: " + ", ".join(fehlt)
    for n in adressen:
        if not ADRESSE.match(k[n]):
            return None, f"{n} ist keine E-Mail-Adresse"
    for n in ("schluessel", "zertifikat"):
        if not Path(k[n]).is_file():
            return None, f"{n}: Datei fehlt oder nicht lesbar"
    k.setdefault("anmeldung", ANMELDUNG)
    k.setdefault("graph", GRAPH)
    for n in ("anmeldung", "graph"):
        teile = urllib.parse.urlsplit(k[n])
        # Klartext nur zum eigenen Rechner (Gegendienst im Prüflauf).
        if not (teile.scheme == "https" or (teile.scheme == "http"
                                              and teile.hostname == "127.0.0.1")):
            return None, f"{n} muss https sein"
    return k, "eingerichtet"


# ------------------------------------------------------------- Anmeldung ---

def _b64u(roh: bytes) -> str:
    return base64.urlsafe_b64encode(roh).rstrip(b"=").decode()


def zertifikat_der(pem: str) -> bytes:
    """Das DER des ersten Zertifikats in einer PEM-Datei."""
    m = re.search(r"-----BEGIN CERTIFICATE-----(.+?)-----END CERTIFICATE-----", pem, re.S)
    if not m:
        raise GraphFehler("Zertifikat nicht lesbar")
    return base64.b64decode("".join(m.group(1).split()))


def assertion(einrichtung: dict, jetzt: float | None = None) -> str:
    """Die signierte Client-Assertion (JWT, PS256) für den Token-Endpunkt."""
    jetzt = int(jetzt if jetzt is not None else time.time())
    der = zertifikat_der(Path(einrichtung["zertifikat"]).read_text(encoding="ascii"))
    kopf = {"alg": "PS256", "typ": "JWT", "x5t#S256": _b64u(hashlib.sha256(der).digest())}
    inhalt = {"aud": f"{einrichtung['anmeldung']}/{einrichtung['tenant']}/oauth2/v2.0/token",
              "iss": einrichtung["client_id"], "sub": einrichtung["client_id"],
              "jti": str(uuid.uuid4()), "nbf": jetzt, "iat": jetzt, "exp": jetzt + 300}
    signiert = (_b64u(json.dumps(kopf, separators=(",", ":")).encode()) + "."
                + _b64u(json.dumps(inhalt, separators=(",", ":")).encode()))
    try:
        p = subprocess.run(["openssl", "dgst", "-sha256", "-sign", einrichtung["schluessel"],
                            "-sigopt", "rsa_padding_mode:pss", "-sigopt", "rsa_pss_saltlen:32"],
                           input=signiert.encode(), capture_output=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        raise GraphFehler("openssl nicht ausführbar") from None
    if p.returncode != 0 or not p.stdout:
        raise GraphFehler("Signatur misslungen")
    return signiert + "." + _b64u(p.stdout)


def textnachricht(an: str, betreff: str, inhalt: str,
                  antwort_an: str | None = None) -> dict:
    """Der Körper für `sendMail`: reiner Text, ein Empfänger, nicht in „Gesendet“.

    Der Betreff ist in Microsofts Nachrichtenverfolgung sichtbar; er sollte
    nichts über Kunden oder Besucher sagen. Das entscheidet der Dienst.
    """
    nachricht = {"subject": betreff,
                 "body": {"contentType": "Text", "content": inhalt},
                 "toRecipients": [{"emailAddress": {"address": an}}]}
    if antwort_an:
        nachricht["replyTo"] = [{"emailAddress": {"address": antwort_an}}]
    return {"message": nachricht, "saveToSentItems": False}


class Versand:
    """Token holen (im Arbeitsspeicher, bis kurz vor Ablauf) und senden."""

    def __init__(self, einrichtung: dict):
        self.e = einrichtung
        self._token: tuple[str, float] | None = None
        self._sperre = threading.Lock()

    def _anfrage(self, url: str, daten: bytes, kopf: dict) -> tuple[int, bytes]:
        try:
            with urllib.request.urlopen(urllib.request.Request(url, data=daten, headers=kopf),
                                        timeout=30) as a:
                return a.status, a.read()
        except urllib.error.HTTPError as x:
            return x.code, b""
        except (urllib.error.URLError, OSError):
            # Bewusst ohne URL und ohne Text: nichts aus der Anfrage ins Protokoll.
            raise GraphFehler("Dienst nicht erreichbar") from None

    def token(self) -> str:
        with self._sperre:
            if self._token and self._token[1] > time.time() + 60:
                return self._token[0]
            koerper = urllib.parse.urlencode({
                "client_id": self.e["client_id"], "scope": f"{GRAPH}/.default",
                "client_assertion_type": "urn:ietf:params:oauth:client-assertion-type:jwt-bearer",
                "client_assertion": assertion(self.e), "grant_type": "client_credentials"}).encode()
            code, roh = self._anfrage(
                f"{self.e['anmeldung']}/{self.e['tenant']}/oauth2/v2.0/token", koerper,
                {"Content-Type": "application/x-www-form-urlencoded"})
            if code != 200:
                raise GraphFehler(f"Anmeldung abgelehnt ({code})")
            try:
                d = json.loads(roh)
                self._token = (d["access_token"], time.time() + float(d.get("expires_in", 0)))
            except (ValueError, KeyError):
                raise GraphFehler("Anmeldung: Antwort unlesbar") from None
            return self._token[0]

    def sende(self, koerper: dict) -> None:
        """Einen fertigen `sendMail`-Körper aus dem Absenderpostfach verschicken."""
        url = f"{self.e['graph']}/v1.0/users/{urllib.parse.quote(self.e['absender'])}/sendMail"
        code, _ = self._anfrage(url, json.dumps(koerper).encode(),
                                {"Authorization": f"Bearer {self.token()}",
                                 "Content-Type": "application/json"})
        if code != 202:
            raise GraphFehler(f"Versand abgelehnt ({code})")
