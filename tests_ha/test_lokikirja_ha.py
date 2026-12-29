"""📖 Lokikirjahaku oikealla HA-ytimellä: tapahtumalajit ovat pakolliset, ja None kaatoi haun aina (logbook = null)."""
from datetime import timedelta

import pytest
from homeassistant.components.recorder import get_instance
from homeassistant.core import Context
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util

from pytest_homeassistant_custom_component.common import mock_component

from custom_components.klevra import kehittajahistoria as K


@pytest.fixture(autouse=True)
async def _omat(recorder_mock, hass, enable_custom_integrations):
    return


async def test_lokikirja_luetaan_ja_tekija_nakyy(hass):
    assert await async_setup_component(hass, "homeassistant", {})
    mock_component(hass, "frontend")  # käyttöliittymäpaketti ei ole testiympäristössä, eikä sitä tarvita
    assert await async_setup_component(hass, "automation", {"automation": []})
    assert await async_setup_component(hass, "logbook", {})
    await hass.async_block_till_done()
    alku = dt_util.utcnow() - timedelta(seconds=5)
    hass.states.async_set("light.a", "off")
    # suora kytkin: ei tekijää
    hass.states.async_set("light.a", "on")
    # automaatio: tekijä näkyy
    c = Context()
    hass.bus.async_fire("automation_triggered", {"name": "Liike", "entity_id": "automation.liike"}, context=c)
    hass.states.async_set("automation.liike", "on", context=c)
    hass.states.async_set("light.a", "off", context=c)
    # sovellus: käyttäjä näkyy
    hass.states.async_set("light.a", "on", context=Context(user_id="0123456789abcdef0123456789abcdef"))
    await hass.async_block_till_done()
    await get_instance(hass).async_block_till_done()

    v = await K.hae(hass, ["light.a"], alku.timestamp(), dt_util.utcnow().timestamp() + 1)
    assert v["logbook_virhe"] is None, v["logbook_virhe"]
    assert v["logbook"], "lokikirja jäi tyhjäksi"
    kuka = [r["kuka"] for r in v["logbook"] if r["e"] == "light.a"]
    assert "automation.liike" in kuka, v["logbook"]
    assert kuka[0] is None
    assert "kayttaja" in kuka
