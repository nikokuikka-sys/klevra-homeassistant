"""Vaiheanalyysin HA-kääre: puhtaat osat (laitevalinta, tehosarja)."""
import importlib.util
import sys
import types
from pathlib import Path

pkg = types.ModuleType("custom_components_klevra_t")
pkg.__path__ = [str(Path(__file__).parent.parent / "custom_components" / "klevra")]
sys.modules["custom_components_klevra_t"] = pkg


def _lataa(nimi):
    spec = importlib.util.spec_from_file_location(f"custom_components_klevra_t.{nimi}", pkg.__path__[0] + f"/{nimi}.py")
    m = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = m
    spec.loader.exec_module(m)
    return m


try:
    _lataa("anturihistoria")
except Exception:  # anturihistoria voi vaatia HA:n; korvataan tynkä
    stub = types.ModuleType("custom_components_klevra_t.anturihistoria")
    stub.koosta_tilat = lambda x: x
    sys.modules[stub.__name__] = stub
_lataa("vaihetunnistus")
ha = _lataa("vaiheanalyysi_ha")


def tila(eid, nimi=None, dc="power", yks="W"):
    return {"entity_id": eid, "attributes": {"device_class": dc, "unit_of_measurement": yks, "friendly_name": nimi or eid}}


def test_valitsee_vain_tehoanturit():
    ulos = ha.valitse_laitteet([tila("sensor.boiler_power", "Lämminvesivaraaja"), tila("sensor.lampotila", dc="temperature", yks="°C"),
                                tila("switch.x"), tila("sensor.kwh", dc="energy", yks="kWh")])
    assert [x["id"] for x in ulos] == ["sensor.boiler_power"]


def test_poissulkee_kokonais_ja_vaiheanturit():
    ulos = ha.valitse_laitteet([tila("sensor.paamittari_total_power"), tila("sensor.l1_power"), tila("sensor.solar_power"),
                                tila("sensor.sauna_power", "Sauna")])
    assert [x["id"] for x in ulos] == ["sensor.sauna_power"]


def test_poissulje_listalta_ja_raja():
    ulos = ha.valitse_laitteet([tila("sensor.a_power"), tila("sensor.b_power"), tila("sensor.c_power")], ["sensor.a_power"], enintaan=1)
    assert [x["id"] for x in ulos] == ["sensor.b_power"]


def test_roskasyote_ei_kaada():
    assert ha.valitse_laitteet([None, 5, {}, {"entity_id": None}], None) == []
    assert ha.valitse_laitteet(None) == []


def test_kw_muunnetaan_watteiksi():
    s = ha.tehosarja([{"t": 1, "arvo": 1.5}], "kW")
    assert s == [{"t": 1, "arvo": 1500.0}]
    assert ha.tehosarja([{"t": 1, "arvo": 7}], "W")[0]["arvo"] == 7
