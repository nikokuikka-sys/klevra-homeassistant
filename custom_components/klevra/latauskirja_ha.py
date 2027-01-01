"""📒 Latauskirja, Home Assistant -kerros (HALLINTA 142, varattu). Säännöt ja tietueet: latauskirja.py.

🔴 KIRJA ON KOTONA. Tietueet lisätään rivi kerrallaan tiedostoon `<config>/klevra_latauskirja/<vuosi>-<kk>.jsonl` (mukana HA:n varmuuskopiossa).
   Tiedostoa ei koskaan kirjoiteta uudelleen eikä rivejä poisteta. Kirjaus toimii ilman palvelinta ja ilman nettiä.
🔴 VAIN LUKU LAITTEISTA: kuunnellaan laturin energiamittarin tilaa. Ei yhtään palvelukutsua, ei komentoa laturille eikä autolle.
🔴 HINNAT TULEVAT KODIN YHTEISESTÄ HINTAVARASTOSTA (hintavarasto_ha.py, `hinnat_aseta`), koti ei hae niitä itse. Vartti ilman hintaa jää hinnattomaksi ja täydentyy, kun hinta tulee;
   kerran kirjattu hinta ei muutu. Sopimuksen osat (marginaali, siirto, vero) jäädytetään vartille kirjaushetkellä.
Lokiin vain mittarin tunnus ja rivimäärä. Ei nimiä, ei lukemia.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
from datetime import datetime, timedelta, timezone

from homeassistant.helpers.event import async_track_state_change_event, async_track_time_interval
from homeassistant.helpers.storage import Store

from . import latauskirja as K

_LOGGER = logging.getLogger(__name__)
KIRJA_AVAIN = "klevra_latauskirja"
KANSIO = "klevra_latauskirja"
TUNNUS_RE = re.compile(r"^[a-z0-9_]{1,40}$")
ENTITEETTI_RE = re.compile(r"^sensor\.[a-z0-9_]{1,200}$")
MITTAREITA_MAX = 8
JAKSOJA_MAX = 24
KOHTEITA_MAX = 100
TUNTEJA_MAX = 745
SOPIMUS_LUVUT = ("marg", "siirto", "siirto_yo", "vero", "kiintea", "alv")


class KirjaVirhe(Exception):
    """Pyyntö ei kelpaa; viesti = syykoodi."""


def _sopimuksen_osat(s):
    ulos = {"moodi": "kiintea" if s.get("moodi") == "kiintea" else "spot", "laskutus": "tunti" if s.get("laskutus") == "tunti" else "vartti"}
    for k in SOPIMUS_LUVUT:
        v = s.get(k)
        if v is None:
            ulos[k] = 25.5 if k == "alv" else None
            continue
        try:
            v = float(v)
        except (TypeError, ValueError):
            raise KirjaVirhe("sopimus_ei_kelpaa") from None
        if not (-100 <= v <= 500):
            raise KirjaVirhe("sopimus_ei_kelpaa")
        ulos[k] = v
    for k, oletus in (("yo_alku", 22), ("yo_loppu", 7)):
        try:
            ulos[k] = int(s.get(k, oletus))
        except (TypeError, ValueError):
            raise KirjaVirhe("sopimus_ei_kelpaa") from None
        if not 0 <= ulos[k] <= 23:
            raise KirjaVirhe("sopimus_ei_kelpaa")
    return ulos


def kelpo_sopimus(s):
    """Sopimuksen osat snt/kWh sis. alv. Puuttuva osa jää None:ksi (silloin hintaa ei kirjata); kelvoton luku hylätään.
    `alkaen` (epoch s) = nykyisen sopimuksen alku; `jaksot` = [{alku, loppu, …samat osat}] vanhemmille kuukausille, käyttäjän vahvistamat."""
    s = s or {}
    ulos = _sopimuksen_osat(s)
    alkaen, jaksot = s.get("alkaen"), s.get("jaksot") or []
    if alkaen is not None and (isinstance(alkaen, bool) or not isinstance(alkaen, int)):
        raise KirjaVirhe("sopimus_ei_kelpaa")
    if not isinstance(jaksot, list) or len(jaksot) > JAKSOJA_MAX:
        raise KirjaVirhe("sopimus_ei_kelpaa")
    valmiit = []
    for j in jaksot:
        a, b = (j or {}).get("alku"), (j or {}).get("loppu")
        if any(isinstance(x, bool) or not isinstance(x, int) for x in (a, b)) or b <= a:
            raise KirjaVirhe("sopimus_ei_kelpaa")
        valmiit.append({**_sopimuksen_osat(j), "alku": a, "loppu": b})
    valmiit.sort(key=lambda j: j["alku"])
    if any(y["alku"] < x["loppu"] for x, y in zip(valmiit, valmiit[1:])):
        raise KirjaVirhe("sopimus_ei_kelpaa")
    if alkaen is not None:
        ulos["alkaen"], ulos["jaksot"] = alkaen, valmiit
    return ulos


class LatausKirja:
    def __init__(self, hass):
        self.hass = hass
        self._varasto = Store(hass, 1, "klevra.latauskirja")
        self.mittarit = {}     # tunnus → {entiteetti, nimi}
        self.sopimus = {}
        self.historia = {}     # tunnus → {nimi, sopimus}: Shellyn pilven mittari, jota ei ole Home Assistantissa; vain tuodut tunnit
        self.viime = {}        # tunnus → {t, lukema}
        self.kertyma = K.Kertyma()
        self.liitetty = {}     # tunnus → hetki, josta kirja on seurannut mittaria (kattavuus)
        self._lukko = asyncio.Lock()   # kuun haku palauttaa ja täydentää: kaksi samanaikaista hakua ei saa kirjata samoja tunteja kahdesti
        self._purut = []
        self._kuuntelu = None

    # ── käynnistys ja tila ──
    async def lataa(self):
        d = await self._varasto.async_load() or {}
        self.mittarit = d.get("mittarit") or {}
        self.sopimus = d.get("sopimus") or {}
        self.historia = d.get("historia") or {}
        # 💶 Hinnat yhteisestä hintavarastosta (hintavarasto_ha.py): uusi toimitus täydentää hinnattomat vartit.
        hv = self.hass.data.get("klevra_hinnat")
        if hv is not None:
            self._purut.append(hv.lisaa_toimituskuuntelija(self.hintoja_tuli))
        self.viime = d.get("viime") or {}
        self.liitetty = d.get("liitetty") or {}
        self.kertyma = K.Kertyma(d.get("kertyma"))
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
        await self._varasto.async_save({"mittarit": self.mittarit, "sopimus": self.sopimus,
                                        "viime": self.viime, "kertyma": self.kertyma.tila, "liitetty": self.liitetty, "historia": self.historia})

    def _kuuntele(self):
        if self._kuuntelu:
            self._kuuntelu()
            self._kuuntelu = None
        idt = [m["entiteetti"] for m in self.mittarit.values()]
        if idt:
            self._kuuntelu = async_track_state_change_event(self.hass, idt, self._tila)

    # ── tiedosto (lisäävä) ──
    def _polku(self, kk):
        return self.hass.config.path(KANSIO, f"{kk}.jsonl")

    def _lisaa_sync(self, tietueet):
        os.makedirs(self.hass.config.path(KANSIO), exist_ok=True)
        ryhmat = {}
        for r in tietueet:
            ryhmat.setdefault(r.get("kuukausi") or K.kuukausi(r["t"]), []).append(r)
        for kk, rivit in ryhmat.items():
            with open(self._polku(kk), "a", encoding="utf-8") as f:   # vain lisäys: olemassa olevaa ei kirjoiteta uudelleen
                for r in rivit:
                    f.write(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n")
                f.flush()
                os.fsync(f.fileno())

    def _lue_sync(self, kk):
        try:
            with open(self._polku(kk), encoding="utf-8") as f:
                ulos = []
                for rivi in f:
                    try:
                        ulos.append(json.loads(rivi))
                    except ValueError:
                        continue   # katkennut viimeinen rivi (virtakatko kesken kirjoituksen) ei kaada lukua
                return ulos
        except FileNotFoundError:
            return []

    async def _lisaa(self, tietueet):
        if tietueet:
            await self.hass.async_add_executor_job(self._lisaa_sync, tietueet)

    async def _lue(self, kk):
        return await self.hass.async_add_executor_job(self._lue_sync, kk)

    # ── kirjaus ──
    def _sopimus(self, tunnus):
        """Mittarin sopimus: historiamittarilla oma (se voi olla toisesta paikasta), muilla kodin."""
        return (self.historia.get(tunnus) or {}).get("sopimus") or self.sopimus

    def _hinnoittele(self, r, nyt):
        if r.get("laji") == "vartti" and r.get("h") is None:
            r["h"] = K.hinta_vartille(r["t"], self.hinnat, self._sopimus(r["m"]), nyt, tunti=r.get("tark") == "tunti")
        return r

    async def _tila(self, tapahtuma):
        uusi = tapahtuma.data.get("new_state")
        if uusi is None:
            return
        tunnus = next((t for t, m in self.mittarit.items() if m["entiteetti"] == uusi.entity_id), None)
        kwh = K.kwh_yksikosta(uusi.state, uusi.attributes.get("unit_of_measurement"))
        if tunnus is None or kwh is None:   # unavailable, unknown tai outo yksikkö: ei lukemaa, muisti ennallaan (puuttuva ei ole nolla)
            return
        t = uusi.last_updated.timestamp() if getattr(uusi, "last_updated", None) else time.time()
        await self._lukema(tunnus, t, kwh)

    async def _lukema(self, tunnus, t, kwh):
        """Yksi mittarin lukema kirjaan. Palauttaa True, jos jotain kirjattiin tai muisti muuttui."""
        ennen = self.viime.get(tunnus)
        self.viime[tunnus], tiet = K.lukemasta(ennen, t, kwh, tunnus)
        valmiit = []
        for r in tiet:
            valmiit += self.kertyma.lisaa(r) if r["laji"] == "osa" else [r]
        valmiit += self.kertyma.valmiit({m: v["t"] for m, v in self.viime.items() if v})
        if valmiit:
            await self._lisaa([self._hinnoittele(r, time.time()) for r in valmiit])
        if tiet or valmiit or ennen is None:
            await self._tallenna()

    async def _lue_mittarit(self, nyt):
        """🔴 Home Assistant lähettää vain muutokset: seisova mittari ei lähetä mitään. Ilman tätä jokainen lepojakso näkyisi aukkona, kun lataus
        taas alkaa (katselmus 1.1.2027), eikä kuukausi lukittuisi koskaan. Kierros lukee mittarin nykyisen tilan: jos mittari on paikalla,
        lukema on voimassa tähän hetkeen asti. Poissa oleva mittari (unavailable, unknown) ei päivitä mitään, ja silloin väli on oikeasti aukko."""
        for tunnus, m in self.mittarit.items():
            tila = self.hass.states.get(m["entiteetti"])
            kwh = K.kwh_yksikosta(tila.state, tila.attributes.get("unit_of_measurement")) if tila is not None else None
            if kwh is not None:
                await self._lukema(tunnus, nyt, kwh)

    async def _tick(self, _nyt=None):
        nyt = time.time()
        try:
            await self._lue_mittarit(nyt)
            async with self._lukko:
                await self._taydenna(nyt)
        except Exception:  # noqa: BLE001 — kirjan ylläpito ei saa kaataa integraatiota; seuraava kierros yrittää uudelleen
            _LOGGER.exception("latauskirjan kierros kaatui")

    async def _taydenna(self, nyt, kuukaudet=(), toimitus=None):
        """Kuluva ja edellinen kuukausi: hinta varteille, joilta se puuttuu, ja lukko päättyneelle kuukaudelle, kun mitään ei puutu.
        `kuukaudet` = lisäksi nämä (vanhan kuukauden haku tai hinnat). `toimitus` = juuri toimitetut hinnat: vanhat hinnat eivät jää varastoon, ja
        kirjatusta hinnasta eroava hinta merkitään eroksi."""
        tama = K.kuukausi(nyt)
        edellinen = K.kuukausi(K.kuun_rajat(tama)[0] - 1)
        hinnat = {**self.hinnat, **{t: h for t, h in (toimitus or {}).items() if t not in self.hinnat}}
        for kk in sorted({edellinen, tama, *kuukaudet}):
            tietueet = await self._lue(kk)
            if not tietueet:
                continue
            k = K.kokoa(tietueet)
            uudet = []
            for v in k["vartit"]:
                if v.get("h") is None:
                    h = K.hinta_vartille(v["t"], hinnat, self._sopimus(v["m"]), nyt, tunti=v.get("tark") == "tunti")
                    if h:
                        uudet.append({"laji": "hinta", "t": v["t"], "m": v["m"], "h": h})
            uudet += K.hintaerot(k, toimitus or {}, nyt)
            await self._lisaa(uudet)
            if uudet:
                k = K.kokoa(tietueet + uudet)
            lukko = K.lukitse(k, kk, nyt, nyt >= K.kuun_rajat(kk)[1])
            if lukko:
                await self._lisaa([lukko])
                _LOGGER.info("latauskirja: kuukausi %s lukittu, versio %s", kk, lukko["versio"])

    # ── hallinnan toiminnot ──
    async def aseta(self, tiedot):
        """{mittarit: [{tunnus, entiteetti, nimi?}], sopimus?: {...}} → kirjan asetus. Ei komentoja laitteille. Poistettu mittari ei poista sen rivejä."""
        tiedot = tiedot or {}
        if "mittarit" in tiedot:
            lista = tiedot.get("mittarit")
            if not isinstance(lista, list) or len(lista) > MITTAREITA_MAX:
                raise KirjaVirhe("mittarit_ei_kelpaa")
            uudet = {}
            for m in lista:
                tunnus, eid = str((m or {}).get("tunnus") or ""), str((m or {}).get("entiteetti") or "")
                if not TUNNUS_RE.match(tunnus) or not ENTITEETTI_RE.match(eid) or tunnus in uudet:
                    raise KirjaVirhe("mittari_ei_kelpaa")
                tila = self.hass.states.get(eid)
                if tila is None:
                    raise KirjaVirhe("mittaria_ei_loydy")
                if str(tila.attributes.get("unit_of_measurement") or "").lower() not in ("kwh", "wh", "mwh"):
                    raise KirjaVirhe("mittari_ei_energiaa")
                uudet[tunnus] = {"entiteetti": eid, "nimi": str((m or {}).get("nimi") or "")[:60]}
            for tunnus in list(self.viime):   # vaihtunut entiteetti: vanha lukema ei kelpaa uuden mittarin pohjaksi
                if tunnus not in uudet or uudet[tunnus]["entiteetti"] != (self.mittarit.get(tunnus) or {}).get("entiteetti"):
                    self.viime.pop(tunnus, None)
            for tunnus in uudet:
                if tunnus not in self.mittarit or uudet[tunnus]["entiteetti"] != self.mittarit[tunnus]["entiteetti"]:
                    self.liitetty[tunnus] = int(time.time())
            self.liitetty = {t: x for t, x in self.liitetty.items() if t in uudet}
            self.mittarit = uudet
            self._kuuntele()
        if "historia" in tiedot:   # koko luettelo kerralla; poistettu mittari ei poista sen rivejä
            lista = tiedot.get("historia")
            if not isinstance(lista, list) or len(lista) > MITTAREITA_MAX:
                raise KirjaVirhe("mittarit_ei_kelpaa")
            uudet = {}
            for m in lista:
                tunnus = str((m or {}).get("tunnus") or "")
                if not TUNNUS_RE.match(tunnus) or tunnus in uudet or tunnus in self.mittarit:
                    raise KirjaVirhe("mittari_ei_kelpaa")
                uudet[tunnus] = {"nimi": str(m.get("nimi") or "")[:60], "sopimus": kelpo_sopimus(m["sopimus"]) if m.get("sopimus") else None}
            self.historia = uudet
        if "sopimus" in tiedot:
            self.sopimus = kelpo_sopimus(tiedot.get("sopimus"))
        await self._tallenna()
        return self.kuvaus()

    @property
    def hinnat(self):
        """Yhteisen hintavaraston varttihinnat ({vartin alku: snt/kWh}). Ilman varastoa tyhjä: silloin vartit jäävät hinnattomiksi."""
        hv = self.hass.data.get("klevra_hinnat")
        return hv.v.hinnat if hv is not None else {}

    async def hintoja_tuli(self, toimitus):
        """Hintavaraston toimitus {vartin alku: snt}, myös vanhat ja jo tallessa olleet."""
        async with self._lukko:
            await self._taydenna(time.time(), {K.kuukausi(t) for t in toimitus}, toimitus)

    @staticmethod
    def _kuukausi(tiedot):
        kk = str(tiedot.get("kuukausi") or "")
        if not re.match(r"^\d{4}-\d{2}$", kk):
            raise KirjaVirhe("kuukausi_ei_kelpaa")
        try:
            return kk, *K.kuun_rajat(kk)
        except ValueError:
            raise KirjaVirhe("kuukausi_ei_kelpaa") from None

    async def kuu(self, tiedot):
        """{kuukausi: 'YYYY-MM', mittarit?: [tunnus], palauta?: true, uudelleen?: true} → kuun_vastaus. `mittarit` rajaa vastauksen: pois jätetystä ei palauteta mitään.
        `palauta`: rivit ennen kirjan alkua rakennetaan HA:n tuntitilastoista (vain luku) ja lisätään kirjaan tunnin tarkkuudella. Kerran: seuraava haku
        lukee ne kirjasta. `uudelleen`: marginaali, siirto ja vero korjatusta sopimuksesta; pörssihinta ei muutu, ja korjaus jää näkyviin."""
        tiedot = tiedot or {}
        kk, alku, loppu = self._kuukausi(tiedot)
        rajaus = tiedot.get("mittarit")
        if rajaus is not None and (not isinstance(rajaus, list) or any(not TUNNUS_RE.match(str(m)) for m in rajaus)):
            raise KirjaVirhe("mittarit_ei_kelpaa")
        nyt = time.time()
        async with self._lukko:
            if tiedot.get("palauta") is True and alku < nyt:
                await self._palauta(kk, alku, loppu, nyt, rajaus)
            await self._taydenna(nyt, {kk})
            tietueet = await self._lue(kk)
            if tiedot.get("uudelleen") is True:
                uudet = K.hinnoittele_uudelleen(K.kokoa(tietueet), self._sopimus, nyt, "käyttäjä korjasi sopimuksen")
                await self._lisaa(uudet)
                tietueet += uudet
        v = K.kuun_vastaus(tietueet, kk, nyt, mittarit=rajaus, nimet={t: m.get("nimi") or "" for t, m in {**self.mittarit, **self.historia}.items()},
                           liitetty=self.liitetty, historia=set(self.historia))
        lahteet = {x.get("lahde") for x in v["vartit"]}
        if lahteet & {"tuotu", "palautettu"}:
            v["lahde"] = "tuotu" if "tuotu" in lahteet else "palautettu"
        return v

    async def _palauta(self, kk, alku, loppu, nyt, rajaus):
        """Palautus kerran mittaria kohden: kuukaudelle, jolta kirja puuttuu kokonaan, tai kuun alulle ennen kirjan ensimmäistä riviä
        (tammikuun alku ennen lisäosan päivitystä). Jo palautettu mittari ohitetaan: ei tuplia."""
        tietueet = await self._lue(kk)
        palautetut = {r.get("m") for r in tietueet if r.get("laji") == "palautus"}
        for tunnus, m in self.mittarit.items():
            if tunnus in palautetut or (rajaus is not None and tunnus not in rajaus):
                continue
            omat = [r["t"] for r in tietueet if r.get("m") == tunnus and r.get("laji") in ("vartti", "aukko")]
            ennen = min(omat) if omat else None
            # kaksi vuorokautta ennen kuun alkua: kuun vaihteen yli ulottuva katko näkyy katkona eikä yhden tunnin latauksena
            pisteet = await self._tuntitilasto(m["entiteetti"], alku - 2 * 86400, min(loppu, nyt, ennen or loppu))
            uudet = K.tunneista(pisteet, tunnus, kk, ennen=ennen)
            a, b = K.tilaston_vali(pisteet, kk, ennen)
            uudet.append({"laji": "palautus", "t": alku, "m": tunnus, "kuukausi": kk, "a": a, "b": b, "asti": ennen, "aika": int(nyt)})
            for r in uudet:
                r["lahde"] = "palautettu"
                self._hinnoittele(r, nyt)
            await self._lisaa(uudet)

    async def tuonti(self, tiedot):
        """{kuukausi, mittari, lahde: shelly_pilvi|shelly_csv, tunnit: [[tunnin alku epoch s, kWh]]} → {tuotu, ohitettu, kwh}. Releen omat tunnit ajalta, jolta
        kotona ei ole mittausta. Vain tunnit, joilta kirjassa ei ole mitään; rivi kertoo lähteensä."""
        tiedot = tiedot or {}
        kk, _, _ = self._kuukausi(tiedot)
        tunnus, lahde, tunnit = str(tiedot.get("mittari") or ""), tiedot.get("lahde"), tiedot.get("tunnit")
        muut = tiedot.get("muut") or []
        if tunnus not in self.mittarit and tunnus not in self.historia:
            raise KirjaVirhe("mittaria_ei_loydy")
        if not isinstance(muut, list) or len(muut) > 2 * MITTAREITA_MAX or any(not TUNNUS_RE.match(str(m)) for m in muut):
            raise KirjaVirhe("mittarit_ei_kelpaa")
        if lahde not in ("shelly_pilvi", "shelly_csv") or not isinstance(tunnit, list) or not 0 < len(tunnit) <= TUNTEJA_MAX:
            raise KirjaVirhe("tunnit_ei_kelpaa")
        for x in tunnit:
            if (not isinstance(x, list) or len(x) != 2 or isinstance(x[0], bool) or not isinstance(x[0], int) or x[0] % 3600 or isinstance(x[1], bool)
                    or not isinstance(x[1], (int, float)) or not 0 <= x[1] <= K.TEHO_MAX_KW):
                raise KirjaVirhe("tunnit_ei_kelpaa")
        if len({x[0] for x in tunnit}) != len(tunnit):
            raise KirjaVirhe("tunnit_ei_kelpaa")
        nyt = time.time()
        async with self._lukko:
            # HA:n tilasto ensin: se on sama mittari kotona luettuna, ja tuonti täyttää vain sitä vanhemmat tunnit
            await self._palauta(kk, *K.kuun_rajat(kk), nyt, [tunnus, *muut])
            uudet, tulos = K.tuontitietueet(K.kokoa(await self._lue(kk)), kk, nyt, tunnus, tunnit, lahde, self.liitetty, muut)
            await self._lisaa([self._hinnoittele(r, nyt) for r in uudet])
        return tulos

    async def _tuntitilasto(self, eid, alku, loppu):
        """HA:n pitkät tuntitilastot (eivät vanhene): [{t, muutos kWh | None}]. Vain luku."""
        from homeassistant.components.recorder import get_instance
        from homeassistant.components.recorder.statistics import statistics_during_period

        def aika(ts):
            return datetime.fromtimestamp(ts, timezone.utc)

        d = await get_instance(self.hass).async_add_executor_job(statistics_during_period, self.hass, aika(alku), aika(loppu), {eid}, "hour",
                                                                 {"energy": "kWh"}, {"change"})
        ulos = []
        for r in (d or {}).get(eid) or []:
            t = r.get("start")
            t = t.timestamp() if isinstance(t, datetime) else t
            if t is not None:
                ulos.append({"t": float(t), "muutos": r.get("change")})
        return ulos

    async def korjaus(self, tiedot):
        """{t, mittari, kentta: ajoneuvo|maksaja, arvo, syy?, kohteet?: [{t, mittari}]} → korjaus-tietue jokaiselle. Alkuperäinen vartti säilyy; korjaus jää näkyviin.
        Kaikki tai ei mitään: jos yksikin kohde puuttuu, mitään ei kirjata."""
        tiedot = tiedot or {}
        kentta, arvo = tiedot.get("kentta"), tiedot.get("arvo")
        kohteet = tiedot.get("kohteet") or [{"t": tiedot.get("t"), "mittari": tiedot.get("mittari")}]
        if (not isinstance(kohteet, list) or len(kohteet) > KOHTEITA_MAX or kentta not in ("ajoneuvo", "maksaja")
                or (arvo is not None and not re.match(r"^[A-Za-z0-9_:-]{1,40}$", str(arvo)))):
            raise KirjaVirhe("korjaus_ei_kelpaa")
        uudet, kuut = [], {}
        async with self._lukko:
            for x in kohteet:
                tunnus = str((x or {}).get("mittari") or "")
                try:
                    t = int((x or {}).get("t"))
                except (TypeError, ValueError):
                    raise KirjaVirhe("korjaus_ei_kelpaa") from None
                if not TUNNUS_RE.match(tunnus):
                    raise KirjaVirhe("korjaus_ei_kelpaa")
                kk = K.kuukausi(t)
                if kk not in kuut:
                    kuut[kk] = {(v["m"], v["t"]): v for v in K.kokoa(await self._lue(kk))["vartit"]}
                vanha = kuut[kk].get((tunnus, t))
                if vanha is None:
                    raise KirjaVirhe("varttia_ei_loydy")
                uudet.append({"laji": "korjaus", "t": t, "m": tunnus, "kentta": kentta, "ennen": vanha.get(kentta), "jalkeen": arvo,
                              "syy": str(tiedot.get("syy") or "")[:120], "aika": int(time.time())})
            await self._lisaa(uudet)
        return {"korjaus": uudet[0], "korjauksia": len(uudet)}

    def kuvaus(self):
        return {"mittarit": [{"tunnus": t, **m} for t, m in self.mittarit.items()], "sopimus": self.sopimus,
                "historia": [{"tunnus": t, "nimi": m["nimi"]} for t, m in self.historia.items()],
                "hintoja": len(self.hinnat), "hinnat_asti": max(self.hinnat) if self.hinnat else None}
