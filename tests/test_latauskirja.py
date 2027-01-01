"""📒 Latauskirja: laturin mittarin varttikirja kotona (HALLINTA 142). Niko 1.1.2027: tuntikohtainen energia ja hinta työnantajan raporttiin."""
import importlib.util
import pathlib

JUURI = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra"
spec = importlib.util.spec_from_file_location("latauskirja", JUURI / "latauskirja.py")
K = importlib.util.module_from_spec(spec)
spec.loader.exec_module(K)

VAIHDE = 1_798_754_400   # 2026-12-31 22:00 UTC = 1.1.2027 klo 00.00 Suomen aikaa
SOPIMUS = {"moodi": "spot", "marg": 0.45, "siirto": 4.20, "siirto_yo": 2.60, "vero": 2.83, "alv": 25.5}


def aja(lukemat, tunnus="laturi", nyt=None):
    """[(t, kWh-lukema)] → vartti-, aukko- ja nollaustietueet kuten HA-kerros ne kirjaisi."""
    viime, ker, ulos = None, K.Kertyma(), []
    for t, l in lukemat:
        viime, tiet = K.lukemasta(viime, t, l, tunnus)
        for r in tiet:
            ulos += ker.lisaa(r) if r["laji"] == "osa" else [r]
    # loppuun lepolukema (kuten HA-kerroksen 5 min kierros): mittari on luettu viimeisen vartin loppuun asti
    loppu = nyt if nyt is not None else lukemat[-1][0] + 2 * K.VARTTI_S
    viime, tiet = K.lukemasta(viime, loppu, viime["lukema"], tunnus) if viime else (viime, [])
    return ulos + ker.valmiit({tunnus: loppu})


def test_kuukausi_suomen_ajassa_ja_kesaaika():
    assert K.kuukausi(VAIHDE - 1) == "2026-12" and K.kuukausi(VAIHDE) == "2027-01"
    assert K.kuun_rajat("2027-01")[0] == VAIHDE
    a, l = K.kuun_rajat("2027-03")   # maaliskuussa siirrytään kesäaikaan: kuu on tunnin lyhyempi
    assert l - a == 31 * 86400 - 3600
    a, l = K.kuun_rajat("2027-10")   # lokakuussa talviaikaan: tunnin pidempi
    assert l - a == 31 * 86400 + 3600
    assert K.kuun_rajat("2026-12")[1] == VAIHDE


def test_yksikko_ja_puuttuva_ei_ole_nolla():
    assert K.kwh_yksikosta("5927.7", "kWh") == 5927.7 and K.kwh_yksikosta(1500, "Wh") == 1.5
    for arvo, y in (("unavailable", "kWh"), (None, "kWh"), (5, "W"), (-1, "kWh"), (float("nan"), "kWh")):
        assert K.kwh_yksikosta(arvo, y) is None


def test_energia_on_lukemien_erotus_vartteihin():
    t0 = VAIHDE - 4 * 3600
    rivit = aja([(t0 + i * 300, 100 + i * 0.3) for i in range(13)])   # tunti, 5 min välein, 3,6 kWh
    vartit = [r for r in rivit if r["laji"] == "vartti"]
    assert [v["t"] for v in vartit] == [t0 + i * 900 for i in range(4)]
    assert all(abs(v["kwh"] - 0.9) < 1e-9 for v in vartit)
    assert abs(sum(v["kwh"] for v in vartit) - 3.6) < 1e-9
    assert vartit[0]["la"] == 100 and vartit[-1]["ll"] == 103.6 and vartit[0]["tark"] == "mitattu"


def test_vartin_rajan_ylittava_lukemavali_jaetaan_ajan_suhteessa():
    t0 = VAIHDE - 3600
    rivit = aja([(t0 + 600, 10.0), (t0 + 1200, 11.2)])   # 10 min väli, 5 min kummallakin vartilla
    v = [r for r in rivit if r["laji"] == "vartti"]
    assert [x["t"] for x in v] == [t0, t0 + 900] and abs(v[0]["kwh"] - 0.6) < 1e-9 and abs(v[1]["kwh"] - 0.6) < 1e-9
    assert v[0]["tark"] == "jaettu" and abs(v[0]["kwh"] + v[1]["kwh"] - 1.2) < 1e-9


def test_kuun_vaihteen_yli_jatkuva_lataus_jakautuu_kuukausille():
    rivit = aja([(VAIHDE - 1800 + i * 300, 50 + i * 0.5) for i in range(13)])   # 23.30–00.30, 6 kWh
    joulu = [r for r in rivit if K.kuukausi(r["t"]) == "2026-12"]
    tammi = [r for r in rivit if K.kuukausi(r["t"]) == "2027-01"]
    assert len(joulu) == 2 and len(tammi) == 2
    assert abs(sum(r["kwh"] for r in joulu) - 3.0) < 1e-9 and abs(sum(r["kwh"] for r in tammi) - 3.0) < 1e-9


def test_pitka_lukemavali_on_aukko_eika_arvausta():
    t0 = VAIHDE - 6 * 3600
    rivit = aja([(t0, 200.0), (t0 + 300, 200.3), (t0 + 300 + 2 * 3600, 214.7), (t0 + 600 + 2 * 3600, 215.0)])
    aukot = [r for r in rivit if r["laji"] == "aukko"]
    assert len(aukot) == 1 and abs(aukot[0]["kwh"] - 14.4) < 1e-9 and aukot[0]["t2"] - aukot[0]["t"] == 7200
    assert abs(sum(r["kwh"] for r in rivit if r["laji"] == "vartti") - 0.6) < 1e-9   # aukon energia ei ole varteissa
    k = K.kokoa(rivit)
    assert K.puuttuvat_tunnit(k) == 3   # aukko koskee kolmea kellotuntia


def test_nollaus_ja_hyppy_eivat_ole_energiaa():
    t0 = VAIHDE - 3600
    rivit = aja([(t0, 5927.0), (t0 + 300, 0.0), (t0 + 600, 5927.4), (t0 + 900, 5927.7)])
    assert [r["laji"] for r in rivit if r["laji"] != "vartti"] == ["nollaus", "nollaus"]
    assert abs(sum(r["kwh"] for r in rivit if r["laji"] == "vartti") - 0.3) < 1e-9   # vain 5927,4 → 5927,7


def test_seisova_mittari_ei_tee_riveja_ja_sama_lukema_kahdesti_ei_tuplaa():
    t0 = VAIHDE - 3600
    assert aja([(t0 + i * 300, 77.0) for i in range(12)]) == []
    rivit = aja([(t0, 1.0), (t0 + 300, 1.5), (t0 + 300, 1.5), (t0 + 200, 1.2), (t0 + 600, 2.0)])
    assert abs(sum(r["kwh"] for r in rivit) - 1.0) < 1e-9


def test_hinta_jaadytetaan_ja_paiva_ja_yo_siirto():
    yo, paiva = VAIHDE - 3600, VAIHDE + 12 * 3600   # klo 23 ja klo 12 Suomen aikaa
    hinnat = {yo: 3.12, paiva: 11.30}
    h = K.hinta_vartille(yo, hinnat, SOPIMUS, 1)
    assert h == {"porssi": 3.12, "marg": 0.45, "siirto": 2.60, "vero": 2.83, "alv": 25.5, "vyohyke": "yo", "lahde": "aula", "kirjattu": 1}
    assert K.hinta_vartille(paiva, hinnat, SOPIMUS, 1)["siirto"] == 4.20
    assert K.hinta_vartille(paiva, hinnat, {**SOPIMUS, "siirto_yo": None}, 1)["vyohyke"] == "yleis"
    assert K.hinta_vartille(yo + 900, hinnat, SOPIMUS, 1) is None          # vartilta puuttuu pörssihinta: ei arvata
    assert K.hinta_vartille(yo, hinnat, {**SOPIMUS, "vero": None}, 1) is None   # sopimuksen osa puuttuu: ei nollaa
    kiintea = K.hinta_vartille(yo + 900, {}, {**SOPIMUS, "moodi": "kiintea", "kiintea": 8.9}, 1)
    assert kiintea["porssi"] == 8.9 and kiintea["lahde"] == "kiintea"
    # jäädytys: ensimmäinen hinta jää, myöhempi hinta-tietue ja sopimuksen muutos eivät muuta varttia
    v = {"laji": "vartti", "t": yo, "m": "laturi", "kwh": 2.0, "la": 1, "ll": 3, "tark": "mitattu", "h": None}
    k = K.kokoa([v, {"laji": "hinta", "t": yo, "m": "laturi", "h": h}, {"laji": "hinta", "t": yo, "m": "laturi", "h": {**h, "porssi": 99.0}}])
    assert k["vartit"][0]["h"]["porssi"] == 3.12
    e = K.eurot(k["vartit"][0])
    assert e == {"porssi": 0.0624, "marg": 0.009, "siirto": 0.052, "vero": 0.0566, "yht": 0.18}
    assert K.eurot(v) is None


def test_tunnin_hinta_on_varttien_keskiarvo_tai_puuttuu():
    t = VAIHDE - 7200
    hinnat = {t + i * 900: p for i, p in enumerate((4.0, 6.0, 8.0, 10.0))}
    assert K.hinta_vartille(t, hinnat, SOPIMUS, 1, tunti=True)["porssi"] == 7.0
    assert K.hinta_vartille(t + 900, hinnat, {**SOPIMUS, "laskutus": "tunti"}, 1)["porssi"] == 7.0
    del hinnat[t + 2700]
    assert K.hinta_vartille(t, hinnat, SOPIMUS, 1, tunti=True) is None


def _kuu(lisa=()):
    t0 = VAIHDE - 5 * 3600
    rivit = aja([(t0 + i * 300, 10 + i * 0.25) for i in range(25)], "koti")          # 2 h, 6 kWh
    rivit += aja([(t0 + i * 300, 500 + i * 0.1) for i in range(13)], "mokki")         # 1 h, 1,2 kWh
    hinnat = {t0 + i * 900: 5.0 + i for i in range(8)}
    rivit += [{"laji": "hinta", "t": r["t"], "m": r["m"], "h": K.hinta_vartille(r["t"], hinnat, SOPIMUS, 5)} for r in list(rivit) if r["laji"] == "vartti"]
    return rivit + list(lisa), t0


def test_kuun_vastaus_summat_ja_tila():
    rivit, t0 = _kuu()
    v = K.kuun_vastaus(rivit, "2026-12", VAIHDE - 60, nimet={"koti": "Sähköauton energia", "mokki": "Laturi"})
    assert v["tila"] == "kesken" and v["kwh"] == 7.2 and v["puuttuu_tunteja"] == 0 and v["mittarit"] == ["koti", "mokki"]
    assert len(v["vartit"]) == 12 and all(x["eur"] is not None for x in v["vartit"])
    assert abs(sum(x["eur"]["yht"] for x in v["vartit"]) - sum(x["eur"]["porssi"] + x["eur"]["marg"] + x["eur"]["siirto"] + x["eur"]["vero"] for x in v["vartit"])) < 1e-9
    assert K.kuun_vastaus(rivit, "2026-12", VAIHDE + 60)["tila"] == "valmis"
    assert K.kuun_vastaus(rivit, "2027-01", VAIHDE + 60)["vartit"] == []


def test_pois_valitusta_mittarista_ei_palauteta_mitaan():
    rivit, t0 = _kuu([{"laji": "aukko", "t": VAIHDE - 7200, "t2": VAIHDE - 3600, "m": "mokki", "kwh": 4.0, "la": 1, "ll": 5},
                      {"laji": "korjaus", "t": VAIHDE - 5 * 3600, "m": "mokki", "kentta": "ajoneuvo", "ennen": None, "jalkeen": "a1", "syy": "käyttäjä", "aika": 1}])
    v = K.kuun_vastaus(rivit, "2026-12", VAIHDE + 60, mittarit=["koti"], nimet={"koti": "Sähköauton energia", "mokki": "Mökin laturi"})
    assert v["mittarit"] == ["koti"] and v["kwh"] == 6.0 and v["aukot"] == [] and v["korjaukset"] == [] and v["puuttuu_tunteja"] == 0
    assert "mokki" not in repr(v) and "Mökin" not in repr(v)
    kaikki = K.kuun_vastaus(rivit, "2026-12", VAIHDE + 60)
    assert kaikki["kwh"] == 7.2 and kaikki["puuttuu_kwh"] == 4.0 and kaikki["tila"] == "alustava" and kaikki["tarkiste"] != v["tarkiste"]


def test_lukitus_alustava_taydentyy_ja_muutos_on_uusi_versio():
    rivit, t0 = _kuu()
    ilman = [r for r in rivit if not (r["laji"] == "hinta" and r["m"] == "mokki")]   # mökin hinnat eivät ole vielä tulleet
    assert K.lukitse(K.kokoa(ilman), "2026-12", VAIHDE - 60, False) is None           # kuu kesken
    assert K.lukitse(K.kokoa(ilman), "2026-12", VAIHDE + 60, True) is None            # alustava: tunteja puuttuu
    a = K.kuun_vastaus(ilman, "2026-12", VAIHDE + 60)
    assert a["tila"] == "alustava" and a["puuttuu_tunteja"] == 1 and a["lukittu"] is False
    l1 = K.lukitse(K.kokoa(rivit), "2026-12", VAIHDE + 3600, True)                    # hinnat tulivat: lukitaan itsestään
    assert l1["versio"] == 1 and l1["puuttuu_tunteja"] == 0
    lukittu = rivit + [l1]
    v1 = K.kuun_vastaus(lukittu, "2026-12", VAIHDE + 7200)
    assert v1["lukittu"] is True and v1["versio"] == 1 and v1["tarkiste"] == l1["tarkiste"]
    assert K.lukitse(K.kokoa(lukittu), "2026-12", VAIHDE + 7200, True) is None        # ei muutosta: ei uutta versiota
    muutettu = lukittu + [{"laji": "korjaus", "t": t0, "m": "koti", "kentta": "ajoneuvo", "ennen": None, "jalkeen": "a2", "syy": "käyttäjä valitsi auton", "aika": VAIHDE + 8000}]
    v2 = K.kuun_vastaus(muutettu, "2026-12", VAIHDE + 9000)
    assert v2["lukittu"] is False and v2["tarkiste"] != l1["tarkiste"]                # tarkiste paljastaa muutoksen
    l2 = K.lukitse(K.kokoa(muutettu), "2026-12", VAIHDE + 9000, True)
    assert l2["versio"] == 2 and l2["tarkiste"] == v2["tarkiste"]
    assert len(K.kokoa(muutettu)["korjaukset"]) == 1 and K.kokoa(muutettu)["vartit"][0]["ajoneuvo"] == "a2"


def test_sama_vartti_kahdesti_ei_tuplaa_ja_uudelleenkaynnistys():
    t0 = VAIHDE - 3600
    rivit = aja([(t0 + i * 300, 10 + i * 0.3) for i in range(7)])
    assert abs(sum(v["kwh"] for v in K.kokoa(rivit + rivit)["vartit"]) - 1.8) < 1e-9
    toinen = [{**r, "kwh": r["kwh"] * 2} for r in rivit]   # sama vartti uudelleen eri luvulla: ensimmäinen jää, ei ylikirjoiteta
    assert abs(sum(v["kwh"] for v in K.kokoa(rivit + toinen)["vartit"]) - 1.8) < 1e-9
    # uudelleenkäynnistys kesken vartin: kertymän tila tallennetaan ja ladataan, energia ei katoa eikä tuplaannu
    viime, ker, ulos = None, K.Kertyma(), []
    lukemat = [(t0 + i * 300, 10 + i * 0.3) for i in range(7)]
    for n, (t, l) in enumerate(lukemat):
        if n == 2:
            ker = K.Kertyma(dict(ker.tila)); viime = dict(viime)
        viime, tiet = K.lukemasta(viime, t, l, "laturi")
        for r in tiet:
            ulos += ker.lisaa(r)
    ulos += ker.valmiit({"laturi": t0 + 3600})
    assert abs(sum(v["kwh"] for v in ulos) - 1.8) < 1e-9 and len(ulos) == 2


def test_katkos_kuun_vaihteessa_nakyy_aukkona_ei_kummallakaan_kuulla_arvattuna():
    # HA poissa 23.20–00.40: energia tiedetään (8 kWh), mutta ei sitä, kummalle kuulle se kuuluu
    rivit = aja([(VAIHDE - 2700, 100.0), (VAIHDE - 2400, 100.5), (VAIHDE + 2400, 108.5), (VAIHDE + 2700, 109.0)])
    joulu, tammi = K.kuun_vastaus(rivit, "2026-12", VAIHDE + 5000), K.kuun_vastaus(rivit, "2027-01", VAIHDE + 5000)
    assert joulu["kwh"] == 0.5 and tammi["kwh"] == 0.5
    assert joulu["puuttuu_kwh"] == 8.0 and joulu["tila"] == "alustava" and joulu["puuttuu_tunteja"] == 2


def test_palautus_tuntitilastoista_joulukuu():
    a, _ = K.kuun_rajat("2026-12")
    pisteet = [{"t": a - 3600, "muutos": 9.0}, {"t": a, "muutos": 3.7}, {"t": a + 3600, "muutos": 0.0}, {"t": a + 7200, "muutos": None},
               {"t": a + 10800, "muutos": -5.0}, {"t": a + 14400, "muutos": 3.65}, {"t": VAIHDE, "muutos": 2.0}]
    r = K.tunneista(pisteet, "koti", "2026-12")
    v = [x for x in r if x["laji"] == "vartti"]
    assert [x["kwh"] for x in v] == [3.7, 3.65] and all(x["tark"] == "tunti" for x in v)     # marraskuun ja tammikuun tunnit eivät tule mukaan
    assert [x["laji"] for x in r].count("nollaus") == 2                                        # puuttuva ja negatiivinen: ei energiaa
    hinnat = {a + i * 900: 4.0 for i in range(4)}
    assert K.hinta_vartille(a, hinnat, SOPIMUS, 1, tunti=True)["porssi"] == 4.0
