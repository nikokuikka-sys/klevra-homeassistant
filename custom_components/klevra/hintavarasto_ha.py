"""💶 Kodin hintavarasto, Home Assistant -kerros (HALLINTA 142, varattu). Säännöt: hintavarasto.py.

Levylle HA:n omaan varastoon (`.storage/klevra.hinnat`): hinnat säilyvät uudelleenkäynnistyksen yli, ja ohjaus toimii ilman palvelinta niin pitkälle
kuin hintoja on. Koti ei hae hintoja itse eikä tämä kerros kutsu yhtään palvelua.

Lukijat (pörssiohjaus, älylataus, latauskirja): `h = hass.data["klevra_hinnat"]`
  h.hinta(t) · h.vali(alku, loppu) · h.kattaa(alku, loppu) · h.tunti(t) · h.asti() · h.tila()
  peru = h.lisaa_kuuntelija(async_fn)   # kutsutaan, kun uusia hintoja on tallennettu; peru() poistaa kuuntelijan
"""
from __future__ import annotations

import asyncio
import logging
import time

from homeassistant.helpers.storage import Store

from .hintavarasto import Hintavarasto, HintaVirhe  # noqa: F401

_LOGGER = logging.getLogger(__name__)
HINTA_AVAIN = "klevra_hinnat"
KUUNTELIJA_S = 10


class HintaHallinta:
    def __init__(self, hass):
        self.hass = hass
        self._varasto = Store(hass, 1, "klevra.hinnat")
        self.v = Hintavarasto()
        self._kuuntelijat = []
        self._toimitus = []
        self._tyot = set()

    async def lataa(self):
        self.v = Hintavarasto(await self._varasto.async_load())

    # ── luku (muistista, synkroninen) ──
    def hinta(self, t):
        return self.v.hinta(t)

    def vali(self, alku, loppu):
        return self.v.vali(alku, loppu)

    def kattaa(self, alku, loppu):
        return self.v.kattaa(alku, loppu)

    def tunti(self, t):
        return self.v.tunti(t)

    def asti(self, nyt=None):
        return self.v.asti(time.time() if nyt is None else nyt)

    def tila(self, nyt=None):
        return self.v.tila(time.time() if nyt is None else nyt)

    def lisaa_kuuntelija(self, fn):
        self._kuuntelijat.append(fn)

        def peru():
            if fn in self._kuuntelijat:
                self._kuuntelijat.remove(fn)
        return peru

    def lisaa_toimituskuuntelija(self, fn):
        """async fn({vartin alku: snt}) jokaisesta toimituksesta: myös hinnat, jotka ovat liian vanhoja varastoon tai eroavat tallessa olevasta
        (latauskirja: vanhat kuukaudet ja hintalähteen korjaukset)."""
        self._toimitus.append(fn)

        def peru():
            if fn in self._toimitus:
                self._toimitus.remove(fn)
        return peru

    # ── 🔮 ennuste: erillään julkaistuista hinnoista, vain pörssiohjauksen ja älylatauksen alustavaan suunnitelmaan ──
    def ennuste(self, alku, loppu):
        return self.v.ennuste(alku, loppu, time.time())

    def ennuste_tila(self, nyt=None):
        return self.v.ennuste_tila(time.time() if nyt is None else nyt)

    async def aseta_ennuste(self, tiedot):
        tiedot = tiedot or {}
        r = self.v.aseta_ennuste(tiedot.get("tunnit"), time.time(), haettu=tiedot.get("haettu"), versio=tiedot.get("versio"))
        await self._varasto.async_save(self.v.tallennettava())
        await self._kerro([(k, ()) for k in list(self._kuuntelijat)])
        return {**r, **self.ennuste_tila()}

    async def _kerro(self, kutsut):
        """Kaikki kuuntelijat samaan aikaan. 🔴 Yhden virhe tai jumi ei estä muita: odotetaan enintään KUUNTELIJA_S, ja hidas jatkaa taustalla."""
        async def yksi(k, arvot):
            try:
                await k(*arvot)
            except Exception:  # noqa: BLE001 — yhden lukijan virhe ei saa estää muita eikä hintojen tallennusta
                _LOGGER.exception("hintavaraston kuuntelija kaatui")
        tyot = {asyncio.ensure_future(yksi(k, a)) for k, a in kutsut}
        if not tyot:
            return
        self._tyot |= tyot   # viite säilyy, kunnes työ on valmis
        for t in tyot:
            t.add_done_callback(self._tyot.discard)
        _valmiit, hitaat = await asyncio.wait(tyot, timeout=KUUNTELIJA_S)
        if hitaat:
            _LOGGER.warning("hintavaraston kuuntelija on hidas, jatkuu taustalla: %s kpl", len(hitaat))

    # ── kirjoitus (vain hallinnan `hinnat_aseta`) ──
    async def aseta(self, tiedot):
        tiedot = tiedot or {}
        r = self.v.aseta(tiedot.get("hinnat"), time.time(), haettu=tiedot.get("haettu"), lahde=tiedot.get("lahde"))
        await self._varasto.async_save(self.v.tallennettava())
        toimitus = {t: float(h) for t, h in tiedot.get("hinnat") or []}
        await self._kerro([(k, ()) for k in list(self._kuuntelijat) if r["uusia"]] + [(k, (toimitus,)) for k in list(self._toimitus) if toimitus])
        return {**r, **self.tila()}
