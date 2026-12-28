"""🔊 Ohjauspaneelin soittimen tunnus havainnoissa aidolla Home Assistantin rekisterillä. Itse avain ei lähde kodista."""
import json
import types

import custom_components.klevra as K
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

A, TIIVISTE = "A" * 43, "08678901e2da5366a8b9080daaea7dd4"
P = types.SimpleNamespace


async def test_vain_music_assistantin_soitin(hass):
    m = MockConfigEntry(domain="music_assistant")
    m.add_to_hass(hass)

    def entiteetti(domain, alusta, uid):
        e = er.async_get(hass).async_get_or_create(domain, alusta, uid, config_entry=m)
        hass.states.async_set(e.entity_id, "idle")
        return e.entity_id
    paneeli, suora, muu = entiteetti("media_player", "music_assistant", "pl1"), entiteetti("media_player", "music_assistant", A), entiteetti("media_player", "music_assistant", "pl2")
    cast, nappi = entiteetti("media_player", "cast", A), entiteetti("button", "music_assistant", A)
    silta = object.__new__(K.Klevrasilta)
    silta.hass = hass

    def tunnus(eid):
        return silta._lisatiedot(eid).get("soitin_tunnus")
    assert tunnus(paneeli) is None and tunnus(suora) == TIIVISTE, "Music Assistant ei ole yhteydessä"
    m.runtime_data = P(mass=P(players={"pl1": P(protocols=[P(protocol_id="up123"), P(protocol_id=A)]), "pl2": P(protocols=None)}))
    assert tunnus(paneeli) == TIIVISTE
    assert [tunnus(x) for x in (muu, cast, nappi)] == [None] * 3
    assert A not in json.dumps(silta._lisatiedot(paneeli))
