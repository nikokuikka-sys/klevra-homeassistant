"""Lämmityksen käsin-ohitus (1.80.0, HALLINTA_VERSIO 59, Niko 17.12.2026): käsin tehty muutos keskeyttää aikataulun 2 h. Ilman Home Assistantia."""
import importlib.util
import pathlib

KANSIO = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra"
spec = importlib.util.spec_from_file_location("lammitysaikataulu", KANSIO / "lammitysaikataulu.py")
L = importlib.util.module_from_spec(spec)
spec.loader.exec_module(L)

T = 1_765_000_000
H = 3600
EID = "climate.lattia"


def laite(tila="heat", temperature=21.0):
    return {"domain": "climate", "tila": tila, "temperature": temperature, "min_temp": 16, "max_temp": 28,
            "hvac_modes": ["off", "heat"], "preset_modes": [], "preset_mode": None}


def jaksot(*kolmikot):
    return [{"alku": L.iso(T + a), "tila": t, "tavoite": v} for a, t, v in kolmikot]


def alku(laite0=None, kesto=5 * H):
    a = L.LammitysAikataulut()
    a.aseta(EID, "home_x", 1, L.iso(T + kesto), jaksot((0, "lammitys", 22.0), (H, "lammitys", 21.0), (2 * H, "lammitys", 23.0), (4 * H, "lammitys", 21.0)),
            laite0 or laite(), T)
    return a


class Tila:
    """Laite, joka noudattaa komentoja (tai ei)."""
    def __init__(self, l=None, tottelee=True):
        self.l, self.tottelee = dict(l or laite()), tottelee

    def aja(self, toimet):
        for laji, _e, arvo in toimet:
            if not self.tottelee:
                continue
            if laji == "lampo":
                self.l["temperature"] = arvo
            elif laji == "hvac":
                self.l["tila"] = arvo

    def __call__(self, _eid):
        return dict(self.l)


def kierros(a, d, nyt):
    t = a.tick(nyt, d)
    d.aja(t)
    return t


def test_normaali_ajo_ei_laukaise_taukoa():
    a, d = alku(), Tila()
    assert kierros(a, d, T + 1) == [("hvac", EID, "heat"), ("lampo", EID, 22.0)]
    for s in (31, 61, 91, 121, 151, 181):
        assert kierros(a, d, T + s) == []
    assert "tauko_asti" not in a.kuvaus(T + 200)["aikataulut"][0]


def test_kasin_muutos_keskeyttaa_2h_eika_komenna_vastaan():
    a, d = alku(), Tila()
    kierros(a, d, T + 1)
    kierros(a, d, T + 31)                       # laite täsmäsi komentoon → vahvistettu
    d.l["temperature"] = 25.0                    # käyttäjä nostaa lämpöä käsin
    assert kierros(a, d, T + 200) == []          # tunnistetaan, ei komentoa
    k = a.kuvaus(T + 200)["aikataulut"][0]
    assert k["tauko_syy"] == "kasin_muutos" and k["tauko_asti"] == L.iso(T + 200 + 2 * H)
    assert kierros(a, d, T + 1.2 * H) == []      # jakson vaihtuessa (1 h) ei kirjoiteta käsin asetetun päälle
    assert d.l["temperature"] == 25.0


def test_tauon_jalkeen_ohjaus_jatkuu_nykyisella_jaksolla():
    a, d = alku(kesto=6 * H), Tila()
    kierros(a, d, T + 1); kierros(a, d, T + 31)
    d.l["temperature"] = 25.0
    kierros(a, d, T + 200)
    assert kierros(a, d, T + 200 + 2 * H - 1) == []
    t = kierros(a, d, T + 200 + 2 * H)           # tauko päättyi: jakso (2 h alkaen) tavoite 23
    assert ("lampo", EID, 23.0) in t
    assert "tauko_asti" not in a.kuvaus(T + 200 + 2 * H + 1)["aikataulut"][0]


def test_kasin_asetettua_tilaa_ei_palauteta_vanhenemisessa():
    a, d = alku(kesto=3 * H), Tila(laite(temperature=19.0))
    kierros(a, d, T + 1); kierros(a, d, T + 31)
    d.l["temperature"] = 25.0
    kierros(a, d, T + 200)
    assert a.tick(T + 3 * H + 1, d) == []        # vanheni: ei palautusta 19 °C:een, käyttäjän 25 °C jää
    assert EID not in a.a


def test_komentoa_noudattamaton_laite_ei_laukaise_taukoa():
    a, d = alku(), Tila(tottelee=False)
    kierros(a, d, T + 1)
    for s in (31, 61, 91, 121, 151, 300):
        assert kierros(a, d, T + s) == []
    assert "tauko_asti" not in a.kuvaus(T + 300)["aikataulut"][0]


def test_muutos_komennon_armahdusaikana_ei_ole_kasin_muutos():
    a, d = alku(), Tila()
    kierros(a, d, T + 1); kierros(a, d, T + 31)
    d.l["temperature"] = 25.0
    assert kierros(a, d, T + 60) == []           # alle ARMAHDUS_S komennosta
    assert "tauko_asti" not in a.kuvaus(T + 60)["aikataulut"][0]


def test_laitteen_sammutus_on_kasin_muutos():
    a, d = alku(), Tila()
    kierros(a, d, T + 1); kierros(a, d, T + 31)
    d.l["tila"] = "off"
    kierros(a, d, T + 200)
    assert a.kuvaus(T + 200)["aikataulut"][0]["tauko_syy"] == "kasin_muutos"


def test_tuntematon_tila_ei_ole_muutos():
    a, d = alku(), Tila()
    kierros(a, d, T + 1); kierros(a, d, T + 31)
    d.l["tila"] = "unavailable"
    kierros(a, d, T + 200)
    assert "tauko_asti" not in a.kuvaus(T + 200)["aikataulut"][0]


def test_uusi_versio_ei_lopeta_taukoa_ja_se_sailyy_tallennuksessa():
    a, d = alku(kesto=6 * H), Tila()
    kierros(a, d, T + 1); kierros(a, d, T + 31)
    d.l["temperature"] = 25.0
    kierros(a, d, T + 200)
    a.aseta(EID, "home_x", 2, L.iso(T + 6 * H), jaksot((0, "lammitys", 20.0)), d(EID), T + 300)
    assert a.kuvaus(T + 300)["aikataulut"][0]["tauko_syy"] == "kasin_muutos"
    assert kierros(a, d, T + 400) == []
    b = L.LammitysAikataulut(a.talteen())        # tallennus ja lataus (HA:n uudelleenkäynnistys)
    assert b.a[EID]["tauko_asti"] == a.a[EID]["tauko_asti"]
    assert b.tick(T + 500, d) == []


def test_poisto_kesken_tauon_ei_palauta_kasinasetettua():
    a, d = alku(), Tila(laite(temperature=19.0))
    kierros(a, d, T + 1); kierros(a, d, T + 31)
    d.l["temperature"] = 25.0
    kierros(a, d, T + 200)
    assert a.poista(EID) == []                    # ei talteen otettua tilaa → ei palautusta


def test_kuvaus_kertoo_mitatun_lammon_ja_laitteen_tavoitteen():
    a, d = alku(), Tila()
    kierros(a, d, T + 1)
    d.l["current_temperature"] = 20.46
    k = a.kuvaus(T + 40, d)["aikataulut"][0]
    assert k["laite_c"] == 20.5 and k["laite_tavoite_c"] == 22.0


def test_kuvaus_ilman_laitefunktiota_ei_mitattuja_kenttia_eika_nollaa():
    a, d = alku(), Tila()
    kierros(a, d, T + 1)
    assert "laite_c" not in a.kuvaus(T + 40)["aikataulut"][0]
    d.l["current_temperature"] = None            # puuttuva ei ole nolla
    k = a.kuvaus(T + 40, d)["aikataulut"][0]
    assert "laite_c" not in k and k["laite_tavoite_c"] == 22.0
    d.l["current_temperature"] = "unknown"       # ei-numero ei kelpaa
    assert "laite_c" not in a.kuvaus(T + 40, d)["aikataulut"][0]


def test_kasin_muutos_juuri_ennen_uutta_versiota_ei_kumoudu():
    """Muutos kierroksen ja uuden suunnitelman välissä (pääkoodari 2, 24.12.2026): uusi versio ei saa komentaa sen päälle."""
    a, t = alku(), Tila()
    t.aja(a.tick(T, t))
    a.tick(T + 30, t)                      # laite noudatti komentoa
    t.l["temperature"] = 19.0              # käsin, ennen seuraavaa kierrosta
    a.aseta(EID, "home_x", 2, L.iso(T + 5 * H), jaksot((0, "lammitys", 23.0)), t.l, T + 200)
    assert a.tick(T + 200, t) == [] and t.l["temperature"] == 19.0
    r = a.a[EID]
    assert r["tauko_syy"] == "kasin_muutos" and r["tauko_asti"] == T + 200 + L.TAUKO_S and r["talteen"] is None


def test_uusi_versio_ilman_kasin_muutosta_komentaa_heti():
    a, t = alku(), Tila()
    t.aja(a.tick(T, t))
    a.tick(T + 30, t)
    a.aseta(EID, "home_x", 2, L.iso(T + 5 * H), jaksot((0, "lammitys", 23.0)), t.l, T + 200)
    assert ("lampo", EID, 23.0) in a.tick(T + 200, t) and not a.a[EID].get("tauko_asti")
