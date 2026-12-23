"""📻 Radio-opas (HALLINTA 79, Home 10): SLZB-radiot, tarjolla olevat roolit katalogista ja roolin vaihto vahvistuksella.

Katalogin näytteet ovat oikeita rivejä (updates.smlight.tech, SLZB-MR2 = laite 10, luettu 18.12.2026)."""
import asyncio
import json
import pathlib
from types import SimpleNamespace as N

import pytest

from test_silta import _lataa, hallinta

S = _lataa("slzb")
KAT = json.loads((pathlib.Path(__file__).parent / "slzb_katalogi_naytteet.json").read_text(encoding="utf-8"))
INFO = {"model": "SLZB-MR2", "MAC": "AA:BB", "sw_version": "v3.4.6", "radios": [
    {"chip_index": 0, "zb_hw": "EFR32MG21", "zb_type": 0, "zb_version": "20260101"},
    {"chip_index": 1, "zb_hw": "CC2652P7", "zb_type": 1, "zb_version": "20250403"}]}


async def _lukija(_host):
    return INFO


async def _katalogi(_hass, _malli, idx):
    return KAT[str(idx)]


@pytest.fixture(autouse=True)
def _lyhyt_odotus(monkeypatch):
    monkeypatch.setattr(S, "FLASH_AIKARAJA_S", 0.3)      # testeissä ei odoteta oikeaa 420 s


class Hass:
    def __init__(self):
        self.data = {}
        self.poistettu = []
        self.config_entries = N(async_remove=self._poista)
        self.tehtavat = []

    async def _poista(self, eid):
        self.poistettu.append(eid)
        return {"require_restart": False}

    def async_create_task(self, c):
        t = asyncio.ensure_future(c)
        self.tehtavat.append(t)
        return t


def test_radiot_infosta_lukee_roolin_laitteelta():
    r = S.radiot_infosta(INFO)
    assert [(x["idx"], x["rooli"], x["piiri"], x["portti"]) for x in r] == [(0, "zigbee", "EFR32MG21", 6638), (1, "router", "CC2652P7", 7638)]
    assert S.radiot_infosta({"radios": [{"chip_index": 0, "zb_type": 2}]})[0]["rooli"] == "thread"
    assert S.radiot_infosta({"radios": [{"chip_index": 0, "zb_type": 8}]})[0]["rooli"] == "otbr"
    assert S.radiot_infosta({"radios": [{"chip_index": 0, "zb_type": 99}]})[0]["rooli"] == "tuntematon"   # ei arvausta
    assert S.radiot_infosta({"zb_hw": "EFR32", "zb_type": 0})[0]["rooli"] == "zigbee"                      # vanha laiteohjelmisto


def test_tarjolla_vain_tuotantofirmwaret_ja_uusin_voittaa():
    t = S.tarjolla(KAT["1"])
    assert t["thread"]["versio"] == "20260304" and t["thread"]["baud"] == 460800 and t["thread"]["tyyppi"] == 2
    assert "zigbee" in t and "router" not in t                       # reititintä ei tarjota
    assert S.tarjolla([{"type": "2", "rev": "20250325", "baud": 460800, "prod": False, "link": "https://x/y.bin"}]) == {}   # dev ei kelpaa
    assert S.tarjolla([{"type": "2", "rev": "1", "baud": None, "prod": True, "link": "https://x"}]) == {}
    assert S.tarjolla([{"type": "2", "rev": "1", "baud": 460800, "prod": True, "link": ""}]) == {}
    assert S.tarjolla([{"type": "2", "rev": "1", "baud": 460800, "prod": "true", "link": "https://x"}]) == {}   # vain tosi boolean


def test_radiot_kertoo_tarjolla_olevat_ja_zha_kayton():
    async def zha(host, portti):
        return ["z1"] if (host, portti) == ("192.168.68.103", 6638) else []
    r = asyncio.run(S.radiot(Hass(), "192.168.68.103", zha_haku=zha, lukija=_lukija, katalogi_lukija=_katalogi))
    assert r["malli"] == "SLZB-MR2" and [x["zha"] for x in r["radiot"]] == [True, False]
    assert set(r["radiot"][0]["tarjolla"]) == {"zigbee", "thread"} and "_linkki" not in json.dumps(r)
    assert r["radiot"][1]["tarjolla"]["thread"]["versio"] == "20260304"


def test_katalogi_puuttuu_ei_tarjoa_mitaan():
    async def rikki(*_a):
        raise S.SlzbVirhe("slzb_katalogi_ei_saatavilla")
    r = asyncio.run(S.radiot(Hass(), "192.168.68.103", lukija=_lukija, katalogi_lukija=rikki))
    assert all(x["tarjolla"] == {} and x["katalogi"] is False for x in r["radiot"])


def _vaihda(hass, **kw):
    oletus = dict(host="192.168.68.103", idx=1, rooli="thread", vahvistettu=True, lukija=_lukija, katalogi_lukija=_katalogi, odotus_s=0)
    oletus.update(kw)
    return S.vaihda(hass, oletus.pop("host"), oletus.pop("idx"), oletus.pop("rooli"), oletus.pop("vahvistettu"), **oletus)


def test_vahvistus_ja_tiedot_tarkistetaan_ennen_kirjoitusta():
    kirj = []

    async def k(*a):
        kirj.append(a)
        return True
    for kw, koodi in (({"vahvistettu": None}, "slzb_vahvistus_tarvitaan"), ({"vahvistettu": "kyllä"}, "slzb_vahvistus_tarvitaan"),
                      ({"rooli": "router"}, "slzb_rooli_ei_kelpaa"), ({"rooli": ""}, "slzb_rooli_ei_kelpaa"),
                      ({"idx": 2}, "slzb_radio_ei_kelpaa"), ({"idx": "x"}, "slzb_radio_ei_kelpaa")):
        with pytest.raises(S.SlzbVirhe, match=koodi):
            asyncio.run(_vaihda(Hass(), kirjoittaja=k, **kw))
    assert kirj == []


def test_ei_tarjolla_tai_jo_tehty_ei_kirjoita():
    kirj = []

    async def k(*a):
        kirj.append(a)
        return True
    h = Hass()
    r = asyncio.run(_vaihda(h, idx=0, rooli="zigbee", kirjoittaja=k))                  # radio 0 on jo Zigbee
    assert r["tila"] == "jo_tehty"
    async def tyhja(*_a):
        return [{"type": "0", "rev": "1", "baud": 115200, "prod": True, "link": "https://x"}]
    with pytest.raises(S.SlzbVirhe, match="slzb_rooli_ei_tarjolla"):
        asyncio.run(_vaihda(Hass(), kirjoittaja=k, katalogi_lukija=tyhja))
    assert kirj == []


def test_zha_kaytossa_vaatii_erillisen_luvan_ja_poistetaan_vasta_sitten():
    kirj = []

    async def k(hass, host, p):
        kirj.append((host, p))
        return True
    async def zha(host, portti):
        return ["z1"] if portti == 6638 else []
    h = Hass()
    with pytest.raises(S.SlzbVirhe, match="slzb_zha_kaytossa"):
        asyncio.run(_vaihda(h, idx=0, rooli="thread", kirjoittaja=k, zha_haku=zha))
    assert kirj == [] and h.poistettu == [] and h.data.get("klevra_slzb").vaihto is None

    async def aja():
        r = await _vaihda(h, idx=0, rooli="thread", kirjoittaja=k, zha_haku=zha, poista_zha=True)
        await h.tehtavat[0]
        return r
    r = asyncio.run(aja())
    assert r["tila"] == "aloitettu" and h.poistettu == ["z1"] and kirj[0][1]["zbChipIdx"] == 0


def test_flash_parametrit_ovat_pysmlightin_mukaiset():
    kirj = []

    async def k(hass, host, p):
        kirj.append(p)
        return True
    h = Hass()

    async def aja():
        await _vaihda(h, kirjoittaja=k)
        await h.tehtavat[0]
    asyncio.run(aja())
    p = kirj[0]
    assert p["action"] == 6 and p["fwType"] == 2 and p["baud"] == 460800 and p["fwVer"] == "20260304" and p["zbChipIdx"] == 1
    assert p["fwUrl"].startswith("https://updates.smlight.tech/") and p["fwUrl"].endswith("ot-rcp-SLZB-06-20260304.bin") and p["fwCh"] == 0


def test_valmis_vain_kun_laite_kertoo_uuden_roolin():
    tilat = [dict(INFO), dict(INFO)]
    uusi = json.loads(json.dumps(INFO))
    uusi["radios"][1]["zb_type"] = 2
    jono = [None, uusi]       # ensin laite ei vastaa (käynnistyy), sitten uusi rooli

    async def lukija(_host):
        if lukija.kerta == 0:
            lukija.kerta += 1
            return INFO
        v = jono.pop(0) if jono else uusi
        if v is None:
            raise S.SlzbVirhe("slzb_ei_vastaa")
        return v
    lukija.kerta = 0

    async def k(*a):
        return True
    h = Hass()

    async def aja():
        await _vaihda(h, kirjoittaja=k, lukija=lukija)
        await h.tehtavat[0]
    asyncio.run(aja())
    v = h.data["klevra_slzb"].vaihto
    assert v["vaihe"] == "valmis" and v["virhe"] is None and v["huomio"] is None


def test_ei_vahvistunut_ei_vaiteta_onnistuneeksi():

    async def k(*a):
        return True
    h = Hass()

    async def aja():
        await _vaihda(h, kirjoittaja=k)
        await h.tehtavat[0]
    asyncio.run(aja())
    v = h.data["klevra_slzb"].vaihto
    assert v["huomio"] == "slzb_rooli_ei_vahvistunut" and v["virhe"] is None


def test_laite_hylkaa_flashin_nakyy_virheena():
    async def k(*a):
        return False
    h = Hass()

    async def aja():
        await _vaihda(h, kirjoittaja=k)
        await h.tehtavat[0]
    asyncio.run(aja())
    assert h.data["klevra_slzb"].vaihto["virhe"] == "slzb_flash_hylatty"


def _hallinta(hass_osat=None):
    h = hallinta.Hallinta(N(config_entries=N(async_entries=lambda d=None: []), data={}))
    h.jaettu = None
    return h


def test_hallinta_vain_omistaja_ja_osoite():
    h = _hallinta()
    h.jaettu = lambda _e: True
    with pytest.raises(hallinta.Hylatty, match="vain_omistaja"):
        asyncio.run(h._slzb_rooli_vaihda({"host": "192.168.68.103", "radio": 1, "rooli": "thread", "vahvistettu": True}))
    for host in ("8.8.8.8", "", "esimerkki.fi", "http://192.168.1.1"):
        with pytest.raises(hallinta.Hylatty, match="slzb_osoite_ei_kelpaa"):
            asyncio.run(_hallinta()._slzb_radiot({"host": host}))


VANHA_MAC, UUSI_MAC = "AA:BB:CC:00:00:01", "AA:BB:CC:00:00:02"
NIMI = "slzb-mrw10u.local"


def _kaksi(monkeypatch, nimi_ip="10.0.0.6", macit=None, muisti=True):
    """Kodin tapaus 23.12.2026: kaksi samannimistä SLZB:tä. Zigbee ja Z-Wave ovat vanhassa (10.0.0.5), mutta nimi ratkeaa uuteen."""
    R = _lataa("radioosoite")
    h = _hallinta()
    ro, vaihdot = R.RadioOsoite.__new__(R.RadioOsoite), []
    ro.muisti = {"zha": VANHA_MAC, "zwave": VANHA_MAC} if muisti else {}

    async def osoitteet(nimet):
        return {n: [nimi_ip] for n in nimet if nimi_ip}

    async def lue(o):
        return {k: R.mac_avain(v) for k, v in macit_.items() if k in o}
    ro._osoitteet, ro._macit, ro._laitteet = osoitteet, lue, lambda: []
    ro.muistipolut = {"zha": "socket://%s:7638" % NIMI, "zwave": "tcp://%s:6638" % NIMI} if muisti else {}

    async def samat():
        return h.samat
    h.samat, ro.ilmoita_samannimiset = [], samat
    h._radioosoite = lambda: ro
    h._zha_polut = lambda: ["socket://%s:7638" % NIMI]
    h._zwave_polut = lambda: ["tcp://%s:6638" % NIMI]
    macit = macit_ = {"10.0.0.5": VANHA_MAC, "10.0.0.6": UUSI_MAC} if macit is None else macit

    async def tiedot(host):
        return {"mac": macit[host]} if host in macit else None
    h._slzb_tiedot = tiedot

    async def slzb(nimi, *a, **k):
        vaihdot.append((nimi, a[0], a[1]))
        return {"slzb": {"tila": "aloitettu"}}
    h._slzb = slzb
    return h, vaihdot


def _rooli(h, host, radio, **lisat):
    return asyncio.run(h._slzb_rooli_vaihda({"host": host, "radio": radio, "rooli": "thread", "vahvistettu": True, **lisat}))


def test_kaytossa_olevaan_radioon_ei_kirjoiteta_vaikka_nimi_ratkeaa_toiseen(monkeypatch):
    for radio in (0, 1):                                                   # 0 = Z-Wave (6638), 1 = Zigbee (7638)
        for lupa in (False, True):
            h, vaihdot = _kaksi(monkeypatch)
            with pytest.raises(hallinta.Hylatty, match="thread_portti_kaytossa"):
                _rooli(h, "10.0.0.5", radio, poista_zha=lupa)
            assert vaihdot == []


def test_vapaaseen_laitteeseen_saa_kirjoittaa(monkeypatch):
    h, vaihdot = _kaksi(monkeypatch, nimi_ip="10.0.0.5")
    _rooli(h, "10.0.0.6", 1)
    assert vaihdot == [("vaihda", "10.0.0.6", 1)]
    h, vaihdot = _kaksi(monkeypatch, nimi_ip="10.0.0.5", muisti=False)     # ilman muistia laite kertoo MACinsa itse
    _rooli(h, "10.0.0.6", 1)
    assert len(vaihdot) == 1


def test_sama_nimi_kahdella_estaa_kaikki_radiotoiminnot(monkeypatch):
    h, vaihdot = _kaksi(monkeypatch, nimi_ip="10.0.0.5")
    h.samat = [NIMI]
    for ajo in (lambda: h._slzb_rooli_vaihda({"host": "10.0.0.6", "radio": 1, "rooli": "thread", "vahvistettu": True}),
                lambda: h._radio_kartoita({}), lambda: h._zha_vaihda_radio({"radiotyyppi": "znp", "host": "10.0.0.6", "portti": 7638})):
        async def parempi(host):
            return host
        h._radioosoite().parempi = parempi
        with pytest.raises(hallinta.Hylatty, match="radio_sama_nimi"):
            asyncio.run(ajo())
    assert vaihdot == []


def test_epaselvassa_ei_kirjoiteta(monkeypatch):
    for macit, muisti, ip in (({}, True, "10.0.0.5"), ({"10.0.0.6": UUSI_MAC}, False, None)):
        h, vaihdot = _kaksi(monkeypatch, nimi_ip=ip, macit=macit, muisti=muisti)
        with pytest.raises(hallinta.Hylatty, match="radio_kaytto_ei_selvilla"):
            _rooli(h, "10.0.0.6", 1)
        assert vaihdot == []


def test_toiminnot_listalla():
    const = _lataa("const")
    assert {"slzb_radiot", "slzb_rooli_vaihda", "slzb_rooli_tila"} <= set(const.HALLINTA_TOIMINNOT)


def test_zwaven_radioon_ei_kirjoiteta_edes_luvalla():
    kirj = []

    async def k(*a):
        kirj.append(a)
        return True
    for lupa in (False, True):
        h = Hass()
        with pytest.raises(S.SlzbVirhe, match="thread_portti_kaytossa"):
            asyncio.run(_vaihda(h, idx=0, rooli="thread", kirjoittaja=k, poista_zha=lupa, varatut={("192.168.68.103", 6638)}))
        assert kirj == [] and h.poistettu == []
