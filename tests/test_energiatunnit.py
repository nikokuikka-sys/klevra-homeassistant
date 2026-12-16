"""1.58.0: laitteen päivän kulutus tunneittain (lattialämmityksen laitenäkymä, Niko 16.12.2026)."""
import asyncio
import importlib.util
import pathlib
import types

from test_silta import hallinta

JUURI = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra"
spec = importlib.util.spec_from_file_location("energiatunnit", JUURI / "energiatunnit.py")
E = importlib.util.module_from_spec(spec)
spec.loader.exec_module(E)
T0 = 1_797_976_800  # 2026-12-22 22:00 UTC = 23.12. 00:00 Helsinki (UTC+2)


def test_energia_anturi_change_tunneittain_paikallisessa_vyohykkeessa():
    rivit = [{"start": T0 + h * 3600, "change": 0.25 * (h + 1)} for h in range(3)]
    k = E.koosta(rivit, "energia", 1.0, vyohyke_offset_s=7200)
    assert k["tunnit"] == [{"tunti": 0, "kwh": 0.25}, {"tunti": 1, "kwh": 0.5}, {"tunti": 2, "kwh": 0.75}]
    assert k["yhteensa"] == 1.5


def test_teho_anturi_mean_wateista_kilowattitunneiksi():
    k = E.koosta([{"start": T0, "mean": 850.0}], "teho", 0.001, 7200)
    assert k["tunnit"] == [{"tunti": 0, "kwh": 0.85}]


def test_negatiivinen_ja_puuttuva_tunti_jaa_pois():
    rivit = [{"start": T0, "change": -12.0}, {"start": T0 + 3600, "change": None}, {"start": T0 + 7200, "change": 0.4}]
    k = E.koosta(rivit, "energia", 1.0, 7200)
    assert k["tunnit"] == [{"tunti": 2, "kwh": 0.4}] and k["yhteensa"] == 0.4


def test_yksikot():
    assert E.kerroin("kWh") == ("energia", 1.0) and E.kerroin("Wh") == ("energia", 0.001)
    assert E.kerroin("W") == ("teho", 0.001) and E.kerroin("°C") is None


def _hass(tilat):
    return types.SimpleNamespace(states=types.SimpleNamespace(get=lambda e: tilat.get(e)))


def test_toiminto_listalla_ja_hylkaa_kelvottoman():
    from test_silta import const
    assert "energia_tunnit" in const.HALLINTA_TOIMINNOT and const.HALLINTA_VERSIO >= 36
    h = hallinta.Hallinta(_hass({}))
    for eid, syy in (("light.lattia", "laite_ei_kelpaa"), ("sensor.puuttuu", "laitetta_ei_loydy")):
        try:
            asyncio.run(h._energia_tunnit({"entiteetti": eid}))
            assert False, eid
        except hallinta.Hylatty as e:
            assert str(e) == syy


def test_ei_energiamittausta_yksikosta():
    tila = types.SimpleNamespace(attributes={"unit_of_measurement": "°C"})
    h = hallinta.Hallinta(_hass({"sensor.lattia_lampo": tila}))
    try:
        asyncio.run(h._energia_tunnit({"entiteetti": "sensor.lattia_lampo"}))
        assert False
    except hallinta.Hylatty as e:
        assert str(e) == "ei_energiamittausta"


# ── 1.65.0 (#392): kuluvan tunnin osuus 5 min tilastoista ──

def test_kuluva_tunti_5min_tilastoista_energia_ja_teho():
    tyhja = {"tunnit": [], "yhteensa": 0}
    e = E.lisaa_kesken(tyhja, [{"change": 0.05}, {"change": 0.04}, {"change": None}, {"change": -1}], "energia", 1.0, 19)
    assert e["tunnit"] == [{"tunti": 19, "kwh": 0.09, "kesken": True}] and e["yhteensa"] == 0.09
    # Teho: 900 W keskiarvo kolmessa 5 min jaksossa = 0,9 kW × 15 min = 0,225 kWh
    t = E.lisaa_kesken(tyhja, [{"mean": 900}] * 3, "teho", 0.001, 19)
    assert t["tunnit"][0]["kwh"] == 0.225


def test_kuluva_tunti_ei_tuplaa_eika_tyhjaa():
    valmis = {"tunnit": [{"tunti": 19, "kwh": 0.4}], "yhteensa": 0.4}
    assert E.lisaa_kesken(valmis, [{"change": 0.1}], "energia", 1.0, 19) == valmis
    tyhja = {"tunnit": [{"tunti": 18, "kwh": 0.3}], "yhteensa": 0.3}
    assert E.lisaa_kesken(tyhja, [], "energia", 1.0, 19) == tyhja
    lisatty = E.lisaa_kesken(tyhja, [{"change": 0.2}], "energia", 1.0, 19)
    assert lisatty["yhteensa"] == 0.5 and lisatty["tunnit"][-1]["kesken"] is True
