"""🌙 HALLINTA 101 (Home 3 spec, Home 5 toteutus): ehtolaji `pimea_lux`, sun.sun ja illuminance-anturien jako.

Mallit ajetaan oikealla Jinja2:lla (HA:n `is_number`, `now()` ja `states` jäljiteltynä), ei lukemalla koodia."""
import ast
import datetime as dt
import pathlib
import types

import jinja2
import pytest
import yaml

from test_silta import hallinta

LAHDE = (pathlib.Path(__file__).parent.parent / "custom_components" / "klevra" / "__init__.py").read_text()
NYT = dt.datetime(2026, 12, 20, 12, 0, tzinfo=dt.timezone.utc)
ANTURI = "sensor.eteinen_valoisuus"


def _h():
    return hallinta.Hallinta(None)


def _ehto(**kw):
    return {"laji": "pimea_lux", "tapa": "lux", "id": ANTURI, "alle": 50, **kw}


class _Tila:
    def __init__(self, tila, tunteja, raportoi=True):
        self.state = tila
        stamp = NYT - dt.timedelta(hours=tunteja)
        self.last_updated = stamp
        if raportoi:
            self.last_reported = stamp


class _Sensor:
    def __init__(self, tilat):
        self._t = tilat

    def __getattr__(self, nimi):
        return self._t.get("sensor." + nimi)


def _is_number(x):
    try:
        float(x)
        return True
    except (TypeError, ValueError):
        return False


def _arvioi(ehto, tila, aurinko_laskenut):
    """HA:n ehtopuun arviointi: template Jinja2:lla, sun-ehto annetulla tuloksella."""
    env = jinja2.Environment()
    env.filters["is_number"] = _is_number
    tilat = {ANTURI: tila} if tila is not None else {}
    ctx = {"states": types.SimpleNamespace(sensor=_Sensor(tilat)), "now": lambda: NYT}

    def ev(c):
        k = c["condition"]
        if k == "sun":
            return aurinko_laskenut
        if k == "template":
            return env.from_string(c["value_template"]).render(**ctx).strip() == "True"
        if k == "or":
            return any(ev(x) for x in c["conditions"])
        if k == "and":
            return all(ev(x) for x in c["conditions"])
        raise AssertionError(k)

    return ev(ehto)


def test_tuore_lukema_alle_kynnyksen_on_pimea_vaikka_paiva():
    e = _h()._ehto_yksi(_ehto())
    assert _arvioi(e, _Tila("30", 1), False) is True


def test_tuore_lukema_yli_kynnyksen_ei_ole_pimea_vaikka_aurinko_laskenut():
    e = _h()._ehto_yksi(_ehto())
    assert _arvioi(e, _Tila("80", 1), True) is False


def test_puuttuva_tai_ei_luku_palaa_aurinkoon():
    e = _h()._ehto_yksi(_ehto())
    for tila in (None, _Tila("unavailable", 0), _Tila("unknown", 0)):
        assert _arvioi(e, tila, True) is True
        assert _arvioi(e, tila, False) is False


def test_vanha_lukema_palaa_aurinkoon_eika_vanha_arvo_paata():
    e = _h()._ehto_yksi(_ehto())
    assert _arvioi(e, _Tila("30", 12), True) is True       # yö, vanha → aurinko
    assert _arvioi(e, _Tila("30", 12), False) is False     # päivä: vanha 30 lx ei sytytä
    assert _arvioi(e, _Tila("30", 5.9), False) is True     # vielä tuore (alle 6 h)


def test_last_reported_puuttuessa_kaytetaan_last_updated():
    e = _h()._ehto_yksi(_ehto())
    assert _arvioi(e, _Tila("30", 1, raportoi=False), False) is True
    assert _arvioi(e, _Tila("30", 12, raportoi=False), False) is False


def test_vanha_h_valittavissa():
    e = _h()._ehto_yksi(_ehto(vanha_h=24))
    assert _arvioi(e, _Tila("30", 12), False) is True
    assert _arvioi(e, _Tila("30", 25), False) is False


def test_kumpi_kynnys_tai_aurinko():
    e = _h()._ehto_yksi(_ehto(tapa="kumpi"))
    assert _arvioi(e, _Tila("30", 1), False) is True       # tuore alle kynnyksen, päivä
    assert _arvioi(e, _Tila("80", 1), True) is True        # kirkas, mutta aurinko laskenut
    assert _arvioi(e, _Tila("80", 1), False) is False
    assert _arvioi(e, None, True) is True                  # puuttuva lukema ei estä aurinkoa
    assert _arvioi(e, _Tila("30", 12), False) is False     # vanha ei sytytä


def test_tapa_aurinko_on_pelkka_sun_ehto_ilman_anturia():
    e = _h()._ehto_yksi({"laji": "pimea_lux", "tapa": "aurinko"})
    assert e == {"condition": "sun", "after": "sunset", "before": "sunrise"}


def test_siirto_koskee_vain_laskun_reunaa():
    h = _h()
    e = h._ehto_yksi({"laji": "pimea_lux", "tapa": "aurinko", "siirto_min": -30})
    assert e == {"condition": "sun", "after": "sunset", "before": "sunrise", "after_offset": "-00:30:00"}
    assert "before_offset" not in e
    k = h._ehto_yksi(_ehto(tapa="kumpi", siirto_min=45))
    sun = [c for c in k["conditions"] if c["condition"] == "sun"][0]
    assert sun["after_offset"] == "+00:45:00" and "before_offset" not in sun
    assert "after_offset" not in h._ehto_yksi({"laji": "pimea_lux", "tapa": "aurinko", "siirto_min": 0})


@pytest.mark.parametrize("huono", [
    {"id": "light.eteinen"}, {"id": "sensor.x; drop"}, {"id": "sensor.__class__"}, {"id": "sensor.a.b"}, {"id": None},
    {"alle": 0}, {"alle": 100001}, {"alle": None}, {"alle": "paljon"},
    {"vanha_h": 0}, {"vanha_h": 169}, {"tapa": "arvaus"}, {"siirto_min": 181}, {"siirto_min": -181}, {"siirto_min": "x"},
])
def test_kelvoton_ehto_hylataan(huono):
    with pytest.raises(hallinta.Hylatty):
        _h()._ehto_yksi(_ehto(**huono))


def test_automaatio_yaml_latautuu_ja_selite_on_selkokielinen():
    h = _h()
    a = h._automaatio_yaml({"tunnus": "pl1", "nimi": "Liike", "laukaisimet": [{"laji": "tila", "id": "binary_sensor.liike", "mihin": "on"}],
                            "ehdot": [_ehto()], "toiminnot": [{"entity_id": "light.eteinen", "palvelu": "light.turn_on", "data": {}}]})
    teksti = yaml.safe_dump(a, allow_unicode=True)
    ehdot = yaml.safe_load(teksti).get("conditions") or yaml.safe_load(teksti).get("condition")
    assert any(c.get("condition") == "or" for c in ehdot)
    from test_automaatioselite import S
    assert S.ehto(ehdot[-1] if ehdot[-1].get("condition") == "or" else [c for c in ehdot if c.get("condition") == "or"][0]) == \
        "Pimeä: valoisuus alle 50 lx (muuten aurinko)"
    kumpi = h._ehto_yksi(_ehto(tapa="kumpi", alle=20))
    assert S.ehto(kumpi) == "Pimeä: valoisuus alle 20 lx tai aurinko laskenut"


def test_ehtolaji_listalla():
    from test_silta import const
    assert "pimea_lux" in const.EHTO_LAJIT


# ── jakaminen: illuminance ja sun.sun ────────────────────────────────────────

def _funktio(nimi):
    puu = ast.parse(LAHDE)
    for luokka in (n for n in puu.body if isinstance(n, ast.ClassDef) and n.name == "Klevrasilta"):
        for f in luokka.body:
            if isinstance(f, ast.FunctionDef) and f.name == nimi:
                ns = {"vain_ha": lambda *_a: False, "attribuutit": None, "ATTR_MAARA_KATTO": 40, "SIJAINTI_ATTR": ()}
                exec(compile(ast.Module(body=[f], type_ignores=[]), nimi, "exec"), ns)
                return ns[nimi]
    raise AssertionError(nimi)


class _T:
    def __init__(self, entity_id="sensor.x", **a):
        self.entity_id = entity_id
        self.attributes = a


def _silta(suodatin, tilat):
    return types.SimpleNamespace(suodatin=suodatin, hass=types.SimpleNamespace(states=types.SimpleNamespace(get=tilat.get)))


def test_illuminance_anturi_jaetaan_automaattisesti_rajauksen_alla():
    f = _funktio("_jaettu")
    tilat = {"sensor.lux": _T(device_class="illuminance"), "sensor.lampo": _T(device_class="temperature"),
             "binary_sensor.lux": _T(device_class="illuminance")}
    s = _silta({"light.x"}, tilat)
    assert f(s, "sensor.lux") is True
    assert f(s, "sensor.lampo") is False
    assert f(s, "binary_sensor.lux") is False


def test_sun_sun_jaetaan_rajauksen_alla_mutta_muu_aurinko_ei():
    f = _funktio("_jaettu")
    s = _silta({"light.x"}, {})
    assert f(s, "sun.sun") is True
    assert f(s, "sun.sun_x") is False


def test_sun_sun_lahettaa_vain_laskun_ja_nousun():
    f = _funktio("_attribuutit")
    t = _T("sun.sun", next_setting="2026-12-20T13:50:00+00:00", next_rising="2026-12-21T06:40:00+00:00", elevation=3.2, azimuth=190.1,
           next_dawn="x", next_dusk="y")
    assert f(None, t) == {"next_setting": "2026-12-20T13:50:00+00:00", "next_rising": "2026-12-21T06:40:00+00:00"}
    assert f(None, _T("sun.sun")) == {}


def test_sun_sun_kerataan_myos_ilman_rajausta():
    assert 'eid.startswith(KIINNOSTAVAT) or eid == "sun.sun"' in LAHDE


# ── odota_tila: odota, kunnes liiketunnistin on off ───────────────────────────

LIIKE = "binary_sensor.suihku_liike"


def _askel(**kw):
    return _h()._askel({"laji": "odota_tila", "laite_id": LIIKE, "on": "off", "enintaan_s": 7200, **kw})


def test_odota_tila_kirjoittaa_wait_templaten_ja_jatkaa_aikakatkaisulla():
    a = _askel()
    assert a == {"wait_template": "{{ is_state('binary_sensor.suihku_liike', 'off') }}",
                 "timeout": {"hours": 2, "minutes": 0, "seconds": 0}, "continue_on_timeout": True}
    assert _askel(enintaan_s=90)["timeout"] == {"hours": 0, "minutes": 1, "seconds": 30}


def test_odota_tila_malli_ajetaan_oikein():
    env = jinja2.Environment()
    tilat = {LIIKE: "on"}
    mall = _askel()["wait_template"]
    assert env.from_string(mall).render(is_state=lambda e, s: tilat[e] == s) == "False"
    tilat[LIIKE] = "off"
    assert env.from_string(mall).render(is_state=lambda e, s: tilat[e] == s) == "True"


@pytest.mark.parametrize("huono", [
    {"laite_id": "light.x"}, {"laite_id": "binary_sensor.__x"}, {"laite_id": "binary_sensor.x'); drop('"}, {"laite_id": None},
    {"on": "on"}, {"on": "off' or 1==1 or 'x"}, {"enintaan_s": 0}, {"enintaan_s": 7201}, {"enintaan_s": "x"},
])
def test_odota_tila_hylkaa_kelvottoman(huono):
    with pytest.raises(hallinta.Hylatty):
        _askel(**huono)


def test_odota_tila_kayttaa_restart_tilaa_ja_selite_on_selkokielinen():
    h = _h()
    a = h._automaatio_yaml({"tunnus": "ol1", "nimi": "Liike", "laukaisimet": [{"laji": "tila", "id": LIIKE, "mihin": "on"}],
                           "toiminnot": [{"entity_id": "light.suihku", "palvelu": "light.turn_on", "data": {}},
                                         {"laji": "odota_tila", "laite_id": LIIKE, "on": "off", "enintaan_s": 7200},
                                         {"laji": "odota", "sekuntia": 300},
                                         {"entity_id": "light.suihku", "palvelu": "light.turn_off", "data": {}}],
                           "uudelleen": "alusta"})
    assert a["mode"] == "restart"
    yaml.safe_load(yaml.safe_dump(a))
    from test_automaatioselite import S
    teksti = S.toiminto(a["action"][1] if "action" in a else a["actions"][1], lambda e: "Suihkun liike")
    assert teksti == "Odottaa, kunnes Suihkun liike ei havaitse liikettä (enintään 2 h)"


def test_pelkka_odota_tila_riittaa_restart_tilaan():
    h = _h()
    paketti = {"tunnus": "ol2", "nimi": "Liike", "laukaisimet": [{"laji": "tila", "id": LIIKE, "mihin": "on"}],
               "toiminnot": [{"entity_id": "light.suihku", "palvelu": "light.turn_on", "data": {}},
                             {"laji": "odota_tila", "laite_id": LIIKE, "on": "off", "enintaan_s": 600}], "uudelleen": "alusta"}
    assert h._automaatio_yaml(paketti)["mode"] == "restart"
    assert h._automaatio_yaml({**paketti, "toiminnot": paketti["toiminnot"][:1]})["mode"] == "single"
