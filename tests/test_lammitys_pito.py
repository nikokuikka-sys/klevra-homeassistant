"""Lämmityksen aikataulun pito (30.12.2026): Poissa-tilan lämmönpudotus ei kumoudu. Säännöt ilman Home Assistantia; molemmat säännöt yhdessä
oikealla Home Assistantilla: tests_ha/test_poissa_lammitys_ha.py."""
import json

from test_lammitys_kasin import EID, H, L, T, Tila, alku, kierros, laite


def test_kuusi_tuntia_pidossa_ei_yhtaan_komentoa_ja_vapautus_yhden():
    a, d = alku(kesto=6 * H), Tila()
    kierros(a, d, T + 1)
    kierros(a, d, T + 31)
    assert a.pida(EID, "poissa", 17.0, d(EID), T + 60) == 17.0
    d.l["temperature"] = 17.0
    for s in range(90, 5 * H, 30):                              # jaksot vaihtuvat tunnin, 2 h:n ja 4 h:n kohdalla
        if s == 3 * H:
            a.aseta(EID, "home_x", 2, L.iso(T + 6 * H), [{"alku": L.iso(T), "tila": "lammitys", "tavoite": 24.0}], d(EID), T + s)
        assert kierros(a, d, T + s) == []
    assert a.kuvaus(T + 5 * H)["aikataulut"][0]["pito"] == {"syy": "poissa", "alkaen": L.iso(T + 60)}
    assert a.vapauta(EID, 22.0, d(EID), T + 5 * H) == ([], True)
    assert kierros(a, d, T + 5 * H) == [("lampo", EID, 24.0)]   # lämmitystila on jo päällä
    assert kierros(a, d, T + 5 * H + 30) == [] and "pito" not in a.kuvaus(T + 5 * H + 30)["aikataulut"][0]


def test_pidon_tavoite_on_vahintaan_5_astetta_ja_laitteen_rajoissa():
    a = L.LammitysAikataulut()
    assert a.pida(EID, "poissa", 2.0, {**laite(), "min_temp": None, "max_temp": None}, T) == 5.0    # jäätymissuoja
    assert a.pida(EID, "poissa", 5.0, laite(), T) == 16.0                                            # laitteen alaraja 16
    assert a.pida(EID, "poissa", 40.0, laite(), T) == 28.0
    assert a.pida("water_heater.varaaja", "poissa", 17.0, laite(), T) is None                       # käyttövesi ei saa pitoa
    assert a.pida(EID, "poissa", 17.0, None, T) is None and a.pida("switch.x", "poissa", 17.0, laite(), T) is None
    assert set(a.pidot) == {EID}


def test_pito_ilman_aikataulua_sailyy_levylla_ja_rikkinainen_rivi_jaa_pois():
    a = L.LammitysAikataulut()
    a.pida(EID, "poissa", 17.0, laite(), T)
    levy = json.loads(json.dumps(a.talteen()))
    b = L.LammitysAikataulut(levy)
    assert b.pidot == a.pidot and b.a == {}
    levy["pidot"].update({"climate.rikki": {"syy": "poissa"}, "water_heater.varaaja": dict(levy["pidot"][EID]), "ei entiteetti": dict(levy["pidot"][EID])})
    assert set(L.LammitysAikataulut(levy).pidot) == {EID}
    assert L.LammitysAikataulut({"aikataulut": {}, "pidot": "rikki"}).pidot == {}
    # Aikataulu, joka saapuu pidon aikana, ei aja komentoa.
    b.aseta(EID, "home_x", 1, L.iso(T + 5 * H), [{"alku": L.iso(T), "tila": "lammitys", "tavoite": 22.0}], laite(temperature=17.0), T + 60)
    assert b.tick(T + 90, Tila(laite(temperature=17.0))) == []


def test_vanha_tallenne_ilman_pitoja_toimii_kuten_ennen():
    a, d = alku(), Tila()
    kierros(a, d, T + 1)
    levy = json.loads(json.dumps(a.talteen()))
    del levy["pidot"]
    b = L.LammitysAikataulut(levy)
    assert b.pidot == {} and kierros(b, d, T + H + 1) == [("hvac", EID, "heat"), ("lampo", EID, 21.0)]


def test_vapautus_ilman_pitoa_ei_ota_laitetta_kotona_poissa_saannolta():
    """Ei aikataulua: Kotona/Poissa palauttaa itse. Tauolla oleva aikataulu: samoin (käyttäjän valinta on voimassa, aikataulu ei komenna)."""
    a = L.LammitysAikataulut()
    assert a.vapauta(EID, 21.0, laite(), T) == ([], False)
    a, d = alku(), Tila()
    kierros(a, d, T + 1)
    kierros(a, d, T + 31)
    d.l["temperature"] = 25.0
    kierros(a, d, T + 200)
    assert a.a[EID]["tauko_asti"] and a.vapauta(EID, 21.0, d(EID), T + 300) == ([], False)
