"""Äänen kunto: mittaus näkee oikean vian, ei arvaa syytä, eikä kerro osoitteita tai nimiä."""

import asyncio
import re
import time

import pytest
from conftest import odota
from kaiuttimet import palvelu as palvelu_moduuli
from kaiuttimet.kunto import Mittari, Suoritin, havainnot, teksti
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
    assert "Bluetooth-yhteys takkusi" in tekstit(m) and "ehjänä" not in tekstit(m)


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
    assert "viittaa siihen" in havainnot(m(3), {})[0][1]


@pytest.mark.parametrize("haku,takkuja,jatkuva", ((lambda s: True, 9, True), (lambda s: s % 100 < 10, 9, False), (lambda s: True, 0, True)))
def test_jatkuva_muu_haku_erotetaan_hetkellisesta(haku, takkuja, jatkuva):
    def tee(m, s):
        m.tilanne(20, haku=False, haku_muu=haku(s), muita=False, yhdistys=False)
        if s < takkuja:
            m.laske("radio")
    y = mittari(200, tee).yhteenveto()
    h = havainnot(y, {})
    t = " ".join(x for _taso, x in h)
    assert ("koko mittauksen ajan" in t) is jatkuva
    assert ("koko ajan" in teksti("0", y, {}, [])) is jatkuva
    assert ("voit kokeilla" in t) is bool(takkuja), "neuvo annetaan vain, kun radio takkuaa"
    assert not any(taso == "ei" and "Bluetooth-integraatio" in x for taso, x in h), "syytä ei väitetä todetuksi"
    if takkuja:
        assert t.index("lukkoja tai palo-, vuoto-") < t.index("poista tämän sovittimen") < t.index("ota se heti takaisin käyttöön")


def test_lyhyt_mittaus_ei_vaita_hakua_jatkuvaksi():
    """Auto-tilan aktiivinen jakso voi osua koko lyhyen mittauksen päälle."""
    y = mittari(60, lambda m, _s: m.tilanne(20, haku=False, haku_muu=True, muita=False, yhdistys=False)).yhteenveto()
    assert "koko mittauksen ajan" not in " ".join(t for _x, t in havainnot(y, {}))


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
    assert ("selvästi enemmän silloin, kun kaiuttimia haettiin" in tekstit(m)) is liittyy


def test_luvut_sailyvat_soiton_jalkeen_ja_tauko_ei_laimenna():
    m = mittari(60, lambda m, s: m.laske("tyhjeni") if s == 5 else None)
    m._kello.t += 3600
    m.laske("radio")                       # soitto on ohi: ei lasketa
    y = m.yhteenveto()
    assert y["soitto_s"] in (60, 61) and (y["tyhjeni"], y["radio"]) == (20, 0)      # kellon pyöristys voi jakaa yhden sekunnin


class TaysiVirta:
    """Puskuri on täynnä, koska radio on jumissa."""
    tavoite, mitattu_tahtiin = 76800, True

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
    assert (y["taajuus"], y["nielun_taajuus"], y["koodekki"], y["bitpool"], y["loppui"], y["myohassa"]) == (48000, 48000, "sbc", 35, 0, 0)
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
