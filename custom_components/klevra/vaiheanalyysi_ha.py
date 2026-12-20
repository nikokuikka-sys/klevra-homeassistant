"""🔌 VAIHEANALYYSI HA:n TALLENTIMESTA (HALLINTA, Home 1 20.12.2026). Luku tässä, päättely `vaihetunnistus.py`:ssä.

Palvelin antaa päämittarin kolme vaihevirta-anturia (A). Lisäosa lukee niiden ja kodin tehoantureiden (W) tilamuutokset HA:n tallentimesta
(oletussäilytys 10 vrk), muuttaa tehon hypyt kytkentätapahtumiksi ja antaa ne `vaihetunnistus.analysoi`:lle. Mitään ei kirjoiteta eikä ohjata.

`valitse_laitteet` ja `tehosarja` ovat puhtaita ja testattuja; HA-kutsut ovat vain `hae`-funktiossa.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

from . import vaihetunnistus
from .anturihistoria import koosta_tilat

PAIVIA_OLETUS, PAIVIA_MAX = 7, 10
LAITTEITA_MAX = 80
TAPAHTUMIA_MAX = 400          # per laite; vanhimmat jäävät pois
VAIHEDATAA_MIN = 20           # vähemmän lukemia kolmella vaiheella yhteensä: analyysia ei kannata ajaa
#: Kokonais-, vaihe- ja tuotantomittarit eivät ole «laite», jonka vaihetta etsitään.
POISSULJE = re.compile(r"(phase|vaihe|(?:^|[_\s.])l[123](?:$|[_\s])|total|kokonais|grid|verkko|house|talo|consumption|production|tuotanto|"
                       r"solar|aurinko|battery|akku|inverter|invertteri|import|export|kotiakku)", re.I)


def valitse_laitteet(tilat, poissulje=(), enintaan: int = LAITTEITA_MAX) -> list:
    """Tilat [{entity_id, attributes{device_class, unit_of_measurement, friendly_name}}] → tehoanturit [{id, nimi, yksikko}] (W/kW).
    Pois: `poissulje` (päämittari, vaiheanturit), kokonais-/vaihe-/tuotantonimet."""
    pois = {str(x) for x in poissulje or []}
    ulos = []
    for s in tilat or []:
        if not isinstance(s, dict):
            continue
        eid = str(s.get("entity_id") or "")
        a = s.get("attributes") or {}
        yks = str(a.get("unit_of_measurement") or "")
        if not eid.startswith("sensor.") or eid in pois or yks not in ("W", "kW"):
            continue
        nimi = str(a.get("friendly_name") or eid)
        if POISSULJE.search(eid) or POISSULJE.search(nimi):
            continue
        ulos.append({"id": eid, "nimi": nimi, "yksikko": yks})
    ulos.sort(key=lambda x: x["id"])
    return ulos[:enintaan]


def tehosarja(pisteet, yksikko: str) -> list:
    """Tehosarja [{t, arvo}] wateiksi (kW → W)."""
    k = 1000.0 if yksikko == "kW" else 1.0
    return [{"t": p["t"], "arvo": p["arvo"] * k} for p in pisteet or []]


async def _historia(hass, rec, eid, alku, loppu) -> list:
    from homeassistant.components.recorder import history

    raaka = await rec.async_add_executor_job(history.state_changes_during_period, hass, alku, loppu, eid, True, False, None, True)
    return koosta_tilat([{"state": s.state, "last_changed": s.last_changed} for s in (raaka or {}).get(eid, [])])


async def hae(hass, tiedot: dict) -> dict:
    """{vaiheet: [L1, L2, L3 (sensor.*, A)], paivia?, poissulje?: [entity_id]} → analyysi tai {syy}."""
    from homeassistant.components.recorder import get_instance
    from homeassistant.helpers import device_registry as dr
    from homeassistant.helpers import entity_registry as er

    eidit = [str(x or "").strip() for x in (tiedot.get("vaiheet") or [])]
    if len(eidit) != 3 or len(set(eidit)) != 3 or not all(x.startswith("sensor.") and len(x) <= 255 for x in eidit):
        return {"syy": "vaiheet_ei_kelpaa"}
    if any(hass.states.get(x) is None for x in eidit):
        return {"syy": "vaiheanturia_ei_loydy"}
    try:
        paivia = max(1, min(PAIVIA_MAX, int(tiedot.get("paivia") or PAIVIA_OLETUS)))
    except (TypeError, ValueError):
        paivia = PAIVIA_OLETUS
    loppu = datetime.now(timezone.utc)
    alku = loppu - timedelta(days=paivia)
    rec = get_instance(hass)
    vaiheet = []
    for eid in eidit:
        vaiheet.append([(p["t"], p["arvo"]) for p in await _historia(hass, rec, eid, alku, loppu)])
    if sum(len(v) for v in vaiheet) < VAIHEDATAA_MIN:
        return {"syy": "vaihedataa_vahan", "naytteita": [len(v) for v in vaiheet]}
    tilat = [{"entity_id": s.entity_id, "attributes": dict(s.attributes)} for s in hass.states.async_all("sensor")]
    ehdokkaat = valitse_laitteet(tilat, list(tiedot.get("poissulje") or []) + eidit)
    ent = er.async_get(hass)
    laitrek = dr.async_get(hass)
    laitteet = []
    for e in ehdokkaat:
        sarja = tehosarja(await _historia(hass, rec, e["id"], alku, loppu), e["yksikko"])
        tap = vaihetunnistus.tapahtumat_tehosta(sarja)[-TAPAHTUMIA_MAX:]
        if not tap:
            continue
        rek = ent.async_get(e["id"])
        ryhma, nimi = e["id"], e["nimi"]
        if rek is not None and rek.device_id:
            ryhma = rek.device_id
            d = laitrek.async_get(rek.device_id)
            if d is not None:
                nimi = d.name_by_user or d.name or nimi
        laitteet.append({"id": e["id"], "nimi": nimi, "ryhma": ryhma, "tapahtumat": tap})
    tulos = vaihetunnistus.analysoi(laitteet, vaiheet)
    return {**tulos, "ikkuna": {"alku": alku.timestamp(), "loppu": loppu.timestamp(), "paivia": paivia},
            "vaiheet": eidit, "naytteita": [len(v) for v in vaiheet], "laitteita_tarkasteltu": len(laitteet)}
