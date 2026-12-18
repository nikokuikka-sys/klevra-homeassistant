"""🏷️ Löydetyn Shellyn OMA nimi lähiverkosta ennen lisäystä (Home 8 18.12.2026, Niko: ei Shelly Cloudia, kaikki Home Assistantin kautta).

Lähteet (Shellyn API-dokumentaatio, tarkistettu 18.12.2026):
  · Gen2+: `Sys.GetConfig` → `device.name` («Name of the device»). `Shelly.GetDeviceInfo`:ssa EI ole `name`-kenttää.
  · Gen1: `/settings` → `name` («User-configurable device name»).
🔴 Dokumentaatio ei kerro, tallentaako Shelly-sovellus sovelluksessa annetun nimen laitteelle vai vain pilveen. Jos kenttä on tyhjä,
   nimeä ei ole laitteella, ja sovellus kysyy sen. Nimeä ei koskaan arvata.
Vain luku (GET), ei tunnuksia: suojattu laite (401) ohitetaan. Puhdas moduuli: HTTP-haku annetaan parametrina, testattavissa ilman HA:ta."""
from __future__ import annotations

import re

MAKS_PITUUS = 64
_TEHDASNIMI = re.compile(r"^shelly[a-z0-9\-_ ]*$", re.IGNORECASE)


def kelpaa_nimeksi(nimi, tehdasnimi=None) -> str | None:
    """Laitteelle annettu oma nimi, tai None: tyhjä, tehdasnimen näköinen (shellyplus1pm-a8032ab…) tai sama kuin löydön nimi."""
    if not isinstance(nimi, str):
        return None
    n = " ".join(nimi.split())
    if not n or len(n) > MAKS_PITUUS or any(ord(c) < 32 for c in n):
        return None
    if tehdasnimi and n.lower() == str(tehdasnimi).strip().lower():
        return None
    if _TEHDASNIMI.match(n) and re.search(r"[0-9a-f]{6,12}$", re.sub(r"[\s\-_]", "", n), re.IGNORECASE):
        return None
    return n


def nimi_vastauksesta(vastaus, gen2: bool, tehdasnimi=None) -> str | None:
    """Gen2: Sys.GetConfig-vastaus {"device": {"name": …}}; Gen1: /settings-vastaus {"name": …}."""
    if not isinstance(vastaus, dict):
        return None
    arvo = (vastaus.get("device") or {}).get("name") if gen2 and isinstance(vastaus.get("device"), dict) else (None if gen2 else vastaus.get("name"))
    return kelpaa_nimeksi(arvo, tehdasnimi)


async def hae_nimi(hae_json, isanta: str, tehdasnimi=None) -> str | None:
    """`hae_json(url)` → dict tai None (virhe/401/aikakatkaisu). Kokeilee ensin Gen2:n, sitten Gen1:n. Virhe ei nosta poikkeusta."""
    for gen2, polku in ((True, "/rpc/Sys.GetConfig"), (False, "/settings")):
        try:
            v = await hae_json(f"http://{isanta}{polku}")
        except Exception:  # noqa: BLE001 — laite ei vastaa: ei nimeä, ei virhettä
            v = None
        n = nimi_vastauksesta(v, gen2, tehdasnimi)
        if n:
            return n
        if isinstance(v, dict):
            return None   # vastasi, mutta nimeä ei ole: toista sukupolvea ei kokeilla
    return None
