"""🪵 KEHITTÄJÄLOKI: HA:n historia ja logbook (HALLINTA 103, klevra-home docs/suunnitelmat/kehittajaloki-1220.md, Niko 20.12.2026).

Klevra Homen kehittäjäloki vertaa palvelimen kirjaamaa (mitä Klevra sai, päätti ja välitti) siihen, mitä Home Assistant itse näki ja teki.
Tämä toiminto hakee samalle aikavälille ja samoille entiteeteille
  · historian: tilanmuutokset HA:n tallentimesta (kaikki tyypit: liike, ovi, kytkin, lämpö, …, ei vain numeeriset kuten anturi_historia),
  · logbookin: kuka tai mikä muutti (palvelukutsu, automaatio, käsin) ja HA:n oma selite.
Vain luku. 🔴 Ei tallenneta eikä lokiteta lisäosassa: tulos kulkee palvelimen muistin kautta sovellukselle (TTL 10 min).
Tallentimen säilytys (purge_keep_days, oletus 10 vrk) kerrotaan tuloksessa (`sailytys_pv`), jotta sovellus voi näyttää, kuinka kauas taaksepäin
historia ylettyy; aikaväli rajataan siihen. `rajaa`, `koosta_historia` ja `koosta_logbook` ovat puhtaita ja testattuja; HA-kutsut ovat `hae`:ssa.
🔴 Puuttuva logbook ei kaada historiaa: `logbook: null` ja `logbook_virhe` (rajapinta vaihtelee HA-versioittain).
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

OLETUS_SAILYTYS_PV = 10
MAX_ENTITEETIT = 50
MAX_RIVIT = 5000
MAX_PITUUS = timedelta(days=14)
TUNNUS = re.compile(r"[a-z0-9_]+\.[a-z0-9_]+")
EI_TILAA = ("unavailable", "unknown", "", "None")


def _epoch(arvo):
    if isinstance(arvo, (int, float)) and not isinstance(arvo, bool):
        return float(arvo)
    if isinstance(arvo, datetime):
        return (arvo if arvo.tzinfo else arvo.replace(tzinfo=timezone.utc)).timestamp()
    try:
        d = datetime.fromisoformat(str(arvo))
    except ValueError:
        return None
    return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).timestamp()


def entiteetit(arvo) -> list:
    """Pyynnön entiteetit: kelvolliset, uniikit, enintään MAX_ENTITEETIT. Kelvoton pois (ei virhettä yhdestä)."""
    ulos, nahty = [], set()
    for e in arvo if isinstance(arvo, list) else []:
        s = str(e or "").strip()
        if TUNNUS.fullmatch(s) and len(s) <= 255 and s not in nahty:
            nahty.add(s)
            ulos.append(s)
    return ulos[:MAX_ENTITEETIT]


def rajaa(alku, loppu, nyt: datetime, sailytys_pv=OLETUS_SAILYTYS_PV):
    """Aikaväli → (alku, loppu, rajattu, sailytys_pv). Loppu enintään nyt, alku ei ennen tallentimen säilytystä, väli enintään 14 vrk.
    Kelvoton alku/loppu → viimeiset 24 h. `rajattu` kertoo, että väliä lyhennettiin (sovellus näyttää syyn)."""
    pv = sailytys_pv if isinstance(sailytys_pv, (int, float)) and not isinstance(sailytys_pv, bool) and sailytys_pv > 0 else OLETUS_SAILYTYS_PV
    a, l = _epoch(alku), _epoch(loppu)
    n = nyt.timestamp()
    if l is None or l > n:
        l = n
    if a is None or a >= l:
        a = l - 86400
    rajattu = False
    vanhin = n - float(pv) * 86400
    if a < vanhin:
        a, rajattu = vanhin, True
    if l - a > MAX_PITUUS.total_seconds():
        a, rajattu = l - MAX_PITUUS.total_seconds(), True
    if a >= l:   # koko väli on säilytyksen ulkopuolella
        a, rajattu = l - 60, True
    return (datetime.fromtimestamp(a, timezone.utc), datetime.fromtimestamp(l, timezone.utc), rajattu, float(pv))


def koosta_historia(sanakirja) -> list:
    """Tallentimen tilat {entiteetti: [State tai {state,last_changed}]} → [{e, t, tila}] aikajärjestyksessä.
    Peräkkäinen sama tila jätetään pois; unavailable/unknown säilyvät (ne ovat osa ketjun katkosta), tyhjä tila ei."""
    ulos = []
    for eid, tilat in (sanakirja or {}).items():
        edellinen = object()
        for s in tilat or []:
            tila = s.get("state") if isinstance(s, dict) else getattr(s, "state", None)
            aika = s.get("last_changed") if isinstance(s, dict) else getattr(s, "last_changed", None)
            t = _epoch(aika)
            if t is None or tila is None or str(tila) in ("", "None"):
                continue
            tila = str(tila)[:60]
            if tila == edellinen:
                continue
            edellinen = tila
            ulos.append({"e": eid, "t": round(t, 3), "tila": tila})
    ulos.sort(key=lambda r: (r["t"], r["e"]))
    return ulos


def koosta_logbook(rivit, nakyy=None) -> list:
    """Logbookin rivit [{when, name, message, entity_id, context_user_id, context_domain, context_service, context_entity_id…}] →
    [{e, t, viesti, nimi, kuka}]. `kuka` on palvelu (domain.service), automaatio (context_entity_id), «käyttäjä» tai null; käyttäjän tunnistetta
    EI palauteta (ei henkilötietoja). `nakyy(entiteetti)`: tekijä, jota ei ole pyydetty eikä jaettu, on «muu». None = ei rajausta."""
    ulos = []
    for r in rivit or []:
        t = _epoch(r.get("when"))
        if t is None:
            continue
        palvelu = ""
        if r.get("context_domain") and r.get("context_service"):
            palvelu = f"{r['context_domain']}.{r['context_service']}"
        tekija = str(r["context_entity_id"]) if r.get("context_entity_id") else None
        if tekija and nakyy is not None and not nakyy(tekija):
            tekija = "muu"          # 🔴 ketjun alku voi olla laite, jota ei ole jaettu: sen nimeä ei kerrota
        kuka = palvelu or tekija or ("kayttaja" if r.get("context_user_id") else None)
        ulos.append({"e": r.get("entity_id"), "t": round(t, 3), "viesti": str(r.get("message") or "")[:160],
                     "nimi": str(r.get("name") or "")[:80], "kuka": (str(kuka)[:80] if kuka else None)})
    ulos.sort(key=lambda r: (r["t"], str(r["e"])))
    return ulos


def katkaise(rivit: list, enintaan: int = MAX_RIVIT):
    """Yli rajan: vanhimmat pois (uusimmat ovat vertailussa tärkeimmät). Palauttaa (rivit, katkaistu)."""
    if len(rivit) <= enintaan:
        return rivit, False
    return rivit[-enintaan:], True


async def hae(hass, eidt: list, alku, loppu, logbook: bool = True, jaettu=None) -> dict:
    """Historia ja (valinnaisesti) logbook entiteeteille aikaväliltä. `eidt` on jo suodatettu jaettuihin entiteetteihin. `jaettu` rajaa myös tekijän (`kuka`)."""
    from homeassistant.components.recorder import get_instance, history

    rec = get_instance(hass)
    pv = getattr(rec, "keep_days", None) or OLETUS_SAILYTYS_PV
    a, l, rajattu, pv = rajaa(alku, loppu, datetime.now(timezone.utc), pv)
    raaka = await rec.async_add_executor_job(
        history.get_significant_states, hass, a, l, list(eidt), None, True, False, True, True)
    hist, hist_kats = katkaise(koosta_historia(raaka))
    ulos = {"alku": a.timestamp(), "loppu": l.timestamp(), "rajattu": rajattu, "sailytys_pv": pv, "entiteetit": list(eidt),
            "historia": hist, "historia_katkaistu": hist_kats, "logbook": None, "logbook_virhe": None}
    if logbook:
        try:
            ulos["logbook"], ulos["logbook_katkaistu"] = katkaise(koosta_logbook(await _logbook(hass, rec, eidt, a, l), None if jaettu is None else lambda e: e in eidt or jaettu(e)))
        except Exception as e:  # noqa: BLE001 — logbookin sisäinen rajapinta vaihtelee HA-versioittain; historia riittää vertailuun
            ulos["logbook_virhe"] = type(e).__name__
    return ulos


async def _logbook(hass, rec, eidt, a, l) -> list:
    """Logbookin oma EventProcessor (sama kuin sen websocket-rajapinta). Ajetaan tallentimen executorissa."""
    from homeassistant.components.logbook.helpers import async_determine_event_types
    from homeassistant.components.logbook.processor import EventProcessor

    # 🔴 Tapahtumalajit ovat pakolliset: None kaatoi haun aina (TypeError) ja lokikirja jäi tyhjäksi. Haetaan silmukassa kuten HA:n oma websocket.
    lajit = async_determine_event_types(hass, list(eidt), None)

    def _aja():
        p = EventProcessor(hass, lajit, list(eidt), None, None, timestamp=True, include_entity_name=True)
        return list(p.get_events(a, l))

    return await rec.async_add_executor_job(_aja)
