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
