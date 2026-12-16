"""🧖 Saunan kiuas lämpöanturin mukaan (Niko 16.12.2026): tila ja energia simuloidusta saunavuorosta. Ilman Home Assistantia."""
import importlib.util
import pathlib

POLKU = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra" / "laskenta.py"
spec = importlib.util.spec_from_file_location("laskenta_kiuas", POLKU)
L = importlib.util.module_from_spec(spec)
spec.loader.exec_module(L)

ALKU = 1_765_000_000


def aja(k, lampo, minuutit, alku=ALKU):
    """Minuutin välein: havainto ja kertymä edellisen minuutin teholla (kuten anturi). Palauttaa (kWh, tilat)."""
    kwh, tilat = 0.0, []
    for m in range(minuutit):
        tilat.append(k.havainto(alku + m * 60, lampo(m)))
        kwh += k.kertyma(alku + m * 60)
    kwh += k.kertyma(alku + (minuutit + 60) * 60)      # viive kurottuu kiinni
    return kwh, tilat


def saunavuoro(m, ovi=False):
    """20 → 80 °C 45 minuutissa, 1 h ylläpito (termostaatti ±0,4 °C), sitten jäähtyminen 0,7 °C/min."""
    if m < 45:
        t = 20 + m * 60 / 45
        if ovi and 30 <= m < 32:
            t -= 3.5                              # ovi auki: lyhyt pudotus, palaa
        return t
    if m < 105:
        return 80 + (0.4 if m % 6 < 3 else -0.4)
    return max(20.0, 80 - (m - 105) * 0.7)


def test_tavallinen_saunavuoro_11_25_kwh():
    k = L.Kiuas(9000)
    kwh, tilat = aja(k, saunavuoro, 200)
    assert "lampenee" in tilat and "yllapito" in tilat and tilat[-1] == "pois"
    assert abs(kwh - 11.25) <= 11.25 * 0.03, kwh       # 9 × 0,75 + 9 × 0,5 × 1


def test_oven_avaus_kesken_ei_sammuta():
    k = L.Kiuas(9000)
    kwh, tilat = aja(k, lambda m: saunavuoro(m, ovi=True), 200)
    assert all(t == "lampenee" for t in tilat[2:45])   # ei sammu oven avauksesta
    assert abs(kwh - 11.25) <= 11.25 * 0.03, kwh


def test_jaahtyva_sauna_ei_kuluta():
    k = L.Kiuas(9000)
    kwh, tilat = aja(k, lambda m: max(20.0, 70 - m * 0.5), 120)
    assert kwh == 0.0 and set(tilat) == {"pois"}


def test_yllapidon_turvaraja_3_h():
    k = L.Kiuas(9000)
    _, tilat = aja(k, lambda m: 20 + m * 4 / 3 if m < 45 else 80 + (0.3 if m % 4 < 2 else -0.3), 45 + 4 * 60)
    assert tilat[-1] == "pois" and "yllapito" in tilat


def test_yllapito_pros_saadettava_ja_talteen():
    k = L.Kiuas(9000, {"yllapito_pros": 0})
    kwh, _ = aja(k, saunavuoro, 200)
    assert abs(kwh - 6.75) <= 6.75 * 0.08, kwh        # termostaatin ±0,4 °C kohina siirtää tasanteen ~3 min
    k2 = L.Kiuas(9000, None, k.talteen())
    assert k2.tila == k.tila and k2.laskettu == k.laskettu and k2.jaksot == k.jaksot


def test_kelpo_kiuas():
    assert L.kelpo_kiuas({"nimi": "Kiuas", "teho_w": 9000})["asetukset"]["yllapito_pros"] == 50.0
    assert L.kelpo_kiuas({"teho_w": 9000, "asetukset": {"yllapito_pros": 30}})["asetukset"]["yllapito_pros"] == 30.0
    assert L.kelpo_kiuas({"teho_w": 0}) is None
    assert L.kelpo_kiuas({"teho_w": 9000, "asetukset": {"yllapito_pros": 150}}) is None
    assert L.kelpo_kiuas({"teho_w": 9000, "asetukset": {"tuntematon": 1}}) is None


def test_nikon_kiuas_6_kw_7_5_kwh():
    """Niko 16.12.2026: «Luulen, että kiukaan teho on 6 kW» → 6 × 0,75 + 6 × 0,5 × 1 = 7,5 kWh."""
    k = L.Kiuas(6000)
    kwh, _ = aja(k, saunavuoro, 200)
    assert abs(kwh - 7.5) <= 7.5 * 0.03, kwh


# ── Uudelleenkäynnistys kesken saunan (Home 1 16.12.2026): tila tunnin lämpöhistoriasta, ei «pois» kesken saunan ──
NYT = ALKU + 4 * 3600


def historia(lampo, minuutit=60):
    return [(NYT - (minuutit - m) * 60, lampo(m)) for m in range(minuutit + 1)]


def test_alustus_kesken_yllapidon_ei_pois():
    k = L.Kiuas(9000)
    assert k.alusta(historia(lambda m: 80 + (0.4 if m % 6 < 3 else -0.4)), NYT) == "yllapito"
    assert k.kertyma(NYT + 600, viive=False) == pytest_approx(4.5 * 600 / 3600)   # energia vasta käynnistyksestä


def test_alustus_kesken_lammityksen():
    k = L.Kiuas(9000)
    assert k.alusta(historia(lambda m: 20 + m, 30), NYT) == "lampenee"
    assert k.kertyma(NYT, viive=False) == 0.0                                       # ei energiaa ennen käynnistystä


def test_alustus_kylma_ja_jaahtyva_sauna_pois():
    assert L.Kiuas(9000).alusta(historia(lambda m: 22.0), NYT) == "pois"
    assert L.Kiuas(9000).alusta(historia(lambda m: 85 - m * 0.5), NYT) == "pois"     # 55 °C mutta selvästi huipun alla
    assert L.Kiuas(9000).alusta([], NYT) == "pois"


def pytest_approx(x):
    import pytest

    return pytest.approx(x, rel=1e-6)
