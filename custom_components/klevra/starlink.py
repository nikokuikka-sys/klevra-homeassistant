"""🛰 Starlink kodin Home Assistantin kautta (Niko 2.1.2027: «Starlink-internetyhteys … voisi lisätä myös Starlinkin»).

Home Assistantin oma integraatio `starlink` lukee antennia kotiverkosta (gRPC, oletusosoite 192.168.100.1:9200, luokka local_polling). Pilveä ei tarvita.
Klevra lisää tähän vain kolme asiaa:
  · Lisäyslomakkeen ohje ja virheteksti selkokielellä (`lomake`).
  · 🔴 Antennin sijainti ei lähde kodista: sijaintientiteetti (`device_tracker`) jää pois havainnoista ja kotiverkon näkymästä (`piilossa`).
    Koordinaatit putoavat lisäksi jokaisen laitteen attribuuteista (const.SIJAINTI_ATTR).
  · 🔴 Antennin kytkimiä ja nappia ei ohjata Klevrasta (`on_ohjaus`): pysäköinti katkaisee kodin netin, ja uudelleenkäynnistys samoin muutamaksi
    minuutiksi. Ne näkyvät tilana, mutta komento, kotiverkon ohjaus ja Klevran omat kutsut (suojatut.kutsu) hylätään.
"""
from __future__ import annotations

import re
import time

ALUSTA = "starlink"
OLETUSOSOITE = "192.168.100.1:9200"
SYY = "starlink_suojattu"
SIJAINTI_SYY = "starlink_sijainti_piilossa"
SIJAINTILAJIT = frozenset({"device_tracker"})
OHJAUSLAJIT = frozenset({"switch", "button", "time"})

OTSIKKO = "Starlink"
OHJE = (
    "Klevra lukee Starlink-antennia kotiverkosta. Osoite on valmiina, eikä sitä yleensä tarvitse muuttaa. "
    "Jos käytät omaa reititintä ja Starlinkin reititin on ohitustilassa, oman reitittimen pitää päästä osoitteeseen 192.168.100.1. "
    "Monessa reitittimessä se toimii itsestään. Jos ei toimi, lisää reitittimeen kiinteä reitti 192.168.100.1 verkkoon päin (WAN). "
    "Starlink-sovelluksen asetusta «Salli pääsy paikallisverkossa» ei tarvita: se koskee vain antennin sijaintia, eikä Klevra lue sijaintia."
)
KENTTA = "Antennin osoite"
KENTAN_OHJE = "Jätä valmis osoite 192.168.100.1:9200, jos et ole muuttanut Starlinkin verkkoa."
VIRHE = (
    "Antenni ei vastaa osoitteessa. Tarkista kolme asiaa: 1) antennissa ja Starlinkin reitittimessä on virta, 2) kaapeli on kiinni molemmista päistä, "
    "3) jos käytät omaa reititintä (ohitustila), siitä pitää olla reitti osoitteeseen 192.168.100.1. Yritä sitten uudelleen."
)
JO_LISATTY = "Starlink on jo lisätty tähän kotiin."


def lomake(ulos, virheet=None, syy=None):
    """Lisäyslomake selkokielellä. `virheet` ja `syy` ovat Home Assistantin omat avaimet (cannot_connect, already_configured). Puhdas."""
    if not isinstance(ulos, dict) or ulos.get("domain") != ALUSTA:
        return ulos
    u = dict(ulos)
    if u.get("tyyppi") == "form":
        u["otsikko"], u["kuvaus"] = OTSIKKO, OHJE
        u["kentat"] = [
            {**k, "otsikko": KENTTA, "ohje": KENTAN_OHJE} if isinstance(k, dict) and k.get("name") == "ip_address" else k
            for k in (u.get("kentat") or [])
        ]
    if isinstance(virheet, dict) and virheet:
        u["virheet"] = {k: VIRHE if v == "cannot_connect" else (u.get("virheet") or {}).get(k, v) for k, v in virheet.items()}
    if u.get("tyyppi") == "abort" and (syy or u.get("syy")) == "already_configured":
        u["syy_teksti"] = JO_LISATTY
    return u


def _merkinnat(hass):
    try:
        return [e for e in hass.config_entries.async_entries(ALUSTA) if getattr(e, "domain", None) == ALUSTA]
    except Exception:  # noqa: BLE001 — testit ja käynnistys
        return []


_REKISTERITUNNUS = re.compile(r"[0-9a-f]{32}|[0-9A-HJKMNP-TV-Z]{26}", re.I)


def _alusta(hass, eid):
    """Entiteetin integraatio ja oikea tunnus rekisteristä: (alusta, entity_id) tai (None, None). Myös rekisteritunnus kelpaa kohteeksi Home Assistantissa."""
    try:
        from homeassistant.helpers import entity_registry

        rek = entity_registry.async_get(hass)
        r = rek.entities.get_entry(eid) if _REKISTERITUNNUS.fullmatch(eid) else rek.async_get(eid.lower())
    except Exception:  # noqa: BLE001 — rekisteri puuttuu (testi)
        return None, None
    return (getattr(r, "platform", None), getattr(r, "entity_id", None)) if r is not None else (None, None)


def _osat(eid):
    """Home Assistant hyväksyy kohteeksi myös pilkuin erotetun luettelon."""
    return [x.strip() for x in str(eid or "").split(",") if x.strip()]


def _laji(hass, eid, lajit):
    if not _merkinnat(hass):
        return False
    for osa in _osat(eid):
        alusta, oikea = _alusta(hass, osa)
        if alusta == ALUSTA and str(oikea or "").partition(".")[0] in lajit:
            return True
    return False


def piilossa(hass, eid) -> bool:
    """Antennin sijainti: ei lähde kodista."""
    return _laji(hass, eid, SIJAINTILAJIT)


def on_ohjaus(hass, eid) -> bool:
    """Antennin kytkin, nappi tai aika-asetus: näkyy, mutta Klevra ei ohjaa."""
    return _laji(hass, eid, OHJAUSLAJIT)


_MUISTI_S = 15.0


def ohjaukset(hass):
    """Kodin antennin ohjausentiteetit. Kysytään jokaisessa Klevran kutsussa, joten tulos muistetaan hetken. Ilman antennia tyhjä, rekisteriä lukematta."""
    if not _merkinnat(hass):
        return ()
    try:
        m = hass.data.get("klevra_starlink_ohjaukset")
        if m and time.monotonic() - m[0] < _MUISTI_S:
            return m[1]
        from homeassistant.helpers import entity_registry

        idt = tuple(r.entity_id for r in entity_registry.async_get(hass).entities.values()
                    if getattr(r, "platform", None) == ALUSTA and r.entity_id.partition(".")[0] in OHJAUSLAJIT)
        if idt:      # juuri lisätyn antennin laitteet eivät ole vielä rekisterissä: tyhjää ei muisteta
            hass.data["klevra_starlink_ohjaukset"] = (time.monotonic(), idt)
        return idt
    except Exception:  # noqa: BLE001 — rekisteri puuttuu (testi, käynnistys)
        return ()


_TUNNUS = re.compile(r"[a-z_]+\.[a-z0-9_]+|\b[0-9a-f]{32}\b")


def koskee(hass, arvo, _syvyys=0) -> bool:
    """Viittaako pyyntö (sisäkkäinen rakenne tai mallipohjan teksti) antennin sijaintiin? Sijaintia ei lueta minkään hallintatoiminnon kautta."""
    if _syvyys == 0 and not _merkinnat(hass):
        return False
    if isinstance(arvo, str):
        return any(piilossa(hass, t) for t in _TUNNUS.findall(arvo.lower()))
    if isinstance(arvo, dict):
        return _syvyys < 12 and any(koskee(hass, x, _syvyys + 1) for kv in arvo.items() for x in kv)
    if isinstance(arvo, (list, tuple, set)):
        return _syvyys < 12 and any(koskee(hass, x, _syvyys + 1) for x in arvo)
    return False


def _kaikki_osuu(hass, domain):
    """Kohde `all`: osuuko se antennin ohjaukseen? `domain` on palvelun laji."""
    if not _merkinnat(hass):
        return False
    try:
        from homeassistant.helpers import entity_registry

        rivit = list(entity_registry.async_get(hass).entities.values())
    except Exception:  # noqa: BLE001
        return False
    return any(getattr(r, "platform", None) == ALUSTA and r.entity_id.partition(".")[0] in OHJAUSLAJIT
               and domain in ("homeassistant", r.entity_id.partition(".")[0]) for r in rivit)


def ilman_ohjausta(hass, data, domain=None):
    """Palvelukutsun kohteet ilman antennin ohjauksia: (data, poistetut). data None = kutsua ei tehdä (kaikki kohteet poistettiin tai kohde on `all`)."""
    kohteet = (data or {}).get("entity_id")
    lista = [kohteet] if isinstance(kohteet, str) else [e for e in kohteet if isinstance(e, str)] if isinstance(kohteet, (list, tuple, set)) else []
    if any(o.lower() == "all" for e in lista for o in _osat(e)) and _kaikki_osuu(hass, domain):
        return None, ["all"]
    pois = [e for e in lista if on_ohjaus(hass, e)]
    if not pois:
        return data, []
    jaa = [e for e in lista if e not in pois]
    return ({**data, "entity_id": jaa} if jaa else None), pois
