"""🔐 Seinätaulun vain luku -avain oikealla HA-ytimellä: HTTP, säilyvyys ja se, ettei avaimella voi ohjata."""
import base64
import hashlib
import hmac
import secrets
import time

import pytest
from homeassistant.setup import async_setup_component

from custom_components.klevra import lahi, laiteavain as L


@pytest.fixture
async def koti(hass, hass_client_no_auth):
    assert await async_setup_component(hass, "http", {})
    assert await async_setup_component(hass, "api", {})
    yhteinen = lahi.LahiAvain(hass)
    await yhteinen.lataa()
    lahi.rekisteroi(hass, yhteinen)
    a = L.Laiteavaimet(hass)
    await a.lataa()
    hass.data[L.LAITEAVAIMET] = a
    hass.states.async_set("light.olohuone", "on", {"brightness": 128})
    hass.states.async_set("lock.etuovi", "locked")
    return a, await a.luo("taulu-1"), await hass_client_no_auth()


def otsakkeet(r, polku, aika=None, metodi="GET", kerta=None):
    aika, kerta = str(int(time.time()) if aika is None else aika), kerta or secrets.token_hex(16)
    al = hmac.new(base64.b64decode(r["avain"]), f"{metodi}\n{polku}\n{aika}\n{kerta}".encode(), hashlib.sha256).hexdigest()
    return {"X-Klevra-Laite": r["avain_id"], "X-Klevra-Aika": aika, "X-Klevra-Kerta": kerta, "X-Klevra-Allekirjoitus": al}


async def hae(asiakas, r, polku, **k):
    from yarl import URL

    o = otsakkeet(r, polku, **k)
    v = await asiakas.get(URL(polku, encoded=True), headers=o)
    return v, await v.read(), o


async def test_luku_onnistuu_ja_vastaus_on_allekirjoitettu(koti):
    _, r, asiakas = koti
    for polku in (lahi.POLKU, lahi.POLKU + "/tilat", lahi.POLKU + "/tilat?id=light.olohuone%2Clock.etuovi"):
        v, runko, o = await hae(asiakas, r, polku)
        assert v.status == 200, runko
        assert v.headers["X-Klevra-Vastaus"] == hmac.new(base64.b64decode(r["avain"]), o["X-Klevra-Kerta"].encode() + b"\n" + runko, hashlib.sha256).hexdigest()
        assert r["avain"].encode() not in runko
    d = await v.json()
    assert list(d["tilat"]) == ["light.olohuone"]                          # lukko ei tule
    v, runko, _ = await hae(asiakas, r, lahi.POLKU + "/historia?alku=x&loppu=y")
    assert v.status == 400 and "X-Klevra-Vastaus" in v.headers              # myös virhe on allekirjoitettu


async def test_ohjaus_estetty(hass, koti):
    _, r, asiakas = koti
    kutsut = []
    hass.services.async_register("light", "turn_off", lambda c: kutsut.append(c))
    for lisa in ({}, {lahi.OTSAKE: r["avain"]}):
        v = await asiakas.post(lahi.POLKU, json={"entity_id": "light.olohuone", "kyky": "onoff", "arvo": False}, headers=otsakkeet(r, lahi.POLKU, metodi="POST") | lisa)
        assert v.status == 403 and (await v.json())["syy"] == "vain_luku"
    v = await asiakas.post(lahi.POLKU, json={"entity_id": "light.olohuone", "kyky": "onoff", "arvo": False}, headers={lahi.OTSAKE: r["avain"]})
    assert v.status == 401 and not kutsut                                   # laiteavain ei kelpaa yhteisenä avaimena
    assert (await asiakas.get("/api/states", headers=otsakkeet(r, "/api/states"))).status == 401


async def test_toisto_aika_ja_poisto(koti):
    a, r, asiakas = koti
    polku = lahi.POLKU + "/tilat"
    v, _, o = await hae(asiakas, r, polku)
    v2 = await asiakas.get(polku, headers=o)
    assert v.status == 200 and v2.status == 401 and (await v2.json())["syy"] == "kerta" and "X-Klevra-Vastaus" not in v2.headers
    v, runko, _ = await hae(asiakas, r, polku, aika=int(time.time()) - 500)
    assert v.status == 401 and abs((await v.json())["nyt"] - time.time()) < 5
    await a.poista("taulu-1")
    assert (await hae(asiakas, r, polku))[0].status == 401


async def test_avain_sailyy_kaynnistyksen_yli_ja_yhteinen_avain_ennallaan(hass, koti):
    _, r, asiakas = koti
    uusi = L.Laiteavaimet(hass)
    await uusi.lataa()
    hass.data[L.LAITEAVAIMET] = uusi
    assert (await hae(asiakas, r, lahi.POLKU))[0].status == 200
    v = await asiakas.get(lahi.POLKU, headers={lahi.OTSAKE: hass.data[lahi.LAHI_AVAIN].avain})
    d = await v.json()
    assert v.status == 200 and d["laiteavain"] == 1 and "X-Klevra-Vastaus" not in v.headers


async def test_tahtiraja_laitetta_kohden(koti):
    a, r, asiakas = koti
    toinen = await a.luo("taulu-2")
    koodit = [(await hae(asiakas, r, lahi.POLKU + "/tilat"))[0].status for _ in range(lahi.TILAT_TAHTI + 1)]
    if koodit.count(429) == 0:                                               # hidas kone: täytetään ikkuna suoraan
        a._tahdit[r["avain_id"]][:] = [time.monotonic()] * lahi.TILAT_TAHTI
        koodit.append((await hae(asiakas, r, lahi.POLKU + "/tilat"))[0].status)
    assert 429 in koodit and (await hae(asiakas, toinen, lahi.POLKU + "/tilat"))[0].status == 200


async def test_hallintatoiminnot(hass, koti):
    from custom_components.klevra.hallinta import Hallinta, Hylatty

    h = Hallinta.__new__(Hallinta)
    h.hass = hass
    d = (await h._lahi_laiteavain({"laite": "taulu-9"}))["lahi"]
    assert d["vain_luku"] is True and d["polku"] == lahi.POLKU and len(base64.b64decode(d["avain"])) == 32 and isinstance(d["osoitteet"], list)
    assert d["avain"] != hass.data[lahi.LAHI_AVAIN].avain
    assert await h._lahi_laiteavain_poista({"laite": "taulu-9"}) == {"poistettu": True}
    with pytest.raises(Hylatty):
        await h._lahi_laiteavain({"laite": "Ei Kelpaa"})
