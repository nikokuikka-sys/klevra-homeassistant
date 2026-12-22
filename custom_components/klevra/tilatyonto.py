"""⚡ TILAN TYÖNTÖ HETI (1.65.0, Home 1 16.12.2026: HA:ssa tehty muutos näkyi Klevrassa 5–10 s viiveellä).

Silta lähettää havainnot pääsilmukassa noin 5 s välein. Tämä kuuntelee Home Assistantin `state_changed`-tapahtumia ja työntää
ohjattavan laitteen muutoksen Klevraan heti (`Klevrasilta.laheta_heti`), mutta rajatusti:
  · vain ohjattavat domainit (ei sensor: tehoanturit päivittyvät sekunnin välein) sekä liike- ja läsnäolotunnistimet
    (binary_sensor, device_class motion/occupancy/presence; Home 7, Home 1 20.12.2026: «kun liiketunnistin sytyttää valon se ei näy sovelluksessa»)
  · ovikellon painallus (event, luokka doorbell tai laji ding/doorbell; Niko 22.12.2026: «Joku on ovella»). Liiketapahtuma ja kaukosäädin eivät.
  · vain kun tila tai jokin avainattribuutti muuttuu (ei pelkkä aikaleima tai virrankulutus)
  · kooste 0,5 s ja enintään yksi työntö 2 s:ssa, enintään 20 entiteettiä kerralla
  · uusi tai poistuva entiteetti (old/new None) ei käynnistä työntöä: käynnistys tai uudelleenyhteys ei tulvi
Klevran oma ohjaus (laite muuttuu) työnnetään samoin, ja se on toivottua (kuittaus nopeammin). Silmukkaa ei synny: työntö
lähettää vain havaintoja, eikä palvelin anna niistä uusia komentoja.
"""
from __future__ import annotations

import time

DOMAINIT = ("climate", "light", "switch", "cover", "lock", "fan", "media_player", "water_heater", "valve", "humidifier",
            "alarm_control_panel", "input_boolean", "siren", "vacuum", "lawn_mower")
LIIKELUOKAT = ("motion", "occupancy", "presence")   # binary_sensor, jonka muutos työnnetään (muu binary_sensor jää kierrokselle)
OVIKELLOLAJIT = ("ding", "doorbell", "doorbell_press", "doorbell_ring")
AVAIMET = ("temperature", "target_temp_low", "target_temp_high", "hvac_action", "preset_mode", "fan_mode", "swing_mode",
           "brightness", "color_temp_kelvin", "rgb_color", "hs_color", "effect", "current_position", "current_tilt_position",
           "percentage", "preset_modes", "volume_level", "is_volume_muted", "source", "media_title", "operation_mode",
           "humidity", "mode")
KOOSTE_S = 0.5
VALI_S = 2.0
KERRALLA = 20
JONO_MAKS = 200


def merkittava(vanha, uusi) -> bool:
    """Tilanmuutos, joka kannattaa työntää heti. `vanha`/`uusi` ovat HA:n State-olioita (tai None)."""
    if vanha is None or uusi is None:
        return False
    eid = str(getattr(uusi, "entity_id", "") or "")
    domain = eid.split(".", 1)[0]
    if domain == "binary_sensor":
        luokka = (getattr(uusi, "attributes", {}) or {}).get("device_class")
        if luokka not in LIIKELUOKAT:
            return False
    elif domain == "event":
        a = getattr(uusi, "attributes", {}) or {}
        laji = str(a.get("event_type") or "").lower()
        if laji not in OVIKELLOLAJIT and (a.get("device_class") != "doorbell" or "motion" in laji):
            return False
        return getattr(uusi, "state", None) not in ("unavailable", "unknown") and getattr(vanha, "state", None) != getattr(uusi, "state", None)
    elif domain not in DOMAINIT:
        return False
    if getattr(vanha, "state", None) != getattr(uusi, "state", None):
        return True
    va, ua = getattr(vanha, "attributes", {}) or {}, getattr(uusi, "attributes", {}) or {}
    return any(va.get(k) != ua.get(k) for k in AVAIMET)


class Tyonto:
    """Kooste ja tahti. `tapahtuma` palauttaa viiveen sekunteina, jos uusi työntö pitää ajastaa (muuten None)."""

    def __init__(self, nyt=time.monotonic):
        self._nyt = nyt
        self.odottavat: set[str] = set()
        self.viimeksi = float("-inf")
        self.ajastettu = False

    def tapahtuma(self, eid: str):
        if len(self.odottavat) < JONO_MAKS:
            self.odottavat.add(eid)
        if self.ajastettu:
            return None
        self.ajastettu = True
        return max(KOOSTE_S, VALI_S - (self._nyt() - self.viimeksi))

    def pura(self) -> list[str]:
        """Työnnettävät (enintään KERRALLA). Jos jonoon jää, kutsuja ajastaa uuden purun VALI_S päähän (`jatka`)."""
        eidit = sorted(self.odottavat)[:KERRALLA]
        self.odottavat.difference_update(eidit)
        self.viimeksi = self._nyt()
        self.ajastettu = False
        return eidit

    def jatka(self):
        """Jonoa jäi: seuraava purku VALI_S päähän (None, jos jono on tyhjä tai purku on jo ajastettu)."""
        if not self.odottavat or self.ajastettu:
            return None
        self.ajastettu = True
        return VALI_S


__all__ = ["DOMAINIT", "LIIKELUOKAT", "AVAIMET", "KOOSTE_S", "VALI_S", "KERRALLA", "merkittava", "Tyonto"]
