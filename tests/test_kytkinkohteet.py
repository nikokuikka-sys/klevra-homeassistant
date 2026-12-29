"""🔘 Kytkimen kohteiden säännöt ilman Home Assistantia (kytkinkohteet.py)."""
import pytest

from test_silta import _lataa

_lataa("suojatut")
K = _lataa("kytkinkohteet")

IEEE = "00:11:22:33:44:55:66:03"
PARI = [{"laite_id": "d", "kanava": 4, "komento": "on", "teko": "paalle"}, {"laite_id": "d", "kanava": 4, "komento": "off", "teko": "pois"}]


def pyynto(**x):
    return {"nimi": "Kylpyhuone: painikkeet 7 ja 8 → Puhallin", "laukaisimet": PARI, "kohde": "fan.puhallin", "sammuu_min": 30, "kosteus_jatkaa": True, **x}


def tark(**x):
    return K.tarkista(pyynto(**x), lambda l: IEEE if l == "d" else None)


def hylkaa(syy, **x):
    with pytest.raises(K.KohdeVirhe) as e:
        tark(**x)
    assert str(e.value) == syy


def test_rivi_ja_takaisinluku():
    s = tark()
    r = K.rivi(s)
    assert r["id"].startswith("klevra_kohde_") and [t["event_data"] for t in r["triggers"]] == [
        {"device_ieee": IEEE, "endpoint_id": 4, "command": "on"}, {"device_ieee": IEEE, "endpoint_id": 4, "command": "off"}]
    assert K.lue(r) == {**s, "muokattu": False}
    r["actions"].append({"action": "lock.unlock"})
    assert K.lue(r)["muokattu"] is True
    assert K.lue({"id": r["id"], "alias": "x"})["muokattu"] is True and K.lue({"id": "klevra_muu"}) is None


def test_event_entiteetti():
    s = K.tarkista({"nimi": "x", "kohde": "light.a", "laukaisimet": [{"entity_id": "event.nappi", "tyyppi": "short_press", "teko": "vaihto"}]})
    assert K.lue(K.rivi(s)) == {**s, "muokattu": False}


def test_sama_painike_sama_tunnus():
    yksi = [{**PARI[0], "teko": "vaihto"}]
    assert tark()["tunnus"] == tark(kohde="switch.x")["tunnus"] == tark(laukaisimet=yksi)["tunnus"] != tark(laukaisimet=[{**PARI[1], "teko": "vaihto"}])["tunnus"]


def test_hylkaykset():
    for k in ("lock.ovi", "climate.lattia", "cover.portti", "valve.vesi", "alarm_control_panel.a", "water_heater.x", "input_boolean.a", "automation.x", "button.x", None, 5, "fan.A"):
        hylkaa("kohde_ei_kelpaa", kohde=k)
    for a in (0, 5, 45, 121, True, "30", 30.5):
        hylkaa("aika_ei_kelpaa", sammuu_min=a)
    hylkaa("kytkinta_ei_loydy", laukaisimet=[{**PARI[0], "laite_id": "muu"}, PARI[1]])
    hylkaa("laukaisin_ei_kelpaa", laukaisimet=[PARI[0], {**PARI[0], "teko": "pois"}])
    hylkaa("laukaisin_ei_kelpaa", laukaisimet=[{**PARI[0], "komento": "on{{ x }}"}, PARI[1]])
    hylkaa("teko_ei_kelpaa", laukaisimet=[{**PARI[0], "teko": "aja"}], sammuu_min=None)
    hylkaa("teko_ei_kelpaa", kohde="scene.x", laukaisimet=[{**PARI[0], "teko": "vaihto"}], sammuu_min=None)
    hylkaa("aika_ei_kelpaa", kohde="scene.x", laukaisimet=[{**PARI[0], "teko": "aja"}])
    hylkaa("kohde_ei_kelpaa", tilanne="4")
    hylkaa("nimi_puuttuu", nimi="{{ }}")


def test_skriptin_sisalto():
    a = [{"delay": 5}, {"action": "light.turn_off", "target": {"entity_id": ["light.a", "light.b"]}},
         {"choose": [{"conditions": [], "sequence": [{"service": "switch.turn_on", "entity_id": "switch.c"}]}], "default": [{"scene": "scene.d"}]},
         {"if": [], "then": [{"action": "script.muu"}], "else": [{"parallel": [{"action": "media_player.media_stop", "target": {"entity_id": "media_player.e"}}]}]},
         {"repeat": {"count": 2, "sequence": [{"action": "fan.turn_on", "target": {"entity_id": "fan.f"}}]}}, {"action": "notify.x", "data": {"message": "{{ x }}"}},
         {"action": "lock.unlock", "enabled": False}]
    assert sorted(K.sisalto(a)) == sorted([("turn_off", "light.a"), ("turn_off", "light.b"), ("turn_on", "switch.c"), ("turn_on", "scene.d"), ("turn_on", "script.muu"), ("media_stop", "media_player.e"), ("turn_on", "fan.f")])


@pytest.mark.parametrize("askel,syy", [
    ({"action": "lock.unlock", "target": {"entity_id": "lock.a"}}, "sisalto_tuntematon"), ({"action": "climate.turn_on", "target": {"entity_id": "climate.a"}}, "sisalto_tuntematon"),
    ({"action": "cover.open_cover"}, "sisalto_tuntematon"), ({"action": "input_boolean.turn_on", "target": {"entity_id": "input_boolean.a"}}, "sisalto_tuntematon"),
    ({"action": "shell_command.x"}, "sisalto_tuntematon"), ({"action": "scene.apply", "data": {"entities": {"lock.a": "unlocked"}}}, "sisalto_tuntematon"),
    ({"event": "avaa_ovi"}, "sisalto_tuntematon"), ({"device_id": "x", "domain": "lock", "type": "unlock", "entity_id": "y"}, "sisalto_tuntematon"),
    ({"action": "{{ x }}"}, "sisalto_ei_luettavissa"), ({"action": "light.turn_on", "target": {"entity_id": "{{ x }}"}}, "sisalto_ei_luettavissa"),
    ({"action": "switch.turn_on", "target": "{{ x }}"}, "sisalto_ei_luettavissa"), ({"action": "switch.turn_on", "target": {"label_id": "x"}}, "sisalto_ei_luettavissa"),
    ({"action": "switch.turn_on", "target": {"entity_id": "all"}}, "sisalto_ei_luettavissa"), ({"action": "switch.turn_on"}, "sisalto_ei_luettavissa"),
    ({"action": "script.reload"}, "sisalto_tuntematon"), ("x", "sisalto_ei_luettavissa")])
def test_skripti_hylataan_myos_haaran_sisalla(askel, syy):
    for a in ([askel], [{"if": [], "then": [{"choose": [{"conditions": [], "sequence": [askel]}]}]}], [{"parallel": [{"sequence": [askel]}]}], [{"sequence": [askel]}]):
        with pytest.raises(K.KohdeVirhe) as e:
            K.sisalto(a)
        assert str(e.value) == syy
    for tyhja in (None, [], {}):
        with pytest.raises(K.KohdeVirhe):
            K.sisalto(tyhja)


def test_kuvaus():
    assert K.kuvaus([("turn_off", "light.a"), ("turn_off", "light.b"), ("media_stop", "media_player.x")]) == [{"laji": "light", "teko": "pois", "n": 2}, {"laji": "media_player", "teko": "pois", "n": 1}]
