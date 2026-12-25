"""🧊 Suojattu laite lämmityksen tai latauksen releenä (Home 1:n katselmointi 23.12.2026): katkaisu menee aina läpi, päälle kytkentä kulkee eston läpi."""
import logging

import pytest

from custom_components.klevra import suojatut as S
from custom_components.klevra.kuormanhallinta_ha import KuormaHa
from custom_components.klevra.lampopiiri_ha import LampopiiriHallinta
from custom_components.klevra.lataus_aikataulu_ha import LatausHallinta
from test_lampopiiri_lopetus import A, Koti, asetus

LAJIT = [S.KODINKONE, S.MITTARI]


async def suojaa(hass, laji, eid=A):
    o = S.Suojatut(hass)
    await o.lataa()
    await o.aseta([{"id": eid, "laji": laji}])
    hass.data[S.SUOJATUT_AVAIN] = o


@pytest.fixture
async def koti(hass, hass_storage, freezer):
    k = Koti(hass, freezer)
    k.h = LampopiiriHallinta(hass)
    await k.h.lataa()
    yield k
    k.h.lopeta()


@pytest.mark.parametrize("laji", LAJIT)
@pytest.mark.parametrize("toimilaji,lammittaa,pois", [("nc", "on", "turn_off"), ("no", "off", "turn_on")])
async def test_lampopiiri_katkaisee_suojatunkin(koti, laji, toimilaji, lammittaa, pois, caplog):
    await koti.h.aseta(asetus(toimilaji=toimilaji))
    await koti.kulje(2, lampo=15)
    assert koti.rele() == lammittaa
    koti.komennot.clear()
    await suojaa(koti.hass, laji)
    with caplog.at_level(logging.WARNING):
        await koti.kulje(3, lampo=25)
    assert koti.komennot == [(A, pois)] and koti.rele() != lammittaa
    assert sum("releenä" in r.message for r in caplog.records) == 1


@pytest.mark.parametrize("laji", LAJIT)
@pytest.mark.parametrize("toimilaji,kylmana,paalle", [("nc", "off", "turn_on"), ("no", "on", "turn_off")])
async def test_lampopiiri_paalle_kulkee_eston_lapi(koti, laji, toimilaji, kylmana, paalle):
    koti.hass.states.async_set(A, kylmana)
    await suojaa(koti.hass, laji)
    await koti.h.aseta(asetus(toimilaji=toimilaji))
    await koti.kulje(2, lampo=15)
    salli = laji == S.KODINKONE and paalle == "turn_on"           # kodinkoneen saa aina kytkeä päälle, mittaria ei ohjata
    assert koti.komennot == ([(A, paalle)] if salli else [])


@pytest.mark.parametrize("toimilaji,pois", [("nc", "turn_off"), ("no", "turn_on")])
async def test_lopetettu_piiri_katkaisee_suojatunkin(koti, toimilaji, pois):
    await koti.h.aseta(asetus(toimilaji=toimilaji))
    await koti.kulje(2, lampo=15)
    koti.komennot.clear()
    await suojaa(koti.hass, S.MITTARI)
    await koti.h.aseta(asetus(toimilaji=toimilaji, kaytossa=False, rele_vapaa=True))
    e = koti.h.j.lopetukset[A]
    e["vapaa"] = True
    await koti.kulje(2, lampo=15)
    assert koti.komennot == [(A, pois)] and A not in koti.h.j.lopetukset


@pytest.mark.parametrize("luokka", [KuormaHa, LatausHallinta])
@pytest.mark.parametrize("laji", LAJIT)
async def test_kuorma_ja_lataus(koti, luokka, laji, caplog):
    await suojaa(koti.hass, laji)
    o = luokka(koti.hass)
    with caplog.at_level(logging.WARNING):
        await o._tee([("kytkin", A, "off"), ("kytkin", A, "off")])
        assert koti.komennot == [(A, "turn_off")] * 2
        assert sum("releenä" in r.message for r in caplog.records) == 1
    koti.komennot.clear()
    await o._tee([("kytkin", A, "on")])
    assert koti.komennot == ([(A, "turn_on")] if laji == S.KODINKONE else [])


async def test_suojaamaton_ennallaan_ja_tarkistuksen_virhe_ei_esta(koti, monkeypatch, caplog):
    await suojaa(koti.hass, S.KODINKONE, "switch.muu")
    await S.katkaise(koti.hass, "switch", "turn_off", {"entity_id": A}, blocking=True)
    assert koti.komennot == [(A, "turn_off")] and "releenä" not in caplog.text

    def rikki(*_a, **_k):
        raise RuntimeError

    monkeypatch.setattr(S.Suojatut, "estetty", rikki)
    await S.katkaise(koti.hass, "switch", "turn_off", {"entity_id": A}, blocking=True)
    assert koti.komennot == [(A, "turn_off")] * 2
