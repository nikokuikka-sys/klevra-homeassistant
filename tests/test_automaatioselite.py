"""Automaation selite suomeksi (1.27.0). Ilman Home Assistantia."""
import importlib.util
import sys
from pathlib import Path

import pytest

_p = Path(__file__).parent.parent / "custom_components/klevra/automaatioselite.py"
_spec = importlib.util.spec_from_file_location("automaatioselite", _p)
S = importlib.util.module_from_spec(_spec)
sys.modules["automaatioselite"] = S
_spec.loader.exec_module(S)

NIMET = {"binary_sensor.eteinen_liike": "Eteisen liike", "light.eteinen_katto": "Eteisen katto", "light.olohuone": "Olohuone",
         "sensor.ulko": "Ulkolämpö", "person.niko": "Niko", "zone.home": "Koti", "scene.ilta": "Iltavalot"}
N = NIMET.get


@pytest.mark.parametrize("t, odotettu", [
    ({"platform": "state", "entity_id": "binary_sensor.eteinen_liike", "to": "on"}, "Kun Eteisen liike muuttuu tilaan päällä"),
    ({"trigger": "state", "entity_id": ["binary_sensor.eteinen_liike"], "from": "on", "to": "off", "for": {"minutes": 5}},
     "Kun Eteisen liike muuttuu tilasta päällä tilaan pois (vähintään 5 min)"),
    ({"trigger": "state", "entity_id": "light.olohuone"}, "Kun Olohuone muuttuu"),
    ({"platform": "numeric_state", "entity_id": "sensor.ulko", "below": -10}, "Kun Ulkolämpö laskee alle -10"),
    ({"platform": "numeric_state", "entity_id": "sensor.ulko", "above": 0, "below": 5}, "Kun Ulkolämpö on välillä 0–5"),
    ({"platform": "time", "at": "06:30:00"}, "Klo 6.30"),
    ({"trigger": "time", "at": "06:30:00", "weekday": ["mon", "tue", "wed", "thu", "fri"]}, "Arkisin klo 6.30"),
    ({"platform": "time_pattern", "minutes": "/5"}, "5 minuutin välein"),
    ({"platform": "sun", "event": "sunset", "offset": "-00:30:00"}, "Kun aurinko laskee (−30 min)"),
    ({"platform": "sun", "event": "sunrise"}, "Kun aurinko nousee"),
    ({"platform": "device", "type": "motion", "entity_id": "binary_sensor.eteinen_liike", "domain": "binary_sensor"},
     "Kun Eteisen liike: havaitsee liikettä"),
    ({"platform": "homeassistant", "event": "start"}, "Kun Home Assistant käynnistyy"),
    ({"platform": "zone", "entity_id": "person.niko", "zone": "zone.home", "event": "leave"}, "Kun Niko poistuu alueelta Koti"),
    ({"platform": "template", "value_template": "{{ true }}"}, "Ehto mallista"),
    ({"platform": "event", "event_type": "ovikello"}, "Tapahtuma ovikello"),
    ({"platform": "outoa"}, "Muu: outoa"),
])
def test_laukaisimet(t, odotettu):
    assert S.laukaisin(t, N) == odotettu


@pytest.mark.parametrize("c, odotettu", [
    ({"condition": "state", "entity_id": "light.olohuone", "state": "off"}, "Olohuone on pois"),
    ({"condition": "numeric_state", "entity_id": "sensor.ulko", "above": 20}, "Ulkolämpö on yli 20"),
    ({"condition": "time", "after": "06:30:00", "weekday": ["mon", "tue", "wed", "thu", "fri"]}, "Arkisin klo 6.30 jälkeen"),
    ({"condition": "time", "after": "22:00:00", "before": "06:00:00"}, "Klo 22.00–6.00"),
    ({"condition": "time", "weekday": ["sat", "sun"]}, "Viikonloppuisin"),
    ({"condition": "sun", "after": "sunset", "before": "sunrise"}, "Auringonlaskun jälkeen ja ennen auringonnousua"),
    ({"condition": "or", "conditions": [{"condition": "state", "entity_id": "person.niko", "state": "home"},
                                        "{{ is_state('x','on') }}"]}, "Jokin: Niko on kotona; Ehto mallista"),
    ({"condition": "not", "conditions": [{"condition": "zone", "entity_id": "person.niko", "zone": "zone.home"}]}, "Ei: Niko on alueella Koti"),
    ({"condition": "kumma"}, "Muu: kumma"),
])
def test_ehdot(c, odotettu):
    assert S.ehto(c, N) == odotettu


@pytest.mark.parametrize("a, odotettu", [
    ({"service": "light.turn_on", "target": {"entity_id": "light.eteinen_katto"}}, "Sytytä Eteisen katto"),
    ({"action": "light.turn_on", "target": {"entity_id": ["light.eteinen_katto", "light.olohuone"]}, "data": {"brightness_pct": 30}},
     "Sytytä Eteisen katto ja Olohuone (kirkkaus 30 %)"),
    ({"action": "light.turn_off", "data": {"entity_id": "light.olohuone"}}, "Sammuta Olohuone"),
    ({"action": "climate.set_temperature", "target": {"entity_id": "climate.x"}, "data": {"temperature": 21}}, "Aseta lämpötila climate.x (21 °C)"),
    ({"action": "notify.mobile_app_niko", "data": {"message": "Ovi auki"}}, "Lähetä ilmoitus: Ovi auki"),
    ({"action": "light.turn_on", "target": {"area_id": "eteinen"}}, "Sytytä alue eteinen"),
    ({"action": "vesi.kaada"}, "Palvelu vesi.kaada"),
    ({"delay": "00:05:00"}, "Odota 5 min"),
    ({"delay": {"seconds": 90}}, "Odota 1 min 30 s"),
    ({"wait_for_trigger": [{"platform": "state", "entity_id": "binary_sensor.eteinen_liike", "to": "off"}]},
     "Odota: kun Eteisen liike muuttuu tilaan pois"),
    ({"choose": [{}, {}], "default": [{}]}, "Valinta: 3 vaihtoehtoa"),
    ({"if": [{"condition": "state", "entity_id": "light.olohuone", "state": "on"}], "then": [], "else": []},
     "Valinta: 2 vaihtoehtoa (jos Olohuone on päällä)"),
    ({"scene": "scene.ilta"}, "Aktivoi tilanne Iltavalot"),
    ({"device_id": "abc", "domain": "light", "entity_id": "light.olohuone", "type": "turn_on"}, "Laite Olohuone: kytke päälle"),
    ({"condition": "state", "entity_id": "light.olohuone", "state": "on"}, "Jatka vain jos: Olohuone on päällä"),
    ({"repeat": {"count": 3, "sequence": []}}, "Toista 3 kertaa"),
    ({"jotain": 1}, "Muu: jotain"),
])
def test_toiminnot(a, odotettu):
    assert S.toiminto(a, N) == odotettu


def test_selita_uusi_ja_vanha_muoto_ja_rajat():
    uusi = {"triggers": [{"trigger": "sun", "event": "sunset"}], "conditions": [], "actions": [{"action": "scene.turn_on", "target": {"entity_id": "scene.ilta"}}]}
    vanha = {"trigger": {"platform": "sun", "event": "sunset"}, "action": [{"service": "scene.turn_on", "target": {"entity_id": "scene.ilta"}}]}
    assert S.selita(uusi, N) == S.selita(vanha, N) == {
        "laukaisimet": ["Kun aurinko laskee"], "ehdot": [], "toiminnot": ["Aktivoi tilanne Iltavalot"]}
    pitka = {"actions": [{"delay": i + 1} for i in range(30)]}
    r = S.selita(pitka)["toiminnot"]
    assert len(r) == S.RIVEJA and r[-1] == "… ja 11 muuta"
    rivi = S.toiminto({"action": "notify.x", "data": {"message": "x" * 500}})
    assert len(S._lyhenna("a" * 500)) == S.PITUUS and len(rivi) <= 80


def test_nimihaun_virhe_ei_kaada():
    def rikki(_e):
        raise RuntimeError("x")
    assert S.laukaisin({"platform": "state", "entity_id": "light.a", "to": "on"}, rikki) == "Kun light.a muuttuu tilaan päällä"


def test_tyhja_ja_kelvoton_konfiguraatio():
    assert S.selita(None) == {"laukaisimet": [], "ehdot": [], "toiminnot": []}
    assert S.selita({"triggers": ["roskaa"]})["laukaisimet"] == ["Muu: laukaisin"]


def test_hallinta_tuntee_toiminnon():
    from pathlib import Path as P
    h = (P(__file__).parent.parent / "custom_components/klevra/hallinta.py").read_text()
    c = (P(__file__).parent.parent / "custom_components/klevra/const.py").read_text()
    assert "async def _automaatio_tiedot(" in h and '"automaatio_tiedot",' in c
    # 🔴 Raakakonfiguraatio ei lähde Klevraan: tuloksessa vain selitteen lauseet.
    alku = h.index("async def _automaatio_tiedot(")
    runko = h[alku:h.index("async def _poistetut(")]
    assert '"config"' not in runko and "raw_config\": " not in runko
