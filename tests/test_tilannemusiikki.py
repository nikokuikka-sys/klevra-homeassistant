"""🎵 Musiikki tilanteessa: säännöt ilman Home Assistantia (tilannemusiikki.py)."""
import sys

import pytest

from test_silta import _lataa

_lataa("suojatut")
MA = _lataa("musiikkiajastus")
TM, K, S = _lataa("tilannemusiikki"), _lataa("kytkinkohteet"), _lataa("skeneajastus")
AjastusVirhe, Musiikkiajastus = MA.AjastusVirhe, MA.Musiikkiajastus


@pytest.fixture(autouse=True)
def omat_moduulit(monkeypatch):
    """Muut testitiedostot lataavat samat moduulit uudelleen, ja skeneajastus tuo nämä vasta käytössä."""
    for m in (MA, TM):
        monkeypatch.setitem(sys.modules, m.__name__, m)

OLO, KEI, YLA = "media_player.olohuone", "media_player.keittio", "media_player.ylakerta"
SOITA = {"teko": "soita", "lista": {"uri": "spotify://playlist/listaB0000000001", "nimi": "Ilta"}, "kohteet": [{"id": OLO, "taso": 25}]}


def test_oletukset_ja_pysaytys():
    assert TM.puhdista(None) is None
    assert TM.puhdista(SOITA) == {**SOITA, "sekoita": True, "voimistuu": True, "uudelleen": True}
    assert TM.puhdista({"teko": "pysayta"}) == {"teko": "pysayta", "kohteet": None}
    assert TM.puhdista({"teko": "pysayta", "kohteet": [OLO, KEI, OLO]})["kohteet"] == [KEI, OLO]


@pytest.mark.parametrize("m", [[], {}, {"teko": "aloita"}, {**SOITA, "kohteet": []}, {**SOITA, "lista": {"uri": "http://x"}}, {**SOITA, "kohteet": [{"id": "light.x", "taso": 5}]},
                               {**SOITA, "uudelleen": 1}, {"teko": "pysayta", "kohteet": []}, {"teko": "pysayta", "kohteet": ["light.x"]}, {"teko": "pysayta", "kohteet": [{"id": OLO}]}])
def test_kelvoton_hylataan(m):
    with pytest.raises(AjastusVirhe):
        TM.puhdista(m)


@pytest.mark.parametrize(("ryhma", "pois", "tulos"), [([OLO], {OLO}, "kaikki"), ([OLO, KEI], {OLO, KEI}, "kaikki"), ([OLO, KEI], {KEI}, "irrota"), ([OLO, KEI, YLA], {OLO}, "siirra"), ([OLO], {KEI}, "ei")])
def test_ryhma_jatkaa_muualla(ryhma, pois, tulos):
    tapa, hiljenee, jatkaa = TM.jaa_ryhma(ryhma, pois)
    assert tapa == tulos and set(hiljenee) == set(ryhma) & pois and set(jatkaa) == set(ryhma) - pois


def test_soitto_sailyy_levylla():
    a = TM.ajastukseksi(41, TM.puhdista(SOITA))
    r = {"aika": 1.0, "kohteet": [OLO], "jono": ["q1"], "laji": "musiikki", "syy": None, "ei_vastaa": []}
    m = Musiikkiajastus({"kesken": {TM.avain(41): {"aika": 1.0, "ajastus": a, "laji": "musiikki"}}, "tilanteet": {"41": r, "42": {**r, "jono": None}, "a b": r, "43": 5}})
    assert m.kesken[TM.avain(41)]["ajastus"]["tilanne"] == "41" and m.tilanteet == {"41": r} and Musiikkiajastus(m.talteen()).tilanteet == {"41": r}


def test_jaon_tarkistus_nakee_kaikki():
    assert TM.kaiuttimet(SOITA) == [OLO] and TM.kaiuttimet({"kohteet": [KEI, {"id": None}, 5]}) == [KEI, "None", "5"] and TM.kaiuttimet(None) == []


def test_sammuta_ja_musiikki():
    v = {"huoneet": None, "pois": [], "palautus_min": 60}
    assert K.tarkista_valot(v) == v == K.tarkista_valot({**v, "musiikki": False}) and K.tarkista_valot({**v, "musiikki": True}) == {**v, "musiikki": True}
    with pytest.raises(K.KohdeVirhe):
        K.tarkista_valot({**v, "musiikki": "kyllä"})
    s = K.tarkista({"nimi": "x", "kohde": K.VALOT, "valot": {**v, "musiikki": True}, "laukaisimet": [{"laite_id": "l", "kanava": 1, "komento": "on", "teko": "sammuta"}]}, lambda _l: "00:11:22:33:44:55:66:77")
    luettu = K.lue(K.rivi(s))
    assert luettu["valot"]["musiikki"] is True and luettu["muokattu"] is False


def test_ajastettu_tilanne_kantaa_musiikin():
    t = {"id": 5, "nimi": "Ilta", "paivat": [0], "alku": {"laji": "kello", "kello": "18:00"}, "toiminnot": []}
    assert "musiikki" not in S.puhdista([t])[0] and S.puhdista([{**t, "musiikki": SOITA}])[0]["musiikki"]["teko"] == "soita"
    with pytest.raises(S.SkeneVirhe):
        S.puhdista([{**t, "musiikki": {"teko": "x"}}])
    a = S.SkeneAjastus()
    a.aseta_sisalto({**t, "musiikki": SOITA})
    from datetime import datetime
    assert S.SkeneAjastus(a.talteen()).kasin(5, "alku", datetime(2026, 12, 29))["musiikki"]["teko"] == "soita"
