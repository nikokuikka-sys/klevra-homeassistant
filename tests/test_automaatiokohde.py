"""HA:n oman automaation kohteen vaihto ja irrotus (1.64.0, #347). Ilman Home Assistantia."""
import importlib.util
import json
import pathlib

import pytest

KANSIO = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra"
spec = importlib.util.spec_from_file_location("automaatiokohde", KANSIO / "automaatiokohde.py")
K = importlib.util.module_from_spec(spec)
spec.loader.exec_module(K)


def rivi():
    return {
        "id": "1700000000001", "alias": "Aamu", "mode": "single",
        "trigger": [{"platform": "state", "entity_id": "binary_sensor.liike"}, {"platform": "time", "at": "06:00:00"}],
        "condition": [{"condition": "state", "entity_id": "input_boolean.koti", "state": "on"}],
        "action": [
            {"service": "light.turn_on", "target": {"entity_id": ["light.a", "light.b"]}},
            {"service": "switch.turn_off", "target": {"entity_id": "switch.kahvi"}},
            {"service": "light.turn_off", "entity_id": "light.a"},
        ],
    }


def test_vaihto_korvaa_kaikkialla_ja_ei_kahdenna():
    r = rivi()
    r["action"][0]["target"]["entity_id"] = ["light.a", "light.c", "light.b"]
    ulos, n, tyhjeni = K.muokkaa(r, "light.a", "light.c")
    assert ulos["action"][0]["target"]["entity_id"] == ["light.c", "light.b"]   # light.c ei kahdennu
    assert ulos["action"][2]["entity_id"] == "light.c"
    assert n >= 2 and not tyhjeni
    assert r["action"][2]["entity_id"] == "light.a"   # alkuperäinen koskematta


def test_irrotus_listasta_poistaa_vain_laitteen():
    ulos, n, tyhjeni = K.muokkaa(rivi(), "light.a", None)
    assert ulos["action"][0]["target"]["entity_id"] == ["light.b"]
    assert not tyhjeni and n >= 1


def test_irrotus_ainoasta_kohteesta_poistaa_koko_toimen_ei_vain_kohdetta():
    """Turvallisuus: `light.turn_off` ilman kohdetta voisi sammuttaa KAIKKI valot."""
    ulos, _, _ = K.muokkaa(rivi(), "switch.kahvi", None)
    assert all(a.get("service") != "switch.turn_off" for a in ulos["action"])
    ulos2, _, _ = K.muokkaa(rivi(), "light.a", None)
    assert all(not (a.get("service") == "light.turn_off") for a in ulos2["action"])   # suora entity_id-toimi pois kokonaan
    for a in ulos2["action"]:
        assert a.get("target") or a.get("entity_id")


def test_laukaisin_ja_ehto_poistuvat_kokonaan():
    ulos, _, _ = K.muokkaa(rivi(), "binary_sensor.liike", None)
    assert [t.get("platform") for t in ulos["trigger"]] == ["time"]
    ulos, _, _ = K.muokkaa(rivi(), "input_boolean.koti", None)
    assert ulos["condition"] == []


def test_tyhjeni_kun_kaikki_toimet_tai_laukaisimet_loppuvat():
    r = {"id": "2", "alias": "x", "trigger": [{"platform": "state", "entity_id": "binary_sensor.liike"}],
         "action": [{"service": "light.turn_on", "target": {"entity_id": "light.a"}}]}
    _, _, t1 = K.muokkaa(r, "light.a", None)
    _, _, t2 = K.muokkaa(r, "binary_sensor.liike", None)
    assert t1 and t2
    _, _, t3 = K.muokkaa(r, "light.a", "light.b")
    assert not t3


def test_ei_muokattava_blueprint_juuritaso_ja_virheelliset():
    with pytest.raises(K.EiMuokattava):
        K.muokkaa({"id": "3", "use_blueprint": {"path": "x.yaml", "input": {"valo": "light.a"}}}, "light.a", "light.b")
    with pytest.raises(K.EiMuokattava):
        K.muokkaa({"id": "4", "entity_id": "light.a"}, "light.a", None)   # juuritason kohdetta ei poisteta
    with pytest.raises(K.EiMuokattava):
        K.muokkaa(rivi(), "ei_entiteetti", "light.b")
    with pytest.raises(K.EiMuokattava):
        K.muokkaa(rivi(), "light.a", "ei_entiteetti")
    with pytest.raises(K.EiMuokattava):
        K.muokkaa("ei rivi", "light.a", "light.b")


def test_ei_osumaa_ei_muutoksia():
    ulos, n, tyhjeni = K.muokkaa(rivi(), "light.puuttuu", "light.x")
    assert n == 0 and ulos == rivi() and not tyhjeni


def test_hallinta_sidonnat_versiot_ja_toiminto():
    """Lähdetarkistus (hallinta.py tarvitsee Home Assistantin): toiminto rekisteröity, versio 42 / 1.64.0, Klevran omat ja blueprint ulkona."""
    c = (KANSIO / "const.py").read_text(encoding="utf-8")
    h = (KANSIO / "hallinta.py").read_text(encoding="utf-8")
    import re as _re
    hv = int(_re.search(r"^HALLINTA_VERSIO = (\d+)", c, _re.M).group(1))
    lv = tuple(int(x) for x in _re.search(r'^LISAOSA_VERSIO = "([\d.]+)"', c, _re.M).group(1).split("."))
    # Versio vähintään (Home 1 numeroi julkaisussa; tarkka arvo rikkoisi testin joka julkaisussa).
    assert '"ha_automaatio_kohde"' in c and hv >= 42 and lv >= (1, 64, 0)
    assert tuple(int(x) for x in json.loads((KANSIO / "manifest.json").read_text(encoding="utf-8"))["version"].split(".")) == lv
    rungo = h[h.index("async def _ha_automaatio_kohde"):h.index("async def _automaatio_poista")]
    assert "tid.startswith(self.AUTOMAATIO_ETULIITE)" in rungo and "ha_automaatio_ei_muokattava" in rungo and "ha_automaatio_tyhjenisi" in rungo
    assert '"edellinen": edellinen' in rungo and 'tiedot.get("palauta")' in rungo and "_lataa_automaatiot" in rungo
    assert "bool(uusi) == poista" in rungo   # täsmälleen yksi: uusi tai poista
