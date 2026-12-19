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
    assert t == SI.EHDOTUS and e == {"ip": OMA, "netmask": "255.255.255.0", "gw": GW, "nameserver": GW, "lahde": "kayttaja"} and s is None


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


# ── HA:n omat verkkotiedot (Niko 19.12.2026): gw, peite ja DNS haetaan HA:lta, käyttäjän gw on varakeino ──
def _liit(osoite="192.168.7.5/24", gw=GW, dns=("192.168.7.2", "8.8.8.8")):
    return {"osoite": osoite, "gw": gw, "dns": list(dns)}


def _ha_pyynto():
    return SI.siisti_ehdotuspyynto({"id": "abc", "mac": MAC})


def _ha(liittymat, tila=None):
    return SI.laske_ehdotus({"sta_ip": tila or OMA}, {"sta": {"ipv4mode": "dhcp"}}, _ha_pyynto(), None, liittymat)


def test_ha_verkkotiedot_taydentavat_ehdotuksen_ilman_kayttajan_gw():
    assert _ha_pyynto()["gw"] == ""
    t, e, s = _ha([_liit()])
    assert t == SI.EHDOTUS and s is None
    assert e == {"ip": OMA, "netmask": "255.255.255.0", "gw": GW, "nameserver": "192.168.7.2", "lahde": "ha"}


def test_ha_peite_tulee_etuliitteesta_ja_dns_oletus_on_gw():
    t, e, _ = _ha([_liit("10.0.0.5/16", "10.0.0.1", ())], tila="10.0.1.7")
    assert t == SI.EHDOTUS and e["netmask"] == "255.255.0.0" and e["nameserver"] == "10.0.0.1" and e["lahde"] == "ha"


def test_ha_dns_ohittaa_loopbackin_ja_roskan():
    _, e, _ = _ha([_liit(dns=("127.0.0.1", "ei", "192.168.7.9"))])
    assert e["nameserver"] == "192.168.7.9"


def test_ha_ei_tietoja_kysy_kasin():
    for liit in (None, [], "x", [{}], [_liit(gw="")], [_liit(osoite="roska")], [_liit(gw="8.8.8.8")], [_liit(osoite="8.8.8.8/24", gw="8.8.8.1")]):
        assert _ha(liit)[:3] == (SI.KYSY_KASIN, None, "ei_verkkotietoja"), liit


def test_ha_useita_liittymia_kysy_kasin_kun_ei_yksiselitteinen():
    a, b = _liit(), _liit("192.168.7.9/24", "192.168.7.1")
    assert _ha([a, b])[:3] == (SI.KYSY_KASIN, None, "useita_liittymia")
    t, e, _ = _ha([a, _liit("10.1.1.5/24", "10.1.1.1")])
    assert t == SI.EHDOTUS and e["gw"] == GW


def test_ha_yksi_liittyma_eri_verkossa_ohittaa_laitteen():
    assert _ha([_liit("10.1.1.5/24", "10.1.1.1")])[:3] == (SI.EI_SAMASSA_VERKOSSA, None, None)


def test_kayttajan_gw_ohittaa_ha_tiedot():
    p = SI.siisti_ehdotuspyynto(_pyynto())
    t, e, _ = SI.laske_ehdotus({"sta_ip": OMA}, {"sta": {"ipv4mode": "dhcp"}}, p, None, [_liit(gw="192.168.7.254")])
    assert t == SI.EHDOTUS and e["gw"] == GW and e["lahde"] == "kayttaja"


def test_ha_varattu_osoite_estaa_ehdotuksen():
    t = SI.laske_ehdotus({"sta_ip": OMA}, {"sta": {"ipv4mode": "dhcp"}}, _ha_pyynto(), "aa:bb:cc:dd:ee:ff", [_liit()])
    assert t[:2] == (SI.VARATTU, None)


def _supervisor_fake(monkeypatch, info=None, virhe=None):
    from test_silta import _lataa as lataa
    ey = lataa("etayhteys")

    async def _info():
        if virhe:
            raise virhe
        return info

    monkeypatch.setattr(ey, "_supervisor", lambda hass: N(network=N(info=_info)))


def _if(osoite="192.168.7.5/24", gw=GW, ns=("192.168.7.2",), enabled=True, connected=True, v4=True):
    ipv4 = N(address=[osoite], gateway=gw, nameservers=list(ns)) if v4 else None
    return N(enabled=enabled, connected=connected, ipv4=ipv4)


def test_hallinta_hakee_verkkotiedot_supervisorilta(monkeypatch):
    _supervisor_fake(monkeypatch, N(interfaces=[_if(), _if(enabled=False, osoite="192.168.7.9/24"), _if(connected=False, osoite="192.168.7.8/24"), _if(v4=False)]))
    t = _aja(_h(Rpc(), monkeypatch), [{"id": "abc", "mac": MAC}])
    assert t["tulos"] == "ehdotus" and t["ehdotus"]["gw"] == GW and t["ehdotus"]["lahde"] == "ha" and t["ehdotus"]["nameserver"] == "192.168.7.2"


def test_hallinta_supervisor_virhe_kysy_kasin(monkeypatch):
    _supervisor_fake(monkeypatch, virhe=RuntimeError("ei"))
    t = _aja(_h(Rpc(), monkeypatch), [{"id": "abc", "mac": MAC}])
    assert t["tulos"] == "kysy_kasin" and t.get("ehdotus") is None and t.get("syy") == "ei_verkkotietoja"


def test_hallinta_ei_kysy_supervisorilta_kun_kayttaja_antoi_gw(monkeypatch):
    _supervisor_fake(monkeypatch, virhe=AssertionError("ei saa kutsua"))
    t = _aja(_h(Rpc(), monkeypatch), [{"id": "abc", "mac": MAC, "gw": GW}])
    assert t["tulos"] == "ehdotus" and t["ehdotus"]["lahde"] == "kayttaja"
