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
