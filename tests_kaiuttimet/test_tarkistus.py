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
    x, y = await talo.lisaa(a, "Kylpyhuone"), await talo.lisaa(b, "Eteinen", ylita_suositus=True)
    await odota(lambda: all(k.nielu for k in talo.p.kaiuttimet.values()))
    return a, b, x["tunnus"], y["tunnus"]


async def lepaa(talo, osoite=B):
    return (await talo.p.ohjaus.nielut())[osoite]["lepaa"]


# ── Päättely ──

def m(radio=0, tyhjeni=0, soitto=15, virhe=None):
    return {"radio": radio, "tyhjeni": tyhjeni, "soitto_s": soitto, "virhe": virhe}


@pytest.mark.parametrize("yksin,ryhma,y,syy,taso", [
    (m(), m(), {}, "ehja", "ok"), (m(), None, {"signaali_db": 0}, "ehja", "ok"), (m(), m(3), {"kaiuttimia": 3}, "sovitin", "ei"),
    (m(3), m(9), {"signaali_db": -8}, "signaali", "ei"), (m(3), None, {"signaali_db": 0}, "hairio", "ei"), (m(3), None, {}, "hairio", "ei"),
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


async def test_siirto_sailyttaa_asetukset_ja_poistaa_vanhan(talo, bluez):
    _k, x = await siirrettava(talo, bluez)
    t = await talo.valmis(await talo("POST", f"kaiuttimet/{x['tunnus']}/siirra", {"sovitin": "hci1"}))
    assert t["tila"] == "valmis", t
    y = await talo.kaiutin(x["tunnus"])
    assert (y["sovitin"], y["nimi"], y["huone"], y["voimakkuus"], y["viive_ms"], y["pida_hereilla"], y["tila"], y["soitin"]["tunnus"]) == (
        "hci1", "Kylpyhuone", "Pesuhuone", 42, 120, True, "yhdistetty", x["soitin"]["tunnus"])
    assert VANHA not in bluez.tunnetut and bluez.tunnetut[UUSI]["Paired"] and y["halytys"]["kuuluu"]
    assert (await talo("POST", f"kaiuttimet/{x['tunnus']}/siirra", {"sovitin": "hci1"}))[1]["virhe"]["koodi"] == "sama_sovitin"
    assert (await talo("POST", f"kaiuttimet/{x['tunnus']}/siirra", {}))[0] == 400


@pytest.mark.parametrize("vika", ["ei_loydy", "torjuu", "ei_yhdisty"])
async def test_epaonnistunut_siirto_palaa_entiselle(talo, bluez, monkeypatch, vika):
    k, x = await siirrettava(talo, bluez)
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
    assert irti and t["tila"] == "virhe" and t["virhe"]["koodi"] == "ei_vastaa", t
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


async def test_palohalytys_keskeyttaa_siirron_haun(talo, bluez):
    k, x = await siirrettava(talo, bluez)
    k.paritustila = False
    t = await talo("POST", f"kaiuttimet/{x['tunnus']}/siirra", {"sovitin": "hci1"})
    await odota(lambda: bluez.haku.get("/org/bluez/hci1"))
    async with Kuuntelija(k) as n:
        await talo("POST", "kuulutus", {"laji": "palo"})
        await odota(lambda: voima(n.data[-9600:], 3000) > 5000, 3, "hälytys kuuluu entisen sovittimen kautta")
    assert (await talo.valmis(t))["tila"] != "valmis"
    await odota(lambda: not bluez.haku.get("/org/bluez/hci1"), 5, "haku pysähtyi")
    assert VANHA in bluez.tunnetut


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
