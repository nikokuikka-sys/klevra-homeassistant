"""🩺 Shellyn katkohistoria oikealla tallentimella: tiivis vastaus (vain ensimmäinen rivi on State) luetaan kokonaan."""
from datetime import timedelta
from types import SimpleNamespace

import pytest
from homeassistant.components.recorder import get_instance
from homeassistant.util import dt as dt_util

from custom_components.klevra import shellyanalyysi as SA
from custom_components.klevra.hallinta import Hallinta


@pytest.fixture(autouse=True)
async def _omat(recorder_mock, hass, enable_custom_integrations):
    """Tallennin ennen `hass`ia (testikehys vaatii)."""
    return


async def test_katko_loytyy_oikeasta_tallentimesta(hass):
    alku = dt_util.utcnow() - timedelta(minutes=1)
    for tila in ("off", "unavailable", "off", "on"):
        hass.states.async_set("switch.a", tila)
        await hass.async_block_till_done()
    await get_instance(hass).async_block_till_done()
    await hass.async_add_executor_job(get_instance(hass).block_till_done)

    loppu = dt_util.utcnow() + timedelta(seconds=1)
    historia = await Hallinta._shelly_historia(SimpleNamespace(hass=hass), ["switch.a"], alku, loppu)

    assert [s for _, s in historia["switch.a"]] == ["off", "unavailable", "off", "on"]
    assert SA.katkot(SA.laite_tilat(historia), alku, loppu)["maara"] == 1
