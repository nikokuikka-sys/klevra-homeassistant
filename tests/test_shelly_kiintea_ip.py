"""📌 Shelly kiinteä IP (HALLINTA 88): osoitteiden tarkistus, vain Gen2+, ARP-varaus, varmistus uudesta osoitteesta ennen entryn host-vaihtoa,
palautus virheessä, DHCP-paluu, osoitteet ja MAC:t eivät vuoda tulokseen eikä lokiin."""
import asyncio
import logging
import sys
import types
from types import SimpleNamespace as N

import pytest

from test_silta import _lataa, hallinta

const = _lataa("const")
SI = _lataa("shellyip")

MAC = "E4:B3:23:3F:89:60"
MAC12 = "e4b3233f8960"
VANHA, UUSI, GW = "192.168.7.41", "192.168.7.200", "192.168.7.1"


def _laite(**kw):
    return {"id": "abc", "mac": MAC, "ip": UUSI, "netmask": "255.255.255.0", "gw": GW, "nameserver": GW, **kw}


class Rpc:
    initialized = True

    def __init__(self, virhe=None):
        self.kutsut = []
        self.virhe = virhe

    async def call_rpc(self, metodi, runko=None):
        self.kutsut.append((metodi, runko))
        if self.virhe:
            raise self.virhe
        return {"restart_required": False}


class RpcCallError(Exception):
    pass


class Vastaus:
    def __init__(self, tieto):
        self.tieto = tieto

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def json(self, content_type=None):
        return self.tieto


class Istunto:
    def __init__(self, vastaa_osoitteessa=None, mac=MAC12):
        self.osoite, self.mac, self.get_kutsut, self.post_kutsut = vastaa_osoitteessa, mac, [], []

    def get(self, url, timeout=None):
        self.get_kutsut.append(url)
        if self.osoite and self.osoite in url:
            return Vastaus({"mac": self.mac})
        raise OSError("ei yhteyttä")

    def post(self, url, json=None, timeout=None):
        self.post_kutsut.append((url, json))
        return Vastaus({})


def _ymp(monkeypatch, istunto):
    m = types.ModuleType("homeassistant.helpers.aiohttp_client")
    m.async_get_clientsession = lambda _h: istunto
    apu = types.ModuleType("homeassistant.helpers")
    apu.aiohttp_client = m
    for n, x in (("homeassistant", types.ModuleType("homeassistant")), ("homeassistant.helpers", apu), ("homeassistant.helpers.aiohttp_client", m)):
        monkeypatch.setitem(sys.modules, n, x)

    async def nopea(_s):
        return None
    monkeypatch.setattr(asyncio, "sleep", nopea)


def _h(rpc, istunto, monkeypatch, host=VANHA, muut=(), arp=""):
    _ymp(monkeypatch, istunto)
    paivitykset, reloadit = [], []
    entry = N(unique_id=MAC.replace(":", ""), data={"host": host}, entry_id="e1", runtime_data=N(rpc=N(device=rpc)) if rpc is not None else N(rpc=None))

    async def reload(i):
        reloadit.append(i)

    ce = N(async_entries=lambda d: [entry, *muut], async_update_entry=lambda e, data: paivitykset.append(data), async_reload=reload)
    hass = N(config_entries=ce, async_create_task=lambda c: asyncio.get_event_loop().create_task(c))
    h = hallinta.Hallinta(hass)
    monkeypatch.setattr(hallinta.Hallinta, "_arp_teksti", staticmethod(lambda: arp))
    return h, paivitykset, reloadit


def _aja(h, laitteet):
    async def a():
        r = await h._shelly_kiintea_ip({"laitteet": laitteet})
        await asyncio.sleep(0)
        return r
    return asyncio.run(a())


def test_asetus_varmistetaan_uudesta_osoitteesta_ennen_host_vaihtoa(monkeypatch):
    rpc, ist = Rpc(), Istunto(UUSI)
    h, paiv, rel = _h(rpc, ist, monkeypatch)
    r = _aja(h, [_laite()])
    assert r["tulokset"] == [{"id": "abc", "tulos": "asetettu"}]
    assert rpc.kutsut == [("WiFi.SetConfig", {"config": {"sta": {"ipv4mode": "static", "ip": UUSI, "netmask": "255.255.255.0", "gw": GW, "nameserver": GW}}})]
    assert paiv == [{"host": UUSI}] and ist.get_kutsut and UUSI in ist.get_kutsut[0]


def test_palautus_dhcp_ei_koske_muihin_asetuksiin(monkeypatch):
    rpc = Rpc()
    h, paiv, _ = _h(rpc, Istunto(), monkeypatch)
    r = _aja(h, [{"id": "abc", "mac": MAC, "palauta": True}])
    assert r["tulokset"] == [{"id": "abc", "tulos": "palautettu"}] and paiv == []
    assert rpc.kutsut == [("WiFi.SetConfig", {"config": {"sta": {"ipv4mode": "dhcp"}}})]


def test_ei_vastaa_uudessa_osoitteessa_yritetaan_palauttaa_dhcp_vanhassa(monkeypatch):
    rpc, ist = Rpc(), Istunto()
    h, paiv, _ = _h(rpc, ist, monkeypatch)
    r = _aja(h, [_laite()])
    assert r["tulokset"][0] == {"id": "abc", "tulos": "ei_varmistunut", "syy": "palautusta_yritetty"} and paiv == []   # 🔴 host ei vaihdu ilman varmistusta
    assert ist.post_kutsut and VANHA in ist.post_kutsut[0][0] and ist.post_kutsut[0][1] == {"config": {"sta": {"ipv4mode": "dhcp"}}}


def test_vaara_mac_uudessa_osoitteessa_ei_kelpaa(monkeypatch):
    h, paiv, _ = _h(Rpc(), Istunto(UUSI, mac="aabbccddeeff"), monkeypatch)
    assert _aja(h, [_laite()])["tulokset"][0]["tulos"] == "ei_varmistunut" and paiv == []


@pytest.mark.parametrize("muutos", [
    {"ip": "8.8.8.8"}, {"ip": "127.0.0.1"}, {"ip": "ei-ip"}, {"gw": "10.0.0.1"}, {"netmask": "255.0.255.0"}, {"netmask": ""}, {"ip": "192.168.7.0"}, {"ip": "192.168.7.255"},
    {"ip": GW}, {"nameserver": ""}, {"nameserver": "127.0.0.1"}, {"ip": "169.254.1.5", "gw": "169.254.1.1"},
])
def test_epakelvot_osoitteet_hylataan_ennen_laitekutsua(monkeypatch, muutos):
    rpc = Rpc()
    h, paiv, _ = _h(rpc, Istunto(UUSI), monkeypatch)
    r = _aja(h, [_laite(**muutos)])
    assert r["tulokset"][0]["tulos"] == "osoite_ei_kelpaa" and rpc.kutsut == [] and paiv == []


def test_arp_varattu_osoite_toisella_macilla(monkeypatch):
    arp = f"IP address HW type Flags HW address Mask Device\n{UUSI} 0x1 0x2 aa:bb:cc:dd:ee:ff * eth0\n"
    rpc = Rpc()
    h, _, _ = _h(rpc, Istunto(UUSI), monkeypatch, arp=arp)
    assert _aja(h, [_laite()])["tulokset"][0]["tulos"] == "varattu" and rpc.kutsut == []


def test_toisen_shelly_entryn_osoite_on_varattu(monkeypatch):
    rpc = Rpc()
    muu = N(unique_id="AABBCCDDEEFF", data={"host": UUSI}, entry_id="e2")
    h, _, _ = _h(rpc, Istunto(UUSI), monkeypatch, muut=[muu])
    assert _aja(h, [_laite()])["tulokset"][0]["tulos"] == "varattu" and rpc.kutsut == []


def test_ei_gen2_ei_loydy_ei_vastaa(monkeypatch):
    h, _, _ = _h(None, Istunto(UUSI), monkeypatch)
    assert _aja(h, [_laite()])["tulokset"][0]["tulos"] == "ei_tuettu"
    h, _, _ = _h(Rpc(), Istunto(UUSI), monkeypatch)
    assert _aja(h, [_laite(mac="112233445566")])["tulokset"][0]["tulos"] == "ei_loydy"
    rpc = Rpc(); rpc.initialized = False
    h, _, _ = _h(rpc, Istunto(UUSI), monkeypatch)
    assert _aja(h, [_laite()])["tulokset"][0]["tulos"] == "ei_vastaa" and rpc.kutsut == []


def test_laite_hylkaa_asetuksen(monkeypatch):
    h, paiv, _ = _h(Rpc(RpcCallError("x")), Istunto(UUSI), monkeypatch)
    r = _aja(h, [_laite()])
    assert r["tulokset"][0]["tulos"] == "hylatty" and paiv == []


def test_yhteyden_katkeaminen_asetuksen_aikana_varmistetaan(monkeypatch):
    """Laite vaihtaa osoitetta ennen vastausta: yhteysvirhe ei ole hylkäys, vaan varmistus ratkaisee."""
    h, paiv, _ = _h(Rpc(ConnectionResetError()), Istunto(UUSI), monkeypatch)
    assert _aja(h, [_laite()])["tulokset"][0]["tulos"] == "asetettu" and paiv == [{"host": UUSI}]


def test_yksi_virhe_ei_kaada_muita_eika_osoite_vuoda(monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)
    h, _, _ = _h(Rpc(), Istunto(UUSI), monkeypatch)
    r = _aja(h, [_laite(ip="8.8.8.8"), _laite(id="toinen")])
    assert [x["tulos"] for x in r["tulokset"]] == ["osoite_ei_kelpaa", "asetettu"]
    teksti = repr(r) + caplog.text
    assert UUSI not in teksti and VANHA not in teksti and MAC12 not in teksti.lower().replace(":", "") and GW not in teksti


def test_syote_ja_rajat():
    assert SI.siisti_laite({"id": "x", "mac": "ei-mac"}) is None and SI.siisti_laite({"mac": MAC}) is None and SI.siisti_laite("x") is None
    assert SI.siisti_laite({"id": "x", "mac": MAC, "palauta": "true"})["palauta"] is False   # vain totuusarvo true
    assert SI.siisti_laite({"id": "x", "mac": MAC, "palauta": True}) == {"id": "x", "mac": MAC12, "palauta": True}
    assert "shelly_kiintea_ip" in const.HALLINTA_TOIMINNOT and const.HALLINTA_VERSIO >= 88
    h = hallinta.Hallinta(N(config_entries=N()))
    for tyhja in ({}, {"laitteet": []}, {"laitteet": [{"id": "x"}]}):
        with pytest.raises(hallinta.Hylatty):
            asyncio.run(h._shelly_kiintea_ip(tyhja))
