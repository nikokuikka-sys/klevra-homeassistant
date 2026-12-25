"""Oikealla HA-ytimellä (Niko 25.12.2026: HA 5 min virroitta saunan aikana). Katkon jälkeen `_liike` ja `valot lopuksi` alkavat sammutettuina;
kolme tapausta: löylyhuone yhä kuuma, jäähtymässä, jäähtyi katkon aikana. Lisäksi turva-aika ja lopetettu sauna."""
import asyncio
import json
import pathlib
import time

import pytest
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import async_mock_service

from custom_components.klevra.saunapalautus import SaunaPalautus

ALKU, LIIKE, POIS, VALOT, KOTI = ("automation.sauna", "automation.sauna_liikevalo", "automation.sauna_paattyi",
                                  "automation.sauna_valot", "automation.liikevalo")
ANTURI, KIUAS = "sensor.loyly", "sensor.kiuas_tila"


def _auto(tunnus, nimi, toiminnot, laukaisimet=None, **lisa):
    return {"id": tunnus, "alias": nimi, "triggers": laukaisimet or [{"trigger": "event", "event_type": tunnus}], "actions": toiminnot, **lisa}


def _kytke(palvelu, *e):
    return {"action": f"automation.{palvelu}", "target": {"entity_id": list(e)}}


async def _koti(hass, lampo, kiuas=None):
    hass.states.async_set(ANTURI, lampo)
    if kiuas:
        hass.states.async_set(KIUAS, kiuas)
    loppu = [{"trigger": "numeric_state", "entity_id": ANTURI, "below": 45, "for": {"seconds": 300}}]
    if kiuas:
        loppu.insert(0, {"trigger": "state", "entity_id": KIUAS, "to": "pois"})
    assert await async_setup_component(hass, "automation", {"automation": [
        _auto("klevra_liike", "Liikevalo", []),
        _auto("klevra_psaunatila5_liike", "Sauna liikevalo", [], initial_state=False),
        _auto("klevra_psaunavalot5", "Sauna valot", [], [{"trigger": "state", "entity_id": LIIKE, "to": "off"}], initial_state=False),
        _auto("klevra_psaunatila5", "Sauna", [_kytke("turn_off", KOTI), {"delay": {"hours": 4, "minutes": 0, "seconds": 0}}]),
        _auto("klevra_psaunatila5_pois", "Sauna päättyi", [_kytke("turn_on", KOTI), _kytke("turn_off", LIIKE)], loppu),
    ]})
    await hass.async_block_till_done()


async def _palauta(hass, hass_storage, alkoi_s_sitten=1200):
    hass_storage["klevra.saunapalautus"] = {"version": 1, "key": "klevra.saunapalautus",
                                            "data": {"kaynnissa": {"klevra_psaunatila5": time.time() - alkoi_s_sitten}}}
    p = SaunaPalautus(hass)
    await p.lataa()
    await hass.async_block_till_done()
    return p


def _tila(hass, *e):
    return [hass.states.get(x).state for x in e]


@pytest.mark.parametrize("lampo", ["80", "50"])   # yhä kuuma, jo jäähtymässä
async def test_sauna_jatkuu(hass, hass_storage, lampo):
    await _koti(hass, lampo)
    assert _tila(hass, LIIKE, VALOT, KOTI) == ["off", "off", "on"]      # HA:n oma tila käynnistyksen jälkeen: väärä
    p = await _palauta(hass, hass_storage)
    assert _tila(hass, LIIKE, VALOT, KOTI) == ["on", "on", "off"]
    p.lopeta()


@pytest.mark.parametrize("lampo,kiuas,sitten", [("30", None, 1200), ("80", "pois", 1200), ("80", None, 5 * 3600)])
async def test_sauna_paattyy(hass, hass_storage, lampo, kiuas, sitten):
    """Jäähtyi katkon aikana, kiuas «pois», turva-aika täyttyi: tauotettu automaatio palaa ja merkki sammuu."""
    await _koti(hass, lampo, kiuas)
    await hass.services.async_call("automation", "turn_off", {"entity_id": KOTI}, blocking=True)
    p = await _palauta(hass, hass_storage, sitten)
    assert _tila(hass, LIIKE, KOTI) == ["off", "on"]
    assert p.kaynnissa == {}
    p.lopeta()


async def test_kirjaa_vain_kaynnissa_olevan(hass, hass_storage):
    await _koti(hass, "80")
    p = SaunaPalautus(hass)
    await p.lataa()
    await hass.services.async_call("automation", "turn_on", {"entity_id": LIIKE}, blocking=True)
    await hass.async_block_till_done()
    assert "klevra_psaunatila5" in p.kaynnissa
    await hass.services.async_call("automation", "turn_off", {"entity_id": LIIKE}, blocking=True)
    await hass.async_block_till_done()
    assert p.kaynnissa == {}                                              # lopetettu sauna ei herää
    p.lopeta()


async def test_ilman_kirjausta_ei_muuta_mitaan(hass, hass_storage):
    await _koti(hass, "80")
    p = SaunaPalautus(hass)
    await p.lataa()
    await hass.async_block_till_done()
    assert _tila(hass, LIIKE, VALOT, KOTI) == ["off", "off", "on"]
    p.lopeta()


# ── Palvelimen oikeat paketit (klevra-home automaatiopohjat.js, saunapaketit.json) lisäosan omalla muunnoksella ──
def _pohja():
    from custom_components.klevra import hallinta

    h = hallinta.Hallinta(None)
    paketit = json.loads((pathlib.Path(__file__).parent / "saunapaketit.json").read_text())
    return [h._automaatio_yaml(p) for p in paketit]


@pytest.mark.parametrize("lampo,jatkuu", [("80", True), ("50", True), ("30", False)])
async def test_palvelimen_paketit_katkon_jalkeen(hass, hass_storage, lampo, jatkuu):
    for palvelu in ("turn_on", "turn_off"):
        async_mock_service(hass, "light", palvelu)
    hass.states.async_set("sensor.loyly", lampo, {"device_class": "temperature"})
    hass.states.async_set("binary_sensor.liike", "off")
    autot = _pohja() + [_auto("klevra_pliikevaloliike", "Liikevalo", [])]
    assert await async_setup_component(hass, "automation", {"automation": autot})
    await asyncio.sleep(0.5)   # `valot lopuksi` jää odottamaan liikettä: block_till_done ei palaisi
    liike, valot, koti = "automation.saunatila_liikevalo", "automation.saunatila_valot_lopuksi", "automation.liikevalo"
    assert _tila(hass, liike, valot) == ["off", "off"]
    hass_storage["klevra.saunapalautus"] = {"version": 1, "key": "klevra.saunapalautus",
                                            "data": {"kaynnissa": {"klevra_psaunatilasaunatila": time.time() - 1200}}}
    p = SaunaPalautus(hass)
    await p.lataa()
    await asyncio.sleep(0.5)   # `valot lopuksi` jää odottamaan liikettä: block_till_done ei palaisi
    assert _tila(hass, liike, valot, koti) == (["on", "on", "off"] if jatkuu else ["off", "on", "on"])
    assert (p.kaynnissa != {}) == jatkuu
    p.lopeta()
    # Aikalaukaisijat (tarkistus 5 min, jäähtynyt 10 min) ja odotukset pois: uudempi testiympäristö vaatii, ettei ajastimia jää.
    await hass.services.async_call("automation", "turn_off", {"entity_id": [s.entity_id for s in hass.states.async_all("automation")]}, blocking=True)


async def test_turva_aika_jatkuu_alkuhetkesta(hass, hass_storage):
    """🔴 Turva-aika ei ala alusta: 4 h saunasta sekunti jäljellä → loppu ajetaan sekunnin päästä, vaikka löylyhuone on kuuma."""
    await _koti(hass, "80")
    p = await _palauta(hass, hass_storage, 4 * 3600 - 1)
    assert _tila(hass, LIIKE) == ["on"]
    await asyncio.sleep(1.5)
    assert _tila(hass, LIIKE, KOTI) == ["off", "on"]
    p.lopeta()


# ── «Lopeta saunatila» käsin ja valot ennen saunaa (Niko 25.12.2026) ──
async def _kasin_koti(hass, liike):
    from pytest_homeassistant_custom_component.common import async_mock_service

    kutsut = async_mock_service(hass, "light", "turn_off")
    async_mock_service(hass, "light", "turn_on")
    hass.states.async_set("binary_sensor.liike", liike)
    hass.states.async_set("light.katto", "off")
    assert await async_setup_component(hass, "automation", {"automation": [
        _auto("klevra_lp_liike", "Liikevalo", [{"event": "liikevalo_ajettu"}], [{"trigger": "state", "entity_id": "binary_sensor.liike", "to": "on"}]),
        _auto("klevra_psaunatila5_liike", "Sauna liikevalo", []),
        _auto("klevra_psaunavalot5", "Sauna valot", [], [{"trigger": "state", "entity_id": LIIKE, "to": "off"},
                                                          {"trigger": "state", "entity_id": "binary_sensor.liike", "to": "on"}]),
        _auto("klevra_psaunatila5", "Sauna", [{"action": "light.turn_on", "target": {"entity_id": "light.katto"}}, _kytke("turn_off", KOTI)]),
        _auto("klevra_psaunatila5_pois", "Sauna päättyi", [_kytke("turn_on", KOTI), _kytke("turn_off", LIIKE)]),
    ]})
    await hass.async_block_till_done()
    p = SaunaPalautus(hass)
    await p.lataa()
    tapahtumat = []
    hass.bus.async_listen("liikevalo_ajettu", lambda e: tapahtumat.append(1))
    return p, kutsut, tapahtumat


async def _aja(hass, eid, context=None):
    await hass.services.async_call("automation", "trigger", {"entity_id": eid}, blocking=True, context=context)
    await asyncio.sleep(0.2)


async def test_alku_muistaa_valon_ennen_saunaa(hass, hass_storage):
    p, _k, _t = await _kasin_koti(hass, "off")
    await _aja(hass, ALKU)
    assert p.ennen["klevra_psaunatila5"]["light.katto"]["tila"] == "off"
    p.lopeta()


@pytest.mark.parametrize("liike,sammuu,liikevalo", [("off", True, False), ("on", False, True), ("unavailable", False, False)])
async def test_kasin_lopetus_valot(hass, hass_storage, liike, sammuu, liikevalo):
    p, kutsut, tapahtumat = await _kasin_koti(hass, liike)
    await _aja(hass, ALKU)                                              # muistiin: valo oli pois ennen saunaa
    hass.states.async_set("light.katto", "on")
    await hass.services.async_call("automation", "turn_on", {"entity_id": LIIKE}, blocking=True)
    await _aja(hass, POIS)
    await asyncio.sleep(2.5)
    assert bool(kutsut) == sammuu and bool(tapahtumat) == liikevalo
    p.lopeta()
    await hass.services.async_call("automation", "turn_off", {"entity_id": [s.entity_id for s in hass.states.async_all("automation")]}, blocking=True)


async def test_automaation_kaynnistama_lopetus_ei_ole_kasin(hass, hass_storage):
    """Turva-aika tai tarkistus: ajo lähtee toisesta automaatiosta → valoihin ei kosketa."""
    p, kutsut, _t = await _kasin_koti(hass, "off")
    assert await async_setup_component(hass, "script", {})
    hass.bus.async_listen("automation_triggered", lambda e: None)
    from homeassistant.core import Context

    k = Context()
    p._ajot.append(k.id)
    await _aja(hass, POIS, context=k)
    await asyncio.sleep(2.5)
    assert kutsut == []
    p.lopeta()


async def test_muisti_sailyy_uudelleenkaynnistyksen_yli(hass, hass_storage):
    p, _k, _t = await _kasin_koti(hass, "off")
    await _aja(hass, ALKU)
    p.lopeta()
    hass_storage["klevra.saunapalautus"] = {"version": 1, "key": "klevra.saunapalautus", "data": {"kaynnissa": {}, "ennen": p.ennen}}
    uusi = SaunaPalautus(hass)
    await uusi.lataa()
    assert uusi.ennen["klevra_psaunatila5"]["light.katto"]["tila"] == "off"
    uusi.lopeta()


async def test_vanhan_saunan_ajastin_ei_paata_uutta(hass, hass_storage):
    """🔴 Katkon jälkeen palautettu sauna jätti turva-ajan ajastimen: lopetus + uusi sauna ennen sen laukeamista (Pääkoodari 2 25.12.)."""
    await _koti(hass, "80")
    p = await _palauta(hass, hass_storage, 4 * 3600 - 3)
    await hass.services.async_call("automation", "turn_off", {"entity_id": LIIKE}, blocking=True)
    await asyncio.sleep(1)
    await hass.services.async_call("automation", "turn_on", {"entity_id": LIIKE}, blocking=True)
    await asyncio.sleep(2.5)
    assert _tila(hass, LIIKE) == ["on"]
    p.lopeta()


@pytest.mark.parametrize("ennen,odotettu", [({"tila": "on", "kirkkaus": 200}, ["on200"]), ({"tila": "off", "kirkkaus": None}, ["off"]), (None, [])])
async def test_kasin_lopetus_palauttaa_valon_saunaa_edeltaneeseen(hass, hass_storage, ennen, odotettu):
    """🔴 Ennen saunaa päällä ollut valo ei sammu; tuntemattomaan ei kosketa (Pääkoodari 2 25.12.)."""
    from pytest_homeassistant_custom_component.common import async_mock_service

    p, _kutsut, _t = await _kasin_koti(hass, "off")
    pois, paalle = async_mock_service(hass, "light", "turn_off"), async_mock_service(hass, "light", "turn_on")
    if ennen:
        p.ennen["klevra_psaunatila5"] = {"light.katto": ennen}
    hass.states.async_set("light.katto", "on")
    await p._valot_tavalliseen("klevra_psaunatila5")
    await asyncio.sleep(0.2)
    saatu = ["off" for _ in pois] + ["on%d" % k.data["brightness"] for k in paalle]
    assert saatu == odotettu
    p.lopeta()
