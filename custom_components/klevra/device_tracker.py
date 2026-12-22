"""Klevra Homen puhelimet läsnäolona (1.25.0). Tila home/not_home puhelimen ilmoituksesta; ei sijaintia."""
from homeassistant.components.device_tracker import SourceType, TrackerEntity

from .kotipoissa import KOTIPOISSA_AVAIN, seuraaja_id
from .yksimerkinta import on_omistaja


async def async_setup_entry(hass, entry, async_add_entities):
    if not on_omistaja(hass, entry):
        return      # 👥 yhteinen entiteetti kuuluu toiselle Klevra-merkinnälle
    hallinta = hass.data.get(KOTIPOISSA_AVAIN)
    if hallinta is None:
        return
    hallinta.lisaa_seuraajat = async_add_entities
    uudet = []
    for laite_id in hallinta.k.jasenet:
        e = KlevraLasnaolo(hallinta, laite_id)
        hallinta.seuraajat[laite_id] = e
        uudet.append(e)
    if uudet:
        async_add_entities(uudet)


class KlevraLasnaolo(TrackerEntity):
    """🔴 Ei koordinaatteja: tila on suoraan home / not_home (1.106.1: `state` eikä `location_name`, jonka ylikirjoitus
    vanhenee HA:ssa 2027.7)."""

    _attr_should_poll = False
    _attr_icon = "mdi:cellphone-marker"

    def __init__(self, hallinta, laite_id):
        self._h = hallinta
        self._id = laite_id
        self._attr_unique_id = "klevra_lasnaolo_" + laite_id
        self.entity_id = "device_tracker." + seuraaja_id(laite_id)

    @property
    def _jasen(self):
        return self._h.k.jasenet.get(self._id) or {}

    @property
    def name(self):
        return f"{self._jasen.get('nimi') or 'Puhelin'} (Klevra)"

    @property
    def source_type(self):
        return SourceType.GPS

    @property
    def state(self):
        return "home" if self._jasen.get("tila") == "kotona" else "not_home"

    @property
    def latitude(self):
        return None

    @property
    def longitude(self):
        return None

    @property
    def extra_state_attributes(self):
        return {"klevra_lasnaolo": True}
