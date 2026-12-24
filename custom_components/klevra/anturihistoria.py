"""📈 ANTURIN HISTORIA (HALLINTA 72, klevra-home docs/suunnitelmat/tekniset-tiedot.md erä 2).

[Niko 18.12.2026 klo 7.3x: «Saako vedenkulutuksen myös näkyviin ja muut tekniset tiedot, mitä Home Assistant tarjoaa»]

Mikä tahansa numeerinen entiteetti (signaali, jännite, vesi, paine, laitteen lämpö …) luetaan Home Assistantin omasta
tallentimesta. Palvelin ei tallenna näitä (Home 1 18.12.: «vesi luetaan HA:n tilastoista, ei palvelimen mittauslokiin»).

  · Pitkäaikaiset tilastot (`statistics_during_period`), kun entiteetillä on `state_class`:
      measurement → mean/min/max jaksoittain · total/total_increasing → `change` (kulutus jaksossa: vesi, energia)
  · Muuten tilamuutokset tallentimesta (HA:n oletussäilytys 10 vrk), harvennettuna.

`koosta_*` ja `harvenna` ovat puhtaita ja testattuja; HA-kutsut ovat vain `hae`-funktiossa.
🔴 Puuttuva ei ole nolla: tyhjä jakso jää pois, negatiivinen muutos (mittarin nollaus) on None.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

#: jakso → (kesto, tilastojen jakso). 24 h viiden minuutin, viikko tunnin, kuukausi päivän ja vuosi kuukauden tarkkuudella.
JAKSOT = {
    "24h": (timedelta(hours=24), "5minute"),
    "7pv": (timedelta(days=7), "hour"),
    "30pv": (timedelta(days=30), "day"),
    "30pvt": (timedelta(days=30), "hour"),   # latausten täydennys kuukauden ajalta (30 × 24 = 720 pistettä)
    "365pv": (timedelta(days=365), "month"),
}
MAKSIMI_PISTEET = 500
#: Jaksot, joiden pisteitä ei saa harventaa 500:aan: puuttuva tunti kadottaisi latauksen energiaa.
JAKSON_MAKSIMI = {"30pvt": 750}
KERTYVAT = ("total", "total_increasing")


def jakso(arvo) -> str:
    """Tuntematon jakso → 24h."""
    return arvo if arvo in JAKSOT else "24h"


def _epoch(t):
    if isinstance(t, (int, float)):
        return float(t)
    if isinstance(t, datetime):
        return t.timestamp()
    return None


def _luku(x):
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if v == v and v not in (float("inf"), float("-inf")) else None


def koosta_tilastot(rivit, kertyva: bool) -> list:
    """HA:n tilastorivit → [{t, ka, min, max}] tai kertyvälle [{t, muutos}]. Rivit ilman arvoa jäävät pois."""
    ulos = []
    for r in rivit or []:
        t = _epoch(r.get("start"))
        if t is None:
            continue
        if kertyva:
            m = _luku(r.get("change"))
            if m is None:
                continue
            ulos.append({"t": t, "muutos": round(m, 4) if m >= 0 else None})
        else:
            ka = _luku(r.get("mean"))
            if ka is None:
                continue
            p = {"t": t, "ka": round(ka, 3)}
            lo, hi = _luku(r.get("min")), _luku(r.get("max"))
            if lo is not None:
                p["min"] = round(lo, 3)
            if hi is not None:
                p["max"] = round(hi, 3)
            ulos.append(p)
    ulos.sort(key=lambda p: p["t"])
    return ulos


def koosta_tilat(tilat) -> list:
    """Tallentimen tilat [{state, last_changed}] → [{t, arvo}] vain numeerisista (unavailable/unknown pois)."""
    ulos = []
    for s in tilat or []:
        v = _luku(s.get("state"))
        t = _epoch(s.get("last_changed"))
        if v is None or t is None:
            continue
        ulos.append({"t": t, "arvo": round(v, 3)})
    ulos.sort(key=lambda p: p["t"])
    return ulos


def harvenna(pisteet: list, enintaan: int = MAKSIMI_PISTEET) -> list:
    """Tasavälinen otos, ensimmäinen ja viimeinen aina mukana. Ei muuta lyhyttä listaa."""
    n = len(pisteet)
    if n <= enintaan or enintaan < 2:
        return list(pisteet)
    askel = (n - 1) / (enintaan - 1)
    return [pisteet[round(i * askel)] for i in range(enintaan)]


async def hae(hass, eid: str, jakso_arvo: str = "24h") -> dict:
    """Entiteetin historia jaksolta. Laji: kertyva (muutos), mittaus (ka/min/max) tai tila (arvo, tallentimesta)."""
    j = jakso(jakso_arvo)
    kesto, tilastojakso = JAKSOT[j]
    loppu = datetime.now(timezone.utc)
    alku = loppu - kesto
    tila = hass.states.get(eid)
    attr = tila.attributes if tila is not None else {}
    yksikko = attr.get("unit_of_measurement")
    state_class = attr.get("state_class")
    kertyva = state_class in KERTYVAT
    perus = {"entiteetti": eid, "jakso": j, "yksikko": yksikko}
    from homeassistant.components.recorder import get_instance

    rec = get_instance(hass)
    if state_class:
        try:
            from homeassistant.components.recorder.statistics import statistics_during_period

            tyypit = {"change"} if kertyva else {"mean", "min", "max"}
            d = await rec.async_add_executor_job(statistics_during_period, hass, alku, loppu, {eid}, tilastojakso, None, tyypit)
            pisteet = koosta_tilastot((d or {}).get(eid), kertyva)
            if pisteet:
                return {**perus, "laji": "kertyva" if kertyva else "mittaus", "lahde": "tilastot",
                        "tarkkuus": tilastojakso, "pisteet": harvenna(pisteet, JAKSON_MAKSIMI.get(j, MAKSIMI_PISTEET))}
        except Exception:  # noqa: BLE001 — tilastorajapinta vaihtelee versioittain; tilamuutokset varalla
            pass
    from homeassistant.components.recorder import history

    raaka = await rec.async_add_executor_job(history.state_changes_during_period, hass, alku, loppu, eid, True, False, None, True)
    tilat = [{"state": s.state, "last_changed": s.last_changed} for s in (raaka or {}).get(eid, [])]
    return {**perus, "laji": "tila", "lahde": "tallennin", "tarkkuus": None, "pisteet": harvenna(koosta_tilat(tilat))}
