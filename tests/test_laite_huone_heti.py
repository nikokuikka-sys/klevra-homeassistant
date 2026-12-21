"""🏠 Laitteen huoneen vaihto palauttaa tallennetun arvon heti (Niko build 1205: «Tallennetaan…» yli 15 s).

Tulos kertoo uuden huoneen ja nimen sekä montako laitteen entiteettiä on OMASSA huoneessa (entiteetin alue voittaa laitteen)."""
import asyncio
import sys
import types
from types import SimpleNamespace as N

import pytest

from test_silta import hallinta


class _Laitteet:
    def __init__(self, laite):
        self.laite = laite
        self.kutsut = []

    def async_get(self, i):
        return self.laite if i == self.laite.id else None

    def async_update_device(self, i, **muutos):
        self.kutsut.append(muutos)
        if "area_id" in muutos:
            self.laite = N(**{**vars(self.laite), "area_id": muutos["area_id"]})
        if "name_by_user" in muutos:
            self.laite = N(**{**vars(self.laite), "name_by_user": muutos["name_by_user"]})
        return self.laite


class _Alueet:
    def __init__(self):
        self.rivit = {"mh2": N(id="mh2", name="MH 2")}

    def async_get_area_by_name(self, nimi):
        return next((a for a in self.rivit.values() if a.name == nimi), None)

    def async_create(self, nimi):
        a = N(id=f"uusi_{nimi}", name=nimi)
        self.rivit[a.id] = a
        return a

    def async_get_area(self, i):
        return self.rivit.get(i)


def _ymp(monkeypatch, entiteetit):
    dr = _Laitteet(N(id="l1", area_id="vanha", name_by_user=None, name="Lämpöanturi"))
    ar = _Alueet()
    er = object()
    moduulit = {}
    for nimi, avain, olio in (("device_registry", "dr", dr), ("area_registry", "ar", ar), ("entity_registry", "er", er)):
        m = types.ModuleType(f"homeassistant.helpers.{nimi}")
        m.async_get = (lambda _h, o=olio: o)
        moduulit[nimi] = m
    moduulit["entity_registry"].async_entries_for_device = lambda _reg, _id: entiteetit
    apu = types.ModuleType("homeassistant.helpers")
    for nimi, m in moduulit.items():
        setattr(apu, nimi, m)
    for nimi, m in (("homeassistant", types.ModuleType("homeassistant")), ("homeassistant.helpers", apu),
                    *((f"homeassistant.helpers.{n}", m) for n, m in moduulit.items())):
        monkeypatch.setitem(sys.modules, nimi, m)
    return dr


def _h():
    h = hallinta.Hallinta(N(states=N(get=lambda _e: None)))
    h._laite_tunnisteesta = lambda _t: N(id="l1")
    h._laheta_heti_laitteista = lambda _ids: None
    return h


def test_huoneen_vaihto_palauttaa_uuden_huoneen_heti(monkeypatch):
    _ymp(monkeypatch, [])
    r = asyncio.run(_h()._nimea_laite({"laite_id": "l1", "huone": "MH 2"}))
    assert r["huone"] == "MH 2" and r["ohittavia"] == 0 and "nimi" not in r


def test_huoneen_tyhjennys_palauttaa_none(monkeypatch):
    _ymp(monkeypatch, [])
    r = asyncio.run(_h()._nimea_laite({"laite_id": "l1", "huone": ""}))
    assert r["huone"] is None


def test_oman_huoneen_entiteetit_lasketaan(monkeypatch):
    _ymp(monkeypatch, [N(area_id="muu"), N(area_id=None), N(area_id="mh2")])
    r = asyncio.run(_h()._nimea_laite({"laite_id": "l1", "huone": "MH 2"}))
    assert r["ohittavia"] == 1   # vain «muu»: tyhjä ja sama huone eivät ohita


def test_nimen_vaihto_palauttaa_nimen_eika_huonetta(monkeypatch):
    _ymp(monkeypatch, [])
    r = asyncio.run(_h()._nimea_laite({"laite_id": "l1", "nimi": "Sauna"}))
    assert r["nimi"] == "Sauna" and "huone" not in r and "ohittavia" not in r
