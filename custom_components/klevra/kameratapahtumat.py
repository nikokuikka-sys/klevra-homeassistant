"""📷 KAMERAN TAPAHTUMAT (HALLINTA 82, Niko 18.12.2026, Ring Stick Up Cam «Kesämökki (Piha)»).

Kameran event-entiteetin (`event.*`, Ringillä esim. motion ja ding) tapahtumat luetaan HA:n omasta tallentimesta: jokainen
tapahtuma on entiteetin tilamuutos, jonka tila on tapahtuman aikaleima ja attribuutti `event_type` sen laji.
Vain luku, aikaraja ja enimmäismäärä. 🔴 Ei tallenteita eikä kuvia: pelkkä aika ja laji (Ring-tilaus tarvitaan tallenteisiin).
`koosta` ja `rajat` ovat puhtaita ja testattuja; HA-kutsu on vain `hae`-funktiossa.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

OLETUS_TUNNIT = 24
MAX_TUNNIT = 168        # 7 vrk (HA:n tallentimen oletussäilytys on 10 vrk)
OLETUS_MAARA = 30
MAX_MAARA = 100
TYYPPI = re.compile(r"[a-z0-9_]{1,40}")


def rajat(tunnit, enintaan):
    """Pyynnön tunnit ja enimmäismäärä rajoihin; kelvoton arvo → oletus. Palauttaa (tunnit, enintaan)."""
    def luku(x, oletus, ylaraja):
        if isinstance(x, bool) or not isinstance(x, (int, float)) or x != x:
            return oletus
        return max(1, min(int(x), ylaraja))
    return luku(tunnit, OLETUS_TUNNIT, MAX_TUNNIT), luku(enintaan, OLETUS_MAARA, MAX_MAARA)


def _epoch(arvo):
    if isinstance(arvo, datetime):
        return arvo.timestamp()
    try:
        d = datetime.fromisoformat(str(arvo))
    except ValueError:
        return None
    return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).timestamp()


def koosta(tilat, enintaan=OLETUS_MAARA):
    """Tallentimen tilat [{state, last_changed, attributes}] → [{t, tyyppi}] uusin ensin, enintään `enintaan`.
    unavailable/unknown ja ilman aikaa olevat pois; tuntematon laji → null (ei arvata)."""
    ulos = []
    for s in tilat or []:
        if str(s.get("state")) in ("unavailable", "unknown", "", "None"):
            continue
        t = _epoch(s.get("state"))
        if t is None:
            t = _epoch(s.get("last_changed"))
        if t is None:
            continue
        laji = (s.get("attributes") or {}).get("event_type")
        ulos.append({"t": round(t, 3), "tyyppi": laji if isinstance(laji, str) and TYYPPI.fullmatch(laji) else None})
    ulos.sort(key=lambda r: -r["t"])
    return ulos[:max(1, int(enintaan))]


async def hae(hass, eid: str, tunnit=None, enintaan=None) -> dict:
    """Event-entiteetin tapahtumat viimeisiltä tunneilta. Vain `event.*`."""
    h, n = rajat(tunnit, enintaan)
    loppu = datetime.now(timezone.utc)
    alku = loppu - timedelta(hours=h)
    from homeassistant.components.recorder import get_instance, history

    raaka = await get_instance(hass).async_add_executor_job(
        history.state_changes_during_period, hass, alku, loppu, eid, False, True, n * 2, False)
    tilat = [{"state": s.state, "last_changed": s.last_changed, "attributes": dict(s.attributes or {})} for s in (raaka or {}).get(eid, [])]
    return {"entiteetti": eid, "tunnit": h, "enintaan": n, "tapahtumat": koosta(tilat, n)}
