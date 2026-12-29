"""🕘 Ajastusten seuranta: automaation luku, hetket (viikonpäivä, kesäaika, aurinko), tulokset ja uuden yrityksen rajat. Shellyn omat ajastukset."""
import asyncio
import pathlib
import sys
import types
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

JUURI = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra"
if "klevra_seuranta" not in sys.modules:
    p = types.ModuleType("klevra_seuranta")
    p.__path__ = [str(JUURI)]
    sys.modules["klevra_seuranta"] = p
from klevra_seuranta import ajastusseuranta as A, shellyajastukset as S  # noqa: E402

VV = ZoneInfo("Europe/Helsinki")


class Kello:
    @staticmethod
    def paiva(ts):
        return datetime.fromtimestamp(ts, VV).date()

    @staticmethod
    def kello(pv, s):
        return datetime(pv.year, pv.month, pv.day, s // 3600, s % 3600 // 60, s % 60, tzinfo=VV).timestamp()

    @staticmethod
    def aurinko(pv, laji):
        return datetime(pv.year, pv.month, pv.day, 15 if laji == "sunset" else 9, 13, tzinfo=VV).timestamp()


def ts(*x):
    return datetime(*x, tzinfo=VV).timestamp()


def rivi(**k):
    return {"id": "klevra_ulko", "alias": "Ulkovalot", "trigger": [{"platform": "sun", "event": "sunset", "offset": "-00:15:00"}], "condition": [],
            "action": [{"service": "light.turn_on", "target": {"entity_id": "light.a"}, "data": {"brightness_pct": 40}}, {"service": "switch.turn_on", "target": {"entity_id": ["switch.b"]}, "data": {}}], **k}


def test_lue():
    a = A.lue(rivi())
    assert (a["tunnus"], a["ehdollinen"], a["selva"]) == ("ulko", False, True)
    assert a["kohteet"] == {"light.a": {"suunta": "on", "data": {"brightness_pct": 40}}, "switch.b": {"suunta": "on", "data": {}}}
    assert a["laukaisimet"] == [{"aurinko": "sunset", "siirto": -900}]
    # Ei Klevran oma, oma toteutus muualla, tai laukaisin on muu kuin aika.
    for x in ({"id": "123"}, {"id": "klevra_tilanne_1"}, {"id": "klevra_vahti_1"}, {"trigger": []}, {"trigger": [{"platform": "state", "entity_id": "binary_sensor.x"}]},
              {"trigger": [{"platform": "time", "at": "18:00"}, {"platform": "state", "entity_id": "binary_sensor.x"}]}, {"trigger": [{"platform": "time", "at": "input_datetime.x"}]}):
        assert A.lue(rivi(**x)) is None, x
    # Uudempi Home Assistant käyttää monikkoa ja nimiä trigger ja action.
    u = {k: v for k, v in rivi().items() if k not in ("trigger", "action", "condition")}
    assert A.lue({**u, "triggers": [{"trigger": "time", "at": "18:00:00"}], "actions": [{"action": "light.turn_off", "target": {"entity_id": "light.a"}}]})["kohteet"]["light.a"]["suunta"] == "off"


def test_ehto_ja_dynaaminen_kohde():
    pv = {"condition": "time", "weekday": ["sat", "sun"]}
    assert A.lue(rivi(condition=[pv]))["paivat"] == {5, 6} and not A.lue(rivi(condition=[pv]))["ehdollinen"]
    assert A.lue(rivi(condition=[pv, {"condition": "state", "entity_id": "person.x", "state": "home"}]))["ehdollinen"]
    assert A.lue(rivi(condition=[{"condition": "time", "after": "18:00", "weekday": ["sat"]}]))["ehdollinen"]
    assert A.lue(rivi(condition=[{"condition": "template", "value_template": "{{ now().strftime('%Y-%m-%d') == '2026-12-29' }}"}]))["kerta"] == "2026-12-29"
    assert A.lue(rivi(condition=[{"condition": "template", "value_template": "{{ is_state('a','on') }}"}]))["ehdollinen"]
    # Alue tai malli: kohteita ei tiedetä etukäteen, eikä niiden puuttumista sanota viaksi.
    assert not A.lue(rivi(action=[{"service": "light.turn_on", "target": {"area_id": "piha"}}]))["selva"]
    assert not A.lue(rivi(action=[{"service": "light.turn_on", "target": {"entity_id": "{{ x }}"}}]))["selva"]
    # Ennuste-ehto toimintojen alussa: ajo voi loppua siihen oikein.
    assert A.lue(rivi(action=[{"condition": "template", "value_template": "{{ x }}"}, *rivi()["action"]]))["kohteet"] == {}
    # Viiveen jälkeinen sammutus ei korvaa heti sytytettävää.
    assert A.lue(rivi(action=[*rivi()["action"], {"delay": {"minutes": 5}}, {"service": "light.turn_off", "target": {"entity_id": "light.a"}}]))["kohteet"]["light.a"]["suunta"] == "on"


def test_hetket():
    a = A.lue(rivi())
    assert A.hetket(a, ts(2026, 12, 29, 0), ts(2026, 12, 30, 23), Kello) == [ts(2026, 12, 29, 14, 58), ts(2026, 12, 30, 14, 58)]
    k = A.lue(rivi(trigger=[{"platform": "time", "at": "22:30:00"}], condition=[{"condition": "time", "weekday": ["tue"]}]))
    assert A.hetket(k, ts(2026, 12, 27, 0), ts(2027, 1, 4, 0), Kello) == [ts(2026, 12, 29, 22, 30)]
    # Raja: ]alku, loppu].
    t = ts(2026, 12, 29, 22, 30)
    assert A.hetket(k, t, t + 60, Kello) == [] and A.hetket(k, t - 60, t, Kello) == [t]
    # Kellojen siirto: paikallinen aika pysyy.
    j = A.lue(rivi(trigger=[{"platform": "time", "at": "07:00"}]))
    assert [datetime.fromtimestamp(x, VV).hour for x in A.hetket(j, ts(2026, 10, 24, 0), ts(2026, 10, 27, 0), Kello)] == [7, 7, 7]
    # Siirto vie keskiyön yli: viikonpäivä on ajohetken.
    y = A.lue(rivi(trigger=[{"platform": "sun", "event": "sunset", "offset": "+10:00:00"}], condition=[{"condition": "time", "weekday": ["wed"]}]))
    assert A.hetket(y, ts(2026, 12, 28, 0), ts(2027, 1, 2, 0), Kello) == [ts(2026, 12, 30, 1, 13)]
    assert A.paiva_kelpaa(A.lue(rivi(condition=[{"condition": "time", "weekday": ["mon"]}])), date(2026, 12, 28))


def x(**k):
    return {"aika": 1000.0, "saavutti": None, "koskettu": False, "yrityksia": 0, "oma": False, "suunta": "on", **k}


@pytest.mark.parametrize("valo,tila,nyt,odotettu", [
    (x(saavutti=1002), "on", 1010, ("ajallaan", None)), (x(saavutti=1100), "on", 1110, ("myohassa", None)), (x(saavutti=1030, yrityksia=1, oma=True), "on", 1040, ("uudella", None)), (x(saavutti=1100, yrityksia=1), "on", 1140, ("myohassa", None)),
    (x(saavutti=1100, yrityksia=1, koskettu=True, muun=True), "on", 1140, ("muutettu", None)),
    (x(), "off", 1200, None), (x(), "off", 1300, ("tekematta", "ei_vastannut")), (x(), "unavailable", 1300, ("tekematta", "poissa_verkosta")), (x(), None, 1300, ("tekematta", "laite_puuttuu")),
    (x(koskettu=True), "off", 1010, ("muutettu", None)), (x(koskettu=True, saavutti=1002), "off", 1010, ("ajallaan", None)), (x(syy="ajo_keskeytyi"), "off", 1300, ("tekematta", "ajo_keskeytyi")),
])
def test_tulos(valo, tila, nyt, odotettu):
    assert A.tulos(valo, tila, nyt) == odotettu


def test_yritykset_ovat_rajatut():
    v, ajat = x(), []
    for nyt in range(1000, 3000, 10):
        if A.yritetaanko(v, "off", nyt):
            v["yrityksia"] += 1
            v["yritetty"] = nyt
            ajat.append(nyt - 1000)
    assert ajat == [20, 80, 200]
    for muu, tila in ((x(koskettu=True), "off"), (x(saavutti=1001), "on"), (x(), "unavailable"), (x(), None)):
        assert not any(A.yritetaanko(muu, tila, n) for n in range(1000, 1400, 10))


def test_historia_on_rajattu_ja_kestaa_vioittuneen_rivin():
    hyva = {"aika": 1000.0, "tulos": "ajallaan", "laite": "light.a", "tunnus": "u", "suunta": "on"}
    assert A.siisti([hyva, None, {"aika": "x"}, {**hyva, "tulos": "outo"}, {**hyva, "aika": True}]) == [hyva]
    assert A.siisti("rikki") == []
    assert len(A.rajaa([hyva] * (A.RIVEJA + 5), 1001)) == A.RIVEJA and A.rajaa([hyva], 1000 + A.PAIVIA * 86400) == []


@pytest.mark.parametrize("spec,odotettu", [
    ("0 30 22 * * *", {"kello": "22:30", "paivat": None}), ("0 30 22 * * MON-FRI", {"kello": "22:30", "paivat": [1, 2, 3, 4, 5]}), ("0 0 7 * * SAT,SUN", {"kello": "07:00", "paivat": [0, 6]}),
    ("0 0 7 * * FRI-SUN", {"kello": "07:00", "paivat": [0, 5, 6]}), ("0 0 7 * * 0-6", {"kello": "07:00", "paivat": None}),
    ("@sunset", {"aurinko": "lasku", "siirto_min": 0, "paivat": None}), ("@sunset-1h30m", {"aurinko": "lasku", "siirto_min": -90, "paivat": None}),
    ("@sunrise+30m * * MON", {"aurinko": "nousu", "siirto_min": 30, "paivat": [1]}), ("@sunset-900 * * *", {"aurinko": "lasku", "siirto_min": -15, "paivat": None}),
    ("*/5 * * * * *", None), ("0 0 7 1 * *", None), ("0 99 7 * * *", None), ("@random:{}", None), ("", None), (None, None), ("0 0 7 * * FOO", None),
])
def test_shellyn_aika(spec, odotettu):
    assert S.aika(spec) == odotettu


def test_shellyn_rivit_kanavittain():
    r = S.rpc_rivit({"jobs": [{"id": 1, "enable": True, "timespec": "0 0 22 * * *", "calls": [{"method": "Switch.Set", "params": {"id": 1, "on": False}}, {"method": "Script.Start", "params": {"id": 3, "salaisuus": "x"}}]},
                              {"id": 2, "enable": False, "timespec": "outo", "calls": []}]})
    assert [(y["id"], y["paalla"], y["laji"], y["kanava"], y["suunta"]) for y in r] == [(1, True, "switch", 1, "off"), (1, True, None, None, None), (2, False, None, None, None)]
    assert "salaisuus" not in str(r) and r[2]["aika"] is None
    g = S.gen1_rivit({"relays": [{"schedule": False, "schedule_rules": []}, {"schedule": True, "schedule_rules": ["2230-0123456-off", "0015bss-01-on", "roska"]}]})
    assert [(y["kanava"], y["paalla"], y["suunta"]) for y in g] == [(1, True, "off"), (1, True, "on"), (1, True, None)]
    assert g[0]["aika"] == {"kello": "22:30", "paivat": None} and g[1]["aika"] == {"aurinko": "lasku", "siirto_min": -15, "paivat": None, "osa_paivista": True} and g[2]["aika"] is None


def test_vastaamaton_shelly_ei_ole_tyhja():
    class Rpc:
        def __init__(self, v):
            self.v = v

        async def call_rpc(self, _m):
            if isinstance(self.v, Exception):
                raise self.v
            return self.v

    for v in (OSError(), {}, None, {"jobs": None}, asyncio.TimeoutError()):
        with pytest.raises(S.Virhe, match="ei_yhteytta"):
            asyncio.run(S.lue(rpc=Rpc(v)))
    assert asyncio.run(S.lue(rpc=Rpc({"jobs": []}))) == []
    with pytest.raises(S.Virhe):
        S.gen1_rivit({})
