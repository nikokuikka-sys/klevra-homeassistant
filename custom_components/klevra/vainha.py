"""Klevran omat entiteetit, jotka ovat vain Home Assistantin käyttäjälle eivätkä lähde sovelluksen laitteiksi (Pääkoodari 2, 25.12.2026).

🔴 Tunnistus entiteettirekisteristä, ei attribuutista: Home Assistant jättää lisäattribuutit pois, kun entiteetti on poissa, ja kirjoittaa saman
poissa-tilan jokaisessa käynnistyksessä ennen kuin anturit ovat latautuneet.
"""
from . import autotiedot, nettiyhteys, starlink

TUNNUSTEN_ALUT = ("klevra_laite_", "klevra_tilanteen_ajastus_")
MERKIT = frozenset({"klevra_ajastus", "klevra_mittari"})


def vain_ha(hass, eid, tila=None) -> bool:
    if autotiedot.piilossa(hass, eid):       # 🚗 autosta lähtee vain lataustieto
        return True
    if starlink.piilossa(hass, eid):        # 🛰 antennin sijainti ei lähde kodista
        return True
    if nettiyhteys.piilossa(hass, eid):     # 🌐 kodin julkinen IP-osoite ei lähde kodista
        return True
    if not str(eid).startswith("sensor."):
        return False
    if tila is not None and not MERKIT.isdisjoint(getattr(tila, "attributes", None) or ()):
        return True
    try:
        from homeassistant.helpers import entity_registry

        m = entity_registry.async_get(hass).async_get(eid)
    except Exception:  # noqa: BLE001 — rekisteri puuttuu (testi)
        return False
    return m is not None and m.platform == "klevra" and str(m.unique_id).startswith(TUNNUSTEN_ALUT)
