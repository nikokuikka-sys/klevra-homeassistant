"""🛟 ehdotus_vahti oikealla HA-ytimellä: aito vallox-integraatio ja aito tallennin. Kone on keksitty."""
from datetime import timedelta

import pytest

pytest.importorskip("vallox_websocket_api")

from homeassistant.setup import async_setup_component  # noqa: E402
from homeassistant.util import dt as dt_util  # noqa: E402

from custom_components.klevra import taloasetus_ha as H  # noqa: E402
from custom_components.klevra.hallinta import Hallinta  # noqa: E402
from test_ilmanvaihtotiedot_ha import vallox  # noqa: E402, F401
from test_taloasetus_ha import _aja, kone  # noqa: E402, F401


@pytest.fixture(autouse=True)
async def _omat(recorder_mock, hass, enable_custom_integrations):
    return


async def test_vahti_lukee_aidon_integraation_anturit_ja_tilaston(hass, kone):  # noqa: F811
    """🛟 ehdotus_vahti: aidot translation_key:t, aito tallennin ja sen tuntitilasto. Huone viilenee → entinen asetus palaa."""
    import time

    from homeassistant.components.recorder.statistics import async_import_statistics
    from pytest_homeassistant_custom_component.components.recorder.common import async_wait_recording_done

    assert await async_setup_component(hass, "homeassistant", {})
    ok, r = await _aja(hass, kohde="iv_tuloilma_koti", arvo=19, nyt=17, vahti=7)
    assert ok and r["talo_asetus"]["vahti"] is True
    o = H.hae(hass)
    anturit = o._anturit("iv_tuloilma_koti")
    assert set(anturit) == {"huone", "tulo", "kosteus"}, anturit
    nyt = dt_util.utcnow().replace(minute=0, second=0, microsecond=0)
    o.vahdit["iv_tuloilma_koti"]["aika"] = int(time.time()) - 6 * 3600
    for nimi, arvo, yksikko, luokka in (("huone", 18.5, "°C", "temperature"), ("tulo", 17.0, "°C", "temperature"), ("kosteus", 30.0, "%", None)):
        meta = {"has_mean": True, "mean_type": 1, "has_sum": False, "name": None, "source": "recorder", "statistic_id": anturit[nimi], "unit_of_measurement": yksikko, "unit_class": luokka}
        async_import_statistics(hass, meta, [{"start": nyt - timedelta(hours=h), "mean": arvo, "min": arvo, "max": arvo} for h in range(1, 20)])
    await async_wait_recording_done(hass)
    assert len(await o._tunnit("iv_tuloilma_koti", int(time.time()) - 30 * 3600)) == 19
    await o._vahtikierros()
    ok, r = await Hallinta(hass).suorita("ehdotus_vahti", {})
    (v,) = r["ehdotus_vahti"]["vahdit"]
    assert ok and (v["id"], v["syy"], v["nyt_c"]) == (7, "viileni", 18.5) and kone.kirjoitukset[-1] == {"A_CYC_HOME_AIR_TEMP_TARGET": 17.0}, v
