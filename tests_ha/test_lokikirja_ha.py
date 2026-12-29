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


@pytest.mark.parametrize(("jaettu", "odotettu"), [(lambda e: e == "light.a", "muu"), (lambda e: True, "lock.salainen"), (None, "lock.salainen")])
async def test_tekija_jota_ei_ole_jaettu_ei_paljastu(hass, jaettu, odotettu):
    """Pyydetään light.a, ketjun alku on lock.salainen. Haku tehdään hallinnan kautta, joten jaettujen rajaus on mukana."""
    from custom_components.klevra.hallinta import Hallinta

    assert await async_setup_component(hass, "homeassistant", {})
    mock_component(hass, "frontend")
    assert await async_setup_component(hass, "logbook", {})
    alku = dt_util.utcnow() - timedelta(seconds=5)
    hass.states.async_set("lock.salainen", "locked")
    hass.states.async_set("light.a", "off")
    await hass.async_block_till_done()
    c = Context()
    hass.states.async_set("lock.salainen", "unlocked", context=c)
    hass.states.async_set("light.a", "on", context=c)
    await hass.async_block_till_done()
    await get_instance(hass).async_block_till_done()
    h = object.__new__(Hallinta)
    h.hass, h.jaettu = hass, jaettu
    v = (await h._ha_historia({"entiteetit": ["light.a"], "alku": alku.timestamp(), "loppu": dt_util.utcnow().timestamp() + 1}))["ha_historia"]
    kuka = [r["kuka"] for r in v["logbook"] if r["e"] == "light.a"]
    assert odotettu in kuka, v
    assert ("salainen" in repr(v)) == (odotettu != "muu")
