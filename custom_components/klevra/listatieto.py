"""🎼 Soittolistojen lisätiedot Media-sivun osioille (Niko 29.12.2026 klo 16.50): onko lista Spotifyn oma ja mitä on viimeksi soitettu.

`musiikki_soittolistat` saa listoihin `spotify: true` ja vastaukseen `viimeksi_soitetut: [uri]`, uusin ensin. Tieto luetaan Music Assistantista integraation
omalla yhteydellä, koska palvelu `get_library` ei kerro omistajaa eikä soittoaikaa.

🔴 Spotifyn lista tunnistetaan omistajasta, ei nimestä: lähteenä on Spotify, omistaja on «Spotify», eikä listaa voi muokata.
🔴 Omistajan nimeä ei lähetetä eikä kirjata lokiin: ulos lähtee vain totuusarvo.
🔴 Vain lisätieto: jos Music Assistant ei vastaa tai ei tunne kenttää, listat tulevat kuten ennen.
"""
from __future__ import annotations

import asyncio

VIIMEKSI, LISTOJA = 12, 500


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


async def lisaa(merkinta, listat) -> dict:
    from .soittosyy import _kysy

    mass = getattr(getattr(merkinta, "runtime_data", None), "mass", None)
    if mass is None or not listat:
        return {"soittolistat": listat}
    k = "music/playlists/library_items"
    return yhdista(listat, *await asyncio.gather(
        _kysy(mass, k, limit=LISTOJA, order_by="name"),
        _kysy(mass, k, limit=VIIMEKSI, order_by="last_played_desc", played_only=True)))
