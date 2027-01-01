"""🔌 OHJATTU KOE «TUNNISTA VAIHE»: Home Assistant -osa. Rajat ja kulku ovat `vaihekoe.py`:ssä (puhdas, testattu).

Tämä tiedosto antaa kokeelle kellon, laitteen ohjauksen (`homeassistant.turn_on` / `turn_off`), mittarin lukemat muistista ja levyn, jolle
laitteen alkutila kirjataan ennen ensimmäistä kytkentää. `palauta_kesken` ajetaan käynnistyksessä: jos koe jäi kesken (Home Assistant tai
lisäosa käynnistyi uudelleen), laite palautetaan kirjattuun alkutilaan. Jos laite ei vastaa, yritetään uudelleen taustalla, kunnes merkintä
vanhenee (`vaihekoe.MERKINTA_MAX_S`); sen jälkeen laitteeseen ei kosketa ja käyttäjä saa «Klevra Home» -ilmoituksen. Kaikki tämä tapahtuu kotona:
palvelinta ei tarvita laitteen palauttamiseen.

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
JULKISET = ("koe_id", "entiteetti", "tila", "kerta", "kertoja", "kesto_s", "portaat", "tulos", "palautettu", "palautus", "syy", "alkoi")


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


def on_ryhma(s) -> bool:
    """Onko tunnisteen takana monta laitetta (valoryhmä, kytkinryhmä, Hue-huone)? Ryhmälle koetta ei tehdä."""
    a = getattr(s, "attributes", None) or {}
    return isinstance(a.get("entity_id"), (list, tuple)) or a.get("is_hue_group") is True or a.get("is_deconz_group") is True or a.get("is_group") is True


async def _ilmoita(hass, eid: str, haluttu: str) -> None:
    """Palautus ei onnistunut ajoissa: kerrotaan käyttäjälle Home Assistantin ilmoituksella. Toimii ilman palvelinta."""
    s = hass.states.get(eid)
    nimi = str((s.attributes.get("friendly_name") if s is not None else None) or eid)
    teksti = (f"Vaiheen tunnistuksen koe ei saanut laitetta «{nimi}» takaisin alkutilaansa ({'päällä' if haluttu == 'on' else 'pois päältä'}), "
              "koska laite ei vastannut. Klevra ei enää kytke sitä itse. Tarkista laitteen tila.")
    try:
        await hass.services.async_call("persistent_notification", "create", {"title": "Klevra Home", "message": teksti, "notification_id": "klevra_vaihekoe_palautus"})
    except Exception:  # noqa: BLE001
        _LOGGER.warning("Klevra: vaiheen tunnistuksen kokeen palautus ei onnistunut, eikä ilmoitusta saatu näkyviin")


async def palauta(hass, merkinta: dict, tila: dict | None = None, nuku=asyncio.sleep) -> str:
    """Yrittää palauttaa laitteen levyn merkinnän mukaan, kunnes onnistuu tai merkintä vanhenee. Päivittää kokeen tilan (`palautettu`, `palautus`)."""
    eid, varasto = str(merkinta.get("entiteetti") or ""), _varasto(hass)

    def lue_tila():
        s = hass.states.get(eid)
        return s.state if s is not None else None

    # 🔴 Palautuksen aikana ei aloiteta uutta koetta: levyllä on yksi merkintä, eikä uusi koe saa kirjoittaa sen yli.
    hass.data.setdefault(AVAIN, {})["palautus"] = True
    try:
        tulos = await vaihekoe.yrita_palautusta(merkinta, lue_tila=lue_tila, aseta=lambda p: _aseta(hass, eid, p), nuku=nuku, kello=time.monotonic, seinakello=time.time,
                                                poista=varasto.async_remove, ilmoita=lambda haluttu: _ilmoita(hass, eid, haluttu))
    finally:
        hass.data[AVAIN]["palautus"] = False
    if tila is not None:
        tila.update({"palautettu": tulos == "palautettu", "palautus": "tehty" if tulos == "palautettu" else "ei_onnistunut"})
    if tulos == "palautettu":
        _LOGGER.info("Klevra: kesken jäänyt vaiheen tunnistuksen koe palautettiin alkutilaan")
    return tulos


def tarkista(hass, tiedot: dict) -> tuple:
    """Kelpaako pyyntö: → (virhe | None, lisätiedot). 🔴 Salliva lista ja kieltolista tarkistetaan täällä itse; lisäosa ei luota pelkkään palvelimeen.
    Kytkin kelpaa vain, kun pyynnössä on käyttäjän merkintä `merkitty_turvalliseksi`; ryhmä ei koskaan."""
    eid = str(tiedot.get("entiteetti") or "").strip()
    s = hass.states.get(eid) if eid and len(eid) <= 255 else None
    if s is None:
        return "laitetta_ei_loydy", {}
    syy = vaihekoe.esto(eid, str(s.attributes.get("friendly_name") or ""), str(s.attributes.get("device_class") or ""),
                        merkitty=tiedot.get("merkitty_turvalliseksi") is True, ryhma=on_ryhma(s))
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
    if (hass.data.get(AVAIN) or {}).get("palautus"):
        return "koe_kaynnissa", {"palautus": True}
    return None, {"suure": suure, "kerroin": kerroin, "vaiheet": vaiheet}


async def aloita(hass, tiedot: dict, lisa: dict) -> dict:
    eid, varasto = str(tiedot.get("entiteetti")), _varasto(hass)
    watteina = lisa["kerroin"] * (vaihekoe.V.SAHKO_V if lisa["suure"] == "virta" else 1.0)
    tila = {"koe_id": tiedot.get("koe_id"), "entiteetti": eid, "tila": "kaynnissa", "kerta": 0, "kertoja": vaihekoe.KERTOJA, "kesto_s": vaihekoe.KESTO_S,
            "portaat": [], "tulos": None, "palautettu": None, "palautus": None, "syy": None, "alkoi": time.time()}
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
        # Palautus ei onnistunut kokeen lopussa (laite ei vastannut): merkintä on levyllä, ja yritystä jatketaan taustalla.
        try:
            d = await varasto.async_load()
            if isinstance(d, dict) and d.get("entiteetti") == eid and tila.get("palautettu") is not True:
                tila.update({"palautettu": False, "palautus": "yritetaan"})
                await palauta(hass, d, tila)
        except Exception as e:  # noqa: BLE001
            _LOGGER.warning("Klevra: vaiheen tunnistuksen kokeen palautus keskeytyi (%s)", type(e).__name__)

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


async def palauta_kesken(hass, odota: bool = False) -> bool:
    """Käynnistyksessä: jos edellinen koe jäi kesken, laite palautetaan kirjattuun alkutilaan. Palautus ajetaan taustalla ja yrittää uudelleen,
    kunnes laite vastaa tai merkintä vanhenee. Palauttaa True, jos merkintä löytyi ja palautus aloitettiin (`odota` = testi odottaa loppuun)."""
    varasto = _varasto(hass)
    d = await varasto.async_load()
    if not isinstance(d, dict) or not d.get("entiteetti"):
        return False
    eid = str(d["entiteetti"])
    if vaihekoe.esto(eid, merkitty=True) is not None:   # levyn sisältöön ei luoteta sokeasti: vain koekelpoinen laite
        await varasto.async_remove()
        return False
    if odota:
        return await palauta(hass, d, nuku=odota if callable(odota) else asyncio.sleep) == "palautettu"
    hass.async_create_task(palauta(hass, d))
    return True
