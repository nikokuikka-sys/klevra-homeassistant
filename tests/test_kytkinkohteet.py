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


def viisi(painike, teko="vaihto", tapa="lyhyt", **x):
    return {"laite_id": "d", "painike": painike, "tapa": tapa, "teko": teko, **x}


@pytest.mark.parametrize("tarjoaa", (True, False))
def test_viisinappinen_laukaisin(tarjoaa):
    """Laitelaukaisin, jos laite tarjoaa sen, muuten zha_event argumentteineen. Kumpikin luetaan takaisin samaksi painikkeeksi."""
    s = K.tarkista(pyynto(laukaisimet=[viisi("vasen")]), lambda _l: IEEE, lambda l, e: tarjoaa and (l, e) == ("d", ("remote_button_short_press", "left")))
    r = K.rivi(s)
    assert r["triggers"] == [{"trigger": "device", "domain": "zha", "device_id": "d", "type": "remote_button_short_press", "subtype": "left", "variables": {"klevra_ieee": IEEE}, "id": "vaihto"} if tarjoaa else
                             {"trigger": "event", "event_type": "zha_event", "event_data": {"device_ieee": IEEE, "endpoint_id": 1, "cluster_id": 5, "command": "press", "params": {"param1": 257, "param2": 13, "param3": 0}}, "id": "vaihto"}]
    assert K.lue(r) == {**s, "muokattu": False}


def test_viisinappisen_painikkeet_ovat_eri_painikkeita():
    s = [tark(laukaisimet=[viisi(p, tapa=t)]) for p in ("keski", "ylos", "alas", "vasen", "oikea") for t in ("lyhyt", "pitka")]
    assert len({x["tunnus"] for x in s}) == 10
    assert sum(K.sama_painike(a["laukaisimet"][0], b["laukaisimet"][0]) for a in s for b in s) == 10
    assert K.sama_painike({**s[0]["laukaisimet"][0], "laite": "d"}, s[0]["laukaisimet"][0])        # laite- ja tapahtumalaukaisin ovat sama painike
    for x in ({"painike": "muu"}, {"tapa": "vapautus"}, {"tapa": None}, {"painike": ["keski"]}, {"tapa": "tupla"}):
        hylkaa("laukaisin_ei_kelpaa", laukaisimet=[{**viisi("keski"), **x}])
    hylkaa("laukaisin_ei_kelpaa", laukaisimet=[viisi("alas", tapa="vapautus")])
    hylkaa("kytkinta_ei_loydy", laukaisimet=[viisi("keski", laite_id="muu")])


def test_vanha_kanavasaanto_on_keskipainike():
    vanha, keski = tark(laukaisimet=[{"laite_id": "d", "kanava": 1, "komento": "toggle", "teko": "vaihto"}])["laukaisimet"][0], tark(laukaisimet=[viisi("keski")])["laukaisimet"][0]
    assert K.sama_painike(vanha, keski) and K.sama_painike(keski, vanha) and K.sama_painike(vanha, vanha)
    for p, t in (("keski", "pitka"), ("vasen", "lyhyt"), ("ylos", "lyhyt")):
        assert not K.sama_painike(vanha, tark(laukaisimet=[viisi(p, tapa=t)])["laukaisimet"][0])
    assert not K.sama_painike({**vanha, "ieee": "muu"}, keski) and not K.sama_painike({**vanha, "komento": "on"}, keski) and not K.sama_painike({**vanha, "kanava": 2}, keski)


VALOT = {"huoneet": None, "pois": ["light.ulko"], "palautus_min": 60}


def sammuta(**x):
    return pyynto(**{"kohde": K.VALOT, "laukaisimet": [viisi("vasen", "sammuta", "pitka")], "sammuu_min": None, "kosteus_jatkaa": False, "valot": VALOT, **x})


def test_sammuta_kaikki_valot_riville_ja_takaisin():
    s = tark(**sammuta())
    assert s["valot"] == VALOT and K.lue(K.rivi(s))["valot"] == VALOT and K.lue(K.rivi(s))["kohde"] == K.VALOT
    assert tark(**sammuta(valot={"huoneet": ["b", "a", "a"], "pois": [], "palautus_min": None}))["valot"] == {"huoneet": ["a", "b"], "pois": [], "palautus_min": None}
    hylkaa("keskipainike_ei_sovi", **sammuta(laukaisimet=[viisi("keski", "sammuta", "pitka")]))
    for syy, x in (("teko_ei_kelpaa", {"laukaisimet": [viisi("vasen", "vaihto")]}), ("teko_ei_kelpaa", {"tilanne": "1"}), ("teko_ei_kelpaa", {"sammuu_min": 5}), ("teko_ei_kelpaa", {"palauta": True}), ("teko_ei_kelpaa", {"kohde": "light.a"}),
                   ("aika_ei_kelpaa", {"valot": {**VALOT, "palautus_min": 61}}), ("aika_ei_kelpaa", {"valot": {**VALOT, "palautus_min": True}}), ("kohde_ei_kelpaa", {"valot": {**VALOT, "pois": ["lock.ovi"]}}), ("kohde_ei_kelpaa", {"valot": {**VALOT, "huoneet": []}})):
        hylkaa(syy, **sammuta(**x))


def test_himmennys_portaittain():
    pari = [viisi("ylos", "kirkkaammaksi"), viisi("alas", "himmeammaksi")]
    s = tark(kohde="light.a", laukaisimet=pari, sammuu_min=None)
    assert K.lue(K.rivi(s)) == {**s, "muokattu": False} and "himmeammaksi" in K.rivi(s)["actions"][0]["data"]["teko"]
    yksi = tark(kohde="light.a", laukaisimet=pari[:1], sammuu_min=None)
    assert K.rivi(yksi)["actions"][0]["data"]["teko"].endswith("else 'kirkkaammaksi' }}")
    for k in ("fan.a", "switch.a", "scene.a"):
        hylkaa("teko_ei_kelpaa", kohde=k, laukaisimet=pari, sammuu_min=None)
    hylkaa("aika_ei_kelpaa", kohde="light.a", laukaisimet=pari)
    hylkaa("laukaisin_ei_kelpaa", kohde="light.a", laukaisimet=[viisi("ylos", "kirkkaammaksi"), viisi("alas", "pois")], sammuu_min=None)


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
    ({"action": "switch.turn_on", "target": {"entity_id": "switch.a", "label_id": "x"}}, "sisalto_ei_luettavissa"), ({"action": "switch.turn_on", "target": {"entity_id": "switch.a", "floor_id": "x"}}, "sisalto_ei_luettavissa"),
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


def test_huone_ja_palautus_rivilla():
    """Huone ei ole entity_id: Home Assistant etsisi olematonta laitetta. Vanhan säännön rivi ei muutu."""
    s = tark(kohde="area.olohuone", sammuu_min=None, kosteus_jatkaa=False)
    r = K.rivi(s)
    assert r["actions"][0]["data"]["huone"] == "olohuone" and "entity_id" not in r["actions"][0]["data"] and K.lue(r) == {**s, "muokattu": False}
    aja = [{**PARI[0], "teko": "aja"}]
    s = tark(kohde=None, tilanne="7", laukaisimet=aja, sammuu_min=None, kosteus_jatkaa=False, palauta=True)
    assert s["palauta"] is True and K.lue(K.rivi(s)) == {**s, "muokattu": False}
    v = tark(kohde=None, tilanne="7", laukaisimet=aja, sammuu_min=None, kosteus_jatkaa=False)
    assert "palauta" not in v and "palauta" not in K.rivi(v)["actions"][0]["data"]
    hylkaa("aika_ei_kelpaa", kohde="area.olohuone")
    hylkaa("teko_ei_kelpaa", palauta=True)
    hylkaa("teko_ei_kelpaa", kohde=None, tilanne="7", laukaisimet=aja, sammuu_min=None, kosteus_jatkaa=False, palauta="kylla")
