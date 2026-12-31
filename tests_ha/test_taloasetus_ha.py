"""🌡 talo_asetus oikealla HA-ytimellä ja AIDOLLA vallox-integraatiolla (Niko 31.12.2026). Kone on keksitty: vain verkkohaku ja -kirjoitus on korvattu.

Todistaa, että rekisterin translation_key, palvelut ja integraation oma koordinaattori toimivat niin kuin taloasetus_ha.py olettaa."""
from datetime import timedelta

import pytest

pytest.importorskip("vallox_websocket_api")

from homeassistant.setup import async_setup_component  # noqa: E402
from homeassistant.util import dt as dt_util  # noqa: E402

from custom_components.klevra import taloasetus_ha as H  # noqa: E402
from custom_components.klevra.hallinta import Hallinta  # noqa: E402
from test_ilmanvaihtotiedot_ha import Kone, vallox  # noqa: E402, F401  sama keksitty kone


@pytest.fixture
async def kone(hass, vallox, monkeypatch):  # noqa: F811
    async def set_values(_s, arvot):
        vallox.kirjoitukset.append(arvot)
        if vallox.ottaa:
            vallox.mittarit.update(arvot)

    monkeypatch.setattr(Kone, "set_values", set_values)
    monkeypatch.setattr(H, "ODOTUS_S", 0.2)
    monkeypatch.setattr(H, "VALI_S", 0.02)
    vallox.ottaa = True
    assert await async_setup_component(hass, "homeassistant", {})
    yield vallox
    H.hae(hass).lopeta()


async def _aja(hass, **t):
    return await Hallinta(hass).suorita("talo_asetus", t)


async def test_tuloilma_kaikille_profiileille(hass, kone):
    for kohde, mittari, ennen in (("iv_tuloilma_koti", "A_CYC_HOME_AIR_TEMP_TARGET", 17), ("iv_tuloilma_poissa", "A_CYC_AWAY_AIR_TEMP_TARGET", 15),
                                  ("iv_tuloilma_tehostus", "A_CYC_BOOST_AIR_TEMP_TARGET", 17.5)):
        monesko = len(kone.kirjoitukset)
        ok, r = await _aja(hass, kohde=kohde, arvo=19, nyt=ennen)
        assert ok and r["talo_asetus"]["ennen"] == ennen and r["talo_asetus"]["muuttui"] is True, r
        assert kone.kirjoitukset[monesko:] == [{mittari: 19.0}]
        # Integraatio yhdistää alle 10 s välein tulevat päivityspyynnöt: vain ensimmäinen vahvistuu testin lyhyessä odotuksessa.
        assert r["talo_asetus"]["vahvistettu"] is (kohde == "iv_tuloilma_koti")


async def test_kone_ei_ota_arvoa(hass, kone):
    kone.ottaa = False
    ok, r = await _aja(hass, kohde="iv_tuloilma_koti", arvo=19, nyt=17)
    assert ok and r["talo_asetus"] == {"kohde": "iv_tuloilma_koti", "ennen": 17, "nyt": 17, "vahvistettu": False, "muuttui": True}


async def test_suodattimen_paiva_ja_sahkokatko(hass, kone):
    tanaan = dt_util.now().date()
    ok, r = await _aja(hass, kohde="iv_suodatin_vaihdettu", arvo=tanaan.isoformat())
    assert ok and r["talo_asetus"] == {"kohde": "iv_suodatin_vaihdettu", "ennen": "2026-09-14", "nyt": tanaan.isoformat(), "vahvistettu": True, "muuttui": True}
    uusi = {"A_CYC_FILTER_CHANGED_DAY": tanaan.day, "A_CYC_FILTER_CHANGED_MONTH": tanaan.month, "A_CYC_FILTER_CHANGED_YEAR": tanaan.year - 2000}
    assert kone.kirjoitukset == [uusi]
    # Kone unohti päivän: integraatio näyttää seuraavan haun jälkeen vanhaa, eikä kirjoita itse mitään.
    kone.mittarit.update({"A_CYC_FILTER_CHANGED_DAY": 14, "A_CYC_FILTER_CHANGED_MONTH": 9, "A_CYC_FILTER_CHANGED_YEAR": 26})
    await kone.merkinta.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert "2026-09-14" in [s.state for s in hass.states.async_all("date")] and kone.kirjoitukset == [uusi]
    o = H.hae(hass)
    o.odottaa["klo"] -= 600
    await o._tarkistus()
    assert kone.kirjoitukset == [uusi, uusi] and o.odottaa is None


async def test_kone_ei_vastaa(hass, kone):
    kone.vastaa = False
    await kone.merkinta.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert await _aja(hass, kohde="iv_tuloilma_koti", arvo=19, nyt=17) == (False, {"syy": "laite_ei_vastaa"}) and kone.kirjoitukset == []
    huomenna = (dt_util.now().date() + timedelta(days=1)).isoformat()
    assert await _aja(hass, kohde="iv_suodatin_vaihdettu", arvo=huomenna) == (False, {"syy": "arvo_ei_kelpaa"})
