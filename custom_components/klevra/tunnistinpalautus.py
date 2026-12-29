"""🚶 Jumiin jääneen liiketunnistimen palautus (Niko hyväksyi mallikuvat 28.12.2026; suunnitelma klevra-home docs/suunnitelmat/TUNNISTIMEN-PALAUTUS-2812.md).

  · `tila`       vain luku: tunnistimen tila, milloin laitteesta kuultiin, signaali, paristo ja saako sitä yrittää palauttaa.
  · `kysy`       pyytää laitteelta tilan uudelleen (homeassistant.update_entity). Nukkuva laite vastaa vain hereillä, ja yksi yritys voi kestää yli
                 minuutin, joten kysely jää taustalle ja vastaus näkyy `tila`-luvussa.
  · `kaynnista`  käynnistää laitteen uudelleen, vain vahvistuksella.

🔴 Home Assistant kuittaa kyselyn, vaikka laite ei vastannut. Vastaus todetaan vain siitä, että ZHA:n `last_seen` siirtyy (`kuultu`). Muilla
   integraatioilla `kuultu` on None: silloin ei väitetä, että laite vastasi tai jätti vastaamatta.
🔴 Ei mitään laitteelle, jossa on lukko, hälytin, sireeni tai palo-, häkä-, kaasu- tai vuotoanturi, eikä kodin hälytyksen tunnistimelle.
   Jos laitteen osan luokkaa ei saada luettua, toimintoa ei tarjota.
🔴 `device_class: restart` ei riitä: ZHA nollaa samalla luokalla jäätymissuojan ja läsnäolon, ja deCONZ käynnistää koko sillan. Sallitut integraatiot
   luetellaan (KAYNNISTYS), ja mukana on vain Shelly. Laite, jossa on suojattu laite (suojatut.py), ei käynnisty: rele voi katkaista virran.
🔴 Tehdasnollausta ei ole täällä eikä tule.
"""
from __future__ import annotations

import logging

from . import suojatut

_LOGGER = logging.getLogger(__name__)

LIIKELUOKAT = {"motion", "occupancy", "presence", "moving"}
TURVALAJIT = {"lock", "alarm_control_panel", "siren", "valve"}
TURVALUOKAT = {"smoke", "carbon_monoxide", "gas", "moisture", "safety"}
KAYNNISTYS = {"shelly": "-reboot"}            # integraatio → käynnistyspainikkeen yksilöllisen tunnuksen loppu
VIRTALAJIT = ("light", "switch", "cover", "fan", "climate")
POISSA = (None, "unavailable", "unknown")
KESKEN = "klevra_tunnistin_kysely"


class PalautusVirhe(Exception):
    """Syykoodi palvelimelle."""


def _luokka(rivi, tila):
    return rivi.device_class or rivi.original_device_class or (tila.attributes.get("device_class") if tila is not None else None)


def osat(hass, eid):
    """(tunnistimen rekisteririvi, saman fyysisen laitteen rivit). Tyhjä lista = laitetta ei tiedetä."""
    from homeassistant.helpers import device_registry as dr, entity_registry as er

    r, d = er.async_get(hass), dr.async_get(hass)
    rivi = r.async_get(eid)
    if rivi is None or not rivi.device_id or d.async_get(rivi.device_id) is None:
        return rivi, []
    rivit = {x.entity_id: x for x in er.async_entries_for_device(r, rivi.device_id, include_disabled_entities=True)}
    # Shellyn kanavat ovat omia laitteitaan, mutta merkintä on aina yksi fyysinen laite: rele ja painike löytyvät merkinnästä.
    if rivi.platform in KAYNNISTYS and rivi.config_entry_id:
        rivit.update({x.entity_id: x for x in er.async_entries_for_config_entry(r, rivi.config_entry_id)})
    return rivi, list(rivit.values())


def esto(hass, eid, rivi, rivit):
    """Miksi tunnistinta ei saa yrittää palauttaa, tai None."""
    if not eid.startswith("binary_sensor.") or rivi is None or not rivit:
        return "ei_tiedossa"
    if _luokka(rivi, hass.states.get(eid)) not in LIIKELUOKAT:
        return "ei_tunnistin"
    for x in rivit:
        luokka = _luokka(x, hass.states.get(x.entity_id))
        if x.domain in TURVALAJIT or luokka in TURVALUOKAT:
            return "turvalaite"
        if x.domain == "binary_sensor" and luokka is None and x.entity_category is None:
            return "ei_tiedossa"
    halytin = hass.data.get("klevra_halytin")
    if halytin is not None:
        saannot = getattr(halytin, "h", None)
        if saannot is None:
            return "ei_tiedossa"
        omat = {x.entity_id for x in rivit}
        if any(a.get("entity") in omat for a in saannot.anturit):
            return "halytin"
    return None


def kaynnistin(hass, rivi, rivit):
    """Laitteen oma käynnistyspainike, tai None = ei tarjota."""
    loppu = KAYNNISTYS.get(rivi.platform)
    o = suojatut.olio(hass)
    if loppu is None or o is None or any(o.estetty(x.entity_id, "turn_off") for x in rivit):
        return None
    for x in rivit:
        s = hass.states.get(x.entity_id)
        if x.domain == "button" and x.platform == rivi.platform and str(x.unique_id).endswith(loppu) and _luokka(x, s) == "restart" \
                and not x.disabled_by and s is not None and s.state != "unavailable":
            return x.entity_id
    return None


def _zha(hass, portti, rivi):
    """ZHA:n laite rekisterin tunnisteesta, tai None."""
    from homeassistant.helpers import device_registry as dr

    laite = dr.async_get(hass).async_get(rivi.device_id) if portti is not None and rivi.platform == "zha" else None
    ieee = next((str(t[1]) for t in getattr(laite, "identifiers", ()) if t[0] == "zha"), None)
    if ieee is None:
        return None
    return next((z for k, z in (getattr(portti, "devices", None) or {}).items() if str(k) == ieee), None)


def tila(hass, eid, portti=None, leima=lambda _x: None, luku=lambda _x, _a, _y: None):
    """Vain luku."""
    rivi, rivit = osat(hass, eid)
    este = esto(hass, eid, rivi, rivit)
    s = hass.states.get(eid)
    z = _zha(hass, portti, rivi) if rivi is not None else None
    paristo = None
    for x in rivit:
        p = hass.states.get(x.entity_id)
        if x.domain == "sensor" and p is not None and p.state not in POISSA and _luokka(x, p) == "battery":
            paristo = luku(p.state, 0, 100)
    kaynnistyy = este is None and kaynnistin(hass, rivi, rivit) is not None
    muut = []
    if kaynnistyy:
        for x in rivit:
            p = hass.states.get(x.entity_id)
            if x.domain in VIRTALAJIT and not x.entity_category and p is not None:
                muut.append(str(p.attributes.get("friendly_name") or x.entity_id)[:80])
    return {
        "tila": s.state if s is not None else None,
        "muuttunut": s.last_changed.isoformat() if s is not None else None,
        "kuultu": leima(getattr(z, "last_seen", None)) if z is not None else None,
        "lqi": luku(getattr(z, "lqi", None), 0, 255) if z is not None else None,
        "paristo": paristo,
        "esto": este,
        "kaynnistyy": kaynnistyy,
        "muut": sorted(muut)[:5],
    }


def kysy(hass, eid):
    """Pyytää tilan taustalla. Sama tunnistin vain kerran kerrallaan."""
    rivi, rivit = osat(hass, eid)
    este = esto(hass, eid, rivi, rivit)
    if este:
        raise PalautusVirhe("tunnistin_" + este)
    kesken = hass.data.setdefault(KESKEN, set())
    if eid in kesken:
        return False

    async def aja():
        try:
            await hass.services.async_call("homeassistant", "update_entity", {"entity_id": [eid]}, blocking=True)
        except Exception as e:  # noqa: BLE001  laite ei vastannut: sen kertoo `kuultu`, ei tämä
            _LOGGER.debug("Klevra: tunnistimen tilaa ei saatu (%s)", type(e).__name__)
        finally:
            kesken.discard(eid)

    kesken.add(eid)
    hass.async_create_background_task(aja(), "klevra_tunnistimen_kysely")
    return True


async def kaynnista(hass, eid, vahvistus):
    """Laitteen oma uudelleenkäynnistys. Kaikki ehdot tarkistetaan uudelleen juuri ennen painallusta."""
    if vahvistus is not True:
        raise PalautusVirhe("vahvistus_puuttuu")
    rivi, rivit = osat(hass, eid)
    este = esto(hass, eid, rivi, rivit)
    if este:
        raise PalautusVirhe("tunnistin_" + este)
    painike = kaynnistin(hass, rivi, rivit)
    if painike is None:
        raise PalautusVirhe("tunnistin_ei_kaynnisty")
    try:
        await hass.services.async_call("button", "press", {"entity_id": painike}, blocking=True)
    except Exception as e:  # noqa: BLE001  virheen tekstissä voi olla laitteen nimi tai osoite
        raise PalautusVirhe("tunnistin_ei_vastaa") from e
