"""Klevran oma hälytin (1.24.0). Ilman Home Assistantia."""
import importlib.util
import pathlib

import pytest

POLKU = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra" / "halytinsaannot.py"
spec = importlib.util.spec_from_file_location("halytinsaannot", POLKU)
H = importlib.util.module_from_spec(spec)
spec.loader.exec_module(H)

T = 1_765_000_000
ANTURIT = [{"entity": "binary_sensor.etuovi", "laji": "ovi"}, {"entity": "binary_sensor.ikkuna", "laji": "ikkuna"},
           {"entity": "binary_sensor.olohuone_liike", "laji": "liike"}]


def valmis():
    h = H.Halytin()
    h.lisaa_kayttaja("Niko", "1234", T)
    h.aseta(T, koodi="1234", anturit=ANTURIT, sireeni="siren.piha")
    return h


def test_koodi_tallennetaan_vain_tiivisteena_ja_kuvaus_ei_paljasta():
    h = valmis()
    u = h.kayttajat["niko"]
    # 🔴 Satunnainen suola ja tiiviste (heksa) voivat sisältää merkkijonon «1234» (Home 1 18.12.2026: kaatui PR-ajossa
    # 50238850732, meni läpi push-ajossa). Koodia etsitään siksi muista kentistä kuin suolasta ja tiivisteestä; ne tarkistetaan erikseen.
    def ilman_tiivisteita(x):
        if isinstance(x, dict):
            return {k: ilman_tiivisteita(v) for k, v in x.items() if k not in ("suola", "tiiviste")}
        if isinstance(x, (list, tuple)):
            return [ilman_tiivisteita(v) for v in x]
        return x
    assert "1234" not in str(ilman_tiivisteita(h.talteen()))
    assert len(u["suola"]) == 32 and u["tiiviste"] != "1234" and "1234" != u["suola"]
    k = h.kuvaus(T)
    assert "tiiviste" not in str(k) and "suola" not in str(k) and k["kayttajat"] == [{"id": "niko", "nimi": "Niko"}]


def test_kayttajien_muutos_vaatii_olemassa_olevan_koodin():
    h = valmis()
    with pytest.raises(H.HalytinVirhe, match="koodi_vaara"):
        h.lisaa_kayttaja("Teemu", "5678", T)
    h.lisaa_kayttaja("Teemu", "5678", T, koodi="1234")
    with pytest.raises(H.HalytinVirhe, match="koodi_varattu"):
        h.lisaa_kayttaja("Vieras", "5678", T, koodi="1234")
    with pytest.raises(H.HalytinVirhe, match="koodi_ei_kelpaa"):
        h.lisaa_kayttaja("Vieras", "12", T, koodi="1234")
    assert h.tunnista("5678", T)[1] == "Teemu"


def test_poissa_ovi_sisaantuloviive_ja_purku():
    h = valmis()
    h.virita("poissa", T)
    assert h.ha_tila() == "arming"
    assert h.anturi("binary_sensor.etuovi", True, T + 5) == []            # poistumisviive: ei hälytä
    h.aika(T + 31)
    assert h.ha_tila() == "armed_away"
    assert h.anturi("binary_sensor.etuovi", True, T + 100) == [] and h.ha_tila() == "pending"
    assert h.pura("1234", T + 110) == [] and h.ha_tila() == "disarmed"
    assert [x["teko"] for x in h.loki][-1] == "purku" and h.loki[-1]["kuka"] == "Niko"


def test_sisaantuloviive_umpeutuu_halytykseen_ja_sireeni_hiljenee():
    h = valmis()
    h.virita("poissa", T); h.aika(T + 31)
    h.anturi("binary_sensor.etuovi", True, T + 100)
    assert h.aika(T + 131) == [("sireeni", True), ("ilmoitus", "binary_sensor.etuovi")] and h.ha_tila() == "triggered"
    assert h.aika(T + 131 + 181) == [("sireeni", False)] and h.ha_tila() == "armed_away"
    assert h.pura("1234", T + 400) == []


def test_liike_halyttaa_heti_poissa_mutta_ei_kuorisuojassa():
    h = valmis()
    h.virita("poissa", T); h.aika(T + 31)
    assert h.anturi("binary_sensor.olohuone_liike", True, T + 50)[0] == ("sireeni", True)
    assert h.pura("1234", T + 60) == [("sireeni", False)]
    h.virita("kuorisuoja", T + 100); h.aika(T + 131)
    assert h.ha_tila() == "armed_home"
    assert h.anturi("binary_sensor.olohuone_liike", True, T + 150) == []
    assert h.anturi("binary_sensor.ikkuna", True, T + 160)[0] == ("sireeni", True)   # ikkuna: ei viivettä


def test_auki_oleva_anturi_estaa_virityksen_ellei_ohiteta():
    h = valmis()
    with pytest.raises(H.HalytinVirhe) as e:
        h.virita("poissa", T, auki=["binary_sensor.ikkuna"])
    assert e.value.tiedot["auki"] == ["binary_sensor.ikkuna"]
    h.virita("poissa", T, auki=["binary_sensor.ikkuna"], ohita=True); h.aika(T + 31)
    assert h.anturi("binary_sensor.ikkuna", True, T + 40) == []                # ohitettu purkuun asti
    h.pura("1234", T + 50)
    assert h.ohitetut == []


def test_vaara_koodi_viidesti_lukitsee():
    h = valmis()
    h.virita("poissa", T)
    for _ in range(4):
        with pytest.raises(H.HalytinVirhe, match="koodi_vaara"):
            h.pura("0000", T + 1)
    with pytest.raises(H.HalytinVirhe, match="halytin_lukittu"):
        h.pura("0000", T + 1)
    with pytest.raises(H.HalytinVirhe, match="halytin_lukittu"):
        h.pura("1234", T + 10)                                                # oikeakaan ei kelpaa lukon aikana
    assert h.pura("1234", T + 1 + 301) == [] and h.tila == "kotona"


def test_viritys_vaatii_kayttajan_ja_anturit():
    h = H.Halytin()
    with pytest.raises(H.HalytinVirhe, match="ei_kayttajia"):
        h.virita("poissa", T)
    h.lisaa_kayttaja("Niko", "1234", T)
    with pytest.raises(H.HalytinVirhe, match="ei_antureita"):
        h.virita("poissa", T)


def test_viimeista_kayttajaa_ei_poisteta_viritettyna_ja_tila_sailyy():
    h = valmis()
    h.virita("kuorisuoja", T)
    with pytest.raises(H.HalytinVirhe, match="viimeinen_kayttaja_viritettyna"):
        h.poista_kayttaja("niko", T, koodi="1234")
    h2 = H.Halytin(h.talteen())
    assert h2.ha_tila() == "arming" and h2.tunnista("1234", T)[1] == "Niko"


@pytest.mark.parametrize("anturit,asetukset", [([{"entity": "sensor.x", "laji": "ovi"}], None), ([{"entity": "binary_sensor.x", "laji": "savu"}], None),
                                                (None, {"sireeni_max_s": 5}), (None, {"poistumisviive_s": "x"})])
def test_kelvottomat_asetukset_hylataan(anturit, asetukset):
    h = valmis()
    with pytest.raises(H.HalytinVirhe):
        h.aseta(T, koodi="1234", anturit=anturit, asetukset=asetukset)


def test_liike_oletuksena_ilman_viivetta_mutta_viive_valittavissa():
    """1.29.0: eteisen liiketunnistimelle saa sisääntuloviiveen; ilman valintaa liike hälyttää heti."""
    h = valmis()
    h.aseta(T, koodi="1234", anturit=[{"entity": "binary_sensor.l", "laji": "liike"},
                                      {"entity": "binary_sensor.eteinen", "laji": "liike", "viive": True}])
    assert h.anturit[0]["viive"] is False and h.anturit[1]["viive"] is True
    h.virita("poissa", T); h.aika(T + 31)
    assert h.anturi("binary_sensor.eteinen", True, T + 50) == [] and h.vaihe == "sisaantulo"
    assert h.pura("1234", T + 60) == []
    h.virita("poissa", T + 100); h.aika(T + 131)
    assert h.anturi("binary_sensor.l", True, T + 150)[0] == ("sireeni", True)


def test_lukko_ja_laskuri_sailyvat_uudelleenkaynnistyksen_yli():
    """1.24.1: HA:n uudelleenkäynnistys = Halytin(talteen()). Lukkoa eikä väärien yritysten laskuria saa nollata."""
    h = valmis()
    h.virita("poissa", T)
    for _ in range(3):
        with pytest.raises(H.HalytinVirhe, match="koodi_vaara"):
            h.pura("0000", T + 1)
    h2 = H.Halytin(h.talteen())
    assert h2.yrityksia == 3
    for _ in range(1):
        with pytest.raises(H.HalytinVirhe, match="koodi_vaara"):
            h2.pura("0000", T + 2)
    with pytest.raises(H.HalytinVirhe, match="halytin_lukittu"):
        h2.pura("0000", T + 2)                                               # viides kaikkiaan, yli käynnistyksen
    h3 = H.Halytin(h2.talteen())
    with pytest.raises(H.HalytinVirhe, match="halytin_lukittu"):
        h3.pura("1234", T + 100)                                             # lukko säilyi
    assert h3.pura("1234", T + 2 + 301) == []


def test_vaara_koodi_virittaessa_tallennetaan_heti():
    """1.24.1: HA-kerros tallentaa myös virityksen hylkäyksen (laskuri muuttui), kuten purun."""
    import ast
    from pathlib import Path
    puu = ast.parse((Path(__file__).parent.parent / "custom_components/klevra/halytin.py").read_text())
    for nimi in ("virita", "pura"):
        f = next(n for n in ast.walk(puu) if isinstance(n, ast.AsyncFunctionDef) and n.name == nimi)
        kasittelijat = [k for n in ast.walk(f) if isinstance(n, ast.Try) for k in n.handlers]
        assert any(isinstance(k.type, ast.Name) and k.type.id == "HalytinVirhe"
                   and "self.tallenna()" in ast.unparse(k) for k in kasittelijat), nimi


def test_lasirikko_ja_vuoto_ovat_kelvollisia_lajeja_1_56_0():
    h = H.Halytin()
    h.lisaa_kayttaja("Niko", "1234", T)
    h.aseta(T, koodi="1234", anturit=[{"entity": "binary_sensor.lasi", "laji": "lasirikko"},
                                      {"entity": "binary_sensor.vuoto_keittio", "laji": "vuoto"}])
    assert [a["laji"] for a in h.anturit] == ["lasirikko", "vuoto"]
    # tuntematon laji hylätään edelleen
    with pytest.raises(H.HalytinVirhe, match="anturi_ei_kelpaa"):
        h.aseta(T, koodi="1234", anturit=[{"entity": "binary_sensor.x", "laji": "palo"}])


def test_lasirikko_valvotaan_kuorisuojassa_vuoto_ei_kuulu_viritykseen():
    h = H.Halytin()
    h.lisaa_kayttaja("Niko", "1234", T)
    h.aseta(T, koodi="1234", anturit=[{"entity": "binary_sensor.lasi", "laji": "lasirikko"},
                                      {"entity": "binary_sensor.vuoto_keittio", "laji": "vuoto"}])
    assert [a["entity"] for a in h._valvotut("kuorisuoja")] == ["binary_sensor.lasi"]
    assert [a["entity"] for a in h._valvotut("poissa")] == ["binary_sensor.lasi"]
    # auki oleva vuotoanturi ei estä kumpaakaan virittämistä
    h.virita("kuorisuoja", T, auki=["binary_sensor.vuoto_keittio"])
    h._purku(T, "Niko")
    h.virita("poissa", T, auki=["binary_sensor.vuoto_keittio"])


def _vuotokoti():
    h = H.Halytin()
    h.lisaa_kayttaja("Niko", "1234", T)
    h.aseta(T, koodi="1234", anturit=[{"entity": "binary_sensor.ovi", "laji": "ovi"},
                                      {"entity": "binary_sensor.vuoto_keittio", "laji": "vuoto"}])
    return h


def test_vuoto_purettuna_ilmoitus_ei_sireenia():
    h = _vuotokoti()
    assert h.tila == "kotona"
    assert h.anturi("binary_sensor.vuoto_keittio", True, T) == [("vuoto", "binary_sensor.vuoto_keittio")]
    assert h.vaihe is None  # ei hälytystilaa, ei sireeniä
    assert h.anturi("binary_sensor.vuoto_keittio", False, T) == []  # palautuminen ei ilmoita


def test_vuoto_viritettyna_ilmoitus_ja_sireeni():
    h = _vuotokoti()
    h.virita("poissa", T)
    h.aika(T + 31)
    toimet = h.anturi("binary_sensor.vuoto_keittio", True, T + 40)
    assert ("vuoto", "binary_sensor.vuoto_keittio") in toimet and ("sireeni", True) in toimet
    assert ("ilmoitus", "binary_sensor.vuoto_keittio") not in toimet  # ei kaksoisilmoitusta «Hälytys»
    # uusi vuoto sireenin soidessa ilmoittaa silti, mutta ei käynnistä sireeniä uudelleen
    assert h.anturi("binary_sensor.vuoto_keittio", True, T + 50) == [("vuoto", "binary_sensor.vuoto_keittio")]


def test_vuoto_poistumisviiveessa_ei_sireenia():
    h = _vuotokoti()
    h.virita("poissa", T)
    assert h.vaihe == "poistuminen"
    assert h.anturi("binary_sensor.vuoto_keittio", True, T + 1) == [("vuoto", "binary_sensor.vuoto_keittio")]


def test_vuoto_toimi_kasitellaan_kriittisena_ilmoituksena():
    """halytin.py tarvitsee Home Assistantin, joten tarkistetaan lähteestä: «vuoto»-toimi → laji halytin (kriittinen), «Vesivuoto»."""
    src = (POLKU.parent / "halytin.py").read_text(encoding="utf-8")
    haara = src[src.index('elif laji == "vuoto"'):src.index('elif laji == "ilmoitus"')]
    assert '"Vesivuoto: "' in haara.replace("💧 ", "") or "Vesivuoto: " in haara
    assert '"laji": "halytin"' in haara


@pytest.mark.parametrize("vaihe", ["sisaantulo", "halytys"])
@pytest.mark.parametrize("koodi", [None, "1234"])
def test_kesken_halytyksen_ei_voi_virittaa_ja_purku_sammuttaa_sireenin(vaihe, koodi):
    h = valmis()
    h.virita("poissa", T)
    h.aika(T + 10_000)
    h.anturi("binary_sensor.etuovi", True, T + 10_001)
    assert h.vaihe == "sisaantulo"
    if vaihe == "halytys":
        assert ("sireeni", True) in h.aika(h.vaihe_asti + 1)
    asti = h.vaihe_asti
    for tila in ("kuorisuoja", "poissa"):
        with pytest.raises(H.HalytinVirhe, match="halytys_kesken"):
            h.virita(tila, T + 10_002, koodi=koodi)
    assert (h.vaihe, h.vaihe_asti, h.tila) == (vaihe, asti, "poissa")
    assert h.pura("1234", T + 10_003) == ([("sireeni", False)] if vaihe == "halytys" else [])
    h.virita("poissa", T + 10_004)   # purun jälkeen viritys toimii taas
