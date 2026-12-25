"""🧖 HALLINTA 139: kesken saunan lisätty valo syttyy heti; aiemmin valittuihin ja poistettuihin ei kosketa, eikä mitään tehdä ilman käynnissä olevaa saunaa."""
import asyncio
import pathlib
import types

import pytest

from test_silta import hallinta

ID = "klevra_psaunatila5"


def _rivi(*valot, tunnus=ID):
    return {"id": tunnus, "action": [{"service": "light.turn_on", "target": {"entity_id": e}, "data": {"brightness_pct": 30}} for e in valot]
            + [{"service": "automation.turn_off", "target": {"entity_id": "automation.liike"}, "data": {}}]}


def _aja(vanha, uusi, sauna="on", tilat=None, ennen=None):
    kutsut = []
    muisti = types.SimpleNamespace(ennen={ID: ennen or {}}, muista_ennen=lambda *a: None)

    async def async_call(d, p, data, blocking=False):
        kutsut.append((d, p, data))

    h = hallinta.Hallinta(types.SimpleNamespace(data={"klevra_saunapalautus": muisti}, states=types.SimpleNamespace(get=lambda e: (tilat or {}).get(e)), services=types.SimpleNamespace(async_call=async_call)))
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


def _valo(k=None, tila="on"):
    return types.SimpleNamespace(state=tila, attributes={"brightness": k})


def test_poistettu_palaa_tilaan_ennen_saunaa():
    """Saunatila sytytti (30 % = 76) → pois; ennen päällä 200 → takaisin 200; käsin säädetty jää rauhaan; ilman muistia ei kosketa."""
    vanha, uusi = _rivi("light.a", "light.b", "light.c", "light.d"), _rivi()
    n, k = _aja(vanha, uusi, tilat={"light.a": _valo(77), "light.b": _valo(76), "light.c": _valo(255), "light.d": _valo(76)},
                ennen={"light.a": {"tila": "off", "kirkkaus": None}, "light.b": {"tila": "on", "kirkkaus": 200}, "light.c": {"tila": "off", "kirkkaus": None}})
    assert n == 0 and k == [("light", "turn_off", {"entity_id": "light.a"}), ("light", "turn_on", {"entity_id": "light.b", "brightness": 200})]


def test_valoihin_kosketaan_vain_pyydettaessa():
    """🔴 Tuen tai taustan tallennus ei ohjaa laitteita: ehto on kirjoituksessa, ja vain kenttä `sytyta_uudet` avaa sen."""
    src = pathlib.Path(hallinta.__file__).read_text()
    assert 'await self._sauna_valot_heti(vanha, uusi) if tiedot.get("sytyta_uudet") is True else 0' in src
    assert src.count("_sauna_valot_heti(") == 2
