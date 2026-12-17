"""💧 CubicSecure-sovitin (HALLINTA 62, Niko 17.12.2026): ha-lksystemsin vuototila → Klevran vuotoanturi. Ilman HA:ta."""
import importlib.util
import pathlib

JUURI = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra"
spec = importlib.util.spec_from_file_location("cubicsecure", JUURI / "cubicsecure.py")
C = importlib.util.module_from_spec(spec)
spec.loader.exec_module(C)
KONST = (JUURI / "const.py").read_text()
INIT = (JUURI / "__init__.py").read_text()
BS = (JUURI / "binary_sensor.py").read_text()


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
    assert "HALLINTA_VERSIO = 62" in KONST
    assert '"binary_sensor"]' in INIT
    assert "BinarySensorDeviceClass.MOISTURE" in BS and "EVENT_ENTITY_REGISTRY_UPDATED" in BS
    assert "async_track_state_change_event" in BS and "self._attr_device_info" in BS


def test_jaetaan_kun_lahde_jaettu():
    i = INIT.index("def _jaettu")
    assert 'tila.attributes.get("cubicsecure")' in INIT[i:i + 2000]
