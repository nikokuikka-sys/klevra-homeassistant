"""Arvioidun tehon ja energian laskenta (1.16.0). Ilman Home Assistantia."""
import importlib.util
import pathlib

POLKU = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra" / "laskenta.py"
spec = importlib.util.spec_from_file_location("laskenta", POLKU)
L = importlib.util.module_from_spec(spec)
spec.loader.exec_module(L)


def test_kelpo_teho():
    assert L.kelpo_teho("60") == 60.0
    assert L.kelpo_teho(7.26) == 7.3
    for huono in (0, -5, "x", None, float("nan"), 20001):
        assert L.kelpo_teho(huono) is None


def test_teho_paalla_ja_pois():
    assert L.arvioi_teho("on", 60) == 60.0
    assert L.arvioi_teho("off", 60) == 0.0
    assert L.arvioi_teho("heat", 1000) == 1000.0


def test_tuntematon_tila_ei_keksi_kulutusta():
    assert L.arvioi_teho("unavailable", 60) == 0.0
    assert L.arvioi_teho("unknown", 60) == 0.0


def test_himmennetty_valo_kirkkauden_suhteessa():
    assert L.arvioi_teho("on", 60, 255) == 60.0
    assert L.arvioi_teho("on", 60, 127.5) == 30.0
    assert L.arvioi_teho("on", 60, None) == 60.0
    assert L.arvioi_teho("on", 60, 999) == 60.0  # kelvoton kirkkaus → nimellisteho


def test_kertyma():
    assert abs(L.kertyma_kwh(60, 3600) - 0.06) < 1e-9
    assert abs(L.kertyma_kwh(1000, 1800) - 0.5) < 1e-9
    assert L.kertyma_kwh(60, -5) == 0.0
    assert L.kertyma_kwh(60, 90000) == 0.0  # kellon hyppy ei kerrytä vuorokautta enempää
    assert L.kertyma_kwh(0, 3600) == 0.0


def test_tv_tauolla_ja_muut_laitteet_paalla_1_37():
    """1.37.0: televisio tauolla kuluttaa (ruutu päällä); valmiustila ei. Imuri ja varaaja omilla tiloillaan."""
    assert L.arvioi_teho("paused", 90) == 90.0
    assert L.arvioi_teho("buffering", 90) == 90.0
    assert L.arvioi_teho("standby", 90) == 0.0
    assert L.arvioi_teho("idle", 90) == 0.0
    assert L.arvioi_teho("cleaning", 40) == 40.0
    assert L.arvioi_teho("docked", 40) == 0.0
    assert L.arvioi_teho("eco", 2000) == 2000.0
    assert L.arvioi_teho("off", 2000) == 0.0


def test_mediasoittimen_idle_on_paalla_mutta_ei_muilla():
    """#406: Elisa Viihde valikossa (idle) kuluttaa; standby ja off eivät. Imuri telakassa (idle) ei kuluta."""
    assert L.arvioi_teho("idle", 155, domain="media_player") == 155.0
    assert L.arvioi_teho("standby", 155, domain="media_player") == 0.0
    assert L.arvioi_teho("off", 155, domain="media_player") == 0.0
    assert L.arvioi_teho("idle", 40, domain="vacuum") == 0.0
    assert L.arvioi_teho("idle", 40) == 0.0
