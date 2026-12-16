"""🧖 Kiukaan tila omana anturina (HALLINTA 50, Niko 16.12.2026): saunatila alkaa ja päättyy kiukaan tunnistuksesta."""
import pathlib

from test_liitetyt import _lataa_sensor

KONST = (pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra" / "const.py").read_text()


def test_tila_anturi_seuraa_energia_anturin_havaintoa(monkeypatch):
    S = _lataa_sensor(monkeypatch)
    tieto = {"nimi": "Kiuas", "teho_w": 9000, "asetukset": {}}
    k = S.Kiuas(9000, {})
    k.kuuntelijat = []
    tila = S.KiuasTila(None, "sensor.sauna_lampo", tieto, k)
    assert tila._attr_unique_id == "klevra_kiuas_tila_sensor.sauna_lampo_kiuas"
    assert tila._attr_name == "Kiuas tila" and tila._attr_options == ["pois", "lampenee", "yllapito"]
    assert tila.native_value == "pois"
    a = tila.extra_state_attributes
    assert a["kiuas_tila_anturi"] is True and a["lahde"] == "sensor.sauna_lampo" and "arvio" not in a   # ei energia-arvio
    # lämpö nousee → tilakone «lampenee» → tila-anturi näyttää saman
    for m in range(8):
        k.havainto(1_765_000_000 + m * 60, 20 + m * 1.5)
    assert tila.native_value == "lampenee"


def test_energia_anturi_ilmoittaa_tila_anturille():
    src = (pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra" / "sensor.py").read_text()
    i = src.index("class KiuasEnergia")
    assert 'for f in list(getattr(self._k, "kuuntelijat", [])):' in src[i:]
    assert "uudet.append(KiuasTila(hass, eid, k, kiuas))" in src and "kiuas.kuuntelijat = []" in src
    assert int(__import__("re").search(r"^HALLINTA_VERSIO = (\d+)", KONST, __import__("re").M).group(1)) >= 50   # myöhemmät erät nostavat


def test_tila_anturi_jaetaan_kuten_arvio():
    src = (pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra" / "__init__.py").read_text()
    i = src.index("def _jaettu")
    assert 'tila.attributes.get("kiuas_tila_anturi")' in src[i:i + 1600]


def test_tila_tuntematon_ennen_alustusta(monkeypatch):
    S = _lataa_sensor(monkeypatch)
    k = S.Kiuas(9000, {})
    k.alustettu = False
    tila = S.KiuasTila(None, "sensor.sauna_lampo", {"nimi": "Kiuas", "teho_w": 9000, "asetukset": {}}, k)
    assert tila.native_value is None            # ei «pois» käynnistyksessä → saunatila ei pääty kesken saunan
    k.alusta([(1_765_000_000 + m * 60, 80.0) for m in range(30)], 1_765_000_000 + 1800)
    assert tila.native_value == "yllapito"
