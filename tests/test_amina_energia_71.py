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
