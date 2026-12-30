"""🎧 Spotifyn liitos ilman Home Assistantia: komentolista, salauksen testivektori (sama kuin docs/SPOTIFY-LIITOS.md) ja kytkin."""
import asyncio
import pathlib
import sys
import types

import pytest
from test_silta import _lataa

_lataa("kauppa"), _lataa("musiikki")
PV = sys.modules.get("klevra.pilvivarmuus") or _lataa("pilvivarmuus")      # uusi lataus vaihtaisi virheluokat test_pilvivarmuus.py:n alta
S = _lataa("spotify")
DOC = (pathlib.Path(__file__).resolve().parents[1] / "docs" / "SPOTIFY-LIITOS.md").read_text(encoding="utf-8")
JULKINEN = "WGmv9FBUlzLLqu1eXfmzCm2jHLDldCutWtShp2jxpns="
SINETTI = "AAECAwQFBgcICQoL08NS0bGI+OV1qFJfmoOCP3pgdu3WvxC5h2RkVZPl0Q1frAnHH1/iOnZtGfPQAw=="
F = LIITOS = "0123456789abcdef0123456789abcdef"


@pytest.mark.parametrize("komento,tiedot,saa", [
    ("config/onboard_complete", {}, True), ("config/onboard_complete", {"x": 1}, False),
    ("diagnostics/get", {}, True), ("diagnostics/get", {"include_log_tail": True}, False), ("config/providers/reload", {"instance_id": "a"}, False),
    ("config/providers/setup", {"provider_domain": "spotify"}, True), ("config/providers/setup", {"provider_domain": "tidal"}, False),
    ("config/flows/submit", {"flow_id": F, "values": {}}, False), ("config/flows/submit", {"flow_id": F}, False),
    ("config/flows/get", {"flow_id": F}, True), ("config/flows/abort", {"flow_id": F}, True), ("config/flows/abort", {}, False),
    ("config/providers/remove", {"instance_id": "a"}, False), ("config/providers/save", {}, False), ("config/providers/reconfigure", {"instance_id": "a"}, False), ("config/flows/submit", {"flow_id": F, "values": {"soloist_repair": True}}, True),
    ("config/flows/submit", {"flow_id": F, "values": {"soloist_repair": False}}, False),
    *[("config/flows/submit", {"flow_id": F, "values": v}, saa) for v, saa in (
        ({"playback_backend": "soloist"}, True), ({"soloist_download_consent": True}, True), ({"soloist_api_key": "x" * 16}, True), ({"use_developer_key": False}, True),
        ({"playback_backend": "librespot"}, False), ({"soloist_download_consent": 1}, False), ({"soloist_api_key": "x" * 16 + "\n"}, False), ({"soloist_api_key": None}, False),
        ({"use_developer_key": True}, False), ({"use_developer_key": 0}, False), ({"client_id": "x"}, False), ({"playback_backend": "soloist", "client_id": "x"}, False), ([], False))],
    ("config/flows/get", {"flow_id": F + "\n"}, False), ("config/flows/get", {"flow_id": "a"}, False), ("config/flows/get", {"flow_id": 1}, False),
    ("config/providers/setup", {"provider_domain": "spotify_connect"}, True), ("config/providers", {"provider_domain": "spotify_connect"}, True),
    ("config/providers/get_value", {"instance_id": "spotify_connect", "key": "connected_players"}, True), ("config/providers/get_value", {"instance_id": "spotify_connect", "key": "soloist_api_key"}, False),
    ("config/providers/get_value", {"instance_id": "spotify--a", "key": "connected_players"}, False),
    *[("config/providers/save", {"provider_domain": d, "instance_id": i, "values": v}, saa) for d, i, v, saa in (
        ("spotify_connect", "spotify_connect", {"connected_players": ["a"]}, True), ("spotify_connect", "spotify_connect--Ab1", {"connected_players": ["a"]}, True),
        ("spotify", "spotify_connect", {"connected_players": ["a"]}, False), ("spotify_connect", "spotify--a", {"connected_players": ["a"]}, False),
        ("spotify_connect", "spotify_connect", {"publish_name_template": "player"}, True), ("spotify_connect", "spotify_connect", {"connected_players": ["a"], "publish_name_template": "player"}, True),
        ("spotify_connect", "spotify_connect", {"publish_name_template": "player_mass"}, False), ("spotify_connect", "spotify_connect", {}, False), ("spotify", "spotify--a", {"publish_name_template": "player"}, False),
        ("spotify_connect", "spotify_connect", {"connected_players": []}, False), ("spotify_connect", "spotify_connect", {"connected_players": [1]}, False),
        ("spotify_connect", "spotify_connect", {"connected_players": ["a"], "enabled": False}, False), ("spotify_connect", "spotify_connect", {"enabled": False}, False))],
    *[("config/flows/submit", {"flow_id": F, "values": v}, saa) for v, saa in (({"backend": "soloist"}, True), ({"backend": "go_librespot"}, False),
        ({"connected_players": ["a"]}, True), ({"connected_players": []}, False), ({"connected_players": "a"}, False))],
    *[("music/sync", {"media_types": l, "providers": p}, saa) for l, p, saa in (
        (["playlist"], ["spotify--Ab1"], True), (["playlist"], ["spotify", "spotify--a"], True), (["track"], ["spotify"], False), (["playlist", "track"], ["spotify"], False),
        (["playlist"], [], False), (["playlist"], ["tidal--a"], False), (["playlist"], ["spotify", 1], False), (["playlist"], "spotify", False), (None, ["spotify"], False))],
    ("music/sync", {}, False), ("music/sync", {"media_types": ["playlist"]}, False), ("music/sync", {"media_types": ["playlist"], "providers": ["spotify"], "x": 1}, False),
    ("tasks/get", {"task_id": "music_sync_spotify--Ab1_playlist"}, True), ("tasks/get", {"task_id": "music_sync_spotify_track"}, False), ("tasks/get", {}, False),
    ("tasks/run", {"task_id": "music_sync_spotify_playlist"}, False), ("tasks/list", {}, False), ("music/playlists/remove", {"item_id": 1}, False),
    ("auth/users", {}, False), ("config/providers", {}, False), ("config/providers", {"provider_domain": "spotify"}, True), ("config/providers", {"provider_domain": "tidal"}, False),
    *[("config/providers/reconfigure", v, saa) for v, saa in (({"instance_id": "spotify--Ab1"}, True), ({"instance_id": "spotify"}, True), ({"instance_id": "tidal--Ab1"}, False),
        ({"instance_id": "spotify--a/../b"}, False), ({"instance_id": "spotify_connect--a"}, False), ({"instance_id": 1}, False), ({}, False), ({"instance_id": "spotify--a", "x": 1}, False))]])
def test_vain_sallitut_komennot(komento, tiedot, saa):
    assert S._sallittu(komento, tiedot) is saa


def test_kielletty_komento_ei_lahde():
    async def aja():
        lahetetyt = []

        class Ws:
            async def receive_json(self):
                await asyncio.sleep(9)

            async def send_json(self, d):
                lahetetyt.append(d)

            async def close(self):
                pass
        y = S.MaYhteys(Ws(), {})
        with pytest.raises(S.SpotifyVirhe, match="komento_ei_sallittu"):
            await y.komento("config/providers/remove", {"instance_id": "spotify--1"})
        await y.sulje()
        return lahetetyt
    assert asyncio.run(aja()) == []


def test_salauksen_testivektori():
    X = pytest.importorskip("cryptography.hazmat.primitives.asymmetric.x25519").X25519PrivateKey
    koti = X.from_private_bytes(bytes(range(1, 33)))
    assert PV.avaa(koti, JULKINEN, SINETTI, S.INFO + LIITOS.encode()) == "TESTIAVAIN-ei-oikea-0123456789"
    with pytest.raises(PV.EiKelpaa):
        PV.avaa(koti, JULKINEN, SINETTI)                       # varmuuskopioavaimen käyttötarkoitus
    with pytest.raises(PV.EiKelpaa):
        PV.avaa(koti, JULKINEN, SINETTI, S.INFO + b"f" * 32)   # toinen liitos
    for x in (JULKINEN, SINETTI, LIITOS, "TESTIAVAIN-ei-oikea-0123456789"):
        assert f"`{x}`" in DOC


def test_kytkin_oletus_pois():
    hass = types.SimpleNamespace(data={})
    S.aseta_kytkin(hass, None)
    assert hass.data == {}                                  # koti ilman kytkintä: mitään ei synny
    for arvo, odotus in ((True, True), ("true", False), (1, False), (True, True), (None, False)):
        S.aseta_kytkin(hass, arvo)
        assert hass.data[S.KYTKIN] is odotus


def test_avaimessa_ei_rivinvaihtoa():
    assert S._AVAIN.fullmatch("x" * 16) and not S._AVAIN.fullmatch("x" * 16 + "\n")


def test_kaista_ei_jonota_asennuksia():
    f = lambda t: _lataa("rinnakkain").Tehtavajako.kaista({"toiminto": t})  # noqa: E731
    assert f("spotify_tila") == "luku" and f("spotify_aloita") == f("spotify_jatka") == f("musiikki_kayttoonotto") == "spotify" and f("musiikki_liita") == "yleinen"


def test_sopimuksen_syyt_ovat_koodissa():
    koodi = (pathlib.Path(S.__file__)).read_text(encoding="utf-8")
    for _osa, syy in S._LOPUT + S._HUOMAUTUKSET:
        assert f"`{syy}`" in DOC
    import re
    for syy in re.findall(r'SpotifyVirhe\("(\w+)"', koodi):
        assert f"`{syy}`" in DOC or syy == "komento_ei_sallittu"
