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

# Ehdotuksen tulosluokat (HALLINTA 97, Niko 19.12.2026): vain luku, laitteeseen ei kosketa
EHDOTUS = "ehdotus"                      # laite on DHCP:ssä ja osoite kelpaa: ehdotus {ip, netmask, gw, nameserver} mukana
JO_KIINTEA = "jo_kiintea"                # laitteella on jo staattinen osoite: ei ehdoteta mitään
EI_SAMASSA_VERKOSSA = "ei_samassa_verkossa"   # laitteen oma osoite ei ole annetun yhdyskäytävän aliverkossa
EI_OSOITETTA = "ei_osoitetta"            # laite ei kerro omaa osoitettaan (ei yhteydessä tai osoite ei ole yksityinen IPv4)
EI_VARMA = "ei_varma"                    # laitteen asetustila ei ole selvästi dhcp tai static: ohitetaan
KYSY_KASIN = "kysy_kasin"                # HA:n verkkotiedoista ei saada varmaa yhdyskäytävää: pyydä reitittimen osoite käyttäjältä (syy: ei_verkkotietoja | useita_liittymia)
LAHDE_HA = "ha"                          # yhdyskäytävä, peite ja DNS tulivat HA:n omista verkkotiedoista (Supervisor network/info)
LAHDE_KAYTTAJA = "kayttaja"              # käyttäjän antama yhdyskäytävä (varakeino)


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


def siisti_ehdotuspyynto(x) -> dict | None:
    """Kutsujan ehdotuspyyntö → {id, mac, gw, netmask, nameserver} tai None. Netmask oletus 255.255.255.0 ja nimipalvelin oletus = gw (näytetään käyttäjälle)."""
    if not isinstance(x, dict):
        return None
    tunniste = str(x.get("id") or "")
    mac = "".join(c for c in str(x.get("mac") or "").lower() if c in "0123456789abcdef")
    if not tunniste or len(tunniste) > 40 or len(mac) != 12:
        return None
    gw = str(x.get("gw") or "").strip()
    # gw tyhjä = «hae HA:n verkkotiedoista»; annettu gw = käyttäjän varakeino (peite oletus /24, DNS oletus = gw)
    return {"id": tunniste, "mac": mac, "gw": gw, "netmask": str(x.get("netmask") or "255.255.255.0").strip(),
            "nameserver": str(x.get("nameserver") or gw).strip()}


def valitse_verkko(liittymat, sta_ip):
    """HA:n liittymät → (None, {netmask, gw, nameserver}) tai (tulosluokka, syy). Fail-closed.

    `liittymat`: [{"osoite": "192.168.7.5/24", "gw": "192.168.7.1", "dns": ["192.168.7.1", ...]}] (vain käytössä olevat IPv4-liittymät yhdyskäytävällä).
    Tyhjä tai puuttuva → kysy_kasin/ei_verkkotietoja. Useampi liittymä → vain, jos laitteen oma osoite kuuluu täsmälleen yhden aliverkkoon; muuten
    kysy_kasin/useita_liittymia (tai ei_samassa_verkossa, kun yksikään ei sovi eikä liittymiä ole monta). Peite tulee liittymän etuliitteestä.
    Nimipalvelin: ensimmäinen kelvollinen IPv4, muuten yhdyskäytävä."""
    if not isinstance(liittymat, list) or not liittymat:
        return KYSY_KASIN, "ei_verkkotietoja"
    kelvolliset = []
    for l in liittymat:
        try:
            iface = ipaddress.IPv4Interface(str((l or {}).get("osoite") or "").strip())
            gw = ipaddress.IPv4Address(str((l or {}).get("gw") or "").strip())
        except ValueError:
            continue
        if gw in iface.network and yksityinen_ipv4(str(iface.ip)):
            kelvolliset.append((iface, gw, (l or {}).get("dns") or []))
    if not kelvolliset:
        return KYSY_KASIN, "ei_verkkotietoja"
    omat = ipaddress.IPv4Address(str(sta_ip).strip())
    osuvat = [k for k in kelvolliset if omat in k[0].network]
    if len(osuvat) != 1:
        return (EI_SAMASSA_VERKOSSA, None) if not osuvat and len(kelvolliset) == 1 else (KYSY_KASIN, "useita_liittymia")
    iface, gw, dns = osuvat[0]
    ns = None
    for d in dns:
        try:
            a = ipaddress.IPv4Address(str(d).strip())
        except ValueError:
            continue
        if not (a.is_loopback or a.is_unspecified or a.is_multicast):
            ns = str(a)
            break
    return None, {"netmask": str(iface.network.netmask), "gw": str(gw), "nameserver": ns or str(gw)}


def laske_ehdotus(tila, konfiguraatio, pyynto, arp_mac=None, liittymat=None):
    """Laitteen OMISTA tiedoista (WiFi.GetStatus, WiFi.GetConfig) → (tulos, ehdotus | None, syy | None).

    Lähde: shelly-api-docs.shelly.cloud/gen2/ComponentsAndServices/WiFi (luettu 19.12.2026, lukijasubagentin parafraasina, ei sanatarkasti): GetStatus kertoo vain
    `sta_ip` (ei yhdyskäytävää, peitettä eikä DNS:ää); GetConfig `sta.ipv4mode` on `dhcp` tai `static`, ja ip/netmask/gw/nameserver ovat käytössä vain tilassa static.
    Siksi yhdyskäytävä, peite ja DNS haetaan HA:n omista verkkotiedoista (`liittymat`, ks. valitse_verkko; Niko 19.12.2026), ja käyttäjän antama `gw` on
    vain varakeino (laitteelta luetaan vain oma osoite ja tila). Fail-closed: epäselvä tieto → ei ehdotusta (kysy_kasin).
    `arp_mac`: ARP-taulun MAC laitteen osoitteelle (None/"-" = ei merkintää); toisen laitteen MAC → varattu."""
    sta_ip = str((tila or {}).get("sta_ip") or "").strip()
    if not yksityinen_ipv4(sta_ip):
        return EI_OSOITETTA, None, None
    tila_ip = (((konfiguraatio or {}).get("sta")) or {}).get("ipv4mode")
    if tila_ip == "static":
        return JO_KIINTEA, None, None
    if tila_ip != "dhcp":
        return EI_VARMA, None, None
    if pyynto.get("gw"):
        lahde, verkko = LAHDE_KAYTTAJA, {"netmask": pyynto["netmask"], "gw": pyynto["gw"], "nameserver": pyynto["nameserver"]}
    else:
        lahde = LAHDE_HA
        ongelma, verkko = valitse_verkko(liittymat, sta_ip)
        if ongelma == KYSY_KASIN:
            return KYSY_KASIN, None, verkko
        if ongelma:
            return ongelma, None, None
    vika = tarkista_osoitteet(sta_ip, verkko["netmask"], verkko["gw"], verkko["nameserver"])
    if vika == "yhdyskaytava_eri_verkossa":
        return EI_SAMASSA_VERKOSSA, None, None
    if vika:
        return OSOITE_EI_KELPAA, None, vika
    muoto = ":".join(pyynto["mac"][i:i + 2] for i in range(0, 12, 2))
    if arp_mac not in (None, "-") and arp_mac != muoto:
        return VARATTU, None, None
    return EHDOTUS, {"ip": sta_ip, "netmask": verkko["netmask"], "gw": verkko["gw"], "nameserver": verkko["nameserver"], "lahde": lahde}, None


def entry_macilla(entryt, mac):
    """Shelly-entry, jonka unique_id (MAC) täsmää; täsmälleen yksi, muuten None."""
    osumat = [e for e in entryt if "".join(c for c in str(getattr(e, "unique_id", "") or "").lower() if c in "0123456789abcdef") == mac]
    return osumat[0] if len(osumat) == 1 else None
