"""Kriittiset kuulutukset (palo, häkä, kaasu, vesivuoto): kolme kieltä yhtenä äänenä, toistuu kunnes kuitataan (Niko 18.12.2026)."""

import asyncio
import re
import subprocess
import time
import wave

import pytest
from conftest import Kuuntelija, odota
from kaiuttimet import kuulutus as km
from kaiuttimet import kuulutusaanet as K
from test_kuulutus import huippuvoima, puhe, taso, voima
from test_kuulutusaanet import kansio, ogg, pcm  # noqa: F401
from test_kuuntelu import WAV, aanet, kokeile, rauha  # noqa: F401
from test_soitin import A
from tynka_bluez import Kaiutin

HZ = {"fi": 5000, "sv": 5600, "en": 6200}


@pytest.fixture
def kielet(aanet):  # noqa: F811
    """Jokaisella kielellä oma korkeus."""
    for k, hz in HZ.items():
        for a in ("palo_savu", "vesivuoto"):
            ogg(aanet / f"{k}/{a}.ogg", pcm(0.6, hz=hz, taso=0.6, taajuus=44100))
    return aanet


def jarjestys(a):
    """Kielet siinä järjestyksessä, jossa ne kuuluvat äänitteessä."""
    ulos = []
    for i in range(0, len(a.data) - 8820, 8820):
        for k, hz in HZ.items():
            if voima(a.data[i:i + 8820], hz, 44100) > 8000 and ulos[-1:] != [k]:
                ulos.append(k)
    return ulos


def test_yksi_aani_kolmella_kielella(kielet):
    a = K.sarja("palo_savu")
    assert jarjestys(a) == ["fi", "sv", "en"]
    m = km.MERKIT["palo"]
    assert a.data.startswith(m.data) and a.kesto_s == pytest.approx(m.kesto_s + 3 * 0.6 + 2 * K.KIELITAUKO_S + K.KIERROSTAUKO_S, abs=0.05)
    v = K.sarja("vesivuoto")
    assert v.data.startswith(km.MERKIT["vesi"].data) and km.MERKIT["vesi"].data != m.data, "vesivuodolla ei ole evakuointimerkkiä"
    assert K.sarja("palo_savu") is not a                         # vain viimeisin on muistissa
    assert K.sarja("palo_savu") is K.sarja("palo_savu")     # toisto ei lue levyä


@pytest.mark.parametrize("nimi", ["palo", "vesi", "rauhallinen"])
def test_merkkiaani_on_puhetta_hiljaisempi(nimi, tmp_path):
    """Niko 27.12.2026: merkkiääni on pehmeä. Puhe on −16 LUFS (tee_aanet.py)."""
    a = km.MERKIT[nimi]
    with wave.open(str(tmp_path / "m.wav"), "wb") as w:
        w.setnchannels(a.kanavat)
        w.setsampwidth(2)
        w.setframerate(a.taajuus)
        w.writeframes(a.data)
    ulos = subprocess.run(["ffmpeg", "-hide_banner", "-i", str(tmp_path / "m.wav"), "-af", "ebur128", "-f", "null", "-"], capture_output=True, text=True).stderr
    assert float(re.findall(r"I:\s+(-?[\d.]+) LUFS", ulos)[-1]) == pytest.approx(-24, abs=0.5)


def test_evac_vain_palossa_merkkiaanen_jalkeen(kielet):
    ilman = K.sarja("palo_savu")
    ogg(kielet / "en/evac.ogg", pcm(0.5, hz=7000, taso=0.6, taajuus=44100))
    a, m = K.sarja("palo_savu"), km.MERKIT["palo"].kesto_s
    assert a.kesto_s == pytest.approx(ilman.kesto_s + 0.5 + K.KIELITAUKO_S, abs=0.05) and jarjestys(a) == ["fi", "sv", "en"]
    kohta = int((m + 0.2) * 44100) * 2
    assert voima(a.data[kohta:kohta + 8820], 7000, 44100) > 8000, "evac heti merkkiäänen jälkeen"
    assert huippuvoima(K.sarja("vesivuoto").data, 7000 * 48000 / 44100) < 500, "vesivuodossa ei evakuoida"
    (kielet / "en/evac.ogg").write_bytes(b"x" * 100)
    assert K.sarja("palo_savu").kesto_s == ilman.kesto_s


def test_rauhallinen_sarja_gongilla(kielet):
    for k, hz in HZ.items():
        ogg(kielet / f"{k}/halytys_ohi.ogg", pcm(0.6, hz=hz, taso=0.6, taajuus=44100))
    a = K.sarja("halytys_ohi")
    assert jarjestys(a) == ["fi", "sv", "en"] and a.data.startswith(km.MERKIT["rauhallinen"].data)
    r = {r["avain"]: r for r in K.luettelo_ulos("sv")}["halytys_ohi"]
    assert (r["valmis"], r["kriittinen"], r["kielet"]) == (True, False, ["fi", "sv", "en"])


def test_puuttuva_kieli_ei_esta_suomea(kielet):
    (kielet / "sv/palo_savu.ogg").write_bytes(b"x" * 100)             # rikki
    assert jarjestys(K.sarja("palo_savu")) == ["fi", "en"]
    (kielet / "sv/palo_savu.ogg").unlink()
    assert jarjestys(K.sarja("palo_savu")) == ["fi", "en"] and K.kriittiset_kielet("palo_savu") == ["fi", "en"]
    (kielet / "fi/palo_savu.ogg").unlink()
    assert K.sarja("palo_savu") is None and K.kriittiset_kielet("palo_savu") == [], "ilman suomea puhutaan"
    assert K.sarja("sauna_lammin") is None and K.sarja("keksitty") is None


def test_huone_joka_kielella_ja_liian_pitka_ilman_huonetta(kielet):
    ilman = K.sarja("palo_savu").kesto_s
    for k in HZ:
        ogg(kielet / f"{k}/huone_keittio.ogg", pcm(0.5, hz=300, taajuus=44100))
    assert K.sarja("palo_savu", ["Keittiö"]).kesto_s == pytest.approx(ilman + 3 * (0.5 + K.TAUKO_S), abs=0.05)
    for k in HZ:
        ogg(kielet / f"{k}/huone_keittio.ogg", pcm(25, hz=300, taajuus=44100))
    assert K.sarja("palo_savu", ["Keittiö"]).kesto_s == ilman, "yli minuutin hälytys soi ilman huonetta, ei puuttuvana"


@pytest.mark.parametrize("laji, avain, kohta, ohi", [("palo", "palo_savu", 100, "palo/ohi"), ("vesi", "vesivuoto", 80, "vesi/ohi")])
async def test_toistuu_kunnes_kuitataan(talo, bluez, kielet, laji, avain, kohta, ohi):
    k = bluez.lisaa(Kaiutin(A, "E"))
    x = await talo.lisaa(k, "Olohuone")
    kk, ennen = talo.p.kaiuttimet[x["tunnus"]].kuuluttaja, await taso(talo)
    alut, aito = [], kk._yksi

    async def yksi(v):
        alut.append(time.monotonic())
        return await aito(v)
    kk._yksi = yksi
    async with Kuuntelija(k) as n:
        koodi, o = await talo("POST", "kuulutus", {"laji": laji, "avain": avain, "vali_s": 30, "halytys": "1"})
        assert koodi == 200 and o["valmis"] is True and o["kaiuttimet"][0]["kuuluu"] is True
        assert await taso(talo) == (kohta, False)
        assert (await talo("GET", "tila"))[1]["halytys"][f"{laji}_kaynnissa"] is True
        await odota(lambda: len(alut) >= 3, 25, "sama kuulutus alkaa uudelleen ilman uutta pyyntöä")
        await odota(lambda: voima(n.data[-9600:], 5000) > 400 or voima(n.data[-9600:], 5600) > 400, 8, "puhe kuuluu")
        alku = time.monotonic()
        assert (await talo("POST", ohi, {"halytys": "1"}))[0] == 200
        await odota(lambda: kk.nyt is None, 1, "kuittaus katkaisee heti")
        assert time.monotonic() - alku < 1
        await rauha(talo)
        await asyncio.sleep(0.5)
        hiljaa = len(n.data)
        await asyncio.sleep(1)
        assert huippuvoima(n.data[hiljaa:] + bytes(19200), 5000) < 50 and not kk.jono and kk.nyt is None
    assert await taso(talo) == ennen
    assert (await talo("GET", "tila"))[1]["halytys"][f"{laji}_kaynnissa"] is False


async def test_uusi_pyynto_ei_kasaa_eika_katkaise(talo, bluez, kielet):
    x = await talo.lisaa(bluez.lisaa(Kaiutin(A, "E")), "Olohuone")
    kk = talo.p.kaiuttimet[x["tunnus"]].kuuluttaja
    for laji, avain, ohi in (("vesi", "vesivuoto", "vesi/ohi"), ("palo", "palo_savu", "palo/ohi")):
        await talo("POST", "kuulutus", {"laji": laji, "avain": avain, "vali_s": 15})
        nyt = kk.nyt
        for _ in range(4):
            o = (await talo("POST", "kuulutus", {"laji": laji, "avain": avain, "vali_s": 15}))[1]
            assert o["kaiuttimet"][0]["kuuluu"] is True
        assert kk.nyt is nyt and len(kk.jono) == 1, laji
        await talo("POST", ohi)
        await rauha(talo)


async def test_kuittaus_aivan_kuulutuksen_lopussa(talo, bluez, kielet):
    """Ääni ehti loppua ennen katkaisua: uusi kierros ei silti ala."""
    x = await talo.lisaa(bluez.lisaa(Kaiutin(A, "E")), "Olohuone")
    kk, alut = talo.p.kaiuttimet[x["tunnus"]].kuuluttaja, []

    async def yksi(k):
        alut.append(k)
        k.kerro(True)
        await asyncio.sleep(0.05)
        kk.vesi_ohi()
        return True
    kk._yksi = yksi
    await talo("POST", "kuulutus", {"laji": "vesi", "avain": "vesivuoto"})
    await asyncio.sleep(0.4)
    assert len(alut) == 1 and not kk.jono


async def test_uusi_halytystieto_korvaa_vanhan(talo, bluez, kielet):
    x = await talo.lisaa(bluez.lisaa(Kaiutin(A, "E")), "Olohuone")
    kk, alut = talo.p.kaiuttimet[x["tunnus"]].kuuluttaja, []

    async def yksi(k):
        alut.append(k.voimakkuus)
        kk.nyt, kk._valmis_viim = k, time.monotonic() + 5
        k.kerro(True)
        await asyncio.sleep(0.3)
        kk.nyt = None
        return True
    kk._yksi = yksi
    for v in (80, 70):
        await talo("POST", "kuulutus", {"laji": "vesi", "avain": "vesivuoto", "voimakkuus": v})
    await odota(lambda: len(alut) >= 5, 5, "toistuu")
    assert alut[0] == 80 and set(alut[1:]) == {70}, "vanha kuulutus ei palaa uuden väliin"
    await talo("POST", "vesi/ohi")


async def test_epaonnistunut_soitto_ei_jaa_kiertamaan(talo, bluez, kielet):
    """Kaiutin ei ota ääntä vastaan: seuraava yritys tulee vasta uudesta pyynnöstä."""
    x = await talo.lisaa(bluez.lisaa(Kaiutin(A, "E")), "Olohuone")
    kk, alut = talo.p.kaiuttimet[x["tunnus"]].kuuluttaja, []

    async def yksi(k):
        alut.append(k)
        k.kerro(False)
        await asyncio.sleep(0.02)
        return False
    kk._yksi = yksi
    await talo("POST", "kuulutus", {"laji": "vesi", "avain": "vesivuoto"})
    await asyncio.sleep(0.4)
    assert len(alut) == 1
    await talo("POST", "kuulutus", {"laji": "vesi", "avain": "vesivuoto"})
    assert len(alut) == 2


async def test_kuuntelu_ei_keskeyta_testia(talo, bluez, kielet):
    x = await talo.lisaa(bluez.lisaa(Kaiutin(A, "E")), "Olohuone")
    talo.p._testaa = lambda: True
    koodi, o = await kokeile(talo, x["tunnus"], aani="vesivuoto")
    assert koodi == 409 and o["virhe"]["koodi"] == "kaynnissa"
    assert (await talo("POST", "kuulutus", {"laji": "vesi", "avain": "vesivuoto"}))[1]["kaiuttimet"][0]["kuuluu"] is True, "oikea hälytys ei odota testiä"


async def test_palo_ohittaa_vesivuodon(talo, bluez, kielet):
    x = await talo.lisaa(bluez.lisaa(Kaiutin(A, "E")), "Olohuone")
    kk = talo.p.kaiuttimet[x["tunnus"]].kuuluttaja
    await talo("POST", "kuulutus", {"laji": "vesi", "avain": "vesivuoto"})
    await talo("POST", "kuulutus", {"laji": "palo", "avain": "palo_savu", "halytys": "1"})
    assert kk.nyt.laji == "palo" and (await taso(talo))[0] == 100
    o = (await talo("POST", "kuulutus", {"laji": "vesi", "avain": "vesivuoto"}))[1]
    assert o["kaiuttimet"][0] | {"selite": None} == {"tunnus": x["tunnus"], "nimi": "Olohuone", "kuuluu": False, "syy": "varattu", "selite": None}
    await talo("POST", "vesi/ohi")
    assert kk.nyt.laji == "palo", "vesivuodon kuittaus ei koske palohälytystä"
    await talo("POST", "palo/ohi")
    await rauha(talo)
    assert (await talo("POST", "kuulutus", {"laji": "vesi", "avain": "vesivuoto"}))[1]["kaiuttimet"][0]["kuuluu"] is True
    await talo("POST", "palo/ohi")
    assert kk.nyt.laji == "vesi", "palon loppu ei katkaise vesikuulutusta"


async def test_vesi_lakkaa_jos_home_assistant_katoaa(talo, bluez, kielet):
    x = await talo.lisaa(bluez.lisaa(Kaiutin(A, "E")), "Olohuone")
    await talo("POST", "kuulutus", {"laji": "vesi", "avain": "vesivuoto", "vali_s": 60})
    assert 140 < talo.p.vesi_asti - time.monotonic() <= 150
    talo.p.vesi_asti = time.monotonic() - 1
    await odota(lambda: talo.p.kaiuttimet[x["tunnus"]].kuuluttaja.nyt is None, 4, "aikaraja päättää toiston")
    assert not talo.p.vesi_asti


async def test_ilman_tiedostoa_puhe_ja_merkkiaani(talo, bluez, aanet):  # noqa: F811
    k = bluez.lisaa(Kaiutin(A, "E"))
    await talo.lisaa(k, "Olohuone")
    assert (await talo("POST", "kuulutus", {"laji": "vesi", "avain": "vesivuoto"}))[1]["virhe"]["koodi"] == "aani_puuttuu"
    assert (await talo("POST", "kuulutus", {"laji": "muu", "avain": "vesivuoto"}))[1]["virhe"]["koodi"] == "vaara_pyynto"
    assert (await talo("POST", "kuulutus", {"laji": "vesi", "avain": "sauna_lammin"}))[1]["virhe"]["koodi"] == "vaara_pyynto"
    async with Kuuntelija(k) as n:
        o = (await talo("POST", "kuulutus", data=puhe(), params={"laji": "vesi"}, headers=WAV))[1]
        assert o["valmis"] is False and o["kaiuttimet"][0]["kuuluu"] is True
        await rauha(talo)
        assert huippuvoima(n.data, 392) > 500 and huippuvoima(n.data, 300) > 1000


async def test_kuuntelu_on_harjoitus_ja_soi_kerran(talo, bluez, kielet):
    k = bluez.lisaa(Kaiutin(A, "E"))
    x = await talo.lisaa(k, "Olohuone")
    kk = talo.p.kaiuttimet[x["tunnus"]].kuuluttaja
    for avain in ("vesivuoto", "palo_savu"):
        async with Kuuntelija(k) as n:
            e = (await kokeile(talo, x["tunnus"], aani=avain))[1]["kokeilu"]
            assert e["harjoitus"] is True and e["soi"] == "valmis" and (await taso(talo))[0] == 40
            assert not kk.vesi and not kk.palo and not talo.p.vesi_asti
            assert e["kesto_s"] == round(sum((K.sarja(a) or K.aani(a, "fi")).kesto_s for a in K.kokeilun_osat(avain)), 1), "merkkiääni on jo äänitteessä"
            await rauha(talo)
            await asyncio.sleep(0.5)
            assert kk.nyt is None and all(huippuvoima(n.data, hz) > 400 for hz in HZ.values())
    assert (await kokeile(talo, x["tunnus"], aani="sauna_lammin"))[1]["kokeilu"]["harjoitus"] is False


async def test_kuitattu_soi_kerran_ja_uusi_halytys_keskeyttaa(talo, bluez, kielet):
    ogg(kielet / "fi/halytys_kuitattu.ogg", pcm(3, hz=5000, taso=0.6, taajuus=44100))
    k = bluez.lisaa(Kaiutin(A, "E"))
    x = await talo.lisaa(k, "Olohuone")
    kk = talo.p.kaiuttimet[x["tunnus"]].kuuluttaja
    ennen = await taso(talo)
    kuitattu = {"laji": "muu", "avain": "halytys_kuitattu", "voimakkuus": 60}
    await talo("POST", "kuulutus", {"laji": "palo", "avain": "palo_savu", "halytys": "1"})
    assert (await talo("POST", "kuulutus", kuitattu))[1]["kaiuttimet"][0]["syy"] == "varattu", "luuppi hiljenee ensin"
    await talo("POST", "palo/ohi", {"halytys": "1"})
    async with Kuuntelija(k) as n:
        o = (await talo("POST", "kuulutus", kuitattu))[1]
        assert o["valmis"] is True and o["kaiuttimet"][0]["kuuluu"] is True and (await taso(talo))[0] == 60
        await rauha(talo)
        await asyncio.sleep(0.5)
        assert kk.nyt is None and huippuvoima(n.data, 5000) > 400, "kerran, ei toistoa"
        assert await taso(talo) == ennen
    for uusi, avain, ohi in (("vesi", "vesivuoto", "vesi/ohi"), ("palo", "palo_savu", "palo/ohi")):
        await talo("POST", "kuulutus", kuitattu)
        alku = time.monotonic()
        assert (await talo("POST", "kuulutus", {"laji": uusi, "avain": avain}))[1]["kaiuttimet"][0]["kuuluu"] is True
        assert kk.nyt.laji == uusi and time.monotonic() - alku < 3.5, "uusi hälytys ei odota kuulutuksen loppua"
        o = (await talo("POST", "kuulutus", kuitattu))[1]
        assert o["kaiuttimet"][0]["syy"] == "varattu" and kk.nyt.laji == uusi
        await talo("POST", ohi)
        await rauha(talo)
