"""Kuormanhallinnan jälkiajo oikealla HA-ytimellä (2.1.2027): mittarin tapahtuma, joka tulee alle 2 s edellisestä laskennasta, ei putoa pois.

Sabotaasi (kokeiltu kumpaankin suuntaan): `elif self._jalkiajo is None:` -haaran poisto kuormanhallinta_ha.py:stä → ensimmäinen testi punaiseksi
(virta laskee vasta 15 s varmistuksessa); `self._jalkiajo is None` -ehdon poisto → kaksi ensimmäistä punaisiksi (ajo jokaista tapahtumaa kohden)."""
from datetime import timedelta

import pytest
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.klevra.kuormanhallinta_ha import KuormaHa
from custom_components.klevra.lataus_aikataulu_ha import LATAUS_AVAIN, LatausHallinta

from test_kuorma_sokkona import M, Koti


@pytest.fixture
async def koti(hass, hass_storage, freezer):
    k = Koti(hass, freezer)
    k.muu = 3.0
    hass.data[LATAUS_AVAIN] = LatausHallinta(hass)
    k.k = KuormaHa(hass)
    await k.k.lataa()
    await k.aseta()
    await k.kulje(16)                              # alun 16 A:n lukema poistuu ikkunasta: virta on täydessä
    await _eteenpain(k, 5)                         # viimeisen kierroksen oma jälkiajo pois alta
    k.freezer.tick(timedelta(seconds=3))           # edellisestä laskennasta on yli 2 s
    yield k
    k.k.lopeta()


async def _eteenpain(koti, s):
    koti.freezer.tick(timedelta(seconds=s))
    async_fire_time_changed(koti.hass, dt_util.utcnow())
    await koti.hass.async_block_till_done()


async def test_liian_pian_tullut_tapahtuma_ajetaan_jalkikateen(hass, koti):
    assert koti.a == 16
    ajot = []
    alku = koti.k._aja

    async def aja():
        ajot.append(dt_util.utcnow())
        await alku()

    koti.k._aja = aja
    koti.muu = 4.0
    koti.mittaa()                                  # tapahtuma → laskenta heti
    await hass.async_block_till_done()
    assert len(ajot) == 1 and koti.a == 16
    await _eteenpain(koti, 0.5)
    koti.muu = 15.0                                # liesi päälle puoli sekuntia laskennan jälkeen: 15 + 16 A = 31 A
    koti.mittaa()
    await hass.async_block_till_done()
    assert len(ajot) == 1 and koti.a == 16         # liian pian: ei vielä ajoa
    await _eteenpain(koti, 1.6)                    # 2 s täynnä edellisestä laskennasta
    assert len(ajot) == 2 and koti.a == 8          # 23 − 15 = 8 A, ei vasta 15 s varmistuksessa


async def test_monta_tapahtumaa_yksi_jalkiajo(hass, koti):
    ajot = []
    alku = koti.k._aja

    async def aja():
        ajot.append(1)
        await alku()

    koti.k._aja = aja
    koti.mittaa()
    await hass.async_block_till_done()
    ennen = len(ajot)
    for i in range(5):                             # viisi tapahtumaa sekunnin sisällä
        await _eteenpain(koti, 0.2)
        hass.states.async_set(M[0], str(3.0 + koti.a + i / 10), {"unit_of_measurement": "A", "device_class": "current"})
        await hass.async_block_till_done()
    assert len(ajot) == ennen
    await _eteenpain(koti, 1.1)
    assert len(ajot) == ennen + 1
    await _eteenpain(koti, 3)                      # ei uusia ajoja (15 s varmistus on vasta myöhemmin)
    assert len(ajot) == ennen + 1 and koti.k._jalkiajo is None


async def test_lopetus_peruu_jalkiajon(hass, koti):
    koti.mittaa()
    await hass.async_block_till_done()
    await _eteenpain(koti, 0.5)
    hass.states.async_set(M[0], "9.5", {"unit_of_measurement": "A", "device_class": "current"})
    await hass.async_block_till_done()
    assert koti.k._jalkiajo is not None
    koti.k.lopeta()
    assert koti.k._jalkiajo is None
