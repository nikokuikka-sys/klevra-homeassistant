"""Lämmityksen aikataulu kotona, Home Assistant -kerros (1.55.0). Säännöt: lammitysaikataulu.py.

Tila tallennetaan `.storage/klevra.lammitys`-varastoon, joten aikataulu ja talteen otettu alkuperäinen tila säilyvät HA:n
uudelleenkäynnistyksen yli. Kierros 30 s välein: jakson vaihtuessa komento, vanhenemisessa palautus. Lokiin vain entiteetti, tila ja tavoite.
Pito (30.12.2026): Kotona/Poissa (kotipoissa.py) kutsuu `pida`, kun se laskee lämmön, ja `vapauta`, kun koti palaa. Suljettu paikka (paikkatila.py)
pitää jokaisen aikataulun. Pidon aikana täältä ei lähde yhtään komentoa.
"""
from datetime import timedelta
import logging
import time

from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.storage import Store

from .lammitysaikataulu import LammitysAikataulut, LammitysVirhe

_LOGGER = logging.getLogger(__name__)
LAMMITYS_AVAIN = "klevra_lammitys"


class LammitysHallinta:
    def __init__(self, hass):
        self.hass = hass
        self._varasto = Store(hass, 1, "klevra.lammitys")
        self.a = LammitysAikataulut()
        self._purut = []

    async def lataa(self):
        self.a = LammitysAikataulut(await self._varasto.async_load())
        self._purut.append(async_track_time_interval(self.hass, self._tick, timedelta(seconds=30)))
        await self._aja()   # uudelleenkäynnistyksen jälkeen: vanhentuneet palautetaan heti, voimassa olevat jatkavat

    async def tallenna(self):
        await self._varasto.async_save(self.a.talteen())

    def lopeta(self):
        for p in self._purut:
            p()
        self._purut = []

    def laite(self, entity_id):
        """Laitekuvaus säännöille tai None, jos entiteettiä ei ole."""
        s = self.hass.states.get(entity_id)
        if s is None or s.state in ("unavailable",) and not s.attributes:
            return None
        at = s.attributes
        return {
            "domain": entity_id.split(".")[0], "tila": s.state, "temperature": at.get("temperature"),
            "min_temp": at.get("min_temp"), "max_temp": at.get("max_temp"),
            "hvac_modes": list(at.get("hvac_modes") or at.get("operation_list") or []),
            "preset_modes": list(at.get("preset_modes") or []), "preset_mode": at.get("preset_mode"),
            "current_temperature": at.get("current_temperature"),
        }

    # ── Pyynnöt (hallinta.py) ──────────────────────────────────────────

    async def aseta(self, tiedot):
        t = tiedot or {}
        eid = t.get("entity_id")
        tulos = self.a.aseta(eid, t.get("kh"), t.get("versio"), t.get("voimassa_asti"), t.get("jaksot"),
                             self.laite(eid) if isinstance(eid, str) else None, time.time())
        await self._aja()
        _LOGGER.info("lämmitysaikataulu %s versio %s", eid, t.get("versio"))
        return {"voimassa_asti": tulos["voimassa_asti"], **self.kuvaus()}

    async def poista(self, entity_id=None):
        toimet = self.a.poista(entity_id, self._suljettu(), self.laite)
        await self._tee(toimet)
        if self.a.kaynnistykset:
            await self._aja()        # vanhan version sammuttama käyttövesi käyntiin heti, jos laite on tavoitettavissa
        await self.tallenna()
        return {"poistettu": True}

    def kuvaus(self):
        return self.a.kuvaus(time.time(), self.laite, self._suljettu())

    # ── Pito (kotipoissa.py) ───────────────────────────────────────────

    def _suljettu(self):
        """Suljettu paikka omistaa lämmön: aikataulu ei ohjaa, kunnes paikka avataan."""
        p = self.hass.data.get("klevra_paikka_tila")
        return p is not None and bool(p.lampo_varattu())

    async def pida(self, entity_id, syy, tavoite):
        """Termostaatti pitoon ennen kuin Kotona/Poissa laskee lämmön. → pidettävä lämpö (laitteen rajoissa, vähintään 5 °C) tai None (ei pitoa).
        Levylle ENNEN komentoa: uudelleenkäynnistys heti laskun jälkeen ei saa jättää aikataulua nostamaan lämpöä."""
        t = self.a.pida(entity_id, syy, tavoite, self.laite(entity_id), time.time())
        if t is not None:
            await self.tallenna()
            _LOGGER.info("lämmitys %s pidossa (%s) %s", entity_id, syy, t)
            await self._aja()        # 🔴 aikataulun sammuttama lämmitys päälle heti, ennen kuin kutsuja lähettää tavoitteen
        return t

    async def vapauta(self, entity_id, muistettu=None):
        """Pito päättyy (koti palasi tai esilämmitys). True = aikataulu tai talteen otettu tila hoitaa lämmön: kutsuja ei lähetä omaa komentoaan."""
        toimet, hoidettu = self.a.vapauta(entity_id, muistettu, self.laite(entity_id), time.time())
        await self._tee(toimet)
        await self._aja()
        return hoidettu

    # ── Ajo ────────────────────────────────────────────────────────────

    async def _tick(self, _nyt):
        await self._aja()

    async def _aja(self):
        nyt = time.time()
        # Koti on Kotona, mutta Poissa-pito jäi: termostaatilla ei ollut muistettavaa lämpöä, jolloin Kotona/Poissa ei palauta mitään eikä vapauta pitoa.
        kp = getattr(self.hass.data.get("klevra_kotipoissa"), "k", None)
        if self.a.pidot and getattr(kp, "tila", None) == "kotona":
            await self._tee(self.a.vapauta_syy("poissa", self.laite, nyt))
        paikka = getattr(self.hass.data.get("klevra_paikka_tila"), "p", None)
        toimet = self.a.tick(nyt, self.laite, self._suljettu(), getattr(paikka, "ylla_c", None))
        await self._tee(toimet)
        await self.tallenna()

    async def _tee(self, toimet):
        h = self.hass
        for laji, eid, arvo in toimet:
            try:
                if laji == "hvac":
                    await h.services.async_call("climate", "set_hvac_mode", {"entity_id": eid, "hvac_mode": arvo}, blocking=True)
                elif laji == "lampo":
                    await h.services.async_call("climate", "set_temperature", {"entity_id": eid, "temperature": arvo}, blocking=True)
                elif laji == "preset":
                    await h.services.async_call("climate", "set_preset_mode", {"entity_id": eid, "preset_mode": arvo}, blocking=True)
                elif laji == "wh_lampo":
                    await h.services.async_call("water_heater", "set_temperature", {"entity_id": eid, "temperature": arvo}, blocking=True)
                elif laji == "wh_tila":
                    await h.services.async_call("water_heater", "set_operation_mode", {"entity_id": eid, "operation_mode": arvo}, blocking=True)
                _LOGGER.info("lämmitys %s %s %s", eid, laji, arvo)
            except Exception as e:  # noqa: BLE001  yksi epäonnistunut komento ei estä muita
                _LOGGER.warning("lämmitys %s %s epäonnistui: %s", eid, laji, type(e).__name__)
                r = self.a.a.get(eid)
                if r is not None:
                    r["virhe"] = "komento_epaonnistui"


__all__ = ["LAMMITYS_AVAIN", "LammitysHallinta", "LammitysVirhe"]
