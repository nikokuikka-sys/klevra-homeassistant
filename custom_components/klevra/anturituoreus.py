"""Milloin anturi on viimeksi kuultu (Niko 30.12.2026: oppiva puhallin seurasi 17 tuntia lukemaa, jota kukaan ei enää lähettänyt).

🔴 Bluetooth-anturi (esim. Shelly BLU H&T) lähettää lukeman ilmaan, eikä Home Assistant huomaa, jos kukaan ei enää välitä sitä: nukkuvaksi merkityn
BTHome-anturin viimeinen arvo pysyy voimassa, ja uudelleenkäynnistys palauttaa sen tuoreen näköisenä (`last_reported` = käynnistyshetki). Tila ei
myöskään päivity, kun arvo ei muutu. Siksi aika luetaan Bluetoothin omasta kirjanpidosta: milloin laitteen lähetys on viimeksi kuultu.
"""
import time

from .laitetunnus import laitekentta

#: Integraatiot, joiden laite vain lähettää ilmaan. Shelly-releelläkin on Bluetooth-osoite, joten osoite yksin ei riitä.
BLE = frozenset({"bthome", "govee_ble", "inkbird", "qingping", "ruuvitag_ble", "sensorpro", "sensorpush", "switchbot", "thermobeacon", "thermopro", "xiaomi_ble"})
#: BLU H&T lähettää minuutin välein (Shellyn ohje), joten 15 peräkkäistä puuttuu. Sama raja kuin oppiva.ANTURIKATKO_S.
BLE_VANHA_S = 15 * 60
#: Muun anturin aika kertoo vain muutoksesta: MQTT ei päivitä sitä, kun arvo on sama, ja paristoinen WiFi-anturi voi nukkua 12 tuntia. Kolme
#: vuorokautta täysin samaa lukemaa on jo jumissa.
MUU_VANHA_S = 3 * 24 * 3600
AVAIN = "klevra_anturituoreus"
_kello = time.monotonic      # Bluetoothin aikaleimat ovat tätä kelloa


def aloita(hass):
    """Muisti ja seurannan alku. Integraation uudelleenlataus ei aloita alusta."""
    return hass.data.setdefault(AVAIN, {"alku": _kello(), "kuultu": {}})


def seurattu(hass):
    """Sekunteja seurannan alusta."""
    return _kello() - aloita(hass)["alku"]


def _osoite(hass, eid):
    """Lähettävän anturin Bluetooth-osoite tai None (muu anturi)."""
    try:
        from homeassistant.helpers import device_registry, entity_registry
    except ImportError:      # testin tynkä
        return None

    r = entity_registry.async_get(hass).async_get(eid)
    if r is None or r.platform not in BLE or not r.device_id:
        return None
    laite = device_registry.async_get(hass).async_get(r.device_id)
    return next((c[1].upper() for c in laitekentta(laite, "connections") or () if c[0] == "bluetooth"), None)


def _ble_ika(hass, osoite):
    """Sekunteja viimeisestä kuullusta lähetyksestä; None = Bluetooth ei tunne laitetta nyt."""
    from homeassistant.components import bluetooth

    tieto = bluetooth.async_last_service_info(hass, osoite, connectable=False)
    return None if tieto is None else max(0.0, _kello() - tieto.time)


def lue(hass, eid):
    """{"ika_s", "vahintaan", "ble", "vanha"} tai None, kun anturia ei ole. `vahintaan` = tarkkaa hetkeä ei tiedetä, ikä on alaraja."""
    tila = hass.states.get(eid) if eid else None
    if tila is None:
        return None
    osoite = _osoite(hass, eid)
    if osoite is None:
        aika = getattr(tila, "last_reported", None) or getattr(tila, "last_updated", None)
        ika = max(0.0, time.time() - aika.timestamp()) if aika is not None else 0.0
        return {"ika_s": ika, "vahintaan": False, "ble": False, "vanha": ika > MUU_VANHA_S}
    muisti = aloita(hass)
    try:
        ika = _ble_ika(hass, osoite)
    except Exception:  # noqa: BLE001 — Bluetooth ei ole käytössä: kukaan ei kuule anturia
        ika = None
    nyt = _kello()
    # 🔴 Oman sovittimen muistista ladattu lähetys saa ajakseen Home Assistantin käynnistyksen: vain seurannan aikana kuultu lasketaan.
    if ika is not None and nyt - ika > muisti["alku"]:
        muisti["kuultu"][osoite] = max(muisti["kuultu"].get(osoite, 0.0), nyt - ika)
    kuultu = muisti["kuultu"].get(osoite)
    ika = nyt - (muisti["alku"] if kuultu is None else kuultu)
    # Ei kertaakaan kuultu käynnistyksen jälkeen: arvo on palautettu edellisestä ajosta, joten se ei kelpaa hetkeäkään.
    return {"ika_s": ika, "vahintaan": kuultu is None, "ble": True, "vanha": kuultu is None or ika > BLE_VANHA_S}


def tuore(hass, eid):
    """Saako lukemalla ohjata."""
    t = lue(hass, eid)
    return t is not None and not t["vanha"]


def ei_kuulu(t):
    """Onko anturi ollut hiljaa niin kauan, että siitä kerrotaan. Käynnistyksen jälkeen annetaan aika ensimmäiselle lähetykselle."""
    return t is not None and t["vanha"] and t["ika_s"] > (BLE_VANHA_S if t["ble"] else MUU_VANHA_S)


def kuultu(hass, eid):
    """Bluetooth-lämpö- tai kosteusanturin kuuluvuus palvelimelle: {"ika_s", "palautettu"}; muille None. Laitteen kaikki entiteetit kertovat saman.

    `palautettu` = lähetystä ei ole kuultu Home Assistantin käynnistyksen jälkeen: arvo on edellisestä ajosta, ja `ika_s` on alaraja."""
    from homeassistant.helpers import entity_registry

    er = entity_registry.async_get(hass)
    r = er.async_get(eid)
    if r is None or r.platform not in BLE or not r.device_id:
        return None
    luokat = {(s.attributes.get("device_class") if (s := hass.states.get(e.entity_id)) is not None else None)
              for e in entity_registry.async_entries_for_device(er, r.device_id)}
    if not luokat & {"humidity", "temperature"}:
        return None      # ovi- tai liikeanturi lähettää vain tapahtumasta: hiljaisuus on sille tavallista
    t = lue(hass, eid)
    return {"ika_s": round(t["ika_s"], 1), "palautettu": t["vahintaan"]} if t is not None else None
