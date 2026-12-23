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
        self.config_entries = types.SimpleNamespace(
            async_entries=lambda d: [1] if d in self._entries else [],
            flow=types.SimpleNamespace(async_progress_by_handler=lambda d: [], async_configure=None))

    def async_create_task(self, c):
        t = asyncio.ensure_future(c); self.tehtavat.append(t); return t


@pytest.fixture(autouse=True)
def _apu(monkeypatch):
    # aiohasupervisor.models korvataan, ettei HA:ta tarvita
    m = types.ModuleType("aiohasupervisor"); mm = types.ModuleType("aiohasupervisor.models")
    mm.AddonBoot = types.SimpleNamespace(AUTO="auto", MANUAL="manual")
    mm.AddonsOptions = lambda **kw: kw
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
