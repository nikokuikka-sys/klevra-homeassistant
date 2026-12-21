"""🏷️ Shelly-kanavan nimi laitteen omasta configista (Home 1 21.12.2026)."""
import pathlib
import sys
import types
from types import SimpleNamespace as N

from test_silta import _lataa

kn = _lataa("kanavanimi")
INIT = (pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra" / "__init__.py").read_text()


def test_kanava_avain():
    assert kn.kanava_avain({("shelly", "AABBCCDDEEFF-switch:0")}) == "switch:0"
    assert kn.kanava_avain([("shelly", "aabbccddeeff-light:12")]) == "light:12"
    assert kn.kanava_avain({("shelly", "AABBCCDDEEFF")}) is None            # emolaite
    assert kn.kanava_avain({("muu", "x-switch:0")}) is None                   # vain shelly
    assert kn.kanava_avain({("shelly", "x-teho:0")}) is None and kn.kanava_avain(None) is None


def test_kanavan_nimi():
    c = {"switch:0": {"name": "  Kattovalo   keittiö "}, "switch:1": {"name": ""}, "switch:2": {"name": None}, "switch:3": {}}
    assert kn.kanavan_nimi(c, "switch:0") == ("Kattovalo keittiö", True)
    assert kn.kanavan_nimi(c, "switch:1") == (None, True) and kn.kanavan_nimi(c, "switch:2") == (None, True)
    assert kn.kanavan_nimi(c, "switch:3") == (None, True)
    assert kn.kanavan_nimi(c, "switch:9") == (None, False) and kn.kanavan_nimi(None, "switch:0") == (None, False)
    assert len(kn.kanavan_nimi({"switch:0": {"name": "x" * 99}}, "switch:0")[0]) == kn.MAKS_PITUUS


def _metodi():
    i = INIT.index("    def _kanavanimi(self, eid):")
    j = INIT.index("    def _iot_luokka(self, domain):")
    ns = {"kanava_avain": kn.kanava_avain, "kanavan_nimi": kn.kanavan_nimi}
    exec("class _X:\n" + INIT[i:j], ns)  # noqa: S102  testi ajaa vain oman repon lähdekoodia
    return ns["_X"]()


def _ymp(monkeypatch, merkinta, laite, config):
    er = types.ModuleType("homeassistant.helpers.entity_registry")
    er.async_get = lambda _h: N(async_get=lambda eid: merkinta)
    dr = types.ModuleType("homeassistant.helpers.device_registry")
    dr.async_get = lambda _h: N(async_get=lambda i: laite)
    apu = types.ModuleType("homeassistant.helpers")
    apu.entity_registry, apu.device_registry = er, dr
    for n, m in (("homeassistant", types.ModuleType("homeassistant")), ("homeassistant.helpers", apu),
                 ("homeassistant.helpers.entity_registry", er), ("homeassistant.helpers.device_registry", dr)):
        monkeypatch.setitem(sys.modules, n, m)
    x = _metodi()
    entry = N(runtime_data=N(rpc=N(device=N(config=config))))
    x.hass = N(config_entries=N(async_get_entry=lambda _i: entry))
    return x


E1 = N(device_id="d", platform="shelly", config_entry_id="e")
KANAVA = N(via_device_id="emo", identifiers={("shelly", "AABB-switch:0")})


def test_nimi_luetaan_configista(monkeypatch):
    assert _ymp(monkeypatch, E1, KANAVA, {"switch:0": {"name": "Kattovalo"}})._kanavanimi("switch.a") == "Kattovalo"


def test_ei_nimea_laitteella_on_tyhja_merkkijono(monkeypatch):
    assert _ymp(monkeypatch, E1, KANAVA, {"switch:0": {"name": None}})._kanavanimi("switch.a") == ""


def test_ei_tiedossa_on_none(monkeypatch):
    assert _ymp(monkeypatch, E1, KANAVA, None)._kanavanimi("switch.a") is None                        # config ei luettavissa
    assert _ymp(monkeypatch, E1, KANAVA, {"switch:5": {}})._kanavanimi("switch.a") is None            # kanavaa ei configissa
    assert _ymp(monkeypatch, N(device_id="d", platform="zha", config_entry_id="e"), KANAVA, {"switch:0": {"name": "x"}})._kanavanimi("a") is None
    assert _ymp(monkeypatch, E1, N(via_device_id=None, identifiers={("shelly", "AABB")}), {"switch:0": {"name": "x"}})._kanavanimi("a") is None   # emolaite, ei kanava-alalaite


def test_havainto_sisaltaa_kentan():
    assert '"kanavanimi": self._kanavanimi(eid),' in INIT
