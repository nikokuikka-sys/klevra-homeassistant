"""🔌 OHJATTU KOE «TUNNISTA VAIHE»: Home Assistant -osa. Rajat ja kulku ovat `vaihekoe.py`:ssä (puhdas, testattu).

Tämä tiedosto antaa kokeelle kellon, laitteen ohjauksen (`homeassistant.turn_on` / `turn_off`), mittarin lukemat muistista ja levyn, jolle
laitteen alkutila kirjataan ennen ensimmäistä kytkentää. `palauta_kesken` ajetaan käynnistyksessä: jos koe jäi kesken (Home Assistant tai
lisäosa käynnistyi uudelleen), laite palautetaan kirjattuun alkutilaan.

Koe ajetaan taustalla: `aloita` palaa heti, `tila` kertoo etenemisen ja `keskeyta` lopettaa seuraavalla sekunnilla."""
from __future__ import annotations

import asyncio
import logging
import time

from . import vaihekoe
from .vaiheanalyysi_ha import vaihesuure

_LOGGER = logging.getLogger(__name__)
AVAIN = "klevra_vaihekoe"
VARASTO = "klevra.vaihekoe"
JULKISET = ("koe_id", "entiteetti", "tila", "kerta", "kertoja", "kesto_s", "portaat", "tulos", "palautettu", "syy", "alkoi")


def _varasto(hass):
    from homeassistant.helpers.storage import Store

    return Store(hass, 1, VARASTO)


async def _aseta(hass, eid: str, paalla: bool) -> None:
    await hass.services.async_call("homeassistant", "turn_on" if paalla else "turn_off", {"entity_id": eid}, blocking=True)


def julkinen(t: dict | None) -> dict | None:
    return {k: t.get(k) for k in JULKISET} if t else None


def kaynnissa(hass) -> dict | None:
    t = (hass.data.get(AVAIN) or {}).get("nykyinen")
    return t if t and t.get("tila") not in vaihekoe.LOPULLISET else None


def tarkista(hass, tiedot: dict) -> tuple:
    """Kelpaako pyyntö: → (virhe | None, lisätiedot). Sama kieltolista kuin palvelimella; lisäosa ei luota pelkkään palvelimeen."""
    eid = str(tiedot.get("entiteetti") or "").strip()
    s = hass.states.get(eid) if eid and len(eid) <= 255 else None
    if s is None:
        return "laitetta_ei_loydy", {}
    syy = vaihekoe.esto(eid, str(s.attributes.get("friendly_name") or ""), str(s.attributes.get("device_class") or ""))
    if syy:
        return "laite_kielletty", {"esto": syy}
    if s.state not in ("on", "off"):
        return "laite_ei_vastannut", {}
    if s.state == "on" and tiedot.get("paalla_vahvistettu") is not True:
        return "laite_paalla", {}
    vaiheet = [str(x or "") for x in (tiedot.get("vaiheet") or [])]
    tilat = [hass.states.get(x) for x in vaiheet] if len(vaiheet) == 3 and len(set(vaiheet)) == 3 and all(x.startswith("sensor.") for x in vaiheet) else []
    if len(tilat) != 3 or any(x is None for x in tilat):
        return "vaiheet_ei_kelpaa", {}
    suure, kerroin = vaihesuure([x.attributes.get("unit_of_measurement") for x in tilat])
    if suure is None:
        return "vaiheet_ei_kelpaa", {}
    if kaynnissa(hass):
        return "koe_kaynnissa", {"koe_id": kaynnissa(hass).get("koe_id")}
    return None, {"suure": suure, "kerroin": kerroin, "vaiheet": vaiheet}


async def aloita(hass, tiedot: dict, lisa: dict) -> dict:
    eid, varasto = str(tiedot.get("entiteetti")), _varasto(hass)
    watteina = lisa["kerroin"] * (vaihekoe.V.SAHKO_V if lisa["suure"] == "virta" else 1.0)
    tila = {"koe_id": tiedot.get("koe_id"), "entiteetti": eid, "tila": "kaynnissa", "kerta": 0, "kertoja": vaihekoe.KERTOJA, "kesto_s": vaihekoe.KESTO_S,
            "portaat": [], "tulos": None, "palautettu": None, "syy": None, "alkoi": time.time()}
    hass.data.setdefault(AVAIN, {})["nykyinen"] = tila

    def lue_tila():
        s = hass.states.get(eid)
        return s.state if s is not None else None

    def lue_vaiheet():
        ulos = []
        for v in lisa["vaiheet"]:
            s = hass.states.get(v)
            try:
                ulos.append(float(s.state) * watteina)
            except (AttributeError, TypeError, ValueError):
                return None
        return ulos

    async def kirjaa(paalla):
        await varasto.async_save({"entiteetti": eid, "paalla": bool(paalla), "aika": time.time()})

    async def poista():
        await varasto.async_remove()

    async def aja():
        try:
            await vaihekoe.aja(tila, lue_tila=lue_tila, aseta=lambda p: _aseta(hass, eid, p), lue_vaiheet=lue_vaiheet, nuku=asyncio.sleep, kello=time.monotonic,
                               kirjaa_alkutila=kirjaa, poista_alkutila=poista, suure=lisa["suure"],
                               akku=tiedot.get("akku") if tiedot.get("akku") in ("sym", "L1", "L2", "L3", "tuntematon") else None, tuotanto=tiedot.get("tuotanto") is True)
        except Exception as e:  # noqa: BLE001
            _LOGGER.warning("Klevra: vaiheen tunnistuksen koe keskeytyi (%s)", type(e).__name__)
            tila.update({"tila": "epaonnistui", "syy": tila.get("syy") or "virhe"})

    hass.async_create_task(aja())
    return julkinen(tila)


def tila(hass, koe_id) -> dict | None:
    t = (hass.data.get(AVAIN) or {}).get("nykyinen")
    return julkinen(t) if t and (koe_id is None or t.get("koe_id") == koe_id) else None


def keskeyta(hass, koe_id) -> dict | None:
    t = (hass.data.get(AVAIN) or {}).get("nykyinen")
    if not t or (koe_id is not None and t.get("koe_id") != koe_id):
        return None
    if t.get("tila") not in vaihekoe.LOPULLISET:
        t["keskeyta"] = True
    return julkinen(t)


async def palauta_kesken(hass) -> bool:
    """Käynnistyksessä: jos edellinen koe jäi kesken, laite palautetaan kirjattuun alkutilaan. Palauttaa True, jos jotain palautettiin."""
    varasto = _varasto(hass)
    d = await varasto.async_load()
    if not isinstance(d, dict) or not d.get("entiteetti"):
        return False
    eid, paalla = str(d["entiteetti"]), d.get("paalla") is True
    if vaihekoe.esto(eid) is not None:       # levyn sisältöön ei luoteta sokeasti: vain koekelpoinen laite
        await varasto.async_remove()
        return False
    s = hass.states.get(eid)
    if s is None or s.state not in ("on", "off"):
        return False                         # laite ei ole vielä valmis: merkintä säilyy ja yritetään seuraavassa käynnistyksessä
    if (s.state == "on") != paalla:
        await _aseta(hass, eid, paalla)
    await varasto.async_remove()
    _LOGGER.info("Klevra: kesken jäänyt vaiheen tunnistuksen koe palautettiin alkutilaan")
    return True
