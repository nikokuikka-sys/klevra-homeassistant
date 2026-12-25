"""🧖 HALLINTA 139: kesken saunan lisätty valo syttyy heti; aiemmin valittuihin ja poistettuihin ei kosketa, eikä mitään tehdä ilman käynnissä olevaa saunaa."""
import asyncio
import types

import pytest

from test_silta import hallinta

ID = "klevra_psaunatila5"


def _rivi(*valot, tunnus=ID):
    return {"id": tunnus, "action": [{"service": "light.turn_on", "target": {"entity_id": e}, "data": {"brightness_pct": 30}} for e in valot]
            + [{"service": "automation.turn_off", "target": {"entity_id": "automation.liike"}, "data": {}}]}


def _aja(vanha, uusi, sauna="on"):
    kutsut = []

    async def async_call(d, p, data, blocking=False):
        kutsut.append((d, p, data))

    h = hallinta.Hallinta(types.SimpleNamespace(data={}, services=types.SimpleNamespace(async_call=async_call)))
    h._automaatio_entiteetti = lambda i: types.SimpleNamespace(state=sauna) if i == ID + "_liike" else None
    return asyncio.run(h._sauna_valot_heti(vanha, uusi)), kutsut


def test_vain_lisatty_syttyy():
    n, k = _aja(_rivi("light.a", "light.b"), _rivi("light.b", "light.c"))
    assert n == 1 and k == [("light", "turn_on", {"entity_id": "light.c", "brightness_pct": 30})]


@pytest.mark.parametrize("vanha,uusi,sauna", [(_rivi("light.a"), _rivi("light.a", "light.c"), "off"), (None, _rivi("light.c"), "on"),
                                              (_rivi("light.a", tunnus=ID + "_pois"), _rivi("light.c", tunnus=ID + "_pois"), "on"),
                                              (_rivi("light.a", "light.c"), _rivi("light.a"), "on")])
def test_muulloin_ei_mitaan(vanha, uusi, sauna):
    assert _aja(vanha, uusi, sauna) == (0, [])
