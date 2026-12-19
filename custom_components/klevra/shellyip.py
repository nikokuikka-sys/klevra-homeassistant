"""📌 Shelly Gen2+ kiinteä IP (HALLINTA 90, Niko 19.12.2026): «Aseta kiinteä IP» ja «Palauta automaattinen osoite».

Puhtaat apurit (testattavissa ilman Home Assistantia). Varsinainen ajo on `Hallinta._shelly_kiintea_ip` (hallinta.py).
Lähde: Shelly Gen2+ API, WiFi-komponentti (shelly-api-docs.shelly.cloud/gen2/ComponentsAndServices/WiFi, luettu 19.12.2026):
`WiFi.SetConfig {"config": {"sta": {"ipv4mode": "dhcp"|"static", "ip", "netmask", "gw", "nameserver"}}}`; vastaus `{"restart_required": bool}`.
Gen1 (`/settings/sta`) EI ole mukana: dokumentaatiota ei ole luettu sanasta sanaan (erä 4, vain Gen2+ ensin).
🔴 Osoitteet ja MAC:t eivät mene lokiin eivätkä tulokseen: laite tunnistetaan kutsujan peitetunnisteella (`id`).
"""
from __future__ import annotations

import ipaddress

MAKS_LAITTEITA = 10

# Tulosluokat (kutsuja näyttää nämä laitteittain)
ASETETTU = "asetettu"                    # kiinteä osoite asetettu ja laite vastaa uudessa osoitteessa
PALAUTETTU = "palautettu"                # takaisin automaattiseen (DHCP) osoitteeseen
EI_LOYDY = "ei_loydy"                    # HA:ssa ei ole Shelly-integraatiota tällä tunnisteella
EI_TUETTU = "ei_tuettu"                  # ei Gen2+ (RPC) -laite tai laite ei ole alustettu
OSOITE_EI_KELPAA = "osoite_ei_kelpaa"    # osoite, peite tai yhdyskäytävä ei täsmää
VARATTU = "varattu"                      # osoite on jo toisen laitteen käytössä (ARP)
EI_VASTAA = "ei_vastaa"                  # laite ei vastannut ennen muutosta
EI_VARMISTUNUT = "ei_varmistunut"        # muutos lähetetty, mutta laite ei vastannut uudessa osoitteessa (yritettiin palauttaa)
HYLATTY = "hylatty"                      # laite hylkäsi asetuksen
SYY_EI_SELVINNYT = "syy_ei_selvinnyt"


def yksityinen_ipv4(arvo) -> bool:
    try:
        ip = ipaddress.IPv4Address(str(arvo or "").strip())
    except ValueError:
        return False
    if ip.is_loopback or ip.is_unspecified or ip.is_multicast:
        return False
    return ip.is_private and not ip.is_link_local


def peite_kelpaa(arvo) -> bool:
    """Yhtenäinen peite (255.255.255.0 jne.), 8–30 bittiä."""
    try:
        n = int(ipaddress.IPv4Address(str(arvo or "").strip()))
    except ValueError:
        return False
    bitit = bin(n)[2:].zfill(32)
    return "01" not in bitit and 8 <= bitit.count("1") <= 30


def tarkista_osoitteet(ip, netmask, gw, nameserver) -> str | None:
    """None = kunnossa, muuten syykoodi. Osoite ja yhdyskäytävä samassa aliverkossa, ei verkko- eikä yleislähetysosoite, eri kuin yhdyskäytävä.
    Nimipalvelin on mikä tahansa kelvollinen julkinen tai yksityinen IPv4 (ei tyhjä, ei loopback)."""
    if not (yksityinen_ipv4(ip) and yksityinen_ipv4(gw)):
        return "osoite_ei_yksityinen"
    if not peite_kelpaa(netmask):
        return "peite_ei_kelpaa"
    verkko = ipaddress.IPv4Network(f"{str(ip).strip()}/{str(netmask).strip()}", strict=False)
    if ipaddress.IPv4Address(str(gw).strip()) not in verkko:
        return "yhdyskaytava_eri_verkossa"
    a = ipaddress.IPv4Address(str(ip).strip())
    if a in (verkko.network_address, verkko.broadcast_address) or str(a) == str(gw).strip():
        return "osoite_ei_kayttokelpoinen"
    try:
        ns = ipaddress.IPv4Address(str(nameserver or "").strip())
    except ValueError:
        return "nimipalvelin_ei_kelpaa"
    if ns.is_loopback or ns.is_unspecified or ns.is_multicast:
        return "nimipalvelin_ei_kelpaa"
    return None


def siisti_laite(x) -> dict | None:
    """Kutsujan laite → {id, mac (12 heksaa pienin), palauta, ip, netmask, gw, nameserver} tai None (tuntematon/epäkelpo rakenne)."""
    if not isinstance(x, dict):
        return None
    tunniste = str(x.get("id") or "")
    mac = "".join(c for c in str(x.get("mac") or "").lower() if c in "0123456789abcdef")
    if not tunniste or len(tunniste) > 40 or len(mac) != 12:
        return None
    palauta = x.get("palauta") is True
    if palauta:
        return {"id": tunniste, "mac": mac, "palauta": True}
    return {"id": tunniste, "mac": mac, "palauta": False, "ip": str(x.get("ip") or "").strip(), "netmask": str(x.get("netmask") or "").strip(),
            "gw": str(x.get("gw") or "").strip(), "nameserver": str(x.get("nameserver") or "").strip()}


def sta_asetus(laite) -> dict:
    """WiFi.SetConfig-runko laitteelle (vain sta-osio, WiFi-tunnuksiin ei kosketa)."""
    if laite.get("palauta"):
        return {"config": {"sta": {"ipv4mode": "dhcp"}}}
    return {"config": {"sta": {"ipv4mode": "static", "ip": laite["ip"], "netmask": laite["netmask"], "gw": laite["gw"], "nameserver": laite["nameserver"]}}}


def entry_macilla(entryt, mac):
    """Shelly-entry, jonka unique_id (MAC) täsmää; täsmälleen yksi, muuten None."""
    osumat = [e for e in entryt if "".join(c for c in str(getattr(e, "unique_id", "") or "").lower() if c in "0123456789abcdef") == mac]
    return osumat[0] if len(osumat) == 1 else None
