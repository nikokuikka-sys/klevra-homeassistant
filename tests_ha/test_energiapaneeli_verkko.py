"""⚡ energia_jakso löytää ostetun ja myydyn sähkön HA:n energiapaneelista kummassakin tallennusmuodossa (vanha flow_from/flow_to, uusi 1.3).

HA lataa asetuksen omasta tallennuksestaan, joten muoto on aina se, jota kyseinen HA-versio oikeasti käyttää."""
import time
from datetime import datetime, timezone

import pytest
from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder import statistics as S
from homeassistant.setup import async_setup_component

from custom_components.klevra import energiajakso as E
from custom_components.klevra.hallinta import Hallinta

T = 3600
VANHA = [{"type": "grid", "cost_adjustment_day": 0.0,
          "flow_from": [{"stat_energy_from": s, "stat_cost": None, "entity_energy_price": None, "number_energy_price": None} for s in ("sensor.yo", "sensor.paiva")],
          "flow_to": [{"stat_energy_to": "sensor.vienti", "stat_compensation": None, "entity_energy_price": None, "number_energy_price": None}]},
         {"type": "solar", "stat_energy_from": "sensor.aurinko", "config_entry_solar_forecast": None}]


@pytest.fixture(autouse=True)
async def _omat(recorder_mock, hass, enable_custom_integrations):
    """Testikehys vaatii tallentimen ennen `hass`-kiinnikettä (conftestin samanniminen tekisi toisin päin)."""
    return


async def _tuo(hass, eid, alku, summat):
    meta = {"has_mean": False, "has_sum": True, "name": None, "source": "recorder", "statistic_id": eid, "unit_of_measurement": "kWh"}
    if hasattr(S, "StatisticMeanType"):
        meta |= {"mean_type": S.StatisticMeanType.NONE, "unit_class": "energy"}
    S.async_import_statistics(hass, meta, [{"start": datetime.fromtimestamp(alku + i * T, timezone.utc), "sum": s, "state": s}
                                           for i, s in enumerate(summat)])


@pytest.fixture
async def paneeli(hass, hass_storage):
    """Vanhassa muodossa tallennettu paneeli: vanha HA pitää sen, uusi HA muuntaa sen itse latauksessa."""
    hass_storage["energy"] = {"version": 1, "minor_version": 2, "key": "energy",
                              "data": {"energy_sources": VANHA, "device_consumption": [], "device_consumption_water": []}}
    assert await async_setup_component(hass, "energy", {})
    from homeassistant.components.energy.data import async_get_manager

    alku = int(time.time()) // T * T - 5 * T
    for eid, summat in (("sensor.yo", [0, 1, 2]), ("sensor.paiva", [0, .5, 1.5]), ("sensor.vienti", [0, .2, .2]), ("sensor.aurinko", [0, 2, 5])):
        await _tuo(hass, eid, alku, summat)
    await hass.async_block_till_done()
    await get_instance(hass).async_add_executor_job(get_instance(hass).block_till_done)
    return (await async_get_manager(hass)).data, alku


async def test_ostettu_ja_myyty_loytyvat_tassa_ha_versiossa(paneeli, hass):
    data, alku = paneeli
    verkot = [s for s in data["energy_sources"] if s["type"] == "grid"]
    assert verkot and (all("flow_from" in v for v in verkot) or all("stat_energy_from" in v and "flow_from" not in v for v in verkot)), verkot
    r = E.roolit(data)
    assert {k: sorted(v) for k, v in r.items()} == {"verkosta": ["sensor.paiva", "sensor.yo"], "verkkoon": ["sensor.vienti"], "aurinko": ["sensor.aurinko"]}
    ok, d = await Hallinta(hass).suorita("energia_jakso", {"alku": datetime.fromtimestamp(alku + T, timezone.utc).isoformat(),
                                                           "loppu": datetime.fromtimestamp(alku + 3 * T, timezone.utc).isoformat()})
    assert ok and d["energia_jakso"]["energiapaneeli"] is True, d
    assert [(x["verkosta"], x["verkkoon"], x["aurinko"], x["akku_purku"]) for x in d["energia_jakso"]["tunnit"]] == [(1.5, .2, 2.0, None), (2.0, 0.0, 3.0, None)]


def test_tama_ha_versio_kattaa_odotetun_muodon():
    """Kertoo, kumpaa muotoa ajo todistaa: 2026.2.3 vanha (minor 2), 2026.10.4 uusi (minor 3)."""
    from homeassistant.components.energy import data as ED

    uusi = hasattr(ED, "_migrate_legacy_grid_to_unified")
    assert (ED.STORAGE_MINOR_VERSION >= 3) is uusi
