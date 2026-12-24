"""Kuormanhallinnan poisto ja vanheneminen oikealla HA-ytimellä (Home 8, 24.12.2026): laturin virta ei nouse ilman tuoretta mittausta.
Laturi, kytkin ja mittarit ovat tynkiä, mutta tilat, last_reported, tallennus, rekisteri ja palvelukutsut ovat HA:n omia."""
from datetime import timedelta
from types import SimpleNamespace

import pytest
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed

from custom_components.klevra import Klevrasilta
from custom_components.klevra.kuormanhallinta_ha import KuormaHa
from custom_components.klevra.lataus_aikataulu_ha import LATAUS_AVAIN, LatausHallinta

V, S, L = "number.laturi_raja", "switch.laturi", "sensor.laturi_teho"
M = ["sensor.talo_l1", "sensor.talo_l2", "sensor.talo_l3"]


class Koti:
    def __init__(self, hass, freezer):
        self.hass, self.freezer, self.muu, self.raportoi = hass, freezer, 16.0, True
        e = MockConfigEntry(domain="tynka")
        e.add_to_hass(hass)
        d = dr.async_get(hass).async_get_or_create(config_entry_id=e.entry_id, identifiers={("tynka", "laturi")})
        for alue, nimi in (("number", "laturi_raja"), ("switch", "laturi")):
            er.async_get(hass).async_get_or_create(alue, "tynka", nimi, suggested_object_id=nimi, device_id=d.id)

        async def aseta(k):
            self.raja(k.data["value"])

        async def kytke(k):
            hass.states.async_set(S, "on" if k.service == "turn_on" else "off")

        hass.services.async_register("number", "set_value", aseta)
        for s in ("turn_on", "turn_off"):
            hass.services.async_register("switch", s, kytke)
        self.raja(16)
        hass.states.async_set(S, "on")
        self.mittaa()

    def raja(self, a):
        self.hass.states.async_set(V, str(float(a)), {"min": 6, "max": 16, "unit_of_measurement": "A"})

    @property
    def a(self):
        return float(self.hass.states.get(V).state) if self.hass.states.get(S).state == "on" else 0.0

    def mittaa(self):
        for e in M:
            self.hass.states.async_set(e, str(self.muu + self.a), {"unit_of_measurement": "A", "device_class": "current"})
        self.hass.states.async_set(L, str(self.a * 690), {"unit_of_measurement": "W", "device_class": "power"})

    async def kulje(self, kierroksia=1, s=15):
        for _ in range(kierroksia):
            self.freezer.tick(timedelta(seconds=s))
            if self.raportoi:
                self.mittaa()                     # sama arvo uudelleen: HA päivittää vain last_reported-ajan
            async_fire_time_changed(self.hass, dt_util.utcnow())
            await self.hass.async_block_till_done()

    async def aseta(self, tunteja=20):
        await self.k.aseta({"virta_entity": V, "kytkin_entity": S, "kh": "home_kuorma_1", "versio": 1,
                            "voimassa_asti": (dt_util.utcnow() + timedelta(hours=tunteja)).isoformat(),
                            "asetukset": {"mittari_vaiheet": M, "laturi_teho": L, "laturin_vaiheet": [1, 2, 3], "paasulake_a": 25, "marginaali_a": 2, "min_a": 6, "max_a": 16}})
        await self.kulje(2)


@pytest.fixture
async def koti(hass, hass_storage, freezer):
    k = Koti(hass, freezer)
    hass.data[LATAUS_AVAIN] = LatausHallinta(hass)
    k.k = KuormaHa(hass)
    await k.k.lataa()
    yield k
    k.k.lopeta()


async def test_tasainen_mittari_ei_vanhene_ja_vaiennut_laskee_minimiin(koti):
    await koti.aseta()
    assert koti.a == 7
    ennen = koti.hass.states.get(M[0]).last_updated
    await koti.kulje(20)                              # 5 min samaa lukemaa
    assert koti.hass.states.get(M[0]).last_updated == ennen and koti.a == 7 and koti.k.sydan()["tilat"][0]["tila"] == "tasapaino"
    koti.raportoi = False
    await koti.kulje(5)
    assert koti.a == 6 and koti.k.sydan()["tilat"][0]["tila"] == "mittari_ei_vastaa"


@pytest.mark.parametrize("raportoi", [True, False])
async def test_poisto_ei_nosta(koti, raportoi):
    await koti.aseta()
    koti.raportoi = raportoi
    await koti.kulje(5)
    ennen = koti.a
    await koti.k.poista(V)
    await koti.hass.async_block_till_done()
    assert koti.a <= max(ennen, 7) and koti.a + 16 <= 25
    await koti.kulje(4)
    assert koti.a + 16 <= 25


async def test_poisto_palauttaa_kun_tilaa_on(koti):
    await koti.aseta()
    koti.muu = 3.0
    koti.mittaa()
    await koti.k.poista(V)
    assert koti.a == 16


async def test_vanheneminen_ei_nosta(koti):
    await koti.aseta(tunteja=1)
    koti.muu = 0.0
    koti.raportoi = False
    await koti.kulje(5)
    assert koti.a == 6
    await koti.kulje(2, s=1900)
    assert koti.k.kuvaus()["hallinnat"] == [] and koti.a == 6


async def test_havainto_kertoo_mittarin_todellisen_ian(koti):
    ennen = koti.hass.states.get(M[0]).last_updated
    await koti.kulje(4)
    assert koti.hass.states.get(M[0]).last_updated == ennen                             # sama arvo: vain last_reported muuttui
    assert Klevrasilta._raportoitu(koti.hass.states.get(M[0])) == {"raportoitu_ika_s": 0.0}
    koti.raportoi = False
    await koti.kulje(6)
    assert Klevrasilta._raportoitu(koti.hass.states.get(M[0])) == {"raportoitu_ika_s": 90.0}
    assert Klevrasilta._raportoitu(koti.hass.states.get(V)) == {}                       # vain teho ja virta
    vanha = SimpleNamespace(attributes={"device_class": "power"}, last_updated=dt_util.utcnow() - timedelta(seconds=30))   # HA ilman last_reported-kenttää
    assert Klevrasilta._raportoitu(vanha) == {"raportoitu_ika_s": 30.0}
