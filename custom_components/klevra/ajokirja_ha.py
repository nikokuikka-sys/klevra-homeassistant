"""🚗📒 Ajokirja, Home Assistant -kerros (HALLINTA 144, varattu). Säännöt ja tietueet: ajokirja.py.

🔴 TIETO ON KOTONA. Lukemat lisätään rivi kerrallaan tiedostoon `<config>/klevra_ajokirja/<auto>/<vuosi>-<kk>.jsonl` ja kirjan merkinnät
   tiedostoon `<config>/klevra_ajokirja/<auto>/kirja.jsonl` (mukana HA:n varmuuskopiossa). Mitään ei lähetetä itse minnekään: sovellus kysyy.
🔴 VAIN LUKU LAITTEISTA: kuunnellaan matkamittarin anturin ja sijaintiseuraimen TILAA. Ei palvelukutsuja, ei komentoja autolle, ei auton herätystä.
   Seuraimesta luetaan vain tila (alueen nimi). Attribuutteja (koordinaatit, nopeus, suunta) ei lueta eikä tallenneta.
🔴 EI PIILOKERUUTA: keruu on auton asetus, jonka sovellus näyttää («Kilometrit tallentuvat kotiisi»). `keruu: false` lopettaa kirjaamisen heti,
   ja `ajokirja_poista` poistaa kertyneet.
Lokiin vain auton tunnus ja rivimäärä. Ei lukemia, ei paikkoja, ei tarkoituksia.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import time
from datetime import timedelta

from homeassistant.helpers.event import async_track_state_change_event, async_track_time_interval
from homeassistant.helpers.storage import Store

from . import ajokirja as K

_LOGGER = logging.getLogger(__name__)
KIRJA_AVAIN = "klevra_ajokirja"
KOTI_PAIKKA = "home"   # Home Assistantin kotialueen tila sijaintiseuraimessa
KANSIO = "klevra_ajokirja"
TUNNUS_RE = re.compile(r"^[a-z0-9_]{1,40}$")
MITTARI_RE = re.compile(r"^sensor\.[a-z0-9_]{1,200}$")
SEURAIN_RE = re.compile(r"^device_tracker\.[a-z0-9_]{1,200}$")
KK_RE = re.compile(r"^\d{4}-\d{2}$")
AJO_RE = re.compile(r"^a\d{1,9}$")
AUTOJA_MAX = 6
ANTAJA_RE = re.compile(r"^[0-9a-f]{16,64}$")
KIELTOJA_MAX = 20
SIIVOUS_S = 86400


class KirjaVirhe(Exception):
    """Pyyntö ei kelpaa; viesti = syykoodi."""


def havaitut(ajot):
    """Kuun vastauksen ajot päivärahan laskentaan: lähtö ja määränpää ovat auton havaitsemat paikat (hl, hm), eivät käyttäjän merkinnän tekstit."""
    return [{**a, "lahto": a.get("hl"), "maaranpaa": a.get("hm")} for a in ajot]


class AjoKirja:
    def __init__(self, hass):
        self.hass = hass
        self._varasto = Store(hass, 1, "klevra.ajokirja")
        self.autot = {}     # tunnus → {mittari, sijainti, nimi, keruu, paikat}
        self.viime = {}     # tunnus → {t, km, p, n}
        self.tauolla = {}   # tunnus → {km, t, mittari}: viimeinen lukema ennen kuin keruu kytkettiin pois; vain lukemien ero kirjataan, kun keruu palaa
        self._purut = []
        self._kuuntelu = None
        self._siivottu = 0
        self.kiellot = {}   # tunnus → [jäsenen tiiviste]; erillään autoista, jotta omistajan asetus tai auton poisto luettelosta ei kumoa jäsenen kieltoa
        self._lukot = {}    # tunnus → asyncio.Lock: auton tiedostoja lukee ja kirjoittaa yksi toiminto kerrallaan

    # ── käynnistys ja tila ──
    async def lataa(self):
        d = await self._varasto.async_load() or {}
        self.autot = d.get("autot") or {}
        self.viime = d.get("viime") or {}
        self.tauolla = d.get("tauolla") or {}
        self.kiellot = {k: list(v) for k, v in (d.get("kiellot") or {}).items() if v}
        for tunnus, a in self.autot.items():   # vanha muoto: kielto auton tiedoissa
            vanha = a.pop("kielto", None)
            if vanha and tunnus not in self.kiellot:
                self.kiellot[tunnus] = list(vanha)
        self._kuuntele()
        self._purut.append(async_track_time_interval(self.hass, self._tick, timedelta(minutes=5)))

    def pura(self):
        for p in self._purut:
            p()
        self._purut = []
        if self._kuuntelu:
            self._kuuntelu()
            self._kuuntelu = None

    async def _tallenna(self):
        await self._varasto.async_save({"autot": self.autot, "viime": self.viime, "kiellot": self.kiellot, "tauolla": self.tauolla})

    def _lukko(self, auto):
        return self._lukot.setdefault(str(auto), asyncio.Lock())

    def _kuuntele(self):
        if self._kuuntelu:
            self._kuuntelu()
            self._kuuntelu = None
        idt = sorted({e for a in self.autot.values() if a.get("keruu") for e in (a["mittari"], a.get("sijainti")) if e})
        if idt:
            self._kuuntelu = async_track_state_change_event(self.hass, idt, self._tila)

    # ── tiedostot ──
    def _kansio(self, auto):
        return self.hass.config.path(KANSIO, auto)

    def _polku(self, auto, nimi):
        return self.hass.config.path(KANSIO, auto, f"{nimi}.jsonl")

    def _lisaa_sync(self, auto, nimi, tietueet):
        os.makedirs(self._kansio(auto), exist_ok=True)
        polku = self._polku(auto, nimi)
        # 🔴 Sähkökatkossa katkennut viimeinen rivi on ilman rivinvaihtoa: ilman tätä seuraava tietue liimautuisi sen perään ja katoaisi sen mukana.
        katkennut = False
        try:
            with open(polku, "rb") as vanha:
                vanha.seek(0, os.SEEK_END)
                if vanha.tell() > 0:
                    vanha.seek(-1, os.SEEK_END)
                    katkennut = vanha.read(1) != b"\n"
        except FileNotFoundError:
            pass
        with open(polku, "a", encoding="utf-8") as f:   # vain lisäys
            if katkennut:
                f.write("\n")
            for r in tietueet:
                f.write(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n")
            f.flush()
            os.fsync(f.fileno())

    def _lue_sync(self, auto, nimi):
        try:
            with open(self._polku(auto, nimi), encoding="utf-8") as f:
                ulos = []
                for rivi in f:
                    try:
                        ulos.append(json.loads(rivi))
                    except ValueError:
                        continue   # katkennut viimeinen rivi (virtakatko kesken kirjoituksen) ei kaada lukua
                return ulos
        except FileNotFoundError:
            return []

    def _korvaa_sync(self, auto, nimi, tietueet):
        """Koko tiedosto uudelleen, atomisesti. Käytössä vain paikkojen riisumisessa (yksityisyys): lukemat ja ajat säilyvät."""
        polku = self._polku(auto, nimi)
        vali = polku + ".uusi"
        with open(vali, "w", encoding="utf-8") as f:
            for r in tietueet:
                f.write(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(vali, polku)

    def _kansiot_sync(self):
        juuri = os.path.dirname(self._kansio("x"))
        try:
            return [n for n in os.listdir(juuri) if TUNNUS_RE.match(n) and os.path.isdir(os.path.join(juuri, n))]
        except FileNotFoundError:
            return []

    def _kuukaudet_sync(self, auto):
        try:
            return sorted(n[:-6] for n in os.listdir(self._kansio(auto)) if KK_RE.match(n[:-6]) and n.endswith(".jsonl"))
        except FileNotFoundError:
            return []

    def _poista_sync(self, auto, kuukaudet=None):
        """kuukaudet None = koko auton kansio (lukemat ja kirja); muuten vain nimetyt lukemakuukaudet."""
        if kuukaudet is None:
            shutil.rmtree(self._kansio(auto), ignore_errors=True)
            return
        for kk in kuukaudet:
            try:
                os.remove(self._polku(auto, kk))
            except FileNotFoundError:
                pass

    async def _ajo(self, fn, *a):
        return await self.hass.async_add_executor_job(fn, *a)

    async def _kirja(self, auto):
        return K.kokoa_kirja(await self._ajo(self._lue_sync, auto, "kirja"))

    async def _rivit(self, auto, kk):
        """Kuukauden lukemat sekä edellinen ja seuraava kuukausi: ajo kuuluu alkamiskuulleen ja tarvitsee edeltävän lukeman."""
        ulos = []
        for k in (K.kk_siirto(kk, -1), kk, K.kk_siirto(kk, 1)):
            ulos += await self._ajo(self._lue_sync, auto, k)
        return ulos

    # ── kerrytys ──
    def _paikat(self, auto):
        """Tallennetaanko paikan tunnus: omistajan asetus on päällä EIKÄ yksikään kodin jäsen ole kieltänyt sitä."""
        a = self.autot[auto]
        return bool(a.get("paikat", True)) and not self.kiellot.get(auto)

    def _havainto(self, auto):
        """Auton nykyinen lukema ja paikka tiloista. (km | None, paikka | None). Seuraimesta vain tila, ei attribuutteja."""
        a = self.autot[auto]
        tila = self.hass.states.get(a["mittari"])
        km = K.km_yksikosta(tila.state, tila.attributes.get("unit_of_measurement")) if tila is not None else None
        paikka = None
        if a.get("sijainti") and self._paikat(auto):
            s = self.hass.states.get(a["sijainti"])
            paikka = K.paikka_tilasta(s.state) if s is not None else None
        return km, paikka

    async def _tila(self, tapahtuma):
        uusi = tapahtuma.data.get("new_state")
        if uusi is None:
            return
        for auto, a in self.autot.items():
            if a.get("keruu") and uusi.entity_id in (a["mittari"], a.get("sijainti")):
                await self._kirjaa(auto, time.time())

    async def _kirjaa(self, auto, t):
        async with self._lukko(auto):   # lukemarivin lisäys ei osu samaan hetkeen kuin paikkojen riisunta (koko tiedoston kirjoitus)
            return await self._kirjaa_lukossa(auto, t)

    async def _kirjaa_lukossa(self, auto, t):
        km, paikka = self._havainto(auto)
        if km is None:   # unavailable, unknown tai outo yksikkö: ei havaintoa, muisti ennallaan (puuttuva ei ole nolla)
            return False
        ennen = self.viime.get(auto)
        tauko = self.tauolla.pop(auto, None) if ennen is None else None
        if tauko and tauko.get("mittari") != self.autot[auto].get("mittari"):
            tauko = None   # eri mittari: lukemien ero ei tarkoita ajettuja kilometrejä
        self.viime[auto], rivit = K.havainnosta(ennen, t, km, paikka, self._paikat(auto), tauko)
        if rivit:
            for kk in sorted({K.kuukausi(r["t"]) for r in rivit}):
                await self._ajo(self._lisaa_sync, auto, kk, [r for r in rivit if K.kuukausi(r["t"]) == kk])
        if rivit or ennen is None or self.viime[auto]["n"] - (ennen or {}).get("n", 0) >= 1800:
            await self._tallenna()   # seisovan auton havaintohetki talteen: uudelleenkäynnistys ei tee seisonnasta aukkoa
        return bool(rivit)

    async def _tick(self, _nyt=None):
        """🔴 Home Assistant lähettää vain muutokset: seisova auto ei lähetä mitään. Kierros lukee nykyisen tilan, jotta tiedetään, että lukema oli
        voimassa tähän hetkeen asti. Poissa oleva anturi ei päivitä mitään, ja silloin väli on oikeasti aukko."""
        nyt = time.time()
        try:
            for auto, a in list(self.autot.items()):
                if a.get("keruu"):
                    await self._kirjaa(auto, nyt)
            if nyt - self._siivottu >= SIIVOUS_S:
                self._siivottu = nyt
                await self._siivoa(nyt)
        except Exception:  # noqa: BLE001 — kirjan ylläpito ei saa kaataa integraatiota; seuraava kierros yrittää uudelleen
            _LOGGER.exception("ajokirjan kierros kaatui")

    async def _siivoa_tauot(self, nyt):
        """Luettelosta poistetun auton pohjalukema vanhenee samalla säännöllä kuin sen muu historia (24 kk): se ei jää asetuksiin pysyvästi."""
        vanhat = [t for t, m in self.tauolla.items() if t not in self.autot and K.vanhentuneet([K.kuukausi(m.get("t") or 0)], nyt)]
        for t in vanhat:
            self.tauolla.pop(t, None)
        if vanhat:
            await self._tallenna()

    async def _siivoa(self, nyt):
        """Säilytyksen katto: ilman kirjaa 24 kk, kirjan kuukaudet 6 vuotta ja kuluva vuosi (ajokirja.vanhentuneet)."""
        await self._siivoa_tauot(nyt)
        # 🔴 Myös luettelosta poistettujen autojen kansiot: niiden historia vanhenee samalla säännöllä eikä jää levylle pysyvästi.
        for auto in sorted(set(self.autot) | set(await self._ajo(self._kansiot_sync))):
            # 🔴 Käyttöönotto luetaan lukon sisällä: samaan aikaan tehty käyttöönotto tai lopetus ei saa johtaa väärään säilytysaikaan.
            async with self._lukko(auto):
                kirja = await self._kirja(auto)
                # 🔴 Lukitut kuukaudet säilyvät 84 kk, vaikka kirja olisi lopetettu (sivu lupaa niin): lukko ratkaisee, ei se, onko kirja nyt käytössä.
                lukitut = {kk for kk, l in kirja["lukot"].items() if not l["auki"]}
                vanhat = K.vanhentuneet(await self._ajo(self._kuukaudet_sync, auto), nyt, kirja.get("alkaen"), lukitut)
                if vanhat:
                    await self._ajo(self._poista_sync, auto, vanhat)
                    _LOGGER.info("ajokirja: auto %s, %s vanhaa kuukautta poistettu", auto, len(vanhat))
                # 🔴 Myös kirjan merkinnät (tarkoitukset, paikat) ja päivärahavastaukset vanhenevat samalla säännöllä: ne eivät jää levylle lukemien jälkeen.
                uudet, n = K.vanhenna_kirja(await self._ajo(self._lue_sync, auto, "kirja"), nyt, kirja.get("alkaen"), lukitut)
                if n:
                    await self._ajo(self._korvaa_sync, auto, "kirja", uudet)
                    _LOGGER.info("ajokirja: auto %s, %s vanhaa kirjan tietuetta poistettu", auto, n)

    # ── hallinnan toiminnot ──
    def _auto(self, tiedot):
        auto = str((tiedot or {}).get("auto") or "")
        if not TUNNUS_RE.match(auto) or auto not in self.autot:
            raise KirjaVirhe("autoa_ei_loydy")
        return auto

    @staticmethod
    def _kk(tiedot, kentta="kuukausi"):
        kk = str((tiedot or {}).get(kentta) or "")
        if not KK_RE.match(kk):
            raise KirjaVirhe("kuukausi_ei_kelpaa")
        try:
            K.kuun_rajat(kk)
        except ValueError:
            raise KirjaVirhe("kuukausi_ei_kelpaa") from None
        return kk

    async def aseta(self, tiedot):
        """{autot: [{tunnus, mittari: sensor.* (km|mi|m), sijainti?: device_tracker.*, nimi?, keruu?: true, paikat?: true}]} → kuvaus.
        Koko luettelo kerralla. Pois jätetyn auton kertyneet tiedot jäävät levylle, kunnes ne poistetaan tai ne vanhenevat."""
        lista = (tiedot or {}).get("autot")
        if not isinstance(lista, list) or len(lista) > AUTOJA_MAX:
            raise KirjaVirhe("autot_ei_kelpaa")
        uudet = {}
        for x in lista:
            x = x or {}
            tunnus, mittari, sijainti = str(x.get("tunnus") or ""), str(x.get("mittari") or ""), x.get("sijainti")
            if not TUNNUS_RE.match(tunnus) or tunnus in uudet or not MITTARI_RE.match(mittari) or (sijainti is not None and not SEURAIN_RE.match(str(sijainti))):
                raise KirjaVirhe("auto_ei_kelpaa")
            tila = self.hass.states.get(mittari)
            if tila is None:
                raise KirjaVirhe("mittaria_ei_loydy")
            if str(tila.attributes.get("unit_of_measurement") or "").strip().lower() not in ("km", "mi", "m"):
                raise KirjaVirhe("mittari_ei_matkaa")
            if sijainti is not None and self.hass.states.get(str(sijainti)) is None:
                raise KirjaVirhe("sijaintia_ei_loydy")
            uudet[tunnus] = {"mittari": mittari, "sijainti": str(sijainti) if sijainti is not None else None, "nimi": str(x.get("nimi") or "")[:60],
                             "keruu": x.get("keruu") is not False, "paikat": x.get("paikat") is not False}   # jäsenten kiellot ovat erillään (self.kiellot): asetus ei koske niihin
        for tunnus in list(self.viime):   # vaihtunut mittari tai keruu pois: vanha lukema ei kelpaa uuden pohjaksi
            u = uudet.get(tunnus)
            vanha = self.autot.get(tunnus) or {}
            if u is None or not u["keruu"] or u["mittari"] != vanha.get("mittari"):
                v = self.viime.pop(tunnus, None)
                if v and (u is None or u["mittari"] == vanha.get("mittari")):
                    # Keruu pois (tai auto pois luettelosta) samalla mittarilla: viimeinen lukema talteen. Kun keruu palaa, vain lukemien ero näkyy aukkona.
                    self.tauolla[tunnus] = {"km": v["km"], "t": int(v["n"]), "mittari": vanha.get("mittari")}
                else:
                    self.tauolla.pop(tunnus, None)
        self.autot = uudet
        self._kuuntele()
        await self._tallenna()
        for auto, a in self.autot.items():
            if a["keruu"]:
                await self._kirjaa(auto, time.time())
        return await self.tila({})

    async def tila(self, _tiedot):
        """Autot, keruun tila ja kirjan käyttö. Ei ajoja eikä paikkoja: vain se, mitä «Kilometrit tallentuvat kotiisi» -kohta näyttää."""
        ulos = []
        for auto, a in self.autot.items():
            kuukaudet = await self._ajo(self._kuukaudet_sync, auto)
            kirja = await self._kirja(auto)
            v = self.viime.get(auto)
            ulos.append({"tunnus": auto, "nimi": a.get("nimi") or "", "mittari": a["mittari"], "sijainti": a.get("sijainti"), "keruu": bool(a.get("keruu")),
                         "paikat": self._paikat(auto), "paikat_kielletty": bool(self.kiellot.get(auto)), "kertynyt_alkaen": kuukaudet[0] if kuukaudet else None, "kuukausia": len(kuukaudet),
                         "lukema_km": v["km"] if v else None, "lukema_aika": int(v["n"]) if v else None, "kirja_alkaen": kirja.get("alkaen"),
                         "sailytys_kk": K.KERUU_KK})
        return {"autot": ulos}

    async def kayttoon(self, tiedot):
        async with self._lukko((tiedot or {}).get("auto")):   # yksi kirjoittava toiminto autoa kohti kerrallaan
            return await self._kayttoon(tiedot)

    async def _kayttoon(self, tiedot):
        """{auto, alkaen: 'YYYY-MM'} ottaa ajopäiväkirjan käyttöön (myös menneestä kuukaudesta: kertyneet lukemat muuttuvat merkitsemättömiksi ajoiksi).
        {auto, pois: true} lopettaa kirjan: merkinnät jäävät tiedostoon, mutta ajoja ei enää näytetä."""
        auto = self._auto(tiedot)
        nyt = time.time()
        if (tiedot or {}).get("pois") is True:
            r = {"laji": "kaytto", "pois": True, "aika": int(nyt)}
        else:
            alkaen = self._kk(tiedot, "alkaen")
            if alkaen > K.kuukausi(nyt):
                raise KirjaVirhe("kuukausi_ei_kelpaa")
            r = {"laji": "kaytto", "alkaen": alkaen, "aika": int(nyt)}
        await self._ajo(self._lisaa_sync, auto, "kirja", [r])
        return {"auto": auto, "kirja_alkaen": r.get("alkaen")}

    async def kuu(self, tiedot):
        """{auto, kuukausi} → ajokirja.kuun_vastaus. Ilman käyttöönottoa vain {kaytossa: false}."""
        auto, kk = self._auto(tiedot), self._kk(tiedot)
        v = K.kuun_vastaus(await self._rivit(auto, kk), await self._kirja(auto), kk, time.time())
        v["auto"] = auto
        return v

    async def merkitse(self, tiedot):
        async with self._lukko((tiedot or {}).get("auto")):   # yksi kirjoittava toiminto autoa kohti kerrallaan
            return await self._merkitse(tiedot)

    async def _merkitse(self, tiedot):
        """{auto, kuukausi, ajo, tyyppi: tyo|oma, tarkoitus?, lahto?, maaranpaa?, reitti?, muu_kuljettaja?} → merkintä lisätään kirjaan; aiempi jää näkyviin.
        Oma ajo: ajon paikat riisutaan lukemariveiltä. Lukittua kuukautta ei voi merkitä ennen avausta."""
        auto, kk = self._auto(tiedot), self._kk(tiedot)
        ajo_id = str((tiedot or {}).get("ajo") or "")
        if not AJO_RE.match(ajo_id):
            raise KirjaVirhe("ajoa_ei_loydy")
        kirja = await self._kirja(auto)
        nyt = time.time()
        v = K.kuun_vastaus(await self._rivit(auto, kk), kirja, kk, nyt)
        if not v.get("kaytossa"):
            raise KirjaVirhe("kirja_ei_kaytossa")
        if v["lukittu"]:
            raise KirjaVirhe("kuukausi_lukittu")
        ajo = next((a for a in v["ajot"] if a["id"] == ajo_id), None)
        if ajo is None:
            raise KirjaVirhe("ajoa_ei_loydy")
        try:
            r = K.merkinta_tietue(ajo_id, kk, tiedot.get("tyyppi"), nyt, tarkoitus=tiedot.get("tarkoitus"), lahto=tiedot.get("lahto"), maaranpaa=tiedot.get("maaranpaa"),
                                  reitti=tiedot.get("reitti"), muu_kuljettaja=tiedot.get("muu_kuljettaja") is True)
        except ValueError as e:
            raise KirjaVirhe(str(e)) from None
        await self._ajo(self._lisaa_sync, auto, "kirja", [r])
        if r["tyyppi"] == "oma":
            # 🔴 Omasta ajosta ei jää kotiin paikkoja eikä tarkoitusta: myös aiempi työajon merkintä ja matkan päivärahavastauksen kohde riisutaan tiedostosta.
            from . import paivaraha as P
            matkat = {m["ajot"][0] for m in P.matkat(havaitut(v["ajot"]), KOTI_PAIKKA, kirja["tyopaikka"]) if ajo_id in m["ajot"]}
            uudet, n = K.riisu_merkinnat(await self._ajo(self._lue_sync, auto, "kirja"), ajo_id, matkat)
            if n:
                await self._ajo(self._korvaa_sync, auto, "kirja", uudet)
            for k in sorted({K.kuukausi(ajo["t0"]), K.kuukausi(ajo["t1"])}):
                uudet, n = K.riisu_paikat(await self._ajo(self._lue_sync, auto, k), ajo["t0"], ajo["t1"])
                if n:
                    await self._ajo(self._korvaa_sync, auto, k, uudet)
        return await self.kuu({"auto": auto, "kuukausi": kk})

    async def lukitse(self, tiedot):
        async with self._lukko((tiedot or {}).get("auto")):   # yksi kirjoittava toiminto autoa kohti kerrallaan
            return await self._lukitse(tiedot)

    async def _lukitse(self, tiedot):
        """{auto, kuukausi} lukitsee päättyneen kuukauden, kun jokainen ajo on merkitty. {auto, kuukausi, avaa: true} avaa korjattavaksi (uusi lukitus = uusi versio)."""
        auto, kk = self._auto(tiedot), self._kk(tiedot)
        kirja = await self._kirja(auto)
        nyt = time.time()
        v = K.kuun_vastaus(await self._rivit(auto, kk), kirja, kk, nyt)
        if (tiedot or {}).get("avaa") is True:
            if not v.get("kaytossa") or kk not in kirja["lukot"] or kirja["lukot"][kk]["auki"]:
                raise KirjaVirhe("ei_lukittu")
            r = {"laji": "avaus", "kk": kk, "aika": int(nyt)}
        else:
            try:
                r = K.lukitse(v, kirja, kk, nyt)
            except ValueError as e:
                raise KirjaVirhe(str(e)) from None
        await self._ajo(self._lisaa_sync, auto, "kirja", [r])
        return await self.kuu({"auto": auto, "kuukausi": kk})

    async def paivarahat(self, tiedot):
        """💶 {auto, kuukausi} → paivaraha.kuun_paivarahat: työmatkaehdokkaat, ehdotus ja käyttäjän vastaukset. Vain käytössä olevasta kirjasta.
        Ehdotus lasketaan joka kerta ajoista: kotiin tallentuu vain käyttäjän vastaus."""
        from . import paivaraha as P
        auto, kk = self._auto(tiedot), self._kk(tiedot)
        kirja = await self._kirja(auto)
        v = K.kuun_vastaus(await self._rivit(auto, kk), kirja, kk, time.time())
        if not v.get("kaytossa"):
            raise KirjaVirhe("kirja_ei_kaytossa")
        return {"auto": auto, "kuukausi": kk, **P.kuun_paivarahat(havaitut(v["ajot"]), kirja["paivarahat"], KOTI_PAIKKA, kirja["tyopaikka"])}

    async def paivaraha_vastaa(self, tiedot):
        async with self._lukko((tiedot or {}).get("auto")):   # yksi kirjoittava toiminto autoa kohti kerrallaan
            return await self._paivaraha_vastaa(tiedot)

    async def _paivaraha_vastaa(self, tiedot):
        """💶 {auto, kuukausi, matka, tyomatka: bool, kohde?, ateriat?: [0–2 matkavuorokausittain], etaisyys?: bool} tallentaa käyttäjän vastauksen.
        {auto, kuukausi, tyopaikka: "paikan nimi" | null} merkitsee tai poistaa varsinaisen työpaikan. Palauttaa kuukauden päivärahat."""
        from . import paivaraha as P
        nykyinen = await self.paivarahat(tiedot)
        auto, nyt = nykyinen["auto"], time.time()
        if "tyopaikka" in (tiedot or {}):
            paikka = K.paikka_tilasta(tiedot["tyopaikka"]) if tiedot["tyopaikka"] is not None else None
            if tiedot["tyopaikka"] is not None and (paikka is None or paikka == KOTI_PAIKKA):
                raise KirjaVirhe("tyopaikka_ei_kelpaa")
            r = {"laji": "tyopaikka", "paikka": paikka, "aika": int(nyt)}
        else:
            matka = str(tiedot.get("matka") or "")
            if matka not in {m["id"] for m in nykyinen["matkat"]}:
                raise KirjaVirhe("matkaa_ei_loydy")
            try:
                r = {**P.vastaus_tietue(matka, nyt, tiedot.get("tyomatka"), kohde=tiedot.get("kohde"), ateriat=tiedot.get("ateriat", 0), etaisyys=tiedot.get("etaisyys")), "kk": nykyinen["kuukausi"]}
            except ValueError as e:
                raise KirjaVirhe(str(e)) from None
        await self._ajo(self._lisaa_sync, auto, "kirja", [r])
        return await self.paivarahat(tiedot)

    async def paikat_kielto(self, tiedot):
        """{auto, antaja, kielto: true|false}: kodin jäsen kieltää paikkojen tallennuksen tälle autolle tai purkaa OMAN kieltonsa. `antaja` on palvelimen
        laskema tiiviste (ei nimeä eikä sähköpostia). Kielto vaikuttaa heti ja tästä eteenpäin; omistajan asetus ei kumoa sitä."""
        auto = self._auto(tiedot)
        antaja = str((tiedot or {}).get("antaja") or "")
        if ANTAJA_RE.match(antaja) and (tiedot or {}).get("kysy") is True:   # vain kysely: jäsenen sivu kertoo, onko hänen kieltonsa voimassa; mitään ei muuteta
            return {"auto": auto, "paikat": self._paikat(auto), "oma_kielto": antaja in (self.kiellot.get(auto) or [])}
        if not ANTAJA_RE.match(antaja) or not isinstance((tiedot or {}).get("kielto"), bool):
            raise KirjaVirhe("kielto_ei_kelpaa")
        lista = [x for x in (self.kiellot.get(auto) or []) if x != antaja]
        if tiedot["kielto"]:
            if len(lista) >= KIELTOJA_MAX:
                raise KirjaVirhe("kielto_ei_kelpaa")
            lista.append(antaja)
        if lista:
            self.kiellot[auto] = lista
        else:
            self.kiellot.pop(auto, None)
        await self._tallenna()
        if self.autot[auto].get("keruu"):
            await self._kirjaa(auto, time.time())   # paikka pois muistista heti: seuraava rivi ei kanna vanhaa paikkaa
        return {"auto": auto, "paikat": self._paikat(auto), "oma_kielto": antaja in lista}

    async def poista(self, tiedot):
        async with self._lukko((tiedot or {}).get("auto")):   # yksi kirjoittava toiminto autoa kohti kerrallaan
            return await self._poista(tiedot)

    async def _poista(self, tiedot):
        """«Poista kertyneet»: {auto} poistaa auton lukemat. Jos ajopäiväkirja on käytössä, vaaditaan {kirja: true}, ja silloin myös kirja poistuu.
        Auton tunnuksen ei tarvitse olla enää asetuksissa: poistetun auton tiedot saa pois."""
        auto = str((tiedot or {}).get("auto") or "")
        if not TUNNUS_RE.match(auto):
            raise KirjaVirhe("autoa_ei_loydy")
        kirja = await self._kirja(auto)
        if kirja.get("alkaen") and (tiedot or {}).get("kirja") is not True:
            raise KirjaVirhe("kirja_kaytossa")
        await self._ajo(self._poista_sync, auto, None)
        self.viime.pop(auto, None)
        self.tauolla.pop(auto, None)   # «Poista kertyneet» poistaa myös tauon pohjalukeman: mitään ei yhdistetä poistettuun historiaan
        await self._tallenna()
        _LOGGER.info("ajokirja: auton %s kertyneet tiedot poistettu", auto)
        return {"auto": auto, "poistettu": True}
