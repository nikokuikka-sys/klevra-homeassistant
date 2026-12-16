"""Klevran oma hälytin kotona (1.24.0, Niko 14.12.2026). Säännöt: halytinsaannot.py. Paneeli: alarm_control_panel.py.

Anturien muutokset arvioidaan heti ja viiveet sekunnin välein, kotona (toimii nettikatkossa). Hälytys:
  · sireeni päälle (enintään asetuksen verran)
  · Home Assistantin ilmoitus ja tapahtuma `klevra_halytys`
  · ilmoitus Klevraan seuraavalla havaintokutsulla → push puhelimiin (palvelin, laji «halytin»)
Tila ja tiivistetyt koodit tallennetaan `.storage/klevra.halytin`-varastoon. Koodeja ei lähetetä minnekään.
"""
from datetime import timedelta
import time

from homeassistant.core import callback
from homeassistant.helpers.event import async_track_state_change_event, async_track_time_interval
from homeassistant.helpers.storage import Store

from .halytinsaannot import Halytin, HalytinVirhe

HALYTIN_AVAIN = "klevra_halytin"
SIREENI_DOMAINIT = ("siren", "switch", "light", "input_boolean")
TILA_SANA = {"kuorisuoja": "Kuorisuoja", "poissa": "Poissa", "kotona": "Kotona"}


class HalytinHallinta:
    def __init__(self, hass):
        self.hass = hass
        self._varasto = Store(hass, 1, "klevra.halytin")
        self.h = Halytin()
        self.entiteetti = None
        self.ilmoitukset = []          # Klevraan lähtevät (silta poimii havaintokutsuun)
        self._purut = []

    async def lataa(self):
        self.h = Halytin(await self._varasto.async_load())
        self._kuuntele()

    async def tallenna(self):
        await self._varasto.async_save(self.h.talteen())

    def lopeta(self):
        for p in self._purut:
            p()
        self._purut = []

    def _kuuntele(self):
        self.lopeta()
        anturit = [a["entity"] for a in self.h.anturit]
        if anturit:
            self._purut.append(async_track_state_change_event(self.hass, anturit, self._muuttui))
        self._purut.append(async_track_time_interval(self.hass, self._sekunti, timedelta(seconds=1)))

    def nimi(self, eid):
        t = self.hass.states.get(eid) if eid else None
        return (t.attributes.get("friendly_name") if t else None) or eid or "anturi"

    def auki(self):
        return [a["entity"] for a in self.h.anturit if (s := self.hass.states.get(a["entity"])) is not None and s.state == "on"]

    def kuvaus(self):
        k = self.h.kuvaus(time.time())
        k["auki"] = self.auki()
        k["nimet"] = {a["entity"]: self.nimi(a["entity"]) for a in self.h.anturit}
        if k.get("laukaisija"):
            k["laukaisija_nimi"] = self.nimi(k["laukaisija"])
        return k

    # ── Teot (hallintakanava ja paneeli) ─────────────────────────────────────

    async def _muutos(self, toimet):
        self._toimi(toimet)
        await self.tallenna()
        self._paivita()

    async def virita(self, tila, koodi=None, ohita=False, kuka=None):
        try:
            toimet = self.h.virita(tila, time.time(), auki=self.auki(), koodi=koodi, ohita=ohita, kuka=kuka)
        except HalytinVirhe:
            # 1.24.1: väärä koodi virittäessä kasvattaa laskuria → talteen heti, ettei uudelleenkäynnistys nollaa sitä.
            await self.tallenna()
            self._paivita()
            raise
        await self._muutos(toimet)

    async def pura(self, koodi):
        try:
            await self._muutos(self.h.pura(koodi, time.time()))
        except HalytinVirhe:
            await self.tallenna()       # väärien yritysten laskuri ja lukko talteen
            self._paivita()
            raise

    # ── 🔐 Face ID -purku (1.30.0) ───────────────────────────────────────────

    async def avain_lisaa(self, laite_id, nimi, julkinen, koodi):
        try:
            return self.h.lisaa_avain(laite_id, nimi, julkinen, koodi, time.time())
        finally:
            await self.tallenna()          # väärä koodi kasvattaa laskuria → talteen

    async def avain_poista(self, laite_id, koodi):
        try:
            self.h.poista_avain(laite_id, time.time(), koodi=koodi)
        finally:
            await self.tallenna()

    def haaste(self, laite_id):
        return self.h.haaste(laite_id, time.time())

    async def pura_faceid(self, laite_id, nonce, aika, allekirjoitus, koti):
        try:
            await self._muutos(self.h.pura_faceid(laite_id, nonce, aika, allekirjoitus, koti, time.time()))
        except HalytinVirhe:
            await self.tallenna()
            self._paivita()
            raise

    async def kayttaja(self, nimi, uusi, koodi=None, kid=None):
        try:
            kid = self.h.lisaa_kayttaja(nimi, uusi, time.time(), koodi=koodi, kid=kid)
        finally:
            await self.tallenna()
        return kid

    async def poista_kayttaja(self, kid, koodi=None):
        try:
            self.h.poista_kayttaja(kid, time.time(), koodi=koodi)
        finally:
            await self.tallenna()

    async def aseta(self, koodi=None, anturit=None, sireeni=None, asetukset=None):
        if anturit is not None:
            for a in anturit:
                if self.hass.states.get(str((a or {}).get("entity") or "")) is None:
                    raise HalytinVirhe("anturi_ei_kelpaa")
        if sireeni:
            if sireeni.split(".", 1)[0] not in SIREENI_DOMAINIT or self.hass.states.get(sireeni) is None:
                raise HalytinVirhe("sireeni_ei_kelpaa")
        try:
            self.h.aseta(time.time(), koodi=koodi, anturit=anturit, sireeni=sireeni, asetukset=asetukset)
        finally:
            await self.tallenna()
        self._kuuntele()
        self._paivita()

    # ── Tapahtumat ───────────────────────────────────────────────────────────

    @callback
    def _muuttui(self, tapahtuma):
        uusi, vanha = tapahtuma.data.get("new_state"), tapahtuma.data.get("old_state")
        if uusi is None or uusi.state != "on" or (vanha is not None and vanha.state == "on"):
            return
        toimet = self.h.anturi(uusi.entity_id, True, time.time())
        self._toimi(toimet)
        self._paivita()
        self.hass.async_create_task(self.tallenna())

    @callback
    def _sekunti(self, _nyt):
        if not self.h.vaihe:
            return
        toimet = self.h.aika(time.time())
        if toimet or not self.h.vaihe:
            self._toimi(toimet)
            self._paivita()
            self.hass.async_create_task(self.tallenna())
        elif self.entiteetti is not None:
            self.entiteetti.async_write_ha_state()

    @callback
    def _toimi(self, toimet):
        for laji, arvo in toimet or []:
            if laji == "sireeni" and self.h.sireeni:
                domain = self.h.sireeni.split(".", 1)[0]
                self.hass.async_create_task(self.hass.services.async_call(
                    domain, "turn_on" if arvo else "turn_off", {"entity_id": self.h.sireeni}, blocking=False))
            elif laji == "vuoto":
                nimi = self.nimi(arvo)
                otsikko = "💧 Vesivuoto: " + nimi
                teksti = "Vuotoanturi havaitsi kosteutta. Tarkista paikka heti."
                # laji «halytin» kulkee Klevrassa kriittisenä: tulee myös hiljaisina tunteina
                self.ilmoitukset.append({"laji": "halytin", "otsikko": otsikko, "teksti": teksti, "aika": time.time()})
                self.ilmoitukset = self.ilmoitukset[-10:]
                self.hass.bus.async_fire("klevra_vesivuoto", {"anturi": arvo, "nimi": nimi, "tila": self.h.tila})
                self.hass.async_create_task(self.hass.services.async_call(
                    "persistent_notification", "create",
                    {"title": otsikko, "message": teksti, "notification_id": "klevra_vesivuoto_" + str(arvo)}, blocking=False))
            elif laji == "ilmoitus":
                nimi = self.nimi(arvo)
                tila = TILA_SANA.get(self.h.tila, self.h.tila)
                otsikko = "🚨 Hälytys: " + nimi
                teksti = f"Klevran hälytin laukesi ({tila}). Avaa Klevra Home purkaaksesi hälytyksen."
                self.ilmoitukset.append({"laji": "halytin", "otsikko": otsikko, "teksti": teksti, "aika": time.time()})
                self.ilmoitukset = self.ilmoitukset[-10:]
                self.hass.bus.async_fire("klevra_halytys", {"anturi": arvo, "nimi": nimi, "tila": self.h.tila})
                self.hass.async_create_task(self.hass.services.async_call(
                    "persistent_notification", "create", {"title": otsikko, "message": teksti, "notification_id": "klevra_halytys"},
                    blocking=False))

    @callback
    def _paivita(self):
        if self.entiteetti is not None and self.entiteetti.hass is not None:
            self.entiteetti.async_write_ha_state()
