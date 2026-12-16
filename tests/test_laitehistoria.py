"""1.48.0: laitteen historia ja syyt (korjausehdotus klevra-home #187)."""
import importlib.util
import pathlib

_p = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra" / "laitehistoria.py"
_s = importlib.util.spec_from_file_location("laitehistoria", _p)
lh = importlib.util.module_from_spec(_s)
_s.loader.exec_module(lh)

E = "light.etupiha"


def r(when, state, **k):
    return {"entity_id": E, "state": state, "when": when, **k}


def test_syyt():
    assert lh.luokittele({"context_entity_id": "automation.liikevalo_eteinen", "context_entity_id_name": "Eteinen liike",
                          "context_source": "state of binary_sensor.eteinen_motion"})["syy"] == "liike"
    assert lh.luokittele({"context_entity_id": "automation.ulkovalot", "context_source": "time"})["syy"] == "ajastus"
    assert lh.luokittele({"context_entity_id": "automation.x", "context_source": "sun"})["syy"] == "ajastus"
    assert lh.luokittele({"context_entity_id": "automation.x", "context_source": "state of sensor.kosteus"})["syy"] == "automaatio"
    assert lh.luokittele({"context_event_type": "call_service", "context_user_id": "abc"})["syy"] == "kayttaja"
    assert lh.luokittele({"context_event_type": "call_service"})["syy"] == "klevra"
    assert lh.luokittele({})["syy"] == "kytkin"
    assert lh.luokittele({"context_entity_id": "script.ilta"})["syy"] == "skripti"


def test_kokoa_uusin_ensin_ja_yhdistaa_toistot():
    rivit = [r(100.0, "on", context_entity_id="automation.ulkovalot", context_source="time"),
             r(150.0, "on"), r(200.0, "off"), r(300.0, "unavailable"), r(400.0, "on"),
             {"entity_id": "light.muu", "state": "on", "when": 500.0}]
    t = lh.kokoa(E, rivit)
    assert [x["tila"] for x in t["tapahtumat"]] == ["on", "unavailable", "off", "on"]
    assert t["tapahtumat"][-1]["syy"] == "ajastus"
    assert t["tapahtumat"][1]["syy"] == "yhteys"
    assert t["paalle_kertaa"] == 2
    assert t["tapahtumat"][0]["paalla"] is True


def test_raja():
    rivit = [r(float(i), "on" if i % 2 else "off") for i in range(20)]
    t = lh.kokoa(E, rivit, raja=5)
    assert len(t["tapahtumat"]) == 5 and t["katkaistu"] is True
