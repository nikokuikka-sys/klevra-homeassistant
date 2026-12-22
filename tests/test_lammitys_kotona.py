"""Pörssiohjaus kokonaan kotona (klevra-home docs/suunnitelmat/porssiohjaus-kotona-1222.md): 36 h aikataulu, väärä kello ja katkon aikana vanheneminen."""
import importlib.util
import pathlib

import pytest

KANSIO = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra"
spec = importlib.util.spec_from_file_location("lammitysaikataulu", KANSIO / "lammitysaikataulu.py")
L = importlib.util.module_from_spec(spec)
spec.loader.exec_module(L)

T = 1_765_000_000
H = 3600
EID = "climate.olohuone"
LAITE = {"domain": "climate", "tila": "auto", "temperature": 21.0, "min_temp": 16, "max_temp": 26,
         "hvac_modes": ["off", "heat", "auto"], "preset_modes": [], "preset_mode": None}
POIS = {**LAITE, "tila": "unavailable"}


def jaksot(n, askel=H):
    return [{"alku": L.iso(T + i * askel), "tila": "lammitys", "tavoite": 22 if i % 2 else 20} for i in range(n)]


def aikataulu(tunnit=34, versio=1_765_000_000):
    a = L.LammitysAikataulut()
    a.aseta(EID, "kh", versio, L.iso(T + tunnit * H), jaksot(tunnit), LAITE, T)
    return a


def lammot(toimet):
    return [x[2] for x in toimet if x[0] == "lampo"]


def test_34_tunnin_aikataulu_ajetaan_loppuun_ilman_palvelinta():
    a = aikataulu(34)
    assert a.a[EID]["voimassa_asti"] == T + 34 * H
    ajetut = []
    for h in range(34):
        ajetut += lammot(a.tick(T + h * H + 1, lambda e: LAITE))
        a.a[EID]["odotettu"] = None          # laite ei päivity tässä simulaatiossa
    assert len(ajetut) == 34
    assert lammot(a.tick(T + 34 * H, lambda e: LAITE)) == [21.0] and EID not in a.a   # palautus


def test_katto_36_h_ja_48_jaksoa():
    a = L.LammitysAikataulut()
    assert a.aseta(EID, "kh", 1, L.iso(T + 100 * H), jaksot(48, 900), LAITE, T)["voimassa_asti"] == T + 36 * H
    with pytest.raises(L.LammitysVirhe, match="jaksot_ei_kelpaa"):
        a.aseta(EID, "kh", 2, L.iso(T + H), jaksot(49, 60), LAITE, T)


def test_kello_jaljessa_kaynnistyksessa_ei_komennot_eika_poisto():
    a = aikataulu()
    a.tick(T + 5 * H + 1, lambda e: LAITE)
    a.a[EID]["odotettu"] = None
    b = L.LammitysAikataulut(a.talteen())
    assert b.tick(T + 2 * H + 1, lambda e: LAITE) == [] and EID in b.a        # RTC:tön laite käynnistyy: kello 3 h jäljessä → ei vanhan tunnin komentoa
    assert b.tick(T - 24 * H, lambda e: LAITE) == [] and EID in b.a
    assert lammot(b.tick(T + 6 * H + 1, lambda e: LAITE)) == [20.0]           # NTP korjasi kellon → oikea jakso


def test_kello_edella_palauttaa_eika_jaa_ajoon():
    a = aikataulu()
    a.tick(T + 1, lambda e: LAITE)
    assert lammot(a.tick(T + 500 * H, lambda e: LAITE)) == [21.0] and EID not in a.a


def test_kesaaikaan_siirtyminen_ei_muuta_hetkia():
    a = L.LammitysAikataulut()
    a.aseta(EID, "kh", 1, "2026-03-29T06:00:00+03:00",
            [{"alku": "2026-03-29T02:00:00+02:00", "tila": "lammitys", "tavoite": 20},
             {"alku": "2026-03-29T04:00:00+03:00", "tila": "lammitys", "tavoite": 22}], LAITE, L.lue_aika("2026-03-29T00:00:00Z"))
    assert lammot(a.tick(L.lue_aika("2026-03-29T00:30:00Z"), lambda e: LAITE)) == [20.0]
    a.a[EID]["odotettu"] = None
    assert lammot(a.tick(L.lue_aika("2026-03-29T01:00:00Z"), lambda e: LAITE)) == [22.0]


@pytest.mark.parametrize("laite", [None, POIS])
def test_vanhentunut_kun_laite_ei_viela_ladattu_palautetaan_myohemmin(laite):
    a = aikataulu(2)
    a.tick(T + 1, lambda e: LAITE)
    b = L.LammitysAikataulut(a.talteen())                      # HA oli alhaalla vanhenemishetkellä
    assert b.tick(T + 5 * H, lambda e: laite) == [] and EID in b.a
    assert lammot(b.tick(T + 5 * H + 30, lambda e: LAITE)) == [21.0] and EID not in b.a


def test_kauan_puuttuva_laite_unohdetaan_viikon_jalkeen():
    a = aikataulu(2)
    a.tick(T + 1, lambda e: LAITE)
    assert a.tick(T + 2 * H + 8 * 24 * H, lambda e: None) == [] and EID not in a.a


def test_poisto_kun_laite_poissa_palauttaa_myohemmin_eika_esta_uutta_versiota():
    a = aikataulu()
    a.tick(T + 1, lambda e: LAITE)
    assert a.poista(EID, nyt=T + H, laite_fn=lambda e: POIS) == [] and EID in a.a
    assert a.tick(T + H + 30, lambda e: POIS) == [] and a.kuvaus(T + H + 30)["aikataulut"] == []   # palvelin ei näe poistettua ajossa
    assert lammot(a.tick(T + H + 60, lambda e: LAITE)) == [21.0] and EID not in a.a

    a = aikataulu()
    a.tick(T + 1, lambda e: LAITE)
    a.poista(EID, nyt=T + H, laite_fn=lambda e: POIS)
    a.aseta(EID, "vv", 3, L.iso(T + 5 * H), jaksot(3), LAITE, T + H)   # pienempi versio (toinen ohjaaja) kelpaa poiston jälkeen
    assert a.a[EID]["talteen"]["temperature"] == 21.0


# ── Käyttövesi, kun hinnat loppuvat: perustaso, ei laitteen oma aiempi asetus ─────────────────────────────

KV = "water_heater.kayttovesi"


def vesi(lampo):
    return {"domain": "water_heater", "tila": "performance", "temperature": lampo, "min_temp": 10, "max_temp": 65,
            "hvac_modes": ["performance", "off"], "preset_modes": [], "preset_mode": None}


def kv_jaksot(n):
    return [{"alku": L.iso(T + i * H), "tila": "kayttovesi", "tavoite": 60 if i % 2 else 50} for i in range(n)]


def kv_aikataulu(oma=45.0, perus=55.0, tunnit=2):
    """Aikataulu käyttövedelle, jonka oma asetus oli `oma`; ensimmäinen komento ajettu."""
    a = L.LammitysAikataulut()
    a.aseta(KV, "kh", 100, L.iso(T + tunnit * H), kv_jaksot(tunnit), vesi(oma), T, perus)
    assert a.tick(T + 1, lambda e: vesi(oma)) == [("wh_lampo", KV, 50.0)]
    return a


@pytest.mark.parametrize("oma", [10.0, 45.0, 65.0, None])
def test_kayttovesi_perustasolle_kun_hinnat_loppuvat(oma):
    a = kv_aikataulu(oma)
    assert a.tick(T + 2 * H, lambda e: vesi(50.0)) == [("wh_lampo", KV, 55.0)]
    b = L.LammitysAikataulut(a.talteen())                                     # säilyy uudelleenkäynnistyksen yli eikä toista komentoa
    assert b.tick(T + 3 * H, lambda e: vesi(55.0)) == [] and b.tick(T + 60 * H, lambda e: vesi(55.0)) == []
    assert b.kuvaus(T + 3 * H)["aikataulut"] == []


def test_kayttoveden_oma_asetus_palautuu_vasta_kun_ohjaus_lopetetaan():
    a = kv_aikataulu(45.0)
    a.tick(T + 2 * H, lambda e: vesi(50.0))
    a.tick(T + 3 * H, lambda e: vesi(55.0))
    assert a.poista(KV, nyt=T + 4 * H, laite_fn=lambda e: vesi(55.0)) == [("wh_tila", KV, "performance"), ("wh_lampo", KV, 45.0)] and KV not in a.a

    a = kv_aikataulu(45.0)                                                    # lopetus kesken aikataulun
    assert ("wh_lampo", KV, 45.0) in a.poista(KV, nyt=T + H, laite_fn=lambda e: vesi(50.0))

    a = kv_aikataulu(45.0)                                                    # lopetus, kun laite on poissa: oma asetus, ei perustaso
    a.tick(T + 2 * H, lambda e: vesi(50.0))
    assert a.poista(KV, nyt=T + 4 * H, laite_fn=lambda e: None) == []
    assert ("wh_lampo", KV, 45.0) in a.tick(T + 5 * H, lambda e: vesi(55.0)) and KV not in a.a


def test_kayttovesi_uudet_hinnat_perustasolta_sailyttavat_oman_asetuksen():
    a = kv_aikataulu(45.0)
    a.tick(T + 2 * H, lambda e: vesi(50.0))
    a.aseta(KV, "kh", 200, L.iso(T + 9 * H), [{"alku": L.iso(T + 5 * H), "tila": "kayttovesi", "tavoite": 60}], vesi(55.0), T + 5 * H, 55.0)
    assert a.tick(T + 5 * H + 1, lambda e: vesi(55.0)) == [("wh_lampo", KV, 60.0)]
    assert ("wh_lampo", KV, 45.0) in a.poista(KV)


def test_kayttovesi_kasin_muutos_perustasolla_jaa_voimaan():
    a = kv_aikataulu(45.0)
    a.tick(T + 2 * H, lambda e: vesi(50.0))
    a.tick(T + 2 * H + 30, lambda e: vesi(55.0))
    t = T + 3 * H
    assert a.tick(t, lambda e: vesi(48.0)) == []
    assert a.kuvaus(t)["aikataulut"][0]["tauko_syy"] == "kasin_muutos"        # palvelin näkee tauon
    assert a.tick(t + 2 * H, lambda e: vesi(48.0)) == [] and KV not in a.a


def test_kayttovesi_kasin_tauko_vanhetessa_ei_perustasoa():
    a = kv_aikataulu(45.0, tunnit=3)
    a.tick(T + 60, lambda e: vesi(50.0))
    a.tick(T + H - 60, lambda e: vesi(58.0))                                  # käsin → tauko, talteen otettu hylätään
    a.a[KV]["voimassa_asti"] = T + H
    assert a.tick(T + H, lambda e: vesi(58.0)) == [] and KV not in a.a


@pytest.mark.parametrize("laite", [None, {**vesi(50.0), "tila": "unavailable"}])
def test_kayttovesi_perustaso_kun_laite_palaa(laite):
    a = kv_aikataulu(45.0)
    assert a.tick(T + 3 * H, lambda e: laite) == [] and KV in a.a
    assert a.tick(T + 4 * H, lambda e: vesi(50.0)) == [("wh_lampo", KV, 55.0)]


def test_ilman_perustasoa_ja_termostaatilla_ennallaan():
    a = kv_aikataulu(45.0, None)                                              # vanha palvelin tai Varttivahti: ei perustasoa
    assert ("wh_lampo", KV, 45.0) in a.tick(T + 2 * H, lambda e: vesi(50.0)) and KV not in a.a
    a = aikataulu(2)
    a.tick(T + 1, lambda e: LAITE)
    assert lammot(a.tick(T + 2 * H, lambda e: LAITE)) == [21.0] and EID not in a.a


@pytest.mark.parametrize("perus", [49.9, 60.1, "55", True, float("nan")])
def test_perustason_rajat(perus):
    a = L.LammitysAikataulut()
    with pytest.raises(L.LammitysVirhe):
        a.aseta(KV, "kh", 1, L.iso(T + H), kv_jaksot(1), vesi(50.0), T, perus)
    assert KV not in a.a


def test_perustaso_laitteen_rajoissa_ja_vain_kayttovedelle():
    a = L.LammitysAikataulut()
    with pytest.raises(L.LammitysVirhe, match="tavoite_rajan_ulkopuolella"):
        a.aseta(KV, "kh", 1, L.iso(T + H), kv_jaksot(1), {**vesi(50.0), "max_temp": 52}, T, 55.0)
    with pytest.raises(L.LammitysVirhe, match="perus_ei_kelpaa"):
        a.aseta(EID, "kh", 1, L.iso(T + H), jaksot(1), LAITE, T, 55.0)
