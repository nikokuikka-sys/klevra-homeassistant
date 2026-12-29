"""Valmiit kuulutukset oikeasta rajapinnasta kaiuttimeen: kuuntelu ei ole hälytys, ja oikea kuulutus soi valmiista tiedostosta."""

import asyncio
import shutil
import time

import pytest
from conftest import Kuuntelija, odota
from kaiuttimet import kuulutusaanet as K
from kaiuttimet import palvelu as pm
from test_kuulutus import huippuvoima, puhe, taso, voima
from test_kuulutusaanet import AANET, ogg, pcm
from test_soitin import A, koti, liitetty  # noqa: F401
from tynka_bluez import Kaiutin

B = "00:00:5E:00:53:B2"
WAV = {"Content-Type": "audio/wav"}
HZ = {"koekaytto": 4200, "palo_savu": 5000, "testi_loppu": 5700, "sauna_lammin": 500, "huone_keittio": 6400}


@pytest.fixture
def aanet(tmp_path, monkeypatch):
    """Oikea luettelo ja muutama ääni, jokaisella oma korkeus."""
    k = tmp_path / "aanet"
    k.mkdir()
    shutil.copy(AANET / "kuulutukset.json", k)
    for a, hz in HZ.items():
        ogg(k / f"fi/{a}.ogg", pcm(0.7, hz=hz, taso=0.6, taajuus=44100))
    monkeypatch.setattr(K, "KANSIO", k)
    return k


async def kokeile(talo, kohde, **o):
    return await talo("POST", f"kaiuttimet/{kohde}/kokeile", o)


async def rauha(talo):
    await odota(lambda: not any(k.kuuluttaja.varattu for k in talo.p.kaiuttimet.values()), 20, "kuulutus loppuu")


async def test_luettelo(talo, aanet):
    koodi, o = await talo("GET", "aanet")
    assert koodi == 200 and (o["kieli"], o["kielet"]) == ("fi", list(K.KIELET)) and len(o["aanet"]) == 33 and len(o["piilossa"]) == 30
    assert {r["avain"] for r in o["aanet"] if r["valmis"]} == {"sauna_lammin", "palo_savu"}
    assert not any(r["valmis"] for r in (await talo("GET", "aanet?kieli=sv"))[1]["aanet"])
    assert (await talo("GET", "aanet?kieli=de"))[1]["virhe"]["koodi"] == "vaara_pyynto"


async def test_kuuntelu_soi_samalla_tasolla_kuin_oikea_ja_taso_palautuu(talo, bluez, aanet):
    k = bluez.lisaa(Kaiutin(A, "E"))
    x = await talo.lisaa(k, "Olohuone")
    async with Kuuntelija(k) as n:
        koodi, o = await kokeile(talo, x["tunnus"], aani="sauna_lammin", kieli="fi")
        assert koodi == 200, o
        e = o["kokeilu"]
        assert (e["aani"], e["kieli"], e["soi"]) == ("sauna_lammin", "fi", "valmis") and 1.5 < e["kesto_s"] < 3
        assert e["kaiuttimet"] == [{"tunnus": x["tunnus"], "nimi": "Olohuone", "kuuluu": True, "syy": None, "selite": None}]
        assert await taso(talo) == (70, False)                         # sama kuin oikea saunan kuulutus
        assert (await kokeile(talo, x["tunnus"], aani="sauna_lammin"))[1]["virhe"]["koodi"] == "kaynnissa"
        await rauha(talo)
        assert huippuvoima(n.data, 500) > 500 and huippuvoima(n.data, 5000) < 500
    assert (await taso(talo))[0] == 35


async def test_palohalytyksen_kuuntelu_ei_ole_halytys(talo, bluez, aanet):
    k = bluez.lisaa(Kaiutin(A, "E"))
    x = await talo.lisaa(k, "Olohuone")
    async with Kuuntelija(k) as n:
        koodi, o = await kokeile(talo, x["tunnus"], aani="palo_savu")
        assert koodi == 200, o
        assert (await taso(talo))[0] == pm.LAJIT["muu"]                # tavallinen voimakkuus, ei hälytyksen 100
        assert not talo.p.palo_asti and not talo.p.kaiuttimet[x["tunnus"]].kuuluttaja.palo
        assert (await talo("GET", "tila"))[1]["halytys"]["palo_kaynnissa"] is False
        await rauha(talo)
        d = bytes(n.data)

    def ensin(hz, raja=400):
        return next((i for i in range(0, len(d) - 9600, 4800) if voima(d[i:i + 9600], hz) > raja), None)
    hetket = [ensin(HZ["koekaytto"]), ensin(510, 320), ensin(HZ["palo_savu"]), ensin(HZ["testi_loppu"])]
    assert None not in hetket and hetket == sorted(hetket), "ensin testin alku, sitten hälytysääni, kuulutus ja testin loppu"
    (aanet / "fi/koekaytto.ogg").unlink()
    assert (await kokeile(talo, x["tunnus"], aani="palo_savu"))[1]["virhe"]["koodi"] == "aani_puuttuu"


async def test_puhe_soi_kun_tiedostoa_ei_ole(talo, bluez, aanet):
    k = bluez.lisaa(Kaiutin(A, "E"))
    x = await talo.lisaa(k, "Olohuone")
    koodi, o = await kokeile(talo, x["tunnus"], aani="pesukone_valmis")
    assert (koodi, o["virhe"]["koodi"]) == (409, "aani_puuttuu") and not talo.p.kaiuttimet[x["tunnus"]].kuuluttaja.varattu
    async with Kuuntelija(k) as n:
        polku = f"kaiuttimet/{x['tunnus']}/kokeile"
        koodi, o = await talo("POST", polku, data=puhe(), params={"aani": "pesukone_valmis"}, headers=WAV)
        assert koodi == 200 and o["kokeilu"]["soi"] == "puhe"
        await rauha(talo)
        assert huippuvoima(n.data, 300) > 500
    o = (await talo("POST", polku, data=puhe(), params={"aani": "sauna_lammin"}, headers=WAV))[1]
    assert o["kokeilu"]["soi"] == "valmis"                             # valmis ääni voittaa puheen


async def test_kaikki_ja_syyt_kaiuttimittain(talo, bluez, aanet):
    assert (await kokeile(talo, "kaikki", aani="sauna_lammin"))[1]["virhe"]["koodi"] == "ei_loydy"
    a, b = bluez.lisaa(Kaiutin(A, "E")), bluez.lisaa(Kaiutin(B, "E"))
    x = await talo.lisaa(a, "Olohuone")
    y = await talo.lisaa(b, "Eteinen", ylita_suositus=True)
    await talo("PATCH", f"kaiuttimet/{y['tunnus']}", {"mykistetty": True})
    koodi, o = await kokeile(talo, "kaikki", aani="sauna_lammin")
    assert koodi == 200, o
    assert {r["nimi"]: (r["kuuluu"], r["syy"]) for r in o["kokeilu"]["kaiuttimet"]} == {"Olohuone": (True, None), "Eteinen": (False, "mykistetty")}
    assert (await taso(talo, B))[1] is True, "kuuntelu ei avaa mykistettyä kaiutinta"
    assert (await kokeile(talo, y["tunnus"], aani="sauna_lammin"))[1]["virhe"]["koodi"] == "mykistetty"
    await rauha(talo)
    a.virta = False
    bluez.katkea(a)
    await odota(lambda: talo.p.kaiuttimet[x["tunnus"]].tila != "yhdistetty")
    assert (await kokeile(talo, x["tunnus"], aani="sauna_lammin"))[1]["virhe"]["koodi"] == "ei_yhteytta"
    for o in ({"aani": "keksitty"}, {"aani": "koekaytto"}, {"aani": "sauna_lammin", "kieli": "de"}, {"aani": 5}):
        assert (await kokeile(talo, x["tunnus"], **o))[1]["virhe"]["koodi"] == "vaara_pyynto", o
    assert (await kokeile(talo, "kaikki"))[1]["virhe"]["koodi"] == "vaara_pyynto"


async def test_kuuntelu_ei_ala_palohalytyksen_aikana(talo, bluez, aanet):
    x = await talo.lisaa(bluez.lisaa(Kaiutin(A, "E")), "Olohuone")
    await talo("POST", "kuulutus", {"laji": "palo", "halytys": "1"})
    k = talo.p.kaiuttimet[x["tunnus"]].kuuluttaja
    k._luuppi = None                   # kuin kaiutin, jonka kaikki uudet yritykset epäonnistuivat
    await odota(lambda: k.nyt is None, 10, "hälytysääni loppui, palovaihe jatkuu")
    koodi, o = await kokeile(talo, x["tunnus"], aani="sauna_lammin")
    assert (koodi, o["virhe"]["koodi"]) == (409, "kaynnissa") and "Palohälytys" in o["virhe"]["viesti"]


async def test_palohalytys_keskeyttaa_kuuntelun(talo, bluez, aanet):
    x = await talo.lisaa(bluez.lisaa(Kaiutin(A, "E")), "Olohuone")
    await kokeile(talo, x["tunnus"], aani="palo_savu")
    o = (await talo("POST", "kuulutus", {"laji": "palo", "halytys": "1", "avain": "palo_savu", "huoneet": ["Keittiö"]}))[1]
    assert o["kaiuttimet"][0]["kuuluu"] is True and o["valmis"] is True
    assert talo.p.kaiuttimet[x["tunnus"]].kuuluttaja.nyt.laji == "palo" and (await taso(talo))[0] == 100


async def test_oikea_kuulutus_valmiista_tiedostosta(talo, bluez, aanet):
    k = bluez.lisaa(Kaiutin(A, "E"))
    await talo.lisaa(k, "Olohuone")
    async with Kuuntelija(k) as n:
        koodi, o = await talo("POST", "kuulutus", {"laji": "palo", "avain": "palo_savu", "huoneet": ["Keittiö"], "halytys": "7", "vali_s": 15})
        assert (koodi, o["valmis"]) == (200, True)
        await odota(lambda: huippuvoima(n.data[-60000:], HZ["huone_keittio"]) > 400, 12, "huone kuuluu")
    await talo("POST", "palo/ohi")
    await rauha(talo)
    o = (await talo("POST", "kuulutus", {"laji": "palo", "avain": "palo_haka"}))[1]
    assert o["valmis"] is False and o["kaiuttimet"][0]["kuuluu"] is True          # tiedosto puuttuu: hälytysääni soi heti
    await talo("POST", "palo/ohi")
    o = (await talo("POST", "kuulutus", {"laji": "palo", "avain": "sauna_lammin"}))[1]
    assert o["valmis"] is False                                                   # hälytyksessä ei soi saunan ääni
    await talo("POST", "palo/ohi")
    await rauha(talo)
    assert (await talo("POST", "kuulutus", {"laji": "sauna", "avain": "sauna_lampenee"}))[1]["virhe"]["koodi"] == "aani_puuttuu"
    assert (await talo("POST", "kuulutus", {"laji": "muu", "avain": "palo_savu"}))[1]["virhe"]["koodi"] == "vaara_pyynto"
    assert (await talo("POST", "kuulutus", {"laji": "sauna", "avain": "sauna_lammin"}))[1]["valmis"] is True


async def test_hidas_levy_ei_viivasta_halytysaanta(talo, bluez, aanet, monkeypatch):
    await talo.lisaa(bluez.lisaa(Kaiutin(A, "E")), "Olohuone")
    monkeypatch.setattr(pm, "LUKU_RAJA_S", 0.2)
    monkeypatch.setattr(K, "aani", lambda *_a, **_k: time.sleep(3))
    alku = time.monotonic()
    o = (await talo("POST", "kuulutus", {"laji": "palo", "avain": "palo_savu"}))[1]
    assert time.monotonic() - alku < 2.5 and o["valmis"] is False and o["kaiuttimet"][0]["kuuluu"] is True


async def test_musiikki_vaimenee_ja_jatkuu(koti, bluez, aanet):  # noqa: F811
    k, x = await liitetty(koti, bluez)
    soitto = asyncio.create_task(koti.ma.soita(x["soitin"]["tunnus"], 20))
    olio = koti.p.kaiuttimet[x["tunnus"]]
    async with Kuuntelija(k) as n:
        await odota(lambda: voima(n.data[-9600:], 440) > 12000, mita="musiikki soi")
        assert (await kokeile(koti, x["tunnus"], aani="sauna_lammin"))[0] == 200
        assert 0 < olio.vaimennus < 1
        await rauha(koti)
        await odota(lambda: voima(n.data[-9600:], 440) > 12000, mita="musiikki jatkuu")
    soitto.cancel()
