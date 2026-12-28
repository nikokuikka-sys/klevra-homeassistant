"""🎵 Haku ja jono hallintatehtävinä oikean Home Assistantin palvelukutsujen läpi (musiikkihaku.py)."""
import pytest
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
    assert await h.suorita("musiikki_jono", {"entity_id": koti.kei}) == (True, {"nyt": {"nimi": "Kappale", "alarivi": "", "tunnus": None, "kuva": "https://i.scdn.co/image/koe"}, "seuraavat": [], "yhteensa": 1})
    assert await h.suorita("musiikki_jono", {"entity_id": koti.muu}) == (False, {"syy": "soitin_ei_kelpaa"})
    assert await h.suorita("musiikki_haku", {"haku": "xx"}) == (True, {"ma": False, "tulokset": []})
