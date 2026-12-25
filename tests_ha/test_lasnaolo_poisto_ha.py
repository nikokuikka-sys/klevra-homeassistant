"""Vanhan puhelimen poisto oikeassa HA:ssa (HALLINTA 139): jäsen ja `device_tracker` pois, ei toimia."""
import pytest
from homeassistant.helpers import entity_registry as er

from conftest import UUSI
from test_kaksi_merkintaa import kaynnista


async def test_poisto_vie_seuraajan_eika_aja_toimia(hass, palvelin, koti):
    await kaynnista(hass, UUSI)
    h = hass.data["klevra_kotipoissa"]
    await h.lasnaolo("vanha-puhelin", "Vanha", "kotona")
    await h.lasnaolo("toinen", "Toinen", "kotona")
    await h.lasnaolo("toinen", "Toinen", "poissa")            # ilman aikaa: ei Poissa-tilaa
    await hass.async_block_till_done()
    eid = er.async_get(hass).async_get_entity_id("device_tracker", "klevra", "klevra_lasnaolo_vanha-puhelin")
    assert eid and hass.states.get(eid).state == "home"

    kuvaus = await h.poista("vanha-puhelin")
    await hass.async_block_till_done()
    assert [j["id"] for j in kuvaus["jasenet"]] == ["toinen"] and kuvaus["tila"] == "kotona"
    assert hass.states.get(eid) is None
    assert er.async_get(hass).async_get_entity_id("device_tracker", "klevra", "klevra_lasnaolo_vanha-puhelin") is None

    with pytest.raises(Exception, match="jasenta_ei_ole"):
        await h.poista("vanha-puhelin")
