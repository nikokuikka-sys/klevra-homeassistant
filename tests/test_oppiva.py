"""Oppiva kylpyhuoneen puhallin (1.23.0). Ilman Home Assistantia: simuloidut päivät minuutin välein."""
import importlib.util
import pathlib
from datetime import datetime

import pytest

POLKU = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra" / "oppiva.py"
spec = importlib.util.spec_from_file_location("oppiva", POLKU)
O = importlib.util.module_from_spec(spec)
spec.loader.exec_module(O)

ALKU = 1_765_000_000 - (1_765_000_000 % 86400)   # vuorokauden alku (UTC)


def aja(o, alku, minuutit, kosteus, lampo=None):
    """Syötä minuutin välein; palauttaa [(minuutti, toimi)]."""
    toimet = []
    for m in range(minuutit):
        k = kosteus(m) if callable(kosteus) else kosteus
        lp = lampo(m) if callable(lampo) else lampo
        t = o.havainto(alku + m * 60, k, lp)
        if t:
            toimet.append((m, t))
    return toimet


def opetettu(h=50.0, tunteja=6):
    o = O.Oppiva()
    assert aja(o, ALKU, tunteja * 60, h) == []
    return o, ALKU + tunteja * 3600


def test_perustaso_opitaan_ja_alustava_alussa():
    o = O.Oppiva()
    aja(o, ALKU, 60, 48.0)
    p, alustava = o.perustaso(ALKU + 3600)
    assert p == 48.0 and alustava is True
    o, nyt = opetettu(50.0, 4)
    p, alustava = o.perustaso(nyt)
    assert p == 50.0 and alustava is False


def test_suihku_akillinen_nousu_paalle_ja_pois_kun_tasaantuu_lahtotasolle():
    o, nyt = opetettu(50.0)

    def k(m):
        if m < 3: return 50 + m * 3          # 50 → 56 kolmessa minuutissa
        if m < 15: return min(85, 56 + (m - 3) * 4)
        if m < 60: return max(51, 85 - (m - 15) * 1.2)
        return 51.0
    toimet = aja(o, nyt, 120, k)
    assert toimet[0][1] == "paalle" and toimet[0][0] <= 3
    assert [t for _, t in toimet] == ["paalle", "pois"]
    pois_min = toimet[1][0]
    # 1.49.0 (#197): pois heti, kun kosteus on perustason + marginaalin (50 + 3) alla — minuutilla 42 —, ei odoteta
    # tasaantumista eikä kuivata lähtötason alle (Varttivahdin tapa).
    assert 41 <= pois_min <= 43
    e = o.tapahtumat[-1]
    assert e["laji"] == "suihku" and e["syy"] == "akillinen_nousu" and e["lopetus"] == "kuiva" and e["huippu"] == 85


def test_sammuu_heti_alle_rajan_ei_odota_tasaantumista():
    """1.49.0 (#197 «huutaa liian pitkään … yrittää liian kuivaksi»): pois heti, kun kosteus ≤ perustaso + marginaali."""
    o, nyt = opetettu(50.0)
    toimet = aja(o, nyt, 40, lambda m: 50 + min(m, 4) * 3 if m < 5 else max(52.5, 62 - (m - 5) * 2))
    alle = next(m for m in range(5, 40) if (62 - (m - 5) * 2) <= 53)
    assert toimet[0][1] == "paalle"
    pois = [m for m, t in toimet if t == "pois"]
    assert pois and alle <= pois[0] <= alle + 1


def test_yli_perustason_ja_maksimiaika_ja_tauko():
    o, nyt = opetettu(50.0)
    # Kosteus nousee ja laskee hyvin hitaasti (ei tasannetta): käy enimmäisajan, sitten tauko.
    toimet = aja(o, nyt, 240, lambda m: 62.0 + (m % 30) * 0.2 if m < 200 else 62.0)
    lajit = [t for _, t in toimet]
    assert lajit[0] == "paalle" and o.tapahtumat[0]["lopetus"] == "maksimiajan_tauko"
    pois = [m for m, t in toimet if t == "pois"][0]
    assert 118 <= pois - toimet[0][0] <= 121
    uudelleen = [m for m, t in toimet if t == "paalle"]
    assert len(uudelleen) < 2 or uudelleen[1] - pois >= 30   # tauko pidetään


def test_tasanne_sammuttaa_eika_kaynnista_uudelleen():
    """1.45.0 (Niko 15.12.2026 «huutaa kokoajan … mitä ei saada imemällä pois»): tasainen korkea kosteus = tilan
    yleinen taso. Puhallin sammuu tasanteella eikä käynnisty samalle tasolle uudelleen."""
    o, nyt = opetettu(50.0)
    toimet = aja(o, nyt, 240, 62.0)
    lajit = [t for _, t in toimet]
    assert lajit == ["paalle", "pois"] and o.tapahtumat[-1]["lopetus"] == "ei_laske" and o.este_taso == 62.0
    assert 20 <= toimet[1][0] - toimet[0][0] <= 40


def test_hidas_nousu_ei_kaynnista_mutta_suihku_kaynnistaa():
    o, nyt = opetettu(50.0)
    toimet = aja(o, nyt, 300, lambda m: 50.0 + m * 0.05)     # +15 %-yks. viidessä tunnissa (sää, ilmanvaihto)
    assert toimet == []
    toimet2 = aja(o, nyt + 300 * 60, 10, lambda m: 65.0 + m * 2)   # suihku: nopea nousu
    assert toimet2 and toimet2[0][1] == "paalle"


def test_sauna_odottaa_ja_kuivaa_jalkeen():
    o, nyt = opetettu(50.0)
    lampo = lambda m: 22 if m < 10 else (85 if m < 70 else 40)
    kosteus = lambda m: 50 if m < 10 else (30 if m < 70 else (75 if m < 80 else max(51, 75 - (m - 80))))
    toimet = aja(o, nyt, 200, kosteus, lampo)
    assert [t for _, t in toimet][:1] == ["paalle"]
    assert toimet[0][0] >= 70                              # ei saunan aikana
    assert o.tapahtumat[-1]["laji"] == "sauna" and [t for _, t in toimet][1] == "pois"


def test_sauna_keskeyttaa_kaynnissa_olevan():
    o, nyt = opetettu(50.0)
    toimet = aja(o, nyt, 20, lambda m: 50 + m * 3, lambda m: 22 if m < 8 else 80)
    assert [t for _, t in toimet] == ["paalle", "pois"] and o.tila == "sauna"


def test_perustaso_ei_nouse_toistuvista_piikeista_ja_piikit_opitaan():
    o, nyt = opetettu(50.0, 2)
    for paiva in range(4):
        alku = ALKU + (paiva + 1) * 86400
        aja(o, alku, 24 * 60, lambda m: 50 + (3 * (m - 420) if 420 <= m < 425 else 0) + (35 if 425 <= m < 440 else 0)
            - (0 if m < 440 else 0))
    p, alustava = o.perustaso(ALKU + 5 * 86400)
    assert p == 50.0 and alustava is False
    piikit = o.piikit(ALKU + 5 * 86400)
    tunti = datetime.fromtimestamp(ALKU + 86400 + 420 * 60).astimezone().hour
    assert any(x["klo"] == f"{tunti:02d}:00" and x["paivia"] >= 3 and x["tyyppi"] == "suihku" for x in piikit)


def test_tila_sailyy_talteen():
    o, nyt = opetettu(50.0)
    aja(o, nyt, 5, lambda m: 50 + m * 3)
    o2 = O.Oppiva(o.aset, o.talteen())
    assert o2.tila == "kay" and o2.perustaso(nyt + 300) == o.perustaso(nyt + 300)


@pytest.mark.parametrize("syote", [{"nousu": 1}, {"nousu": "x"}, {"max_kaynti_min": 5, "min_kaynti_min": 10}, {"sauna_raja": 200}])
def test_kelvoton_asetus_hylataan(syote):
    with pytest.raises(O.AsetusVirhe):
        O.asetukset(syote)


def test_asetukset_oletukset_ja_tuntematon_ohitetaan():
    a = O.asetukset({"nousu": "12", "outo": 5, "yla": ""})
    assert a["nousu"] == 12.0 and "outo" not in a and a["yla"] is None


def test_kaynnin_aikaiset_lukemat_eivat_nosta_perustasoa():
    """🔴 Puhaltimen käydessä mitattu kosteus ei ole tavallinen taso: lokeroita ei kirjata käynnin aikana."""
    o, nyt = opetettu(50.0, 3)
    ennen = len(o.lokerot)
    aja(o, nyt, 60, lambda m: 50 + m * 3 if m < 10 else 80.0 - (m - 10) * 0.15)   # käy, kosteus laskee hitaasti
    assert o.tila == "kay" and len(o.lokerot) <= ennen + 1 and max(x[1] for x in o.lokerot) < 60
    assert o.perustaso(nyt + 6000)[0] == 50.0


# ── 1.38.0: profiilit (Niko 15.12.2026 «tekoäly tekee profiilin kuten Varttivahdissa») ──

def test_profiili_antaa_oletukset_kayttajan_arvo_voittaa():
    a = O.asetukset({"profiili": "autotalli"})
    assert a["profiili"] == "autotalli" and a["yla"] == 75.0 and a["nousu"] == 8.0 and a["lampo_min"] == 5.0
    b = O.asetukset({"profiili": "autotalli", "yla": 80})
    assert b["yla"] == 80.0
    c = O.asetukset({})
    assert c["profiili"] is None and c["yla"] is None and c["nousu"] == O.OLETUKSET["nousu"]   # vanhat puhaltimet ennallaan
    with pytest.raises(O.AsetusVirhe):
        O.asetukset({"profiili": "keksitty"})


def test_radon_kay_jatkuvasti_ilman_kosteutta():
    o = O.Oppiva({"profiili": "radon"})
    assert o.havainto(1000.0) == "paalle" and o.tila == "kay" and o.syy == "radon_jatkuva"
    assert o.havainto(2000.0) is None                       # ei sammuteta
    o.tila, o.tauko_asti = "tauko", 5000.0                   # asukas sammutti käsin → tauko
    assert o.havainto(3000.0) is None
    assert o.havainto(6000.0) == "paalle"


def test_jaatymisraja_estaa_ja_lopettaa():
    o = O.Oppiva({"profiili": "huippuimuri"})
    t = 1_000_000.0
    assert o.havainto(t, 50.0, lampo=2.0) is None and o.syy == "jaatymisraja"
    assert o.havainto(t + 60, 90.0, lampo=2.0) is None       # yli rajan, mutta pakkasella ei käynnistetä
    assert o.havainto(t + 120, 90.0, lampo=8.0) == "paalle"
    assert o.havainto(t + 180, 90.0, lampo=3.0) == "pois" and o.syy == "jaatymisraja"


def test_huippuimurilla_ei_saunaa_lampoanturista():
    o = O.Oppiva({"profiili": "huippuimuri"})
    assert o.havainto(1_000_000.0, 50.0, lampo=80.0) is None
    assert o.tila == "odottaa"                                # 80 °C ei ole sauna huippuimurille
    k = O.Oppiva({"profiili": "kylpyhuone"})
    k.havainto(1_000_000.0, 50.0, lampo=80.0)
    assert k.tila == "sauna"


def test_profiili_nimesta_ja_opitusta():
    assert O.profiili_nimesta("Autotallin huippuimuri") == "huippuimuri"
    assert O.profiili_nimesta("Radon imuri") == "radon"
    assert O.profiili_nimesta("Puhallin", "", "Kylpyhuone") == "kylpyhuone"
    assert O.profiili_nimesta("Puhallin") is None
    o = O.Oppiva()
    nyt = 2_000_000.0
    o.tapahtumat = [{"alku": nyt - 3600 * i, "laji": "suihku"} for i in (1, 25, 49)]
    assert o.opittu_ehdotus(nyt) == "kylpyhuone"
    assert O.Oppiva().opittu_ehdotus(nyt) is None
    assert {p["id"] for p in O.profiilit_sovellukselle()} == {"kylpyhuone", "sauna", "huippuimuri", "autotalli", "radon", "muu"}


def test_kuvauksen_asetuksissa_vain_luvut():
    """Vanha sovellus purkaa asetukset lukuina: profiili omana kenttänään (1.38.0)."""
    k = O.Oppiva({"profiili": "kylpyhuone"}).kuvaus(1_000_000.0)
    assert k["profiili"] == "kylpyhuone"
    assert all(v is None or isinstance(v, (int, float)) for v in k["asetukset"].values())


def test_kayttajan_perus_min_nostaa_tasoa_ja_rajoja():
    """1.52.0 (Niko 16.12.2026 «käyttäjä voisi … nostamaan tätä perusrajaa jotta puhallin ei huutaisi»): opittu 40 %,
    käyttäjän alaraja 55 % → perustaso 55 %, ja 50 %:n kosteus ei enää käynnistä puhallinta perustason yli."""
    o = O.Oppiva({"perus_min": 55})
    aja(o, ALKU, 6 * 60, 40.0)
    p, _ = o.perustaso(ALKU + 6 * 3600)
    assert p == 55.0
    assert o.kuvaus(ALKU + 6 * 3600)["kaynnistysraja"] == 55.0 + o.aset["nousu"]
    o2 = O.Oppiva({})
    aja(o2, ALKU, 6 * 60, 40.0)
    assert o2.perustaso(ALKU + 6 * 3600)[0] == 40.0


def test_perus_min_rajat():
    with pytest.raises(O.AsetusVirhe):
        O.asetukset({"perus_min": 99})
    assert O.asetukset({"perus_min": 60})["perus_min"] == 60.0
    assert O.asetukset({})["perus_min"] is None


# ── 🧖 #412 (Niko 16.12.2026): kylpyhuoneen lämpö ja löylyhuoneen lämpö omina antureinaan ──────────────────────────

def aja2(o, alku, minuutit, kosteus, huone, sauna):
    toimet = []
    for m in range(minuutit):
        t = o.havainto(alku + m * 60, kosteus(m) if callable(kosteus) else kosteus, huone(m), sauna(m))
        if t:
            toimet.append((m, t))
    return toimet


def test_kaksi_anturia_sauna_raja_loylyhuoneesta_ja_kuivaus_kun_sauna_jaahtyy():
    o, nyt = opetettu(50.0)
    o.sauna_anturi = True
    huone = lambda m: 23 if m < 10 else 26            # huone lämpenee vain vähän (alle 4 °C / 20 min)
    sauna = lambda m: 25 if m < 10 else (80 if m < 90 else 40)
    kosteus = lambda m: 50 if m < 90 else (75 if m < 100 else max(51, 75 - (m - 100)))
    toimet = aja2(o, nyt, 220, kosteus, huone, sauna)
    assert toimet and toimet[0][1] == "paalle" and toimet[0][0] >= 90     # odottaa saunan ajan, kuivaa vasta jälkeen
    assert o.tapahtumat[-1]["laji"] == "sauna"
    k = o.kuvaus(nyt + 220 * 60)
    assert k["sauna_lampo"] == 40 and k["lampo"] == 26 and k["kayra_sauna"] and k["kayra_sauna"][-1][1] == 40


def test_kaksi_anturia_huoneen_lampo_ei_laukaise_70_asteen_saantoa():
    """Kylpyhuoneen anturi ei koskaan ole 70 °C, mutta jos se olisi (anturi saunan oven vieressä), sääntö lukee löylyhuonetta."""
    o, nyt = opetettu(50.0)
    o.sauna_anturi = True
    aja2(o, nyt, 5, 50, lambda m: 75, lambda m: 30)
    assert o.tila != "sauna"                                 # ei «sauna_kaynnissa» huoneen anturista


def test_kaksi_anturia_huoneen_nousu_aloittaa_ja_kuuma_sauna_pitaa_odotuksessa():
    o, nyt = opetettu(50.0)
    o.sauna_anturi = True
    huone = lambda m: 22 + min(m, 20) * 0.3                # +6 °C 20 minuutissa → sauna lämpenee
    sauna = lambda m: 30 + min(m, 35)                       # löylyhuone vasta lämpenee (alle 70 °C)
    aja2(o, nyt, 25, 50, huone, sauna)
    assert o.tila == "sauna" and o.syy in ("sauna_lampo", "sauna_lampenee")
    # Huone viilenee (ovi auki), mutta löylyhuone on yhä lämmin (65 °C ≥ raja − 10) → ei kuivausta vielä.
    aja2(o, nyt + 25 * 60, 10, 50, lambda m: 24, lambda m: 65)
    assert o.tila == "sauna"
    # Löylyhuone jäähtyy → kuivaus alkaa.
    aja2(o, nyt + 35 * 60, 5, 60, lambda m: 24, lambda m: 45)
    assert o.tila == "kuivaus"


def test_ilman_loylyanturia_vanha_yhden_anturin_saanto():
    o, nyt = opetettu(50.0)
    assert o.sauna_anturi is False
    aja(o, nyt, 5, 50, lambda m: 80)
    assert o.tila == "sauna" and o.syy == "sauna_kaynnissa" and o.kuvaus(nyt)["kayra_sauna"] == []


def test_saunan_kayra_ja_lukema_sailyvat_talteen():
    o, nyt = opetettu(50.0)
    o.sauna_anturi = True
    aja2(o, nyt, 15, 50, lambda m: 23, lambda m: 60 + m)
    u = O.Oppiva(o.aset, o.talteen())
    u.sauna_anturi = True
    assert u.sauna_l == o.sauna_l and u.kayra_s == o.kayra_s and len(u.kayra) == len(o.kayra)
    assert all(len(x) == 4 for x in u.kayra)              # vanha sovellus: käyräpisteet pysyvät neljän arvon muodossa


def test_loylyhuone_lampenee_puhallin_ei_kaynnisty_kosteudesta_saunan_aikana():
    """Home 1 (#414): löylyhuone lämpenee 25 → 55 °C (alle 70 °C rajan), löylyt nostavat kylpyhuoneen kosteuden yli 70 %:n.
    Saunatila alkaa jo lämmityksessä, eikä kosteusraja käynnistä puhallinta ennen kuin sauna on jäähtynyt."""
    o, nyt = opetettu(50.0)
    o.aset["yla"] = 70.0
    o.sauna_anturi = True
    sauna = lambda m: min(55, 25 + m * 1.5)
    kosteus = lambda m: 50 if m < 30 else 80
    toimet = aja2(o, nyt, 90, kosteus, lambda m: 23, sauna)
    assert toimet == [] and o.tila == "sauna" and o.syy == "sauna_lampenee"
    # Lämpenevä (40 °C) sauna ei ole «jäähtynyt»: ei kuivausta vielä.
    assert not o._sauna_jaahtynyt(40) or o.sauna_huippu_s - 40 >= 5
    # Sauna jäähtyy huipusta → kuivaus käynnistää puhaltimen.
    toimet = aja2(o, nyt + 90 * 60, 30, 80, lambda m: 23, lambda m: 55 - m)
    assert toimet and toimet[0][1] == "paalle" and o.tila == "kuivaus"


# ── Uudelleenkäynnistys kesken saunan (Niko 25.12.2026): kuivaus ei saa kadota ─────────────────────────────────────

import json as _json


def _kesken_saunan():
    o, nyt = opetettu(50.0)
    o.sauna_anturi = True
    aja2(o, nyt, 60, 50, lambda m: 23, lambda m: 25 if m < 10 else 80)
    assert o.tila == "sauna"
    u = O.Oppiva(o.aset, _json.loads(_json.dumps(o.talteen())))
    u.sauna_anturi = True
    return u, nyt + 66 * 60          # 6 min poissa


def test_katkon_jalkeen_kuuma_sauna_odottaa_vaikka_anturi_puuttuu():
    u, t = _kesken_saunan()
    assert u.havainto(t, 80, 23, None) is None and u.tila == "sauna"       # anturi ei ole vielä ladattu
    assert u.havainto(t + 60, 80, 23, 78) is None and u.tila == "sauna"


def test_katkon_aikana_jaahtynyt_sauna_kuivataan_ja_kuivaus_paattyy():
    u, t = _kesken_saunan()
    assert u.havainto(t, 75, 23, 30) == "paalle" and u.tila == "kuivaus"
    v = O.Oppiva(u.aset, _json.loads(_json.dumps(u.talteen())))
    v.sauna_anturi = True
    assert v.havainto(u.kuivaus_asti + 60, 70, 23, 30) == "pois"            # kuivausaika täyttyi toisen katkon aikana


def test_lopeta_saunatila_kuivaa_heti_eika_palaa_saunaan_ennen_jaahtymista():
    o, nyt = opetettu(50.0)
    o.sauna_anturi = True
    aja2(o, nyt, 60, 50, lambda m: 23, lambda m: 25 if m < 10 else 80)
    t = nyt + 61 * 60
    assert o.tila == "sauna" and o.paata_sauna(t) == "paalle" and o.tila == "kuivaus" and o.kuivaus_asti == t + o.aset["kuivaus_max_min"] * 60
    assert o.havainto(t + 60, 70, 23, 85) is None and o.tila == "kuivaus"        # yhä kuuma: ei takaisin saunaan
    v = O.Oppiva(o.aset, _json.loads(_json.dumps(o.talteen())))
    assert v.sauna_ohitus == t                                                # säilyy uudelleenkäynnistyksen yli
    o.havainto(t + 30 * 60, 55, 23, 30)
    assert o.sauna_ohitus is None


def test_lopetuksen_ohitus_vanhenee_vaikka_anturi_katoaa():
    o, nyt = opetettu(50.0)
    o.sauna_anturi = True
    aja2(o, nyt, 60, 50, lambda m: 23, lambda m: 25 if m < 10 else 80)
    t = nyt + 61 * 60
    assert o.paata_sauna(t) == "paalle"
    o.havainto(t + 11 * 3600, 50, 23, None)
    assert o.sauna_ohitus == t
    o.havainto(t + 12 * 3600 + 60, 50, 23, None)
    assert o.sauna_ohitus is None


def test_lopeta_saunatila_ilman_saunaa_ei_kaynnista_puhallinta():
    o, nyt = opetettu(50.0)
    assert o.paata_sauna(nyt) is None and o.tila == "odottaa"
