"""1.153.5 [Niko 21.12.2026]: puhallin kävi klo 23 jälkeen hiljaisesta ajasta huolimatta ja käynnistyi uudelleen käsin sammutuksen jälkeen.

Simulaatio: Home Assistantin prosessi UTC-ajassa, koti Suomessa. Kosteus laskee hitaasti suihkun jälkeen.
"""
import os
import sys
import time
import types
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

import test_puhallin_pysaytys as T

O = sys.modules["klevra_pys.oppiva"]
P = T.P
HKI = ZoneInfo("Europe/Helsinki")
YO = {"hiljainen_alku": 23 * 60, "hiljainen_loppu": 7 * 60, "nousu": 9.0, "yla": 70.0}


@pytest.fixture
def utc_prosessi():
    vanha = os.environ.get("TZ")
    os.environ["TZ"] = "UTC"
    time.tzset()
    yield
    os.environ.pop("TZ", None) if vanha is None else os.environ.__setitem__("TZ", vanha)
    time.tzset()


def _t(h, m=0, paiva=21):
    return datetime(2026, 12, paiva, h, m, tzinfo=HKI).timestamp()


def _kaynnissa(aset):
    """Tavallinen taso 39 %, suihku klo 21.50 → puhallin käy."""
    o = O.Oppiva(aset)
    o.vyohyke = HKI
    for i in range(60):
        o.havainto(_t(16) + i * 300, 39.0)
    o.havainto(_t(21, 46), 39.0)
    assert o.havainto(_t(21, 50), 60.0) == "paalle"
    return o


def test_hiljainen_aika_alkaa_kodin_ajassa(utc_prosessi):
    o = _kaynnissa(YO)
    assert o.havainto(_t(22, 59), 45.0) is None and o.tila == "kay"
    assert o.havainto(_t(23, 0)) == "pois" and o.syy == "hiljainen_aika"
    assert o.havainto(_t(6, 59, 22), 80.0) is None            # yöllä ei käynnisty mistään
    assert o.kuvaus(_t(23, 5))["kello"] == "23.05" and o.kuvaus(_t(23, 5))["hiljaista"] is True


def test_puhallin_antaa_kodin_vyohykkeen_ja_sammuttaa_laitteen(utc_prosessi, monkeypatch):
    """Koko ketju: minuuttitarkistus klo 23.00 → turn_off laitteelle."""
    util = types.ModuleType("homeassistant.util")
    dt = types.ModuleType("homeassistant.util.dt")
    dt.now = lambda: datetime.now(HKI)
    util.dt = dt
    monkeypatch.setitem(sys.modules, "homeassistant.util", util)
    monkeypatch.setitem(sys.modules, "homeassistant.util.dt", dt)
    h, p = T._uusi()
    o = _kaynnissa(YO)
    o.vyohyke = None
    p.data["kylpy"].update({"kosteus": "sensor.k"})
    p.oppivat["kylpy"], p.omat["kylpy"] = o, True
    p._paivita_anturit = lambda pid: None

    async def _ei(*a, **k):
        return None
    p.tallenna = _ei
    monkeypatch.setattr(P.time, "time", lambda: _t(23, 0))
    p._arvioi("kylpy", ajastettu=True)
    T._aja(h)
    assert h.kutsut == [("switch", "turn_off", "switch.puhallin")]


def test_kasin_sammutus_pitaa_tauon_jalkeen():
    o = _kaynnissa({"nousu": 9.0, "yla": 50.0})
    o.havainto(_t(22, 0), 45.0)
    o.sammutettu_kasin(_t(22, 0))
    assert o.tila == "tauko"
    # Loppukosteus nousee hitaasti takaisin (45 → 53 %): ylittää sekä käynnistysrajan että ylärajan.
    for i in range(1, 80):
        assert o.havainto(_t(22, 0) + i * 60, min(53.0, 45.0 + i * 0.2)) is None, i
    assert o.syy == "kasin_pois"
    # Muisti kestää Home Assistantin uudelleenkäynnistyksen.
    assert O.Oppiva({}, o.talteen()).kasin_pois is True


def test_uusi_suihku_kaynnistaa_kasin_sammutuksen_jalkeen():
    o = _kaynnissa({"nousu": 9.0})
    o.sammutettu_kasin(_t(22, 0))
    for i in range(1, 40):
        assert o.havainto(_t(22, 0) + i * 60, 45.0) is None
    assert o.havainto(_t(22, 41), 55.0) == "paalle" and o.syy == "akillinen_nousu" and o.kasin_pois is False


def test_tavallinen_taso_palauttaa_ohjauksen():
    o = _kaynnissa({"nousu": 9.0})
    o.sammutettu_kasin(_t(22, 0))
    o.havainto(_t(22, 31), 41.0)
    assert o.kasin_pois is False and o.tila == "odottaa"
    o.havainto(_t(22, 40), 41.0)
    assert o.havainto(_t(22, 50), 49.0) == "paalle" and o.syy == "yli_perustason"


def test_lisaosan_tiedoissa_on_kodin_vyohyke():
    s = (T.POLKU / "__init__.py").read_text(encoding="utf-8")
    f = s[s.index("def _lisaosa_tiedot("):s.index("async def async_setup_entry(")]
    ns = {"LISAOSA_VERSIO": "1", "HALLINTA_VERSIO": 1, "_KAYNNISTETTY": 0, "OMINAISUUDET": ("a", "b"), "yhteysketju": __import__("types").SimpleNamespace(raportti=lambda _h: None)}
    exec(f, ns)
    koti = types.SimpleNamespace(data={}, config=types.SimpleNamespace(time_zone="Europe/Helsinki"))
    assert ns["_lisaosa_tiedot"](koti)["aikavyohyke"] == "Europe/Helsinki"
    assert "aikavyohyke" not in ns["_lisaosa_tiedot"](types.SimpleNamespace(data={}))
    assert ns["_lisaosa_tiedot"](koti)["ominaisuudet"] == ["a", "b"]                 # 🧩 1.187.0: nimet joka kutsussa
    assert "kuittaamatta" not in ns["_lisaosa_tiedot"](koti)
    tieto = {"palo": None, "vuodot": []}
    koti.data["klevra_paloturva"] = types.SimpleNamespace(kuittaamatta=lambda: tieto)
    assert ns["_lisaosa_tiedot"](koti)["kuittaamatta"] == tieto
