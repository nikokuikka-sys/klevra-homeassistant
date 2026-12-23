"""⚡ Turvatunnistimen ja mittauksen muutos lähtee oikean HA-tapahtuman kautta (Home 1 23.12.2026: ovi ja vuoto näkyivät vasta jopa 55 s päästä)."""
import asyncio
from types import SimpleNamespace

from pytest_homeassistant_custom_component.common import MockConfigEntry

import custom_components.klevra as K
from custom_components.klevra import tilatyonto as T


async def _kytke(hass, suodatin=()):
    lahetetty = []

    async def laheta(eidit):
        lahetetty.append(list(eidit))

    silta = SimpleNamespace(suodatin=set(suodatin), laheta_heti=laheta, _jaettu=lambda e: e in suodatin)
    entry = MockConfigEntry(domain="klevra")
    entry.add_to_hass(hass)
    K._kytke_tilatyonto(hass, entry, silta)
    return entry, lahetetty


async def _odota(hass, s):
    await asyncio.sleep(s)
    await hass.async_block_till_done()


async def test_ovi_vuoto_ja_savu_heti(hass):
    entry, l = await _kytke(hass)
    for luokka in ("door", "moisture", "smoke"):
        hass.states.async_set("binary_sensor." + luokka, "off", {"device_class": luokka})
    await _odota(hass, 0)
    for luokka in ("door", "moisture", "smoke"):
        hass.states.async_set("binary_sensor." + luokka, "on", {"device_class": luokka})
    await _odota(hass, 0.7)
    assert l == [["binary_sensor.door", "binary_sensor.moisture", "binary_sensor.smoke"]]
    await entry._async_process_on_unload(hass)


async def test_mittaus_kootusti_ja_purku_peruu_ajastimet(hass, monkeypatch):
    monkeypatch.setattr(T, "ARVO_VALI_S", 1.0)
    entry, l = await _kytke(hass)
    a = {"device_class": "power", "unit_of_measurement": "W"}
    hass.states.async_set("sensor.teho", "0", a)
    for w in range(100, 1200, 100):
        hass.states.async_set("sensor.teho", str(w), a)
        await _odota(hass, 0.1)
    assert 1 <= len(l) <= 2 and all(x == ["sensor.teho"] for x in l)
    hass.states.async_set("sensor.teho", "5000", a)
    await hass.async_block_till_done()
    n = len(l)
    await entry._async_process_on_unload(hass)
    await _odota(hass, 1.2)
    assert len(l) == n


async def test_jakamaton_ei_lahde(hass):
    entry, l = await _kytke(hass, ("sensor.jaettu",))
    for e in ("sensor.jaettu", "sensor.oma"):
        hass.states.async_set(e, "20", {"device_class": "temperature", "unit_of_measurement": "°C"})
    hass.states.async_set("binary_sensor.oma", "off", {"device_class": "door"})
    for e in ("sensor.jaettu", "sensor.oma"):
        hass.states.async_set(e, "25", {"device_class": "temperature", "unit_of_measurement": "°C"})
    hass.states.async_set("binary_sensor.oma", "on", {"device_class": "door"})
    await _odota(hass, 0.7)
    assert l == [["sensor.jaettu"]]
    await entry._async_process_on_unload(hass)
