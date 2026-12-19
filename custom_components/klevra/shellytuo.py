"""🏠 Shelly Cloud -apuri (HALLINTA 85, Niko 19.12.2026): Shellyn lisäys Home Assistantiin paikallisesti pilven kertomalla IP-osoitteella.

Puhtaat apurit (testattavissa ilman Home Assistantia). Varsinainen ajo on `Hallinta._shelly_tuo` (hallinta.py).
🔴 Ei MAC- eikä IP-osoitteita lokiin eikä tulokseen: laite tunnistetaan kutsujan antamalla peitetunnisteella (`id`).
"""
from __future__ import annotations

import re

import ipaddress

MAKS_LAITTEITA = 25  # yhdessä kutsussa; palvelin jakaa isommat joukot erille

# Tulosluokat (kutsuja näyttää nämä laitteittain)
LISATTY = "lisatty"
JO_HAESSA = "jo_haessa"
EI_VASTAA = "ei_vastaa"                  # laite ei vastannut osoitteessa (eri verkko/VLAN, pois päältä tai nukkuu)
VAATII_TUNNUKSEN = "vaatii_tunnuksen"    # laitteessa on salasana (HA kysyisi sen)
LISAA_KASIN = "lisaa_kasin"              # HA:n lomake vaatii jotain, mitä apuri ei osaa (peruttu)
LOMAKE_EI_TUETTU = "lomake_ei_tuettu"    # shellyn aloituslomake ei ole `user` + `host`
OSOITE_EI_KELPAA = "osoite_ei_kelpaa"    # ei yksityinen IPv4
JO_LOYDETTY = "jo_loydetty"              # HA:lla on jo löydetty laite (discovery-flow käynnissä): vahvistetaan HA:n Laitteet-sivulta
EI_OSOITETTA = "ei_osoitetta"            # pilvi ei kertonut osoitetta eikä MAC:ia löytynyt kodin ARP-taulusta (laite ei ole puhunut kodin verkossa)
SYY_EI_SELVINNYT = "syy_ei_selvinnyt"

# HA core shelly/config_flow.py (dev, luettu 19.12.2026): `user` näyttää löydettyjen laitteiden valinnan (kenttä `device`, vaihtoehto «manual»),
# tai menee suoraan `user_manual`-vaiheeseen (host, port, verify_ssl), kun löytyneitä ei ole. Vanhemmissa HA-versioissa `user` kysyy suoraan `host`in.
KASIN_VALINTA = "manual"


def yksityinen_ipv4(arvo) -> bool:
    """Vain kodin lähiverkon IPv4 (10/8, 172.16/12, 192.168/16, 169.254/16). Julkista osoitetta ei yritetä."""
    try:
        ip = ipaddress.IPv4Address(str(arvo or "").strip())
    except ValueError:
        return False
    if ip.is_loopback or ip.is_unspecified or ip.is_multicast:
        return False
    return ip.is_private or ip.is_link_local


def lomakkeessa_host(tulos) -> bool:
    """Shellyn aloituslomake on `form`, step_id `user` ja skeemassa kenttä `host`."""
    tyyppi = getattr(tulos.get("type"), "value", tulos.get("type"))
    if tyyppi != "form" or tulos.get("step_id") != "user":
        return False
    skeema = tulos.get("data_schema")
    avaimet = getattr(skeema, "schema", None)
    if not isinstance(avaimet, dict):
        return False
    return any(str(getattr(k, "schema", k)) == "host" for k in avaimet)


def _kentat(tulos) -> set[str]:
    avaimet = getattr(tulos.get("data_schema"), "schema", None)
    if not isinstance(avaimet, dict):
        return set()
    return {str(getattr(k, "schema", k)) for k in avaimet}


def lomakkeen_laji(tulos) -> str | None:
    """Shellyn lomake → 'host' (user + host, vanha HA), 'manuaali' (user_manual + host) tai 'valinta' (user + device-valinta); muuten None.
    Muuta ei arvata: tuntematon lomake → None (laitetta ei yritetä)."""
    tyyppi = getattr(tulos.get("type"), "value", tulos.get("type"))
    if tyyppi != "form":
        return None
    kentat, askel = _kentat(tulos), tulos.get("step_id")
    if askel == "user" and "host" in kentat:
        return "host"
    if askel == "user_manual" and "host" in kentat:
        return "manuaali"
    if askel == "user" and "device" in kentat and "host" not in kentat:
        return "valinta"
    return None


def luokittele_vastaus(tulos) -> tuple[str, str | None]:
    """Host-vaiheen jälkeinen flow-tulos → (luokka, HA:n abort-syy tai None). Syykoodi on HA:n oma, ei osoite."""
    tyyppi = getattr(tulos.get("type"), "value", tulos.get("type"))
    if tyyppi == "create_entry":
        return LISATTY, None
    if tyyppi == "abort":
        syy = str(tulos.get("reason") or "")
        if syy == "already_configured":
            return JO_HAESSA, None
        if syy == "already_in_progress":
            return JO_LOYDETTY, syy
        if syy in ("cannot_connect", "firmware_not_fully_provisioned"):
            return EI_VASTAA, syy
        if syy in ("invalid_auth", "reauth_required"):
            return VAATII_TUNNUKSEN, syy
        return SYY_EI_SELVINNYT, syy[:60] or None
    if tyyppi == "form":
        virheet = tulos.get("errors") or {}
        perus = str(virheet.get("base") or "") if isinstance(virheet, dict) else ""
        if perus == "cannot_connect":
            return EI_VASTAA, perus
        if tulos.get("step_id") == "credentials" or perus == "invalid_auth":
            return VAATII_TUNNUKSEN, perus or None
        return LISAA_KASIN, str(tulos.get("step_id") or "")[:40] or None
    return SYY_EI_SELVINNYT, str(tyyppi)[:40] or None


def etsi_alue(alueet, nimi):
    """Samannimistä aluetta ei luoda uudelleen: vertailu kirjainkoosta ja reunavälilyönneistä riippumatta."""
    haettu = str(nimi or "").strip().casefold()
    if not haettu:
        return None
    for a in alueet:
        if str(getattr(a, "name", "")).strip().casefold() == haettu:
            return a
    return None


def siisti_mac(arvo) -> str:
    """12 heksamerkkiä pienillä kirjaimilla (erottimet pois) tai tyhjä; ei arvausta."""
    h = re.sub(r"[:\-\s]", "", str(arvo or "")).lower()
    return h if re.fullmatch(r"[0-9a-f]{12}", h) else ""


def osoite_macille(arp, mac) -> str | None:
    """Osoite MAC:lle ARP-taulusta ({ip: "aa:bb:…"}) tai None. Vain yksiselitteinen ja yksityinen osoite kelpaa (ei arvata)."""
    h = siisti_mac(mac)
    if not h or not isinstance(arp, dict):
        return None
    osumat = {ip for ip, m in arp.items() if re.sub(r"[^0-9a-f]", "", str(m).lower()) == h and yksityinen_ipv4(ip)}
    return next(iter(osumat)) if len(osumat) == 1 else None


def siisti_laite(x) -> dict | None:
    """Syötteen laite → {id, host, mac, nimi, huone} tai None, kun id puuttuu. `mac` vain osoitteen hakuun ARP-taulusta, kun host puuttuu."""
    if not isinstance(x, dict):
        return None
    id_ = str(x.get("id") or "").strip()[:40]
    host = str(x.get("host") or "").strip()
    if not id_:
        return None
    return {"id": id_, "host": host, "mac": siisti_mac(x.get("mac")), "nimi": str(x.get("nimi") or "").strip()[:80], "huone": str(x.get("huone") or "").strip()[:60]}
