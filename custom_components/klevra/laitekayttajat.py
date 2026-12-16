"""🔌 MUUT VANHAN RADIOLAITTEEN KÄYTTÄJÄT ENNEN RADION VAIHTOA. [Niko 16.12.2026, Home 1:n kautta: vanhan SLZB-MR2:n
irrotuksen jälkeen OpenThread Border Router ei käynnistynyt, koska se käytti saman laitteen Thread-radiota]

Kun radio vaihdetaan (Zigbee: `zha_vaihda_radio`, Z-Wave: `zwave_vaihda_radio`), vanha laite yleensä irrotetaan. Saman
laitteen muita radioita voi käyttää joku muu: OpenThread Border Router (Thread), Silicon Labs Multiprotocol, Zigbee2MQTT,
ZHA tai Z-Wave JS. Tämä moduuli kertoo ne ENNEN vahvistusta, jotta sovellus voi varoittaa.

Vertailu tehdään LAITTEEN tasolla, ei portin: verkkoradiolla sama osoite (IP tai mDNS-nimi ja sen IP) millä tahansa
portilla, tikulla sama polku. Osoite rajataan, ettei 192.168.1.14 osu osoitteeseen 192.168.1.148.

🔴 VAIN LUKU. Mitään ei muuteta eikä mitään porttia koeta (SLZB palvelee yhtä asiakasta).
"""
from __future__ import annotations

import json
import re

# Sovellukset (Supervisor), jotka voivat käyttää samaa radiolaitetta. Nimi näytetään käyttäjälle sellaisenaan.
SOVELLUKSET = {
    "core_openthread_border_router": "OpenThread Border Router (Thread)",
    "core_silabs_multiprotocol": "Silicon Labs Multiprotocol",
    "45df7312_zigbee2mqtt": "Zigbee2MQTT",
}
VALIMUISTI_S = 300
_POLKU = re.compile(r"^(?:socket|tcp)://([A-Za-z0-9.-]{1,80}):(\d{1,5})$")


def laitteen_tunnisteet(polku, ip=None):
    """Polusta tunnisteet, joilla sama laite tunnistetaan muiden asetuksista: verkkoradion osoite (+ IP), tikun polku."""
    p = str(polku or "").strip()
    m = _POLKU.match(p)
    if m:
        return sorted({x for x in (m.group(1), ip) if x})
    return [p] if p.startswith("/dev/") else []


def osuu(teksti, tunnisteet):
    """Esiintyykö jokin tunniste tekstissä kokonaisena (ei osana pidempää osoitetta tai nimeä)."""
    s = str(teksti or "")
    return any(re.search(r"(?<![\w.-])" + re.escape(t) + r"(?![\w.-])", s) for t in tunnisteet if t)


def kayttajat(tunnisteet, zha_polut=(), zwave_polut=(), sovellukset=None, ohita=()):
    """Puhdas osa: kuka käyttää samaa laitetta. `sovellukset` = {slug: (tila, asetukset)}. `ohita` = vaihdettava itse
    ("zha" tai "zwave_js"), jota ei lueta muuksi käyttäjäksi."""
    ulos = []
    if not tunnisteet:
        return ulos
    if "zha" not in ohita and any(osuu(p, tunnisteet) for p in zha_polut):
        ulos.append({"tunnus": "zha", "nimi": "Zigbee (ZHA)", "kaynnissa": True})
    if "zwave_js" not in ohita and any(osuu(p, tunnisteet) for p in zwave_polut):
        ulos.append({"tunnus": "zwave_js", "nimi": "Z-Wave JS", "kaynnissa": True})
    for slug, (tila, asetukset) in sorted((sovellukset or {}).items()):
        if slug not in SOVELLUKSET or str(tila or "") in ("", "not_installed", "unknown"):
            continue
        if osuu(json.dumps(asetukset or {}, ensure_ascii=False), tunnisteet):
            ulos.append({"tunnus": slug, "nimi": SOVELLUKSET[slug], "kaynnissa": str(tila) == "started"})
    return ulos


# ── Home Assistantin osat (eristetty testejä varten) ──────────────────────────

async def _sovellustiedot(hass, slug):
    from homeassistant.components.hassio import AddonManager
    import logging

    info = await AddonManager(hass, logging.getLogger(__name__), SOVELLUKSET[slug], slug).async_get_addon_info()
    tila = getattr(info, "state", "")
    return str(getattr(tila, "value", tila)), dict(getattr(info, "options", None) or {})


async def _ip(hass, host):
    import ipaddress
    import socket

    try:
        ipaddress.ip_address(host)
        return None
    except ValueError:
        pass
    try:
        return await hass.async_add_executor_job(socket.gethostbyname, host)
    except Exception:  # noqa: BLE001  nimi ei ratkea: vertaillaan pelkällä nimellä
        return None


def _zha_polut(hass):
    return [str(dict(dict(getattr(e, "data", None) or {}).get("device") or {}).get("path") or "")
            for e in hass.config_entries.async_entries("zha")]


def _zwave_polut(hass):
    ulos = []
    for e in hass.config_entries.async_entries("zwave_js"):
        d = dict(getattr(e, "data", None) or {})
        ulos.append(str(d.get("socket_path") or d.get("usb_path") or ""))
    return ulos


async def selvita(hass, polku, ohita=()):
    """Muut vanhan laitteen käyttäjät. Välimuisti 5 min, koska tila luetaan sovelluksesta toistuvasti."""
    import time

    if not polku:
        return []
    avain = (str(polku), tuple(ohita))
    muisti = hass.data.setdefault("klevra_laitekayttajat", {})
    nyt = time.monotonic()
    if avain in muisti and nyt - muisti[avain][0] < VALIMUISTI_S:
        return muisti[avain][1]
    m = _POLKU.match(str(polku))
    tunnisteet = laitteen_tunnisteet(polku, await _ip(hass, m.group(1)) if m else None)
    sovellukset = {}
    if "hassio" in set(getattr(hass.config, "components", set()) or set()):
        for slug in SOVELLUKSET:
            try:
                sovellukset[slug] = await _sovellustiedot(hass, slug)
            except Exception:  # noqa: BLE001  sovellus puuttuu tai Supervisor ei vastaa: ei käyttäjää
                continue
    tulos = kayttajat(tunnisteet, _zha_polut(hass), _zwave_polut(hass), sovellukset, ohita)
    muisti[avain] = (nyt, tulos)
    return tulos
