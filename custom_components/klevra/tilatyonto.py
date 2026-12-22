"""⚡ TILAN TYÖNTÖ HETI (1.65.0, Home 1 16.12.2026: HA:ssa tehty muutos näkyi Klevrassa 5–10 s viiveellä).

Silta lähettää havainnot pääsilmukassa noin 5 s välein. Tämä kuuntelee Home Assistantin `state_changed`-tapahtumia ja työntää
ohjattavan laitteen muutoksen Klevraan heti (`Klevrasilta.laheta_heti`), mutta rajatusti:
  · heti: ohjattavat domainit, liike- ja läsnäolotunnistimet (Home 7, Home 1 20.12.2026: «kun liiketunnistin sytyttää valon se ei näy
    sovelluksessa») sekä turvatunnistimet: ovi, ikkuna, vesivuoto, savu, häkä … (Home 1 23.12.2026: muutos näkyi vasta pitkän kyselyn
    päätyttyä, jopa 55 s). Turvatunnistin lähtee jonon ensimmäisenä
  · lämpötila, kosteus, teho ja virta kootusti: enintään yksi työntö 10 s:ssa ja vain merkittävä muutos edelliseen LÄHETETTYYN arvoon (`Arvokooste`)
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
            "alarm_control_panel", "input_boolean", "siren", "vacuum", "lawn_mower",
            "number", "input_number", "select", "input_select")   # säätimet: laturin virran kuittaus (Home 10, testikoti 24.12.2026)
LIIKELUOKAT = ("motion", "occupancy", "presence")   # binary_sensor, jonka muutos työnnetään (muu binary_sensor jää kierrokselle)
TURVALUOKAT = ("door", "window", "opening", "garage_door", "moisture", "smoke", "gas", "carbon_monoxide", "safety", "problem", "tamper",
               "sound", "lock")
# Anturin device_class → (pienin merkittävä muutos, suhteellinen muutos). Teho W:na, lämpötila °C:na (°F-kynnys 1,8-kertainen).
ARVOT = {"temperature": (0.2, 0.0), "humidity": (1.0, 0.0), "power": (20.0, 0.05),
         "current": (1.0, 0.05)}     # vaihevirrat ja laturin virta: 1 A tai 5 %
KERTOIMET = {"mA": 0.001, "kW": 1000.0, "MW": 1_000_000.0, "mW": 0.001, "°F": 1 / 1.8}
ARVO_VALI_S = 10.0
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
        if luokka not in LIIKELUOKAT + TURVALUOKAT:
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


def turva(tila) -> bool:
    """Turvatunnistin (ovi, vuoto, savu …), lukko tai hälytin: menee jonon ohi."""
    eid = str(getattr(tila, "entity_id", "") or "")
    if eid.startswith(("lock.", "alarm_control_panel.")):
        return True
    return eid.startswith("binary_sensor.") and (getattr(tila, "attributes", {}) or {}).get("device_class") in TURVALUOKAT


def _arvo(tila):
    """(luokka, arvo perusyksikössä) tai None, jos tila ei ole seurattava mittaus."""
    if not str(getattr(tila, "entity_id", "") or "").startswith("sensor."):
        return None
    a = getattr(tila, "attributes", {}) or {}
    luokka = a.get("device_class")
    if luokka not in ARVOT:
        return None
    try:
        x = float(tila.state)
    except (TypeError, ValueError):
        return None
    return (luokka, x * KERTOIMET.get(a.get("unit_of_measurement"), 1.0)) if x - x == 0 else None      # nan ja ääretön pois


class Arvokooste:
    """Mittausten kevyt työntö. Vertailu edelliseen lähetettyyn arvoon: hidas nousu ei jää huomaamatta, eikä edestakainen värinä lähetä."""

    def __init__(self, nyt=time.monotonic):
        self._nyt = nyt
        self.pohja: dict[str, float] = {}
        self.odottavat: dict[str, float] = {}      # tulojärjestys: jatkuvasti vaihtuva mittari ei syrjäytä muita
        self.viimeksi = float("-inf")
        self.ajastettu = False

    def tapahtuma(self, vanha, uusi):
        """Viive sekunteina, jos työntö pitää ajastaa (muuten None)."""
        u = _arvo(uusi) if vanha is not None and uusi is not None else None
        if u is None:
            return None
        eid, (luokka, arvo) = uusi.entity_id, u
        if eid not in self.pohja:
            v = _arvo(vanha)
            self.pohja[eid] = v[1] if v else float("inf")          # palasi yhteyteen: ensimmäinen lukema on uutinen
        raja, osuus = ARVOT[luokka]
        pohja = self.pohja[eid]
        if abs(arvo - pohja) < (raja if pohja == float("inf") else max(raja, osuus * abs(pohja))) - 1e-9:
            self.odottavat.pop(eid, None)                          # palasi lähetettyyn arvoon ennen työntöä
            return None
        if eid in self.odottavat or len(self.odottavat) < JONO_MAKS:
            self.odottavat[eid] = arvo
        return self._ajasta()

    def _ajasta(self):
        if self.ajastettu or not self.odottavat:
            return None
        self.ajastettu = True
        return max(KOOSTE_S, ARVO_VALI_S - (self._nyt() - self.viimeksi))

    def pura(self) -> list[str]:
        eidit = list(self.odottavat)[:KERRALLA]
        for e in eidit:
            self.pohja[e] = self.odottavat.pop(e)
        self.ajastettu = False
        if eidit:
            self.viimeksi = self._nyt()
        return eidit

    def jatka(self):
        """Jonoa jäi: seuraava purku ARVO_VALI_S päähän."""
        return self._ajasta()


class Tyonto:
    """Kooste ja tahti. `tapahtuma` palauttaa viiveen sekunteina, jos uusi työntö pitää ajastaa (muuten None)."""

    def __init__(self, nyt=time.monotonic):
        self._nyt = nyt
        self.odottavat: set[str] = set()
        self.turva: set[str] = set()
        self.viimeksi = float("-inf")
        self.ajastettu = False

    def tapahtuma(self, eid: str, turva: bool = False):
        if turva or len(self.odottavat) < JONO_MAKS:      # turvatunnistin mahtuu aina
            self.odottavat.add(eid)
        if turva:
            self.turva.add(eid)
        if self.ajastettu:
            return None
        self.ajastettu = True
        return max(KOOSTE_S, VALI_S - (self._nyt() - self.viimeksi))

    def pura(self) -> list[str]:
        """Työnnettävät (enintään KERRALLA). Jos jonoon jää, kutsuja ajastaa uuden purun VALI_S päähän (`jatka`)."""
        eidit = sorted(self.odottavat, key=lambda e: (e not in self.turva, e))[:KERRALLA]
        self.odottavat.difference_update(eidit)
        self.turva.difference_update(eidit)
        self.viimeksi = self._nyt()
        self.ajastettu = False
        return eidit

    def jatka(self):
        """Jonoa jäi: seuraava purku VALI_S päähän (None, jos jono on tyhjä tai purku on jo ajastettu)."""
        if not self.odottavat or self.ajastettu:
            return None
        self.ajastettu = True
        return VALI_S


__all__ = ["ARVOT", "ARVO_VALI_S", "Arvokooste", "DOMAINIT", "LIIKELUOKAT", "TURVALUOKAT", "turva", "AVAIMET", "KOOSTE_S", "VALI_S", "KERRALLA", "merkittava", "Tyonto"]
