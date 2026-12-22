"""Käyttöveden pörssiohjaus oikealla HA-ytimellä (klevra-homeassistant #294): kun hinnat loppuvat, vesi menee Homen perustasolle eikä laitteen
omaan aiempaan asetukseen. Oma asetus säilyy varastossa uudelleenkäynnistyksen yli ja palautuu vasta, kun ohjaus lopetetaan."""
from datetime import timedelta

import pytest
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.klevra.lammitysaikataulu_ha import LammitysHallinta

KV = "water_heater.kayttovesi"


@pytest.fixture
def varaaja(hass):
    """Varaaja, jonka oma asetus on 45 °C. Palauttaa asetetut lämmöt."""
    asetetut = []

    def tila(lampo):
        hass.states.async_set(KV, "performance", {"temperature": lampo, "min_temp": 10, "max_temp": 60, "operation_list": ["performance", "off"]})

    async def lampo(kutsu):
        asetetut.append(kutsu.data["temperature"])
        tila(kutsu.data["temperature"])

    async def toiminta(_kutsu):
        pass

    hass.services.async_register("water_heater", "set_temperature", lampo)
    hass.services.async_register("water_heater", "set_operation_mode", toiminta)
    tila(45)
    return asetetut


async def kulje(hass, freezer, **k):
    freezer.tick(timedelta(**k))
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()


async def test_hinnat_loppuvat_perustaso_ja_oma_asetus_vasta_lopetuksessa(hass, hass_storage, freezer, varaaja):
    h = LammitysHallinta(hass)
    await h.lataa()
    nyt = dt_util.utcnow()
    await h.aseta({"entity_id": KV, "kh": "home_x", "versio": 1, "voimassa_asti": (nyt + timedelta(hours=2)).isoformat(), "perus_c": 55,
                   "jaksot": [{"alku": nyt.isoformat(), "tila": "kayttovesi", "tavoite": 50}]})
    assert varaaja == [50]
    await kulje(hass, freezer, hours=2, seconds=31)
    assert varaaja == [50, 55]
    h.lopeta()

    h = LammitysHallinta(hass)                       # HA käynnistyy uudelleen perustasolla
    await h.lataa()
    await kulje(hass, freezer, hours=1)
    assert varaaja == [50, 55]
    await h.poista(KV)
    assert varaaja == [50, 55, 45] and h.kuvaus() == {"aikataulut": []}
    h.lopeta()
