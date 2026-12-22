"""Lisälasku oikealla HA-ytimellä: tehoanturi luetaan HA:sta (W/kW), puuttuva tai väärä yksikkö ei ole kulutusta."""
from datetime import timedelta

import pytest
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.klevra.lammitysaikataulu_ha import LammitysHallinta

TERMOSTAATTI, TEHO = "climate.olohuone", "sensor.pumppu_teho"


@pytest.mark.parametrize(("tila", "yksikko", "odotus"), [
    ("800", "W", [21, 20.5]), ("0.8", "kW", [21, 20.5]), ("150", "W", [21]), ("unavailable", "W", [21]), ("800", "kWh", [21]), ("nan", "W", [21])])
async def test_teho_luetaan_ha_sta(hass, hass_storage, freezer, tila, yksikko, odotus):
    asetetut = []

    async def lampo(kutsu):
        asetetut.append(kutsu.data["temperature"])
        hass.states.async_set(TERMOSTAATTI, "heat", {"temperature": kutsu.data["temperature"], "min_temp": 5, "max_temp": 30, "hvac_modes": ["heat", "off"]})

    async def toiminta(_kutsu):
        pass

    hass.services.async_register("climate", "set_temperature", lampo)
    hass.services.async_register("climate", "set_hvac_mode", toiminta)
    hass.states.async_set(TERMOSTAATTI, "heat", {"temperature": 22, "min_temp": 5, "max_temp": 30, "hvac_modes": ["heat", "off"]})
    hass.states.async_set(TEHO, tila, {"unit_of_measurement": yksikko})
    h = LammitysHallinta(hass)
    await h.lataa()
    nyt = dt_util.utcnow()
    await h.aseta({"entity_id": TERMOSTAATTI, "kh": "home_x", "versio": 1, "voimassa_asti": (nyt + timedelta(hours=2)).isoformat(), "teho_entity": TEHO,
                   "lisalasku": {"kynnys_w": 200, "max_c": 1.5, "alaraja_c": 18},
                   "jaksot": [{"alku": nyt.isoformat(), "tila": "lammitys", "tavoite": 21, "kallis": True}]})
    for _ in range(24):
        freezer.tick(timedelta(seconds=31))
        async_fire_time_changed(hass, dt_util.utcnow())
        await hass.async_block_till_done()
    assert asetetut == odotus
    h.lopeta()
