"""🧖 Milloin sauna on lämmin (saunaoppi.py): alku, arvio, väärät tapaukset, lauseet ja takautuva oppi. Ilman Home Assistantia."""
import importlib.util
import pathlib
import random

import pytest

POLKU = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra" / "saunaoppi.py"
spec = importlib.util.spec_from_file_location("saunaoppi_testi", POLKU)
O = importlib.util.module_from_spec(spec)
spec.loader.exec_module(O)
T0 = 1_798_000_000
ASET = {"paalla": True, "tavoite": 70}


def lampo(m, kesto=30.0, alku=20.0, tavoite=70.0):
    """Lämpenee tavoitteeseen `kesto` minuutissa, sitten ylläpito 80 °C."""
    return min(80.0, alku + (tavoite - alku) * (max(0.0, m) / kesto) ** 1.2)


def kerta(kesto=30.0, alku=20.0, ulko=None, t=T0, huippu=80, ehja=True):
    kayra = [[alku, 0.0]] + [[c, round(60 * kesto * ((c - alku) / (70 - alku)) ** (1 / 1.2), 1)] for c in range(int(alku) + 1, huippu + 1)]
    return {"alku": t, "kayra": kayra, "huippu": float(huippu), "ulko": ulko, "ehja": ehja}


KERRAT = [kerta(29, t=T0 - 9 * 86400), kerta(30, t=T0 - 7 * 86400), kerta(31, t=T0 - 5 * 86400), kerta(30.5, t=T0 - 2 * 86400)]


def aja(s, f, minuutit, vali=60, alku=T0, tikki=15, askel=0.1):
    """Mittari `vali` s välein ja ajastin `tikki` s välein, kuten kodissa. → [(minuutti, vaihe)]"""
    ulos = []
    for x in range(0, int(minuutit * 60) + 1, tikki):
        e = s.havainto(alku + x, round(f(x / 60) / askel) * askel) if x % vali == 0 else s.tikki(alku + x)
        ulos += [(x / 60, v) for v in e]
    return ulos


def test_koko_lammitys_neljan_kerran_jalkeen():
    s = O.Sauna(ASET, KERRAT)
    e = aja(s, lambda m: lampo(m - 10), 60)
    v = [x for _, x in e]
    assert v == ["alku", "viisi", "yksi", "lammin"]
    assert 10 < e[0][0] < 16 and abs(e[1][0] - 35) < 1 and abs(e[2][0] - 39) < 0.6 and 40 <= e[3][0] <= 41


def test_ilman_kolmea_kertaa_ei_aikaa():
    for n in (0, 1, 2):
        s = O.Sauna(ASET, KERRAT[:n])
        assert [x for _, x in aja(s, lampo, 12)] == ["alku"]
        assert O.lause("alku", s, T0 + 12 * 60) == ("Sauna lämpenee.", ["sauna_lampenee"]), n
        assert [x for _, x in aja(s, lambda m: lampo(m + 12), 25, alku=T0 + 12 * 60)] == ["lammin"]
    # keskeytynyt ja lyhyeksi jäänyt eivät täytä kolmea
    s = O.Sauna(ASET, KERRAT[:2] + [kerta(30, ehja=False), kerta(30, huippu=60)])
    aja(s, lampo, 12)
    assert s.arvio(T0 + 720) is None and O.yleensa(s.kerrat, 70) is None


def test_lammin_vain_mitattuna():
    s = O.Sauna(ASET, KERRAT)
    e = aja(s, lambda m: min(69.4, lampo(m)), 60)
    assert "lammin" not in [x for _, x in e] and s.tila == "pysahtyi"


def test_alku_vasta_viiden_asteen_noususta():
    s = O.Sauna(ASET)
    assert aja(s, lambda m: 20 + 4.8 * min(1, m / 20), 60) == [] and s.tila == "lepo"
    s = O.Sauna(ASET)
    assert aja(s, lambda m: 20 + 3 * (int(m / 4) % 2), 120) == [], "heiluva lämpö ei ole lämpenemistä"


def test_hyppy_ja_roska_eivat_kelpaa():
    s = O.Sauna(ASET, KERRAT)
    assert aja(s, lambda m: 95 if m == 5 else 20, 10) == [] and s.tila == "lepo"
    for x in ("unavailable", None, float("nan"), "", 999):
        assert s.havainto(T0 + 5000, x) == []


def test_ovi_auki_ei_katkaise_eika_toista():
    s = O.Sauna(ASET, KERRAT)
    f = lambda m: lampo(m if m < 26 else m - 2) - (6 if 26 <= m < 28 else 0)
    e = aja(s, f, 45)
    v = [x for _, x in e]
    assert v.count("viisi") == 1 and v.count("alku") == 1 and v[-1] == "lammin" and s.ehja


def test_ovi_auki_arvio_odottaa():
    s = O.Sauna(ASET, KERRAT)
    aja(s, lampo, 20)
    assert s.arvio(T0 + 1200) is not None
    s.havainto(T0 + 1260, lampo(20) - 5)
    assert s.arvio(T0 + 1260) is None


def test_keskeytyi():
    s = O.Sauna(ASET, KERRAT)
    e = aja(s, lambda m: lampo(min(m, 18)), 40)
    assert [x for _, x in e] == ["alku"] and s.tila == "pysahtyi" and s.arvio(T0 + 2400) is None
    # jäähtyy: kerta listaan, mutta ei opita
    aja(s, lambda m: 45 - m, 25, alku=T0 + 2460)
    assert s.tila == "lepo" and len(s.kerrat) == 5 and s.kerrat[-1]["ehja"] is False and O.rivi(s.kerrat[-1], 70)["syy"] == "keskeytyi"
    assert len(O.opitut(s.kerrat, 70)) == 4


def test_kiuas_pysahtyi_ilman_uusia_lukemia():
    """Mittari lähettää vain muutokset: ajastin huomaa, ettei lämpö nouse, eikä laske aikaa loppuun."""
    s = O.Sauna(ASET, KERRAT)
    aja(s, lampo, 25)
    ulos = []
    for x in range(15, 12 * 60, 15):
        s.elossa(T0 + 1500 + x)
        ulos += s.tikki(T0 + 1500 + x)
    assert "yksi" not in ulos and s.tila == "pysahtyi"


def test_mittari_vaikenee():
    s = O.Sauna(ASET, KERRAT)
    aja(s, lampo, 20)
    assert not s.jumissa(T0 + 1200 + 290) and s.jumissa(T0 + 1200 + 301)
    assert s.arvio(T0 + 1200 + 301) is None and s.tikki(T0 + 1200 + 301) == []


def test_jalkilampo_ja_oven_sulkeminen_eivat_aloita_uutta():
    s = O.Sauna(ASET, KERRAT)
    aja(s, lampo, 60)
    n = len(s.kerrat)
    f = lambda m: 80 - m if m < 20 else (54 + min(7, m - 20) if m < 30 else 61 - (m - 30) * 0.5)
    assert aja(s, f, 80, alku=T0 + 3660) == [] and len(s.kerrat) == n + 1 and s.tila == "lepo"
    # samana iltana uudelleen: iso nousu kelpaa
    e = aja(s, lambda m: 36 + m * 1.5, 25, alku=T0 + 3660 + 81 * 60)
    assert "alku" in [x for _, x in e] and "lammin" in [x for _, x in e]


def test_opittu_kerta_talteen_ja_lampimasta_aloitettu_ei_muuta_yleensa():
    s = O.Sauna(ASET, KERRAT)
    aja(s, lampo, 45)
    aja(s, lambda m: 80 - m, 15, alku=T0 + 46 * 60)
    k = s.kerrat[-1]
    assert k["ehja"] and abs(O.kesto(k, 70) - 1800) < 30 and O.kesto(k, 95) is None
    assert O.yleensa(KERRAT + [kerta(10, alku=45)], 70) == O.yleensa(KERRAT, 70)
    assert O.yleensa([kerta(10, alku=45)] * 5, 70) is None


def test_harva_mittari():
    s = O.Sauna(ASET, KERRAT)
    e = [x for _, x in aja(s, lampo, 45, vali=300)]
    assert "yksi" not in e and "viisi" in e and e[-1] == "lammin" and s.sallittu("yksi") is False and s.sallittu("viisi") is True
    s = O.Sauna(ASET, KERRAT)
    e = [x for _, x in aja(s, lampo, 55, vali=600)]
    assert "yksi" not in e and "viisi" not in e and e[-1] == "lammin"


def test_epavarma_arvio_ei_kuulu():
    s = O.Sauna(ASET, [kerta(20), kerta(45), kerta(80)])
    e = [x for _, x in aja(s, lambda m: lampo(m, 45), 60)]
    assert O.virhe(s.kerrat, 30, 70) > O.VIRHE_MAX_S and "viisi" not in e or s.arvio(T0) is None
    s2 = O.Sauna(ASET, [kerta(20), kerta(45), kerta(80)])
    aja(s2, lambda m: lampo(m, 45), 10)
    assert s2.arvio(T0 + 600) is None and O.lause("alku", s2, T0 + 600)[1][0] == "sauna_lampenee" and len([a for a in O.lause("alku", s2, T0 + 600)[1] if "arvio" in a]) == 0


def test_hidas_kiuas_korjaa_arviota():
    s = O.Sauna(ASET, KERRAT)
    aja(s, lambda m: lampo(m, 39), 25)
    a = s.arvio(T0 + 1500)["jaljella_s"] / 60
    assert abs(a - 14) < 1.5, a


def test_alkulampo_mukana():
    s = O.Sauna(ASET, KERRAT)
    aja(s, lambda m: lampo(m, 35, alku=10), 8)
    assert s.arvio(T0 + 480)["jaljella_s"] > 24 * 60


def test_ulkolampo_vasta_kahdeksan_kerran_jalkeen_ja_vain_jos_auttaa():
    p = [kerta(30 - u / 2, ulko=u) for u in (-20, -15, -10, -5, 0, 5, 10, 15)]
    assert O._ulkokerroin(p[:7], 70, -20) == 1.0 and O._ulkokerroin(p, 70, -20) > 1.15 and O._ulkokerroin(p, 70, None) == 1.0
    r = random.Random(4)
    assert O._ulkokerroin([kerta(30 + r.uniform(-3, 3), ulko=r.uniform(-20, 15)) for _ in range(8)], 70, -20) == 1.0


@pytest.mark.parametrize("s,m", [(60 * 7, None), (60 * 8, 10), (60 * 12.4, 10), (60 * 12.6, 15), (60 * 29, 30), (60 * 60, 60), (60 * 63, 61)])
def test_pyoristys(s, m):
    assert O.pyorista5(s) == m


def test_lauseet_ja_leikkeet():
    s = O.Sauna(ASET, KERRAT)
    aja(s, lampo, 6)
    teksti, avaimet = O.lause("alku", s, T0 + 360)
    assert teksti == "Sauna lämpenee. Se on lämmin noin kahdenkymmenenviiden minuutin kuluttua. Sauna lämpenee yleensä noin kolmessakymmenessä minuutissa."
    assert avaimet == ["sauna_lampenee", "sauna_arvio_25", "sauna_yleensa_30"]
    # kodin oma automaatio puhuu: Klevra ei toista sen lauseita, mutta kertoo ajan
    assert O.lause("alku", s, T0 + 360, True)[1] == ["sauna_arvio_25", "sauna_yleensa_30"] and O.lause("lammin", s, T0, True) is None
    assert O.lause("lammin", s, T0) == ("Sauna on lämmin.", ["sauna_lammin"])
    assert O.lause("alku", s, T0 + 360, kieli="sv") == ("Bastun värms upp. Den är varm om cirka 25 minuter. Bastun är oftast varm på cirka 30 minuter.", avaimet)
    assert O.lause("lammin", s, T0, kieli="de")[0] == "Sauna on lämmin."
    s.a["kuulutukset"] = {k: False for k in O.OLETUS["kuulutukset"]}
    assert all(O.lause(v, s, T0 + 360) is None for v in ("alku", "viisi", "yksi", "lammin"))
    s.a["kuulutukset"] = {"alku": False, "yleensa": True}
    assert O.lause("alku", s, T0 + 360)[1] == ["sauna_yleensa_30"]


def test_kesken_jatkuu_uudelleenkaynnistyksen_yli_eika_toista():
    import json

    s = O.Sauna(ASET, KERRAT)
    a = aja(s, lampo, 27)
    s2 = O.Sauna(ASET, KERRAT, json.loads(json.dumps(s.kesken())))
    b = aja(s2, lambda m: lampo(m + 27), 15, alku=T0 + 27 * 60)
    assert [x for _, x in a + b] == ["alku", "viisi", "yksi", "lammin"] and s2.ehja


def test_aukko_historiassa_ei_opeta():
    s = O.Sauna(ASET, KERRAT)
    aja(s, lampo, 15)
    s.havainto(T0 + 50 * 60, 56)
    assert s.ehja is False


def test_takautuva_oppi_sama_kuin_suora():
    rivit = []
    for n in range(3):
        a = T0 + n * 2 * 86400
        rivit += [(a - 3600, "18.0"), (a - 600, "unavailable")] + [(a + m * 60, str(round(lampo(m, 28 + n), 1))) for m in range(0, 60)]
        rivit += [(a + (60 + m) * 60, str(80 - m)) for m in range(0, 61, 2)]
    k = O.kerrat_historiasta(rivit, ASET, ulko=lambda t: -4.0)
    assert len(k) == 3 and all(x["ehja"] and x["ulko"] == -4.0 for x in k)
    assert [round(O.kesto(x, 70) / 60) for x in k] == [28, 29, 30] and abs(O.yleensa(k, 70) - 29 * 60) < 40
    # sama kerta omana ja haettuna vain kerran
    assert len(O.yhdista([{**k[0], "alku": k[0]["alku"] + 120}], k)) == 3 and len(O.yhdista([], [kerta(t=T0 + i * 86400) for i in range(40)])) == O.KERTOJA_MAX


def test_asetukset():
    f = O.kelpo_asetukset
    assert f({"paalla": True, "anturi": "sensor.a", "tavoite": 75, "puhuja": "koti", "kuulutukset": {"yksi": False}}) == {
        "paalla": True, "anturi": "sensor.a", "tavoite": 75, "puhuja": "koti", "kuulutukset": {"yksi": False}}
    for huono in ({"paalla": 1}, {"anturi": "light.x"}, {"tavoite": 49}, {"tavoite": 91}, {"tavoite": True}, {"puhuja": "x"}, {"kuulutukset": {"outo": True}}, {"kuulutukset": {}}, None):
        assert f(huono) == {}, huono


def test_tavoite_kesken_ja_ehdotus():
    s = O.Sauna(ASET, KERRAT)
    aja(s, lampo, 32)
    s.aseta_tavoite(78)
    assert s.tila == "lampenee" and [x for _, x in aja(s, lambda m: lampo(m + 32), 10, alku=T0 + 32 * 60)][-1] == "lammin"
    assert O.ehdota_tavoitetta([kerta(huippu=66), kerta(huippu=67)], 70) == 65 and O.ehdota_tavoitetta([kerta(huippu=66), kerta(huippu=72)], 70) is None
    assert O.ehdota_tavoitetta([kerta(huippu=40)] * 2, 70) is None


def test_kaistale_on_nopein_ja_hitain():
    k = O.kaistale(KERRAT, 70)
    assert k[-1] == [70.0, 1740, 1860] and O.kaistale(KERRAT[:2], 70) == []


def test_ei_ohjaa_kiuasta():
    """🔴 Klevra vain lukee mittaria. Ainoa palvelukutsu on automaation kytkentä omistajan luvalla."""
    import re

    k = POLKU.parent
    for n in ("saunaoppi.py", "saunaoppi_ha.py"):
        src = (k / n).read_text()
        kutsut = re.findall(r"async_call\(\s*([^,]+),\s*([^,]+),", src)
        assert set(kutsut) <= {('"automation"', '"turn_off"'), ('"automation"', '"turn_on"')} and src.count("async_call(") == len(kutsut), n
        assert not re.search(r"(climate|switch|water_heater|input_boolean|script|homeassistant)[\"'].{0,30}turn_|set_temperature|set_hvac", src), n


def test_historiasta_jo_opittu_kerta_ei_tule_kahdesti():
    s = O.Sauna(ASET, KERRAT + [kerta(30, t=T0 + 60)])
    aja(s, lampo, 45)
    aja(s, lambda m: 80 - m, 15, alku=T0 + 46 * 60)
    assert s.tila == "lepo" and len(s.kerrat) == len(KERRAT) + 1


def test_lauseet_ovat_samat_kuin_aanitteissa():
    """🔴 Puhe ja äänite sanovat saman viidellä kielellä, ja jokaisella leikkeellä on teksti."""
    import json
    from pathlib import Path

    luettelo = json.loads((Path(__file__).parents[1] / "klevra_kaiuttimet/aanet/kuulutukset.json").read_text("utf-8"))["kuulutukset"]
    assert set(O.LAUSEET) == {a for a in luettelo if a.startswith("sauna_") and a != "sauna_sammui"} and len(O.LAUSEET) == 27
    for avain, x in O.LAUSEET.items():
        assert x == {k: luettelo[avain]["tekstit"][k]["teksti"] for k in O.KIELET}, avain
    assert not any(c.isdigit() for x in O.LAUSEET.values() for c in x["fi"]), "suomen luvut taipuvat: sanoina"


def test_jokaiselle_pyoristykselle_on_lause():
    """62,5 minuuttia oli 65, jolle ei ole lausetta: saunan alkukuulutus jäi pois."""
    assert [O.pyorista5(s) for s in (449, 450, 3749, 3750, 3751)] == [None, 10, 60, 61, 61]
    for s in range(0, 7200, 10):
        m = O.pyorista5(s)
        assert m in (None, 61) or {f"sauna_arvio_{m}", f"sauna_yleensa_{m}"} <= set(O.LAUSEET), s
