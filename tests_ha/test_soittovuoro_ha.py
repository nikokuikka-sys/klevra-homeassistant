"""🎵 Klevran soittokomento oikean Home Assistantin palvelukutsujen läpi (soittovuoro.py): silta ei odota, virhe 29 siirtää musiikin ja tulos menee palvelimelle.
Ajettu lisäksi oikeaa Music Assistant 2.11.2:ta vasten Home Assistant 2026.12.3:lla (27.12.2026)."""
import asyncio
import time
from types import MethodType, SimpleNamespace as N

import pytest
import voluptuous as vol
from homeassistant.core import SupportsResponse
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv, entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.klevra import Klevrasilta, _lisaosa_tiedot, soittosyy, soittovuoro as SV

LISTA = {"media_content_id": "spotify://playlist/listaB0000000001", "media_content_type": "playlist", "enqueue": "replace"}


class Varattu(Exception):
    error_code = 29


@pytest.fixture
async def koti(hass, monkeypatch):
    # Soiton seuranta (soittosyy.py) jatkuu taustalla tunteja: tässä odotetaan kaikki taustatehtävät loppuun
    for k_, v_ in (("SEURANTA_S", .05), ("VALI_S", .01), ("SOITTO_S", .05), ("PALVELU_S", 1)):
        monkeypatch.setattr(soittosyy, k_, v_)
    e = MockConfigEntry(domain="music_assistant", unique_id="x")
    e.add_to_hass(hass)
    reg = er.async_get(hass)
    olo, kei = (reg.async_get_or_create("media_player", "music_assistant", t, suggested_object_id=n, config_entry=e).entity_id for t, n in (("olo", "olohuone"), ("kei", "keittio")))
    muu = reg.async_get_or_create("media_player", "sonos", "m", suggested_object_id="muu").entity_id
    k = N(hass=hass, olo=olo, kei=kei, muu=muu, kutsut=[], pysaytetty=[], virheet=[], heti=[], viive=0, jaetut={olo, kei, muu})

    async def pysayta(nimi, queue_id, **lisa):
        k.pysaytetty.append((nimi, queue_id, *lisa.values()))
    e.runtime_data = N(mass=N(
        send_command=pysayta, providers=[N(instance_id="spotify--a", domain="spotify", name="Spotify")],
        player_queues=[N(queue_id="olo", display_name="Olohuone", current_item=N(streamdetails=N(provider="spotify--a")))],
        players=[N(player_id="olo", name="Olohuone", active_source="olo", synced_to=None, active_group=None, playback_state="playing")]))

    async def palvelu(c):
        k.kutsut.append((c.domain, c.service, dict(c.data)))
        await asyncio.sleep(k.viive)
        if k.virheet:
            k.virheet.pop()
            raise HomeAssistantError("Spotify is already playing on Olohuone") from Varattu()
    hass.services.async_register("media_player", "play_media", palvelu)
    for x in ("transfer_queue", "play_media"):
        hass.services.async_register("music_assistant", x, palvelu)

    async def heti(eidit):
        k.heti.append((list(eidit), _lisaosa_tiedot(hass)["soittovuorot"][0]))
    s = N(hass=hass, suodatin=True, _jaettu=lambda x: x in k.jaetut, laheta_heti=heti)
    s._soitto = MethodType(Klevrasilta._soitto, s)

    async def aja(nimi, eid=kei, tiedot=LISTA, **lisa):
        alku = time.monotonic()
        await Klevrasilta._aja_komento(s, {"palvelu": nimi, "entiteetti": eid, "tiedot": tiedot, **lisa})
        k.silta_s = time.monotonic() - alku
        await asyncio.sleep(k.viive * 3 + .02)
        await hass.async_block_till_done(wait_background_tasks=True)
    k.aja = aja
    return k


async def test_varattu_siirtyy(koti):
    koti.viive, koti.virheet = .1, [1]
    await koti.aja("media_player.play_media", ika_s=1, id="42")
    assert koti.silta_s < .05                                         # silta ei odottanut
    assert koti.pysaytetty == [("player_queues/stop", "olo")] and len(koti.kutsut) == 2
    eidit, t = koti.heti[-1]
    t = {k: v for k, v in t.items() if k != "soitto"}                 # soiton syy: test_soittosyy_ha.py
    assert eidit == [koti.kei] and t == {"komento": "42", "entiteetti": koti.kei, "kohde": koti.kei, "tila": "ok", "koodi": None, "syy": None, "siirretty_pois": koti.olo, "ika_s": 0}


async def test_vanha_palvelin_ei_kerro_ikaa(koti):
    koti.virheet = [1]
    await koti.aja("media_player.play_media")
    assert koti.pysaytetty == [] and koti.heti[-1][1]["koodi"] == 29 and len(koti.kutsut) == 1


async def test_kuulutus_kuullaan_palvelukutsusta(koti):
    async def puhu(_c):
        pass
    koti.hass.services.async_register("tts", "speak", puhu)
    SV.hae(koti.hass)
    await koti.hass.services.async_call("tts", "speak", {"message": "Ovikello"}, blocking=True)
    await koti.aja("media_player.play_media", ika_s=0)
    assert koti.pysaytetty == [] and koti.kutsut == [] and koti.heti[-1][1]["syy"] == "kuulutus_kesken"


async def test_siirto(koti):
    osat = {"source_player": koti.olo, "auto_play": True}
    await koti.aja("music_assistant.transfer_queue", tiedot=osat)
    assert koti.kutsut == [("music_assistant", "transfer_queue", {"entity_id": koti.kei, **osat})]
    assert koti.heti[-1][1]["siirretty_pois"] == koti.olo
    koti.kutsut.clear()
    # Muu palvelu, muu laji, muu integraatio tai jakamaton laite ei mene läpi
    await koti.aja("music_assistant.play_announcement", tiedot={"url": "x"})
    await koti.aja("music_assistant.play_media", tiedot=osat)
    await koti.aja("music_assistant.transfer_queue", eid="light.x", tiedot=osat)
    await koti.aja("music_assistant.transfer_queue", eid=koti.muu, tiedot=osat)
    koti.jaetut.discard(koti.olo)
    await koti.aja("music_assistant.transfer_queue", tiedot=osat)
    assert koti.kutsut == [] and koti.heti[-1][1]["syy"] == "siirto_ei_kelpaa"


async def test_valittu_kappale_listalta(koti):
    sekoitukset = []

    async def sekoita(c):
        sekoitukset.append(c)
    koti.hass.services.async_register("media_player", "shuffle_set", sekoita)
    koti.hass.states.async_set(koti.kei, "playing", {"shuffle": True})
    await koti.aja("music_assistant.play_media", tiedot={**LISTA, "aloita": "spotify://track/listaBkpl00003xx", "sekoita": False}, id="5", ika_s=0)
    assert koti.kutsut == [("music_assistant", "play_media", {"entity_id": koti.kei, "media_id": LISTA["media_content_id"], "enqueue": "replace", "start_item": "listaBkpl00003xx", "shuffle": False})]
    assert (koti.heti[-1][1]["komento"], koti.heti[-1][1]["tila"]) == ("5", "ok")
    assert sekoitukset == []          # sekoitus kulkee samassa komennossa
    koti.kutsut.clear()
    koti.virheet = [1]           # Spotify soi olohuoneessa: valinta siirtää sen kuten tavallinen soitto, eikä oma kutsu näytä uudemmalta komennolta
    await koti.aja("music_assistant.play_media", tiedot={**LISTA, "sekoita": True}, ika_s=0)
    assert len(koti.kutsut) == 2 and koti.heti[-1][1]["siirretty_pois"] == koti.olo
    koti.kutsut.clear()
    await koti.aja("music_assistant.play_media", eid=koti.muu, tiedot={**LISTA, "sekoita": True})
    await koti.aja("music_assistant.play_media", tiedot={**LISTA, "aloita": "http://x/a.mp3"})
    await koti.aja("media_player.play_media", tiedot={**LISTA, "aloita": "spotify://track/listaBkpl00003xx"})
    assert koti.kutsut == []


@pytest.mark.parametrize("sekoitus, virhe", [(True, False), (True, True), (False, False)])
async def test_vanha_home_assistant_ei_tunne_kappaleen_valintaa(koti, sekoitus, virhe, caplog):
    """Palvelun tarkistus ilman kenttiä start_item ja shuffle, kuten Home Assistantissa ennen niitä."""
    caplog.set_level("INFO")
    sekoitukset = []

    async def soita(c):
        koti.kutsut.append((c.domain, c.service, dict(c.data)))
        if koti.virheet:
            koti.virheet.pop()
            raise HomeAssistantError("Spotify is already playing on Olohuone") from Varattu()

    async def sekoita(c):
        sekoitukset.append((dict(c.data), len(koti.kutsut)))
        if virhe:
            raise HomeAssistantError("dynamic mode")
    koti.hass.services.async_register("music_assistant", "play_media", soita, schema=cv.make_entity_service_schema(
        {vol.Required("media_id"): vol.All(cv.ensure_list, [cv.string]), vol.Optional("enqueue"): cv.string}))
    koti.hass.services.async_register("media_player", "shuffle_set", sekoita)
    koti.hass.states.async_set(koti.kei, "playing", {"shuffle": sekoitus})
    for lisa in ({"aloita": "library://track/12", "sekoita": False}, {"sekoita": True}):
        await koti.aja("music_assistant.play_media", tiedot={**LISTA, **lisa}, id="5", ika_s=0)
        t = koti.heti[-1][1]
        assert (t["komento"], t["tila"], t["syy"], t["koodi"]) == ("5", "virhe", "ha_vanha", None) and koti.kutsut == [] and koti.pysaytetty == [] and sekoitukset == []
    await koti.aja("music_assistant.play_media", tiedot={**LISTA, "sekoita": True}, ika_s=99)
    assert koti.heti[-1][1]["syy"] == "pyynto_vanhentunut"            # muu este kerrotaan ennen Home Assistantin versiota
    koti.virheet = [1]                                                # «Toista alusta» toimii, myös kun Spotify siirtyy toisesta huoneesta
    await koti.aja("music_assistant.play_media", tiedot={**LISTA, "sekoita": False}, id="6", ika_s=0)
    assert [k[2] for k in koti.kutsut] == [{"entity_id": [koti.kei], "media_id": [LISTA["media_content_id"]], "enqueue": "replace"}] * 2
    assert sekoitukset == ([({"entity_id": koti.kei, "shuffle": False}, 0)] if sekoitus else [])
    assert (koti.heti[-1][1]["komento"], koti.heti[-1][1]["tila"], koti.heti[-1][1]["siirretty_pois"]) == ("6", "ok", koti.olo)
    omat = [x.getMessage() for x in caplog.records if x.name.startswith("custom_components.klevra")]
    assert any("siirtyi toiseen" in x for x in omat) and ("sekoitusta ei saatu pois (HomeAssistantError)" in " ".join(omat)) == (sekoitus and virhe)
    assert not any(x in " ".join(omat) for x in ("olohuone", "keittio"))        # 🔴 lokissa ei ole huoneen nimeä


async def test_oikean_home_assistantin_tarkistus_tuntee_kentat(koti):
    """Tämän Home Assistantin oma music_assistant.play_media, ei jäljitelmä."""
    services = pytest.importorskip("homeassistant.components.music_assistant.services")
    koti.hass.services.async_remove("music_assistant", "play_media")
    services.async_setup_services(koti.hass)
    d = {"entity_id": koti.kei, "media_id": "spotify://playlist/x", "enqueue": "replace", "start_item": "y", "shuffle": False}
    s = SV.hae(koti.hass)
    assert s._tuntee(d) and s.sovita(d) == (d, False) and not s._tuntee({**d, "shuffle": "ehkä"})
    assert s.sovita({**d, "enqueue": "väärä"}) == ({**d, "enqueue": "väärä"}, False)


async def test_valittu_kappale_jonosta(koti):
    async def jono(c):
        return {koti.kei: {"queue_id": "kei", "items": 3}}
    koti.hass.services.async_register("music_assistant", "get_queue", jono, supports_response=SupportsResponse.ONLY)
    await koti.aja("music_assistant.play_index", tiedot={"tunnus": "abc"}, id="6", ika_s=0)
    assert koti.pysaytetty == [("player_queues/play_index", "kei", "abc")] and (koti.heti[-1][1]["komento"], koti.heti[-1][1]["tila"]) == ("6", "ok")
    await koti.aja("music_assistant.play_index", tiedot={"tunnus": "a b"})
    assert len(koti.pysaytetty) == 1


async def test_muu_soitin_kuten_ennen(koti):
    await koti.aja("media_player.play_media", eid=koti.muu)
    assert len(koti.kutsut) == 1 and koti.heti == [] and "soittovuorot" not in _lisaosa_tiedot(koti.hass)
