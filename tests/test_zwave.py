"""Z-Wave (1.31.0, hallinta 20) ilman Home Assistantia: ohjain, flow ja USB-luettelo korvataan testikappaleilla.
Varmistaa asennuksen vaiheet (suositeltu, uusi verkko, Eurooppa), liitoksen tapahtumat, PIN:n ja QR:n tarkistuksen,
ettei PIN jää mihinkään, ja että lisäys/poisto pysähtyy."""
import asyncio
import importlib.util
import pathlib
import re
import sys
import types

import pytest

POLKU = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra"
paketti = sys.modules.setdefault("klevra", types.ModuleType("klevra"))
paketti.__path__ = [str(POLKU)]
spec = importlib.util.spec_from_file_location("klevra.zwave", POLKU / "zwave.py")
Z = importlib.util.module_from_spec(spec)
sys.modules["klevra.zwave"] = Z
spec.loader.exec_module(Z)

QR = "90" + "0" * 50 + "123"
PORTIT = {"/dev/serial/by-id/usb-Zooz_800_Z-Wave_Stick-if00": "800 Z-Wave Stick - Zooz",
          "/dev/serial/by-id/usb-ITead_Sonoff_Zigbee-if00": "Sonoff Zigbee 3.0",
          "/dev/serial/by-id/usb-1a86_USB_Serial-if00": "USB Serial"}


class _Strategia:
    DEFAULT = "oletus"
    SECURITY_S2 = "s2"


class _Solmu:
    def __init__(self, nid, ready=False):
        self.node_id, self.ready, self.kuuntelijat = nid, ready, {}

    def on(self, nimi, cb):
        self.kuuntelijat[nimi] = cb
        return lambda: self.kuuntelijat.pop(nimi, None)


class _Ohjain:
    def __init__(self, tila=0):
        self.inclusion_state = tila
        self.nodes = {1: object()}
        self.home_id = 3735928559
        self.kuuntelijat = {}
        self.loki = []

    def on(self, nimi, cb):
        self.kuuntelijat[nimi] = cb
        return lambda: self.kuuntelijat.pop(nimi, None)

    def laukaise(self, nimi, ev=None):
        self.kuuntelijat[nimi](ev or {})

    async def async_begin_inclusion(self, strategia, provisioning=None):
        self.loki.append(("lisays", strategia, provisioning))
        return True

    async def async_begin_exclusion(self):
        self.loki.append(("poisto",))
        return True

    async def async_stop_inclusion(self):
        self.loki.append(("lisays_seis",))
        return True

    async def async_stop_exclusion(self):
        self.loki.append(("poisto_seis",))
        return True

    async def async_grant_security_classes(self, pyynto):
        self.loki.append(("myonna", pyynto))

    async def async_validate_dsk_and_enter_pin(self, p):
        self.loki.append(("pin", p))


class _Flow:
    """Toistaa HA:n Z-Wave JS -lisäyksen «suositeltu» vaiheet ja kirjaa jokaisen syötteen."""

    def __init__(self, vaiheet):
        self.vaiheet, self.syotteet, self.keskeytetyt = list(vaiheet), [], []

    async def async_init(self, domain, context=None):
        self.syotteet.append(("init", domain, context))
        return self.vaiheet.pop(0)

    async def async_configure(self, fid, syote=None):
        self.syotteet.append((fid, syote))
        return self.vaiheet.pop(0)

    def async_abort(self, fid):
        self.keskeytetyt.append(fid)


class _Kentta:
    def __init__(self, nimi):
        self.schema = nimi


def _lomake(vaihe, *kentat):
    return {"type": "form", "step_id": vaihe, "flow_id": "f1",
            "data_schema": types.SimpleNamespace(schema={_Kentta(k): None for k in kentat})}


class _Hass:
    def __init__(self, merkinta=None, supervisor=True, ohjain=None):
        self.data = {}
        self.config = types.SimpleNamespace(components={"hassio"} if supervisor else set())
        self.merkinnat = [merkinta] if merkinta else []
        self.flow = None
        self.config_entries = types.SimpleNamespace(async_entries=lambda d: self.merkinnat if d == "zwave_js" else [],
                                                    flow=None)
        self.ajastetut = []
        self.loop = types.SimpleNamespace(call_later=self._ajasta)
        self.tehtavat = []
        if ohjain is not None:
            client = types.SimpleNamespace(driver=types.SimpleNamespace(controller=ohjain))
            self.merkinnat = [types.SimpleNamespace(entry_id="e1", state="loaded",
                                                    runtime_data=types.SimpleNamespace(client=client))]

    def _ajasta(self, s, f):
        self.ajastetut.append((s, f))
        return types.SimpleNamespace(cancel=lambda: None)

    def async_create_task(self, coro):
        t = asyncio.get_event_loop().create_task(coro)
        self.tehtavat.append(t)
        return t


@pytest.fixture(autouse=True)
def _korvaa(monkeypatch):
    async def portit(hass):
        return dict(PORTIT)

    async def info():
        return types.SimpleNamespace(state="not_installed")

    monkeypatch.setattr(Z, "_usb_portit", portit)
    monkeypatch.setattr(Z, "_strategia", lambda n: getattr(_Strategia, n))
    monkeypatch.setattr(Z, "_sovellushallinta", lambda hass: types.SimpleNamespace(async_get_addon_info=info))
    monkeypatch.setattr(Z, "_laite_solmulle", lambda hass, home, solmu: "laite-%s" % solmu)


def _aja(c):
    return asyncio.run(c)


# ── Tarkistukset ──

def test_pin_ja_qr_tarkistus():
    assert Z.kelpo_pin("12345") == "12345" and Z.kelpo_pin(" 12345 ") == "12345"
    for huono in ("1234", "123456", "1234a", "", None, "12 345"):
        assert Z.kelpo_pin(huono) is None
    assert Z.kelpo_qr(QR) == QR and Z.kelpo_qr(QR[:30] + " " + QR[30:]) == QR
    for huono in ("91" + "0" * 50, "90" + "0" * 10, "90" + "0" * 49 + "x", "", None):
        assert Z.kelpo_qr(huono) is None


# ── Tila ──

def test_tila_tikut_ilman_zigbeeta_ja_todennakoisin_ensin():
    t = _aja(Z.tila(_Hass(), zha_polut=["/dev/serial/by-id/usb-ITead_Sonoff_Zigbee-if00"]))
    polut = [x["polku"] for x in t["tikut"]]
    assert polut[0].endswith("Zooz_800_Z-Wave_Stick-if00") and t["tikut"][0]["todennakoinen"] is True
    assert not any("Zigbee" in p for p in polut)
    assert t["kaytossa"] is False and t["ohjain"] is None and t["sovellus"] == "not_installed"


def test_tila_ohjaimen_kanssa():
    t = _aja(Z.tila(_Hass(ohjain=_Ohjain())))
    assert t["kaytossa"] and t["valmis"] and t["ohjain"]["solmuja"] == 1


def test_tila_hidas_vaihe_aikakatkaistaan_ja_kesto_kerrotaan(monkeypatch):
    """⏱ 1.91.2 (Home 1 18.12.2026: zwave_tila 31–33 s): jumittava lisätietovaihe (esim. Supervisorin sovellustieto) ei pidä
    tilaa; se katkaistaan VAIHE_AIKARAJA_S:n jälkeen, jää tyhjäksi ja sen kesto näkyy kentässä vaiheet_ms."""
    import time as _t

    async def jumittaa(*_a):
        await asyncio.sleep(30)
    monkeypatch.setattr(Z, "VAIHE_AIKARAJA_S", 0.05)
    monkeypatch.setattr(Z, "_sovellushallinta", lambda hass: types.SimpleNamespace(async_get_addon_info=jumittaa))
    monkeypatch.setattr(Z, "_usb_portit", jumittaa)
    alku = _t.monotonic()
    t = _aja(Z.tila(_Hass(ohjain=_Ohjain())))
    assert _t.monotonic() - alku < 1.0
    assert t["sovellus"] == "tuntematon" and t["tikut"] == [] and t["valmis"] and t["ohjain"]["solmuja"] == 1
    assert {"sovellus", "usb", "ohjain", "varmuuskopiot"} <= set(t["vaiheet_ms"]) and t["vaiheet_ms"]["usb"] >= 40


# ── Asennus ──

VAIHEET_OK = [
    {"type": "menu", "step_id": "installation_type", "flow_id": "f1", "menu_options": ["intent_recommended", "intent_custom"]},
    {"type": "progress", "step_id": "install_addon", "flow_id": "f1"},
    {"type": "progress_done", "flow_id": "f1"},
    _lomake("configure_addon_user", "usb_path", "socket_path"),
    _lomake("rf_region", "rf_region"),
    {"type": "progress", "step_id": "start_addon", "flow_id": "f1"},
    {"type": "progress_done", "flow_id": "f1"},
    {"type": "create_entry", "flow_id": "f1"},
]


def _asenna(hass, vaiheet, polku):
    async def aja():
        hass.config_entries.flow = _Flow(vaiheet)
        Z.ODOTUS_S = 0
        Z.VERKKO_AIKA_S = 0
        tulos = await Z.asenna(hass, polku)
        if hass.tehtavat:
            await asyncio.gather(*hass.tehtavat)
        return tulos, hass.config_entries.flow
    return _aja(aja())


def test_asennus_suositeltu_uusi_verkko_eurooppa():
    hass = _Hass()
    polku = "/dev/serial/by-id/usb-Zooz_800_Z-Wave_Stick-if00"
    tulos, flow = _asenna(hass, list(VAIHEET_OK), polku)
    assert tulos == {"tila": "aloitettu", "polku": polku}
    syotteet = [s[1] for s in flow.syotteet[1:]]
    assert {"next_step_id": "intent_recommended"} in syotteet
    assert {"usb_path": polku} in syotteet and {"rf_region": "Europe"} in syotteet
    assert Z.tila_olio(hass).asennus["vaihe"] == "valmis"


def test_asennus_vain_luettelon_tikulla():
    with pytest.raises(Z.ZwaveVirhe, match="zwave_tikkua_ei_loydy"):
        _asenna(_Hass(), list(VAIHEET_OK), "/dev/ttyACM9")
    with pytest.raises(Z.ZwaveVirhe, match="ei_supervisoria"):
        _asenna(_Hass(supervisor=False), list(VAIHEET_OK), list(PORTIT)[0])


def test_asennus_keskeytys_ja_tuntematon_vaihe_kerrotaan():
    hass = _Hass()
    _asenna(hass, [{"type": "abort", "reason": "addon_install_failed"}], list(PORTIT)[0])
    assert Z.tila_olio(hass).asennus["virhe"] == "zwave_addon_install_failed"
    hass = _Hass()
    _t, flow = _asenna(hass, [_lomake("configure_security_keys", "s0_legacy_key")], list(PORTIT)[0])
    assert Z.tila_olio(hass).asennus == {**Z.tila_olio(hass).asennus, "vaihe": "epaonnistui",
                                         "virhe": "zwave_tuntematon_vaihe"}
    assert flow.keskeytetyt == ["f1"]


def test_asennus_ei_toista_kertaa_kun_verkko_on():
    hass = _Hass(ohjain=_Ohjain())
    tulos, _f = _asenna(hass, [], list(PORTIT)[0])
    assert tulos == {"tila": "valmiina"}


# ── Liitos ──

def _liitos_kulku(ohjain, *, qr=None, tapa="lisaa"):
    hass = _Hass(ohjain=ohjain)

    async def aja():
        t = await Z.liitos(hass, tapa, qr)
        return t
    return hass, _aja(aja())


def test_lisays_s2_pin_eika_pin_jaa_mihinkaan():
    c = _Ohjain()
    hass, t = _liitos_kulku(c)
    assert t["kaynnissa"] and c.loki[0] == ("lisays", "oletus", None)
    assert hass.ajastetut and hass.ajastetut[0][0] == Z.LIITOS_AIKA_S
    zt = Z.tila_olio(hass)
    assert zt.liitos["vaihe"] == "odottaa"
    c.laukaise("node found", {"node": {"nodeId": 7}})
    assert zt.liitos["vaihe"] == "loytyi" and zt.liitos["solmu"] == 7

    async def myonna():
        c.laukaise("grant security classes", {"requested_grant": "pyynto"})
        await asyncio.gather(*hass.tehtavat)
    _aja(myonna())
    assert ("myonna", "pyynto") in c.loki
    c.laukaise("validate dsk and enter pin", {"dsk": "xxxxx-12345-23456"})
    assert zt.julkinen()["liitos"]["dsk"] == "xxxxx-12345-23456"
    with pytest.raises(Z.ZwaveVirhe, match="zwave_pin_ei_kelpaa"):
        _aja(Z.pin(hass, "1234"))
    assert _aja(Z.pin(hass, "54321")) == {"vastaanotettu": True}
    assert ("pin", "54321") in c.loki
    assert "54321" not in repr(zt.julkinen()) and "54321" not in repr(zt.__dict__)
    with pytest.raises(Z.ZwaveVirhe, match="zwave_pin_ei_odoteta"):
        _aja(Z.pin(hass, "54321"))
    solmu = _Solmu(7)
    c.laukaise("node added", {"node": solmu, "result": {"lowSecurity": False}})
    assert zt.liitos["vaihe"] == "haastattelu" and zt.liitos["turvallinen"] is True
    assert "dsk" not in zt.julkinen()["liitos"]
    solmu.kuuntelijat["interview completed"]({})
    assert zt.liitos["vaihe"] == "valmis"
    assert _aja(Z.tila(hass))["liitos"]["laite_id"] == "laite-7"


def test_matala_turvataso_kerrotaan():
    c = _Ohjain()
    hass, _t = _liitos_kulku(c)
    c.laukaise("node added", {"node": _Solmu(9, ready=True), "result": {"lowSecurity": True}})
    zt = Z.tila_olio(hass)
    assert zt.liitos["turvallinen"] is False and zt.liitos["vaihe"] == "valmis"


def test_qr_s2_ilman_pinia_ja_vain_lisayksessa():
    c = _Ohjain()
    _liitos_kulku(c, qr=QR)
    assert c.loki[0] == ("lisays", "s2", QR)
    for qr, tapa in (("90123", "lisaa"), (QR, "poista")):
        with pytest.raises(Z.ZwaveVirhe, match="zwave_qr_ei_kelpaa"):
            _liitos_kulku(_Ohjain(), qr=qr, tapa=tapa)


def test_kiireinen_ohjain_hylataan_smart_start_kelpaa():
    for tila in (1, 2, 3):
        with pytest.raises(Z.ZwaveVirhe, match="zwave_kiireinen"):
            _liitos_kulku(_Ohjain(tila))
    _hass, t = _liitos_kulku(_Ohjain(4))
    assert t["kaynnissa"]


def test_ilman_z_wavea_ei_liitosta():
    with pytest.raises(Z.ZwaveVirhe, match="zwave_ei_kaytossa"):
        _aja(Z.liitos(_Hass(), "lisaa"))
    with pytest.raises(Z.ZwaveVirhe, match="zwave_tapa_ei_kelpaa"):
        _liitos_kulku(_Ohjain(), tapa="kaikki")


def test_poisto_ja_lopetus():
    c = _Ohjain()
    hass, _t = _liitos_kulku(c, tapa="poista")
    assert c.loki == [("poisto",)]
    assert set(c.kuuntelijat) == {"exclusion started", "exclusion failed", "exclusion stopped", "node removed"}
    c.laukaise("node removed", {"node": _Solmu(5)})
    assert Z.tila_olio(hass).liitos["vaihe"] == "poistettu"

    c2 = _Ohjain()
    hass2, _t = _liitos_kulku(c2, tapa="poista")
    assert _aja(Z.lopeta(hass2)) == {"lopetettu": True}
    assert ("poisto_seis",) in c2.loki and c2.kuuntelijat == {}
    assert Z.tila_olio(hass2).liitos["vaihe"] == "pysaytetty"


def test_aikaraja_pysayttaa_lisayksen():
    c = _Ohjain()
    hass, _t = _liitos_kulku(c)
    _aja(Z._aikaraja(hass, Z.tila_olio(hass), c))
    assert ("lisays_seis",) in c.loki and Z.tila_olio(hass).liitos["vaihe"] == "aikaraja" and c.kuuntelijat == {}


def test_aikaraja_ei_koske_valmiiseen():
    c = _Ohjain()
    hass, _t = _liitos_kulku(c)
    c.laukaise("node added", {"node": _Solmu(3, ready=True), "result": {}})
    _aja(Z._aikaraja(hass, Z.tila_olio(hass), c))
    assert ("lisays_seis",) not in c.loki and Z.tila_olio(hass).liitos["vaihe"] == "valmis"


def test_epaonnistuminen_kerrotaan():
    c = _Ohjain()
    hass, _t = _liitos_kulku(c)
    c.laukaise("inclusion failed")
    assert Z.tila_olio(hass).liitos["virhe"] == "zwave_liitos_epaonnistui"


def test_toiminnot_listalla():
    src = (POLKU / "const.py").read_text()
    for n in ("zwave_tila", "zwave_asenna", "zwave_liitos", "zwave_pin", "zwave_lopeta"):
        assert '"%s"' % n in src
        assert "async def _%s(" % n in (POLKU / "hallinta.py").read_text()
    assert re.search(r"HALLINTA_VERSIO = (2[1-9]|[3-9]\d|[1-9]\d\d)", src)  # Z-Wave 20+, verkkoradio 21+
    h = (POLKU / "hallinta.py").read_text()
    assert 'return {"zwave": await getattr(zwave, nimi)(self.hass, *args)}' in h


# ── 1.32.0: verkkoradio ──

def test_verkkoradio_vain_kotiverkosta():
    assert Z.verkkoradio("tcp://192.168.32.50:6638") == "tcp://192.168.32.50:6638"
    assert Z.verkkoradio(" tcp://slzb-mrw10u.local:7638 ") == "tcp://slzb-mrw10u.local:7638"
    for huono in ("tcp://8.8.8.8:6638", "tcp://127.0.0.1:6638", "tcp://0.0.0.0:6638", "tcp://192.168.1.2:70000",
                  "tcp://192.168.1.2", "http://192.168.1.2:80", "tcp://esimerkki.fi:6638", "/dev/ttyUSB0", "", None):
        assert Z.verkkoradio(huono) is None, huono


def test_verkkoradion_asennus_socket_kenttaan(monkeypatch):
    async def auki(host, portti, aika=3.0):
        return (host, portti) == ("192.168.32.50", 6638)
    monkeypatch.setattr(Z, "_portti_auki", auki)
    hass = _Hass()
    tulos, flow = _asenna(hass, list(VAIHEET_OK), "tcp://192.168.32.50:6638")
    assert tulos["polku"] == "tcp://192.168.32.50:6638"
    syotteet = [x[1] for x in flow.syotteet[1:]]
    assert {"socket_path": "tcp://192.168.32.50:6638"} in syotteet and not any("usb_path" in (x or {}) for x in syotteet)
    assert Z.tila_olio(hass).asennus["vaihe"] == "valmis"
    with pytest.raises(Z.ZwaveVirhe, match="zwave_verkkoradio_ei_vastaa"):
        _asenna(_Hass(), list(VAIHEET_OK), "tcp://192.168.32.51:6638")
    with pytest.raises(Z.ZwaveVirhe, match="zwave_verkkoradio_ei_kelpaa"):
        _asenna(_Hass(), list(VAIHEET_OK), "tcp://8.8.8.8:6638")


# ── #377: alue, ohjaimen tila, vieras/jumiutunut liitos ja tuplapyyntö (Niko 16.12.2026, SLZB-MRW10U) ──

def test_tila_kertoo_alueen_ja_ohjaimen_tilan():
    c = _Ohjain()
    c.rf_region, c.status, c.firmware_version, c.sdk_version = 0, 0, "7.21", "7.21.3"
    o = _aja(Z.tila(_Hass(ohjain=c)))["ohjain"]
    assert o["alue"] == "Europe" and o["alue_ok"] is True and o["alue_koodi"] == 0
    assert o["tila"] == "valmis" and o["firmware"] == "7.21" and o["sdk"] == "7.21.3"
    c.rf_region, c.status = 1, 1
    o = _aja(Z.tila(_Hass(ohjain=c)))["ohjain"]
    assert o["alue"] == "USA" and o["alue_ok"] is False and o["tila"] == "ei_vastaa"
    c.rf_region = 255
    assert _aja(Z.tila(_Hass(ohjain=c)))["ohjain"]["alue_ok"] is True


def test_alue_kysytaan_ohjaimelta_kun_sita_ei_ole_tilassa():
    c = _Ohjain()

    async def kysy():
        return 11
    c.async_get_rf_region = kysy
    o = _aja(Z.tila(_Hass(ohjain=c)))["ohjain"]
    assert o["alue"] == "Europe (Long Range)" and o["alue_ok"] is True


def test_tila_ilman_aluetietoa_ei_kaadu():
    o = _aja(Z.tila(_Hass(ohjain=_Ohjain())))["ohjain"]
    assert "alue" not in o and "tila" not in o and o["solmuja"] == 1


def test_lopeta_pysayttaa_vieraan_tai_jumiutuneen_liitoksen():
    for tila, odotettu in ((1, [("lisays_seis",)]), (2, [("poisto_seis",)]), (3, [("lisays_seis",), ("poisto_seis",)])):
        c = _Ohjain(tila)
        assert _aja(Z.lopeta(_Hass(ohjain=c))) == {"lopetettu": True, "vieras": True}
        assert c.loki == odotettu
    for tila in (0, 4):
        c = _Ohjain(tila)
        assert _aja(Z.lopeta(_Hass(ohjain=c))) == {"lopetettu": False} and c.loki == []


def test_tuplapyynto_palauttaa_kaynnissa_olevan_liitoksen():
    c = _Ohjain()
    hass, t = _liitos_kulku(c)
    c.inclusion_state = 1          # ohjain on nyt lisäystilassa (oma lisäys)
    toinen = _aja(Z.liitos(hass, "lisaa"))
    assert toinen["kaynnissa"] and toinen["jo_kaynnissa"] and 0 < toinen["auki_s"] <= Z.LIITOS_AIKA_S
    assert [x for x in c.loki if x[0] == "lisays"].__len__() == 1
    with pytest.raises(Z.ZwaveVirhe, match="zwave_kiireinen"):
        _aja(Z.liitos(hass, "poista"))       # eri tapa kesken: kiireinen kuten ennen
