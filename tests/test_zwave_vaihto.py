"""Z-Wave-radion vaihto ja asennuksen eteneminen ilman Home Assistantia. [Niko 16.12.2026: «Lisäätkö myös
Z-Wave-osioon Zigbee-siirrossa opitut asiat»]

`_HaVaihto` toistaa Home Assistantin Z-Wave JS -kulun `reconfigure` → `intent_migrate` vaiheet sellaisina kuin ne ovat
lähdekoodissa (homeassistant/components/zwave_js/config_flow.py: async_step_reconfigure, intent_migrate, backup_nvm,
instruct_unplug, choose_serial_port, start_addon, finish_addon_setup_migrate, restore_nvm, restore_failed,
migration_done). Testi tarkistaa, että Klevra valitsee oikeat vaihtoehdot, vie uuden radion oikeaan kenttään, kertoo
jokaisen epäonnistumisen syykoodilla eikä jätä kulkua kesken hiljaa.
"""
import asyncio
import importlib.util
import pathlib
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

VANHA = "tcp://192.168.32.148:6638"
UUSI = "tcp://slzb-mrw10u.local:6638"
TIKKU = "/dev/serial/by-id/usb-Zooz_800_Z-Wave_Stick-if00"
PORTIT = {TIKKU: "800 Z-Wave Stick - Zooz"}
VARMUUSKOPIO = "/config/zwavejs_nvm_backup_2026-12-16_15-40-00.bin"


class _Kentta:
    def __init__(self, nimi):
        self.schema = nimi


def _lomake(vaihe, *kentat, **muuta):
    return {"type": "form", "step_id": vaihe, "flow_id": "v1",
            "data_schema": types.SimpleNamespace(schema={_Kentta(k): None for k in kentat}), **muuta}


class _HaVaihto:
    """HA:n reconfigure-kulku tilakoneena. Vikatilat: vanha ei ladattu, matala SDK, varmuuskopio, käynnistys,
    palautus (kertoja), tai kulku jää progress-tilaan."""

    def __init__(self, ladattu=True, sdk_ok=True, varmuuskopio_ok=True, kaynnistys_ok=True, palautus_virheet=0,
                 alue_kysytaan=False, jumittuu=False):
        self.ladattu, self.sdk_ok, self.varmuuskopio_ok = ladattu, sdk_ok, varmuuskopio_ok
        self.kaynnistys_ok, self.palautus_virheet = kaynnistys_ok, palautus_virheet
        self.alue_kysytaan, self.jumittuu = alue_kysytaan, jumittuu
        self.syotteet, self.keskeytetyt, self.vaihe = [], [], None
        self.merkinta_paivitetty = None

    def _abort(self, syy):
        self.vaihe = None
        return {"type": "abort", "reason": syy, "flow_id": "v1"}

    def _progress(self, vaihe):
        self.vaihe = vaihe
        return {"type": "progress", "step_id": vaihe, "flow_id": "v1", "progress_action": vaihe}

    def _done(self, seuraava):
        self.vaihe = ("done", seuraava)
        return {"type": "progress_done", "flow_id": "v1", "step_id": None}

    async def async_init(self, domain, context=None):
        self.syotteet.append(("init", domain, dict(context or {})))
        assert domain == "zwave_js" and context["source"] == "reconfigure" and context["entry_id"] == "e1"
        self.vaihe = "reconfigure"
        return {"type": "menu", "step_id": "reconfigure", "flow_id": "v1",
                "menu_options": ["intent_reconfigure", "intent_migrate"]}

    async def async_configure(self, fid, syote=None):
        self.syotteet.append((self.vaihe if not isinstance(self.vaihe, tuple) else self.vaihe[0], syote))
        v = self.vaihe
        if v == "reconfigure":
            assert syote == {"next_step_id": "intent_migrate"}
            if not self.ladattu:
                return self._abort("config_entry_not_loaded")
            if not self.sdk_ok:
                return self._abort("migration_low_sdk_version")
            return self._progress("backup_nvm")
        if v == "backup_nvm":
            if self.jumittuu:
                return self._progress("backup_nvm")
            return self._done("instruct_unplug" if self.varmuuskopio_ok else "backup_failed")
        if isinstance(v, tuple):
            seuraava = v[1]
            if seuraava == "backup_failed":
                return self._abort("backup_failed")
            if seuraava == "instruct_unplug":
                self.vaihe = "instruct_unplug"
                return _lomake("instruct_unplug", description_placeholders={"file_path": VARMUUSKOPIO})
            if seuraava == "start_failed":
                return self._abort("addon_start_failed")
            if seuraava == "finish_addon_setup":
                # finish_addon_setup → finish_addon_setup_migrate päivittää merkinnän ja aloittaa palautuksen.
                return self._progress("restore_nvm")
            if seuraava == "restore_failed":
                self.vaihe = "restore_failed"
                return _lomake("restore_failed")
            if seuraava == "migration_done":
                return self._abort("migration_successful")
        if v == "instruct_unplug":
            assert syote == {}
            self.vaihe = "choose_serial_port"
            return _lomake("choose_serial_port", "usb_path", "socket_path")
        if v == "choose_serial_port":
            assert set(syote) <= {"usb_path", "socket_path"} and len(syote) == 1
            self.merkinta_paivitetty = syote
            if self.alue_kysytaan:
                self.vaihe = "rf_region"
                return _lomake("rf_region", "rf_region")
            return self._progress("start_addon")
        if v == "rf_region":
            assert syote == {"rf_region": "Europe"}
            return self._progress("start_addon")
        if v == "start_addon":
            return self._done("finish_addon_setup" if self.kaynnistys_ok else "start_failed")
        if v == "restore_nvm":
            if self.palautus_virheet > 0:
                self.palautus_virheet -= 1
                return self._done("restore_failed")
            return self._done("migration_done")
        if v == "restore_failed":
            assert syote == {}
            return self._progress("restore_nvm")
        raise AssertionError("tuntematon tila %r" % (v,))

    def async_abort(self, fid):
        self.keskeytetyt.append(fid)


class _Hass:
    def __init__(self, flow, polku=VANHA, ohjain=True, supervisor=True):
        self.data = {}
        self.config = types.SimpleNamespace(components={"hassio"} if supervisor else set())
        client = types.SimpleNamespace(driver=types.SimpleNamespace(controller=types.SimpleNamespace(
            nodes={1: object()}, inclusion_state=0, home_id=1)) if ohjain else None)
        kentta = "socket_path" if polku.startswith("tcp://") else "usb_path"
        self.merkinta = types.SimpleNamespace(entry_id="e1", state="loaded", data={kentta: polku},
                                              runtime_data=types.SimpleNamespace(client=client))
        self.config_entries = types.SimpleNamespace(
            async_entries=lambda d: [self.merkinta] if d == "zwave_js" else [], flow=flow)
        self.tehtavat = []

    def async_create_task(self, coro):
        t = asyncio.get_event_loop().create_task(coro)
        self.tehtavat.append(t)
        return t


@pytest.fixture(autouse=True)
def _korvaa(monkeypatch):
    async def portit(hass):
        return dict(PORTIT)

    async def auki(host, portti, aika=3.0):
        return True

    monkeypatch.setattr(Z, "_usb_portit", portit)
    monkeypatch.setattr(Z, "_portti_auki", auki)
    monkeypatch.setattr(Z, "ODOTUS_S", 0)


def _vaihda(hass, polku=UUSI):
    async def aja():
        tulos = await Z.vaihda_radio(hass, polku)
        if hass.tehtavat:
            await asyncio.gather(*hass.tehtavat)
        return tulos
    return asyncio.run(aja())


def _vaihto(hass):
    return Z.tila_olio(hass).vaihto


# ── Onnistuva vaihto ──

def test_vaihto_verkkoradiolle_ha_n_vaiheet_ja_varmuuskopion_nimi():
    flow = _HaVaihto()
    hass = _Hass(flow)
    t = _vaihda(hass)
    assert t == {"tila": "aloitettu", "polku": UUSI, "vanha": VANHA}
    v = _vaihto(hass)
    assert v["vaihe"] == "valmis" and v["nro"] == 5 and v["virhe"] is None
    assert v["varmuuskopio"] == "zwavejs_nvm_backup_2026-12-16_15-40-00.bin"
    assert v["paivitetty"] >= v["alkoi"]
    vaiheet = [s[0] for s in flow.syotteet]
    assert vaiheet == ["init", "reconfigure", "backup_nvm", "done", "instruct_unplug", "choose_serial_port",
                       "start_addon", "done", "restore_nvm", "done"]
    assert flow.merkinta_paivitetty == {"socket_path": UUSI} and flow.keskeytetyt == []


def test_vaihto_usb_tikulle_ja_alue_kysytaan():
    flow = _HaVaihto(alue_kysytaan=True)
    hass = _Hass(flow)
    _vaihda(hass, TIKKU)
    assert flow.merkinta_paivitetty == {"usb_path": TIKKU} and _vaihto(hass)["vaihe"] == "valmis"


def test_vaihto_etenee_vaiheluettelossa():
    """Jokainen HA:n vaihe kuuluu vaiheluetteloon (1 varmuuskopio … 5 valmis), ja kohta ei koskaan palaa taaksepäin."""
    nahty = []

    class _Seuraava(_HaVaihto):
        async def async_configure(self, fid, syote=None):
            nahty.append(Z.tila_olio(hass).vaihto["nro"])
            return await super().async_configure(fid, syote)

    flow = _Seuraava(palautus_virheet=1)
    hass = _Hass(flow)
    _vaihda(hass)
    nahty.append(_vaihto(hass)["nro"])
    assert nahty == sorted(nahty) and nahty[0] == 1 and nahty[-1] == 5 and {2, 3, 4} <= set(nahty)


def test_palautus_kokeillaan_kerran_uudelleen():
    flow = _HaVaihto(palautus_virheet=1)
    hass = _Hass(flow)
    _vaihda(hass)
    assert _vaihto(hass)["vaihe"] == "valmis"
    assert [s for s in flow.syotteet if s[0] == "restore_failed"] == [("restore_failed", {})]


# ── Epäonnistumiset: aina syykoodi, kulku ei jää auki ──

@pytest.mark.parametrize("vika, syy", [
    ({"varmuuskopio_ok": False}, "zwave_varmuuskopio_epaonnistui"),
    ({"kaynnistys_ok": False}, "zwave_uusi_ei_kaynnisty"),
    ({"palautus_virheet": 2}, "zwave_palautus_epaonnistui"),
    ({"sdk_ok": False}, "zwave_vanha_liian_vanha"),
    ({"ladattu": False}, "zwave_vanha_ei_vastaa"),
])
def test_vika_kerrotaan_syykoodilla(vika, syy):
    flow = _HaVaihto(**vika)
    hass = _Hass(flow)
    _vaihda(hass)
    v = _vaihto(hass)
    assert v["vaihe"] == "epaonnistui" and v["virhe"] == syy
    if syy == "zwave_palautus_epaonnistui":
        # Palautus epäonnistui lomakkeeseen: kulku keskeytetään, jotta HA siivoaa sen.
        assert flow.keskeytetyt == ["v1"]
        assert v["varmuuskopio"].startswith("zwavejs_nvm_backup_")


def test_jumittunut_varmuuskopio_aikakatkaistaan(monkeypatch):
    monkeypatch.setattr(Z, "VAIHTO_AIKA_S", 0.05)
    flow = _HaVaihto(jumittuu=True)
    hass = _Hass(flow)
    _vaihda(hass)
    assert _vaihto(hass)["virhe"] == "zwave_vaihto_aikakatkaisu" and flow.keskeytetyt == ["v1"]


def test_vanha_ei_vastaa_kerrotaan_heti_ilman_kulkua():
    flow = _HaVaihto()
    hass = _Hass(flow, ohjain=False)
    with pytest.raises(Z.ZwaveVirhe, match="zwave_vanha_ei_vastaa"):
        _vaihda(hass)
    assert flow.syotteet == [] and _vaihto(hass) is None


def test_sama_radio_ja_tuntematon_tikku_hylataan():
    for polku, syy in ((VANHA, "zwave_sama_radio"), ("/dev/ttyUSB9", "zwave_tikkua_ei_loydy"),
                       ("tcp://8.8.8.8:6638", "zwave_verkkoradio_ei_kelpaa")):
        flow = _HaVaihto()
        with pytest.raises(Z.ZwaveVirhe, match=syy):
            _vaihda(_Hass(flow), polku)
        assert flow.syotteet == []


def test_ei_kahta_vaihtoa_eikä_vaihtoa_liitoksen_aikana():
    async def aja():
        flow = _HaVaihto(jumittuu=True)
        hass = _Hass(flow)
        Z.VAIHTO_AIKA_S, vanha_aika = 0.05, Z.VAIHTO_AIKA_S
        try:
            await Z.vaihda_radio(hass, UUSI)
            assert await Z.vaihda_radio(hass, UUSI) == {"tila": "kaynnissa"}
            await asyncio.gather(*hass.tehtavat)
        finally:
            Z.VAIHTO_AIKA_S = vanha_aika
        hass2 = _Hass(_HaVaihto())
        Z.tila_olio(hass2).liitos = {"vaihe": "odottaa"}
        with pytest.raises(Z.ZwaveVirhe, match="zwave_kiireinen"):
            await Z.vaihda_radio(hass2, UUSI)
    asyncio.run(aja())


# ── Tila: käytössä oleva polku ja vaihto ──

def test_tila_kertoo_kaytossa_olevan_polun_ja_vaihdon(monkeypatch):
    async def ei(*_a, **_k):
        return {}

    monkeypatch.setattr(Z, "_laite_solmulle", lambda *a: None)
    hass = _Hass(_HaVaihto())
    hass.config.path = lambda *a: "/config"
    t = asyncio.run(Z.tila(hass))
    assert t["polku"] == VANHA and t["vaihto"] is None and t["varmuuskopiot"] == []
    assert Z.kaytossa_polku(types.SimpleNamespace(data={"usb_path": TIKKU})) == TIKKU
    assert Z.kaytossa_polku(types.SimpleNamespace(data={})) is None


# ── Asennuksen eteneminen: vaiheluettelo ja verkon valmistuminen ──

def test_asennus_vaiheluettelo_ja_verkko_odottaa_ohjainta(monkeypatch):
    """create_entry ei vielä tarkoita valmista verkkoa: vaihe «verkko» (kohta 4) kestää, kunnes ohjain vastaa."""
    nahty = []
    kierros = {"n": 0}

    def ohjain(hass):
        kierros["n"] += 1
        if kierros["n"] < 3:
            raise Z.ZwaveVirhe("zwave_ei_valmis")
        return object()

    class _Asennus:
        def __init__(self, vaiheet):
            self.vaiheet = list(vaiheet)

        async def async_init(self, domain, context=None):
            return self.vaiheet.pop(0)

        async def async_configure(self, fid, syote=None):
            nahty.append(Z.tila_olio(hass).asennus["nro"])
            return self.vaiheet.pop(0)

        def async_abort(self, fid):
            pass

    monkeypatch.setattr(Z, "_ohjain", ohjain)
    vaiheet = [
        {"type": "menu", "step_id": "installation_type", "flow_id": "f1", "menu_options": ["intent_recommended"]},
        {"type": "progress", "step_id": "install_addon", "flow_id": "f1"},
        {"type": "progress_done", "flow_id": "f1"},
        _lomake("configure_addon_user", "usb_path", "socket_path"),
        _lomake("network_type", "network_type"),
        {"type": "progress", "step_id": "start_addon", "flow_id": "f1"},
        {"type": "progress_done", "flow_id": "f1"},
        {"type": "create_entry", "flow_id": "f1"},
    ]
    hass = _Hass(_Asennus(vaiheet))
    hass.merkinta = None
    hass.config_entries.async_entries = lambda d: []

    async def aja():
        await Z.asenna(hass, UUSI)
        await asyncio.gather(*hass.tehtavat)
    asyncio.run(aja())
    a = Z.tila_olio(hass).asennus
    assert a["vaihe"] == "valmis" and a["nro"] == 5 and "huomio" not in a and kierros["n"] == 3
    assert nahty == sorted(nahty) and nahty[0] == 2 and 3 in nahty


def test_asennus_verkko_ei_valmistu_kerrotaan(monkeypatch):
    monkeypatch.setattr(Z, "VERKKO_AIKA_S", 0)

    class _Valmis:
        async def async_init(self, domain, context=None):
            return {"type": "create_entry", "flow_id": "f1"}

        def async_abort(self, fid):
            pass

    hass = _Hass(_Valmis())
    hass.merkinta = None
    hass.config_entries.async_entries = lambda d: []

    async def aja():
        await Z.asenna(hass, UUSI)
        await asyncio.gather(*hass.tehtavat)
    asyncio.run(aja())
    a = Z.tila_olio(hass).asennus
    assert a["vaihe"] == "valmis" and a["huomio"] == "zwave_ei_valmis"


# ── radio_kartoita ei koe Z-Wave JS:n käyttämää porttia ──

def test_radio_kartoita_ei_koe_zwaven_kayttamaa_porttia():
    from test_silta import hallinta

    zw = types.SimpleNamespace(entry_id="z1", data={"socket_path": "tcp://192.168.32.148:6638"})
    hass = types.SimpleNamespace(config_entries=types.SimpleNamespace(
        async_entries=lambda d: [zw] if d == "zwave_js" else []))
    h = hallinta.Hallinta(hass)
    koetut = []

    async def auki(host, portti):
        koetut.append((host, portti))
        return True

    async def tunnista(polku, *a):
        return None

    async def ei_usb():
        return {}

    h._radiohostit = lambda annettu: ["192.168.32.148"]
    h._portti_auki = auki
    h._tunnista_radio = tunnista
    h._zigbee_usb_portit = ei_usb
    tulos = asyncio.run(h._radio_kartoita({}))
    tilat = {r["portti"]: r["tila"] for r in tulos["radiot"]}
    assert tilat == {6638: "zwave_kayttaa", 7638: "ei_zigbee"}
    assert koetut == [("192.168.32.148", 7638)] and tulos["vanhan_kayttajat"] == []


# ── Verkkoradion irrotusvaihe (Home 1 16.12.2026) ──

def test_verkkoradio_irrotusvaihe_kuitataan_ja_vanha_soketti_ei_jaa_kayttoon():
    """instruct_unplug: verkkoradiossa ei irroteta USB:tä, vaihe kuitataan tyhjällä syötteellä. Uusi radio annetaan
    ainoana polkuna: vanhaa sokettia ei anneta missään kentässä, eikä samaan merkintään jää kahta radiota."""
    flow = _HaVaihto()
    hass = _Hass(flow, polku=VANHA)
    _vaihda(hass, UUSI)
    syotteet = dict((s[0], s[1]) for s in flow.syotteet if s[0] != "init")
    assert syotteet["instruct_unplug"] == {}
    assert syotteet["choose_serial_port"] == {"socket_path": UUSI}
    kaikki = repr([s for s in flow.syotteet if s[0] != "init"])
    assert "192.168.32.148" not in kaikki and "usb_path" not in kaikki
    assert _vaihto(hass)["vanha"] == VANHA and _vaihto(hass)["vaihe"] == "valmis"


# ── Muut vanhan laitteen käyttäjät (laitekayttajat.py) ──

spec_k = importlib.util.spec_from_file_location("klevra.laitekayttajat", POLKU / "laitekayttajat.py")
K = importlib.util.module_from_spec(spec_k)
sys.modules["klevra.laitekayttajat"] = K
spec_k.loader.exec_module(K)


def test_otbr_samalla_laitteella_eri_portissa_loytyy():
    """Nikon tapaus: vanha SLZB-MR2, OTBR käyttää saman laitteen Thread-radiota toisessa portissa."""
    t = K.laitteen_tunnisteet("socket://slzb-mr2.local:6638", ip="192.168.32.60")
    sov = {"core_openthread_border_router": ("started", {"device": "", "network_device": "192.168.32.60:7638"}),
           "core_silabs_multiprotocol": ("not_installed", {"network_device": "192.168.32.60:6638"}),
           "45df7312_zigbee2mqtt": ("stopped", {"serial": {"port": "tcp://192.168.32.99:6638"}})}
    k = K.kayttajat(t, zha_polut=["socket://slzb-mr2.local:6638"], sovellukset=sov, ohita=("zha",))
    assert k == [{"tunnus": "core_openthread_border_router", "nimi": "OpenThread Border Router (Thread)", "kaynnissa": True}]


def test_osoite_rajataan_eika_osu_pidempaan():
    assert not K.osuu("192.168.32.148:6638", ["192.168.32.14"])
    assert K.osuu("tcp://192.168.32.14:6638", ["192.168.32.14"])
    assert not K.osuu('{"device": "/dev/ttyUSB10"}', ["/dev/ttyUSB1"])
    assert K.osuu('{"device": "/dev/ttyUSB1"}', ["/dev/ttyUSB1"])


def test_zwave_ja_zha_toistensa_kayttajina_ja_tikku():
    t = K.laitteen_tunnisteet("tcp://192.168.32.148:6638")
    k = K.kayttajat(t, zha_polut=["socket://192.168.32.148:7638"], zwave_polut=["tcp://192.168.32.148:6638"],
                    ohita=("zwave_js",))
    assert [x["tunnus"] for x in k] == ["zha"]
    tikku = K.laitteen_tunnisteet(TIKKU)
    assert K.kayttajat(tikku, sovellukset={"core_silabs_multiprotocol": ("started", {"device": TIKKU})}) \
        == [{"tunnus": "core_silabs_multiprotocol", "nimi": "Silicon Labs Multiprotocol", "kaynnissa": True}]
    assert K.kayttajat([], zha_polut=["x"]) == [] and K.laitteen_tunnisteet("") == []


def test_selvita_ha_ssa_valimuistilla(monkeypatch):
    kutsut = []

    async def tiedot(hass, slug):
        kutsut.append(slug)
        if slug == "core_openthread_border_router":
            return "started", {"network_device": "192.168.32.148:7638"}
        raise RuntimeError("ei asennettu")

    monkeypatch.setattr(K, "_sovellustiedot", tiedot)
    hass = _Hass(_HaVaihto())

    async def aja():
        a = await K.selvita(hass, VANHA, ohita=("zwave_js",))
        b = await K.selvita(hass, VANHA, ohita=("zwave_js",))
        return a, b
    a, b = asyncio.run(aja())
    assert a == b and [x["tunnus"] for x in a] == ["core_openthread_border_router"]
    assert len(kutsut) == len(K.SOVELLUKSET)  # toinen kutsu välimuistista


def test_tila_kertoo_vanhan_laitteen_muut_kayttajat(monkeypatch):
    async def tiedot(hass, slug):
        return ("started", {"network_device": "192.168.32.148:7638"}) if slug == "core_openthread_border_router" \
            else ("not_installed", {})

    monkeypatch.setattr(K, "_sovellustiedot", tiedot)
    monkeypatch.setattr(Z, "_laite_solmulle", lambda *a: None)
    hass = _Hass(_HaVaihto())
    t = asyncio.run(Z.tila(hass))
    assert [x["tunnus"] for x in t["vanhan_kayttajat"]] == ["core_openthread_border_router"]
