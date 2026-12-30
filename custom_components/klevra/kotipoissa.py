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
import logging
import re
import time

from homeassistant.core import Context, callback
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.storage import Store

from . import suojatut
from .poissalaitteet_ha import PoissaLaitteet
from . import poissalaitteet
from .kotipoissasaannot import KotiPoissa, KotiPoissaVirhe, iso, tarkista_asetukset

_LOGGER = logging.getLogger(__name__)
KOTIPOISSA_AVAIN = "klevra_kotipoissa"
TILA_SANA = {"kotona": "Kotona", "poissa": "Poissa"}
TOIMI_TAPAHTUMA = "klevra_kotipoissa_toimi"
VALINTA_ID = "select.klevra_kotona_poissa"
TOIMI_SANA = {"valot_pois": "valot pois", "lampo_alas": "lämpö alas", "lampo_palauta": "lämpö takaisin",
              "halytin_poissa": "hälytin Poissa", "laitteet_lahto": "valot", "laitteet_tulo": "valot päälle"}


def toimien_viesti(tila, toimet):
    """«Poissa – valot pois, lämpö alas» (lokikirjan rivi ja laitehistorian selite)."""
    sanat = [TOIMI_SANA.get(laji, laji) for laji, _ in toimet or []]
    return TILA_SANA.get(tila, tila) + (" – " + ", ".join(sanat) if sanat else "")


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
        self.laitteet = PoissaLaitteet(hass, lambda: self.k, self.tallenna)
        self._tila_ennen = self.k.tila

    async def lataa(self):
        self.k = KotiPoissa(await self._varasto.async_load())
        self._tila_ennen = self.k.tila
        self._purut.append(async_track_time_interval(self.hass, self._tick, timedelta(seconds=30)))

    async def tallenna(self):
        await self._varasto.async_save(self.k.talteen())

    def lopeta(self):
        self.laitteet.lopeta()
        for p in self._purut:
            p()
        self._purut = []

    def kuvaus(self):
        return {**self.k.kuvaus(time.time()), **self.laitteet.kuvaus(iso)}

    # ── Pyynnöt ──────────────────────────────────────────────────────────────

    async def kasin(self, tila, paluu_aika=None):
        await self._tee(self.k.kasin(tila, paluu_aika, time.time()))
        return self.kuvaus()

    async def aseta(self, asetukset):
        if isinstance(asetukset, dict) and ({"valot"} | set(poissalaitteet.UUDET)) & set(asetukset):
            self.laitteet.tarkista(tarkista_asetukset(asetukset, self.k.asetukset), self.k.asetukset)
        self.k.aseta(asetukset)
        await self.tallenna()
        return self.kuvaus()

    async def kokeile(self, suunta):
        await self.laitteet.kokeile(suunta)
        return self.kuvaus()

    async def kokeile_lopeta(self):
        await self.laitteet.palauta("keskeytetty")
        return self.kuvaus()

    async def lasnaolo(self, laite_id, nimi, tila, aika=None):
        oli_joku, oli_poissa = not self._tyhja(), self.k.tila == "poissa"
        toimet, uusi = self.k.jasen(laite_id, nimi, tila, time.time(), aika)
        self._seuraaja(laite_id, uusi)
        saapuminen = self.k.saapuminen
        await self._tee(toimet)
        if oli_poissa and oli_joku and self._tyhja() and self.k.tila == "poissa":      # Poissa valittiin ovella, ja viimeinen puhelin lähti vasta nyt
            self._musiikki(lambda m: m.lahdettiin())
        self._musiikki(lambda m: (m.saapui(saapuminen) if (self.k.jasenet.get(laite_id) or {}).get("tila") == "kotona" else None) if saapuminen else m.tulo_peru() if tila == "poissa" and self._tyhja() else None)
        return self.kuvaus()

    async def poista(self, laite_id):
        """Omistaja poistaa vanhan puhelimen: jäsen ja sen `device_tracker` pois, ei toimia."""
        from homeassistant.helpers import entity_registry as er

        from .const import DOMAIN

        self.k.poista_jasen(laite_id)
        await self.tallenna()
        e = self.seuraajat.pop(laite_id, None)
        rekisteri = er.async_get(self.hass)
        eid = rekisteri.async_get_entity_id("device_tracker", DOMAIN, "klevra_lasnaolo_" + laite_id)
        if eid:
            rekisteri.async_remove(eid)          # poistaa myös käynnissä olevan entiteetin
        elif e is not None and e.hass is not None:
            await e.async_remove()
        self._paivita()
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
        if self.k.tila != self._tila_ennen:
            self._tila_ennen = self.k.tila
            if self.k.tila == "poissa" and self._tyhja():
                self._musiikki(lambda m: m.lahdettiin())
            await self.laitteet.vaihtui(self.k.tila, any(laji.startswith("laitteet_") for laji, _ in toimet or []))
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

    def _tyhja(self):
        return not any(j.get("tila") == "kotona" for j in self.k.jasenet.values())

    def _musiikki(self, teko):
        """🎵 Musiikki kotiin tullessa ja lähtiessä (musiikkiajastus_ha.py). Sen virhe ei saa estää Kotona/Poissa-toimia."""
        m = self.hass.data.get("klevra_musiikkiajastus")
        try:
            if m is not None:
                teko(m)
        except Exception as e:  # noqa: BLE001
            _LOGGER.warning("Klevra: musiikki kotiin tullessa ei onnistunut (%s)", type(e).__name__)

    async def _toimi(self, laji, arvo, konteksti=None):
        h = self.hass
        a = self.k.asetukset
        if laji in ("laitteet_lahto", "laitteet_tulo"):
            return await self.laitteet.siirtyma(laji.split("_")[1], konteksti)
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
                    # Laitetta ei ole juuri nyt (integraatio käynnistyy): pito alkaa silti, ja aikataulun vahti laskee lämmön, kun laite palaa.
                    await self._lammitys(lambda lam: lam.pida(eid, "poissa", arvo))
                    continue
                self.k.muista(eid, s.attributes.get("temperature"))
                # 🔴 Pörssiaikataulu ei saa kumota laskua (lammitysaikataulu.py «Pito»): se tulkitsi laskun käsin-muutokseksi ja nosti lämmön 2 h:n päästä.
                lampo = await self._lammitys(lambda lam: lam.pida(eid, "poissa", arvo)) or arvo
                await h.services.async_call("climate", "set_temperature", {"entity_id": eid, "temperature": lampo}, blocking=False, context=konteksti)
            return f"lämpö {arvo:g} °C", True
        if laji == "lampo_palauta":
            muistetut = self.k.unohda()
            for eid, t in muistetut.items():
                # Voimassa oleva aikataulu ajaa oman jaksonsa: tästä ei lähde toista komentoa, joka näyttäisi sille käsin-muutokselta.
                if await self._lammitys(lambda lam: lam.vapauta(eid, t)):
                    continue
                if h.states.get(eid) is not None:
                    await h.services.async_call("climate", "set_temperature", {"entity_id": eid, "temperature": t}, blocking=False, context=konteksti)
            return f"lämpö palautettu ({len(muistetut)})", True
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

    async def _lammitys(self, teko):
        """Lämmityksen aikataulun pito (lammitysaikataulu_ha.py). Sen virhe ei saa estää lämmön laskua eikä palautusta: None = kuten ilman aikataulua."""
        lam = self.hass.data.get("klevra_lammitys")
        try:
            return await teko(lam) if lam is not None else None
        except Exception as e:  # noqa: BLE001
            _LOGGER.warning("Klevra: lämmityksen aikataulun pito ei onnistunut (%s)", type(e).__name__)
            return None

    def _paikka_omistaa_lammon(self):
        """Suljettu paikka omistaa lämmön (paikkatila.py): Kotona/Poissa ei muuta eikä muista termostaatteja."""
        p = self.hass.data.get("klevra_paikka_tila")
        return p is not None and p.lampo_varattu()

    @callback
    def _tick(self, _nyt):
        toimet = self.k.aika(time.time())
        if toimet or (self.valinta is not None and self.valinta.current_option != TILA_SANA[self.k.tila]):
            self.hass.async_create_task(self._tee(toimet))
        else:
            self.hass.async_create_task(self.laitteet.tick(time.time()))

    @callback
    def _paivita(self):
        if self.valinta is not None and self.valinta.hass is not None:
            self.valinta.async_write_ha_state()
        for e in self.seuraajat.values():
            if e.hass is not None:
                e.async_write_ha_state()


__all__ = ["KOTIPOISSA_AVAIN", "TOIMI_TAPAHTUMA", "VALINTA_ID", "toimien_viesti", "KotiPoissaHallinta", "KotiPoissaVirhe", "seuraaja_id"]
