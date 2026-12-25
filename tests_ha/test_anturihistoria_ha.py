"""📈 Selattava anturin historia oikealla tallentimella (HALLINTA 139)."""
from datetime import timedelta

import pytest
from homeassistant.components.recorder.models import StatisticMeanType
from homeassistant.components.recorder.statistics import async_import_statistics
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.components.recorder.common import async_wait_recording_done

from custom_components.klevra.hallinta import Hallinta, Hylatty


@pytest.fixture(autouse=True)
async def _omat(recorder_mock, hass, enable_custom_integrations):
    """Tallennin ennen `hass`ia (testikehys vaatii)."""
    return


async def hae(hass, rajattu=False, **tiedot):
    return (await Hallinta(hass, jaettu=lambda _: True, rajattu=lambda: rajattu)._anturi_historia(tiedot))["anturi_historia"]


async def tilasto(hass, eid, alku, tunnit):
    hass.states.async_set(eid, "20", {"state_class": "measurement", "unit_of_measurement": "°C", "device_class": "temperature"})
    async_import_statistics(hass, {"statistic_id": eid, "source": "recorder", "name": None, "unit_of_measurement": "°C", "unit_class": "temperature",
                                   "has_sum": False, "mean_type": StatisticMeanType.ARITHMETIC},
                            [{"start": alku + timedelta(hours=i), "mean": 20 + i, "min": 19 + i, "max": 21 + i} for i in range(tunnit)])
    await async_wait_recording_done(hass)


async def test_vanha_viikko_loytyy_ja_alkaen_on_ensimmainen_rivi(hass):
    alku = dt_util.utcnow().replace(minute=0, second=0, microsecond=0) - timedelta(days=60)
    await tilasto(hass, "sensor.ulko", alku, 30)
    a = alku.timestamp()
    v = await hae(hass, entiteetti="sensor.ulko", alku=a + 6 * 3600, loppu=a + 9 * 3600, tarkkuus="hour")
    assert [(p["t"], p["ka"]) for p in v["pisteet"]] == [(a + 6 * 3600, 26), (a + 7 * 3600, 27), (a + 8 * 3600, 28)]
    assert (v["alkaen"], v["tarkkuus"], v["laji"], v["yksikko"]) == (a, "hour", "mittaus", "°C")
    tyhja = await hae(hass, entiteetti="sensor.ulko", alku=a - 86400, loppu=a, tarkkuus="hour")
    assert tyhja["pisteet"] == [] and tyhja["alkaen"] == a and tyhja["lahde"] == "tilastot"      # ei vaihdu tilamuutoksiin


async def test_oma_mittari_nimella_eika_tunnus_lahde(hass):
    with pytest.raises(Hylatty, match="anturia_ei_ole"):
        await hae(hass, entiteetti="klevra:lampo_c", alku=0, loppu=3600, tarkkuus="hour")
    eid = er.async_get(hass).async_get_or_create("sensor", "klevra", "klevra_laite_lampo_c").entity_id
    alku = dt_util.utcnow().replace(minute=0, second=0, microsecond=0) - timedelta(hours=5)
    await tilasto(hass, eid, alku, 3)
    a = alku.timestamp()
    v = await hae(hass, entiteetti="klevra:lampo_c", alku=a, loppu=a + 86400, tarkkuus="hour")
    assert v["entiteetti"] == "klevra:lampo_c" and len(v["pisteet"]) == 3 and eid not in str(v)
    for syy, t in (("laitetta_ei_loydy", {"entiteetti": "sensor.poistettu"}), ("anturia_ei_ole", {"entiteetti": "sensor.poistettu", "alku": 0, "loppu": 60, "tarkkuus": "hour"}),
                   ("laite_ei_kelpaa", {"entiteetti": "klevra:muu"}), ("laite_ei_jaettu", {"entiteetti": "klevra:lampo_c", "rajattu": True}),
                   ("jakso_ei_kelpaa", {"entiteetti": eid, "alku": 0, "loppu": 801 * 3600, "tarkkuus": "hour"})):
        with pytest.raises(Hylatty, match=syy):
            await hae(hass, **t)


async def test_vanha_jakso_ennallaan(hass):
    alku = dt_util.utcnow().replace(minute=0, second=0, microsecond=0) - timedelta(hours=5)
    await tilasto(hass, "sensor.ulko", alku, 3)
    v = await hae(hass, entiteetti="sensor.ulko", jakso="7pv")
    assert len(v["pisteet"]) == 3 and v["jakso"] == "7pv" and "alkaen" not in v
