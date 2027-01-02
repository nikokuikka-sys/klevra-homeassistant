"""Laturin älylataus kotona, Home Assistant -kerros (HALLINTA_VERSIO 82). Säännöt: lataus_aikataulu.py.

Tila `.storage/klevra.lataus`-varastoon: aikataulu ja talteen otettu alkuperäinen tila säilyvät HA:n uudelleenkäynnistyksen yli.
Kierros 30 s välein. Lokiin vain entiteetti, tila ja ampeerit.
"""
from datetime import timedelta
import logging
import time

from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.storage import Store

from . import kotiloki_ha, suojatut
from .lataus_aikataulu import LatausAikataulut, LatausVirhe

_LOGGER = logging.getLogger(__name__)
LATAUS_AVAIN = "klevra_lataus"


class LatausHallinta:
    def __init__(self, hass):
        self.hass = hass
        self._varasto = Store(hass, 1, "klevra.lataus")
        self.a = LatausAikataulut()
        self._purut = []
        self.suodata = None   # 🔴 kuormanhallinta (kuormanhallinta_ha.py) rajaa aikataulun komennot ennen niiden ajoa

    async def lataa(self):
        self.a = LatausAikataulut(await self._varasto.async_load())
        self._purut.append(async_track_time_interval(self.hass, self._tick, timedelta(seconds=30)))
        await self._aja()

    async def tallenna(self):
        await self._varasto.async_save(self.a.talteen())

    def lopeta(self):
        for p in self._purut:
            p()
        self._purut = []

    def laite(self, entity_id):
        """Laitekuvaus säännöille tai None, jos entiteettiä ei ole (tai se ei vastaa)."""
        s = self.hass.states.get(entity_id)
        if s is None or (s.state == "unavailable" and not s.attributes):
            return None
        at = s.attributes
        arvo = None
        if entity_id.startswith("number."):
            try:
                arvo = float(s.state)
            except (TypeError, ValueError):
                arvo = None
        laite_id = None
        try:
            from homeassistant.helpers import entity_registry

            rivi = entity_registry.async_get(self.hass).async_get(entity_id)
            laite_id = rivi.device_id if rivi else None
        except Exception:  # noqa: BLE001
            laite_id = None
        return {"tila": s.state, "arvo": arvo, "min": at.get("min"), "max": at.get("max"),
                "yksikko": at.get("unit_of_measurement"), "laite_id": laite_id}

    # ── Pyynnöt (hallinta.py) ──────────────────────────────────────────

    async def aseta(self, tiedot):
        t = tiedot or {}
        v, k = t.get("virta_entity") or None, t.get("kytkin_entity")   # virta_entity puuttuu = 🔌 kytkinlaturi (HALLINTA 107)
        tulos = self.a.aseta(v, k, t.get("kh"), t.get("versio"), t.get("voimassa_asti"), t.get("jaksot"),
                             self.laite(v) if isinstance(v, str) else None, self.laite(k) if isinstance(k, str) else None, time.time(),
                             t.get("min_vaihto_s"), t.get("tyyppi") == "kytkin")
        await self._aja()
        _LOGGER.info("lataus-aikataulu %s versio %s", v, t.get("versio"))
        kotiloki_ha.merkitse(self.hass, {"l": "lataus", "mika": "asetettu", "jaksoja": len(t.get("jaksot") or []) if isinstance(t.get("jaksot"), list) else None, "versio": t.get("versio")})
        return {"voimassa_asti": tulos["voimassa_asti"], **self.kuvaus()}

    async def poista(self, virta_entity=None):
        toimet = self.a.poista(virta_entity)
        await self._tee(toimet)
        await self.tallenna()
        kotiloki_ha.merkitse(self.hass, {"l": "lataus", "mika": "poistettu"})
        return {"poistettu": True}

    def kuvaus(self):
        return self.a.kuvaus(time.time())

    # ── Ajo ────────────────────────────────────────────────────────────

    async def _tick(self, _nyt):
        await self._aja()

    async def _aja(self):
        toimet = self.a.tick(time.time(), self.laite)
        if self.suodata is not None:
            toimet = self.suodata(toimet)
        toimet = self._vahdin_katto(toimet)
        await self._tee(toimet)
        await self.tallenna()

    def _vahdin_katto(self, toimet):
        """🛟 Katkosuojan lupa vanhentunut (laturivahti.py): aikataulu ei nosta virtaa minimin yli ennen uutta lupaa."""
        vahti = self.hass.data.get("klevra_laturivahti")
        if vahti is None:
            return toimet
        ulos = []
        for laji, eid, arvo in toimet:
            katto = vahti.katto(eid) if laji == "virta" else None
            if katto is not None and arvo > katto:
                arvo = katto
                r = self.a.a.get(eid) or {}
                if r.get("odotettu"):
                    r["odotettu"]["virta"] = arvo
                r["ajettu"] = None          # jakso arvioidaan uudelleen: luvan palattua aikataulun virta palaa (Home 10)
                nyt = (self.laite(eid) or {}).get("arvo")
                if nyt is not None and abs(nyt - arvo) < 1e-6:
                    continue                # laturi on jo katossa: ei turhaa komentoa
            ulos.append((laji, eid, arvo))
        return ulos

    async def _tee(self, toimet):
        h = self.hass
        for laji, eid, arvo in toimet:
            try:
                if laji == "virta":
                    await h.services.async_call("number", "set_value", {"entity_id": eid, "value": arvo}, blocking=True)
                elif laji == "kytkin":
                    await (suojatut.kutsu if arvo == "on" else suojatut.katkaise)(h, "switch", "turn_on" if arvo == "on" else "turn_off", {"entity_id": eid}, blocking=True)
                _LOGGER.info("lataus %s %s %s", eid, laji, arvo)
                kotiloki_ha.komento(self.hass, "aikataulu", laji, arvo, "ok", eid)
            except Exception as e:  # noqa: BLE001  yksi epäonnistunut komento ei estä muita
                _LOGGER.warning("lataus %s %s epäonnistui: %s", eid, laji, type(e).__name__)
                kotiloki_ha.komento(self.hass, "aikataulu", laji, arvo, "suojattu" if type(e).__name__ == "SuojattuVirhe" else "virhe", eid)
                for ve, r in self.a.a.items():
                    if eid == ve or eid == r["kytkin"]:
                        r["virhe"], r["ajettu"] = "komento_epaonnistui", None   # yritetään uudelleen seuraavalla kierroksella


__all__ = ["LATAUS_AVAIN", "LatausHallinta", "LatausVirhe"]
