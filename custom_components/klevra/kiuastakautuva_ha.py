"""🧖 Kiukaan kulutus takautuvasti, Home Assistant -kerros (Niko 16.12.2026). Laskenta: kiuastakautuva.py.

Lukee löylyhuoneen lämpöhistorian recorderista (raaka ~10 vrk, sitä vanhempi tuntitilastoista), laskee tunnit ja tuo ne
kiukaan energia-anturin pitkäaikaisiin tilastoihin ajalle ennen anturin omaa ensimmäistä tilastotuntia. Tulos ja raja
tallennetaan `.storage/klevra.kiuas_takautuva`-varastoon: uusintaajo käyttää samaa rajaa ja pitää jo lasketut tunnit,
joten se kirjoittaa samat rivit päälle. Ajetaan kerran automaattisesti kiukaan lisäyksen jälkeen ja sovelluksen napista.
"""
from datetime import timedelta
import logging
import time

from homeassistant.helpers.storage import Store

from . import kiuastakautuva as T
from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)
AUTOMAATTI_VIIVE_S = 120          # anturin ensimmäinen tila ehtii recorderiin ennen rajan hakua


class TakautuvaVirhe(Exception):
    """Syy sovellukselle (hallinta kääntää Hylatyksi)."""


def _varasto(hass):
    v = hass.data.get("klevra_kiuas_takautuva_varasto")
    if v is None:
        v = hass.data["klevra_kiuas_takautuva_varasto"] = Store(hass, 1, "klevra.kiuas_takautuva")
    return v


async def tulokset(hass):
    d = await _varasto(hass).async_load()
    return d if isinstance(d, dict) else {}


async def tulos(hass, eid):
    t = (await tulokset(hass)).get(eid) or {}
    return t.get("yhteenveto")


async def unohda(hass, eid):
    """Kiuas poistettu: tallennettu tulos pois (uusi lisäys laskee alusta)."""
    d = await tulokset(hass)
    if d.pop(eid, None) is not None:
        await _varasto(hass).async_save(d)


def energia_anturi(hass, eid):
    from homeassistant.helpers import entity_registry

    return entity_registry.async_get(hass).async_get_entity_id("sensor", DOMAIN, f"klevra_kiuas_energia_{eid}_kiuas")


def _aika(x):
    return x.timestamp() if hasattr(x, "timestamp") else float(x or 0)


async def aja(hass, eid, tieto, alkaen=None):
    """Laske ja tuo. `tieto` = kiukaan asetukset ({nimi, teho_w, asetukset}). Palauttaa yhteenvedon."""
    try:
        from homeassistant.components.recorder import get_instance, history
        from homeassistant.components.recorder.statistics import async_import_statistics, statistics_during_period
        from homeassistant.util import dt as dt_util
    except ImportError:
        raise TakautuvaVirhe("historia_ei_kaytossa") from None
    sid = energia_anturi(hass, eid)
    if sid is None:
        raise TakautuvaVirhe("kiuas_anturia_ei_viela")
    rec = get_instance(hass)
    nyt = time.time()
    kaikki = await tulokset(hass)
    vanha = kaikki.get(eid) or {}
    sama = vanha.get("teho_w") == tieto.get("teho_w") and vanha.get("asetukset") == tieto.get("asetukset")
    pisin = dt_util.utc_from_timestamp(nyt - T.TAKAUTUVA_MAX_PV * 86400)

    async def tunnit(tunnus, tyypit):
        d = await rec.async_add_executor_job(statistics_during_period, hass, pisin, None, {tunnus}, "hour", None, tyypit)
        return (d or {}).get(tunnus, [])

    # Raja: anturin oma ensimmäinen tilastotunti (tallessa uusintaajoja varten); ei vielä yhtään → kuluva tunti.
    raja = vanha.get("raja")
    if raja is None:
        omat = await tunnit(sid, {"sum"})
        raja = T.tunnin_alku(min((_aika(r.get("start")) for r in omat), default=nyt))
    # Alku: «julkaisusta» = lämpöanturin ensimmäinen tilastotunti (tai pyydetty), enintään TAKAUTUVA_MAX_PV.
    lampo_tunnit = await tunnit(eid, {"mean", "min", "max"})
    if alkaen is not None:
        alku = float(alkaen)
    else:
        alku = min((_aika(r.get("start")) for r in lampo_tunnit), default=raja - 10 * 86400)
    alku = T.tunnin_alku(max(alku, nyt - T.TAKAUTUVA_MAX_PV * 86400))
    if alku >= raja:
        raise TakautuvaVirhe("ei_historiaa")
    raaka_haku = max(alku, raja - 11 * 86400)
    d = await rec.async_add_executor_job(history.state_changes_during_period, hass, dt_util.utc_from_timestamp(raaka_haku),
                                         dt_util.utc_from_timestamp(raja), eid, True, False, None, True)
    raaka = [(max(raaka_haku, st.last_changed.timestamp()), st.state) for st in (d or {}).get(eid, [])]
    tilasto = [(_aika(r.get("start")), r.get("min"), r.get("max"), r.get("mean")) for r in lampo_tunnit]
    uusi = await hass.async_add_executor_job(T.laske, raaka, tilasto, tieto["teho_w"], tieto.get("asetukset"), alku, raja)
    if sama and vanha.get("tunnit") is not None:
        va, vr = vanha.get("alku", raja), vanha.get("raja", raja)
        tunnit_kwh = T.yhdista(vanha.get("tunnit"), uusi["tunnit"], va, vr)
        vuorot = T.yhdista_vuorot(vanha.get("vuorot"), uusi["vuorot"], va, vr)
        alku = min(alku, va)
        lahde = "tunti" if "tunti" in (vanha.get("lahde"), uusi["lahde"]) else "raaka"
    else:
        tunnit_kwh, vuorot, lahde = uusi["tunnit"], uusi["vuorot"], uusi["lahde"]
    rivit = T.tilastorivit(tunnit_kwh, alku, raja)
    metadata = {"has_mean": False, "has_sum": True, "name": None, "source": "recorder", "statistic_id": sid,
                "unit_of_measurement": "kWh", "unit_class": "energy"}
    try:
        from homeassistant.components.recorder.models import StatisticMeanType

        metadata["mean_type"] = StatisticMeanType.NONE
    except ImportError:
        pass
    if rivit:
        async_import_statistics(hass, metadata, [{"start": dt_util.utc_from_timestamp(r["start"]), "state": r["state"],
                                                  "sum": r["sum"]} for r in rivit])
    yv = {**T.yhteenveto(tunnit_kwh, vuorot, alku, raja, lahde), "laskettu": nyt}
    kaikki = await tulokset(hass)
    kaikki[eid] = {"raja": raja, "alku": alku, "teho_w": tieto.get("teho_w"), "asetukset": tieto.get("asetukset"),
                   "tunnit": {str(k): round(v, 4) for k, v in tunnit_kwh.items()}, "vuorot": vuorot, "lahde": lahde,
                   "yhteenveto": yv}
    await _varasto(hass).async_save(kaikki)
    _LOGGER.info("Kiuas %s: takautuvasti %s saunavuoroa, %.2f kWh (%s tuntia ennen %s)", eid, yv["saunavuoroja"],
                 yv["kwh"], len(rivit), dt_util.utc_from_timestamp(raja).isoformat())
    return yv


async def automaattisesti(hass, eid, tieto):
    """Kerran kiukaan lisäyksen (tai tehon muutoksen) jälkeen: ei tulosta samoilla asetuksilla → laske. Virhe lokiin."""
    v = (await tulokset(hass)).get(eid)
    if v and v.get("teho_w") == tieto.get("teho_w") and v.get("asetukset") == tieto.get("asetukset"):
        return
    try:
        await aja(hass, eid, tieto)
    except TakautuvaVirhe as v:
        _LOGGER.info("Kiuas %s: takautuva laskenta ohitettiin (%s)", eid, v)
    except Exception:  # noqa: BLE001
        _LOGGER.exception("Kiuas %s: takautuva laskenta epäonnistui", eid)


AUTOMAATTI_VIIVE = timedelta(seconds=AUTOMAATTI_VIIVE_S)
