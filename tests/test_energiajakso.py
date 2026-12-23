"""Kodin energiavirrat tunneittain HA:n energiapaneelista (Energian Lasku ja Analyysi, Niko 16.12.2026)."""
import asyncio
import importlib.util
import pathlib

from test_silta import hallinta

JUURI = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra"
spec = importlib.util.spec_from_file_location("energiajakso", JUURI / "energiajakso.py")
E = importlib.util.module_from_spec(spec)
spec.loader.exec_module(E)
T0 = 1_797_976_800  # 2026-12-22 22:00 UTC

PREFS = {"energy_sources": [
    {"type": "grid", "flow_from": [{"stat_energy_from": "sensor.osto_t1"}, {"stat_energy_from": "sensor.osto_t2"}],
     "flow_to": [{"stat_energy_to": "sensor.myynti"}]},
    {"type": "solar", "stat_energy_from": "sensor.aurinko"},
    {"type": "battery", "stat_energy_from": "sensor.akku_ulos", "stat_energy_to": "sensor.akku_sisaan"},
    {"type": "gas", "stat_energy_from": "sensor.kaasu"},
]}


def test_roolit_energiapaneelista():
    r = E.roolit(PREFS)
    assert r == {"verkosta": ["sensor.osto_t1", "sensor.osto_t2"], "verkkoon": ["sensor.myynti"], "aurinko": ["sensor.aurinko"],
                 "akku_purku": ["sensor.akku_ulos"], "akku_lataus": ["sensor.akku_sisaan"]}
    assert E.roolit(None) == {} and E.roolit({"energy_sources": [{"type": "grid", "flow_from": []}]}) == {}


def test_koosta_summaa_tilastot_ja_puuttuva_ei_ole_nolla():
    lahteet = {"verkosta": ["a", "b"], "verkkoon": ["m"]}
    tilastot = {
        "a": [{"start": T0, "change": 1.0}, {"start": T0 + 3600, "change": 0.5}],
        "b": [{"start": T0, "change": 0.25}],                       # toinen tunti puuttuu → verkosta None
        "m": [{"start": T0, "change": -3.0}, {"start": T0 + 3600, "change": 0.2}],   # nollaus → None
    }
    t = E.koosta(lahteet, tilastot)
    assert [x["tunti"] for x in t] == [T0, T0 + 3600]
    assert t[0]["verkosta"] == 1.25 and t[0]["verkkoon"] is None
    assert t[1]["verkosta"] is None and t[1]["verkkoon"] == 0.2
    assert t[0]["aurinko"] is None and t[0]["akku_purku"] is None   # rooli puuttuu paneelista


def test_nollatunti_on_nolla_ei_puuttuva():
    t = E.koosta({"verkkoon": ["m"]}, {"m": [{"start": float(T0), "change": 0.0}]})
    assert t == [{"tunti": T0, "verkosta": None, "verkkoon": 0.0, "aurinko": None, "akku_purku": None, "akku_lataus": None}]


def test_toiminto_listalla_ja_hylkaa_kelvottoman_jakson():
    from test_silta import const
    assert "energia_jakso" in const.HALLINTA_TOIMINNOT
    h = hallinta.Hallinta(_Hass())
    for tiedot in ({}, {"alku": "eilen", "loppu": "2026-12-23T00:00:00+02:00"},
                   {"alku": "2026-12-01T00:00:00", "loppu": "2026-12-02T00:00:00"},           # ilman vyöhykettä
                   {"alku": "2026-10-01T00:00:00+02:00", "loppu": "2026-12-23T00:00:00+02:00"},  # yli 62 vrk
                   {"alku": "2026-12-23T00:00:00+02:00", "loppu": "2026-12-22T00:00:00+02:00"}):  # väärin päin
        try:
            asyncio.run(h._energia_jakso(tiedot))
            assert False, tiedot
        except hallinta.Hylatty as e:
            assert str(e) == "jakso_ei_kelpaa", (tiedot, e)


class _Hass:
    class states:
        @staticmethod
        def get(_):
            return None


def test_roolit_uusi_verkkomuoto():
    """HA:n energiapaneelin muoto 1.3: tuonti ja vienti suoraan verkkolähteessä, useita lähteitä, puuttuva puoli None."""
    p = {"energy_sources": [{"type": "grid", "stat_energy_from": "sensor.yo", "stat_energy_to": "sensor.vienti", "stat_cost": None},
                            {"type": "grid", "stat_energy_from": "sensor.paiva", "stat_energy_to": None},
                            {"type": "solar", "stat_energy_from": "sensor.aurinko"}]}
    assert E.roolit(p) == {"verkosta": ["sensor.yo", "sensor.paiva"], "verkkoon": ["sensor.vienti"], "aurinko": ["sensor.aurinko"]}


def test_roolit_molemmat_muodot_eivat_tuplaa():
    """Sama mittari vanhassa ja uudessa kentässä lasketaan kerran; pelkkä vienti ja tyhjät kentät eivät kaada."""
    p = {"energy_sources": [{"type": "grid", "stat_energy_from": "sensor.a", "flow_from": [{"stat_energy_from": "sensor.a"}, {"stat_energy_from": "sensor.b"}],
                             "flow_to": None},
                            {"type": "grid", "stat_energy_from": None, "stat_energy_to": "sensor.vienti"}, {"type": "grid"}]}
    assert E.roolit(p) == {"verkosta": ["sensor.a", "sensor.b"], "verkkoon": ["sensor.vienti"]}
