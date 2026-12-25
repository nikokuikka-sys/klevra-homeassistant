"""🛟 Laturin katkosuoja, Home Assistant -kerros. Säännöt: laturivahti.py. Tila `.storage/klevra.laturivahti`.
Lokiin vain entiteetti ja ampeerit; laukeaminen näkyy rivinä «laturivahti … laski minimiin»."""
from datetime import timedelta
import logging
import time

from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.storage import Store

from .kuormanhallinta_ha import KUORMA_AVAIN
from .lataus_aikataulu_ha import LATAUS_AVAIN
from .laturivahti import Laturivahti

_LOGGER = logging.getLogger(__name__)
VAHTI_AVAIN = "klevra_laturivahti"
TICK_S = 10


class LaturivahtiHa:
    def __init__(self, hass):
        self.hass = hass
        self._varasto = Store(hass, 1, "klevra.laturivahti")
        self.v = Laturivahti()
        self._purut = []

    async def lataa(self):
        self.v = Laturivahti(await self._varasto.async_load(), time.monotonic())
        self._purut.append(async_track_time_interval(self.hass, self._tick, timedelta(seconds=TICK_S)))

    def lopeta(self):
        for p in self._purut:
            p()
        self._purut = []

    async def vastaus(self, data):
        """Jokainen palvelimen onnistunut vastaus uusii tai purkaa luvan."""
        if self.v.paivita((data or {}).get("laturivahti"), time.monotonic()):
            await self._varasto.async_save(self.v.talteen())

    def katto(self, virta_eid):
        return self.v.katto(virta_eid, time.monotonic())

    async def _tick(self, _nyt):
        lataus = self.hass.data.get(LATAUS_AVAIN)
        if lataus is None:
            return
        kuorma = self.hass.data.get(KUORMA_AVAIN)
        ennen = self.v.talteen()
        # Paikallinen kuormanhallinta ohjaa: ei toista ohjaajaa, eikä vahti merkitse itseään lauenneeksi.
        toimet = self.v.tick(time.monotonic(), lataus.laite, (lambda e: e in kuorma.k.a) if kuorma is not None else None)
        for _laji, eid, arvo in toimet:
            try:
                await self.hass.services.async_call(eid.split(".", 1)[0], "set_value", {"entity_id": eid, "value": arvo}, blocking=True)
                _LOGGER.warning("laturivahti %s laski minimiin %s A: palvelimesta ei kuulunut", eid, arvo)
            except Exception as e:  # noqa: BLE001 — uusitaan VARMISTUS_S kuluttua, eikä epäonnistunut kutsu kuluta yritystä
                self.v.epaonnistui(eid)
                _LOGGER.warning("laturivahti %s epäonnistui: %s", eid, type(e).__name__)
                continue
            for r_eid, r in lataus.a.a.items():        # aikataulu ei saa tulkita tätä käsin-muutokseksi
                od = r.get("odotettu")
                if r_eid == eid and od:
                    od["virta"], od["aika"], od["vahvistettu"] = arvo, time.time(), False
        if self.v.talteen() != ennen:
            await self._varasto.async_save(self.v.talteen())
