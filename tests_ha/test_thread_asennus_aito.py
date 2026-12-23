"""🧵 thread_asenna aidolla aiohasupervisor-kirjastolla Supervisorin HTTP-rajapintaa vasten.

Nikon koti 23.12.2026: asennus kaatui aina, koska kirjaston kentän nimi oli väärä, ja yksikkötestin tynkä hyväksyi sen. Vastaukset
ovat Supervisorin muodossa (api/utils.py, apps/options.py): {"result": "error", "message": …} ja tila 400.
"""
import asyncio
import re

import pytest
from aiohasupervisor import SupervisorClient
from aiohttp import web
from aiohttp.test_utils import TestServer

from custom_components.klevra import radioosoite as RO
from custom_components.klevra import thread as T

SKEEMA = {"device", "baudrate", "flow_control", "backbone_interface", "network_device", "otbr_log_level", "firewall", "nat64", "beta"}
PAKOLLISET = {"device", "baudrate", "flow_control", "otbr_log_level", "firewall", "nat64"}
OLETUS = {"device": None, "baudrate": "460800", "flow_control": True, "otbr_log_level": "notice", "firewall": True, "nat64": False, "beta": False}


class Supervisor:
    def __init__(self, portit, asennettu=(T.SOVELLUS_MATTER,)):
        self.portit, self.kutsut = portit, []
        self.tila = {s: {"tila": "started" if s == T.SOVELLUS_MATTER else "stopped", "options": dict(OLETUS)} for s in asennettu}

    def ok(self, data=None):
        return web.json_response({"result": "ok", "data": data or {}})

    def virhe(self, viesti):
        return web.json_response({"result": "error", "message": viesti}, status=400)

    def _tiedot(self, slug):
        x = self.tila.get(slug)
        return {
            "advanced": False, "arch": ["amd64"], "apparmor": "default", "auth_api": False, "available": True, "build": False, "description": "x",
            "detached": False, "docker_api": False, "documentation": True, "full_access": False, "hassio_api": True, "hassio_role": "default",
            "homeassistant": None, "homeassistant_api": False, "host_network": True, "host_pid": False, "icon": False, "ingress": False,
            "installed": bool(x), "logo": False, "long_description": None, "name": slug, "rating": 5, "repository": "core", "signed": False,
            "slug": slug, "stage": "stable", "update_available": False, "url": None, "version_latest": "3.5.0", "version": "3.5.0" if x else None,
            "changelog": False}

    def _asennetun(self, slug):
        x = self.tila[slug]
        return {**self._tiedot(slug), "options": x["options"], "state": x["tila"], "boot": "manual", "boot_config": "auto", "auto_update": False, "startup": "services",
                "services": [], "discovery": [], "translations": {}, "webui": None, "ingress_entry": None, "ingress_url": None, "ingress_port": None,
                "ingress_panel": None, "audio_input": None, "audio_output": None, "ip_address": "172.30.32.1", "watchdog": False, "devices": [],
                "network": None, "network_description": None, "host_ipc": False, "host_uts": False, "host_dbus": False, "privileged": [], "changelog": False,
                "stdin": False, "gpio": False, "usb": False, "uart": False, "kernel_modules": False, "devicetree": False, "udev": False, "video": False,
                "audio": False, "protected": True, "dns": [], "machine": [], "schema": [{"name": "device", "required": True, "type": "select", "options": list(self.portit)}], "hostname": "x", "system_managed": False,
                "system_managed_config_entry": None}

    async def kasittele(self, r):
        polku = r.path.strip("/")
        self.kutsut.append((r.method, polku))
        if polku == "addons":
            return self.ok({"addons": [{**self._tiedot(s), "state": x["tila"], "version": "3.5.0"} for s, x in self.tila.items()]})
        if polku == "hardware/info":
            return self.ok({"devices": [{"name": p.rsplit("/", 1)[1], "sysfs": "/sys/x", "dev_path": p, "subsystem": "tty", "by_id": None,
                                         "attributes": {}, "children": []} for p in self.portit], "drives": []})
        m = re.fullmatch(r"(store/)?addons/(\w+)(?:/(\w+))?", polku)
        kauppa, slug, teko = m.group(1), m.group(2), m.group(3)
        if kauppa and teko == "install":
            self.tila[slug] = {"tila": "stopped", "options": dict(OLETUS)}
            return self.ok()
        if kauppa:
            return self.ok(self._tiedot(slug))
        if teko == "info":
            return self.ok(self._asennetun(slug))
        if teko == "options":
            b = await r.json()
            assert set(b) <= {"options", "boot", "watchdog", "auto_update", "network"}
            o = b.get("options")
            if o is not None:
                puuttuu = PAKOLLISET - set(o)
                if puuttuu or set(o) - SKEEMA or not isinstance(o.get("device"), str):
                    return self.virhe("Missing option '%s' in root in OpenThread Border Router (%s)" % (sorted(puuttuu) or "device", slug))
                if o["device"] not in self.portit:
                    return self.virhe("Device '%s' does not exist in OpenThread Border Router (%s). Got %r" % (o["device"], slug, o))
                self.tila[slug]["options"] = o
            return self.ok()
        if teko in ("start", "restart"):
            self.tila[slug]["tila"] = "started"
            return self.ok()
        return self.virhe("tuntematon")


@pytest.fixture
async def aja(hass, socket_enabled, monkeypatch):
    monkeypatch.setattr(T, "ODOTUS_S", 0.01)
    monkeypatch.setattr(T, "INTEGRAATIO_AIKA_S", 0.05)
    hass.config.components.add("hassio")
    palvelimet = []

    async def _aja(sup, ajo=None):
        app = web.Application()
        app.router.add_route("*", "/{p:.*}", sup.kasittele)
        p = TestServer(app)
        await p.start_server()
        c = SupervisorClient(str(p.make_url("")).rstrip("/"), "tunnus")
        palvelimet.append((p, c))
        if ajo is not None:
            return await ajo(c)
        await T.asenna(hass, "10.0.0.6", 7638, 460800, True, asiakas=c)
        async with asyncio.timeout(20):
            await T.tila_olio(hass)._tehtava
        return T.tila_olio(hass).asennus
    yield _aja
    for p, c in palvelimet:
        await c.close()
        await p.close()


async def test_asennus_alusta_loppuun(aja):
    s = Supervisor(["/dev/ttyS0", "/dev/ttyUSB0"])
    a = await aja(s)
    assert a["virhe"] is None and a["vaihe"] == "valmis", a
    x = s.tila[T.SOVELLUS_OTBR]
    assert x["tila"] == "started"
    assert x["options"] == {**OLETUS, "device": "/dev/ttyS0", "network_device": "10.0.0.6:7638", "flow_control": False}
    assert not any(T.SOVELLUS_MATTER in p and m == "POST" for m, p in s.kutsut)            # käynnissä olevaan Matteriin ei kosketa


async def test_koneen_oma_porttinimi_ja_vapaa_tikku(aja):
    for portit, odotettu in ((["/dev/ttyUSB0", "/dev/ttyFIQ0"], "/dev/ttyFIQ0"), (["/dev/ttyUSB0"], "/dev/ttyUSB0")):
        s = Supervisor(portit)
        a = await aja(s)
        assert a["virhe"] is None and s.tila[T.SOVELLUS_OTBR]["options"]["device"] == odotettu, a


async def test_toisen_sovelluksen_tikkuun_ei_kosketa(aja):
    s = Supervisor(["/dev/ttyUSB0"], (T.SOVELLUS_MATTER, "z2m"))
    s.tila["z2m"]["options"] = {"serial": {"port": "/dev/ttyUSB0"}}
    a = await aja(s)
    assert a["virhe"] == "thread_ei_sarjaporttia" and s.tila[T.SOVELLUS_OTBR]["options"]["device"] is None, a


async def test_uusi_painallus_jatkaa_puoliksi_tehdysta(aja):
    s = Supervisor(["/dev/ttyS0"], (T.SOVELLUS_MATTER, T.SOVELLUS_OTBR))                    # 1.157.0 jätti: asennettu, asetukset tyhjät
    a = await aja(s)
    assert a["virhe"] is None and s.tila[T.SOVELLUS_OTBR]["tila"] == "started" and not any(p.endswith("/install") for _m, p in s.kutsut)


async def test_ei_sarjaporttia_supervisorin_syy_ilman_osoitetta(aja):
    s = Supervisor([])
    a = await aja(s)
    assert a["virhe"] == "thread_kone_ilman_sarjaporttia" and a["virhe_vaihe"] == "asetukset" and "sarjaportteja 0" in a["virhe_teksti"], a
    assert "10.0.0.6" not in a["virhe_teksti"] and s.tila[T.SOVELLUS_OTBR]["tila"] == "stopped"


async def test_otbr_seuraa_laitetta_aidolla_kirjastolla(aja, hass, monkeypatch):
    """Thread-radion IP vaihtui: vain network_device muuttuu, ja OTBR käynnistetään uudelleen."""
    s = Supervisor(["/dev/ttyS0"], (T.SOVELLUS_MATTER, T.SOVELLUS_OTBR))
    s.tila[T.SOVELLUS_OTBR] = {"tila": "started", "options": {**OLETUS, "device": "/dev/ttyS0", "network_device": "10.0.0.6:7638", "flow_control": False}}
    ro = RO.RadioOsoite(hass)
    ro.otbr = {"polku": "10.0.0.6:7638", "mac": "aabbcc000002", "nimi": "slzb-thread.local"}

    async def osoitteet(_n):
        return {"slzb-thread.local": ["10.0.0.9"]}

    async def macit(o):
        return {k: v for k, v in {"10.0.0.6": "aabbcc000001", "10.0.0.9": "aabbcc000002"}.items() if k in o}

    async def vastaa(*_a, **_k):
        return True
    monkeypatch.setattr(ro, "_osoitteet", osoitteet)
    monkeypatch.setattr(ro, "_macit", macit)
    monkeypatch.setattr(ro, "_vastaa", vastaa)
    assert (await aja(s, ro.korjaa_otbr))["tila"] == "korjattu"
    assert s.tila[T.SOVELLUS_OTBR]["options"] == {**OLETUS, "device": "/dev/ttyS0", "network_device": "10.0.0.9:7638", "flow_control": False}
    assert ("POST", "addons/%s/restart" % T.SOVELLUS_OTBR) in s.kutsut


# ── 🧵 Laitteen oma border router (SLZB-OS, U-mallit): OTBR-sovellusta ei tarvita (Nikon koti 23.12.2026, koneessa ei sarjaporttia) ──
BA = "0123456789abcdef0123456789abcdef"


@pytest.fixture
def oma(monkeypatch):
    """Laite vastaa REST-rajapinnasta, ja HA:n oma otbr-integraatio saa sen kautta verkon (python_otbr_api korvattu)."""
    async def otbr(_hass, ip):
        return "http://%s:8080" % ip
    monkeypatch.setattr(T, "oma_otbr", otbr)


def _otbr_kutsut(s):
    return [k for k in s.kutsut if T.SOVELLUS_OTBR in k[1] and k[0] == "POST"]


async def test_laitteen_oma_border_router_liitetaan_ilman_sovellusta(aja, hass, oma, monkeypatch):
    kutsut = []

    async def init(domain, *, context=None, data=None):
        kutsut.append((domain, context["source"], data))
        return {"type": "create_entry"}
    monkeypatch.setattr(hass.config_entries.flow, "async_init", init)
    s = Supervisor([])
    a = await aja(s)
    assert a["virhe"] is None and a["otbr"] == "laite" and a["vaihe"] == "valmis", a
    assert kutsut == [("otbr", "user", {"url": "http://10.0.0.6:8080"})] and not _otbr_kutsut(s)


async def test_liitos_ei_onnistu_kertoo_syyn(aja, hass, oma, monkeypatch):
    async def init(*_a, **_k):
        return {"type": "form", "flow_id": "x", "errors": {"base": "cannot_connect"}}
    monkeypatch.setattr(hass.config_entries.flow, "async_init", init)
    monkeypatch.setattr(hass.config_entries.flow, "async_abort", lambda _i: None)
    s = Supervisor(["/dev/ttyS0"])
    a = await aja(s)
    assert a["virhe"] == "thread_oma_otbr_ei_liity" and a["virhe_teksti"] == "cannot_connect" and not _otbr_kutsut(s)


@pytest.mark.parametrize("url", ["http://10.0.0.6:8080", "http://10.0.0.9:8081"])
async def test_valmista_border_routeria_ei_pureta(aja, hass, url):
    from pytest_homeassistant_custom_component.common import MockConfigEntry

    MockConfigEntry(domain="otbr", data={"url": url}).add_to_hass(hass)
    s = Supervisor(["/dev/ttyS0"])
    a = await aja(s)
    assert a["virhe"] is None and a["otbr"] == "valmis" and not _otbr_kutsut(s), a


async def test_toimivaa_sovellusta_ei_kaynnisteta_uudelleen(aja, hass):
    from pytest_homeassistant_custom_component.common import MockConfigEntry

    MockConfigEntry(domain="otbr", data={"url": "http://core-openthread-border-router:8081"}).add_to_hass(hass)
    s = Supervisor(["/dev/ttyS0"], (T.SOVELLUS_MATTER, T.SOVELLUS_OTBR))
    s.tila[T.SOVELLUS_OTBR] = {"tila": "started", "options": {**OLETUS, "device": "/dev/ttyS0", "network_device": "10.0.0.6:7638", "flow_control": False}}
    a = await aja(s)
    assert a["virhe"] is None and a["otbr"] == "sovellus" and not _otbr_kutsut(s), a
    s.tila[T.SOVELLUS_OTBR]["tila"] = "stopped"                                             # pysähtynyt käynnistetään kuten ennen
    a = await aja(s)
    assert a["virhe"] is None and s.tila[T.SOVELLUS_OTBR]["tila"] == "started", a


async def test_kaynnissa_oleva_sovellus_vain_liitetaan(aja, hass, monkeypatch):
    """Pääkoodarin huomio 23.12.2026: sovellus toimii, mutta liitos puuttuu. Asetuksia ei kirjoiteta eikä Thread-verkkoa käynnistetä uudelleen."""
    kutsut, vastaus = [], {"type": "create_entry"}

    async def init(domain, *, context=None, data=None):
        kutsut.append((domain, data))
        return vastaus
    monkeypatch.setattr(hass.config_entries.flow, "async_init", init)
    s = Supervisor(["/dev/ttyS0"], (T.SOVELLUS_MATTER, T.SOVELLUS_OTBR))
    s.tila[T.SOVELLUS_OTBR] = {"tila": "started", "options": {**OLETUS, "device": "/dev/ttyS0", "network_device": "10.0.0.6:7638", "flow_control": False}}
    a = await aja(s)
    assert a["virhe"] is None and a["otbr"] == "sovellus" and not _otbr_kutsut(s), a
    assert kutsut == [("otbr", {"url": "http://core-openthread-border-router:8081"})]
    vastaus.update(type="abort", reason="unknown")
    a = await aja(s)
    assert a["virhe"] is None and a["huomio"] == "thread_ei_valmis" and not _otbr_kutsut(s), a


async def test_oma_otbr_tunnistus_oikealla_http_vastauksella(hass, socket_enabled, monkeypatch):
    vastaus = {"runko": BA, "tila": 200}

    async def ba(_r):
        return web.json_response(vastaus["runko"], status=vastaus["tila"])
    app = web.Application()
    app.router.add_get("/node/ba-id", ba)
    p = TestServer(app)
    await p.start_server()
    monkeypatch.setattr(T, "OMA_PORTTI", p.port)
    monkeypatch.setattr(T, "_ip", lambda x: x if x == "127.0.0.1" else None)
    assert await T.oma_otbr(hass, "127.0.0.1") == "http://127.0.0.1:%d" % p.port
    for runko, tila in (("sivu", 200), (BA, 403), ({"x": 1}, 200)):
        vastaus.update(runko=runko, tila=tila)
        assert await T.oma_otbr(hass, "127.0.0.1") is None
    monkeypatch.undo()
    pyynnot = []
    monkeypatch.setattr("homeassistant.helpers.aiohttp_client.async_get_clientsession", lambda h: pyynnot.append(h))
    assert await T.oma_otbr(hass, "8.8.8.8") is None and pyynnot == []                       # vain kotiverkon osoite, pyyntöä ei lähde
    await p.close()
