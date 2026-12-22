"""Paikan Kotona/Poissa-tila valintana (1.25.0). Vaihto Home Assistantista = käsin asetus."""
from homeassistant.components.select import SelectEntity

from .kotipoissa import KOTIPOISSA_AVAIN, TILA_SANA
from .yksimerkinta import on_omistaja

SANASTA = {v: k for k, v in TILA_SANA.items()}


async def async_setup_entry(hass, entry, async_add_entities):
    if not on_omistaja(hass, entry):
        return      # 👥 yhteinen entiteetti kuuluu toiselle Klevra-merkinnälle
    hallinta = hass.data.get(KOTIPOISSA_AVAIN)
    if hallinta is not None:
        e = KlevraKotonaPoissa(hallinta)
        hallinta.valinta = e
        async_add_entities([e])


class KlevraKotonaPoissa(SelectEntity):
    _attr_should_poll = False
    _attr_name = "Klevra kotona / poissa"
    _attr_unique_id = "klevra_kotona_poissa"
    _attr_icon = "mdi:home-account"
    _attr_options = ["Kotona", "Poissa"]

    def __init__(self, hallinta):
        self._h = hallinta
        self.entity_id = "select.klevra_kotona_poissa"

    @property
    def current_option(self):
        return TILA_SANA.get(self._h.k.tila)

    @property
    def extra_state_attributes(self):
        k = self._h.kuvaus()
        return {"lahde": k["lahde"], "paluu_aika": k["paluu_aika"], "jasenia": len(k["jasenet"]),
                "kotona": sum(1 for j in k["jasenet"] if j["tila"] == "kotona")}

    async def async_select_option(self, option):
        await self._h.kasin(SANASTA[option])
