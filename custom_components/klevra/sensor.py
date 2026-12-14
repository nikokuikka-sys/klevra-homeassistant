"""Arvioitu teho ja energia laitteille, joilla ei ole omaa mittausta (1.16.0, Niko 14.12.2026).

Käyttäjä antaa laitteelle tehon (Asetukset → Laitteet ja palvelut → Klevra Home → Määritä → Laitteiden tehot).
Silta luo kaksi anturia samaan laitteeseen:
  · «… arvioitu teho» (W): nimellisteho päällä, himmennetyllä valolla kirkkauden suhteessa, pois = 0
  · «… arvioitu energia» (kWh, total_increasing): kertyy päälläoloajasta ja säilyy uudelleenkäynnistyksen yli
Anturit näkyvät Home Assistantin energiapaneelissa ja lähtevät Klevra Homeen kuten muutkin teho- ja energia-anturit,
joten kulutus näkyy laitteella ja huoneittain. Laskenta tehdään kotona, ilman palvelinta.
"""
from datetime import timedelta
import time

from homeassistant.components.sensor import RestoreSensor, SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.const import UnitOfEnergy, UnitOfPower
from homeassistant.core import callback
from homeassistant.helpers import device_registry, entity_registry
from homeassistant.helpers.event import async_track_state_change_event, async_track_time_interval

from .laskenta import arvioi_teho, kelpo_teho, kertyma_kwh

PAIVITYS = timedelta(seconds=60)


def _laitetieto(hass, eid):
    """Lähdelaitteen DeviceInfo, jotta anturit kuuluvat samaan laitteeseen. None, jos laitetta ei ole."""
    try:
        merkinta = entity_registry.async_get(hass).async_get(eid)
        if merkinta is None or not merkinta.device_id:
            return None
        laite = device_registry.async_get(hass).async_get(merkinta.device_id)
        if laite is None or not laite.identifiers:
            return None
        return {"identifiers": set(laite.identifiers)}
    except Exception:  # noqa: BLE001 – rekisterin muutos ei saa estää antureita
        return None


def _rekisterinimi(hass, eid):
    """Nimi rekisteristä, kun tila ei ole vielä käynnistyksessä tiedossa (muuten nimeksi tulisi tunniste)."""
    try:
        m = entity_registry.async_get(hass).async_get(eid)
        return (m.name or m.original_name) if m else None
    except Exception:  # noqa: BLE001
        return None


async def async_setup_entry(hass, entry, async_add_entities):
    tehot = {}
    for eid, w in (entry.options.get("tehot") or {}).items():
        k = kelpo_teho(w)
        if k is not None and isinstance(eid, str) and "." in eid:
            tehot[eid] = k
    uudet = []
    for eid, w in tehot.items():
        uudet.append(ArvioituTeho(hass, entry, eid, w))
        uudet.append(ArvioituEnergia(hass, entry, eid, w))
    async_add_entities(uudet)


class _Pohja:
    _attr_has_entity_name = False
    _attr_should_poll = False

    def __init__(self, hass, entry, eid, nimellis_w):
        self.hass = hass
        self._lahde = eid
        self._w = nimellis_w
        tila = hass.states.get(eid)
        self._nimi = (tila.attributes.get("friendly_name") if tila else None) or _rekisterinimi(hass, eid) or eid
        tieto = _laitetieto(hass, eid)
        if tieto:
            self._attr_device_info = tieto
        self._attr_extra_state_attributes = {"lahde": eid, "nimellisteho_w": nimellis_w, "arvio": True}

    def _nyt_w(self):
        tila = self.hass.states.get(self._lahde)
        if tila is None:
            return 0.0
        kirkkaus = tila.attributes.get("brightness") if self._lahde.startswith("light.") else None
        return arvioi_teho(tila.state, self._w, kirkkaus)


class ArvioituTeho(_Pohja, SensorEntity):
    _attr_device_class = SensorDeviceClass.POWER
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = UnitOfPower.WATT

    def __init__(self, hass, entry, eid, nimellis_w):
        super().__init__(hass, entry, eid, nimellis_w)
        self._attr_unique_id = f"klevra_arvioitu_teho_{eid}"
        self._attr_name = f"{self._nimi} arvioitu teho"

    @property
    def native_value(self):
        return self._nyt_w()

    async def async_added_to_hass(self):
        @callback
        def muuttui(_event):
            self.async_write_ha_state()

        self.async_on_remove(async_track_state_change_event(self.hass, [self._lahde], muuttui))


class ArvioituEnergia(_Pohja, RestoreSensor):
    _attr_device_class = SensorDeviceClass.ENERGY
    _attr_state_class = SensorStateClass.TOTAL_INCREASING
    _attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
    _attr_suggested_display_precision = 3

    def __init__(self, hass, entry, eid, nimellis_w):
        super().__init__(hass, entry, eid, nimellis_w)
        self._attr_unique_id = f"klevra_arvioitu_energia_{eid}"
        self._attr_name = f"{self._nimi} arvioitu energia"
        self._kwh = 0.0
        self._viimeksi = time.monotonic()
        self._edellinen_w = 0.0

    @property
    def native_value(self):
        return round(self._kwh, 4)

    def _kerryta(self):
        """Lisää edellisen tehon energia edellisestä hetkestä tähän, ja ota uusi teho talteen."""
        nyt = time.monotonic()
        self._kwh += kertyma_kwh(self._edellinen_w, nyt - self._viimeksi)
        self._viimeksi = nyt
        self._edellinen_w = self._nyt_w()

    async def async_added_to_hass(self):
        edellinen = await self.async_get_last_sensor_data()
        if edellinen is not None and edellinen.native_value is not None:
            try:
                self._kwh = max(0.0, float(edellinen.native_value))
            except (TypeError, ValueError):
                self._kwh = 0.0
        self._viimeksi = time.monotonic()
        self._edellinen_w = self._nyt_w()

        @callback
        def muuttui(_event):
            self._kerryta()
            self.async_write_ha_state()

        @callback
        def ajastin(_hetki):
            self._kerryta()
            self.async_write_ha_state()

        self.async_on_remove(async_track_state_change_event(self.hass, [self._lahde], muuttui))
        self.async_on_remove(async_track_time_interval(self.hass, ajastin, PAIVITYS))
