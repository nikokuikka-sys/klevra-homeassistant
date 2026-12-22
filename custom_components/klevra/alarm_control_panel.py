"""Klevran hälytin Home Assistantin hälytinpaneelina (1.24.0). Logiikka: halytin.py ja halytinsaannot.py."""
from homeassistant.components.alarm_control_panel import (
    AlarmControlPanelEntity,
    AlarmControlPanelEntityFeature,
    AlarmControlPanelState,
    CodeFormat,
)
from homeassistant.exceptions import HomeAssistantError

from .halytin import HALYTIN_AVAIN
from .halytinsaannot import HalytinVirhe
from .yksimerkinta import on_omistaja


async def async_setup_entry(hass, entry, async_add_entities):
    if not on_omistaja(hass, entry):
        return      # 👥 yhteinen entiteetti kuuluu toiselle Klevra-merkinnälle
    hallinta = hass.data.get(HALYTIN_AVAIN)
    if hallinta is not None:
        e = KlevraHalytin(hallinta)
        hallinta.entiteetti = e
        async_add_entities([e])


class KlevraHalytin(AlarmControlPanelEntity):
    """Kotona = purettu, Kuorisuoja = armed_home (ovet ja ikkunat), Poissa = armed_away (kaikki anturit)."""

    _attr_should_poll = False
    _attr_name = "Klevra hälytin"
    _attr_unique_id = "klevra_halytin"
    _attr_icon = "mdi:shield-home"
    _attr_code_format = CodeFormat.NUMBER
    _attr_code_arm_required = False
    _attr_supported_features = AlarmControlPanelEntityFeature.ARM_HOME | AlarmControlPanelEntityFeature.ARM_AWAY

    def __init__(self, hallinta):
        self._h = hallinta

    @property
    def alarm_state(self):
        return AlarmControlPanelState(self._h.h.ha_tila())

    @property
    def extra_state_attributes(self):
        k = self._h.h
        # 🔴 Ei koodeja, tiivisteitä eikä käyttäjien nimiä: attribuutit näkyvät kaikille HA:n käyttäjille ja Klevraan.
        return {"klevra_halytin": True, "tila": k.tila, "vaihe": k.vaihe, "vaihe_asti": k.vaihe_asti,
                "laukaisija": k.laukaisija, "ohitetut": k.ohitetut}

    async def _tee(self, teko):
        try:
            await teko
        except HalytinVirhe as e:
            raise HomeAssistantError(str(e)) from None

    async def async_alarm_disarm(self, code=None):
        await self._tee(self._h.pura(code))

    async def async_alarm_arm_home(self, code=None):
        await self._tee(self._h.virita("kuorisuoja", koodi=code or None))

    async def async_alarm_arm_away(self, code=None):
        await self._tee(self._h.virita("poissa", koodi=code or None))
