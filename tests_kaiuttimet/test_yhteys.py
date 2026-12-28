"""Radion mittaus: signaali, äänen laadun pudotus, puhelutilasta pois pääsy ja se, ettei mittaus koskaan haittaa ääntä."""

import asyncio
import errno
import json
import re
import struct

import pytest
from conftest import odota
from kaiuttimet import palvelu as pm
from kaiuttimet import radio
from kaiuttimet.kunto import Laatu, Mittari, havainnot, lisatiedot
from tynka_bluez import A2DP, Kaiutin

A, B = "00:00:5E:00:53:A1", "00:00:5E:00:53:B2"
KEHYS_US = 128 / 44100 * 1e6


# ── Laskenta ──

def test_kuorma_vastaa_kasin_laskettua():
    k = radio.kuorma(3)
    assert {a: round(100 * b) for a, b in k["radio"].items()} == {"3 Mbit/s": 48, "2 Mbit/s": 78, "1 Mbit/s": 194}
    assert 1000 < k["kbit"] < 1400 and radio.kuorma(1)["radio"]["2 Mbit/s"] * 3 == pytest.approx(k["radio"]["2 Mbit/s"])


@pytest.mark.parametrize("db,katkoja,soitto,n,alhaalla,taso,neuvo", [
    (0, 0, 60, 3, 0, "hyva", None), (None, 0, 5, 1, 0, None, None), (None, 0, 30, 1, 0, "hyva", None),
    (-3, 0, 60, 1, 0, "hyva", None), (-12, 0, 0, 1, 0, "heikko", "lahemmas"), (-3, 1, 60, 1, 0, "heikko", "lahemmas"),
    (0, 1, 60, 3, 0, "hyva", None), (0, 3, 60, 3, 0, "huono", "vahemman_kaiuttimia"), (0, 3, 60, 1, 0, "huono", "tarkista"),
    (-5, 3, 60, 3, 0, "huono", "lahemmas"), (0, 0, 0, 3, 10, "huono", "vahemman_kaiuttimia"), (0, 0, 0, 3, 9, "hyva", None),
    (-60, 0, 5, 1, 0, None, None),      # tuntematon asteikko: ei tulkita
])
def test_yhteyden_taso(db, katkoja, soitto, n, alhaalla, taso, neuvo):
    y = radio.yhteys(db, katkoja, soitto, n, alhaalla)
    assert (y["taso"], y["neuvo"]) == (taso, neuvo) and y["selite"]


# ── HCI ──

class Soketti:
    """Sovitin, joka vastaa ensin vieraaseen komentoon ja sitten omaan."""

    def __init__(self, db=-7, tila=0):
        self.db, self.tila, self.vastaukset, self.lahetetyt = db, tila, [], []

    def setsockopt(self, *_a):
        pass

    def send(self, d):
        self.lahetetyt.append(d)
        _t, komento, _n, kahva = struct.unpack("<BHBH", d)
        arvo = self.db & 0xFF if komento == radio.READ_RSSI else 255
        self.vastaukset += [struct.pack("<BBBBHBHB", 4, 14, 7, 1, 0x1234, 0, kahva, 99), struct.pack("<BBBBHBHB", 4, 14, 7, 1, komento, 0, kahva + 1, 98),
                            struct.pack("<BBBBHBHB", 4, 14, 7, 1, komento, self.tila, kahva, arvo)]

    def recv(self, _n):
        return self.vastaukset.pop(0)


def hci(monkeypatch, soketti, yhteydessa=(A,)):
    def ioctl(_s, pyynto, p):
        if pyynto == radio.HCIGETDEVINFO:
            struct.pack_into("<I", p, 88, 123456)
        else:
            osoite = ":".join(f"{x:02X}" for x in reversed(p[:6]))
            assert p[6] == radio.ACL
            if osoite not in yhteydessa:
                raise OSError(errno.ENOENT, "ei yhteyttä")
            struct.pack_into("<H", p, 8, 0x0042)
    monkeypatch.setattr(radio.fcntl, "ioctl", ioctl)
    h = radio.Hci.__new__(radio.Hci)
    h.numero, h._s = 0, soketti
    return h


def test_signaali_luetaan_oikeasta_vastauksesta(monkeypatch):
    s = Soketti()
    h = hci(monkeypatch, s)
    assert h.signaali(A) == (-7, 255) and h.signaali(B) is None and h.lahetetty() == 123456
    assert {struct.unpack("<BHBH", d)[1] for d in s.lahetetyt} == {0x1405, 0x1403}, "vain lukevia komentoja"
    assert hci(monkeypatch, Soketti(tila=2)).signaali(A) is None


# ── Laatu ──

class Sbc:
    """PulseAudion bitpoolin säätö (a2dp-codec-sbc.c): −5 takkuilusta, +1 puolessa sekunnissa."""

    def __init__(self, mtu, katto=53):
        self.mtu, self.katto, self.bitpool = mtu, katto, katto

    def lohko_us(self):
        n = min(15, max(1, (self.mtu - 13) // (13 + 2 * self.bitpool)))
        return round(25000 + n * KEHYS_US)


@pytest.mark.parametrize("mtu", [339, 672, 895, 1005])
def test_laadun_pudotus_nakyy_eika_arvio_ole_koskaan_liian_pieni(mtu):
    s, l = Sbc(mtu), Laatu()
    for i in range(120):
        if 20 <= i < 60:
            s.bitpool = max(2, s.bitpool - 5 * (i % 2 == 0))
        elif i >= 60:
            s.bitpool = min(s.katto, s.bitpool + 2)
        l.lue(s.lohko_us(), 44100, 53)
        assert l.enintaan(53) >= s.bitpool, (i, s.bitpool)
        if i < 20:
            assert l.tila()["laadun_pudotuksia"] == 0 and l.tila()["laatu_alhaalla_s"] == 0
    t = l.tila()
    assert t["laadun_pudotuksia"] >= 2 and t["laatu_alhaalla_s"] > 20 and t["bitpool_alin_enintaan"] < 30, t
    assert t["bitpool_nyt_enintaan"] == 53, "laatu palautui"


@pytest.mark.parametrize("lohko,taajuus,sovittu", [(None, 44100, 53), (0, 44100, 53), (2_000_000, 48000, 53), (25000 + 5 * KEHYS_US, 44100, None), (33333, 44100, 53)])
def test_laatua_ei_paatella_tuntemattomasta(lohko, taajuus, sovittu):
    l = Laatu()
    l.lue(lohko, taajuus, sovittu)
    assert l.tila() == {"bitpool_nyt_enintaan": None, "bitpool_alin_enintaan": None, "laadun_pudotuksia": None, "laatu_alhaalla_s": None, "laatu_mitattu_s": 0}


def test_laatu_kerrotaan_selkokielella():
    k = [1000.0]
    m = Mittari(lambda: k[0])
    for _ in range(60):
        k[0] += 1
        m.soi(300)
    y = {"laatu_alhaalla_s": 30, "laatu_mitattu_s": 60, "bitpool": 53, "bitpool_alin_enintaan": 17, "yhdistetty": 3, "signaali_db": 0}
    h = havainnot(m.yhteenveto(), y)
    t = " ".join(x for _a, x in [*h, *lisatiedot(m.yhteenveto(), y)])
    assert h[0][0] == "ei" and "50 % ajasta" in t and "3 yhdistettyä kaiutinta" in t and "Signaali riittää" in t and "ei mitattu" not in t
    h = havainnot(m.yhteenveto(), {**y, "laatu_alhaalla_s": 5})
    assert h[0][0] == "ok" and "heikennetyllä" not in " ".join(x for _a, x in h)


# ── Rajapinta ──

async def test_luvut_rajapinnassa_ilman_soittoa(talo, bluez, monkeypatch):
    monkeypatch.setattr(pm, "SIGNAALI_VALI_S", 0.2)
    tavut = [0]

    def lue(sovitin, osoitteet):
        assert sovitin == "hci0" and osoitteet == [A]
        tavut[0] += 25_000
        return {"lahetetty": tavut[0], "aika": tavut[0] / 50_000, "signaalit": {A: (-12, 200)}}
    talo.p.lue_radio = lue
    nielut = talo.p.ohjaus.nielut
    monkeypatch.setattr(talo.p.bt, "siirto", lambda _o: {"koodekki": "sbc", "bitpool": 53, "bitpool_alaraja": 2})
    kehyksia = [5]

    async def sbc(omat=()):
        return {o: {**n, "taajuus": 44100, "profiili": "a2dp_sink", "lohko_us": round(25000 + kehyksia[0] * KEHYS_US)} for o, n in (await nielut(omat)).items()}
    monkeypatch.setattr(talo.p.ohjaus, "nielut", sbc)
    x = await talo.lisaa(bluez.lisaa(Kaiutin(A, "E")), "Eteinen")

    async def b():
        return (await talo.kaiutin(x["tunnus"]))["bluetooth"]

    async def luettu():
        return (await b())["lahetys_kbit"]
    await odota(luettu)
    kehyksia[0] = 15

    async def pudonnut():
        return (await b())["laadun_pudotuksia"]
    await odota(pudonnut)
    v = await b()
    assert (v["profiili"], v["puhelutila"], v["bitpool"], v["bitpool_alaraja"], v["bitpool_nyt_enintaan"], v["signaali_db"], v["linkin_laatu"], v["yhdistetty"],
            v["lahetys_kbit"]) == ("a2dp_sink", False, 53, 2, 17, -12, 200, 1, 400), v
    k = await talo.kaiutin(x["tunnus"])
    assert k["yhteys"]["taso"] == "heikko" and k["yhteys"]["neuvo"] == "lahemmas"
    kunto = (await talo("GET", f"kaiuttimet/{x['tunnus']}/kunto"))[1]
    assert kunto["luvut"]["signaali_db"] == -12 and "bitpool enintään 17" in kunto["teksti"]
    assert not re.search(r"([0-9A-F]{2}:){3}|Eteinen", json.dumps([v, k["yhteys"], kunto])), "osoite tai nimi vuosi"
    await talo("POST", f"kaiuttimet/{x['tunnus']}/katkaise")
    k = await talo.kaiutin(x["tunnus"])
    assert k["bluetooth"] is None and k["yhteys"] is None


@pytest.mark.parametrize("virhe", [PermissionError(1, "ei lupaa"), OSError(97, "ei tukea"), TimeoutError()])
async def test_lukukelvoton_sovitin_ei_haittaa_eika_tulvi(talo, bluez, monkeypatch, virhe):
    monkeypatch.setattr(pm, "SIGNAALI_VALI_S", 0.1)
    n = []

    def ei(*_a):
        n.append(1)
        raise virhe
    talo.p.lue_radio = ei
    x = await talo.lisaa(bluez.lisaa(Kaiutin(A, "E")), "Eteinen")
    await odota(lambda: n)
    await asyncio.sleep(3)
    k = await talo.kaiutin(x["tunnus"])
    assert len(n) == 1 and k["bluetooth"]["signaali_db"] is None and k["tila"] == "yhdistetty" and k["halytys"]["kuuluu"]


async def test_jumissa_oleva_sovitin_ei_pysayta_valvontaa(talo, bluez, monkeypatch):
    import threading
    lupa = threading.Event()
    talo.p.lue_radio = lambda *_a: lupa.wait(20) and {"lahetetty": 0, "aika": 0, "signaalit": {}}
    try:
        k = bluez.lisaa(Kaiutin(A, "E"))
        x = await talo.lisaa(k, "Eteinen")
        bluez.katkea(k)

        async def poissa():
            return (await talo.kaiutin(x["tunnus"]))["halytys"]["kuuluu"] is False
        await odota(poissa, 4, "yhteyden katkeaminen huomataan")
    finally:
        lupa.set()


# ── Puhelutila ──

@pytest.mark.parametrize("auki,avataan", [(False, True), (True, False)])
async def test_musiikkikanava_avataan_jos_se_puuttuu(talo, bluez, monkeypatch, auki, avataan):
    """Kaiutin avasi itse vain puhelukanavan: PulseAudio ei voi vaihtaa profiilia, ennen kuin musiikkikanava on auki."""
    monkeypatch.setattr(Kaiutin, "nielu", property(lambda k: f"bluez_sink.{k.osoite.replace(':', '_')}.handsfree_head_unit"))

    async def varmista(_osoite):
        return auki
    monkeypatch.setattr(talo.p.ohjaus, "varmista_a2dp", varmista)
    await talo.lisaa(bluez.lisaa(Kaiutin(A, "E")), "Eteinen")
    await asyncio.sleep(5)
    n = [r for _p, j, r in bluez.kutsut if j == "ConnectProfile"]
    assert (1 <= len(n) <= 3 and n[0] == [A2DP]) if avataan else not n, n
    assert not [1 for _p, j, _r in bluez.kutsut if j == "DisconnectProfile"], "puhelukanavasta tulee akun prosentti"


def _puhelunielu(monkeypatch):
    monkeypatch.setattr(Kaiutin, "nielu", property(lambda k: f"bluez_sink.{k.osoite.replace(':', '_')}." + ("handsfree_head_unit" if k.osoite == A else "a2dp_sink")))


async def _puhelussa(talo, bluez, monkeypatch, **o):
    _puhelunielu(monkeypatch)

    async def varmista(_osoite):
        yritykset.append(len(avaukset(bluez)))
        return False
    yritykset = []
    monkeypatch.setattr(talo.p.ohjaus, "varmista_a2dp", varmista)
    await talo.lisaa(bluez.lisaa(Kaiutin(A, "E")), "Eteinen", **o)
    return yritykset


def avaukset(bluez):
    return [p for p, j, _r in bluez.kutsut if j == "ConnectProfile"]


async def test_ensimmainen_vaihtoyritys_odottaa_kanavaa(talo, bluez, monkeypatch):
    """Kanava voi olla vielä aukeamassa itsestään: ensimmäisen epäonnistuneen vaihdon jälkeen sitä ei avata, toisen jälkeen avataan."""
    yritykset = await _puhelussa(talo, bluez, monkeypatch)
    await odota(lambda: avaukset(bluez), 6)
    await odota(lambda: len(yritykset) >= 3, 8)
    assert yritykset[:3] == [0, 0, 1], "avauksia ennen kutakin vaihtoyritystä"


async def test_jumittunut_avaus_vapauttaa_radion(talo, bluez, monkeypatch):
    from kaiuttimet import bluez as bm
    assert bm.AVAUS_S <= 10
    monkeypatch.setattr(bm, "AVAUS_S", 1)
    bluez.avaus_kestaa = 30
    await _puhelussa(talo, bluez, monkeypatch)
    await odota(lambda: avaukset(bluez) and talo.p.radio.locked(), 6)
    await odota(lambda: not talo.p.radio.locked(), 2, "radio vapautuu")


async def test_palohalytys_ei_odota_kanavan_avausta(talo, bluez, monkeypatch):
    """🔴 Puuttuva kaiutin yhdistetään hälytykseen heti, vaikka toisen kaiuttimen kanavaa avataan."""
    poissa = bluez.lisaa(Kaiutin(B, "E"))
    y = await talo.lisaa(poissa, "Kylpyhuone")
    poissa.virta = False
    bluez.katkea(poissa)
    bluez.avaus_kestaa = 30
    await _puhelussa(talo, bluez, monkeypatch, ylita_suositus=True)
    await odota(lambda: avaukset(bluez) and talo.p.radio.locked(), 12)
    poissa.virta = True
    assert talo.p.kaiuttimet[y["tunnus"]].tila != "yhdistetty"
    await talo("POST", "kuulutus", {"laji": "palo"})
    await odota(lambda: talo.p.kaiuttimet[y["tunnus"]].kuuluttaja.soi, 4, "puuttuva kaiutin mukaan hälytykseen")
    n = len(avaukset(bluez))
    await asyncio.sleep(3)
    assert len(avaukset(bluez)) == n, "kanavaa ei avata hälytyksen aikana"


@pytest.mark.parametrize("nyt,saatavilla,tulos,vaihto", [("a2dp_sink", 1, True, 0), ("handsfree_head_unit", 1, True, 1), ("handsfree_head_unit", 0, False, 0)])
async def test_profiilin_vaihto_kertoo_onnistuiko(nyt, saatavilla, tulos, vaihto):
    from types import SimpleNamespace as O

    from kaiuttimet.aani import Ohjaus
    vaihdot, o = [], Ohjaus()
    kortti = O(name="bluez_card.00_00_5E_00_53_A1", proplist={}, profile_active=O(name=nyt),
               profile_list=[O(name="handsfree_head_unit", available=1), O(name="a2dp_sink", available=saatavilla)])
    p = O(card_list=lambda: [kortti], card_profile_set=lambda k, x: vaihdot.append(x.name))

    async def aja(_kohde, f):
        return f(p)
    o._aja = aja
    assert await o.varmista_a2dp(A) is tulos and vaihdot == ["a2dp_sink"] * vaihto
    assert await o.varmista_a2dp(B) is None
