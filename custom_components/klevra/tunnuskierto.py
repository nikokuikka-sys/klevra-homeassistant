"""🔁 SILLAN TUNNUKSEN KIERTO (1.81.0, HALLINTA 60) [Home 3:n kodin luovutus, erä 3 A; klevra-home
docs/suunnitelmat/KODIN-LUOVUTUS.md «Erä 3: ehdotus»; Home 1 17.12.2026 klo 11.38]

Kun koti luovutetaan uudelle omistajalle, palvelin vaihtaa sillan tunnuksen ilman katkosta:
  1. Palvelin palauttaa synkronointivastauksessa (POST /api/silta/havainnot) kentän `uusi_tunnus`, mutta vain
     lisäosalle, joka ilmoittaa `lisaosa.hallinta >= 60`.
  2. Lisäosa tallentaa sen ensin VARMUUSTALLENTEESEEN (Store.async_save kirjoittaa heti), sitten config entryyn
     (HA kirjoittaa sen 1 s viiveellä), ja vasta sen jälkeen siirtyy käyttämään uutta tunnusta.
  3. Ensimmäinen kutsu uudella tunnuksella katkaisee vanhan palvelimella. Siihen asti vanha toimii.
Jos virta katkeaa entryn tallennusviiveen aikana, käynnistyksessä `palauta` ottaa uuden tunnuksen
varmuustallenteesta. Muuten silta yrittäisi vanhalla tunnuksella, jonka palvelin on jo katkaissut.

🔴 TUNNUS EI KOSKAAN LOKIIN EIKÄ TULOKSEEN. Lokiin vain tapahtuma ja virheen laji.
🔴 Config entryn päivitys käynnistäisi integraation uudelleen (`add_update_listener`) kesken komentojen
   käsittelyn. Siksi silta merkitsee kierron, ja kuuntelija ohittaa tämän yhden päivityksen.
"""
from __future__ import annotations

import logging
import re

_LOGGER = logging.getLogger(__name__)

# Sama sääntö kuin liitos.py:n TUNNUS_RE (tunnuksen muotoa ei kiinnitetä etuliitteeseen).
TUNNUS_RE = re.compile(r"^[A-Za-z0-9._:\-]{16,300}$")
KENTTA = "uusi_tunnus"
VARASTO = "klevra.tunnuskierto"


def poimi(data, nykyinen):
    """Vastauksesta kelvollinen uusi tunnus tai None. Sama kuin nykyinen → None (palvelin voi toistaa kentän)."""
    if not isinstance(data, dict):
        return None
    uusi = data.get(KENTTA)
    if not isinstance(uusi, str):
        return None
    uusi = uusi.strip()
    if not TUNNUS_RE.match(uusi) or uusi == nykyinen:
        return None
    return uusi


def _varasto(hass):
    from homeassistant.helpers.storage import Store

    return Store(hass, 1, VARASTO)


async def kierra(silta, data, varasto=None):
    """Ota palvelimen tarjoama uusi tunnus käyttöön. Palauttaa True, jos tunnus vaihtui. Ei koskaan heitä."""
    uusi = poimi(data, getattr(silta, "tunnus", None))
    if uusi is None:
        return False
    entry = getattr(silta, "entry", None)
    if entry is None:
        # YAML-asennus: tunnusta ei voi tallentaa, joten vaihtoa ei tehdä. Vanha tunnus pysyy voimassa palvelimella.
        _LOGGER.warning("Klevra: palvelin tarjosi uutta sillan tunnusta, mutta YAML-asennus ei voi tallentaa sitä")
        return False
    try:
        v = varasto or _varasto(silta.hass)
        await v.async_save({"entry_id": entry.entry_id, "tunnus": uusi})
        silta.ohita_uudelleenlataus = True
        silta.hass.config_entries.async_update_entry(entry, data={**entry.data, "tunnus": uusi})
    except Exception as e:  # noqa: BLE001
        silta.ohita_uudelleenlataus = False
        _LOGGER.warning("Klevra: uuden sillan tunnuksen tallennus epäonnistui (%s); vanha tunnus pysyy", type(e).__name__)
        return False
    silta.tunnus = uusi
    _LOGGER.info("Klevra: sillan tunnus vaihdettu (kodin luovutus)")
    return True


async def unohda(hass, entry, varasto=None):
    """Uudelleenliitos vaihtoi merkinnän tunnuksen: vanha varmuustallenne ei saa palauttaa edellistä tunnusta käynnistyksessä.
    Heittää, jos tallennus ei onnistu: silloin merkintää ei päivitetä."""
    v = varasto or _varasto(hass)
    d = await v.async_load() or {}
    if d.get("entry_id") == entry.entry_id:
        await v.async_save({})


def ohita_uudelleenlataus(silta):
    """Config entryn kuuntelijalle: True, jos päivitys tuli tunnuksen kierrosta (silta käyttää jo uutta tunnusta).
    Merkintä kuluu yhteen päivitykseen, joten seuraava oikea asetusmuutos käynnistää sillan uudelleen."""
    if silta is not None and getattr(silta, "ohita_uudelleenlataus", False) is True:
        silta.ohita_uudelleenlataus = False
        return True
    return False


async def palauta(hass, entry, varasto=None):
    """Käynnistyksessä: jos varmuustallenteessa on tälle entrylle eri tunnus kuin entryssä, se otetaan käyttöön.
    Palauttaa käytettävän tunnuksen. Ei koskaan heitä: virheessä käytetään entryn tunnusta."""
    nykyinen = entry.data.get("tunnus")
    try:
        v = varasto or _varasto(hass)
        d = await v.async_load() or {}
        tunnus = d.get("tunnus")
        if d.get("entry_id") == entry.entry_id and isinstance(tunnus, str) and TUNNUS_RE.match(tunnus) and tunnus != nykyinen:
            hass.config_entries.async_update_entry(entry, data={**entry.data, "tunnus": tunnus})
            _LOGGER.info("Klevra: sillan tunnus palautettu varmuustallenteesta")
            return tunnus
    except Exception as e:  # noqa: BLE001
        _LOGGER.warning("Klevra: tunnuskierron varmuustallennetta ei voitu lukea (%s)", type(e).__name__)
    return nykyinen
