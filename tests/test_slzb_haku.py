"""📡 SLZB-haku lähiverkosta (laitehaku.hae_slzb + radio_kartoita, HALLINTA 78) [Niko 18.12.2026: «En löydä slb anturia kytkettynä verkosta»].

Tunnistus pysmlightin tavalla: GET /ha_info → {"Info": {"model": "SLZB-…"}}. Pelkkä avoin portti ei riitä."""
import asyncio
import json
import types

from test_silta import _lataa, hallinta

L = _lataa("laitehaku")


def aja(c):
    return asyncio.run(c)


MR2 = json.dumps({"Info": {"model": "SLZB-MR2", "MAC": "AA:BB:CC:DD:EE:FF", "sw_version": "v3.2.4"}}).encode()


def test_tunnista_vain_slzb_malli():
    assert L.slzb_tunnista(MR2) == {"malli": "SLZB-MR2", "mac": "AA:BB:CC:DD:EE:FF", "versio": "v3.2.4", "piirit": {}, "roolit": {}, "nimi": None}
    assert L.slzb_tunnista(json.dumps({"Info": {"model": "slzb-06m"}}).encode())["malli"] == "slzb-06m"
    assert L.slzb_tunnista(json.dumps({"Info": {"model": "Router X"}}).encode()) is None   # muu laite, joka vastaa JSONilla
    assert L.slzb_tunnista(b"URL NOT FOUND") is None                                        # vanha laiteohjelmisto
    assert L.slzb_tunnista(b"<html>reititin</html>") is None
    assert L.slzb_tunnista(json.dumps({"Foo": 1}).encode()) is None
    assert L.slzb_tunnista(None) is None


def test_http_runko_vain_200():
    assert L.http_runko(b"HTTP/1.1 200 OK\r\nA: b\r\n\r\n{}") == b"{}"
    assert L.http_runko(b"HTTP/1.1 401 Unauthorized\r\n\r\n{}") is None
    assert L.http_runko(b"") is None


def test_ha_info_oikealla_paikallisella_palvelimella():
    async def kokeile():
        async def kasittele(lukija, kirjoittaja):
            pyynto = await lukija.read(500)
            assert pyynto.startswith(b"GET /ha_info HTTP/1.1")
            kirjoittaja.write(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n\r\n" + MR2)
            await kirjoittaja.drain()
            kirjoittaja.close()
        palvelin = await asyncio.start_server(kasittele, "127.0.0.1", 0)
        portti = palvelin.sockets[0].getsockname()[1]
        async with palvelin:
            return await L.slzb_ha_info("127.0.0.1", portti=portti), await L.slzb_ha_info("127.0.0.1", aikaraja=0.3, portti=1)
    t, ei = aja(kokeile())
    assert t["malli"] == "SLZB-MR2" and ei is None


def test_hae_slzb_avoin_portti_ei_riita_ja_molemmat_portit_tutkitaan():
    skannatut = []

    async def skanneri(osoitteet, portti, polku, kokeile=None):
        skannatut.append((portti, kokeile))
        return {6638: ["192.168.1.40", "192.168.1.9"], 7638: ["192.168.1.40", "192.168.1.77"]}[portti]

    async def tunnistaja(host):
        return {"malli": "SLZB-MR2", "mac": None, "versio": None} if host in ("192.168.1.40", "192.168.1.9") else None
    r = aja(L.hae_slzb([("192.168.1.5", 24)], skanneri, tunnistaja))
    assert [l["host"] for l in r["laitteet"]] == ["192.168.1.9", "192.168.1.40"]   # .77 avoin portti mutta ei SLZB
    assert [p for p, _ in skannatut] == [6638, 7638] and all(k is L._portti_auki for _, k in skannatut)
    assert r["aliverkot"] == ["192.168.1.0/24"] and r["skannattu"] == 253


def test_hae_slzb_vain_oma_yksityinen_aliverkko_ja_tunnetut_pois():
    kutsut = []

    async def skanneri(osoitteet, portti, polku, kokeile=None):
        kutsut.append(osoitteet)
        return []

    async def tunnistaja(host):
        return None
    r = aja(L.hae_slzb([("172.30.32.1", 23), ("8.8.8.8", 24), ("127.0.0.1", 24)], skanneri, tunnistaja))
    assert r == {"laitteet": [], "skannattu": 0, "aliverkot": []} and kutsut == []
    aja(L.hae_slzb([("192.168.1.5", 24)], skanneri, tunnistaja, ohita=("192.168.1.31",)))
    assert "192.168.1.31" not in kutsut[0] and "192.168.1.5" not in kutsut[0]


# ── radio_kartoita: milloin haku tehdään ──

def _h(hostit):
    hass = types.SimpleNamespace(config_entries=types.SimpleNamespace(async_entries=lambda d=None: []))
    h = hallinta.Hallinta(hass)

    async def ei_usb():
        return {}

    async def portti_auki(host, portti):
        return False

    async def tunnista(polku, *a):
        return None
    h._zigbee_usb_portit = ei_usb
    h._portti_auki = portti_auki
    h._tunnista_radio = tunnista
    h._radiohostit = lambda annettu: list(hostit)
    h.haut = []

    async def haku(tunnetut):
        h.haut.append(list(tunnetut))
        return {"laitteet": [{"host": "192.168.1.88", "malli": "SLZB-MR2", "mac": None, "versio": None}], "skannattu": 253, "aliverkot": ["192.168.1.0/24"]}
    h._slzb_haku = haku
    return h


def test_haku_vain_kun_ehdokkaita_ei_tai_kayttaja_painoi_etsi():
    h = _h([])
    t = aja(h._radio_kartoita({}))
    assert h.haut == [[]] and t["hostit"] == ["192.168.1.88"] and t["lahiverkkohaku"]["skannattu"] == 253
    assert {r["host"] for r in t["radiot"]} == {"192.168.1.88"}                    # löydetty host kartoitetaan kuten ennenkin
    h = _h(["192.168.1.31"])
    t = aja(h._radio_kartoita({}))
    assert h.haut == [] and t["lahiverkkohaku"] is None and t["hostit"] == ["192.168.1.31"]   # tunnettu host: ei skannausta
    h = _h(["192.168.1.31"])
    t = aja(h._radio_kartoita({"etsi": True}))
    assert h.haut == [["192.168.1.31"]] and t["hostit"] == ["192.168.1.31", "192.168.1.88"]


def test_piirit_radioiden_mukaan_ja_vain_kun_laite_kertoo():
    d = json.dumps({"Info": {"model": "SLZB-MR2", "radios": [{"chip_index": 0, "zb_hw": "EFR32MG21"}, {"chip_index": 1, "zb_hw": "CC2652P7"}, {"chip_index": 2}]}}).encode()
    assert L.slzb_tunnista(d)["piirit"] == {0: "EFR32MG21", 1: "CC2652P7"}
    assert L.slzb_tunnista(json.dumps({"Info": {"model": "SLZB-06", "zb_hw": "CC2652P"}}).encode())["piirit"] == {0: "CC2652P"}


def test_roolit_ja_thread_portti_vain_kun_molemmat_radiot_luetellaan():
    d = lambda *r: L.slzb_tunnista(json.dumps({"Info": {"model": "SLZB-MRW10U", "hostname": "SLZB-THREAD", "radios": list(r)}}).encode())
    kaksi = d({"chip_index": 0, "zb_type": 0}, {"chip_index": 1, "zb_type": 2})
    assert kaksi["roolit"] == {0: 0, 1: 2} and kaksi["nimi"] == "SLZB-THREAD"
    assert L.thread_rooli(kaksi, 7638) is True and L.thread_rooli(kaksi, 6638) is False
    assert L.thread_rooli(d({"chip_index": 0, "zb_type": 2}), 7638) is None and L.thread_rooli(None, 7638) is None
    assert d({"chip_index": "x", "zb_type": 2}, {"chip_index": 1})["roolit"] == {}


def test_ei_vastaa_kertoo_etta_laite_vastaa_ja_piirin():
    h = _h(["192.168.1.31"])
    kutsut = []

    async def tiedot(host):
        kutsut.append(host)
        return {"malli": "SLZB-MR2", "piirit": {0: "EFR32MG21", 1: "CC2652P7"}}
    h._slzb_tiedot = tiedot
    t = aja(h._radio_kartoita({}))
    rivit = {r["portti"]: r for r in t["radiot"]}
    assert kutsut == ["192.168.1.31"]                                  # yksi /ha_info per host
    assert rivit[6638]["tila"] == "ei_vastaa" and rivit[6638]["laite_vastaa"] is True and rivit[6638]["piiri"] == "EFR32MG21"
    assert rivit[7638]["piiri"] == "CC2652P7" and rivit[7638]["laite_malli"] == "SLZB-MR2"
    h2 = _h(["192.168.1.31"])

    async def ei(host):
        return None
    h2._slzb_tiedot = ei
    r = aja(h2._radio_kartoita({}))["radiot"][0]
    assert r["tila"] == "ei_vastaa" and "laite_vastaa" not in r and "piiri" not in r   # ei arvausta


# ── vanhat osoitteet (Niko 18.12.2026 klo 18.41) ──

def test_vanha_osoite_pois_kun_sama_mac_toisessa_osoitteessa():
    h = _h(["192.168.32.118", "192.168.68.103"])
    h._radio_macit = lambda: {"192.168.32.118": "aabbccddeeff"}

    async def tiedot(host):
        return {"malli": "SLZB-MR2", "mac": "AA:BB:CC:DD:EE:FF", "piirit": {}} if host == "192.168.68.103" else None
    h._slzb_tiedot = tiedot
    t = aja(h._radio_kartoita({}))
    assert t["hostit"] == ["192.168.68.103"] and {r["host"] for r in t["radiot"]} == {"192.168.68.103"}


def test_tuntematon_vanha_osoite_jaa_mutta_merkitaan_ei_tavoitettavissa():
    h = _h(["192.168.32.118", "192.168.68.103"])
    h._radio_macit = lambda: {"192.168.32.118": "112233445566"}        # eri laite: ei pudoteta

    async def tiedot(host):
        return {"malli": "SLZB-MR2", "mac": "AA:BB:CC:DD:EE:FF", "piirit": {}} if host == "192.168.68.103" else None
    h._slzb_tiedot = tiedot
    rivit = aja(h._radio_kartoita({}))["radiot"]
    vanhat = [r for r in rivit if r["host"] == "192.168.32.118"]
    assert len(vanhat) == 2 and all(r["ei_tavoitettavissa"] for r in vanhat)
    assert all(r.get("laite_vastaa") and "ei_tavoitettavissa" not in r for r in rivit if r["host"] == "192.168.68.103")


def test_radio_macit_entryista_ja_loydoista():
    flow = types.SimpleNamespace(handler="smlight", _host="192.168.68.103", unique_id="aa:bb:cc:dd:ee:ff")
    entry = types.SimpleNamespace(domain="smlight", data={"host": "192.168.32.118"}, unique_id="11:22:33:44:55:66")
    hass = types.SimpleNamespace(config_entries=types.SimpleNamespace(async_entries=lambda d=None: [entry], flow=types.SimpleNamespace(_progress={"x": flow})))
    h = hallinta.Hallinta(hass)
    assert h._radio_macit() == {"192.168.32.118": "112233445566", "192.168.68.103": "aabbccddeeff"}
