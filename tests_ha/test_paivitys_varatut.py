"""⬆️ Palvelimen `varatut` oikeilla rekistereillä: myös alalaitteen (Shellyn kanava) ja yli 20 entiteetin laitteen ohjattu kytkin ohitetaan."""
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.klevra import hallinta as H


def _rakenna(hass):
    entry = MockConfigEntry(domain="shelly")
    entry.add_to_hass(hass)
    d, e = dr.async_get(hass), er.async_get(hass)
    emo = d.async_get_or_create(config_entry_id=entry.entry_id, identifiers={("shelly", "emo")}, name="Emo")
    kanava = d.async_get_or_create(config_entry_id=entry.entry_id, identifiers={("shelly", "emo_1")}, name="Kanava",
                                   via_device=("shelly", "emo"))
    muu = d.async_get_or_create(config_entry_id=entry.entry_id, identifiers={("shelly", "muu")}, name="Muu")

    def ent(domain, tunnus, laite):
        return e.async_get_or_create(domain, "shelly", tunnus, config_entry=entry, device_id=laite.id, suggested_object_id=tunnus).entity_id
    return ent("update", "emo_fw", emo), ent("switch", "kanava_kytkin", kanava), ent("switch", "muu_kytkin", muu)


async def test_alalaitteen_ohjattu_kytkin_ohittaa_emolaitteen_paivityksen(hass):
    paivitys, kanava, muu = _rakenna(hass)
    h = H.Hallinta(hass)
    r = {"entiteetti": paivitys, "laitteen_entiteetit": []}
    h._era_varatut = {kanava: "varttivahti"}
    assert h._palvelimen_varaus(r) == "varttivahti"
    h._era_varatut = {muu: "varttivahti"}                      # toisen laitteen kytkin ei varaa
    assert h._palvelimen_varaus(r) is None
