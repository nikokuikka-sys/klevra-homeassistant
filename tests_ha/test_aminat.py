"""🔌 Amina-laturien listaus oikealla HA-ytimellä: ei `device_registry.devices`-mappingia (lakkaa HA 2027.9)."""
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.klevra import aminaquirk as A


async def test_amina_loytyy_ilman_vanhentunutta_rekisterikutsua(hass, caplog):
    zha = MockConfigEntry(domain="zha")
    zha.add_to_hass(hass)
    rek = dr.async_get(hass)
    d = rek.async_get_or_create(config_entry_id=zha.entry_id, identifiers={("zha", "a1")}, manufacturer="Amina Distribution AS",
                                model="amina S", name="Laturi")
    rek.async_get_or_create(config_entry_id=zha.entry_id, identifiers={("zha", "b1")}, manufacturer="Muu", model="x", name="Muu")
    assert A._aminat(hass) == [{"id": d.id, "nimi": "Laturi", "alue": None}]
    assert "device_registry.devices" not in caplog.text     # uudessa HA:ssa varoitus, 2027.9 virhe


async def test_entiteettirekisterin_values_toimii(hass):
    """Lisäosa käyttää `er.entities.values()` useassa kohdassa: varmistus, ettei uudempi HA hylkää sitä."""
    rek = er.async_get(hass)
    e = rek.async_get_or_create("sensor", "klevra", "u1")
    assert [x.entity_id for x in rek.entities.values()] == [e.entity_id]
