"""🌐 Verkko-osoitteet oikealla Home Assistantilla: rekisterit, haku vain tarvittaessa, ei MACia, ei lokia, vain omistaja."""
import asyncio
import json
import logging
from types import SimpleNamespace as N

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.helpers import area_registry as ar, device_registry as dr
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.klevra import ipvahti, laitehaku
from custom_components.klevra.hallinta import Hallinta

MACIT = {n: f"AABBCC0000{n:02d}" for n in (10, 20, 30, 40, 50)}


@pytest.fixture(autouse=True)
def _omat(enable_custom_integrations):
    return


class Rpc:
    initialized, status = True, {}

    def __init__(self, ip, tila):
        self.ip, self.tila, self.kutsut = ip, tila, []

    async def call_rpc(self, m, p=None):
        self.kutsut.append(m)
        return {"WiFi.GetStatus": {"sta_ip": self.ip, "ssid": "Verkko", "rssi": -60}, "WiFi.GetConfig": {"sta": {"ssid": "Verkko", "ipv4mode": self.tila}}}[m]


@pytest.fixture
def koti(hass, monkeypatch):
    k = N(rpc=[], haut=0, verkossa={}, muualla={}, arp="", nyt=0, enintaan=0, h=Hallinta(hass))
    alue = ar.async_get(hass).async_create("Eteinen")

    def lisaa(n, ip, rpc=None, **data):
        e = MockConfigEntry(domain="shelly", title=f"Laite {n}", unique_id=MACIT[n], data={"host": ip, **data})
        e.add_to_hass(hass)
        d = dr.async_get(hass).async_get_or_create(config_entry_id=e.entry_id, identifiers={("shelly", MACIT[n])}, connections={(dr.CONNECTION_NETWORK_MAC, dr.format_mac(MACIT[n]))}, name=f"Laite {n}")
        dr.async_get(hass).async_update_device(d.id, area_id=alue.id)
        if rpc:
            e.runtime_data = N(rpc=N(device=Rpc(ip, rpc)))
            k.rpc.append(e.runtime_data.rpc.device)
            e.mock_state(hass, ConfigEntryState.LOADED)
        return d

    async def info(host, *a, **kw):
        p = kw.get("portti", 80)
        k.kysytyt.append(host)
        k.nyt += 1
        k.enintaan = max(k.enintaan, k.nyt)
        await asyncio.sleep(0)
        k.nyt -= 1
        return k.verkossa.get(host if p == 80 else f"{host}:{p}")

    async def hae(alueet, *a, **kw):
        k.haut += 1
        return k.muualla

    async def aliverkot(_h):
        return [("192.168.1.5", 24)]

    k.lisaa, k.kysytyt = lisaa, []
    monkeypatch.setattr(laitehaku, "shelly_info", info)
    monkeypatch.setattr(laitehaku, "hae_shelly_macit", hae)
    monkeypatch.setattr(ipvahti, "aliverkot", aliverkot)
    monkeypatch.setattr(Hallinta, "_arp_teksti", staticmethod(lambda: k.arp))
    yield k
    for e in hass.config_entries.async_entries("shelly"):
        e.mock_state(hass, ConfigEntryState.NOT_LOADED)   # aioshelly puuttuu testiympäristöstä: purku ei saa ladata integraatiota


async def _aja(k):
    ok, t = await k.h.suorita("verkko_osoitteet", {})
    assert ok, t
    return t["verkko_osoitteet"], {x["nimi"]: x for x in t["verkko_osoitteet"]["laitteet"]}


async def test_kaikki_kunnossa_ei_hakua(hass, koti):
    d = koti.lisaa(10, "192.168.1.10", "static")
    koti.lisaa(20, "192.168.0.20", "dhcp")
    koti.lisaa(30, "192.168.0.30", sleep_period=3600)
    m = MockConfigEntry(domain="vallox", title="Ilmanvaihto", data={"host": "192.168.1.40"})
    m.add_to_hass(hass)
    koti.verkossa = {"192.168.1.10": MACIT[10].lower(), "192.168.0.20": MACIT[20].lower()}
    v, l = await _aja(koti)
    assert koti.haut == 0 and v["haku"] == "ei_tarvittu" and v["alueet"] == ["192.168.1.0/24"]
    assert "192.168.0.30" not in koti.kysytyt and l["Laite 30"]["nukkuu"] and l["Laite 30"]["ongelmat"] == [] and l["Laite 30"]["vastaa"] is None
    a, b = l["Laite 10"], l["Laite 20"]
    assert (a["laite_id"], a["huone"], a["kiintea"], a["rssi"], a["wifi"], a["ha_alue"]) == (d.id, "Eteinen", True, -60, "Verkko", True)
    assert (b["kiintea"], b["ha_alue"], b["vastaa"], b["ongelmat"]) == (False, False, True, [])
    assert l["Ilmanvaihto"]["ip"] == "192.168.1.40" and l["Ilmanvaihto"]["laji"] == "muu" and l["Ilmanvaihto"]["kiintea"] is None
    assert {x for r in koti.rpc for x in r.kutsut} == {"WiFi.GetStatus", "WiFi.GetConfig"}


async def test_siirtynyt_toinen_laite_ja_sama_osoite(hass, koti, caplog):
    caplog.set_level(logging.DEBUG, "custom_components.klevra")
    koti.lisaa(10, "192.168.1.10", "dhcp")
    koti.lisaa(20, "192.168.1.10")
    koti.lisaa(40, "192.168.1.40")
    koti.lisaa(50, "192.168.1.50")
    koti.verkossa = {"192.168.1.10": MACIT[10].lower()}
    koti.muualla = {"192.168.0.77": MACIT[20].lower(), "192.168.1.10": MACIT[10].lower()}
    koti.arp = "IP HW Flags MAC Mask Dev\n192.168.1.50 0x1 0x2 de:ad:be:ef:00:01 * eth0\n"
    ennen = [dict(e.data) for e in hass.config_entries.async_entries("shelly")]
    v, l = await _aja(koti)
    assert koti.haut == 1 and v["haku"] == "tehty"
    assert l["Laite 10"]["ongelmat"] == ["sama_osoite"]
    assert l["Laite 20"]["ongelmat"] == ["sama_osoite", "toinen_laite", "osoite_muuttunut"] and l["Laite 20"]["uusi_ip"] == "192.168.0.77"
    assert l["Laite 40"]["ongelmat"] == ["ei_vastaa"] and l["Laite 50"]["ongelmat"] == ["toinen_laite_ehka"]
    assert [dict(e.data) for e in hass.config_entries.async_entries("shelly")] == ennen
    teksti = json.dumps(v).lower().replace(":", "")
    assert "aabbcc" not in teksti and "deadbeef" not in teksti
    omat = [r.getMessage() for r in caplog.records if r.name.startswith("custom_components.klevra")]
    assert not any("192.168." in x for x in omat)


async def test_rajattu_jako_ja_virhe_eivat_vuoda(hass, koti, monkeypatch, caplog):
    koti.lisaa(10, "192.168.1.10")
    assert await Hallinta(hass, jaettu=lambda e: True).suorita("verkko_osoitteet", {}) == (False, {"syy": "vain_omistaja"})

    async def rikki(*a, **kw):
        raise OSError("yhteys 192.168.1.10 katkesi")

    monkeypatch.setattr(laitehaku, "shelly_info", rikki)
    assert await koti.h.suorita("verkko_osoitteet", {}) == (False, {"syy": "osoitteita_ei_saatu"}) and "192.168.1.10" not in caplog.text


async def test_toisen_shellyn_takana(hass, koti):
    """Toistin ja kaksi sen takana olevaa: sama osoite, omat portit. Ei ristiriitaa, ei hakua, ei kiinteää osoitetta."""
    koti.lisaa(10, "192.168.1.10", "dhcp")
    koti.lisaa(20, "192.168.1.10", "static", port=8001)
    koti.lisaa(30, "192.168.1.10", port=8002)
    koti.verkossa = {"192.168.1.10": MACIT[10].lower(), "192.168.1.10:8001": MACIT[20].lower()}
    koti.arp = "IP HW Flags MAC Mask Dev\n192.168.1.10 0x1 0x2 aa:bb:cc:00:00:10 * eth0\n"
    v, l = await _aja(koti)
    a, b, c = l["Laite 10"], l["Laite 20"], l["Laite 30"]
    assert (a["portti"], a["kautta"], a["ongelmat"], a["kiinnitettavissa"]) == (80, False, [], True)
    assert (b["portti"], b["kautta"], b["ongelmat"], b["vastaa"]) == (8001, True, [], True) and (b["kiintea"], b["kiinnitettavissa"], b["palautettavissa"]) == (None, False, False)
    assert c["ongelmat"] == ["ei_vastaa"] and koti.haut == 0


async def test_keskeytynyt_haku(hass, koti, monkeypatch):
    koti.lisaa(10, "192.168.1.10")

    async def hidas(*a, **kw):
        await asyncio.sleep(5)

    from custom_components.klevra import verkkoosoitteet as VO
    monkeypatch.setattr(VO, "HAKU_AIKARAJA", 0.01)
    monkeypatch.setattr(laitehaku, "hae_shelly_macit", hidas)
    v, l = await _aja(koti)
    assert v["haku"] == "kesken" and l["Laite 10"]["ongelmat"] == [] and l["Laite 10"]["vastaa"] is False


async def test_vastaamattomat_kysytaan_rinnakkain(hass, koti):
    for i, n in enumerate(MACIT):
        koti.lisaa(n, f"192.168.1.{n}")
    for i in range(40):
        MockConfigEntry(domain="shelly", title=f"Muu {i}", unique_id=f"DDEEFF0000{i:02d}", data={"host": f"192.168.1.{100 + i}"}).add_to_hass(hass)
    await _aja(koti)
    from custom_components.klevra import verkkoosoitteet as VO
    assert 12 <= koti.enintaan <= VO.KYSELYITA
