"""Skenejen (tilanteiden) paikallinen ajastus, Home Assistant -kerros (HALLINTA_VERSIO 118). Säännöt: skeneajastus.py.

Tila `.storage/klevra.skene_ajastus`-varastoon: joukko, kuittaukset ja viimeksi tarkistettu hetki säilyvät uudelleenkäynnistyksen yli.
Kierros 20 s välein. Lokiin vain tilanteen tunnus, hetki ja tulos (ei laitteita, ei sijaintia).

🔴 Komento ei ole vielä tulos (Niko 30.12.2026: «valot eivät ole menneet tilanteen takia päälle»). Home Assistant kuittaa käskyn myös valolle, joka on
   «unavailable», eikä mitään tapahdu. Siksi ajon jälkeen katsotaan, vaihtoiko laite tilaansa:
   · vaiti jäänyt laite saa saman käskyn kerran uudelleen; jos se ei vieläkään vastaa, ajon syyksi tulee `laite_ei_vastaa`
   · poissa ollut laite saa käskyn kerran, kun se palaa (enintään POISSA_S), ellei tilanteelle ole alkanut uutta ajoa
   · laite, jonka tila vaihtui ajon alettua, on vastannut: asukkaan tai liikeohjauksen sammuttamaa valoa ei sytytetä uudelleen.
🔎 Kun voimassa olevan tilanteen laite ei ole enää tilanteen tilassa, syy otetaan talteen muutoksen hetkellä (`poikkeamat`): liiketunnistimen automaatio,
   muu automaatio tai käyttäjä. Muuta ei arvata. Tieto on muistissa, ei levyllä: uudelleenkäynnistyksen jälkeen poikkeama näkyy ilman syytä.
"""
import asyncio
from datetime import timedelta
import logging
import time

from homeassistant.core import callback
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from . import suojatut
from .skeneajastus import SkeneAjastus, SkeneVirhe, sijainti_ok, suunnittele, tulos

_LOGGER = logging.getLogger(__name__)
SKENE_AVAIN = "klevra_skene_ajastus"
VASTAUS_S = 5.0                  # näin kauan laitteen odotetaan kertovan uuden tilansa
POISSA_S, POISSA_VALI_S = 180.0, 2.0
SULJETTU = ("unavailable", "unknown")
TARKISTETTAVAT = ("light", "switch", "fan", "input_boolean")
LIIKELUOKAT = ("motion", "occupancy", "presence", "moving")
VOIMASSA_S = 24 * 3600           # tilanne ilman lopetusta on «voimassa» enintään vuorokauden
POIKKEAMIA = 10


async def _nuku(s):
    """Odotus (testit korvaavat tämän: pysäytetyllä kellolla uni ei pääty)."""
    await asyncio.sleep(s)


def tavoite(dom, palv, data):
    """(entity_id, «on» | «off») käskylle, jonka tulos näkyy laitteen tilasta. Muille None: tulosta ei voi tarkistaa."""
    eid = data.get("entity_id")
    if dom not in TARKISTETTAVAT or palv not in ("turn_on", "turn_off") or not isinstance(eid, str):
        return None
    return eid, "on" if palv == "turn_on" else "off"


class SkeneHa:
    def __init__(self, hass):
        self.hass = hass
        self._varasto = Store(hass, 1, "klevra.skene_ajastus")
        self.a = SkeneAjastus()
        self._purut = []
        self._ajossa = False
        self._vuoro = {}             # tilanteen id → viimeisin ajo: vanhan ajon myöhästynyt käsky ei kumoa uutta
        self._taustat = set()
        self._seuratut = {}          # laite → tilanteen tila, voimassa olevista tilanteista (`_paivita_seuratut`)
        self._syyt = {}              # laite → {tila, syy, automaatio, aika}: mikä vei laitteen pois tilanteen tilasta
        self.kuuntelijat = []        # sensor.py: joukko tai ajo muuttui
        from .tilanneautomaatio_ha import TilanneAutomaatiot

        self.automaatiot = TilanneAutomaatiot(hass, self)       # 🎬 HALLINTA 125

    async def lataa(self):
        self.a = SkeneAjastus(await self._varasto.async_load())
        self._purut.append(async_track_time_interval(self.hass, self._tick, timedelta(seconds=20)))
        self._purut.append(self.hass.bus.async_listen("state_changed", self._tila_muuttui))
        from .const import DOMAIN

        async def _palvelu(kutsu):
            await self.automaatiot.aja(kutsu.data.get("tilanne"), kutsu.data.get("hetki"), kutsu.data.get("laukaisin"))

        self.hass.services.async_register(DOMAIN, "aja_tilanne", _palvelu)
        await self.automaatiot.aloita()          # ennen omaa kierrosta: katkon alku luetaan talletetusta hetkestä
        self._paivita_seuratut()
        await self._aja()

    async def tallenna(self):
        await self._varasto.async_save(self.a.talteen())

    def _kerro(self):
        """Näyttö ei saa estää ajoa eikä kuittausta: kuuntelijan virhe jää tähän."""
        for k in list(self.kuuntelijat):
            try:
                k()
            except Exception:  # noqa: BLE001
                _LOGGER.exception("skene-ajastus: anturin päivitys epäonnistui")

    def lopeta(self):
        for p in self._purut:
            p()
        self._purut = []
        for x in list(self._taustat):
            x.cancel()
        self._taustat.clear()
        self.automaatiot.lopeta()

    def sijainti(self):
        c = self.hass.config
        return sijainti_ok(getattr(c, "latitude", None), getattr(c, "longitude", None))

    def aurinko(self, laji, paiva):
        """HA:n astral-laskenta (sama kuin sun.sun); None = ei nouse/laske sinä päivänä."""
        from homeassistant.helpers.sun import get_astral_event_date

        try:
            return get_astral_event_date(self.hass, laji, paiva)
        except Exception:  # noqa: BLE001
            return None

    # ── Pyynnöt (hallinta.py) ──────────────────────────────────────────

    async def aseta(self, tiedot):
        t = tiedot or {}
        tila = self.a.aseta(t.get("versio"), t.get("tilanteet"), time.time())
        await self.tallenna()
        _LOGGER.info("skene-ajastus versio %s, %s tilannetta", self.a.versio, len(self.a.tilanteet))
        self._kerro()
        return {**tila, "sijainti_asetettu": self.sijainti()}

    async def poista(self, tiedot):
        tila = self.a.poista((tiedot or {}).get("versio"))
        await self.tallenna()
        self._kerro()
        return {**tila, "sijainti_asetettu": self.sijainti()}

    def ajastetut(self):
        """Kaikki kodin ajastetut tilanteet näytölle: automaatiot ja vielä omassa ajastimessa olevat."""
        omat = {str(t["id"]) for t in self.a.tilanteet}
        return [*self.a.tilanteet, *(t for i, t in self.automaatiot.aikataulut.items() if i not in omat)]

    def kuvaus(self):
        return self.a.tila(self.sijainti())

    # ── Voimassa olevan tilanteen poikkeamat ───────────────────────────

    def voimassa(self, tunnus, nyt=None):
        """Tilanteen laitteiden tavoitetilat {laite: «on» | «off»}, jos sen alku on ajettu eikä loppua ole sen jälkeen. Muuten {}."""
        from datetime import datetime

        s, ajot = self.a.sisallot.get(str(tunnus)), self.a.ajot(tunnus)
        alku, loppu = ajot.get("alku"), ajot.get("loppu")
        if not s or not alku or alku.get("tulos") != "ajettu":
            return {}
        try:
            a_, l_ = datetime.fromisoformat(alku["aika"]), datetime.fromisoformat(loppu["aika"]) if loppu else None
        except (TypeError, ValueError):
            return {}
        if (l_ is not None and l_ >= a_) or ((nyt or dt_util.now()) - a_).total_seconds() > VOIMASSA_S:
            return {}
        ulos = {}
        for k in suunnittele(s["toiminnot"], set(s.get("ohita") or ()))[0]:
            t = tavoite(*k)
            if t is not None:
                ulos[t[0]] = t[1]
        return ulos

    def _paivita_seuratut(self):
        uudet = {}
        for i in self.a.sisallot:
            uudet.update(self.voimassa(i))
        self._seuratut = uudet
        self._syyt = {e: x for e, x in self._syyt.items() if e in uudet}

    def _syy(self, tila):
        """(syy, automaation nimi): «liike», «automaatio», «kayttaja» tai None. Automaatio tunnistetaan siitä, että laite ja automaatio saivat saman kontekstin."""
        c = tila.context
        for a in self.hass.states.async_all("automation"):
            if a.context.id in (c.id, c.parent_id):
                try:
                    from homeassistant.components.automation import entities_in_automation

                    viitatut = entities_in_automation(self.hass, a.entity_id)
                except Exception:  # noqa: BLE001
                    viitatut = []
                liike = any(e.startswith("binary_sensor.") and getattr(self.hass.states.get(e), "attributes", {}).get("device_class") in LIIKELUOKAT for e in viitatut)
                return ("liike" if liike else "automaatio"), str(a.name or "")[:80]
        return ("kayttaja" if c.user_id else None), None

    @callback
    def _tila_muuttui(self, ev):
        e = ev.data.get("entity_id")
        if e not in self._seuratut:
            return
        uusi = ev.data.get("new_state")
        if uusi is None or uusi.state in SULJETTU:
            return
        if uusi.state == self._seuratut[e]:
            muuttui = self._syyt.pop(e, None) is not None
        else:
            syy, nimi = self._syy(uusi)
            self._syyt[e] = {"tila": uusi.state, "syy": syy, "automaatio": nimi, "aika": dt_util.now().isoformat(timespec="seconds")}
            muuttui = True
        if muuttui:
            self.automaatiot.kerro_heti()

    def poikkeamat(self, tunnus):
        """Voimassa olevan tilanteen laitteet, jotka eivät ole tilanteen tilassa: [{entity_id, tila, syy, automaatio, aika}]. Poissa oleva laite ei ole poikkeama."""
        ulos = []
        for e, tila in self.voimassa(tunnus).items():
            s = self.hass.states.get(e)
            if s is None or s.state in SULJETTU or s.state == tila:
                continue
            x = self._syyt.get(e)
            x = x if x and x["tila"] == s.state else {"syy": None, "automaatio": None, "aika": None}
            ulos.append({"entity_id": e, "tila": s.state, "syy": x["syy"], "automaatio": x["automaatio"], "aika": x["aika"]})
        return ulos[:POIKKEAMIA]

    # ── Ajo ────────────────────────────────────────────────────────────

    async def _tick(self, _nyt=None):
        await self._aja()

    async def _aja(self):
        if self._ajossa:
            return
        self._ajossa = True
        try:
            nyt = dt_util.now()
            erat = self.a.erat(nyt, self.aurinko, self.sijainti())
            self.a.viimeksi = nyt.timestamp()
            await self._ajaa(erat)
            await self.tallenna()
        except Exception:  # noqa: BLE001
            _LOGGER.exception("skene-ajastus: kierros epäonnistui")
        finally:
            self._ajossa = False
        self._kerro()

    async def _ajaa(self, erat):
        self.a.alkoi(erat)
        for e in erat:
            await self._ajaa_era(e)
        if erat:
            self._paivita_seuratut()

    async def _musiikki(self, e):
        """Tilanteen musiikki alkaa tilanteen alussa, ja sen oma soitto pysähtyy lopussa. False = ei onnistunut; valot eivät riipu siitä."""
        o = self.hass.data.get("klevra_musiikkiajastus")
        try:
            if o is None:
                return False
            if e["hetki"] == "alku":
                await o.tilanne_aja(e["id"], e["musiikki"])
            elif e["musiikki"]["teko"] == "soita":
                await o.tilanne_pysayta(e["id"])
            return True
        except Exception as x:  # noqa: BLE001
            _LOGGER.info("skene-ajastus: musiikki ei onnistunut (%s)", type(x).__name__)
            return False

    def _poissa(self, eid):
        s = self.hass.states.get(eid)
        return s is not None and s.state in SULJETTU

    async def _vaiti(self, tav, alku, idt):
        """Laitteet, jotka eivät ole pyydetyssä tilassa eivätkä ole vaihtaneet tilaansa ajon alettua. Laite ilman tilaa jää pois: siitä ei tiedetä mitään."""
        def vaiti(x):
            s = self.hass.states.get(x)
            return s is not None and s.state != tav[x][0] and (s.state in SULJETTU or s.last_changed < alku)

        jaljella = {x for x in idt if vaiti(x)}
        for _ in range(int(VASTAUS_S / 0.1)):
            if not jaljella:
                break
            await _nuku(0.1)
            jaljella = {x for x in jaljella if vaiti(x)}
        return jaljella

    async def _varmista(self, tav, alku):
        """Vaiti jäänyt laite saa käskyn kerran uudelleen. Palauttaa ne, jotka eivät vastanneet sittenkään."""
        vaiti = await self._vaiti(tav, alku, tav)
        uudet = [x for x in vaiti if not self._poissa(x)]          # poissa olevalle käsky ei tee mitään: `_kun_palaa`
        for x in uudet:
            try:
                await suojatut.kutsu(self.hass, *tav[x][1], blocking=True)
            except Exception:  # noqa: BLE001
                pass
        if uudet:
            _LOGGER.info("skene-ajastus: %d laitetta ei vastannut, käsky annettiin uudelleen", len(uudet))
            vaiti = (vaiti - set(uudet)) | await self._vaiti(tav, alku, uudet)
        return vaiti

    async def _kun_palaa(self, tunnus, vuoro, poissa):
        """Poissa ollut laite (esim. Home Assistant käynnistyi juuri) saa käskyn kerran, kun se palaa. 🔴 Ei, jos tilanteelle on alkanut uusi ajo."""
        for _ in range(int(POISSA_S / POISSA_VALI_S)):
            await _nuku(POISSA_VALI_S)
            if self._vuoro.get(tunnus) is not vuoro or not poissa:
                return
            for x in [x for x in poissa if not self._poissa(x)]:
                tila, kutsu = poissa.pop(x)
                s = self.hass.states.get(x)
                if s is None or s.state == tila:
                    continue
                try:
                    await suojatut.kutsu(self.hass, *kutsu, blocking=True)
                    _LOGGER.info("skene-ajastus %s: palannut laite sai käskyn", tunnus)
                except Exception:  # noqa: BLE001
                    pass

    async def _ajaa_era(self, e):
        kutsut, ohitetut = suunnittele(e["toiminnot"], set(e["ohita"]))
        ok = virhe = 0
        aani = self.hass.async_create_task(self._musiikki(e)) if e.get("musiikki") else None
        vuoro = self._vuoro[str(e["id"])] = object()
        alku, tav = dt_util.utcnow(), {}
        for dom, palv, data in kutsut:
            t = tavoite(dom, palv, data)
            if t is not None:
                tav.pop(t[0], None)                  # viimeinen käsky ratkaisee
            try:
                await suojatut.kutsu(self.hass, dom, palv, data, blocking=True)
                ok += 1
                if t is not None:
                    tav[t[0]] = (t[1], (dom, palv, data))
            except suojatut.SuojattuVirhe as x:      # 🧊 HALLINTA 127: ohitus, ei vika
                ohitetut += [(eid, suojatut.SYY) for eid in x.estetyt]
            except Exception:  # noqa: BLE001
                virhe += 1
        vaiti = await self._varmista(tav, alku)
        ok, virhe = ok - len(vaiti), virhe + len(vaiti)
        poissa = {x: tav[x] for x in vaiti if self._poissa(x)}
        if poissa and self._purut:
            tausta = self.hass.async_create_background_task(self._kun_palaa(str(e["id"]), vuoro, poissa), "klevra_tilanne_palaava")
            self._taustat.add(tausta)
            tausta.add_done_callback(self._taustat.discard)
        if aani is not None:
            soi = await aani
            ok, virhe = ok + soi, virhe + (not soi)
        t, syy = tulos(ok, ohitetut, virhe, e["myohassa_s"])
        self.a.kirjaa(e, t, syy, ok, len(ohitetut) + virhe)
        _LOGGER.info("skene-ajastus %s %s %s: %s", e["id"], e["hetki"], e["paiva"], t)
