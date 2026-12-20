"""Lämpöpiiri (HALLINTA 117): päätöslogiikka, NC/NO, jäätymissuoja, anturivika, vähimmäisajat, kaksoisohjaus, rekisteröinnit."""
import importlib.util
import json
from pathlib import Path

import pytest

KOTI = Path(__file__).resolve().parents[1] / "custom_components" / "klevra"
spec = importlib.util.spec_from_file_location("lampopiiri_t", KOTI / "lampopiiri.py")
L = importlib.util.module_from_spec(spec)
spec.loader.exec_module(L)


def asetus(**k):
    a = {"id": 1, "rele": "switch.mh1", "anturi": "sensor.mh1_lampo", "toimilaji": "nc", "kaytossa": True, "tila": "nukkua",
         "tavoite_c": 24, "hystereesi_c": 0.5, "min_paalla_s": 300, "min_pois_s": 300,
         "vika": {"anturi_vanhenee_s": 1800}}
    a.update(k)
    return L.puhdista(a)


# ── puhdistus ──
def test_puhdistus_rajaa_tavoitteen_5_35():
    assert asetus(tavoite_c=1)["tavoite_c"] == 5 and asetus(tavoite_c=99)["tavoite_c"] == 35


@pytest.mark.parametrize("kentta,arvo,syy", [("rele", "light.x", "rele_ei_kelpaa"), ("rele", "shelly.aabbcc112233_0", "rele_ei_kelpaa"),
                                           ("anturi", "climate.x", "anturi_ei_kelpaa"), ("toimilaji", "x", "toimilaji_ei_kelpaa"),
                                           ("hystereesi_c", 0, "hystereesi_ei_kelpaa"), ("hystereesi_c", 6, "hystereesi_ei_kelpaa"),
                                           ("tavoite_c", "x", "tavoite_ei_kelpaa"), ("tavoite_c", True, "tavoite_ei_kelpaa"), ("id", 0, "id_ei_kelpaa")])
def test_epakelpo_hylataan(kentta, arvo, syy):
    with pytest.raises(L.LampopiiriVirhe, match=syy):
        asetus(**{kentta: arvo})


def test_ilman_toimilajia_ei_kaytossa_vaikka_palvelin_sanoo_kaytossa():
    a = asetus(toimilaji=None)
    assert a["kaytossa"] is False
    r = L.paata(a, 10, 5, False, None)
    assert r["lampo_paalla"] is None and r["syy"] == "ei_kaytossa"


def test_nc_no_kaanto():
    assert L.rele_tila(True, "nc") is True and L.rele_tila(False, "nc") is False
    assert L.rele_tila(True, "no") is False and L.rele_tila(False, "no") is True
    assert L.lampo_paalla_releesta(True, "no") is False and L.lampo_paalla_releesta(False, "no") is True
    with pytest.raises(L.LampopiiriVirhe):
        L.rele_tila(True, None)


# ── säätö ──
def test_hystereesi_paalle_ja_pois_ja_kaistalla_pitaa():
    a = asetus()
    assert L.paata(a, 23.4, 10, False, 9999)["lampo_paalla"] is True       # ≤ 24 − 0,5
    assert L.paata(a, 24.6, 10, True, 9999)["lampo_paalla"] is False       # ≥ 24 + 0,5
    assert L.paata(a, 24.2, 10, True, 9999)["lampo_paalla"] is True        # kaistalla: pitää
    assert L.paata(a, 24.2, 10, False, 9999)["lampo_paalla"] is False


def test_kaistalla_ja_tila_tuntematon_ei_lammita_arvauksella():
    assert L.paata(asetus(), 24.0, 10, None, None)["lampo_paalla"] is False


def test_vahimmaisaika_estaa_vaihdon_mutta_ei_jaatymissuojaa():
    a = asetus()
    assert L.paata(a, 25, 10, True, 100) == {"lampo_paalla": True, "syy": "vahimmaisaika", "vika": False}
    assert L.paata(a, 23, 10, False, 100)["syy"] == "vahimmaisaika"
    assert L.paata(a, 5.0, 10, False, 100)["lampo_paalla"] is True          # jäätymissuoja ohittaa vähimmäisajan
    assert L.paata(a, 36, 10, True, 100)["lampo_paalla"] is False           # yläraja ohittaa


def test_jaatymissuoja_5_c_pakottaa_paalle_vaikka_tavoite_eko():
    a = asetus(tavoite_c=5)
    assert L.paata(a, 4.9, 10, False, None) == {"lampo_paalla": True, "syy": "jaatymissuoja", "vika": False}


def test_ylaraja_35_pakottaa_pois():
    assert L.paata(asetus(tavoite_c=35), 35.0, 10, True, None)["lampo_paalla"] is False


# ── anturivika ──
def test_oletus_vikatila_on_sykli_15_paalla_45_pois():
    v = asetus(vika={})["vika"]
    assert v["tila"] == "sykli" and v["sykli_paalla_s"] == 900 and v["sykli_pois_s"] == 2700 and v["anturi_vanhenee_s"] == 1800
    v2 = L.puhdista({"id": 1, "rele": "switch.a", "anturi": "sensor.a", "tavoite_c": 24, "hystereesi_c": 0.5})["vika"]
    assert v2["tila"] == "sykli" and v2["sykli_paalla_s"] == 900 and v2["sykli_pois_s"] == 2700


def test_anturi_ei_lukua_tai_vanha_ajaa_oletuksena_syklia_ja_ilmoittaa():
    a = asetus()
    for lampo, ika in [(None, None), (None, 5), (20, None), (20, 1801), ("x", 5), (True, 5)]:
        r = L.paata(a, lampo, ika, True, 99999, 0)
        assert r == {"lampo_paalla": True, "syy": "anturivika_sykli", "vika": True}, (lampo, ika)
        r = L.paata(a, lampo, ika, True, 99999, 900)
        assert r == {"lampo_paalla": False, "syy": "anturivika_sykli", "vika": True}, (lampo, ika)


def test_vikatila_pois_on_kayttajan_valinta():
    a = asetus(vika={"tila": "pois"})
    for lampo, ika in [(None, None), (20, 1801)]:
        assert L.paata(a, lampo, ika, True, 99999, 0) == {"lampo_paalla": False, "syy": "anturivika_pois", "vika": True}


def test_sykli_jaksottuu_eika_syklita_routarajan_tavoitteella():
    a = asetus(vika={"tila": "sykli", "anturi_vanhenee_s": 1800, "sykli_paalla_s": 900, "sykli_pois_s": 2700})
    assert L.paata(a, None, None, False, None, 0)["lampo_paalla"] is True
    assert L.paata(a, None, None, True, None, 899)["lampo_paalla"] is True
    assert L.paata(a, None, None, True, None, 900)["lampo_paalla"] is False
    assert L.paata(a, None, None, False, None, 3600)["lampo_paalla"] is True          # uusi jakso
    assert L.paata(asetus(tavoite_c=5, vika=a["vika"]), None, None, True, None, 0)["lampo_paalla"] is False
    assert L.paata(asetus(vika={"tila": "pois"}), None, None, True, None, 0)["lampo_paalla"] is False


def test_simulaatio_lammitys_nousee_ja_pysahtyy_tavoitteeseen():
    a = asetus(min_paalla_s=0, min_pois_s=0)
    t, paalla, ala, yla = 20.0, False, 99.0, -99.0
    for _ in range(400):
        r = L.paata(a, t, 10, paalla, None)
        paalla = r["lampo_paalla"]
        t += 0.05 if paalla else -0.03
        if _ > 200:
            ala, yla = min(ala, t), max(yla, t)
    assert 23.2 < ala and yla < 24.8


# ── joukko, kaksoisohjaus ──
def test_joukko_sama_rele_vain_yhdelle_ja_poisto_ja_levylle():
    j = L.LampopiiriJoukko()
    j.aseta({"id": 1, "rele": "switch.a", "anturi": "sensor.a", "toimilaji": "nc", "kaytossa": True, "tavoite_c": 24, "hystereesi_c": 0.5})
    with pytest.raises(L.LampopiiriVirhe, match="rele_varattu"):
        j.aseta({"id": 2, "rele": "switch.a", "anturi": "sensor.b", "toimilaji": "nc", "kaytossa": True, "tavoite_c": 24, "hystereesi_c": 0.5})
    j.aseta({"id": 1, "rele": "switch.a", "anturi": "sensor.a", "toimilaji": "no", "kaytossa": True, "tavoite_c": 22, "hystereesi_c": 1})   # päivitys sama id
    assert j.piirit[1]["toimilaji"] == "no"
    j2 = L.LampopiiriJoukko(json.loads(json.dumps(j.talteen())))
    assert j2.piirit[1]["tavoite_c"] == 22
    assert j.aseta({"id": 1, "poista": True})["poistettu"] and not j.piirit


def test_levyn_rikkinainen_rivi_ohitetaan():
    j = L.LampopiiriJoukko({"1": {"id": 1}, "2": "x"})
    assert j.piirit == {}


# ── rekisteröinnit ──
def test_rekisteroinnit_117():
    c = (KOTI / "const.py").read_text()
    assert "HALLINTA_VERSIO = 117" in c and 'LISAOSA_VERSIO = "1.151.0"' in c and '"lampopiiri_aseta",' in c
    assert '"version": "1.151.0"' in (KOTI / "manifest.json").read_text()
    assert "async def _lampopiiri_aseta" in (KOTI / "hallinta.py").read_text()
    assert "LAMPOPIIRI_AVAIN" in (KOTI / "__init__.py").read_text() and 'hass.data.pop("klevra_lampopiiri"' in (KOTI / "__init__.py").read_text()
    assert '"lampopiiri_aseta"' not in (KOTI / "rinnakkain.py").read_text()   # muuttaa → ei rinnakkaiskaistalle


def test_ha_kerros_ohjaa_vain_kun_tila_eroaa_ja_kayttaa_nc_no_kaantoa():
    h = (KOTI / "lampopiiri_ha.py").read_text()
    assert "halutaan != lampo_nyt" in h and "rele_tila(halutaan, p[\"toimilaji\"])" in h
    assert "persistent_notification" in h and "if halutaan is None or rele_paalla is None" in h
    assert "aiohttp" not in h and "requests" not in h and "async_get_clientsession" not in h   # ei verkkokutsuja: toimii ilman nettiä
