"""🎵 Haku ja jono hallintatehtävinä oikean Home Assistantin palvelukutsujen läpi (musiikkihaku.py)."""
import asyncio
import time

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import SupportsResponse
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry
from types import SimpleNamespace as N

from custom_components.klevra import hallinta


@pytest.fixture
def koti(hass):
    e = MockConfigEntry(domain="music_assistant", unique_id="x")
    e.add_to_hass(hass)
    reg = er.async_get(hass)
    kei = reg.async_get_or_create("media_player", "music_assistant", "kei", suggested_object_id="keittio", config_entry=e).entity_id
    muu = reg.async_get_or_create("media_player", "sonos", "m", suggested_object_id="muu").entity_id
    return N(hass=hass, kei=kei, muu=muu, jaetut={kei, muu})


async def test_jono_ja_haku_palveluista(koti):
    async def jono(c):
        return {koti.kei: {"items": 1, "current_index": 0, "current_item": {"name": "x", "media_item": {"name": "Kappale", "image": "https://i.scdn.co/image/koe"}}, "queue_items": []}}
    koti.hass.services.async_register("music_assistant", "get_queue", jono, supports_response=SupportsResponse.ONLY)
    h = hallinta.Hallinta(koti.hass, lambda x: x in koti.jaetut)
    assert await h.suorita("musiikki_jono", {"entity_id": koti.kei}) == (True, {"nyt": {"nimi": "Kappale", "alarivi": "", "tunnus": None, "kuva": "https://i.scdn.co/image/koe", "uri": None}, "seuraavat": [], "yhteensa": 1})
    assert await h.suorita("musiikki_jono", {"entity_id": koti.muu}) == (False, {"syy": "soitin_ei_kelpaa"})
    assert await h.suorita("musiikki_haku", {"haku": "xx"}) == (True, {"ma": False, "tulokset": []})


async def test_soittolistan_kappaleet_haetaan_uudelleen_taustalla(koti):
    """Niko 28.12.2026 klo 16.22: Spotifyssa muokattu lista näkyy muokattuna. Oikean Home Assistantin taustatyöllä."""
    vanha, uusi = ([{"uri": f"spotify--a://track/kappale{x}0000000000", "name": x, "media_type": "track"}] for x in ("vanha", "uusi"))
    muisti = [vanha]

    async def komento(_nimi, force_refresh=False, **_t):
        if force_refresh:
            await asyncio.sleep(0.01)
            muisti[0] = uusi
        return muisti[0]
    e = MockConfigEntry(domain="music_assistant", title="MA")
    e.add_to_hass(koti.hass)
    e.runtime_data = N(mass=N(send_command=komento))
    e.mock_state(koti.hass, ConfigEntryState.LOADED)
    h, t = hallinta.Hallinta(koti.hass, lambda x: x in koti.jaetut), {"uri": "spotify://playlist/listaA0000000001"}
    r = (await h.suorita("musiikki_lista", t))[1]
    assert (r["kappaleet"][0]["nimi"], r["haettu"], r["haku"]) == ("vanha", None, "kaynnissa")
    await koti.hass.async_block_till_done(wait_background_tasks=True)
    r = (await h.suorita("musiikki_lista", t))[1]
    assert (r["kappaleet"][0]["nimi"], r["haku"]) == ("uusi", "valmis") and abs(r["haettu"] - time.time()) < 5
    e.mock_state(koti.hass, ConfigEntryState.NOT_LOADED)
