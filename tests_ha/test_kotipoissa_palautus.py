"""Oikealla HA-ytimellä (Niko 25.12.2026): Poissan lämmönpalautus HA:n käynnistyessä, kun termostaatti ei ole vielä ladattu."""
import time

from pytest_homeassistant_custom_component.common import async_mock_service

from custom_components.klevra.kotipoissa import KotiPoissaHallinta

T = "climate.olohuone"


async def _koti(hass, sitten_s=60):
    kutsut = async_mock_service(hass, "climate", "set_temperature")
    h = KotiPoissaHallinta(hass)
    h.k.tila, h.k.muutettu, h.k.muistetut = "kotona", time.time() - sitten_s, {T: 21.5}
    return h, kutsut


async def test_puuttuva_termostaatti_ei_unohda(hass):
    h, kutsut = await _koti(hass)
    for tila in (None, "unavailable"):
        if tila:
            hass.states.async_set(T, tila)
        await h._toimi("lampo_palauta", None)
        await hass.async_block_till_done()
        assert kutsut == [] and h.k.muistetut == {T: 21.5}


async def test_tikki_palauttaa_kun_termostaatti_latautuu(hass):
    h, kutsut = await _koti(hass)
    h._tick(None)
    await hass.async_block_till_done()
    assert kutsut == []
    hass.states.async_set(T, "heat")
    h._tick(None)
    await hass.async_block_till_done()
    assert [k.data["temperature"] for k in kutsut] == [21.5] and h.k.muistetut == {}


async def test_poissa_ollessa_ei_palauteta(hass):
    h, kutsut = await _koti(hass)
    h.k.tila, h.k.lahde = "poissa", "kasin"
    hass.states.async_set(T, "heat")
    h._tick(None)
    await hass.async_block_till_done()
    assert kutsut == [] and h.k.muistetut == {T: 21.5}


async def test_vuorokauden_jalkeen_luovutaan(hass):
    h, kutsut = await _koti(hass, 25 * 3600)
    hass.states.async_set(T, "heat")
    h._tick(None)
    await hass.async_block_till_done()
    assert kutsut == [] and h.k.muistetut == {}
