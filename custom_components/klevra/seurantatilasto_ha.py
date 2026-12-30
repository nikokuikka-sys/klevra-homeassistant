"""📊 Seurannan tuntitilasto, Home Assistant -kerros (säännöt ja muoto: seurantatilasto.py).

🔴 VAIN LUKU: tilastot ja tilahistoria Home Assistantin omasta tallentimesta. Ei kirjoita mitään, ei kutsu yhtään palvelua eikä laitetta.
🔴 Yksi haku kerrallaan ja aikaraja: tallentimen säie ei saa ruuhkautua. Varattu → `liikaa`.
🔴 Laite, jota ei ole jaettu Klevraan («Jaettavat laitteet»), ja laite, jota ei ole, näyttävät samalta: `puuttuu`.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone

from . import seurantatilasto as S

AIKARAJA_S = 25
VARATTU = "klevra_seuranta_tilasto_varattu"


class Liikaa(Exception):
    """Toinen haku on kesken."""


class EiSaatavilla(Exception):
    """Tallennin puuttuu tai ei vastaa; viesti = syykoodi."""


async def _lue(hass, alku, loppu, nyt, kysytyt):
    try:
        from homeassistant.components.recorder import get_instance, history
        from homeassistant.components.recorder.statistics import statistics_during_period

        rec = get_instance(hass)
    except (ImportError, KeyError):
        raise EiSaatavilla("ei_historiaa") from None

    def aika(ts):
        return datetime.fromtimestamp(ts, timezone.utc)

    tunnit, tilat = {}, {}
    tilastot = {e for e, l in kysytyt.items() if l != "tila"}
    if tilastot:
        tunnit = await rec.async_add_executor_job(statistics_during_period, hass, aika(alku), aika(loppu), tilastot, "hour", {"temperature": "°C"},
                                                  {"mean", "change", "state"})
    for eid in (e for e, l in kysytyt.items() if l == "tila"):
        raaka = await rec.async_add_executor_job(history.state_changes_during_period, hass, aika(alku), aika(loppu), eid, True, False, None, True)
        tilat[eid] = [(s.last_changed, s.state) for s in (raaka or {}).get(eid, [])]
    return S.koosta(alku, loppu, nyt, kysytyt, tunnit or {}, tilat)


async def hae(hass, alku, loppu, idt, nyt, jaettu):
    """→ seurantatilasto.koosta + `puuttuu` [eid]. `jaettu(eid)` = onko laite jaettu Klevraan."""
    a, b = S.jakso(alku, loppu, nyt)
    kysytyt, puuttuu = {}, []
    for eid in S.entiteetit(idt):
        tila = hass.states.get(eid)
        if tila is None or not jaettu(eid):
            puuttuu.append(eid)
            continue
        kysytyt[eid] = S.laji(tila.attributes.get("state_class"))
    if not kysytyt:
        return {**S.koosta(a, b, nyt, {}, {}, {}), "puuttuu": puuttuu}
    if hass.data.get(VARATTU):
        raise Liikaa()
    hass.data[VARATTU] = True

    # Haku jatkuu tallentimen säikeessä, vaikka odottaja luopuisi: varaus vapautuu vasta, kun haku on oikeasti ohi.
    async def varattu():
        try:
            return await _lue(hass, a, b, nyt, kysytyt)
        finally:
            hass.data.pop(VARATTU, None)

    tyo = hass.async_create_task(varattu())

    def luettu(t):
        if not t.cancelled():
            t.exception()

    tyo.add_done_callback(luettu)
    try:
        d = await asyncio.wait_for(asyncio.shield(tyo), AIKARAJA_S)
    except asyncio.TimeoutError:
        raise EiSaatavilla("aikaraja") from None
    return {**d, "puuttuu": puuttuu}
