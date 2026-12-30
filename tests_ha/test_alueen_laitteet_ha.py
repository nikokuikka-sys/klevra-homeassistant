"""🏠 Huoneen laitteet oikealla laiterekisterillä: Shellyn kanava on HA 2026.9+:ssa alilaite, jota päälaitteiden haku ei palauta (30.12.2026).

`_alueen_laitteet` kertoo, minkä laitteiden entiteetit lähetetään sovellukselle heti, kun huone nimetään uudelleen tai poistetaan. Kanavan
entiteetit jäivät pois, joten kanavan uusi huone näkyi vasta seuraavalla havaintokierroksella."""
import inspect

import pytest
from homeassistant.helpers import area_registry as ar, device_registry as dr
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.klevra.hallinta import Hallinta

ALILAITTEET = hasattr(dr.DeviceRegistry, "async_get_or_create_child")


@pytest.mark.parametrize("tapa", [pytest.param("alilaite", marks=pytest.mark.skipif(not ALILAITTEET, reason="alilaitteet vain uudessa HA:ssa")), "via"])
async def test_huoneen_laitteissa_ovat_myos_kanavat(hass, tapa):
    e = MockConfigEntry(domain="shelly")
    e.add_to_hass(hass)
    d, alueet = dr.async_get(hass), ar.async_get(hass)
    olohuone, keittio, tyhja = (alueet.async_create(n).id for n in ("Olohuone", "Keittiö", "Varasto"))

    def kanava(tunnus, emo):
        if tapa == "alilaite":
            return d.async_get_or_create_child(config_entry_id=e.entry_id, parent_device_id=emo.id, identifiers={("shelly", tunnus)}, name=tunnus)
        uusi = "via_device_id" in inspect.signature(d.async_get_or_create).parameters
        return d.async_get_or_create(config_entry_id=e.entry_id, identifiers={("shelly", tunnus)}, name=tunnus,
                                     **({"via_device_id": emo.id} if uusi else {"via_device": next(iter(emo.identifiers))}))

    def huone(laite, alue):
        return (d.async_update_child_device if getattr(laite, "parent_device_id", None) else d.async_update_device)(laite.id, area_id=alue)

    emo = d.async_get_or_create(config_entry_id=e.entry_id, identifiers={("shelly", "emo")}, name="Shelly 2PM")
    huone(emo, olohuone)
    perii = kanava("emo-0", emo)                         # ei omaa huonetta: kanava on emon huoneessa
    oma = kanava("emo-1", emo)
    huone(oma, keittio)                                  # kanava ohjaa keittiön valoa
    muu = d.async_get_or_create(config_entry_id=e.entry_id, identifiers={("shelly", "muu")}, name="Muu")
    huone(muu, keittio)
    h = Hallinta(hass)
    assert sorted(h._alueen_laitteet(olohuone)) == sorted([emo.id, perii.id])
    assert sorted(h._alueen_laitteet(keittio)) == sorted([oma.id, muu.id])
    assert h._alueen_laitteet(tyhja) == [] and len(set(h._alueen_laitteet(olohuone))) == 2     # ei kaksoiskappaleita
