"""🚿 Kovemmalle suihkun ajaksi: anturit, saunan tila ja kaiuttimen komennot. Säännöt: suihkuaani.py, docs/SUIHKUAANI.md.

🔴 Klevra säätää vain valittua kaiutinta omalla `volume_set`-komennollaan. Ryhmän muut kaiuttimet eivät muutu, eikä ryhmäsoitinta voi valita.
🔴 Entinen voimakkuus menee levylle ennen ensimmäistä porrasta. Home Assistantin uudelleenkäynnistys palauttaa sen.
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
from datetime import timedelta

from . import peruutus, suojatut, tallennus
from .oppiva import suihku_alkoi
from .suihkuaani import NAYTTEET_S, OLETUS, Ohjain, Suihku, SuihkuaaniVirhe, asetukset, nousi, sauna

_LOGGER = logging.getLogger(__name__)
AVAIN = "klevra_suihkuaani"
MP = "media_player"
VALI_S = 1                   # suihkun tai palautuksen aikana
KIERROS_S = 60               # lämpötilat saunan tunnistukseen
KUTSU_S = 8
ALKU_S = 10 * 60             # käynnistyksen jälkeen lämmön nousua ei vielä tiedetä
SAUNA_VALI_S = 5
SAUNATILA_S = 12 * 3600      # jumiin jäänyt saunatila ei ole enää käynnissä (sama raja kuin palvelimella)
SAUNA_NIMI = re.compile(r"(?i)saun|bastu|löyly|loyly|kiua")
KIUAS_NIMI = re.compile(r"(?i)kiua|bastuaggregat|sauna.?heater|harvia")
SAATO = ("volume_set", "volume_up", "volume_down")


class SuihkuaaniHa:
    def __init__(self, hass, kello=time.monotonic):
        from homeassistant.core import Context
        from homeassistant.helpers.storage import Store

        self.hass, self._kello = hass, kello
        self._varasto = Store(hass, 1, "klevra.suihkuaani")
        self.kaiuttimet, self.ohjaimet, self.suihkut = {}, {}, {}      # {eid: asetukset}, {eid: Ohjain}, {(anturi, tunnistus): Suihku}
        self.ctx = Context()
        self._saunasyy = {}                                              # {kosteusanturi: (aika, syy)}
        self._lammot = {}                                                # {lämpöanturi: [[aika, °C]]}
        self._purut, self._anturit, self._ajastin, self._levylla = [], None, None, {}
        self._alku, self._lukko, self._tyot = kello(), asyncio.Lock(), {}

    # ── Elinkaari ──

    async def lataa(self):
        from homeassistant.const import EVENT_CALL_SERVICE
        from homeassistant.helpers.event import async_track_time_interval
        from homeassistant.helpers.start import async_at_started

        d, _vioittunut = await tallennus.lue(self._varasto)            # vioittunut tiedosto = oletus pois
        d = d if isinstance(d, dict) else {}
        for eid, a in (d.get("kaiuttimet") or {}).items():
            try:
                self.kaiuttimet[eid] = asetukset(a)
            except SuihkuaaniVirhe:
                _LOGGER.warning("Klevra-suihkuääni: yhden kaiuttimen asetukset eivät kelvanneet")
        for eid, m in (d.get("kesken") or {}).items():
            if (o := Ohjain(m)).nostettu:
                self.ohjaimet[eid] = o
        self._levylla = self._kesken()

        def komento(t):
            self._komento(t)

        async def alkoi(_h):
            self._seuraa()
            self._ajasta()
        self._purut += [self.hass.bus.async_listen(EVENT_CALL_SERVICE, _callback(komento)), async_at_started(self.hass, alkoi),
                        async_track_time_interval(self.hass, _callback(lambda _nyt: self._minuutti()), timedelta(seconds=KIERROS_S))]

    def lopeta(self):
        for f in [*self._purut, self._anturit, self._ajastin]:
            if f is not None:
                f()
        for t in self._tyot.values():
            t.cancel()
        self._purut, self._anturit, self._ajastin = [], None, None

    # ── Levy ──

    def _kesken(self):
        return {e: m for e, o in self.ohjaimet.items() if (m := o.muisti)}

    async def _tallenna(self):
        kesken = self._kesken()
        await tallennus.varma(self._varasto, {"kaiuttimet": self.kaiuttimet, "kesken": kesken})
        self._levylla = kesken

    # ── Kosteus ──

    def _seuraa(self):
        from homeassistant.helpers.event import async_track_state_change_event

        if self._anturit is not None:
            self._anturit()
            self._anturit = None
        avaimet = {(a["anturi"], a["tunnistus"]) for a in self.kaiuttimet.values() if a["paalla"]}
        self.suihkut = {k: self.suihkut.get(k) or Suihku(suihku_alkoi) for k in avaimet}
        if avaimet:
            self._anturit = async_track_state_change_event(self.hass, sorted({k[0] for k in avaimet}), _callback(lambda e: self._kosteus(e.data["entity_id"], e.data.get("new_state"))))
            for eid in {k[0] for k in avaimet}:
                self._kosteus(eid, self.hass.states.get(eid))
        self._lampokierros()

    def _kosteus(self, eid, tila):
        c = _luku(tila)
        if c is None:
            return
        nyt = self._kello()
        for (anturi, tunnistus), s in self.suihkut.items():
            if anturi == eid:
                s.havainto(nyt, c, self._liike(eid) if tunnistus == "liike" else None)
        self._ajasta()

    def _minuutti(self):
        self._lampokierros()
        for (anturi, tunnistus), s in self.suihkut.items():
            if _luku(self.hass.states.get(anturi)) is not None:
                s.arvioi(self._kello(), self._liike(anturi) if tunnistus == "liike" else None)
        self._ajasta()

    def _huone(self, eid):
        from homeassistant.helpers import device_registry, entity_registry

        r = entity_registry.async_get(self.hass).async_get(eid)
        laite = device_registry.async_get(self.hass).async_get(r.device_id) if r is not None and r.device_id else None
        return (r.area_id or getattr(laite, "area_id", None)) if r is not None else None, getattr(r, "device_id", None)

    def liikeanturit(self, eid):
        """Samassa huoneessa olevat liiketunnistimet."""
        huone, _laite = self._huone(eid)
        return [s.entity_id for s in self.hass.states.async_all("binary_sensor") if s.attributes.get("device_class") in ("motion", "occupancy", "presence")
                and huone is not None and self._huone(s.entity_id)[0] == huone]

    def _liike(self, eid):
        """Milloin huoneessa viimeksi liikuttiin (oma kello), tai None."""
        from homeassistant.util import dt

        nyt, ajat = self._kello(), []
        for e in self.liikeanturit(eid):
            s = self.hass.states.get(e)
            if s is not None and s.state in ("on", "off"):
                ajat.append(nyt if s.state == "on" else nyt - (dt.utcnow() - s.last_changed).total_seconds())
        return max(ajat, default=None)

    # ── Sauna ──

    def _huoneen_lampo(self, anturi):
        """Kosteusanturin oma lämpötila, tai muu saman huoneen lämpötila."""
        huone, laite = self._huone(anturi)
        l = [(self._huone(s.entity_id)[1] != laite, s.entity_id) for s in self.hass.states.async_all("sensor") if s.attributes.get("device_class") == "temperature"
             and not self._apuanturi(s.entity_id) and (laite is not None and self._huone(s.entity_id)[1] == laite or huone is not None and self._huone(s.entity_id)[0] == huone)]
        return min(l)[1] if l else None

    def _apuanturi(self, eid):
        """Laitteen sisäinen lämpötila (rele, kaiutin) ei kerro huoneesta."""
        from homeassistant.helpers import entity_registry

        r = entity_registry.async_get(self.hass).async_get(eid)
        return r is not None and (r.entity_category is not None or bool(r.disabled_by))

    def _saunan_mittarit(self):
        """{lämpöanturi: varma}. Varma = asukas on valinnut sen saunan mittariksi, muuten nimi kertoo saunasta."""
        ulos = {}
        for s in self.hass.states.async_all("sensor"):
            if s.attributes.get("device_class") == "temperature" and "klevra_mittari" not in s.attributes and not self._apuanturi(s.entity_id) \
                    and SAUNA_NIMI.search(f"{s.attributes.get('friendly_name') or ''} {self._huoneen_nimi(s.entity_id)} {s.entity_id}"):
                ulos[s.entity_id] = False
        for e in self.hass.config_entries.async_entries("klevra"):
            ulos.update({k: True for k in e.options.get("kiukaat") or {}})
        oppi = self.hass.data.get("klevra_saunaoppi")
        if oppi is not None and oppi.asetukset.get("paalla") and oppi.asetukset.get("anturi"):
            ulos[oppi.asetukset["anturi"]] = True
        puhaltimet = self.hass.data.get("klevra_puhaltimet")
        for r in getattr(puhaltimet, "data", {}).values():
            if r.get("sauna_lampo"):
                ulos[r["sauna_lampo"]] = True
        return ulos

    def _huoneen_nimi(self, eid):
        from homeassistant.helpers import area_registry

        alue = area_registry.async_get(self.hass).async_get_area(self._huone(eid)[0] or "")
        return alue.name if alue is not None else ""

    def _lampotila(self, eid):
        """paalla = kuuma, vielä lämmin tai lämpenee nopeasti."""
        from .puhallin import _lampo
        from .suihkuaani import SAUNA_KUUMA

        c = _lampo(self.hass.states.get(eid), SAUNA_KUUMA + 10)        # jumiin jäänyt kuuma lukema = ei tietoa
        if c is None:
            return None
        return "paalla" if c >= SAUNA_KUUMA or nousi(self._lammot.get(eid, []), self._kello()) else "pois"

    def _saunatila(self):
        """Klevran saunatilan automaatiot: (löytyikö, onko käynnissä)."""
        from homeassistant.util import dt

        l = {str(s.attributes["id"])[7:]: s for s in self.hass.states.async_all("automation") if str(s.attributes.get("id") or "").startswith("klevra_psaunatila")}
        for t, s in l.items():
            if t.endswith("_liike"):
                if s.state == "on":
                    return True, True
            elif not t.endswith("_pois"):
                pois = l.get(f"{t}_pois")
                alku, loppu = (dt.parse_datetime(str(x.attributes.get("last_triggered") or "")) if x is not None else None for x in (s, pois))
                if alku is not None and (dt.utcnow() - alku).total_seconds() < SAUNATILA_S and (loppu is None or loppu < alku):
                    return True, True
        return bool(l), False

    def saunan_tila(self):
        """Miksi sauna estää äänen noston, tai None."""
        from homeassistant.helpers import area_registry

        mittarit = self._saunan_mittarit()
        lahteet = [{"varma": v, "tila": self._lampotila(e)} for e, v in mittarit.items()]
        loydetty, kaynnissa = self._saunatila()
        oppi, puhaltimet = self.hass.data.get("klevra_saunaoppi"), self.hass.data.get("klevra_puhaltimet")
        if kaynnissa or oppi is not None and oppi.asetukset.get("paalla") and oppi.sauna.tila != "lepo" \
                or any(o.tila in ("sauna", "kuivaus") for o in getattr(puhaltimet, "oppivat", {}).values()):
            lahteet.append({"varma": True, "tila": "paalla"})
        for s in self.hass.states.async_all(("sensor", "switch", "climate", "input_boolean")):
            nimi, alue = f"{s.attributes.get('friendly_name') or ''} {s.entity_id}", s.entity_id.split(".", 1)[0]
            if s.attributes.get("kiuas_tila_anturi"):
                tila, varma = {"lampenee": "paalla", "yllapito": "paalla", "pois": "pois"}.get(s.state), True
            elif alue == "sensor":
                if s.attributes.get("device_class") != "power" or not KIUAS_NIMI.search(nimi) or (w := _luku(s)) is None:
                    continue
                w *= 1000 if s.attributes.get("unit_of_measurement") == "kW" else 1
                tila, varma = "paalla" if w > 500 else "pois", False
            elif alue == "input_boolean" and re.search(r"(?i)saunatila|sauna_?(mode|paalla|on)\b", nimi) or alue != "input_boolean" and KIUAS_NIMI.search(nimi) \
                    or alue == "climate" and SAUNA_NIMI.search(nimi):
                if self._apuanturi(s.entity_id):
                    continue
                tila, varma = None if s.state in ("unavailable", "unknown") else "pois" if s.state == "off" else "paalla", False
            else:
                continue
            lahteet.append({"varma": varma, "tila": tila})
        loydetty = loydetty or bool(mittarit) or bool(lahteet) or any(SAUNA_NIMI.search(a.name) for a in area_registry.async_get(self.hass).async_list_areas())
        syy = sauna(lahteet, loydetty)
        return syy or ("sauna_ei_tietoa" if loydetty and self._kello() - self._alku < ALKU_S else None)

    def _este_sauna(self, a):
        """Saunan tila tai huoneen nopea lämpeneminen. Koko kodin tilat luetaan enintään SAUNA_VALI_S:n välein."""
        nyt, v = self._kello(), self._saunasyy.get(a["anturi"])
        if v is None or nyt - v[0] >= SAUNA_VALI_S:
            v = self._saunasyy[a["anturi"]] = (nyt, self._lue_sauna(a))
        return v[1]

    def _lue_sauna(self, a):
        try:
            lampo = self._huoneen_lampo(a["anturi"])
            return self.saunan_tila() or ("huone_lampenee" if lampo and nousi(self._lammot.get(lampo, []), self._kello()) else None)
        except Exception as e:  # noqa: BLE001 — 🔴 epäselvä tila ei nosta ääntä
            _LOGGER.warning("Klevra-suihkuääni: saunan tilaa ei saatu (%s)", type(e).__name__)
            return "sauna_ei_tietoa"

    def _lampokierros(self):
        """Lämpötilat muistiin nousun tunnistusta varten. Vain, kun toiminto on käytössä."""
        antureita = [a["anturi"] for a in self.kaiuttimet.values() if a["paalla"]]
        if not antureita:
            self._lammot = {}
            return
        nyt, uudet = self._kello(), {}
        for eid in {*self._saunan_mittarit(), *filter(None, map(self._huoneen_lampo, antureita))}:
            vanhat = [x for x in self._lammot.get(eid, []) if x[0] > nyt - NAYTTEET_S]
            c = _luku(self.hass.states.get(eid))
            uudet[eid] = vanhat if c is None else [*vanhat, [nyt, c]]
        self._lammot = uudet

    # ── Ääni ──

    def _tilanne(self, eid):
        from . import soittovuoro, yhdessa
        from .kaiuttimet import AVAIN as KAIUTTIMET

        a, st, nyt = self.kaiuttimet.get(eid, OLETUS), self.hass.states.get(eid), self._kello()
        s = self.suihkut.get((a["anturi"], a["tunnistus"])) if a["paalla"] else None
        ei = st is None or st.state in ("unavailable", "unknown")
        v = None if ei else st.attributes.get("volume_level")
        k, t, h = self.hass.data.get(KAIUTTIMET), self.hass.data.get("klevra_tahdistus"), self.hass.data.get("klevra_musiikkiajastus")
        return {"taso": round(v * 100) if isinstance(v, (int, float)) else None, "mykka": not ei and st.attributes.get("is_volume_muted") is True,
                "soi": not ei and st.state in ("playing", "buffering"), "suihku": s is not None and s.tarkista(nyt), "sauna": self._este_sauna(a) if a["anturi"] else None,
                "hiljaista": k is not None and k._hiljaista(), "halytys": yhdessa.hae(self.hass).halytys(), "kuulutus": soittovuoro.hae(self.hass)._kuuluttaa(),
                "varattu": t is not None and bool(t.kesken()) or h is not None and h.saataa(eid)}

    def _kaynnissa(self):
        return any(o.nostettu for o in self.ohjaimet.values()) or any(s.kaynnissa for s in self.suihkut.values())

    def _ajasta(self):
        from homeassistant.helpers.event import async_track_time_interval

        if self._ajastin is None and self._kaynnissa():
            self._ajastin = async_track_time_interval(self.hass, self._kierros, timedelta(seconds=VALI_S))

    async def _kierros(self, _nyt=None):
        if self._lukko.locked():
            return
        async with self._lukko:
            for eid in {*self.ohjaimet, *(e for e, a in self.kaiuttimet.items() if a["paalla"])}:
                try:
                    await self._yksi(eid)
                except Exception as e:  # noqa: BLE001 — yksi kaiutin ei saa pysäyttää muita
                    _LOGGER.warning("Klevra-suihkuääni: kaiutinta ei voitu ohjata (%s)", type(e).__name__)
            if not self._kaynnissa() and self._ajastin is not None:
                for eid in list(self.ohjaimet):
                    self.ohjaimet[eid].askel(self._kello(), self._tilanne(eid), self.kaiuttimet.get(eid, OLETUS))      # lukko auki seuraavaan suihkuun
                self._ajastin()
                self._ajastin = None

    async def _yksi(self, eid):
        o = self.ohjaimet.setdefault(eid, Ohjain())
        if o.nostettu and self.hass.states.get(eid) is None and eid not in self._soittimet():
            o.vapauta()                                                  # kaiutin on poistettu
        komento = o.askel(self._kello(), self._tilanne(eid), self.kaiuttimet.get(eid, OLETUS))
        if self._kesken() != self._levylla:
            try:
                await self._tallenna()
            except tallennus.TallennusVirhe:
                _LOGGER.warning("Klevra-suihkuääni: tallennus ei onnistunut, ääntä ei nosteta")
                if o.suunta > 0 and not o.omat:                          # ensimmäistä porrasta ei ole vielä annettu
                    o.vapauta(lukko=True)
                    return
        if komento is not None and ((t := self._tyot.get(eid)) is None or t.done()):
            self._tyot[eid] = self.hass.async_create_background_task(self._aseta_taso(eid, komento), "klevra_suihkuaani")

    async def _aseta_taso(self, eid, taso):
        try:
            async with asyncio.timeout(KUTSU_S):
                await peruutus.vastaus(suojatut.kutsu(self.hass, MP, "volume_set", {"entity_id": eid, "volume_level": taso / 100}, blocking=True, context=self.ctx))
        except Exception as e:  # noqa: BLE001 — säännöt yrittävät uudelleen
            _LOGGER.info("Klevra-suihkuääni: voimakkuutta ei saatu asetettua (%s)", type(e).__name__)

    def _komento(self, t):
        """Asukkaan komento samaan kaiuttimeen. Automaation komento (oma ilmoitus) arvioidaan tasosta, johon kaiutin jää."""
        from . import yhdessa
        from .musiikkiajastus_ha import MusiikkiajastusHa

        d, nostetut = t.data, {e for e, o in self.ohjaimet.items() if o.nostettu}
        if not nostetut or d.get("domain") != MP or d.get("service") not in SAATO or t.context.id == self.ctx.id or t.context.parent_id is not None or yhdessa.hae(self.hass).halytys():
            return
        for e in MusiikkiajastusHa._osuvat(self, d.get("service_data") or {}, nostetut):
            self.ohjaimet[e].kayttaja()

    # ── Muut toiminnot kysyvät ──

    def taso_ennen(self, eid, nyt):
        """Kaiuttimen tavallinen voimakkuus (0–1), kun `nyt` on Klevran suihkun ajaksi nostama."""
        o = self.ohjaimet.get(eid)
        return o.ennen / 100 if o is not None and o.nostettu and o.ennen < round(nyt * 100) <= o.tavoite + 3 else nyt

    async def luovuta(self, eidt):
        """Toinen toiminto palauttaa entisen voimakkuuden itse (kaiuttimien mittaus)."""
        omat = [o for e, o in self.ohjaimet.items() if e in eidt and o.nostettu]
        for o in omat:
            o.vapauta(lukko=True)
        if omat:
            await self._tallenna()

    # ── Sovellus ──

    def _soittimet(self):
        from homeassistant.helpers import entity_registry

        return {e.entity_id for e in entity_registry.async_get(self.hass).entities.values() if e.platform == "music_assistant" and e.domain == MP and not e.disabled_by
                and ((s := self.hass.states.get(e.entity_id)) is None or s.attributes.get("mass_player_type") != "group")}

    def anturit(self, jaettu=None):
        ulos = []
        for s in self.hass.states.async_all("sensor"):
            if s.attributes.get("device_class") == "humidity" and not self._apuanturi(s.entity_id) and (jaettu is None or jaettu(s.entity_id)):
                c = _luku(s)
                ulos.append({"id": s.entity_id, "nimi": str(s.attributes.get("friendly_name") or s.entity_id)[:80], "huone": self._huoneen_nimi(s.entity_id) or None,
                             "kosteus": round(c) if c is not None else None, "liike": bool(self.liikeanturit(s.entity_id))})
        return sorted(ulos, key=lambda x: x["nimi"].lower())[:60]

    def kuvaus(self, jaettu=None):
        rivit = []
        for eid in sorted(self._soittimet()):
            if jaettu is not None and not jaettu(eid):
                continue
            a, o = self.kaiuttimet.get(eid, OLETUS), self.ohjaimet.get(eid)
            h = self._tilanne(eid) if a["paalla"] or o is not None and o.nostettu else None
            rivit.append({"id": eid, "huone": self._huoneen_nimi(eid) or None, "asetukset": a, "suihku": bool(h and h["suihku"]), "nostettu": o is not None and o.nostettu,
                          "koe": o is not None and o.koe is not None, "palautuu": o is not None and o.suunta < 0, "ennen": o.ennen if o is not None else None,
                          "taso": h["taso"] if h else None, "syy": o.syy if o is not None else None, "este": h["sauna"] if h else None})
        return {"kaiuttimet": rivit, "anturit": self.anturit(jaettu)}

    async def tee(self, tiedot, jaettu=None):
        eid, teko = tiedot.get("id"), tiedot.get("teko")
        if eid not in self._soittimet() or jaettu is not None and not jaettu(eid):
            raise SuihkuaaniVirhe("kaiutinta_ei_loydy")
        if teko == "palauta":
            if (o := self.ohjaimet.get(eid)) is not None:
                o.palauta()
            return
        if teko not in ("aseta", "kokeile"):
            raise SuihkuaaniVirhe("ei_kelpaa")
        vanhat = self.kaiuttimet.get(eid)
        a = asetukset(tiedot.get("asetukset") or {}, vanhat)
        if a["anturi"] is not None and a["anturi"] != (vanhat or {}).get("anturi") and a["anturi"] not in {x["id"] for x in self.anturit(jaettu)}:
            raise SuihkuaaniVirhe("anturia_ei_loydy")
        if a["tunnistus"] == "liike" and a["paalla"] and not self.liikeanturit(a["anturi"]):
            raise SuihkuaaniVirhe("ei_liiketunnistinta")
        async with self._lukko:
            await (self._aseta(eid, a, vanhat) if teko == "aseta" else self._kokeile(eid, a))

    async def _aseta(self, eid, a, vanhat):
        self.kaiuttimet[eid] = a
        try:
            await self._tallenna()
        except tallennus.TallennusVirhe:
            self.kaiuttimet = {**self.kaiuttimet, eid: vanhat} if vanhat else {k: v for k, v in self.kaiuttimet.items() if k != eid}
            raise SuihkuaaniVirhe("ei_tallentunut") from None
        self._seuraa()

    async def _kokeile(self, eid, a):
        o = self.ohjaimet.setdefault(eid, Ohjain())
        h = self._tilanne(eid)
        h["sauna"] = self._este_sauna(a) if a["anturi"] else self.saunan_tila()
        if o.nostettu:
            raise SuihkuaaniVirhe("kesken")
        if h["taso"] is None:
            raise SuihkuaaniVirhe("ei_vastaa")
        if syy := o.este(h):
            raise SuihkuaaniVirhe(syy)
        if not o.aloita(self._kello(), h, a, koe=True):
            raise SuihkuaaniVirhe("jo_kovalla")
        try:
            await self._tallenna()
        except tallennus.TallennusVirhe:
            o.vapauta()
            raise SuihkuaaniVirhe("ei_tallentunut") from None
        self._ajasta()


def _callback(f):
    from homeassistant.core import callback

    return callback(f)


def _luku(tila):
    try:
        c = float(tila.state)
    except (AttributeError, TypeError, ValueError):
        return None
    return c if c == c and abs(c) != float("inf") else None


def hae(hass) -> SuihkuaaniHa | None:
    return hass.data.get(AVAIN)
