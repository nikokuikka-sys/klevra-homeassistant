"""Uudelleenliitos uudella tunnuksella päivittää olemassa olevan merkinnän (Home 1 22.12.2026)."""
import types

import pytest
from conftest import KOLMAS, UUSI, VANHA
from homeassistant.config_entries import SOURCE_IMPORT, SOURCE_USER, ConfigEntryDisabler
from test_kaksi_merkintaa import kaynnista, merkinta, tausta

import custom_components.klevra.liitos as L

P = "https://x.invalid"


async def liita(hass, lahde, tunnus):
    r = await hass.config_entries.flow.async_init("klevra", context={"source": lahde}, data={"tunnus": tunnus, "palvelin": P})
    await hass.async_block_till_done()
    return r


def merkinnat(hass):
    return hass.config_entries.async_entries("klevra")


@pytest.mark.parametrize("lahde", [SOURCE_USER, SOURCE_IMPORT])
async def test_ensimmainen_liitos(hass, palvelin, koti, lahde):
    r = await liita(hass, lahde, UUSI)
    assert r["type"] == "create_entry" and merkinnat(hass)[0].data["tunnus"] == UUSI


@pytest.mark.parametrize("lahde", [SOURCE_USER, SOURCE_IMPORT])
async def test_401_merkinta_paivittyy(hass, palvelin, koti, hass_storage, lahde):
    # 🔁 vanha kierron varmuustallenne ei saa palauttaa vanhaa tunnusta uuden päälle käynnistyksessä
    e = merkinta(hass, VANHA, options={"tehot": {"light.a": 9}})
    hass_storage["klevra.tunnuskierto"] = {"version": 1, "key": "klevra.tunnuskierto", "data": {"entry_id": e.entry_id, "tunnus": VANHA}}
    await hass.config_entries.async_setup(e.entry_id)
    await tausta(hass)
    r = await liita(hass, lahde, UUSI)
    assert (r["type"], r["reason"]) == ("abort", "tunnus_paivitetty")
    await tausta(hass)
    assert merkinnat(hass) == [e]
    assert e.data["tunnus"] == UUSI and e.unique_id == UUSI[:16] and e.options == {"tehot": {"light.a": 9}}
    s = hass.data["klevra"][e.entry_id]
    assert s.tunnus == UUSI and s.tunnus_kelpaa is True
    await hass.config_entries.async_reload(e.entry_id)
    assert e.data["tunnus"] == UUSI


@pytest.mark.parametrize("lahde", [SOURCE_USER, SOURCE_IMPORT])
@pytest.mark.parametrize("vanhan_tila,syy", [(200, "vanha_tunnus_toimii"), ("verkko", "vanhaa_ei_voitu_tarkistaa"), (500, "vanhaa_ei_voitu_tarkistaa")])
async def test_toimivaa_ei_vaihdeta_hiljaa(hass, palvelin, koti, lahde, vanhan_tila, syy):
    e, = await kaynnista(hass, KOLMAS)
    await tausta(hass)
    palvelin.tilat[KOLMAS] = vanhan_tila
    r = await liita(hass, lahde, UUSI)
    assert (r["type"], r["reason"]) == ("abort", syy)
    assert merkinnat(hass) == [e] and e.data["tunnus"] == KOLMAS


async def test_tarkistamaton_uusi_ei_muuta_mitaan(hass, palvelin, koti):
    e, = await kaynnista(hass, VANHA)
    r = await liita(hass, SOURCE_IMPORT, "klv_vaara" + "x" * 27)
    assert (r["type"], r["reason"]) == ("abort", "tunnus_ei_kelpaa") and e.data["tunnus"] == VANHA
    r = await liita(hass, SOURCE_USER, "klv_vaara" + "x" * 27)
    assert r["type"] == "form" and r["errors"] == {"base": "tunnus_ei_kelpaa"} and e.data["tunnus"] == VANHA


async def test_sama_tunnus_vaikka_unique_id_on_vanhentunut(hass, palvelin, koti):
    """Tunnuksen kierto vaihtaa tunnuksen, ei unique_id:tä: vertailu myös itse tunnuksesta."""
    e, = await kaynnista(hass, KOLMAS)
    hass.config_entries.async_update_entry(e, data={**e.data, "tunnus": UUSI})
    await hass.async_block_till_done()
    r = await liita(hass, SOURCE_USER, UUSI)
    assert (r["type"], r["reason"]) == ("abort", "already_configured")


async def test_kaksoiskappale_ja_uusi_tunnus(hass, palvelin, koti):
    es = await kaynnista(hass, VANHA, KOLMAS)
    r = await liita(hass, SOURCE_USER, UUSI)
    assert r["reason"] == "vanha_tunnus_toimii" and len(merkinnat(hass)) == 2 and es[0].data["tunnus"] == VANHA


# ── Kortti (liitos.vahdi) ───────────────────────────────────────────────────

async def _vahdi(hass, tunnus, monkeypatch, kierroksia=2):
    async def heti(_s):
        return None

    monkeypatch.setattr(L, "asyncio", types.SimpleNamespace(sleep=heti))     # vain vahdin tauko, ei sillan
    return await L.vahdi(hass, tiedostot=[], ymparisto={"KLEVRA_TUNNUS": tunnus, "KLEVRA_PALVELIN": P}, kierroksia=kierroksia, laitetiedostot=[])


async def test_kortti_paivittaa_401_merkinnan(hass, palvelin, koti, monkeypatch):
    e, = await kaynnista(hass, VANHA)
    await tausta(hass)
    with monkeypatch.context() as m:
        await _vahdi(hass, UUSI, m)
    await hass.async_block_till_done()
    assert merkinnat(hass) == [e] and e.data["tunnus"] == UUSI


async def test_kortti_ei_koske_toimivaan(hass, palvelin, koti, monkeypatch):
    e, = await kaynnista(hass, KOLMAS)
    await tausta(hass)
    n = len(palvelin.kutsut)
    with monkeypatch.context() as m:
        await _vahdi(hass, UUSI, m)
    assert e.data["tunnus"] == KOLMAS and len(palvelin.kutsut) == n


async def test_kortti_ei_koske_poistettuun_kaytosta(hass, palvelin, koti, monkeypatch):
    merkinta(hass, VANHA, disabled_by=ConfigEntryDisabler.USER)
    with monkeypatch.context() as m:
        await _vahdi(hass, UUSI, m)
    assert len(merkinnat(hass)) == 1


async def test_kortin_vanha_tunnus_ei_esta_palvelinkyselya(hass, palvelin, koti, monkeypatch):
    """Ympäristössä on yhä kelpaamaton tunnus: kortin oma kysely tuo uuden."""
    e, = await kaynnista(hass, VANHA)
    await tausta(hass)

    async def hae(_osoite, _runko):
        return {"tila": "liitetty", "tunnus": UUSI, "palvelin": P}

    with monkeypatch.context() as m:
        async def heti(_s):
            return None
        m.setattr(L, "asyncio", types.SimpleNamespace(sleep=heti))
        await L.vahdi(hass, tiedostot=[], laitetiedostot=[], kierroksia=2, hae=hae,
                      ymparisto={"KLEVRA_TUNNUS": VANHA, "KLEVRA_PALVELIN": P, "KLEVRA_LAITE": "l1", "KLEVRA_SALAISUUS": "s1"})
    await hass.async_block_till_done()
    assert e.data["tunnus"] == UUSI
