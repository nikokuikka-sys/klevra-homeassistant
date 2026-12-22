"""⚡ Kodin energiavirrat tunneittain Home Assistantin energiapaneelista (Energian Lasku ja Analyysi, Niko 16.12.2026).

Klevra Homen Energia saa Varttivahdin tapaisen Lasku- ja Analyysi-osion: kulutus, verkkoon myyty sähkö, aurinko ja kotiakku.
HA:n päämittarin teho ei kerro vientiä, joten lähteet luetaan Home Assistantin omasta energiapaneelin asetuksesta
(Asetukset → Kojelaudat → Energia):
  · grid.flow_from[].stat_energy_from  → verkosta (ostettu)
  · grid.flow_to[].stat_energy_to      → verkkoon (myyty)
  · solar.stat_energy_from             → aurinko
  · battery.stat_energy_from           → akku_purku
  · battery.stat_energy_to             → akku_lataus
🔴 Uudempi HA (energiapaneelin tallennusmuoto 1.3, esim. 2026.10) pitää verkkolähteen tuonnin ja viennin suoraan lähteessä:
  · grid.stat_energy_from → verkosta, grid.stat_energy_to → verkkoon. Molemmat muodot luetaan.
Tunnin arvo on pitkäaikaisen tilaston `change` kWh:na (HA muuntaa yksikön). Tämä tiedosto vain koostaa rivit;
Home Assistantin kutsut ovat `hae`-funktiossa. Ei hintoja: hinnat ja laskenta tulevat Aulasta.

🔴 Puuttuva ei ole nolla: jos roolin yhdeltäkin tilastolta puuttuu tunti tai muutos on negatiivinen (mittarin nollaus),
   roolin arvo sillä tunnilla on None. Rooli, jota paneelissa ei ole, puuttuu `lahteet`-listasta ja on joka tunnilla None.
"""
from datetime import timedelta

ROOLIT = ("verkosta", "verkkoon", "aurinko", "akku_purku", "akku_lataus")
#: Enimmäisjakso: kuukausi + 14 vrk laskun arviota varten, varalla viikko.
PAIVIA_MAX = 62


def roolit(prefs):
    """Energiapaneelin asetukset → {rooli: [tilasto-id, …]}. Vain roolit, joilla on vähintään yksi tilasto."""
    ulos = {r: [] for r in ROOLIT}

    def lisaa(rooli, sid):
        if isinstance(sid, str) and sid and sid not in ulos[rooli]:
            ulos[rooli].append(sid)

    for lahde in (prefs or {}).get("energy_sources") or []:
        tyyppi = lahde.get("type")
        if tyyppi == "grid":
            lisaa("verkosta", lahde.get("stat_energy_from"))
            lisaa("verkkoon", lahde.get("stat_energy_to"))
            for f in lahde.get("flow_from") or []:
                lisaa("verkosta", f.get("stat_energy_from"))
            for f in lahde.get("flow_to") or []:
                lisaa("verkkoon", f.get("stat_energy_to"))
        elif tyyppi == "solar":
            lisaa("aurinko", lahde.get("stat_energy_from"))
        elif tyyppi == "battery":
            lisaa("akku_purku", lahde.get("stat_energy_from"))
            lisaa("akku_lataus", lahde.get("stat_energy_to"))
    return {r: s for r, s in ulos.items() if s}


def _ts(t):
    try:
        return int(t.timestamp()) if hasattr(t, "timestamp") else int(float(t))
    except (TypeError, ValueError):
        return None


def koosta(lahteet, tilastot):
    """{rooli: [sid]} + {sid: [{start, change}]} → tunnit [{tunti: UTC-sekunnit, rooli: kWh|None, …}] aikajärjestyksessä.

    Tunti on mukana, jos jollakin tilastolla on sille arvo. Roolin arvo on tilastojensa summa vain, jos jokaisella
    tilastolla on tunnille kelvollinen (≥ 0) muutos; muuten None."""
    arvot = {}  # sid → {ts: kWh|None}
    tunnit = set()
    for sids in lahteet.values():
        for sid in sids:
            m = {}
            for r in tilastot.get(sid) or []:
                ts = _ts(r.get("start"))
                if ts is None:
                    continue
                try:
                    v = float(r.get("change"))
                except (TypeError, ValueError):
                    v = None
                m[ts] = v if v is not None and v == v and v >= 0 else None
                tunnit.add(ts)
            arvot[sid] = m
    ulos = []
    for ts in sorted(tunnit):
        rivi = {"tunti": ts}
        for rooli in ROOLIT:
            sids = lahteet.get(rooli)
            if not sids:
                rivi[rooli] = None
                continue
            osat = [arvot[s].get(ts) for s in sids]
            rivi[rooli] = round(sum(osat), 4) if all(o is not None for o in osat) else None
        ulos.append(rivi)
    return ulos


async def hae(hass, alku, loppu):
    """Jakson [alku, loppu) tunnit energiapaneelin lähteistä. alku/loppu: aware datetime."""
    if not (loppu > alku) or loppu - alku > timedelta(days=PAIVIA_MAX):
        raise ValueError("jakso_ei_kelpaa")
    try:
        from homeassistant.components.energy.data import async_get_manager
        from homeassistant.components.recorder import get_instance
        from homeassistant.components.recorder.statistics import statistics_during_period
        from homeassistant.util import dt as dt_util
    except ImportError:
        return {"energiapaneeli": False, "lahteet": {}, "tunnit": []}
    manager = await async_get_manager(hass)
    lahteet = roolit(manager.data if manager else None)
    if not lahteet:
        return {"energiapaneeli": False, "lahteet": {}, "tunnit": []}
    sids = {s for lista in lahteet.values() for s in lista}
    rec = get_instance(hass)
    d = await rec.async_add_executor_job(statistics_during_period, hass, dt_util.as_utc(alku), dt_util.as_utc(loppu),
                                         sids, "hour", {"energy": "kWh"}, {"change"})
    return {"energiapaneeli": True, "lahteet": lahteet, "tunnit": koosta(lahteet, d or {})}
