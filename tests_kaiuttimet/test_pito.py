"""Pidä hereillä: pitoääni kulkee kaiuttimeen, mutta ei häiritse musiikkia, kuulutusta, palohälytystä, voimakkuutta eikä soi-tietoa."""

import array
import asyncio
import threading
import time

import pytest
from conftest import Kuuntelija, Talo, odota
from kaiuttimet import palvelu as pm
from kaiuttimet import pito as pi
from kaiuttimet.aani import AaniVirhe
from kaiuttimet.pito import Akkuvahti, Pito, jakso, virran_taso
from test_kuulutus import huippuvoima, puhe, taso, voima
from test_soitin import A, koti, liitetty  # noqa: F401
from tynka_bluez import Kaiutin, pactl

S = 96000                            # nauhoituksen sekunti tavuina
WAV = {"Content-Type": "audio/wav"}


def virtoja():
    return pactl("list", "sink-inputs").count("pitoääni")


def saikeita():
    return [s for s in threading.enumerate() if s.name.startswith("pito ")]


async def hereille(talo, bluez, **muut):
    k = bluez.lisaa(Kaiutin(A, "E"))
    x = await talo.lisaa(k, "Kylpyhuone")
    koodi, o = await talo("PATCH", f"kaiuttimet/{x['tunnus']}", {"pida_hereilla": True, **muut})
    assert koodi == 200 and o["kaiutin"]["pida_hereilla"] is True
    await odota(virtoja, mita="pitoääni alkaa")
    return k, x["tunnus"]


async def hereilla(talo, t):
    return (await talo.kaiutin(t))["hereilla"]


async def test_oletus_pois(talo, bluez):
    k = bluez.lisaa(Kaiutin(A, "E"))
    x = await talo.lisaa(k, "Kylpyhuone")
    assert x["pida_hereilla"] is False and x["hereilla"] == {"tila": "pois", "selite": None, "huomautus": None, "varoitus": None, "laturissa": None, "kodin_valinta": False}
    async with Kuuntelija(k) as n:
        await asyncio.sleep(2)
    assert n.huippu() == 0 and virtoja() == 0, "kaiuttimeen lähti ääntä ilman lupaa"
    for arvo in ("true", 1, None):
        assert (await talo("PATCH", f"kaiuttimet/{x['tunnus']}", {"pida_hereilla": arvo}))[0] == 400


async def test_soi_koko_ajan_hiljaa_eika_muuta_mitaan(koti, bluez):  # noqa: F811
    k, x = await liitetty(koti, bluez)
    t = x["tunnus"]
    await koti("PATCH", f"kaiuttimet/{t}", {"voimakkuus": 35})
    ma = koti.ma.asiakas(x["soitin"]["tunnus"])
    await koti("PATCH", f"kaiuttimet/{t}", {"pida_hereilla": True})
    await odota(virtoja)
    async with Kuuntelija(k) as n:
        await asyncio.sleep(9)               # pidempään kuin PulseAudion 5 s lepoviive
        d = n.data[S:]
        ikkunat = [voima(d[i:i + 19200], 30) for i in range(0, len(d) - 19200, 19200)]
        assert len(ikkunat) > 30 and min(ikkunat) > 20, "pitoäänessä on aukko"
        assert max(ikkunat) < 40 and n.huippu(S) < 40, "pitoääni on liian kova"
        assert voima(d[:S], 1000) < 1
    y = await koti.kaiutin(t)
    assert y["hereilla"]["tila"] == "paalla" and "voi silti sammua" in y["hereilla"]["selite"], "35 %:lla pitoääni on tavoitetta hiljaisempi"
    assert (y["soi"], y["voimakkuus"], y["mykistetty"], y["virhe"]) == (False, 35, False, None)
    assert await taso(koti) == (35, False)
    assert ma.available and (await koti("GET", "tila"))[1]["musiikki"]["tila"] == "yhdistetty"
    await koti("PATCH", f"kaiuttimet/{t}", {"pida_hereilla": False})
    await odota(lambda: not virtoja(), 3, "asetus pois lopettaa heti")
    assert (await hereilla(koti, t))["tila"] == "pois"
    await odota(lambda: not saikeita(), 3, "säie jäi")


async def test_musiikki_ennallaan(koti, bluez):  # noqa: F811
    k, x = await liitetty(koti, bluez)
    t, tasot = x["tunnus"], []
    for paalla in (False, True):
        await koti("PATCH", f"kaiuttimet/{t}", {"pida_hereilla": paalla})
        await asyncio.sleep(1.2)
        async with Kuuntelija(k) as n:
            soitto = asyncio.create_task(koti.ma.soita(x["soitin"]["tunnus"], 4))
            await odota(lambda: voima(n.data[-9600:], 440) > 8000, mita="musiikki soi")
            assert (await koti.kaiutin(t))["soi"] is True
            await asyncio.sleep(1.5)
            d = n.data[-S:]
            tasot.append(huippuvoima(d, 440))
            assert n.huippu() < 16000 * 1.02
            await soitto
            assert koti.p.kaiuttimet[t].soitin.toistin._jono.hypyt == 0
        await koti.ma.asiakas(x["soitin"]["tunnus"]).group.stop()
        await odota(lambda: not koti.p.kaiuttimet[t].soitin.soi, mita="musiikki loppui, soi on false")
        assert (await koti.kaiutin(t))["soi"] is False
    assert abs(tasot[0] - tasot[1]) < 0.01 * tasot[0], tasot


async def test_palo_ja_kuulutus_ilman_pitoaanta(talo, bluez):
    k, t = await hereille(talo, bluez, voimakkuus=30)
    aseta, soi_nostossa = talo.p.ohjaus.aseta, []

    async def valvottu(nielu, voimakkuus=None, mykistetty=None):
        if voimakkuus != 30:
            soi_nostossa.append(talo.p.kaiuttimet[t].pito.soi)
        await aseta(nielu, voimakkuus, mykistetty)
    talo.p.ohjaus.aseta = valvottu
    async with Kuuntelija(k) as n:
        await asyncio.sleep(1)
        alku = len(n.data)
        _c, o = await talo("POST", "kuulutus", data=puhe(1.0), params={"laji": "palo", "vali_s": 60}, headers=WAV)
        assert o["kaiuttimet"][0]["kuuluu"] is True
        assert await taso(talo) == (100, False) and virtoja() == 0
        assert (await hereilla(talo, t))["tila"] == "tauko"
        await odota(lambda: voima(n.data[-9600:], 300) > 5000, mita="puhe kuuluu")
        talo.p.kaiuttimet[t].kuuluttaja._luuppi = None      # kuin kaiutin, jonka kaikki uudet yritykset epäonnistuivat
        await asyncio.sleep(3)                       # palovaihe jatkuu kuulutusten välissä
        assert virtoja() == 0 and await taso(talo) == (100, False), "pitoääni soi täydellä voimakkuudella"
        assert max(abs(v) for v in array.array("h", bytes(n.data[-S:]))) == 0
        assert huippuvoima(n.data[alku:alku + S // 2], 30) < 40, "pitoääni nousi kuulutuksen mukana"
        await talo("POST", "palo/ohi")
        await odota(virtoja, 4, "pitoääni palaa")
        assert await taso(talo) == (30, False)
        for laji in ("sauna", "muu"):
            await talo("POST", "kuulutus", {"laji": laji})
            assert virtoja() == 0
            await odota(virtoja, 6, "pitoääni palaa")
    assert len(soi_nostossa) == 3 and not any(soi_nostossa), "voimakkuus nousi, kun pitoääni vielä soi"
    assert (await talo("POST", f"kaiuttimet/{t}/kokeile"))[0] == 200


async def test_voimakkuus_ja_mykistys(talo, bluez):
    k, t = await hereille(talo, bluez, voimakkuus=30)
    async with Kuuntelija(k) as n:
        await asyncio.sleep(1)
        await talo("PATCH", f"kaiuttimet/{t}", {"voimakkuus": 100})
        await asyncio.sleep(2)
        assert n.huippu() <= pi.KATTO + 10, "voimakkuuden nosto toi pitoäänen kuuluviin"
        assert 55 < voima(n.data[-S:], 30) < 75
        await talo("PATCH", f"kaiuttimet/{t}", {"voimakkuus": 10})
        assert (await hereilla(talo, t))["tila"] == "hiljaa"
        await talo("PATCH", f"kaiuttimet/{t}", {"voimakkuus": 20, "mykistetty": True})
        assert (await hereilla(talo, t))["tila"] == "mykistetty" and await taso(talo) == (20, True)
        await asyncio.sleep(1.5)
        assert max(abs(v) for v in array.array("h", bytes(n.data[-S // 2:]))) == 0, "mykistys ohitettiin"
        for arvo in (False, True):
            await talo("PATCH", f"kaiuttimet/{t}", {"pida_hereilla": arvo})
            assert await taso(talo) == (20, True) and (await talo.kaiutin(t))["mykistetty"] is True
        await talo("PATCH", f"kaiuttimet/{t}", {"mykistetty": False})
        await odota(lambda: voima(n.data[-S // 2:], 30) > 3, 4, "20 prosentilla kulkee")
        assert (await hereilla(talo, t))["tila"] == "paalla"


async def test_sammunut_yhdistyy_itse_ja_asetus_sailyy(talo, bluez, monkeypatch):
    k, t = await hereille(talo, bluez)
    # Seuraava oma yritys on kaukana: paluu tulee kaiuttimen omasta yhteydestä.
    monkeypatch.setattr(pm, "YRITYSVALIT", (300,))
    k.virta = False
    bluez.katkea(k)
    await odota(lambda: talo.p.kaiuttimet[t].tila == "ei_tavoitettavissa")
    await odota(lambda: not talo.p.kaiuttimet[t].pito.soi)
    assert (await hereilla(talo, t))["tila"] == "odottaa"
    await asyncio.sleep(1.5)
    k.virta = True
    bluez.yhdisty(k)
    await odota(lambda: talo.p.kaiuttimet[t].tila == "yhdistetty", 3, "käynnistetty kaiutin yhdistyy itse")
    await odota(virtoja, 3, "pitoääni jatkuu")
    # Kaiutin, joka ei yhdistä itse: lisäosa yrittää.
    monkeypatch.setattr(pm, "YRITYSVALIT", (1, 2))
    k.virta = False
    bluez.katkea(k)
    await odota(lambda: talo.p.kaiuttimet[t].tila == "ei_tavoitettavissa")
    await asyncio.sleep(2)
    k.virta = True
    await odota(lambda: talo.p.kaiuttimet[t].pito.soi, 8, "lisäosa yhdistää ja pitoääni jatkuu")
    await talo.kiinni()
    await odota(lambda: not virtoja(), 3, "sammutus lopettaa")
    assert not saikeita(), "säie jäi elämään"
    toinen = await Talo(talo.asetukset.data, talo.asetukset.ma_osoite).auki()
    try:
        await odota(virtoja, mita="asetus säilyi uudelleenkäynnistyksen yli")
        await toinen("POST", f"kaiuttimet/{t}/katkaise")
        await odota(lambda: not virtoja(), 3)
        await toinen.valmis(await toinen("POST", f"kaiuttimet/{t}/yhdista"))
        await odota(virtoja, 4)
        await toinen("DELETE", f"kaiuttimet/{t}", {"vahvistus": True})
        await odota(lambda: not virtoja(), 3)
        await odota(lambda: not saikeita(), 2, "poistetun kaiuttimen säie jäi")
    finally:
        await toinen.kiinni()
    await talo.auki()


async def test_sulku_kesken_kuulutuksen_ei_jata_saietta(talo, bluez):
    _k, t = await hereille(talo, bluez)
    await talo("POST", f"kaiuttimet/{t}/kokeile")
    await talo.kiinni()                              # tason palautus ei saa käynnistää pitoääntä uudelleen
    await odota(lambda: not saikeita(), 2, "säie jäi elämään")
    await talo.auki()


async def test_soittimen_sulku_ei_kaynnista_pitoaanta(talo, bluez):
    _k, t = await hereille(talo, bluez)
    k = talo.p.kaiuttimet[t]
    pysayta = k.soitin.pysayta

    async def tasolla():
        await pysayta()
        await k.palauta_taso()                       # Music Assistantin viimeinen tason muutos sulkemisen aikana
    k.soitin.pysayta = tasolla
    await talo.kiinni()
    await odota(lambda: not saikeita(), 2, "säie jäi elämään")
    k.soitin.pysayta = pysayta
    await talo.auki()


async def test_tauko_haun_ja_liittamisen_ajan(talo, bluez):
    _k, t = await hereille(talo, bluez)
    haku = (await talo("POST", "haku", {"kesto_s": 10}))[1]["tehtava"]["id"]
    await odota(lambda: not virtoja(), 1, "pitoääni tauolle heti haun alkaessa")
    h = await hereilla(talo, t)
    assert h["tila"] == "tauko" and "haku" in h["selite"]
    await asyncio.sleep(2.2)                         # valvontakierros ei käynnistä sitä kesken haun
    assert not virtoja()
    await talo("DELETE", f"tehtavat/{haku}")
    await odota(virtoja, 0.8, "pitoääni palaa heti haun jälkeen")
    toinen = bluez.lisaa(Kaiutin("00:00:5E:00:53:B2", "E"))
    await talo.p.hae(1).ajo
    await odota(virtoja, 0.8)
    toinen.aani = False                              # liittäminen jää odottamaan ääntä
    liita = (await talo("POST", "kaiuttimet", {"osoite": toinen.osoite, "nimi": "Eteinen", "ylita_suositus": True}))[1]["tehtava"]["id"]
    await odota(lambda: not virtoja(), 1, "pitoääni tauolle liittämisen ajaksi")
    await talo("DELETE", f"tehtavat/{liita}")
    await odota(virtoja, 1.5, "pitoääni palaa liittämisen jälkeen")
    # Taustan uudelleenyhteys toiseen kaiuttimeen ei keskeytä.
    async with talo.p.radio:
        talo.p.kaiuttimet[t].pida()
        await asyncio.sleep(1.2)
        assert virtoja()


async def test_tauko_ei_odota_valvontakierrosta(talo, bluez):
    _k, t = await hereille(talo, bluez)
    k, tilat = talo.p.kaiuttimet[t], []
    k.pida = lambda: tilat.append(talo.p._hakee())
    talo.p._pida()
    assert tilat == [False]
    tilat.clear()
    haku = talo.p.hae(1)
    assert tilat == [True], "tauolle jo ennen kuin haku pääsee radioon"
    tilat.clear()
    loppu = asyncio.Event()
    haku.ajo.add_done_callback(lambda _t: loppu.set())
    k.pida = lambda: tilat.append((talo.p._hakee(), haku.ajo.done()))
    await loppu.wait()
    assert (False, False) in tilat, "takaisin tehtävän omassa lopussa"
    del k.pida


async def test_usean_kaiuttimen_kuorma(talo, bluez):
    _k, t = await hereille(talo, bluez)
    y = await talo.lisaa(bluez.lisaa(Kaiutin("00:00:5E:00:53:B2", "E")), "Eteinen", ylita_suositus=True)
    assert y["pida_hereilla"] is False and "yhtä muuta kaiutinta" in y["hereilla"]["huomautus"], "kuorma kerrotaan ennen valintaa"
    assert (await hereilla(talo, t))["huomautus"] is None
    await talo("PATCH", f"kaiuttimet/{y['tunnus']}", {"pida_hereilla": True})
    assert "pätkiä" in (await hereilla(talo, t))["huomautus"]
    talo.p.kaiuttimet[y["tunnus"]].tieto.sovitin_osoite = "00:00:5E:00:53:02"
    assert (await hereilla(talo, t))["huomautus"] is None, "eri sovitin ei kuormita tätä"


async def test_varoitus_kun_akku_laskee(talo, bluez):
    _k, t = await hereille(talo, bluez)
    polku = "/org/bluez/hci0/dev_" + A.replace(":", "_")

    async def akku(arvo):
        from dbus_fast import Variant
        bluez.akku[polku] = arvo
        if arvo == 80:
            bluez.signaali("/", "org.freedesktop.DBus.ObjectManager", "InterfacesAdded", "oa{sa{sv}}", [polku, {"org.bluez.Battery1": {"Percentage": Variant("y", arvo)}}])
        else:
            bluez.signaali(polku, "org.freedesktop.DBus.Properties", "PropertiesChanged", "sa{sv}as", ["org.bluez.Battery1", {"Percentage": Variant("y", arvo)}, []])
        await odota(lambda: talo.p.kaiuttimet[t].akkuvahti.viimeksi == arvo, 5)
        return (await hereilla(talo, t))["varoitus"]
    assert await akku(80) is None and await akku(70) is None
    v = await akku(60)
    assert v["koodi"] == "akku_laskee" and "80 → 60 %" in v["viesti"] and "laturissa" in v["ohje"]
    assert await akku(70) is None, "lataus alkoi, varoitus jäi"
    assert (await akku(50))["viesti"].count("70 → 50 %")
    o = (await talo("PATCH", f"kaiuttimet/{t}", {"pida_hereilla": False}))[1]["kaiutin"]
    assert o["hereilla"]["varoitus"] is None and o["akku"] == 50
    await akku(50)
    assert await akku(20) is None, "varoitus, vaikka asetus on pois"


@pytest.mark.parametrize("lukemat,varoittaa", [([80, 70, 80, 70], False), ([100, 95, 90, 86], False), ([100, 95, 90, 85], True), ([20, 20, 20], True), ([25, 20], True), ([90, 80, 81, 71], True), ([90, 80, 84, 74], True), ([90, 70, 75, 65], False), ([60, 61, 62, 63], False), ([None], False)])
def test_akun_raja(lukemat, varoittaa):
    a = Akkuvahti()
    for x in lukemat:
        a.lue(x)
    assert (a.varoitus() is not None) is varoittaa


def test_tasot():
    assert [virran_taso(v) for v in (100, 60, 35, 0)] == [64, 296, 512, 512]
    j = array.array("h", jakso(512))
    assert len(j) == 1470 and j[0] == 0 and max(j) == 512 and abs(sum(j)) <= 1, "tasajännitettä tai napsahdus jakson saumassa"


async def test_kaatunut_virta_avataan_uudelleen(monkeypatch):
    monkeypatch.setattr(pi, "UUSINTA_S", 0.1)
    avaukset, suljettu = [], []

    class Virta:
        def __init__(self, *_a):
            avaukset.append(1)
            self.n = 0

        def vapaata(self):
            self.n += 1
            if len(avaukset) == 1 and self.n > 1:
                raise AaniVirhe("katkesi")
            return 10000

        def kirjoita(self, d):
            assert len(d) % 2940 == 0

        def sulje(self):
            time.sleep(0.15)
            suljettu.append(1)
    p = Pito("t", Virta)
    p.aseta("n", 35)
    await odota(lambda: len(avaukset) == 2 and p.soi, 3)
    p.aseta(None, 0)
    await asyncio.sleep(0.05)
    p.aseta("n", 35)                     # säie on juuri lopettamassa
    await asyncio.sleep(0.3)
    p.aseta("n", 35)
    await odota(lambda: p.soi, 2, "nopea pois–päälle jätti pitoäänen mykäksi")
    p.aseta(None, 0)
    await odota(lambda: not p.soi and len(suljettu) == len(avaukset), 2)


@pytest.mark.parametrize("lukemat,tauko", [
    ([18], True), ([20], True), ([21], False), ([None], False), ([50, 30, 20], True), ([18, 19, 20, 21], True), ([18, 19, 20, 21, 22, 23], False),
    ([20, 21, 20, 21], True), ([10, 20], False), ([10, 20, 18], True), ([18, 14, 18], True), ([18, 14, 19], False), ([20, 30, 20], True), ([18, None, 18], True)])
def test_akkutauko(lukemat, tauko):
    a = Akkuvahti()
    for x in lukemat:
        a.lue(x)
    assert a.tauko is tauko


@pytest.mark.parametrize("voimakkuus,dbfs", [(100, -54), (50, -54), (35, -63.5), (20, -78)])
def test_pitoaanen_todellinen_taso(voimakkuus, dbfs):
    """RAJAT.md:n luvut: alle 50 %:lla KATTO jättää tason tavoitetta pienemmäksi, ja siitä kerrotaan."""
    import math
    assert 20 * math.log10(virran_taso(voimakkuus) * (voimakkuus / 100) ** 3 / 32768) == pytest.approx(dbfs, abs=0.3)
    assert pi.heikko(voimakkuus) is (voimakkuus < 50)


@pytest.mark.parametrize("akku,soi", [(15, False), (60, True)])
async def test_vahissa_oleva_akku_keskeyttaa_pitoaanen_heti(talo, bluez, monkeypatch, akku, soi):
    """Lisäosa käynnistyy tai asetus kytketään, kun akku on jo vähissä: pitoääni ei soi hetkeäkään."""
    k = bluez.lisaa(Kaiutin(A, "E"))
    x = await talo.lisaa(k, "Kylpyhuone")
    t, arvo = x["tunnus"], [akku]
    monkeypatch.setattr(talo.p.bt, "akku", lambda _o: arvo[0])
    pito, avatut = talo.p.kaiuttimet[t].pito, []
    aseta = pito.aseta
    monkeypatch.setattr(pito, "aseta", lambda n, v: (avatut.append(n), aseta(n, v)))
    await talo("PATCH", f"kaiuttimet/{t}", {"pida_hereilla": True})
    await asyncio.sleep(2.5)
    h = await hereilla(talo, t)
    if soi:
        assert h["tila"] == "paalla" and any(avatut)
        arvo[0] = 20
        await odota(lambda: not pito.soi, 4, "tauko alkaa akun laskiessa")
        return
    assert not any(avatut) and virtoja() == 0 and h["tila"] == "tauko" and h["selite"] == "Tauolla, jotta akku ei tyhjene. Laita kaiutin laturiin."
    assert "tauolla" in h["varoitus"]["viesti"]
    arvo[0] = 20
    await odota(lambda: pito.soi, 4, "jatkuu, kun akku nousee")
    assert (await hereilla(talo, t))["varoitus"] is None
