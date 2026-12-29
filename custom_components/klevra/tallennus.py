"""💾 Tallennus, jonka onnistuminen tiedetään. Home Assistantin Store ottaa levyvirheen (levy täynnä) itse kiinni ja vain kirjaa sen lokiin,
joten `async_save` onnistuu aina. Vioittuneesta tiedostosta se palauttaa None kuin tiedostoa ei olisi. (a1260 29.12.2026, todettu 2024.12–2026.12.)"""
from __future__ import annotations

import glob


class TallennusVirhe(Exception):
    pass


async def varma(varasto, data):
    """Tallenna ja lue takaisin. TallennusVirhe, jos levyllä on jotain muuta. `data` on JSON-muotoa: sanakirjoja, luetteloita, tekstejä ja lukuja."""
    from homeassistant.helpers.storage import Store

    await varasto.async_save(data)
    if await Store(varasto.hass, varasto.version, varasto.key).async_load() != data:
        raise TallennusVirhe


async def lue(varasto):
    """(tiedot, vioittunut). Vioittunut = Home Assistant siirsi tiedoston sivuun, eikä uutta ole vielä kirjoitettu."""
    data = await varasto.async_load()
    if data is not None:
        return data, False
    return None, bool(await varasto.hass.async_add_executor_job(glob.glob, f"{glob.escape(varasto.path)}.corrupt.*"))
