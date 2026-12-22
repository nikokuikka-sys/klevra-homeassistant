"""💧 CubicSecure-sovitin (HALLINTA 62, Niko 17.12.2026): ha-lksystemsin vuototila → Klevran vuotoanturi. Ilman HA:ta."""
import re
import importlib.util
import pathlib

JUURI = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra"
spec = importlib.util.spec_from_file_location("cubicsecure", JUURI / "cubicsecure.py")
C = importlib.util.module_from_spec(spec)
spec.loader.exec_module(C)
KONST = (JUURI / "const.py").read_text()
INIT = (JUURI / "__init__.py").read_text()
BS = (JUURI / "binary_sensor.py").read_text()
SEN = (JUURI / "sensor.py").read_text()


def test_vuototila_tunnistetaan_vain_lksystemsista():
    assert C.on_vuototila("lksystems", "LkUid_leak.leakState_ABC123")
    assert not C.on_vuototila("lksystems", "LkUid_valve_ABC123")
    assert not C.on_vuototila("muu", "LkUid_leak.leakState_ABC123")
    assert C.laite_tunnus("LkUid_leak.leakState_ABC123") == "ABC123"


def test_vuoto_tilasta():
    assert C.vuoto("noLeak") is False and C.vuoto("NOLEAK") is False
    assert C.vuoto("forceOpen") is False and C.tauolla("forceOpen") is True     # tauko ei ole vuoto
    assert C.vuoto("leak") is True and C.vuoto("microLeak") is True               # tuntematon ei-tyhjä = hälytys
    assert C.vuoto("unavailable") is None and C.vuoto(None) is None and C.vuoto("") is None


def test_katalogi_ja_alusta():
    assert '"angoyd/ha-lksystems": "lksystems"' in KONST and '"lksystems",' in KONST
    # Versio 62 tai uudempi (1.84.0 nosti 63:een); kiinteä numero punastuisi jokaisesta seuraavasta julkaisusta.
    assert int(re.search(r"HALLINTA_VERSIO = (\d+)", KONST).group(1)) >= 62
    assert '"binary_sensor"]' in INIT
    assert "BinarySensorDeviceClass.MOISTURE" in BS and "EVENT_ENTITY_REGISTRY_UPDATED" in BS
    assert "async_track_state_change_event" in BS and "liita(self, hass, lahde)" in BS


def test_jaetaan_kun_lahde_jaettu():
    i = INIT.index("def _jaettu")
    assert 'tila.attributes.get("cubicsecure")' in INIT[i:i + 2000]


def test_cubicdetector_nimi_ja_vuoto():
    """1.83.1: CubicDetectorin vuototila on samaa muotoa (ha-lksystems PR #148), nimi mallin mukaan."""
    assert C.on_vuototila("lksystems", "LkUid_leak.leakState_QCD123")
    assert C.vuoto_nimi("Cubic Detector") == "CubicDetector vuoto"
    assert C.vuoto_nimi("Cubic Secure") == "CubicSecure vuoto" and C.vuoto_nimi(None) == "CubicSecure vuoto"
    assert "vuoto_nimi(malli)" in BS and "laite.model" in BS


def test_cubicdetector_paristo():
    assert C.on_paristojannite("lksystems", "LkUid_currentBattery_QCD123")
    assert not C.on_paristojannite("lksystems", "LkUid_leak.leakState_QCD123")
    assert not C.on_paristojannite("muu", "LkUid_currentBattery_QCD123")
    assert C.paristo_tunnus("LkUid_currentBattery_QCD123") == "QCD123"
    assert C.paristo_prosentti("3000") == 100 and C.paristo_prosentti(3200) == 100
    assert C.paristo_prosentti(2976) == 95 and C.paristo_prosentti(2750) == 50
    assert C.paristo_prosentti(2500) == 0 and C.paristo_prosentti(2400) == 0
    assert C.paristo_prosentti("unavailable") is None and C.paristo_prosentti(None) is None and C.paristo_prosentti(0) is None
    assert "SensorDeviceClass.BATTERY" in SEN and "class CubicDetectorParisto" in SEN
    assert '"battery_type": "CR123A"' in SEN and "EVENT_ENTITY_REGISTRY_UPDATED" in SEN


def test_vuototilan_kolme_haaraa():
    """Home 1 17.12.2026: ei tietoa → unavailable (ei vuoto), tunnettu → oma tulkinta, tuntematon ei-tyhjä → vuoto + varoitus."""
    for ei_tietoa in ("unavailable", "unknown", "", None, "  ", "None"):
        assert C.vuoto(ei_tietoa) is None and not C.tuntematon_vuototila(ei_tietoa)
    assert C.vuoto("noleak") is False and not C.tuntematon_vuototila("noLeak")
    assert C.vuoto("leak") is True and C.tuntematon_vuototila("leak")     # arvolista varmistamatta → varoitus
    assert C.vuoto("outoArvo") is True and C.tuntematon_vuototila("outoArvo")
    assert "return t is not None and vuoto(t.state) is not None" in BS     # available: ei tietoa → unavailable
    assert "_LOGGER.warning" in BS and "tuntematon_vuototila(t.state)" in BS
