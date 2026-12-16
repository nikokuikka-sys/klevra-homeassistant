"""⚡ Laitteen päivän kulutus tunneittain (1.58.0, HALLINTA_VERSIO 36).

Klevra Homen lattialämmityksen laitenäkymä (Niko 16.12.2026): «päivän kulutus tunneittain, jos laitteella on
energiamittaus». Lähde on Home Assistantin pitkäaikaiset tilastot (recorder, tunnin jakso):
  · energia-anturi (kWh/Wh, state_class total/total_increasing) → tunnin `change`
  · teho-anturi (W/kW) → tunnin `mean` × 1 h
Tämä tiedosto vain koostaa rivit; Home Assistantin kutsu on `hae`-funktiossa. Ei hintoja: hinnat tulevat Aulasta.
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


async def hae(hass, eid):
    """Tämän päivän tunnit Home Assistantin tilastoista. Ei recorderia → tyhjä lista (ei virhettä näkymälle)."""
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
    return {**koosta((d or {}).get(eid, []), laji, kerroin_kwh, offset), "laji": laji}
