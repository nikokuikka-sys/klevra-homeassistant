"""Oikealla HA-ytimellä (Niko 24.12.2026): saunatilan automaatio keskeyttää toisen, lisäosa kirjaa alun ja lopun, myös HA:n
uudelleenkäynnistys kesken saunatilan."""
import pytest
from homeassistant.core import Context
from homeassistant.setup import async_setup_component

from custom_components.klevra.saunaohitukset import SaunaOhitukset

LIIKE, ALKU, LOPPU = "automation.liikevalo", "automation.sauna_alku", "automation.sauna_loppu"


def _auto(tunnus, nimi, toiminnot):
    return {"id": tunnus, "alias": nimi, "triggers": [{"trigger": "event", "event_type": tunnus}], "actions": toiminnot}


@pytest.fixture
async def automaatiot(hass):
    pois = [{"action": "automation.turn_off", "target": {"entity_id": LIIKE}}]
    paalle = [{"action": "automation.turn_on", "target": {"entity_id": LIIKE}}]
    assert await async_setup_component(hass, "automation", {"automation": [
        _auto("klevra_liike", "Liikevalo", []),
        _auto("klevra_psaunatila5", "Sauna alku", pois),
        _auto("klevra_psaunatila5_pois", "Sauna loppu", paalle),
    ]})
    await hass.async_block_till_done()


async def _aja(hass, automaatio):
    await hass.services.async_call("automation", "trigger", {"entity_id": automaatio}, blocking=True, context=Context())
    await hass.async_block_till_done()


async def test_kirjaa_alun_ja_lopun(hass, automaatiot):
    o = SaunaOhitukset(hass)
    await o.lataa()
    await _aja(hass, ALKU)
    assert hass.states.get(LIIKE).state == "off"
    assert len(o.lue(LIIKE)) == 1 and o.lue(LIIKE)[0]["loppu"] is None
    await _aja(hass, ALKU)                                  # tarkistuksen uusi käynnistys ei tuplaa riviä
    assert len(o.lue(LIIKE)) == 1
    await _aja(hass, LOPPU)
    assert o.lue(LIIKE)[0]["loppu"] is not None
    o.lopeta()


async def test_kayttajan_oma_pois_ei_ole_ohitus(hass, automaatiot):
    o = SaunaOhitukset(hass)
    await o.lataa()
    await hass.services.async_call("automation", "turn_off", {"entity_id": LIIKE}, blocking=True, context=Context())
    await hass.async_block_till_done()
    assert o.lue(LIIKE) == []
    o.lopeta()


async def test_uudelleenkaynnistys_kesken_saunatilan(hass, automaatiot, hass_storage):
    o = SaunaOhitukset(hass)
    await o.lataa()
    await _aja(hass, ALKU)
    o.lopeta()
    hass_storage["klevra.saunaohitukset"] = {"version": 1, "key": "klevra.saunaohitukset", "data": {"rivit": o.rivit}}
    u = SaunaOhitukset(hass)                                # HA takaisin, automaatio yhä pois
    await u.lataa()
    assert u.lue(LIIKE)[0]["loppu"] is None
    await _aja(hass, LOPPU)
    assert u.lue(LIIKE)[0]["loppu"] is not None
    u.lopeta()


async def test_paalle_palannut_suljetaan_latauksessa(hass, automaatiot, hass_storage):
    hass_storage["klevra.saunaohitukset"] = {"version": 1, "key": "klevra.saunaohitukset",
                                             "data": {"rivit": {LIIKE: [{"alku": 1, "loppu": None}]}}}
    o = SaunaOhitukset(hass)
    await o.lataa()
    assert o.lue(LIIKE)[0]["loppu"] is not None
    o.lopeta()


async def test_enintaan_20_rivia(hass, automaatiot):
    o = SaunaOhitukset(hass)
    await o.lataa()
    for _ in range(23):
        await _aja(hass, ALKU)
        await _aja(hass, LOPPU)
    assert len(o.lue(LIIKE)) == 20
    o.lopeta()
