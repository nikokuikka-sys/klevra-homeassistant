"""🕘 Ajastusten seuranta ja uusi yritys, Home Assistant -kerros (lisäosa 1.176.0). Säännöt: ajastusseuranta.py. Sopimus: docs/AJASTUSSEURANTA.md.

Kuuntelee vain tapahtumia, jotka Home Assistant lähettää joka tapauksessa: automaation ajo, palvelukutsu ja tilan muutos. Laitteilta ei kysytä mitään.
Kohteet luetaan automaation omista kutsuista (sama konteksti), joten viive, huone ja kerros näkyvät oikein, eikä keskeytynyt ajo näytä onnistuneelta.

🔴 Uusi yritys on pois, ellei palvelimen lupa ole voimassa. Lupa vanhenee itsestään (LUPA_ENINT_S), joten suljettu lippu ei jätä yrityksiä päälle.
🔴 Uusi yritys ohjaa vain valoa, jota sama ajastus juuri ohjasi, samalla komennolla, eikä koskaan, jos joku on koskenut valoon.
🔴 Kiellot ovat samat kuin Kotona/Poissa-laitteilla (poissalaitteet_ha.kielletty): ei lukkoa, ovea, hälytintä, venttiiliä, kiuasta, lämmitystä eikä laturia.
🔴 Ei yrityksiä palohälytyksen tai vesivuodon aikana. Laitteiden nimiä ei kirjata lokiin."""
from __future__ import annotations

import asyncio
import logging
import uuid
from collections import OrderedDict
from datetime import date, datetime, timedelta

from homeassistant.const import EVENT_CALL_SERVICE, EVENT_HOMEASSISTANT_STOP, EVENT_STATE_CHANGED
from homeassistant.core import Context, callback
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.start import async_at_started
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from . import ajastusseuranta as A, poissalaitteet as P, suojatut

_LOGGER = logging.getLogger(__name__)
AVAIN = "klevra_ajastusseuranta"
KIERROS_S = 10
TALLENNUS_S = 5
TAUKO_S = 600
ELOSSA_S = 900                  # näin usein tieto «Klevra oli käynnissä» levylle: muistikortti ei kulu
LUPA_ENINT_S = 26 * 3600
AJOJA, AJO_S = 50, 3 * 3600     # viiveellinen ajastus voi ohjata valoja vielä tuntien päästä
VAKAA_S = 5                     # verkkoon palannut laite: näin kauan paluusta komentoon
OHJAA = ("light", "switch", "homeassistant")


def hae(hass):
    return hass.data.get(AVAIN)


class _Kello:
    """Kodin paikallinen aika ja aurinko Home Assistantista."""

    def __init__(self, hass):
        self.hass = hass

    def paiva(self, ts):
        return dt_util.as_local(dt_util.utc_from_timestamp(ts)).date()

    def kello(self, pv: date, s):
        return dt_util.start_of_local_day(pv).replace(hour=s // 3600, minute=s % 3600 // 60, second=s % 60).timestamp()

    def aurinko(self, pv: date, laji):
        from homeassistant.helpers.sun import get_astral_event_date

        t = get_astral_event_date(self.hass, laji, pv)
        return t.timestamp() if t is not None else None


class AjastusSeuranta:
    def __init__(self, hass, lue_rivit, nyt=lambda: dt_util.utcnow().timestamp()):
        self.hass, self._lue_rivit, self._nyt = hass, lue_rivit, nyt
        self._varasto = Store(hass, 1, "klevra.ajastusseuranta")
        self.kello = _Kello(hass)
        self.ajastukset = {}            # tunnus → ajastusseuranta.lue()
        self.rivit = []                 # valmiit tulokset, vanhin ensin
        self.avoimet = {}               # id → valo, jonka tulos on kesken
        self.odottavat = {}             # id → poissa verkosta oleva valo, joka sytytetään sen palatessa
        self.ajot = OrderedDict()       # kontekstin tunnus → {tunnus, aika, kutsutut}
        self.nahty = {}                 # tunnus → {muoto, alkaen}: ajastusta ei seurata ajalta ennen sen tallennusta
        self.lupa_asti, self.valot = 0.0, set()
        self.alkaen = self.elossa = None
        self._kesken_levylla, self._kaynnistyi, self._viimeksi = [], nyt(), nyt()
        self._purut, self._vapaa, self._luettu, self._valmiina = [], True, False, False

    # ── Elinkaari ──

    async def kaynnista(self):
        try:
            d = await self._varasto.async_load() or {}
            self._luettu = True
        except Exception as e:  # noqa: BLE001 — lukuvirheen jälkeen ei tallenneta historian päälle
            _LOGGER.warning("Klevra: ajastusten historiaa ei voitu lukea (%s)", type(e).__name__)
            d = {}
        d, nyt = d if isinstance(d, dict) else {}, self._nyt()
        luku = lambda k: d[k] if isinstance(d.get(k), (int, float)) and not isinstance(d.get(k), bool) else None  # noqa: E731
        self.rivit = A.rajaa(A.siisti(d.get("rivit")), nyt)
        self.nahty = {k: v for k, v in (d.get("nahty") or {}).items() if isinstance(v, dict) and isinstance(v.get("alkaen"), (int, float))}
        self.valot = {x for x in d.get("valot") or [] if isinstance(x, str) and A.VALO.fullmatch(x)}
        self.lupa_asti = min(luku("lupa_asti") or 0.0, nyt + LUPA_ENINT_S)
        self.alkaen, self.elossa = luku("alkaen") or nyt, luku("elossa")
        self._kesken_levylla = [x for x in d.get("kesken") or [] if isinstance(x, dict)]
        await self.lue_ajastukset()
        bus = self.hass.bus
        self._purut = [bus.async_listen("automation_triggered", self._ajettu), bus.async_listen(EVENT_CALL_SERVICE, self._kutsuttu),
                       bus.async_listen(EVENT_STATE_CHANGED, self._muuttui), bus.async_listen("automation_reloaded", self._ladattu),
                       bus.async_listen(EVENT_HOMEASSISTANT_STOP, self._sammuu),
                       async_track_time_interval(self.hass, self._kierros, timedelta(seconds=KIERROS_S)),
                       async_at_started(self.hass, self._ha_valmis)]

    async def _ha_valmis(self, _hass):
        """Automaatiot käyvät vasta, kun Home Assistant on käynnistynyt: sitä ennen niistä ei tiedetä mitään."""
        await self.lue_ajastukset()
        nyt = self._nyt()
        self._kaynnistyi = self._viimeksi = nyt
        self._katko(nyt)
        self._valmiina = True

    @callback
    def lopeta(self):
        for p in self._purut:
            p()
        self._purut = []

    async def lue_ajastukset(self):
        try:
            rivit = await self.hass.async_add_executor_job(self._lue_rivit)
        except Exception as e:  # noqa: BLE001 — lukematon tiedosto: entinen luettelo jää voimaan
            _LOGGER.warning("Klevra: ajastuksia ei voitu lukea seurantaan (%s)", type(e).__name__)
            return
        nyt = self._nyt()
        self.ajastukset = {a["tunnus"]: a for a in map(A.lue, rivit or []) if a is not None}
        nahty = {}
        for t, a in self.ajastukset.items():
            muoto = repr((a["laukaisimet"], sorted(a["paivat"]) if a["paivat"] is not None else None, a["kerta"], sorted((e, k["suunta"]) for e, k in a["kohteet"].items())))
            v = self.nahty.get(t)
            nahty[t] = v if v and v.get("muoto") == muoto else {"muoto": muoto, "alkaen": nyt}
        self.nahty = nahty

    async def _ladattu(self, _tapahtuma):
        await self.lue_ajastukset()

    # ── Levy ──

    def _data(self):
        return {"rivit": self.rivit, "nahty": self.nahty, "lupa_asti": self.lupa_asti, "valot": sorted(self.valot), "alkaen": self.alkaen, "elossa": self._nyt(),
                "kesken": [{k: x[k] for k in ("tunnus", "laite", "suunta", "aika")} for x in self.avoimet.values()]}

    def _talteen(self):
        if self._luettu:
            self.elossa = self._nyt()
            self._varasto.async_delay_save(self._data, TALLENNUS_S)

    async def _sammuu(self, _tapahtuma):
        if self._luettu:
            await self._varasto.async_save(self._data())

    # ── Tapahtumat ──

    def _automaatio(self, eid):
        s = self.hass.states.get(str(eid))
        tid = str(s.attributes.get("id") or "") if s is not None else ""
        return self.ajastukset.get(tid[len(A.ETULIITE):]) if tid.startswith(A.ETULIITE) else None

    @callback
    def _ajettu(self, t):
        # Käsin käynnistetyllä ajolla ei ole laukaisinta (`source`): sitä ei verrata ajastuksen hetkeen.
        a = self._automaatio(t.data.get("entity_id")) if t.data.get("source") else None
        if a is None:
            return
        self.ajot[t.context.id] = {"tunnus": a["tunnus"], "aika": self._nyt(), "kutsutut": set(), "kosketut": set(), "tarkistettu": False}
        while len(self.ajot) > AJOJA:
            self.ajot.popitem(last=False)

    @callback
    def _kutsuttu(self, t):
        dom, p, data = t.data.get("domain"), t.data.get("service"), t.data.get("service_data") or {}
        # Odottava valo elää ajoa pidempään: käyttäjän komento pitää nähdä niin kauan kuin yksikin valo odottaa.
        if dom not in OHJAA or not (self.ajot or self.avoimet or self.odottavat):
            return
        if p not in A.PALVELUT and p != "toggle":
            return
        ajo, (idt, kaikki) = self.ajot.get(t.context.id), self._idt(dom, data)
        # 🔴 Kohde, jota ei saatu luettua, voi olla mikä tahansa seurattu valo: muille se on kosketus, mutta ajastuksen omaksi kohteeksi vain varmasti luettu.
        koskee = idt | {e for e in self._seuratut() if dom == "homeassistant" or e.startswith(dom + ".")} if kaikki else idt
        for c, muu in self.ajot.items():
            if c != t.context.id:
                muu["kosketut"] |= koskee
        if ajo is not None and p in A.PALVELUT:
            # Saman ajon uusi komento samalle valolle korvaa edellisen, ja uusi ajastus vanhan.
            self._pois(idt, t.context.id)
            ajo["kutsutut"].update(idt)
            for e in idt:
                self._seuraa(ajo["tunnus"], e, A.PALVELUT[p], {k: v for k, v in data.items() if k not in ("entity_id", "area_id", "floor_id", "device_id", "label_id")}, t.context.id)
            if kaikki:
                ajo["tarkistettu"] = True       # osa kohteista jäi lukematta: puuttuvista ei väitetä mitään
        # Muu kuin ajastuksen oma komento samalle valolle: joku tai jokin muu ohjaa sitä nyt.
        for x in [*self.avoimet.values(), *self.odottavat.values()]:
            if x["laite"] in koskee and t.context.id not in x["omat"]:
                x["koskettu"] = True

    def _seuratut(self):
        """Valot, joita koskeva komento pitää huomata: kesken olevat, odottavat ja käynnissä olevien ajojen kohteet."""
        return {x["laite"] for x in [*self.avoimet.values(), *self.odottavat.values()]} | {e for ajo in self.ajot.values() for e in (self.ajastukset.get(ajo["tunnus"]) or {}).get("kohteet", ())}

    def _idt(self, dom, data):
        """(kohteet, voiko koskea kaikkia). Tapahtumassa kohde on niin kuin se kirjoitettiin: «all», pilkkulista tai isot kirjaimet. Alue, kerros ja laite puretaan
        rekisteristä samalla säännöllä kuin Home Assistant. 🔴 Kohde, jota ei osata lukea, koskee jokaista: epäselvässä ei ohjata."""
        ulos = data.get("entity_id") or []
        ulos = [y.strip().lower() for e in ([ulos] if isinstance(ulos, str) else ulos if isinstance(ulos, (list, tuple, set)) else ["?"]) for y in str(e).split(",") if y.strip()]
        kaikki = any("." not in e and e != "none" for e in ulos)
        if any(data.get(k) for k in ("area_id", "floor_id", "device_id", "label_id")):
            try:
                ulos += self._kohdevalinta(dom, data)
            except Exception as e:  # noqa: BLE001 — uusi Home Assistant: kohdetta ei saatu
                kaikki = True
                _LOGGER.debug("Klevra: ajastuksen kohdetta ei voitu purkaa (%s)", type(e).__name__)
        return {e for e in ulos if A.VALO.fullmatch(e) and (dom == "homeassistant" or e.startswith(dom + "."))}, kaikki

    def _kohdevalinta(self, dom, data):
        """Alueen, kerroksen, laitteen ja tunnisteen entiteetit. Uusi moduuli ensin: `helpers.service`-funktio on Home Assistantissa merkitty poistuvaksi."""
        valinta = {k: data[k] for k in ("area_id", "floor_id", "device_id", "label_id") if data.get(k)}
        try:
            from homeassistant.helpers import target

            luokka = getattr(target, "TargetSelection", None) or target.TargetSelectorData
            r = target.async_extract_referenced_entity_ids(self.hass, luokka(valinta))
        except (ImportError, AttributeError):
            from homeassistant.core import ServiceCall
            from homeassistant.helpers import service

            r = service.async_extract_referenced_entity_ids(self.hass, ServiceCall(self.hass, dom, "turn_on", valinta))
        return [*r.referenced, *r.indirectly_referenced]

    def _valoksi(self):
        k = self.hass.data.get("klevra_kotipoissa")
        return self.valot | set((k.k.asetukset.get("valoksi") or []) if k is not None else [])

    def onko_valo(self, eid):
        s = self.hass.states.get(eid)
        nimi = (s.attributes.get("friendly_name") if s is not None else None) or ""
        if P.nimen_kielto(eid, nimi, True) == "a":
            return False
        return eid.startswith("light.") or eid in self._valoksi() or P.valosana(nimi)

    def _pois(self, idt, ctx):
        for i, x in list(self.avoimet.items()):
            if x["laite"] in idt:
                self.avoimet.pop(i)
                if ctx not in x["omat"]:
                    self._valmis(x, *(A.tulos({**x, "koskettu": True}, None, self._nyt())))
        for i, x in list(self.odottavat.items()):
            if x["laite"] in idt:
                self.odottavat.pop(i)

    def _seuraa(self, tunnus, eid, suunta, data, ctx=None, syy=None):
        if not self.onko_valo(eid):
            return None
        s, nyt = self.hass.states.get(eid), self._nyt()
        tila = s.state if s is not None else None
        x = {"id": uuid.uuid4().hex[:12], "tunnus": tunnus, "laite": eid, "suunta": suunta, "aika": nyt, "data": data, "omat": {ctx} if ctx else set(), "saavutti": nyt if tila == suunta else None,
             "jo": tila == suunta, "oma": False, "koskettu": False, "yrityksia": 0, "viimeksi": self._yhteydessa(s), "syy": syy,
             "muoto": self.nahty.get(tunnus, {}).get("muoto")}
        self.avoimet[x["id"]] = x
        self._talteen()
        return x

    def _yhteydessa(self, s):
        """Milloin poissa oleva laite oli viimeksi yhteydessä. None = ei tiedossa (Home Assistant käynnistyi vasta sen jälkeen)."""
        if s is None or s.state not in A.SULJETTU:
            return None
        t = s.last_changed.timestamp()
        return t if t > self._kaynnistyi + 120 else None

    @callback
    def _muuttui(self, t):
        if not (self.ajot or self.avoimet or self.odottavat):
            return
        eid, uusi, vanha = t.data.get("entity_id"), t.data.get("new_state"), t.data.get("old_state")
        if uusi is None:
            return
        if vanha is not None and vanha.state != uusi.state and not {vanha.state, uusi.state} & set(A.SULJETTU):
            for c, ajo in self.ajot.items():
                if c != t.context.id:
                    ajo["kosketut"].add(eid)
        for x in [*self.avoimet.values(), *self.odottavat.values()]:
            if x["laite"] != eid or (vanha is not None and vanha.state == uusi.state):
                continue
            oma = t.context.id in x["omat"]
            if uusi.state in A.SULJETTU:
                x["viimeksi"], x["palasi"] = (self._nyt() if vanha is not None and vanha.state not in A.SULJETTU else x["viimeksi"]), None
            elif uusi.state == x["suunta"]:
                if x["saavutti"] is None:
                    x["saavutti"], x["oma"], x["muun"] = self._nyt(), oma, x["koskettu"] and not oma
            elif vanha is not None and vanha.state not in A.SULJETTU:
                if not oma:
                    x["koskettu"] = True
            else:
                x["palasi"] = self._nyt()

    # ── Kierros ──

    async def _kierros(self, _hetki=None):
        if not self._vapaa or not self._valmiina:
            return
        self._vapaa = False
        try:
            await self.kierros()
        except Exception as e:  # noqa: BLE001 — seuranta ei saa kaataa mitään muuta
            _LOGGER.warning("Klevra: ajastusten seuranta keskeytyi (%s)", type(e).__name__)
        finally:
            self._vapaa = True

    async def kierros(self):
        nyt = self._nyt()
        self._ajojen_kohteet(nyt)
        self._kaynnistymatta(nyt)
        # Edellinen komento voi kestää: ajastus tai käyttäjä on voinut sillä välin ohjata seuraavaa valoa, joten luettelo ja aika luetaan joka kerta uudelleen.
        for x in list(self.avoimet.values()):
            if x["id"] in self.avoimet:
                await self._yrita(x, self._nyt())
            nyt = self._nyt()
            s = self.hass.states.get(x["laite"])
            v = A.tulos(x, s.state if s is not None else None, nyt)
            if v is not None and self.avoimet.pop(x["id"], None) is not None:
                self._valmis(x, *v)
        for x in list(self.odottavat.values()):
            if x["id"] in self.odottavat:
                await self._palasi(x, self._nyt())
        nyt = self._nyt()
        for c, ajo in list(self.ajot.items()):
            if nyt - ajo["aika"] > AJO_S:
                self.ajot.pop(c)
        if self.elossa is None or nyt - self.elossa >= ELOSSA_S:
            self._talteen()

    def _ajojen_kohteet(self, nyt):
        """Ajo alkoi, mutta valoa ei koskaan ohjattu: Home Assistant lopettaa ajon ensimmäiseen virheeseen."""
        for ajo in self.ajot.values():
            if ajo["tarkistettu"] or nyt - ajo["aika"] < A.YRITYKSET_S[0]:
                continue
            ajo["tarkistettu"], a = True, self.ajastukset.get(ajo["tunnus"])
            if a is None or not a["selva"]:
                continue
            for e, k in a["kohteet"].items():
                if e not in ajo["kutsutut"] and not any(x["laite"] == e for x in self.avoimet.values()):
                    x = self._seuraa(a["tunnus"], e, k["suunta"], k["data"], syy="ajo_keskeytyi")
                    if x is not None:
                        x["aika"], x["koskettu"] = ajo["aika"], e in ajo["kosketut"]

    def _paalla(self, tunnus):
        """(onko automaatio päällä, viimeksi ajettu). None = automaatiota ei ole ladattu."""
        for s in self.hass.states.async_all("automation"):
            if s.attributes.get("id") == A.ETULIITE + tunnus:
                v = s.attributes.get("last_triggered")
                v = dt_util.parse_datetime(v) if isinstance(v, str) else v
                return s.state == "on", v.timestamp() if isinstance(v, datetime) else None
        return None, None

    def _hetket(self, a, alku, loppu):
        return A.hetket(a, max(alku, self.nahty.get(a["tunnus"], {}).get("alkaen", loppu)), loppu, self.kello)

    def _kaynnistymatta(self, nyt):
        """Ajastuksen hetki meni, mutta automaatio ei käynnistynyt."""
        alku, loppu = self._viimeksi - A.KAYNNISTYS_S, nyt - A.KAYNNISTYS_S
        # Ennen Klevran käynnistymistä olleet hetket kuuluvat katkolle (_katko).
        alku, tauko = max(alku, self._kaynnistyi), nyt - self._viimeksi > TAUKO_S
        self._viimeksi = nyt
        if loppu > alku:
            # Kello hyppäsi tai kone seisoi: Home Assistant ei ollut käynnissä koko aikaa.
            self._puuttuvat(alku, loppu, *(("ha_poissa", "ha_kaynnistyi") if tauko else ("ei_kaynnistynyt", None)))

    def _katko(self, nyt):
        """Home Assistant tai koko koti oli pois. Ajetuista ajastuksista ei tiedetä lopputulosta, ajamattomat jäivät tekemättä."""
        for x in self._kesken_levylla:
            if isinstance(x.get("aika"), (int, float)) and x.get("suunta") in ("on", "off") and isinstance(x.get("laite"), str) and isinstance(x.get("tunnus"), str):
                self._kirjaa(x["tunnus"], x["laite"], x["suunta"], x["aika"], "ei_tiedossa", "ha_kaynnistyi")
        self._kesken_levylla = []
        if self.elossa is not None:
            self._puuttuvat(max(self.elossa, nyt - A.PAIVIA * 86400), nyt, "ha_poissa", "ha_kaynnistyi")
        self._talteen()

    def _puuttuvat(self, alku, loppu, syy, ajettu_syy):
        for a in self.ajastukset.values():
            if a["ehdollinen"] or not a["kohteet"]:
                continue
            paalla, viimeksi = self._paalla(a["tunnus"])
            if paalla is not True:
                continue
            for t in self._hetket(a, alku, loppu):
                ajettu = viimeksi is not None and viimeksi >= t - A.KAYNNISTYS_S
                if ajettu and ajettu_syy is None:
                    continue
                for e, k in a["kohteet"].items():
                    if self.onko_valo(e) and not any(r["laite"] == e and r["tunnus"] == a["tunnus"] and abs(r["aika"] - t) < A.VALMIS_S for r in self.rivit):
                        self._kirjaa(a["tunnus"], e, k["suunta"], t, *(("ei_tiedossa", ajettu_syy) if ajettu else ("tekematta", syy)))

    # ── Uusi yritys ──

    def voimassa(self, x):
        """Onko valon ajastus yhä sama kuin silloin, kun se ohjasi valoa. Poistettu, pois kytketty tai muutettu ajastus ei sytytä mitään."""
        return x.get("muoto") is not None and self.nahty.get(x["tunnus"], {}).get("muoto") == x["muoto"] and self._paalla(x["tunnus"])[0] is True

    def saa_yrittaa(self, eid):
        if self._nyt() >= self.lupa_asti:
            return False
        from . import yhdessa

        try:
            if yhdessa.hae(self.hass).halytys():
                return False
            return not self._laitteet().kielletty(eid, valoksi=self._valoksi())
        except Exception as e:  # noqa: BLE001 — epäselvässä tilanteessa ei ohjata
            _LOGGER.warning("Klevra: ajastuksen uutta yritystä ei voitu tarkistaa (%s)", type(e).__name__)
            return False

    def _laitteet(self):
        from .poissalaitteet_ha import PoissaLaitteet

        k = self.hass.data.get("klevra_kotipoissa")
        return k.laitteet if k is not None else PoissaLaitteet(self.hass, lambda: None, None)

    async def _komento(self, x):
        c = Context(parent_id=next(iter(x["omat"]), None))
        x["omat"].add(c.id)
        x["yrityksia"] += 1
        x["yritetty"] = self._nyt()
        dom = x["laite"].split(".", 1)[0]
        try:
            await asyncio.wait_for(suojatut.kutsu(self.hass, dom, "turn_" + x["suunta"], {**(x["data"] if x["suunta"] == "on" else {}), "entity_id": x["laite"]}, blocking=True, context=c), KIERROS_S)
        except Exception as e:  # noqa: BLE001 — tulos luetaan laitteen tilasta
            _LOGGER.info("Klevra: ajastuksen uusi yritys ei onnistunut (%s)", type(e).__name__)

    async def _yrita(self, x, nyt):
        s = self.hass.states.get(x["laite"])
        if A.yritetaanko(x, s.state if s is not None else None, nyt) and self.voimassa(x) and self.saa_yrittaa(x["laite"]):
            await self._komento(x)

    def jakson_loppu(self, x):
        """Milloin saman valon seuraava ajastettu sammutus on. None = ei tiedossa, jolloin palaavaa valoa ei sytytetä."""
        loput = [t for a in self.ajastukset.values() if (a["kohteet"].get(x["laite"]) or {}).get("suunta") == "off" and self._paalla(a["tunnus"])[0] is True
                 for t in A.hetket(a, x["aika"], x["aika"] + 86400, self.kello)[:1]]
        return min(loput, default=None)

    async def _palasi(self, x, nyt):
        """Poissa verkosta ollut valo: sytytys kerran, kun se palaa ja ajastuksen jakso on yhä kesken."""
        s = self.hass.states.get(x["laite"])
        if x["koskettu"] or s is None or nyt >= x["loppu"] or not self.voimassa(x):
            self.odottavat.pop(x["id"], None)
        elif x["saavutti"] is not None:
            self.odottavat.pop(x["id"], None)
            if x["oma"]:
                self._korjaa(x)
        elif s.state not in A.SULJETTU and x.get("palasi") and nyt - x["palasi"] >= VAKAA_S and not x.get("palautettu") and self.saa_yrittaa(x["laite"]):
            x["palautettu"] = True
            await self._komento(x)

    def _korjaa(self, x):
        for r in self.rivit:
            if r["id"] == x["id"]:
                r.update(tulos="uudella", syy=None, hetki=x["saavutti"], yrityksia=x["yrityksia"], oma=x["oma"])
        self._talteen()

    # ── Tulokset ──

    def _valmis(self, x, tulos, syy):
        self._kirjaa(x["tunnus"], x["laite"], x["suunta"], x["aika"], tulos, syy, id=x["id"], hetki=x["saavutti"], yrityksia=x["yrityksia"], oma=x["oma"], jo=x["jo"], viimeksi=x["viimeksi"])
        if tulos == "tekematta" and syy == "poissa_verkosta" and x["suunta"] == "on" and self._nyt() < self.lupa_asti and (loppu := self.jakson_loppu(x)):
            self.odottavat[x["id"]] = {**x, "loppu": loppu, "palasi": None}

    def _kirjaa(self, tunnus, laite, suunta, aika, tulos, syy=None, **muut):
        s = self.hass.states.get(laite)
        self.rivit.append({"id": uuid.uuid4().hex[:12], "tunnus": tunnus, "nimi": (self.ajastukset.get(tunnus) or {}).get("nimi") or None, "laite": laite,
                           "laite_nimi": (s.attributes.get("friendly_name") if s is not None else None), "suunta": suunta, "aika": aika, "tulos": tulos, "syy": syy,
                           "hetki": None, "yrityksia": 0, "oma": False, "jo": False, "viimeksi": None, **muut})
        self.rivit = A.rajaa(sorted(self.rivit, key=lambda r: r["aika"]), self._nyt())
        self._talteen()

    # ── Palvelimelle ──

    def aseta(self, tiedot):
        """{lupa_s, valot}: uuden yrityksen lupa sekunteina tästä hetkestä (0 = pois) ja käyttäjän valoiksi asettamat kytkimet."""
        s, v = tiedot.get("lupa_s"), tiedot.get("valot")
        if isinstance(s, bool) or not isinstance(s, (int, float)) or not 0 <= s <= LUPA_ENINT_S or not isinstance(v, list) or len(v) > 500 \
                or not all(isinstance(e, str) and A.VALO.fullmatch(e) for e in v):
            raise ValueError("asetus_ei_kelpaa")
        self.lupa_asti, self.valot = self._nyt() + s if s else 0.0, set(v)
        if not s:
            self.odottavat = {}
        self._talteen()

    def lopeta_odotus(self, id_):
        """«Älä sytytä enää tänään»."""
        x = self.odottavat.pop(str(id_), None) or self.avoimet.get(str(id_))
        if x is None:
            return False
        x["koskettu"] = True
        return True

    def kuvaus(self, jaettu=None):
        nyt, saa = self._nyt(), jaettu or (lambda _e: True)
        kesken = [{"id": x["id"], "tunnus": x["tunnus"], "laite": x["laite"], "suunta": x["suunta"], "aika": x["aika"], "hetki": x["saavutti"], "yrityksia": x["yrityksia"]} for x in self.avoimet.values() if saa(x["laite"])]
        return {"tuki": A.KYKY, "alkaen": self.alkaen, "nyt": nyt, "uusinta": nyt < self.lupa_asti, "rivit": [{**r, "odottaa": r["id"] in self.odottavat} for r in A.rajaa(self.rivit, nyt) if saa(r["laite"])],
                "kesken": kesken, "ajastukset": [{"tunnus": a["tunnus"], "nimi": a["nimi"], "ehdollinen": a["ehdollinen"], "paalla": self._paalla(a["tunnus"])[0] is True, "alkaen": self.nahty.get(a["tunnus"], {}).get("alkaen"), "laitteet": sorted(e for e in a["kohteet"] if self.onko_valo(e) and saa(e))} for a in self.ajastukset.values()]}
