"""🌡 Home Assistant -laitteen lämpötila, vapaa levytila, muistin ja prosessorin käyttö Home Assistantin omina antureina: historia kertyy kotiin.
Diagnostiikkaa: merkki `klevra_mittari` pitää ne poissa Klevran laitteista, huoneen lämpötilasta ja lämmityksen ohjauksista (Klevrasilta._kerää)."""
from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.const import PERCENTAGE, EntityCategory, UnitOfTemperature
from homeassistant.core import callback

ANTURIT = (("lampo_c", "Home Assistant -laitteen lämpötila", UnitOfTemperature.CELSIUS, SensorDeviceClass.TEMPERATURE, "mdi:thermometer"),
           ("levy_vapaa_pros", "Home Assistant -laitteen vapaa levytila", PERCENTAGE, None, "mdi:harddisk"),
           ("muisti_pros", "Home Assistant -laitteen muistin käyttö", PERCENTAGE, None, "mdi:memory"),
           ("prosessori_pros", "Home Assistant -laitteen prosessorin käyttö", PERCENTAGE, None, "mdi:chip"))


def luo(entry, async_add_entities, mittari):
    """Anturi syntyy vasta, kun laite kertoo lukeman. Laite ilman lämpötila-anturia ei saa tyhjää anturia."""
    luodut = {}

    @callback
    def paivita():
        uudet = [Laiteanturi(mittari, *a) for a in ANTURIT if a[0] in mittari.arvot and a[0] not in luodut]
        for a in luodut.values():
            a.async_write_ha_state()
        if uudet:
            luodut.update({a.kentta: a for a in uudet})
            async_add_entities(uudet)

    paivita()
    mittari.kuuntelijat.append(paivita)
    entry.async_on_unload(lambda: mittari.kuuntelijat.remove(paivita) if paivita in mittari.kuuntelijat else None)


class Laiteanturi(SensorEntity):
    _attr_has_entity_name = False
    _attr_should_poll = False
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_extra_state_attributes = {"klevra_mittari": True}

    def __init__(self, mittari, kentta, nimi, yksikko, luokka, kuvake):
        self._mittari, self.kentta = mittari, kentta
        self._attr_name, self._attr_unique_id, self._attr_icon = nimi, f"klevra_laite_{kentta}", kuvake
        self._attr_native_unit_of_measurement, self._attr_device_class = yksikko, luokka

    @property
    def available(self):
        return self.kentta in self._mittari.arvot

    @property
    def native_value(self):
        return self._mittari.arvot.get(self.kentta)
