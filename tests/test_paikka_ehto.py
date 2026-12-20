"""📍 Ehtolaji `paikka`: HA:n state-ehto lisäosan omaan anturiin (toimii ilman palvelinta)."""
import pathlib

import pytest

from test_silta import const, hallinta

KOTI = pathlib.Path(__file__).parent.parent / "custom_components" / "klevra"


def _h():
    return hallinta.Hallinta(None)


def test_suljettu_ja_kaytossa_kaantyvat_state_ehdoksi():
    h = _h()
    assert h._ehto_yksi({"laji": "paikka", "tila": "suljettu"}) == \
        {"condition": "state", "entity_id": "binary_sensor.klevra_paikka_suljettu", "state": "on"}
    assert h._ehto_yksi({"laji": "paikka", "tila": "kaytossa"})["state"] == "off"


@pytest.mark.parametrize("tila", [None, "", "auki", "on", 1, ["suljettu"]])
def test_epakelpo_tila_hylataan(tila):
    with pytest.raises(hallinta.Hylatty):
        _h()._ehto_yksi({"laji": "paikka", "tila": tila})


def test_entiteettia_ei_voi_valita_ehdosta():
    e = _h()._ehto_yksi({"laji": "paikka", "tila": "suljettu", "id": "light.muu"})
    assert e["entity_id"] == "binary_sensor.klevra_paikka_suljettu"


def test_laji_listalla_ja_anturi_rekisteroity():
    assert "paikka" in const.EHTO_LAJIT
    assert (KOTI / "binary_sensor.py").read_text().count("class PaikkaSuljettu") == 1
    assert "PaikkaSuljettu(hass.data[PAIKKA_AVAIN])" in (KOTI / "binary_sensor.py").read_text()


def test_hallinta_kutsuu_kuuntelijoita_vain_hyvaksytystä_asetuksesta():
    import asyncio
    import importlib.util
    spec = importlib.util.spec_from_file_location("paikkatila_e", KOTI / "paikkatila.py")
    P = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(P)
    h = object.__new__(P.PaikkaTilaHallinta)
    h.p = P.PaikkaTila()
    h.kuuntelijat = []

    async def _t():
        pass
    h.tallenna = _t
    kutsut = []
    h.kuuntelijat.append(lambda: kutsut.append(1))
    assert not h.p.alustettu
    asyncio.run(h.aseta("suljettu", None, 5))
    assert kutsut == [1] and h.p.alustettu and h.p.suljettu()
    asyncio.run(h.aseta("kaytossa", None, 2))      # vanha versio hylätään → ei päivitystä
    assert kutsut == [1] and h.p.suljettu()
    asyncio.run(h.aseta("kaytossa", None, 6))
    assert kutsut == [1, 1] and not h.p.suljettu()
