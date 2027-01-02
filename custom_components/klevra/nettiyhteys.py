"""🌐 Nettiyhteys reitittimestä (Niko 2.1.2027 klo 9.12: TP-Link Deco ja muut reitittimet, jotta Klevra näkee kodin yhteyden).

Home Assistantin oma integraatio `upnp` (UPnP/IGD, local_polling) lukee reitittimeltä ulkoyhteyden tilan ja nopeuden. Salasanaa ei kysytä.
Integraatio löytää reitittimen itse, joten lomakkeessa vain valitaan laite. Jos reitittimessä ei ole UPnP päällä, laitetta ei löydy.
🔴 Kodin julkinen IP-osoite ei lähde kodista: integraation anturi «External IP» jää pois havainnoista (`piilossa`), eikä mikään hallintatoiminto
   saa viitata siihen (`koskee`). Osoitetta ei kirjoiteta lokiin.
"""
from __future__ import annotations

import re

ALUSTA = "upnp"
SYY = "nettiyhteys_osoite_piilossa"
#: Integraation unique_id on «<laitteen tunnus>_<avain>»; julkisen osoitteen avain on `ip` (upnp/const.py ROUTER_IP).
OSOITEAVAIMET = ("ip",)
YHTEYSAVAIN = "wan_status"

OTSIKKO = "Nettiyhteys reitittimestä"
OHJE = (
    "Klevra lukee reitittimeltä, toimiiko kodin nettiyhteys ja kuinka nopeasti tieto kulkee. Salasanaa ei tarvita. "
    "Valitse reititin listasta. Kodin julkista IP-osoitetta Klevra ei lue eikä tallenna."
)
KENTTA = "Reititin"
EI_LOYTYNYT = (
    "Reititintä ei löytynyt. Reitittimessä pitää olla UPnP päällä. Asetus on reitittimen omassa sovelluksessa tai hallintasivulla, "
    "TP-Link Decossa Deco-sovelluksen lisäasetuksissa. UPnP antaa kotiverkon laitteiden avata portteja reitittimeen, joten päätä itse, haluatko sen päälle. "
    "Kytke se päälle, odota minuutti ja yritä uudelleen."
)
JO_LISATTY = "Tämä reititin on jo lisätty."
_TUNNUS = re.compile(r"[a-z_]+\.[a-z0-9_]+|\b[0-9a-f]{32}\b")
_REKISTERITUNNUS = re.compile(r"[0-9a-f]{32}")


def lomake(ulos, syy=None):
    """Lisäyslomake selkokielellä. `syy` on Home Assistantin oma avain (no_devices_found, already_configured). Puhdas."""
    if not isinstance(ulos, dict) or ulos.get("domain") != ALUSTA:
        return ulos
    u = dict(ulos)
    if u.get("tyyppi") == "form":
        u["otsikko"], u["kuvaus"] = OTSIKKO, OHJE
        u["kentat"] = [{**k, "otsikko": KENTTA} if isinstance(k, dict) and k.get("name") == "unique_id" else k for k in (u.get("kentat") or [])]
    if u.get("tyyppi") == "abort":
        s = syy or u.get("syy")
        if s == "no_devices_found":
            u["syy_teksti"] = EI_LOYTYNYT
        elif s == "already_configured":
            u["syy_teksti"] = JO_LISATTY
    return u


def _merkinnat(hass):
    try:
        return [e for e in hass.config_entries.async_entries(ALUSTA) if getattr(e, "domain", None) == ALUSTA]
    except Exception:  # noqa: BLE001 — testit ja käynnistys
        return []


def _rivi(hass, eid):
    try:
        from homeassistant.helpers import entity_registry

        rek, eid = entity_registry.async_get(hass), str(eid or "").strip().lower()
        r = rek.entities.get_entry(eid) if _REKISTERITUNNUS.fullmatch(eid) else rek.async_get(eid)
    except Exception:  # noqa: BLE001 — rekisteri puuttuu (testi)
        return None
    return r if r is not None and getattr(r, "platform", None) == ALUSTA else None


def osoite(unique_id) -> bool:
    """Onko tunniste julkisen osoitteen anturi? Puhdas."""
    return str(unique_id or "").rpartition("_")[2] in OSOITEAVAIMET


def piilossa(hass, eid) -> bool:
    """Reitittimen julkisen IP-osoitteen anturi: ei lähde kodista."""
    if not _merkinnat(hass):
        return False
    r = _rivi(hass, eid)
    return r is not None and osoite(r.unique_id)


def koskee(hass, arvo, _syvyys=0) -> bool:
    """Viittaako pyyntö (sisäkkäinen rakenne tai mallipohjan teksti) julkisen osoitteen anturiin?"""
    if _syvyys == 0 and not _merkinnat(hass):
        return False
    if isinstance(arvo, str):
        return any(piilossa(hass, t) for t in _TUNNUS.findall(arvo.lower()))
    if isinstance(arvo, dict):
        return _syvyys < 12 and any(koskee(hass, x, _syvyys + 1) for kv in arvo.items() for x in kv)
    if isinstance(arvo, (list, tuple, set)):
        return _syvyys < 12 and any(koskee(hass, x, _syvyys + 1) for x in arvo)
    return False
