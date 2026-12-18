"""🌬 Valloxin profiili ajastimella (HALLINTA 83, Home 1 18.12.2026): vain vallox-fan, tunnettu profiili, kesto vain ajastetuille."""
import asyncio
import sys
import types
from types import SimpleNamespace as N

import pytest

from test_silta import _lataa, hallinta

const = _lataa("const")


def _ymparisto(monkeypatch, platform="vallox", rivi=True):
    erm = types.ModuleType("homeassistant.helpers.entity_registry")
    reg = N(async_get=lambda eid: N(entity_id=eid, platform=platform) if rivi else None)
    erm.async_get = lambda _h: reg
    apu = types.ModuleType("homeassistant.helpers")
    apu.entity_registry = erm
    for nimi, m in (("homeassistant", types.ModuleType("homeassistant")), ("homeassistant.helpers", apu), ("homeassistant.helpers.entity_registry", erm)):
        monkeypatch.setitem(sys.modules, nimi, m)


def _h(jaettu=None, tila=True):
    kutsut = []

    async def kutsu(domain, palvelu, data, blocking=False):
        kutsut.append((domain, palvelu, data, blocking))

    h = hallinta.Hallinta(N(states=N(get=lambda _e: object() if tila else None), services=N(async_call=kutsu)))
    h.jaettu = jaettu
    return h, kutsut


def _aja(h, tiedot):
    return asyncio.run(h._ilmanvaihto_profiili(tiedot))


def test_tehostus_minuuteiksi_ja_ilman_rajaa(monkeypatch):
    _ymparisto(monkeypatch)
    h, k = _h()
    r = _aja(h, {"entiteetti": "fan.vallox", "profiili": "boost", "minuutit": 30})["ilmanvaihto_profiili"]
    assert k == [("vallox", "set_profile", {"profile": "boost", "duration": 30}, True)] and r["minuutit"] == 30 and r["ei_rajaa"] is False
    h, k = _h()
    r = _aja(h, {"entiteetti": "fan.vallox", "profiili": "fireplace", "ei_rajaa": True})["ilmanvaihto_profiili"]
    assert k[0][2] == {"profile": "fireplace", "duration": 65535} and r["minuutit"] is None and r["ei_rajaa"] is True


def test_pysyvat_profiilit_ilman_kestoa(monkeypatch):
    _ymparisto(monkeypatch)
    for p in ("home", "away", "auto"):
        h, k = _h()
        _aja(h, {"entiteetti": "fan.vallox", "profiili": p})
        assert k == [("vallox", "set_profile", {"profile": p}, True)]
        with pytest.raises(hallinta.Hylatty, match="kesto_ei_kelpaa"):
            _aja(_h()[0], {"entiteetti": "fan.vallox", "profiili": p, "minuutit": 10})


@pytest.mark.parametrize("tiedot,koodi", [
    ({"entiteetti": "fan.vallox", "profiili": "turbo", "minuutit": 5}, "profiili_ei_kelpaa"),
    ({"entiteetti": "fan.vallox", "profiili": None}, "profiili_ei_kelpaa"),
    ({"entiteetti": "fan.vallox", "profiili": "boost"}, "kesto_puuttuu"),
    ({"entiteetti": "fan.vallox", "profiili": "boost", "minuutit": 0}, "kesto_ei_kelpaa"),
    ({"entiteetti": "fan.vallox", "profiili": "boost", "minuutit": 65535}, "kesto_ei_kelpaa"),
    ({"entiteetti": "fan.vallox", "profiili": "boost", "minuutit": True}, "kesto_ei_kelpaa"),
    ({"entiteetti": "fan.vallox", "profiili": "boost", "minuutit": "30"}, "kesto_ei_kelpaa"),
    ({"entiteetti": "fan.vallox", "profiili": "boost", "minuutit": 30, "ei_rajaa": True}, "kesto_ei_kelpaa"),
    ({"entiteetti": "sensor.vallox", "profiili": "boost", "minuutit": 5}, "laite_ei_kelpaa"),
    ({"entiteetti": "fan.X; drop", "profiili": "boost", "minuutit": 5}, "laite_ei_kelpaa"),
])
def test_hylkaa_kelvottomat_eika_kutsu_palvelua(monkeypatch, tiedot, koodi):
    _ymparisto(monkeypatch)
    h, k = _h()
    with pytest.raises(hallinta.Hylatty, match=koodi):
        _aja(h, tiedot)
    assert k == []


def test_vain_vallox_olemassa_ja_jaettu(monkeypatch):
    ok = {"entiteetti": "fan.ilmastointi", "profiili": "boost", "minuutit": 5}
    _ymparisto(monkeypatch, platform="tuya")
    h, k = _h()
    with pytest.raises(hallinta.Hylatty, match="ei_vallox"):
        _aja(h, ok)
    _ymparisto(monkeypatch, rivi=False)
    with pytest.raises(hallinta.Hylatty, match="laitetta_ei_loydy"):
        _aja(_h()[0], ok)
    _ymparisto(monkeypatch)
    with pytest.raises(hallinta.Hylatty, match="laitetta_ei_loydy"):
        _aja(_h(tila=False)[0], ok)
    h, k = _h(jaettu=lambda _e: False)
    with pytest.raises(hallinta.Hylatty, match="laite_ei_jaettu"):
        _aja(h, ok)
    assert k == []


def test_toiminto_luettelossa_ja_versio_83():
    assert "ilmanvaihto_profiili" in const.HALLINTA_TOIMINNOT and hasattr(hallinta.Hallinta, "_ilmanvaihto_profiili")
    assert const.HALLINTA_VERSIO == 83
