"""🔁 ZIGBEE-LAITTEET, JOTKA EIVÄT OLE VIELÄ PALANNEET RADION VAIHDON JÄLKEEN. [Niko 16.12.2026, Home 1:n kautta:
radiovaihdon jälkeen kaksi kattovalaisinta ja paristokytkin jäivät «Ei saatavissa» -tilaan; kytkin palasi pariston irrotuksella]

  `zigbee_palaamattomat {alkaen?}`   ZHA:n laitteet, jotka eivät ole saatavilla tai joita ei ole kuultu `alkaen`
                                     (siirron valmistuminen, unix-s) jälkeen. Laji (valo / verkkovirta / paristo)
                                     sovelluksen ohjetta varten.
  `zigbee_maarita_uudelleen {ieee}`  ZHA:n oma uudelleenhaastattelu ja -määritys (sama kuin HA:n «Reconfigure»,
                                     websocket `zha/devices/reconfigure` → `gateway.async_reinterview_device`).
                                     Palauttaa, vastasiko laite.

Valinta ja luokittelu ovat puhtaita funktioita (`palaamattomat`, `laji`), testattavissa ilman Home Assistantia.
🔴 Koordinaattoria ei listata. 🔴 Uudelleenmääritys ei poista eikä nollaa laitetta, eikä vie sitä verkosta.
"""
from __future__ import annotations

import asyncio
import re

MAARITYS_AIKA_S = 90
_IEEE = re.compile(r"^[0-9a-fA-F]{2}(:[0-9a-fA-F]{2}){7}$")


def kelpo_ieee(x):
    s = str(x or "").strip()
    return s.lower() if _IEEE.match(s) else None


def laji(verkkovirta, valo):
    """valo | verkkovirta | paristo | tuntematon. Valo ensin: ohje («seinäkatkaisijasta») on sille oikein."""
    if valo:
        return "valo"
    if verkkovirta is True:
        return "verkkovirta"
    if verkkovirta is False:
        return "paristo"
    return "tuntematon"


def palaamattomat(laitteet, alkaen=None):
    """`laitteet` = [{ieee, nimi, saatavilla, viimeksi_s, verkkovirta, valo, koordinaattori, id?, huone?}].
    Mukaan: ei saatavilla, TAI viimeksi kuultu ennen `alkaen`. Ei koordinaattoria. Pisimpään hiljaa olleet ensin."""
    ulos = []
    for l in laitteet:
        if l.get("koordinaattori"):
            continue
        viimeksi = l.get("viimeksi_s")
        ei_saatavilla = l.get("saatavilla") is False
        ennen = alkaen is not None and (viimeksi is None or float(viimeksi) < float(alkaen))
        if not (ei_saatavilla or ennen):
            continue
        ulos.append({
            "ieee": l["ieee"], "id": l.get("id"), "nimi": str(l.get("nimi") or l["ieee"])[:80], "huone": l.get("huone"),
            "laji": laji(l.get("verkkovirta"), l.get("valo")),
            "saatavilla": l.get("saatavilla"), "viimeksi": viimeksi,
            # Laiteapurin laitekohtainen nollausohje («Liitä uudelleen»).
            "valmistaja": l.get("valmistaja"), "malli": l.get("malli"),
        })
    ulos.sort(key=lambda r: (r["viimeksi"] is not None, r["viimeksi"] or 0))
    return ulos


# ── Home Assistantin osat ────────────────────────────────────────────────────

def _aika_s(x):
    if x is None:
        return None
    try:
        return float(x.timestamp()) if hasattr(x, "timestamp") else float(x)
    except Exception:  # noqa: BLE001  ei aikaa = ei tiedossa
        return None


def _verkkovirta(z):
    v = getattr(z, "is_mains_powered", None)
    if isinstance(v, bool):
        return v
    lahde = str(getattr(getattr(z, "power_source", None), "name", getattr(z, "power_source", "")) or "").lower()
    if "mains" in lahde:
        return True
    if "battery" in lahde:
        return False
    return None


def keraa(hass, gw):
    """ZHA:n laitteet syötteiksi: nimi ja huone laiterekisteristä, valo entiteettirekisteristä."""
    from homeassistant.helpers import area_registry, device_registry, entity_registry

    from .laiterekisteri import laite_tunnisteella

    dr = device_registry.async_get(hass)
    er = entity_registry.async_get(hass)
    alueet = {a.id: a.name for a in area_registry.async_get(hass).async_list_areas()}
    valot = {e.device_id for e in er.entities.values() if e.domain == "light" and e.device_id}
    laitteet = []
    for z in list((getattr(gw, "devices", None) or {}).values()):
        ieee = str(getattr(z, "ieee", "") or "")
        if not ieee:
            continue
        laite = laite_tunnisteella(dr, "zha", ieee)
        laitteet.append({
            "ieee": ieee.lower(),
            "id": laite.id if laite is not None else None,
            "nimi": (laite.name_by_user or laite.name) if laite is not None else getattr(z, "name", None),
            "huone": alueet.get(laite.area_id) if laite is not None else None,
            "saatavilla": bool(getattr(z, "available", True)),
            "viimeksi_s": _aika_s(getattr(z, "last_seen", None)),
            "verkkovirta": _verkkovirta(z),
            "valo": laite is not None and laite.id in valot,
            "koordinaattori": bool(getattr(z, "is_coordinator", False)),
            "valmistaja": str(getattr(z, "manufacturer", None) or "")[:60] or None,
            "malli": str(getattr(z, "model", None) or "")[:60] or None,
        })
    return laitteet


async def maarita_uudelleen(gw, ieee):
    """ZHA:n uudelleenhaastattelu ja -määritys. Palauttaa {onnistui, saatavilla, syy?}. Nukkuva paristolaite ei vastaa:
    syy `ei_vastannut` (sovellus neuvoo painamaan laitteen nappia ja yrittämään heti uudelleen)."""
    from zigpy.types import EUI64

    eui = EUI64.convert(ieee)
    z = gw.get_device(eui) if hasattr(gw, "get_device") else (getattr(gw, "devices", {}) or {}).get(eui)
    if z is None:
        return {"onnistui": False, "syy": "laitetta_ei_loydy"}
    try:
        if hasattr(gw, "async_reinterview_device"):
            await asyncio.wait_for(gw.async_reinterview_device(eui), MAARITYS_AIKA_S)
        else:
            await asyncio.wait_for(z.async_configure(), MAARITYS_AIKA_S)
    except asyncio.TimeoutError:
        return {"onnistui": False, "saatavilla": bool(getattr(z, "available", False)), "syy": "ei_vastannut"}
    except Exception as e:  # noqa: BLE001  syy käyttäjälle, ei nielaista
        return {"onnistui": False, "saatavilla": bool(getattr(z, "available", False)), "syy": "ei_vastannut",
                "viesti": str(e)[:160]}
    saatavilla = bool(getattr(z, "available", False))
    return {"onnistui": saatavilla, "saatavilla": saatavilla, **({} if saatavilla else {"syy": "ei_vastannut"})}
