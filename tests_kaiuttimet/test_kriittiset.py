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


async def test_puuttuva_vesiaanite_ei_jata_vaihetta(talo, bluez, aanet):  # noqa: F811
    await talo.lisaa(bluez.lisaa(Kaiutin(A, "E")), "Olohuone")
    assert (await talo("POST", "kuulutus", HALYTYS["vesi"]))[1]["virhe"]["koodi"] == "aani_puuttuu"
    assert (await talo("GET", "tila"))[1]["halytys"]["vesi_kaynnissa"] is False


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
    assert o["valmis"] is False and o["kaiuttimet"][0]["kuuluu"] is True and kk.nyt.aanet == [km.MERKIT["palo_yksin"]]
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
    assert soi[0] == soi[2] == [km.MERKIT["palo_yksin"]] and soi[1][0] is km.MERKIT["palo"] and len(soi[1]) == 2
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
        alut.append(v.toisto)
        return await aito(v)
    kk._yksi = yksi
    await talo("POST", "kuulutus", data=puhe(1), params={"laji": laji, "halytys": "2", "vali_s": "30"}, headers=WAV)
    await odota(lambda: alut and kk.nyt is None and not kk.jono, 10, "puhe soi kerran")
    await asyncio.sleep(1)
    assert alut == [False], "vanhan hälytyksen äänite ei jatka"
