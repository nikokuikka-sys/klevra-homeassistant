"""💧 Klevran binary_sensor-alusta (HALLINTA 62): CubicSecuren vuoto vuotoanturiksi (sovitin, cubicsecure.py).

Yksi anturi kutakin ha-lksystemsin CubicSecure-vuototilaa kohden: «<laite> vuoto», luokka `moisture`, samalle laitteelle.
Silloin Paloturva (vuotoanturit, veden sulku), ilmoituskeskus (KH_VUOTO), hälyttimen vuotolaji ja Kodin tilanne näkevät sen
kuten minkä tahansa vuotoanturin. Uudet CubicSecuret tulevat mukaan, kun ne ilmestyvät rekisteriin.
"""
import logging

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.core import callback
from homeassistant.helpers import device_registry, entity_registry
from homeassistant.helpers.event import async_track_state_change_event

from .cubicsecure import laite_tunnus, on_detektori, on_vuototila, tauolla, tuntematon_vuototila, vuoto, vuoto_nimi
from .yksimerkinta import on_omistaja

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(hass, entry, async_add_entities):
    omistaja = on_omistaja(hass, entry)     # 👥 yhteiset entiteetit vain yhdelle Klevra-merkinnälle; varaajat merkinnän omista asetuksista
    lisatyt = set()

    @callback
    def lisaa_uudet(_e=None):
        rek = entity_registry.async_get(hass)
        laitteet = device_registry.async_get(hass)
        uudet = []
        for e in list(rek.entities.values()):
            if on_vuototila(e.platform, e.unique_id) and e.entity_id not in lisatyt:
                lisatyt.add(e.entity_id)
                laite = laitteet.async_get(e.device_id) if e.device_id else None
                uudet.append(CubicSecureVuoto(hass, e.entity_id, laite_tunnus(e.unique_id), laite.identifiers if laite else None,
                                               laite.model if laite else None))
        if uudet:
            async_add_entities(uudet)

    # 📍 Paikka suljettu (paikkatila.py): ehtolaji `paikka` lukee tämän anturin, joten ehto toimii ilman palvelinta.
    from .paikkatila import PAIKKA_AVAIN

    if omistaja and hass.data.get(PAIKKA_AVAIN) is not None:
        async_add_entities([PaikkaSuljettu(hass.data[PAIKKA_AVAIN])])

    if omistaja:
        lisaa_uudet()
        entry.async_on_unload(hass.bus.async_listen(entity_registry.EVENT_ENTITY_REGISTRY_UPDATED, lisaa_uudet))

    # ♨️ HALLINTA 84: lämminvesivaraajan «lämmittää» samasta tilakoneesta kuin sensor.py:n teho ja energia.
    from .sensor import varaaja_malli, varaajat

    async_add_entities([VaraajaLammittaa(hass, eid, k, varaaja_malli(hass, entry, eid, k)) for eid, k in varaajat(hass, entry).items()])


class VaraajaLammittaa(BinarySensorEntity):
    """♨️ Varaajan vastus päällä (laskennallinen, laskenta.Varaaja). Päivittyy, kun energia-anturi on tehnyt arvion."""
    _attr_has_entity_name = False
    _attr_should_poll = False
    _attr_device_class = BinarySensorDeviceClass.HEAT

    def __init__(self, hass, eid, tieto, malli):
        from .sensor import _laitetieto

        self.hass = hass
        self._lahde = eid
        self._m = malli
        self._attr_unique_id = f"klevra_varaaja_lammittaa_{eid}_varaaja"
        self._attr_name = f"{tieto['nimi']} lämmittää"
        laite = _laitetieto(hass, eid) if hass is not None else None
        if laite:
            self._attr_device_info = laite

    @property
    def is_on(self):
        return None if self._m.paalla is None else bool(self._m.paalla)

    @property
    def extra_state_attributes(self):
        return {"lahde": self._lahde, "varaaja": True, "varaaja_tila_anturi": True, "laskennallinen": True}

    async def async_added_to_hass(self):
        @callback
        def paivita():
            self.async_write_ha_state()

        self._m.kuuntelijat.append(paivita)
        self.async_on_remove(lambda: self._m.kuuntelijat.remove(paivita) if paivita in self._m.kuuntelijat else None)


class CubicSecureVuoto(BinarySensorEntity):
    _attr_has_entity_name = False
    _attr_should_poll = False
    _attr_device_class = BinarySensorDeviceClass.MOISTURE

    def __init__(self, hass, lahde, tunnus, tunnisteet, malli=None):
        self.hass = hass
        self._lahde = lahde
        self._attr_unique_id = f"klevra_cubicsecure_vuoto_{tunnus}"
        self._attr_name = vuoto_nimi(malli)          # 1.83.1: «CubicDetector vuoto» detektorille (sama unique_id kuin ennen)
        self._detektori = on_detektori(malli)
        # Samalle laitteelle kuin ha-lksystemsin CubicSecure (laitteen tunnisteilla): näkyy laitteen osana, huone periytyy.
        if tunnisteet:
            self._attr_device_info = {"identifiers": set(tunnisteet)}

    async def async_added_to_hass(self):
        @callback
        def paivita(_e):
            self._varoita_tuntemattomasta()
            self.async_write_ha_state()

        self._varoitetut = set()
        self._varoita_tuntemattomasta()
        self.async_on_remove(async_track_state_change_event(self.hass, [self._lahde], paivita))

    def _varoita_tuntemattomasta(self):
        """1.83.1: tuntematon vuototila on vuoto, mutta kerran lokiin arvoa kohden (arvolista korjataan Nikon kuvan jälkeen)."""
        t = self.hass.states.get(self._lahde)
        if t is not None and tuntematon_vuototila(t.state) and t.state not in self._varoitetut:
            self._varoitetut.add(t.state)
            _LOGGER.warning("Klevra: %s tuntematon vuototila «%s» tulkitaan vuodoksi", self._lahde, t.state)

    @property
    def available(self):
        # Ei tietoa (unavailable, unknown, tyhjä, None) → anturi unavailable, EI vuoto (veden sulku ei laukea katkosta).
        t = self.hass.states.get(self._lahde)
        return t is not None and vuoto(t.state) is not None

    @property
    def is_on(self):
        t = self.hass.states.get(self._lahde)
        return bool(t is not None and vuoto(t.state))

    @property
    def extra_state_attributes(self):
        t = self.hass.states.get(self._lahde)
        return {"lahde": self._lahde, "vuototila": t.state if t is not None else None,
                "tauolla": tauolla(t.state) if t is not None else False, "cubicsecure": True,
                "cubicdetector": self._detektori}


class PaikkaSuljettu(BinarySensorEntity):
    """📍 on = paikka on suljettu, off = käytössä, unknown = palvelin ei ole vielä kertonut tilaa. Entiteetti: binary_sensor.klevra_paikka_suljettu."""
    _attr_has_entity_name = False
    _attr_should_poll = False
    _attr_unique_id = "klevra_paikka_suljettu"
    _attr_name = "Klevra paikka suljettu"

    def __init__(self, hallinta):
        self._h = hallinta

    @property
    def is_on(self):
        return self._h.p.suljettu() if self._h.p.alustettu else None

    @property
    def extra_state_attributes(self):
        return {"ylla_c": self._h.p.ylla_c, "versio": self._h.p.versio}

    async def async_added_to_hass(self):
        @callback
        def paivita():
            self.async_write_ha_state()

        self._h.kuuntelijat.append(paivita)
        self.async_on_remove(lambda: self._h.kuuntelijat.remove(paivita) if paivita in self._h.kuuntelijat else None)
