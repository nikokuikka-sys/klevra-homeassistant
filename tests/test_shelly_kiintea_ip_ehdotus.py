"""📌 Shelly kiinteän IP:n ehdotus (HALLINTA 97): vain luku, laitteen oma osoite ja tila, yhdyskäytävän antaa käyttäjä, fail-closed, ei muutoksia."""
import asyncio
import types
from types import SimpleNamespace as N

import pytest

from test_silta import _lataa, hallinta

const = _lataa("const")
SI = _lataa("shellyip")

MAC = "E4:B3:23:3F:89:60"
MAC12 = "e4b3233f8960"
OMA, GW = "192.168.7.41", "192.168.7.1"


def _pyynto(**kw):
    return {"id": "abc", "mac": MAC, "gw": GW, **kw}


class Rpc:
    initialized = True

    def __init__(self, tila=None, konf=None, virhe=None):
        self.tila = {"sta_ip": OMA, "status": "got ip"} if tila is None else tila
        self.konf = {"sta": {"ipv4mode": "dhcp", "ip": None, "netmask": None, "gw": None, "nameserver": None}} if konf is None else konf
        self.kutsut, self.virhe = [], virhe

    async def call_rpc(self, metodi, runko=None):
        self.kutsut.append((metodi, runko))
        if self.virhe:
            raise self.virhe
        return self.tila if metodi == "WiFi.GetStatus" else self.konf


def _h(rpc, monkeypatch, arp=""):
    entry = N(unique_id=MAC.replace(":", ""), data={"host": OMA}, entry_id="e1", runtime_data=N(rpc=N(device=rpc)) if rpc is not None else N(rpc=None))
    ce = N(async_entries=lambda d: [entry], async_update_entry=lambda *a, **k: pytest.fail("ei saa muuttaa"), async_reload=lambda *a: pytest.fail("ei saa ladata"))
    h = hallinta.Hallinta(N(config_entries=ce))
    monkeypatch.setattr(hallinta.Hallinta, "_arp_teksti", staticmethod(lambda: arp))
    return h


def _aja(h, laitteet):
    return asyncio.run(h._shelly_kiintea_ip_ehdotus({"laitteet": laitteet}))["tulokset"][0]


# ── puhdas laskenta ──
def test_dhcp_samassa_verkossa_antaa_ehdotuksen_oletuksilla():
    p = SI.siisti_ehdotuspyynto({"id": "abc", "mac": MAC, "gw": GW})
    assert p["netmask"] == "255.255.255.0" and p["nameserver"] == GW
    t, e, s = SI.laske_ehdotus({"sta_ip": OMA}, {"sta": {"ipv4mode": "dhcp"}}, p)
    assert t == SI.EHDOTUS and e == {"ip": OMA, "netmask": "255.255.255.0", "gw": GW, "nameserver": GW} and s is None


def test_jo_staattinen_ei_ehdoteta():
    p = SI.siisti_ehdotuspyynto(_pyynto())
    assert SI.laske_ehdotus({"sta_ip": OMA}, {"sta": {"ipv4mode": "static"}}, p)[:2] == (SI.JO_KIINTEA, None)


def test_epaselva_tila_ohitetaan():
    p = SI.siisti_ehdotuspyynto(_pyynto())
    for konf in (None, {}, {"sta": {}}, {"sta": {"ipv4mode": "jokin"}}, {"sta": {"ipv4mode": None}}):
        assert SI.laske_ehdotus({"sta_ip": OMA}, konf, p)[:2] == (SI.EI_VARMA, None), konf


def test_oma_osoite_puuttuu_tai_ei_yksityinen():
    p = SI.siisti_ehdotuspyynto(_pyynto())
    for tila in (None, {}, {"sta_ip": None}, {"sta_ip": "8.8.8.8"}, {"sta_ip": "169.254.1.2"}, {"sta_ip": "ei"}):
        assert SI.laske_ehdotus(tila, {"sta": {"ipv4mode": "dhcp"}}, p)[:2] == (SI.EI_OSOITETTA, None), tila


def test_yhdyskaytava_eri_verkossa_ohitetaan():
    p = SI.siisti_ehdotuspyynto(_pyynto(gw="192.168.9.1"))
    assert SI.laske_ehdotus({"sta_ip": OMA}, {"sta": {"ipv4mode": "dhcp"}}, p)[:2] == (SI.EI_SAMASSA_VERKOSSA, None)


def test_epakelpo_yhdyskaytava_peite_ja_dns():
    for kw, syy in ((_pyynto(gw=OMA), "osoite_ei_kayttokelpoinen"), (_pyynto(netmask="255.0.255.0"), "peite_ei_kelpaa"),
                    (_pyynto(nameserver="127.0.0.1"), "nimipalvelin_ei_kelpaa"), (_pyynto(gw="8.8.8.8"), "osoite_ei_yksityinen")):
        t, e, s = SI.laske_ehdotus({"sta_ip": OMA}, {"sta": {"ipv4mode": "dhcp"}}, SI.siisti_ehdotuspyynto(kw))
        assert (t, e, s) == (SI.OSOITE_EI_KELPAA, None, syy), kw


def test_arp_toisen_laitteen_mac_on_varattu_oma_mac_ei():
    p = SI.siisti_ehdotuspyynto(_pyynto())
    dhcp = {"sta": {"ipv4mode": "dhcp"}}
    assert SI.laske_ehdotus({"sta_ip": OMA}, dhcp, p, "aa:bb:cc:dd:ee:ff")[:2] == (SI.VARATTU, None)
    assert SI.laske_ehdotus({"sta_ip": OMA}, dhcp, p, MAC.lower())[0] == SI.EHDOTUS
    assert SI.laske_ehdotus({"sta_ip": OMA}, dhcp, p, "-")[0] == SI.EHDOTUS


def test_pyynnon_siivous():
    assert SI.siisti_ehdotuspyynto(None) is None and SI.siisti_ehdotuspyynto({"id": "", "mac": MAC}) is None
    assert SI.siisti_ehdotuspyynto({"id": "a", "mac": "xx"}) is None


# ── Hallinta ──
def test_ajo_lukee_vain_ja_antaa_ehdotuksen(monkeypatch):
    rpc = Rpc()
    t = _aja(_h(rpc, monkeypatch), [_pyynto()])
    assert t["tulos"] == "ehdotus" and t["ehdotus"]["ip"] == OMA and t["ehdotus"]["gw"] == GW and t["id"] == "abc"
    assert [k[0] for k in rpc.kutsut] == ["WiFi.GetStatus", "WiFi.GetConfig"], "vain lukukutsut"
    assert "mac" not in str(t).lower() and MAC12 not in str(t).lower()


def test_ajo_arp_varattu(monkeypatch):
    arp = f"IP address HW type Flags HW address Mask Device\n{OMA} 0x1 0x2 aa:bb:cc:dd:ee:ff * eth0\n"
    assert _aja(_h(Rpc(), monkeypatch, arp), [_pyynto()])["tulos"] == "varattu"


def test_ajo_virhetilat(monkeypatch):
    assert _aja(_h(None, monkeypatch), [_pyynto()])["tulos"] == "ei_tuettu"
    r = Rpc(); r.initialized = False
    assert _aja(_h(r, monkeypatch), [_pyynto()])["tulos"] == "ei_vastaa"
    assert _aja(_h(Rpc(virhe=RuntimeError("x")), monkeypatch), [_pyynto()])["tulos"] == "syy_ei_selvinnyt"
    assert _aja(_h(Rpc(), monkeypatch), [_pyynto(mac="a1b2c3d4e5f6")])["tulos"] == "ei_loydy"


def test_ajo_aikakatkaisu(monkeypatch):
    class Hidas(Rpc):
        async def call_rpc(self, metodi, runko=None):
            raise asyncio.TimeoutError()
    assert _aja(_h(Hidas(), monkeypatch), [_pyynto()])["tulos"] == "ei_vastaa"


def test_ajo_hylkaa_tyhjan(monkeypatch):
    h = _h(Rpc(), monkeypatch)
    for tyhja in ({}, {"laitteet": []}, {"laitteet": [{"id": "", "mac": "x"}]}):
        with pytest.raises(hallinta.Hylatty):
            asyncio.run(h._shelly_kiintea_ip_ehdotus(tyhja))


def test_toiminto_rekisteroity():
    assert "shelly_kiintea_ip_ehdotus" in const.HALLINTA_TOIMINNOT
