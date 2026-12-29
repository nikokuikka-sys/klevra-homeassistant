"""🚨 Radio hälytyksessä (radio.py, docs/RADIO.md). Oma pieni tiedosto: paloturva.py ei saa riippua Music Assistantin liitoksen koodista."""
from __future__ import annotations

import logging
import re
import time

_LOGGER = logging.getLogger(__name__)

LAHDE = "radiobrowser"
_TUNNUS = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
_URI = re.compile(rf"{LAHDE}(?:--[A-Za-z0-9_-]{{1,40}})?://radio/({_TUNNUS.pattern})")


def uri(x):
    """Kanavan osoite Klevran muodossa, tai None (muu lähde, muu kuin tunnus)."""
    m = _URI.fullmatch(x) if isinstance(x, str) else None
    return f"{LAHDE}://radio/{m[1]}" if m else None


def on_radio(media_id) -> bool:
    """Onko soitettava sisältö radiokanava?"""
    return uri(media_id) is not None or str(media_id or "").startswith("library://radio/")


class Radiotauko:
    """Hälytys pysäyttää radion, eikä radio ala sen jälkeen itsestään (Niko 28.12.2026).

    Kaksi asiaa käynnistäisi sen uudelleen: Music Assistant jatkaa soittoa oman kuulutuksensa jälkeen, ja kaiutinlisäosa palauttaa kaiuttimen
    Music Assistantille hälytyksen loputtua. Pysäytetty jono ei jatku kummastakaan. Kuulutus on voinut ehtiä alkaa ennen pysäytystä, joten tilaa
    katsotaan sekunnin välein koko hälytyksen ajan ja vielä VARTIO_S sen jälkeen.

    🔴 Klevra ei odota pysäytystä: kuulutus lähetetään heti, eikä virhe täällä vaikuta hälytykseen. Radiota soittavassa soittimessa Music Assistant
    ajaa pysäytyksen ja kuulutuksen samassa jonossa. Ensimmäinen pysäytys lähtee juuri ennen kuulutusta, joten kuulutus alkaa siinä soittimessa vasta
    pysäytyksen jälkeen (Google Cast -ryhmässä muutama sekunti). Muut soittimet eivät odota.
    🔴 Hälytyksen jälkeen käyttäjä saa käynnistää radion heti: soittokomento lopettaa vartioinnin. Muu musiikki kuin radio jää ennalleen.
    """

    VARTIO_S, UUSINTA_S = 30, 3

    def __init__(self, hass, kello=time.monotonic):
        self.hass, self._kello = hass, kello
        self._loppuu = None              # vartiointi päättyy; None = ei hälytystä eikä vartiointia
        self._pysaytetyt = {}            # soitin → milloin pysäytys viimeksi lähti

    def soivat(self):
        """Music Assistantin soittimet, joissa on radio päällä."""
        return [t.entity_id for t in self.hass.states.async_all("media_player")
                if t.state in ("playing", "buffering") and on_radio(t.attributes.get("media_content_id"))]

    def halytys(self):
        """Hälytys on päällä: radio seis. Kutsutaan alussa ja sekunnin välein."""
        self._loppuu = self._kello() + self.VARTIO_S
        self._pysayta(self.soivat())

    def sekunti(self):
        """Hälytyksen jälkeen: vain ne soittimet, joiden radio pysäytettiin."""
        if self._loppuu is None:
            return
        if self._kello() >= self._loppuu:
            self.vapauta()
            return
        self._pysayta([e for e in self.soivat() if e in self._pysaytetyt])

    def vapauta(self):
        self._loppuu, self._pysaytetyt = None, {}

    def kaynnistetty(self, domain, palvelu, tiedot, halytys):
        """Palvelukutsu: käyttäjän uusi soitto hälytyksen jälkeen lopettaa vartioinnin."""
        from .soittovuoro import on_kuulutus

        if not halytys and self._loppuu is not None and domain in ("media_player", "music_assistant") \
                and palvelu in ("play_media", "media_play", "media_play_pause", "transfer_queue") and not on_kuulutus(domain, palvelu, tiedot):
            self.vapauta()

    def _pysayta(self, soittimet):
        nyt = self._kello()
        for e in soittimet:
            if nyt - self._pysaytetyt.get(e, -1e9) < self.UUSINTA_S:
                continue
            self._pysaytetyt[e] = nyt
            self.hass.async_create_task(self._seis(e))

    async def _seis(self, e):
        try:
            await self.hass.services.async_call("media_player", "media_stop", {"entity_id": e}, blocking=True)
        except Exception as v:  # noqa: BLE001 — seuraava kierros yrittää uudelleen
            _LOGGER.warning("Klevra-radio: radiota ei saatu pysäytettyä hälytyksessä (%s)", type(v).__name__)
