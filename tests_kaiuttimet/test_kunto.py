"""Äänen kunto: mittaus näkee oikean vian, ei arvaa syytä, eikä kerro osoitteita tai nimiä."""

import asyncio
import re
import threading
import time

import pytest
from conftest import odota
from kaiuttimet import palvelu as palvelu_moduuli
from kaiuttimet.kunto import Laatu, Mittari, Suoritin, havainnot, lisatiedot, neuvo, pros, teksti
from kaiuttimet.toisto import Toistin
from test_soitin import koti, liitetty  # noqa: F401
from tynka_bluez import Kaiutin

A, B = "00:00:5E:00:53:A1", "00:00:5E:00:53:B2"


class Kello:
    t = 1000.0

    def __call__(self):
        return self.t


def mittari(sekuntia=60, tee=lambda m, s: None):
    k = Kello()
    m = Mittari(k)
    for s in range(sekuntia):
        for _ in range(20):
            k.t += 0.05
            m.soi(300)
            tee(m, s)
    return m


def tekstit(m, **y):
    return " ".join(t for _taso, t in havainnot(m.yhteenveto(), y))


def test_radion_takkuilu_lasketaan_kerran_katkoa_kohden():
    m = mittari()
    for us in (-20_000, 5_000, 40_000, 40_000, 0, -20_000, 30_000, -10_000):
        m.nielu(us)
    assert m.yhteenveto()["radio"] == 2


def test_jatkuva_takkuilu_ei_nayta_hyvalta():
    """Kaksi kaiutinta liian pienellä radiolla: ääntä katoaa koko ajan, eikä yhtään ehjää hetkeä ole vertailuksi."""
    m = mittari(60, lambda m, _s: m.nielu(23_000))
    assert m.yhteenveto()["radio"] >= 59 and m.yhteenveto()["hairioita_s"] >= 59
    assert re.search(r"Bluetooth takkusi (100|yli 99) % soittoajasta", tekstit(m)) and "ei mitattu" not in tekstit(m)


def test_ehja_soitto_ei_vaita_syyta():
    h = havainnot(mittari(60, lambda m, _s: m.nielu(-18_000)).yhteenveto(), {})
    assert [t for t, _ in h] == ["ok"]


def test_lyhyesta_soitosta_ei_paatella():
    assert "Ei vielä mitattu" in tekstit(mittari(10)) and "Ei vielä mitattu" in tekstit(Mittari())


def test_yksi_ylitys_ei_ole_punainen_eika_kaikki_kunnossa():
    def m(n):
        return mittari(60, lambda m, s: m.laske("radio") if s < n and not m.korit[-1].get("radio") else None).yhteenveto()
    assert [t for t, _ in havainnot(m(1), {})] == ["od"]
    assert [t for t, _ in havainnot(m(3), {})][0] == "ei"
    assert "5 % soittoajasta (3 s / 1 min)" in havainnot(m(3), {})[0][1]


@pytest.mark.parametrize("haku,takkuja,jatkuva", ((lambda s: True, 9, True), (lambda s: s % 100 < 10, 9, False), (lambda s: True, 0, True)))
def test_jatkuva_muu_haku_erotetaan_hetkellisesta(haku, takkuja, jatkuva):
    def tee(m, s):
        m.tilanne(20, haku=False, haku_muu=haku(s), muita=False, yhdistys=False)
        if s < takkuja:
            m.laske("radio")
    y = mittari(200, tee).yhteenveto()
    h, lisa = havainnot(y, {}), lisatiedot(y, {})
    t = " ".join(x for _taso, x in [*h, *lisa])
    assert ("koko mittauksen ajan" in t) is jatkuva
    assert ("koko ajan" in teksti("0", y, {}, [])) is jatkuva
    assert ("Scanning mode" in t) is bool(takkuja), "neuvo annetaan vain, kun radio takkuaa"
    assert "Scanning mode" not in str(h) + str(neuvo(y, {})), "pitkä ohje on vain lisätiedoissa"
    assert not any(taso == "ei" and "Bluetooth-integraatio" in x for taso, x in h), "syytä ei väitetä todetuksi"
    if takkuja:
        assert t.index("lukkoja tai palo-, vuoto-") < t.index("Scanning mode") < t.index("anturit päivittyvät")


def test_lyhyt_mittaus_ei_vaita_hakua_jatkuvaksi():
    """Auto-tilan aktiivinen jakso voi osua koko lyhyen mittauksen päälle."""
    y = mittari(60, lambda m, _s: m.tilanne(20, haku=False, haku_muu=True, muita=False, yhdistys=False)).yhteenveto()
    assert "koko mittauksen ajan" not in " ".join(t for _x, t in [*havainnot(y, {}), *lisatiedot(y, {})])


def test_puhelutila_kerrotaan():
    assert "puhelutilassa" in tekstit(mittari(), puhelutila=True)


@pytest.mark.parametrize("haulla,muuten,liittyy", ((10, 0, True), (10, 45, False)))
def test_haku_liitetaan_hairioon_vain_jos_ne_osuvat_yhteen(haulla, muuten, liittyy):
    def tee(m, s):
        haku = s < 10
        m.tilanne(20, haku=haku, haku_muu=False, muita=False, yhdistys=False)
        if s < haulla or 10 <= s < 10 + muuten:
            m.laske("radio")
    m = mittari(60, tee)
    assert m.yhteenveto()["tilanteet"] == {"haku": {"s": 10, "hairioita_s": 10}}
    assert ("enemmän silloin, kun kaiuttimia haettiin: 100 % ajasta, muuten 0 %" in tekstit(m)) is liittyy


def test_luvut_sailyvat_soiton_jalkeen_ja_tauko_ei_laimenna():
    m = mittari(60, lambda m, s: m.laske("tyhjeni") if s == 5 else None)
    m._kello.t += 3600
    m.laske("radio")                       # soitto on ohi: ei lasketa
    y = m.yhteenveto()
    assert y["soitto_s"] in (60, 61) and (y["tyhjeni"], y["radio"]) == (20, 0)      # kellon pyöristys voi jakaa yhden sekunnin


class TaysiVirta:
    """Puskuri on täynnä, koska radio on jumissa."""
    tavoite, mitattu_tahtiin, nielu_us = 76800, True, None

    def __init__(self, *_a):
        self.tilaa = 5

    @property
    def vajaus_us(self):
        return 45_000 if self.tilaa <= 0 else -18_000

    def vapaata(self):
        self.tilaa -= 1
        return 3840 if self.tilaa > 0 else 0

    def uusi_viive_us(self, _tahtiin):
        return 300_000

    def kirjoita(self, _d):
        pass

    korvaa = kirjoita

    def nopeudeksi(self, _t):
        return True

    def sulje(self):
        pass


async def test_jumissa_oleva_radio_nakyy_vaikka_puskuri_on_taynna():
    nyt = time.monotonic_ns() // 1000
    t = Toistin("k", lambda: time.monotonic_ns() // 1000, lambda a: a, TaysiVirta)
    t.nielu = "n"
    t.aloita(48000, 2)
    try:
        t.lisaa(nyt, bytes(192_000))
        await odota(lambda: t.mittari.yhteenveto()["radio"], 3, "radion takkuilu mitattiin")
        t.lisaa(time.monotonic_ns() // 1000 + 100_000, bytes(3840))       # 100 ms ennen soittohetkeä ei enää riitä 400 ms:n puskuriin
        assert t.mittari.yhteenveto()["myohassa"] == 1
    finally:
        t.sulje()


def test_radion_mittaus_ei_vie_tahdistuksen_vuoroa():
    """Harvaan lukeva kaiutin: jokaista kirjoitusta edeltää radion mittaus. Ilman omaa mittausta soitto jäisi hiljaiseksi."""
    from types import SimpleNamespace

    from kaiuttimet.aani import Virta
    pyynnot = []
    v = Virta.__new__(Virta)
    v._k = SimpleNamespace(pa_stream_update_timing_info=lambda *_a: pyynnot.append(v._pyynto_tahtiin))
    v._virta, v._pyydetty, v._pyynto_tahtiin, v._lue_viive = None, 0.0, True, lambda: 1
    v.uusi_viive_us(False)
    v.uusi_viive_us(True)
    assert pyynnot == [False, True]
    v.uusi_viive_us(True)
    assert v.mitattu_tahtiin and len(pyynnot) == 2, "tahdistuksen mittausta ei pyydetä tiheämmin kuin ennen"


async def test_ennen_soittoa_mitataan_vain_tahdistusta():
    class Hidas(TaysiVirta):
        pyynnot = []

        def uusi_viive_us(self, tahtiin):
            self.pyynnot.append(tahtiin)

    t = Toistin("k", lambda: time.monotonic_ns() // 1000, lambda a: a, Hidas)
    t.nielu = "n"
    t.aloita(48000, 2)
    try:
        t.lisaa(time.monotonic_ns() // 1000, bytes(192_000))
        await asyncio.sleep(0.4)
        assert Hidas.pyynnot and all(Hidas.pyynnot)
    finally:
        t.sulje()


def test_suorittimen_kuorma(tmp_path):
    p = tmp_path / "stat"
    s = Suoritin(p)
    p.write_text("cpu 100 0 100 800 0 0 0 0 0 0\n")
    assert s.lue() is None
    p.write_text("cpu 160 0 120 820 0 0 0 0 0 0\n")
    assert s.lue() == 80
    assert Suoritin(tmp_path / "ei").lue() is None


async def test_kunto_rajapinnasta_ilman_osoitteita_ja_nimia(koti, bluez):  # noqa: F811
    k, x = await liitetty(koti, bluez)
    polku = "/org/bluez/hci0/dev_" + A.replace(":", "_")
    koti.p.bt.oliot[polku + "/sep1/fd0"] = {"org.bluez.MediaTransport1": {"Codec": 0, "Configuration": bytes([0x21, 0x15, 2, 35])}}
    soitto = asyncio.create_task(koti.ma.soita(x["soitin"]["tunnus"], 20))

    async def mitattu():
        o = (await koti("GET", f"kaiuttimet/{x['tunnus']}/kunto"))[1]
        return o if o["luvut"]["soitto_s"] >= 3 and o["luvut"]["suoritin_ka"] is not None else None
    o = await odota(mitattu, 15, "mittaus kertyy")
    soitto.cancel()
    y = o["luvut"]
    assert (y["taajuus"], y["nielun_taajuus"], y["koodekki"], y["bitpool"], y["loppui"], y["myohassa"]) == (48000, 44100, "sbc", 35, 0, 0), "yhteyden oma taajuus"
    assert y["puskuri_min_ms"] > 0 and y["ennakko_min_ms"] > 400
    assert "bitpool enintään 35" in o["teksti"] and "Signaali:" in o["teksti"]
    assert not re.search(r"Kylpy|Esimerkki|5E|k_[0-9a-f]{8}|53[:_]", str(o))


async def test_pitoaani_ei_ole_soittoa(koti, bluez):  # noqa: F811
    """Pitoääni soi tunteja: jos se laskettaisiin soitoksi, se syrjäyttäisi musiikin mittaukset ja harventaisi yhdistämistä."""
    _k, x = await liitetty(koti, bluez)
    y = await koti.lisaa(bluez.lisaa(Kaiutin(B, "Esimerkki 3")), "Eteinen", ylita_suositus=True)
    a, b = koti.p.kaiuttimet[x["tunnus"]], koti.p.kaiuttimet[y["tunnus"]]
    for k in (a, b):
        await koti("PATCH", f"kaiuttimet/{k.tieto.tunnus}", {"pida_hereilla": True})
    await odota(lambda: a.pito.soi and b.pito.soi)
    await asyncio.sleep(3)
    for k in (a, b):
        o = (await koti("GET", f"kaiuttimet/{k.tieto.tunnus}/kunto"))[1]
        assert (o["luvut"]["soitto_s"], o["luvut"]["hairioita_s"]) == (0, 0) and "Ei vielä mitattu" in o["teksti"]
        assert (await koti.kaiutin(k.tieto.tunnus))["soi"] is False and not koti.p._soi_muualla(k)
    soitto = asyncio.create_task(koti.ma.soita(x["soitin"]["tunnus"], 20))
    await odota(lambda: a.mittari.yhteenveto()["soitto_s"] >= 4, 15, "musiikki mitataan")
    soitto.cancel()
    m = a.mittari.yhteenveto()
    assert "muita" not in m["tilanteet"], "toisen kaiuttimen pitoääni ei ole musiikkia"
    assert b.mittari.yhteenveto()["soitto_s"] == 0 and (m["tyhjeni"], m["hyppy"]) == (0, 0), m      # radio: null-nielu näyttää takkuilua ilman pitoääntäkin


async def _katkennut(koti, bluez):  # noqa: F811
    """Kylpyhuone yhteydessä, eteinen sammunut."""
    _k, x = await liitetty(koti, bluez)
    b = bluez.lisaa(Kaiutin(B, "Esimerkki 3"))
    y = await koti.lisaa(b, "Eteinen", ylita_suositus=True)
    return koti.p.kaiuttimet[x["tunnus"]], koti.p.kaiuttimet[y["tunnus"]], b


def _kutsuja(bluez):
    return sum(1 for p, m, _r in bluez.kutsut if m == "Connect" and p.endswith("B2"))


@pytest.mark.parametrize("soi", (True, False))
async def test_puuttuvaa_kaiutinta_ei_kutsuta_jatkuvasti_musiikin_aikana(koti, bluez, monkeypatch, soi):  # noqa: F811
    monkeypatch.setattr(palvelu_moduuli, "YRITYSVALIT", (0.2,))
    a, b, tynka = await _katkennut(koti, bluez)
    monkeypatch.setattr(type(a.soitin.toistin), "kaynnissa", property(lambda t: soi and t is a.soitin.toistin))
    ennen = _kutsuja(bluez)
    tynka.virta = False
    bluez.katkea(tynka)
    await odota(lambda: _kutsuja(bluez) - ennen >= 3, 15, "kolme yritystä tavalliseen tahtiin")
    await asyncio.sleep(5)
    n = _kutsuja(bluez) - ennen
    assert n == 3 if soi else n > 4, n
    x = b.json()
    assert x["odottaa_musiikkia"] is soi and (not soi or x["uusi_yritys_s"] > 200)
    if soi:
        n = _kutsuja(bluez)
        await asyncio.wait([koti.p.yhdista(b.tieto.tunnus).ajo])
        assert _kutsuja(bluez) > n, "«Yhdistä nyt» ei odota"
        b.kerta, b.yritetty = 3, time.monotonic()
        n = _kutsuja(bluez)
        await koti("POST", "kuulutus", {"laji": "palo"})
        await odota(lambda: _kutsuja(bluez) - n >= 5, 15, "palohälytys kutsuu heti ja jatkaa")


async def test_haku_varoittaa_musiikin_aikana(koti, bluez, monkeypatch):  # noqa: F811
    await liitetty(koti, bluez)
    monkeypatch.setattr(Toistin, "kaynnissa", True)
    t = koti.p.hae(10)
    assert "Musiikki voi pätkiä" in t.selite
    await koti.p.peru(t.id)


def test_muun_ohjelman_haku_nakyy():
    from kaiuttimet.bluez import Bluetooth
    b = Bluetooth()
    b.oliot = {"/org/bluez/hci0": {"org.bluez.Adapter1": {"Address": A, "Discovering": True}}, "/org/bluez/hci1": {"org.bluez.Adapter1": {"Address": B}}}
    assert (b.haku_kay(), b.haku_kay(A), b.haku_kay(B)) == (True, True, False)


def test_tyhja_yhteenveto_ei_kaadu():
    m = Mittari().yhteenveto()
    assert "ei tiedossa" in teksti("0", m, {}, havainnot(m, {}))


def test_vuorokauden_laskurit_ja_vanhan_tunnin_unohdus():
    k = Kello()
    m = Mittari(k)
    for _ in range(3):
        m.soi(300)
        m.laske("radio")
        m.laske("tyhjeni")                       # sama sekunti on yksi häiriösekunti
        k.t += 1
    m.soi(300)
    m.laske("myohassa")                          # myöhästynyt pala ei vielä kuulu katkona
    m.katkesi()
    v = m.vuorokausi()
    assert (v["soitto_s"], v["hairioita_s"], v["katkoja"], v["seurattu_h"]) == (4, 3, 1, 0)
    k.t += 23 * 3600
    m.katkesi()
    assert (m.vuorokausi()["katkoja"], m.vuorokausi()["hairioita_s"]) == (2, 3)
    k.t += 3600
    assert (m.vuorokausi()["katkoja"], m.vuorokausi()["hairioita_s"], m.vuorokausi()["seurattu_h"]) == (1, 0, 24)


async def test_katko_lasketaan_mutta_omistajan_katkaisua_ei(koti, bluez):  # noqa: F811
    a, b, tynka = await _katkennut(koti, bluez)
    await koti("POST", f"kaiuttimet/{a.tieto.tunnus}/katkaise")
    tynka.virta = False
    bluez.katkea(tynka)
    await odota(lambda: b.nielu is None and a.nielu is None)
    o = [(await koti("GET", f"kaiuttimet/{k.tieto.tunnus}/kunto"))[1]["luvut"]["vuorokausi"]["katkoja"] for k in (a, b)]
    assert o == [0, 1]


# ── Mittaus alusta ja vertailu (0.4.1) ──

def takkuava(sekuntia, takkuja, klo=1_000_000):
    """Mittari, jossa `takkuja` ensimmäistä sekuntia takkuaa. Kellonaika kulkee mukana."""
    k = Kello()
    m = Mittari(k, lambda: klo + k.t - Kello.t)
    m.k = k
    soita(m, sekuntia, takkuja)
    return m


def soita(m, sekuntia, takkuja=0):
    for i in range(sekuntia):
        m.k.t += 1
        m.soi(300)
        if i < takkuja:
            m.laske("radio")


@pytest.mark.parametrize("osa,koko,teksti", [(0, 600, "0 %"), (1, 600, "alle 1 %"), (27, 600, "4 %"), (599, 600, "yli 99 %"), (600, 600, "100 %"), (0, 0, "0 %")])
def test_osuus_ei_pyoristy_harhaan(osa, koko, teksti):
    assert pros(osa, koko) == teksti


def test_luku_on_osuus_soitosta_eika_kertamaara():
    """607 takkua ja 600 sekuntia: monta takkua samalla sekunnilla on yksi häiriösekunti."""
    m = takkuava(600, 600)
    for _ in range(7):
        m.laske("radio")
    y = m.yhteenveto()
    assert (y["radio"], y["sekunteja"]["radio"], m.mittaus()["hairio_pros"]) == (607, 600, 100.0)
    assert "100 % soittoajasta (10 min / 10 min)" in tekstit(m) and "607" not in tekstit(m)
    lyhyt, pitka = takkuava(60, 27), takkuava(600, 27)
    assert (lyhyt.mittaus()["hairio_pros"], pitka.mittaus()["hairio_pros"]) == (45.0, 4.5)


def test_mittaus_alusta_ja_edellinen_vertailuun():
    m = takkuava(600, 600)
    vanha = m.mittaus()
    assert vanha == {"alkoi": 1_000_001, "loppui": 1_000_600, "soitto_s": 600, "hairio_s": 600, "hairio_pros": 100.0}
    m.aloita_alusta("omistaja", "Laitteen oma Bluetooth")
    assert m.mittaus() == {"alkoi": None, "loppui": None, "soitto_s": 0, "hairio_s": 0, "hairio_pros": None}
    assert m.edellinen == {**vanha, "sovitin": "Laitteen oma Bluetooth"} and m.syy == "omistaja"
    assert m.yhteenveto()["radio"] == 0 and "Ei vielä mitattu" in tekstit(m)
    soita(m, 540, 27)
    assert m.mittaus() == {"alkoi": 1_000_601, "loppui": 1_001_140, "soitto_s": 540, "hairio_s": 27, "hairio_pros": 5.0}
    t = teksti("0", m.yhteenveto(), {}, [], None, {**m.mittaus(), "sovitin": "USB-sovitin"}, m.edellinen)
    assert "Häiriöt ennen: 100 % soittoajasta, 10 min soittoa, Laitteen oma Bluetooth" in t and "Häiriöt nyt: 5 % soittoajasta, 9 min soittoa, USB-sovitin" in t


def test_lyhyt_mittaus_ei_havita_vertailukohtaa():
    m = takkuava(60, 60)
    m.aloita_alusta("omistaja", "A")
    soita(m, 29)
    m.aloita_alusta("omistaja", "B")
    assert m.edellinen["sovitin"] == "A" and m.edellinen["hairio_pros"] == 100.0
    soita(m, 30)
    m.aloita_alusta("omistaja", "B")
    assert m.edellinen["sovitin"] == "B" and m.edellinen["hairio_pros"] == 0.0


def test_yhteyden_tila_ei_parane_painalluksella():
    """`viime` antaa rivin tilan (hyvä, heikko, huono). Nappi ei saa näyttää pätkivää yhteyttä hyvänä, uusi sovitin saa."""
    m = takkuava(60, 60)
    m.aloita_alusta("omistaja")
    assert m.viime("radio")[0] >= 59
    m.aloita_alusta("sovitin")
    assert m.viime("radio") == (0, 0)


def test_laadun_vertailukohta_sailyy_mittauksen_alkaessa_alusta():
    """Jos vertailukohta nollattaisiin, juuri nyt pudonnut laatu näyttäisi täydeltä."""
    kehys, laatu = 128 / 44100 * 1e6, Laatu()
    for n in (5, 10):
        laatu.lue(25_000 + n * kehys, 44100, 53)
    laatu.aloita_alusta()
    assert laatu.tila()["laatu_mitattu_s"] == 0
    laatu.lue(25_000 + 10 * kehys, 44100, 53)
    t = laatu.tila()
    assert t["bitpool_nyt_enintaan"] < 40 and (t["laatu_alhaalla_s"], t["laadun_pudotuksia"]) == (1, 0)


OMA = {"vayla": "uart", "yhdistetty": 2, "signaali_db": -12}


def yhdessa(takkuja):
    m = takkuava(600, takkuja)
    for k in m.korit:
        k["tilanne"] = {"muita"}
    return m.yhteenveto()


def test_yksi_neuvo_ensin_ja_pitka_ohje_lisatietoihin():
    y = yhdessa(600)
    h, ohje, lisa = havainnot(y, OMA), neuvo(y, OMA), lisatiedot(y, OMA)
    assert [t for t, _ in h] == ["ei", "od"] and h[1][1] == "Signaali on heikko."
    assert ohje == "Siirrä kaiutin lähemmäs Home Assistant -laitetta."
    assert max(len(t) for _x, t in h) < 130 and len(ohje) < 130
    assert [o for o, _ in lisa] == ["Sama sovitin", "Home Assistantin anturit"]
    assert neuvo(y, {**OMA, "signaali_db": 0}).startswith("Valitse Tarkista ääni")


@pytest.mark.parametrize("db,sana", [(-12, "heikko"), (-10, "heikko"), (-9, "hieman"), (-1, "hieman"), (0, None), (-70, None), (None, None)])
def test_signaali_sanotaan_heikoksi_vasta_rajalla(db, sana):
    t = [x for _a, x in havainnot(yhdessa(600), {**OMA, "signaali_db": db}) if "Signaali" in x]
    assert (sana in t[0]) if sana else not t


@pytest.mark.parametrize("naapuri,db,ensin", [(100.0, -5, True), (100.0, None, True), (100.0, -12, False), (8.9, -5, False), (None, -5, False)])
def test_kaukainen_naapuri_kerrotaan_lahemmalle(naapuri, db, ensin):
    """Sama sovitin, toinen takkuaa koko ajan ja tämä 4,5 % ajasta."""
    y, x = yhdessa(27), {**OMA, "signaali_db": db, "naapuri_pros": naapuri}
    assert (neuvo(y, x) or "").startswith("Paranna ensin toisen") is ensin
    assert ("Toinen kaiutin takkusi 100 %" in str(lisatiedot(y, x))) is (naapuri == 100.0)
    del y["tilanteet"]["muita"]
    assert not neuvo(y, x).startswith("Paranna"), "toinen ei soinut samaan aikaan"


@pytest.mark.parametrize("db", [-30, -43, 0])
def test_usb_sovittimen_lukemaa_ei_sanota_heikoksi(db):
    """Kotimittaus 28.12.2026: 600 s ilman häiriötä lukemalla −30."""
    y, x = yhdessa(600), {**OMA, "vayla": "usb", "signaali_db": db}
    assert "ignaali" not in str(havainnot(y, x)) + str([o for o, _ in lisatiedot(y, x)]) and "USB-sovitin jatkojohdolla" in neuvo(y, x)
    assert "oma asteikko" in teksti("0", y, x, [])


@pytest.mark.parametrize("x,siirto", [({"vapaa_sovitin": "USB-sovitin"}, True), ({"vapaa_sovitin": None}, False), ({"vapaa_sovitin": "USB-sovitin", "yhdistetty": 1}, False)])
def test_ruuhkaisen_sovittimen_kaiutinta_ehdotetaan_vapaalle(x, siirto):
    assert ("toiselle sovittimelle (USB-sovitin)" in neuvo(yhdessa(600), {**OMA, **x})) is siirto
    assert "toiselle sovittimelle" not in neuvo(yhdessa(0), {**OMA, **x}), "ehjää ei siirretä"


# ── Mittari itse: ehjä ääni ei ole takkuilua (kotimittaus 28.12.2026) ──

LOHKO = 5 * 128 / 44100 * 1e6          # bitpool 53 ja 2-DH5: viisi kehystä


def seuraa(vajaudet, viite, avattu_us):
    """Oikea Toistin ja mittari: `vajaudet` = lähetys jäljessä (us), `avattu_us` = viive, jonka virta sai avautuessaan."""
    jono = iter(vajaudet)

    class V(TaysiVirta):
        def vapaata(self):
            return 0 if t._jono.kaynnissa else 3840

        def uusi_viive_us(self, _tahtiin):
            if not t._jono.kaynnissa:
                return 300_000
            if (v := next(jono, None)) is None:
                loppu.set()
                return None
            self.nielu_us = 25_000 + LOHKO - v
            type(self).vajaus_us = avattu_us - self.nielu_us
            return 300_000

    loppu = threading.Event()
    t = Toistin("k", lambda: time.monotonic_ns() // 1000, lambda a: a, V, viite=viite)
    t.nielu = "n"
    t.aloita(48000, 2)
    t.lisaa(time.monotonic_ns() // 1000 + 500_000, bytes(192_000))
    assert loppu.wait(20)
    t.sulje()
    return t.mittari.yhteenveto()


def test_huonolla_hetkella_avattu_virta_ei_nayta_takkuilua():
    """🔴 Virta avattiin, kun laatu oli alhaalla (15 kehystä paketissa). Laatu palautui ja ääni on ehjä: vanha mittari laski takun joka sekunti."""
    ehja = [-LOHKO * (i % 10) / 10 for i in range(40)]
    avattu = 25_000 + 3 * LOHKO
    assert seuraa(ehja, lambda: (25_000 + LOHKO, LOHKO), avattu)["radio"] == 0
    assert seuraa(ehja, lambda: None, avattu)["radio"] > 0, "vertailu: ilman nykyistä viivettä virhe toistuu"


def test_oikea_takku_nakyy_samalla_virralla():
    takku = [-5_000, -10_000, 5_000, 2 * LOHKO, 2 * LOHKO, 10_000, -5_000, -10_000, 2 * LOHKO, -10_000]
    assert seuraa(takku, lambda: (25_000 + LOHKO, LOHKO), 25_000 + LOHKO)["radio"] == 2


def test_taysi_puskuri_ei_ole_takku_mutta_laadun_pudotus_on():
    """Lähetys pysyy jäljessä alle kaksi lohkoa eikä laatu putoa: PulseAudio ei ole heittänyt ääntä pois."""
    m = mittari(60, lambda m, _s: m.nielu(LOHKO * 1.3, LOHKO))
    y = m.yhteenveto()
    assert y["radio"] == 0 and y["hairioita_s"] == 0
    h = havainnot(y, OMA)
    assert h[0][0] == "od" and "myöhässä" in h[0][1] and "voi silti pätkiä" in h[0][1] and neuvo(y, OMA), "ei väitetä ehjäksi"
    kerran = mittari(60, lambda m, _s: m.nielu(LOHKO * 1.9, LOHKO))
    assert kerran.yhteenveto()["radio"] == 1
    laatu = Laatu()
    kehys = 128 / 44100 * 1e6
    assert [laatu.lue(25_000 + n * kehys, 44100, 53) for n in (5, 5, 6, 5, 15)] == [False, False, True, False, True]
    assert laatu.viite[1] is None, "15 kehystä on täysi paketti: seuraava hylkäys ei enää näkyisi, joten jatkuva jälkeenjääneisyys lasketaan"
    assert mittari(60, lambda m, _s: m.nielu(LOHKO * 1.9, None)).yhteenveto()["radio"] >= 59


def test_ehjalle_soitolle_ei_lisatietoja():
    y = takkuava(60, 0).yhteenveto()
    assert [t for t, _ in havainnot(y, OMA)] == ["ok"] and lisatiedot(y, OMA) == [] and "puhelimesta" in neuvo(y, OMA)


async def test_nappi_ei_katkaise_aanta_eika_halytysta(koti, bluez):  # noqa: F811
    _k, x = await liitetty(koti, bluez)
    k, polku = koti.p.kaiuttimet[x["tunnus"]], f"kaiuttimet/{x['tunnus']}/kunto"
    soitto = asyncio.create_task(koti.ma.soita(x["soitin"]["tunnus"], 30))
    await odota(lambda: k.mittari.mittaus()["soitto_s"] >= 3, 15, "mittaus kertyy")
    t, saie, nielu = k.soitin.toistin, k.soitin.toistin._saie, k.nielu
    koodi, o = await koti("POST", polku + "/alusta")
    assert koodi == 200 and o["mittaus"]["soitto_s"] <= 1 and o["mittaus"]["syy"] == "omistaja" and o["edellinen"] is None, o["mittaus"]
    await odota(lambda: k.mittari.mittaus()["soitto_s"] >= 2, 15, "uusi mittaus kertyy")
    m = k.mittari.yhteenveto()
    assert (k.soitin.toistin, k.soitin.toistin._saie, k.nielu) == (t, saie, nielu) and saie.is_alive() and (m["tyhjeni"], m["hyppy"], m["loppui"]) == (0, 0, 0), m
    soitto.cancel()
    await koti("POST", "kuulutus", {"laji": "palo"})
    await odota(lambda: k.kuuluttaja.palo, 10, "palohälytys soi")
    palo = k.kuuluttaja.palo
    assert (await koti("POST", polku + "/alusta"))[0] == 200
    await asyncio.sleep(1)
    assert k.kuuluttaja.palo == palo and koti.p.palo_asti, "hälytys jatkuu"
    assert (await koti("POST", "kaiuttimet/k_ei/kunto/alusta"))[1]["virhe"]["koodi"] == "ei_loydy"


async def test_vastauksen_kentat_ja_neuvo_myos_vanhalle_sovellukselle(koti, bluez):  # noqa: F811
    _k, x = await liitetty(koti, bluez)
    k = koti.p.kaiuttimet[x["tunnus"]]
    k.mittari = takkuava(600, 600)
    k.mittari.aloita_alusta("omistaja", k.sovittimen_nimi())
    soita(k.mittari, 60, 60)
    o = (await koti("GET", f"kaiuttimet/{x['tunnus']}/kunto"))[1]
    assert set(o) == {"havainnot", "neuvo", "lisatiedot", "mittaus", "edellinen", "luvut", "teksti"}
    assert set(o["mittaus"]) == {"alkoi", "loppui", "soitto_s", "hairio_s", "hairio_pros", "sovitin", "syy"} and set(o["edellinen"]) == set(o["mittaus"]) - {"syy"}
    assert [h["teksti"] for h in o["havainnot"]].count(o["neuvo"]) == 1 and o["havainnot"][0]["taso"] == "ei" and o["havainnot"][1]["teksti"] == o["neuvo"]
    assert o["mittaus"]["sovitin"] == o["edellinen"]["sovitin"] and "Häiriöt ennen: 100 %" in o["teksti"]
    assert not re.search(r"Kylpy|Esimerkki|5E|k_[0-9a-f]{8}|53[:_]", str(o))
