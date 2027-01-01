"""🚗 Auton latauksen suunnitelman asetukset kotona (Niko 1.1.2027 klo 12.56): oletus halvat yötunnit ja 80 %, viikon näkymä käyttäjän valinta, pienin aamuvaraus
ehdotus 50 %, alaraja päivän ajo + 10 kWh. 🔴 Ei ohjaa laturia."""
import pathlib
import random
import sys
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

KANSIO = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra"
sys.path.insert(0, str(KANSIO))
import alylataus_asetus as S  # noqa: E402

sys.path.remove(str(KANSIO))
H, V = 3600, 900
HKI = ZoneInfo("Europe/Helsinki")
T = datetime(2026, 12, 15, 14, 30, tzinfo=HKI).timestamp()      # ti klo 14.30, hinnat keskiviikon loppuun
T0 = datetime(2026, 12, 15, tzinfo=HKI).timestamp()


def hinnat(tunteja=48, fn=lambda h: 2.0 if h % 24 in (2, 3, 4) else 12.0):
    return {int(T0 + i * V): fn(i // 4) for i in range(tunteja * 4) if T0 + i * V >= T - V}


def ennuste(snt=0.5, alku=48, loppu=168):
    return {int(T0 + h * H): snt if h % 24 in (1, 2, 3, 4) else 15.0 for h in range(alku, loppu)}


def auto(**x):
    return S.puhdista({"tunnus": "auto1", "akku_kwh": 75, "teho_kw": 11, **x})


def test_oletus_on_halvat_yotunnit_ja_80_prosenttia():
    a = auto()
    assert (a["nakyma"], a["tavoite_pros"], a["pienin_aamu_pros"], a["valmis_klo"]) == ("yo", 80, 50, "07:00")
    s = S.suunnitelma(a, 50, hinnat(), ennuste(), T)
    assert s["pakko_kwh"] == 22.5 and s["lisa_kwh"] == 0 and s["kaytetty_nakyma"] == "yo"          # 80 % aamuksi, mikään ei odota arviota
    assert all(datetime.fromtimestamp(t, HKI).hour in (2, 3, 4) for t in s["suunnitelma"]["sitova"]) and not s["suunnitelma"]["alustava"]
    assert datetime.fromtimestamp(s["valmis"], HKI).strftime("%d %H:%M") == "16 07:00"


def test_viikon_nakyma_pakollinen_aamuksi_ja_taydennys_odottaa():
    s = S.suunnitelma(auto(nakyma="viikko", ajo_kwh_pv=7.2), 30, hinnat(fn=lambda h: 8.0 if h % 24 in (2, 3, 4) else 12.0), ennuste(), T)
    assert s["kaytetty_nakyma"] == "viikko" and s["pakko_kwh"] == 15 and s["lisa_kwh"] == 22.5 and s["aamuraja_pros"] == 50   # 50 % = 37,5 kWh aamuksi
    assert sum(s["suunnitelma"]["sitova"].values()) / 4 * 0.9 == pytest.approx(15, abs=0.1)          # pakollinen julkaistuilla hinnoilla
    assert s["suunnitelma"]["alustava"] and all(x["ennuste"] is True for x in s["suunnitelma"]["alustava"])


@pytest.mark.parametrize("ajo, pros, raja, nostettu", [(7.2, 50, 37.5, False), (7.2, 10, 17.2, True), (40, 50, 50, True), (90, 50, 60, True), (0, 0, 10, True)])
def test_alaraja_on_paivan_ajo_ja_kymmenen(ajo, pros, raja, nostettu):
    """🔴 Käyttäjän valinta ei voi jättää autoa alle päivän ajon + 10 kWh. Raja ei ylitä tavoitetta (80 % = 60 kWh)."""
    assert S.aamuraja(auto(nakyma="viikko", ajo_kwh_pv=ajo, pienin_aamu_pros=pros)) == (pytest.approx(raja), nostettu)


def test_ilman_ajotietoa_viikkoa_ei_kayteta():
    s = S.suunnitelma(auto(nakyma="viikko"), 50, hinnat(), ennuste(), T)
    assert s["nakyma"] == "viikko" and s["kaytetty_nakyma"] == "yo" and s["huomio"] == "ajo_tuntematon" and s["pakko_kwh"] == 22.5 and s["lisa_kwh"] == 0


@pytest.mark.parametrize("v", [None, True, -1, 101, "50"])
def test_varausta_ei_arvata(v):
    s = S.suunnitelma(auto(), v, hinnat(), {}, T)
    assert s["suunnitelma"] is None and s["syy"] == "varaus_tuntematon"


def test_taynna_ei_tarvetta():
    for n in ("yo", "viikko"):
        s = S.suunnitelma(auto(nakyma=n, ajo_kwh_pv=7), 85, hinnat(), ennuste(), T)
        assert s["syy"] == "ei_tarvetta" and not s["suunnitelma"]["sitova"]


def test_ei_koskaan_komentoa():
    """🔴 Tulos on näkymä: ei «lataa nyt» -tietoa, ja lippu sanoo sen. Kumpikaan tiedosto ei kutsu palveluja eikä laturin moottoria."""
    for v in (5, 50, 90):
        s = S.suunnitelma(auto(valmis_klo="15:00"), v, {}, {}, T)
        assert s["kytketty_laturiin"] is False and "lataa_nyt" not in s["suunnitelma"] and "lataa_nyt" not in s
    for n in ("alylataus_asetus.py", "alylataus_koti_ha.py", "alylataus_koti.py"):
        koodi = (KANSIO / n).read_text()
        assert not any(x in koodi for x in ("async_call", "services.", "klevra_lataus\"", " LATAUS_AVAIN", "async_track"))


@pytest.mark.parametrize("x, syy", [({"tunnus": "A!"}, "tunnus_ei_kelpaa"), ({"nakyma": "kuukausi"}, "nakyma_ei_kelpaa"), ({"akku_kwh": None}, "akku_kwh_ei_kelpaa"), ({"tavoite_pros": 101}, "tavoite_pros_ei_kelpaa"),
                                    ({"pienin_aamu_pros": True}, "pienin_aamu_pros_ei_kelpaa"), ({"valmis_klo": "25:00"}, "valmis_klo_ei_kelpaa"), ({"soc_anturi": "light.x"}, "soc_anturi_ei_kelpaa"), ({"ajo_kwh_pv": -1}, "ajo_kwh_pv_ei_kelpaa")])
def test_kelvoton_hylataan(x, syy):
    with pytest.raises(S.AsetusVirhe, match=syy):
        auto(**x)


def test_asetus_sailyy_osittaisessa_muutoksessa_ja_levylla():
    o = S.Asetukset()
    o.aseta({"tunnus": "a", "akku_kwh": 75, "nakyma": "viikko", "ajo_kwh_pv": 8, "varaus_pros": 40, "varaus_aika": T}, T)
    o.aseta({"tunnus": "a", "pienin_aamu_pros": 60}, T)
    o2 = S.Asetukset(o.talteen())
    assert o2.a["a"]["nakyma"] == "viikko" and o2.a["a"]["pienin_aamu_pros"] == 60 and o2.varaus_nyt("a", None, T + 60) == 40
    with pytest.raises(S.AsetusVirhe):
        o2.aseta({"tunnus": "a", "nakyma": "x"}, T)
    assert o2.a["a"]["nakyma"] == "viikko"                         # kelvoton ei muuta mitään
    o2.aseta({"tunnus": "a", "poista": True}, T)
    assert not o2.a and not o2.varaus
    assert S.Asetukset({"autot": [{"tunnus": "a"}, 5], "varaus": 3}).a == {}


def test_varaus_anturista_tai_tuoreesta_pilvitiedosta():
    o = S.Asetukset()
    o.aseta({"tunnus": "a", "akku_kwh": 75, "varaus_pros": 40, "varaus_aika": T}, T)
    assert o.varaus_nyt("a", None, T + 23 * H) == 40 and o.varaus_nyt("a", None, T + 25 * H) is None
    o.aseta({"tunnus": "a", "soc_anturi": "sensor.soc"}, T)
    assert o.varaus_nyt("a", 61.0, T) == 61 and o.varaus_nyt("a", None, T) is None   # 🔴 anturi poissa: vanhaa pilvilukua ei käytetä sen sijaan


def test_satunnaiset_autot_ehtivat_aamuksi():
    """🔴 3 000 autoa: julkaistuilla hinnoilla ajoon tarvittava on sitovassa suunnitelmassa ennen määräaikaa, oli ennuste mitä tahansa."""
    s = random.Random(1)
    for _ in range(3000):
        a = auto(akku_kwh=s.choice([40, 60, 75, 100]), teho_kw=s.choice([3.0, 3.7, 11]), nakyma=s.choice(["yo", "viikko"]), ajo_kwh_pv=s.uniform(0, 40), pienin_aamu_pros=s.choice([0, 20, 50, 70]))
        v = s.uniform(5, 95)
        p = S.suunnitelma(a, v, hinnat(fn=lambda h, s=s: s.uniform(-2, 25)), {t: s.uniform(-5, 20) for t in ennuste()}, T)
        sis = sum(kw / 4 * 0.9 for t, kw in p["suunnitelma"]["sitova"].items() if t < p["valmis"])
        assert sis + p["suunnitelma"]["puuttuu_kwh"] >= p["pakko_kwh"] - 0.1
        raja = S.aamuraja(a)[0] if p["kaytetty_nakyma"] == "viikko" else a["akku_kwh"] * 0.8
        assert a["akku_kwh"] * v / 100 + sis + p["suunnitelma"]["puuttuu_kwh"] >= raja - 0.1


def test_kesaaika():
    nyt = datetime(2027, 3, 27, 20, 0, tzinfo=HKI).timestamp()
    assert S.maaraaika("07:00", nyt) - nyt == 10 * H                # yöllä on tunti vähemmän
