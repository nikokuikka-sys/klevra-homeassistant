"""💶 Päivärahaehdotus (paivaraha.py): tuntirajat, matkavuorokaudet, puolitus, vuoden määrät, epävarma aika ja etäisyys. Ilman Home Assistantia."""
import importlib.util
import pathlib

KANSIO = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra"
spec = importlib.util.spec_from_file_location("klevra_paivaraha_t", KANSIO / "paivaraha.py")
P = importlib.util.module_from_spec(spec)
spec.loader.exec_module(P)

H, MIN = 3600, 60
T26 = 1_797_310_200   # ti 15.12.2026 klo 6.50 Suomen aikaa
T27 = 1_799_297_400   # to 7.1.2027 klo 6.50 Suomen aikaa


def test_maarat_vain_luetuilta_vuosilta():
    assert P.MAARAT == {2026: {"osa": 25.0, "koko": 54.0}, 2027: {"osa": 25.0, "koko": 55.0}}   # päätökset VH/6575/00.01.00/2025 ja VH/5639/00.01.00/2026, 12 §


def test_tuntirajat_ovat_aitoja_ylityksia():
    assert P.lajit(6 * H) == [] and P.lajit(6 * H + 1) == ["osa"]              # «yli 6 tuntia»
    assert P.lajit(10 * H) == ["osa"] and P.lajit(10 * H + 1) == ["koko"]      # «yli 10 tuntia»
    assert P.lajit(0) == [] and P.lajit(-5) == []


def test_matkavuorokaudet_ja_ylimeneva_osa():
    assert P.lajit(24 * H) == ["koko"] and P.lajit(24 * H + 2 * H - 1) == ["koko"]
    assert P.lajit(24 * H + 2 * H) == ["koko", "osa"]                          # «vähintään 2 tunnilla»
    assert P.lajit(24 * H + 6 * H) == ["koko", "osa"] and P.lajit(24 * H + 6 * H + 1) == ["koko", "koko"]   # «yli 6 tunnilla»
    assert P.lajit(73 * H) == ["koko"] * 3                                     # ohjeen esimerkki 56: ma 8.00 – to 9.00
    assert P.lajit(83 * H) == ["koko"] * 4                                     # ohjeen esimerkki 57: ma 8.00 – to 19.00


def test_mallikuvan_matka_kokopaivaraha_vuoden_2026_maaralla():
    e = P.ehdotus(T26, T26 + 10 * H + 40 * MIN, 112.5)                         # 6.50–17.30, lenkki 225 km
    assert e["tila"] == "ehdotus" and e["eur"] == 54.0 and e["paivat"] == [{"alku": T26, "laji": "koko", "eur": 54.0, "puolitettu": False}]
    assert P.ehdotus(T27, T27 + 10 * H + 40 * MIN, 112.5)["eur"] == 55.0       # sama matka tammikuussa 2027


def test_ilmaiset_ateriat_puolittavat():
    osa = lambda ateriat: P.ehdotus(T26, T26 + 7 * H + 10 * MIN, 48.2, ateriat=ateriat)
    assert osa(0)["eur"] == 25.0 and osa(1)["eur"] == 12.5 and osa(1)["paivat"][0]["puolitettu"] is True
    koko = lambda ateriat: P.ehdotus(T26, T26 + 11 * H, 100, ateriat=ateriat)
    assert koko(1)["eur"] == 54.0 and koko(2)["eur"] == 27.0                   # kokopäiväraha puolittuu vasta kahdesta ateriasta
    monta = P.ehdotus(T26, T26 + 34 * H, 200, ateriat=[2, 0])                  # kaksi matkavuorokautta, ateriat päivittäin
    assert [p["eur"] for p in monta["paivat"]] == [27.0, 54.0] and monta["eur"] == 81.0


def test_rajan_lahella_oleva_matka_ei_ole_ehdotus():
    e = P.ehdotus(T26, T26 + 6 * H + 10 * MIN, 31.0)                           # 6 h 10 min ± 20 min
    assert e["tila"] == "tarkista_aika" and e["eur"] is None and e["paivat"] == []
    assert P.ehdotus(T26, T26 + 6 * H + 10 * MIN, 31.0, virhe_s=0)["tila"] == "ehdotus"       # käyttäjän antama aika: ei virhettä
    assert P.ehdotus(T26, T26 + 10 * H + 15 * MIN, 31.0)["tila"] == "tarkista_aika"           # osa vai koko: ei arvata
    assert P.ehdotus(T26, T26 + 10 * H + 40 * MIN, 31.0)["tila"] == "ehdotus"
    assert P.ehdotus(T26, T26 + 5 * H, 31.0) == {"kesto_s": 5 * H, "paivat": [], "eur": 0.0, "tila": "ei", "syy": "alle_6_h"}


def test_etaisyys_matkamittarista():
    assert P.etaisyys(15.0) == "ei" and P.etaisyys(15.1) == "tarkista" and P.etaisyys(30.0) == "tarkista" and P.etaisyys(30.1) == "ok"
    assert P.ehdotus(T26, T26 + 8 * H + 20 * MIN, 13.0) == {"kesto_s": 8 * H + 20 * MIN, "paivat": [], "eur": 0.0, "tila": "ei", "syy": "alle_15_km"}
    vali = P.ehdotus(T26, T26 + 8 * H + 20 * MIN, 20.0)
    assert vali["tila"] == "tarkista_etaisyys" and vali["eur"] is None          # 15–30 km: käyttäjä vahvistaa
    assert P.ehdotus(T26, T26 + 8 * H + 20 * MIN, 20.0, etaisyys_vahvistettu=True)["eur"] == 25.0
    assert P.ehdotus(T26, T26 + 8 * H + 20 * MIN, 20.0, etaisyys_vahvistettu=False)["tila"] == "ei"
    assert P.ehdotus(T26, T26 + 8 * H + 20 * MIN, 13.0, etaisyys_vahvistettu=True)["tila"] == "ei"   # alle 15 km ei muutu vahvistuksella


def test_vuosi_ilman_luettua_paatosta_ei_saa_euroja_ja_vuodenvaihde_kummankin_vuoden_maaralla():
    t28 = T27 + 365 * 86400
    e = P.ehdotus(t28, t28 + 11 * H, 100)
    assert e["tila"] == "ehdotus" and e["eur"] is None and e["paivat"][0]["laji"] == "koko" and e["paivat"][0]["eur"] is None
    uusivuosi = 1_798_754_400                                                  # 1.1.2027 klo 00.00
    e = P.ehdotus(uusivuosi - 20 * H, uusivuosi + 16 * H, 300)                 # 36 h: kaksi matkavuorokautta, toinen alkaa vuonna 2027
    assert [p["eur"] for p in e["paivat"]] == [54.0, 55.0] and e["eur"] == 109.0


def _ajo(i, t0, t1, km, lahto, maaranpaa, tyyppi=None):
    return {"id": f"a{i}", "t0": T26 + t0 * MIN, "t1": T26 + t1 * MIN, "km": km, "lahto": lahto, "maaranpaa": maaranpaa, "tyyppi": tyyppi}


def test_matkat_kotoa_kotiin_ja_tyopaikka():
    ajot = [_ajo(1, 0, 110, 112.4, "home", None), _ajo(2, 500, 640, 112.6, None, "home"),           # koti → kohde → koti
            _ajo(3, 1500, 1520, 14.0, "home", "Toimisto"), _ajo(4, 2000, 2020, 14.0, "Toimisto", "home"),   # koti ↔ varsinainen työpaikka
            _ajo(5, 3000, 3020, 14.0, "home", "Toimisto"), _ajo(6, 3100, 3160, 60.0, "Toimisto", None), _ajo(7, 3500, 3570, 66.0, None, "home")]
    m = P.matkat(ajot, "home", "Toimisto")
    assert [(x["ajot"], x["km"], x["ylaraja_km"]) for x in m] == [(["a1", "a2"], 225.0, 112.5), (["a6", "a7"], 126.0, 126.0)]
    assert m[0]["t0"] == T26 and m[0]["t1"] == T26 + 640 * MIN and m[1]["lahto"] == "Toimisto" and m[1]["paluu"] == "home"   # työpaikalta lähtenyt matka alkaa työpaikalta
    ilman = P.matkat(ajot, "home")                                               # ilman merkittyä työpaikkaa: vain kotoa kotiin
    assert [x["ajot"] for x in ilman] == [["a1", "a2"], ["a3", "a4"], ["a5", "a6", "a7"]]


def test_matkat_oma_ajo_katkaisee_ja_palaamaton_ei_ole_ehdokas():
    ajot = [_ajo(1, 0, 60, 50.0, "home", None, "tyo"), _ajo(2, 300, 360, 50.0, None, None, "oma"),   # väliajo merkitty omaksi: paikkoja ei ole
            _ajo(9, 400, 460, 10.0, None, "home"),                                                    # ketju katkesi omaan ajoon: tämä ei tee ehdokasta
            _ajo(3, 1500, 1560, 40.0, "home", None), _ajo(4, 1700, 1760, 40.0, None, "home"),
            _ajo(5, 3000, 3060, 40.0, "home", None)]                                                  # ei vielä palannut
    assert [x["ajot"] for x in P.matkat(ajot, "home")] == [["a3", "a4"]]
    assert P.matkat(ajot, None) == []                                            # ilman tallennettua kotia ei ehdokkaita


def _lenkki(t0, h, km=120.0, koti="home", kohde="Honkala", tunnus="a1"):
    return [{"id": tunnus, "t0": t0, "t1": t0 + H, "km": km / 2, "lahto": koti, "maaranpaa": kohde, "tyyppi": None},
            {"id": tunnus + "b", "t0": t0 + h * H - H, "t1": t0 + h * H, "km": km / 2, "lahto": kohde, "maaranpaa": koti, "tyyppi": None}]


def test_vastaus_tietue_ei_tyomatkaan_ei_tallenna_kohdetta():
    ei = P.vastaus_tietue("a1", T26, False, kohde="Asiakas", ateriat=[2], etaisyys=True)
    assert ei == {"laji": "paivaraha", "matka": "a1", "tyomatka": False, "aika": T26}
    on = P.vastaus_tietue("a1", T26, True, kohde="  Asiakas \n Oy ", ateriat=2)
    assert on["kohde"] == "Asiakas Oy" and on["ateriat"] == [2] and on["etaisyys"] is None
    for huono in (dict(tyomatka="kyllä"), dict(tyomatka=True, ateriat=[3]), dict(tyomatka=True, ateriat=[True]), dict(tyomatka=True, ateriat=[0] * 32), dict(tyomatka=True, etaisyys="ok")):
        try:
            P.vastaus_tietue("a1", T26, **huono)
        except ValueError:
            continue
        raise AssertionError(huono)


def test_kuun_paivarahat_summa_vain_vahvistetuista_ja_vastaus_muuttaa_ehdotusta():
    ajot = _lenkki(T26, 11) + _lenkki(T26 + 48 * H, 11, tunnus="b1") + _lenkki(T26 + 96 * H, 11, km=50.0, tunnus="c1")
    ilman = P.kuun_paivarahat(ajot, {}, "home")
    assert [m["id"] for m in ilman["matkat"]] == ["a1", "b1", "c1"] and ilman["yhteensa_eur"] == 0.0           # ehdotus ei ole vielä summa: käyttäjä ei ole vahvistanut
    assert ilman["matkat"][0]["ehdotus"]["eur"] == 54.0 and ilman["matkat"][0]["vastaus"] is None
    assert ilman["matkat"][2]["ehdotus"]["tila"] == "tarkista_etaisyys" and ilman["paikat"] == ["Honkala"]     # koti ei ole työpaikkaehdokas
    v = {"a1": P.vastaus_tietue("a1", T26, True, kohde="Asiakas", ateriat=[2]), "b1": P.vastaus_tietue("b1", T26, False),
         "c1": P.vastaus_tietue("c1", T26, True, etaisyys=True)}
    kanssa = P.kuun_paivarahat(ajot, v, "home")
    assert kanssa["matkat"][0]["ehdotus"]["eur"] == 27.0 and kanssa["matkat"][0]["vastaus"]["kohde"] == "Asiakas"   # kaksi ilmaista ateriaa puolittaa
    assert kanssa["matkat"][1]["ehdotus"] == {"tila": "ei", "syy": "ei_tyomatka", "paivat": [], "eur": 0.0, "kesto_s": 11 * H}
    assert kanssa["matkat"][2]["ehdotus"]["tila"] == "ehdotus" and kanssa["yhteensa_eur"] == 27.0 + 54.0
    assert P.kuun_paivarahat(ajot, {"c1": P.vastaus_tietue("c1", T26, True, etaisyys=False)}, "home")["matkat"][2]["ehdotus"]["syy"] == "alle_15_km"
    assert [m["id"] for m in P.kuun_paivarahat(ajot, {}, "home", "Honkala")["matkat"]] == []                   # kodin ja varsinaisen työpaikan väli ei ole työmatka
