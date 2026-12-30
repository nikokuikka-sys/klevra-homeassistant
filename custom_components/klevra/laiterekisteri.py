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


def on_alilaite(laite):
    """Onko laite toisen laitteen osa (HA 2026.9+, esim. monikanavaisen Shellyn yksi kanava)."""
    return bool(getattr(laite, "parent_device_id", None))


def paivita_laite(dr, laite, **muutos):
    """Nimi, huone tai käytöstä poisto laiterekisteriin. Palauttaa päivitetyn laitteen.

    🔴 Niko 26.12.2026: 2-kanavaisen Shellyn kanavaa ei voinut nimetä: «Device … is a child device; use async_update_child_device».
    HA 2026.12 hylkää alilaitteen tavallisen päivityksen; alilaitteella on oma metodi (samat kentät name_by_user, area_id, disabled_by)."""
    alilaitteelle = getattr(dr, "async_update_child_device", None)
    if on_alilaite(laite) and alilaitteelle is not None:
        return alilaitteelle(laite.id, **muutos)
    return dr.async_update_device(laite.id, **muutos)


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


def osalaitteet(hass, dr, laite_id, entry_id=None):
    """Laitteen osat: alilaitteet (HA 2026.9+, `parent_device_id`) ja vanhan mallin laitteet, joiden emo (`via_device_id`) se on.

    🔴 `kaikki_laitteet` ja `laitteet_entrylle` palauttavat HA 2026.12:ssa vain päälaitteet: monikanavaisen Shellyn kanavat puuttuvat niistä. Kysymys
    «mitä tämä laite ohjaa» on siksi kysyttävä tästä. `entry_id` rajaa osat samaan config entryyn. Virhe nousee kutsujalle (fail-closed)."""
    from .laitetunnus import emo_id

    try:
        from homeassistant.helpers.device_registry import async_entries_for_parent_device as lapset
    except ImportError:                    # vanha HA: alilaitteita ei ole
        lapset = None
    osat = {d.id: d for d in (lapset(dr, laite_id) if lapset is not None else ())}
    for d in kaikki_laitteet(hass, dr):
        if emo_id(d) == laite_id:
            osat.setdefault(d.id, d)
    return [d for d in osat.values() if entry_id is None or entry_id in laitteen_entryt(d)]


def _vanha(dr):
    laitteet = getattr(dr, "devices", None)
    return list(laitteet.values()) if laitteet is not None else []


def laite_tunnisteella(dr, alue, tunniste):
    """Laite tunnisteella (alue, tunniste) tai None.

    🔴 HA 2026.12: jokainen vanha `async_get_device`-kutsu käy varoitusta varten läpi kaikki ladatut ohjelmat (Raspberryllä kymmeniä millisekunteja)
    silmukassa. Kun kutsuja oli satoja, koko Home Assistant seisoi (koti B 25.12.2026). Uusi `async_get_devices` ei tee sitä.
    Useasta osumasta valitaan alueen oman integraation laite, kuten vanha haku teki: vanha liitostapa on voinut jättää samalla tunnisteella
    nimettömän kaksosen (laiteliitos.py)."""
    haku = getattr(dr, "async_get_devices", None)
    if haku is not None:
        osumat = haku(identifiers={(alue, tunniste)})
        if len(osumat) > 1:
            try:
                for d in osumat:
                    e = dr.hass.config_entries.async_get_entry(d.config_entry_id)
                    if e is not None and e.domain == alue:
                        return d
            except Exception:  # noqa: BLE001  omistajaa ei saatu: ensimmäinen osuma
                return osumat[0]
        return osumat[0] if osumat else None
    return dr.async_get_device(identifiers={(alue, tunniste)})
