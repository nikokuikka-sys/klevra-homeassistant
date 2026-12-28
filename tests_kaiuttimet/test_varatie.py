"""Klevran varatie: jos lisäosan oma ääni ei kuulu, Music Assistantin kautta tuleva kuulutus ei saa olla mykkä missään järjestyksessä."""

import asyncio
import re
import threading
import time
from pathlib import Path

import pytest
from conftest import odota
from kaiuttimet import kuulutus as km
from kaiuttimet import palvelu as pm
from kaiuttimet.aani import AaniVirhe
from kaiuttimet.kuulutus import MERKIT, Kuulutus
from test_kuulutus import taso
from test_soitin import A
from test_vikasieto import B, LYHYT, Virta, kuuluttaja  # noqa: F401
from tynka_bluez import Kaiutin

PITKA = MERKIT["palo"]
KUULUTUS_RAJA_S = float(re.search(r"^KUULUTUS_RAJA_S = ([\d.]+)", (Path(__file__).parents[1] / "custom_components/klevra/kaiuttimet.py").read_text(), re.M)[1])


def palo(aani=LYHYT):
    return Kuulutus("palo", 100, [aani])


def rikki(*_a):
    raise AaniVirhe("ei aukea")


async def test_kaatunut_palo_vapauttaa_ja_seuraava_ottaa_takaisin(kuuluttaja):  # noqa: F811
    k = kuuluttaja
    k._virta = rikki
    assert await k.lisaa(palo()) is False
    await odota(lambda: k.nyt is None)
    assert k.ma[-1] == 1.0 and k.tasot[-1] == "oma" and not k.varattu, "varatie on mykkä"
    # Uusi yritys ei vaimenna soivaa varatietä, ennen kuin oma ääni alkaa.
    n = len(k.ma)
    assert await k.lisaa(palo()) is False
    await odota(lambda: k.nyt is None)
    assert 0.0 not in k.ma[n:], "epäonnistuva uusinta mykisti varatien"
    k._virta = Virta
    assert await k.lisaa(palo()) is True
    await odota(lambda: k.nyt is None)
    assert k.ma[-1] == 0.0 and k.tasot[-1] == 100 and k.varattu, "oma ääni ei ottanut kaiutinta takaisin"
    await k.palo_ohi()
    assert k.ma[-1] == 1.0 and k.tasot[-1] == "oma"


@pytest.mark.parametrize("laji", ["palo", "sauna"])
async def test_jumi_vapautuu_ennen_varatieta(kuuluttaja, laji):  # noqa: F811
    k = kuuluttaja
    Virta.jumi = True
    k.lisaa(Kuulutus(laji, 60, [PITKA]))
    await asyncio.sleep(0.5)
    assert k.ma[-1] < 1.0
    await odota(lambda: k.ma[-1] == 1.0, 2.2, "Music Assistant vapautuu, kun lisäosa ei saa ääntä")
    assert k.nyt is not None and not k.varattu
    Virta.jumi = False                       # hidas kaiutin herää: oma ääni ottaa kaiuttimen
    await odota(lambda: k.ma[-1] < 1.0 and k.tasot[-1] == 60, 2, "myöhässä alkanut oma ääni kuuluu")
    await k.pysayta()


@pytest.mark.parametrize("laji", ["palo", "vesi", "sauna"])
async def test_ei_kuulu_vasta_vapautuksen_jalkeen(talo, bluez, laji):
    """🔴 «Ei kuulu» käynnistää varatien. Musiikin liuku ja hidas tason palautus eivät saa siirtää vapautusta vastauksen jälkeen."""
    x = await talo.lisaa(bluez.lisaa(Kaiutin(A, "E")), "Kylpyhuone")
    k, auki = talo.p.kaiuttimet[x["tunnus"]], threading.Event()
    k.kuuluttaja._virta = lambda *a: auki.wait(8) and rikki()
    oikea_musiikki, oikea_palautus = k.kuuluttaja._musiikki, k.kuuluttaja._palauta
    liu_uttaa = []

    def musiikki(kerroin, taso=None, liuku_s=0.0):
        oikea_musiikki(kerroin, taso)
        liu_uttaa.append(liuku_s)
        return liuku_s > 0 and kerroin < 1.0

    async def hidas_palautus():
        await asyncio.sleep(0.8)
        await oikea_palautus()
    k.kuuluttaja._musiikki, k.kuuluttaja._palauta = musiikki, hidas_palautus
    alku = time.monotonic()
    o = (await talo("POST", "kuulutus", {"laji": laji}))[1]
    kesti = time.monotonic() - alku
    try:
        assert o["kaiuttimet"][0]["syy"] == "aani_ei_valmis"
        assert k.kuuluttaja.vapaana and not k.kuuluttaja._lukko.locked() and k.vaimennus > 0, "varatie lähtee mykkään kaiuttimeen"
        assert kesti < KUULUTUS_RAJA_S - 1, "Klevra ehtii luovuttaa ennen vastausta"
        assert liu_uttaa[0] == (km.LIUKU_ALAS_S if laji == "sauna" else 0.0)
    finally:
        auki.set()
        await talo("POST", f"{laji}/ohi")


def test_klevran_raja_on_pidempi_kuin_pisin_vastaus():
    pisin = pm.HERATYS_KATTO_S + pm.ALKU_ODOTUS_S + km.LIUKU_ALAS_S + pm.VAPAUTUS_KATTO_S
    assert KUULUTUS_RAJA_S >= pisin + 1
    assert km.VAPAUTUS_S + km.LIUKU_ALAS_S < pm.ALKU_ODOTUS_S + km.LIUKU_ALAS_S and km.PALO_NOSTO_S < pm.VAPAUTUS_KATTO_S


async def test_hidas_mutta_alkanut_ei_vapaudu(kuuluttaja):  # noqa: F811
    k = kuuluttaja

    class Hidas(Virta):
        def vapaata(self):
            return 0 if self.n and not auki.is_set() else 4096
    auki = threading.Event()
    k._virta = Hidas
    alku = k.lisaa(palo(PITKA))
    await asyncio.sleep(0.8)
    auki.set()
    assert await asyncio.wait_for(alku, 1) is True
    await odota(lambda: k.nyt is None, 4)
    assert 1.0 not in k.ma, "musiikki palasi kesken hälytyksen"


async def test_kesken_kaatunut_vapauttaa(kuuluttaja, monkeypatch):  # noqa: F811
    k = kuuluttaja

    def kaatuu(_n, _a, _nimi, _seis, _v, alkoi):
        alkoi()
        raise AaniVirhe("katkesi")
    monkeypatch.setattr(km, "soita_aani", kaatuu)
    k.lisaa(palo())
    await odota(lambda: k.nyt is None and k.ma)
    assert k.ma[-1] == 1.0 and not k.varattu


async def test_varatie_kuulutusten_valissa(kuuluttaja, monkeypatch):  # noqa: F811
    """Lisäosan vastaus katosi, vaikka ääni soi: Klevra kuuluttaa seuraavan kierroksen vain Music Assistantin kautta."""
    monkeypatch.setattr(km, "VARATIE_S", 1.2)
    k = kuuluttaja
    k.lisaa(palo())
    await odota(lambda: k.nyt is None and k.ma)
    assert k.ma[-1] == 0.0
    k.ma_pyysi()
    await odota(lambda: k.ma[-1] == 1.0, 1.5, "varatie kuuluu")
    await odota(lambda: k.ma[-1] == 0.0 and k.varattu, 3, "musiikki hiljenee taas")
    # Oma ääni lainan aikana voittaa, eikä vanha laina vapauta sitä.
    k.ma_pyysi()
    await odota(lambda: k.ma[-1] == 1.0, 1.5)
    assert await k.lisaa(palo()) is True
    await odota(lambda: k.nyt is None)
    assert k.ma[-1] == 0.0 and k.varattu
    # Uusi varatie heti perään, vaikka edellisen aika on kesken: kuuluu silti.
    k.ma_pyysi()
    await odota(lambda: k.ma[-1] == 1.0, 1, "toinen varatie kuuluu")
    # Oma kuulutus alkaa juuri, kun varatie odottaa kaiutinta: musiikki ei pamahda väliin.
    await odota(lambda: k.ma[-1] == 0.0, 3)
    n = len(k.ma)
    async with k._lukko:
        k.ma_pyysi()
        await asyncio.sleep(0.05)
        k.lisaa(palo(PITKA))
        await asyncio.sleep(0.05)
    await odota(lambda: k.soi, 2)
    assert 1.0 not in k.ma[n:] and k.tasot[-1] == 100


async def test_jumiutunut_soitto_ei_ole_soiva(kuuluttaja):  # noqa: F811
    k = kuuluttaja
    alku = k.lisaa(palo(PITKA))
    assert not k.soi
    await alku
    assert k.nyt is None or k.soi
    k.nyt = k.nyt or type("V", (), {"alkoi": alku})()
    k._valmis_viim = 0
    assert not k.soi


async def test_varatien_taso_ja_vaimennus_oikealla_aanella(talo, bluez):
    x = await talo.lisaa(bluez.lisaa(Kaiutin(A, "E")), "Kylpyhuone")
    k = talo.p.kaiuttimet[x["tunnus"]]
    await talo("PATCH", f"kaiuttimet/{x['tunnus']}", {"voimakkuus": 20})
    oikea, k.kuuluttaja._virta = k.kuuluttaja._virta, rikki
    o = (await talo("POST", "kuulutus", {"laji": "palo"}))[1]
    assert o["kaiuttimet"][0]["syy"] == "aani_ei_valmis"
    await odota(lambda: k.vaimennus == 1.0, 2, "Music Assistant kuuluu")
    k._maalta("voimakkuus", 70)                   # varatien volume_set palovaiheen aikana

    async def nousi():
        return await taso(talo) == (70, False)
    await odota(nousi, 2, "varatien taso menee kaiuttimeen")
    k.kuuluttaja._virta = oikea
    o = (await talo("POST", "kuulutus", {"laji": "palo"}))[1]
    assert o["kaiuttimet"][0]["kuuluu"] is True
    await odota(lambda: k.vaimennus == 0.0, 2)

    async def taysilla():
        return await taso(talo) == (100, False)
    await odota(taysilla, 2, "oma ääni soi täysillä")
    k.kuuluttaja._luuppi = None                   # kuin kaiutin, jonka kaikki uudet yritykset epäonnistuivat
    await odota(lambda: k.kuuluttaja.nyt is None, 12)
    k._maalta("voimakkuus", 70)                   # sama taso uudelleen
    await odota(lambda: k.vaimennus == 1.0, 2, "varatie kuulutusten välissä")


class Tasot:
    """Kaikki kaiuttimeen asetetut tasot ja niiden aikainen musiikin vaimennus."""

    def __init__(self, talo):
        self.lista, aseta = [], talo.p.ohjaus.aseta

        async def valvottu(nielu, voimakkuus=None, mykistetty=None):
            self.lista.append((voimakkuus, mykistetty))
            await aseta(nielu, voimakkuus, mykistetty)
        talo.p.ohjaus.aseta = valvottu


async def myohassa(talo, bluez, mykistetty=False, laji="palo"):
    """Palokuulutus, jonka ääni aukeaa vasta `auki`-tapahtumasta."""
    x = await talo.lisaa(bluez.lisaa(Kaiutin(A, "E")), "Kylpyhuone")
    k, auki = talo.p.kaiuttimet[x["tunnus"]], threading.Event()
    await talo("PATCH", f"kaiuttimet/{x['tunnus']}", {"voimakkuus": 30, "mykistetty": mykistetty})
    oikea = k.kuuluttaja._virta

    def hidas(*a):
        auki.wait(6)
        return oikea(*a)
    k.kuuluttaja._virta = hidas
    t = Tasot(talo)
    alku = k.kuuluttaja.lisaa(Kuulutus(laji, 100, [PITKA]))
    await odota(lambda: k.kuuluttaja.vapaana, 3, "Music Assistant vapautuu")
    await asyncio.sleep(1.3)                      # ainakin yksi valvontakierros: tasoa ei luulla käyttäjän painallukseksi
    return k, t, auki, alku


async def test_myohassa_alkava_palo_ei_kay_kayttajan_tasolla(talo, bluez):
    k, t, auki, alku = await myohassa(talo, bluez)
    assert t.lista == [(100, False)] and await taso(talo) == (100, False), "taso laski ennen kuin palon ääni soi"
    assert abs(k.vaimennus - 0.3 ** 3) < 1e-6, "Music Assistant soi palon tasolla"
    assert k.tieto.voimakkuus == 30, "palon taso tallentui käyttäjän tasoksi"
    auki.set()
    assert await alku is True
    await odota(lambda: k.vaimennus == 0.0, 1)
    await odota(lambda: k.kuuluttaja.nyt is None, 6)
    assert {v for v, _m in t.lista} == {100}, t.lista
    await talo("POST", "palo/ohi")
    assert t.lista[-1] == (30, False) and k.vaimennus == 1.0 and await taso(talo) == (30, False)


@pytest.mark.parametrize("mykistetty", [False, True])
async def test_varatie_saa_tason_myohassa_olevan_palon_aikana(talo, bluez, mykistetty):
    k, t, auki, _alku = await myohassa(talo, bluez, mykistetty)
    if mykistetty:
        assert k.vaimennus == 0.0, "mykistetty musiikki kuuluu palon tasolla"
        k._maalta("mykistetty", False)
    k._maalta("voimakkuus", 70)
    await odota(lambda: t.lista[-1] == (70, False) and k.vaimennus == 1.0, 2, "varatien kuulutus kuuluu omalla tasollaan")
    auki.set()
    await odota(lambda: k.vaimennus == 0.0 and t.lista[-1] == (100, False), 5, "oma ääni ottaa kaiuttimen")
    await talo("POST", "palo/ohi")


async def test_kaatunut_myohassa_oleva_palo_palauttaa_tason(talo, bluez, monkeypatch):
    k, t, auki, alku = await myohassa(talo, bluez)
    assert k.kuuluttaja.tasolla
    monkeypatch.setattr(k.kuuluttaja, "nielu", lambda: None)

    def kaatuu(*_a):
        raise AaniVirhe("ei aukea")
    k.kuuluttaja._virta = kaatuu
    k.kuuluttaja._seis.set()
    auki.set()
    await odota(lambda: k.kuuluttaja.nyt is None, 4)
    assert await alku is False
    k.kuuluttaja.lisaa(palo())
    await odota(lambda: k.kuuluttaja.nyt is None and not k.kuuluttaja.tasolla, 3)
    assert t.lista[-1] == (30, False) and k.vaimennus == 1.0
    await talo("POST", "palo/ohi")
    assert await taso(talo) == (30, False)


async def test_nostamaton_taso_ei_vaimenna_varatieta(talo, bluez, monkeypatch):
    from kaiuttimet.kuulutus import Kuuluttaja

    async def ei_nouse(_self, _k):
        return False
    monkeypatch.setattr(Kuuluttaja, "_nosta", ei_nouse)
    k, _t, auki, _alku = await myohassa(talo, bluez)
    assert not k.kuuluttaja.tasolla and k.vaimennus == 1.0, "taso ei noussut: vaimennus tekisi varatiestä liian hiljaisen"
    auki.set()
    await talo("POST", "palo/ohi")


async def test_myohassa_oleva_saunakuulutus_palauttaa_tason(talo, bluez):
    """Tason pitäminen ylhäällä koskee vain paloa."""
    k, t, auki, alku = await myohassa(talo, bluez, laji="sauna")
    assert not k.kuuluttaja.tasolla and t.lista[-1] == (30, False) and k.vaimennus == 1.0
    auki.set()
    assert await alku is True
