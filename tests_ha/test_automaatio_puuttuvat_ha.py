"""🧩 HALLINTA 137: rikkinäiset automaatiot oikealla Home Assistantilla. Vain tunniste ja määrä, ei nimiä eikä entiteettejä."""
import json
from types import SimpleNamespace

from homeassistant.helpers import entity_registry
from homeassistant.setup import async_setup_component

from custom_components.klevra.hallinta import Hallinta


def _auto(tunnus, kohde, laukaisin=None):
    return {"id": tunnus, "alias": "Salainen nimi " + tunnus, "triggers": [laukaisin or {"trigger": "event", "event_type": "koe"}],
            "actions": [{"action": "light.turn_on", "target": {"entity_id": kohde}}]}


async def test_puuttuvat_lasketaan_ilman_nimia(hass, enable_custom_integrations):
    er = entity_registry.async_get(hass)
    er.async_get_or_create("light", "demo", "pois", suggested_object_id="pois_paalta")   # rekisterissä, ei tilaa
    hass.states.async_set("light.ehja", "off")
    assert await async_setup_component(hass, "automation", {"automation": [
        _auto("a1", "light.ehja"), _auto("a2", "light.pois_paalta"), _auto("a3", "light.poistettu"),
        _auto("a4", "light.ehja", {"trigger": "device", "device_id": "poistettu_laite", "domain": "zha", "type": "x", "subtype": "y"})]})
    await hass.async_block_till_done()

    vastaus = await Hallinta._automaatio_puuttuvat(SimpleNamespace(hass=hass, jaettu=None), {})

    assert {r["tunniste"]: r["puuttuvia"] for r in vastaus["automaatiot"]} == {"a1": 0, "a2": 0, "a3": 1, "a4": 1}
    teksti = json.dumps(vastaus)
    assert "Salainen" not in teksti and "light." not in teksti and "poistettu" not in teksti


async def test_ei_jaettu_automaatio_jaa_pois(hass, enable_custom_integrations):
    assert await async_setup_component(hass, "automation", {"automation": [_auto("a1", "light.poistettu")]})
    await hass.async_block_till_done()

    assert await Hallinta._automaatio_puuttuvat(SimpleNamespace(hass=hass, jaettu=lambda eid: False), {}) == {"automaatiot": []}
