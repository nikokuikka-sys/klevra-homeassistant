"""Kotona/Poissa ja läsnäolo kotona (1.25.0, Niko 15.12.2026). Säännöt: kotipoissasaannot.py.

Puhelin (Klevra Home) ilmoittaa saapumisen ja lähdön hallintakanavan `lasnaolo`-toiminnolla. Jokaisesta puhelimesta
tulee `device_tracker.klevra_<id>` (home/not_home), joten HA:n omat henkilöt ja automaatiot voivat käyttää sitä.
Paikan tila on `select.klevra_kotona_poissa`. Siirtymät tehdään täällä, kotona (toimii palvelinkatkossa):
  · Poissa: valot pois · termostaatit poissaololämpöön (vanhat tavoitteet muistiin) · hälytin Poissa-tilaan
  · Kotona: muistetut tavoitteet takaisin · esilämmitys ennen paluuaikaa
Tila tallennetaan `.storage/klevra.kotipoissa`-varastoon. Tapahtuma `klevra_kotipoissa` jokaisesta tilan muutoksesta.

Oma konteksti (korjausehdotus klevra-home #361): jokainen toimierä saa oman `Context`-olion. Ensin laukaistaan
`klevra_kotipoissa_toimi` (lokikirjan kuvaus logbook.py:ssä) ja sitten palvelukutsut samalla kontekstilla, joten HA:n
lokikirja ja Klevran laitehistoria näyttävät valon sammuttajaksi «Kotona/Poissa: Poissa – valot pois» eikä
«Klevra tai integraatio».
"""
from datetime import timedelta
import re
import time

from homeassistant.core import Context, callback
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.storage import Store

from . import suojatut
from .kotipoissasaannot import KotiPoissa, KotiPoissaVirhe

KOTIPOISSA_AVAIN = "klevra_kotipoissa"
TILA_SANA = {"kotona": "Kotona", "poissa": "Poissa"}
TOIMI_TAPAHTUMA = "klevra_kotipoissa_toimi"
VALINTA_ID = "select.klevra_kotona_poissa"
TOIMI_SANA = {"valot_pois": "valot pois", "lampo_alas": "lämpö alas", "lampo_palauta": "lämpö takaisin",
              "halytin_poissa": "hälytin Poissa"}


def toimien_viesti(tila, toimet):
    """«Poissa – valot pois, lämpö alas» (lokikirjan rivi ja laitehistorian selite)."""
    sanat = [TOIMI_SANA.get(laji, laji) for laji, _ in toimet or []]
    return TILA_SANA.get(tila, tila) + (" – " + ", ".join(sanat) if sanat else "")


PALAUTUS_ENINTAAN_S = 24 * 3600


def seuraaja_id(laite_id):
    """device_tracker.klevra_<laite_id:n 8 ensimmäistä merkkiä, pienet kirjaimet> (vain a–z, 0–9)."""
    return "klevra_" + re.sub(r"[^a-z0-9]", "", str(laite_id).lower())[:8]


class KotiPoissaHallinta:
    def __init__(self, hass):
        self.hass = hass
        self._varasto = Store(hass, 1, "klevra.kotipoissa")
        self.k = KotiPoissa()
        self.valinta = None             # select-entiteetti
        self.seuraajat = {}             # laite_id → device_tracker-entiteetti
        self.lisaa_seuraajat = None     # device_tracker-alustan async_add_entities
        self._purut = []

    async def lataa(self):
        self.k = KotiPoissa(await self._varasto.async_load())
        self._purut.append(async_track_time_interval(self.hass, self._tick, timedelta(seconds=30)))

    async def tallenna(self):
        await self._varasto.async_save(self.k.talteen())

    def lopeta(self):
        for p in self._purut:
            p()
        self._purut = []

    def kuvaus(self):
        return self.k.kuvaus(time.time())

    # ── Pyynnöt ──────────────────────────────────────────────────────────────

    async def kasin(self, tila, paluu_aika=None):
        await self._tee(self.k.kasin(tila, paluu_aika, time.time()))
        return self.kuvaus()

    async def aseta(self, asetukset):
        self.k.aseta(asetukset)
        await self.tallenna()
        return self.kuvaus()

    async def lasnaolo(self, laite_id, nimi, tila):
        toimet, uusi = self.k.jasen(laite_id, nimi, tila, time.time())
        self._seuraaja(laite_id, uusi)
        await self._tee(toimet)
        return self.kuvaus()

    # ── Sisäiset ─────────────────────────────────────────────────────────────

    def _seuraaja(self, laite_id, uusi):
        e = self.seuraajat.get(laite_id)
        if e is None and self.lisaa_seuraajat is not None:
            from .device_tracker import KlevraLasnaolo

            e = KlevraLasnaolo(self, laite_id)
            self.seuraajat[laite_id] = e
            self.lisaa_seuraajat([e])
        elif e is not None and e.hass is not None:
            e.async_write_ha_state()

    async def _tee(self, toimet):
        oli = self.k.tila
        tekstit, ok = [], True
        konteksti = Context()
        if toimet:
            self.hass.bus.async_fire(TOIMI_TAPAHTUMA, {"tila": self.k.tila, "viesti": toimien_viesti(self.k.tila, toimet),
                                                       "entity_id": VALINTA_ID}, context=konteksti)
        for laji, arvo in toimet or []:
            try:
                teksti, onnistui = await self._toimi(laji, arvo, konteksti)
            except Exception as e:  # noqa: BLE001  yksi epäonnistunut toimi ei estä muita
                teksti, onnistui = f"{laji}: {type(e).__name__}", False
            tekstit.append(teksti)
            ok = ok and onnistui
        if toimet:
            self.k.kirjaa(time.time(), TILA_SANA.get(self.k.tila, self.k.tila) + ": " + ", ".join(tekstit), "ok" if ok else "osittain")
        await self.tallenna()
        if self.k.tila != oli:
            self.hass.bus.async_fire(KOTIPOISSA_AVAIN, {"tila": self.k.tila, "lahde": self.k.lahde})
        self._paivita()

    async def _toimi(self, laji, arvo, konteksti=None):
        h = self.hass
        a = self.k.asetukset
        if laji == "valot_pois":
            kohteet = a["valot"] or [s.entity_id for s in h.states.async_all("light")]
            for domain in ("light", "switch"):
                osa = [e for e in kohteet if e.startswith(domain + ".")]
                if osa:
                    try:
                        await suojatut.kutsu(h, domain, "turn_off", {"entity_id": osa}, blocking=False, context=konteksti)
                    except suojatut.SuojattuVirhe:      # 🧊 HALLINTA 127: vain suojattuja laitteita, muut valot jatkuvat
                        pass
            return f"valot pois ({len(kohteet)})", True
        if laji in ("lampo_alas", "lampo_palauta") and self._paikka_omistaa_lammon():
            return "lämpö: paikka suljettu, suljettu paikka omistaa lämmön", True
        if laji == "lampo_alas":
            for eid in a["termostaatit"]:
                s = h.states.get(eid)
                if s is None:
                    continue
                self.k.muista(eid, s.attributes.get("temperature"))
                await h.services.async_call("climate", "set_temperature", {"entity_id": eid, "temperature": arvo}, blocking=False, context=konteksti)
            return f"lämpö {arvo:g} °C", True
        if laji == "lampo_palauta":
            n = await self._palauta_lammot(konteksti)
            odottaa = len(self.k.muistetut)
            return f"lämpö palautettu ({n})" + (f", {odottaa} odottaa termostaattia" if odottaa else ""), True
        if laji == "halytin_poissa":
            from .halytinsaannot import HalytinVirhe

            halytin = h.data.get("klevra_halytin")
            if halytin is None:
                return "hälytin ei käytössä", False
            if halytin.h.tila == "poissa":
                return "hälytin jo Poissa", True
            try:
                await halytin.virita("poissa", kuka="Poissa-tila")
            except HalytinVirhe as e:
                return f"hälytin: {e}", False
            return "hälytin Poissa", True
        return laji, True

    async def _palauta_lammot(self, konteksti=None):
        """🔴 Muistettu lämpö unohdetaan vasta, kun komento on lähetetty (Niko 25.12.2026: HA:n käynnistyessä termostaatti ei ole vielä
        ladattu, jolloin palautus katosi ja lämpö jäi alas). Puuttuva termostaatti yritetään uudelleen seuraavalla tikillä."""
        n = 0
        for eid, t in list(self.k.muistetut.items()):
            s = self.hass.states.get(eid)
            if s is None or s.state in ("unavailable", "unknown"):
                continue
            await self.hass.services.async_call("climate", "set_temperature", {"entity_id": eid, "temperature": t}, blocking=False, context=konteksti)
            self.k.muistetut.pop(eid, None)
            n += 1
        return n

    async def _yrita_palautus(self, nyt):
        """Kesken jäänyt palautus. Vuorokauden päästä kotiinpaluusta luovutaan: silloin komento kumoaisi asukkaan omat säädöt."""
        if not self.k.esilammitetty and nyt - float(self.k.muutettu or nyt) > PALAUTUS_ENINTAAN_S:
            self.k.unohda()
        elif self._paikka_omistaa_lammon() or not await self._palauta_lammot():
            return
        await self.tallenna()

    def _paikka_omistaa_lammon(self):
        """Suljettu paikka omistaa lämmön (paikkatila.py): Kotona/Poissa ei muuta eikä muista termostaatteja."""
        p = self.hass.data.get("klevra_paikka_tila")
        return p is not None and p.lampo_varattu()

    @callback
    def _tick(self, _nyt):
        nyt = time.time()
        toimet = self.k.aika(nyt)
        if not toimet and self.k.muistetut and (self.k.tila == "kotona" or self.k.esilammitetty):
            self.hass.async_create_task(self._yrita_palautus(nyt))
        if toimet or (self.valinta is not None and self.valinta.current_option != TILA_SANA[self.k.tila]):
            self.hass.async_create_task(self._tee(toimet))

    @callback
    def _paivita(self):
        if self.valinta is not None and self.valinta.hass is not None:
            self.valinta.async_write_ha_state()
        for e in self.seuraajat.values():
            if e.hass is not None:
                e.async_write_ha_state()


__all__ = ["KOTIPOISSA_AVAIN", "TOIMI_TAPAHTUMA", "VALINTA_ID", "toimien_viesti", "KotiPoissaHallinta", "KotiPoissaVirhe", "seuraaja_id"]
