"""🎶 Suosikit ja omat soittolistat oikean Home Assistantin kautta (omatlistat.py). Vastausten muodot luettu Music Assistant 2.11.2:sta."""
import asyncio
from types import SimpleNamespace as N

import pytest
from homeassistant.config_entries import ConfigEntryState
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.klevra import hallinta, omatlistat as O, rinnakkain, spotify

KAPPALE, TEHTAVA = "spotify://track/kappaleA0000000001", "a" * 32
VIENTI = {"id": TEHTAVA, "status": "success", "progress_text": "Added 1 item(s) to playlist", "logs": []}


class Virhe(Exception):
    def __init__(self, koodi, teksti="SALAINEN LISTA"):
        super().__init__(teksti)
        self.error_code = koodi


def lista(tunnus, nimi, lahde="builtin", muokattava=True, **x):
    return {"item_id": str(tunnus), "name": nimi, "media_type": "playlist", "is_editable": muokattava, "supported_mediatypes": ["track"],
            "provider_mappings": [{"provider_domain": lahde.split("--")[0], "provider_instance": lahde, "item_id": "x"}], **x}


@pytest.fixture
def koti(hass, monkeypatch):
    k = N(hass=hass, kutsut=[], viive=0, spotify=[{"domain": "spotify", "instance_id": "spotify--a", "status": "loaded"}],
          vastaus={"music/playlists/library_items": [lista(1, "Iltalista", "spotify--a", metadata={"images": [{"path": "http://192.168.1.2/imageproxy"}, {"path": "https://i.scdn.co/image/x"}]}),
                                                     lista(2, "Juhlat"), lista(3, "Seurattu", "spotify--a", False)],
                   "music/favorites/add_item": None, "auth/me": None, "music/playlists/add_playlist_tracks": VIENTI, "tasks/get": VIENTI})

    async def komento(nimi, **t):
        k.kutsut.append((nimi, t))
        if nimi == "config/providers":
            return k.spotify
        v = k.vastaus[nimi]
        v = v(t) if callable(v) else v
        if isinstance(v, Exception):
            raise v
        if v == "jumissa":
            await asyncio.sleep(5)
        if v == "katko":                     # music_assistant_client peruu odottavat vastaukset, kun yhteys katkeaa
            f = asyncio.get_running_loop().create_future()
            asyncio.get_running_loop().call_soon(f.cancel)
            await f
        return v
    monkeypatch.setattr(O, "SEURANTA_S", .05)
    monkeypatch.setattr(O, "KYSELY_S", .01)
    e = MockConfigEntry(domain="music_assistant", title="MA")
    e.add_to_hass(hass)
    e.runtime_data = N(mass=N(send_command=komento))
    e.mock_state(hass, ConfigEntryState.LOADED)
    hass.data[spotify.KYTKIN] = True
    h = hallinta.Hallinta(hass)

    async def aja(toiminto="musiikki_omat_tee", **t):
        ok, v = await h.suorita(toiminto, t)
        assert "SALAINEN" not in str(v)
        return v if ok else v["syy"]
    k.aja, k.nimet = aja, lambda n: [t for x, t in k.kutsut if x.endswith(n)]
    k.vastaus["music/playlists/create_playlist"] = lambda t: lista(9, t["name"])
    yield k
    e.mock_state(hass, ConfigEntryState.NOT_LOADED)


async def test_omat_listat(koti):
    """Vain listat, joihin voi lisätä. Kuva vain julkisesta osoitteesta."""
    v = await koti.aja("musiikki_omat")
    assert v == {"ma": True, "suosikki": True, "spotify": "kunnossa", "listat": [
        {"uri": "library://playlist/1", "nimi": "Iltalista", "lahde": "spotify", "kuva": "https://i.scdn.co/image/x"}, {"uri": "library://playlist/2", "nimi": "Juhlat", "lahde": "ma", "kuva": None}]}


@pytest.mark.parametrize("muutos", [{"is_dynamic": True}, {"supported_mediatypes": ["radio"]}, {"access": {"owner": "u", "collaborative": False}}, {"item_id": "x/y"}, {"provider_mappings": []}, {"is_editable": None}])
async def test_kelvoton_lista(koti, muutos):
    koti.vastaus["music/playlists/library_items"] = [{**lista(2, "Juhlat"), **muutos}, None]
    assert (await koti.aja("musiikki_omat"))["listat"] == []


async def test_yhteinen_ja_itse_luotu_lista_kelpaavat(koti):
    koti.vastaus["music/playlists/library_items"] = [lista(2, "J", access={"owner": "u", "collaborative": True}), lista(3, "K", access=None), lista(4, "L", access={"owner": "minä", "collaborative": False}),
                                                    lista(5, "M", access={"owner": "u", "collaborative": False})]
    koti.vastaus["auth/me"] = {"user_id": "minä"}
    assert [x["nimi"] for x in (await koti.aja("musiikki_omat"))["listat"]] == ["J", "K", "L"]


async def test_spotify_vain_sallitussa_kodissa(koti):
    """🔴 Ilman lupaa Spotifyyn ei kirjoiteta: ei listoja, ei uutta listaa eikä suosikkia, jonka Music Assistant veisi tykättyihin."""
    koti.hass.data[spotify.KYTKIN] = False
    v = await koti.aja("musiikki_omat")
    assert [x["lahde"] for x in v["listat"]] == ["ma"] and v["spotify"] is None and v["suosikki"] is False
    assert await koti.aja(teko="suosikki", uri=KAPPALE) == "ei_kaytossa"
    assert await koti.aja(teko="listalle", uri=KAPPALE, lista="library://playlist/1") == "lista_ei_loydy"
    assert (await koti.aja(teko="uusi", nimi="Uusi"))["lista"]["lahde"] == "ma"
    assert koti.nimet("create_playlist") == [{"name": "Uusi"}] and not koti.nimet("add_item") and not koti.nimet("add_playlist_tracks")
    koti.spotify = None                                            # tilaa ei saatu: ei arvata, ettei Spotifya ole
    assert (await koti.aja("musiikki_omat"))["suosikki"] is False
    koti.spotify = []
    assert (await koti.aja(teko="suosikki", uri="library://track/5"))["tulos"] == "lisatty"


async def test_hidas_suosikki_jatkuu(koti, monkeypatch):
    monkeypatch.setattr(O, "SUOSIKKI_S", .02)
    koti.vastaus["music/favorites/add_item"] = "jumissa"
    assert await koti.aja(teko="suosikki", uri=KAPPALE) == {"tulos": "kesken", "spotify": "kunnossa"}


async def test_suosikki(koti):
    assert await koti.aja(teko="suosikki", uri=KAPPALE) == {"tulos": "lisatty", "spotify": "kunnossa"}
    assert koti.nimet("add_item") == [{"item": KAPPALE}]
    koti.spotify = [{"domain": "spotify", "instance_id": "spotify--a", "status": "auth_required"}]
    assert (await koti.aja(teko="suosikki", uri="library://track/5"))["spotify"] == "uudelleen"      # tallessa, mutta ei Spotifyssa
    koti.vastaus["music/favorites/add_item"] = Virhe(6)
    assert await koti.aja(teko="suosikki", uri=KAPPALE) == "spotify_uudelleen"
    koti.vastaus["music/favorites/add_item"] = Virhe(2)
    assert await koti.aja(teko="suosikki", uri=KAPPALE) == "music_assistant_virhe"


@pytest.mark.parametrize("tehtava, tulos", [
    (VIENTI, "lisatty"), ({**VIENTI, "status": "running"}, "kesken"), ({**VIENTI, "progress_text": "Added 0 item(s) to playlist"}, "ei_lisatty"), (None, "lisatty"),
    ({**VIENTI, "progress_text": "No new playlist items to add", "logs": ["Not adding x to playlist y - it already exists"]}, "jo_listalla"),
    ({**VIENTI, "progress_text": "No new playlist items to add"}, "ei_lisatty"), ({**VIENTI, "status": "failed", "last_error": "SALAINEN"}, "music_assistant_virhe"),
    ({**VIENTI, "status": "failed", "last_error": "403, message='Forbidden'"}, "spotify_uudelleen")])
async def test_listalle(koti, tehtava, tulos):
    koti.vastaus["music/playlists/add_playlist_tracks"] = tehtava and {**tehtava, "status": "pending"}
    koti.vastaus["tasks/get"] = tehtava
    v = await koti.aja(teko="listalle", uri=KAPPALE, lista="library://playlist/1")
    assert (v if isinstance(v, str) else v["tulos"]) == tulos
    assert koti.nimet("add_playlist_tracks") == [{"db_playlist_id": "1", "uris": [KAPPALE]}]
    if tulos == "kesken":
        assert v["tehtava"] == TEHTAVA and await koti.aja("musiikki_omat", tehtava=TEHTAVA) == {"ma": True, "tulos": "kesken"}


async def test_vain_oma_lista(koti):
    for x in ("library://playlist/3", "library://playlist/77", "spotify://playlist/listaA0000000001", None, 1):
        assert await koti.aja(teko="listalle", uri=KAPPALE, lista=x) == "lista_ei_loydy"
    assert not koti.nimet("add_playlist_tracks")


async def test_uusi_lista_spotifyyn(koti):
    v = await koti.aja(teko="uusi", nimi="  Uusi   lista ", uri=KAPPALE)
    assert v == {"tulos": "lisatty", "maara": 1, "lista": {"uri": "library://playlist/9", "nimi": "Uusi lista", "lahde": "spotify", "kuva": None}, "spotify": "kunnossa"}
    assert koti.nimet("create_playlist") == [{"name": "Uusi lista", "provider_instance_or_domain": "spotify--a", "strict_provider_instance": True}]
    assert await koti.aja(teko="uusi", nimi="iltalista") == "nimi_varattu"


@pytest.mark.parametrize("virhe, tila", [(Virhe(6), "uudelleen"), (Virhe(0, "403, message='Forbidden'"), "uudelleen"), (Virhe(1), "virhe"), (Virhe(22), "virhe")])
async def test_varalla_music_assistantiin(koti, virhe, tila):
    koti.vastaus["music/playlists/create_playlist"] = lambda t: virhe if "strict_provider_instance" in t else lista(9, t["name"])
    v = await koti.aja(teko="uusi", nimi="Uusi", uri=KAPPALE)
    assert (v["lista"]["lahde"], v["spotify"], v["tulos"]) == ("ma", tila, "lisatty")


async def test_epaselva_ei_tee_toista_listaa(koti, monkeypatch):
    """🔴 Yhteys katkesi luomisen aikana: lista voi olla jo Spotifyssa."""
    koti.vastaus["music/playlists/create_playlist"] = ConnectionError("SALAINEN")
    assert await koti.aja(teko="uusi", nimi="Uusi") == "ei_varmaa" and len(koti.nimet("create_playlist")) == 1
    monkeypatch.setattr(O, "KATTO_S", .05)
    koti.vastaus["music/playlists/create_playlist"] = "jumissa"
    assert await koti.aja(teko="uusi", nimi="Uusi") == "ei_varmaa" and len(koti.nimet("create_playlist")) == 2


@pytest.mark.parametrize("virhe", ["katko", Virhe(0), Virhe(16), Virhe(17)])
async def test_epaselva_luominen(koti, virhe):
    """🔴 Music Assistant palauttaa verkkovirheenkin virhekoodilla (999 → 0, 16, 17). Lista on voinut syntyä, joten toista ei tehdä."""
    koti.vastaus["music/playlists/create_playlist"] = virhe
    assert await koti.aja(teko="uusi", nimi="Uusi", uri=KAPPALE) == "ei_varmaa"
    assert len(koti.nimet("create_playlist")) == 1 and not koti.nimet("add_playlist_tracks")


@pytest.mark.parametrize("virhe", ["katko", Virhe(17)])
async def test_epaselva_lisays(koti, virhe):
    koti.vastaus["music/playlists/add_playlist_tracks"] = virhe
    assert await koti.aja(teko="listalle", lista="library://playlist/1", uri=KAPPALE) == "ei_varmaa"


@pytest.mark.parametrize("virhe", ["katko", Virhe(3), None])
async def test_jonossa_oleva_lisays_ei_ole_virhe(koti, virhe):
    """Lisäys on jo Music Assistantin jonossa: tilan kysymisen virhe ei tarkoita, ettei kappale mene listalle."""
    koti.vastaus.update({"music/playlists/add_playlist_tracks": {**VIENTI, "status": "pending"}, "tasks/get": virhe})
    v = await koti.aja(teko="listalle", lista="library://playlist/1", uri=KAPPALE)
    assert (v["tulos"], v["tehtava"]) == ("kesken", TEHTAVA)


async def test_katko_ei_pysayta_kaistaa(koti):
    """🔴 Kaikki hallinnan toiminnot: katkennut yhteys on virhe, ei kaistan peruutus."""
    tulokset = []

    async def aja(t):
        tulokset.append(await koti.aja(t["toiminto"], **t["tiedot"]))

    async def laheta():
        pass
    koti.vastaus["music/playlists/library_items"] = "katko"
    j = rinnakkain.Tehtavajako(aja, laheta, asyncio.ensure_future, 2)
    t = {"toiminto": "musiikki_omat_tee", "tiedot": {"teko": "uusi", "nimi": "Uusi"}}
    await j.jaa([t, t])
    await asyncio.wait(set(j.kesken), timeout=2)
    assert tulokset == ["ei_varmaa", "ei_varmaa"]

    h = hallinta.Hallinta(koti.hass)

    async def _musiikki_omat(_t):
        await koti.hass.config_entries.async_entries("music_assistant")[0].runtime_data.mass.send_command("music/playlists/library_items")
    h._musiikki_omat = _musiikki_omat
    assert (await h.suorita("musiikki_omat", {}))[1]["syy"] == "virhe"


async def test_lista_syntyi_ilman_kappaletta(koti):
    koti.vastaus["music/playlists/add_playlist_tracks"] = Virhe(3)
    v = await koti.aja(teko="uusi", nimi="Uusi", uri=KAPPALE)
    assert v["tulos"] == "lista_tehty" and v["lista"]["uri"] == "library://playlist/9"


async def test_kelvottomat(koti):
    for t in ({"teko": "x", "uri": KAPPALE}, {"teko": "suosikki"}, {"teko": "suosikki", "uri": "library://playlist/1"}, {"teko": "uusi", "nimi": "A", "uri": "http://x/a.mp3"}, {"teko": "listalle", "uri": KAPPALE + "\n"}):
        assert await koti.aja(**t) == "kappale_ei_kelpaa"
    for n in ("", " ", None, "a" * 81, "a\u0007"):
        assert await koti.aja(teko="uusi", nimi=n) == "nimi_ei_kelpaa"
    assert await koti.aja("musiikki_omat", tehtava="a b") == "tehtava_ei_kelpaa" and not koti.kutsut


async def test_ilman_music_assistantia(hass):
    h = hallinta.Hallinta(hass)
    assert await h.suorita("musiikki_omat", {}) == (True, {"ma": False, "listat": [], "suosikki": False, "spotify": None})
    assert await h.suorita("musiikki_omat_tee", {"teko": "suosikki", "uri": KAPPALE}) == (False, {"syy": "musiikki_ei_valmis"})
    k = rinnakkain.Tehtavajako.kaista
    assert (k({"toiminto": "musiikki_omat"}), k({"toiminto": "musiikki_omat_tee"})) == ("luku", "lista")
