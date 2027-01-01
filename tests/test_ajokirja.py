"""🚗📒 Ajokirja (ajokirja.py, HALLINTA 144): matkamittarin lukemista ajot, aukot ja kuukauden kirja. Ilman Home Assistantia."""
import importlib.util
import pathlib

import pytest

KANSIO = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra"
spec = importlib.util.spec_from_file_location("klevra_ajokirja_t", KANSIO / "ajokirja.py")
K = importlib.util.module_from_spec(spec)
spec.loader.exec_module(K)

T = 1_796_076_000   # 1.12.2026 klo 00.00 Suomen aikaa
MIN = 60


class Auto:
    """Syöttää havaintoja kuten kerros: muisti ja rivit."""

    def __init__(self, paikat=True):
        self.muisti, self.rivit, self.paikat = None, [], paikat

    def h(self, min_, km, paikka="home"):
        self.muisti, r = K.havainnosta(self.muisti, T + min_ * MIN, km, paikka, self.paikat)
        self.rivit += r
        return r

    def seiso(self, alku, loppu, km, paikka="home"):
        for m in range(alku, loppu + 1, 5):
            self.h(m, km, paikka)


def kirja(alkaen="2026-12", *muut):
    return K.kokoa_kirja([{"laji": "kaytto", "alkaen": alkaen, "aika": T}, *muut])


def paiva():
    """Koti → Honkala (24,0 km), seisonta, Honkala → koti (24,0 km), sitten katko, jonka aikana mittari kasvoi 18 km."""
    a = Auto()
    a.seiso(0, 495, 48210.0)
    a.h(500, 48210.0, None)                      # seurain ilmoittaa lähdön ennen mittaria
    a.h(505, 48215.2, None); a.h(515, 48228.0, None); a.h(525, 48234.0, None)
    a.h(530, 48234.0, "Honkala")                 # paikka tarkentuu ajon jälkeen
    a.seiso(535, 595, 48234.0, "Honkala")
    a.h(600, 48240.0, None); a.h(610, 48258.0, "home")
    a.seiso(615, 700, 48258.0)
    a.h(700 + 150, 48276.0, "home")              # 150 min ilman havaintoja, mittari +18 km
    return a


def test_yksikot_ja_paikka():
    assert K.km_yksikosta("48210.34", "km") == 48210.3 and K.km_yksikosta("100", "mi") == 160.9 and K.km_yksikosta("48210000", "m") == 48210.0
    for tila, yks in (("unavailable", "km"), ("unknown", "km"), (None, "km"), ("12", "kWh"), ("12", None), ("-1", "km"), ("nan", "km")):
        assert K.km_yksikosta(tila, yks) is None          # puuttuva ei ole nolla
    assert K.paikka_tilasta("home") == "home" and K.paikka_tilasta("Mökki") == "Mökki"
    for tila in ("not_home", "unknown", "unavailable", "", None):
        assert K.paikka_tilasta(tila) is None
    assert len(K.paikka_tilasta("x" * 100)) == K.PAIKKA_MAX


def test_seisova_auto_ei_tee_riveja_ja_rivissa_on_vain_valttamaton():
    a = Auto()
    a.seiso(0, 600, 48210.0)
    assert len(a.rivit) == 1 and a.muisti["n"] == T + 600 * MIN      # yksi rivi, mutta havaintohetki kulkee
    a.h(605, 48210.04)                                               # alle kynnyksen: ei riviä
    assert len(a.rivit) == 1
    a.h(610, 48215.0)
    assert set(a.rivit[-1]) == {"laji", "t", "km", "p", "e"}         # ei koordinaatteja, nopeutta, kuljettajaa eikä tarkoitusta
    assert a.rivit[-1]["e"] == T + 605 * MIN


def test_ajot_lahto_ja_maaranpaa_seisonta_katkaisee_ja_katko_on_aukko():
    r = K.ajot(paiva().rivit)
    assert [(x["km"], x["lahto"], x["maaranpaa"]) for x in r["ajot"]] == [(24.0, "home", "Honkala"), (24.0, "Honkala", "home")]
    meno = r["ajot"][0]
    assert (meno["t0"], meno["t1"], meno["la"], meno["ll"]) == (T + 500 * MIN, T + 525 * MIN, 48210.0, 48234.0)
    assert r["aukot"] == [{"t0": T + 700 * MIN, "t1": T + 850 * MIN, "km": 18.0, "la": 48258.0, "ll": 48276.0}]   # kilometrit tiedetään, ajoa ei keksitä
    assert r["hypyt"] == []
    assert meno["id"] == "a482100"                                   # tunnus alkulukemasta: ei muutu, kun rivejä tulee lisää


def test_lyhyt_pysahdys_ei_katkaise_mutta_pitka_katkaisee():
    a = Auto()
    a.h(0, 100.0); a.h(10, 110.0, None); a.h(15, 110.0, None); a.h(25, 110.0, None); a.h(30, 118.0, None)   # 15 min seisonta: sama ajo
    assert [x["km"] for x in K.ajot(a.rivit)["ajot"]] == [18.0]
    b = Auto()
    b.h(0, 100.0); b.h(10, 110.0, None); b.seiso(15, 40, 110.0, None); b.h(45, 118.0, None)                 # 30 min seisonta: kaksi ajoa
    assert [x["km"] for x in K.ajot(b.rivit)["ajot"]] == [10.0, 8.0]


def test_hyppy_ei_ole_ajo_eika_kilometreja():
    a = Auto()
    a.h(0, 48210.0); a.h(10, 48220.0, None)
    a.h(20, 12.0, None)                          # mittari vaihtui tai lukema on virheellinen
    a.h(30, 20.0, None)
    a.h(40, 9000.0, None)                        # yli 2 000 km kerralla
    r = K.ajot(a.rivit)
    assert [x["km"] for x in r["ajot"]] == [10.0, 8.0] and len(r["hypyt"]) == 2
    assert [x["laji"] for x in a.rivit] == ["lukema", "lukema", "hyppy", "lukema", "hyppy"]


def test_paikat_pois_ei_tallenna_paikkaa():
    a = Auto(paikat=False)
    a.h(0, 100.0, "home"); a.h(10, 110.0, "Honkala")
    assert all(r["p"] is None for r in a.rivit)
    assert K.ajot(a.rivit)["ajot"][0]["lahto"] is None


def test_ilman_kayttoonottoa_ei_ajoja_kenellekaan():
    rivit = paiva().rivit
    assert K.kuun_vastaus(rivit, K.kokoa_kirja([]), "2026-12", T + 40 * 86400) == {"kaytossa": False, "kuukausi": "2026-12"}
    assert K.kuun_vastaus(rivit, kirja("2027-01"), "2026-12", T + 40 * 86400)["kaytossa"] is False      # ennen alkukuukautta
    pois = K.kokoa_kirja([{"laji": "kaytto", "alkaen": "2026-12", "aika": T}, {"laji": "kaytto", "pois": True, "aika": T + 1}])
    assert K.kuun_vastaus(rivit, pois, "2026-12", T + 40 * 86400)["kaytossa"] is False


def test_kuukauden_summa_on_matkamittarin_erotus_ja_takautuva_kirja_ehdottaa_merkitsemattomina():
    v = K.kuun_vastaus(paiva().rivit, kirja(), "2026-12", T + 40 * 86400)
    assert v["km"] == {"tyo": 0.0, "oma": 0.0, "merkitsematta": 48.0, "aukko": 18.0, "yhteensa": 66.0}
    assert v["km"]["yhteensa"] == round(v["lukema_loppu"] - v["lukema_alku"], 1) == 66.0
    assert v["ajoja"] == {"tyo": 0, "oma": 0, "merkitsematta": 2} and all(a["tyyppi"] is None for a in v["ajot"])
    assert v["ajot"][0]["lahto"] == "home" and v["ajot"][0]["maaranpaa"] == "Honkala"   # merkitsemätön ajo näyttää paikat, jotta sen tunnistaa


def test_merkinta_tyoajo_vaatii_tarkoituksen_ja_oma_ajo_ei_tallenna_paikkoja():
    with pytest.raises(ValueError, match="tarkoitus_puuttuu"):
        K.merkinta_tietue("a482100", "2026-12", "tyo", T)
    with pytest.raises(ValueError, match="tyyppi_ei_kelpaa"):
        K.merkinta_tietue("a482100", "2026-12", "tyoajo", T)
    oma = K.merkinta_tietue("a482340", "2026-12", "oma", T, tarkoitus="kauppa", lahto="Honkala", maaranpaa="Koti")
    assert set(oma) == {"laji", "ajo", "kk", "tyyppi", "aika"}                           # ei paikkoja eikä tarkoitusta
    tyo = K.merkinta_tietue("a482100", "2026-12", "tyo", T, tarkoitus="  Toimitus\n asiakkaalle ", maaranpaa="Honkalan paja")
    assert tyo["tarkoitus"] == "Toimitus asiakkaalle" and "kuljettaja" not in tyo and tyo["muu_kuljettaja"] is False   # nimeä ei tallenneta kotiin


def test_merkinnat_summat_korjaus_jaa_nakyviin_ja_taydennetty():
    rivit = paiva().rivit
    m1 = K.merkinta_tietue("a482100", "2026-12", "oma", T + 86400)
    m2 = K.merkinta_tietue("a482100", "2026-12", "tyo", T + 2 * 86400, tarkoitus="Toimitus asiakkaalle", maaranpaa="Honkalan paja")
    m3 = K.merkinta_tietue("a482340", "2026-12", "oma", T + 20 * 86400)
    v = K.kuun_vastaus(rivit, kirja("2026-12", m1, m2, m3), "2026-12", T + 40 * 86400)
    assert v["km"] == {"tyo": 24.0, "oma": 24.0, "merkitsematta": 0.0, "aukko": 18.0, "yhteensa": 66.0}
    meno, paluu = v["ajot"]
    assert meno["tyyppi"] == "tyo" and meno["korjauksia"] == 1 and meno["maaranpaa"] == "Honkalan paja" and meno["lahto"] == "home" and "taydennetty" not in meno
    assert paluu["tyyppi"] == "oma" and "lahto" not in paluu and "maaranpaa" not in paluu and "tarkoitus" not in paluu   # omasta ajosta vain aika ja kilometrit
    assert paluu["taydennetty"] == T + 20 * 86400                                        # merkitty yli 7 päivää ajon jälkeen


def test_riisu_paikat_vain_ajon_ajalta():
    a = paiva()
    ajo = K.ajot(a.rivit)["ajot"][1]                                                     # Honkala → koti
    uudet, n = K.riisu_paikat(a.rivit, ajo["t0"], ajo["t1"])
    assert n == 1 and [r["km"] for r in uudet] == [r["km"] for r in a.rivit] and [r["t"] for r in uudet] == [r["t"] for r in a.rivit]
    r = K.ajot(uudet)["ajot"]
    assert (r[1]["lahto"], r[1]["maaranpaa"]) == ("Honkala", None) and r[0]["maaranpaa"] == "Honkala"   # lähtö jää, määränpää poistui


def test_lukitus_vaatii_paattyneen_kuun_ja_merkinnat_ja_tarkiste_seuraa_muutoksia():
    rivit = paiva().rivit
    m = [K.merkinta_tietue("a482100", "2026-12", "tyo", T + 86400, tarkoitus="Toimitus"), K.merkinta_tietue("a482340", "2026-12", "oma", T + 86400)]
    kesken = K.kuun_vastaus(rivit, kirja("2026-12", m[0]), "2026-12", T + 40 * 86400)
    with pytest.raises(ValueError, match="merkitsematta"):
        K.lukitse(kesken, kirja("2026-12", m[0]), "2026-12", T + 40 * 86400)
    k = kirja("2026-12", *m)
    with pytest.raises(ValueError, match="kuukausi_kesken"):
        K.lukitse(K.kuun_vastaus(rivit, k, "2026-12", T + 86400), k, "2026-12", T + 86400)
    v = K.kuun_vastaus(rivit, k, "2026-12", T + 40 * 86400)
    lukko = K.lukitse(v, k, "2026-12", T + 40 * 86400)
    assert lukko["versio"] == 1 and len(lukko["tarkiste"]) == 12                          # aukko saa jäädä: se näkyy raportissa
    k2 = kirja("2026-12", *m, lukko)
    v2 = K.kuun_vastaus(rivit, k2, "2026-12", T + 41 * 86400)
    assert v2["lukittu"] and v2["versio"] == 1 and v2["tarkiste"] == lukko["tarkiste"] and not v2["lukko_vanhentunut"] and v2["lukittu_aika"] == lukko["aika"]
    with pytest.raises(ValueError, match="jo_lukittu"):
        K.lukitse(v2, k2, "2026-12", T + 41 * 86400)
    # avaus ja uusi merkintä: uusi lukitus on versio 2 ja eri tarkiste
    uusi = K.merkinta_tietue("a482340", "2026-12", "tyo", T + 42 * 86400, tarkoitus="Paluu asiakkaalta")
    k3 = kirja("2026-12", *m, lukko, {"laji": "avaus", "kk": "2026-12", "aika": T + 42 * 86400}, uusi)
    v3 = K.kuun_vastaus(rivit, k3, "2026-12", T + 43 * 86400)
    assert not v3["lukittu"] and v3["km"]["tyo"] == 48.0
    lukko2 = K.lukitse(v3, k3, "2026-12", T + 43 * 86400)
    assert lukko2["versio"] == 2 and lukko2["tarkiste"] != lukko["tarkiste"]


def test_ajo_kuuluu_alkamiskuulleen_ja_kuukausi_ilman_ajoja():
    a = Auto()
    loppu = (K.kuun_rajat("2026-12")[1] - T) // MIN                                       # vuodenvaihde minuutteina
    a.seiso(loppu - 60, loppu - 15, 500.0)
    a.h(loppu - 10, 510.0, None); a.h(loppu + 5, 530.0, None); a.h(loppu + 10, 530.0, "home")
    joulu = K.kuun_vastaus(a.rivit, kirja(), "2026-12", T + 60 * 86400)
    tammi = K.kuun_vastaus(a.rivit, kirja(), "2027-01", T + 60 * 86400)
    assert joulu["km"]["yhteensa"] == 30.0 and tammi["km"]["yhteensa"] == 0.0 and tammi["ajot"] == []
    assert tammi["lukema_alku"] == tammi["lukema_loppu"] == 530.0                         # seisova kuukausi: lukema tiedossa, kilometrejä nolla


def test_sailytys_24_kk_ilman_kirjaa_ja_kirjan_kuukaudet_pidempaan():
    nyt = K.kuun_rajat("2027-01")[0] + 86400
    kk = ["2019-06", "2024-12", "2025-01", "2025-02", "2026-12", "2027-01"]
    assert K.vanhentuneet(kk, nyt) == ["2019-06", "2024-12"]                              # 24 kk: tammikuu 2025 säilyy vielä
    assert K.vanhentuneet(kk, nyt, alkaen="2024-12") == ["2019-06"]                       # kirjan kuukaudet eivät vanhene 24 kk:ssa
    assert K.vanhentuneet(["2019-12", "2020-01"], nyt, alkaen="2019-01") == ["2019-12"]   # kirjan kuukausi vanhenee 84 kk:ssa
    assert K.kk_siirto("2027-01", -1) == "2026-12" and K.kk_siirto("2026-12", 1) == "2027-01"


def test_kirjan_merkinnat_vanhenevat_samalla_saannolla_kuin_lukemat():
    nyt = K.kuun_rajat("2035-03")[0] + 86400
    tietueet = [{"laji": "kaytto", "alkaen": "2026-12", "aika": 1}, {"laji": "tyopaikka", "paikka": "Paja", "aika": 2},
                {"laji": "merkinta", "ajo": "a1", "kk": "2026-12", "tyyppi": "tyo", "tarkoitus": "Vanha salaisuus", "aika": 3},
                {"laji": "lukko", "kk": "2026-12", "versio": 1, "tarkiste": "x", "aika": 4},
                {"laji": "paivaraha", "matka": "a1", "tyomatka": True, "kohde": "Vanha kohde", "aika": K.kuun_rajat("2026-12")[0] + 5},
                {"laji": "merkinta", "ajo": "a9", "kk": "2035-02", "tyyppi": "tyo", "tarkoitus": "Tuore", "aika": 6},
                {"laji": "paivaraha", "matka": "a9", "tyomatka": True, "kohde": "Tuore kohde", "kk": "2035-02", "aika": 7}]
    assert K.vanhentuneet(["2026-12", "2035-02"], nyt, "2026-12") == ["2026-12"]         # sama sääntö kuin lukemilla
    uudet, n = K.vanhenna_kirja(tietueet, nyt, "2026-12")
    assert n == 3 and [r["laji"] for r in uudet] == ["kaytto", "tyopaikka", "merkinta", "paivaraha"]
    assert "Vanha" not in str(uudet) and "Tuore" in str(uudet)
    assert K.vanhenna_kirja(tietueet, K.kuun_rajat("2027-03")[0], "2026-12") == (tietueet, 0)   # säilytysajan sisällä mitään ei poistu
    kolme_v = K.kuun_rajat("2030-01")[0]
    assert K.vanhenna_kirja(tietueet, kolme_v, "2026-12")[1] == 0                        # kirjan kuukausi säilyy yli 24 kk: kirjan pitkä sääntö
    assert K.vanhenna_kirja(tietueet, kolme_v, None)[1] == 3                             # ilman kirjaa sama 24 kk kuin lukemilla


def test_tauon_jalkeinen_havainto_kirjaa_vain_lukemien_eron():
    tauko = {"km": 12110.0, "t": 1000, "mittari": "sensor.x"}
    muisti, rivit = K.havainnosta(None, 5000, 12140.0, "home", True, tauko)
    assert rivit == [{"laji": "lukema", "t": 5000, "km": 12140.0, "p": "home", "e": 1000, "tauko": True, "ennen": 12110.0}] and muisti["km"] == 12140.0
    assert K.ajot(rivit)["aukot"] == [{"t0": 1000, "t1": 5000, "km": 30.0, "la": 12110.0, "ll": 12140.0, "syy": "keruu_pois"}]   # rivi riittää yksin: edellistä lukemaa ei tarvita
    assert K.havainnosta(None, 5000, 12110.0, None, True, tauko)[1] == [{"laji": "lukema", "t": 5000, "km": 12110.0, "p": None, "e": None}]   # ei liikettä: ei aukkoa
    assert K.havainnosta(None, 5000, 12000.0, None, True, tauko)[1][0]["laji"] == "hyppy"                  # pienentynyt lukema ei ole ajoa
    assert K.havainnosta(None, 5000, 12140.0, None, True, None)[1][0].get("tauko") is None                 # ilman taukoa ensimmäinen havainto ennallaan
    ajo = K.ajot(rivit + [{"laji": "lukema", "t": 5600, "km": 12150.0, "p": "Paja", "e": 5300}])
    assert [(a["la"], a["ll"], a["lahto"]) for a in ajo["ajot"]] == [(12140.0, 12150.0, "home")] and len(ajo["aukot"]) == 1   # tauon jälkeinen ajo alkaa paluuhetken lukemasta


def test_sama_tauko_kahdesti_kirjattuna_lasketaan_kerran():
    eka = {"laji": "lukema", "t": 5000, "km": 12140.0, "p": None, "e": 1000, "tauko": True, "ennen": 12110.0}
    sama = {**eka, "t": 5300}                                                            # sähkökatko: sama tauko kirjattiin uudelleen käynnistyksen jälkeen
    assert [(a["km"], a.get("syy")) for a in K.ajot([eka, sama])["aukot"]] == [(30.0, "keruu_pois")]
    liikkunut = {**eka, "t": 5300, "km": 12145.0}                                        # välissä ajettu 5 km: näkyy tavallisena aukkona, tauko silti kerran
    aukot = K.ajot([eka, liikkunut])["aukot"]
    assert [(a["km"], a.get("syy"), a["la"], a["ll"]) for a in aukot] == [(30.0, "keruu_pois", 12110.0, 12140.0), (5.0, None, 12140.0, 12145.0)]
    toinen = {**eka, "t": 90000, "km": 12200.0, "e": 80000, "ennen": 12160.0}            # eri tauko (eri pohja): lasketaan
    assert [a["km"] for a in K.ajot([eka, toinen])["aukot"]] == [30.0, 40.0]
