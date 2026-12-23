"""🎬 Ajastetun tilanteen anturi oikealla HA-ytimellä: näyttää kodissa voimassa olevan ajan, päivittyy asetuksesta ja ajosta, siivoutuu käynnistyksessä."""
from datetime import datetime, timedelta
import logging
import time

import pytest
from homeassistant.helpers import entity_platform
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.klevra import sensor as S
from custom_components.klevra.skeneajastus_ha import SKENE_AVAIN, SkeneHa

_ALUSTAT = []


@pytest.fixture(autouse=True)
async def _pura(hass):
    await hass.config.async_set_time_zone("Europe/Helsinki")
    yield
    while _ALUSTAT:
        await _ALUSTAT.pop().async_reset()


async def _alusta(hass, entry):
    ep = entity_platform.EntityPlatform(hass=hass, logger=logging.getLogger("t"), domain="sensor", platform_name="klevra", platform=S,
                                        scan_interval=timedelta(seconds=30), entity_namespace=None)
    assert await ep.async_setup_entry(entry)
    _ALUSTAT.append(ep)
    await hass.async_block_till_done()


def _t(kello, i=7, nimi="Aamu kahvi"):
    return {"id": i, "nimi": nimi, "paivat": [0, 1, 2, 3, 4, 5, 6], "alku": {"laji": "kello", "kello": kello}, "loppu": None,
            "toiminnot": [{"entity_id": "switch.keitin", "kyky": "onoff", "arvo": True}], "lopeta_toiminnot": [], "ohita": []}


async def _koti(hass, *tilanteet):
    entry = MockConfigEntry(domain="klevra")
    entry.add_to_hass(hass)
    skene = hass.data[SKENE_AVAIN] = SkeneHa(hass)
    if tilanteet:
        await skene.aseta({"versio": 1, "tilanteet": list(tilanteet)})
    await _alusta(hass, entry)
    return entry, skene


def _tila(hass, i=7):
    eid = er.async_get(hass).async_get_entity_id("sensor", "klevra", f"klevra_tilanteen_ajastus_{i}")
    return hass.states.get(eid) if eid else None


async def test_nayttaa_kodin_ajan_ja_paivittyy(hass):
    _e, skene = await _koti(hass, _t("06:45"))
    s = _tila(hass)
    assert s.attributes["friendly_name"] == "Aamu kahvi ajastus" and s.attributes["device_class"] == "timestamp"
    assert dt_util.as_local(datetime.fromisoformat(s.state)).strftime("%H:%M") == "06:45" and s.attributes["aika"] == "klo 6.45"
    await skene.aseta({"versio": 2, "tilanteet": [_t("07:30")]})
    await hass.async_block_till_done()
    s = _tila(hass)
    assert dt_util.as_local(datetime.fromisoformat(s.state)).strftime("%H:%M") == "07:30" and s.attributes["aika"] == "klo 7.30"


async def test_uusi_tilanne_saa_anturin_ja_poistettu_on_tuntematon(hass):
    _e, skene = await _koti(hass)
    assert _tila(hass) is None
    await skene.aseta({"versio": 2, "tilanteet": [_t("07:30")]})
    await hass.async_block_till_done()
    assert _tila(hass).attributes["kodissa"] is True
    await skene.poista({"versio": 3})
    await hass.async_block_till_done()
    assert _tila(hass).state == "unknown" and _tila(hass).attributes["kodissa"] is False


async def test_viimeisin_ajo(hass):
    kutsut = []
    hass.services.async_register("switch", "turn_on", lambda k: kutsut.append(k))
    nyt = dt_util.now()
    _e, skene = await _koti(hass, _t(nyt.strftime("%H:%M")))
    skene.a.viimeksi = time.time() - 90
    await skene._aja()
    await hass.async_block_till_done()
    s = _tila(hass)
    assert len(kutsut) == 1 and s.attributes["viimeisin_tulos"] == "ajettu" and s.attributes["viimeisin_ajo"][11:16] == nyt.strftime("%H:%M")


async def test_poistuneen_anturi_siivotaan_kaynnistyksessa_muut_jaavat(hass):
    entry = MockConfigEntry(domain="klevra")
    entry.add_to_hass(hass)
    rek = er.async_get(hass)
    for u in ("klevra_tilanteen_ajastus_99", "klevra_tilanteen_ajastus_7", "klevra_muu"):
        rek.async_get_or_create("sensor", "klevra", u, config_entry=entry)
    skene = hass.data[SKENE_AVAIN] = SkeneHa(hass)
    await skene.aseta({"versio": 1, "tilanteet": [_t("06:45")]})
    await _alusta(hass, entry)
    on = lambda u: rek.async_get_entity_id("sensor", "klevra", u) is not None  # noqa: E731
    assert not on("klevra_tilanteen_ajastus_99") and on("klevra_tilanteen_ajastus_7") and on("klevra_muu")


async def test_anturin_virhe_ei_esta_kuittausta(hass):
    _e, skene = await _koti(hass, _t("06:45"))
    skene.kuuntelijat.append(lambda: 1 / 0)
    r = await skene.aseta({"versio": 2, "tilanteet": [_t("07:30")]})
    assert r["versio"] == 2 and r["voimassa"] == [7]


async def test_ei_lahde_sovellukseen_laitteena(hass):
    from types import SimpleNamespace

    import custom_components.klevra as K

    await _koti(hass, _t("06:45"))
    silta = next(c for c in vars(K).values() if isinstance(c, type) and "_jaettu" in vars(c))
    hass.states.async_set("sensor.lampo", "20")
    for suodatin in (set(), {_tila(hass).entity_id}):
        k = SimpleNamespace(hass=hass, suodatin=suodatin)
        assert silta._jaettu(k, _tila(hass).entity_id) is False and silta._jaettu(k, "sensor.lampo") is (not suodatin)
        assert silta._kerää(k, vain=[_tila(hass).entity_id]) == []
