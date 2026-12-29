"""🧖 Saunan seuranta käynnistyy integraation mukana, ja sen anturi lähtee Klevraan myös, kun jaettavat laitteet on rajattu."""
import asyncio
import types

from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components import klevra as K
from custom_components.klevra import saunaoppi_ha as H

ANT = "sensor.loyly_lampo"
A = {"device_class": "temperature", "unit_of_measurement": "°C", "friendly_name": "Löylyhuoneen lämpötila"}


async def test_kaynnistyy_ja_purkautuu(hass, palvelin, koti, monkeypatch):
    hass.states.async_set(ANT, "21", A)
    e = MockConfigEntry(domain="klevra", title="Klevra Home", data={"tunnus": "klv_x" + "a" * 30, "palvelin": "https://esimerkki.invalid"})
    e.add_to_hass(hass)
    assert await hass.config_entries.async_setup(e.entry_id)
    await hass.async_block_till_done()
    o = hass.data[H.AVAIN]
    await o.aseta({"paalla": True, "anturi": ANT})
    await hass.async_block_till_done()
    t = hass.states.get("sensor.saunan_lampeneminen")
    assert t.state == "lepo" and t.attributes["klevra_sauna"] is True and o._purut and o._mittari
    # Kuulutus lähtee Klevraan heti, pelkkä lämmön muutos ei
    silta, lahetetyt = hass.data["klevra"][e.entry_id], []

    async def heti(eidit):
        lahetetyt.extend(eidit)
    monkeypatch.setattr(silta, "laheta_heti", heti)
    o._ilmoita_kuuntelijoille()
    assert o.entiteetti == "sensor.saunan_lampeneminen"
    monkeypatch.setattr(o, "nyt", lambda: {"tila": "lepo", "klevra_sauna": True, "lampo": 22})
    o._ilmoita_kuuntelijoille()
    await asyncio.sleep(0.8)
    assert lahetetyt == []
    monkeypatch.setattr(o, "nyt", lambda: {"tila": "lampenee", "klevra_sauna": True, "viesti_aika": "x"})
    o._ilmoita_kuuntelijoille()
    await asyncio.sleep(0.8)
    assert lahetetyt == ["sensor.saunan_lampeneminen"]
    assert await hass.config_entries.async_unload(e.entry_id)
    assert o._purut == [] and o._mittari is None


def test_jaettavien_rajaus(hass):
    s = K.Klevrasilta.__new__(K.Klevrasilta)
    s.hass, s.suodatin = hass, {ANT}
    sauna = types.SimpleNamespace(entity_id="sensor.saunan_lampeneminen", attributes={"klevra_sauna": True, "lahde": ANT}, state="lepo")
    assert s._jaettu(sauna.entity_id, sauna) is True
    s.suodatin = {"sensor.muu"}
    assert s._jaettu(sauna.entity_id, sauna) is False
