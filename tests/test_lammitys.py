"""Lämmityksen aikataulu kotona (1.55.0, HALLINTA_VERSIO 33). Ilman Home Assistantia."""
import importlib.util
import pathlib
import re

import pytest

KANSIO = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra"
spec = importlib.util.spec_from_file_location("lammitysaikataulu", KANSIO / "lammitysaikataulu.py")
L = importlib.util.module_from_spec(spec)
spec.loader.exec_module(L)

T = 1_765_000_000
H = 3600
EID = "climate.ilmalampopumppu"
LAITE = {"domain": "climate", "tila": "auto", "temperature": 21.0, "min_temp": 16, "max_temp": 26,
         "hvac_modes": ["off", "heat", "auto"], "preset_modes": ["eco", "comfort"], "preset_mode": "comfort"}


def aika(s):
    return L.iso(T + s)


def jaksot(*kolmikot):
    return [{"alku": aika(a), "tila": t, **({} if v is None else {"tavoite": v})} for a, t, v in kolmikot]


def uusi(laite=LAITE):
    return L.LammitysAikataulut(), (lambda eid: laite)


def aseta(a, laite=LAITE, versio=5, asti=2 * H, jakso=None, eid=EID):
    return a.aseta(eid, "kh-1", versio, aika(asti), jakso or jaksot((0, "lammitys", 23), (H, "valmius", None)), laite, T)


def test_kuuden_tunnin_katto_leikkaa_voimassaolon():
    a, _ = uusi()
    r = aseta(a, asti=10 * H)
    assert r["voimassa_asti"] == T + 6 * H and a.a[EID]["voimassa_asti"] == T + 6 * H


def test_mennyt_voimassa_asti_ja_liian_monta_jaksoa_hylataan():
    a, _ = uusi()
    with pytest.raises(L.LammitysVirhe, match="voimassa_asti_mennyt"):
        aseta(a, asti=-60)
    with pytest.raises(L.LammitysVirhe, match="jaksot_ei_kelpaa"):
        aseta(a, jakso=jaksot(*[(i * 900, "lammitys", 22) for i in range(25)]))
    aseta(a, jakso=jaksot(*[(i * 900, "lammitys", 22) for i in range(24)]))   # 24 menee


def test_entiteetti_domain_ja_olemassaolo():
    a, _ = uusi()
    for vaara in ("light.olohuone", "switch.x", "climate", "climate.ö", None, 5):
        with pytest.raises(L.LammitysVirhe, match="entiteetti_ei_kelpaa"):
            aseta(a, eid=vaara)
    with pytest.raises(L.LammitysVirhe, match="entiteettia_ei_loydy"):
        a.aseta(EID, "kh-1", 1, aika(H), jaksot((0, "lammitys", 22)), None, T)
    aseta(a, eid="water_heater.varaaja", laite={**LAITE, "domain": "water_heater"})


def test_tila_ja_tavoite_rajat():
    a, _ = uusi()
    with pytest.raises(L.LammitysVirhe, match="tila_ei_kelpaa"):
        aseta(a, jakso=jaksot((0, "jaahdytys", 22)))
    with pytest.raises(L.LammitysVirhe, match="tavoite_rajan_ulkopuolella"):
        aseta(a, jakso=jaksot((0, "lammitys", 30)))
    with pytest.raises(L.LammitysVirhe, match="tavoite_rajan_ulkopuolella"):
        aseta(a, jakso=jaksot((0, "lammitys", 10)))
    with pytest.raises(L.LammitysVirhe, match="tavoite_ei_kelpaa"):
        aseta(a, jakso=[{"alku": aika(0), "tila": "lammitys", "tavoite": "22"}])
    with pytest.raises(L.LammitysVirhe, match="jaksot_ei_kelpaa"):   # ei nousevassa järjestyksessä
        aseta(a, jakso=jaksot((H, "lammitys", 22), (0, "valmius", None)))


def test_versiohylkays_pienempi_hylataan_sama_ja_suurempi_korvaa():
    a, _ = uusi()
    aseta(a, versio=5)
    with pytest.raises(L.LammitysVirhe, match="vanhentunut_versio"):
        aseta(a, versio=4)
    aseta(a, versio=5)
    aseta(a, versio=6)
    assert a.a[EID]["versio"] == 6


def test_jakson_vaihtuessa_komento_ja_alkuperainen_tila_talteen_kerran():
    a, laite = uusi()
    aseta(a, jakso=jaksot((0, "lammitys", 23), (H, "valmius", None)))
    t = a.tick(T + 10, laite)
    assert t == [("hvac", EID, "heat"), ("lampo", EID, 23.0)]
    assert a.a[EID]["talteen"] == {"hvac_mode": "auto", "temperature": 21.0, "preset_mode": "comfort"}
    assert a.tick(T + 20, laite) == []                                        # sama jakso ei toistu
    # laite on nyt aikataulun tilassa; toinen jakso EI ylikirjoita alkuperäistä
    muuttunut = {**LAITE, "tila": "heat", "temperature": 23.0, "preset_mode": None}
    t2 = a.tick(T + H + 1, lambda e: muuttunut)
    assert t2 == [("preset", EID, "eco")]
    assert a.a[EID]["talteen"]["hvac_mode"] == "auto" and a.a[EID]["talteen"]["temperature"] == 21.0


def test_vanheneminen_palauttaa_talteen_otetun_tilan_ja_poistaa_aikataulun():
    a, laite = uusi()
    aseta(a, asti=2 * H)
    a.tick(T + 10, laite)
    t = a.tick(T + 2 * H, laite)
    assert t == [("hvac", EID, "auto"), ("lampo", EID, 21.0), ("preset", EID, "comfort")]
    assert a.a == {}
    assert a.tick(T + 3 * H, laite) == []


def test_poisto_palauttaa_ja_ilman_entiteettia_poistaa_kaikki():
    a, laite = uusi()
    aseta(a)
    aseta(a, eid="climate.toinen")
    a.tick(T + 10, laite)
    t = a.poista(EID)
    assert ("hvac", EID, "auto") in t and EID not in a.a and "climate.toinen" in a.a
    a.poista()
    assert a.a == {}
    assert a.poista("climate.ei_ole") == []          # ei aikataulua → ei toimia
    with pytest.raises(L.LammitysVirhe, match="entiteetti_ei_kelpaa"):
        a.poista("light.x")


def test_poisto_ilman_ajettua_komentoa_ei_koske_laitteeseen():
    a, _ = uusi()
    aseta(a, jakso=jaksot((H, "lammitys", 22)))       # alkaa vasta tunnin päästä
    assert a.poista(EID) == []


def test_pois_tila_vain_jos_laite_tukee():
    a, _ = uusi()
    aseta(a, jakso=jaksot((0, "pois", None)))
    assert a.tick(T + 1, lambda e: LAITE) == [("hvac", EID, "off")]
    b, _ = uusi()
    aseta(b, jakso=jaksot((0, "pois", None)))
    ei_off = {**LAITE, "hvac_modes": ["heat", "auto"]}
    assert b.tick(T + 1, lambda e: ei_off) == [] and b.a[EID]["virhe"] == "pois_ei_tueta"


def test_valmius_ilman_ecoa_laskee_pienimpaan_sallittuun_tavoitteeseen():
    a, _ = uusi()
    aseta(a, jakso=jaksot((0, "valmius", None)))
    ei_eco = {**LAITE, "preset_modes": []}
    assert a.tick(T + 1, lambda e: ei_eco) == [("lampo", EID, 16)]


def test_varaaja_water_heater():
    wh = {"domain": "water_heater", "tila": "eco", "temperature": 50.0, "min_temp": 35, "max_temp": 65, "hvac_modes": ["eco", "off"], "preset_modes": []}
    a, _ = uusi()
    a.aseta("water_heater.vv", "kh-2", 1, aika(2 * H), jaksot((0, "lammitys", 60), (H, "pois", None)), wh, T)
    assert a.tick(T + 1, lambda e: wh) == [("wh_lampo", "water_heater.vv", 60.0)]
    assert a.tick(T + H, lambda e: wh) == [("wh_lampo", "water_heater.vv", 55.0)]      # 🔴 ei sammutusta, vaikka laite tukee sitä
    assert a.tick(T + 2 * H, lambda e: wh) == [("wh_lampo", "water_heater.vv", 50.0)]  # toimintatilaan ei koskettu, joten sitä ei palauteta


def test_kayttovesi_water_heaterille_asettaa_kayttoveden_lampotilan_ja_climatelle_ohitetaan():
    wh = {"domain": "water_heater", "tila": "eco", "temperature": 50.0, "min_temp": 35, "max_temp": 65, "hvac_modes": ["eco"], "preset_modes": []}
    a, _ = uusi()
    a.aseta("water_heater.vv", "kh-kv", 1, aika(2 * H), jaksot((0, "kayttovesi", 58), (H, "pois", None)), wh, T)
    assert a.tick(T + 1, lambda e: wh) == [("wh_lampo", "water_heater.vv", 58.0)]
    # pois ilman off-tilaa → 55 °C, ei laitteen pienin tavoite (35)
    assert a.tick(T + H, lambda e: wh) == [("wh_lampo", "water_heater.vv", 55.0)]
    b, laite = uusi()
    aseta(b, jakso=jaksot((0, "kayttovesi", 22)))
    assert b.tick(T + 1, laite) == [] and b.a[EID]["virhe"] == "kayttovesi_ei_climatelle"
    c, _ = uusi()
    c.aseta("water_heater.vv", "kh-kv", 1, aika(H), jaksot((0, "kayttovesi", None)), wh, T)
    assert c.tick(T + 1, lambda e: wh) == [] and c.a["water_heater.vv"]["virhe"] == "tavoite_puuttuu"


@pytest.mark.parametrize("tila", ["pois", "valmius"])
@pytest.mark.parametrize("tilat", [[], ["eco", "off"]])
@pytest.mark.parametrize("min_t,max_t,odotus", [(10, 60, 55.0), (None, None, 55.0), (35, 55, 55.0), (58, 65, 58.0), (10, 54, None)])
def test_kayttovesi_pois_ja_valmius_pitavat_55_eika_sammuta(tila, tilat, min_t, max_t, odotus):
    wh = {"domain": "water_heater", "tila": "x", "temperature": 57.0, "min_temp": min_t, "max_temp": max_t, "hvac_modes": tilat, "preset_modes": []}
    a, _ = uusi()
    a.aseta("water_heater.vv", "kh-kv", 1, aika(H), jaksot((0, tila, None)), wh, T)
    toimet = a.tick(T + 1, lambda e: wh)
    if odotus is None:   # laite ei yllä 55 asteeseen → ei komentoa
        assert toimet == [] and a.a["water_heater.vv"]["virhe"] == "laitteen_max_alle_55"
    else:
        assert toimet == [("wh_lampo", "water_heater.vv", odotus)]


VESI = "water_heater.vv"


def vesi(tila="eco", t=57.0):
    return {"domain": "water_heater", "tila": tila, "temperature": t, "min_temp": 35, "max_temp": 65, "hvac_modes": ["eco", "off"], "preset_modes": []}


def test_kayttajan_sammuttamaan_kayttoveteen_ei_kosketa_koko_aikataulun_aikana():
    a, _ = uusi()
    a.aseta(VESI, "kh-kv", 1, aika(3 * H), jaksot((0, "kayttovesi", 58), (H, "pois", None)), vesi("off"), T)
    for s in range(1, 3 * H + 120, 30):
        assert a.tick(T + s, lambda e: vesi("off")) == []
    assert a.a == {}


def test_kesken_aikataulun_sammutettu_pysyy_pois_ja_jatkuu_kun_kayttaja_kytkee_paalle():
    a, _ = uusi()
    a.aseta(VESI, "kh-kv", 1, aika(3 * H), jaksot((0, "kayttovesi", 58), (H, "pois", None)), vesi(t=50.0), T)
    assert a.tick(T + 1, lambda e: vesi(t=50.0)) == [("wh_lampo", VESI, 58.0)]
    assert a.tick(T + 600, lambda e: vesi("off", 58.0)) == [] and a.tick(T + H + 1, lambda e: vesi("off", 58.0)) == []
    a = L.LammitysAikataulut(__import__("json").loads(__import__("json").dumps(a.talteen())))   # käynnistys ei muuta käyttäjän sammutusta
    a.aseta(VESI, "kh-kv", 2, aika(3 * H), jaksot((0, "pois", None)), vesi("off", 58.0), T + H + 60)
    assert a.tick(T + H + 90, lambda e: vesi("off", 58.0)) == []
    assert a.tick(T + H + 120, lambda e: vesi(t=58.0)) == [("wh_lampo", VESI, 55.0)]   # käyttäjä kytki päälle
    assert a.tick(T + 3 * H, lambda e: vesi(t=55.0)) == [("wh_lampo", VESI, 58.0)]


def test_sammutettua_kayttovetta_ei_palauteta_poistossa_eika_vanhenemisessa():
    for vanhenee in (True, False):
        a, _ = uusi()
        a.aseta(VESI, "kh-kv", 1, aika(H), jaksot((0, "kayttovesi", 58)), vesi(t=50.0), T)
        a.tick(T + 1, lambda e: vesi(t=50.0))
        pois = lambda e: vesi("off", 58.0)   # sammutettu edellisen kierroksen jälkeen
        assert (a.tick(T + H, pois) if vanhenee else a.poista(VESI, laite_fn=pois)) == []
    b, _ = uusi()
    b.aseta(VESI, "kh-kv", 1, aika(H), jaksot((0, "kayttovesi", 58)), vesi(t=50.0), T)
    b.tick(T + 1, lambda e: vesi(t=50.0))
    assert b.poista(VESI, laite_fn=lambda e: vesi(t=58.0)) == [("wh_lampo", VESI, 50.0)]


def vanha_tallenne(tila="eco", ajettu=0, jakso="pois"):
    """1.187.0:n tallenne: jakso pois on ajettu, eikä rivillä ole tämän version merkkiä."""
    return {"aikataulut": {VESI: {"kh": "kh-kv", "versio": 1, "voimassa_asti": T + 2 * H, "jaksot": [{"alku": T, "tila": jakso, "tavoite": None}, {"alku": T + H, "tila": "kayttovesi", "tavoite": 58.0}],
                                  "talteen": {"hvac_mode": tila, "temperature": 50.0, "preset_mode": None}, "ajettu": ajettu, "virhe": None, "odotettu": None}}}


def test_vanhan_version_sammuttama_kayttovesi_kaynnistetaan_kerran():
    a = L.LammitysAikataulut(vanha_tallenne(ajettu=1))   # myös, kun pois-jakson jälkeen on jo menossa seuraava jakso
    assert a.tick(T + 10, lambda e: vesi("off")) == [("wh_tila", VESI, "eco")]
    assert a.tick(T + 40, lambda e: vesi("off")) == []
    a = L.LammitysAikataulut(__import__("json").loads(__import__("json").dumps(a.talteen())))
    a.aseta(VESI, "kh-kv", 2, aika(2 * H), jaksot((0, "pois", None)), vesi("off"), T + 60)   # yritys säilyy käynnistyksen ja uuden version yli
    assert a.tick(T + 70, lambda e: vesi("off")) == []
    assert a.tick(T + 10 + L.OMA_OFF_VALI_S, lambda e: vesi("off")) == [("wh_tila", VESI, "eco")]
    assert a.tick(T + 1900, lambda e: vesi("eco")) == [("wh_lampo", VESI, 55.0)]
    assert a.tick(T + 2400, lambda e: vesi("off")) == [] and a.tick(T + 2 * H - 1, lambda e: vesi("off")) == []   # nyt sammuttaja on käyttäjä


def levylta(a):
    return L.LammitysAikataulut(__import__("json").loads(__import__("json").dumps(a.talteen())))


@pytest.mark.parametrize("poisto", [True, False])
@pytest.mark.parametrize("poissa", [None, "unavailable", "unknown"])
@pytest.mark.parametrize("viive", [60, 1800, 5 * H])
@pytest.mark.parametrize("kaynnistys", [True, False])
def test_vanhan_version_sammuttama_kaynnistyy_vaikka_aikataulu_paattyi_laitteen_ollessa_poissa(poisto, poissa, viive, kaynnistys):
    ei_ole = lambda e: None if poissa is None else vesi(poissa)
    a, loppu = L.LammitysAikataulut(vanha_tallenne()), T + 2 * H
    if poisto:
        loppu = T + 60
        assert a.poista(VESI, laite_fn=ei_ole) == []
    assert a.tick(loppu, ei_ole) == [] and a.a == {}
    for s in range(30, viive, 30):
        assert a.tick(loppu + s, ei_ole) == []
        a = levylta(a) if kaynnistys else a
    nyt = loppu + viive
    assert a.tick(nyt, lambda e: vesi("off")) == [("wh_tila", VESI, "eco")]
    a = levylta(a) if kaynnistys else a
    assert a.tick(nyt + 30, lambda e: vesi("off")) == []
    assert a.tick(nyt + L.OMA_OFF_VALI_S, lambda e: vesi("off")) == [("wh_tila", VESI, "eco")]   # ei vielä päällä: uusi yritys
    assert a.tick(nyt + 1830, lambda e: vesi("eco", 57.0)) == [("wh_lampo", VESI, 50.0)]
    assert a.kaynnistykset == {} and a.tick(nyt + 9999, lambda e: vesi("off")) == []              # sen jälkeen sammuttaja on käyttäjä


def test_tavoitettavan_laitteen_kaynnistys_jatkuu_kunnes_se_on_paalla_eika_lampoa_laheteta_turhaan():
    a = L.LammitysAikataulut(vanha_tallenne())
    assert a.tick(T + 2 * H, lambda e: vesi("off")) == [("wh_tila", VESI, "eco")] and a.a == {}
    assert a.tick(T + 2 * H + 30, lambda e: vesi("eco", 50.0)) == [] and a.kaynnistykset == {}


def test_kayttajan_sammuttama_ja_poissa_oleva_laite_ei_jaa_muistiin():
    a, _ = uusi()
    a.aseta(VESI, "kh-kv", 1, aika(H), jaksot((0, "pois", None)), vesi("off"), T)
    a.tick(T + 1, lambda e: vesi("off"))
    assert a.tick(T + H, lambda e: None) == [] and a.kaynnistykset == {}


def test_suljettu_paikka_odottaa_ja_uusi_aikataulu_jatkaa_kaynnistysta():
    a = L.LammitysAikataulut(vanha_tallenne())
    assert a.tick(T + 2 * H, lambda e: vesi("off"), suljettu=True) == [] and a.tick(T + 3 * H, lambda e: vesi("off"), suljettu=True) == []
    b = levylta(a)
    assert a.tick(T + 3 * H + 30, lambda e: vesi("off")) == [("wh_tila", VESI, "eco")]            # paikka avattiin
    b.aseta(VESI, "kh-kv", 2, aika(6 * H), jaksot((0, "pois", None)), vesi("unavailable"), T + 3 * H)
    assert b.kaynnistykset == {} and b.tick(T + 3 * H + 30, lambda e: vesi("off")) == [("wh_tila", VESI, "eco")]
    assert b.tick(T + 3 * H + 60, lambda e: vesi("eco")) == [("wh_lampo", VESI, 55.0)]
    assert b.tick(T + 6 * H, lambda e: vesi("eco", 55.0)) == [("wh_lampo", VESI, 50.0)]


def test_rikkinainen_kaynnistysrivi_ei_kaada():
    a = L.LammitysAikataulut({"kaynnistykset": {VESI: {"tila": 3}, "climate.x": {"tila": "heat"}, "water_heater.b": "roska", "water_heater.c": {"tila": "eco", "temperature": "x"}}})
    assert a.kaynnistykset == {} and L.LammitysAikataulut({"kaynnistykset": []}).kaynnistykset == {}


@pytest.mark.parametrize("tila", ["off", "unknown", "unavailable", None])
def test_vanha_tallenne_jossa_laite_oli_jo_pois_jattaa_off_tilan_rauhaan(tila):
    a = L.LammitysAikataulut(vanha_tallenne(tila=tila))
    assert a.tick(T + 10, lambda e: vesi("off")) == []


@pytest.mark.parametrize("kw", [{"ajettu": None}, {"jakso": "kayttovesi"}])
def test_vanha_tallenne_ilman_naytettya_pois_jaksoa_kaynnistaa_kerran(kw):
    a = L.LammitysAikataulut(vanha_tallenne(**kw))   # hyväksytty haitta: käsin sammutettukin käynnistyy kerran
    assert a.tick(T + 10, lambda e: vesi("off")) == [("wh_tila", VESI, "eco")]
    a.tick(T + 40, lambda e: vesi("eco"))
    assert a.tick(T + 70, lambda e: vesi("off")) == []


def tallenne_187(tilanne):
    """Lisäosan 1.187.0 (ba958e9) oikeasti tallentama tila, kun jakso pois on sammuttanut varaajan (aika siirretty testin T-hetkeen).
    «pois»: heti sammutuksen jälkeen. «uusi»: uusi suunnitelma korvasi jaksot. «uusi_ajettu»: myös sen jakso on ajettu. «suljettu»: paikka suljettiin."""
    vanhat = [{"alku": T + 0.0, "tila": "pois", "tavoite": None}, {"alku": T + 3600.0, "tila": "kayttovesi", "tavoite": 58.0}]
    uudet = [{"alku": T + 1800.0, "tila": "kayttovesi", "tavoite": 58.0}]
    yhteiset = {"kh": "kh-kv", "talteen": {"hvac_mode": "eco", "temperature": 50.0, "preset_mode": None}, "virhe": None}
    rivi = {"pois": {"versio": 1, "voimassa_asti": T + 14400.0, "jaksot": vanhat, "ajettu": 0, "odotettu": None},
            "uusi": {"versio": 2, "voimassa_asti": T + 18000.0, "jaksot": uudet, "ajettu": None, "odotettu": None},
            "uusi_ajettu": {"versio": 2, "voimassa_asti": T + 18000.0, "jaksot": uudet, "ajettu": 0, "odotettu": {"aika": T + 1810.0, "temperature": 58.0}},
            "suljettu": {"versio": 1, "voimassa_asti": T + 14400.0, "jaksot": vanhat, "ajettu": None, "odotettu": None, "vapautettu": True}}[tilanne]
    return {"aikataulut": {VESI: {**yhteiset, **rivi}}, "pidot": {}, "korjaukset": {}}


@pytest.mark.parametrize("tilanne,tavoite", [("pois", 55.0), ("uusi", 58.0), ("uusi_ajettu", 58.0), ("suljettu", 55.0)])
@pytest.mark.parametrize("paattyy", [False, True])
def test_187n_sammuttama_varaaja_kaynnistyy_paivityksen_jalkeen(tilanne, tavoite, paattyy):
    a = L.LammitysAikataulut(tallenne_187(tilanne))
    nyt = T + (5 * H if paattyy else 1900)
    assert a.tick(nyt, lambda e: vesi("off", 50.0)) == [("wh_tila", VESI, "eco")]
    a = levylta(a)
    assert a.tick(nyt + 30, lambda e: vesi("eco", 58.0)) == [("wh_lampo", VESI, 50.0 if paattyy else tavoite)]
    assert a.tick(nyt + 90, lambda e: vesi("off")) == []                                     # sen jälkeen sammuttaja on käyttäjä


@pytest.mark.parametrize("auki", [2 * H, 100 * 24 * H])
def test_187n_sammuttama_varaaja_kaynnistyy_kun_suljettu_paikka_avataan(auki):
    a = L.LammitysAikataulut(tallenne_187("suljettu"))
    for s in (1900, 2 * H - 30, 5 * H, 40 * 24 * H, 99 * 24 * H):
        if s < auki:
            assert a.tick(T + s, lambda e: vesi("off"), suljettu=True) == []
            a = levylta(a)
    assert a.tick(T + auki, lambda e: vesi("off")) == [("wh_tila", VESI, "eco")]
    assert a.tick(T + auki + 30, lambda e: vesi("eco", 50.0)) == ([("wh_lampo", VESI, 58.0)] if auki == 2 * H else [])


def test_suljettu_aika_ei_kuluta_kaynnistyksen_ikarajaa():
    a = L.LammitysAikataulut(tallenne_187("pois"))
    assert a.tick(T + 5 * H, lambda e: None) == []                                              # auki, laite poissa: aika alkaa
    assert a.tick(T + 6 * H, lambda e: None, suljettu=True) == []                               # suljetaan talveksi
    assert levylta(a).tick(T + 120 * 24 * H, lambda e: vesi("off")) == [("wh_tila", VESI, "eco")]


def test_uusi_suunnitelma_paivityksen_jalkeen_ei_unohda_187n_sammutusta():
    a = L.LammitysAikataulut(tallenne_187("suljettu"))
    a.aseta(VESI, "kh-kv", 3, aika(5 * H), jaksot((0, "kayttovesi", 58)), vesi("off"), T + 1900)
    assert a.tick(T + 1910, lambda e: vesi("off")) == [("wh_tila", VESI, "eco")]


def test_kesken_jaanyt_kaynnistys_vanhenee_30_vuorokaudessa():
    PV = 24 * H
    a = L.LammitysAikataulut(tallenne_187("pois"))
    assert a.tick(T + 5 * H, lambda e: None) == [] and VESI in a.kaynnistykset
    a = levylta(a)
    b = levylta(a)
    assert a.tick(T + 5 * H + 30 * PV - 1, lambda e: vesi("off")) == [("wh_tila", VESI, "eco")]   # vielä voimassa
    assert b.tick(T + 5 * H + 30 * PV, lambda e: vesi("off")) == [] and b.kaynnistykset == {}


def test_sammutus_ja_kaynnistys_samassa_jaksossa_ajaa_komennon_uudelleen_ja_kaynnistyksen_aikainen_sammutus_on_kayttajan():
    a, _ = uusi()
    a.aseta(VESI, "kh-kv", 1, aika(3 * H), jaksot((0, "pois", None)), vesi(), T)
    assert a.tick(T + 1, lambda e: vesi()) == [("wh_lampo", VESI, 55.0)]
    tallenne = __import__("json").loads(__import__("json").dumps(a.talteen()))
    assert L.LammitysAikataulut(tallenne).tick(T + 60, lambda e: vesi("off", 55.0)) == []   # tämä versio ei sammuta: sammuttaja on käyttäjä
    assert a.tick(T + 31, lambda e: vesi("off", 55.0)) == []
    assert a.tick(T + 61, lambda e: vesi(t=45.0)) == [("wh_lampo", VESI, 55.0)]


def test_uudelleenkaynnistys_aikataulu_ja_talteen_sailyvat_ja_vanhentunut_palautetaan():
    a, laite = uusi()
    aseta(a, asti=2 * H)
    a.tick(T + 10, laite)
    b = L.LammitysAikataulut(__import__("json").loads(__import__("json").dumps(a.talteen())))   # varaston läpi
    assert b.a[EID]["versio"] == 5 and b.a[EID]["talteen"]["hvac_mode"] == "auto" and b.a[EID]["ajettu"] == 0
    assert b.tick(T + 30, laite) == []                                       # jatkaa siitä, mihin jäi
    assert b.tick(T + 2 * H + 5, laite)[0] == ("hvac", EID, "auto")          # käynnistys vanhenemisen jälkeen palauttaa


def test_korruptoitu_varasto_ei_kaada():
    a = L.LammitysAikataulut({"aikataulut": {"climate.x": {"kh": "k"}, EID: "roska"}})
    assert a.a == {}


def test_kuvaus_ei_sisalla_tunnisteita_ja_nayttaa_menossa_olevan_jakson():
    a, laite = uusi()
    aseta(a)
    k = a.kuvaus(T + 10)["aikataulut"][0]
    assert k["entity_id"] == EID and k["kh"] == "kh-1" and k["versio"] == 5 and k["nyt"]["tila"] == "lammitys" and k["nyt"]["tavoite"] == 23.0
    assert "khs_" not in str(a.kuvaus(T)) and "talteen" not in str(k)


def test_entiteettia_ei_loydy_kierroksella_kirjaa_virheen_eika_kaadu():
    a, _ = uusi()
    aseta(a)
    assert a.tick(T + 5, lambda e: None) == [] and a.a[EID]["virhe"] == "entiteettia_ei_loydy"
    assert a.a[EID]["ajettu"] is None                                         # yritetään uudelleen


def test_versiot_ja_sidonnat():
    c = (KANSIO / "const.py").read_text(encoding="utf-8")
    assert re.search(r"HALLINTA_VERSIO = \d+", c) and re.search(r"LISAOSA_VERSIO = \"1\.\d+\.\d+\"", c)
    for t in ("lammitys_aikataulu", "lammitys_aikataulu_poista", "lammitys_aikataulu_tila"):
        assert f'"{t}"' in c
    h = (KANSIO / "hallinta.py").read_text(encoding="utf-8")
    for f in ("_lammitys_aikataulu", "_lammitys_aikataulu_poista", "_lammitys_aikataulu_tila"):
        assert f"async def {f}(" in h
    i = (KANSIO / "__init__.py").read_text(encoding="utf-8")
    assert "LammitysHallinta" in i and '"klevra_lammitys"' in (KANSIO / "yksimerkinta.py").read_text(encoding="utf-8")
    assert re.search(r"\"version\": \"1\.\d+\.\d+\"", (KANSIO / "manifest.json").read_text(encoding="utf-8"))


def test_lokiin_ei_tunnisteita():
    ha = (KANSIO / "lammitysaikataulu_ha.py").read_text(encoding="utf-8")
    assert not re.search(r"_LOGGER\.\w+\([^)]*(tunniste|khs_|token|avain)", ha, re.I)
