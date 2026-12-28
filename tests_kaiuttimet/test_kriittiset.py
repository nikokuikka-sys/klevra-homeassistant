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
from kaiuttimet.aani import AaniVirhe
from test_kuulutus import huippuvoima, puhe, taso, voima
from test_kuulutusaanet import kansio, ogg, pcm  # noqa: F401
from test_kuuntelu import WAV, B, aanet, kokeile, rauha  # noqa: F401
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


async def test_epaonnistunut_soitto_ei_jaa_kiertamaan(talo, bluez, kielet, monkeypatch):
    """Kaiutin ei ota ääntä vastaan: kolme uutta yritystä, sitten odotetaan uutta pyyntöä."""
    assert km.UUSI_YRITYS_S == (1, 2, 4)
    monkeypatch.setattr(km, "UUSI_YRITYS_S", (0.05, 0.05, 0.05))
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
    assert len(alut) == 4 and kk._tehtava.done() and kk._tehtava.exception() is None
    await talo("POST", "kuulutus", {"laji": "vesi", "avain": "vesivuoto"})
    await asyncio.sleep(0.4)
    assert len(alut) == 8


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
    talo.p.vedet = dict.fromkeys(talo.p.vedet, time.monotonic() - 1)
    await odota(lambda: talo.p.kaiuttimet[x["tunnus"]].kuuluttaja.nyt is None, 4, "aikaraja päättää toiston")
    assert not talo.p.vesi_asti


@pytest.mark.parametrize("virhe", [AaniVirhe("poissa"), RuntimeError("vika")])
@pytest.mark.parametrize("laji", ["palo", "vesi"])
async def test_aikaraja_paattaa_vaikka_valvonta_epaonnistuu(talo, bluez, kielet, laji, virhe):
    x = await talo.lisaa(bluez.lisaa(Kaiutin(A, "E")), "Olohuone")
    kk = talo.p.kaiuttimet[x["tunnus"]].kuuluttaja
    await talo("POST", "kuulutus", HALYTYS[laji])
    kaadot = []

    async def kaatuu():
        kaadot.append(1)
        raise virhe
    talo.p._tahdista = kaatuu
    await odota(lambda: kaadot, 5)
    assert getattr(talo.p, laji + "_asti") and getattr(kk, laji), "virhe ei päätä hälytystä ennen aikarajaa"
    for d in (talo.p.palot, talo.p.vedet):
        d.update(dict.fromkeys(d, time.monotonic() - 1))
    await odota(lambda: not getattr(talo.p, laji + "_asti") and not getattr(kk, laji), 6, "aikaraja päättää hälytyksen")
    await odota(lambda: kk.nyt is None and kk._luuppi is None, 3, "hiljenee")


async def test_ilman_tiedostoa_puhe_ja_merkkiaani(talo, bluez, aanet):  # noqa: F811
    k = bluez.lisaa(Kaiutin(A, "E"))
    await talo.lisaa(k, "Olohuone")
    assert (await talo("POST", "kuulutus", {"laji": "vesi", "avain": "vesivuoto"}))[1]["virhe"]["koodi"] == "aani_puuttuu"
    assert (await talo("POST", "kuulutus", {"laji": "muu", "avain": "vesivuoto"}))[1]["virhe"]["koodi"] == "vaara_pyynto"
    assert (await talo("POST", "kuulutus", {"laji": "vesi", "avain": "sauna_lammin"}))[1]["virhe"]["koodi"] == "vaara_pyynto"
    async with Kuuntelija(k) as n:
        o = (await talo("POST", "kuulutus", data=puhe(), params={"laji": "vesi"}, headers=WAV))[1]
        assert o["valmis"] is False and o["kaiuttimet"][0]["kuuluu"] is True
        await odota(lambda: len(n.data) > 48000 and huippuvoima(n.data, 392) > 500 and huippuvoima(n.data, 300) > 1000, 15)
        await talo("POST", "vesi/ohi")


async def test_kuuntelu_on_harjoitus_ja_soi_kerran(talo, bluez, kielet, monkeypatch):
    monkeypatch.setattr(km, "_tunti", lambda: 12)
    k = bluez.lisaa(Kaiutin(A, "E"))
    x = await talo.lisaa(k, "Olohuone")
    kk = talo.p.kaiuttimet[x["tunnus"]].kuuluttaja
    for avain in ("vesivuoto", "palo_savu"):
        async with Kuuntelija(k) as n:
            e = (await kokeile(talo, x["tunnus"], aani=avain))[1]["kokeilu"]
            assert e["harjoitus"] is True and e["soi"] == "valmis" and (await taso(talo))[0] == 70, "sama taso kuin tavallisessa kuulutuksessa"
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


# ── Kuittaus ja puutteet lukemisen aikana (katselmus 27.12.2026) ──

def hidas(monkeypatch, viive):
    """Äänitteen luku kestää `viive` sekuntia. Palauttaa kutsulaskurin."""
    aito, luettu = K.sarja, []

    def sarja(*a):
        luettu.append(a)
        time.sleep(viive[0])
        return aito(*a)
    monkeypatch.setattr(K, "sarja", sarja)
    return luettu


HALYTYS = {"palo": {"laji": "palo", "avain": "palo_savu", "vali_s": 30, "halytys": "1"}, "vesi": {"laji": "vesi", "avain": "vesivuoto", "vali_s": 30}}


@pytest.mark.parametrize("laji", ["palo", "vesi"])
@pytest.mark.parametrize("missa", ["luku", "testin_keskeytys"])
async def test_kuittaus_ennen_kuin_aani_alkaa(talo, bluez, kielet, monkeypatch, laji, missa):
    x = await talo.lisaa(bluez.lisaa(Kaiutin(A, "E")), "Olohuone")
    kk, ennen = talo.p.kaiuttimet[x["tunnus"]].kuuluttaja, await taso(talo)
    if missa == "luku":
        luettu = hidas(monkeypatch, [0.6])
    else:
        luettu = []

        async def keskeyta():
            luettu.append(1)
            await asyncio.sleep(0.5)
        monkeypatch.setattr(talo.p, "_keskeyta_testi", keskeyta)
    pyynto = asyncio.create_task(talo("POST", "kuulutus", HALYTYS[laji]))
    await odota(lambda: luettu, 5)
    assert (await talo("GET", "tila"))[1]["halytys"][f"{laji}_kaynnissa"] is True, "hälytys on kirjattu jo ennen ääntä"
    assert (await talo("POST", f"{laji}/ohi", {"halytys": "1"}))[0] == 200
    koodi, o = await pyynto
    assert koodi == 200 and o["valmis"] is False and [(r["kuuluu"], r["syy"]) for r in o["kaiuttimet"]] == [(False, "kuitattu")]
    await asyncio.sleep(0.5)
    assert kk.nyt is None and not kk.jono and not kk.palo and not kk.vesi and await taso(talo) == ennen
    assert (await talo("GET", "tila"))[1]["halytys"][f"{laji}_kaynnissa"] is False
    assert (await talo("POST", "kuulutus", HALYTYS[laji] | ({"halytys": "2"} if laji == "palo" else {})))[1]["kaiuttimet"][0]["kuuluu"] is True, "uusi hälytys soi"


async def test_toisen_halytyksen_kuittaus_ei_vaienna_uutta(talo, bluez, kielet, monkeypatch):
    x = await talo.lisaa(bluez.lisaa(Kaiutin(A, "E")), "Olohuone")
    luettu = hidas(monkeypatch, [0.5])
    pyynto = asyncio.create_task(talo("POST", "kuulutus", HALYTYS["palo"] | {"halytys": "2"}))
    await odota(lambda: luettu, 5)
    await talo("POST", "palo/ohi", {"halytys": "1"})
    assert (await pyynto)[1]["valmis"] is True and talo.p.kaiuttimet[x["tunnus"]].kuuluttaja.palo


@pytest.mark.parametrize("avain", [True, False])
@pytest.mark.parametrize("laji, hz", [("palo", 3000), ("vesi", 1047)])
async def test_ilman_aanitetta_ja_nettia_halytys_toistuu(talo, bluez, aanet, laji, hz, avain):  # noqa: F811
    """🔴 Ei äänitettä, ei puhetta: yksi pyyntö riittää, ja lisäosan oma kova ääni toistuu, kunnes se kuitataan. Puhe vaihtuu tilalle ja toistuu sekin."""
    k = bluez.lisaa(Kaiutin(A, "E"))
    x = await talo.lisaa(k, "Olohuone")
    kk, ennen = talo.p.kaiuttimet[x["tunnus"]].kuuluttaja, await taso(talo)
    alut = await _soineet(kk)
    runko = {a: b for a, b in (HALYTYS[laji] | {"avain": {"palo": "palo_kaasu", "vesi": "vesivuoto"}[laji]}).items() if avain or a != "avain"}
    async with Kuuntelija(k) as n:
        koodi, o = await talo("POST", "kuulutus", runko)
        if laji == "vesi" and avain:
            assert koodi == 409 and o["virhe"]["koodi"] == "aani_puuttuu", "Home Assistant lähettää puheen vasta virheestä"
        else:
            assert koodi == 200 and o["valmis"] is False and o["kaiuttimet"][0]["kuuluu"] is True
        assert (await talo("GET", "tila"))[1]["halytys"][laji + "_kaynnissa"] is True
        await odota(lambda: len(alut) >= 3, 15, "toistuu ilman uutta pyyntöä")
        assert huippuvoima(n.data, hz) > 10000
    assert all(a.aanet[0] is km.MERKIT[laji + "_yksin"] and a.toisto and a.aanet[-1].kesto_s == K.KIERROSTAUKO_S for a in alut)
    o = (await talo("POST", "kuulutus", data=puhe(), params={a: str(b) for a, b in runko.items() if a != "avain"}, headers=WAV))[1]
    assert o["valmis"] is False and o["kaiuttimet"][0]["kuuluu"] is True
    m = len(alut)
    await odota(lambda: len(alut) >= m + 3, 40, "puhe toistuu")
    assert all(a.aanet[0] is km.MERKIT[laji] and len(a.aanet) == 3 for a in alut[m + 1:])
    if avain:                                             # huoneet voivat muuttua: puhe pyydetään joka kerta, ja entinen soi sillä välin
        koodi, o = await talo("POST", "kuulutus", runko)
        assert (koodi == 409 if laji == "vesi" else o["valmis"] is False) and len(kk._luuppi.aanet) == 3
    await talo("POST", f"{laji}/ohi", {"halytys": "1"})
    await odota(lambda: kk.nyt is None and not kk.jono, 2)
    m = len(alut)
    await rauha(talo)
    await asyncio.sleep(1.5)
    assert len(alut) == m and await taso(talo) == ennen and not talo.p._luupit


async def test_vuoto_jatkuu_palon_kuittauksesta(talo, bluez, kielet):
    """Kaksi vuotoa: kesken ollut ja palon aikana alkanut. Molemmat jatkuvat heti, ilman uutta pyyntöä. Kuitattu ei jatku."""
    x = await talo.lisaa(bluez.lisaa(Kaiutin(A, "E")), "Olohuone")
    kk, ennen = talo.p.kaiuttimet[x["tunnus"]].kuuluttaja, await taso(talo)
    for ensin in ("vesi", "palo"):
        await talo("POST", "kuulutus", HALYTYS[ensin])
        await talo("POST", "kuulutus", HALYTYS["palo" if ensin == "vesi" else "vesi"])
        assert kk.nyt.laji == "palo"
        await talo("POST", "palo/ohi", {"halytys": "1"})
        await odota(lambda: kk.nyt is not None and kk.nyt.laji == "vesi", 1, "vuoto jatkuu heti")
        await odota(lambda: kk.soi, 5)
        assert kk._luuppi.toisto and kk.vesi
        await asyncio.sleep(0.6)                           # myöhässä alkanut ääni ottaa tason takaisin
        assert (await taso(talo))[0] == 80
        await talo("POST", "vesi/ohi")
        await rauha(talo)
        assert await taso(talo) == ennen
    await talo("POST", "kuulutus", HALYTYS["vesi"])
    await talo("POST", "kuulutus", HALYTYS["palo"])
    await talo("POST", "vesi/ohi")
    await talo("POST", "palo/ohi", {"halytys": "1"})
    await rauha(talo)
    await asyncio.sleep(0.5)
    assert kk.nyt is None and not kk.vesi and await taso(talo) == ennen, "kuitattu vuoto ei palaa"


async def test_vuoto_jatkuu_vain_valituissa_kaiuttimissa(talo, bluez, kielet):
    x = await talo.lisaa(bluez.lisaa(Kaiutin(A, "E")), "Olohuone")
    y = await talo.lisaa(bluez.lisaa(Kaiutin(B, "E")), "Keittiö", ylita_suositus=True)
    kx, ky = (talo.p.kaiuttimet[a["tunnus"]].kuuluttaja for a in (x, y))
    await talo("POST", "kuulutus", HALYTYS["vesi"] | {"kaiuttimet": [x["tunnus"]]})
    await talo("POST", "kuulutus", HALYTYS["palo"])
    assert ky.nyt.laji == "palo"
    await talo("POST", "palo/ohi")
    await odota(lambda: kx.nyt is not None and kx.nyt.laji == "vesi", 2)
    await asyncio.sleep(0.5)
    assert ky.nyt is None and not ky.vesi
    p, k = talo.p, talo.p.kaiuttimet[x["tunnus"]]
    assert p._vesiluuppi(k)
    vedet, p.vedet = p.vedet, dict.fromkeys(p.vedet, time.monotonic() - 0.1)
    assert p._vesiluuppi(k) is None, "vanhentunut vuoto ei jatku"
    p.vedet = vedet
    await talo("POST", "vesi/ohi")


@pytest.mark.parametrize("kuitattu", [False, True])
async def test_vuoto_palaavaan_kaiuttimeen(talo, bluez, kielet, monkeypatch, kuitattu):
    monkeypatch.setattr(km, "UUSI_YRITYS_S", (0.05, 0.05, 0.05))
    k = bluez.lisaa(Kaiutin(A, "E"))
    x = await talo.lisaa(k, "Olohuone")
    kk = talo.p.kaiuttimet[x["tunnus"]].kuuluttaja
    await talo("POST", "kuulutus", HALYTYS["vesi"])
    await odota(lambda: kk.soi, 3)
    bluez.katkea(k)
    await odota(lambda: not talo.p.kaiuttimet[x["tunnus"]].halytys()["kuuluu"], 5)
    await odota(lambda: kk._tehtava.done(), 10, "uudet yritykset loppuivat")
    alut = await _soineet(kk)
    if kuitattu:
        await talo("POST", "vesi/ohi")
    await talo("POST", f"kaiuttimet/{x['tunnus']}/yhdista", {})
    await odota(lambda: talo.p.kaiuttimet[x["tunnus"]].halytys()["kuuluu"], 15)
    if kuitattu:
        await asyncio.sleep(1.5)
        assert kk.nyt is None and not kk.vesi
        return
    await odota(lambda: kk.nyt is not None and kk.nyt.laji == "vesi" and kk.soi, 5, "vuoto jatkuu ilman uutta pyyntöä")
    assert alut
    await talo("POST", "vesi/ohi")


@pytest.mark.parametrize("vaihe", ["soi", "tauko"])
async def test_ei_valmis_kaiutin_ei_jatka_kuitattua(talo, bluez, kielet, monkeypatch, vaihe):
    """Kaiutin ei ole valmis kuittaushetkellä: palatessaan se ei soita kuitattua hälytystä vaan sen, joka yhä jatkuu."""
    monkeypatch.setattr(km, "UUSI_YRITYS_S", (1, 1, 1))
    ogg(kielet / "fi/palo_haka.ogg", pcm(0.6, hz=5000, taso=0.6, taajuus=44100))
    x = await talo.lisaa(bluez.lisaa(Kaiutin(A, "E")), "Olohuone")
    k = talo.p.kaiuttimet[x["tunnus"]]
    kk = k.kuuluttaja
    await talo("POST", "kuulutus", {"laji": "palo", "avain": "palo_haka", "halytys": "2", "vali_s": 60})
    await talo("POST", "kuulutus", HALYTYS["palo"])
    await odota(lambda: kk.nyt is not None and kk.nyt.halytys == "1" and kk.soi, 15)
    if vaihe == "tauko":
        aito, kk.nielu = kk.nielu, lambda: None
        kk._seis.set()
        kk.lisaa(talo.p._palokuulutus)
        await odota(lambda: kk.nyt is None, 3)
    alut, halytys = await _soineet(kk), k.halytys
    k.halytys = lambda: {"kuuluu": False, "syy": "aani_ei_valmis", "selite": ""}
    await talo("POST", "palo/ohi", {"halytys": "1"})
    k.halytys = halytys
    if vaihe == "tauko":
        kk.nielu = aito
    assert kk._luuppi.halytys == "2"
    await odota(lambda: kk.nyt is not None and kk.nyt.halytys == "2" and kk.soi, 3)
    await asyncio.sleep(1)
    assert alut and all(a.halytys == "2" for a in alut)
    await talo("POST", "palo/ohi")


async def test_uusi_palo_kuittauksen_kanssa_yhta_aikaa(talo, bluez, kielet):
    """Kuittaus vaientaa vain vanhan, vaikka uusi hälytys tulee ennen kuin tason palautus on alkanut."""
    x = await talo.lisaa(bluez.lisaa(Kaiutin(A, "E")), "Olohuone")
    kk = talo.p.kaiuttimet[x["tunnus"]].kuuluttaja
    await talo("POST", "kuulutus", HALYTYS["palo"])
    odottaa = kk.palo_ohi()
    kk.lisaa(km.Kuulutus("palo", 100, [km.MERKIT["palo"]], toisto=True, halytys="2"))
    await odottaa
    await odota(lambda: kk.nyt is not None and kk.nyt.halytys == "2" and kk.soi, 3)
    assert kk.palo and kk._luuppi.halytys == "2" and (await taso(talo))[0] == 100
    await talo("POST", "palo/ohi")


@pytest.mark.parametrize("laji", ["palo", "vesi"])
async def test_luuppi_jatkuu_pyynnon_puutteista_huolimatta(talo, bluez, kielet, monkeypatch, laji):
    """Pyyntö ilman avainta, pelkkä puhe ja liian hidas luku: sama äänite jatkaa toistumista."""
    x = await talo.lisaa(bluez.lisaa(Kaiutin(A, "E")), "Olohuone")
    kk, alut, aito = talo.p.kaiuttimet[x["tunnus"]].kuuluttaja, [], None
    aito = kk._yksi

    async def yksi(k):
        alut.append(k.toisto)
        return await aito(k)
    kk._yksi = yksi
    await talo("POST", "kuulutus", HALYTYS[laji])
    ilman = {k: v for k, v in HALYTYS[laji].items() if k != "avain"}
    viive = [0]
    hidas(monkeypatch, viive)
    for nimi in ("ilman_avainta", "puhe", "hidas"):
        if nimi == "puhe":
            o = (await talo("POST", "kuulutus", data=puhe(), params={k: str(v) for k, v in ilman.items()}, headers=WAV))[1]
        else:
            viive[0] = 1.3 if nimi == "hidas" else 0
            o = (await talo("POST", "kuulutus", HALYTYS[laji] | {"huoneet": ["Keittiö"]} if nimi == "hidas" else ilman))[1]
        assert o["valmis"] is True and o["kaiuttimet"][0]["kuuluu"] is True, nimi
        n = len(alut)
        await odota(lambda: len(alut) >= n + 2, 25, f"{nimi}: toisto jatkuu")
    assert all(alut), "väliin ei tullut toistumatonta kuulutusta"
    await talo("POST", f"{laji}/ohi", {"halytys": "1"})
    await odota(lambda: kk.nyt is None and not kk.jono, 1)


async def test_eri_halytyksen_puhe_soi_luupin_valissa(talo, bluez, kielet):
    """Savuhälytys toistuu, ja kaasulle ei ole äänitettä: kaasun puhe kuuluu, ja savu jatkuu sen jälkeen."""
    k = bluez.lisaa(Kaiutin(A, "E"))
    x = await talo.lisaa(k, "Olohuone")
    kk, alut = talo.p.kaiuttimet[x["tunnus"]].kuuluttaja, []
    aito = kk._yksi

    async def yksi(v):
        alut.append(v.toisto)
        return await aito(v)
    kk._yksi = yksi
    await talo("POST", "kuulutus", HALYTYS["palo"])
    o = (await talo("POST", "kuulutus", HALYTYS["palo"] | {"avain": "palo_kaasu"}))[1]
    assert o["valmis"] is False and o["kaiuttimet"][0]["kuuluu"] is True, "puhe pyydetään"
    async with Kuuntelija(k) as n:
        o = (await talo("POST", "kuulutus", data=puhe(), params={"laji": "palo", "halytys": "1", "vali_s": "30"}, headers=WAV))[1]
        assert o["valmis"] is False
        await odota(lambda: False in alut and alut[-1] is True and len(alut) > alut.index(False) + 1, 30, "savuhälytys jatkuu puheen jälkeen")
        assert huippuvoima(n.data, 300) > 1000, "puhe kuului"
    await talo("POST", "palo/ohi", {"halytys": "1"})
    await odota(lambda: kk.nyt is None and not kk.jono, 1)


async def test_hitaan_ensiluvun_jalkeen_kaikki_kielet(talo, bluez, kielet, monkeypatch):
    """Ensimmäinen luku myöhästyy: hälytysääni heti, ja puhe samasta hälytyksestä vaihtuu äänitteeseen, kun se on luettu."""
    x = await talo.lisaa(bluez.lisaa(Kaiutin(A, "E")), "Olohuone")
    kk, viive = talo.p.kaiuttimet[x["tunnus"]].kuuluttaja, [1.3]
    hidas(monkeypatch, viive)
    o = (await talo("POST", "kuulutus", HALYTYS["palo"]))[1]
    assert o["valmis"] is False and o["kaiuttimet"][0]["kuuluu"] is True and kk.nyt.aanet[0] is km.MERKIT["palo_yksin"] and kk.nyt.toisto
    viive[0] = 0
    o = (await talo("POST", "kuulutus", data=puhe(), params={"laji": "palo", "halytys": "1", "vali_s": "30"}, headers=WAV))[1]
    assert o["valmis"] is True and talo.p._palokuulutus.toisto


async def test_puhe_avaimella_vaihtuu_aanitteeseen(talo, bluez, kielet):
    """Puheen mukana tullut avain ja huoneet riittävät, vaikka lisäosa olisi käynnistynyt kesken hälytyksen."""
    await talo.lisaa(bluez.lisaa(Kaiutin(A, "E")), "Olohuone")
    saatu, aito = [], K.sarja
    K_sarja = lambda *a: saatu.append(a) or aito(*a)  # noqa: E731
    K.sarja, vanha = K_sarja, K.sarja
    try:
        o = (await talo("POST", "kuulutus", data=puhe(), params={"laji": "palo", "halytys": "1", "avain": "palo_savu", "huoneet": "Keittiö, Eteinen"}, headers=WAV))[1]
    finally:
        K.sarja = vanha
    assert o["valmis"] is True and talo.p._palokuulutus.toisto and list(saatu[0][1]) == ["Keittiö", "Eteinen"]


async def test_kova_merkkiaani_vain_ilman_puhetta(talo, bluez, aanet):  # noqa: F811
    await talo.lisaa(bluez.lisaa(Kaiutin(A, "E")), "Olohuone")
    soi = []
    aito = talo.p._soita

    async def soita(ks, k, *a, **kw):
        soi.append(k.aanet)
        return await aito(ks, k, *a, **kw)
    talo.p._soita = soita
    await talo("POST", "kuulutus", {"laji": "palo", "halytys": "1"})
    await talo("POST", "kuulutus", data=puhe(), params={"laji": "palo", "halytys": "1"}, headers=WAV)
    await talo("POST", "kuulutus", data=b"rikki", params={"laji": "palo", "halytys": "1"}, headers=WAV)
    assert soi[0][0] is km.MERKIT["palo_yksin"] and soi[1][0] is soi[2][0] is km.MERKIT["palo"] and len(soi[1]) == len(soi[2]) == 3, "kelvoton puhe ei vaihda soivaa puhetta merkkiääneen"
    await talo("POST", "palo/ohi")
    await talo("POST", "kuulutus", data=b"rikki", params={"laji": "palo", "halytys": "2"}, headers=WAV)
    assert soi[3][0] is km.MERKIT["palo_yksin"]
    assert huippuvoima(km.MERKIT["palo_yksin"].data, 3000 * 48000 / 24000) > 20000


async def test_vajaa_valikoima(talo, bluez, kielet):
    """Tilanne 27.12.2026: valmiina savu ja häkä kolmella kielellä, kaasu suomeksi ja kuitattu. Muut puhutaan."""
    for k, hz in HZ.items():
        ogg(kielet / f"{k}/palo_haka.ogg", pcm(0.6, hz=hz, taso=0.6, taajuus=44100))
        ogg(kielet / f"{k}/halytys_kuitattu.ogg", pcm(0.6, hz=hz, taso=0.6, taajuus=44100))
        (kielet / f"{k}/vesivuoto.ogg").unlink()
    ogg(kielet / "fi/palo_kaasu.ogg", pcm(0.6, hz=5000, taso=0.6, taajuus=44100))
    ogg(kielet / "en/evac.ogg", pcm(0.5, hz=7000, taso=0.6, taajuus=44100))
    assert [jarjestys(K.sarja(a)) for a in ("palo_savu", "palo_haka", "palo_kaasu", "halytys_kuitattu")] == [["fi", "sv", "en"], ["fi", "sv", "en"], ["fi"], ["fi", "sv", "en"]]
    assert K.sarja("vesivuoto") is None and K.sarja("halytys_ohi") is None
    x = await talo.lisaa(bluez.lisaa(Kaiutin(A, "E")), "Olohuone")
    r = {a["avain"]: a["valmis"] for a in (await talo("GET", "aanet?kieli=fi"))[1]["aanet"]}
    assert r["halytys_kuitattu"] and not r["vesivuoto"] and not r["halytys_ohi"] and r["sauna_lammin"]
    for avain in r:                                     # luettelo ja kuuntelu ovat samaa mieltä jokaisesta
        koodi, o = await kokeile(talo, x["tunnus"], aani=avain)
        assert (koodi == 200) is r[avain] and (r[avain] or o["virhe"]["koodi"] == "aani_puuttuu"), avain
        await talo.p.kaiuttimet[x["tunnus"]].kuuluttaja.pysayta()
    o = (await talo("POST", "kuulutus", {"laji": "palo", "avain": "palo_kaasu", "halytys": "1"}))[1]
    assert o["valmis"] is True and talo.p._palokuulutus.toisto


@pytest.mark.parametrize("laji", ["palo", "vesi"])
async def test_kuitattu_kuulutus_ei_palaa_uuden_halytyksen_puheen_peraan(talo, bluez, kielet, laji):
    x = await talo.lisaa(bluez.lisaa(Kaiutin(A, "E")), "Olohuone")
    kk = talo.p.kaiuttimet[x["tunnus"]].kuuluttaja
    await talo("POST", "kuulutus", HALYTYS[laji])
    await talo("POST", f"{laji}/ohi", {"halytys": "1"})
    await odota(lambda: kk.nyt is None, 3)
    alut, aito = [], kk._yksi

    async def yksi(v):
        alut.append(v)
        return await aito(v)
    kk._yksi = yksi
    await talo("POST", "kuulutus", data=puhe(1), params={"laji": laji, "halytys": "2", "vali_s": "30"}, headers=WAV)
    await odota(lambda: len(alut) >= 3, 25, "puhe toistuu")
    assert all(v.toisto and v.aanet[0] is km.MERKIT[laji] and len(v.aanet) == 3 for v in alut), "vanhan hälytyksen äänite ei jatka"


PUHE_VESI = {"params": {"laji": "vesi", "vali_s": "30"}, "headers": WAV}


async def test_vesipyynto_ilman_aanitetta_ei_paata_voimassa_olevaa(talo, bluez, aanet):  # noqa: F811
    x = await talo.lisaa(bluez.lisaa(Kaiutin(A, "E")), "Olohuone")
    kk = talo.p.kaiuttimet[x["tunnus"]].kuuluttaja
    assert (await talo("POST", "kuulutus", data=puhe(), **PUHE_VESI))[0] == 200
    assert (await talo("POST", "kuulutus", HALYTYS["vesi"]))[1]["virhe"]["koodi"] == "aani_puuttuu"
    assert kk.vesi and len(kk._luuppi.aanet) == 3 and (await talo("GET", "tila"))[1]["halytys"]["vesi_kaynnissa"] is True, "puheena soiva vuoto jatkuu"
    await talo("POST", "vesi/ohi")
    assert not talo.p.vesi_asti


@pytest.mark.parametrize("puhe_ensin", [True, False])
async def test_paallekkaiset_vesipyynnot(talo, bluez, aanet, monkeypatch, puhe_ensin):  # noqa: F811
    """Toinen pyyntö epäonnistuu äänitteen puuttumiseen, toisella on puhe: puhe soi, eikä sitä luulla kuitatuksi."""
    await talo.lisaa(bluez.lisaa(Kaiutin(A, "E")), "Olohuone")
    viiveet, aito = {True: 0.6 if puhe_ensin else 0.1, False: 0.3}, talo.p.kuuluta
    monkeypatch.setattr(talo.p, "_valmis", lambda avain, *_a: asyncio.sleep(viiveet[avain is None]))

    async def pyyda(puheena):
        return await aito("vesi", aani=km.MERKIT["sauna"] if puheena else None, avain=None if puheena else "vesivuoto", vali_s=30)
    eka = asyncio.create_task(pyyda(puhe_ensin))
    await asyncio.sleep(0.05)
    toka = asyncio.create_task(pyyda(not puhe_ensin))
    tulokset = await asyncio.gather(eka, toka, return_exceptions=True)
    ok, virhe = tulokset if puhe_ensin else tulokset[::-1]
    assert virhe.koodi == "aani_puuttuu" and [(r["kuuluu"], r["syy"]) for r in ok["kaiuttimet"]] == [(True, None)]
    assert len(talo.p.vedet) == 2 and talo.p._luupit["vesi"][1].aanet[1] is km.MERKIT["sauna"], "puhe jää toistumaan"
    await talo("POST", "vesi/ohi")


async def _soineet(kk):
    alut, aito = [], kk._yksi

    async def yksi(v):
        alut.append(v)
        return await aito(v)
    kk._yksi = yksi
    return alut


async def _pala(kk, alut, laskuri, s=2):
    await odota(lambda: len(alut) > laskuri and kk.soi, s, "ääni jatkuu ilman uutta pyyntöä")
    return alut[-1]


@pytest.mark.parametrize("oma", ["aanite", "puhe", "ei_mitaan"])
async def test_kuitatun_palon_aani_vaihtuu_toisen_aaneen(talo, bluez, kielet, oma):
    """Hälytys 2 alkoi ensin ja hälytys 1 soi luupissa. Kun 1 kuitataan, 2 kuuluu heti ja toistuu, kunnes sekin kuitataan."""
    x = await talo.lisaa(bluez.lisaa(Kaiutin(A, "E")), "Olohuone")
    kk, ennen = talo.p.kaiuttimet[x["tunnus"]].kuuluttaja, await taso(talo)
    alut = await _soineet(kk)
    toinen = {"laji": "palo", "halytys": "2", "vali_s": 60}
    if oma == "aanite":
        ogg(kielet / "fi/palo_haka.ogg", pcm(0.6, hz=5000, taso=0.6, taajuus=44100))
        await talo("POST", "kuulutus", toinen | {"avain": "palo_haka"})
    elif oma == "puhe":
        await talo("POST", "kuulutus", data=puhe(), params={k: str(v) for k, v in toinen.items()}, headers=WAV)
    else:
        await talo("POST", "kuulutus", toinen)
    await talo("POST", "kuulutus", HALYTYS["palo"])
    await odota(lambda: kk.nyt is not None and kk.nyt.halytys == "1" and kk.soi, 15)
    n = len(alut)
    await talo("POST", "palo/ohi", {"halytys": "1"})
    k = await _pala(kk, alut, n)
    odotus = {"aanite": K.sarja("palo_haka"), "puhe": km.MERKIT["palo"], "ei_mitaan": km.MERKIT["palo_yksin"]}[oma]
    assert k.halytys == "2" and k.toisto and k.aanet[0].data == odotus.data and len(k.aanet) == {"aanite": 1, "puhe": 3, "ei_mitaan": 2}[oma]
    assert (await taso(talo))[0] == 100 and talo.p._palokuulutus.halytys == "2", "myöhemmin yhdistyvä kaiutin saa saman äänen"
    n = len(alut)
    assert (await _pala(kk, alut, n, 15)).halytys == "2"
    await talo("POST", "palo/ohi", {"halytys": "2"})
    await odota(lambda: kk.nyt is None and not kk.jono, 2)
    await rauha(talo)
    assert await taso(talo) == ennen and not talo.p._luupit and not talo.p._paloaani


async def test_vaihdetun_merkkiaanen_tilalle_uusi_puhe(talo, bluez, kielet):
    x = await talo.lisaa(bluez.lisaa(Kaiutin(A, "E")), "Olohuone")
    kk = talo.p.kaiuttimet[x["tunnus"]].kuuluttaja
    await talo("POST", "kuulutus", HALYTYS["palo"])
    await talo("POST", "kuulutus", {"laji": "palo", "halytys": "2"})
    await talo("POST", "palo/ohi", {"halytys": "1"})
    assert kk._luuppi.aanet[0] is km.MERKIT["palo_yksin"]
    o = (await talo("POST", "kuulutus", {"laji": "palo", "halytys": "2"}))[1]
    assert o["valmis"] is False, "puhe pyydetään yhä"
    o = (await talo("POST", "kuulutus", data=puhe(), params={"laji": "palo", "halytys": "2"}, headers=WAV))[1]
    assert o["valmis"] is False and o["kaiuttimet"][0]["kuuluu"] is True
    assert kk._luuppi.aanet[0] is km.MERKIT["palo"] and len(kk._luuppi.aanet) == 3 and talo.p._palokuulutus.toisto
    o = (await talo("POST", "kuulutus", {"laji": "palo", "halytys": "2", "avain": "palo_savu"}))[1]
    assert o["valmis"] is True and len(kk._luuppi.aanet) == 1


async def test_luupin_aikana_tullut_puhe_jaa_talteen(talo, bluez, kielet):
    """Hälytyksen 2 puhe ei mahdu hälytyksen 1 luuppiin, mutta se soi, kun 1 kuitataan. Kaiken kuittaus unohtaa senkin."""
    x = await talo.lisaa(bluez.lisaa(Kaiutin(A, "E")), "Olohuone")
    kk = talo.p.kaiuttimet[x["tunnus"]].kuuluttaja
    toinen = {"data": puhe(), "params": {"laji": "palo", "halytys": "2"}, "headers": WAV}
    await talo("POST", "kuulutus", HALYTYS["palo"])
    await talo("POST", "kuulutus", **toinen)
    assert kk._luuppi.halytys == "1"
    await talo("POST", "palo/ohi", {"halytys": "1"})
    assert kk._luuppi.halytys == "2" and len(kk._luuppi.aanet) == 3 and kk._luuppi.aanet[0] is km.MERKIT["palo"]
    await talo("POST", "palo/ohi")
    assert not talo.p._paloaani and not talo.p._palotieto and not talo.p._luupit


async def test_kuittaus_puheiden_valissa(talo, bluez, kielet):
    """Kumpikin hälytys on vain puheena: jatkuva hälytys kuuluu heti, ei vasta seuraavasta pyynnöstä."""
    x = await talo.lisaa(bluez.lisaa(Kaiutin(A, "E")), "Olohuone")
    kk = talo.p.kaiuttimet[x["tunnus"]].kuuluttaja
    for h in ("2", "1"):
        await talo("POST", "kuulutus", data=puhe(), params={"laji": "palo", "halytys": h}, headers=WAV)
        await odota(lambda h=h: kk.nyt is not None and kk.nyt.halytys == h and kk.soi, 15)
    alut = await _soineet(kk)
    await talo("POST", "palo/ohi", {"halytys": "1"})
    k = await _pala(kk, alut, 0)
    assert k.halytys == "2" and k.toisto


async def test_muun_palon_kuittaus_ei_katkaise_luuppia(talo, bluez, kielet):
    """Hälytys 1 soi luupissa ja hälytyksen 2 puhe sen välissä. 2 kuitataan: puhe katkeaa ja 1 jatkuu. Päättyvä kaiutin ei saa ääntä."""
    x = await talo.lisaa(bluez.lisaa(Kaiutin(A, "E")), "Olohuone")
    kk = talo.p.kaiuttimet[x["tunnus"]].kuuluttaja
    alut = await _soineet(kk)
    await talo("POST", "kuulutus", HALYTYS["palo"])
    luuppi = kk._luuppi
    await talo("POST", "palo/ohi", {"halytys": "tuntematon"})
    assert kk._luuppi is luuppi and not kk._seis.is_set() and not kk.jono
    await talo("POST", "kuulutus", {"laji": "palo", "halytys": "2", "avain": "palo_kaasu"})
    await talo("POST", "kuulutus", data=puhe(), params={"laji": "palo", "halytys": "2", "avain": "palo_kaasu"}, headers=WAV)
    await odota(lambda: kk.nyt is not None and kk.nyt.halytys == "2" and kk.soi, 15)
    n = len(alut)
    await talo("POST", "palo/ohi", {"halytys": "2"})
    k = await _pala(kk, alut, n)
    assert k.halytys == "1" and k.toisto and talo.p._palokuulutus.halytys == "1"


async def test_luupin_kuittaus_kesken_toisen_pyynnon(talo, bluez, kielet, monkeypatch):
    x = await talo.lisaa(bluez.lisaa(Kaiutin(A, "E")), "Olohuone")
    kk = talo.p.kaiuttimet[x["tunnus"]].kuuluttaja
    await talo("POST", "kuulutus", HALYTYS["palo"])
    kohta = asyncio.Event()

    async def keskeyta():
        kohta.set()
        await asyncio.sleep(0.4)
    monkeypatch.setattr(talo.p, "_keskeyta_testi", keskeyta)
    pyynto = asyncio.create_task(talo("POST", "kuulutus", {"laji": "palo", "halytys": "2"}))
    await kohta.wait()
    await talo("POST", "palo/ohi", {"halytys": "1"})
    await pyynto
    assert kk._luuppi.halytys == "2" and talo.p._luupit["palo"][1].halytys == "2", "kuitatun hälytyksen ääni ei palaa"


@pytest.mark.parametrize("laji", ["palo", "vesi"])
async def test_kertakuulutuksen_virhe_ei_lopeta_luuppia(talo, bluez, kielet, monkeypatch, laji):
    x = await talo.lisaa(bluez.lisaa(Kaiutin(A, "E")), "Olohuone")
    kk = talo.p.kaiuttimet[x["tunnus"]].kuuluttaja
    monkeypatch.setattr(km, "UUSI_YRITYS_S", (0.2, 0.3))
    alut, viat = [], [0]

    async def yksi(k):
        kk.nyt, kk._valmis_viim = k, time.monotonic() + 5
        alut.append((time.monotonic(), k.toisto))
        vika = not k.toisto or viat[0] > 0
        viat[0] -= k.toisto
        k.kerro(not vika)
        await asyncio.sleep(0.05)
        kk.nyt = None
        return not vika
    kk._yksi = yksi

    async def kerta(vikoja):
        viat[0] = vikoja
        await talo("POST", "kuulutus", data=puhe(), params={k: str(v) for k, v in HALYTYS[laji].items()} | {"avain": {"palo": "palo_kaasu", "vesi": "vesi_poikki"}[laji]}, headers=WAV)
        await odota(lambda: any(not t for _a, t in alut), 3)
        i = [t for _a, t in alut].index(False)
        await asyncio.sleep(1)
        return alut[i:]
    if laji == "vesi":                                    # vesivuodolla on vain yksi avain: väliin tuleva puhe lisätään suoraan
        async def kerta(vikoja):  # noqa: F811
            viat[0] = vikoja
            kk.lisaa(km.Kuulutus("vesi", 80, [km.MERKIT["vesi"]]))
            await odota(lambda: any(not t for _a, t in alut), 3)
            i = [t for _a, t in alut].index(False)
            await asyncio.sleep(1)
            return alut[i:]
    await talo("POST", "kuulutus", HALYTYS[laji])
    jatko = await kerta(1)
    assert 0.2 <= jatko[1][0] - jatko[0][0] < 0.5 and 0.3 <= jatko[2][0] - jatko[1][0] < 0.6, "lyhyt tauko, ja toinen yritys"
    assert len(jatko) > 5 and all(t for _a, t in jatko[1:]), "luuppi jatkuu"
    alut.clear()
    jatko = await kerta(99)
    assert len(jatko) == 3 and kk.nyt is None, "jumissa olevaa kaiutinta ei yritetä loputtomiin"
    alut.clear()
    await talo("POST", "kuulutus", HALYTYS[laji])
    viat[0] = 0
    await talo("POST", f"{laji}/ohi", {"halytys": "1"})


async def test_kuittaus_uuden_yrityksen_tauolla(talo, bluez, kielet, monkeypatch):
    x = await talo.lisaa(bluez.lisaa(Kaiutin(A, "E")), "Olohuone")
    kk = talo.p.kaiuttimet[x["tunnus"]].kuuluttaja
    monkeypatch.setattr(km, "UUSI_YRITYS_S", (30,))
    alut = []

    async def yksi(k):
        alut.append(k.toisto)
        k.kerro(k.toisto)
        await asyncio.sleep(0.05)
        return k.toisto
    kk._yksi = yksi
    await talo("POST", "kuulutus", HALYTYS["vesi"])
    for teko in ("ohi", "uusi"):
        kk.lisaa(km.Kuulutus("vesi", 80, [km.MERKIT["vesi"]]))
        await odota(lambda: alut[-1] is False, 3)
        await asyncio.sleep(0.1)
        n = len(alut)
        if teko == "uusi":
            await talo("POST", "kuulutus", HALYTYS["vesi"])
            await odota(lambda: len(alut) > n and alut[-1], 1, "uusi pyyntö ei odota tauon loppua")
        else:
            await talo("POST", "vesi/ohi")
            await odota(lambda: kk._tehtava.done(), 1, "kuittaus päättää tauon")
            assert len(alut) == n
            await talo("POST", "kuulutus", HALYTYS["vesi"])
