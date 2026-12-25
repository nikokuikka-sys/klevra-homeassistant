"""Skenejen (tilanteiden) paikallinen ajastus, Home Assistant -kerros (HALLINTA_VERSIO 118). Säännöt: skeneajastus.py.

Tila `.storage/klevra.skene_ajastus`-varastoon: joukko, kuittaukset ja viimeksi tarkistettu hetki säilyvät uudelleenkäynnistyksen yli.
Kierros 20 s välein. Lokiin vain tilanteen tunnus, hetki ja tulos (ei laitteita, ei sijaintia).
"""
from datetime import timedelta
import logging
import time

from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from . import suojatut
from .skeneajastus import SkeneAjastus, SkeneVirhe, sijainti_ok, suunnittele, tulos, RISKINIMI

_LOGGER = logging.getLogger(__name__)
SKENE_AVAIN = "klevra_skene_ajastus"


class SkeneHa:
    def __init__(self, hass):
        self.hass = hass
        self._varasto = Store(hass, 1, "klevra.skene_ajastus")
        self.a = SkeneAjastus()
        self._purut = []
        self._ajossa = False
        self.kuuntelijat = []        # sensor.py: joukko tai ajo muuttui
        from .tilanneautomaatio_ha import TilanneAutomaatiot

        self.automaatiot = TilanneAutomaatiot(hass, self)       # 🎬 HALLINTA 125

    async def lataa(self):
        self.a = SkeneAjastus(await self._varasto.async_load())
        self._purut.append(async_track_time_interval(self.hass, self._tick, timedelta(seconds=20)))
        from .const import DOMAIN

        async def _palvelu(kutsu):
            await self.automaatiot.aja(kutsu.data.get("tilanne"), kutsu.data.get("hetki"), kutsu.data.get("laukaisin"))

        self.hass.services.async_register(DOMAIN, "aja_tilanne", _palvelu)
        await self.automaatiot.aloita()          # ennen omaa kierrosta: katkon alku luetaan talletetusta hetkestä
        await self._aja()

    async def tallenna(self):
        await self._varasto.async_save(self.a.talteen())

    def _kerro(self):
        """Näyttö ei saa estää ajoa eikä kuittausta: kuuntelijan virhe jää tähän."""
        for k in list(self.kuuntelijat):
            try:
                k()
            except Exception:  # noqa: BLE001
                _LOGGER.exception("skene-ajastus: anturin päivitys epäonnistui")

    def lopeta(self):
        for p in self._purut:
            p()
        self._purut = []
        self.automaatiot.lopeta()

    def sijainti(self):
        c = self.hass.config
        return sijainti_ok(getattr(c, "latitude", None), getattr(c, "longitude", None))

    def aurinko(self, laji, paiva):
        """HA:n astral-laskenta (sama kuin sun.sun); None = ei nouse/laske sinä päivänä."""
        from homeassistant.helpers.sun import get_astral_event_date

        try:
            return get_astral_event_date(self.hass, laji, paiva)
        except Exception:  # noqa: BLE001
            return None

    # ── Pyynnöt (hallinta.py) ──────────────────────────────────────────

    async def aseta(self, tiedot):
        t = tiedot or {}
        tila = self.a.aseta(t.get("versio"), t.get("tilanteet"), time.time())
        await self.tallenna()
        _LOGGER.info("skene-ajastus versio %s, %s tilannetta", self.a.versio, len(self.a.tilanteet))
        self._kerro()
        return {**tila, "sijainti_asetettu": self.sijainti()}

    async def poista(self, tiedot):
        tila = self.a.poista((tiedot or {}).get("versio"))
        await self.tallenna()
        self._kerro()
        return {**tila, "sijainti_asetettu": self.sijainti()}

    def ajastetut(self):
        """Kaikki kodin ajastetut tilanteet näytölle: automaatiot ja vielä omassa ajastimessa olevat."""
        omat = {str(t["id"]) for t in self.a.tilanteet}
        return [*self.a.tilanteet, *(t for i, t in self.automaatiot.aikataulut.items() if i not in omat)]

    def kuvaus(self):
        return self.a.tila(self.sijainti())

    # ── Ajo ────────────────────────────────────────────────────────────

    async def _tick(self, _nyt=None):
        await self._aja()

    async def _aja(self):
        if self._ajossa:
            return
        self._ajossa = True
        try:
            nyt = dt_util.now()
            erat = self.a.erat(nyt, self.aurinko, self.sijainti())
            self.a.viimeksi = nyt.timestamp()
            await self._ajaa(erat)
            await self.tallenna()
        except Exception:  # noqa: BLE001
            _LOGGER.exception("skene-ajastus: kierros epäonnistui")
        finally:
            self._ajossa = False
        self._kerro()

    async def _ajaa(self, erat):
        self.a.alkoi(erat)
        for e in erat:
            await self._ajaa_era(e)

    def _riski(self, eid):
        s = self.hass.states.get(eid)
        return bool(RISKINIMI.search(eid) or RISKINIMI.search(str((s.attributes.get("friendly_name") if s else "") or "")))

    async def _ajaa_era(self, e):
        kutsut, ohitetut = suunnittele(e["toiminnot"], set(e["ohita"]))
        if e.get("rajattu"):                                   # myöhässä: pistorasia, jonka takana voi olla kylmälaite tai pumppu, jää rauhaan
            riskit = {k[2]["entity_id"] for k in kutsut if k[0] == "switch" and self._riski(k[2]["entity_id"])}
            ohitetut += [(eid, "riskilaite") for eid in sorted(riskit)]
            kutsut = [k for k in kutsut if k[2]["entity_id"] not in riskit]
        ok = virhe = 0
        for dom, palv, data in kutsut:
            try:
                await suojatut.kutsu(self.hass, dom, palv, data, blocking=True)
                ok += 1
            except suojatut.SuojattuVirhe as x:      # 🧊 HALLINTA 127: ohitus, ei vika
                ohitetut += [(eid, suojatut.SYY) for eid in x.estetyt]
            except Exception:  # noqa: BLE001
                virhe += 1
        t, syy = tulos(ok, ohitetut, virhe, e["myohassa_s"])
        self.a.kirjaa(e, t, syy, ok, len(ohitetut) + virhe)
        _LOGGER.info("skene-ajastus %s %s %s: %s", e["id"], e["hetki"], e["paiva"], t)
