"""Thread-radion ohjattu asennus (E1b, Home 10): vain radion asetukset, ei ylikirjoitusta, vahvistus, käytössä oleva portti."""
import asyncio
import sys
import types

import pytest

from test_silta import _lataa, hallinta

T = _lataa("thread")


def test_asetukset_vain_radion_kentat_muut_sailyvat():
    vanhat = {"device": "", "baudrate": "460800", "flow_control": True, "firewall": False, "nat64": True, "beta": True,
              "backbone_interface": "eth0", "otbr_log_level": "debug"}
    u = T.otbr_asetukset(vanhat, "192.168.1.31", 6638, 460800)
    assert u["network_device"] == "192.168.1.31:6638" and u["flow_control"] is False and u["baudrate"] == "460800"
    assert u["device"] == "/dev/ttyS3"
    for k in ("firewall", "nat64", "beta", "backbone_interface", "otbr_log_level"):
        assert u[k] == vanhat[k]
    assert vanhat["flow_control"] is True  # alkuperäistä ei muuteta


def test_nykyista_laitetta_ei_ylikirjoiteta():
    with pytest.raises(T.ThreadVirhe, match="thread_otbr_toisella_radiolla"):
        T.otbr_asetukset({"device": "/dev/serial/by-id/usb-skyconnect"}, "192.168.1.31", 6638, 460800)
    with pytest.raises(T.ThreadVirhe, match="thread_otbr_toisella_radiolla"):
        T.otbr_asetukset({"network_device": "192.168.1.99:6638", "device": "/dev/ttyS3"}, "192.168.1.31", 6638, 460800)
    # sama radio uudelleen (idempotentti) ja lumelaite sallittu; olemassa oleva device säilyy
    u = T.otbr_asetukset({"network_device": "192.168.1.31:6638", "device": "/dev/ttyS3"}, "192.168.1.31", 6638, 460800)
    assert u["device"] == "/dev/ttyS3"


def test_nopeus_vain_listalta():
    with pytest.raises(T.ThreadVirhe, match="thread_nopeus_ei_kelpaa"):
        T.otbr_asetukset({}, "192.168.1.31", 6638, 12345)


class _Supervisor:
    def __init__(self, asennettu=(), options=None, state="stopped"):
        self.asennettu = set(asennettu)
        self.kirjaus = []
        self.options = options or {}
        self.state = state
        s = types.SimpleNamespace(addon_info=self._tiedot, install_addon=self._asenna)
        a = types.SimpleNamespace(addon_info=self._lisatiedot, set_addon_options=self._aseta, start_addon=self._kaynnista,
                                  restart_addon=self._uudelleen)
        self.store, self.addons = s, a

    async def _tiedot(self, slug):
        return {"installed": slug in self.asennettu, "repository": "core", "rating": 5}

    async def _asenna(self, slug):
        self.kirjaus.append(("install", slug)); self.asennettu.add(slug)

    async def _lisatiedot(self, slug):
        return {"options": dict(self.options), "state": self.state}

    async def _aseta(self, slug, opts):
        self.kirjaus.append(("options", slug, opts))

    async def _kaynnista(self, slug):
        self.kirjaus.append(("start", slug))

    async def _uudelleen(self, slug):
        self.kirjaus.append(("restart", slug))


class _Hass:
    def __init__(self, entries=()):
        self.config = types.SimpleNamespace(components={"hassio"})
        self.data = {}
        self.tehtavat = []
        self._entries = set(entries)
        self.merkinnat = []
        self.config_entries = types.SimpleNamespace(
            async_entries=lambda d=None: list(self.merkinnat) if d is None else ([1] if d in self._entries else []),
            flow=types.SimpleNamespace(async_progress_by_handler=lambda d: [], async_configure=None))

    def async_create_task(self, c):
        t = asyncio.ensure_future(c); self.tehtavat.append(t); return t


@pytest.fixture(autouse=True)
def _apu(monkeypatch):
    # aiohasupervisor.models korvataan, ettei HA:ta tarvita
    m = types.ModuleType("aiohasupervisor"); mm = types.ModuleType("aiohasupervisor.models")
    mm.AddonBoot = types.SimpleNamespace(AUTO="auto", MANUAL="manual")

    def optiot(*, config=None, boot=None, watchdog=None):
        """Kentät kuten aiohasupervisorissa: asetukset ovat `config`, ja `options` on TypeError (kaatoi asennuksen 23.12.2026)."""
        return {k: v for k, v in (("options", config), ("boot", boot), ("watchdog", watchdog)) if v is not None}
    mm.AddonsOptions = optiot
    monkeypatch.setitem(sys.modules, "aiohasupervisor", m); monkeypatch.setitem(sys.modules, "aiohasupervisor.models", mm)
    monkeypatch.setattr(T, "ODOTUS_S", 0); monkeypatch.setattr(T, "INTEGRAATIO_AIKA_S", 0.05)


async def _aja(hass, c, vahvistettu=True, **kw):
    ok = kw.pop("tarkista", None)
    async def tarkista(ip, portti):
        return True
    r = await T.asenna(hass, "192.168.1.31", 6638, 460800, vahvistettu, tarkista=ok or tarkista, asiakas=c, **kw)
    await asyncio.gather(*hass.tehtavat)
    return r


def test_asennus_kirjoittaa_vain_otbr_radion_ja_kaynnistaa():
    hass, c = _Hass(entries=("otbr", "matter")), _Supervisor(options={"firewall": False})
    r = asyncio.run(_aja(hass, c))
    assert r["tila"] == "aloitettu"
    a = hass._data = hass.data["klevra_thread"].asennus
    assert a["vaihe"] == "valmis" and a["virhe"] is None and "huomio" not in a
    asetukset = [k for k in c.kirjaus if k[0] == "options" and "options" in k[2]]   # Matter Serverille vain boot (kauppa.asenna)
    assert len(asetukset) == 1 and asetukset[0][1] == "core_openthread_border_router"
    assert [k[2] for k in c.kirjaus if k[0] == "options" and k[1] == "core_matter_server"] == [{"boot": "auto"}]
    o = asetukset[0][2]["options"]
    assert o["network_device"] == "192.168.1.31:6638" and o["flow_control"] is False and o["firewall"] is False
    assert ("install", "core_openthread_border_router") in c.kirjaus and ("start", "core_openthread_border_router") in c.kirjaus
    # kirjoitus vain näihin kahteen sovellukseen
    assert {k[1] for k in c.kirjaus} <= {"core_openthread_border_router", "core_matter_server"}


def test_ilman_vahvistusta_ei_mitaan():
    hass, c = _Hass(), _Supervisor()
    with pytest.raises(T.ThreadVirhe, match="thread_vahvistus_tarvitaan"):
        asyncio.run(_aja(hass, c, vahvistettu=None))
    assert c.kirjaus == []


def test_kaytossa_oleva_portti_ja_ei_thread_radio_estavat():
    hass, c = _Hass(), _Supervisor()
    with pytest.raises(T.ThreadVirhe, match="thread_portti_kaytossa"):
        asyncio.run(_aja(hass, c, kaytossa_portit={("192.168.1.31", 6638)}))
    async def ei(ip, portti):
        return False
    with pytest.raises(T.ThreadVirhe, match="thread_ei_thread_radio"):
        asyncio.run(_aja(hass, c, tarkista=ei))
    assert c.kirjaus == []


def test_otbr_toisella_radiolla_pysaytetaan_virhekoodilla_eika_kirjoiteta():
    hass, c = _Hass(), _Supervisor(asennettu=("core_openthread_border_router",), options={"device": "/dev/serial/by-id/usb-x"})
    asyncio.run(_aja(hass, c))
    a = hass.data["klevra_thread"].asennus
    assert a["virhe"] == "thread_otbr_toisella_radiolla"
    assert not [k for k in c.kirjaus if k[0] in ("options", "start", "restart") and k[1].endswith("border_router")]


def test_ei_valmis_jos_integraatiot_eivat_ilmesty_huomiona():
    hass, c = _Hass(), _Supervisor()
    asyncio.run(_aja(hass, c))
    a = hass.data["klevra_thread"].asennus
    assert a["vaihe"] == "valmis" and a["huomio"] == "thread_ei_valmis"


def test_kaynnissa_oleva_otbr_kaynnistetaan_uudelleen():
    hass, c = _Hass(entries=("otbr", "matter")), _Supervisor(asennettu=("core_openthread_border_router",), state="started")
    asyncio.run(_aja(hass, c))
    assert ("restart", "core_openthread_border_router") in c.kirjaus


def test_toiminnot_rekisteroity():
    const = _lataa("const")
    assert "thread_asenna" in const.HALLINTA_TOIMINNOT and "thread_tila" in const.HALLINTA_TOIMINNOT
    assert hasattr(hallinta.Hallinta, "_thread_asenna") and hasattr(hallinta.Hallinta, "_thread_tila")


def test_nimi_kahteen_laitteeseen_ei_ratkea():
    async def aja(ipt):
        async def g(*a, **k):
            return [(2, 1, 6, "", (ip, 0)) for ip in ipt]
        asyncio.get_running_loop().getaddrinfo = g
        return await T.ratkaise_osoite("slzb-mrw10u.local")
    assert asyncio.run(aja(["10.0.0.5", "10.0.0.5"])) == "10.0.0.5"
    with pytest.raises(T.ThreadVirhe, match="thread_osoite_ei_ratkea"):
        asyncio.run(aja(["10.0.0.5", "10.0.0.6"]))


# ── Asennus aidolla laitteella pysähtyi 23.12.2026: Supervisor hylkää lumeportin, jota ei ole laitteistossa ──
class _Hylkays(Exception):
    """aiohasupervisor.SupervisorBadRequestError"""


def _laitteisto(c, portit, luettelo=True):
    """Supervisorin sääntö (apps/options.py): laite, jota ei ole, hylätään."""
    alku = c._aseta

    async def aseta(slug, opts):
        d = opts["options"]["device"]
        if d not in portit:
            raise _Hylkays("App %s has invalid options: Device '%s' does not exist in OpenThread Border Router. Got 10.0.0.6:7638" % (slug, d))
        await alku(slug, opts)
    c.addons.set_addon_options = aseta

    async def get(uri):
        assert uri == "hardware/info"
        if not luettelo:
            raise RuntimeError("ei lupaa")
        return types.SimpleNamespace(data={"devices": [{"dev_path": p, "subsystem": "tty", "by_id": None} for p in portit]})
    c._client = types.SimpleNamespace(get=get)


def _asetettu(c):
    return [k[2]["options"]["device"] for k in c.kirjaus if k[0] == "options" and k[1] == T.SOVELLUS_OTBR]


def test_lumeportti_valitaan_laitteistosta():
    for luettelo in (True, False):
        hass, c = _Hass({"otbr", "matter"}), _Supervisor()
        _laitteisto(c, ["/dev/ttyUSB0", "/dev/ttyS1", "/dev/ttyAMA0"], luettelo)
        asyncio.run(_aja(hass, c))
        assert _asetettu(c) == ["/dev/ttyS1"] and T.tila_olio(hass).asennus["vaihe"] == "valmis"


def test_lumeporttina_ei_zigbeen_eika_usb_porttia():
    l = [{"dev_path": p, "subsystem": "tty"} for p in ("/dev/ttyUSB0", "/dev/ttyACM0", "/dev/ttyAMA1", "/dev/ttyS2", "/dev/ttyS3")]
    assert T.lumeportit(l, {"/dev/ttyUSB0", "/dev/ttyACM0"}) == ["/dev/ttyS3", "/dev/ttyS2", "/dev/ttyAMA1"]
    assert T.lumeportit(l[:3], {"/dev/ttyAMA1", "/dev/ttyUSB0", "/dev/ttyACM0"}) == [] and T.lumeportit([{"dev_path": "/dev/ttyS0", "subsystem": "misc"}]) == []


def test_minka_tahansa_koneen_sarjaportti_kelpaa_ja_usb_viimeisena():
    """Nikon koti 23.12.2026 klo 19.39: portin nimi riippuu koneesta."""
    for p in ("/dev/ttyAML0", "/dev/ttyFIQ0", "/dev/ttymxc1", "/dev/hvc0", "/dev/ttyUSB3", "/dev/ttyACM1"):
        assert T.lumeportit([{"dev_path": p, "subsystem": "tty"}]) == [p]
    l = [{"dev_path": p, "subsystem": "tty"} for p in ("/dev/ttyACM0", "/dev/ttyFIQ0", "/dev/ttyAMA0", "/dev/ttyS0")]
    assert T.lumeportit(l) == ["/dev/ttyS0", "/dev/ttyAMA0", "/dev/ttyFIQ0", "/dev/ttyACM0"]


def test_kaytossa_oleva_tikku_tunnistetaan_linkista():
    l = [{"dev_path": "/dev/ttyUSB0", "by_id": "/dev/serial/by-id/usb-x", "subsystem": "tty", "attributes": {"DEVLINKS": "/dev/serial/by-path/pci-1 /dev/serial/by-id/usb-x"}}]
    for varattu in ("/dev/ttyUSB0", "/dev/serial/by-id/usb-x", "/dev/serial/by-path/pci-1"):
        assert T.lumeportit(l, {varattu}, ["/dev/serial/by-id/usb-x"]) == []
    assert T.lumeportit(None, (), ["/dev/ttyS1"]) == ["/dev/ttyS1"]                   # valikko riittää, jos luetteloa ei saatu


def _tikku(sovellus=None, merkinta=None, luettavissa=True):
    hass, c = _Hass({"otbr", "matter"}), _Supervisor()
    _laitteisto(c, ["/dev/ttyUSB0"])
    if merkinta:
        hass.merkinnat = [types.SimpleNamespace(data=merkinta, options={})]
    alku = c.addons.addon_info

    async def lista():
        if not luettavissa:
            raise RuntimeError("ei lupaa")
        return [types.SimpleNamespace(slug="z2m"), types.SimpleNamespace(slug=T.SOVELLUS_OTBR)]

    async def info(slug):
        return types.SimpleNamespace(options=sovellus or {}) if slug == "z2m" else await alku(slug)
    c.addons.list, c.addons.addon_info = lista, info
    asyncio.run(_aja(hass, c))
    return _asetettu(c), T.tila_olio(hass).asennus


def test_usb_vain_kun_kukaan_ei_kayta_sita():
    assert _tikku()[0] == ["/dev/ttyUSB0"]
    for kw in ({"sovellus": {"serial": {"port": "/dev/ttyUSB0"}}}, {"merkinta": {"device": {"path": "/dev/ttyUSB0"}}}, {"luettavissa": False}):
        portit, a = _tikku(**kw)
        assert portit == [] and a["virhe"] == "thread_ei_sarjaporttia" and "sarjaportteja 1" in a["virhe_teksti"], kw


def test_tyhja_luettelo_kertoo_maaran_eika_arvaa_portteja():
    hass, c = _Hass(), _Supervisor()
    _laitteisto(c, [])
    asyncio.run(_aja(hass, c))
    a = T.tila_olio(hass).asennus
    assert a["virhe"] == "thread_kone_ilman_sarjaporttia" and a["virhe_teksti"].startswith("Laitteita 0, sarjaportteja 0.") and "does not exist" not in a["virhe_teksti"]


def test_kasin_valittu_portti_pysaytetyssa_sovelluksessa_ei_ole_toinen_radio():
    v = {"device": "/dev/ttyAMA0"}
    assert T.otbr_asetukset(v, "10.0.0.6", 7638, 460800, kaynnissa=False)["device"] == "/dev/ttyAMA0"
    for vanha, kaynnissa in ((v, True), ({"device": "/dev/ttyUSB0"}, False), ({"device": "/dev/serial/by-id/usb-x"}, False)):
        with pytest.raises(T.ThreadVirhe, match="thread_otbr_toisella_radiolla"):
            T.otbr_asetukset(vanha, "10.0.0.6", 7638, 460800, kaynnissa=kaynnissa)


def test_supervisorin_hylkays_nakyy_ilman_osoitetta():
    hass, c = _Hass(), _Supervisor()
    _laitteisto(c, [], luettelo=False)                       # luetteloa ei saada: tavallisimmat portit kokeillaan ja hylätään
    asyncio.run(_aja(hass, c))
    a = T.tila_olio(hass).asennus
    assert a["virhe"] == "thread_ei_sarjaporttia" and a["virhe_vaihe"] == "asetukset" and "does not exist" in a["virhe_teksti"]
    assert "10.0.0.6" not in a["virhe_teksti"] and ("start", T.SOVELLUS_OTBR) not in c.kirjaus


def test_muu_hylkays_on_virhe_heti_ja_selite_mukana():
    hass, c = _Hass(), _Supervisor()
    kerrat = []

    async def aseta(slug, opts):
        kerrat.append(1)
        raise _Hylkays("Missing option 'uusi_kentta' in root")
    c.addons.set_addon_options = aseta
    asyncio.run(_aja(hass, c))
    a = T.tila_olio(hass).asennus
    otbr_kerrat = len(kerrat) - 1                                         # Matterin automaattinen käynnistys on yksi kutsu
    assert a["virhe"] == "thread_asetukset_hylattiin" and "uusi_kentta" in a["virhe_teksti"] and otbr_kerrat == 1


def test_kaynnissa_olevaan_matteriin_ei_kosketa_ja_uusinta_jatkaa():
    hass, c = _Hass({"otbr", "matter"}), _Supervisor(asennettu={T.SOVELLUS_MATTER, T.SOVELLUS_OTBR})

    async def tiedot(slug):
        return {"options": {}, "state": "started" if slug == T.SOVELLUS_MATTER else "stopped"}
    c.addons.addon_info = tiedot
    asyncio.run(_aja(hass, c))
    assert not any(k[1] == T.SOVELLUS_MATTER for k in c.kirjaus) and not any(k[0] == "install" for k in c.kirjaus)
    assert c.kirjaus[-1] == ("start", T.SOVELLUS_OTBR)


def test_asennuksen_ja_kaynnistyksen_aikakatkaisu_odotetaan():
    hass, c = _Hass({"otbr", "matter"}), _Supervisor(asennettu={T.SOVELLUS_MATTER})
    kysytty = []

    async def asenna(slug):
        c.kirjaus.append(("install", slug))
        raise TimeoutError("Timeout connecting to Supervisor")

    async def tiedot(slug):
        if slug == T.SOVELLUS_OTBR:
            kysytty.append(1)
            if len(kysytty) == 4:
                c.asennettu.add(slug)
        return {"installed": slug in c.asennettu, "repository": "core", "rating": 5}

    async def kaynnista(slug):
        c.kirjaus.append(("start", slug))
        raise TimeoutError()
    c.store.install_addon, c.store.addon_info = asenna, tiedot
    alku = c.addons.start_addon

    async def k(slug):
        await (kaynnista if slug == T.SOVELLUS_OTBR else alku)(slug)
    c.addons.start_addon = k
    asyncio.run(_aja(hass, c))
    assert T.tila_olio(hass).asennus["vaihe"] == "valmis" and [x for x in c.kirjaus if x[0] == "install"] == [("install", T.SOVELLUS_OTBR)]


def test_kaupan_syy_ja_vaihe_eivat_huku():
    hass, c = _Hass(), _Supervisor()

    async def asenna(slug):
        raise _Hylkays("Not enough free space")
    c.store.install_addon = asenna
    asyncio.run(_aja(hass, c))
    a = T.tila_olio(hass).asennus
    assert (a["virhe"], a["virhe_vaihe"], a["virhe_teksti"]) == ("thread_matter_epaonnistui", "matter", "Not enough free space")


# ── OTBR:n radio on varattu: koe katkaisisi Thread-verkon ──
def _otbr(tila="started", nd="10.0.0.6:7638", asennettu=True):
    c = _Supervisor(asennettu={T.SOVELLUS_OTBR} if asennettu else (), options={"network_device": nd, "baudrate": "460800"}, state=tila)
    return c


def test_kaytossa_vain_kaynnissa_olevan_otbrn_radio():
    aja = lambda hass, c: asyncio.run(T.kaytossa(hass, c))
    assert aja(_Hass(), _otbr()) == {("10.0.0.6", 7638): 460800}
    for c in (_otbr("stopped"), _otbr(asennettu=False), _otbr(nd="")):
        assert aja(_Hass({"otbr"}), c) == {}
    rikki = _otbr()

    async def virhe(_s):
        raise TimeoutError()
    rikki.store.addon_info = virhe
    assert aja(_Hass(), rikki) == {}                                        # Threadia ei ole otettu käyttöön
    with pytest.raises(T.ThreadVirhe, match="thread_tila_ei_selvilla"):     # 🔴 käytössä, mutta radio ei selvillä: ei kosketa
        aja(_Hass({"otbr"}), rikki)
    hass = _Hass({"otbr"})
    hass.config.components = set()
    assert aja(hass, rikki) == {}


# ── 🔴 Vahti: OTBR Zigbeen tai Z-Waven radiossa katkaisisi koko verkon (Nikon koti 23.12.2026) ──
def _vahti(c, varatut):
    hass, ilmoitukset, pysaytetty = _Hass({"otbr"}), [], []

    async def call(*a):
        ilmoitukset.append(a[:2])

    async def pysayta(slug):
        pysaytetty.append(slug)
    hass.services = types.SimpleNamespace(async_call=call)
    c.addons.stop_addon = pysayta
    return asyncio.run(T.vahti(hass, varatut, c)), pysaytetty, ilmoitukset


def test_vahti_pysayttaa_otbrn_vain_varatusta_radiosta():
    c = _otbr(nd="10.0.0.5:7638")
    osuma, pys, ilm = _vahti(c, {("10.0.0.5", 7638), ("10.0.0.5", 6638)})
    assert osuma == ("10.0.0.5", 7638) and pys == [T.SOVELLUS_OTBR] and len(ilm) == 1
    assert c.kirjaus == [("options", T.SOVELLUS_OTBR, {"boot": "manual", "watchdog": False})]      # radion asetuksiin ei kosketa
    for c, varatut in ((_otbr(nd="10.0.0.6:7638"), {("10.0.0.5", 7638)}), (_otbr("stopped", "10.0.0.5:7638"), {("10.0.0.5", 7638)}),
                       (_otbr(nd="10.0.0.5:6638"), {("10.0.0.5", 7638)}), (_otbr(nd="10.0.0.5:7638"), set())):
        assert _vahti(c, varatut) == (None, [], []) and c.kirjaus == []


def test_vahti_ei_pysayta_arvauksella():
    c = _otbr(nd="10.0.0.5:7638")

    async def virhe(_s):
        raise TimeoutError()
    c.store.addon_info = virhe
    assert _vahti(c, {("10.0.0.5", 7638)}) == (None, [], [])


def test_zigbeen_radioon_jaanyt_otbr_osoite_vaihdetaan():
    """Kodin tapaus 23.12.2026: OTBR:ään oli asetettu käsin Zigbee-laitteen osoite. Oikea radio kelpaa, muuta ei ylikirjoiteta."""
    vanhat = {"device": "/dev/ttyS1", "network_device": "10.0.0.5:7638", "nat64": True}
    for varatut, virhe in (({("10.0.0.5", 7638)}, None), ({("10.0.0.5", 6638)}, "thread_otbr_toisella_radiolla"), ((), "thread_otbr_toisella_radiolla")):
        hass, c = _Hass({"otbr", "matter"}), _Supervisor(asennettu={T.SOVELLUS_MATTER, T.SOVELLUS_OTBR}, options=dict(vanhat))
        asyncio.run(_aja(hass, c, kaytossa_portit=varatut))
        a = T.tila_olio(hass).asennus
        assert a["virhe"] == virhe
        o = [k[2]["options"] for k in c.kirjaus if k[0] == "options" and k[1] == T.SOVELLUS_OTBR and "options" in k[2]]
        assert [x["network_device"] for x in o] == ([] if virhe else ["192.168.1.31:6638"]) and all(x["nat64"] and x["device"] == "/dev/ttyS1" for x in o)
