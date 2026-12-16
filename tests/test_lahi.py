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
