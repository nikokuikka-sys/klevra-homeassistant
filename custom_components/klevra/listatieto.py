"""🎼 Soittolistojen lisätiedot Media-sivun osioille (Niko 29.12.2026 klo 16.50): onko lista Spotifyn oma ja mitä on viimeksi soitettu.

`musiikki_soittolistat` saa listoihin `spotify: true` ja vastaukseen `viimeksi_soitetut: [uri]`, uusin ensin. Tieto luetaan Music Assistantista integraation
omalla yhteydellä, koska palvelu `get_library` ei kerro omistajaa eikä soittoaikaa.

🔴 Spotifyn lista tunnistetaan omistajasta, ei nimestä: lähteenä on Spotify, omistaja on «Spotify», eikä listaa voi muokata.
🔴 Omistajan nimeä ei lähetetä eikä kirjata lokiin: ulos lähtee vain totuusarvo.
🔴 Vain lisätieto: jos Music Assistant ei vastaa tai vastaa oudosti, listat tulevat kuten ennen.
🔴 Viimeksi soitetut kysytään vain versiosta 2.10 alkaen: vanhempi ohittaa `played_only`-rajauksen ja antaisi listoja, joita ei ole soitettu.
🔴 Viimeksi soitetut ovat kodin kuunteluhistoriaa: ne eivät lähde tuelle, vieraalle eivätkä rajatusta kodista (`historia=False`).
"""
from __future__ import annotations

import asyncio
import logging
import re

from .peruutus import vastaus

_LOGGER = logging.getLogger(__name__)
VIIMEKSI, LISTOJA = 12, 500
SOITETUT_VERSIO = (2, 10)
RAJA_S = 2          # lisätieto ei saa viivyttää listoja


def soitetut_tuettu(versio) -> bool:
    """Tunteeko Music Assistant rajauksen soitettuihin? Tuntematon versio = ei."""
    m = re.match(r"(\d+)\.(\d+)", str(versio or ""))
    return bool(m) and (int(m[1]), int(m[2])) >= SOITETUT_VERSIO


def spotifyn(x) -> bool:
    return isinstance(x, dict) and str(x.get("owner") or "").strip().lower() == "spotify" and x.get("is_editable") is False \
        and any(isinstance(m, dict) and m.get("provider_domain") == "spotify" for m in x.get("provider_mappings") or [])


def yhdista(listat, omistajat, soitetut) -> dict:
    """Listat ja lisätiedot → {soittolistat, viimeksi_soitetut?}. Vain listat, jotka ovat jo vastauksessa. Puhdas."""
    omat = {x.get("uri") for x in omistajat if spotifyn(x)} if isinstance(omistajat, list) else set()
    v = {"soittolistat": [{**x, "spotify": True} if x["uri"] in omat else x for x in listat]}
    if isinstance(soitetut, list):
        on = {x["uri"] for x in listat}
        v["viimeksi_soitetut"] = list(dict.fromkeys(x["uri"] for x in soitetut if isinstance(x, dict) and x.get("uri") in on))[:VIIMEKSI]
    return v


async def _kysy(mass, **tiedot):
    try:
        async with asyncio.timeout(RAJA_S):
            return await vastaus(mass.send_command("music/playlists/library_items", **tiedot))   # katkos peruu kyselyn: se ei saa hukata listoja
    except Exception as e:  # noqa: BLE001 — lisätieto puuttuu, virheen tekstissä voi olla osoite
        _LOGGER.debug("Klevra-soittolistat: lisätietoa ei saatu (%s)", type(e).__name__)
        return None


async def lisaa(merkinta, listat, historia=True) -> dict:
    mass = getattr(getattr(merkinta, "runtime_data", None), "mass", None)
    if mass is None or not listat:
        return {"soittolistat": listat}
    kyselyt = [_kysy(mass, limit=LISTOJA, order_by="name")]
    if historia and soitetut_tuettu(getattr(getattr(mass, "server_info", None), "server_version", None)):
        kyselyt.append(_kysy(mass, limit=VIIMEKSI, order_by="last_played_desc", played_only=True))
    omistajat, soitetut = (*await asyncio.gather(*kyselyt), None)[:2]
    try:
        return yhdista(listat, omistajat, soitetut)
    except Exception as e:  # noqa: BLE001 — outo rivi ei kaada soittolistoja
        _LOGGER.debug("Klevra-soittolistat: lisätieto ei kelvannut (%s)", type(e).__name__)
        return {"soittolistat": listat}
