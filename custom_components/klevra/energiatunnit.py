"""⚡ Laitteen päivän kulutus tunneittain (1.58.0, HALLINTA_VERSIO 36).

Klevra Homen lattialämmityksen laitenäkymä (Niko 16.12.2026): «päivän kulutus tunneittain, jos laitteella on
energiamittaus». Lähde on Home Assistantin pitkäaikaiset tilastot (recorder, tunnin jakso):
  · energia-anturi (kWh/Wh, state_class total/total_increasing) → tunnin `change`
  · teho-anturi (W/kW) → tunnin `mean` × 1 h
Tämä tiedosto vain koostaa rivit; Home Assistantin kutsu on `hae`-funktiossa. Ei hintoja: hinnat tulevat Aulasta.

⏱ 1.65.0 (korjausehdotus klevra-home #392): tunnin tilasto syntyy vasta tasatunnin jälkeen, joten lämmityksen alkaessa
näkymä näytti «0 kWh». Kuluvan tunnin osuus lasketaan nyt HA:n 5 minuutin tilastoista ja lisätään tunniksi (`kesken`).
"""
from datetime import timedelta

#: Tunnin jakson enimmäismäärä (tämä päivä + varmuusvara kesäajan vaihteelle).
TUNTEJA_MAX = 25


def kerroin(yksikko):
    """Yksikkö → (laji, kerroin kWh:ksi tai kW:ksi). None, jos yksikköä ei tunneta."""
    y = str(yksikko or "").strip()
    return {"kWh": ("energia", 1.0), "Wh": ("energia", 0.001), "MWh": ("energia", 1000.0),
            "W": ("teho", 0.001), "kW": ("teho", 1.0)}.get(y)


def koosta(rivit, laji, kerroin_kwh, vyohyke_offset_s=0):
    """Tilastorivit [{start, change|mean}] → {"tunnit": [{"tunti": 0–23, "kwh": x}], "yhteensa": kWh}.

    🔴 Puuttuva tai negatiivinen tunti jää pois (mittarin nollaus ei ole kulutusta). `start` on UTC-aikaleima tai
    datetime; tunti lasketaan Home Assistantin vyöhykkeessä (`vyohyke_offset_s`)."""
    ulos = []
    for r in rivit or []:
        t = r.get("start")
        try:
            ts = t.timestamp() if hasattr(t, "timestamp") else float(t)
        except (TypeError, ValueError):
            continue
        v = r.get("change") if laji == "energia" else r.get("mean")
        try:
            kwh = float(v) * kerroin_kwh
        except (TypeError, ValueError):
            continue
        if kwh < 0 or kwh != kwh:
            continue
        tunti = int(((ts + vyohyke_offset_s) % 86400) // 3600)
        ulos.append({"tunti": tunti, "kwh": round(kwh, 3)})
    ulos = ulos[-TUNTEJA_MAX:]
    return {"tunnit": ulos, "yhteensa": round(sum(x["kwh"] for x in ulos), 3)}


def lisaa_kesken(tulos, rivit5, laji, kerroin_kwh, tunti):
    """Kuluvan tunnin osuus 5 min tilastoista: energia = muutosten summa, teho = keskiarvo × kulunut aika.
    Lisätään vain, jos tunnille ei vielä ole tuntitilastoa. Palauttaa uuden tuloksen."""
    if any(x["tunti"] == tunti for x in tulos["tunnit"]):
        return tulos
    arvot = []
    for r in rivit5 or []:
        v = r.get("change") if laji == "energia" else r.get("mean")
        try:
            v = float(v)
        except (TypeError, ValueError):
            continue
        if v == v and v >= 0:
            arvot.append(v)
    if not arvot:
        return tulos
    kwh = sum(arvot) * kerroin_kwh if laji == "energia" else sum(arvot) * kerroin_kwh * (5 / 60)
    tunnit = tulos["tunnit"] + [{"tunti": tunti, "kwh": round(kwh, 3), "kesken": True}]
    return {**tulos, "tunnit": tunnit, "yhteensa": round(sum(x["kwh"] for x in tunnit), 3)}


def rajaa_jalkeen(tulos, tunti):
    """Klevra-home #416: vain tunnista `tunti` alkaen (sovellus pitää aiemmat). `yhteensa` pysyy koko päivältä."""
    if tunti is None:
        return tulos
    return {**tulos, "alkaen_tunti": tunti, "tunnit": [x for x in tulos["tunnit"] if x["tunti"] >= tunti]}


def jalkeen_tunti(jalkeen, paivan_alku_ts, offset_s):
    """Saman päivän `jalkeen` (epoch s) → paikallinen tunti; muu (eilinen, tuleva, kelvoton) → None (koko päivä)."""
    try:
        j = float(jalkeen)
    except (TypeError, ValueError):
        return None
    if j != j or j < paivan_alku_ts or j >= paivan_alku_ts + 86400:
        return None
    return int(((j + offset_s) % 86400) // 3600)


async def hae(hass, eid, jalkeen=None):
    """Tämän päivän tunnit Home Assistantin tilastoista. Ei recorderia → tyhjä lista (ei virhettä näkymälle).
    `jalkeen` (#416): vain sen tunnista alkaen; yhteensä koko päivältä."""
    tila = hass.states.get(eid)
    if tila is None:
        raise ValueError("laitetta_ei_loydy")
    k = kerroin(tila.attributes.get("unit_of_measurement"))
    if k is None:
        raise ValueError("ei_energiamittausta")
    laji, kerroin_kwh = k
    try:
        from homeassistant.components.recorder import get_instance
        from homeassistant.components.recorder.statistics import statistics_during_period
        from homeassistant.util import dt as dt_util
    except ImportError:
        return {"tunnit": [], "yhteensa": 0, "laji": laji}
    nyt = dt_util.now()
    alku = nyt.replace(hour=0, minute=0, second=0, microsecond=0)
    tyyppi = "change" if laji == "energia" else "mean"
    rec = get_instance(hass)
    d = await rec.async_add_executor_job(statistics_during_period, hass, dt_util.as_utc(alku),
                                         dt_util.as_utc(nyt + timedelta(hours=1)), {eid}, "hour", None, {tyyppi})
    offset = int(nyt.utcoffset().total_seconds()) if nyt.utcoffset() else 0
    tulos = koosta((d or {}).get(eid, []), laji, kerroin_kwh, offset)
    try:
        tunnin_alku = nyt.replace(minute=0, second=0, microsecond=0)
        d5 = await rec.async_add_executor_job(statistics_during_period, hass, dt_util.as_utc(tunnin_alku),
                                              dt_util.as_utc(nyt + timedelta(minutes=5)), {eid}, "5minute", None, {tyyppi})
        tulos = lisaa_kesken(tulos, (d5 or {}).get(eid, []), laji, kerroin_kwh, nyt.hour)
    except Exception:  # noqa: BLE001  5 min tilasto on lisä; tunnit näkyvät ilman sitä
        pass
    tulos = rajaa_jalkeen(tulos, jalkeen_tunti(jalkeen, alku.timestamp(), offset))
    return {**tulos, "laji": laji}
