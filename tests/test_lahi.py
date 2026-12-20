"""1.50.0: lähiverkko-ohjaus — sallitut palvelut ja avaimen tarkistus (lukko väärille avaimille)."""
import importlib.util
import pathlib

import pytest

_p = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra" / "lahi.py"
_s = importlib.util.spec_from_file_location("lahi", _p)
lahi = importlib.util.module_from_spec(_s)
_s.loader.exec_module(lahi)


def test_sallitut_palvelut():
    assert lahi.palvelu("light.olohuone", "onoff", True) == ("light", "turn_on", {"entity_id": "light.olohuone"})
    assert lahi.palvelu("switch.joulukuusi", "onoff", "pois")[1] == "turn_off"
    assert lahi.palvelu("light.x", "onoff", "vaihda")[1] == "toggle"
    assert lahi.palvelu("light.x", "kirkkaus", 40)[2]["brightness_pct"] == 40
    assert lahi.palvelu("light.x", "varilampo", 2700)[2]["color_temp_kelvin"] == 2700
    assert lahi.palvelu("remote.elisa", "kaukokomento", "volume_up") == ("remote", "send_command", {"entity_id": "remote.elisa", "command": "VOLUME_UP"})


@pytest.mark.parametrize("eid,kyky,arvo", [
    ("lock.etuovi", "onoff", True),                 # lukko ei koskaan lähiverkosta
    ("alarm_control_panel.koti", "onoff", True),
    ("climate.olohuone", "tavoite", 21),            # lämmitys palvelimen turvarajojen kautta
    ("switch.x", "kirkkaus", 50),                   # kytkimellä ei kirkkautta
    ("light.x", "kirkkaus", 0), ("light.x", "kirkkaus", "x"),
    ("remote.x", "kaukokomento", "rm -rf"), ("remote.x", "kaukokomento", ""),
    ("eikelpaa", "onoff", True),
])
def test_kielletyt(eid, kyky, arvo):
    with pytest.raises(lahi.LahiVirhe):
        lahi.palvelu(eid, kyky, arvo)


def _avain(a="oikea"):
    o = lahi.LahiAvain.__new__(lahi.LahiAvain)
    o.avain, o._virheita, o._lukossa_asti = a, 0, 0.0
    return o


def test_avain_ja_lukko():
    o = _avain()
    assert o.tarkista("oikea", 100.0) is True
    assert o.tarkista("vaara", 100.0) is False and o.tarkista(None, 100.0) is False
    for _ in range(lahi.VIRHEITA_KATTO):
        o.tarkista("vaara", 200.0)
    assert o.tarkista("oikea", 201.0) is False        # lukossa minuutin
    assert o.tarkista("oikea", 200.0 + lahi.LUKKO_S + 1) is True
    assert _avain(None).tarkista("", 1.0) is False


# ── 🎵 HALLINTA 115: median toisto ja ääni kotiverkossa (Home 3, Niko 20.12.2026) ─────────────────────────────────────────────

def test_media_toisto_sallitut():
    for arvo, pal in (("toista", "media_play"), ("tauko", "media_pause"), ("edellinen", "media_previous_track"), ("seuraava", "media_next_track")):
        assert lahi.palvelu("media_player.olohuone", "media_toisto", arvo) == ("media_player", pal, {"entity_id": "media_player.olohuone"})


def test_media_aani_sallitut():
    assert lahi.palvelu("media_player.x", "media_aani", 0) == ("media_player", "volume_set", {"entity_id": "media_player.x", "volume_level": 0.0})
    assert lahi.palvelu("media_player.x", "media_aani", 35)[2]["volume_level"] == 0.35
    assert lahi.palvelu("media_player.x", "media_aani", 100.0)[2]["volume_level"] == 1.0
    assert lahi.palvelu("media_player.x", "media_aani", "mykista") == ("media_player", "volume_mute", {"entity_id": "media_player.x", "is_volume_muted": True})
    assert lahi.palvelu("media_player.x", "media_aani", "aanet")[2]["is_volume_muted"] is False


@pytest.mark.parametrize("kyky,arvo", [
    ("media_toisto", "turn_on"), ("media_toisto", "turn_off"), ("media_toisto", "play_media"), ("media_toisto", "join"),
    ("media_toisto", "TOISTA"), ("media_toisto", ""), ("media_toisto", None), ("media_toisto", True), ("media_toisto", ["tauko"]),
    ("media_aani", -1), ("media_aani", 101), ("media_aani", 35.5), ("media_aani", True), ("media_aani", "50"), ("media_aani", None),
    ("media_aani", float("nan")), ("media_aani", "mykistä"), ("media_aani", "on"),
])
def test_media_kielletyt_arvot(kyky, arvo):
    with pytest.raises(lahi.LahiVirhe) as e:
        lahi.palvelu("media_player.x", kyky, arvo)
    assert str(e.value) == "arvo_rajojen_ulkopuolella"


@pytest.mark.parametrize("eid", ["light.x", "switch.x", "remote.x", "lock.x", "climate.x", "media_player", "eikelpaa"])
def test_media_vain_media_player(eid):
    for kyky, arvo in (("media_toisto", "toista"), ("media_aani", 20)):
        with pytest.raises(lahi.LahiVirhe) as e:
            lahi.palvelu(eid, kyky, arvo)
        assert str(e.value) in ("ei_lahiverkossa", "laite_ei_kelpaa")


def test_media_player_ei_vanhoilla_lajeilla_eika_virtaa():
    """media_player ei pääse onoff/kirkkaus-lajeilla (turn_on herättäisi television), eikä uusilla lajeilla mene muuta palvelua kuin sallitut."""
    for kyky, arvo in (("onoff", True), ("onoff", "vaihda"), ("kirkkaus", 50), ("kaukokomento", "VOLUME_UP")):
        with pytest.raises(lahi.LahiVirhe):
            lahi.palvelu("media_player.tv", kyky, arvo)
    sallitut = {"media_play", "media_pause", "media_previous_track", "media_next_track", "volume_set", "volume_mute"}
    for arvo in ("toista", "tauko", "edellinen", "seuraava"):
        assert lahi.palvelu("media_player.tv", "media_toisto", arvo)[1] in sallitut
    for arvo in (0, 50, 100, "mykista", "aanet"):
        assert lahi.palvelu("media_player.tv", "media_aani", arvo)[1] in sallitut
    assert not any("turn_o" in p or "play_media" in p or "join" in p for p in lahi.MEDIA_TOISTO.values())


def test_lajit_sisaltavat_media_ja_versio():
    from test_silta import const
    assert {"media_toisto", "media_aani"} <= set(lahi.SALLITUT) and const.HALLINTA_VERSIO >= 115
    assert lahi.SALLITUT["media_toisto"] == ("media_player",) and lahi.SALLITUT["media_aani"] == ("media_player",)
