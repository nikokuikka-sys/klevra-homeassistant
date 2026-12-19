"""⚡ HALLINTA_VERSIO 71 (Niko 18.12.2026): laske energia tehosta (integraaliapuri) ja Amina S -laturin quirk."""
import importlib.util
import pathlib
from types import SimpleNamespace as N

JUURI = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra"


def _lataa(nimi):
    spec = importlib.util.spec_from_file_location(nimi, JUURI / f"{nimi}.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


A = _lataa("aminaquirk")
E = _lataa("energiaapuri")


# ── Amina-quirk ────────────────────────────────────────────────────────────────────────────────────────────────────

def test_quirk_on_upstream_pr_tekijamerkinnalla():
    t = A.quirk_teksti()
    assert "PR #5450" in t and "Apache License 2.0" in t and "attaxia" in t
    assert 'QuirkBuilder("amina distribution AS", "amina S")' in t and "cluster_id: Final = 0xFEE7" in t
    compile(t, "amina_s.py", "exec")  # kelvollista Pythonia


def test_tunnistus_ja_versio():
    assert A.on_amina("amina distribution AS", "amina S") and A.on_amina(" Amina Distribution AS ", "AMINA S")
    assert not A.on_amina("amina distribution AS", "amina X") and not A.on_amina(None, None)
    assert A.versio_riittaa("2.4.1") and A.versio_riittaa("2.5.1") and A.versio_riittaa("3.0")
    assert not A.versio_riittaa("2.4.0") and not A.versio_riittaa(None) and not A.versio_riittaa("x")


def test_kaytossa_vertaa_asennusta_ja_kaynnistysta():
    assert A.kaytossa(100.0, 200.0) is True       # asennettu ennen käynnistystä → HA latasi sen
    assert A.kaytossa(300.0, 200.0) is False      # asennettu käynnistyksen jälkeen → vaatii uudelleenkäynnistyksen
    assert A.kaytossa(None, 200.0) is None and A.kaytossa(100.0, None) is None   # ei arvata


def test_kaynnistysaika_on_menneisyydessa_tai_none():
    import time
    a = A.kaynnistysaika()
    assert a is None or 0 < a <= time.time()


def test_yaml_ilman_zha_lohkoa_lisataan_merkinnalla():
    uusi, h = A.suunnittele_yaml("default_config:\n\nhttp:\n  use_x_forwarded_for: true\n")
    assert h == "custom_zha_quirks" and uusi.endswith("zha:\n  custom_quirks_path: /config/custom_zha_quirks/\n")
    assert A.MERKKI in uusi and uusi.startswith("default_config:\n\nhttp:\n  use_x_forwarded_for: true\n")


def test_yaml_zha_lohkoon_lisataan_avain_samalla_sisennyksella():
    uusi, h = A.suunnittele_yaml("zha:\n    database_path: /config/zigbee.db\n# kommentti\nlogger:\n  default: info\n")
    assert uusi == ("zha:\n    database_path: /config/zigbee.db\n    custom_quirks_path: /config/custom_zha_quirks/\n"
                    "# kommentti\nlogger:\n  default: info\n") and h == "custom_zha_quirks"


def test_yaml_kayttajan_oma_polku_voittaa():
    uusi, h = A.suunnittele_yaml("zha:\n  custom_quirks_path: /config/omat_quirkit/\n")
    assert uusi is None and h == "omat_quirkit"


def test_yaml_ristiriidat_eivat_muuta_mitaan():
    for teksti, syy in (("zha: !include zha.yaml\n", "zha_asetus_muualla"), ("zha:\n  x: 1\nzha:\n  y: 2\n", "zha_ristiriita"),
                        ("zha:\n  custom_quirks_path: !secret q\n", "zha_asetus_muualla")):
        try:
            A.suunnittele_yaml(teksti)
            raise AssertionError("piti nostaa Ristiriita")
        except A.Ristiriita as e:
            assert e.syy == syy


# ── Laske energia tehosta ──────────────────────────────────────────────────────────────────────────────────────────

def test_vain_tehoanturi():
    assert E.on_teho({"device_class": "power", "unit_of_measurement": "W"}) and E.on_teho({"unit_of_measurement": "kW"})
    assert not E.on_teho({"device_class": "energy", "unit_of_measurement": "kWh"}) and not E.on_teho({"unit_of_measurement": "A"})


def test_syote_ja_nimi():
    s = E.syote("Laturi energia (Klevra)", "sensor.amina_total_power")
    assert s == {"name": "Laturi energia (Klevra)", "source": "sensor.amina_total_power", "method": "left", "round": 3,
                 "unit_prefix": "k", "unit_time": "h"}
    assert E.apurin_nimi("Sähköauton laturi Total power", "sensor.x") == "Sähköauton laturi Total power energia (Klevra)"
    assert len(E.apurin_nimi("a" * 200, "sensor.x")) <= 80 and E.apurin_nimi(None, "sensor.laturi_teho") == "laturi teho energia (Klevra)"


def test_olemassa_oleva_apuri_palautetaan_eika_toista_tehda():
    e1 = N(entry_id="1", options={"source": "sensor.muu"}, data={})
    e2 = N(entry_id="2", options={}, data={"source": "sensor.amina_total_power"})
    assert E.olemassa([e1, e2], "sensor.amina_total_power") is e2 and E.olemassa([e1], "sensor.amina_total_power") is None


def test_energia_merkinta_rekisterista():
    assert E.on_energia_merkinta(N(domain="sensor", device_class=None, original_device_class="energy", unit_of_measurement="kWh"))
    assert E.on_energia_merkinta(N(domain="sensor", device_class=None, original_device_class=None, unit_of_measurement="Wh"))
    assert not E.on_energia_merkinta(N(domain="sensor", device_class=None, original_device_class="power", unit_of_measurement="W"))
    assert not E.on_energia_merkinta(N(domain="number", device_class=None, original_device_class=None, unit_of_measurement="kWh"))


def _ha_tekaistu(monkeypatch, laitteen_rivit):
    """homeassistant.helpers.{entity,device}_registry tekaistuina: luo() tuo ne vasta ajossa."""
    import sys
    import types

    ha, apu = types.ModuleType("homeassistant"), types.ModuleType("homeassistant.helpers")
    erm, drm = types.ModuleType("homeassistant.helpers.entity_registry"), types.ModuleType("homeassistant.helpers.device_registry")
    lahde = N(entity_id="sensor.laturi_teho", device_id="d1", area_id=None, domain="sensor")
    reg = N(async_get=lambda eid: lahde if eid == lahde.entity_id else None)
    erm.async_get = lambda _h: reg
    erm.async_entries_for_device = lambda _r, d: [lahde, *laitteen_rivit] if d == "d1" else []
    erm.async_entries_for_config_entry = lambda _r, _e: []
    drm.async_get = lambda _h: N(async_get=lambda _d: None)
    apu.entity_registry, apu.device_registry = erm, drm
    for nimi, m in (("homeassistant", ha), ("homeassistant.helpers", apu), ("homeassistant.helpers.entity_registry", erm),
                    ("homeassistant.helpers.device_registry", drm)):
        monkeypatch.setitem(sys.modules, nimi, m)
    luotu = []

    async def init(*_a, **_k):
        luotu.append("init")
        return {"flow_id": "f"}

    async def configure(*_a, **_k):
        return {"type": "abort"}

    hass = N(states=N(get=lambda _e: N(attributes={"device_class": "power", "unit_of_measurement": "W", "friendly_name": "Laturi"})),
             config_entries=N(async_entries=lambda _d: [], flow=N(async_init=init, async_configure=configure)))
    return hass, luotu


def test_laitteella_jo_energia_ei_luoda_apuria(monkeypatch):
    """🔴 Automaattinen jonotus (Niko 18.12. klo 8.5x): laitteen oma kWh-anturi (myös tavoittamaton) estää toisen mittarin."""
    import asyncio

    import pytest

    kwh = N(entity_id="sensor.laturi_energia", domain="sensor", device_class=None, original_device_class="energy", unit_of_measurement="kWh")
    hass, luotu = _ha_tekaistu(monkeypatch, [kwh])
    with pytest.raises(ValueError, match="on_jo_energia"):
        asyncio.run(E.luo(hass, "sensor.laturi_teho"))
    assert luotu == []
    # Ilman energia-anturia apurin luonti alkaa (tekaistu flow keskeyttää → apurin_luonti_epaonnistui).
    hass, luotu = _ha_tekaistu(monkeypatch, [])
    with pytest.raises(ValueError, match="apurin_luonti_epaonnistui"):
        asyncio.run(E.luo(hass, "sensor.laturi_teho"))
    assert luotu == ["init"]


def test_toiminnot_listalla():
    const = _lataa("const")
    assert {"energia_integraali", "amina_quirk_tila", "amina_quirk_asenna", "amina_quirk_poista"} <= set(const.HALLINTA_TOIMINNOT)
    h = (JUURI / "hallinta.py").read_text(encoding="utf-8")
    assert all(f"async def _{t}(" in h for t in ("energia_integraali", "amina_quirk_tila", "amina_quirk_asenna", "amina_quirk_poista"))


def test_hallinta_hylkaa_kelvottoman_entiteetin():
    import asyncio

    from test_silta import hallinta

    class _Hass:
        states = N(get=lambda _e: None)

    h = hallinta.Hallinta(_Hass())
    for eid in ("", "light.olohuone", "sensor.Väärä"):
        try:
            asyncio.run(h._energia_integraali({"entiteetti": eid}))
            raise AssertionError(eid)
        except hallinta.Hylatty as e:
            assert str(e) == "laite_ei_kelpaa"
