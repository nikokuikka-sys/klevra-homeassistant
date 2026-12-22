"""Lämpöpiirin lopetus oikealla HA-ytimellä (Home 7, 22.12.2026): käytössä ollut piiri ei jätä lämmitystä päälle, mutta releeseen kosketaan
vain, kun palvelin on kertonut, ettei Varttivahti ohjaa sitä."""
from datetime import timedelta

import pytest
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.klevra.lampopiiri_ha import LampopiiriHallinta

A, B, T = "switch.rele_a", "switch.rele_b", "sensor.lampo"


class Koti:
    def __init__(self, hass, freezer):
        self.hass, self.freezer, self.komennot, self.tottelee, self.ilmoitukset = hass, freezer, [], True, []

        async def ohjaa(k):
            self.komennot.append((k.data["entity_id"], k.service))
            if self.tottelee:
                hass.states.async_set(k.data["entity_id"], "on" if k.service == "turn_on" else "off")

        async def ilmoitus(k):
            self.ilmoitukset.append(k.data["notification_id"])

        for s in ("turn_on", "turn_off"):
            hass.services.async_register("switch", s, ohjaa)
        hass.services.async_register("persistent_notification", "create", ilmoitus)
        self.lampo(15)
        for r in (A, B):
            hass.states.async_set(r, "off")

    def lampo(self, c):
        self.hass.states.async_set(T, str(c), {"unit_of_measurement": "°C"}, force_update=True)

    def rele(self, r=A):
        return self.hass.states.get(r).state

    async def kulje(self, kierroksia=1, lampo=15, **k):
        for _ in range(kierroksia):
            self.freezer.tick(timedelta(**(k or {"seconds": 31})))
            self.lampo(lampo)
            async_fire_time_changed(self.hass, dt_util.utcnow())
            await self.hass.async_block_till_done()


def asetus(**k):
    return {"id": 1, "rele": A, "anturi": T, "toimilaji": "nc", "kaytossa": True, "tavoite_c": 20, "hystereesi_c": 0.5, "min_paalla_s": 0, "min_pois_s": 0, **k}


@pytest.fixture
async def koti(hass, hass_storage, freezer):
    k = Koti(hass, freezer)
    k.h = LampopiiriHallinta(hass)
    await k.h.lataa()
    yield k
    k.h.lopeta()


LOPETUKSET = [{"kaytossa": False}, {"poista": True}, {"rele": B}, {"toimilaji": None}]


@pytest.mark.parametrize("lopetus", LOPETUKSET)
@pytest.mark.parametrize(("laji", "lammin", "kylma"), [("nc", "on", "off"), ("no", "off", "on")])
async def test_lopetus_kytkee_lammityksen_pois(koti, lopetus, laji, lammin, kylma):
    await koti.h.aseta(asetus(toimilaji=laji))
    if laji == "no":
        koti.hass.states.async_set(A, "off")
    assert koti.rele() == lammin
    v = await koti.h.aseta({**asetus(toimilaji=laji), **lopetus, "lopetukset": [{"rele": A, "vapaa": True}]})
    assert koti.rele() == kylma and v["lopetukset"][A] == "valmis"
    n = len([x for x in koti.komennot if x[0] == A])
    koti.hass.states.async_set(A, lammin)            # käyttäjä kytkee itse myöhemmin: ei enää kosketa
    await koti.kulje(3, lampo=25)
    assert len([x for x in koti.komennot if x[0] == A]) == n


@pytest.mark.parametrize("lupa", [{}, {"lopetukset": "x"}, {"lopetukset": [None, {"vapaa": True}]}, {"lopetukset": [{"rele": A, "vapaa": None}]}, {"lopetukset": [{"rele": B, "vapaa": True}]}])
async def test_ilman_varmaa_lupaa_ei_komentoa_ja_myohempi_lupa_kelpaa(koti, lupa):
    await koti.h.aseta(asetus())
    n = len(koti.komennot)
    await koti.h.aseta({**asetus(poista=True), **lupa})
    await koti.kulje(5)
    assert koti.rele() == "on" and len(koti.komennot) == n and koti.h.j.lopetus_tila(A) == "odottaa_lupaa"
    v = await koti.h.aseta({"id": 1, "poista": True, "lopetukset": [{"rele": A, "vapaa": True}]})
    assert koti.rele() == "off" and v["lopetukset"][A] == "valmis"


async def test_varttivahdin_releeseen_ei_kosketa(koti):
    await koti.h.aseta(asetus())
    n = len(koti.komennot)
    v = await koti.h.aseta({**asetus(kaytossa=False), "lopetukset": [{"rele": A, "vapaa": False}]})
    await koti.kulje(5)
    assert v["lopetukset"][A] == "valmis" and koti.rele() == "on" and len(koti.komennot) == n


async def test_piiri_joka_ei_ollut_kaytossa_ei_koske_releeseen(koti):
    koti.hass.states.async_set(A, "on")
    await koti.h.aseta(asetus(kaytossa=False))
    for m in ({"kaytossa": False}, {"poista": True}):
        await koti.h.aseta({**asetus(), **m, "lopetukset": [{"rele": A, "vapaa": True}]})
    await koti.kulje(3)
    assert koti.komennot == [] and koti.rele() == "on"


async def test_rele_poissa_odotetaan_ja_sammutetaan_uudelleenkaynnistyksen_jalkeen(koti):
    await koti.h.aseta(asetus())
    koti.hass.states.async_set(A, "unavailable")
    n = len(koti.komennot)
    v = await koti.h.aseta({"id": 1, "poista": True, "lopetukset": [{"rele": A, "vapaa": True}]})
    await koti.kulje(3)
    assert v["lopetukset"][A] == "kesken" and len(koti.komennot) == n
    koti.h.lopeta()
    koti.h = LampopiiriHallinta(koti.hass)
    await koti.h.lataa()
    koti.hass.states.async_set(A, "on")
    await koti.kulje()
    assert koti.rele() == "off" and koti.h.j.lopetukset == {}


async def test_tottelematon_rele_yritetaan_uudelleen_ja_kayttajalle_ilmoitetaan(koti):
    await koti.h.aseta(asetus())
    koti.tottelee, n = False, len(koti.komennot)
    v = await koti.h.aseta({"id": 1, "poista": True, "lopetukset": [{"rele": A, "vapaa": True}]})
    assert v["lopetukset"][A] == "kesken"
    await koti.kulje(60)
    assert 11 <= len(koti.komennot) - n <= 15        # harvenee, ei 30 s välein loputtomiin
    await koti.kulje(1, hours=24)
    assert koti.h.j.lopetukset == {} and "klevra_lampopiiri_lopetus_rele_a" in koti.ilmoitukset


async def test_uudelleen_kayttoon_otettu_piiri_ohjaa_taas(koti):
    await koti.h.aseta(asetus())
    await koti.h.aseta(asetus(kaytossa=False))
    await koti.h.aseta({**asetus(id=1), "lopetukset": [{"rele": A, "vapaa": True}]})
    await koti.kulje(3)
    assert koti.rele() == "on" and koti.h.j.lopetukset == {} and (A, "turn_off") not in koti.komennot


async def test_lammityksen_muu_muutos_ei_ole_lopetus(koti):
    await koti.h.aseta(asetus())
    v = await koti.h.aseta({**asetus(tavoite_c=22), "lopetukset": [{"rele": A, "vapaa": True}]})
    await koti.kulje(2)
    assert v["lopetukset"][A] == "valmis" and koti.rele() == "on"


async def test_rele_vaihtui_kahdesti_molemmat_sammuvat(koti):
    await koti.h.aseta(asetus())
    await koti.h.aseta(asetus(rele=B))
    v = await koti.h.aseta({"id": 1, "poista": True, "lopetukset": [{"rele": A, "vapaa": True}, {"rele": B, "vapaa": True}]})
    assert v["lopetukset"] == {A: "valmis", B: "valmis"} and koti.rele(A) == "off" and koti.rele(B) == "off"
