"""🧖 Kiukaan kulutus takautuvasti lämpöhistoriasta (Niko 16.12.2026). Ilman Home Assistantia."""
import importlib
import pathlib
import sys
import types

KANSIO = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra"
if "klevra_kt" not in sys.modules:
    paketti = types.ModuleType("klevra_kt")
    paketti.__path__ = [str(KANSIO)]          # alimoduulit ilman __init__.py:n Home Assistant -tuonteja
    sys.modules["klevra_kt"] = paketti
T = importlib.import_module("klevra_kt.kiuastakautuva")

PAIVA = 86400
ALKU = 1_764_547_200                          # 1.12.2025 00.00 UTC (tasatunti)


def saunavuoro(m):
    """20 → 80 °C 45 minuutissa, 1 h ylläpito (±0,4 °C), jäähtyminen 0,7 °C/min (sama kuin test_kiuas.py)."""
    if m < 45:
        return 20 + m * 60 / 45
    if m < 105:
        return 80 + (0.4 if m % 6 < 3 else -0.4)
    return max(20.0, 80 - (m - 105) * 0.7)


def historia(alut, loppu):
    """Raakahistoria kuten recorder: vain muutokset (≥ 0,1 °C), muuten hiljaista."""
    rivit, edellinen = [(ALKU, 20.0)], 20.0
    for a in alut:
        for m in range(240):
            c = round(saunavuoro(m), 1)
            if abs(c - edellinen) >= 0.1:
                rivit.append((a + m * 60, c))
                edellinen = c
    return [r for r in rivit if r[0] < loppu]


VUOROT = [ALKU + 2 * PAIVA + 18 * 3600, ALKU + 6 * PAIVA + 19 * 3600 + 20 * 60, ALKU + 13 * PAIVA + 17 * 3600 + 40 * 60]
RAJA = ALKU + 15 * PAIVA + 10 * 3600 + 25 * 60        # anturin ensimmäinen oma tilastotunti alkaa tämän tunnin alusta


def test_kolme_saunavuoroa_oikeat_kwh_oikeille_tunneille():
    tulos = T.laske(historia(VUOROT, RAJA), [], 9000, None, ALKU, RAJA)
    assert len(tulos["vuorot"]) == 3 and tulos["lahde"] == "raaka"
    for a, v in zip(VUOROT, tulos["vuorot"]):
        assert abs(v - a) <= 120, (v, a)                  # vuoro alkoi nousun alusta, ei havaitsemishetkestä
    kwh = sum(tulos["tunnit"].values())
    assert abs(kwh - 3 * 11.25) <= 3 * 11.25 * 0.03, kwh
    # jokainen kWh osuu vuoron tunneille (alku … +3 h), ei muualle
    for h in tulos["tunnit"]:
        assert any(T.tunnin_alku(a) <= h <= a + 3 * 3600 for a in VUOROT), h
    # ensimmäinen vuoro alkaa tasatunnilta: lämpenemisen 45 min täydellä teholla (6,75 kWh) on sen tunnin
    assert abs(tulos["tunnit"][T.tunnin_alku(VUOROT[0])] - (9 * 0.75 + 4.5 * 0.25)) < 0.3


def test_tilastorivit_paattyvat_nollaan_ilman_hyppya():
    tulos = T.laske(historia(VUOROT, RAJA), [], 9000, None, ALKU, RAJA)
    rivit = T.tilastorivit(tulos["tunnit"], ALKU, RAJA)
    assert rivit[0]["start"] == ALKU and rivit[-1]["start"] == T.tunnin_alku(RAJA) - 3600
    assert all(r["start"] < T.tunnin_alku(RAJA) for r in rivit)            # anturin omia tunteja ei kosketa
    assert abs(rivit[-1]["sum"]) < 1e-9                                     # anturin oma summa jatkuu nollasta
    edellinen = rivit[0]["sum"] - tulos["tunnit"].get(ALKU, 0.0)
    for r in rivit:
        assert r["sum"] >= edellinen - 1e-9                                 # ei koskaan laske
        assert abs((r["sum"] - edellinen) - tulos["tunnit"].get(r["start"], 0.0)) < 1e-3
        edellinen = r["sum"]
    assert len(rivit) == (T.tunnin_alku(RAJA) - ALKU) // 3600


def test_toinen_ajo_ei_muuta_mitaan():
    h = historia(VUOROT, RAJA)
    eka = T.laske(h, [], 9000, None, ALKU, RAJA)
    toka = T.laske(h, [], 9000, None, ALKU, RAJA)
    assert T.tilastorivit(eka["tunnit"], ALKU, RAJA) == T.tilastorivit(toka["tunnit"], ALKU, RAJA)
    # myöhemmin raakahistoria on vanhentunut tuntitilastoiksi: jo lasketut tunnit pysyvät ennallaan
    tallessa = {str(k): v for k, v in eka["tunnit"].items()}
    karkea = T.laske([], [], 9000, None, ALKU, RAJA)
    assert T.yhdista(tallessa, karkea["tunnit"], ALKU, RAJA) == eka["tunnit"]
    assert T.yhdista_vuorot(eka["vuorot"], karkea["vuorot"], ALKU, RAJA) == eka["vuorot"]
    # aiempi alku: vain uusi väli lisätään
    lisa = {ALKU - 3600: 2.0, ALKU + 3600: 99.0}
    assert T.yhdista(tallessa, lisa, ALKU, RAJA) == {**eka["tunnit"], ALKU - 3600: 2.0}


def test_tuntitilastoista_karkea_vuoro():
    """Raakahistorian takaa: tuntien min/max/keskiarvo. Vuoro 18.00–20.00 → lämpenee + ylläpito, sitten pois."""
    rivit = []
    for i in range(48):
        h = ALKU + i * 3600
        if i == 18:
            rivit.append((h, 20.0, 80.0, 50.0))
        elif i == 19:
            rivit.append((h, 79.6, 80.4, 80.0))
        elif i == 20:
            rivit.append((h, 38.0, 80.0, 60.0))
        elif i == 21:
            rivit.append((h, 24.0, 38.0, 30.0))
        else:
            rivit.append((h, 20.0, 20.4, 20.2))
    tunnit, alut = T.laske_tunneista(rivit, 9000)
    assert alut == [ALKU + 18 * 3600]
    assert tunnit == {ALKU + 18 * 3600: 9.0, ALKU + 19 * 3600: 4.5}


def test_vanha_tuntitilastoista_tuore_raakana():
    raaka_alku = ALKU + 5 * PAIVA                              # recorder on poistanut sitä vanhemman raakahistorian
    tilasto = [(ALKU + i * 3600, 20.0, 20.4, 20.2) for i in range(5 * 24)]
    tilasto[2 * 24 + 18] = (ALKU + 2 * PAIVA + 18 * 3600, 20.0, 80.0, 50.0)
    tilasto[2 * 24 + 19] = (ALKU + 2 * PAIVA + 19 * 3600, 79.6, 80.4, 80.0)
    raaka = [r for r in historia(VUOROT[1:], RAJA) if r[0] >= raaka_alku] + [(raaka_alku, 20.0)]
    tulos = T.laske(raaka, tilasto, 9000, None, ALKU, RAJA)
    assert len(tulos["vuorot"]) == 3 and tulos["lahde"] == "tunti"
    assert abs(sum(tulos["tunnit"].values()) - (13.5 + 2 * 11.25)) < 1.0


def test_jaahtyva_ja_tasainen_ei_kuluta():
    raaka = [(ALKU + m * 60, max(20.0, 70 - m * 0.5)) for m in range(300)]
    tulos = T.laske(raaka, [], 9000, None, ALKU, RAJA)
    assert tulos["tunnit"] == {} and tulos["vuorot"] == []
    assert all(r["sum"] == 0 for r in T.tilastorivit({}, ALKU, ALKU + 5 * 3600))


def test_yhteenveto_sovellukselle():
    tulos = T.laske(historia(VUOROT, RAJA), [], 9000, None, ALKU, RAJA)
    y = T.yhteenveto(tulos["tunnit"], tulos["vuorot"], ALKU, RAJA, tulos["lahde"])
    assert y["saunavuoroja"] == 3 and abs(y["kwh"] - 33.75) < 1.1
    assert y["ensimmainen"] <= VUOROT[0] + 120 and y["viimeinen"] >= VUOROT[2] - 120
