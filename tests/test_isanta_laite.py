"""🔗 Havainnossa isanta_laite_id (alalaitteen via_device_id), Shelly-kanavien ryhmittelyyn emon alle (Home 1 21.12.2026)."""
import sys
import types
from types import SimpleNamespace as N

import pathlib

from test_silta import _lataa

INIT = (pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra" / "__init__.py").read_text()


def _silta(monkeypatch, merkinta, laitteet):
    er = types.ModuleType("homeassistant.helpers.entity_registry")
    er.async_get = lambda _h: N(async_get=lambda eid: merkinta.get(eid))
    dr = types.ModuleType("homeassistant.helpers.device_registry")
    dr.async_get = lambda _h: N(async_get=lambda i: laitteet.get(i))
    apu = types.ModuleType("homeassistant.helpers")
    apu.entity_registry, apu.device_registry = er, dr
    for n, m in (("homeassistant", types.ModuleType("homeassistant")), ("homeassistant.helpers", apu),
                 ("homeassistant.helpers.entity_registry", er), ("homeassistant.helpers.device_registry", dr)):
        monkeypatch.setitem(sys.modules, n, m)


def _metodi():
    # `_isanta_laite` on Silta-luokan metodi; ajetaan irrallaan funktiona.
    i = INIT.index("    def _isanta_laite(self, eid):")
    j = INIT.index("    def _iot_luokka(self, domain):")
    ns = {"emo_id": _lataa("laitetunnus").emo_id}
    exec("class _X:\n" + INIT[i:j], ns)  # noqa: S102  testi ajaa vain oman repon lähdekoodia
    return ns["_X"]()


def test_alalaite_palauttaa_emon(monkeypatch):
    _silta(monkeypatch, {"switch.a": N(device_id="lapsi")}, {"lapsi": N(via_device_id="emo")})
    x = _metodi(); x.hass = object()
    assert x._isanta_laite("switch.a") == "emo"


def test_ei_emoa_ei_itsensa_ei_rekisteria(monkeypatch):
    _silta(monkeypatch, {"switch.a": N(device_id="a"), "switch.b": N(device_id="b"), "switch.c": N(device_id=None)},
           {"a": N(via_device_id=None), "b": N(via_device_id="b")})
    x = _metodi(); x.hass = object()
    assert x._isanta_laite("switch.a") is None and x._isanta_laite("switch.b") is None
    assert x._isanta_laite("switch.c") is None and x._isanta_laite("switch.puuttuu") is None


def test_havainto_sisaltaa_kentan():
    assert '"isanta_laite_id": self._isanta_laite(eid),' in INIT
