"""🔐 LAITEKOHTAISET VAIN LUKU -AVAIMET (Home 10 ja Home 6, Home 1 22.12.2026; klevra-home docs, «Ohjauspaneeli suoraan Home Assistantiin»).

Seinätaulu lukee kodin tilat ja energiahistorian suoraan kotiverkosta. Kotiverkon yhteys on http, joten:
  · Avain (32 satunnaista tavua) ei kulje pyynnössä. Pyyntö allekirjoitetaan: HMAC-SHA256(avain, "GET\\n" polku_ja_kysely "\\n" aika "\\n" kerta).
  · Pyyntö kelpaa kerran ja ±120 s. Kaapattua pyyntöä ei voi toistaa.
  · Vastaus allekirjoitetaan: HMAC(avain, kerta "\\n" runko), joten taulu tietää vastauksen tulevan omasta kodista. Sisältö on selväkielistä.
  · 🔴 Avaimella EI voi ohjata: se kelpaa vain GET-lukuun (lahi.py), ja POST vastaa 403.
  · Jokaisella laitteella on oma avain. Poisto tai uusi luonti mitätöi vanhan heti.
🔴 Omat toimintonsa (`lahi_laiteavain`, `lahi_laiteavain_poista`), ei `lahi_yhteys`-toiminnon kenttä: vanha lisäosa ohittaisi tuntemattoman kentän ja
antaisi taululle kodin yhteisen avaimen, jolla voi ohjata.
Väärä allekirjoitus ei lukitse avainta: tunniste kulkee selväkielisenä, joten kuka tahansa verkossa voisi muuten sulkea taulun pois.
Puhdas lukuun ottamatta `lataa`- ja `_tallenna`-metodeja."""
from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets
import time

LAITEAVAIMET = "klevra_laiteavaimet"     # hass.data
LAITEAVAIN_TUKI = 1                      # `laiteavain: 1` GET /api/klevra/lahi -vastauksessa
O_LAITE, O_AIKA, O_KERTA, O_ALLEKIRJOITUS = "X-Klevra-Laite", "X-Klevra-Aika", "X-Klevra-Kerta", "X-Klevra-Allekirjoitus"
O_VASTAUS = "X-Klevra-Vastaus"
LAITE = re.compile(r"[a-z0-9-]{1,40}")
KERTA = re.compile(r"[0-9a-f]{32}")
AIKA = re.compile(r"[0-9]{1,11}")
AIKA_ERO_S = 120
KERTOJA_MAX = 3000                       # muistissa avainta kohden; 10 pyyntöä/s × 240 s = 2400
LAITTEITA_MAX = 20


class LaiteVirhe(Exception):
    """Syy koodina (laite_ei_kelpaa, laitteita_liikaa)."""


def allekirjoita(avain: bytes, *osat) -> str:
    """HMAC-SHA256 heksana rivinvaihdolla yhdistetyistä osista (str tai bytes)."""
    viesti = b"\n".join(o if isinstance(o, bytes) else str(o).encode() for o in osat)
    return hmac.new(avain, viesti, hashlib.sha256).hexdigest()


class Tunnistettu:
    """Hyväksytty pyyntö. `_tahti` on laitteen oma pyyntötahti (lahi._tahti_ok)."""

    def __init__(self, laite, avain, kerta, tahti):
        self.laite, self._avain, self._kerta, self._tahti = laite, avain, kerta, tahti

    def vastaus(self, runko: bytes) -> str:
        return allekirjoita(self._avain, self._kerta, runko or b"")


class Laiteavaimet:
    def __init__(self, hass=None):
        self.hass = hass
        self._store = None
        self.laitteet = {}               # laite → {avain_id, avain (base64), luotu}
        self._kerrat = {}                # avain_id → {kerta: vanhenee}
        self._tahdit = {}                # avain_id → [ajat]

    async def lataa(self):
        from homeassistant.helpers.storage import Store

        self._store = Store(self.hass, 1, "klevra.laiteavaimet", private=True)
        d = await self._store.async_load() or {}
        self.laitteet = {k: v for k, v in (d.get("laitteet") or {}).items()
                         if LAITE.fullmatch(str(k)) and isinstance(v, dict) and v.get("avain_id") and self._tavut(v) is not None}

    async def _tallenna(self):
        if self._store is not None:
            await self._store.async_save({"laitteet": self.laitteet})

    @staticmethod
    def _tavut(rivi):
        try:
            b = base64.b64decode(str(rivi.get("avain") or ""), validate=True)
        except ValueError:
            return None
        return b if len(b) == 32 else None

    def _unohda(self, laite):
        r = self.laitteet.pop(laite, None)
        if r:
            self._kerrat.pop(r["avain_id"], None)
            self._tahdit.pop(r["avain_id"], None)
        return r is not None

    async def luo(self, laite, nyt=None):
        """Uusi avain laitteelle; vanha mitätöityy. Palauttaa {avain_id, avain}. Avain annetaan vain tässä."""
        laite = laite if isinstance(laite, str) else ""
        if not LAITE.fullmatch(laite):
            raise LaiteVirhe("laite_ei_kelpaa")
        if laite not in self.laitteet and len(self.laitteet) >= LAITTEITA_MAX:
            raise LaiteVirhe("laitteita_liikaa")
        self._unohda(laite)
        r = {"avain_id": secrets.token_hex(8), "avain": base64.b64encode(secrets.token_bytes(32)).decode(), "luotu": int(nyt or time.time())}
        self.laitteet[laite] = r
        await self._tallenna()
        return {"avain_id": r["avain_id"], "avain": r["avain"]}

    async def poista(self, laite):
        laite = laite if isinstance(laite, str) else ""
        if not LAITE.fullmatch(laite):
            raise LaiteVirhe("laite_ei_kelpaa")
        poistui = self._unohda(laite)
        if poistui:
            await self._tallenna()
        return poistui

    def tarkista(self, otsakkeet, metodi, polku, nyt=None):
        """(Tunnistettu, None) tai (None, syy). Syyt: avain, aika, kerta, liikaa. Allekirjoitus tarkistetaan ensin: muista syistä kerrotaan vain oikealle avaimelle."""
        nyt = time.time() if nyt is None else nyt
        avain_id, aika, kerta = (str(otsakkeet.get(o) or "") for o in (O_LAITE, O_AIKA, O_KERTA))
        laite, rivi = next(((k, r) for k, r in self.laitteet.items() if hmac.compare_digest(r["avain_id"].encode(), avain_id.encode())), (None, None))
        avain = self._tavut(rivi) if rivi else bytes(32)
        odotettu = allekirjoita(avain, metodi, polku, aika, kerta)
        oikein = hmac.compare_digest(odotettu.encode(), str(otsakkeet.get(O_ALLEKIRJOITUS) or "").encode())
        if rivi is None or not oikein or metodi != "GET" or not KERTA.fullmatch(kerta) or not AIKA.fullmatch(aika):
            return None, "avain"
        if abs(nyt - int(aika)) > AIKA_ERO_S:
            return None, "aika"
        kerrat = {k: v for k, v in self._kerrat.get(avain_id, {}).items() if v >= nyt}
        self._kerrat[avain_id] = kerrat
        if kerta in kerrat:
            return None, "kerta"
        if len(kerrat) >= KERTOJA_MAX:   # ei unohdeta vanhoja: unohdettu kerta voitaisiin toistaa
            return None, "liikaa"
        kerrat[kerta] = int(aika) + AIKA_ERO_S + 1
        return Tunnistettu(laite, avain, kerta, self._tahdit.setdefault(avain_id, [])), None
