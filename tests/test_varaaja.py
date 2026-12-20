"""♨️ Lämminvesivaraajan laskennallinen kulutus (Niko 18.12.2026, HALLINTA 84; klevra-home docs/suunnitelmat/lvv-laskennallinen-1218.md).

Fixtuurit (entiteetin tunnus korvattu): lvv-historia-1218.csv = HA-historia (tila, current_temperature, temperature),
lvv-shelly-1218.csv = Shellyn tuntikulutus (Wh, Suomen aikaa). Vaatimus: ero Shellyyn < 1 %, tuntivirhe < 70 Wh."""
import asyncio
import csv
import datetime as dt
import importlib.util
import pathlib
import types
from zoneinfo import ZoneInfo

import pytest

from test_liitetyt import _h, _lataa_sensor
from test_silta import hallinta

JUURI = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra"
FIX = pathlib.Path(__file__).resolve().parent / "fixtuurit"
spec = importlib.util.spec_from_file_location("laskenta_varaaja", JUURI / "laskenta.py")
L = importlib.util.module_from_spec(spec)
spec.loader.exec_module(L)
HKI = ZoneInfo("Europe/Helsinki")


def _historia():
    rivit = []
    with open(FIX / "lvv-historia-1218.csv", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            t = dt.datetime.fromisoformat(r["last_changed"].replace("Z", "+00:00")).timestamp()
            rivit.append((t, r["state"], r.get("current_temperature"), r.get("temperature")))
    return rivit


def _shelly():
    tunnit = {}
    with open(FIX / "lvv-shelly-1218.csv", encoding="utf-8-sig") as f:
        for rivi in f:
            if "Palautettu" in rivi:
                break                       # toinen osio: verkkoon palautettu energia, ei kulutusta
            osat = [x.strip() for x in rivi.split(",")]
            if len(osat) != 2 or "/" not in osat[0]:
                continue
            h = dt.datetime.strptime(osat[0], "%d/%m/%Y %H:%M").replace(tzinfo=HKI)
            tunnit[h] = float(osat[1])
    return tunnit


def _malli_tunneittain(h_c=5.0, teho_w=1430.0):
    """Tilakone historian läpi; energia jaetaan tunneille vasemmalla summalla (sama teho väli loppuun asti)."""
    v = L.Varaaja(teho_w, h_c)
    tunnit, yhteensa = {}, 0.0
    for t, tila, lampo, tavoite in _historia():
        if v.laskettu is not None:
            t0, w = v.laskettu, v.teho()
            while t0 < t:
                h = dt.datetime.fromtimestamp(t0, HKI).replace(minute=0, second=0, microsecond=0)
                loppu = min(t, (h + dt.timedelta(hours=1)).timestamp())
                tunnit[h] = tunnit.get(h, 0.0) + w * (loppu - t0) / 3600.0
                t0 = loppu
        yhteensa += v.arvioi(t, tila, lampo, tavoite) * 1000.0
    return tunnit, yhteensa


def test_fixtuuri_vastaa_shellya_alle_prosentin_ja_tunneittain_alle_70_wh():
    shelly = _shelly()
    malli, yhteensa = _malli_tunneittain()
    assert len(shelly) >= 20
    # Vertailu vain Shellyn kattamille tunneille (historia jatkuu Shellyn jälkeen).
    s = sum(shelly.values())
    m = sum(malli.get(h, 0.0) for h in shelly)
    assert 7300 < s < 7500
    assert abs(m - s) / s < 0.01, (m, s)
    pahin = max(abs(malli.get(h, 0.0) - w) for h, w in shelly.items())
    assert pahin < 70, pahin
    # Tunnit jakava apuri ja tilakoneen oma kertymä ovat sama luku (ei kahta laskentaa).
    assert abs(sum(malli.values()) - yhteensa) < 0.5


def test_unavailable_sailyttaa_tilan():
    v = L.Varaaja(1430, 5)
    v.arvioi(0, "on", 60, 76)
    assert v.paalla is True
    v.arvioi(10, "unavailable", None, None)
    assert v.paalla is True                    # katko ei sammuta
    v.arvioi(20, "on", 73, 76)                 # välialue → edellinen (päällä)
    assert v.paalla is True
    v.arvioi(30, "on", None, 76)               # lämpö puuttuu → edellinen
    assert v.paalla is True


def test_off_ja_tavoite_sammuttavat():
    v = L.Varaaja(1430, 5)
    v.arvioi(0, "on", 40, 76)
    assert v.paalla is True
    v.arvioi(10, "off", 40, 76)
    assert v.paalla is False                   # 🔴 off sammuttaa aina
    v.arvioi(20, "on", 40, 76)
    assert v.paalla is True
    v.arvioi(30, "on", 76, 76)
    assert v.paalla is False                   # T ≥ Tt


def test_hystereesi_valialueella_kaynnistys_pois_ja_raja():
    v = L.Varaaja(1430, 5)
    v.arvioi(0, "on", 72, 76)
    assert v.paalla is False                   # käynnistys välialueella → pois (ei edellistä)
    v.arvioi(10, "on", 71.5, 76)
    assert v.paalla is False
    v.arvioi(20, "on", 71, 76)
    assert v.paalla is True                    # T ≤ Tt − H
    v.arvioi(30, "on", 72, 76)
    assert v.paalla is True                    # ±1 °C heittely ei sammuta


def test_vasen_summa_ei_trapetsi():
    v = L.Varaaja(1430, 5)
    assert v.arvioi(0, "on", 60, 76) == 0.0
    assert v.arvioi(3600, "on", 76, 76) == pytest.approx(1.43)   # koko tunti päällä, vaikka sammui lopussa
    assert v.arvioi(7200, "on", 75, 76) == 0.0


def test_pitka_vali_rajataan_ja_kello_taaksepain_ei_kerrytä():
    v = L.Varaaja(1430, 5)
    v.arvioi(0, "on", 60, 76)
    assert v.arvioi(48 * 3600, "on", 60, 76) == pytest.approx(1.43 * 6)
    assert v.arvioi(48 * 3600 - 100, "on", 60, 76) == 0.0


def test_talteen_ja_palautus():
    v = L.Varaaja(1430, 5)
    v.arvioi(0, "on", 60, 76)
    w = L.Varaaja(1430, 5, tila=v.talteen())
    assert w.paalla is True
    w.arvioi(10, "on", 73, 76)
    assert w.paalla is True


def test_kelpo_varaaja_rajat_ja_oletukset():
    assert L.kelpo_varaaja({}) == {"nimi": "Lämminvesivaraaja", "teho_w": 1430.0, "h_c": 5.0}
    assert L.kelpo_varaaja({"nimi": "LVV", "teho_w": "2000", "h_c": 4.5}) == {"nimi": "LVV", "teho_w": 2000.0, "h_c": 4.5}
    for huono in ({"teho_w": 499}, {"teho_w": 3001}, {"h_c": 0}, {"h_c": 0.9}, {"h_c": 15.1}, {"teho_w": True},
                  {"teho_w": "x"}, {"h_c": float("nan")}, {"nimi": "a" * 41}, {"nimi": "a\nb"}):
        assert L.kelpo_varaaja(huono) is None, huono
    assert L.kelpo_varaaja("x") is None


def test_anturit(monkeypatch):
    S = _lataa_sensor(monkeypatch)
    tieto = {"nimi": "Varaaja", "teho_w": 1430.0, "h_c": 5.0}
    tilat = {"water_heater.lvv": types.SimpleNamespace(state="on", attributes={"current_temperature": 60, "temperature": 76})}
    hass = types.SimpleNamespace(states=types.SimpleNamespace(get=lambda e: tilat.get(e)), data={})
    entry = types.SimpleNamespace(entry_id="e1", options={"varaajat": {"water_heater.lvv": tieto, "sensor.x": tieto,
                                                                       "water_heater.huono": {"teho_w": 1}}})
    assert list(S.varaajat(hass, entry)) == ["water_heater.lvv"]
    m = S.varaaja_malli(hass, entry, "water_heater.lvv", tieto)
    assert S.varaaja_malli(hass, entry, "water_heater.lvv", tieto) is m      # sama tilakone kaikille alustoille
    e = S.VaraajaEnergia(hass, "water_heater.lvv", tieto, m)
    t = S.VaraajaTeho(hass, "water_heater.lvv", tieto, m)
    assert e._attr_unique_id == "klevra_varaaja_energia_water_heater.lvv_varaaja" and e._attr_name == "Varaaja laskennallinen energia"
    assert e._attr_state_class == "t" and e._attr_device_class == "energy" and e._attr_native_unit_of_measurement == "kWh"
    e.lue(1_765_000_000)
    assert t.native_value == 1430.0
    e.lue(1_765_000_000 + 1800)
    assert e.native_value == pytest.approx(0.715)
    a = e.extra_state_attributes
    assert a["laskennallinen"] is True and a["arvio"] is True and a["lahde"] == "water_heater.lvv" and a["lammittaa"] is True


def test_palautus_ja_jako_lahteesta():
    src = (JUURI / "sensor.py").read_text()
    i = src.index("class VaraajaEnergia")
    assert "RestoreSensor" in src[i:i + 60] and "async_get_last_sensor_data" in src[i:] and "async_get_last_state" in src[i:]
    assert 'self._m.paalla = viimeisin.attributes["lammittaa"]' in src
    init = (JUURI / "__init__.py").read_text()
    j = init.index("def _jaettu")
    assert 'tila.attributes.get("varaaja_tila_anturi")' in init[j:j + 1800]
    bs = (JUURI / "binary_sensor.py").read_text()
    assert "class VaraajaLammittaa" in bs and "varaaja_malli(hass, entry, eid, k)" in bs


def test_varaaja_aseta_ja_listaus():
    h, paiv = _h({"varaajat": {}})
    h.hass.states = types.SimpleNamespace(get=lambda e: types.SimpleNamespace(state="on", attributes={"friendly_name": "LVV"})
                                          if e == "water_heater.lvv" else None, async_all=lambda d: [])
    r = asyncio.run(h._varaaja_aseta({"laite": "water_heater.lvv", "teho_w": 1450}))
    assert r["varaaja"] == {"nimi": "LVV", "teho_w": 1450.0, "h_c": 5.0}
    assert paiv[-1]["varaajat"] == {"water_heater.lvv": {"nimi": "LVV", "teho_w": 1450.0, "h_c": 5.0}}
    h.entry.options = paiv[-1]
    assert asyncio.run(h._varaajat({}))["varaajat"][0]["laite"] == "water_heater.lvv"
    with pytest.raises(hallinta.Hylatty, match="varaaja_ei_kelpaa"):
        asyncio.run(h._varaaja_aseta({"laite": "water_heater.lvv", "h_c": 0}))
    with pytest.raises(hallinta.Hylatty, match="varaaja_laite_ei_kelpaa"):
        asyncio.run(h._varaaja_aseta({"laite": "sensor.lvv"}))
    asyncio.run(h._varaaja_aseta({"laite": "water_heater.lvv", "poista": True}))
    assert paiv[-1]["varaajat"] == {}


def test_toiminnot_rekisterissa():
    from test_silta import const
    assert {"varaajat", "varaaja_aseta"} <= set(const.HALLINTA_TOIMINNOT)


# ── Varaajan tuplalasku (Home 6:n löydös, Home 1 20.12.2026) ──

def test_yleinen_arvio_ei_laske_varaajan_toimintatilaa_paalla_olevaksi():
    """eco/electric/performance ovat toimintatiloja, eivät merkki siitä, että vastus lämmittää: yleinen arvio antaa 0 W."""
    for tila in ("eco", "electric", "performance", "heat_pump", "on", "high_demand"):
        assert L.arvioi_teho(tila, 2000, domain="water_heater") == 0.0
    assert L.arvioi_teho("eco", 2000, domain="climate") == 2000     # muut alueet ennallaan
    assert L.arvioi_teho("on", 100, domain="light") == 100


def test_varaajalle_vain_yksi_arviolahde(monkeypatch):
    """Sama water_heater sekä tehot- että varaajat-asetuksissa: vain Varaaja-anturit, ei ArvioituTeho/-Energia-paria."""
    S = _lataa_sensor(monkeypatch)
    tieto = {"nimi": "Varaaja", "teho_w": 1430.0, "h_c": 5.0}
    hass = types.SimpleNamespace(states=types.SimpleNamespace(get=lambda e: None), data={})
    entry = types.SimpleNamespace(entry_id="e1", options={"tehot": {"water_heater.lvv": 1430, "light.a": 9},
                                                           "varaajat": {"water_heater.lvv": tieto}})
    lisatyt = []
    asyncio.run(S.async_setup_entry(hass, entry, lambda e: lisatyt.extend(e)))
    nimet = [type(x).__name__ for x in lisatyt]
    assert nimet.count("VaraajaTeho") == 1 and nimet.count("VaraajaEnergia") == 1
    arviot = [x for x in lisatyt if type(x).__name__ in ("ArvioituTeho", "ArvioituEnergia")]
    assert [getattr(x, "_lahde", None) for x in arviot] == ["light.a", "light.a"]     # varaajalle ei yleistä arviota
