"""Thread-radion tunnistus radiokartoituksessa (Niko 18.12.2026, Home 10; E1a).

Spinel-koe tehdään universal-silabs-flasherin SpinelProtocolilla (vain luku). Ei arvausta: kirjasto puuttuu, ei vastausta
tai versio ei ole OpenThread → ei Thread-riviä. Koetta ei tehdä käytössä olevalle, Z-Wave JS:n käyttämälle eikä suljetulle portille.
"""
import asyncio
import sys
import types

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
    def entries(d):
        if d == "zwave_js":
            return [types.SimpleNamespace(entry_id="z", data={"socket_path": p}) for p in zwave]
        return []
    hass = types.SimpleNamespace(config_entries=types.SimpleNamespace(async_entries=entries))
    h = hallinta.Hallinta(hass)

    async def ei_usb():
        return {}
    h._zigbee_usb_portit = ei_usb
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

    async def asenna(_hass, host, portti, nopeus, vahvistettu, kaytossa_portit=(), tarkista=None):
        saatu.append((await tarkista(host, 7638), await tarkista(host, 6638)))
        return {"tila": "aloitettu"}
    monkeypatch.setattr(thread, "asenna", asenna)
    h = _h()

    async def vapaa(_ip, _portti):
        return False
    h._radio_varattu = vapaa
    asyncio.run(h._thread_asenna({"host": "192.168.1.31", "portti": 7638, "nopeus": 460800, "vahvistettu": True}))
    assert saatu == [(True, False)] and [p for p, _b in spinel] == ["socket://192.168.1.31:6638"]
