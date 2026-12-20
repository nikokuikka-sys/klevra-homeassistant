"""HALLINTA 106: automaation toiminto huoneen_valot (huone | kerros, dynaaminen alue-/kerroskohde, Varttivahti-ohitus)."""
import pathlib
import sys
import types

import pytest

from test_silta import hallinta, const

A = types.SimpleNamespace
HALLINTA_L = (pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra" / "hallinta.py").read_text()


def _asenna(monkeypatch, alueet=(("a_olohuone", "Olohuone"),), kerrokset=(("k_ala", "Alakerta"),), entiteetit=()):
    ar = A(async_list_areas=lambda: [A(id=i, name=n) for i, n in alueet])
    fr = A(async_list_floors=lambda: [A(floor_id=i, name=n) for i, n in kerrokset])
    er = A(entities={e.entity_id: e for e in entiteetit})
    h = types.ModuleType("homeassistant.helpers")
    for nimi, olio in (("area_registry", ar), ("floor_registry", fr), ("entity_registry", er)):
        m = types.ModuleType("homeassistant.helpers." + nimi)
        m.async_get = lambda hass, o=olio: o
        monkeypatch.setitem(sys.modules, "homeassistant.helpers." + nimi, m)
        setattr(h, nimi, m)
    monkeypatch.setitem(sys.modules, "homeassistant", types.ModuleType("homeassistant"))
    monkeypatch.setitem(sys.modules, "homeassistant.helpers", h)
    return hallinta.Hallinta(types.SimpleNamespace())


def _hylka(h, t):
    with pytest.raises(hallinta.Hylatty) as e:
        h._askel(t)
    return str(e.value)


def test_huone_sammuta_dynaaminen_alue(monkeypatch):
    h = _asenna(monkeypatch)
    a = h._askel({"laji": "huoneen_valot", "huone": "olohuone", "kyky": "onoff", "arvo": False})
    assert a == {"service": "light.turn_off", "target": {"area_id": "a_olohuone"}, "data": {}, "continue_on_error": True}


def test_kerros_syyta_ja_kirkkaus(monkeypatch):
    h = _asenna(monkeypatch)
    assert h._askel({"laji": "huoneen_valot", "kerros": "Alakerta", "kyky": "onoff", "arvo": True}) == \
        {"service": "light.turn_on", "target": {"floor_id": "k_ala"}, "data": {}}
    assert h._askel({"laji": "huoneen_valot", "kerros": "Alakerta", "kyky": "kirkkaus", "arvo": 40})["data"] == {"brightness_pct": 40}


def test_vain_valot_eika_all(monkeypatch):
    h = _asenna(monkeypatch)
    a = h._askel({"laji": "huoneen_valot", "huone": "Olohuone", "kyky": "onoff", "arvo": False, "palvelu": "switch.turn_off"})
    assert a["service"] == "light.turn_off" and "all" not in str(a["target"])


@pytest.mark.parametrize("t,syy", [
    ({"kyky": "onoff", "arvo": True}, "huone_tai_kerros_vaaditaan"),
    ({"huone": "Olohuone", "kerros": "Alakerta", "kyky": "onoff", "arvo": True}, "huone_tai_kerros_vaaditaan"),
    ({"huone": "Olohuone", "kyky": "vari", "arvo": True}, "kyky_ei_kelpaa"),
    ({"huone": "Olohuone", "kyky": "onoff", "arvo": "päällä"}, "arvo_ei_kelpaa"),
    ({"huone": "Olohuone", "kyky": "kirkkaus", "arvo": 0}, "arvo_ei_kelpaa"),
    ({"huone": "Olohuone", "kyky": "kirkkaus", "arvo": 101}, "arvo_ei_kelpaa"),
    ({"huone": "Olohuone", "kyky": "kirkkaus", "arvo": True}, "arvo_ei_kelpaa"),
    ({"huone": "Autotalli", "kyky": "onoff", "arvo": True}, "huone_ei_loydy"),
    ({"kerros": "Ullakko", "kyky": "onoff", "arvo": True}, "kerros_ei_loydy"),
    ({"huone": "x" * 61, "kyky": "onoff", "arvo": True}, "nimi_ei_kelpaa"),
    ({"huone": "Olohuone", "kyky": "onoff", "arvo": True, "ohita": ["switch.x"]}, "ohita_ei_kelpaa"),
    ({"huone": "Olohuone", "kyky": "onoff", "arvo": True, "ohita": ["light.x}}"]}, "ohita_ei_kelpaa"),
    ({"huone": "Olohuone", "kyky": "onoff", "arvo": True, "ohita": "light.x"}, "ohita_ei_kelpaa"),
    ({"huone": "Olohuone", "kyky": "onoff", "arvo": True, "ohita": ["light.l%d" % i for i in range(51)]}, "ohita_ei_kelpaa"),
])
def test_hylkaykset(monkeypatch, t, syy):
    h = _asenna(monkeypatch)
    assert _hylka(h, {"laji": "huoneen_valot", **t}) == syy


def test_monitulkintainen_nimi_hylataan(monkeypatch):
    h = _asenna(monkeypatch, alueet=(("a1", "Keittiö"), ("a2", "keittiö")), kerrokset=(("k1", "Ala"), ("k2", "ALA")))
    assert _hylka(h, {"laji": "huoneen_valot", "huone": "Keittiö", "kyky": "onoff", "arvo": True}) == "huone_monitulkintainen"
    assert _hylka(h, {"laji": "huoneen_valot", "kerros": "ala", "kyky": "onoff", "arvo": True}) == "kerros_monitulkintainen"


def test_ohita_luetellaan_ajossa_ja_kirjataan(monkeypatch):
    tekn = A(entity_id="light.shelly_led", domain="light", entity_category="config", hidden_by=None, disabled_by=None)
    oikea = A(entity_id="light.katto", domain="light", entity_category=None, hidden_by=None, disabled_by=None)
    h = _asenna(monkeypatch, entiteetit=[tekn, oikea])
    a = h._askel({"laji": "huoneen_valot", "huone": "Olohuone", "kyky": "onoff", "arvo": False, "ohita": ["light.lattia", "light.lattia"]})
    loki, askel = a["sequence"]
    assert loki["service"] == "logbook.log" and "light.lattia" in loki["data"]["message"]
    mall = askel["target"]["entity_id"]
    assert "area_entities('a_olohuone')" in mall and '"light.lattia"' in mall and '"light.shelly_led"' in mall
    assert "light.katto" not in mall            # oikea valo ei ole ohituslistalla
    assert askel["service"] == "light.turn_off" and askel["continue_on_error"] is True
    k = h._askel({"laji": "huoneen_valot", "kerros": "Alakerta", "kyky": "onoff", "arvo": False, "ohita": ["light.lattia"]})
    assert "floor_areas('k_ala')" in k["sequence"][1]["target"]["entity_id"]


def test_ei_ohitusta_ei_lokia(monkeypatch):
    h = _asenna(monkeypatch)
    assert "sequence" not in h._askel({"laji": "huoneen_valot", "huone": "Olohuone", "kyky": "onoff", "arvo": True, "ohita": []})


def test_versio_ja_vartijat():
    assert const.HALLINTA_VERSIO >= 106 and const.HUONEEN_VALOT_OHITA_MAX == 50
    assert 'if bool(huone) == bool(kerros):' in HALLINTA_L and "reject('in'" in HALLINTA_L
