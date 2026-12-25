"""Kotona/Poissa ja läsnäolo (1.25.0). Ilman Home Assistantia."""
import importlib.util
import pathlib

import pytest

POLKU = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra" / "kotipoissasaannot.py"
spec = importlib.util.spec_from_file_location("kotipoissasaannot", POLKU)
K = importlib.util.module_from_spec(spec)
spec.loader.exec_module(K)

T = 1_765_000_000
MIN = 60


def valmis(**aset):
    k = K.KotiPoissa()
    k.aseta({"lampo_poissa_c": 17, "termostaatit": ["climate.olohuone"], **aset})
    return k


def test_oletus_kotona_ilman_jasenia_ei_automaatiota():
    k = K.KotiPoissa()
    assert k.tila == "kotona" and k.lahde == "oletus" and k.aika(T + 10_000) == []
    assert k.kuvaus()["automaattinen"] is False


def test_joku_kotona_pitaa_kotona_ja_viimeisen_lahto_viiveella():
    k = valmis()
    k.jasen("puhelin-a", "Niko", "kotona", T, K.iso(T))
    k.jasen("puhelin-b", "Teemu", "kotona", T, K.iso(T))
    assert k.jasen("puhelin-a", "Niko", "poissa", T + 1, K.iso(T + 1))[0] == [] and k.tila == "kotona"
    assert k.jasen("puhelin-b", "Teemu", "poissa", T + 2, K.iso(T + 2))[0] == []                # viive kesken
    assert k.aika(T + 2 + 9 * MIN) == [] and k.tila == "kotona"
    toimet = k.aika(T + 2 + 10 * MIN)
    assert k.tila == "poissa" and k.lahde == "lasnaolo"
    assert ("valot_pois", None) in toimet and ("lampo_alas", 17.0) in toimet and ("halytin_poissa", None) not in toimet


def test_viive_nolla_siirtyy_heti_ja_paluu_palauttaa_lammon():
    k = valmis(lahtoviive_min=0)
    k.jasen("a", "Niko", "kotona", T, K.iso(T))
    toimet, _ = k.jasen("a", "Niko", "poissa", T + 5, K.iso(T + 5))
    assert k.tila == "poissa" and ("lampo_alas", 17.0) in toimet
    k.muista("climate.olohuone", 21.5)
    toimet, _ = k.jasen("a", "Niko", "kotona", T + 100, K.iso(T + 100))
    assert k.tila == "kotona" and toimet == [("lampo_palauta", None)]
    assert k.unohda() == {"climate.olohuone": 21.5} and k.muistetut == {}


def test_lampo_muistetaan_vain_kerran():
    k = valmis()
    k.muista("climate.olohuone", 21)
    k.muista("climate.olohuone", 17)                                            # poissaololämpöä ei tallenneta päälle
    assert k.muistetut == {"climate.olohuone": 21.0}


def test_kasin_pysyy_kunnes_jasen_muuttuu():
    k = valmis(lahtoviive_min=0)
    k.jasen("a", "Niko", "kotona", T, K.iso(T))
    k.kasin("poissa", None, T + 1)
    assert k.tila == "poissa" and k.lahde == "kasin"
    assert k.aika(T + 5000) == [] and k.tila == "poissa"                        # Niko yhä kotona, käsin voittaa
    k.jasen("a", "Niko", "kotona", T + 6000, K.iso(T + 6000))                                    # sama tila: ei muutosta
    assert k.tila == "poissa" and k.lahde == "kasin"
    k.jasen("a", "Niko", "poissa", T + 7000, K.iso(T + 7000))
    k.jasen("a", "Niko", "kotona", T + 8000, K.iso(T + 8000))                                    # muutos → automaattinen
    assert k.tila == "kotona" and k.lahde == "lasnaolo"


def test_kasin_kotona_tyhjentaa_paluuajan():
    k = valmis()
    k.kasin("poissa", "2026-12-20T16:00:00+02:00", T)
    assert k.kuvaus()["paluu_aika"] == "2026-12-20T14:00:00+00:00"
    k.kasin("kotona", "2026-12-21T16:00:00Z", T + 1)
    assert k.paluu_aika is None and k.tila == "kotona"


def test_esilammitys_kerran_ennen_paluuta():
    k = valmis(esilammitys_min=120)
    paluu = T + 10 * 3600
    k.kasin("poissa", K.iso(paluu), T)
    k.muista("climate.olohuone", 21)
    assert k.aika(paluu - 121 * MIN) == []
    assert k.aika(paluu - 120 * MIN) == [("lampo_palauta", None)]
    k.unohda()
    assert k.aika(paluu - 60 * MIN) == [] and k.esilammitetty


def test_halytin_ja_valot_asetuksista():
    k = valmis(halytin_poissa=True, valot_pois=False, lampo_poissa_c=None)
    toimet = k.kasin("poissa", None, T)
    assert toimet == [("halytin_poissa", None)]


@pytest.mark.parametrize("aset", [
    {"tuntematon": 1}, {"lahtoviive_min": 121}, {"lahtoviive_min": -1}, {"lahtoviive_min": 1.5}, {"lahtoviive_min": True},
    {"esilammitys_min": 721}, {"lampo_poissa_c": 4}, {"lampo_poissa_c": 26}, {"lampo_poissa_c": "17"},
    {"valot": ["climate.x"]}, {"valot": "light.x"}, {"termostaatit": ["light.x"]}, {"valot_pois": "kyllä"},
    {"valot": ["light.a b"]},
])
def test_kelvottomat_asetukset_hylataan(aset):
    k = valmis()
    ennen = dict(k.asetukset)
    with pytest.raises(K.KotiPoissaVirhe, match="asetus_ei_kelpaa"):
        k.aseta(aset)
    assert k.asetukset == ennen


@pytest.mark.parametrize("laite", ["", "a" * 65, "a b", "ä", "../x", None, 5])
def test_kelvoton_laite_id_hylataan(laite):
    with pytest.raises(K.KotiPoissaVirhe, match="laite_ei_kelpaa"):
        K.KotiPoissa().jasen(laite, "Niko", "kotona", T, K.iso(T))


def test_kelvoton_tila_ja_paluu_hylataan():
    k = valmis()
    with pytest.raises(K.KotiPoissaVirhe, match="tila_ei_kelpaa"):
        k.jasen("a", "Niko", "ulkona", T)
    with pytest.raises(K.KotiPoissaVirhe, match="tila_ei_kelpaa"):
        k.kasin("lomalla", None, T)
    with pytest.raises(K.KotiPoissaVirhe, match="paluu_aika_ei_kelpaa"):
        k.kasin("poissa", "huomenna", T)


def test_ei_sijaintia_kuvauksessa_eika_talteen():
    k = valmis()
    k.jasen("a", "Niko" * 20, "kotona", T, K.iso(T))
    d = k.talteen()
    kuvaus = k.kuvaus()
    assert set(kuvaus) == {"tila", "lahde", "muutettu", "paluu_aika", "automaattinen", "jasenet", "asetukset", "viimeisin"}
    assert set(kuvaus["jasenet"][0]) == {"id", "nimi", "tila", "muutettu"} and len(kuvaus["jasenet"][0]["nimi"]) == 40
    assert set(d["jasenet"]["a"]) == {"nimi", "tila", "muutettu", "tapahtui", "varma"}      # ei sijaintia


def test_talteen_ja_lataus():
    k = valmis(lahtoviive_min=0)
    k.jasen("a", "Niko", "kotona", T, K.iso(T))
    k.jasen("a", "Niko", "poissa", T + 1, K.iso(T + 1))
    k.muista("climate.olohuone", 20)
    k2 = K.KotiPoissa(k.talteen())
    assert k2.tila == "poissa" and k2.muistetut == {"climate.olohuone": 20.0} and k2.asetukset["lampo_poissa_c"] == 17.0
    assert k2.jasen("a", "Niko", "kotona", T + 2, K.iso(T + 2))[0] == [("lampo_palauta", None)]


def test_jasenia_enintaan_20():
    k = K.KotiPoissa()
    for i in range(20):
        k.jasen(f"p{i}", "x", "kotona", T, K.iso(T))
    with pytest.raises(K.KotiPoissaVirhe, match="liikaa_jasenia"):
        k.jasen("p20", "x", "kotona", T, K.iso(T))


def test_paluu_kotiin_ei_pura_halytinta():
    """🔴 Tietoturva (pääkoodarin kysymys 15.12.): puhelimen sijainti ei ole avain. Paluu kotiin (läsnäolo tai käsin
    Kotona) ei koskaan tuota hälyttimen toimintoa; ainoa hälytintoimi on viritys Poissa-tilaan."""
    k = valmis(halytin_poissa=True, lahtoviive_min=0)
    k.jasen("a", "Niko", "kotona", T, K.iso(T))
    lahto, _ = k.jasen("a", "Niko", "poissa", T + 5, K.iso(T + 5))
    assert ("halytin_poissa", None) in lahto + k.aika(T + 10)
    paluu, _ = k.jasen("a", "Niko", "kotona", T + 3600, K.iso(T + 3600))
    kasin = k.kasin("kotona", None, T + 3700)
    kaikki = paluu + kasin + k.aika(T + 3800)
    assert k.tila == "kotona" and not any(t[0].startswith("halytin") for t in kaikki)


def test_ha_kerros_ei_pura_halytinta():
    """Lähdetarkistus: kotipoissa.py ei kutsu hälyttimen purkua missään."""
    from pathlib import Path
    lahde = (Path(__file__).parent.parent / "custom_components/klevra/kotipoissa.py").read_text()
    assert ".pura(" not in lahde and "disarm" not in lahde and "alarm_disarm" not in lahde


# ── Tapahtuma-aika ja jäsenen poisto (Home 1 25.12.2026) ─────────────────────

def _ilm(k, laite, tila, nyt, tapahtui="sama"):
    return k.jasen(laite, "Niko", tila, nyt, K.iso(nyt) if tapahtui == "sama" else tapahtui)[0]


def test_poissa_ilman_luotettavaa_aikaa_ei_siirra_kotia_poissa():
    for aika in (None, "", "eilen", 12, K.iso(T + 4000), K.iso(T - 13 * 3600)):
        k = valmis(halytin_poissa=True, lahtoviive_min=0)
        _ilm(k, "a", "kotona", T)
        toimet = _ilm(k, "a", "poissa", T + 5, aika) + k.aika(T + 3600)
        assert toimet == [] and k.tila == "kotona", aika
        # sama tila uudelleen luotettavalla ajalla → lähtö hyväksytään
        assert ("halytin_poissa", None) in _ilm(k, "a", "poissa", T + 3700) + k.aika(T + 3800)


def test_vanha_poissa_ei_syrjayta_uudempaa_kasin_kotona():
    k = valmis(halytin_poissa=True, lahtoviive_min=0)
    _ilm(k, "a", "kotona", T)
    k.kasin("kotona", None, T + 600)                                    # tila ei vaihdu, mutta valinta on uudempi
    toimet = _ilm(k, "a", "poissa", T + 700, K.iso(T + 300)) + k.aika(T + 900)
    assert toimet == [] and k.tila == "kotona" and k.lahde == "kasin"
    # valinnan JÄLKEEN tapahtunut lähtö väistää käsin asetuksen kuten ennen
    _ilm(k, "a", "kotona", T + 1000)
    assert ("halytin_poissa", None) in _ilm(k, "a", "poissa", T + 1100) and k.tila == "poissa"


def test_kasin_valinnan_aika_sailyy_tallennuksessa():
    k = valmis(lahtoviive_min=0)
    _ilm(k, "a", "kotona", T)
    k.kasin("kotona", None, T + 600)
    k2 = K.KotiPoissa(k.talteen())
    assert _ilm(k2, "a", "poissa", T + 700, K.iso(T + 300)) == [] and k2.tila == "kotona"


def test_myohassa_perille_tullut_vanhempi_tapahtuma_ohitetaan():
    k = valmis(lahtoviive_min=0)
    _ilm(k, "a", "kotona", T + 500)
    assert _ilm(k, "a", "poissa", T + 600, K.iso(T + 100)) == [] and k.jasenet["a"]["tila"] == "kotona"
    assert k.aika(T + 900) == [] and k.tila == "kotona"


def test_poista_jasen_ei_aja_toimia_ennen_seuraavaa_ilmoitusta():
    k = valmis(halytin_poissa=True, lahtoviive_min=0)
    _ilm(k, "vanha", "kotona", T)
    _ilm(k, "a", "kotona", T)
    _ilm(k, "a", "poissa", T + 5)
    k.poista_jasen("vanha")
    assert k.aika(T + 3600) == [] and k.tila == "kotona" and set(k.jasenet) == {"a"}
    assert K.KotiPoissa(k.talteen()).aika(T + 3600) == []                # säilyy uudelleenkäynnistyksessä
    # aikaa vailla oleva uusinta ei riitä, luotettava ilmoitus riittää
    assert _ilm(k, "a", "poissa", T + 4000, None) == [] and k.tila == "kotona"
    assert ("halytin_poissa", None) in _ilm(k, "a", "poissa", T + 4100) and k.tila == "poissa"


def test_poista_jasen_kun_muita_kotona_tai_tuntematon():
    k = valmis(lahtoviive_min=0)
    _ilm(k, "a", "kotona", T)
    _ilm(k, "b", "kotona", T)
    k.poista_jasen("b")
    assert k.odota_ilmoitusta is False
    for x in ("b", "ei-ole", None, 5):
        with pytest.raises(K.KotiPoissaVirhe, match="jasenta_ei_ole"):
            k.poista_jasen(x)


def test_yli_5_min_vanha_tai_ajaton_poissa_ei_virita_eika_aja_toimia():
    """Pääkoodari 2, 25.12.: puhelimen katkon jälkeen perille tullut vanha «poissa»."""
    for ika in (301, 6 * 60, 3600, 11 * 3600, None):
        k = valmis(halytin_poissa=True, lahtoviive_min=0)
        _ilm(k, "a", "kotona", T)
        nyt = T + 12 * 3600
        aika = None if ika is None else K.iso(nyt - ika)
        toimet = _ilm(k, "a", "poissa", nyt, aika) + k.aika(nyt + 600) + k.aika(nyt + 86400)
        assert toimet == [] and k.tila == "kotona", ika
    # 4 min 59 s vanha on vielä tuore
    k = valmis(halytin_poissa=True, lahtoviive_min=0)
    _ilm(k, "a", "kotona", T)
    assert ("halytin_poissa", None) in _ilm(k, "a", "poissa", T + 1000, K.iso(T + 701))


def test_vanha_kotona_kelpaa():
    k = valmis(lahtoviive_min=0)
    _ilm(k, "a", "kotona", T)
    _ilm(k, "a", "poissa", T + 10)
    assert k.tila == "poissa"
    _ilm(k, "a", "kotona", T + 8000, K.iso(T + 4000))
    assert k.tila == "kotona"
