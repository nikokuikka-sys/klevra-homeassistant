"""🔌 VAIHEANALYYSI HA:n TALLENTIMESTA (versio 2, 1.1.2027). Luku tässä, päättely `vaihetunnistus.py`:ssä.

Palvelin antaa päämittarin kolme vaiheanturia (virta A tai teho W). Lisäosa lukee niiden, kodin tehoantureiden (W) ja kytkinten ja valojen
tilamuutokset HA:n tallentimesta (oletussäilytys 10 vrk), muuttaa ne kytkennöiksi ja antaa ne `vaihetunnistus.analysoi`:lle.
Mitään ei kirjoiteta eikä ohjata. Näytteet pysyvät kotona: palvelimelle lähtee vain tulos (laitteen vaihe ja varmuus, vaiheiden tunnusluvut).

`valitse_laitteet`, `valitse_kytkimet`, `tehosarja`, `paalla_hetkella` ja `vaihesuure` ovat puhtaita ja testattuja; HA-kutsut ovat vain `hae`-funktiossa.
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


KYTKIMIA_MAX = 60
KYTKINALUEET = ("switch.", "light.")


def valitse_kytkimet(tilat, poissulje=(), enintaan: int = KYTKIMIA_MAX) -> list:
    """Kytkimet ja valot ilman omaa tehomittausta [{id, nimi}]: niistä tiedetään vain tila ja hetki. Asetus- ja vianetsintäkohteet jäävät pois."""
    pois = {str(x) for x in poissulje or []}
    ulos = []
    for s in tilat or []:
        if not isinstance(s, dict):
            continue
        eid = str(s.get("entity_id") or "")
        a = s.get("attributes") or {}
        if not eid.startswith(KYTKINALUEET) or eid in pois or a.get("entity_category") or s.get("state") not in ("on", "off"):
            continue
        ulos.append({"id": eid, "nimi": str(a.get("friendly_name") or eid)})
    ulos.sort(key=lambda x: x["id"])
    return ulos[:enintaan]


def vaihesuure(yksikot) -> tuple:
    """Kolmen vaiheanturin yksiköt → (suure, kerroin): virta (A) tai teho (W, kW × 1000). Sekalaiset tai vieraat yksiköt → (None, None)."""
    y = {str(x or "") for x in yksikot or []}
    if y == {"A"}:
        return "virta", 1.0
    if y == {"W"}:
        return "teho", 1.0
    if y == {"kW"}:
        return "teho", 1000.0
    return None, None


def paalla_hetkella(tehot, t, raja_w: float = 50.0, enintaan: int = 4) -> list:
    """Laitteet, joiden oma teho oli hetkellä `t` vähintään `raja_w`: [nimi], suurin ensin. `tehot` = [{nimi, sarja: [{t, arvo}]}]."""
    ulos = []
    for l in tehot or []:
        viimeisin = None
        for p in l.get("sarja") or []:
            if p["t"] > t:
                break
            viimeisin = p["arvo"]
        if viimeisin is not None and viimeisin >= raja_w:
            ulos.append((viimeisin, str(l.get("nimi") or "")))
    return [n for _, n in sorted(ulos, reverse=True)[:enintaan] if n]


def tehosarja(pisteet, yksikko: str) -> list:
    """Tehosarja [{t, arvo}] wateiksi (kW → W)."""
    k = 1000.0 if yksikko == "kW" else 1.0
    return [{"t": p["t"], "arvo": p["arvo"] * k} for p in pisteet or []]


async def _historia(hass, rec, eid, alku, loppu) -> list:
    from homeassistant.components.recorder import history

    raaka = await rec.async_add_executor_job(history.state_changes_during_period, hass, alku, loppu, eid, True, False, None, True)
    return koosta_tilat([{"state": s.state, "last_changed": s.last_changed} for s in (raaka or {}).get(eid, [])])


async def _tilahistoria(hass, rec, eid, alku, loppu) -> list:
    from homeassistant.components.recorder import history

    raaka = await rec.async_add_executor_job(history.state_changes_during_period, hass, alku, loppu, eid, True, False, None, True)
    return [{"t": s.last_changed.timestamp(), "tila": s.state} for s in (raaka or {}).get(eid, [])]


async def hae(hass, tiedot: dict) -> dict:
    """{vaiheet: [L1, L2, L3 (sensor.*, A tai W)], paivia?, poissulje?: [entity_id], akku?: sym|L1|L2|L3|tuntematon, tuotanto?: bool} → analyysi tai {syy}."""
    from homeassistant.components.recorder import get_instance
    from homeassistant.helpers import device_registry as dr
    from homeassistant.helpers import entity_registry as er

    eidit = [str(x or "").strip() for x in (tiedot.get("vaiheet") or [])]
    if len(eidit) != 3 or len(set(eidit)) != 3 or not all(x.startswith("sensor.") and len(x) <= 255 for x in eidit):
        return {"syy": "vaiheet_ei_kelpaa"}
    tilat3 = [hass.states.get(x) for x in eidit]
    if any(x is None for x in tilat3):
        return {"syy": "vaiheanturia_ei_loydy"}
    suure, kerroin = vaihesuure([x.attributes.get("unit_of_measurement") for x in tilat3])
    if suure is None:
        return {"syy": "vaiheet_ei_kelpaa"}
    akku = tiedot.get("akku") if tiedot.get("akku") in ("sym", "L1", "L2", "L3", "tuntematon") else None
    try:
        paivia = max(1, min(PAIVIA_MAX, int(tiedot.get("paivia") or PAIVIA_OLETUS)))
    except (TypeError, ValueError):
        paivia = PAIVIA_OLETUS
    loppu = datetime.now(timezone.utc)
    alku = loppu - timedelta(days=paivia)
    rec = get_instance(hass)
    vaiheet = []
    for eid in eidit:
        vaiheet.append([(p["t"], p["arvo"] * kerroin) for p in await _historia(hass, rec, eid, alku, loppu)])
    if sum(len(v) for v in vaiheet) < VAIHEDATAA_MIN:
        return {"syy": "vaihedataa_vahan", "naytteita": [len(v) for v in vaiheet]}
    kaikki = hass.states.async_all()
    pois = list(tiedot.get("poissulje") or []) + eidit
    ehdokkaat = valitse_laitteet([{"entity_id": s.entity_id, "attributes": dict(s.attributes)} for s in kaikki if s.entity_id.startswith("sensor.")], pois)
    ent = er.async_get(hass)
    laitrek = dr.async_get(hass)

    def laite(eid, nimi):
        rek = ent.async_get(eid)
        if rek is not None and rek.device_id:
            d = laitrek.async_get(rek.device_id)
            return rek.device_id, (d.name_by_user or d.name or nimi) if d is not None else nimi
        return eid, nimi

    laitteet, tehot, mitatut = [], [], set()
    for e in ehdokkaat:
        sarja = tehosarja(await _historia(hass, rec, e["id"], alku, loppu), e["yksikko"])
        ryhma, nimi = laite(e["id"], e["nimi"])
        tehot.append({"nimi": nimi, "sarja": sarja})
        tap = vaihetunnistus.tapahtumat_tehosta(sarja)[-TAPAHTUMIA_MAX:]
        if not tap:
            continue
        mitatut.add(ryhma)
        laitteet.append({"id": e["id"], "nimi": nimi, "ryhma": ryhma, "tapahtumat": tap})
    # Kytkimet ja valot ilman omaa tehomittausta: vain tila ja hetki. Laite, jolla on jo tehoanturi, tunnistetaan siitä (ei kahta riviä).
    for e in valitse_kytkimet([{"entity_id": s.entity_id, "state": s.state, "attributes": dict(s.attributes)} for s in kaikki], pois):
        ryhma, nimi = laite(e["id"], e["nimi"])
        if ryhma in mitatut:
            continue
        tap = vaihetunnistus.tapahtumat_tilasta(await _tilahistoria(hass, rec, e["id"], alku, loppu))[-TAPAHTUMIA_MAX:]
        laitteet.append({"id": e["id"], "nimi": nimi, "ryhma": ryhma, "tapahtumat": tap})
    tulos = vaihetunnistus.analysoi(laitteet, vaiheet, suure=suure, akku=akku, tuotanto=tiedot.get("tuotanto") is True)
    for k in tulos["kuormitus"]:
        if k.get("huippu_t") is not None:
            k["huippu_laitteet"] = paalla_hetkella(tehot, k["huippu_t"])
    return {**tulos, "ikkuna": {"alku": alku.timestamp(), "loppu": loppu.timestamp(), "paivia": paivia},
            "vaiheet": eidit, "naytteita": [len(v) for v in vaiheet], "laitteita_tarkasteltu": len(laitteet)}
