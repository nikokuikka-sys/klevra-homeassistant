"""Thread-radion tunnistus radiokartoituksessa (Niko 18.12.2026, Home 10; E1a).

Spinel-koe tehdään universal-silabs-flasherin SpinelProtocolilla (vain luku). Ei arvausta: kirjasto puuttuu, ei vastausta
tai versio ei ole OpenThread → ei Thread-riviä. Koetta ei tehdä käytössä olevalle, Z-Wave JS:n käyttämälle eikä suljetulle portille.
"""
import asyncio
import json
import sys
import types

import pytest
from test_silta import hallinta


class _Versio:
    def __init__(self, s):
        self.orig_version = s


def _flasher(vastaus):
    """Korvaa universal_silabs_flasher.flasher.Flasher; `vastaus` (nopeus → versio tai poikkeus)."""
    koetut = []

    class Flasher:
        def __init__(self, *, device, **kw):
            self.device = device

        async def probe_spinel(self, baud):
            koetut.append((self.device, baud))
            v = vastaus(baud)
            if isinstance(v, Exception):
                raise v
            return types.SimpleNamespace(version=_Versio(v), baudrate=baud, continue_probing=False)

    paketti = types.ModuleType("universal_silabs_flasher")
    moduuli = types.ModuleType("universal_silabs_flasher.flasher")
    moduuli.Flasher = Flasher
    return {"universal_silabs_flasher": paketti, "universal_silabs_flasher.flasher": moduuli}, koetut


def _h(zha=(), zwave=()):
    def entries(d=None):
        if d == "zwave_js":
            return [types.SimpleNamespace(entry_id="z", data={"socket_path": p}) for p in zwave]
        return []
    hass = types.SimpleNamespace(config_entries=types.SimpleNamespace(async_entries=entries))
    h = hallinta.Hallinta(hass)

    async def ei_usb():
        return {}
    h._zigbee_usb_portit = ei_usb
    h.RADIO_UUSINTA_S = 0

    async def ei_tietoja(_host):
        return None
    h._slzb_tiedot = ei_tietoja
    h._radiohostit = lambda annettu: ["192.168.1.31"]
    return h


def _kartoita(h, auki=(6638, 7638), zigbee=()):
    async def portti_auki(host, portti):
        return portti in auki

    async def tunnista(polku, *a):
        return ("ezsp", 115200) if any(polku.endswith(str(p)) for p in zigbee) else None
    h._portti_auki = portti_auki
    h._tunnista_radio = tunnista
    return asyncio.run(h._radio_kartoita({}))


def test_openthread_rcp_tunnistetaan_threadiksi(monkeypatch):
    moduulit, koetut = _flasher(lambda b: "SL-OPENTHREAD/2.2.2.0_GitHub-91fa1f455")
    for k, v in moduulit.items():
        monkeypatch.setitem(sys.modules, k, v)
    t = _kartoita(_h(), zigbee=(7638,))
    rivit = {r["portti"]: r for r in t["radiot"]}
    assert rivit[7638]["tila"] == "zigbee" and not rivit[7638].get("thread")
    assert rivit[6638]["thread"] is True and rivit[6638]["thread_nopeus"] == 460800
    assert rivit[6638]["thread_versio"].startswith("SL-OPENTHREAD")
    assert rivit[6638]["tila"] == "ei_zigbee" and rivit[6638]["zigbee"] is False  # Zigbee-ehdotukset eivät muutu
    assert koetut == [("socket://192.168.1.31:6638", 460800)]  # Zigbee-radiolle ei Spinel-koetta


def test_ei_openthreadia_ei_thread_riviä(monkeypatch):
    moduulit, _ = _flasher(lambda b: "JOKIN-MUU/1.0")
    for k, v in moduulit.items():
        monkeypatch.setitem(sys.modules, k, v)
    t = _kartoita(_h())
    assert all(not r.get("thread") for r in t["radiot"])


def test_ei_vastausta_tai_virhe_ei_arvausta(monkeypatch):
    moduulit, _ = _flasher(lambda b: asyncio.TimeoutError())
    for k, v in moduulit.items():
        monkeypatch.setitem(sys.modules, k, v)
    t = _kartoita(_h())
    assert all(not r.get("thread") and r["tila"] == "ei_zigbee" for r in t["radiot"])


def test_kirjasto_puuttuu_ei_kaada_eika_arvaa(monkeypatch):
    monkeypatch.setitem(sys.modules, "universal_silabs_flasher", None)
    monkeypatch.setitem(sys.modules, "universal_silabs_flasher.flasher", None)
    t = _kartoita(_h())
    assert all(not r.get("thread") and r["tila"] == "ei_zigbee" for r in t["radiot"])


def test_kaytossa_oleva_ja_suljettu_portti_ei_koeta(monkeypatch):
    moduulit, koetut = _flasher(lambda b: "SL-OPENTHREAD/2.2.2.0")
    for k, v in moduulit.items():
        monkeypatch.setitem(sys.modules, k, v)
    # Z-Wave JS käyttää 6638:aa, 7638 on kiinni → ei yhtään Spinel-koetta.
    t = _kartoita(_h(zwave=("tcp://192.168.1.31:6638",)), auki=(6638,))
    assert koetut == [] and all(not r.get("thread") for r in t["radiot"])


def _kaksi_laitetta(monkeypatch, nimi_ratkeaa=True, macit=None):
    """Kodin tapaus 23.12.2026: vanha 10.0.0.5 (nimellä, Zigbee 7638 + Z-Wave 6638), uusi 10.0.0.6 (Thread 7638)."""
    from test_radioosoite import R

    moduulit, spinel = _flasher(lambda b: "SL-OPENTHREAD/2.2.2.0")
    for k, v in moduulit.items():
        monkeypatch.setitem(sys.modules, k, v)
    h = _h(zwave=("tcp://slzb-mrw10u.local:6638",))
    h._zha_polut = lambda: ["socket://slzb-mrw10u.local:7638"]
    h._radiohostit = lambda annettu: ["10.0.0.6", "10.0.0.5"]

    async def tiedot(_h):
        return {"malli": "SLZB-MRW10U"}
    h._slzb_tiedot = tiedot
    ro = R.RadioOsoite(h.hass)
    ro._laitteet = lambda: []

    async def osoitteet(nimet):
        return {n: ["10.0.0.5"] for n in nimet} if nimi_ratkeaa else {}

    async def lue(o):
        return {k: v for k, v in (macit or {}).items() if k in o}
    ro._osoitteet, ro._macit = osoitteet, lue
    async def samat():
        return []
    ro.ilmoita_samannimiset = samat                                         # testattu erikseen (test_radioosoite.py)
    ro.muisti, ro.muistipolut = {"zha": "aa:bb:cc:00:00:01"}, {"zha": "socket://slzb-mrw10u.local:7638"}
    h._radioosoite = lambda: ro
    koetut = []

    async def auki(host, portti):
        koetut.append((host, portti))
        return portti == 7638
    h._portti_auki = auki

    async def tunnista(polku, *a):
        return None
    h._tunnista_radio = tunnista
    return h, koetut, spinel


def test_koti_kartoitus_loytaa_uuden_threadin_eika_koske_vanhaan(monkeypatch):
    h, koetut, spinel = _kaksi_laitetta(monkeypatch)
    rivit = {(r["host"], r["portti"]): r for r in asyncio.run(h._radio_kartoita({}))["radiot"]}
    assert rivit[("10.0.0.5", 7638)]["tila"] == "zha_kayttaa" and rivit[("10.0.0.5", 6638)]["tila"] == "zwave_kayttaa"
    assert rivit[("10.0.0.6", 7638)]["thread"] is True and rivit[("10.0.0.6", 7638)]["thread_nopeus"] == 460800
    assert {k for k, _p in koetut} == {"10.0.0.6"} and spinel == [("socket://10.0.0.6:7638", 460800)]


def test_nimi_ei_ratkea_vanhaan_ei_silti_kosketa(monkeypatch):
    # 🔴 Ennen: jos nimi ei ratkennut juuri silloin, kartoitus koetti käytössä olevat Zigbee- ja Z-Wave-portit.
    h, koetut, _s = _kaksi_laitetta(monkeypatch, False, {"10.0.0.5": "aabbcc000001", "10.0.0.6": "aabbcc000002"})
    asyncio.run(h._radio_kartoita({}))
    assert not any(k == "10.0.0.5" for k, _p in koetut)
    h, koetut, spinel = _kaksi_laitetta(monkeypatch, False)
    asyncio.run(h._radio_kartoita({}))
    assert koetut == [] and spinel == []


def test_roolin_vaihto_ja_thread_estyvat_vanhassa_vaikka_nimi_osoittaa_uuteen(monkeypatch):
    import pytest
    from test_radioosoite import R

    for nimi_ratkeaa in (True, False):
        h, _k, spinel = _kaksi_laitetta(monkeypatch, nimi_ratkeaa, {"10.0.0.5": "aabbcc000001", "10.0.0.6": "aabbcc000002"})
        ro = h._radioosoite()

        async def uuteen(nimet, r=nimi_ratkeaa):
            return {n: ["10.0.0.6"] for n in nimet} if r else {}
        ro._osoitteet = uuteen
        ro.muisti["zwave"], ro.muistipolut["zwave"] = "aa:bb:cc:00:00:01", "tcp://slzb-mrw10u.local:6638"
        assert ("10.0.0.5", 6638) in asyncio.run(h._kaytossa_ip(h._zwave_polut(), ["10.0.0.5"]))
        h.hass.config = types.SimpleNamespace(components={"hassio"})
        h.hass.data = {}
        with pytest.raises(hallinta.Hylatty, match="thread_portti_kaytossa"):
            asyncio.run(h._thread_asenna({"host": "10.0.0.5", "portti": 7638, "nopeus": 460800, "vahvistettu": True}))
        assert spinel == []
    assert R.mac_avain("aa:bb:cc:00:00:01") == "aabbcc000001"


def _roolit(*roolit):
    from klevra import laitehaku

    return laitehaku.slzb_tunnista(json.dumps({"Info": {"model": "SLZB-MRW10U", "hostname": "slzb-thread", "radios": [
        {"chip_index": i, "zb_type": t} for i, t in roolit]}}).encode())


def test_laitteen_oma_thread_rooli_riittaa_eika_radioon_kosketa(monkeypatch):
    # Niko 23.12.2026: slzb-thread.local, radio 2 «Thread to remote OTBR» (TI), 7638. Haku nimellä ei löytänyt sitä.
    h, koetut, spinel = _kaksi_laitetta(monkeypatch)
    h._radiohostit = lambda annettu: ["slzb-thread.local", "10.0.0.6", "10.0.0.5"]
    ro, zigbee = h._radioosoite(), []

    async def osoitteet(nimet):
        return {n: ["10.0.0.6" if n == "slzb-thread.local" else "10.0.0.5"] for n in nimet}
    ro._osoitteet = osoitteet

    async def tiedot(_h):
        return _roolit((0, 0), (1, 2))
    h._slzb_tiedot = tiedot

    async def tunnista(polku, *a):
        zigbee.append(polku)
        return None
    h._tunnista_radio = tunnista
    radiot = asyncio.run(h._radio_kartoita({"host": "slzb-thread.local"}))["radiot"]
    rivi = [r for r in radiot if r["portti"] == 7638 and r["host"] != "10.0.0.5"]
    assert len(rivi) == 1 and rivi[0]["host"] == "10.0.0.6" and rivi[0]["thread"] is True and rivi[0]["thread_nopeus"] == 460800
    assert spinel == [] and zigbee == []                                   # 6638 on kiinni, 7638:n rooli tiedetään


@pytest.mark.parametrize("liitetty", [False, True])
def test_laitteen_omaan_border_routeriin_ei_kosketa(monkeypatch, liitetty):
    """SLZB:n oma border router (zb_type 8): porttia ei avata eikä kokeita tehdä, ja rivi tarjoaa liittämisen, kunnes se on tehty."""
    from klevra import thread as T

    h, koetut, spinel = _kaksi_laitetta(monkeypatch)
    h._radiohostit = lambda annettu: ["10.0.0.6"]
    monkeypatch.setattr(T, "muu_otbr", lambda _h: liitetty)
    avatut = []

    async def tiedot(_h):
        return _roolit((0, 0), (1, 8))
    h._slzb_tiedot = tiedot

    async def auki(host, portti):
        avatut.append(portti)
        return False
    h._portti_auki = auki
    r = {x["portti"]: x for x in asyncio.run(h._radio_kartoita({}))["radiot"]}
    assert r[7638]["thread"] is True and r[7638]["oma_otbr"] is True and r[7638]["thread_kaytossa"] is liitetty
    assert avatut == [6638] and spinel == [] and "oma_otbr" not in r[6638]


def test_epavarma_portti_kysytaan_spinelilla_ennen_zigbeeta(monkeypatch):
    h, _k, spinel = _kaksi_laitetta(monkeypatch)
    zigbee = []

    async def tiedot(_h):
        return _roolit((0, 2))
    h._slzb_tiedot = tiedot

    async def tunnista(polku, *a):
        zigbee.append(polku)
        return None
    h._tunnista_radio = tunnista
    radiot = asyncio.run(h._radio_kartoita({}))["radiot"]
    assert next(r for r in radiot if (r["host"], r["portti"]) == ("10.0.0.6", 7638))["thread"] is True
    assert spinel == [("socket://10.0.0.6:7638", 460800)] and zigbee == []


def test_spinel_uusitaan_kerran(monkeypatch):
    kerrat = []

    def vastaus(b):
        kerrat.append(b)
        return asyncio.TimeoutError() if len(kerrat) == 1 else "OPENTHREAD/1.4; CC13XX_CC26XX; Sep  1 2026"
    moduulit, _ = _flasher(vastaus)
    for k, v in moduulit.items():
        monkeypatch.setitem(sys.modules, k, v)
    assert asyncio.run(_h()._tunnista_thread("socket://10.0.0.6:7638"))[0] == "thread" and len(kerrat) == 2


def _otbr_kaytossa(monkeypatch, radio):
    from klevra import thread

    async def kaytossa(_hass, asiakas=None):
        if isinstance(radio, Exception):
            raise radio
        return radio
    monkeypatch.setattr(thread, "kaytossa", kaytossa)


def test_otbrn_radiota_ei_koeta(monkeypatch):
    moduulit, spinel = _flasher(lambda b: "OPENTHREAD/1.4; CC13XX_CC26XX")
    for k, v in moduulit.items():
        monkeypatch.setitem(sys.modules, k, v)
    _otbr_kaytossa(monkeypatch, {("192.168.1.31", 7638): 460800})
    h, koetut, haettu = _h(), [], []

    async def auki(host, portti):
        koetut.append((host, portti))
        return False
    h._portti_auki = auki

    async def haku(tunnetut):
        haettu.append(list(tunnetut))
        return {"laitteet": [], "skannattu": 0, "aliverkot": []}
    h._slzb_haku = haku
    r = {x["portti"]: x for x in asyncio.run(h._radio_kartoita({"etsi": True}))["radiot"]}
    assert r[7638]["thread"] is True and r[7638]["thread_kaytossa"] is True and r[7638]["thread_nopeus"] == 460800
    assert koetut == [("192.168.1.31", 6638)] and spinel == [] and haettu == [["192.168.1.31"]]


def test_otbrn_radio_ei_selvilla_ei_koeta_mitaan(monkeypatch):
    import pytest
    from klevra import thread

    _otbr_kaytossa(monkeypatch, thread.ThreadVirhe("thread_tila_ei_selvilla"))
    h, koetut = _h(), []

    async def auki(*a):
        koetut.append(a)
        return True
    h._portti_auki = auki
    with pytest.raises(hallinta.Hylatty, match="thread_tila_ei_selvilla"):
        asyncio.run(h._radio_kartoita({}))
    assert koetut == []


def test_uusi_painallus_ei_koeta_otbrn_omaa_radiota(monkeypatch):
    from klevra import thread

    moduulit, spinel = _flasher(lambda b: asyncio.TimeoutError())
    for k, v in moduulit.items():
        monkeypatch.setitem(sys.modules, k, v)
    _otbr_kaytossa(monkeypatch, {("192.168.1.31", 7638): 460800})
    saatu = []

    async def asenna(_hass, host, portti, nopeus, vahvistettu, kaytossa_portit=(), tarkista=None, putki=None):
        assert putki is None                       # vanha sovellus ei pyydä koko putkea: laitteen vaiheita ei ajeta
        saatu.append((await tarkista(host, 7638), await tarkista(host, 6638)))
        return {"tila": "kaynnissa"}
    monkeypatch.setattr(thread, "asenna", asenna)
    h = _h()

    async def vapaa(_ip, _portti):
        return False
    h._radio_varattu = vapaa
    asyncio.run(h._thread_asenna({"host": "192.168.1.31", "portti": 7638, "nopeus": 460800, "vahvistettu": True}))
    assert saatu == [(True, False)] and {p for p, _b in spinel} == {"socket://192.168.1.31:6638"}
