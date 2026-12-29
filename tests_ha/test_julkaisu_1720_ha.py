"""Päivitysjonon hälytysodotus ja Kotona/Poissa-laitteet yhdessä: kokeilun palautus ja läsnäolon siirtymä, kun Home Assistant käynnistyy
uudelleen tai käynnistys odottaa hälytyksen kuittausta."""
import asyncio
import time

import pytest
from pytest_homeassistant_custom_component.common import async_mock_service

from custom_components.klevra import paivitysjono as J
from custom_components.klevra.kotipoissa import KotiPoissaHallinta
from custom_components.klevra.paloturva import PaloturvaHallinta
from custom_components.klevra.paloturvasaannot import Paloturva
from test_poissalaitteet_ha import A, B, C, D, TULO, lahto, rivit, talo, valmis  # noqa: F401

VUOTO = "binary_sensor.vuoto"
KOE = {"sammutus": "kaikki", "paalla": [{"id": A, "kirkkaus": 40}]}


@pytest.fixture
def koti(hass, talo, monkeypatch):  # noqa: F811
    """Oikea paloturvan tila. Käynnistys kirjataan, eikä asennuksia ole kesken."""
    async def ei_kesken(*_a, **_k):
        return []
    monkeypatch.setattr(J, "kesken", ei_kesken)
    monkeypatch.setattr(J, "ODOTUS_VALI_S", 0.01)
    pt = PaloturvaHallinta(hass)
    pt.p = Paloturva({})
    hass.data["klevra_paloturva"] = pt
    talo.kaynnistykset = async_mock_service(hass, "homeassistant", "restart")
    talo.pt = pt
    return talo


def vuoto(hass, koti):
    hass.states.async_set(VUOTO, "on", {"device_class": "moisture"})
    koti.pt.p.vuoto(VUOTO, True, time.time())


async def uusi(hass, koti):
    """Klevra käynnistyksen jälkeen: kaikki tila luetaan levyltä."""
    koti.lopeta()
    k = KotiPoissaHallinta(hass)
    await k.lataa()
    return k


async def test_kaynnistys_kesken_kokeilun_palauttaa_laitteet(hass, koti):
    ennen = {x: koti.lamput.tila(x) for x in (A, B, C, D)}
    await koti.aseta(KOE)
    await koti.kokeile("lahto")
    assert await J.kaynnista_vuorollaan(hass) is True and len(koti.kaynnistykset) == 1       # kokeilu ei pidätä käynnistystä
    k = await uusi(hass, koti)                                                              # seuranta ei ehtinyt tallentaa vastauksia
    for x in (A, B, C, D):
        hass.states.async_set(x, "unavailable")
    await k.laitteet.tick(time.time() + 61)
    assert k.kuvaus()["kokeilu"]["tila"] == "kaynnissa"
    koti.lamput.lisaa(A, "on", 102), koti.lamput.lisaa(B), koti.lamput.lisaa(C), koti.lamput.lisaa(D, himmentyy=False)
    await k.laitteet.tick(time.time() + 91)
    await valmis(hass)
    k.lopeta()
    assert k.kuvaus()["kokeilu"]["tila"] == "palautettu"
    assert koti.lamput.tila(A)[0] == "off" and {x: koti.lamput.tila(x) for x in (B, C, D)} == {x: ennen[x] for x in (B, C, D)}


async def test_halytyksessa_kokeilu_jaa_ja_kaynnistys_odottaa_kuittausta(hass, koti):
    await koti.aseta(KOE)
    await koti.kokeile("lahto")
    await valmis(hass)
    vuoto(hass, koti)
    odottava = asyncio.ensure_future(J.kaynnista_vuorollaan(hass))
    n = len(koti.lamput.kutsut)
    await koti.laitteet.palauta("palautettu")
    await asyncio.sleep(0.05)
    assert not koti.kaynnistykset and len(koti.lamput.kutsut) == n and koti.kuvaus()["kokeilu"]["tila"] == "halytys"
    koti.pt.p.kuittaa_vuoto(time.time(), [VUOTO], [VUOTO])
    assert await asyncio.wait_for(odottava, 1) is True and len(koti.kaynnistykset) == 1
    k = await uusi(hass, koti)
    await k.laitteet.tick(time.time() + 120)                # hälytys sai valot: niitä ei palauteta käynnistyksenkään jälkeen
    k.lopeta()
    assert len(koti.lamput.kutsut) == n and k.kuvaus()["kokeilu"]["tila"] == "halytys"


async def test_lahtoviive_kuluu_kaynnistyksen_yli_ja_lahto_tehdaan_kerran(hass, koti):
    await koti.aseta({**KOE, "lahtoviive_min": 10, "tulo": TULO})
    await lahto(hass, koti)
    assert koti.k.tila == "kotona" and not koti.lamput.kutsut
    k = await uusi(hass, koti)
    k._tick(None)
    await valmis(hass)
    assert k.k.tila == "kotona" and not koti.lamput.kutsut                                  # käynnistys ei ole lähtö eikä saapuminen
    k.k.jasenet["p"]["muutettu"] -= 601
    k._tick(None)
    await valmis(hass)
    assert k.k.tila == "poissa" and rivit(k)[B] == ("pois", "ok", None)
    n = len(koti.lamput.kutsut)
    k2 = await uusi(hass, k)
    k2._tick(None)
    await valmis(hass)
    assert k2.k.tila == "poissa" and len(koti.lamput.kutsut) == n                           # siirtymää ei toisteta
    await k2.lasnaolo("p", "P", "kotona")
    await valmis(hass)
    k2.lopeta()
    assert k2.k.tila == "kotona" and rivit(k2) == {A: ("paalle", "ok", None)}


async def test_siirtyma_kun_kaynnistys_odottaa_halytysta(hass, koti):
    """Tila vaihtuu ja säilyy käynnistyksen yli, mutta valoihin ei kosketa hälytyksen aikana eikä jälkikäteen."""
    await koti.aseta({**KOE, "tulo": TULO})
    vuoto(hass, koti)
    odottava = asyncio.ensure_future(J.kaynnista_vuorollaan(hass))
    await lahto(hass, koti)
    assert koti.k.tila == "poissa" and {r[1] for r in rivit(koti).values()} == {"ohitettu_halytys"}
    assert not koti.lamput.kutsut and not koti.kaynnistykset
    koti.pt.p.kuittaa_vuoto(time.time(), [VUOTO], [VUOTO])
    assert await asyncio.wait_for(odottava, 1) is True
    k = await uusi(hass, koti)
    k._tick(None)
    await valmis(hass)
    k.lopeta()
    assert k.k.tila == "poissa" and not koti.lamput.kutsut
