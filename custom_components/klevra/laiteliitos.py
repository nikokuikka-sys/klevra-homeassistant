"""🔗 Johdannaisanturi (arvio, paristo, vuoto) LÄHDELAITTEELLE (Niko 22.12.2026: kymmeniä nimettömiä «Klevra Home» -laitteita).

Uudessa HA:ssa laite kuuluu vain yhdelle config entrylle: `device_info` toisen integraation tunnisteilla luo MEILLE uuden nimettömän
laitteen. HA:n oma tapa (2025.8 alkaen) on asettaa `entity.device_entry`. Vanhemmassa HA:ssa funktiota ei ole, ja tunnisteet liittävät
kuten ennen. unique_id:t eivät muutu, joten historia säilyy. Tyhjiä laitteita EI poisteta täällä."""
from __future__ import annotations

from homeassistant.core import callback
from homeassistant.helpers import device_registry, entity_registry
from homeassistant.helpers.event import async_track_state_change_event


def _ha_funktio():
    """`async_entity_id_to_device` tai None (HA < 2025.8)."""
    try:
        from homeassistant.helpers.device import async_entity_id_to_device
    except ImportError:
        return None
    return async_entity_id_to_device


def liita(entiteetti, hass, lahde):
    """Entiteetti lähteen laitteelle. Ei koskaan heitä."""
    try:
        uusi = _ha_funktio()
        if uusi is not None:
            entiteetti.device_entry = uusi(hass, lahde)
            return
        merkinta = entity_registry.async_get(hass).async_get(lahde)
        if merkinta is None or not merkinta.device_id:
            return
        laite = device_registry.async_get(hass).async_get(merkinta.device_id)
        if laite is not None and laite.identifiers:
            entiteetti._attr_device_info = {"identifiers": set(laite.identifiers)}
    except Exception:  # noqa: BLE001 – rekisterin muutos ei saa estää antureita
        return


def lahde_olemassa(hass, lahde) -> bool:
    """Tila tai rekisterimerkintä. Jos rekisteriä ei voi lukea, oletetaan olemassa oleva (ei estetä antureita)."""
    if hass.states.get(lahde) is not None:
        return True
    try:
        return entity_registry.async_get(hass).async_get(lahde) is not None
    except Exception:  # noqa: BLE001
        return True


def _irrota_vaaralta_laitteelta(hass, alusta, entiteetit):
    """Anturi, jota nyt ei luoda, ei jää vanhaan nimettömään laitteeseen (rekisterimerkintä ja historia säilyvät)."""
    if _ha_funktio() is None:
        return
    try:
        rek = entity_registry.async_get(hass)
        for e in entiteetit:
            eid = rek.async_get_entity_id(alusta, "klevra", e.unique_id)
            if eid and rek.async_get(eid).device_id:
                rek.async_update_entity(eid, device_id=None)
    except Exception:  # noqa: BLE001
        return


def lisaa_kun_lahde_on(hass, entry, async_add_entities, alusta, luojat):
    """`luojat` = [(lähde, funktio → entiteetit)]. Lähteen puuttuessa anturia ei luoda; se luodaan, jos lähde ilmestyy."""
    valmiit, puuttuvat = [], {}
    for lahde, luo in luojat:
        entiteetit = luo()
        if lahde_olemassa(hass, lahde):
            valmiit.extend(entiteetit)
        else:
            puuttuvat.setdefault(lahde, []).append(luo)
            _irrota_vaaralta_laitteelta(hass, alusta, entiteetit)
    async_add_entities(valmiit)
    if not puuttuvat:
        return

    @callback
    def ilmestyi(tapahtuma):
        if tapahtuma.data.get("new_state") is None:
            return
        uudet = [e for luo in puuttuvat.pop(tapahtuma.data.get("entity_id"), []) for e in luo()]
        if uudet:
            async_add_entities(uudet)

    pura = async_track_state_change_event(hass, list(puuttuvat), ilmestyi)
    if hasattr(entry, "async_on_unload"):
        entry.async_on_unload(pura)
