"""📈 ENERGIAN TUNTIHISTORIA KOTIVERKOSSA (Home 1 22.12.2026, yötyö): `GET /api/klevra/lahi/historia`.

Sovellus saa kotiverkossa tuntitiedot suoraan Home Assistantin pitkäaikaisista tilastoista, ilman palvelinta. VAIN LUKU.
Sama avain, otsake ja tahtiraja kuin tilojen luvussa (lahi.py).

  · Aika on UTC-epoch, askel tunti. Jokaisen listan alkio i on tunti `alku + i × 3600`, joten kesäaika ei sotke.
  · 🔴 Puuttuva ei ole nolla: puuttuva, negatiivinen (mittarin nollaus) tai kelvoton tunti on None.
  · Osissa: OSA_TUNTEJA per vastaus; `seuraava` = seuraavan osan alku, None = valmis. Koko pyyntö enintään PAIVIA_MAX.
  · Kuorma: luku recorderin omassa säikeessä, yksi haku kerrallaan. Varattu → LiikaaVirhe (429), ei jonoa.
  · Laite, jota ei ole jaettu Klevraan («Jaettavat laitteet»), ei näy. Tilasto-tunnuksia ei kerrota rooleista.
`jakso`, `laitteet`, `sarja`, `kesken_arvo` ja `summa` ovat puhtaita; Home Assistantin kutsut ovat `_lue`-funktiossa.
"""
from __future__ import annotations

import asyncio
import re
from datetime import datetime, timezone

from .energiajakso import PAIVIA_MAX, roolit
from .energiatunnit import kerroin

TUNTI = 3600
OSA_TUNTEJA = 7 * 24
LAITTEITA_MAX = 20
AIKARAJA_S = 20
#: Tuntitilasto syntyy vähän tasatunnin jälkeen; tätä vanhemmat tunnit ovat lopullisia (`valmis_asti`).
VALMIS_VIIVE_S = 600
VARATTU = "klevra_lahi_historia_varattu"
_ID = re.compile(r"sensor\.[a-z0-9_]{1,214}")
_EPOCH = re.compile(r"[0-9]{1,11}")


class HistoriaVirhe(Exception):
    """Kelvoton pyyntö (400); viesti = syykoodi."""


class LiikaaVirhe(Exception):
    """Toinen haku on kesken (429)."""


class EiSaatavilla(Exception):
    """Tallennin ei vastaa tai puuttuu (503); viesti = syykoodi."""


def jakso(alku, loppu, nyt):
    """(alku, osan loppu, seuraava|None, koko loppu) tasatunteina. Loppu rajataan kuluvan tunnin loppuun."""
    if not (_EPOCH.fullmatch(str(alku or "")) and _EPOCH.fullmatch(str(loppu or ""))):
        raise HistoriaVirhe("jakso_ei_kelpaa")
    a = int(alku) // TUNTI * TUNTI
    b = -(-int(loppu) // TUNTI) * TUNTI
    if b <= a or b - a > PAIVIA_MAX * 86400 + TUNTI:
        raise HistoriaVirhe("jakso_ei_kelpaa")
    b = min(b, int(nyt) // TUNTI * TUNTI + TUNTI)
    if b <= a:
        raise HistoriaVirhe("jakso_ei_kelpaa")
    osa = min(b, a + OSA_TUNTEJA * TUNTI)
    return a, osa, osa if osa < b else None, b


def laitteet(raaka):
    """`?id=a,b` → lista ilman toistoja. Puuttuu → [] (vain roolit)."""
    if raaka is None:
        return []
    osat = [x.strip() for x in str(raaka).split(",")]
    if len(osat) > LAITTEITA_MAX or any(not _ID.fullmatch(x) for x in osat):
        raise HistoriaVirhe("id")
    return list(dict.fromkeys(osat))


def _ts(t):
    try:
        return int(t.timestamp()) if hasattr(t, "timestamp") else int(float(t))
    except (TypeError, ValueError, OverflowError):
        return None


def _kwh(x):
    if isinstance(x, bool):
        return None
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if 0 <= v < float("inf") else None


def sarja(rivit, alku, tunteja, kentta):
    """Tuntitilaston rivit → `tunteja` pitkä lista kWh:na (teho kW × 1 h = kWh)."""
    ulos = [None] * tunteja
    for r in rivit or []:
        ts = _ts(r.get("start"))
        if ts is None or ts < alku or (ts - alku) % TUNTI:
            continue
        i = (ts - alku) // TUNTI
        if i < tunteja:
            v = _kwh(r.get(kentta))
            ulos[i] = None if v is None else round(v, 4)
    return ulos


def kesken_arvo(rivit5, kentta):
    """Kuluvan tunnin osuus 5 min tilastoista; ei rivejä → None. Teho: keskiarvo × 5 min."""
    arvot = [v for v in (_kwh(r.get(kentta)) for r in rivit5 or []) if v is not None]
    if not arvot:
        return None
    return round(sum(arvot) * (1 if kentta == "change" else 5 / 60), 4)


def summa(sarjat):
    """Roolin sarja: tunnin arvo vain, jos jokaisella tilastolla on se."""
    return [None if any(v is None for v in osat) else round(sum(osat), 4) for osat in zip(*sarjat)]


def koosta(alku, loppu, nyt, lahteet, kysytyt, tunnit, viidet):
    """Vastauksen tietosisältö. lahteet {rooli:[sid]}, kysytyt {eid: laji|None}, tunnit/viidet {sid: rivit}."""
    n = (loppu - alku) // TUNTI
    kuluva = int(nyt) // TUNTI * TUNTI
    i = (kuluva - alku) // TUNTI if alku <= kuluva < loppu else None
    mukana = False

    def yksi(sid, kentta):
        nonlocal mukana
        s = sarja(tunnit.get(sid), alku, n, kentta)
        if i is not None and s[i] is None:
            s[i] = kesken_arvo(viidet.get(sid), kentta)
            mukana = mukana or s[i] is not None
        return s

    r = {rooli: summa([yksi(s, "change") for s in sids]) for rooli, sids in lahteet.items()}
    lt = {eid: {"syy": "ei_energiamittausta"} if laji is None else {"laji": laji, "kwh": yksi(eid, "change" if laji == "energia" else "mean")}
          for eid, laji in kysytyt.items()}
    return {"alku": alku, "loppu": loppu, "askel_s": TUNTI, "energiapaneeli": bool(lahteet), "roolit": r, "laitteet": lt,
            "kesken": kuluva if mukana else None, "valmis_asti": min(loppu, int(nyt - VALMIS_VIIVE_S) // TUNTI * TUNTI)}


async def _lue(hass, alku, loppu, nyt, kysytyt):
    try:
        from homeassistant.components.energy.data import async_get_manager
        from homeassistant.components.recorder import get_instance
        from homeassistant.components.recorder.statistics import statistics_during_period

        rec = get_instance(hass)
    except (ImportError, KeyError):
        raise EiSaatavilla("ei_historiaa") from None
    lahteet = roolit((await async_get_manager(hass)).data)
    sids = {s for lista in lahteet.values() for s in lista} | {e for e, laji in kysytyt.items() if laji}
    tunnit, viidet = {}, {}
    if sids:
        def aika(ts):
            return datetime.fromtimestamp(ts, timezone.utc)

        yksikot, kentat = {"energy": "kWh", "power": "kW"}, {"change", "mean"}
        tunnit = await rec.async_add_executor_job(statistics_during_period, hass, aika(alku), aika(loppu), sids, "hour", yksikot, kentat)
        kuluva = int(nyt) // TUNTI * TUNTI
        if alku <= kuluva < loppu:
            viidet = await rec.async_add_executor_job(statistics_during_period, hass, aika(kuluva), aika(kuluva + TUNTI), sids, "5minute",
                                                      yksikot, kentat)
    return koosta(alku, loppu, nyt, lahteet, kysytyt, tunnit or {}, viidet or {})


async def hae(hass, alku, loppu, idt, nyt, jaettu):
    """Yksi osa. `jaettu(eid)` = onko laite jaettu Klevraan. Jakamaton ja puuttuva näyttävät samalta: `laitetta_ei_loydy`."""
    a, osa, seuraava, _ = jakso(alku, loppu, nyt)
    kysytyt, puuttuu = {}, {}
    for eid in laitteet(idt):
        tila = hass.states.get(eid)
        if tila is None or not jaettu(eid):
            puuttuu[eid] = {"syy": "laitetta_ei_loydy"}
            continue
        k = kerroin(tila.attributes.get("unit_of_measurement"))
        kysytyt[eid] = k[0] if k else None
    if hass.data.get(VARATTU):
        raise LiikaaVirhe()
    hass.data[VARATTU] = True
    # Haku jatkuu recorderin säikeessä, vaikka puhelin katkaisisi yhteyden: varaus vapautuu vasta, kun haku on oikeasti ohi.
    # Vapautus kuuluu itse hakuun: valmistumisen kuuntelija ajetaan vasta seuraavalla kierroksella, ja nopean haun jälkeinen pyyntö saisi turhan 429:n.
    async def varattu():
        try:
            return await _lue(hass, a, osa, nyt, kysytyt)
        finally:
            hass.data.pop(VARATTU, None)

    tyo = hass.async_create_task(varattu())

    def luettu(t):
        if not t.cancelled():
            t.exception()      # luettu: ei «never retrieved» -varoitusta, kun kukaan ei enää odota

    tyo.add_done_callback(luettu)
    try:
        d = await asyncio.wait_for(asyncio.shield(tyo), AIKARAJA_S)
    except asyncio.TimeoutError:
        raise EiSaatavilla("aikaraja") from None
    return {**d, "laitteet": {**d["laitteet"], **puuttuu}, "seuraava": seuraava}
