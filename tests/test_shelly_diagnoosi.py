"""🩺 Shelly-laitediagnoosi: vain luku, luokitellut löydökset, ei MAC/IP/SSID/BSSID-tietoa, fail-closed."""
import asyncio
import json
from types import SimpleNamespace as N

import pytest

from test_silta import _lataa, hallinta

SD = _lataa("shellydiagnoosi")
SI = _lataa("shellyip")

MAC, MAC12 = "E4:B3:23:3F:89:60", "e4b3233f8960"
IP, SSID, BSSID = "192.168.7.41", "KotiVerkko", "AA:BB:CC:DD:EE:01"


def _tila(**kw):
    t = {"wifi": {"status": "got ip", "rssi": -50, "sta_ip": IP, "ssid": SSID, "bssid": BSSID}, "cloud": {"connected": True},
         "sys": {"uptime": 86400, "available_updates": {}, "restart_required": False}}
    for k, v in kw.items():
        t[k].update(v) if isinstance(v, dict) else t.__setitem__(k, v)
    return t


KONF = {"cloud": {"enable": True}}


def _koodit(tila, konf=KONF, ed=None):
    return {x["koodi"]: x for x in SD.luokittele(tila, konf, ed)[0]}


def test_hyva_signaali_ok_ja_ei_huomautuksia():
    k = _koodit(_tila())
    assert set(k) == {SD.SIGNAALI_OK} and k[SD.SIGNAALI_OK]["arvo"] == -50


def test_rajat_miinus_67_huomio_ja_miinus_70_heikko_tarkasti():
    assert SD.SIGNAALI_OK in _koodit(_tila(wifi={"rssi": -67}))
    for rssi, taso in ((-68, SD.HUOM), (-70, SD.HUOM), (-71, SD.VIKA)):
        k = _koodit(_tila(wifi={"rssi": rssi}))
        assert k[SD.SIGNAALI_HEIKKO]["taso"] == taso and SD.SIGNAALI_OK not in k, rssi


def test_signaali_puuttuu_tai_epakelpo_ei_ole_ok():
    for r in (None, "x", True, 0, 5):
        k = _koodit(_tila(wifi={"rssi": r}))
        assert SD.SIGNAALI_TUNTEMATON in k and SD.SIGNAALI_OK not in k, r


def test_wifi_ei_yhteytta_on_vika():
    k = _koodit(_tila(wifi={"status": "disconnected"}))
    assert k[SD.WIFI_EI_YHTEYTTA]["taso"] == SD.VIKA and SD.SIGNAALI_OK not in k


def test_pilvi_ei_yhteytta_vain_kun_sallittu():
    assert SD.PILVI_EI_YHTEYTTA in _koodit(_tila(cloud={"connected": False}))
    k = _koodit(_tila(cloud={"connected": False}), {"cloud": {"enable": False}})
    assert SD.PILVI_POIS in k and SD.PILVI_EI_YHTEYTTA not in k
    assert SD.PILVI_EI_YHTEYTTA not in _koodit(_tila(cloud={"connected": False}), {})


def test_paivitys_ja_uudelleenkaynnistys():
    k = _koodit(_tila(sys={"available_updates": {"stable": {"version": "1.4.4"}}, "restart_required": True}))
    assert k[SD.PAIVITYS_SAATAVILLA]["arvo"] == "1.4.4" and SD.UUDELLEENKAYNNISTYS_TARVITAAN in k
    assert SD.PAIVITYS_SAATAVILLA not in _koodit(_tila(sys={"available_updates": {"beta": {"version": "2"}}}))


def test_kaynnistyi_askettain_rajalla():
    assert SD.KAYNNISTYI_ASKETTAIN in _koodit(_tila(sys={"uptime": 599}))
    assert SD.KAYNNISTYI_ASKETTAIN not in _koodit(_tila(sys={"uptime": 600}))
    assert SD.KAYNNISTYI_ASKETTAIN not in _koodit(_tila(sys={"uptime": True}))


def test_tukiasema_vaihtui_vain_kun_edellinen_tiedossa():
    h = SD.bssid_tiiviste(BSSID)
    assert SD.TUKIASEMA_VAIHTUI not in _koodit(_tila(), ed=None)
    assert SD.TUKIASEMA_VAIHTUI not in _koodit(_tila(), ed=h)
    assert SD.TUKIASEMA_VAIHTUI in _koodit(_tila(wifi={"bssid": "AA:BB:CC:DD:EE:02"}), ed=h)
    assert SD.bssid_tiiviste("ei") is None and SD.bssid_tiiviste(None) is None


def test_epakelvot_vastaukset_eivat_kaada():
    for t in (None, {}, [], "x", {"wifi": "x", "cloud": 3, "sys": []}):
        for k in (None, {}, [], {"cloud": 1}):
            SD.luokittele(t, k)


def test_tulos_ei_sisalla_osoitteita():
    loyd, mitattu, uusi = SD.luokittele(_tila(sys={"available_updates": {"stable": {"version": "1.4.4"}}}), KONF, SD.bssid_tiiviste("AA:BB:CC:DD:EE:02"))
    s = json.dumps([loyd, mitattu, uusi])
    for kielletty in (IP, SSID, BSSID, BSSID.lower(), "AA:BB", "aabbccddee"):
        assert kielletty not in s, kielletty


class Rpc:
    initialized = True

    def __init__(self, tila=None, konf=None, virhe=None):
        self.tila, self.konf, self.virhe, self.kutsut = tila if tila is not None else _tila(), konf if konf is not None else KONF, virhe, []

    async def call_rpc(self, metodi, runko=None):
        self.kutsut.append((metodi, runko))
        if self.virhe:
            raise self.virhe
        return self.tila if metodi == "Shelly.GetStatus" else self.konf


def _h(rpc):
    entry = N(unique_id=MAC12, data={"host": IP}, entry_id="e1", runtime_data=N(rpc=N(device=rpc)) if rpc is not None else N(rpc=None))
    ce = N(async_entries=lambda d: [entry], async_update_entry=lambda *a, **k: pytest.fail("ei saa muuttaa"), async_reload=lambda *a: pytest.fail("ei saa ladata"))
    return hallinta.Hallinta(N(config_entries=ce))


def _aja(h, laitteet=None):
    return asyncio.run(h._shelly_diagnoosi({"laitteet": laitteet if laitteet is not None else [{"id": "abc", "mac": MAC}]}))["tulokset"][0]


def test_kasittelija_lukee_vain_status_ja_config():
    rpc = Rpc()
    t = _aja(_h(rpc))
    assert t["tulos"] == "valmis" and rpc.kutsut == [("Shelly.GetStatus", None), ("Shelly.GetConfig", None)]
    assert t["mitattu"]["rssi"] == -50 and t["loydokset"][0]["koodi"] == SD.SIGNAALI_OK


def test_kasittelija_ei_vuoda_osoitteita_tulokseen():
    s = json.dumps(_aja(_h(Rpc(tila=_tila(sys={"available_updates": {"stable": {"version": "1.4.4"}}})))))
    for kielletty in (IP, SSID, BSSID, MAC, MAC12):
        assert kielletty not in s, kielletty


def test_kasittelija_tukiasema_vaihtui_toisella_kutsulla():
    h = _h(Rpc())
    _aja(h)
    h2 = h
    h2.hass.config_entries.async_entries("shelly")[0].runtime_data.rpc.device.tila = _tila(wifi={"bssid": "AA:BB:CC:DD:EE:02"})
    k = {x["koodi"] for x in _aja(h2)["loydokset"]}
    assert SD.TUKIASEMA_VAIHTUI in k


def test_kasittelija_tulosluokat():
    assert _aja(_h(None))["tulos"] == SD.EI_TUETTU
    r = Rpc(); r.initialized = False
    assert _aja(_h(r))["tulos"] == SD.EI_VASTAA
    assert _aja(_h(Rpc(virhe=asyncio.TimeoutError())))["tulos"] == SD.EI_VASTAA
    t = _aja(_h(Rpc(virhe=RuntimeError("osoite 192.168.7.41"))))
    assert t["tulos"] == SD.SYY_EI_SELVINNYT and t["syy"] == "RuntimeError" and IP not in json.dumps(t)
    assert _aja(_h(Rpc()), [{"id": "x", "mac": "000000000000"}])["tulos"] == SI.EI_LOYDY


def test_kasittelija_hylkaa_tyhjan_ja_enintaan_10():
    for syote in (None, [], [{"id": "a"}], "x"):
        with pytest.raises(hallinta.Hylatty):
            asyncio.run(_h(Rpc())._shelly_diagnoosi({"laitteet": syote}))
    laitteet = [{"id": "d%d" % i, "mac": MAC} for i in range(15)]
    assert len(asyncio.run(_h(Rpc())._shelly_diagnoosi({"laitteet": laitteet}))["tulokset"]) == SD.MAKS_LAITTEITA


def test_toiminto_on_rekisteroity_ja_versio_110():
    const = _lataa("const")
    assert "shelly_diagnoosi" in const.HALLINTA_TOIMINNOT and const.HALLINTA_VERSIO >= 110


def test_muisti_kaynnistyksen_syy_ja_eco_vain_kun_annettu():
    def mitattu(sys_tila, konf_sys):
        tila = _tila()
        tila["sys"] = {**(tila.get("sys") or {}), **sys_tila}
        return SD.luokittele(tila, {"sys": konf_sys}, None)[1]

    m = mitattu({"ram_free": 120000, "ram_min_free": 80000, "reset_reason": 3}, {"device": {"eco_mode": True}})
    assert (m["ram_vapaa"], m["ram_min"], m["kaynnistys_syy"], m["eco"]) == (120000, 80000, 3, True)
    m = mitattu({"ram_free": "x", "reset_reason": True}, {"device": {"eco_mode": "on"}})
    assert not {"ram_vapaa", "ram_min", "kaynnistys_syy", "eco"} & set(m)


def test_laitteen_lampo_korkein_kelvollinen():
    tila = _tila()
    tila.update({"switch:0": {"temperature": {"tC": 48.6}}, "switch:1": {"temperature": {"tC": 61.2}}, "temperature:100": {"temperature": {"tC": "x"}}})
    assert SD.luokittele(tila, {}, None)[1]["lampo_c"] == 61
    assert "lampo_c" not in SD.luokittele(_tila(), {}, None)[1]


def test_ylikuumeneminen_vain_kun_laite_kertoo():
    tila = _tila()
    tila["switch:0"] = {"errors": ["overtemp"]}
    assert SD.luokittele(tila, {}, None)[1]["ylikuuma"] is True
    tila["switch:0"] = {"errors": ["overpower"]}
    assert "ylikuuma" not in SD.luokittele(tila, {}, None)[1]


def test_ei_vastaa_kertoo_syyn():
    r = Rpc()
    r.initialized = False
    assert _aja(_h(r)) == {"id": "abc", "tulos": SD.EI_VASTAA, "syy": "yhteys_poikki"}
    assert _aja(_h(Rpc(virhe=asyncio.TimeoutError()))) == {"id": "abc", "tulos": SD.EI_VASTAA, "syy": "vastaus_hidas"}
    assert "syy" not in _aja(_h(Rpc()))


def test_hidas_asetusten_luku_ei_hukkaa_signaalia():
    class Hidas(Rpc):
        async def call_rpc(self, m, p=None):
            if m == "Shelly.GetConfig":
                raise asyncio.TimeoutError
            return await super().call_rpc(m) if p is None else await super().call_rpc(m, p)

    ehja, t = _aja(_h(Rpc())), _aja(_h(Hidas()))
    assert t["tulos"] == "valmis" and t["syy"] == "asetukset_hidas" and t["mitattu"]["rssi"] == ehja["mitattu"]["rssi"]
    assert "eco" not in t["mitattu"] and not any(x["koodi"].startswith("pilvi_") for x in t["loydokset"])
