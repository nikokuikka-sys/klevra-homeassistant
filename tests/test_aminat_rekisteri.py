"""🔌 `_aminat` lukee laiterekisterin julkisella helperillä, ei `devices.values()`-mappingilla."""
import sys
import types
from types import SimpleNamespace as N

from test_silta import _lataa

_lataa("laiterekisteri")
A = _lataa("aminaquirk")


def test_aminat_ei_koske_devices_mappingiin(monkeypatch):
    amina = N(id="d1", name="Laturi", name_by_user=None, area_id="piha", manufacturer="Amina Distribution AS", model="amina S")

    class Kielletty:
        def values(self):
            raise AssertionError("vanhentunut device_registry.devices.values()")

    rekisteri = N(devices=Kielletty())
    dr = types.ModuleType("homeassistant.helpers.device_registry")
    dr.async_get = lambda _h: rekisteri
    dr.async_entries_for_config_entry = lambda _r, entry_id: [amina] if entry_id == "zha" else []
    apu = types.ModuleType("homeassistant.helpers")
    apu.device_registry = dr
    for nimi, m in (("homeassistant", types.ModuleType("homeassistant")), ("homeassistant.helpers", apu), ("homeassistant.helpers.device_registry", dr)):
        monkeypatch.setitem(sys.modules, nimi, m)
    hass = N(config_entries=N(async_entries=lambda: [N(entry_id="zha")]))
    assert A._aminat(hass) == [{"id": "d1", "nimi": "Laturi", "alue": "piha"}]
