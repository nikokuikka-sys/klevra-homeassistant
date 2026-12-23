"""Laiteryhmät kytkiminä (1.17.0, Niko 14.12.2026). Säännöt: ryhmat.py.

Ryhmät tallennetaan Home Assistantin omaan varastoon (`.storage/klevra.ryhmat`), ei integraation asetuksiin:
asetusten muutos käynnistäisi koko sillan uudelleen kesken hallintatehtävän, jonka tulos ei silloin lähtisi koskaan.
"""
import asyncio

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import callback
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.helpers.storage import Store

from . import suojatut
from .ryhmat import onko_paalla
from .yksimerkinta import on_omistaja

RYHMAT_AVAIN = "klevra_ryhmat"


class Ryhmat:
    """Kodin ryhmät: varasto ja kytkimet. Yksi instanssi, `hass.data[RYHMAT_AVAIN]`."""

    def __init__(self, hass, lisaa):
        self.hass = hass
        self._lisaa = lisaa
        self._varasto = Store(hass, 1, "klevra.ryhmat")
        self.data = {}
        self.entiteetit = {}

    async def lataa(self):
        d = await self._varasto.async_load()
        r = d.get("ryhmat") if isinstance(d, dict) else None
        self.data = {
            str(k): {"nimi": str(v.get("nimi") or k), "jasenet": [str(j) for j in (v.get("jasenet") or [])]}
            for k, v in (r or {}).items() if isinstance(v, dict)
        }

    async def _tallenna(self):
        await self._varasto.async_save({"ryhmat": self.data})

    def kuvaus(self, rid):
        r = self.data[rid]
        e = self.entiteetit.get(rid)
        return {
            "id": rid,
            "nimi": r["nimi"],
            "jasenet": list(r["jasenet"]),
            "entiteetti": e.entity_id if e is not None else None,
            "paalla": e.is_on if e is not None and e.entity_id else None,
        }

    def lista(self):
        return [self.kuvaus(rid) for rid in sorted(self.data, key=lambda x: self.data[x]["nimi"].lower())]

    async def aseta(self, rid, nimi, jasenet):
        self.data[rid] = {"nimi": nimi, "jasenet": list(jasenet)}
        await self._tallenna()
        e = self.entiteetit.get(rid)
        if e is not None:
            e.paivita()
        else:
            e = KlevraRyhma(self, rid)
            self.entiteetit[rid] = e
            self._lisaa([e])
            # Entiteetin tunnus syntyy lisäyksessä: odotetaan se, jotta vastaus kertoo heti `switch.…`-tunnuksen.
            for _ in range(30):
                if e.entity_id:
                    break
                await asyncio.sleep(0.1)
        return e

    async def poista(self, rid):
        self.data.pop(rid, None)
        await self._tallenna()
        e = self.entiteetit.pop(rid, None)
        if e is not None and e.entity_id:
            from homeassistant.helpers import entity_registry

            er = entity_registry.async_get(self.hass)
            if er.async_get(e.entity_id):
                er.async_remove(e.entity_id)
            else:
                await e.async_remove()


async def async_setup_entry(hass, entry, async_add_entities):
    if not on_omistaja(hass, entry):
        return      # 👥 yhteinen entiteetti kuuluu toiselle Klevra-merkinnälle
    r = Ryhmat(hass, async_add_entities)
    await r.lataa()
    hass.data[RYHMAT_AVAIN] = r
    uudet = []
    for rid in r.data:
        e = KlevraRyhma(r, rid)
        r.entiteetit[rid] = e
        uudet.append(e)
    async_add_entities(uudet)


class KlevraRyhma(SwitchEntity):
    """Yksi ryhmä: päälle/pois kaikille jäsenille, tila = jokin jäsen päällä."""

    _attr_should_poll = False
    _attr_icon = "mdi:lightbulb-group"

    def __init__(self, ryhmat, rid):
        self._ryhmat = ryhmat
        self._rid = rid
        self._attr_unique_id = f"klevra_ryhma_{rid}"
        self._attr_name = ryhmat.data[rid]["nimi"]
        self._purku = None

    @property
    def jasenet(self):
        return list(self._ryhmat.data.get(self._rid, {}).get("jasenet") or [])

    @property
    def is_on(self):
        if self.hass is None:
            return None
        tilat = []
        for j in self.jasenet:
            s = self.hass.states.get(j)
            tilat.append(s.state if s is not None else None)
        return onko_paalla(tilat)

    @property
    def extra_state_attributes(self):
        # 🔴 Merkintä `klevra_ryhma`: silta jakaa ryhmän Klevraan myös, kun käyttäjä on rajannut jaettavat laitteet.
        return {"klevra_ryhma": True, "jasenet": self.jasenet}

    async def async_added_to_hass(self):
        self._seuraa()

    async def async_will_remove_from_hass(self):
        if self._purku:
            self._purku()
            self._purku = None

    def _seuraa(self):
        if self._purku:
            self._purku()
        self._purku = async_track_state_change_event(self.hass, self.jasenet, self._muuttui)

    @callback
    def _muuttui(self, _tapahtuma):
        self.async_write_ha_state()

    def paivita(self):
        """Nimi tai jäsenet muuttuivat (hallinta `ryhma_tallenna`)."""
        self._attr_name = self._ryhmat.data[self._rid]["nimi"]
        if self.hass is not None and self.entity_id:
            self._seuraa()
            self.async_write_ha_state()

    async def _kaikille(self, palvelu):
        if self.jasenet:
            await suojatut.kutsu(self.hass, "homeassistant", palvelu, {"entity_id": self.jasenet}, blocking=True)

    async def async_turn_on(self, **kwargs):
        await self._kaikille("turn_on")

    async def async_turn_off(self, **kwargs):
        await self._kaikille("turn_off")
