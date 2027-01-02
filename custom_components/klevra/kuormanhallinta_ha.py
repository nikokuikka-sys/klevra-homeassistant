"""Paikallinen kuormanhallinta, Home Assistant -kerros (HALLINTA_VERSIO 86). Säännöt: kuormanhallinta.py.

Tila `.storage/klevra.kuorma`-varastoon (säilyy HA:n uudelleenkäynnistyksen yli). Laskenta ajetaan MITTARIN TILATAPAHTUMISTA
(ei pollausta; vähintään 2 s välein) sekä varmistuksena 15 s välein, jotta vanhentunut lukema huomataan. Lokiin vain entiteetti,
tila ja ampeerit.

⏱ JÄLKIAJO (2.1.2027): tapahtuma, joka tulee alle 2 s edellisestä ajosta tai kesken ajon, ei enää putoa pois. Sen tilalle ajetaan yksi
laskenta heti, kun väli täyttyy. Ennen kuorman nousu heti laskennan jälkeen huomattiin vasta seuraavasta tapahtumasta tai 15 s varmistuksesta.

🏠 HALLINTA 141: palvelimen jokainen hyväksytty vastaus kirjataan (`palvelin_kuultu`). Kun palvelimesta ei kuulu, asetukset eivät vanhene
(kuormanhallinta.py). Asetukset saa pois myös kotona: Home Assistantin palvelu `klevra.kuorma_pois`.
"""
from datetime import timedelta
import logging
import time

from homeassistant.core import callback
from homeassistant.helpers.event import async_call_later, async_track_state_change_event, async_track_time_interval
from homeassistant.helpers.storage import Store

from . import kotiloki_ha, suojatut
from .kuormanhallinta import KuormaHallinta, KuormaVirhe
from .lataus_aikataulu_ha import LATAUS_AVAIN
from .mittayksikko import teho_kerroin, virta_kerroin

_LOGGER = logging.getLogger(__name__)
KUORMA_AVAIN = "klevra_kuorma"
PALVELU_POIS = "kuorma_pois"
MIN_VALI_S = 2.0


class KuormaHa:
    def __init__(self, hass):
        self.hass = hass
        self._varasto = Store(hass, 1, "klevra.kuorma")
        self.k = KuormaHallinta()
        self._purut = []
        self._seuranta = None
        self._seurattavat = ()
        self._viimeksi = 0.0
        self._lukossa = False
        self._jalkiajo = None

    async def lataa(self):
        self.k = KuormaHallinta(await self._varasto.async_load())
        self._purut.append(async_track_time_interval(self.hass, self._tick, timedelta(seconds=15)))
        self._seuraa()
        o = self._lataus()
        if o is not None:
            o.suodata = self.suodata_aikataulu
        from .const import DOMAIN
        if not self.hass.services.has_service(DOMAIN, PALVELU_POIS):
            self.hass.services.async_register(DOMAIN, PALVELU_POIS, self._palvelu_pois)
        await self._aja()

    async def tallenna(self):
        await self._varasto.async_save(self.k.talteen())

    def lopeta(self):
        o = self._lataus()
        if o is not None and o.suodata == self.suodata_aikataulu:
            o.suodata = None
        for p in self._purut:
            p()
        self._purut = []
        if self._seuranta:
            self._seuranta()
            self._seuranta = None
        if self._jalkiajo:
            self._jalkiajo()
            self._jalkiajo = None

    # ── Lukemat ────────────────────────────────────────────────────────

    def _lataus(self):
        return self.hass.data.get(LATAUS_AVAIN)

    def laite(self, entity_id):
        o = self._lataus()
        return o.laite(entity_id) if o is not None else None

    def lukema(self, entity_id, laji=None):
        """(arvo, ika_s). 🔴 Ikä on `last_reported` (HA päivittää sen joka raportilla, myös kun arvo ei muutu); arvo None, kun
        entiteettiä ei ole, se on unavailable/unknown, ei ole luku tai sen yksikköä ei tunneta. Teho watteina, virta ampeereina.
        `laji` = mitä kuormanhallinta tältä anturilta lukee: "teho" tai "vaiheet" (vaihevirta)."""
        s = self.hass.states.get(entity_id)
        if s is None:
            return (None, None)
        nahty = getattr(s, "last_reported", None) or s.last_updated
        ika = max(0.0, time.time() - nahty.timestamp())
        try:
            arvo = float(s.state)
        except (TypeError, ValueError):
            return (None, ika)
        if arvo != arvo:
            return (None, ika)
        if not entity_id.startswith("sensor."):
            return (arvo, ika)                       # laturin virran säätö (number): oma asteikko, ei mittaus
        # 🔴 Mittaus ilman tunnettua yksikköä ei ole lukema: 6,9 voi olla kilowatteja, ja silloin laturi saisi täyden virran. None → pienin virta.
        yks = (s.attributes or {}).get("unit_of_measurement")
        # Suureen on oltava se, jota kysytään: 30 A ei ole 30 W eikä 230 W ole 230 A.
        k = {"teho": teho_kerroin, "vaiheet": virta_kerroin}[laji](yks) if laji else teho_kerroin(yks) or virta_kerroin(yks)
        return (arvo * k if k else None, ika)

    def katto(self, virta_eid):
        """Aikataulun virta nyt (lataus_aikataulu) tai {} = ei aikataulua (katto = max_a)."""
        o = self._lataus()
        r = o.a.a.get(virta_eid) if o is not None else None
        if r is None:
            return {}
        if r.get("tauko_asti") and time.time() < r["tauko_asti"]:
            return {"ohita": True}          # käsin-tauko: kumpikaan ei ohjaa
        i = o.a._jakso(r, time.time())
        if i is None:
            return {"ohita": True}          # aikataulun tauko: kytkin pois, ei kuormanhallintaa
        return {"ampeerit": r["jaksot"][i]["ampeerit"]}

    def suodata_aikataulu(self, toimet):
        """🔴 Aikataulun komennot kuormanhallinnan läpi: virta ei yli kuorman sallimaa, eikä aikataulu käynnistä laturia, jonka
        kuormanhallinta on pysäyttänyt. Aikataulun odotus sovitetaan, jottei se tulkitse muutosta käsin-muutokseksi."""
        ulos = []
        o = self._lataus()
        for laji, eid, arvo in toimet:
            if laji == "virta":
                rj = self.k.rajoite(eid)
                if rj is not None:
                    uusi = min(arvo, rj["ampeerit"])
                    if rj["pysaytetty"]:
                        self._korjaa_odotus(eid, None)
                        continue
                    if uusi != arvo:
                        self._korjaa_odotus(eid, uusi)
                        arvo = uusi
            elif laji == "kytkin" and arvo == "on":
                ve = next((v for v, r in self.k.a.items() if r["kytkin"] == eid), None)
                rj = self.k.rajoite(ve) if ve else None
                if rj is not None and rj["pysaytetty"]:
                    r = o.a.a.get(ve) if o is not None else None
                    if r and r.get("odotettu"):
                        r["odotettu"]["kytkin"] = "off"
                    continue
            self.k.sovita(laji, eid, arvo, time.time())
            ulos.append((laji, eid, arvo))
        return ulos

    def _korjaa_odotus(self, virta_eid, a):
        o = self._lataus()
        r = o.a.a.get(virta_eid) if o is not None else None
        if r and r.get("odotettu") and a is not None:
            r["odotettu"]["virta"] = a

    # ── Pyynnöt (hallinta.py) ──────────────────────────────────────────

    async def aseta(self, tiedot):
        t = tiedot or {}
        v, k = t.get("virta_entity"), t.get("kytkin_entity")
        tulos = self.k.aseta(v, k, t.get("kh"), t.get("versio"), t.get("voimassa_asti"), t.get("asetukset"),
                             self.laite(v) if isinstance(v, str) else None, self.laite(k) if isinstance(k, str) else None, time.time())
        self._seuraa()
        kotiloki_ha.kuorma(self.hass, self, "asetukset")
        await self._aja()
        _LOGGER.info("kuormanhallinta %s versio %s", v, t.get("versio"))
        return {"voimassa_asti": tulos["voimassa_asti"], **self.kuvaus()}

    async def poista(self, virta_entity=None):
        toimet = self.k.poista(virta_entity, self.laite, self.lukema, time.time())
        await self._tee(toimet)
        self._seuraa()
        kotiloki_ha.kuorma(self.hass, self, "poistettu")
        await self.tallenna()
        return {"poistettu": True}

    def palvelin_kuultu(self):
        """Sillan jokaisesta hyväksytystä vastauksesta (__init__.py `_kasittele`). Levylle seuraavan tallennuksen mukana."""
        self.k.palvelin_kuultu(time.time())

    def palvelin_hylkasi(self):
        """Palvelin vastasi 401: tunnus ei kelpaa. Jos tämä jatkuu tunnin, asetukset vanhenevat (paikka on poistettu)."""
        self.k.palvelin_hylkasi(time.time())

    async def _palvelu_pois(self, kutsu):
        """`klevra.kuorma_pois`: asetukset pois kotona, kun palvelimeen ei saada yhteyttä. Sama palautus kuin palvelimen poistossa: virta nousee
        enintään siihen, minkä tuore mittaus sallii. Jos palvelin on yhteydessä ja kuormanhallinta on sovelluksessa päällä, se lähettää asetukset uudelleen."""
        eid = (kutsu.data or {}).get("entity_id")
        try:
            await self.poista(eid if isinstance(eid, str) else None)
        except KuormaVirhe as e:
            _LOGGER.warning("kuorma_pois hylättiin: %s", e)

    def kuvaus(self):
        return self.k.kuvaus(time.time())

    def sydan(self):
        return self.k.sydan(time.time())

    # ── Ajo ────────────────────────────────────────────────────────────

    def _seuraa(self):
        eidit = tuple(sorted({e for r in self.k.a.values() for e in (*r["mittari"], *r["laturi"], r["kytkin"])} | set(self.k.a)))
        if eidit == self._seurattavat:
            return
        if self._seuranta:
            self._seuranta()
            self._seuranta = None
        self._seurattavat = eidit
        if eidit:
            self._seuranta = async_track_state_change_event(self.hass, list(eidit), self._tapahtuma)

    @callback
    def _tapahtuma(self, _event):
        odotus = MIN_VALI_S - (time.time() - self._viimeksi)
        if odotus <= 0 and not self._lukossa:
            self.hass.async_create_task(self._aja())
        elif self._jalkiajo is None:             # liian pian tai ajo kesken: yksi jälkiajo, ei jonoa
            self._jalkiajo = async_call_later(self.hass, min(MIN_VALI_S, max(odotus, 0.1)), self._jalki)

    async def _jalki(self, _nyt):
        self._jalkiajo = None
        if self._lukossa:                        # edellinen ajo on yhä kesken (hidas komento): se luki arvot ennen tätä tapahtumaa
            self._jalkiajo = async_call_later(self.hass, MIN_VALI_S, self._jalki)
            return
        await self._aja()

    async def _tick(self, _nyt):
        await self._aja()

    async def _aja(self):
        if self._lukossa:
            return
        self._lukossa = True
        try:
            self._viimeksi = time.time()
            toimet = self.k.tick(time.time(), self.laite, self.lukema, self.katto)
            await self._tee(toimet)
            kotiloki_ha.kuorma(self.hass, self)      # 🧾 päätöksen jälki muutoskohdissa (ei mitään, kun omistaja ei ole kytkenyt kotilokia)
            if toimet or self._viimeksi - getattr(self, "_tallennettu", 0) > 60:
                self._tallennettu = self._viimeksi
                await self.tallenna()
        finally:
            self._lukossa = False

    def _sovita_aikatauluun(self, toimet):
        """Aikataulu odottaa omaa komentoaan: kuormanhallinnan muutos ei saa näyttää sille käsin-muutokselta."""
        o = self._lataus()
        if o is None:
            return
        for laji, eid, arvo in toimet:
            for ve, r in o.a.a.items():
                od = r.get("odotettu")
                if not od:
                    continue
                if laji == "virta" and eid == ve:
                    od["virta"], od["aika"], od["vahvistettu"] = arvo, time.time(), False
                elif laji == "kytkin" and eid == r["kytkin"]:
                    od["kytkin"], od["aika"], od["vahvistettu"] = arvo, time.time(), False

    async def _tee(self, toimet):
        h = self.hass
        for laji, eid, arvo in toimet:
            try:
                if laji == "virta":
                    await h.services.async_call("number", "set_value", {"entity_id": eid, "value": arvo}, blocking=True)
                elif laji == "kytkin":
                    await (suojatut.kutsu if arvo == "on" else suojatut.katkaise)(h, "switch", "turn_on" if arvo == "on" else "turn_off", {"entity_id": eid}, blocking=True)
                _LOGGER.info("kuorma %s %s %s", eid, laji, arvo)
                kotiloki_ha.komento(self.hass, "kuorma", laji, arvo, "ok", eid)
                self._sovita_aikatauluun([(laji, eid, arvo)])
            except Exception as e:  # noqa: BLE001
                _LOGGER.warning("kuorma %s %s epäonnistui: %s", eid, laji, type(e).__name__)
                kotiloki_ha.komento(self.hass, "kuorma", laji, arvo, "suojattu" if type(e).__name__ == "SuojattuVirhe" else "virhe", eid)
                for ve, r in self.k.a.items():
                    if eid == ve or eid == r["kytkin"]:
                        r["virhe"], r["odotettu"] = "komento_epaonnistui", None


__all__ = ["KUORMA_AVAIN", "KuormaHa", "KuormaVirhe"]
