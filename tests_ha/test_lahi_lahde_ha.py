"""Lähirajapinnan lähettäjäkohtainen virhelaskenta ja etäpyynnön rajaus oikealla HA-ytimellä ja HTTP-näkymällä."""
import pytest
from homeassistant.setup import async_setup_component

from custom_components.klevra import lahi

POLUT = (lahi.POLKU, lahi.POLKU + "/tilat", lahi.POLKU + "/historia")


@pytest.fixture
async def koti(hass, hass_client_no_auth):
    assert await async_setup_component(hass, "http", {})
    avain = lahi.LahiAvain(hass)
    await avain.lataa()
    lahi.rekisteroi(hass, avain)
    hass.states.async_set("light.olohuone", "off")
    return avain, await hass_client_no_auth()


async def test_kotiverkon_pyynto_toimii(koti):
    avain, c = koti
    assert (await c.get(lahi.POLKU, headers={lahi.OTSAKE: avain.avain})).status == 200
    r = await c.get(lahi.POLKU + "/tilat", headers={lahi.OTSAKE: avain.avain})
    assert r.status == 200 and "light.olohuone" in (await r.json())["tilat"]
    assert (await c.get(lahi.POLKU, headers={lahi.OTSAKE: "vaara"})).status == 401


async def test_etapyynto_saa_aina_404(koti, monkeypatch):
    avain, c = koti
    monkeypatch.setattr(lahi, "_vertainen", lambda request: "172.30.33.7")
    for polku in POLUT:
        for otsakkeet in ({lahi.OTSAKE: avain.avain, "CF-Ray": "abc"}, {lahi.OTSAKE: "vaara", "CF-Connecting-IP": "203.0.113.9"}, {"CF-Ray": "abc"}):
            assert (await c.get(polku, headers=otsakkeet)).status == 404
    r = await c.post(lahi.POLKU, json={"entity_id": "light.olohuone", "kyky": "onoff", "arvo": True}, headers={lahi.OTSAKE: avain.avain, "CF-Ray": "abc"})
    assert r.status == 404
    # Sama verkko ilman etäotsaketta on kodin oma välitys: toimii avaimella.
    assert (await c.get(lahi.POLKU, headers={lahi.OTSAKE: avain.avain})).status == 200


async def test_etapyynnon_virheet_eivat_lukitse_kotia(koti, monkeypatch):
    avain, c = koti
    monkeypatch.setattr(lahi, "_vertainen", lambda request: "172.30.33.7")
    for _ in range(lahi.VIRHEITA_KATTO * 3):
        assert (await c.get(lahi.POLKU, headers={lahi.OTSAKE: "vaara", "CF-Ray": "abc"})).status == 404
    monkeypatch.undo()
    assert (await c.get(lahi.POLKU, headers={lahi.OTSAKE: avain.avain})).status == 200


async def test_toisen_lahettajan_virheet_eivat_lukitse_muita(koti, monkeypatch):
    avain, c = koti
    monkeypatch.setattr(lahi, "_lahde", lambda request: "192.168.1.50")
    for _ in range(lahi.VIRHEITA_KATTO):
        assert (await c.get(lahi.POLKU, headers={lahi.OTSAKE: "vaara"})).status == 401
    assert (await c.get(lahi.POLKU, headers={lahi.OTSAKE: avain.avain})).status == 401      # tämä lähettäjä on lukossa
    monkeypatch.setattr(lahi, "_lahde", lambda request: "192.168.1.20")
    assert (await c.get(lahi.POLKU, headers={lahi.OTSAKE: avain.avain})).status == 200      # muut eivät
    assert (await c.get(lahi.POLKU + "/tilat", headers={lahi.OTSAKE: avain.avain})).status == 200
