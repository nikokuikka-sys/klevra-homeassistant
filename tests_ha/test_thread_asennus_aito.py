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
    assert a["virhe"] == "thread_ei_sarjaporttia" and a["virhe_vaihe"] == "asetukset" and "sarjaportteja 0" in a["virhe_teksti"], a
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
