"""🎉 Soittojonon järjestys ja tallennus soittolistaksi (jononmuutos.py). Jono siirtää kuten Music Assistant 2.11.2: mahdoton siirto ohitetaan ääneti."""
import asyncio
from types import SimpleNamespace as N

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import SupportsResponse
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.klevra import hallinta, omatlistat as O, rinnakkain, spotify

class Lukittu(Exception):
    error_code = 12


class Muu(Exception):
    error_code = 3


VIENTI = {"id": "a" * 32, "status": "success", "progress_text": "Added 3 item(s) to playlist", "logs": []}


@pytest.fixture
def koti(hass, monkeypatch):
    e = MockConfigEntry(domain="music_assistant", unique_id="x")
    e.add_to_hass(hass)
    reg = er.async_get(hass)
    kei, piilo = (reg.async_get_or_create("media_player", "music_assistant", x, suggested_object_id=x, config_entry=e).entity_id for x in ("keittio", "piilo"))
    k = N(kei=kei, piilo=piilo, jono=list("abcdef"), q={"queue_id": "keittio", "current_index": 1, "index_in_buffer": 2, "last_locked_index": 2, "items": 6}, kutsut=[], katko=None, virhe=None, jumissa=None, valissa=None, haettu=[],
          vienti=VIENTI, uusi=lambda t: {"item_id": "9", "name": t["name"]})

    async def komento(nimi, **t):
        k.kutsut.append((nimi, t))
        if nimi == k.virhe:
            raise Muu("SALAINEN")
        if nimi == k.katko:                  # music_assistant_client peruu odottavat vastaukset, kun yhteys katkeaa
            f = asyncio.get_running_loop().create_future()
            asyncio.get_running_loop().call_soon(f.cancel)
            await f
        if nimi == "player_queues/get":
            assert t == {"queue_id": "keittio"}
            return k.q
        if nimi == "player_queues/items":
            return [{"queue_item_id": x} for x in k.jono[t["offset"]:t["offset"] + t["limit"]]]
        if nimi == "player_queues/move_item":
            if k.valissa:                    # kappale vaihtui juuri ennen siirtoa
                k.valissa()
            i = k.jono.index(t["queue_item_id"])
            if i <= k.q.get("last_locked_index", 2):
                raise Lukittu
            raja = k.q.get("last_locked_index", 2) + 1
            uusi = raja if t["pos_shift"] == 0 else i + t["pos_shift"]
            if raja <= uusi <= len(k.jono):
                k.jono.insert(uusi, k.jono.pop(i))
            return None
        if nimi == k.jumissa:
            await asyncio.sleep(5)
        if nimi in ("player_queues/add_to_playlist", "tasks/get", "music/playlists/create_playlist"):
            v = k.uusi(t) if nimi.endswith("create_playlist") else k.vienti
            if isinstance(v, Exception):
                raise v
            return v
        return {"config/providers": [{"domain": "spotify", "instance_id": "spotify--a", "status": "loaded"}],
                "music/playlists/library_items": [{"item_id": "1", "name": "Juhlat", "is_editable": True, "provider_mappings": [{"provider_domain": "builtin", "provider_instance": "builtin"}]}],
                "auth/me": None}[nimi]

    async def get_queue(c):
        eid = c.data["entity_id"]
        k.haettu.append(eid)
        return {eid: {"queue_id": k.q["queue_id"], "items": len(k.jono), "current_index": 1, "current_item": {"queue_item_id": "b", "name": "B"},
                      **({"queue_items": [{"queue_item_id": x, "name": x} for x in k.jono[c.data["offset"]:][:c.data["limit"]]]} if "limit" in c.data else {})}}
    # Home Assistant tuntee rajauksen vain uudemmissa versioissa: tässä kaava on avoin
    hass.services.async_register("music_assistant", "get_queue", get_queue, supports_response=SupportsResponse.ONLY)
    monkeypatch.setattr(O, "SEURANTA_S", .05)
    monkeypatch.setattr(O, "KYSELY_S", .01)
    e.runtime_data = N(mass=N(send_command=komento))
    e.mock_state(hass, ConfigEntryState.LOADED)
    hass.data[spotify.KYTKIN] = True
    h = hallinta.Hallinta(hass, lambda x: x != piilo)

    async def aja(teko, eid=kei, toiminto="musiikki_jono_tee", **t):
        ok, v = await h.suorita(toiminto, {"teko": teko, "entity_id": eid, **t})
        assert "SALAINEN" not in str(v)
        return v if ok else v["syy"]
    k.aja, k.nimet = aja, lambda n: [t for x, t in k.kutsut if x.endswith(n)]
    yield k
    e.mock_state(hass, ConfigEntryState.NOT_LOADED)


@pytest.mark.parametrize("tunnus, jalkeen, tulos", [("f", None, "abcfde"), ("d", "f", "abcefd"), ("f", "d", "abcdfe"), ("e", "c", "abcedf"), ("d", "e", "abcedf")])
async def test_siirto(koti, tunnus, jalkeen, tulos):
    assert await koti.aja("siirra", tunnus=tunnus, jalkeen=jalkeen) == {"siirretty": True}
    assert "".join(koti.jono) == tulos


async def test_kappale_vaihtuu_siirron_aikana(koti):
    """🔴 Music Assistant ohittaa siirron ääneti, kun raja ehti siirtyä. Onnistumista ei väitetä."""
    def vaihtui():
        koti.q["last_locked_index"] = 3
    koti.valissa = vaihtui
    assert await koti.aja("siirra", tunnus="f", jalkeen="c") == "jo_varattu" and "".join(koti.jono) == "abcdef"
    koti.q["last_locked_index"] = 2
    assert await koti.aja("siirra", tunnus="f", jalkeen=None) == {"siirretty": True} and "".join(koti.jono) == "abcdfe"      # ensimmäiseksi, johon voi
    koti.jono, koti.q["last_locked_index"] = list("abcdef"), 2
    assert await koti.aja("siirra", tunnus="d", jalkeen="f") == "jo_varattu" and "".join(koti.jono) == "abcdef"             # itse siirrettävä lukittui


async def test_siirron_tulos_ei_tiedossa(koti):
    def muuttui():
        koti.jono.insert(3, "x")                          # toinen lisäsi kappaleen samaan aikaan
    koti.valissa = muuttui
    assert await koti.aja("siirra", tunnus="f", jalkeen="c") == "ei_varmaa"
    koti.jono = list("abcdef")

    def katkeaa():
        koti.katko = "player_queues/items"
    koti.valissa = katkeaa
    assert await koti.aja("siirra", tunnus="f", jalkeen="d") == "ei_varmaa"
    koti.katko, koti.jono = None, list("abcdef")

    def virhe():
        koti.virhe = "player_queues/items"
    koti.valissa = virhe
    assert await koti.aja("siirra", tunnus="f", jalkeen="d") == "ei_varmaa"


async def test_ryhman_jono_on_johtajalla(koti, hass):
    """🔴 Jäsenen kautta muutetaan johtajan jonoa vain, kun johtajakin on jaettu."""
    jasen = er.async_get(hass).async_get_or_create("media_player", "music_assistant", "olo", suggested_object_id="olo", config_entry=hass.config_entries.async_entries("music_assistant")[0]).entity_id
    hass.states.async_set(jasen, "playing", {"group_members": [koti.kei, jasen]})
    assert await koti.aja("siirra", eid=jasen, tunnus="f", jalkeen="d") == {"siirretty": True} and set(koti.haettu) == {koti.kei}
    hass.states.async_set(jasen, "playing", {"group_members": [koti.piilo, jasen]})
    n = len(koti.kutsut)
    assert await koti.aja("siirra", eid=jasen, tunnus="f", jalkeen=None) == "johtaja_ei_jaettu"
    assert await koti.aja("tallenna", eid=jasen, nimi="Uusi") == "johtaja_ei_jaettu" and len(koti.kutsut) == n and set(koti.haettu) == {koti.kei}


@pytest.mark.parametrize("jono", ["piilo", "ryhmasoitin"])
async def test_jonon_omistaja_ratkaisee(koti, jono):
    """🔴 Ryhmälista ei kerro johtajaa, mutta jono on jakamattoman tai tuntemattoman soittimen."""
    koti.q["queue_id"] = jono
    assert await koti.aja("siirra", tunnus="f", jalkeen="d") == "johtaja_ei_jaettu" and not koti.kutsut


async def test_soittimen_oma_music_assistant(koti, hass, monkeypatch):
    from custom_components.klevra import musiikkihaku
    monkeypatch.setattr(O, "_merkinta", lambda _h: N(runtime_data=N(mass=N(send_command=None))))
    assert musiikkihaku._merkinta(hass) and await koti.aja("siirra", tunnus="f", jalkeen="d") == {"siirretty": True}


async def test_aika_loppuu_listan_luomisen_jalkeen(koti, monkeypatch):
    """🔴 Lista on jo olemassa: se kerrotaan, koska uusi yritys saisi syyn nimi_varattu."""
    monkeypatch.setattr(O, "KATTO_S", .1)
    koti.jumissa = "player_queues/add_to_playlist"
    v = await koti.aja("tallenna", nimi="Uusi")
    assert (v["tulos"], v["lista"]["nimi"], v["spotify"]) == ("kesken", "Uusi", "kunnossa")
    koti.jumissa = "music/playlists/create_playlist"
    assert await koti.aja("tallenna", nimi="Uusi 2") == "ei_varmaa"


async def test_paikallaan_ei_siirry(koti):
    """🔴 pos_shift 0 olisi Music Assistantille «ensimmäiseksi»."""
    for tunnus, jalkeen in (("d", None), ("e", "d"), ("e", "e")):
        assert await koti.aja("siirra", tunnus=tunnus, jalkeen=jalkeen) == {"siirretty": False}
    assert "".join(koti.jono) == "abcdef" and not koti.nimet("move_item")


async def test_varattu_ei_siirry(koti):
    for tunnus, jalkeen in (("c", "e"), ("b", None), ("e", "b")):
        assert await koti.aja("siirra", tunnus=tunnus, jalkeen=jalkeen) == "jo_varattu"
    del koti.q["last_locked_index"]                       # vanha Music Assistant: soittimen lataama kappale on raja
    assert await koti.aja("siirra", tunnus="c", jalkeen="e") == "jo_varattu"
    assert not koti.nimet("move_item")
    koti.q["last_locked_index"] = None                    # loppuun soinut jono: mikään ei ole varattu
    assert await koti.aja("siirra", tunnus="c", jalkeen="b") == {"siirretty": False}


async def test_kelvottomat(koti):
    for t in ({"tunnus": "zz"}, {"tunnus": "d", "jalkeen": "zz"}, {"tunnus": "a"}, {"tunnus": None}, {"tunnus": "d", "jalkeen": 1}, {"tunnus": "d e"}):
        assert await koti.aja("siirra", **t) == "kappale_ei_jonossa"
    assert await koti.aja("tyhjenna", tunnus="d") == "kappale_ei_jonossa"
    assert await koti.aja("siirra", eid=koti.piilo, tunnus="d") == "soitin_ei_kelpaa"
    assert await koti.aja("siirra", eid="media_player.muu", tunnus="d") == "soitin_ei_kelpaa"
    assert not koti.nimet("move_item")


async def test_tallennus(koti):
    v = await koti.aja("tallenna", nimi=" Juhlien  jono ")
    assert v == {"tulos": "lisatty", "maara": 3, "spotify": "kunnossa", "lista": {"uri": "library://playlist/9", "nimi": "Juhlien jono", "lahde": "spotify", "kuva": None}}
    assert koti.nimet("add_to_playlist") == [{"queue_id": "keittio", "db_playlist_id": "9"}]
    assert await koti.aja("tallenna", nimi="juhlat") == "nimi_varattu" and await koti.aja("tallenna", nimi=" ") == "nimi_ei_kelpaa"
    assert len(koti.nimet("create_playlist")) == 1


async def test_tyhja_jono_ei_tee_listaa(koti):
    koti.q["items"] = 0
    assert await koti.aja("tallenna", nimi="Uusi") == "jono_tyhja"
    koti.q["queue_id"] = None
    assert await koti.aja("tallenna", nimi="Uusi") == "jono_tyhja" and not koti.nimet("create_playlist")


async def test_tallennus_kesken_ja_katkos(koti):
    koti.vienti = {**VIENTI, "status": "running"}
    v = await koti.aja("tallenna", nimi="Uusi")
    assert (v["tulos"], v["maara"], v["tehtava"]) == ("kesken", None, "a" * 32)
    koti.vienti = ValueError("SALAINEN")
    v = await koti.aja("tallenna", nimi="Uusi 2")
    assert (v["tulos"], v["maara"], v["lista"]["nimi"]) == ("lista_tehty", None, "Uusi 2")
    koti.uusi = lambda _t: ConnectionError("SALAINEN")
    assert await koti.aja("tallenna", nimi="Uusi 3") == "ei_varmaa"


async def test_ilman_spotify_lupaa_music_assistantiin(koti, hass):
    hass.data[spotify.KYTKIN] = False
    v = await koti.aja("tallenna", nimi="Uusi")
    assert v["lista"]["lahde"] == "ma" and koti.nimet("create_playlist") == [{"name": "Uusi"}]


async def test_jono_kertoo_varatut(koti):
    async def lue(**t):
        return await koti.aja(None, toiminto="musiikki_jono", **t)
    v = await lue(raja=2)
    assert ([x["tunnus"] for x in v["seuraavat"]], v["varattu"], v["yhteensa"]) == (["c", "d"], 1, 6)
    assert "varattu" not in await lue() and not [x for x in (await lue(raja=0))["seuraavat"][1:]]      # vanha palvelin saa entisen vastauksen
    koti.q["queue_id"] = "keittio"
    koti.q["last_locked_index"] = 1
    assert (await lue(raja=100))["varattu"] == 0


async def test_yhteys_katkeaa(koti):
    """🔴 Siirto tai uusi lista on voinut mennä perille. Jono näkyy silti."""
    koti.katko = "player_queues/move_item"
    assert await koti.aja("siirra", tunnus="f", jalkeen=None) == "ei_varmaa"
    koti.katko = "music/playlists/create_playlist"
    assert await koti.aja("tallenna", nimi="Uusi") == "ei_varmaa" and len(koti.nimet("create_playlist")) == 1
    koti.katko = "player_queues/add_to_playlist"
    assert (await koti.aja("tallenna", nimi="Toinen"))["tulos"] == "lista_tehty"
    koti.katko = "player_queues/get"
    v = await koti.aja("", toiminto="musiikki_jono", raja=5)
    assert v["varattu"] is None and v["seuraavat"]


async def test_oma_kaista():
    assert rinnakkain.Tehtavajako.kaista({"toiminto": "musiikki_jono_tee"}) == "lista"
