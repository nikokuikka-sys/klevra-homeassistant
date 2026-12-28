"""«Tarkista ääni» ja siirto toiselle sovittimelle. Kumpikaan ei saa jättää kaiutinta mykäksi eikä viivyttää hälytystä."""

import asyncio
import time

import pytest
from conftest import Kuuntelija, odota
from kaiuttimet import tarkistus
from kaiuttimet.aani import AaniVirhe
from kaiuttimet.kunto import Mittari
from kaiuttimet.virheet import Virhe
from test_kuulutus import puhe, voima
from test_soitin import koti, liitetty  # noqa: F401
from tynka_bluez import Kaiutin, TynkaBluez

A, B = "00:00:5E:00:53:A1", "00:00:5E:00:53:B2"
HCI0, HCI1 = "00:00:5E:00:53:01", "00:00:5E:00:53:02"
TAKKUAA = {0: lambda: False}
VANHA, UUSI = (f"/org/bluez/{h}/dev_{A.replace(':', '_')}" for h in ("hci0", "hci1"))


@pytest.fixture
async def bluez():
    b = await TynkaBluez((("hci0", HCI0), ("hci1", HCI1))).kaynnista()
    yield b
    b.sulje()


@pytest.fixture
def lyhyt(monkeypatch):
    """Tyhjä nielu näyttää radion takkuilulta (oikea Bluetooth-nielu ei), joten radion tila annetaan tässä: TAKKUAA(toistin) → tosi."""
    monkeypatch.setattr(Mittari, "nielu", lambda m, _v: m.laske("radio") if TAKKUAA[0]() and not (m.korit and m.korit[-1].get("radio")) else None)
    monkeypatch.setitem(TAKKUAA, 0, lambda: False)
    aja = tarkistus.aja
    monkeypatch.setattr(tarkistus, "aja", lambda p, k, t: aja(p, k, t, 6))


async def kaksi(talo, bluez):
    a, b = bluez.lisaa(Kaiutin(A, "E")), bluez.lisaa(Kaiutin(B, "E"))
    x, y = await talo.lisaa(a, "Kylpyhuone"), await talo.lisaa(b, "Eteinen", sovitin="hci0", ylita_suositus=True)
    await odota(lambda: all(k.nielu for k in talo.p.kaiuttimet.values()))
    return a, b, x["tunnus"], y["tunnus"]


async def lepaa(talo, osoite=B):
    return (await talo.p.ohjaus.nielut())[osoite]["lepaa"]


# ── Päättely ──

def m(radio=0, tyhjeni=0, soitto=15, virhe=None):
    return {"radio": radio, "tyhjeni": tyhjeni, "soitto_s": soitto, "virhe": virhe}


@pytest.mark.parametrize("yksin,ryhma,y,syy,taso", [
    (m(), m(), {}, "ehja", "ok"), (m(), None, {"signaali_db": 0}, "ehja", "ok"), (m(), m(3), {"kaiuttimia": 3}, "sovitin", "ei"),
    (m(3), m(9), {"signaali_db": -8}, "signaali", "ei"), (m(3), None, {"signaali_db": -8, "vayla": "usb"}, "hairio", "ei"), (m(3), None, {"signaali_db": 0}, "hairio", "ei"), (m(3), None, {}, "hairio", "ei"),
    (m(1), m(2), {}, "yksittaisia", "od"), (m(tyhjeni=3), None, {}, "laite", "ei"), (m(soitto=2), None, {}, "ei_mitattu", "od"),
    (m(), m(virhe="x"), {}, "ei_mitattu", "od"), (m(9), m(9), {"puhelutila": True}, "puhelutila", "ei")])
def test_syy_ja_teko(yksin, ryhma, y, syy, taso):
    s, t, selite, teko = tarkistus.paattele(yksin, ryhma, y)
    assert (s, t) == (syy, taso) and selite and teko
    if syy == "sovitin":
        assert "3 yhdistetyn kaiuttimen" in selite


# ── Testi ──

async def test_tarkistus_soittaa_vain_yhdesta_ja_herattaa_muut(talo, bluez, lyhyt):
    a, b, x, y = await kaksi(talo, bluez)
    async with Kuuntelija(a) as na:
        t = await talo("POST", f"kaiuttimet/{x}/tarkista")
        await odota(lambda: lepaa(talo), 5, "muut lepäävät, kun kaiutin mitataan yksin")
        await odota(lambda: voima(na.data[-19200:], 330) > 40, 5, "testiääni kuuluu")
        tila = (await talo("GET", "tila"))[1]
        assert tila["kaiuttimet"]
        assert (await talo("POST", f"kaiuttimet/{y}/kokeile"))[1]["virhe"]["koodi"] == "kaynnissa"

        async def yhdessa():
            return (await talo("GET", f"tehtavat/{t[1]['tehtava']['id']}"))[1]["tehtava"]["vaihe"] == "yhdessa"
        await odota(yhdessa, 15)
        assert await lepaa(talo) is False
        async with Kuuntelija(b) as nb:
            t = await talo.valmis(t)
            assert nb.data and not any(nb.data), "testiääni kuului väärästä kaiuttimesta"
    assert t["tila"] == "valmis", t
    r = t["tulos"]["tarkistus"]
    assert (r["syy"], r["kaiuttimia"], r["yksin"]["katkoja"]) == ("ehja", 2, 0) and r["yhdessa"]["soitto_s"] >= 5, r
    assert 0 <= r["heratys_ms"] < 1000 and not talo.p.lepaavat and not talo.p.testit


async def test_liian_monta_kaiutinta_erottuu_paikasta(talo, bluez, lyhyt):
    """Radio takkuaa vain, kun muutkin ovat hereillä: syy on sovitin, ei kaiuttimen paikka."""
    _a, _b, x, _y = await kaksi(talo, bluez)
    TAKKUAA[0] = lambda: not talo.p.lepaavat
    r = (await talo.valmis(await talo("POST", f"kaiuttimet/{x}/tarkista")))["tulos"]["tarkistus"]
    assert r["syy"] == "sovitin" and r["yksin"]["katkoja"] == 0 and r["yhdessa"]["katkoja"] >= 3 and "2 yhdistetyn" in r["selite"], r


@pytest.mark.parametrize("laji", ["palo", "sauna"])
async def test_halytys_kesken_testin(talo, bluez, lyhyt, laji):
    """🔴 Lepäävä kaiutin ei toista mitään: hälytyksen on herätettävä se itse, heti."""
    _a, b, x, _y = await kaksi(talo, bluez)
    async with Kuuntelija(b) as nb:            # ennen testiä: lepäävää kaiutinta ei voi nauhoittaa
        t = await talo("POST", f"kaiuttimet/{x}/tarkista")
        await odota(lambda: lepaa(talo), 5)
        hetki, hz = time.monotonic(), 3000 if laji == "palo" else 300
        # Vastaus odottaa myös kaiutinta, jota ei nauhoiteta: tyhjä nielu lukee silloin 2 s lohkoina. Siksi aika mitataan äänestä.
        pyynto = asyncio.create_task(talo("POST", "kuulutus", {"laji": "palo"}) if laji == "palo" else talo(
            "POST", "kuulutus", data=puhe(3), params={"laji": "sauna"}, headers={"Content-Type": "audio/wav"}))
        await odota(lambda: voima(nb.data[-9600:], hz) > 500, 4, "kuulutus kuuluu levänneestä kaiuttimesta")
        kesti = time.monotonic() - hetki
        assert kesti < (3 if laji == "sauna" else 1.3), kesti        # palo ilman testiä 0,65 s, saunan alussa on merkkiääni
        v = await pyynto
        assert v[0] == 200 and all(r["kuuluu"] for r in v[1]["kaiuttimet"]) and await lepaa(talo) is False
    assert (await talo.valmis(t))["tila"] != "valmis" and not talo.p.lepaavat and not await lepaa(talo)


@pytest.mark.parametrize("miten", ["perutaan", "kaatuu", "ei_heraa_heti"])
async def test_kaiutin_heraa_aina(talo, bluez, lyhyt, monkeypatch, miten):
    _a, _b, x, _y = await kaksi(talo, bluez)
    if miten == "kaatuu":
        async def soita(*_a):
            await asyncio.sleep(0.5)
            raise RuntimeError("rikki")
        monkeypatch.setattr(tarkistus, "soita", soita)
    if miten == "ei_heraa_heti":
        oikea, n = talo.p.ohjaus.lepuuta, []

        async def lepuuta(nielu, lepo):
            n.append(lepo)
            if not lepo and n.count(False) == 1:
                raise AaniVirhe("ei onnistu")
            await oikea(nielu, lepo)
        monkeypatch.setattr(talo.p.ohjaus, "lepuuta", lepuuta)
    t = await talo("POST", f"kaiuttimet/{x}/tarkista")
    await odota(lambda: lepaa(talo), 5)
    if miten != "kaatuu":
        await talo("DELETE", f"tehtavat/{t[1]['tehtava']['id']}")
    await talo.valmis(t)

    async def hereilla():
        return not await lepaa(talo) and not talo.p.lepaavat
    await odota(hereilla, 4, "kaiutin herää")


async def test_lisaosan_kaatuessa_lepaamaan_jaanyt_heratetaan(talo, bluez):
    b = bluez.lisaa(Kaiutin(B, "E"))
    await talo.lisaa(b, "Eteinen")
    lepuutukset, oikea = [], talo.p.ohjaus.lepuuta

    async def lepuuta(nielu, lepo):
        lepuutukset.append(lepo)
        await oikea(nielu, lepo)
    talo.p.ohjaus.lepuuta = lepuuta
    await oikea(b.nielu, True)

    async def hereilla():
        return not await lepaa(talo)
    await odota(lambda: lepuutukset, 4, "valvonta huomaa lepäävän")
    await odota(hereilla, 4)
    assert not any(lepuutukset)


async def test_heraamaton_kaiutin_ei_tulvi_pulseaudioon(talo, bluez, monkeypatch):
    """Jokainen herätysyritys voi pysäyttää PulseAudion, kunnes kaiutin vastaa. Uni palaa, joten yritykset harvenevat."""
    b = bluez.lisaa(Kaiutin(B, "E"))
    await talo.lisaa(b, "Eteinen")
    n, oikea = [], talo.p.ohjaus.lepuuta

    async def ei(_nielu, _lepo):
        n.append(1)
        raise AaniVirhe("ei vastaa")
    monkeypatch.setattr(talo.p.ohjaus, "lepuuta", ei)
    await oikea(b.nielu, True)
    await asyncio.sleep(6)
    assert 2 <= len(n) <= 3, n
    await oikea(b.nielu, False)


async def test_tarkistus_ei_keskeyta_musiikkia(koti, bluez):  # noqa: F811
    _k, x = await liitetty(koti, bluez)
    soitto = asyncio.create_task(koti.ma.soita(x["soitin"]["tunnus"], 4))
    kaiutin = koti.p.kaiuttimet[x["tunnus"]]
    await odota(lambda: kaiutin.soitin.toistin is not None and kaiutin.soitin.toistin.kaynnissa)
    v = await koti("POST", f"kaiuttimet/{x['tunnus']}/tarkista")
    assert (v[0], v[1]["virhe"]["koodi"]) == (409, "musiikki_soi")
    await soitto


async def test_mykistettya_tai_katkaistua_ei_tarkisteta(talo, bluez):
    x = (await talo.lisaa(bluez.lisaa(Kaiutin(A, "E")), "Kylpyhuone"))["tunnus"]
    await talo("PATCH", f"kaiuttimet/{x}", {"mykistetty": True})
    assert (await talo("POST", f"kaiuttimet/{x}/tarkista"))[0] == 409
    assert (await talo.kaiutin(x))["mykistetty"] is True, "mykistystä ei muuteta"
    await talo("PATCH", f"kaiuttimet/{x}", {"mykistetty": False})
    await talo("POST", f"kaiuttimet/{x}/katkaise")
    assert (await talo("POST", f"kaiuttimet/{x}/tarkista"))[1]["virhe"]["koodi"] == "ei_yhteytta"


# ── Siirto ──

async def siirrettava(talo, bluez):
    k = bluez.lisaa(Kaiutin(A, "E"))
    x = await talo.lisaa(k, "Kylpyhuone", "Pesuhuone")
    await talo("PATCH", f"kaiuttimet/{x['tunnus']}", {"voimakkuus": 42, "viive_ms": 120, "pida_hereilla": True})
    bluez.lisaa(k, "hci1")
    return k, x


def mitattu(k):
    """Minuutin mittaus, joka takkuaa koko ajan."""
    for i in range(60):
        k.mittari.korit.append({"s": i, "klo": 1000 + i, "radio": 1})


async def test_siirto_sailyttaa_asetukset_ja_poistaa_vanhan(talo, bluez):
    _k, x = await siirrettava(talo, bluez)
    k = talo.p.kaiuttimet[x["tunnus"]]
    mitattu(k)
    vanhalla = k.sovittimen_nimi()
    t = await talo.valmis(await talo("POST", f"kaiuttimet/{x['tunnus']}/siirra", {"sovitin": "hci1"}))
    assert t["tila"] == "valmis", t
    y = await talo.kaiutin(x["tunnus"])
    assert (y["sovitin"], y["nimi"], y["huone"], y["voimakkuus"], y["viive_ms"], y["pida_hereilla"], y["tila"], y["soitin"]["tunnus"]) == (
        "hci1", "Kylpyhuone", "Pesuhuone", 42, 120, True, "yhdistetty", x["soitin"]["tunnus"])
    assert VANHA not in bluez.tunnetut and bluez.tunnetut[UUSI]["Paired"] and y["halytys"]["kuuluu"]
    o = (await talo("GET", f"kaiuttimet/{x['tunnus']}/kunto"))[1]          # mittaus alkoi alusta, ja entinen tulos jäi vertailuun entisen sovittimen nimellä
    assert (o["mittaus"]["soitto_s"], o["mittaus"]["syy"], o["edellinen"]["hairio_pros"], o["edellinen"]["sovitin"]) == (0, "sovitin", 100.0, vanhalla)
    assert o["mittaus"]["sovitin"] == k.sovittimen_nimi() != vanhalla
    assert (await talo("POST", f"kaiuttimet/{x['tunnus']}/siirra", {"sovitin": "hci1"}))[1]["virhe"]["koodi"] == "sama_sovitin"
    assert (await talo("POST", f"kaiuttimet/{x['tunnus']}/siirra", {}))[0] == 400


@pytest.mark.parametrize("vika", ["ei_loydy", "torjuu", "ei_yhdisty"])
async def test_epaonnistunut_siirto_palaa_entiselle(talo, bluez, monkeypatch, vika):
    k, x = await siirrettava(talo, bluez)
    mitattu(talo.p.kaiuttimet[x["tunnus"]])
    hae = talo.p.bt.hae
    monkeypatch.setattr(talo.p.bt, "hae", lambda _s, *a: hae(2, *a))
    k.paritustila, k.torjuu = vika != "ei_loydy", vika == "torjuu"
    yhdista = talo.p.bt.yhdista

    async def ei_uuteen(osoite, sovitin=None):
        if vika == "ei_yhdisty" and sovitin == HCI1:
            raise Virhe("ei_vastaa")
        await yhdista(osoite, sovitin)
    monkeypatch.setattr(talo.p.bt, "yhdista", ei_uuteen)
    t = await talo.valmis(await talo("POST", f"kaiuttimet/{x['tunnus']}/siirra", {"sovitin": "hci1"}))
    assert t["tila"] == "virhe" and (vika != "ei_loydy" or t["virhe"]["koodi"] == "ei_loytynyt"), t

    async def palasi():
        y = await talo.kaiutin(x["tunnus"])
        return y["tila"] == "yhdistetty" and y["sovitin"] == "hci0" and y["halytys"]["kuuluu"]
    await odota(palasi, 10, "kaiutin palaa entiselle sovittimelle itsestään")
    m = talo.p.kaiuttimet[x["tunnus"]].mittari
    assert m.mittaus()["soitto_s"] == 60 and m.edellinen is None, "sovitin ei vaihtunut, joten mittaus jatkuu"
    assert bluez.tunnetut[VANHA]["Paired"] and not bluez.tunnetut.get(UUSI, {}).get("Paired")


@pytest.mark.parametrize("hetki", ["ennen_paritusta", "parituksen_jalkeen", "aanta_odottaessa"])
async def test_irronnut_sovitin_ei_vie_vanhaa_paritusta(talo, bluez, monkeypatch, hetki):
    """🔴 Uusi sovitin irtoaa kesken siirron: kaiutin löytyy yhä vanhalta, mutta siirto ei ole valmis eikä ainoa paritus saa kadota."""
    _k, x = await siirrettava(talo, bluez)
    bt, kohta = talo.p.bt, {"ennen_paritusta": "katkaise", "parituksen_jalkeen": "parita", "aanta_odottaessa": "yhdista"}[hetki]
    turhat = []                               # irronneelle sovittimelle ei enää pariteta eikä yhdistetä

    def seuraa(nimi):
        alku = getattr(bt, nimi)

        async def kutsu(o, sovitin=None):
            if irti and sovitin == HCI1:
                turhat.append(nimi)
            await alku(o, sovitin)
        monkeypatch.setattr(bt, nimi, kutsu)
    irti = []
    seuraa("parita"), seuraa("yhdista")
    oikea = getattr(bt, kohta)

    async def ja_irtoaa(*a):
        await oikea(*a)
        if not irti:
            irti.append(1)
            bluez.irrota_sovitin("hci1")
            await odota(lambda: not bt.sovittimella(A, HCI1), 3)
    monkeypatch.setattr(bt, kohta, ja_irtoaa)
    t = await talo.valmis(await talo("POST", f"kaiuttimet/{x['tunnus']}/siirra", {"sovitin": "hci1"}), 60)
    assert irti and t["tila"] == "virhe" and t["virhe"]["koodi"] == ("ei_sovitinta" if hetki == "ennen_paritusta" else "ei_vastaa"), t
    # Ääntä odottaessa yhteys uusitaan kerran, kuten aina: viimeinen tarkistus hylkää silti siirron.
    assert not turhat or hetki == "aanta_odottaessa", turhat

    async def palasi():
        y = await talo.kaiutin(x["tunnus"])
        return y["tila"] == "yhdistetty" and y["sovitin"] == "hci0" and y["halytys"]["kuuluu"]
    await odota(palasi, 12, "kaiutin palaa entiselle")
    assert bluez.tunnetut[VANHA]["Paired"] and talo.p.kaiuttimet[x["tunnus"]].tieto.sovitin_osoite == HCI0


async def test_sovitin_irtoaa_vanhaa_poistettaessa(talo, bluez):
    """Siirto on valmis, mutta vanhan parituksen poisto odottaa radiota. Jos uusi sovitin irtoaa silloin, vanha paritus jää."""
    _k, x = await siirrettava(talo, bluez)
    k, odotettu = talo.p.kaiuttimet[x["tunnus"]], talo.p._odota_aani

    async def ja_varaa(k):
        await odotettu(k)
        await talo.p.radio.acquire()
    talo.p._odota_aani = ja_varaa
    v = await talo("POST", f"kaiuttimet/{x['tunnus']}/siirra", {"sovitin": "hci1"})
    await odota(lambda: talo.p.radio.locked() and k.tieto.sovitin_osoite == HCI1 and not k.yhdistaa)
    bluez.irrota_sovitin("hci1")
    await odota(lambda: not talo.p.bt.sovittimella(A, HCI1), 3)
    talo.p.radio.release()
    await talo.valmis(v)
    assert bluez.tunnetut[VANHA]["Paired"]


async def test_kaksi_peruutusta_ei_jata_kaiutinta_valvomatta(talo, bluez, monkeypatch):
    _k, x = await siirrettava(talo, bluez)
    k, peru, parita, alkoi = talo.p.kaiuttimet[x["tunnus"]], talo.p._peru_siirto, talo.p.bt.parita, asyncio.Event()

    async def hidas(*a):
        alkoi.set()
        await asyncio.sleep(1)
        await peru(*a)

    async def jumissa(*a):
        await parita(*a)
        await asyncio.sleep(30)
    monkeypatch.setattr(talo.p, "_peru_siirto", hidas)
    monkeypatch.setattr(talo.p.bt, "parita", jumissa)
    v = await talo("POST", f"kaiuttimet/{x['tunnus']}/siirra", {"sovitin": "hci1"})
    await odota(lambda: bluez.tunnetut.get(UUSI, {}).get("Paired"))
    ajo = talo.p.tehtava(v[1]["tehtava"]["id"]).ajo
    ajo.cancel()
    await asyncio.wait_for(alkoi.wait(), 3)
    ajo.cancel()
    await asyncio.gather(ajo, return_exceptions=True)
    assert k.yhdistaa is False

    async def palasi():
        y = await talo.kaiutin(x["tunnus"])
        return y["tila"] == "yhdistetty" and y["sovitin"] == "hci0"
    await odota(palasi, 12, "valvonta yhdistää kaiuttimen takaisin")


@pytest.mark.parametrize("laji,palaa_itse", [("palo", False), ("palo", True), ("vesi", False), ("vesi", True)])
async def test_halytys_keskeyttaa_siirron_haun(talo, bluez, laji, palaa_itse):
    """Kaiutin on haun aikana irti: hälytys palauttaa sen entiselle heti ja soi siitä."""
    k, x = await siirrettava(talo, bluez)
    k.paritustila, k.palaa_itse = False, palaa_itse
    t = await talo("POST", f"kaiuttimet/{x['tunnus']}/siirra", {"sovitin": "hci1"})
    await odota(lambda: bluez.haku.get("/org/bluez/hci1"))
    assert k.moduuli is None
    alku = time.monotonic()
    await talo("POST", "kuulutus", {"laji": laji})
    await odota(lambda: k.moduuli is not None, 5, "kaiutin palaa heti")
    async with Kuuntelija(k) as n:
        await odota(lambda: n.huippu() > 1500, 5, "hälytys kuuluu entisen sovittimen kautta")
    assert time.monotonic() - alku < 7
    assert (await talo.valmis(t))["tila"] != "valmis"
    await odota(lambda: not bluez.haku.get("/org/bluez/hci1"), 5, "haku pysähtyi")
    assert VANHA in bluez.tunnetut


# ── Oikean kodin vika 28.12.2026: yhdistetty kaiutin ei vastaa toisen sovittimen hakuun ──

async def tehtava(talo, v):
    return (await talo("GET", f"tehtavat/{v[1]['tehtava']['id']}"))[1]["tehtava"]


def estetty(bluez, polku=VANHA):
    return bool(bluez.tunnetut.get(polku, {}).get("Blocked"))


async def palasi_entiselle(talo, bluez, x):
    async def palasi():
        y = await talo.kaiutin(x["tunnus"])
        return y["tila"] == "yhdistetty" and y["sovitin"] == "hci0" and y["halytys"]["kuuluu"]
    await odota(palasi, 12, "kaiutin palaa entiselle sovittimelle itsestään")
    assert bluez.tunnetut[VANHA]["Paired"] and not estetty(bluez) and not bluez.tunnetut.get(UUSI, {}).get("Paired")
    assert talo.p.kaiuttimet[x["tunnus"]].tieto.siirto_vanha == ""


async def test_tynka_yhdistetty_ei_nay_toisen_sovittimen_haussa(talo, bluez):
    k, _x = await siirrettava(talo, bluez)
    assert not await talo.p.bt.hae(2, lambda *_: False, HCI1)
    k.paritustila = True
    bluez.katkea(k)
    talo.p.kaiuttimet[_x["tunnus"]].yhdistaa = True
    assert await talo.p.bt.hae(2, lambda *_: False, HCI1)


@pytest.mark.parametrize("palaa_itse", [False, True])
async def test_siirto_katkaisee_ensin_ja_pyytaa_sitten_paritustilaa(talo, bluez, monkeypatch, palaa_itse):
    k, x = await siirrettava(talo, bluez)
    k.palaa_itse, k.poistuu_paritustilasta = palaa_itse, True
    katkaise, jatka = talo.p.bt.katkaise, asyncio.Event()

    async def hidas(*a):
        await jatka.wait()
        await katkaise(*a)
    monkeypatch.setattr(talo.p.bt, "katkaise", hidas)
    v = await talo("POST", f"kaiuttimet/{x['tunnus']}/siirra", {"sovitin": "hci1"})
    await asyncio.sleep(0.5)
    t = await tehtava(talo, v)
    assert t["vaihe"] == "katkaistaan" and "vilkkuu" not in t["selite"], "painiketta ei pyydetä ennen kuin yhteys on poikki"
    assert not bluez.haku.get("/org/bluez/hci1")
    jatka.set()

    async def haku():
        t = await tehtava(talo, v)
        return t if t["vaihe"] == "haku" else None
    t = await odota(haku, 8)
    assert "vilkkuu" in t["selite"] and 80 < t["jaljella_s"] <= 90 and not bluez.tunnetut[VANHA]["Connected"]
    y = await talo.kaiutin(x["tunnus"])
    assert y["virhe"] is None and not y["halytys"]["kuuluu"] and talo.p.kaiuttimet[x["tunnus"]].pito.soi is False
    await asyncio.sleep(2.5)                  # valvonta ja kaiutin itse saavat yrittää
    assert not bluez.tunnetut[VANHA]["Connected"] and bluez.tunnetut[VANHA]["Paired"], "paritus säilyy, yhteys ei palaa"
    k.paritustila = True                      # käyttäjä painaa painiketta vasta nyt
    t = await talo.valmis(v)
    assert t["tila"] == "valmis" and t["selite"] == "Kaiutin on siirretty. Sovitin: Bluetooth-sovitin hci1.", t
    assert VANHA not in bluez.tunnetut and not bluez.jaaneet_estot and (await talo.kaiutin(x["tunnus"]))["tila"] == "yhdistetty"


@pytest.mark.parametrize("paatos", ["aika", "peru"])
async def test_haun_jalkeen_kaiutin_palaa_ja_esto_poistuu(talo, bluez, monkeypatch, paatos):
    k, x = await siirrettava(talo, bluez)
    k.paritustila = False
    monkeypatch.setattr("kaiuttimet.palvelu.SIIRTOHAKU_S", 2 if paatos == "aika" else 90)
    v = await talo("POST", f"kaiuttimet/{x['tunnus']}/siirra", {"sovitin": "hci1"})
    await odota(lambda: bluez.haku.get("/org/bluez/hci1"))
    assert estetty(bluez)
    if paatos == "peru":
        assert (await talo("DELETE", f"tehtavat/{v[1]['tehtava']['id']}"))[1]["tehtava"]["tila"] == "peruttu"
    else:
        t = await talo.valmis(v)
        assert t["virhe"]["koodi"] == "ei_loytynyt" and all(s in t["virhe"]["ohje"] for s in ("laturiin", "käynnistä", "puhelimesta")), t
    await palasi_entiselle(talo, bluez, x)


async def test_vesihalytys_keskeyttaa_katkaisun(talo, bluez, monkeypatch):
    _k, x = await siirrettava(talo, bluez)
    v = None
    async with talo.p.radio:                  # siirto odottaa vielä vaiheessa «katkaistaan»
        v = await talo("POST", f"kaiuttimet/{x['tunnus']}/siirra", {"sovitin": "hci1"})
        assert (await tehtava(talo, v))["vaihe"] == "katkaistaan"
        await talo("POST", "kuulutus", {"laji": "vesi"})
        await odota(lambda: talo.p.tehtava(v[1]["tehtava"]["id"]).tila == "peruttu", 3)
    await palasi_entiselle(talo, bluez, x)
    assert talo.p.kaiuttimet[x["tunnus"]].kuuluttaja.nyt.laji == "vesi"


async def test_siirto_ei_ala_vesihalytyksen_aikana(talo, bluez):
    _k, x = await siirrettava(talo, bluez)
    await talo("POST", "kuulutus", {"laji": "vesi"})
    koodi, o = await talo("POST", f"kaiuttimet/{x['tunnus']}/siirra", {"sovitin": "hci1"})
    assert koodi == 409 and "Vesihälytys on käynnissä" in o["virhe"]["viesti"] and bluez.tunnetut[VANHA]["Connected"]
    talo.p.vesi_ohi()
    assert (await talo.valmis(await talo("POST", f"kaiuttimet/{x['tunnus']}/siirra", {"sovitin": "hci1"})))["tila"] == "valmis"


async def test_esto_poistuu_heti_vaikka_kaiutin_on_sammuksissa(talo, bluez, monkeypatch):
    """Sammutettuun kaiuttimeen ei saada yhteyttä, joten eston purku ei saa jäädä yhdistämisen varaan."""
    k, x = await siirrettava(talo, bluez)
    k.paritustila = False
    v = await talo("POST", f"kaiuttimet/{x['tunnus']}/siirra", {"sovitin": "hci1"})
    await odota(lambda: bluez.haku.get("/org/bluez/hci1"))
    assert estetty(bluez)
    k.virta = False

    async def ei_vastaa(*_a):
        raise Virhe("ei_vastaa")
    yhdista = talo.p.bt.yhdista
    monkeypatch.setattr(talo.p.bt, "yhdista", ei_vastaa)
    await talo("DELETE", f"tehtavat/{v[1]['tehtava']['id']}")
    assert not estetty(bluez) and bluez.tunnetut[VANHA]["Paired"]
    monkeypatch.setattr(talo.p.bt, "yhdista", yhdista)
    k.virta = True
    await palasi_entiselle(talo, bluez, x)


@pytest.mark.parametrize("irtoaa", ["hci0", "hci1"])
async def test_sovitin_irtoaa_haun_aikana(talo, bluez, irtoaa):
    k, x = await siirrettava(talo, bluez)
    k.paritustila = False
    v = await talo("POST", f"kaiuttimet/{x['tunnus']}/siirra", {"sovitin": "hci1"})
    await odota(lambda: bluez.haku.get("/org/bluez/hci1"))
    bluez.irrota_sovitin(irtoaa)
    t = await talo.valmis(v, 12)
    assert t["virhe"]["koodi"] == "ei_sovitinta" and "irtosi" in t["virhe"]["viesti"], t


async def test_yhteys_ei_katkea_ei_haeta(talo, bluez, monkeypatch):
    _k, x = await siirrettava(talo, bluez)
    monkeypatch.setattr("kaiuttimet.palvelu.KATKO_S", 1)

    async def ei(*_a):
        pass
    monkeypatch.setattr(talo.p.bt, "katkaise", ei)
    esta = talo.p.bt.esta
    monkeypatch.setattr(talo.p.bt, "esta", lambda o, s, paalla: ei() if paalla else esta(o, s, paalla))
    t = await talo.valmis(await talo("POST", f"kaiuttimet/{x['tunnus']}/siirra", {"sovitin": "hci1"}))
    assert t["tila"] == "virhe" and "ei katkennut" in t["virhe"]["viesti"], t
    assert not any(p.endswith("hci1") and j == "StartDiscovery" for p, j, _r in bluez.kutsut)
    await palasi_entiselle(talo, bluez, x)


@pytest.mark.parametrize("kohta", ["haku", "paritettu"])
@pytest.mark.parametrize("tapa", ["hallittu", "virta_poikki"])
async def test_uudelleenkaynnistys_kesken_siirron(talo, bluez, monkeypatch, tapa, kohta):
    """Virran katketessa siivousta ei ehditä tehdä: esto, uusi paritus ja siirtomerkintä jäävät levylle ja BlueZiin."""
    k, x = await siirrettava(talo, bluez)
    parita = talo.p.bt.parita

    async def jumissa(*a):
        await parita(*a)
        await asyncio.sleep(60)
    monkeypatch.setattr(talo.p.bt, "parita", jumissa)
    k.paritustila = kohta == "paritettu"
    await talo("POST", f"kaiuttimet/{x['tunnus']}/siirra", {"sovitin": "hci1"})
    await odota(lambda: bluez.tunnetut.get(UUSI, {}).get("Paired") if kohta == "paritettu" else bluez.haku.get("/org/bluez/hci1"))
    assert estetty(bluez)
    polku = talo.asetukset.data / "kaiuttimet.json"
    levy = polku.read_text()
    assert "siirto_vanha" in levy
    if tapa == "virta_poikki":
        async def ei(*_a):
            pass
        monkeypatch.setattr(talo.p, "_peru_siirto", ei)
    await talo.kiinni()
    if tapa == "virta_poikki":
        polku.write_text(levy.replace(f'"sovitin_osoite": "{HCI0}"', f'"sovitin_osoite": "{HCI1}"'))     # tallennus osui parituksen jälkeen
        bluez.haku.clear()
        assert estetty(bluez)
    await talo.auki()
    await palasi_entiselle(talo, bluez, x)


async def test_kaynnistys_ei_poista_ainoaa_paritusta(talo, bluez):
    """Merkintä jäi, mutta entisellä sovittimella ei ole paritusta (sovitin irti): toista paritusta ei poisteta."""
    _k, x = await siirrettava(talo, bluez)
    tieto = talo.p.kaiuttimet[x["tunnus"]].tieto
    tieto.siirto_vanha = HCI1
    talo.p.varasto.tallenna()
    await talo.kiinni()
    await talo.auki()
    assert bluez.tunnetut[VANHA]["Paired"]


# ── Lisäys ilman sovittimen valintaa (sovellus ei lähetä sitä) ──

@pytest.mark.parametrize("vaylat,omalla,pois,odotus", [
    (("uart", "usb"), 0, None, "hci1"), (("usb", "uart"), 0, None, "hci0"),      # USB ensin, järjestyksestä riippumatta
    (("uart", "usb"), 3, None, "hci0"),                                          # USB täynnä: laitteen oma, jolla on tilaa
    (("uart", "usb"), 4, None, "hci1"),                                          # kaikki täynnä: USB
    (("uart", "usb"), 0, "hci1", "hci0"),                                        # USB pois päältä
])
async def test_oletussovitin(talo, monkeypatch, vaylat, omalla, pois, odotus):
    from types import SimpleNamespace as N
    monkeypatch.setattr(talo.p, "vayla", dict(zip(("hci0", "hci1"), vaylat)).get)
    aidot = talo.p.bt.sovittimet
    monkeypatch.setattr(talo.p.bt, "sovittimet", lambda: [{**s, "paalla": s["tunnus"] != pois} for s in aidot()])
    monkeypatch.setattr(talo.p.varasto, "kaiuttimet", {str(i): N(sovitin_osoite=HCI1 if i < 3 else HCI0) for i in range(omalla)})
    assert talo.p.oletussovitin() == {"hci0": HCI0, "hci1": HCI1}[odotus]
    monkeypatch.setattr(talo.p.varasto, "kaiuttimet", {})


@pytest.mark.parametrize("muuttuu", [False, True])
async def test_lisays_ilman_sovitinta_usb_sovittimelle(talo, bluez, monkeypatch, muuttuu):
    """Kaiutin näkyy kummallakin. Haku ja liitos käyttävät samaa sovitinta, vaikka oletus vaihtuisi niiden välissä."""
    k = bluez.lisaa(Kaiutin(A, "E"))
    await talo.p.hae(1, "hci0").ajo                    # vanha havainto jää laitteen omalle sovittimelle
    bluez.lisaa(k, "hci1")
    monkeypatch.setattr(talo.p, "vayla", {"hci0": "uart", "hci1": "usb"}.get)
    assert (await talo("GET", "tila"))[1]["oletussovitin"] == "hci1"
    bluez.kutsut.clear()
    t = talo.p.hae(1)
    await t.ajo
    assert [p for p, j, _r in bluez.kutsut if j == "StartDiscovery"] == ["/org/bluez/hci1"] and t.tulos["loydetyt"][0]["sovitin"] == "hci1"
    if muuttuu:
        monkeypatch.setattr(talo.p, "oletussovitin", lambda: HCI0)
    t = await talo.valmis(await talo("POST", "kaiuttimet", {"osoite": A, "nimi": "Eteinen"}))
    assert t["selite"] == "Kaiutin on valmis. Sovitin: USB-sovitin." and t["tulos"]["kaiutin"]["sovitin"] == "hci1", t
    assert [p for p, j, _r in bluez.kutsut if j == "Pair"] == [UUSI]


async def test_sovittimen_nimi_kortissa(talo, bluez, monkeypatch):
    _k, x = await siirrettava(talo, bluez)
    monkeypatch.setattr(talo.p, "vayla", {"hci0": "uart", "hci1": "usb"}.get)
    assert (await talo.kaiutin(x["tunnus"]))["sovitin_nimi"] == "Laitteen oma Bluetooth"
    t = await talo.valmis(await talo("POST", f"kaiuttimet/{x['tunnus']}/siirra", {"sovitin": "hci1"}))
    assert t["selite"] == "Kaiutin on siirretty. Sovitin: USB-sovitin." and t["tulos"]["kaiutin"]["sovitin_nimi"] == "USB-sovitin"
    monkeypatch.setattr(talo.p, "vayla", lambda _t: "usb")
    assert [s["nimike"] for s in talo.p.sovittimet()] == ["USB-sovitin hci0", "USB-sovitin hci1"]


async def test_tayteen_sovittimeen_vain_omalla_valinnalla(talo, bluez):
    _k, x = await siirrettava(talo, bluez)
    b = bluez.lisaa(Kaiutin(B, "E"), "hci1")
    await talo.p.hae(1, "hci1").ajo
    y = await talo.valmis(await talo("POST", "kaiuttimet", {"osoite": b.osoite, "nimi": "Eteinen", "sovitin": "hci1"}))
    assert y["tila"] == "valmis", y
    for s in talo.p.sovittimet():
        if s["tunnus"] == "hci1" and s["lisatty"] < s["suositus"]:
            pytest.skip("tynkäsovittimen suositus on yli yhden")
    assert (await talo("POST", f"kaiuttimet/{x['tunnus']}/siirra", {"sovitin": "hci1"}))[1]["virhe"]["koodi"] == "sovitin_taynna"
    t = await talo.valmis(await talo("POST", f"kaiuttimet/{x['tunnus']}/siirra", {"sovitin": "hci1", "ylita_suositus": True}))
    assert t["tila"] == "valmis", t
