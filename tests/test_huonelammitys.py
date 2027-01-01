"""Huonelämmitys, vaihe 1 (Niko 1.1.2027): ei ohjausta, kestot, oppiva tavoite, lämmitystapa, lattiapinta, ehdotusten järjestys.
Jokainen vartija sabotoidaan: `rikottu(a, b)` lataa lähteen kopion, jossa `a` on vaihdettu `b`:ksi, ja sama tarkistus ei saa enää mennä läpi."""
import importlib.util
import re
import sys
import types
from pathlib import Path

import pytest

POLKU = Path(__file__).resolve().parents[1] / "custom_components" / "klevra" / "huonelammitys.py"
LAHDE = POLKU.read_text(encoding="utf-8")


def lataa(lahde, nimi="huonelammitys_t"):
    m = types.ModuleType(nimi)
    exec(compile(lahde, str(POLKU), "exec"), m.__dict__)
    return m


H = lataa(LAHDE)


def rikottu(a, b):
    assert a in LAHDE, "sabotaasin kohta puuttuu: " + a
    return lataa(LAHDE.replace(a, b), "huonelammitys_rikki")


T0 = 1_800_000_000.0   # kiinteä hetki
PV = 86400


def pal(laji, lampo, paivia_sitten, huone="MH 2", antaja="a", nyt=T0):
    return {"huone": huone, "laji": laji, "lampo_c": lampo, "hetki": nyt - paivia_sitten * PV, "antaja": antaja}


# ── ei ohjausta ──
def test_ei_ohjausta_lahteessa():
    """Vaihe 1: lähteessä ei ole yhtään palvelukutsua eikä releen tai termostaatin komentoa, ja lippu on False."""
    koodi = re.sub(r'""".*?"""', "", LAHDE, flags=re.S)
    koodi = "\n".join(r.split("#")[0] for r in koodi.splitlines())
    assert H.OHJAUS_KAYTOSSA is False
    for kielletty in ("async_call", "services.", "turn_on", "turn_off", "set_temperature", "hass", "import homeassistant", "requests", "aiohttp"):
        assert kielletty not in koodi, kielletty
    assert H.koosta([], nyt=T0)["ohjaus_kaytossa"] is False


def test_ei_ohjausta_sabotaasi():
    assert rikottu("OHJAUS_KAYTOSSA = False", "OHJAUS_KAYTOSSA = True").koosta([], nyt=T0)["ohjaus_kaytossa"] is True


# ── kestot ──
PISTEET = [{"t": 1, "ka": 22.6}, {"t": 2, "ka": 22.5}, {"t": 3, "ka": 19.9}, {"t": 4, "ka": 21.0}, {"t": 5}, {"t": 6, "ka": None}]


def test_kestot_puuttuva_ei_ole_nolla():
    assert H.kestot(PISTEET, 21) == {"mitattu_h": 4, "kuuma_h": 1, "kylma_h": 1}
    assert H.kestot([], 21) == {"mitattu_h": 0, "kuuma_h": 0, "kylma_h": 0}
    assert H.kestot(None, 21)["mitattu_h"] == 0


def test_kestot_sabotaasit():
    assert rikottu("        if ka is None:\n            continue\n        mitattu += 1", "        ka = ka or 0.0\n        mitattu += 1").kestot(PISTEET, 21) != H.kestot(PISTEET, 21)
    assert rikottu("if ka > tavoite + KUUMA_C:", "if ka >= tavoite + KUUMA_C:").kestot(PISTEET, 21)["kuuma_h"] == 2
    assert rikottu("elif ka < tavoite - KYLMA_C:", "elif ka < tavoite:").kestot(PISTEET, 21.5)["kylma_h"] == 2


# ── lattiapinta ──
def test_laattaa_ja_tuntematonta_ei_rajoiteta():
    assert H.saa_rajoittaa("vinyylikorkki") and H.saa_rajoittaa("puu") and H.saa_rajoittaa("muu")
    assert not H.saa_rajoittaa("laatta") and not H.saa_rajoittaa(None) and not H.saa_rajoittaa("kivi?")


def test_laatta_sabotaasi():
    assert rikottu('EI_RAJOITUSTA = ("laatta", None)', "EI_RAJOITUSTA = (None,)").saa_rajoittaa("laatta") is True
    assert rikottu("return lattia in LATTIAT and lattia not in EI_RAJOITUSTA", "return lattia not in EI_RAJOITUSTA").saa_rajoittaa("kivi?") is True


# ── puhdistus ──
def test_huoneen_puhdistus():
    assert H.puhdista_huone({"huone": " MH 2 ", "lattia": "laatta", "tavoite_c": 21.5})["arvot"] == {"huone": "MH 2", "lattia": "laatta", "tavoite_c": 21.5}
    assert H.puhdista_huone({"huone": "MH", "lattia": None})["arvot"] == {"huone": "MH", "lattia": None}
    assert "lattia" not in H.puhdista_huone({"huone": "MH"})["arvot"]
    for huono, syy in (({}, "huone_puuttuu"), ({"huone": "x", "lattia": "parketti"}, "lattia_virheellinen"), ({"huone": "x", "tavoite_c": 15.5}, "tavoite_rajan_ulkopuolella"),
                       ({"huone": "x", "tavoite_c": 26.5}, "tavoite_rajan_ulkopuolella"), ({"huone": "x", "tavoite_c": 21.3}, "tavoite_rajan_ulkopuolella"), ({"huone": "x", "tavoite_c": True}, "tavoite_rajan_ulkopuolella"),
                       ({"huone": "x", "lammitystapa": "takka"}, "lammitystapa_virheellinen")):
        assert H.puhdista_huone(huono) == {"ok": False, "syy": syy}


def test_puhdistus_sabotaasi():
    assert rikottu("n < TAVOITE_MIN_C or n > TAVOITE_MAX_C or", "").puhdista_huone({"huone": "x", "tavoite_c": 35})["ok"] is True


# ── lämmitystapa ──
def test_lammitystapa_vain_yksiselitteinen():
    t = H.tunnista_lammitystapa
    assert t([{"lampopiiri": True}])["lammitystapa"] == "vesikierto"
    assert t([{"domain": "climate", "avautuma": True, "paristo": True}])["lammitystapa"] == "vesipatteri"
    assert t([{"domain": "climate", "lattia_anturi": True, "teho_w": 300}])["lammitystapa"] == "sahkolattia"
    assert t([{"domain": "climate", "teho_w": 800}])["lammitystapa"] == "sahkopatteri"
    assert t([{"domain": "climate"}]) == {"lammitystapa": None, "ehdokkaat": []}
    assert t([{"domain": "switch", "nimi": "Lattialämmitys"}])["lammitystapa"] is None      # nimestä ei päätellä
    kaksi = t([{"lampopiiri": True}, {"domain": "climate", "avautuma": True}])
    assert kaksi["lammitystapa"] is None and kaksi["ehdokkaat"] == ["vesikierto", "vesipatteri"]


def test_lammitystapa_sabotaasi():
    assert rikottu('eri[0] if len(eri) == 1 else None', 'eri[0] if eri else None').tunnista_lammitystapa([{"lampopiiri": True}, {"domain": "climate", "avautuma": True}])["lammitystapa"] == "vesikierto"


# ── palautteen tallennus ──
def test_palaute_lisays_ja_toisto():
    r = H.lisaa_palaute([], {"huone": "MH 2", "laji": "kuuma"}, 22.6, T0, "a")
    assert r["ok"] and r["lista"] == [{"huone": "MH 2", "laji": "kuuma", "lampo_c": 22.6, "hetki": T0, "antaja": "a"}]
    assert H.lisaa_palaute(r["lista"], {"huone": "MH 2", "laji": "kuuma"}, 22.7, T0 + 300, "a").get("jo") is True
    assert len(H.lisaa_palaute(r["lista"], {"huone": "MH 2", "laji": "kuuma"}, 22.7, T0 + 300, "b")["lista"]) == 2          # toinen asukas saa sanoa saman
    assert len(H.lisaa_palaute(r["lista"], {"huone": "MH 2", "laji": "kuuma"}, 22.7, T0 + 601, "a")["lista"]) == 2
    assert H.lisaa_palaute(r["lista"], {"huone": "MH 2", "laji": "kuuma"}, None, T0 + 401 * PV, "a")["lista"][0]["hetki"] == T0 + 401 * PV   # yli 400 vrk vanha putoaa
    assert H.lisaa_palaute([], {"huone": "MH 2", "laji": "kuuma"}, None, T0)["lista"][0]["lampo_c"] is None                  # puuttuva lämpö on None, ei 0
    assert H.lisaa_palaute([], {"laji": "kuuma"}, 1, T0)["syy"] == "huone_puuttuu" and H.lisaa_palaute([], {"huone": "x", "laji": "hiki"}, 1, T0)["syy"] == "laji_virheellinen"


def test_palaute_sabotaasi():
    r = H.lisaa_palaute([], {"huone": "MH 2", "laji": "kuuma"}, 22.6, T0, "a")
    assert "jo" not in rikottu("0 <= nyt - p[\"hetki\"] < PALAUTE_VALI_S", "False").lisaa_palaute(r["lista"], {"huone": "MH 2", "laji": "kuuma"}, 22.7, T0 + 300, "a")


# ── oppiva tavoite ──
def test_oppiva_kuuma_laskee_mitatusta():
    """«Kuuma» 22,6 asteessa, tavoite 21: vuorokauden raja 0,5 pitää muutoksen arvossa 20,5 (ei hyppyä 22,1:een eikä alemmas)."""
    o = H.oppiva_tavoite([pal("kuuma", 22.6, 1)], 21, T0)
    assert o["ehdotettu_c"] == 20.5 and o["palautteita"] == 1 and o["ohitettu"] == 0


def test_oppiva_toisto_ei_kiihdyta():
    """Kuusi painallusta tunnin sisällä = yksi. Sama seuraavana päivänä = toinen askel, enintään 0,5 °C vuorokaudessa."""
    nopeat = [{"huone": "MH 2", "laji": "kuuma", "lampo_c": 22.6, "hetki": T0 - PV + i * 600, "antaja": "a"} for i in range(6)]
    o = H.oppiva_tavoite(nopeat, 21, T0)
    assert o["ehdotettu_c"] == 20.5 and o["palautteita"] == 1 and o["ohitettu"] == 5
    kaksi_paivaa = [pal("kuuma", 22.6, 2), pal("kuuma", 22.0, 1)]
    assert H.oppiva_tavoite(kaksi_paivaa, 21, T0)["ehdotettu_c"] == 20.0


def test_oppiva_suunnanvaihto_puolittaa_ja_sopiva_vahvistaa():
    o = H.oppiva_tavoite([pal("kuuma", 22.0, 3), pal("kylma", 20.0, 2)], 21, T0)
    assert o["askel_c"] == 0.25 and o["ehdotettu_c"] == 20.75           # 21 → 20,5 → 20,75
    s = H.oppiva_tavoite([pal("sopiva", 21.0, 2), pal("kuuma", 22.0, 1)], 21, T0)
    assert s["ehdotettu_c"] == 20.75                                      # sopiva puolitti askeleen ennen kuumaa


def test_oppiva_vanha_palaute_ja_lattia_eivat_vaikuta():
    assert H.oppiva_tavoite([pal("kuuma", 23.0, 31)], 21, T0) == {"ehdotettu_c": 21.0, "palautteita": 0, "ohitettu": 0, "askel_c": 0.5, "ristiriita_c": None}
    assert H.oppiva_tavoite([pal("lattia_kylma", 21.0, 1)], 21, T0)["ehdotettu_c"] == 21.0
    assert H.oppiva_tavoite([pal("kuuma", 22.0, -1)], 21, T0)["palautteita"] == 0        # tulevaisuuden aikaleimaa ei käytetä


def test_oppiva_rajat_ja_ristiriita():
    monta = [pal("kylma", 24.9, 40 - i) for i in range(11, 40)]
    assert H.oppiva_tavoite(monta, 24.5, T0)["ehdotettu_c"] == 25.0                       # yläraja 25
    r = H.oppiva_tavoite([pal("kuuma", 22.5, 2, antaja="a"), pal("kylma", 22.5, 1, antaja="b")], 21, T0)
    assert r["ristiriita_c"] == 1.5
    assert H.oppiva_tavoite([pal("kuuma", 22.5, 2, antaja="a"), pal("kuuma", 22.4, 1, antaja="b")], 21, T0)["ristiriita_c"] is None


def test_oppiva_sabotaasit():
    nopeat = [{"huone": "MH 2", "laji": "kuuma", "lampo_c": 22.6, "hetki": T0 - PV + i * 600, "antaja": "a"} for i in range(6)]
    assert rikottu("p[\"hetki\"] - viimeksi < ODOTUS_S", "False").oppiva_tavoite(nopeat, 21, T0)["palautteita"] == 6
    assert rikottu("VRK_RAJA_C = 0.5, 0.25, 0.5", "VRK_RAJA_C = 0.5, 0.25, 9.0").oppiva_tavoite([pal("kylma", 23.5, 1)], 21, T0)["ehdotettu_c"] == 24.0
    assert rikottu("nyt - p[\"hetki\"] > VANHENEE_S or ", "").oppiva_tavoite([pal("kuuma", 23.0, 31)], 21, T0)["palautteita"] == 1
    assert rikottu('if laji not in ("kylma", "sopiva", "kuuma")', 'if laji not in ("kylma", "sopiva", "kuuma", "lattia_kylma")').oppiva_tavoite([pal("lattia_kylma", 21.0, 1)], 21, T0)["ehdotettu_c"] != 21.0
    assert rikottu("uusi = min(OPPIVA_MAX_C, max(OPPIVA_MIN_C, uusi))", "pass").oppiva_tavoite([pal("kylma", 24.9, 40 - i) for i in range(11, 40)], 24.5, T0)["ehdotettu_c"] > 25.0
    assert rikottu("            askel = max(ASKEL_MIN_C, askel / 2)\n        suunta = s", "            pass\n        suunta = s").oppiva_tavoite([pal("kuuma", 22.0, 3), pal("kylma", 20.0, 2)], 21, T0)["askel_c"] == 0.5


# ── ehdotukset ──
def rivi(huone, lampo, tavoite=21.0, lattia=None, lattia_kylma=0):
    return {"huone": huone, "lampo_c": lampo, "tavoite_c": tavoite, "lattia": lattia, "palaute": {"lattia_kylma": lattia_kylma}}


def koodit(e):
    return [x["koodi"] for x in e]


def test_ehdotusten_jarjestys():
    kaikki = [rivi("OH", 23.9, lattia="laatta"), rivi("MH 1", 23.5, lattia="vinyylikorkki"), rivi("MH 2", 24.6, lattia="vinyylikorkki"), rivi("ET", 21.9, lattia="laatta")]
    e = H.ehdotukset(kaikki, {"tulo_c": 22.9, "poisto_c": 23.8, "jalkilammitys": True})
    assert koodit(e) == ["ilmanvaihto", "lampokayra", "perussaato", "rajoitus_myohemmin"] and [x["jarjestys"] for x in e] == [1, 2, 3, 4]
    assert e[1]["suunta"] == "alas" and e[2]["tekija"] == "asentaja" and e[3]["tila"] == "ei_kaytossa"
    assert e[3]["peruste"]["huoneet"] == ["MH 1", "MH 2"]                 # laattahuonetta OH ei ehdoteta rajoitettavaksi


def test_ehdotukset_yksi_kuuma_ja_kylma_lattia():
    e = H.ehdotukset([rivi("OH", 21.2, lattia="laatta", lattia_kylma=2), rivi("MH 2", 22.9, lattia="vinyylikorkki"), rivi("MH 1", 21.1, lattia="vinyylikorkki")])
    assert koodit(e) == ["menovesi", "perussaato", "rajoitus_myohemmin"] and e[0]["peruste"]["huoneet"] == ["OH"]
    assert H.ehdotukset([rivi("OH", 21.0), rivi("MH", 21.4)]) == []
    assert H.ehdotukset([rivi("OH", None), {"huone": "x"}]) == []           # ilman mittausta ei ehdotuksia
    assert koodit(H.ehdotukset([rivi("A", 19.5), rivi("B", 19.8), rivi("C", 20.5)])) == ["lampokayra"] and H.ehdotukset([rivi("A", 19.5), rivi("B", 19.8), rivi("C", 20.5)])[0]["suunta"] == "ylos"


def test_ehdotukset_sabotaasit():
    kaikki = [rivi("OH", 23.9, lattia="laatta"), rivi("MH 1", 23.5, lattia="vinyylikorkki"), rivi("MH 2", 24.6, lattia="vinyylikorkki"), rivi("ET", 21.9, lattia="laatta")]
    ilma = {"tulo_c": 22.9, "jalkilammitys": True}
    assert rikottu("and saa_rajoittaa(e[2].get(\"lattia\"))]", "]").ehdotukset(kaikki, ilma)[3]["peruste"]["huoneet"] == ["OH", "MH 1", "MH 2"]
    assert rikottu('"tila": "ei_kaytossa", ', "").ehdotukset(kaikki, ilma)[3].get("tila") is None
    r = rikottu("    if alas or ylos:\n        ulos.append(", "    if alas or ylos:\n        ulos.insert(0, ")
    assert koodit(r.ehdotukset(kaikki, ilma))[0] == "lampokayra"


# ── kuittaus ──
def test_kuittaus_ei_lupaa_vaikutusta():
    for laji, lattia in (("kuuma", "vinyylikorkki"), ("kuuma", "laatta"), ("kylma", None), ("lattia_kylma", "laatta"), ("sopiva", "puu")):
        k = H.kuittaus(laji, {"lattia": lattia})
        assert k["ohjaa"] is False and "vaikutus" not in str(k) and "tunnissa" not in str(k)
    assert H.kuittaus("kuuma", {"lattia": "laatta"}) == {"koodi": "tallennettu_ei_rajoiteta", "ohjaa": False, "syy": "laatta"}
    assert H.kuittaus("kuuma", {}) == {"koodi": "tallennettu_ei_rajoiteta", "ohjaa": False, "syy": "pinta_ei_tiedossa"}


# ── koko näkymä ──
def test_koosta_huone():
    huoneet = [{"huone": "MH 2", "tila": "mitattu", "lampo_c": 22.9, "aikaleima": "2027-01-01T08:40:00Z", "anturi": "sensor.mh2", "laitteet": []},
               {"huone": "OH", "tila": "ei_yhteytta", "lampo_c": 21.0, "anturi": "sensor.oh", "laitteet": [{"domain": "climate", "lattia_anturi": True}]}]
    n = H.koosta(huoneet, asetukset={"MH 2": {"lattia": "vinyylikorkki"}}, historiat={"MH 2": PISTEET}, palautteet=[pal("kuuma", 22.6, 1)],
                 piirit=[{"id": 4, "nimi": "MH 2", "anturi": "sensor.mh2", "toimilaji": "nc", "kaytossa": False}], nyt=T0)
    mh, oh = n["huoneet"]
    assert n["ohjaus_kaytossa"] is False and n["jakso_vrk"] == 7
    assert mh["lampo_c"] == 22.9 and mh["tavoite_c"] == 21.0 and mh["tavoite_oletus"] is True and mh["ehdotettu_tavoite_c"] == 20.5
    assert mh["lammitystapa"] == "vesikierto" and mh["lammitystapa_tunnistettu"] is True and mh["lattia"] == "vinyylikorkki" and mh["saa_rajoittaa"] is True and mh["kysy"] == []
    assert mh["toimilaite"] == {"piiri_id": 4, "nimi": "MH 2", "toimilaji": "nc", "kaytossa": False}
    assert (mh["mitattu_h"], mh["kuuma_h"], mh["kylma_h"]) == (4, 1, 1) and mh["palaute"]["kuuma"] == 1 and mh["palaute"]["viimeisin"] == T0 - PV
    assert oh["lampo_c"] is None and oh["lampo_aikaleima"] is None and oh["mitattu_h"] == 0 and oh["ehdotettu_tavoite_c"] is None     # ei yhteyttä: vanha lukema ei ole nykyinen lämpö
    assert oh["lammitystapa"] == "sahkolattia" and oh["lattia"] is None and oh["saa_rajoittaa"] is False and oh["kysy"] == ["lattia"]


def test_koosta_sabotaasi():
    huoneet = [{"huone": "OH", "tila": "ei_yhteytta", "lampo_c": 21.0, "anturi": "sensor.oh"}]
    assert rikottu('if h.get("tila") == "mitattu" else None', "").koosta(huoneet, nyt=T0)["huoneet"][0]["lampo_c"] == 21.0
