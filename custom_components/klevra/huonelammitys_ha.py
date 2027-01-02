"""🌡️ Huonelämmitys, vaihe 1: HA-kääre (Niko 1.1.2027). Laskenta: `huonelammitys.py`. Rajapinta: laskuhelposti `docs/suunnitelmat/huonelammitys-rajapinta.md`.

Kaikki data on kotona: huoneiden lämmöt luetaan Home Assistantin tilastosta (`anturihistoria.hae`, jakso 7pv), huoneen asetukset ja palaute
tallennetaan lisäosan omaan talteen. Palvelin ei tallenna näistä mitään.

🔴 EI OHJAA MITÄÄN: tässä tiedostossa ei ole yhtään palvelukutsua. Ainoat kirjoitukset menevät omaan talteen (`klevra.huonelammitys`).
🔴 Palautteen antajasta ei tallenneta nimeä eikä tiliä: kutsujan antama tunniste suolataan kodin omalla satunnaisella suolalla ja tiivistetään,
   ja talteen jää vain kodin sisäinen satunnainen merkki, joka kertoo «eri henkilö».
"""
from __future__ import annotations

import hashlib
import secrets
import time

from homeassistant.helpers.storage import Store

from . import huonelammitys as H

HUONELAMMITYS_AVAIN = "klevra_huonelammitys"
HUONEITA_ENINTAAN = 60
#: Näytön tuoreusraja on sama kuin palvelimen huonelämmössä (lampotilat.js VANHENEMIS_MIN): paikalliset radiot raportoivat harvoin (paristoanturi voi olla
#: hiljaa tunteja) → 12 h, muut → 3 h. `last_reported` päivittyy myös silloin, kun arvo ei muutu.
PAIKALLISET = ("zha", "zwave_js", "matter", "zigbee2mqtt", "mqtt", "homey", "deconz", "hue", "thread")
LUKEMA_VANHENEE_S = {"paikallinen": 12 * 3600, "muu": 3 * 3600}
#: Palautteen lämmöksi kelpaa vain näin tuore lukema, integraatiosta riippumatta. Vanhemmalla lukemalla palaute tallentuu ilman lämpöä.
PALAUTTEEN_LAMPO_S = 3 * 3600
#: Palaute hylätään, jos painallushetki on tätä vanhempi (tehtävä ehti kotiin myöhässä) tai selvästi tulevaisuudessa.
PALAUTE_MYOHASSA_S = 120
AVAUTUMA_ATTR = ("pi_heating_demand", "valve_position", "valve_opening_degree")
LATTIA_ATTR = ("floor_temperature", "external_temperature_floor")


class HuonelammitysHallinta:
    def __init__(self, hass):
        self.hass = hass
        self._varasto = Store(hass, 1, "klevra.huonelammitys")
        self.d = {"asetukset": {}, "palautteet": [], "anturit": {}, "huoneet": [], "suola": "", "antajat": {}}

    async def lataa(self):
        d = await self._varasto.async_load()
        if isinstance(d, dict):
            for k, oletus in (("asetukset", {}), ("palautteet", []), ("anturit", {}), ("huoneet", []), ("antajat", {})):
                self.d[k] = d.get(k) if isinstance(d.get(k), type(oletus)) else oletus
            self.d["suola"] = d.get("suola") if isinstance(d.get("suola"), str) else ""

    async def _talleta(self):
        await self._varasto.async_save(self.d)

    # ── luku ──
    def _alusta(self, eid):
        """Entiteetin integraatio rekisteristä tai None. Tuntematon kohdellaan kuten «muu» (tiukempi raja)."""
        try:
            from homeassistant.helpers import entity_registry

            r = entity_registry.async_get(self.hass).async_get(eid)
            return str(r.platform).lower() if r is not None and r.platform else None
        except Exception:  # noqa: BLE001 — rekisteri ei käytettävissä
            return None

    def _lukema(self, eid, raja_s=None):
        """Anturin lämpö nyt: (tila, lämpö, aikaleima). Ei yhteyttä, ei lukua tai liian vanha → lämpö None (vanha lukema ei ole nykyinen).
        `raja_s`: kiinteä ikäraja (palaute); ilman sitä näytön raja integraation mukaan: paikallinen radio 12 h, muu 3 h."""
        s = self.hass.states.get(eid) if isinstance(eid, str) and eid else None
        if s is None:
            return "ei_mittausta", None, None
        try:
            c = float(s.state)
        except (TypeError, ValueError):
            return "ei_yhteytta", None, None
        if c != c or c < -40 or c > 60:
            return "ei_yhteytta", None, None
        if raja_s is None:
            raja_s = LUKEMA_VANHENEE_S["paikallinen" if self._alusta(eid) in PAIKALLISET else "muu"]
        aika = getattr(s, "last_reported", None) or getattr(s, "last_updated", None)
        try:
            ika = time.time() - aika.timestamp()
        except (AttributeError, TypeError, ValueError):
            return "ei_yhteytta", None, None          # ikää ei tiedetä: ei esitetä tuoreena
        if ika > raja_s:
            return "ei_yhteytta", None, None          # vanha lukema ei ole nykyinen lämpö
        return "mitattu", round(c, 1), aika.isoformat()

    def _laitteet(self, lista):
        """Kutsujan antamat huoneen lämmityslaitteet (entity_id) → tosiasiat tilan attribuuteista. Nimeä ei lueta."""
        ulos = []
        for eid in (lista if isinstance(lista, list) else [])[:20]:
            s = self.hass.states.get(eid) if isinstance(eid, str) else None
            if s is None or not eid.startswith("climate."):
                continue
            at = s.attributes or {}
            ulos.append({"domain": "climate", "avautuma": any(k in at for k in AVAUTUMA_ATTR), "lattia_anturi": any(k in at for k in LATTIA_ATTR),
                         "teho_w": at.get("power") if isinstance(at.get("power"), (int, float)) and not isinstance(at.get("power"), bool) else None})
        return ulos

    def _piirit(self):
        from .lampopiiri import LAMPOPIIRI_AVAIN

        o = self.hass.data.get(LAMPOPIIRI_AVAIN)
        piirit = getattr(getattr(o, "j", None), "piirit", None)
        return [{"id": p.get("id"), "nimi": p.get("nimi"), "anturi": p.get("anturi"), "toimilaji": p.get("toimilaji"), "kaytossa": p.get("kaytossa") is True}
                for p in (piirit.values() if isinstance(piirit, dict) else []) if isinstance(p, dict)]

    async def tila(self, tiedot, sallittu=None):
        """Koko näkymä. `tiedot.huoneet`: [{huone, anturi (sensor.*), laitteet [climate.*]}] kutsujalta (sovelluksen oma huonejako); `tiedot.ilmanvaihto` valinnainen.
        `sallittu(entity_id)`: jaetun kodin rajaus; rajattu anturi jää pois. Vain luku, paitsi että huoneen anturi muistetaan palautetta varten."""
        from . import anturihistoria

        huoneet, historiat, anturit = [], {}, {}
        for h in (tiedot.get("huoneet") if isinstance(tiedot.get("huoneet"), list) else [])[:HUONEITA_ENINTAAN]:
            nimi = h.get("huone") if isinstance(h, dict) else None
            if not isinstance(nimi, str) or not nimi.strip():
                continue
            nimi = nimi.strip()[:80]
            eid = h.get("anturi") if isinstance(h.get("anturi"), str) and h["anturi"].startswith("sensor.") else None
            if eid and sallittu is not None and not sallittu(eid):
                eid = None
            tila, lampo, aika = self._lukema(eid)
            huoneet.append({"huone": nimi, "tila": tila, "lampo_c": lampo, "aikaleima": aika, "anturi": eid, "laitteet": self._laitteet(h.get("laitteet"))})
            if eid:
                anturit[nimi] = eid
                try:
                    r = await anturihistoria.hae(self.hass, eid, "7pv")
                    historiat[nimi] = r.get("pisteet") if r.get("laji") == "mittaus" else []
                except Exception:  # noqa: BLE001 — tilasto puuttuu: huone näkyy ilman tunteja, ei kaadu
                    historiat[nimi] = []
        nimet = [h["huone"] for h in huoneet]
        if sallittu is None and (anturit != self.d["anturit"] or nimet != self.d["huoneet"]):
            self.d["anturit"], self.d["huoneet"] = anturit, nimet      # omistajan viimeisin huonejako: sen ulkopuoliset asetukset saa siivota
            await self._talleta()
        ilma = tiedot.get("ilmanvaihto") if isinstance(tiedot.get("ilmanvaihto"), dict) else None
        return H.koosta(huoneet, asetukset=self.d["asetukset"], historiat=historiat, palautteet=self.d["palautteet"], piirit=self._piirit(), ilma=ilma, nyt=time.time())

    # ── kirjoitus vain omaan talteen ──
    async def huone(self, tiedot):
        p = H.puhdista_huone(tiedot)
        if not p["ok"]:
            return p
        a = p["arvot"]
        # Huone nimettiin uudelleen: asetukset, palaute ja anturi siirtyvät uudelle nimelle, vanha nimi poistuu.
        ed = tiedot.get("vanha_nimi").strip()[:80] if isinstance(tiedot.get("vanha_nimi"), str) else ""
        if ed and ed != a["huone"] and ed in self.d["asetukset"] and a["huone"] not in self.d["asetukset"]:
            self.d["asetukset"][a["huone"]] = self.d["asetukset"].pop(ed)
            for x in self.d["palautteet"]:
                if x.get("huone") == ed:
                    x["huone"] = a["huone"]
            if ed in self.d["anturit"]:
                self.d["anturit"][a["huone"]] = self.d["anturit"].pop(ed)
            self.d["huoneet"] = [a["huone"] if x == ed else x for x in self.d["huoneet"]]      # muuten siivous poistaisi juuri nimetyn huoneen
        if a["huone"] not in self.d["asetukset"] and len(self.d["asetukset"]) >= HUONEITA_ENINTAAN:
            # Täynnä: siivotaan huoneet, joita omistajan viimeisimmässä huonejaossa ei enää ole (poistettu tai nimetty uudelleen muualla).
            nyky = set(self.d["huoneet"])
            if nyky:
                self.d["asetukset"] = {k: v for k, v in self.d["asetukset"].items() if k in nyky}
            if len(self.d["asetukset"]) >= HUONEITA_ENINTAAN:
                return {"ok": False, "syy": "huoneita_liikaa"}
        vanha = dict(self.d["asetukset"].get(a["huone"]) or {})
        for k in ("lattia", "lammitystapa", "tavoite_c", "kaytto"):
            if k in a:
                vanha[k] = a[k]
        self.d["asetukset"][a["huone"]] = vanha
        await self._talleta()
        return {"ok": True, "huone": {"huone": a["huone"], "lattia": vanha.get("lattia"), "lammitystapa": vanha.get("lammitystapa"), "tavoite_c": vanha.get("tavoite_c"), "kaytto": vanha.get("kaytto")}}

    def _antaja(self, raaka):
        """Kutsujan tunniste → kodin sisäinen satunnainen merkki. Talteen ei jää nimeä, tiliä eikä itse tunnistetta."""
        if not isinstance(raaka, str) or not raaka:
            return ""
        if not self.d["suola"]:
            self.d["suola"] = secrets.token_hex(16)
        avain = hashlib.sha256((self.d["suola"] + raaka).encode()).hexdigest()[:24]
        if avain not in self.d["antajat"]:
            if len(self.d["antajat"]) >= 50:
                return "muu"
            self.d["antajat"][avain] = secrets.token_hex(4)
        return self.d["antajat"][avain]

    async def palaute(self, tiedot):
        huone = tiedot.get("huone").strip()[:80] if isinstance(tiedot.get("huone"), str) else ""
        nyt = time.time()
        aika = tiedot.get("aika")
        if aika is not None:
            # Painallushetki palvelimelta: myöhässä perille tullut palaute hylätään, ettei se kirjaudu väärään aikaan ja lämpöön.
            if isinstance(aika, bool) or not isinstance(aika, (int, float)) or nyt - aika > PALAUTE_MYOHASSA_S or aika - nyt > PALAUTE_MYOHASSA_S:
                return {"ok": False, "syy": "palaute_vanhentunut"}
        _, lampo, _ = self._lukema(self.d["anturit"].get(huone), PALAUTTEEN_LAMPO_S)      # yli 3 h vanha lukema: palaute tallentuu ilman lämpöä
        r = H.lisaa_palaute(self.d["palautteet"], tiedot, lampo, nyt, self._antaja(tiedot.get("antaja")))
        if not r["ok"]:
            return r
        self.d["palautteet"] = r["lista"]
        await self._talleta()
        ulos = {"ok": True, "kuittaus": H.kuittaus(tiedot.get("laji"), self.d["asetukset"].get(huone) or {})}
        if r.get("jo"):
            ulos["jo"] = True
        return ulos
