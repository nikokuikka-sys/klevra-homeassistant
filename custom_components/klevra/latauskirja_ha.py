"""📒 Latauskirja, Home Assistant -kerros (HALLINTA 142, varattu). Säännöt ja tietueet: latauskirja.py.

🔴 KIRJA ON KOTONA. Tietueet lisätään rivi kerrallaan tiedostoon `<config>/klevra_latauskirja/<vuosi>-<kk>.jsonl` (mukana HA:n varmuuskopiossa).
   Tiedostoa ei koskaan kirjoiteta uudelleen eikä rivejä poisteta. Kirjaus toimii ilman palvelinta ja ilman nettiä.
🔴 VAIN LUKU LAITTEISTA: kuunnellaan laturin energiamittarin tilaa. Ei yhtään palvelukutsua, ei komentoa laturille eikä autolle.
🔴 HINNAT TULEVAT KODIN YHTEISESTÄ HINTAVARASTOSTA (hintavarasto_ha.py, `hinnat_aseta`), koti ei hae niitä itse. Vartti ilman hintaa jää hinnattomaksi ja täydentyy, kun hinta tulee;
   kerran kirjattu hinta ei muutu. Sopimuksen osat (marginaali, siirto, vero) jäädytetään vartille kirjaushetkellä.
Lokiin vain mittarin tunnus ja rivimäärä. Ei nimiä, ei lukemia.
"""
from __future__ import annotations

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
SOPIMUS_LUVUT = ("marg", "siirto", "siirto_yo", "vero", "kiintea", "alv")


class KirjaVirhe(Exception):
    """Pyyntö ei kelpaa; viesti = syykoodi."""


def kelpo_sopimus(s):
    """Sopimuksen osat snt/kWh sis. alv. Puuttuva osa jää None:ksi (silloin hintaa ei kirjata); kelvoton luku hylätään."""
    s = s or {}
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


class LatausKirja:
    def __init__(self, hass):
        self.hass = hass
        self._varasto = Store(hass, 1, "klevra.latauskirja")
        self.mittarit = {}     # tunnus → {entiteetti, nimi}
        self.sopimus = {}
        self.viime = {}        # tunnus → {t, lukema}
        self.kertyma = K.Kertyma()
        self._purut = []
        self._kuuntelu = None

    # ── käynnistys ja tila ──
    async def lataa(self):
        d = await self._varasto.async_load() or {}
        self.mittarit = d.get("mittarit") or {}
        self.sopimus = d.get("sopimus") or {}
        # 💶 Hinnat yhteisestä hintavarastosta (hintavarasto_ha.py): uusi toimitus täydentää hinnattomat vartit.
        hv = self.hass.data.get("klevra_hinnat")
        if hv is not None:
            self._purut.append(hv.lisaa_kuuntelija(self.hintoja_tuli))
        self.viime = d.get("viime") or {}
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
                                        "viime": self.viime, "kertyma": self.kertyma.tila})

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
    def _hinnoittele(self, r, nyt):
        if r.get("laji") == "vartti" and r.get("h") is None:
            r["h"] = K.hinta_vartille(r["t"], self.hinnat, self.sopimus, nyt, tunti=r.get("tark") == "tunti")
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
            await self._taydenna(nyt)
        except Exception:  # noqa: BLE001 — kirjan ylläpito ei saa kaataa integraatiota; seuraava kierros yrittää uudelleen
            _LOGGER.exception("latauskirjan kierros kaatui")

    async def _taydenna(self, nyt):
        """Kuluva ja edellinen kuukausi: hinta varteille, joilta se puuttuu, ja lukko päättyneelle kuukaudelle, kun mitään ei puutu."""
        tama = K.kuukausi(nyt)
        edellinen = K.kuukausi(K.kuun_rajat(tama)[0] - 1)
        for kk in (edellinen, tama):
            tietueet = await self._lue(kk)
            if not tietueet:
                continue
            k = K.kokoa(tietueet)
            uudet = []
            for v in k["vartit"]:
                if v.get("h") is None:
                    h = K.hinta_vartille(v["t"], self.hinnat, self.sopimus, nyt, tunti=v.get("tark") == "tunti")
                    if h:
                        uudet.append({"laji": "hinta", "t": v["t"], "m": v["m"], "h": h})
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
            self.mittarit = uudet
            self._kuuntele()
        if "sopimus" in tiedot:
            self.sopimus = kelpo_sopimus(tiedot.get("sopimus"))
        await self._tallenna()
        return self.kuvaus()

    @property
    def hinnat(self):
        """Yhteisen hintavaraston varttihinnat ({vartin alku: snt/kWh}). Ilman varastoa tyhjä: silloin vartit jäävät hinnattomiksi."""
        hv = self.hass.data.get("klevra_hinnat")
        return hv.v.hinnat if hv is not None else {}

    async def hintoja_tuli(self):
        await self._taydenna(time.time())

    async def kuu(self, tiedot):
        """{kuukausi: 'YYYY-MM', mittarit?: [tunnus], palauta?: true} → kuun_vastaus. `mittarit` rajaa vastauksen: pois jätetystä ei palauteta mitään.
        `palauta`: mittarille, jolla ei ole kuukaudelta yhtään riviä, rivit rakennetaan HA:n tuntitilastoista (vain luku) ja lisätään kirjaan
        tunnin tarkkuudella. Kerran: seuraava haku lukee ne kirjasta."""
        tiedot = tiedot or {}
        kk = str(tiedot.get("kuukausi") or "")
        if not re.match(r"^\d{4}-\d{2}$", kk):
            raise KirjaVirhe("kuukausi_ei_kelpaa")
        try:
            alku, loppu = K.kuun_rajat(kk)
        except ValueError:
            raise KirjaVirhe("kuukausi_ei_kelpaa") from None
        rajaus = tiedot.get("mittarit")
        if rajaus is not None and (not isinstance(rajaus, list) or any(not TUNNUS_RE.match(str(m)) for m in rajaus)):
            raise KirjaVirhe("mittarit_ei_kelpaa")
        nyt = time.time()
        tietueet = await self._lue(kk)
        palautettu = []
        if tiedot.get("palauta") is True and alku < nyt:
            # Palautus kerran mittaria kohden: kuukaudelle, jolta kirja puuttuu kokonaan, tai kuun alulle ennen kirjan ensimmäistä riviä
            # (tammikuun alku ennen lisäosan päivitystä). Jo palautettu mittari ohitetaan: ei tuplia.
            palautetut = {r.get("m") for r in tietueet if r.get("lahde") == "palautettu" or r.get("laji") == "palautus"}
            for tunnus, m in self.mittarit.items():
                if tunnus in palautetut or (rajaus is not None and tunnus not in rajaus):
                    continue
                omat = [r["t"] for r in tietueet if r.get("m") == tunnus and r.get("laji") in ("vartti", "aukko")]
                ennen = min(omat) if omat else None
                uudet = K.tunneista(await self._tuntitilasto(m["entiteetti"], alku, min(loppu, nyt, ennen or loppu)), tunnus, kk, ennen=ennen)
                uudet.append({"laji": "palautus", "t": alku, "m": tunnus, "kuukausi": kk, "asti": ennen, "aika": int(nyt)})   # merkintä: tämä mittari on käsitelty
                for r in uudet:
                    r["lahde"] = "palautettu"
                    self._hinnoittele(r, nyt)
                await self._lisaa(uudet)
                tietueet += uudet
                if len(uudet) > 1:
                    palautettu.append(tunnus)
        v = K.kuun_vastaus(tietueet, kk, nyt, mittarit=rajaus, nimet={t: m.get("nimi") or "" for t, m in self.mittarit.items()})
        if palautettu or any(x.get("lahde") == "palautettu" for x in v["vartit"]):
            v["lahde"] = "palautettu"
        return v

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
        """{t, mittari, kentta: ajoneuvo|maksaja, arvo, syy?} → korjaus-tietue. Alkuperäinen vartti säilyy; korjaus jää näkyviin."""
        tiedot = tiedot or {}
        tunnus, kentta = str(tiedot.get("mittari") or ""), tiedot.get("kentta")
        try:
            t = int(tiedot.get("t"))
        except (TypeError, ValueError):
            raise KirjaVirhe("korjaus_ei_kelpaa") from None
        arvo = tiedot.get("arvo")
        if not TUNNUS_RE.match(tunnus) or kentta not in ("ajoneuvo", "maksaja") or (arvo is not None and not re.match(r"^[A-Za-z0-9_:-]{1,40}$", str(arvo))):
            raise KirjaVirhe("korjaus_ei_kelpaa")
        k = K.kokoa(await self._lue(K.kuukausi(t)))
        vanha = next((v for v in k["vartit"] if v["m"] == tunnus and v["t"] == t), None)
        if vanha is None:
            raise KirjaVirhe("varttia_ei_loydy")
        r = {"laji": "korjaus", "t": t, "m": tunnus, "kentta": kentta, "ennen": vanha.get(kentta), "jalkeen": arvo, "syy": str(tiedot.get("syy") or "")[:120], "aika": int(time.time())}
        await self._lisaa([r])
        return {"korjaus": r}

    def kuvaus(self):
        return {"mittarit": [{"tunnus": t, **m} for t, m in self.mittarit.items()], "sopimus": self.sopimus,
                "hintoja": len(self.hinnat), "hinnat_asti": max(self.hinnat) if self.hinnat else None}
