"""❄️ HALLINTA 126: vahdin automaation muoto ja luku (vahtiautomaatio.py). Ilman Home Assistantia."""
import copy
import importlib
import pathlib
import sys
import types

import pytest

_pkg = types.ModuleType("klevravahti")
_pkg.__path__ = [str(pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra")]
sys.modules["klevravahti"] = _pkg
va = importlib.import_module("klevravahti.vahtiautomaatio")


def s(**kw):
    return {"anturi": "sensor.ulko", "alle": 2, "yli": 5, "suunta": "ala", "laitteet": ["switch.kaapeli"], **kw}


def v(*saannot, **kw):
    return {"id": 7, "nimi": "Pakkasvahti", "saannot": list(saannot) or [s()], **kw}


def test_kirjoitettu_luetaan_samana():
    yla = s(anturi="sensor.kosteus", alle=55, yli=70.5, suunta="yla", laitteet=["fan.kph", "switch.b"])
    luettu = va.lue(va.rakenna(va.puhdista(v(s(), yla))))["7"]
    assert not luettu["muokattu"] and [luettu["saannot"][i] for i in (0, 1)] == [{**s(), "muokattu": False}, {**yla, "muokattu": False}]


def test_tarkistus_valein_ja_kaynnistyksessa():
    t = va.rakenna(va.puhdista(v()))[0]["trigger"]
    assert {"platform": "time_pattern", "minutes": "/30"} in t and {"platform": "homeassistant", "event": "start"} in t


def test_suunta_ratkaisee_kumpi_raja_kaynnistaa():
    for suunta, raja in (("ala", "below"), ("yla", "above")):
        haarat = va.rakenna(va.puhdista(v(s(suunta=suunta))))[0]["action"][0]["choose"]
        paalle = [h for h in haarat if h["sequence"][0]["service"] == "switch.turn_on"]
        assert len(paalle) == 1 and raja in paalle[0]["conditions"][0]


def test_viallinen_laite_ei_esta_muita():
    haarat = va.rakenna(va.puhdista(v(s(laitteet=["switch.a", "switch.b"]))))[0]["action"][0]["choose"]
    assert all(a["continue_on_error"] is True for h in haarat for a in h["sequence"])


@pytest.mark.parametrize("muutos,syy", [
    ({"laitteet": ["lock.ovi"]}, "laitteet_ei_kelpaa"), ({"laitteet": ["valve.vesi"]}, "laitteet_ei_kelpaa"), ({"laitteet": ["cover.talli"]}, "laitteet_ei_kelpaa"),
    ({"laitteet": ["climate.klevra_piiri_1"]}, "laitteet_ei_kelpaa"), ({"laitteet": ["switch.a", "switch.a"]}, "laitteet_ei_kelpaa"), ({"laitteet": []}, "laitteet_ei_kelpaa"),
    ({"laitteet": ["switch.a\n"]}, "laitteet_ei_kelpaa"), ({"anturi": "switch.a"}, "anturi_ei_kelpaa"), ({"anturi": "sensor.{{x}}"}, "anturi_ei_kelpaa"),
    ({"alle": 5}, "rajat_ei_kelpaa"), ({"alle": None}, "rajat_ei_kelpaa"), ({"yli": True}, "rajat_ei_kelpaa"), ({"yli": "nan"}, "rajat_ei_kelpaa"), ({"suunta": "x"}, "suunta_ei_kelpaa")])
def test_kelvoton_hylataan_kokonaan(muutos, syy):
    with pytest.raises(va.VahtiVirhe, match=syy):
        va.puhdista(v(s(), s(**muutos)))


def _editori(r):
    """Sama automaatio sellaisena kuin Home Assistantin editori sen tallentaa."""
    haarat = [{"conditions": [{**h["conditions"][0], "entity_id": [h["conditions"][0]["entity_id"]]}],
               "sequence": [{"action": a["service"], "metadata": {}, "data": {}, "target": {"entity_id": [a["target"]["entity_id"]]}, "continue_on_error": True} for a in h["sequence"]]}
              for h in r["action"][0]["choose"]]
    laukaisimet = [{"trigger": t["platform"], **{k: ([x] if k == "entity_id" else x) for k, x in t.items() if k != "platform"}} for t in r["trigger"]]
    return {"id": r["id"], "alias": "Oma nimi", "description": "", "mode": "queued", "max": 5, "triggers": laukaisimet, "conditions": [], "actions": [{"choose": haarat}]}


def test_editorin_tallennus_ei_ole_muokkaus():
    luettu = va.lue([_editori(va.rakenna(va.puhdista(v()))[0])])["7"]
    assert not luettu["muokattu"] and luettu["nimi"] == "Oma nimi" and luettu["saannot"][0]["alle"] == 2


def test_raja_muutettu_molempiin_paikkoihin_nakyy():
    r = _editori(va.rakenna(va.puhdista(v()))[0])
    r["triggers"][0]["below"] = r["actions"][0]["choose"][0]["conditions"][0]["below"] = 1
    luettu = va.lue([r])["7"]
    assert not luettu["muokattu"] and luettu["saannot"][0]["alle"] == 1


@pytest.mark.parametrize("muuta", [
    lambda r: r["trigger"][0].update(below=1),                                                      # raja vain laukaisimeen
    lambda r: r["trigger"].pop(2),                                                                  # tarkistus pois
    lambda r: r["condition"].append({"condition": "state", "entity_id": "person.a", "state": "home"}),
    lambda r: r["action"].append({"service": "notify.x"}),
    lambda r: r["action"][0]["choose"][0]["sequence"].append({"service": "switch.turn_on", "target": {"entity_id": "switch.muu"}}),
    lambda r: r["action"][0]["choose"][1]["sequence"].clear(),
    lambda r: r["action"][0]["choose"][0]["sequence"][0].update(enabled=False),
    lambda r: r.update(action=[]), lambda r: r.update(trigger=None), lambda r: r.update(use_blueprint={"path": "x"})])
def test_muu_muutos_on_muokattu(muuta):
    r = copy.deepcopy(va.rakenna(va.puhdista(v()))[0])
    muuta(r)
    assert va.lue([r])["7"]["muokattu"] is True


def test_muut_automaatiot_eivat_kuulu_vahteihin():
    assert va.lue([{"id": "klevra_vahtix"}, {"id": "klevra_tilanne_7"}, {"id": 5}, "x", None, {"id": "klevra_vahti_7_6"}]) == {} and va.lue(None) == {}


def test_viat_laite_ei_totellut_tai_ei_vastaa():
    """1.1.2027: epäonnistunut laitekutsu näkyviin. Vain kun raja on ylitetty ja sääntö on päällä; rajojen välissä ei odotusta."""
    saanto = {**s(laitteet=["switch.kaapeli", "switch.pilvi", "switch.ok"]), "paalla": True, "muokattu": False}
    tilat = {"sensor.ulko": "1.5", "switch.kaapeli": "off", "switch.pilvi": "unavailable", "switch.ok": "on"}
    assert va.viat([saanto], tilat.get) == [{"laite": "switch.kaapeli", "syy": "vaara_tila"}, {"laite": "switch.pilvi", "syy": "ei_vastaa"}]
    assert va.viat([saanto], {**tilat, "sensor.ulko": "3"}.get) == []                       # rajojen välissä
    assert va.viat([saanto], {**tilat, "sensor.ulko": "unavailable"}.get) == []             # ei lukemaa: ei väitetä mitään
    assert va.viat([saanto], {**tilat, "sensor.ulko": "9"}.get) == [{"laite": "switch.pilvi", "syy": "ei_vastaa"}, {"laite": "switch.ok", "syy": "vaara_tila"}]
    assert va.viat([{**saanto, "paalla": False}], tilat.get) == [] and va.viat([{**saanto, "muokattu": True}], tilat.get) == []
    yla = {**s(anturi="sensor.kosteus", alle=50, yli=65, suunta="yla", laitteet=["fan.kph"]), "paalla": True, "muokattu": False}
    assert va.viat([yla], {"sensor.kosteus": "80", "fan.kph": "off"}.get) == [{"laite": "fan.kph", "syy": "vaara_tila"}]
    assert va.viat([yla], {"sensor.kosteus": "80", "fan.kph": "on"}.get) == []
    assert va.viat([yla], {"sensor.kosteus": "80"}.get) == [{"laite": "fan.kph", "syy": "ei_vastaa"}]
