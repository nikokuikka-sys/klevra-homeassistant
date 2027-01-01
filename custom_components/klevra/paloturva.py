"""🔥 Paloturva ja vesivuoto kotona (1.59.0). Säännöt: paloturvasaannot.py.

Kuuntelee kaikkia binary_sensor-muutoksia (myös myöhemmin lisättyjä varoittimia) ja toteuttaa sääntöjen toimet:
kuulutus kaiuttimiin (tts), valot 100 %, ilmanvaihto ja puhaltimet pois, ilmoitukset, varoittimen oma hiljennys
ja vesiventtiili. Tila tallennetaan `.storage/klevra.paloturva`-varastoon, joten uudelleenkäynnistys kesken hälytyksen
jatkaa siitä. Kaikki ajetaan kodissa: toimii nettikatkossa (vain puhelinilmoitus tarvitsee internetin).

Tapahtumat Home Assistantiin (omat automaatiot): `klevra_palohalytys`, `klevra_palohalytys_kuitattu`,
`klevra_palohalytys_ohi`, `klevra_vesi_suljettu`, `klevra_vuotokuulutus` (toistuu), `klevra_vuotokuulutus_ohi`. Paikallinen kuittaus: palvelu `klevra.palo_kuittaa`,
tapahtuma `klevra_palo_kuittaa` tai lähiverkon `palo_kuittaa` (lahi.py).
"""
from datetime import timedelta
import asyncio
import itertools
import logging
import time

from homeassistant.core import callback
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.storage import Store

from . import autotiedot
from .halytystasot import Halytystasot
from .palotelevisio import Palotelevisio
from .paloturvasaannot import (
    PALO_LUOKAT, VUOTO_LUOKAT, Paloturva, PaloVirhe, hiljennys, onko_testi, testikuulutus, valitse_kaiuttimet, valitse_puhe, vesikuulutus,
    zwave_luokitus,
    valitse_venttiili,
)
from .radiotauko import Radiotauko

_LOGGER = logging.getLogger(__name__)
PALOTURVA_AVAIN = "klevra_paloturva"
ILMANVAIHTO_DOMAINIT = ("fan",)
# 🚰 Kuinka kauan sulun kuittausta (venttiilin tila «kiinni») odotetaan, ennen kuin asukas saa ilmoituksen, ettei sulkua
# kuitattu. LK:n moottori liikkuu 10–30 s, ja pilvi raportoi viiveellä (Home 1 19.12.2026).
SULKU_KUITTAUS_S = 120
SULKU_KUITTAUS_VALI_S = 5
# 🔊 Kaiutinlisäosa. Hälytysääni lähtee heti, puhe perään. Jos ääni ei ala SUORA_VARA_S sekunnissa, samat kaiuttimet saavat
# kuulutuksen Home Assistantista: kaksi ääntä on parempi kuin ei yhtään.
SUORA_VARA_S = 2
SUORA_PUHE_S = 10              # puheen teko palossa: hälytysääni soi jo
SUORA_UUSINNAT = 2             # kaiuttimille, joihin ei ole muuta reittiä
SUORA_VALI_S = 1
TASO_RAJA_S = 1                # puhe odottaa voimakkuuden asetusta ja ryhmästä irrottamista enintään tämän
TASO_VALI_S = 0.05
PUHE_RAJA_S = 60               # vastaamaton kuulutus: soitin saa seuraavan silti
KERRAN_ODOTUS_S = 15           # kuittauksen kuulutus odottaa hälytyksen viimeistä kuulutusta enintään tämän
SUORA_RAJA_S = 12              # kokeilukuulutus kokonaan
PALOAANET = {"savu": "palo_savu", "haka": "palo_haka", "kaasu": "palo_kaasu"}      # äänitetyt kuulutukset kaiutinlisäosassa
TAPAHTUMAN_AANI = {"palo_testi": "palovaroitin_testi"}
TAPAHTUMA_VIIVE_S = 3          # lisäosa ehtii päättää hälytyksen: sen aikana muu kuulutus ei soi
VESI_TASO = 80                 # vesivuodon kuulutuksen voimakkuus, enintään paloturvan asetus
KERRAN_TASO, KERRAN_PAIVA = 60, 70          # kello 7–22 vähintään sama kuin tavallinen kuulutus lisäosassa (kuulutus.py LAJIT)
# Kerran kuittauksen jälkeen. 🔴 Kuitattu ei väitä vaaran olevan ohi. Samat tekstit kuin lisäosan luettelossa.
KERRAN = {"halytys_kuitattu": "Huomio. Hälytys on kuitattu. Varmistakaa, että tilanne on turvallinen.",
          "halytys_ohi": "Huomio. Hälytys on päättynyt. Anturit eivät enää havaitse vaaraa."}
_juokseva = itertools.count(1)


def _tunti():
    from homeassistant.util import dt

    return dt.now().hour


def _kerran_taso():
    return KERRAN_PAIVA if 7 <= _tunti() < 22 else KERRAN_TASO
SIIVOUS_S = 60      # näin usein katsotaan, poistettiinko kuitattu varoitin tai otettiinko se pois käytöstä


class PaloturvaHallinta:
    def __init__(self, hass):
        self.hass = hass
        self._varasto = Store(hass, 1, "klevra.paloturva")
        self.p = Paloturva()
        self.ilmoitukset = []          # Klevraan lähtevät (silta poimii havaintokutsuun tai lähettää heti)
        self._purut = []
        self._ennen = {}               # ilmanvaihdon tilat ennen hälytystä (palautus)
        self.tasot = Halytystasot(hass, self._kutsu)      # soittimien omat tasot ja ryhmät, kunnes ne on palautettu ja tarkistettu
        self._puhuvat, self._odottaa = {}, {}              # Music Assistantin soitin → kesken oleva kuulutus (aika, tunnus) / uusin odottava kuulutus
        self._puhe_n = 0               # kasvaa, kun hälytyksen kuulutukset loppuvat: odottava kuulutus ei enää soi
        self._suora_n = 0              # kasvaa, kun hälytys loppuu: kesken jäänyt kaiutinlisäosan kuulutus ei enää soi
        self._varalla = set()          # lisäosan kaiuttimet, joihin kuulutettiin Home Assistantista, koska lisäosa ei soittanut
        self._suora_virhe = False      # lisäosa ei vastannut viimeksi: samat kaiuttimet kuulutetaan heti Home Assistantista
        self._vesi_n = 0               # kasvaa, kun vesivuodon kuulutus loppuu
        self._kerran_n = 0             # vain viimeisin kuittauksen kuulutus soi
        self._vesiaani = (None, None)
        self._siivottu = None          # None = Home Assistant ei ole vielä käynnissä, joten puuttuva tila ei kerro mitään
        self._puheaani = (None, None)  # (teksti, WAV): toisto lähtee kerralla
        self.viimeisin_virhe = None
        self.tv = Palotelevisio(hass, self)
        self.radio = Radiotauko(hass)  # hälytys pysäyttää radion, eikä radio jatku itsestään

    # ── Varasto ja kuuntelu ──────────────────────────────────────────────────

    async def lataa(self):
        d = await self._varasto.async_load() or {}
        self.p = Paloturva(d)
        self._ennen = d.get("ennen") if isinstance(d.get("ennen"), dict) else {}
        self.tv.lataa(d.get("televisiot_tila"))
        self.tasot.lataa(d.get("soittimet_tila"))
        self._kuuntele()

    async def tallenna(self):
        await self._varasto.async_save({**self.p.talteen(), "ennen": self._ennen, "televisiot_tila": self.tv.talteen(), "soittimet_tila": self.tasot.talteen()})

    def lopeta(self):
        for p in self._purut:
            p()
        self._purut = []

    def _kuuntele(self):
        self.lopeta()
        self._purut.append(self.hass.bus.async_listen("state_changed", self._muuttui))
        self._purut.append(self.hass.bus.async_listen("klevra_palo_kuittaa", self._kuittaa_tapahtumasta))
        # 🔔 Z-Wave-varoittimen Notification CC -tapahtumat (testi, savu ilman smoke-anturia, idle) [Fibaro FGSD-002, 16.12.2026]
        self._purut.append(self.hass.bus.async_listen("zwave_js_notification", self._zwave))
        self._purut.append(self.hass.bus.async_listen("call_service", self._palvelukutsu))
        self._purut.append(async_track_time_interval(self.hass, self._sekunti, timedelta(seconds=1)))

    @callback
    def aloita(self, _e=None):
        """Kun HA on käynnissä: tarkista nykytilat (uudelleenkäynnistys kesken hälytyksen tai savua jo nyt)."""
        nyt = time.time()
        paalla = {t.entity_id for t in self.varoittimet_tilat() if t.state == "on"}
        toimet = []
        for eid in list(self.p.laukaisijat) + sorted(self.p.kuitatut):
            t = self.hass.states.get(eid)
            if t is not None and t.state == "off":
                toimet += self.p.savu(eid, False, nyt)
        toimet += self._siivoa_kuitatut(nyt)
        for eid in sorted(paalla):
            toimet += self.p.savu(eid, True, nyt, self.huone(eid), self.laji(eid))
        for eid in list(self.p.vuodot):
            t = self.hass.states.get(eid)
            if t is not None and t.state == "off":
                toimet += self.p.vuoto(eid, False, nyt)
        if toimet:
            self._toimi(toimet)
            self.hass.async_create_task(self.tallenna())
        self.tv.ohi()                 # hälytys päättyi ennen uudelleenkäynnistystä, mutta televisio jäi palauttamatta

    def _poistettu(self, eid):
        """Laite on poistettu Home Assistantista tai otettu siellä pois käytöstä (`disabled_by`): se ei enää kerro tilaansa.
        Tavoittamaton ei ole poistettu: sillä on tila «unavailable» tai käytössä oleva rivi rekisterissä."""
        t = self.hass.states.get(eid)
        if t is not None and t.state in ("on", "off"):
            return False
        er, dr, _ar = self._rek()
        if er is None:
            return t is None
        if eid.startswith("zwave_js."):                 # varoitin ilman savuanturia: tunnus on laitteen, eikä sillä ole tilaa
            laite = eid.split(".", 1)[1]
            if laite.isdigit():                         # pelkkä solmun numero ei kerro laitetta
                return False
            rivi = dr.async_get(laite)
        else:
            rivi = er.async_get(eid)
            if rivi is None and t is not None:          # anturi ilman rekisteririviä (esim. YAML): tila kertoo, että se on olemassa
                return False
        return rivi is None or bool(getattr(rivi, "disabled_by", None))

    def _ei_palaudu(self, eid):
        """Kuitattua varoitinta ei odoteta: se on poistettu, tai paloturva on pois ja varoitin tavoittamaton."""
        return self._poistettu(eid) or (not self.p.asetukset["kaytossa"] and self._tavoittamaton(eid))

    def _tavoittamaton(self, eid):
        """Anturi ei juuri nyt kerro tilaansa. 🔴 Z-Wave-laite ilman savuanturia (`zwave_js.<laite>`) ei näy varoitinluettelossa, mutta se ei
        tee siitä tavoittamatonta: laitteen omat entiteetit ratkaisevat, ja epäselvä on tavoitettavissa."""
        if self._poistettu(eid):
            return True
        if not eid.startswith("zwave_js."):
            t = self.hass.states.get(eid)
            return t is None or t.state not in ("on", "off")
        tilat = [self.hass.states.get(x["entity_id"]) for x in self._laite_entiteetit(eid.split(".", 1)[1])]
        # Painike toimii myös kuolleelle laitteelle, joten sen tila ei kerro yhteydestä.
        tilat = [t.state for t in tilat if t is not None and not t.entity_id.startswith("button.")]
        return "dead" in tilat or bool(tilat) and set(tilat) == {"unavailable"}

    def _halyttajat_poissa(self):
        """Jokainen kuittaamattoman hälytyksen anturi on tavoittamaton. Normaaliksi palannut on tavoitettavissa: sen hälytys kuitataan."""
        kaikki = [*self.p.laukaisijat, *self.p.vuodot]
        return bool(kaikki) and all(self._tavoittamaton(e) for e in kaikki)

    def _siivoa_kuitatut(self, nyt):
        """Kuitattu varoitin, joka ei enää kerro palautumistaan: ilman tätä ilmanvaihto jäisi pois päältä."""
        self._siivottu = nyt
        return self.p.unohda([e for e in sorted(self.p.kuitatut) if self._ei_palaudu(e)], nyt)

    # ── Laitteet ─────────────────────────────────────────────────────────────

    def _rek(self):
        try:
            from homeassistant.helpers import area_registry, device_registry, entity_registry

            return entity_registry.async_get(self.hass), device_registry.async_get(self.hass), area_registry.async_get(self.hass)
        except Exception:  # noqa: BLE001 — testit ja vanha HA: ilman rekistereitä
            return None, None, None

    def nimi(self, eid):
        t = self.hass.states.get(eid) if eid else None
        return (t.attributes.get("friendly_name") if t else None) or eid or "anturi"

    def huone(self, eid):
        er, dr, ar = self._rek()
        try:
            r = er.async_get(eid) if er is not None else None
            alue = r.area_id if r is not None else None
            if not alue and r is not None and r.device_id and dr is not None:
                laite = dr.async_get(r.device_id)
                alue = laite.area_id if laite is not None else None
            a = ar.async_get_area(alue) if alue and ar is not None else None
            if a is not None:
                return a.name
        except Exception:  # noqa: BLE001
            pass
        return None

    def _laitteen_entiteetit(self, eid):
        er, _dr, _ar = self._rek()
        try:
            r = er.async_get(eid) if er is not None else None
            if r is None or not r.device_id:
                return []
        except Exception:  # noqa: BLE001
            return []
        return self._laite_entiteetit(r.device_id)

    def _laite_entiteetit(self, device_id):
        er, _dr, _ar = self._rek()
        try:
            if er is None or not device_id:
                return []
            from homeassistant.helpers import entity_registry

            ulos = []
            for m in entity_registry.async_entries_for_device(er, device_id):
                t = self.hass.states.get(m.entity_id)
                ulos.append({"entity_id": m.entity_id, "nimi": (t.attributes.get("friendly_name") if t else None) or m.original_name or "",
                             "options": (t.attributes.get("options") if t else None) or [],
                             "device_class": (t.attributes.get("device_class") if t else None)})
            return ulos
        except Exception:  # noqa: BLE001
            return []

    def _laite_kuvaus(self, device_id):
        """(nimi, huone) laitteelle (Z-Wave-tapahtuma tuo vain device_id:n)."""
        _er, dr, ar = self._rek()
        try:
            d = dr.async_get(device_id) if dr is not None and device_id else None
            if d is None:
                return None, None
            a = ar.async_get_area(d.area_id) if d.area_id and ar is not None else None
            return (d.name_by_user or d.name), (a.name if a is not None else None)
        except Exception:  # noqa: BLE001
            return None, None

    def _varoitin(self, entiteetit):
        """Laitteen palovaroitin-anturi (binary_sensor, luokka smoke/gas/carbon_monoxide) tai None."""
        for e in entiteetit:
            t = self.hass.states.get(e.get("entity_id"))
            if t is not None and t.entity_id.startswith("binary_sensor.") and str(t.attributes.get("device_class") or "") in PALO_LUOKAT:
                return t.entity_id
        return None

    def laji(self, eid):
        t = self.hass.states.get(eid)
        return PALO_LUOKAT.get(str(t.attributes.get("device_class") or "")) if t is not None else None

    def varoittimet_tilat(self):
        return [t for t in self.hass.states.async_all("binary_sensor")
                if str(t.attributes.get("device_class") or "") in PALO_LUOKAT]

    def vuotoanturit_tilat(self):
        return [t for t in self.hass.states.async_all("binary_sensor")
                if str(t.attributes.get("device_class") or "") in VUOTO_LUOKAT]

    def paristo(self, eid):
        t = self.hass.states.get(eid)
        if t is not None:
            for k in ("battery_level", "battery"):
                if isinstance(t.attributes.get(k), (int, float)):
                    return round(t.attributes[k])
        for e in self._laitteen_entiteetit(eid):
            if e["entity_id"].startswith("sensor.") and e.get("device_class") == "battery":
                s = self.hass.states.get(e["entity_id"])
                try:
                    return round(float(s.state))
                except (TypeError, ValueError, AttributeError):
                    return None
        return None

    def hiljennys_toimet(self, eid):
        return hiljennys(self._laitteen_entiteetit(eid), varoitin=eid)

    def venttiili(self):
        ehdokkaat = [{"entity_id": t.entity_id, "device_class": t.attributes.get("device_class"),
                      "nimi": t.attributes.get("friendly_name") or ""}
                     for dom in ("valve", "switch") for t in self.hass.states.async_all(dom)]
        return valitse_venttiili(ehdokkaat, self.p.asetukset.get("venttiili") or "")

    def venttiilin_tila(self, eid):
        t = self.hass.states.get(eid) if eid else None
        if t is None:
            return None
        # 🔴 Fail-closed (Home 1 19.12.2026): unknown, unavailable ja muu tunnistamaton tila on «tuntematon», ei auki eikä
        # kiinni. LK 1.2.1 antaa venttiilille tilan unknown, kun sulkua ei kuitattu.
        if eid.startswith("valve."):
            return {"open": "auki", "opening": "aukeaa", "closed": "kiinni", "closing": "sulkeutuu"}.get(t.state, "tuntematon")
        return {"on": "auki", "off": "kiinni"}.get(t.state, "tuntematon")   # kytkin: päällä = vesi virtaa

    def kaiuttimet(self):
        kaikki = [{"entity_id": t.entity_id, "tila": t.state, "nimi": t.attributes.get("friendly_name") or t.entity_id}
                  for t in self.hass.states.async_all("media_player")]
        return kaikki, valitse_kaiuttimet(kaikki, self.p.asetukset.get("kaiuttimet") or [], self.p.asetukset["kaiuttimet_pois"])

    def halytyslaitteet(self):
        """Soittimet, joihin hälytys lähtee nyt tai kun ne vastaavat: tavoittamaton laite ei ole poissa valinnasta."""
        a = self.p.asetukset
        return {t.entity_id for t in self.hass.states.async_all("media_player") if (not a["kaiuttimet"] or t.entity_id in a["kaiuttimet"]) and t.entity_id not in a["kaiuttimet_pois"]}

    def puhe(self):
        palvelut = (self.hass.services.async_services() or {}).get("tts", {})
        return valitse_puhe([t.entity_id for t in self.hass.states.async_all("tts")], palvelut)

    def _valot(self):
        er, _dr, _ar = self._rek()
        ulos = []
        for t in self.hass.states.async_all("light"):
            r = er.async_get(t.entity_id) if er is not None else None
            if r is not None and (r.entity_category or r.hidden_by or r.disabled_by):
                continue
            if t.attributes.get("entity_id"):
                continue
            ulos.append(t.entity_id)
        return sorted(ulos)

    def _puhaltimet(self):
        return self.hass.data.get("klevra_puhaltimet")

    def kuvaus(self):
        k = self.p.kuvaus()
        _kaikki_k, valitut = self.kaiuttimet()
        puhe = self.puhe()
        v = self.venttiili()
        k["varoittimet"] = [{
            "entity": t.entity_id, "nimi": t.attributes.get("friendly_name") or t.entity_id, "huone": self.huone(t.entity_id),
            "laji": PALO_LUOKAT.get(str(t.attributes.get("device_class") or "")), "tila": t.state,
            "paristo": self.paristo(t.entity_id), "viimeksi": self.p.viimeksi.get(t.entity_id),
            "hiljennys": bool(self.hiljennys_toimet(t.entity_id)), "ohitettu": t.entity_id in self.p.asetukset["ohitetut"],
            "testattu": self.p.testit.get(t.entity_id),
        } for t in sorted(self.varoittimet_tilat(), key=lambda t: t.entity_id)]
        if k.get("viimeisin_testi") and not k["viimeisin_testi"].get("nimi"):
            k["viimeisin_testi"]["nimi"] = self.nimi(k["viimeisin_testi"]["entity"])
        k["vuotoanturit"] = [{
            "entity": t.entity_id, "nimi": t.attributes.get("friendly_name") or t.entity_id, "huone": self.huone(t.entity_id),
            # 🔴 Kuittaamaton vuoto on «marka», vaikka anturi on jo kuivunut: muuten vanha sovellus ei näyttäisi kuittausta, ja kuulutus jatkuisi.
            "tila": "marka" if t.entity_id in self.p.vuodot else {"on": "marka", "off": "kuiva"}.get(t.state, t.state),
            "kuivunut": t.entity_id in self.p.vuodot and t.state != "on", "odottaa_kuittausta": t.entity_id in self.p.vuodot, "paristo": self.paristo(t.entity_id),
            "viimeksi": self.p.viimeksi.get(t.entity_id), "ohitettu": t.entity_id in self.p.asetukset["ohitetut"],
            "kuitattu": t.state == "on" and t.entity_id in self.p.vuoto_kuitatut, "aika": self.p.vuodot.get(t.entity_id, {}).get("aika"),
        } for t in sorted(self.vuotoanturit_tilat(), key=lambda t: t.entity_id)]
        # 🔴 Myös poistettu anturi on kuitattava: muuten sen hälytystä ei voisi lopettaa sovelluksesta.
        mukana = {x["entity"] for x in k["vuotoanturit"]}
        k["vuotoanturit"] += [{
            "entity": e, "nimi": self._vuodon_nimi(e), "huone": r.get("huone"), "tila": "marka", "kuivunut": True, "odottaa_kuittausta": True,
            "paristo": None, "viimeksi": self.p.viimeksi.get(e), "ohitettu": False, "kuitattu": False, "aika": r.get("aika"),
        } for e, r in sorted(self.p.vuodot.items()) if e not in mukana]
        k["vuoto_odottaa_kuittausta"] = bool(self.p.vuodot)
        k["venttiili"] = {"entity": v, "nimi": self.nimi(v), "tila": self.venttiilin_tila(v)} if v else None
        k["kaiuttimet"] = [{"entity": x["entity_id"], "nimi": x["nimi"], "tila": x["tila"], "valittu": x["entity_id"] in valitut}
                           for x in _kaikki_k]
        kl = self._lisaosa()
        k["suorat_kaiuttimet"] = kl.suorat() if kl is not None else []
        suora = any(x["kuuluu"] for x in k["suorat_kaiuttimet"])
        k["kuulutus_mahdollinen"] = bool(valitut and puhe) or suora
        k["kuulutus_syy"] = None if k["kuulutus_mahdollinen"] else ("ei_kaiuttimia" if not valitut else "ei_puhetta")
        k["lukot"] = [{"entity": t.entity_id, "nimi": t.attributes.get("friendly_name") or t.entity_id, "tila": t.state}
                      for t in self.hass.states.async_all("lock") if not autotiedot.on_auton(self.hass, t.entity_id)]
        k["hiljennys_kaikki"] = bool(k["varoittimet"]) and all(x["hiljennys"] for x in k["varoittimet"])
        k["viimeisin_virhe"] = self.viimeisin_virhe
        return k

    def _vuodon_nimi(self, eid):
        return self.nimi(eid) if self.hass.states.get(eid) is not None else self.p.vuodot.get(eid, {}).get("nimi") or "Poistettu vuotoanturi"

    # ── Teot (hallintakanava, lähiverkko, HA-palvelu) ────────────────────────

    async def kuittaa(self, kuka=None, vaara=False, halytys=None):
        este = self.p.kuittauksen_este(halytys)
        if este:
            return {"hiljennetyt": [], "kuitattu": este == "jo_kuitattu", "syy": este}
        toimet = self._kuittaa_palo(kuka, vaara)
        hiljennetyt = self._toimi(toimet)
        await self.tallenna()
        return {"hiljennetyt": hiljennetyt or [], "kuitattu": bool(toimet)}

    def _kuittaa_palo(self, kuka=None, vaara=False):
        for eid, r in self.p.laukaisijat.items():
            if self._poistettu(eid):
                r["ohi"] = True                 # poistettu varoitin ei enää kerro palautuneensa
        return self.p.kuittaa(time.time(), kuka=kuka, vaara=vaara)

    async def kuittaa_vuoto(self, anturit, kuka=None, aika=None):
        """💧 HALLINTA 131. Palauttaa kuitatut ja yhä märät anturit. Ei avaa venttiiliä eikä poista vuotolukkoa.

        🔴 `aika` = `vuotoanturit`-rivin `aika`: kuitataan vain se vuoto, jonka käyttäjä näki. Ilman sitä kuten ennen (vanha sovellus)."""
        pyydetyt = [str(e) for e in (anturit if isinstance(anturit, (list, tuple)) else []) if isinstance(e, str)][:50]
        if aika is not None:
            nahty = [e for e in pyydetyt if e in self.p.vuodot and self.p.vuodot[e].get("aika") == aika]
            if not nahty:
                marat = [t.entity_id for t in self.vuotoanturit_tilat() if t.state == "on"]
                jo = bool(pyydetyt) and all(e not in self.p.vuodot and (e not in marat or e in self.p.vuoto_kuitatut) for e in pyydetyt)
                # `ajat` = pyydettyjen anturien nykyiset vuodot: sovellus voi kuitata ne seuraavalla painalluksella myös nettikatkossa.
                return {"kuitattu": jo, "syy": "jo_kuitattu" if jo else "eri_halytys", "anturit": [], "hiljennetyt": [], "marat": marat,
                        **({} if jo else {"ajat": {e: self.p.vuodot[e]["aika"] for e in pyydetyt if self.p.vuodot.get(e, {}).get("aika")}})}
            pyydetyt = nahty
        marat = [t.entity_id for t in self.vuotoanturit_tilat() if t.state == "on"]
        toimet = self.p.kuittaa_vuoto(time.time(), pyydetyt, marat, kuka=kuka)
        kohteet = next((arvo for laji, arvo in toimet if laji == "vuoto_hiljenna"), [])
        hiljennetyt = self._toimi(toimet) or []
        await self.tallenna()
        kuitatut = [e for e in pyydetyt if e in kohteet or (e in marat and e in self.p.vuoto_kuitatut)]
        return {"kuitattu": bool(kuitatut), "anturit": kuitatut, "hiljennetyt": hiljennetyt, "marat": marat}

    async def aseta(self, asetukset, vahvistettu=False, kuka=None):
        for e in [x for k in ("kaiuttimet", "kaiuttimet_pois", "televisiot") for x in (asetukset or {}).get(k) or []]:
            if self.hass.states.get(str(e)) is None and e not in self.p.asetukset["kaiuttimet_pois"] + self.p.asetukset["televisiot"]:
                raise PaloVirhe("kaiutin_ei_kelpaa")
        if set((asetukset or {}).get("kaiuttimet_pois") or []) & set(self._omat(self._lisaosa())):
            raise PaloVirhe("kaiutin_ei_kelpaa")            # 🔴 Klevran omista kaiuttimista hälytys kuuluu aina
        if (asetukset or {}).get("televisiot") and await self.tv.aseta([str(e) for e in asetukset["televisiot"]]):
            raise PaloVirhe("televisio_ei_kaynnisty")
        v = (asetukset or {}).get("venttiili")
        if v and self.hass.states.get(str(v)) is None:
            raise PaloVirhe("venttiili_ei_kelpaa")
        kaytossa = self.p.asetukset["kaytossa"]
        # 🔴 Vahvistus kelpaa vain, kun hälytystä ei voi enää seurata. Muuten hälytys kuitataan ensin.
        self.p.aseta(asetukset or {}, vahvistettu and self._halyttajat_poissa())
        if kaytossa and not self.p.asetukset["kaytossa"]:       # vahvistettu: hälytys kuitataan, joten kuulutus ja ilmoitukset loppuvat heti
            nyt, marat = time.time(), [t.entity_id for t in self.vuotoanturit_tilat() if t.state == "on"]
            self._toimi(self._kuittaa_palo(kuka))
            self._toimi(self.p.kuittaa_vuoto(nyt, list(self.p.vuodot), marat, kuka=kuka))
            self._toimi(self._siivoa_kuitatut(nyt))
        await self.tallenna()

    async def testaa(self, huone=None):
        if self.p.aktiivinen:
            raise PaloVirhe("halytys_kaynnissa")
        _k, valitut = self.kaiuttimet()
        kl = self._lisaosa()
        suora = kl is not None and any(x["kuuluu"] for x in kl.suorat())
        if not valitut and not suora:
            raise PaloVirhe("ei_kaiuttimia")
        if not self.puhe() and not suora:
            raise PaloVirhe("ei_puhetta")
        await self._kuuluta(testikuulutus(str(huone)[:40] if huone else None), testi=True, huoneet=[str(huone)[:40]] if huone else [])
        self.p._kirjaa(time.time(), "testi")
        await self.tallenna()
        return {"kaiuttimet": valitut}

    async def vesi(self, auki, kuka=None):
        """Vesi auki/kiinni. 🔴 VUOTOLUKKO (pääkoodarin ehto 16.12.2026): vettä ei avata, kun vuotoanturi on yhä märkä
        (`vuoto_aktiivinen`, sovellus «Kuivaa anturi ensin»). Paloturvan ohittamat anturit eivät estä. Sulku on aina sallittu.
        Palohälytys EI estä avausta: vettä voi tarvita sammutukseen."""
        v = self.venttiili()
        nyt = time.time()
        if auki and v:
            ohitetut = set(self.p.asetukset.get("ohitetut") or [])
            if any(t.state == "on" and t.entity_id not in ohitetut for t in self.vuotoanturit_tilat()):
                raise PaloVirhe("vuoto_aktiivinen")
        toimet = self.p.vesi_avaa(nyt, v, kuka) if auki else self.p.vesi_sulje(nyt, v, kuka)
        self._toimi(toimet)
        await self.tallenna()
        marat = [t.entity_id for t in self.vuotoanturit_tilat() if t.state == "on"]
        return {"venttiili": v, "vuoto_yha": marat if auki else []}

    # ── Tapahtumat ───────────────────────────────────────────────────────────

    @callback
    def _muuttui(self, tapahtuma):
        eid = str(tapahtuma.data.get("entity_id") or "")
        if not eid.startswith(("binary_sensor.", "sensor.")):
            return
        uusi, vanha = tapahtuma.data.get("new_state"), tapahtuma.data.get("old_state")
        # 🧪 Varoittimen testi (Z-Wave «Smoke alarm test», Zigbee2MQTT «… test»): kirjaus ja ilmoitus, ei hälytysketjua.
        if uusi is not None and (vanha is None or vanha.state != uusi.state) \
                and str(uusi.attributes.get("device_class") or "") not in (*PALO_LUOKAT, *VUOTO_LUOKAT) \
                and onko_testi(eid, uusi.attributes.get("friendly_name"), uusi.state):
            v = self._varoitin(self._laitteen_entiteetit(eid))
            if v is not None:
                self._testi(v)
                return
        if not eid.startswith("binary_sensor."):
            return
        if uusi is None or uusi.state not in ("on", "off") or (vanha is not None and vanha.state == uusi.state):
            return
        luokka = str(uusi.attributes.get("device_class") or "")
        nyt = time.time()
        if luokka in PALO_LUOKAT:
            if uusi.state == "off" and eid not in self.p.laukaisijat and eid not in self.p.kuitatut:
                return
            toimet = self.p.savu(eid, uusi.state == "on", nyt, self.huone(eid), PALO_LUOKAT[luokka])
        elif luokka in VUOTO_LUOKAT:
            toimet = self.p.vuoto(eid, uusi.state == "on", nyt, self.venttiili(), self.huone(eid))
            if eid in self.p.vuodot:
                self.p.vuodot[eid]["nimi"] = self.nimi(eid)        # säilyy, vaikka laite poistettaisiin ennen kuittausta
        else:
            return
        self._toimi(toimet)
        self.hass.async_create_task(self.tallenna())

    def _testi(self, eid, nimi=None, huone=None):
        self._toimi(self.p.testi(eid, time.time(), huone or self.huone(eid), nimi or self.nimi(eid)))
        self.hass.async_create_task(self.tallenna())

    @callback
    def _zwave(self, tapahtuma):
        """Z-Wave JS:n Notification CC: testi kirjataan aina. Savu ja idle vain laitteelle, jolla EI ole smoke-anturia
        (muuten anturin tila hoitaa hälytyksen, eikä samaa savua lasketa kahdesti)."""
        d = tapahtuma.data or {}
        luokitus = zwave_luokitus(d)
        if luokitus is None:
            return
        teko, laji = luokitus
        laite = d.get("device_id")
        v = self._varoitin(self._laite_entiteetit(laite))
        nimi, huone = self._laite_kuvaus(laite)
        if teko == "testi":
            self._testi(v or f"zwave_js.{laite or d.get('node_id')}", nimi=None if v else nimi, huone=None if v else huone)
            return
        if v is not None:
            return
        tunnus = f"zwave_js.{laite or d.get('node_id')}"
        if teko == "ohi" and tunnus not in self.p.laukaisijat and tunnus not in self.p.kuitatut:
            return
        self._toimi(self.p.savu(tunnus, teko == "savu", time.time(), huone, laji))
        self.hass.async_create_task(self.tallenna())

    @callback
    def _kuittaa_tapahtumasta(self, tapahtuma):
        self.hass.async_create_task(self.kuittaa(kuka=str((tapahtuma.data or {}).get("kuka") or "Home Assistant")))

    @callback
    def _palvelukutsu(self, tapahtuma):
        d = tapahtuma.data or {}
        try:
            self.radio.kaynnistetty(d.get("domain"), d.get("service"), d.get("service_data") or {}, self.p.aktiivinen)
        except Exception as e:  # noqa: BLE001 — radio ei saa vaikuttaa hälytykseen
            _LOGGER.warning("Klevra-paloturva: radion vartiointi epäonnistui (%s)", type(e).__name__)
        try:
            from .soittovuoro import on_kuulutus

            tiedot = d.get("service_data") or {}
            if self.tasot.ryhmat and not on_kuulutus(d.get("domain"), d.get("service"), tiedot):
                self.tasot.kaskettiin(d.get("domain"), d.get("service"), tiedot)
        except Exception as e:  # noqa: BLE001 — ryhmän kokoaminen on toissijaista
            _LOGGER.warning("Klevra-paloturva: soitinryhmän seuranta epäonnistui (%s)", type(e).__name__)

    def _radio_seis(self, halytys):
        """🔴 Ei koskaan heitä eikä odota: hälytys on tärkeämpi kuin radio."""
        try:
            self.radio.halytys() if halytys else self.radio.sekunti()
        except Exception as e:  # noqa: BLE001
            _LOGGER.warning("Klevra-paloturva: radion pysäytys epäonnistui (%s)", type(e).__name__)

    @callback
    def _sekunti(self, _nyt):
        self._radio_seis(self.p.aktiivinen)
        if self.p.aktiivinen or self.p.vuodot:
            self._toimi(self.p.aika(time.time()))
        self._tasovahti()
        if self.p.kuitatut and self._siivottu is not None and time.time() - self._siivottu >= SIIVOUS_S:
            toimet = self._siivoa_kuitatut(time.time())
            if toimet:
                self._toimi(toimet)
                self.hass.async_create_task(self.tallenna())

    def _tasovahti(self):
        """🔴 Hälytyksen aikana yksikään soitin ei hiljene, ja sen jälkeen yksikään ei jää täysille. Ei koskaan heitä."""
        try:
            nyt = time.time()
            if self.p.aktiivinen or self.p.vuodot:
                muuttui = self.tasot.halytys_sekunti(nyt, self._kesken(nyt))
            else:
                muuttui = bool(self.tasot.tasot or self.tasot.ryhmat) and self.tasot.palautus_sekunti(nyt, self._kesken(nyt))
            if muuttui:
                self.hass.async_create_task(self.tallenna())
        except Exception as e:  # noqa: BLE001
            _LOGGER.warning("Klevra-paloturva: soittimien voimakkuuksia ei tarkistettu (%s)", type(e).__name__)

    # ── Toimien toteutus ─────────────────────────────────────────────────────

    def _kutsu(self, domain, palvelu, data):
        self.hass.async_create_task(self._aja_kutsu(domain, palvelu, data))

    async def _aja_kutsu(self, domain, palvelu, data):
        try:
            await self.hass.services.async_call(domain, palvelu, data, blocking=True)
        except Exception as e:  # noqa: BLE001 — yksi rikkinäinen laite ei saa estää muita toimia
            self.viimeisin_virhe = {"aika": int(time.time()), "palvelu": f"{domain}.{palvelu}", "viesti": str(e)[:160]}
            _LOGGER.warning("Klevra-paloturva: %s.%s epäonnistui: %s", domain, palvelu, e)
            return False

    @callback
    def _toimi(self, toimet):
        """Toteuta toimet. Palauttaa kuittauksessa hiljennetyt varoittimet [{entity, keinot}]."""
        a = self.p.asetukset
        hiljennetyt = None
        kerran = next((arvo for laji, arvo in toimet or [] if laji == "kerran"), None)
        lopetus = next((laji for laji, _arvo in toimet or [] if laji in ("hiljaisuus", "vuoto_hiljaisuus")), None)
        if kerran or lopetus:
            self._kerran_n += 1
            tunnus = self._halytystunnus()
        for laji, arvo in toimet or []:
            if laji == "alku":
                self._radio_seis(True)
                self._alku(a)
            elif laji == "kuulutus":
                self.hass.async_create_task(self._kuuluta(arvo))
            elif laji == "ilmoitus":
                self._ilmoita(arvo, a)
            elif laji == "hiljaisuus":
                self._hiljaisuus(arvo)
            elif laji == "vuotokuulutus":
                self._radio_seis(True)
                self.hass.bus.async_fire("klevra_vuotokuulutus", {})         # vaimennus ja sointi pois (yhdessa.py)
                self.hass.async_create_task(self._kuuluta_vesi(self._vesi_n))
            elif laji == "vuoto_hiljaisuus":
                self._vesi_n += 1
                self.hass.bus.async_fire("klevra_vuotokuulutus_ohi", {})
                if not self.p.aktiivinen:
                    self._kaiuttimet_takaisin()
            elif laji == "hiljenna":
                hiljennetyt = []
                for eid in arvo:
                    t = self.hass.states.get(eid)
                    if t is None or t.state != "on":
                        continue
                    keinot = self.hiljennys_toimet(eid)
                    for dom, pal, data in keinot:
                        self._kutsu(dom, pal, data)
                    hiljennetyt.append({"entity": eid, "nimi": self.nimi(eid), "etana": bool(keinot)})
            elif laji == "vuoto_hiljenna":
                # 🔴 Vain ääni: nappi tai sireeni. Kytkin ja valinta voivat vuotolaitteessa ohjata venttiiliä, joten niihin ei kosketa.
                hiljennetyt = []
                for eid in arvo:
                    keinot = [k for k in self.hiljennys_toimet(eid) if k[0] in ("button", "siren")]
                    for dom, pal, data in keinot:
                        self._kutsu(dom, pal, data)
                    hiljennetyt.append({"entity": eid, "nimi": self.nimi(eid), "etana": bool(keinot)})
                kuka = next((r.get("kuka") for r in reversed(self.p.loki) if r.get("teko") == "vuoto_kuitattu" and r.get("anturi") == arvo[0]), None)
                self._ilmoita({"aihe": "vuoto_kuitattu", "otsikko": "🔕 Vuoto kuitattu: " + ", ".join(self.nimi(e) for e in arvo),
                               "teksti": (f"Kuittasi: {kuka}. " if kuka else "") + ("Anturi on yhä märkä." if any(e in self.p.vuoto_kuitatut for e in arvo) else "Anturi on kuiva.") + " Vesiventtiiliin ei koskettu.",
                               "aika": int(time.time()), "kriittinen": False, "huoneet": []}, a)
            elif laji == "palauta":
                self._palauta()
            elif laji in ("vesi_sulje", "vesi_avaa"):
                self._venttiili(laji == "vesi_avaa", arvo)
            elif laji == "vuoto":
                self._vuoto_ilmoitus(arvo)
        if kerran or lopetus:
            self.hass.async_create_task(self._lopeta_ja_kerro(lopetus, tunnus, kerran, self._kerran_n))
        return hiljennetyt

    def _alku(self, a):
        nimet = self.p.huoneet()
        self.hass.bus.async_fire("klevra_palohalytys", {"huoneet": nimet, "laji": self.p.laji(),
                                                        "anturit": list(self.p.laukaisijat)})
        self._kutsu("persistent_notification", "create", {"title": "🔥 Palohälytys", "message": self.p.teksti(),
                                                         "notification_id": "klevra_palohalytys"})
        if a["valot"]:
            valot = self._valot()
            if valot:
                self._kutsu("light", "turn_on", {"entity_id": valot, "brightness_pct": 100})
        if a["ilmanvaihto"]:
            for t in self.hass.states.async_all(ILMANVAIHTO_DOMAINIT[0]):
                if t.entity_id not in self._ennen:
                    self._ennen[t.entity_id] = t.state
                if t.state == "on":
                    self._kutsu("fan", "turn_off", {"entity_id": t.entity_id})
            puh = self._puhaltimet()
            if puh is not None and hasattr(puh, "aseta_palotauko"):
                self.hass.async_create_task(puh.aseta_palotauko(True))
        if a["sireeni"]:
            s = getattr(self.hass.data.get("klevra_halytin"), "h", None)
            s = getattr(s, "sireeni", None)
            if s:
                self._ennen["_sireeni"] = s
                self._kutsu(s.split(".", 1)[0], "turn_on", {"entity_id": s})

    def _lisaosa(self):
        """🔊 Kaiutinlisäosa (kaiuttimet.py), kun se on otettu käyttöön, muuten None."""
        kl = self.hass.data.get("klevra_kaiuttimet")
        return kl if kl is not None and kl.kaytossa else None

    def _omat(self, kl):
        """{media_player: lisäosan tunnus | None}. Virhe → tyhjä: silloin kuulutetaan kuten ilman lisäosaa."""
        try:
            return kl.omat() if kl is not None else {}
        except Exception as e:  # noqa: BLE001 — lisäosa ei saa estää kuulutusta
            _LOGGER.warning("Klevra-paloturva: lisäosan kaiuttimia ei tunnistettu (%s)", type(e).__name__)
            return {}

    async def _kuuluta(self, teksti, testi=False, huoneet=()):
        _k, valitut = self.kaiuttimet()
        puhe = self.puhe()
        kl = self._lisaosa()
        omat = {e: t for e, t in self._omat(kl).items() if e in valitut}
        # 🔴 Muut kaiuttimet heti, kuten ennen. Lisäosan omat kaiuttimet soittaa lisäosa, jotta sama kaiutin ei kuuluta kahdesti.
        hoidetut = [] if testi else self._televisiot(puhe, lambda: self.p.aktiivinen and self.p.teksti(), None)
        self._soita([e for e in valitut if e not in omat and e not in hoidetut], puhe, teksti, testi)
        if kl is not None:
            self.hass.async_create_task(self._kokeile_suoraan(kl, omat, puhe, teksti, huoneet) if testi else self._halyta_suoraan(kl, omat, puhe, teksti, self._suora_n))

    def _televisiot(self, puhe, teksti, taso):
        """Valitut televisiot käyntiin. → soittimet, joiden kuulutus lähtee vasta käynnistyksen jälkeen. `teksti()`: hälytys voi muuttua sillä välin."""
        def soita(e):
            if t := teksti():
                self._soita([e], puhe, t, False, taso=taso)
        return self.tv.kuuluta(soita) if puhe else []

    @staticmethod
    def _jaaneet(omat, tulos):
        """Soittimet, joista lisäosan kuulutus ei kuulunut. varattu = kaiuttimessa on jo tärkeämpi kuulutus.

        🔴 Tunnistamaton Klevran kaiutin (tunnus None) jää vain, jos lisäosa ei soittanut mistään: muuten se voisi kuulua kahdesti."""
        soi = {t for t, syy in tulos.items() if syy in (None, "varattu")}
        return [e for e, t in omat.items() if (t not in soi if t is not None else not soi)]

    def _suora_epaonnistui(self, e):
        self.viimeisin_virhe = {"aika": int(time.time()), "palvelu": "kaiuttimet", "viesti": "Klevra Kaiuttimet ei vastannut."}
        _LOGGER.warning("Klevra-paloturva: kaiutinlisäosa ei kuuluttanut (%s)", type(e).__name__)

    async def _kokeile_suoraan(self, kl, omat, puhe, teksti, huoneet=()):
        """Kokeilukuulutus lisäosan kaiuttimiin ilman hälytysääntä."""
        tulos = {}
        try:
            async with asyncio.timeout(SUORA_RAJA_S):
                tulos = await kl.kuuluta("muu", teksti, puhe=puhe, avain="palo_testi", huoneet=huoneet)
        except Exception as e:  # noqa: BLE001 — varatie alla
            self._suora_epaonnistui(e)
        if not self.p.aktiivinen:
            self._soita(self._jaaneet(omat, tulos), puhe, teksti, True)

    def _halytystunnus(self):
        return str(int(self.p.alkoi or 0))

    async def _halyta_suoraan(self, kl, omat, puhe, teksti, n):
        """Palohälytys lisäosan kaiuttimiin ilman Music Assistantia: hälytysääni heti, puhe perään, kun se on valmis."""
        halytys = self._halytystunnus()
        asetukset = {"voimakkuus": self.p.asetukset["aanenvoimakkuus"], "halytys": halytys, "vali_s": self.p.asetukset["kuulutus_vali_s"]}
        ainoat = {x["tunnus"] for x in kl.tunnetut} - set(omat.values())       # kaiuttimet, joihin ei ole muuta reittiä
        lahti = False

        def jatkuu():
            return n == self._suora_n and self.p.aktiivinen

        def varalle(soittimet):
            if soittimet and jatkuu():
                self._varalla |= set(soittimet)
                self._soita(soittimet, puhe, teksti, False, taso_ensin=True)

        # Edellinen vastaus katosi: varatie heti, mutta kuulutus lähtee silti myös lisäosalle. Lisäosa on voinut soittaa vastauksesta huolimatta
        # ja pitää kaiutinta: pelkkä varatie jäisi silloin mykäksi. Lisäosa päästää kuuluviin aina toisen äänen (RAJAPINTA.md «Varatie»).
        varalla = self._suora_virhe
        if varalla:
            varalle(list(omat))
        puhetyo = None
        try:
            aani = self._puheaani[1] if self._puheaani[0] == teksti else None
            if aani is None and puhe:
                puhetyo = asyncio.ensure_future(kl.puhe(puhe, teksti, SUORA_PUHE_S))
            tulos = None
            # Äänitetty kuulutus soi heti, kun lisäosassa on se. Puhe tehdään silti rinnalla: jos tiedosto puuttuu, puhe lähtee perään kuten ennen.
            # Avain kulkee myös puheen mukana: lisäosa toistaa äänitettä, kun se on, ja puhuu muuten.
            oma = {"avain": PALOAANET[self.p.laji()], "huoneet": self.p.huoneet()} if self.p.laji() in PALOAANET else {}
            for yritys in range(1 + SUORA_UUSINNAT if ainoat else 1):
                if yritys:
                    await asyncio.sleep(SUORA_VALI_S)
                if not jatkuu():
                    return
                lahti = True
                tyo = asyncio.ensure_future(kl.laheta("palo", aani, **asetukset, **oma))
                if not varalla and not (await asyncio.wait({tyo}, timeout=SUORA_VARA_S))[0]:
                    varalla = True
                    varalle(list(omat))
                try:
                    tulos = await tyo
                    break
                except Exception as e:  # noqa: BLE001 — varatie
                    self._suora_virhe = True
                    self._suora_epaonnistui(e)
                    if not varalla:
                        varalla = True
                        varalle(list(omat))
            if tulos is None:
                return
            self._suora_virhe = False
            if not varalla:
                varalle(self._jaaneet(omat, tulos))
            if puhetyo is not None and not getattr(tulos, "valmis", False):
                aani = await puhetyo
                if aani is None:
                    return
                self._puheaani = (teksti, aani)
                for _yritys in range(2):
                    if not jatkuu():
                        return
                    try:
                        await kl.laheta("palo", aani, **asetukset, **oma)
                        break
                    except Exception as e:  # noqa: BLE001 — hälytysääni soi jo
                        self._suora_epaonnistui(e)
            if kl.varoitus:
                self._puheaani = (None, None)
                self.viimeisin_virhe = {"aika": int(time.time()), "palvelu": "kaiuttimet", "viesti": "Hälytysääni soi, mutta puhe ei kelvannut."}
        finally:
            if puhetyo is not None and not puhetyo.done():
                puhetyo.cancel()
            if lahti and not jatkuu():
                await self._suora_ohi(kl, halytys)        # kuitattiin lähetyksen aikana: lisäosa ei saa jäädä hälytystilaan

    async def _kuuluta_vesi(self, n):
        """Vesivuoto kaiuttimiin. Lisäosa toistaa äänitettä itse, ja tämä uusii pyynnön `kuulutus_vali_s` välein, kunnes vuoto kuitataan."""
        def jatkuu():
            return n == self._vesi_n and bool(self.p.vuodot) and not self.p.aktiivinen

        if not jatkuu():
            return
        huoneet, taso = self.p.vuotohuoneet(), min(VESI_TASO, self.p.asetukset["aanenvoimakkuus"])
        teksti = vesikuulutus(huoneet)
        _k, valitut = self.kaiuttimet()
        puhe, kl = self.puhe(), self._lisaosa()
        omat = {e: t for e, t in self._omat(kl).items() if e in valitut}
        hoidetut = self._televisiot(puhe, lambda: jatkuu() and teksti, taso)
        self._soita([e for e in valitut if e not in omat and e not in hoidetut], puhe, teksti, False, taso=taso)
        if kl is None:
            return
        tulos = {}
        try:
            tulos = await self._vesi_lisaosaan(kl, puhe, teksti, huoneet, taso, jatkuu)
        except Exception as e:  # noqa: BLE001 — varatie alla
            self._suora_epaonnistui(e)
        if not jatkuu():
            await kl.vesi_ohi(lambda: not self.p.vuodot or self.p.aktiivinen)         # kuitattiin lähetyksen aikana
            return
        jaaneet = self._jaaneet(omat, tulos)
        self._varalla |= set(jaaneet)
        self._soita(jaaneet, puhe, teksti, False, taso=taso)

    async def _vesi_lisaosaan(self, kl, puhe, teksti, huoneet, taso, jatkuu):
        asetukset = {"voimakkuus": taso, "vali_s": self.p.asetukset["kuulutus_vali_s"]}
        try:
            return await kl.laheta("vesi", avain="vesivuoto", huoneet=huoneet, **asetukset)
        except Exception as e:  # noqa: BLE001 — äänite puuttuu tai lisäosa on vanha: puhe
            _LOGGER.debug("Klevra-paloturva: vesivuodon äänite ei soinut (%s)", type(e).__name__)
        if self._vesiaani[0] != teksti and puhe:
            self._vesiaani = (teksti, await kl.puhe(puhe, teksti, SUORA_PUHE_S))
        aani = self._vesiaani[1] if self._vesiaani[0] == teksti else None
        if aani is None:
            self._vesiaani = (None, None)
            return {}
        if not jatkuu():
            return {}
        try:
            return await kl.laheta("vesi", aani, **asetukset)
        except Exception:  # noqa: BLE001 — lisäosa ennen versiota 0.3.0 ei tunne lajia
            return await kl.laheta("muu", aani, voimakkuus=taso)

    async def _lopeta_ja_kerro(self, lopetus, halytys, avain, n):
        """Ensin toistuva kuulutus seis, sitten kerran «kuitattu» tai «ohi». Uusi hälytys peruu jälkimmäisen."""
        try:
            await self._lopeta_ja_kerro_kerran(lopetus, halytys, avain, n)
        finally:
            self.tv.ohi()

    async def _lopeta_ja_kerro_kerran(self, lopetus, halytys, avain, n):
        kl = self._lisaosa()
        if kl is not None and lopetus == "hiljaisuus":
            await self._suora_ohi(kl, halytys)
        elif kl is not None and lopetus:
            await kl.vesi_ohi(lambda: not self.p.vuodot)

        def saa():
            return n == self._kerran_n and not self.p.aktiivinen and not self.p.vuodot
        if avain is None or not saa():
            return
        _k, valitut = self.kaiuttimet()
        puhe, omat = self.puhe(), {e: t for e, t in self._omat(kl).items() if e in valitut}
        muut = [e for e in valitut if e not in omat]
        # Rinnakkain: lisäosan kaiuttimet eivät odota muita. Molempia odotetaan, jotta televisio ei sammu ennen kuin kuittaus on kuultu.
        await asyncio.gather(*([self._kerro_kerran(muut, puhe, KERRAN[avain], saa)] if muut and puhe else []),
                             *([self._kerro_lisaosaan(kl, omat, puhe, avain, saa)] if kl is not None else []))

    async def _kerro_lisaosaan(self, kl, omat, puhe, avain, saa):
        tulos = {}
        try:
            tulos = await kl.kuuluta("muu", KERRAN[avain], puhe=puhe, avain=avain, voimakkuus=min(_kerran_taso(), self.p.asetukset["aanenvoimakkuus"]))
        except Exception as e:  # noqa: BLE001 — varatie alla
            self._suora_epaonnistui(e)
        if saa():
            self._soita(self._jaaneet(omat, tulos), puhe, KERRAN[avain], True)

    async def _suora_ohi(self, kl, halytys):
        await kl.palo_ohi(halytys, lambda: not self.p.aktiivinen or self._halytystunnus() != halytys)

    def _soita(self, valitut, puhe, teksti, testi, taso_ensin=False, taso=None):
        """Kuulutus Home Assistantin soittimiin. `testi`: kerran soittimen omalla tasolla, ei hälytystä.
        `taso_ensin`: puhe vasta, kun voimakkuus on asetettu. Lisäosa avaa kaiuttimen Music Assistantille siitä.
        `taso` annetaan vain vesivuodolle: palo kuuluu aina asetetulla voimakkuudella ja ohittaa vesivuodon."""
        if not valitut or not puhe:
            return
        if testi:
            self.hass.async_create_task(self._puhu(valitut, puhe, teksti))
            return
        vesi = taso is not None
        taso = (self.p.asetukset["aanenvoimakkuus"] if taso is None else taso) / 100
        yksin, ryhmat = self.tasot.puhereitit(valitut, self.kaiuttimet()[1])
        irti = self.tasot.aseta([*yksin, *(e for r in ryhmat.values() for e in r)], taso)
        ma = [e for e in yksin if self._on_ma(e)]
        if muut := [e for e in yksin if e not in ma]:
            tasokutsu, puhekutsu = self._tasokutsu(muut, taso), self._puhekutsu(muut, puhe, teksti)
            if taso_ensin:
                self.hass.async_create_task(self._taso_ja_puhe(tasokutsu, puhekutsu))
            else:
                self._kutsu(*tasokutsu)
                self._kutsu(*puhekutsu)
        irrotus = {e: self.hass.async_create_task(self._irrota(e)) for e in irti}
        for e in ma:
            odota = [irrotus[x] for x in ([e] if e in irrotus else self.tasot.jasenet(e, irti))]
            self.hass.async_create_task(self._halyta(e, odota, taso, puhe, teksti, (self._puhe_n, vesi)))
        for g, jasenet in ryhmat.items():
            self.hass.async_create_task(self._halyta(g, [], taso, puhe, teksti, (self._puhe_n, vesi), jasenet))
        self.hass.async_create_task(self.tallenna())       # 🔴 oma taso levylle: käynnistys kesken hälytyksen

    async def tasot_uudelleen(self, soittimet):
        """🔴 Kaiuttimien tahdistus keskeytyi hälytykseen: sen viimeinen voimakkuuskomento on voinut mennä perille hälytyksen oman jälkeen."""
        for e in soittimet:
            taso = self.tasot.halytystaso(e)
            if taso is not None and (self.p.aktiivinen or self.p.vuodot):
                await self._aja_kutsu("media_player", "volume_set", {"entity_id": e, "volume_level": taso})

    @staticmethod
    def _tasokutsu(soittimet, taso):
        return "media_player", "volume_set", {"entity_id": soittimet, "volume_level": taso}

    @staticmethod
    def _puhekutsu(soittimet, puhe, teksti):
        if puhe[0] == "speak":
            return "tts", "speak", {"entity_id": puhe[1], "media_player_entity_id": soittimet, "message": teksti, "language": "fi", "cache": True}
        return "tts", puhe[1], {"entity_id": soittimet, "message": teksti, "language": "fi"}

    async def _taso_ja_puhe(self, taso, puhe):
        try:
            async with asyncio.timeout(TASO_RAJA_S):
                await self._aja_kutsu(*taso)
        except TimeoutError:
            pass                       # hiljainen puhe on parempi kuin ei mitään
        if self.p.aktiivinen:
            await self._aja_kutsu(*puhe)

    def _voimassa(self, n, vesi):
        """Saako hälytyksen kuulutus yhä alkaa: sitä ei ole kuitattu, eikä palo ole ohittanut vesivuotoa."""
        return n == self._puhe_n and (bool(self.p.vuodot) and not self.p.aktiivinen if vesi else self.p.aktiivinen)

    async def _halyta(self, e, irrotus, taso, puhe, teksti, laji, ryhma=None):
        """Yksi Music Assistantin soitin: voimakkuus ja irrotus ryhmästä rinnakkain (johtaja: jäsenten irrotus), sitten puhe.
        `ryhma` = käytössä olevan pysyvän ryhmän jäsenet: tasot niille, puhe ryhmälle. Jokainen soitin on omassa työssään, joten hidas
        soitin ei pidätä muita. 🔴 Tasoa odotetaan soittimen omasta luvusta, ei komennon paluusta: Music Assistant ottaa luvun talteen kuulutuksen
        alkaessa ja palauttaa sen kuulutuksen jälkeen. Odotus on enintään TASO_RAJA_S: hiljainen puhe on parempi kuin ei mitään."""
        soittimet = [e] if ryhma is None else ryhma
        tyot = [*(asyncio.ensure_future(self._aja_kutsu(*self._tasokutsu([x], taso))) for x in soittimet), *irrotus]
        try:
            async with asyncio.timeout(TASO_RAJA_S):
                if tyot:
                    await asyncio.wait(tyot)               # aikarajan jälkeen kesken jäänyt komento saa mennä perille puheen aikana
                while not all(self.tasot.tasolla(x) for x in soittimet):
                    await asyncio.sleep(TASO_VALI_S)
        except TimeoutError:
            pass
        if not self._voimassa(*laji):
            return
        if e in self._kesken(time.time()):
            self._odottaa[e] = (puhe, teksti, laji, ryhma)   # Music Assistant ei katkaise kuulutusta: uusin lähtee heti sen perään, eikä jonoa synny
        else:
            await self._puhu_yksi(e, puhe, teksti, ryhma, lambda: self._voimassa(*laji))

    async def _irrota(self, e):
        if (tyo := self.tasot.mittaus_alkamassa(e)) is not None:
            await asyncio.wait({tyo}, timeout=TASO_RAJA_S)
        await self._aja_kutsu("media_player", "unjoin", {"entity_id": e})

    def _kesken(self, nyt):
        return {e for e, (alkoi, _t) in self._puhuvat.items() if 0 <= nyt - alkoi < PUHE_RAJA_S}

    def _on_ma(self, e):
        t = self.hass.states.get(e)
        return t is not None and "mass_player_type" in t.attributes

    async def _puhu(self, soittimet, puhe, teksti):
        """Music Assistantin soittimet kukin omalla kutsullaan: yksi vastaamaton ei pidätä muiden seuraavaa kuulutusta."""
        ma = [e for e in soittimet if self._on_ma(e)]
        muut = [e for e in soittimet if e not in ma]
        await asyncio.gather(*([self._aja_kutsu(*self._puhekutsu(muut, puhe, teksti))] if muut else []), *(self._puhu_yksi(e, puhe, teksti) for e in ma))

    async def _puhu_yksi(self, e, puhe, teksti, ryhma=None, saa=None):
        """`ryhma` = käytössä olevan pysyvän ryhmän `e` jäsenet: puhe kuuluu niissä. Jos ryhmä ei ota kuulutusta, jäsenet kuuluttavat itse."""
        tunnus, soittimet, ok = object(), [e, *(ryhma or [])], None
        self._puhuvat.update(dict.fromkeys(soittimet, (time.time(), tunnus)))
        try:
            ok = await self._aja_kutsu(*self._puhekutsu([e], puhe, teksti))
        finally:
            for x in soittimet:
                if self._puhuvat.get(x, (0, None))[1] is tunnus:
                    del self._puhuvat[x]
        if ok is False and ryhma and saa():
            await asyncio.gather(*(self._puhu_yksi(x, puhe, teksti) for x in ryhma))
        for x in soittimet:
            self.tasot.puhui(x)                            # Music Assistant palautti juuri tason: tarkistus heti eikä vasta seuraavalla sekunnilla
        self._tasovahti()
        odottavat = [(x, *o) for x in soittimet if (o := self._odottaa.pop(x, None)) is not None and self._voimassa(*o[2])]
        await asyncio.gather(*(self._puhu_yksi(x, p, t, r, lambda laji=laji: self._voimassa(*laji)) for x, p, t, laji, r in odottavat))

    async def _kerro_kerran(self, soittimet, puhe, teksti, saa):
        """Kuittauksen kuulutus vasta, kun hälytyksen viimeinen kuulutus on loppunut ja oma taso on takaisin: Music Assistant palauttaa kuulutuksen
        jälkeen sen tason, joka soittimessa oli kuulutuksen alkaessa."""
        for _ in range(KERRAN_ODOTUS_S):
            if not saa() or not set(soittimet) & self._kesken(time.time()):
                break
            await asyncio.sleep(1)
        if not saa():
            return
        omat = [self._aja_kutsu("media_player", "volume_set", {"entity_id": e, "volume_level": m["oma"]})
                for e, m in list(self.tasot.tasot.items()) if e in soittimet and m["oma"] is not None and self._on_ma(e)]
        if omat:
            await asyncio.wait([asyncio.ensure_future(x) for x in omat], timeout=TASO_RAJA_S)
        yksin, ryhmat = self.tasot.puhereitit(soittimet, self.kaiuttimet()[1])
        irti = self.tasot.kerran([e for e in yksin if self._on_ma(e)], time.time()) if saa() else []
        if irti:
            await asyncio.wait([self.hass.async_create_task(self._irrota(e)) for e in irti], timeout=TASO_RAJA_S)
            self.hass.async_create_task(self.tallenna())
        if saa():
            await asyncio.gather(self._puhu(yksin, puhe, teksti), *(self._puhu_yksi(g, puhe, teksti, r, saa) for g, r in ryhmat.items()))

    def _kaiuttimet_takaisin(self):
        """Muut kuin lisäosan kaiuttimet hiljaa ja omalle tasolleen. Lisäosa palauttaa omansa itse."""
        _k, valitut = self.kaiuttimet()
        kl = self._lisaosa()
        if kl is not None:
            # Lisäosa palauttaa omien kaiuttimiensa musiikin itse, joten niitä ei pysäytetä.
            omat = set(self._omat(kl)) - self._varalla
            valitut = [e for e in valitut if e not in omat]
        self._varalla = set()
        self._puhe_n += 1
        self._odottaa = {}
        if valitut:
            self._kutsu("media_player", "media_stop", {"entity_id": valitut})
        self.tasot.loppui(time.time())

    def _hiljaisuus(self, syy):
        self._suora_n += 1
        self._kaiuttimet_takaisin()
        s = self._ennen.pop("_sireeni", None)
        if s:
            self._kutsu(s.split(".", 1)[0], "turn_off", {"entity_id": s})
        self._kutsu("persistent_notification", "dismiss", {"notification_id": "klevra_palohalytys"})
        self.hass.bus.async_fire("klevra_palohalytys_kuitattu" if syy == "kuitattu" else "klevra_palohalytys_ohi",
                                 {"kuka": self.p.kuittaaja, "vaara": self.p.vaara})

    def _palauta(self):
        for eid, tila in list(self._ennen.items()):
            if eid.startswith("fan.") and tila == "on":
                self._kutsu("fan", "turn_on", {"entity_id": eid})
        self._ennen = {k: v for k, v in self._ennen.items() if k == "_sireeni"}
        puh = self._puhaltimet()
        if puh is not None and hasattr(puh, "aseta_palotauko"):
            self.hass.async_create_task(puh.aseta_palotauko(False))
        self.hass.bus.async_fire("klevra_palohalytys_ohi", {})

    def _venttiili(self, auki, anturi):
        v = self.venttiili()
        if not v:
            return
        if v.startswith("valve."):
            domain, palvelu = "valve", "open_valve" if auki else "close_valve"
        else:
            domain, palvelu = "switch", "turn_on" if auki else "turn_off"

        async def aja():
            try:
                await self.hass.services.async_call(domain, palvelu, {"entity_id": v}, blocking=True)
            except Exception as e:  # noqa: BLE001 — venttiilin virhe kerrotaan, ei kaada paloturvaa
                self.viimeisin_virhe = {"aika": int(time.time()), "palvelu": f"{domain}.{palvelu}", "viesti": str(e)[:160]}
                _LOGGER.warning("Klevra-paloturva: %s.%s epäonnistui: %s", domain, palvelu, e)
                if not auki:
                    # 🔴 Sulku ei mennyt perille (esim. LK 401): vettä ei merkitä suljetuksi, ja asukas saa kriittisen ilmoituksen.
                    self.p.vesi_sulku_epaonnistui(time.time(), v)
                    self._ilmoita({"aihe": "vuoto", "otsikko": "🚰 Veden sulku epäonnistui",
                                   "teksti": "Klevra yritti sulkea veden, mutta venttiili ei ottanut komentoa vastaan. Sulje vesi käsin.",
                                   "aika": int(time.time()), "kriittinen": True, "huoneet": []}, self.p.asetukset)
                    await self.tallenna()
                return
            if not auki:
                # Vasta kun venttiili otti sulun vastaan (ei enää heti komennon jälkeen).
                self.hass.bus.async_fire("klevra_vesi_suljettu", {"venttiili": v, "anturi": anturi})
                await self._sulku_kuitattu(v, anturi)
        self.hass.async_create_task(aja())

    async def _sulku_kuitattu(self, v, anturi):
        """«Vesi suljettu» vasta, kun venttiili itse kertoo olevansa kiinni (Home 1 19.12.2026). Jos kuittausta ei tule,
        asukas saa kriittisen ilmoituksen: vettä ei väitetä suljetuksi ilman laitteen vahvistusta."""
        odotettu = 0.0
        while self.venttiilin_tila(v) != "kiinni":
            if odotettu >= SULKU_KUITTAUS_S:
                self.p._kirjaa(time.time(), "vesi_sulku_kuittaamatta", venttiili=v)
                self._ilmoita({"aihe": "vuoto", "otsikko": "🚰 Veden sulkua ei kuitattu",
                               "teksti": "Klevra lähetti sulkukomennon, mutta venttiili ei ole kertonut olevansa kiinni. Tarkista vesi ja sulje se tarvittaessa käsin.",
                               "aika": int(time.time()), "kriittinen": True, "huoneet": []}, self.p.asetukset)
                await self.tallenna()
                return
            await asyncio.sleep(SULKU_KUITTAUS_VALI_S)
            odotettu += SULKU_KUITTAUS_VALI_S
        if anturi:
            nimi, huone = self.nimi(anturi), self.huone(anturi)
            paikka = f"{huone}: {nimi}" if huone and huone not in nimi else nimi
            self._ilmoita({"aihe": "vuoto", "otsikko": "🚰 Vesi suljettu",
                           "teksti": f"Vuoto: {paikka}. Venttiili on kiinni. Avaa vesi Klevra Homesta, kun vuoto on korjattu.",
                           "aika": int(time.time()), "kriittinen": True, "huoneet": [huone] if huone else []}, self.p.asetukset)

    def kuittaamatta(self):
        """Palvelimelle jokaisessa sillan kutsussa: mikä hälytys odottaa kuittausta. Palvelin toistaa puhelinilmoitusta tästä, kunnes rivi katoaa."""
        palo = None
        if self.p.aktiivinen:           # 🔴 `ilmoita` koskee vain puhelimia: paneeli ja sovellus näyttävät hälytyksen aina
            palo = {"alkoi": int(self.p.alkoi or 0), "laji": self.p.laji(), "huoneet": self.p.huoneet()[:10], "normaalit": self.p.normaalit(),
                    "ilmoita": bool(self.p.asetukset["ilmoitus"])}
        return {"palo": palo, "vuodot": [{"entity": e, "nimi": self._vuodon_nimi(e), "huone": r.get("huone"), "aika": int(r.get("aika") or 0),
                                          "kuivunut": bool(r.get("ohi")) or self.hass.states.get(e) is None}
                                         for e, r in sorted(self.p.vuodot.items())][:20]}

    def _vuoto_ilmoitus(self, eid):
        """Hälytin (1.56.0) ilmoittaa jo vuodosta, jos anturi on sen vuotoanturi → ei toista ilmoitusta.
        Vesisulusta kerrotaan aina."""
        h = getattr(self.hass.data.get("klevra_halytin"), "h", None)
        halytin_hoitaa = any(x.get("entity") == eid and x.get("laji") == "vuoto" for x in (getattr(h, "anturit", None) or []))
        suljettu = self.p.vesi.get("suljettu") and self.p.vesi.get("anturi") == eid
        nimi = self.nimi(eid)
        huone = self.huone(eid)
        paikka = f"{huone}: {nimi}" if huone and huone not in nimi else nimi
        if halytin_hoitaa and not suljettu:
            return
        # 🚰 Ennen venttiilin kuittausta «Klevra sulkee veden»; «Vesi suljettu» vasta kuittauksen jälkeen (_sulku_kuitattu).
        if halytin_hoitaa:
            otsikko, teksti = "🚰 Klevra sulkee veden", f"Vuoto: {paikka}. Klevra sulkee veden automaattisesti."
        else:
            otsikko = "💧 Vesivuoto: " + paikka
            teksti = ("Klevra sulkee veden automaattisesti. Tarkista paikka." if suljettu
                      else "Vuotoanturi havaitsi kosteutta. Tarkista paikka heti.")
        self._ilmoita({"aihe": "vuoto", "anturit": [eid], "otsikko": otsikko, "teksti": teksti, "aika": int(time.time()),
                       "kriittinen": True, "huoneet": [huone] if huone else []}, self.p.asetukset)

    def _tapahtuma(self, avain, huoneet=(), viive_s=0):
        """Valinnainen kuulutus Klevran kaiuttimiin (oletus pois). Ei saa estää ilmoitusta."""
        try:
            kl = self._lisaosa()
            if kl is not None:
                kl.ilmoita_tapahtuma(avain, [h for h in huoneet if h], viive_s)
        except Exception as e:  # noqa: BLE001
            _LOGGER.warning("Klevra-paloturva: tapahtumaa ei kuulutettu (%s)", type(e).__name__)

    def _ilmoita(self, ilm, a):
        if ilm.get("aihe") in TAPAHTUMAN_AANI:
            self._tapahtuma(TAPAHTUMAN_AANI[ilm["aihe"]], viive_s=TAPAHTUMA_VIIVE_S)
        if not a["ilmoitus"] and ilm.get("aihe") != "vuoto":
            return
        rivi = {"laji": "halytin", "id": next(_juokseva), **ilm}
        self.ilmoitukset.append(rivi)
        self.ilmoitukset = self.ilmoitukset[-10:]
        if a.get("ha_ilmoitus") and ilm.get("kriittinen"):
            self._companion(ilm["otsikko"], ilm["teksti"])
        # Palohälytys ei odota sillan seuraavaa kierrosta (pitkä kysely voi olla auki ~30 s).
        from .const import DOMAIN

        for silta in list((self.hass.data.get(DOMAIN) or {}).values()):
            if hasattr(silta, "laheta_ilmoitukset_heti"):
                self.hass.async_create_task(silta.laheta_ilmoitukset_heti())

    def _companion(self, otsikko, teksti):
        """Varakanava: Home Assistantin Companion-sovellusten kriittinen ilmoitus (soi myös äänettömällä)."""
        palvelut = (self.hass.services.async_services() or {}).get("notify", {})
        for p in sorted(palvelut):
            if not p.startswith("mobile_app_"):
                continue
            self._kutsu("notify", p, {"title": otsikko, "message": teksti, "data": {
                "push": {"sound": {"name": "default", "critical": 1, "volume": 1.0}, "interruption-level": "critical"},
                "ttl": 0, "priority": "high", "channel": "alarm_stream"}})
