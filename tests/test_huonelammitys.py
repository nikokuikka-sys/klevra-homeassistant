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


# ── releen asetukset, vain luku ──
HYVA_RELE = {"initial_state": "on", "auto_on": True, "auto_on_delay": 2400, "auto_off": False, "auto_off_delay": 60, "in_mode": "detached"}


def test_releen_vikaturva():
    r = H.releen_vikaturva(HYVA_RELE, 0)
    assert r["luettu"] and r["vikaturva_nc"] is True and r["toinen_ohjaaja"] is False and r["auto_on_delay_s"] == 2400 and r["initial_state"] == "on"
    assert H.releen_vikaturva({**HYVA_RELE, "initial_state": "restore_last"}, 0)["vikaturva_nc"] is False
    assert H.releen_vikaturva({**HYVA_RELE, "auto_on": False}, 0)["vikaturva_nc"] is False
    assert H.releen_vikaturva({**HYVA_RELE, "auto_on_delay": 60}, 0)["vikaturva_nc"] is False and H.releen_vikaturva({**HYVA_RELE, "auto_on_delay": 86400}, 0)["vikaturva_nc"] is False
    assert H.releen_vikaturva(HYVA_RELE, 2)["toinen_ohjaaja"] is True and H.releen_vikaturva({**HYVA_RELE, "auto_off": True}, 0)["toinen_ohjaaja"] is True
    assert H.releen_vikaturva(HYVA_RELE, None)["toinen_ohjaaja"] is None                      # ajastuksia ei saatu luettua: tuntematon, ei «ei ole»
    assert H.releen_vikaturva(None) == {"luettu": False, "vikaturva_nc": None, "toinen_ohjaaja": None}
    assert H.releen_vikaturva({}, 0)["vikaturva_nc"] is None


def test_releen_vikaturva_sabotaasit():
    assert rikottu('(alku == "on" and auto_on is True', '(auto_on is True').releen_vikaturva({**HYVA_RELE, "initial_state": "off"}, 0)["vikaturva_nc"] is True
    assert rikottu("toinen = None if n is None or auto_off is None else", "toinen = False if n is None or auto_off is None else").releen_vikaturva(HYVA_RELE, None)["toinen_ohjaaja"] is False
    assert rikottu("(n > 0 or auto_off is True)", "(n > 0)").releen_vikaturva({**HYVA_RELE, "auto_off": True}, 0)["toinen_ohjaaja"] is False


# ── rekisteröinnit ja «ei ohjausta» koko ketjussa ──
KOTI = POLKU.parent
TOIMINNOT = ("huonelammitys_tila", "huonelammitys_rele", "huonelammitys_huone", "huonelammitys_palaute")


def _koodi(tiedosto):
    s = re.sub(r'""".*?"""', "", (KOTI / tiedosto).read_text(encoding="utf-8"), flags=re.S)
    return "\n".join(r.split("#")[0] for r in s.splitlines())


def test_rekisteroinnit():
    const, hallinta = (KOTI / "const.py").read_text(), (KOTI / "hallinta.py").read_text()
    for t in TOIMINNOT:
        assert f'    "{t}",' in const and f"async def _{t}(self, tiedot)" in hallinta, t
    rinnakkain = (KOTI / "rinnakkain.py").read_text()
    assert '"huonelammitys_tila"' in rinnakkain and '"huonelammitys_rele"' in rinnakkain                  # vain lukevat
    assert '"huonelammitys_huone"' not in rinnakkain and '"huonelammitys_palaute"' not in rinnakkain      # kirjoittavat eivät kuulu lukujonoon
    assert "HALLINTA_VERSIO 140" in const and '"klevra_huonelammitys"' in (KOTI / "yksimerkinta.py").read_text() and "HUONELAMMITYS_AVAIN" in (KOTI / "__init__.py").read_text()


def test_kaare_ja_kasittelijat_eivat_ohjaa():
    """HA-kääreessä ja neljässä käsittelijässä ei ole palvelukutsua, tilan asetusta eikä RPC-kirjoitusta. Ainoa RPC on ajastusten luku."""
    kaare = _koodi("huonelammitys_ha.py")
    h = (KOTI / "hallinta.py").read_text()
    lohko = h[h.index("    def _huonelammitys(self):"):h.index("    async def _lampopiiri_aseta(self, tiedot):")]
    lohko = "\n".join(r.split("#")[0] for r in re.sub(r'""".*?"""', "", lohko, flags=re.S).splitlines())
    for kielletty in ("async_call", "services.", "turn_on", "turn_off", "set_temperature", "async_set(", "SetConfig", "Switch.Set", "call_rpc", "aiohttp", "requests"):
        assert kielletty not in kaare, kielletty
        assert kielletty not in lohko, kielletty
    assert 'raise Hylatty("vain_omistaja")' in lohko and lohko.count("self._koko_koti_estetty()") == 2    # huone ja rele vain omistajalle; palaute myös asukkaalle
    assert "SA.lue(rpc=rpc)" in lohko and 'await self._huonelammitys().tila(tiedot, self.jaettu)' in lohko
    assert "ajastuksia = None" in lohko                                                                  # lukuvirhe on tuntematon, ei nolla


# ── HA-kääre valekodilla ──
class _Aika:
    def __init__(self, t):
        self.t = t

    def timestamp(self):
        return self.t

    def isoformat(self):
        return "aika-%d" % self.t


class _Tila:
    def __init__(self, state, attributes=None, ika_s=60, raportoitu=True):
        import time as _t

        self.state, self.attributes = state, attributes or {}
        self.last_updated = _Aika(_t.time() - 86400)                       # arvo muuttui eilen
        self.last_reported = _Aika(_t.time() - ika_s) if raportoitu else None   # mutta anturi raportoi äsken


class _Hass:
    def __init__(self, tilat):
        self.data = {}
        self.states = types.SimpleNamespace(get=lambda eid: tilat.get(eid))


def _kaare(monkeypatch, tilat, pisteet=None, rikki=None, alustat=None):
    import asyncio

    tallessa = {}

    class Store:
        def __init__(self, hass, versio, avain):
            self.avain = avain

        async def async_load(self):
            return __import__("copy").deepcopy(tallessa.get(self.avain))

        async def async_save(self, d):
            tallessa[self.avain] = __import__("copy").deepcopy(d)

    for nimi in [n for n in sys.modules if n == "klt" or n.startswith("klt.")]:
        monkeypatch.delitem(sys.modules, nimi)
    pkg = types.ModuleType("klt"); pkg.__path__ = [str(KOTI)]
    monkeypatch.setitem(sys.modules, "klt", pkg)
    for n in ("homeassistant", "homeassistant.helpers"):
        monkeypatch.setitem(sys.modules, n, types.ModuleType(n))
    monkeypatch.setitem(sys.modules, "homeassistant.helpers.storage", types.SimpleNamespace(Store=Store))
    rekisteri = types.SimpleNamespace(async_get=lambda eid: types.SimpleNamespace(platform=(alustat or {}).get(eid)) if eid in (alustat or {}) else None)
    er = types.SimpleNamespace(async_get=lambda hass: rekisteri)
    monkeypatch.setitem(sys.modules, "homeassistant.helpers.entity_registry", er)
    sys.modules["homeassistant.helpers"].entity_registry = er

    async def hae(hass, eid, jakso):
        assert jakso == "7pv"
        return {"laji": "mittaus", "pisteet": (pisteet or {}).get(eid, [])}

    monkeypatch.setitem(sys.modules, "klt.anturihistoria", types.SimpleNamespace(hae=hae))
    lahde = (KOTI / "huonelammitys_ha.py").read_text(encoding="utf-8")
    if rikki:
        assert rikki[0] in lahde, "sabotaasin kohta puuttuu: " + rikki[0]
        lahde = lahde.replace(rikki[0], rikki[1])
    M = types.ModuleType("klt.huonelammitys_ha"); M.__package__ = "klt"
    exec(compile(lahde, str(KOTI / "huonelammitys_ha.py"), "exec"), M.__dict__)
    o = M.HuonelammitysHallinta(_Hass(tilat))
    return o, tallessa, lambda k: asyncio.run(k), M


def test_kaare_nakyma_palaute_ja_antaja(monkeypatch):
    tilat = {"sensor.mh2": _Tila("22.9"), "sensor.oh": _Tila("unavailable"), "climate.trv": _Tila("heat", {"pi_heating_demand": 40})}
    o, tallessa, aja, M = _kaare(monkeypatch, tilat, {"sensor.mh2": PISTEET})
    aja(o.lataa())
    pyynto = {"huoneet": [{"huone": "MH 2", "anturi": "sensor.mh2"}, {"huone": "OH", "anturi": "sensor.oh", "laitteet": ["climate.trv"]}, {"huone": "ET", "anturi": "switch.x"}]}
    n = aja(o.tila(pyynto))
    mh, oh, et = n["huoneet"]
    assert n["ohjaus_kaytossa"] is False and mh["lampo_c"] == 22.9 and (mh["mitattu_h"], mh["kuuma_h"]) == (4, 1)
    assert oh["tila"] == "ei_yhteytta" and oh["lampo_c"] is None and oh["lammitystapa"] == "vesipatteri"      # tunnistus attribuutista, ei nimestä
    assert et["anturi"] is None and et["tila"] == "ei_mittausta"                                                # muu kuin sensor.* ei kelpaa anturiksi
    assert aja(o.huone({"huone": "MH 2", "lattia": "vinyylikorkki"}))["huone"]["lattia"] == "vinyylikorkki"
    assert aja(o.huone({"huone": "MH 2", "tavoite_c": 30}))["syy"] == "tavoite_rajan_ulkopuolella"
    r = aja(o.palaute({"huone": "MH 2", "laji": "kuuma", "antaja": "tili-123@example.invalid"}))
    assert r == {"ok": True, "kuittaus": {"koodi": "tallennettu", "ohjaa": False}}
    assert aja(o.palaute({"huone": "MH 2", "laji": "kuuma", "antaja": "tili-123@example.invalid"})).get("jo") is True
    assert aja(o.palaute({"huone": "OH", "laji": "kuuma", "antaja": "toinen"}))["kuittaus"]["koodi"] == "tallennettu_ei_rajoiteta"
    talle = tallessa["klevra.huonelammitys"]
    assert talle["palautteet"][0]["lampo_c"] == 22.9 and talle["palautteet"][1]["lampo_c"] is None                  # ei yhteyttä → lämpö None
    assert "tili-123" not in str(talle) and "example.invalid" not in str(talle) and "toinen" not in str(talle["palautteet"])   # tunniste ei tallennu
    assert len({p["antaja"] for p in talle["palautteet"]}) == 2 and all(re.fullmatch(r"[0-9a-f]{8}", p["antaja"]) for p in talle["palautteet"])
    assert aja(o.tila(pyynto))["huoneet"][0]["ehdotettu_tavoite_c"] == 20.5
    # jaetun kodin rajaus: kielletty anturi ei näy eikä muuta muistettua anturia
    rajattu = aja(o.tila(pyynto, lambda eid: eid != "sensor.mh2"))
    assert rajattu["huoneet"][0]["anturi"] is None and rajattu["huoneet"][0]["lampo_c"] is None and tallessa["klevra.huonelammitys"]["anturit"]["MH 2"] == "sensor.mh2"
    # uudelleenkäynnistys: asetukset ja palaute säilyvät
    o2 = M.HuonelammitysHallinta(_Hass(tilat))
    aja(o2.lataa())
    assert o2.d["asetukset"]["MH 2"]["lattia"] == "vinyylikorkki" and len(o2.d["palautteet"]) == 2 and o2.d["suola"] == o.d["suola"]


PYYNTO = {"huoneet": [{"huone": "MH 2", "anturi": "sensor.mh2"}]}


def test_vanha_lukema_ei_ole_nykyinen_lampo(monkeypatch):
    """Näytön raja kuten palvelimella: paikallinen radio 12 h, muu 3 h. Palautteen lämpö vain enintään 3 h vanhasta lukemasta, muuten palaute ilman lämpöä.
    Muuttumaton mutta raportoiva anturi on tuore (last_reported). Ikä tuntematon → ei esitetä tuoreena."""
    H3, H13 = 3 * 3600, 13 * 3600
    tapaukset = (   # (integraatio, ikä s, raportoitu, näytön odotus, palautteen lämpö)
        ("bthome", 60, True, ("mitattu", 22.9), 22.9), ("bthome", H3 + 600, True, ("ei_yhteytta", None), None), ("zha", H3 + 600, True, ("mitattu", 22.9), None),
        ("zha", H13, True, ("ei_yhteytta", None), None), (None, H3 + 600, True, ("ei_yhteytta", None), None), ("zwave_js", 60, False, ("ei_yhteytta", None), None))
    for alusta, ika, raportoitu, odotus, palautteen in tapaukset:
        o, tallessa, aja, _ = _kaare(monkeypatch, {"sensor.mh2": _Tila("22.9", ika_s=ika, raportoitu=raportoitu)}, alustat={"sensor.mh2": alusta} if alusta else None)
        h = aja(o.tila(PYYNTO))["huoneet"][0]
        assert (h["tila"], h["lampo_c"]) == odotus, (alusta, ika)
        assert (h["lampo_aikaleima"] is not None) == (odotus[1] is not None)                       # aikaleima mukana aina, kun lämpö näytetään
        assert aja(o.palaute({"huone": "MH 2", "laji": "kuuma"}))["ok"] is True                      # palaute tallentuu aina
        assert tallessa["klevra.huonelammitys"]["palautteet"][0]["lampo_c"] == palautteen, (alusta, ika)


def test_vanha_lukema_sabotaasit(monkeypatch):
    H3 = 3 * 3600 + 600
    o, _, aja, _ = _kaare(monkeypatch, {"sensor.mh2": _Tila("22.9", ika_s=H3)}, rikki=("if ika > raja_s:", "if False:"))
    assert aja(o.tila(PYYNTO))["huoneet"][0]["lampo_c"] == 22.9
    o, _, aja, _ = _kaare(monkeypatch, {"sensor.mh2": _Tila("22.9", ika_s=60)}, rikki=('getattr(s, "last_reported", None) or getattr(s, "last_updated", None)', 'getattr(s, "last_updated", None)'))
    assert aja(o.tila(PYYNTO))["huoneet"][0]["lampo_c"] is None          # pelkkä muutosaika hylkäisi tasaisen huoneen tuoreen anturin
    o, tallessa, aja, _ = _kaare(monkeypatch, {"sensor.mh2": _Tila("22.9", ika_s=H3)}, alustat={"sensor.mh2": "zha"}, rikki=('self._lukema(self.d["anturit"].get(huone), PALAUTTEEN_LAMPO_S)', 'self._lukema(self.d["anturit"].get(huone))'))
    aja(o.tila(PYYNTO)); aja(o.palaute({"huone": "MH 2", "laji": "kuuma"}))
    assert tallessa["klevra.huonelammitys"]["palautteet"][0]["lampo_c"] == 22.9     # sabotaasi: yli 3 h vanha lämpö kirjautuisi palautteeseen
    o, _, aja, _ = _kaare(monkeypatch, {"sensor.mh2": _Tila("22.9", ika_s=H3)}, alustat={"sensor.mh2": "bthome"}, rikki=('if self._alusta(eid) in PAIKALLISET else "muu"', 'if True else "muu"'))
    assert aja(o.tila(PYYNTO))["huoneet"][0]["lampo_c"] == 22.9                     # sabotaasi: kaikki saisivat 12 h


def test_myohassa_tullut_palaute_hylataan(monkeypatch):
    import time as _t

    o, tallessa, aja, _ = _kaare(monkeypatch, {"sensor.mh2": _Tila("22.9")})
    aja(o.tila(PYYNTO))
    assert aja(o.palaute({"huone": "MH 2", "laji": "kuuma", "aika": _t.time() - 30}))["ok"] is True
    for huono in (_t.time() - 600, _t.time() + 600, "eilen", True):
        assert aja(o.palaute({"huone": "MH 2", "laji": "kylma", "aika": huono})) == {"ok": False, "syy": "palaute_vanhentunut"}
    assert len(tallessa["klevra.huonelammitys"]["palautteet"]) == 1
    o, tallessa, aja, _ = _kaare(monkeypatch, {"sensor.mh2": _Tila("22.9")}, rikki=("nyt - aika > PALAUTE_MYOHASSA_S or ", ""))
    assert aja(o.palaute({"huone": "MH 2", "laji": "kylma", "aika": _t.time() - 600}))["ok"] is True      # sabotaasi: vanha palaute kirjautuisi


def test_huoneiden_raja_ja_uudelleennimeaminen(monkeypatch):
    o, tallessa, aja, M = _kaare(monkeypatch, {"sensor.mh2": _Tila("22.9")})
    for i in range(M.HUONEITA_ENINTAAN):
        assert aja(o.huone({"huone": f"Vanha {i}", "lattia": "laatta"}))["ok"] is True
    assert aja(o.huone({"huone": "MH 2", "lattia": "puu"})) == {"ok": False, "syy": "huoneita_liikaa"}     # huonejakoa ei vielä tunneta: mitään ei siivota arvaamalla
    aja(o.tila({"huoneet": [{"huone": "MH 2", "anturi": "sensor.mh2"}, {"huone": "Vanha 0"}]}))
    assert aja(o.huone({"huone": "MH 2", "lattia": "puu"}))["ok"] is True                                    # poistuneet huoneet siivotaan, kun tila on täynnä
    assert sorted(tallessa["klevra.huonelammitys"]["asetukset"]) == ["MH 2", "Vanha 0"]
    aja(o.palaute({"huone": "MH 2", "laji": "kuuma"}))
    r = aja(o.huone({"huone": "Makuuhuone 2", "vanha_nimi": "MH 2"}))
    talle = tallessa["klevra.huonelammitys"]
    assert r["huone"]["lattia"] == "puu" and "MH 2" not in talle["asetukset"] and talle["palautteet"][0]["huone"] == "Makuuhuone 2" and talle["anturit"] == {"Makuuhuone 2": "sensor.mh2"}
    # jaetun kodin näkymä ei muuta omistajan huonejakoa (ei siivousta toisen näkymän perusteella)
    aja(o.tila({"huoneet": [{"huone": "Muu"}]}, lambda eid: True))
    assert tallessa["klevra.huonelammitys"]["huoneet"] == ["Makuuhuone 2", "Vanha 0"]
    o, _, aja, M = _kaare(monkeypatch, {}, rikki=("            if nyky:\n                self.d[\"asetukset\"] = {k: v for k, v in self.d[\"asetukset\"].items() if k in nyky}\n", ""))
    for i in range(M.HUONEITA_ENINTAAN):
        aja(o.huone({"huone": f"Vanha {i}", "lattia": "laatta"}))
    aja(o.tila({"huoneet": [{"huone": "MH 2"}]}))
    assert aja(o.huone({"huone": "MH 2", "lattia": "puu"}))["syy"] == "huoneita_liikaa"                      # sabotaasi: ilman siivousta 60 täyttyy pysyvästi


def test_kaare_sabotaasit():
    k = (KOTI / "huonelammitys_ha.py").read_text()
    for kohta in ('hashlib.sha256((self.d["suola"] + raaka).encode())', 'self.d["antajat"][avain] = secrets.token_hex(4)', 'if eid and sallittu is not None and not sallittu(eid):', 'return "ei_yhteytta", None, None'):
        assert kohta in k, kohta
    assert "self.d[\"palautteet\"] = r[\"lista\"]" in k and '"antaja": raaka' not in k
