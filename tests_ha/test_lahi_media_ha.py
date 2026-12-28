"""🎵 Musiikin jatko kotiverkossa oikealla HA-ytimellä ja HTTP-näkymällä: palohälytys estää sen, tauko toimii aina."""
import types

import pytest
from homeassistant.setup import async_setup_component

from custom_components.klevra import lahi

EID = "media_player.olohuone"


@pytest.fixture
async def ohjaa(hass, hass_client_no_auth):
    assert await async_setup_component(hass, "http", {})
    avain = lahi.LahiAvain(hass)
    await avain.lataa()
    lahi.rekisteroi(hass, avain)
    hass.states.async_set(EID, "paused")
    kutsut = []
    for p in ("media_play", "media_pause", "volume_set", "media_next_track", "media_previous_track"):
        hass.services.async_register("media_player", p, lambda c: kutsut.append(c.service))
    client = await hass_client_no_auth()

    async def aja(kyky, arvo):
        r = await client.post(lahi.POLKU, json={"entity_id": EID, "kyky": kyky, "arvo": arvo}, headers={lahi.OTSAKE: avain.avain})
        return r.status, (await r.json()).get("syy"), kutsut
    return aja


@pytest.mark.parametrize("palaa", [True, False, None])
async def test_jatko_estyy_vain_palohalytyksessa(hass, ohjaa, palaa):
    if palaa is not None:
        hass.data["klevra_paloturva"] = types.SimpleNamespace(p=types.SimpleNamespace(aktiivinen=palaa))
    assert (await ohjaa("media_toisto", "toista"))[:2] == ((409, "palohalytys") if palaa else (200, None))
    assert (await ohjaa("media_toisto", "tauko"))[0] == 200
    for arvo in ("seuraava", "edellinen"):       # hyppy käynnistää musiikin useimmissa soittimissa
        assert (await ohjaa("media_toisto", arvo))[:2] == ((409, "palohalytys") if palaa else (200, None))
    s, _, kutsut = await ohjaa("media_aani", 20)
    assert s == 200 and kutsut == ([] if palaa else ["media_play"]) + ["media_pause"] + ([] if palaa else ["media_next_track", "media_previous_track"]) + ["volume_set"]


async def test_kuulutus_ei_esta_jatkoa(hass, ohjaa):
    from custom_components.klevra import soittovuoro

    soittovuoro.hae(hass)
    hass.services.async_register("tts", "speak", lambda _c: None)
    await hass.services.async_call("tts", "speak", {"message": "Ovikello"}, blocking=True)
    assert soittovuoro.hae(hass).este() == "kuulutus_kesken" and (await ohjaa("media_toisto", "toista"))[0] == 200


@pytest.mark.parametrize("tila,ottaa,odotus", [("playing", True, 20), ("playing", False, 6), ("paused", False, None)])
async def test_vastaus_kertoo_laitteen_tason_eika_pyydettya(hass, hass_client_no_auth, monkeypatch, tila, ottaa, odotus):
    """Niko 28.12.2026: säädin ei muuttanut ääntä, ja vastaus oli silti pelkkä «ok»."""
    monkeypatch.setattr(lahi, "AANI_ODOTUS_S", 0.2)
    assert await async_setup_component(hass, "http", {})
    avain = lahi.LahiAvain(hass)
    await avain.lataa()
    lahi.rekisteroi(hass, avain)
    hass.states.async_set(EID, tila, {"volume_level": 0.06})

    async def saada(c):
        if ottaa:
            hass.loop.call_later(0.05, lambda: hass.states.async_set(EID, tila, {"volume_level": c.data["volume_level"]}))
    hass.services.async_register("media_player", "volume_set", saada)
    hass.services.async_register("media_player", "media_pause", saada)
    client = await hass_client_no_auth()

    async def laheta(kyky, arvo):
        return await (await client.post(lahi.POLKU, json={"entity_id": EID, "kyky": kyky, "arvo": arvo}, headers={lahi.OTSAKE: avain.avain})).json()
    v = await laheta("media_aani", 20)
    assert v["ok"] is True and v["aani"] == odotus
    assert "aani" not in await laheta("media_toisto", "tauko")
