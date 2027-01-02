"""Noston huippusääntö (nostohuippu.py), itseisarvolaskennan todistus ja simulaatio. Ilman Home Assistantia.

Sabotaasit (kumpikin suunta kokeiltu 2.1.2027):
  · `huippu_a = muu_a` kuormanhallinta.py:ssä → test_liesi_ei_nosta_jakson_valissa ja test_simulaatio_jaksottainen_kuorma_ei_ylita_sulaketta punaisiksi
  · oman noston hyvitys pois (`hyvita = False`) → test_oma_nosto_ei_jata_virtaa_vajaaksi punaiseksi
  · `unohda` pois laturin lukeman noustessa → test_latauksen_alku_ei_jata_virtaa_vajaaksi punaiseksi
  · `m["lepo"] = True` pois paluusta → test_kuorma_hallinta.py test_myohainen_raportti_ei_pysayta_paluuta punaiseksi
  · negatiivinen vaihevirta takaisin viaksi (`any(x[0] < 0 for x in mitt)` ilman ehtoa `len(mitt) != 3`) → test_itseisarvo_* punaisiksi;
    `abs` pois mittarin lukemasta → test_kuorma_hallinta.py test_suuri_vienti_kuormittaa_sulaketta punaiseksi
  · oman noston hyvitys pois → myös test_tasainen_kuorma_ei_sahaa_hitaillakaan_lukemilla punaiseksi (rajalla, laturi 30 s)
  · IKKUNA_S 180 → 170 → test_yhteinen_aineisto punaiseksi (aineisto on laskettu 180 s:lla)
"""
import functools
import hashlib
import importlib.util
import itertools
import json
import math
import pathlib
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import kuorma_simu  # noqa: E402

K = kuorma_simu.lataa(nimi="klevra_huippu")
NH = sys.modules["klevra_huippu.nostohuippu"]
AINEISTO = pathlib.Path(__file__).parent / "aineisto" / "nostohuippu-aineisto.json"
# 🔴 Sama tiiviste palvelimen testissä (laskuhelposti test/nostohuippu.mjs). Muutos tähän = muutos molempiin repoihin.
AINEISTO_SHA256 = "0319d5fed1baa20395b3a4d591e5dcee6c4ca5bde48d6f91e4c34f14dc21c3bc"
T = 1_765_000_000


def test_yhteinen_aineisto():
    raaka = AINEISTO.read_bytes()
    assert hashlib.sha256(raaka).hexdigest() == AINEISTO_SHA256
    d = json.loads(raaka)
    assert d["vakiot"] == {"IKKUNA_S": NH.IKKUNA_S, "LOHKO_S": NH.LOHKO_S, "KATTAVUUS_S": NH.KATTAVUUS_S, "ASETTUU_S": NH.ASETTUU_S}
    n = 0
    for tapaus in d["tapaukset"]:
        h = None
        for a in tapaus["askeleet"]:
            t = d["alku_s"] + a["t"]
            if a["tee"] == "kirjaa":
                h = NH.kirjaa(h, t, a["arvot"])
            elif a["tee"] == "unohda":
                h = NH.unohda(h, t)
            if "muisti" in a:
                assert h == a["muisti"], (tapaus["nimi"], a["t"])
            assert NH.huippu(h, t) == a["huippu"] and NH.kattaa(h, t) is a["kattaa"], (tapaus["nimi"], a["t"])
            n += 1
    assert n > 200


def _r(**yli):
    return {"paasulake_a": 25.0, "marginaali_a": 2.0, "jannite_v": 230.0, "min_a": 6.0, "max_a": 16.0, "nosto_askel_a": 2.0,
            "laturin_vaiheet": [1, 2, 3], "muisti": {}, **yli}


def _aja(r, talo, kesto, virta=6.0, vali=2, alku=0):
    """Laturi seuraa virtarajaa heti ja raportoi oikein. `talo(t)` = muu kuorma vaiheittain. Palauttaa [(t, virta, syy)]."""
    n, ulos = len(r["laturin_vaiheet"]), []
    for t in range(alku, alku + kesto, vali):
        muu = talo(t)
        mitt = [(muu[i] + (virta if i + 1 in r["laturin_vaiheet"] else 0.0), 1.0) for i in range(3)]
        p = K.laske(r, {"mittari": mitt, "laturi": [(virta * 230 * n, 1.0)], "laturi_laji": "teho"}, True, virta, None, T + t)
        if p["virta"] is not None:
            virta = p["virta"]
        ulos.append((t, virta, p["syy"]))
    return ulos


def test_liesi_ei_nosta_jakson_valissa():
    """Levy 30 s päällä ja 30 s pois, L1 2 ↔ 15 A. Ennen virta nousi joka välissä 6 → 10 A ja L1 kävi 25 A:ssa; nyt se pysyy 8 A:ssa."""
    sarja = _aja(_r(), lambda t: [2 + 13 * (t % 60 < 30), 3, 3], 900)
    assert all(v <= 8 for t, v, _ in sarja if t >= 60), max(v for _, v, _ in sarja)
    assert all(2 + 13 * (t % 60 < 30) + v <= 23 for t, v, _ in sarja)
    assert "nousu_odottaa" in {s for _, _, s in sarja}


def test_nosto_alkaa_kun_huippu_poistuu_ikkunasta():
    sarja = _aja(_r(), lambda t: [15 if t < 100 else 2, 3, 3], 400)
    assert all(v == 8 for t, v, _ in sarja if 70 <= t < 100 + NH.IKKUNA_S)
    eka = next(t for t, v, _ in sarja if v > 8)
    assert 100 + NH.IKKUNA_S <= eka <= 100 + NH.IKKUNA_S + NH.LOHKO_S + 12, eka       # ikkuna + lohkon pyöristys + nostoviive
    assert sarja[-1][1] == 16


def test_lasku_on_yha_valiton():
    r = _r()
    _aja(r, lambda t: [2, 3, 3], 200)
    p = K.laske(r, {"mittari": [(2 + 13 + 16, 1.0), (19, 1.0), (19, 1.0)], "laturi": [(16 * 690, 1.0)], "laturi_laji": "teho"}, True, 16.0, None, T + 201)
    assert p["virta"] == 8 and p["syy"] == "lasku"


def test_ei_nostoa_ennen_minuutin_historiaa():
    sarja = _aja(_r(), lambda t: [2, 3, 3], 120)
    assert all(v == 6 for t, v, _ in sarja if t < NH.KATTAVUUS_S) and sarja[-1][1] == 16


def test_oma_nosto_ei_jata_virtaa_vajaaksi():
    """Laturin oma tehoraportti tulee 6 s myöhässä: nostettu virta näkyy sen ajan talon kuormana. Ilman unohdusta jokainen nosto jättäisi huippuun
    askelen verran ylimääräistä koko ikkunan ajaksi, ja 16 A saavutettaisiin vasta yli kymmenen minuutin päästä."""
    r, virta, raportti, jono = _r(), 6.0, 6.0, []
    for t in range(0, 300, 2):
        jono.append((t + 6, virta))
        while jono and jono[0][0] <= t:
            raportti = jono.pop(0)[1]
        p = K.laske(r, {"mittari": [(10 + virta, 1.0)] * 3, "laturi": [(raportti * 690, 1.0)], "laturi_laji": "teho"}, True, virta, None, T + t)
        if p["virta"] is not None:
            virta = p["virta"]
        if t == 200:
            assert virta == 13, virta          # 23 − 10 = 13 A
    assert virta == 13


def test_latauksen_alku_ei_jata_virtaa_vajaaksi():
    """Auto alkaa ladata itse (laturi oli levossa): 6 A näkyy päämittarissa 8 s ennen laturin omaa raporttia. Ne näytteet unohdetaan, kun raportti tulee;
    muuten huipussa olisi 6 A liikaa kolmen minuutin ajan ja virta jäisi 7 A:iin, vaikka 13 A mahtuu."""
    r, virta, ulos = _r(), 6.0, {}
    for t in range(0, 400, 2):
        lataa = t >= 200
        raportti = (virta * 690, 1.0) if t >= 208 else (0.0, 900.0)            # Zigbee-laturi: vanha nolla, kunnes lataus alkaa
        p = K.laske(r, {"mittari": [(10 + (virta if lataa else 0), 1.0)] * 3, "laturi": [raportti], "laturi_laji": "teho"}, True, virta, None, T + t)
        if p["virta"] is not None:
            virta = p["virta"]
        ulos[t] = virta
    assert ulos[206] == 6 and ulos[300] == 13, (ulos[206], ulos[300])


def test_paluu_vasta_kun_huippu_sallii():
    """Kiuas 13 A päällä 150 s ja pois 90 s, talossa 8 A: päällä ei mahdu edes 6 A. Ennen lataus palasi joka tauolla ja pysähtyi taas; nyt se odottaa."""
    r, kp, virta, kytkennat = _r(), True, 6.0, 0
    for t in range(0, 1800, 2):
        muu = 8 + 13 * (t % 240 < 150)
        oma = virta if kp else 0.0
        p = K.laske(r, {"mittari": [(muu + oma, 1.0)] * 3, "laturi": [(oma * 690, 1.0)], "laturi_laji": "teho"}, kp, virta, None, T + t)
        virta = p["virta"] if p["virta"] is not None else virta
        if p["kytke"] is not None and p["kytke"] != kp:
            kp, kytkennat = p["kytke"], kytkennat + 1
    assert kytkennat == 1 and not kp


# ── Itseisarvolaskennan todistus (palvelimen este `mittari_etumerkki` poistuu tämän varassa) ─────────────────────────────

@functools.lru_cache(maxsize=None)
def _tasapaino(talo, vaiheet, auton_vaiheet=None):
    """Aja säätöä, kunnes virta ei enää muutu. `talo` = muun kuorman ETUMERKILLINEN virta vaiheittain (miinus = syöttö verkkoon). Laturi raportoi tehonsa
    oikein ja mittari näyttää etumerkillisen summan. Palauttaa (virta, kytkin päällä, suurin sulakkeen läpi kulkenut virta laturin ollessa päällä)."""
    auto = auton_vaiheet or vaiheet
    r, kp, virta, pahin = _r(laturin_vaiheet=list(vaiheet)), True, 6.0, 0.0
    for t in range(0, 900, 2):
        oma = [virta if kp and i + 1 in auto else 0.0 for i in range(3)]
        verkko = [talo[i] + oma[i] for i in range(3)]
        if kp:
            pahin = max(pahin, max(abs(verkko[i]) for i in range(3) if i + 1 in auto))
        p = K.laske(r, {"mittari": [(x, 1.0) for x in verkko], "laturi": [(sum(oma) * 230, 1.0)], "laturi_laji": "teho"}, kp, virta, None, T + t)
        virta = p["virta"] if p["virta"] is not None else virta
        kp = p["kytke"] if p["kytke"] is not None else kp
        assert p["syy"] != "mittari_ei_vastaa"           # negatiivinen vaihevirta ei ole vika
    return virta, kp, pahin


ARVOT = (-20, -12, -1, 0, 3, 9, 16)


@pytest.mark.parametrize("vaiheet", [(1, 2, 3), (1,), (2,), (3,)])
def test_itseisarvo_ei_ylita_rajaa_millaan_etumerkeilla(vaiheet):
    """Kaikki yhdistelmät: aurinko syöttää jokaisella vaiheella, akkukoti (yksi vaihe syöttää, toinen ottaa), pelkkä kulutus. Kolmivaiheinen ja yksivaiheinen
    laturi jokaisella vaiheella. Laturin vaiheella sulakkeen läpi kulkeva virta ei ylitä rajaa 23 A, paitsi jos talo yksin ylittää sen."""
    for talo in itertools.product(ARVOT, repeat=3):
        virta, kp, pahin = _tasapaino(talo, vaiheet)
        oma_raja = max(23.0, max(abs(talo[i - 1]) for i in vaiheet))
        assert pahin <= oma_raja + 1e-9, (talo, vaiheet, virta, pahin)


@pytest.mark.parametrize("vaiheet", [(1, 2, 3), (1,), (3,)])
def test_itseisarvo_ei_jata_virtaa_kayttamatta(vaiheet):
    """Sama toiseen suuntaan: tasapainossa laturi saa täsmälleen sen virran, jonka raskain oma vaihe sallii, kun talo ottaa verkosta. Syötön aikana arvio
    saa olla varovainen, mutta laturi ei jää tauolle eikä alle sen, mitä kulutuksena laskettu syöttö sallisi."""
    for talo in itertools.product(ARVOT, repeat=3):
        virta, kp, _ = _tasapaino(talo, vaiheet)
        omat = [talo[i - 1] for i in vaiheet]
        tila = 23 - max(max(omat), 0)
        if min(omat) >= 0:
            assert (kp, virta) == ((True, float(min(16, math.floor(tila)))) if tila >= 6 else (False, virta)), (talo, vaiheet, virta, kp)
        elif tila >= 7 and max(abs(x) for x in omat) <= 16:
            assert kp and virta == min(16, math.floor(tila)), (talo, vaiheet, virta, kp)     # syöttävä vaihe ei rajoita, kun laturi kattaa syötön


def test_itseisarvo_akkukoti_vaihe_syottaa_toinen_ottaa():
    """Akku purkaa tasan kolmelle vaiheelle, kuorma on L2:lla: L1 −12, L2 +20, L3 −5. Kolmivaiheista laturia rajaa L2 (ei mahdu), yksivaiheinen L1:llä saa täyden."""
    assert _tasapaino((-12, 20, -5), (1, 2, 3))[1] is False
    assert _tasapaino((-12, 20, -5), (1,))[:2] == (16.0, True)
    assert _tasapaino((-12, 20, -5), (2,))[1] is False
    assert _tasapaino((-12, 14, -5), (2,))[:2] == (9.0, True)


def test_itseisarvo_yksivaiheinen_auto_kolmivaiheisessa_laturissa():
    """Laturin teho jaetaan kolmelle vaiheelle, vaikka auto ottaa vain L1:ltä. Arvio on varovainen L1:llä; syöttö muilla vaiheilla ei nosta virtaa yli rajan."""
    for talo in itertools.product((-12, -3, 0, 5, 12), repeat=3):
        virta, kp, pahin = _tasapaino(talo, (1, 2, 3), auton_vaiheet=(1,))
        assert pahin <= max(23.0, abs(talo[0])) + 1e-9, (talo, virta, pahin)


# ── Simulaatio: ennen ja jälkeen (luvut raportissa ja kuormanhallinta.py:n ylätekstissä) ─────────────────────────────────

def test_simulaatio_jaksottainen_kuorma_ei_ylita_sulaketta():
    for nimi in ("liesi_30s", "kiuas"):
        x = kuorma_simu.aja(K, nimi)
        assert x["yli_s"] == 0 and x["huippu_a"] <= 23.0 and x["komentoja"] <= 6, (nimi, x)
    x = kuorma_simu.aja(K, "kiuas_harva")
    assert x["yli_s"] <= 4 and x["komentoja"] <= 8, x          # vain ensimmäinen jakso, jota ei vielä tunneta


def test_simulaatio_lataus_ei_jaa_hitaaksi():
    """Ladattu energia prosentteina parhaasta mahdollisesta. Rajat ovat mitatut arvot miinus prosenttiyksikkö: sääntö ei saa huonontua huomaamatta."""
    rajat = {"tasainen": 97.4, "liesi_30s": 65.3, "kiuas": 64.6, "lampopumppu": 93.1, "piikki": 95.1, "akku_lataa": 89.8, "akku_purkaa": 97.4}
    for nimi, raja in rajat.items():
        x = kuorma_simu.aja(K, nimi)
        assert x["energia_pros"] >= raja, (nimi, x)


@pytest.mark.parametrize("mittari", [1, 5, 10])
@pytest.mark.parametrize("laturi", [5, 15, 30])
def test_tasainen_kuorma_ei_sahaa_hitaillakaan_lukemilla(mittari, laturi):
    """Perustapaukset: päämittari raportoi 1, 5 tai 10 s välein (Home Assistantin homewizard-integraatio: 5 s) ja laturi 5, 15 tai 30 s välein.
    Tasaisella kuormalla tunnissa on vain alun nostot, sulake ei ylity ja lataus on lähes täysi. Ennen 2.1.2027 rajan tuntumassa 30 s välein
    raportoiva laturi sai 397 komentoa tunnissa (86,6 % energiasta)."""
    for nimi in ("tasainen", "rajalla"):
        x = kuorma_simu.aja(K, nimi, laturin_viive=laturi, mittari=mittari)
        assert x["komentoja"] <= 8 and x["yli_s"] == 0 and x["energia_pros"] >= 96.5, (nimi, mittari, laturi, x)


def test_jaksottainen_kuorma_lahella_fysikaalista_ylarajaa():
    """Liesi ja kiuas: ohjaaja, joka ei tiedä kytkeytymishetkeä eikä ylitä rajaa, saa enintään 66,7 % ja 67,5 % ennakoivan ohjaajan energiasta
    (virta on pidettävä tulevan huipun mukaisena). Sääntö saa siitä vähintään 97 %: enempää ei ole saatavissa ylittämättä rajaa joka jaksolla."""
    for nimi, raja in (("liesi_30s", 66.7), ("kiuas", 67.5)):
        y = kuorma_simu.ylarajat(nimi)
        assert y["kausaalinen"] == raja, (nimi, y)
        for mittari, laturi in ((1, 5), (5, 15), (10, 30)):
            x = kuorma_simu.aja(K, nimi, laturin_viive=laturi, mittari=mittari)
            assert x["yli_s"] == 0 and x["energia_pros"] >= 0.93 * y["kausaalinen"], (nimi, mittari, laturi, x, y)
        assert kuorma_simu.aja(K, nimi)["energia_pros"] >= 0.97 * y["kausaalinen"]

