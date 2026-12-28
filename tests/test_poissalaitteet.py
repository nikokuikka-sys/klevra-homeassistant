"""💡 Kotona/Poissa-laitteiden säännöt (lisäosa 1.172.0). Ilman Home Assistantia."""
import json

import pytest

from test_silta import _lataa

P = _lataa("poissalaitteet")
K = _lataa("kotipoissasaannot")
T = 1_765_000_000
TULO = {"paalla": True, "valot": [{"id": "light.eteinen", "kirkkaus": 40}], "pimealla": True, "kuka": "ensimmainen", "sammuu_min": None}


def koti(**a):
    k = K.KotiPoissa()
    k.aseta({"lahtoviive_min": 0, **a})
    return k


def ilm(k, laite, tila, nyt, **x):
    return k.jasen(laite, "Puhelin", tila, nyt, x.get("aika", K.iso(nyt)))[0]


def tulot(toimet):
    return [t for t in toimet if t[0] == "laitteet_tulo"]


def test_vanhat_asetukset_toimivat_taysin_ennallaan():
    k = koti()
    assert k.asetukset["sammutus"] is None and not P.kaytossa(k.asetukset)
    ilm(k, "a", "kotona", T)
    assert ilm(k, "a", "poissa", T + 1) == [("valot_pois", None)]
    assert ilm(k, "a", "kotona", T + 2) == []
    k.aseta({"valot": ["light.a"], "valot_pois": False})
    assert ilm(k, "a", "poissa", T + 3) == []


@pytest.mark.parametrize("a", [{"sammutus": "kaikki"}, {"sammutus": "valitut"}, {"paalla": [{"id": "light.a", "kirkkaus": 20}]}, {"ei_muutu": ["light.a"]}, {"paalla": [{"id": "light.a", "kirkkaus": None}], "valot_pois": False}])
def test_uusi_asetus_vaihtaa_lahdon_toimen(a):
    k = koti(**a)
    ilm(k, "a", "kotona", T)
    assert ilm(k, "a", "poissa", T + 1) == [("laitteet_lahto", None)]


def test_vanhempaan_klevraan_palaaminen_ei_nollaa_asetuksia():
    k = koti(sammutus="valitut", valot=["light.a"], tulo=TULO, lahtoviive_min=25)
    d = json.loads(json.dumps(k.talteen()))
    assert set(d["asetukset"]) == set(K.OLETUKSET) and d["asetukset"]["lahtoviive_min"] == 25
    k2 = K.KotiPoissa(d)
    assert k2.asetukset == k.asetukset
    d["laiteasetukset"]["tulo"], d["laitetila"] = {"rikki": 1}, {"kokeilu": {"id": "x"}, "poissa": [1], "ajastetut": {"light.a": 3}}
    k3 = K.KotiPoissa(d)
    assert k3.asetukset["sammutus"] == "valitut" and k3.asetukset["tulo"] == P.UUDET["tulo"]
    assert k3.laitetila == {"siirtyma": None, "kokeilu": None, "poissa": {}, "ajastetut": {}}


@pytest.mark.parametrize("a,syy,kohde", [
    ({"sammutus": "osa"}, "asetus_ei_kelpaa", None), ({"paalla_pimealla": 1}, "asetus_ei_kelpaa", None),
    ({"paalla": ["light.a"]}, "asetus_ei_kelpaa", None), ({"paalla": [{"id": "climate.a", "kirkkaus": None}]}, "asetus_ei_kelpaa", None),
    ({"ei_muutu": ["lock.ulko"]}, "asetus_ei_kelpaa", None), ({"ei_muutu": ["light.a"] * 101}, "asetus_ei_kelpaa", None),
    ({"tulo": {"paalla": True}}, "asetus_ei_kelpaa", None), ({"tulo": {**TULO, "sammuu_min": 0}}, "asetus_ei_kelpaa", None),
    ({"tulo": {**TULO, "sammuu_min": 241}}, "asetus_ei_kelpaa", None), ({"tulo": {**TULO, "kuka": "kaikki"}}, "asetus_ei_kelpaa", None),
    ({"paalla": [{"id": "light.a", "kirkkaus": 0}]}, "kirkkaus_ei_kelpaa", "light.a"), ({"paalla": [{"id": "light.a", "kirkkaus": 101}]}, "kirkkaus_ei_kelpaa", "light.a"),
    ({"paalla": [{"id": "light.a", "kirkkaus": 5}, {"id": "light.a", "kirkkaus": 9}]}, "laite_kahdesti", "light.a")])
def test_kelvoton_asetus_hylataan_eika_mikaan_muutu(a, syy, kohde):
    k = koti()
    ennen = json.dumps(k.asetukset)
    with pytest.raises(Exception, match=syy) as e:      # moduuli ladataan testeissä kahdesti, joten luokkaa ei verrata
        k.aseta(a)
    assert str(e.value) == syy and getattr(e.value, "kohde", None) == kohde and json.dumps(k.asetukset) == ennen


def test_sama_laite_kahdessa_listassa():
    a = {**P.oletukset(), "valot": ["light.a"], "ei_muutu": ["light.a"]}
    P.ristiriita(a)                                   # sammutus null: valot-listaa ei käytetä uudessa toiminnassa
    with pytest.raises(P.LaiteVirhe, match="laite_kahdesti"):
        P.ristiriita({**a, "sammutus": "valitut"})
    with pytest.raises(P.LaiteVirhe, match="laite_kahdesti"):
        P.ristiriita({**P.oletukset(), "paalla": [{"id": "light.b", "kirkkaus": None}], "ei_muutu": ["light.b"]})


def test_oletukset_eivat_jaa_samaa_oliota():
    P.oletukset()["tulo"]["valot"].append(1)
    assert P.oletukset()["tulo"]["valot"] == []


# ── Saapuminen vain oikeasta siirtymästä ──

def test_saapuminen_vain_puhelimen_vaihdosta():
    k = koti(tulo=TULO)
    assert not tulot(ilm(k, "a", "kotona", T))                      # uusi puhelin ei ole saapuja
    ilm(k, "a", "poissa", T + 1)
    assert k.tila == "poissa"
    assert tulot(ilm(k, "a", "kotona", T + 2))
    assert not tulot(ilm(k, "a", "kotona", T + 3))                  # toisto
    k2 = K.KotiPoissa(json.loads(json.dumps(k.talteen())))
    assert not tulot(ilm(k2, "a", "kotona", T + 4)) and not tulot(k2.aika(T + 5))      # käynnistys


def test_jokainen_ei_laukea_uudesta_puhelimesta_eika_toistosta():
    k = koti(tulo={**TULO, "kuka": "jokainen"})
    ilm(k, "a", "kotona", T)
    assert not tulot(ilm(k, "a", "kotona", T + 1)) and not tulot(ilm(k, "uusi", "kotona", T + 2))
    ilm(k, "a", "poissa", T + 3)
    ilm(k, "uusi", "poissa", T + 3)
    assert not tulot(ilm(k, "kolmas", "kotona", T + 4))


def test_kasin_valittu_kotona_ei_ole_saapuminen():
    k = koti(tulo=TULO)
    ilm(k, "a", "kotona", T)
    ilm(k, "a", "poissa", T + 1)
    assert not tulot(k.kasin("kotona", None, T + 2)) and not tulot(k.aika(T + 3))
    assert not tulot(ilm(k, "a", "kotona", T + 4))                  # ensimmainen: koti oli jo Kotona


def test_ensimmainen_ja_jokainen():
    for kuka, toinen in (("ensimmainen", False), ("jokainen", True)):
        k = koti(tulo={**TULO, "kuka": kuka})
        for x in "ab":
            ilm(k, x, "kotona", T)
        for x in "ab":
            ilm(k, x, "poissa", T + 1)
        assert tulot(ilm(k, "a", "kotona", T + 2))
        assert bool(tulot(ilm(k, "b", "kotona", T + 3))) is toinen, kuka


def test_vanha_tieto_ei_sytyta_valoja():
    for aika, syttyy in ((K.iso(T + 1000 - 599), True), (K.iso(T + 1000 - 601), False), (None, True), ("eilen", False)):
        k = koti(tulo=TULO)
        ilm(k, "a", "kotona", T)
        ilm(k, "a", "poissa", T + 1)
        assert bool(tulot(ilm(k, "a", "kotona", T + 1000, aika=aika))) is syttyy, aika
        assert k.tila == "kotona"


def test_tulo_pois_tai_tyhja_ei_tee_mitaan():
    for t in ({**TULO, "paalla": False}, {**TULO, "valot": []}):
        k = koti(tulo=t)
        ilm(k, "a", "kotona", T)
        ilm(k, "a", "poissa", T + 1)
        assert not tulot(ilm(k, "a", "kotona", T + 2))


# ── Kielletyt nimet: sama taulukko palvelimen testissä (test/poissa-laitteet.mjs) ──
KIELLETYT = ["switch.ulko_ovi", "switch.etuoven_lukko", "switch.autotallin_portti", "switch.halytin", "switch.sireeni", "switch.vesiventtiili", "switch.kiuas", "switch.lammitys", "switch.olohuoneen_lammitin",
             "switch.patteri_makuuhuone", "switch.lamminvesivaraaja", "switch.ilmalampopumppu", "switch.laturi", "switch.autolaturi", "switch.jaakaappi", "switch.pakastin", "switch.front_door_lock", "switch.car_charger", "switch.fridge", "light.kiuas", "light.laturi", "light.lammitys"]
SALLITUT = ["light.ulko_oven_valo", "light.portin_valot", "switch.takan_valo", "switch.kahvinkeitin", "light.olohuone", "light.kaapin_led", "switch.joulukuusi", "light.varaston_valo", "switch.radio", "light.ulko_ovi", "light.kaapin_ovivalo", "switch.ulko_oven_valo", "switch.autotallin_portin_valot", "light.kiukaan_valo"]


@pytest.mark.parametrize("e", KIELLETYT)
def test_kielletty_nimi(e):
    assert P.nimi_kieltaa(e)


@pytest.mark.parametrize("e", SALLITUT)
def test_sallittu_nimi(e):
    assert not P.nimi_kieltaa(e)


def test_kielletty_nayttonimesta():
    assert P.nimi_kieltaa("switch.rele_4", "Kiuas") and P.nimi_kieltaa("switch.rele_4", "Vedenlämmitin") and not P.nimi_kieltaa("switch.rele_4", "Kahvinkeitin")


def test_kirkkauden_vertailu():
    assert P.perilla("paalle", 40, ["on", 102]) and P.perilla("paalle", 40, ["on", 105]) and not P.perilla("paalle", 40, ["on", 255]) and P.perilla("paalle", 40, ["on", None])
    assert P.perilla("pois", None, ["off", None]) and not P.perilla("pois", None, None)
    assert P.sama(["on", 100], ["on", 104]) and not P.sama(["on", 100], ["on", 120]) and not P.sama(["on", 100], ["off", None])
