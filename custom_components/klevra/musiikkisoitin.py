"""📺 Onko Music Assistantin soitin televisio, ja soiko siinä Music Assistantin oma musiikki? Yhteinen herätykselle, kotiintulolle, lähdölle ja tilanteille.

🔴 Home Assistant merkitsee jokaisen Music Assistantin soittimen kaiuttimeksi (device_class «speaker»), myös tv-boksin, ja antaa sille oman laitteen.
Televisio tunnistetaan siksi saman laitteen muusta rivistä: MAC-osoitteesta tai Cast-tunnuksesta (yhdessa.sama_laite), ei nimestä.
"""
from __future__ import annotations

import logging
import re

_LOGGER = logging.getLogger(__name__)
MA, TV_ALUSTAT = "music_assistant", ("androidtv_remote", "androidtv")
LUKU_S = 3
# Laitteen malli, kun Home Assistantissa ei ole siitä muuta riviä. Cast-kaiutin ja näyttö (Nest Hub) eivät ole televisioita.
_TV = re.compile(r"(?i)\b(?:chromecast(?! audio)|google tv|android ?tv|tv streamer|bravia|shield|television|tv)\b")
_EI_TV = re.compile(r"(?i)\b(?:nest|home (?:mini|max|hub)|speaker|soundbar|chromecast audio)\b")


def tv_malli(malli):
    """Puhdas: kertooko laitteen malli television tai siihen liitetyn boksin."""
    return bool(_TV.search(malli or "")) and not _EI_TV.search(malli or "")


def on_tv(hass, eid):
    """Rivin oma luokka on televisio (Android TV, webOS, Samsung tai asukkaan valinta)."""
    from homeassistant.helpers import entity_registry

    st, r = hass.states.get(eid), entity_registry.async_get(hass).async_get(eid)
    return "tv" in (st.attributes.get("device_class") if st is not None else None, r and (r.device_class or r.original_device_class)) or r is not None and r.platform in TV_ALUSTAT


async def televisiot(hass, raja=LUKU_S):
    """{media_player}: Music Assistantin soittimet, jotka voivat käynnistää television. None = Music Assistant ei vastannut."""
    import asyncio

    from . import yhdessa

    try:
        y, ulos = yhdessa.hae(hass), set()
        async with asyncio.timeout(raja):
            kaikki = await y.soittimet()
        for p in kaikki:
            if not (eid := y.entiteetti(p["player_id"])):
                continue
            i = p.get("device_info") or {}
            if on_tv(hass, eid) or any(on_tv(hass, e) for e in y.sama_laite(p)) or tv_malli(f"{i.get('manufacturer') or ''} {i.get('model') or ''}"):
                ulos.add(eid)
        return ulos
    except Exception as e:  # noqa: BLE001 — Music Assistant ei vastaa
        _LOGGER.info("Klevra: soittimien laitteita ei saatu luettua (%s)", type(e).__name__)
        return None


def omaa_musiikkia(st):
    """Soiko soittimessa Music Assistantin oma jono? 🔴 Muu sovellus (elokuva boksissa, television ääni soundbarissa) ei ole Klevran pysäytettävissä."""
    return st is not None and st.state in ("playing", "buffering") and st.attributes.get("app_id") == MA
