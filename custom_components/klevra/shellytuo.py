"""🏠 Shelly Cloud -apuri (HALLINTA 85, Niko 19.12.2026): Shellyn lisäys Home Assistantiin paikallisesti pilven kertomalla IP-osoitteella.

Puhtaat apurit (testattavissa ilman Home Assistantia). Varsinainen ajo on `Hallinta._shelly_tuo` (hallinta.py).
🔴 Ei MAC- eikä IP-osoitteita lokiin eikä tulokseen: laite tunnistetaan kutsujan antamalla peitetunnisteella (`id`).
"""
from __future__ import annotations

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
SYY_EI_SELVINNYT = "syy_ei_selvinnyt"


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


def luokittele_vastaus(tulos) -> tuple[str, str | None]:
    """Host-vaiheen jälkeinen flow-tulos → (luokka, HA:n abort-syy tai None). Syykoodi on HA:n oma, ei osoite."""
    tyyppi = getattr(tulos.get("type"), "value", tulos.get("type"))
    if tyyppi == "create_entry":
        return LISATTY, None
    if tyyppi == "abort":
        syy = str(tulos.get("reason") or "")
        if syy == "already_configured":
            return JO_HAESSA, None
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


def siisti_laite(x) -> dict | None:
    """Syötteen laite → {id, host, nimi, huone} tai None, kun id/host puuttuu."""
    if not isinstance(x, dict):
        return None
    id_ = str(x.get("id") or "").strip()[:40]
    host = str(x.get("host") or "").strip()
    if not id_:
        return None
    return {"id": id_, "host": host, "nimi": str(x.get("nimi") or "").strip()[:80], "huone": str(x.get("huone") or "").strip()[:60]}
