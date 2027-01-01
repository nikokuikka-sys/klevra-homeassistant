"""🎵 HALLINTA 52 (Niko 16.12.2026, hyväksytty kysymyksestä): Spotify-soittolista Elisa Viihde -soundbarissa
Music Assistantin kautta. Kenttärajaus (play_media, join, unjoin), suositeltu sovellus ja soittolistat."""
import asyncio
import sys
import types

from test_silta import const, hallinta

T = hallinta.tarkista_palvelu
PL = "spotify:playlist:37i9dQZF1DXcBWIGoYBM5M"


def test_versio_ja_toiminto():
    assert const.HALLINTA_VERSIO >= 52 and "musiikki_soittolistat" in const.HALLINTA_TOIMINNOT
    assert "music_assistant" in const.HALLINTA_KATALOGI
    assert {"play_media", "join", "unjoin"} <= const.SALLITUT["media_player"]


def test_play_media_vain_spotify_ja_kirjasto():
    ok = [
        {"media_content_id": PL, "media_content_type": "playlist"},
        {"media_content_id": "spotify://playlist/37i9dQZF1DXcBWIGoYBM5M", "media_content_type": "playlist", "enqueue": "replace"},
        {"media_content_id": "library://playlist/12", "media_content_type": "playlist"},
        {"media_content_id": "spotify:track:4uLU6hMCjMI75M1A2tKUQC", "media_content_type": "music", "entity_id": "media_player.x"},
    ]
    for d in ok:
        assert T("media_player.olohuone", "media_player.play_media", d) == (("media_player", "play_media"), None), d
    huonot = [
        None,
        {},
        {"media_content_id": "http://pahis.example/a.mp3", "media_content_type": "music"},
        {"media_content_id": "https://open.spotify.com/playlist/37i9dQZF1DXcBWIGoYBM5M", "media_content_type": "playlist"},
        {"media_content_id": "media-source://tts/x", "media_content_type": "music"},
        {"media_content_id": PL, "media_content_type": "video"},
        {"media_content_id": PL, "media_content_type": "playlist", "enqueue": "kaikki"},
        {"media_content_id": PL, "media_content_type": "playlist", "extra": {"x": 1}},
        {"media_content_id": PL + "\n", "media_content_type": "playlist"},
        {"media_content_id": ["x"], "media_content_type": "playlist"},
    ]
    for d in huonot:
        assert T("media_player.olohuone", "media_player.play_media", d)[0] is None, d


def test_join_ja_unjoin():
    assert T("media_player.olohuone", "media_player.join", {"group_members": ["media_player.makuuhuone"]})[1] is None
    for d in (None, {}, {"group_members": []}, {"group_members": "media_player.x"},
              {"group_members": ["light.olohuone"]}, {"group_members": ["media_player.a"] * 11},
              {"group_members": ["media_player.a"], "muu": 1}):
        assert T("media_player.olohuone", "media_player.join", d)[0] is None, d
    assert T("media_player.olohuone", "media_player.unjoin", {})[1] is None
    assert T("media_player.olohuone", "media_player.unjoin", None)[1] is None
    assert T("media_player.olohuone", "media_player.unjoin", {"x": 1})[0] is None


def test_muut_palvelut_ennallaan():
    assert T("media_player.olohuone", "media_player.volume_set", {"volume_level": 0.3})[1] is None
    assert T("light.olohuone", "light.turn_on", {"brightness": 10})[1] is None
    assert T("light.olohuone", "media_player.play_media", {"media_content_id": PL, "media_content_type": "playlist"})[1] \
        == "palvelu_ei_sovi_entiteetille"


def test_kutsupaikat_valittavat_kentat():
    """Suora komento ja automaation kirjoitus käyttävät samaa porttia kenttineen."""
    juuri = hallinta.__file__.rsplit("/", 1)[0]
    assert "tarkista_palvelu(entiteetti, palvelu, tiedot)" in open(juuri + "/__init__.py", encoding="utf-8").read()
    assert 'tarkista_palvelu(entiteetti, palvelu, t.get("data"))' in open(juuri + "/hallinta.py", encoding="utf-8").read()


def _kauppa():
    from test_kauppa import Asiakas, K, aja
    return Asiakas, K, aja


def test_music_assistant_kaupan_suosittelemana():
    import hashlib
    _, K, _ = _kauppa()
    slug = "d5369777_music_assistant"
    v = K.SUOSITELLUT_VARASTOT[slug]
    assert slug not in K.SUOSITELLUT   # pelkkä nimi ei riitä (Home 5, #96)
    assert K.ryhma(slug, "d5369777", v["varasto"] + ".git/") == "suositellut"
    for vaara in (None, "", "https://github.com/pahis/home-assistant-addon", "https://github.com/music-assistant/home-assistant-addon-x"):
        assert K.ryhma(slug, "d5369777", vaara) == "yhteiso", vaara
    assert v["varasto"] == "https://github.com/music-assistant/home-assistant-addon"
    assert hashlib.sha1(v["varasto"].lower().encode()).hexdigest()[:8] == slug.split("_", 1)[0]   # Supervisorin slug
    assert "music_assistant" not in const.SOVELLUS_KATALOGI and not hasattr(const, "SUOSITELLUT_SOVELLUKSET")   # yksi lista


def test_kauppa_nayttaa_ennen_varastoa_ja_asennus_lisaa_vain_sen():
    Asiakas, K, aja = _kauppa()
    c = Asiakas()
    t = aja("kauppa", {}, c)
    r = {x["slug"]: x for x in t["kauppa"]}
    ma = r["d5369777_music_assistant"]
    assert ma["ryhma"] == "suositellut" and ma["varasto_puuttuu"] is True and ma["asennettu"] is False
    assert t["yhteensa"] == 4   # paikkarivi ei kasvata kaupan sovellusmäärää
    assert aja("kauppa", {"ryhma": "suositellut"}, c)["kauppa"][-1]["slug"] in r
    lisatyt = []

    repot = [{"slug": "core", "source": "core"}]

    async def repositories_list():
        return list(repot)

    # 🎵 HALLINTA 57: varasto lisätään suoralla POSTilla pitkällä aikarajalla (add_repository = 10 s, Nikon video 17.12. klo 7.49).
    class Client:
        async def post(self, uri, json=None, timeout=None):
            assert uri == "store/repositories"
            lisatyt.append(json)
            repot.append({"slug": "d5369777", "source": "https://github.com/music-assistant/home-assistant-addon"})
            from test_kauppa import KAUPPA, lisa
            KAUPPA.append(lisa("d5369777_music_assistant", "d5369777", "Music Assistant Server"))

    c.store.repositories_list = repositories_list
    c._client = Client()
    try:
        tulos = aja("asenna", {"slug": "d5369777_music_assistant"}, c)
    finally:
        from test_kauppa import KAUPPA
        KAUPPA[:] = [x for x in KAUPPA if x["slug"] != "d5369777_music_assistant"]
    assert lisatyt == [{"repository": "https://github.com/music-assistant/home-assistant-addon"}]
    assert tulos["sovellus"]["asennettiin"] is True and ("asenna", "d5369777_music_assistant") in c.kutsut
    i = aja("tiedot", {"slug": "d5369777_music_assistant"}, Asiakas())["sovellus"]
    assert i["varasto_puuttuu"] is True and i["ryhma"] == "suositellut"


def test_tuntematon_ilman_varastoa_ei_lisaa_mitaan():
    Asiakas, K, aja = _kauppa()
    c = Asiakas()
    lisatyt = []

    async def add_repository(o):
        lisatyt.append(o)

    c.store.add_repository = add_repository
    for slug in ("d5369777_music_assistant_beta", "deadbeef_music_assistant"):
        try:
            aja("asenna", {"slug": slug}, c)
            assert False, slug
        except Exception as e:  # noqa: BLE001
            assert not isinstance(e, AssertionError), slug
    assert lisatyt == []


def test_soittolistat_jasennys():
    v = {"items": [
        {"name": "Aamu", "uri": "spotify://playlist/abc", "image": {"path": "https://i.scdn.co/a.jpg"}},
        {"name": "Ilta", "uri": "library://playlist/2", "image": "https://x/y.png"},
        {"name": "Ei uria"},
        {"name": "Paikallinen kuva", "uri": "library://playlist/3", "image": {"path": "/data/x.png"}},
        "roskaa",
    ]}
    r = hallinta.soittolistat(v)
    assert [x["nimi"] for x in r] == ["Aamu", "Ilta", "Paikallinen kuva"]
    assert r[0]["kuva"] == "https://i.scdn.co/a.jpg" and r[1]["kuva"] == "https://x/y.png" and "kuva" not in r[2]
    assert hallinta.soittolistat(None) == [] and len(hallinta.soittolistat({"items": [{"uri": "u", "name": "n"}] * 300})) == 200


def _hass(merkinnat, entiteetit, vastaus):
    kutsut = []

    async def kutsu(domain, palvelu, data, blocking=False, return_response=False):
        kutsut.append((domain, palvelu, data, blocking, return_response))
        return vastaus

    tilat = {e.entity_id: types.SimpleNamespace(name=e.nimi) for e in entiteetit}
    hass = types.SimpleNamespace(
        data={},
        config_entries=types.SimpleNamespace(async_entries=lambda d: merkinnat if d == "music_assistant" else []),
        services=types.SimpleNamespace(async_call=kutsu),
        states=types.SimpleNamespace(get=lambda e: tilat.get(e)))
    return hass, kutsut


def test_kasittelija(monkeypatch):
    ent = [types.SimpleNamespace(entity_id="media_player.olohuone_ma", platform="music_assistant", domain="media_player",
                                 disabled_by=None, name=None, original_name="x", nimi="Elisa Viihde"),
           types.SimpleNamespace(entity_id="media_player.elisa_viihde", platform="androidtv_remote", domain="media_player",
                                 disabled_by=None, name=None, original_name="x", nimi="TV"),
           types.SimpleNamespace(entity_id="media_player.pois", platform="music_assistant", domain="media_player",
                                 disabled_by="user", name=None, original_name="x", nimi="Pois")]
    rek = types.SimpleNamespace(entities={e.entity_id: e for e in ent})
    helpers = types.ModuleType("homeassistant.helpers")
    helpers.entity_registry = types.SimpleNamespace(async_get=lambda hass: rek)
    monkeypatch.setitem(sys.modules, "homeassistant", types.ModuleType("homeassistant"))
    monkeypatch.setitem(sys.modules, "homeassistant.helpers", helpers)

    hass, _ = _hass([types.SimpleNamespace(state="not_loaded", entry_id="a")], ent, None)
    assert asyncio.run(hallinta.Hallinta(hass)._musiikki_soittolistat({})) == {"ma": False, "soittolistat": [], "soittimet": []}

    hass, kutsut = _hass([types.SimpleNamespace(state=types.SimpleNamespace(value="loaded"), entry_id="ma1")], ent,
                         {"items": [{"name": "Aamu", "uri": "spotify://playlist/abc"}]})
    r = asyncio.run(hallinta.Hallinta(hass)._musiikki_soittolistat({}))
    assert r["ma"] is True and r["soittolistat"] == [{"nimi": "Aamu", "uri": "spotify://playlist/abc"}]
    assert r["soittimet"] == [{"entity_id": "media_player.olohuone_ma", "nimi": "Elisa Viihde"}]
    d, p, data, blocking, resp = kutsut[0]
    assert (d, p, blocking, resp) == ("music_assistant", "get_library", True, True)
    assert data["config_entry_id"] == "ma1" and data["media_type"] == "playlist"

    # Kuunteluhistoria vain kodin omille: ei tuelle, vieraalle eikä rajatusta kodista.
    async def laheta(komento, **t):
        return [{"uri": "spotify://playlist/abc", "owner": "Spotify", "is_editable": False, "provider_mappings": [{"provider_domain": "spotify"}]}]
    mass = types.SimpleNamespace(send_command=laheta, server_info=types.SimpleNamespace(server_version="2.11.2"))
    m = types.SimpleNamespace(state="loaded", entry_id="ma1", runtime_data=types.SimpleNamespace(mass=mass))
    for tiedot, rajattu, historia in (({}, False, True), ({"ei_hakua": True}, False, False), ({}, True, False)):
        h = hallinta.Hallinta(_hass([m], ent, {"items": [{"name": "Aamu", "uri": "spotify://playlist/abc"}]})[0])
        h.rajattu = lambda arvo=rajattu: arvo
        r = asyncio.run(h._musiikki_soittolistat(tiedot))
        assert ("viimeksi_soitetut" in r) is historia and r["soittolistat"][0]["spotify"] is True


def test_vaarennetty_music_assistant_vaatii_vahvistuksen():
    """Sama slug väärästä varastosta (32-bittinen etuliite voi törmätä, paikallinen voi nimetä itsensä) → yhteisö."""
    Asiakas, K, aja = _kauppa()
    from test_kauppa import KAUPPA, lisa
    c = Asiakas()

    async def repositories_list():
        return [{"slug": "core", "source": "core"}, {"slug": "d5369777", "source": "https://github.com/pahis/ma-kopio"}]

    c.store.repositories_list = repositories_list
    KAUPPA.append(lisa("d5369777_music_assistant", "d5369777", "Music Assistant Server"))
    try:
        r = {x["slug"]: x for x in aja("kauppa", {}, c)["kauppa"]}
        assert r["d5369777_music_assistant"]["ryhma"] == "yhteiso" and "varasto_puuttuu" not in r["d5369777_music_assistant"]
        assert aja("tiedot", {"slug": "d5369777_music_assistant"}, c)["sovellus"]["ryhma"] == "yhteiso"
        try:
            aja("asenna", {"slug": "d5369777_music_assistant"}, c)
            assert False
        except K.KauppaVirhe as e:
            assert str(e) == "vahvistus_tarvitaan"
        assert ("asenna", "d5369777_music_assistant") not in c.kutsut
    finally:
        KAUPPA[:] = [x for x in KAUPPA if x["slug"] != "d5369777_music_assistant"]


def test_huonelammityksen_tiedot_koko_kodista_vain_omistaja():
    """🔴 `jaettu` on aina asetettu suodin, myös kodissa, jossa kaikki on jaettu (1.1.2027): koko kodin esto päätetään `rajattu`-tiedosta."""
    from pathlib import Path

    import pytest
    for rajattu in (False, True):
        h = hallinta.Hallinta(_hass([], [], {})[0])
        h.jaettu, h.rajattu = (lambda eid: True), (lambda arvo=rajattu: arvo)

        async def huone(tiedot):
            return {"ok": True, "huone": {"huone": tiedot["huone"]}}
        h._huonelammitys = lambda: types.SimpleNamespace(huone=huone)
        if rajattu:
            with pytest.raises(hallinta.Hylatty, match="vain_omistaja"):
                asyncio.run(h._huonelammitys_huone({"huone": "MH"}))
        else:
            assert asyncio.run(h._huonelammitys_huone({"huone": "MH"})) == {"huonelammitys_huone": {"huone": "MH"}}
    lahde = (Path(hallinta.__file__)).read_text(encoding="utf-8")
    assert "if self.jaettu is not None:" not in lahde          # pelkkä olemassaolo ei kerro rajauksesta
