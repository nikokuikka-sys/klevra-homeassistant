"""1.63.0: liitetyt kuormat (Niko 16.12.2026: «Elisa Viihteen osiossa voisi syöttää erikseen television ja Elisa Viihteen
tehon»). Nikon laitteet: Samsung UE75AU7105 (Typical power 155 W) ja Elisa Helo III (kilpi 18 V × 2,5 A = 45 W maks.)."""
import asyncio
import importlib.util
import pathlib
import sys
import types

import pytest

from test_silta import hallinta

JUURI = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra"
spec = importlib.util.spec_from_file_location("laskenta_liitetyt", JUURI / "laskenta.py")
L = importlib.util.module_from_spec(spec)
spec.loader.exec_module(L)

ELISA = "media_player.elisa_viihde"


def test_kelpo_liitetyt_rajat():
    assert L.kelpo_liitetyt([{"nimi": " Televisio ", "teho_w": "155"}, {"nimi": "Soundbar", "teho_w": 15}]) == \
        [{"nimi": "Televisio", "teho_w": 155.0}, {"nimi": "Soundbar", "teho_w": 15.0}]
    assert L.kelpo_liitetyt([]) == []
    for huono in (None, "Televisio", [{"nimi": "", "teho_w": 10}], [{"nimi": "TV", "teho_w": 0}],
                  [{"nimi": "TV", "teho_w": 20001}], [{"nimi": "x" * 41, "teho_w": 10}], [{"nimi": "T\nV", "teho_w": 1}],
                  [{"nimi": "TV", "teho_w": 10}, {"nimi": "tv", "teho_w": 20}],
                  [{"nimi": str(i), "teho_w": 1} for i in range(5)], ["TV"]):
        assert L.kelpo_liitetyt(huono) is None, huono


def test_liitetty_tunnus_pysyva():
    assert L.liitetty_tunnus("Televisio") == "televisio"
    assert L.liitetty_tunnus("Kylmälaukku Ö-malli") == "kylmalaukku_o_malli"
    assert L.liitetty_tunnus("!!!") == "kuorma"


def test_tv_tauolla_ja_valmiustilassa():
    """Sama päälläolo kuin 1.37.0: tauko ja puskurointi ovat päällä, valmiustila ei."""
    assert L.arvioi_teho("paused", 155) == 155 and L.arvioi_teho("playing", 155) == 155
    assert L.arvioi_teho("standby", 155) == 0 and L.arvioi_teho("idle", 155) == 0 and L.arvioi_teho("off", 155) == 0


def _h(options):
    paivitykset = []
    tilat = {ELISA: types.SimpleNamespace(state="playing", attributes={})}
    hass = types.SimpleNamespace(
        config_entries=types.SimpleNamespace(async_update_entry=lambda e, options: paivitykset.append(options)),
        loop=types.SimpleNamespace(call_later=lambda s, f: f()),
        states=types.SimpleNamespace(get=lambda e: tilat.get(e)),
    )
    h = hallinta.Hallinta(hass)
    h.entry = types.SimpleNamespace(options=dict(options))
    h.jaettu = None
    return h, paivitykset


def test_teho_aseta_liitetyt_tallentuu_ja_luetaan():
    h, paiv = _h({"tehot": {"light.a": 9}, "entiteetit": []})
    r = asyncio.run(h._teho_aseta({"entity_id": ELISA, "teho_w": 15,
                                   "liitetyt": [{"nimi": "Televisio", "teho_w": 155}]}))
    assert r["liitetyt"] == [{"nimi": "Televisio", "teho_w": 155.0}]
    assert paiv[-1]["tehot"] == {"light.a": 9, ELISA: 15.0}
    assert paiv[-1]["liitetyt"] == {ELISA: [{"nimi": "Televisio", "teho_w": 155.0}]}
    h.entry.options = paiv[-1]
    t = asyncio.run(h._tehot({}))
    assert t["liitetyt"] == {ELISA: [{"nimi": "Televisio", "teho_w": 155.0}]} and t["tehot"][ELISA] == 15.0


def test_ilman_liitetyt_kenttaa_vanhat_sailyvat_tyhja_poistaa():
    vanhat = {ELISA: [{"nimi": "Televisio", "teho_w": 155.0}]}
    h, paiv = _h({"tehot": {ELISA: 15.0}, "liitetyt": dict(vanhat)})
    asyncio.run(h._teho_aseta({"entity_id": ELISA, "teho_w": 12}))
    assert paiv[-1]["liitetyt"] == vanhat and paiv[-1]["tehot"][ELISA] == 12.0
    h.entry.options = paiv[-1]
    asyncio.run(h._teho_aseta({"entity_id": ELISA, "teho_w": 12, "liitetyt": []}))
    assert paiv[-1]["liitetyt"] == {}


def test_kelvoton_liitetyt_hylataan_eika_mitaan_muuteta():
    h, paiv = _h({"tehot": {}})
    with pytest.raises(hallinta.Hylatty, match="teho_liitetyt_ei_kelpaa"):
        asyncio.run(h._teho_aseta({"entity_id": ELISA, "teho_w": 15, "liitetyt": [{"nimi": "TV", "teho_w": -5}]}))
    assert paiv == [] and h._tehomuutokset == {} and h._liitetytmuutokset == {}


def test_versio_41():
    from test_silta import const
    assert const.HALLINTA_VERSIO >= 41


def test_anturit_liitetylle_omalla_nimella_ja_tunnisteella():
    """sensor.py: liitetylle oma arvioanturipari, nimi «Televisio arvioitu teho», sama päälläolo, ei himmennystä."""
    src = (JUURI / "sensor.py").read_text()
    assert 'ArvioituTeho(hass, entry, eid, k["teho_w"], liitetty=k["nimi"])' in src
    assert 'ArvioituEnergia(hass, entry, eid, k["teho_w"], liitetty=k["nimi"])' in src
    assert 'self._tunnus = eid + ("_liitetty_" + liitetty_tunnus(liitetty) if liitetty else "")' in src
    assert 'f"klevra_arvioitu_teho_{self._tunnus}"' in src and 'f"klevra_arvioitu_energia_{self._tunnus}"' in src
    assert 'self._nimi = liitetty or lahdenimi' in src and '"arvio": True' in src
    assert 'and not self._liitetty else None' in src


def _lataa_sensor(monkeypatch):
    """sensor.py ilman Home Assistantia: tynkämoduulit vain niille nimille, joita tiedosto tuo."""
    class _Luokka:
        pass

    tyngat = {
        "homeassistant": {}, "homeassistant.components": {},
        "homeassistant.components.sensor": {"RestoreSensor": _Luokka, "SensorEntity": _Luokka,
                                            "SensorDeviceClass": types.SimpleNamespace(POWER="power", ENERGY="energy", ENUM="enum", BATTERY="battery"),
                                            "SensorStateClass": types.SimpleNamespace(MEASUREMENT="m", TOTAL_INCREASING="t")},
        "homeassistant.const": {"UnitOfEnergy": types.SimpleNamespace(KILO_WATT_HOUR="kWh"),
                                "UnitOfPower": types.SimpleNamespace(WATT="W")},
        "homeassistant.core": {"callback": lambda f: f},
        "homeassistant.helpers": {"device_registry": None, "entity_registry": None},
        "homeassistant.helpers.event": {"async_call_later": None, "async_track_state_change_event": None, "async_track_time_interval": None},
    }
    for nimi, sisalto in tyngat.items():
        m = types.ModuleType(nimi)
        for k, v in sisalto.items():
            setattr(m, k, v)
        monkeypatch.setitem(sys.modules, nimi, m)
    paketti = types.ModuleType("klevra_s")
    paketti.__path__ = [str(JUURI)]
    monkeypatch.setitem(sys.modules, "klevra_s", paketti)
    lspec = importlib.util.spec_from_file_location("klevra_s.laskenta", JUURI / "laskenta.py")
    lmod = importlib.util.module_from_spec(lspec)
    monkeypatch.setitem(sys.modules, "klevra_s.laskenta", lmod)
    lspec.loader.exec_module(lmod)
    sspec = importlib.util.spec_from_file_location("klevra_s.sensor", JUURI / "sensor.py")
    smod = importlib.util.module_from_spec(sspec)
    monkeypatch.setitem(sys.modules, "klevra_s.sensor", smod)
    sspec.loader.exec_module(smod)
    monkeypatch.setattr(smod, "liita", lambda entiteetti, hass, eid: None)
    monkeypatch.setattr(smod, "_rekisterinimi", lambda hass, eid: None)
    return smod


def test_anturit_ajossa(monkeypatch):
    S = _lataa_sensor(monkeypatch)
    tila = types.SimpleNamespace(state="paused", attributes={"friendly_name": "Elisa Viihde"})
    hass = types.SimpleNamespace(states=types.SimpleNamespace(get=lambda e: tila if e == ELISA else None))
    entry = types.SimpleNamespace(options={"tehot": {ELISA: 15}, "liitetyt": {ELISA: [{"nimi": "Televisio", "teho_w": 155}],
                                                                                "rikki": [{"nimi": "X", "teho_w": 1}]}})
    lisatyt = []
    asyncio.run(S.async_setup_entry(hass, entry, lisatyt.extend))
    nimet = sorted(a._attr_name for a in lisatyt)
    assert nimet == ["Elisa Viihde arvioitu energia", "Elisa Viihde arvioitu teho",
                     "Televisio arvioitu energia", "Televisio arvioitu teho"]
    tv = next(a for a in lisatyt if a._attr_name == "Televisio arvioitu teho")
    assert tv._attr_unique_id == "klevra_arvioitu_teho_media_player.elisa_viihde_liitetty_televisio"
    assert tv.native_value == 155.0 and tv._attr_extra_state_attributes["lahdelaite"] == "Elisa Viihde"
    elisa = next(a for a in lisatyt if a._attr_name == "Elisa Viihde arvioitu teho")
    assert elisa._attr_unique_id == "klevra_arvioitu_teho_media_player.elisa_viihde" and elisa.native_value == 15.0
    tila.state = "standby"
    assert tv.native_value == 0.0 and elisa.native_value == 0.0
