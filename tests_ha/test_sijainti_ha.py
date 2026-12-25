"""📍 HALLINTA 138: kodin sijainti Home Assistantiin oikealla ytimellä. Koordinaatit eivät näy vastauksessa; alkuperäinen palautuu."""
import json
from types import SimpleNamespace

import pytest
from homeassistant.setup import async_setup_component

from custom_components.klevra.hallinta import Hallinta, Hylatty

ALKU, UUSI, TOINEN = (10.5, 20.25), (11.125, 21.5), (12.0, 22.0)      # keksityt luvut


@pytest.fixture
async def h(hass, hass_storage):
    assert await async_setup_component(hass, "homeassistant", {})
    await hass.config.async_update(latitude=ALKU[0], longitude=ALKU[1])
    return Hallinta(hass)


def nyt(hass):
    return (hass.config.latitude, hass.config.longitude)


async def test_aseta_ja_palauta_alkuperaiseen(hass, h):
    for kohde in (UUSI, TOINEN):
        v = await h._sijainti_aseta({"latitude": kohde[0], "longitude": kohde[1]})
        assert v == {"asetettu": True, "palautettavissa": True} and nyt(hass) == kohde
        assert not any(str(x) in json.dumps(v) for x in (*kohde, *ALKU))
    assert await h._sijainti_palauta({}) == {"asetettu": True, "palautettavissa": False}
    assert nyt(hass) == ALKU      # ensimmäistä edeltävä, ei välivaihe
    with pytest.raises(Hylatty, match="sijainti_ei_palautettavaa"):
        await h._sijainti_palauta({})


@pytest.mark.parametrize("d", [{}, {"latitude": "11", "longitude": 21}, {"latitude": 91, "longitude": 0}, {"latitude": 1, "longitude": 181},
                               {"latitude": 0, "longitude": 0}, {"latitude": True, "longitude": 1}])
async def test_epakelpo_ei_muuta_mitaan(hass, h, d):
    with pytest.raises(Hylatty, match="sijainti_ei_kelpaa"):
        await h._sijainti_aseta(d)
    assert nyt(hass) == ALKU
    with pytest.raises(Hylatty, match="sijainti_ei_palautettavaa"):
        await h._sijainti_palauta({})


async def test_epaonnistunut_ensimmainen_asetus_ei_jata_vanhaa_muistiin(hass, h, monkeypatch):
    """Home 10: jos ensimmäinen asetus ei mene läpi ja omistaja muuttaa sijainnin itse, palautus vie HÄNEN arvoonsa, ei sitä vanhempaan."""
    async def rikki(*_a):
        raise Hylatty("sijainti_ei_asettunut")

    with monkeypatch.context() as m:
        m.setattr(Hallinta, "_vie_sijainti", rikki)
        with pytest.raises(Hylatty):
            await h._sijainti_aseta({"latitude": UUSI[0], "longitude": UUSI[1]})
    await hass.config.async_update(latitude=TOINEN[0], longitude=TOINEN[1])
    await h._sijainti_aseta({"latitude": UUSI[0], "longitude": UUSI[1]})
    await h._sijainti_palauta({})
    assert nyt(hass) == TOINEN
