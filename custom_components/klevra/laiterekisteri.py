"""Laiterekisterin lukeminen ilman vanhentuvia rajapintoja (1.106.1, Nikon HA 2026.12:n lokivaroitukset).

HA varoittaa kahdesta asiasta, jotka lakkaavat toimimasta:
  · `device_registry.devices` mappingina (lakkaa 2027.9) → laitteet haetaan config entryjen kautta julkisella
    helperillä `device_registry.async_entries_for_config_entry` (olemassa jo 2026.2:ssa), ja vain jos se puuttuu tai
    kaatuu, varalla vanha `devices.values()`.
  · `DeviceEntry.config_entries` (lakkaa 2027.10) → entryt luetaan kentästä `config_entries_subentries` (avaimet =
    config entry -tunnukset; olemassa 2026.2:ssa), ja vain jos sitä ei ole, varalla `config_entries`.
🔴 HA:n uusimman version vaihtoehtoa ei voitu tarkistaa lähteestä (PyPI:ssä uusin 2026.2.3), joten molemmille on varapolku,
eikä yhtäkään vanhaa rajapintaa kutsuta, kun uusi on käytettävissä."""


def laitteen_entryt(laite):
    """Laitteen config entry -tunnukset joukkona."""
    # 1.106.2: alilaitteella (ChildDeviceEntry) on yksittäiset kentät config_entry_id ja config_subentry_id; niitä luetaan
    # ensin, jotta vanhentuvaa config_entries_subentries-kenttää ei kosketa turhaan (🔴 ei varmistettu oikealla HA:lla).
    yksi = getattr(laite, "config_entry_id", None)
    if isinstance(yksi, str) and yksi:
        return {yksi}
    alikohteet = getattr(laite, "config_entries_subentries", None)
    if isinstance(alikohteet, dict) and alikohteet:
        return set(alikohteet)
    return set(getattr(laite, "config_entries", None) or ())


def laite_tunnisteella(rekisteri, alue, tunniste):
    """Laite tunnisteella (alue, tunniste) tai None. 🔴 `async_get_device` on vanhentunut (lakkaa 2027.8), ja HA 2026.12 käy jokaisella
    kutsulla läpi kutsupinon ja kaikki ladatut moduulit: uusi `async_get_devices` ensin, vanha vain vanhassa HA:ssa."""
    uusi = getattr(rekisteri, "async_get_devices", None)
    if uusi is not None:
        osumat = list(uusi(identifiers={(alue, tunniste)}))
        if len(osumat) > 1:      # sama tunniste usealla integraatiolla: tunnisteen oma integraatio ensin, kuten async_get_device teki
            haku = rekisteri.hass.config_entries.async_get_entry
            omat = [d for d in osumat if any(getattr(haku(e), "domain", None) == alue for e in laitteen_entryt(d))]
            osumat = omat or osumat
        return osumat[0] if osumat else None
    return rekisteri.async_get_device(identifiers={(alue, tunniste)})


def laitteet_entrylle(dr, entry_id):
    """Config entryn laitteet."""
    try:
        from homeassistant.helpers.device_registry import async_entries_for_config_entry
        return list(async_entries_for_config_entry(dr, entry_id))
    except Exception:  # noqa: BLE001  vanha HA tai testiympäristö
        return [d for d in _vanha(dr) if entry_id in laitteen_entryt(d)]


def kaikki_laitteet(hass, dr):
    """Kaikki rekisterin laitteet (ei kaksoiskappaleita)."""
    try:
        nahty, ulos = set(), []
        for e in hass.config_entries.async_entries():
            for d in laitteet_entrylle(dr, e.entry_id):
                if d.id not in nahty:
                    nahty.add(d.id)
                    ulos.append(d)
        return ulos
    except Exception:  # noqa: BLE001
        return list(_vanha(dr))


def _vanha(dr):
    laitteet = getattr(dr, "devices", None)
    return list(laitteet.values()) if laitteet is not None else []
