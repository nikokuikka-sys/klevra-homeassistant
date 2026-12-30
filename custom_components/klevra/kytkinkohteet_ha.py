"""🔘 Kytkimen kohteet kotona (lisäosa 1.174.0). Säännöt: kytkinkohteet.py. Automaatiot kirjoittaa hallinta.py.

· Palvelu `klevra.kytkinkohde` on automaation ainoa toiminto. Se tarkistaa kiellot joka painalluksella ja ohjaa kohdetta.
· «Sammuta itsestään»: määräaika on levyllä ENNEN käynnistystä, joten sammutus tehdään myös Home Assistantin uudelleenkäynnistyksen jälkeen.
· «Sammuta kaikki valot» (1.178.0): yksi painallus sammuttaa alueen palavat valot ja muistaa ne levylle ennen ensimmäistä komentoa. Seuraava painallus sytyttää
  vain ne, jotka tämä painike sammutti. 🔴 Se ei koskaan sytytä muuta.
· Kokeile: minuutin kuuntelu omalla kuuntelijalla. Laite palaa entiseen tilaansa, ja palautus on levyllä ennen ensimmäistä komentoa. Tilannetta ei ajeta.
🔴 Ei koskaan lukkoa, ovea, kiuasta, lämmitystä, venttiiliä, laturia, hälytintä, liettä eikä kylmälaitetta: sama sanalista kuin Kotona/Poissa-laitteilla.
🔴 Skriptin ja tilanteen sisältö luetaan. Jos sitä ei voi lukea, sitä ei voi valita eikä ajaa."""
from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from datetime import timedelta

from homeassistant.const import EVENT_HOMEASSISTANT_STARTED, EVENT_STATE_CHANGED
from homeassistant.core import Context, callback
from homeassistant.helpers.event import async_track_state_change_event, async_track_time_interval
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from . import kytkinkohteet as K, kytkinkuuntelu as KK, kytkinoppi as O, musiikkisoitin as MS, poissalaitteet as P, suojatut, tilannemusiikki as TM, tilannevaihto as TV, viisinappi as V
from .musiikkiajastus import AjastusVirhe

_LOGGER = logging.getLogger(__name__)
AVAIN, hae = K.AVAIN, K.hae
RYTMI_S = 10
VASTAUS_S = 5.0
SULJETTU = ("unavailable", "unknown")
TULOKSIA = 100
PALAUTUVAT = ("light", "switch", "fan")


class KytkinKohteet:
    def __init__(self, hass):
        self.hass = hass
        self._varasto = Store(hass, 1, "klevra.kytkinkohteet")
        self.ajastukset = {}        # laite → {asti, jatkaa, saanto, yritetty, kaynnistys, epavarma}
        self.palautus = {}          # kokeilun palautus: {asti, laitteet: [{id, tila, kirkkaus, teho, ajastus, alkoi}]}
        self.tilanteet = {}         # sovelluksen tilanteet, joita jokin painike ajaa: tunnus → {nimi, toiminnot}
        self.tulokset = {}          # sääntö → viimeisin painallus {aika, ok, syy, kohde}
        self.ennen = {}             # tilannepainike → tila ennen tilannetta {aika, mika, laitteet, saavutettu, vaiti, kesken}: toinen painallus palauttaa (tilannevaihto.py)
        self._varmistus = {}        # tilannepainike → taustatyö, joka katsoo, tottelivatko valot
        self._pohjassa = {}         # säännön tunnus → painallus, joka on yhä pohjassa (kaukosäätimen pitkä Ylös tai Alas)
        self.koe = None
        self._kaynnistys = uuid.uuid4().hex     # ajastus tietää, onko Klevra seurannut laitetta koko ajan
        self._viimeksi = {}
        self._portaat = {}          # valo → (aika, prosentti): nopeat painallukset kertyvät, vaikka valon tila tulee myöhässä
        self._sammutettu = {}       # sääntö → milloin edellinen «Sammuta kaikki valot» -painallus oli käsitelty
        self._purut, self._lukot, self._koepurku = [], {}, None
        self._ajossa = False

    # ── Elinkaari ───────────────────────────────────────────────────────

    async def kaynnista(self):
        from .const import DOMAIN

        d = await self._varasto.async_load() or {}
        for k in ("ajastukset", "palautus", "tilanteet", "tulokset", "ennen"):
            if isinstance(d.get(k), dict):
                setattr(self, k, d[k])
        if self.palautus:
            self.palautus["asti"] = 0           # kokeilu katkesi uudelleenkäynnistykseen: palautus heti
        self.hass.services.async_register(DOMAIN, K.PALVELU, self._palvelu)
        self._purut = [self.hass.bus.async_listen(EVENT_STATE_CHANGED, self._muuttui, event_filter=self._oma), self.hass.bus.async_listen(EVENT_STATE_CHANGED, self._valo_syttyi, event_filter=self._muistissa), self.hass.bus.async_listen("zha_event", self._pito), async_track_time_interval(self.hass, self._tick, timedelta(seconds=RYTMI_S))]
        if self.hass.is_running:
            await self._tick()
        else:
            self._purut.append(self.hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STARTED, self._tick))

    def lopeta(self):
        for p in self._purut:
            try:
                p()
            except ValueError:      # kertakuuntelija on jo lauennut
                pass
        self._purut, self._pohjassa = [], {}        # liukuva himmennys pysähtyy
        self._koepurku_pois()
        self._varmistus_pois()

    def _varmistus_pois(self, idt=None, tunnus=None):
        """Uusi painallus samoihin laitteisiin (None = kaikkiin): vaiti jäänyttä valoa ei enää sytytetä vanhan painalluksen vuoksi."""
        idt = None if idt is None else self._jasenineen(idt)
        for k, (tyo, omat) in list(self._varmistus.items()):
            if idt is None or k == tunnus or idt & omat:
                tyo.cancel()
                self._varmistus.pop(k)

    def _jasenineen(self, idt):
        return set(idt) | set(self._laitteet().pura(list(idt)))

    async def _tallenna(self):
        await self._varasto.async_save({"ajastukset": self.ajastukset, "palautus": self.palautus, "tilanteet": self.tilanteet, "tulokset": self.tulokset, "ennen": self.ennen})

    # ── Kiellot ─────────────────────────────────────────────────────────

    def _laitteet(self):
        from .poissalaitteet_ha import PoissaLaitteet

        k = self.hass.data.get("klevra_kotipoissa")
        return k.laitteet if k is not None else PoissaLaitteet(self.hass, lambda: None, None)

    def _valoksi(self):
        """Kytkimet, jotka asukas on merkinnyt valoksi, ja puhaltimet, joita Klevra ohjaa kosteudesta: «Saunan puhallin» on puhallin, ei kiuas."""
        k, p = self.hass.data.get("klevra_kotipoissa"), self.hass.data.get("klevra_puhaltimet")
        return [*(k.k.asetukset.get("valoksi") or [] if k is not None else []), *(r["puhallin"] for r in (p.data if p is not None else {}).values())]

    def kielletty(self, eid, releet=None, valoksi=None, syvyys=0):
        """Ei saa ohjata painikkeesta. Tuntematon laite on kielletty."""
        l = self._laitteet()
        releet, valoksi = l._releet() if releet is None else releet, self._valoksi() if valoksi is None else valoksi
        if not isinstance(eid, str) or not eid.startswith("fan."):
            return l.kielletty(eid, releet, valoksi=valoksi)
        s, r = self.hass.states.get(eid), l._rekisteri(eid)
        return ((s is None and r is None) or eid in releet or P.nimen_kielto(eid, l._nimi(eid), True) is not None or (r is not None and r.entity_category is not None)
                or any(suojatut.estaa(self.hass, eid, p) for p in ("turn_on", "turn_off"))
                or any(e in releet or P.nimen_kielto(e, l._nimi(e), True) for k in l._kopion_kytkimet(eid) for e in l._puu(k))
                or (syvyys < 4 and any(self.kielletty(j, releet, valoksi, syvyys + 1) for j in l._jasenet(eid))))

    def _tarkista_kohde(self, palvelu, eid, releet, valoksi, polku, ulos):
        dom = eid.split(".", 1)[0]
        if dom in K.SISALTAVAT:
            if palvelu != "turn_off":
                self._avaa(eid, releet, valoksi, polku, ulos)
            return
        if dom not in K.SISALLON_LAJIT:
            raise K.KohdeVirhe("sisalto_kielletty", kohde=eid)
        if dom == "media_player":
            if suojatut.estaa(self.hass, eid, palvelu):
                raise K.KohdeVirhe("sisalto_kielletty", kohde=eid)
        elif self.kielletty(eid, releet, valoksi):
            raise K.KohdeVirhe("sisalto_kielletty", kohde=eid)
        ulos.append((palvelu, eid))

    def _avaa(self, eid, releet, valoksi, polku=(), ulos=None):
        """Skriptin tai tilanteen kaikki ohjaukset, myös sisäkkäiset: [(palvelu, laite)]. KohdeVirhe, jos sisältöä ei voi lukea tai siinä on kielletty."""
        ulos = [] if ulos is None else ulos
        if eid in polku:
            return ulos
        if len(polku) >= 6:
            raise K.KohdeVirhe("sisalto_ei_luettavissa")
        s, polku = suojatut.olio(self.hass) or suojatut.Suojatut(self.hass, varasto=False), (*polku, eid)
        if eid.startswith("scene."):
            tilat = self._tilanteen_tilat(eid)
            if not isinstance(tilat, dict) or not tilat:
                raise K.KohdeVirhe("sisalto_ei_luettavissa")        # integraation oma tilanne (esim. Hue) ei kerro laitteitaan
            for e, t in tilat.items():
                self._tarkista_kohde("turn_off" if getattr(t, "state", None) == "off" else "turn_on", e, releet, valoksi, polku, ulos)
            return ulos
        for p, e in K.sisalto(s._askeleet("script", eid), s._tarkenna):
            self._tarkista_kohde(p, e, releet, valoksi, polku, ulos)
        return ulos

    def _musiikki(self, t):
        """Tilanteen musiikki (tilannemusiikki.py) tai None. Vain kaiuttimet, joita Klevra saa ohjata, eikä televisiota."""
        try:
            m = TM.puhdista(t.get("musiikki") if isinstance(t, dict) else None)
        except AjastusVirhe as e:
            raise K.KohdeVirhe(str(e)) from None
        for e in TM.kaiuttimet(m):
            if suojatut.estaa(self.hass, e, "play_media" if m["teko"] == "soita" else "media_stop") or MS.on_tv(self.hass, e):
                raise K.KohdeVirhe("sisalto_kielletty", kohde=e)
        return m

    def _soittaja(self):
        return self.hass.data.get("klevra_musiikkiajastus")

    async def _musiikkiin(self, tee):
        """Musiikin osuus. Virhe palautetaan eikä nosteta: se ei saa estää valoja."""
        try:
            if (o := self._soittaja()) is None:
                return None, "musiikki_ei_kaytossa"
            return await tee(o), None
        except AjastusVirhe as e:
            return None, str(e)
        except Exception as e:  # noqa: BLE001
            _LOGGER.warning("Klevra: painikkeen musiikki ei onnistunut (%s)", type(e).__name__)
            return None, "musiikki_ei_onnistunut"

    def _tilanne(self, t, releet, valoksi):
        """Sovelluksen tilanne {nimi, toiminnot} → [(domain, palvelu, data)]. Jokainen toiminto tarkistetaan, eikä mitään jätetä hiljaa pois."""
        from .skeneajastus import SkeneVirhe, puhdista, suunnittele

        try:
            t = puhdista([{**(t if isinstance(t, dict) else {}), "id": "x", "paivat": [0], "alku": {"laji": "kello", "kello": "00:00"}, "loppu": None, "ohita": []}])[0]
        except (SkeneVirhe, TypeError, ValueError):
            raise K.KohdeVirhe("sisalto_ei_luettavissa") from None
        kutsut, ohitetut = suunnittele(t["toiminnot"], set())
        if ohitetut or not kutsut and self._musiikki(t) is None:
            raise K.KohdeVirhe("sisalto_kielletty" if ohitetut else "sisalto_ei_luettavissa", kohde=ohitetut[0][0] if ohitetut else None)
        for _d, p, data in kutsut:
            self._tarkista_kohde(p if p in K.PAALLE_POIS else "turn_on", data["entity_id"], releet, valoksi, (), [])
        return kutsut

    @staticmethod
    def _himmenee(s):
        return s is not None and s.domain == "light" and any(str(getattr(m, "value", m)) not in ("onoff", "unknown") for m in s.attributes.get("supported_color_modes") or [])

    def tarkista_saanto(self, s, tilanne=None):
        """Sääntö ennen tallennusta ja kokeilua: kohteen kiellot ja himmennyksen tuki."""
        if s["kohde"] == K.VALOT:
            if not self._valot(s["valot"]):
                raise K.KohdeVirhe("kohdetta_ei_loydy")
            return
        self.tarkista(s["kohde"], tilanne)
        if s["laukaisimet"][0]["teko"] in K.HIMMENNYS and not any(self._himmenee(self.hass.states.get(e)) for e in self.kohteet(s["kohde"])):
            raise K.KohdeVirhe("ei_himmenny")

    def tarkista(self, kohde=None, tilanne=None):
        """Saako tämän valita ja ajaa juuri nyt? KohdeVirhe kertoo syyn."""
        releet, valoksi = self._laitteet()._releet(), self._valoksi()
        if tilanne is not None:
            return self._tilanne(tilanne, releet, valoksi)
        if kohde.split(".", 1)[0] in K.SISALTAVAT:
            if self.hass.states.get(kohde) is None:
                raise K.KohdeVirhe("kohdetta_ei_loydy")
            return self._avaa(kohde, releet, valoksi)
        if kohde.startswith(K.ALUE + "."):
            if not self.kohteet(kohde):
                raise K.KohdeVirhe("kohdetta_ei_loydy")
            return []
        if self.kielletty(kohde, releet, valoksi):
            raise K.KohdeVirhe("kohde_kielletty")
        return []

    # ── Luettelo ────────────────────────────────────────────────────────

    def _alue(self, eid):
        from homeassistant.helpers import area_registry as ar, device_registry as dr

        r = self._laitteet()._rekisteri(eid)
        d = dr.async_get(self.hass).async_get(r.device_id) if r is not None and r.device_id else None
        return ar.async_get(self.hass).async_get_area((r.area_id if r is not None else None) or (d.area_id if d is not None else None) or "")

    def _huone(self, eid):
        a = self._alue(eid)
        return a.name if a is not None else None

    def _huoneen_valot(self, releet, valoksi):
        """{alueen tunnus: (nimi, [valot])}. Vain valot, joita painike saa ohjata. Piilotettu valo ja merkkivalo eivät kuulu huoneeseen."""
        l, ulos = self._laitteet(), {}
        for s in sorted(self.hass.states.async_all("light"), key=lambda x: x.entity_id):
            r, a = l._rekisteri(s.entity_id), self._alue(s.entity_id)
            if a is None or (r is not None and (r.hidden_by is not None or r.entity_category is not None)) or self.kielletty(s.entity_id, releet, valoksi):
                continue
            ulos.setdefault(a.id, (a.name, []))[1].append(s.entity_id)
        return ulos

    def kohteet(self, kohde):
        """Laitteet, joita kohde tarkoittaa juuri nyt. Huone = sen sallitut valot."""
        if not kohde.startswith(K.ALUE + "."):
            return [kohde]
        return list(self._huoneen_valot(self._laitteet()._releet(), self._valoksi()).get(kohde.split(".", 1)[1], ("", []))[1])

    def _valoehdokkaat(self):
        """{valo: alue tai None}: kaikki valot, joita painike saa ohjata, ja asukkaan valoksi merkitsemät kytkimet. Jokainen valo kerran:
        ryhmän tilalla ovat sen jäsenet, ja kytkimestä sekä sen valokopiosta jää valo."""
        l, k = self._laitteet(), self.hass.data.get("klevra_kotipoissa")
        releet, valoksi, ulos = l._releet(), self._valoksi(), {}
        omat = [e for e in (k.k.asetukset.get("valoksi") or [] if k is not None else []) if isinstance(e, str) and e.startswith("switch.")]
        idt = l.pura([s.entity_id for s in sorted(self.hass.states.async_all("light"), key=lambda x: x.entity_id) if not l._oma_ryhma(s.entity_id)] + omat)
        for e in idt:
            r = l._rekisteri(e)
            if not K.VALO.fullmatch(e) or (e.startswith("switch.") and e not in omat) or self.hass.states.get(e) is None:
                continue
            if (r is not None and (r.hidden_by is not None or r.entity_category is not None)) or self.kielletty(e, releet, valoksi) or l._samat([e]) & set(ulos):
                continue
            ulos[e] = self._alue(e)
        return ulos

    def _valot(self, v, ehdokkaat=None):
        """Alueen valot juuri nyt ilman pois jätettyjä. Uusi valo tulee mukaan itsestään. Pois jätetty ryhmä tai kytkin jättää pois myös jäsenensä ja valokopionsa."""
        l = self._laitteet()
        pois = l._samat(l.pura(v["pois"])) | set(v["pois"])
        return [e for e, a in (self._valoehdokkaat() if ehdokkaat is None else ehdokkaat).items() if e not in pois and (v["huoneet"] is None or (a is not None and a.id in v["huoneet"]))]

    def _nimi(self, eid):
        return str(self._laitteet()._nimi(eid) or eid.split(".", 1)[-1])[:80]

    def _syy(self, e):
        k = e.tiedot.get("kohde")
        return {"ok": False, "syy": str(e), **({"kohde": self._nimi(k) if "." in k and self.hass.states.get(k) else k} if k else {}), **({"vaikutus": v} if (v := e.tiedot.get("vaikutus")) else {})}

    def luettelo(self, tilanteet=None):
        l, ulos, pois = self._laitteet(), [], 0
        releet, valoksi = l._releet(), self._valoksi()
        for s in sorted(self.hass.states.async_all((*K.LAITTEET, *K.SISALTAVAT)), key=lambda x: x.entity_id):
            eid, r = s.entity_id, l._rekisteri(s.entity_id)
            if not K.KOHDE.fullmatch(eid) or (r is not None and (r.hidden_by is not None or r.entity_category is not None)):
                continue
            rivi_ = {"id": eid, "laji": s.domain, "nimi": self._nimi(eid), "huone": self._huone(eid), "ok": True}
            if s.domain in K.LAITTEET:
                if self.kielletty(eid, releet, valoksi):
                    pois += 1
                    continue
                if s.state in SULJETTU:
                    rivi_["poissa"] = True
                if self._puhallin(eid) is not None:
                    rivi_["kosteus"] = True
                if self._himmenee(s):
                    rivi_["himmenee"] = True
            else:
                try:
                    rivi_["sisalto"] = K.kuvaus(self._avaa(eid, releet, valoksi))
                except K.KohdeVirhe as e:
                    rivi_ |= self._syy(e)
            ulos.append(rivi_)
        for tunnus, (nimi, valot) in sorted(self._huoneen_valot(releet, valoksi).items()):
            if len(valot) > 1 and K.KOHDE.fullmatch(f"{K.ALUE}.{tunnus}"):         # yksi valo valitaan laitteena
                ulos.append({"id": f"{K.ALUE}.{tunnus}", "laji": K.ALUE, "nimi": str(nimi)[:80], "huone": str(nimi)[:80], "ok": True, "valot": valot[:50], **({"himmenee": True} if any(self._himmenee(self.hass.states.get(e)) for e in valot) else {})})
        omat = []
        for t in tilanteet if isinstance(tilanteet, list) else []:
            if not isinstance(t, dict):
                continue
            try:
                kutsut = self._tilanne(t, releet, valoksi)
                m = self._musiikki(t)
                omat.append({"id": t.get("id"), "ok": True, "sisalto": K.kuvaus([(p, d["entity_id"]) for _d, p, d in kutsut]) + ([{"laji": "musiikki", "teko": m["teko"], "n": len(m["kohteet"] or [])}] if m else [])})
            except K.KohdeVirhe as e:
                omat.append({"id": t.get("id"), **self._syy(e)})
        valot = [{"id": e, "nimi": self._nimi(e), **({"huone": str(a.name)[:80], "alue": a.id} if a is not None else {})} for e, a in self._valoehdokkaat().items()][:K.VALOJA]
        return {"kohteet": ulos, "kiellettyja": pois, "tilanteet": omat, "valot": valot}

    def saanto_ulos(self, s, laitteet):
        """Automaatiosta luettu sääntö palvelimelle. `laitteet` = {ieee: laite_id}."""
        t = next((x for x in self.hass.states.async_all("automation") if x.attributes.get("id") == "klevra_" + s["tunnus"]), None)
        a = self.ajastukset.get(s.get("kohde"))
        return {**s, "laukaisimet": [{**{a: b for a, b in x.items() if a != "laite"}, **({"laite_id": laitteet.get(x["ieee"])} if x.get("ieee") else {}), **({"laitelaukaisin": bool(x.get("laite"))} if x.get("painike") else {})} for x in s.get("laukaisimet") or []],
                "paalla": t.state == "on" if t is not None else None, "entity_id": t.entity_id if t is not None else None, "tulos": self.tulokset.get(s["tunnus"]),
                **({"musiikki": {n: m.get(n) for n in ("aika", "laji", "syy", "ei_vastaa")}} if (m := getattr(getattr(self._soittaja(), "m", None), "tilanteet", {}).get(str(s.get("tilanne")))) else {}),
                "sammuu": int(a["asti"]) if a and a.get("saanto") == s["tunnus"] else None}

    # ── Ajo ─────────────────────────────────────────────────────────────

    async def _palvelu(self, kutsu):
        d = kutsu.data
        tunnus, teko = str(d.get("saanto") or "")[:60], d.get("teko")
        kohde, tilanne, aika = d.get("entity_id"), d.get("tilanne"), d.get("sammuu_min")
        kohde = kohde[0] if isinstance(kohde, list) and len(kohde) == 1 else kohde
        if kohde is None and isinstance(d.get("huone"), str):
            kohde = f"{K.ALUE}.{d['huone']}"
        if kohde is None and "valot" in d:
            kohde = K.VALOT
        if self.koe is not None and self.koe["kesken"] and (tunnus in self.koe["samat"] or (isinstance(kohde, str) and kohde != K.VALOT and set(self.kohteet(kohde)) & set(self.koe["laitteet"]))):
            self.tulokset[tunnus] = {"aika": int(time.time()), "teko": teko, "ok": True, "vaikutus": TV.KOKEILU}
            _LOGGER.info("Klevra: painikkeen %s painallus kuului kokeiluun eikä ohjannut mitään", tunnus)
            return              # kokeilu kuuntelee samaa painiketta ja ohjaa samaa laitetta itse; muut painikkeet toimivat
        vaikutus = None
        try:
            valot = K.tarkista_valot(d.get("valot")) if kohde == K.VALOT else None
            if teko not in K.TEOT or (kohde == K.VALOT) != (teko == K.SAMMUTA) or (kohde is None) == (tilanne is None) or (kohde is not None and not (isinstance(kohde, str) and (kohde == K.VALOT or K.KOHDE.fullmatch(kohde)))):
                raise K.KohdeVirhe("kohde_ei_kelpaa")
            if teko in ("vaihto", "aja"):
                nyt, ennen = time.monotonic(), self._viimeksi.get(tunnus, -1e9)
                self._viimeksi[tunnus] = nyt
                if nyt - ennen < K.TUPLA_S:
                    return
            async with self._lukot.setdefault(kohde or tilanne, asyncio.Lock()):
                if valot is not None:
                    self._varmistus_pois()
                    await self._sammuta_kaikki(valot, tunnus, kutsu.context)
                else:
                    vaikutus = await self._aja(kohde, tilanne, teko, tunnus, aika if aika in K.AJAT and not isinstance(aika, bool) else None, d.get("kosteus_jatkaa") is True, kutsu.context, d.get("palauta") is True)
            tulos = {"ok": True, **({"vaikutus": vaikutus} if isinstance(vaikutus, str) else {})}
        except K.KohdeVirhe as e:
            tulos = self._syy(e)
        except Exception as e:  # noqa: BLE001 – laite ei vastannut: syy talteen, automaatio ei kaadu
            _LOGGER.warning("Klevra: painikkeen ohjaus epäonnistui (%s)", type(e).__name__)
            tulos = {"ok": False, "syy": "laite_ei_vastannut", **({"vaikutus": TV.EI_VASTANNUT} if teko == "aja" else {})}
        if tulos.get("vaikutus"):
            _LOGGER.info("Klevra: painikkeen %s painallus: %s%s", tunnus, tulos["vaikutus"], "" if tulos["ok"] else f" ({tulos['syy']})")
        self.tulokset.pop(tunnus, None)
        self.tulokset[tunnus] = {"aika": int(time.time()), "teko": teko, **tulos}
        self.tulokset = dict(list(self.tulokset.items())[-TULOKSIA:])
        await self._tallenna()

    def _palohalytys(self):
        p = self.hass.data.get("klevra_puhaltimet")
        return getattr(p, "palotauko", False) or bool(getattr(getattr(self.hass.data.get("klevra_paloturva"), "p", None), "aktiivinen", False))

    async def _aja(self, kohde, tilanne, teko, tunnus, aika, jatkaa, ctx, palauta=False):
        if tilanne is not None or kohde.split(".", 1)[0] in K.SISALTAVAT:
            if tilanne is not None and str(tilanne) not in self.tilanteet:
                raise K.KohdeVirhe("kohdetta_ei_loydy")
            sis = self.tarkista(kohde, self.tilanteet[str(tilanne)] if tilanne is not None else None)
            musiikki = self._musiikki(self.tilanteet[str(tilanne)]) if tilanne is not None else None
            laitteet = [(p, d["entity_id"]) for _x, p, d in sis] if tilanne is not None else sis
            mika = json.dumps([kohde, tilanne, sis], sort_keys=True, default=str)       # painikkeen tilanne voi vaihtua: vanhan tilanteen edellistä tilaa ei palauteta
            tav = TV.tavoitteet(sis, PALAUTUVAT, self._tilanteen_tilat(kohde) if tilanne is None else None)
            self._varmistus_pois(tav, tunnus)
            if (vaikutus := await self._toinen_painallus(tunnus, tilanne, mika, musiikki, palauta, tav, ctx)) is not None:
                return vaikutus
            if self._palohalytys() and any(p != "turn_off" and self._on_puhallin(e) for p, e in laitteet):
                raise K.KohdeVirhe("palohalytys")          # 🔥 savu ei saa levitä
            valokuvat = {s.entity_id: self._tilakuva(s) for s in map(self.hass.states.get, tav) if s is not None and s.state == "on" and self._himmea_haittaa(s.entity_id)}
            if self._halytys() and any(self._himmenisi(tav[e], k) for e, k in valokuvat.items()):
                raise K.KohdeVirhe("halytys_valot")        # 🚨 palo, vuoto tai murto: tilanne ei sammuta eikä himmennä valoja
            # Toinen tilanne samoihin valoihin: aiemman painikkeen tilanne ei ole enää voimassa, vaikka valot palavat yhä
            self.ennen = {k: m for k, m in self.ennen.items() if k == tunnus or m.get("sammutus") or not set(tav) & set(m.get("kohteet") or [x["id"] for x in m["laitteet"]])}
            if palauta:
                await self._muista_edellinen(tunnus, laitteet, mika, tav)
            alku = dt_util.utcnow()
            try:
                virhe = None
                try:
                    if tilanne is None:
                        await suojatut.kutsu(self.hass, kohde.split(".", 1)[0], "turn_on", {"entity_id": kohde}, blocking=True, context=ctx)
                    else:
                        await self._aja_tilanne(tilanne, sis, musiikki, ctx)
                except Exception as e:  # noqa: BLE001 – vastaamaton laite tai musiikki ei saa estää valojen palautusta hälytyksessä
                    virhe = e
                if self._halytys() and (muuttuneet := {e: k for e, k in valokuvat.items() if self._himmenisi(tav[e], k)}):
                    # 🚨 Hälytys alkoi kesken tilanteen: sammutetut ja himmennetyt valot takaisin
                    await asyncio.gather(*(self._halytysvalo(e, k, ctx) for e, k in muuttuneet.items()), return_exceptions=True)
                    raise K.KohdeVirhe("halytys_valot") from virhe
                if virhe is not None:
                    raise virhe
            finally:
                if tunnus in self.ennen:
                    self.ennen[tunnus]["aika"] = time.time()          # vasta nyt komennot on annettu: valojen tila voi tulla vielä myöhemmin
                if tav:
                    self._varmistus[tunnus] = (self.hass.async_create_background_task(self._varmista(tunnus, tav, alku, self.tulokset.get(tunnus), str(kohde).startswith("script.")), "klevra_tilanteen_varmistus"), self._jasenineen(tav))
            return TV.TILANNE
        self.tarkista(kohde)
        self._varmistus_pois(self.kohteet(kohde))
        if teko in K.HIMMENNYS:
            return await self._himmennys(kohde, teko, tunnus, ctx)
        if kohde.startswith(K.ALUE + "."):
            return await self._huone_paalle_pois(kohde, teko, ctx)
        s = self.hass.states.get(kohde)
        if s is None or s.state in SULJETTU:
            raise K.KohdeVirhe("laite_ei_tavoitettavissa")
        paalle = s.state != "on" if teko == "vaihto" else teko == "paalle"
        if paalle and self._on_puhallin(kohde) and self._palohalytys():
            raise K.KohdeVirhe("palohalytys")
        if paalle and aika:
            self.ajastukset[kohde] = {"asti": time.time() + aika * 60, "jatkaa": jatkaa, "saanto": tunnus, "kaynnistys": self._kaynnistys}
            await self._tallenna()          # 🔴 ennen käynnistystä: sähkökatkon jälkeenkin sammutus tiedetään
        elif paalle:
            self.ajastukset.pop(kohde, None)
        await suojatut.kutsu(self.hass, kohde.split(".", 1)[0], "turn_on" if paalle else "turn_off", {"entity_id": kohde}, blocking=True, context=ctx)
        if not paalle:
            self.ajastukset.pop(kohde, None)

    def _himmea_haittaa(self, e):
        """Valo tai valoksi merkitty kytkin. Puhaltimen saa aina sammuttaa."""
        return self._on_valo(e) and not self._on_puhallin(e)

    @staticmethod
    def _himmenisi(t, kuva):
        """Sammuttaisiko tai himmentäisikö tilanne nyt palavan valon."""
        return t["tila"] == "off" or t["kirkkaus"] is not None and (kuva.get("kirkkaus") or 255) - t["kirkkaus"] > TV.KIRKKAUSVARA

    async def _aja_tilanne(self, tilanne, sis, musiikki, ctx):
        aani = self.hass.async_create_task(self._musiikkiin(lambda o: o.tilanne_aja(tilanne, musiikki))) if musiikki else None
        virhe = 0
        for dom, palv, data in sis:
            if palv == "turn_off" and self._himmea_haittaa(data["entity_id"]) and self._halytys():
                continue                            # hälytys alkoi kesken: loput valot jäävät palamaan
            try:
                await suojatut.kutsu(self.hass, dom, palv, data, blocking=True, context=ctx)
            except Exception:  # noqa: BLE001 – yksi vastaamaton laite ei jätä muita ohjaamatta
                virhe += 1
        syy = (await aani)[1] if aani is not None else None
        if virhe or syy:
            raise K.KohdeVirhe("osa_ei_vastannut" if virhe else syy, vaikutus=TV.EI_VASTANNUT if virhe else TV.TILANNE)

    def _tilanteen_tilat(self, eid):
        """Home Assistantin tilanteen omat tilat {laite: State} tai None (skripti tai integraation oma tilanne)."""
        return next((getattr(getattr(a, "scene_config", None), "states", None) for a in getattr(self.hass.data.get("scene"), "entities", None) or [] if a.entity_id == eid), None) if str(eid).startswith("scene.") else None

    def _tavoitettavat(self, kohde, vain=None):
        """Kohteen laitteiden tilat. `vain` = kokeilun laitteet, joiden entinen tila on tallessa."""
        l = [s for s in map(self.hass.states.get, self.kohteet(kohde)) if s is not None and s.state not in SULJETTU and (vain is None or s.entity_id in vain)]
        if not l:
            raise K.KohdeVirhe("laite_ei_tavoitettavissa")
        return l

    async def _huone_paalle_pois(self, kohde, teko, ctx=None, vain=None):
        """Huoneen valot. Vaihto sammuttaa kaikki, jos yksikin palaa. Palauttaa (laitteet, päälle)."""
        l = self._tavoitettavat(kohde, vain)
        paalle = not any(s.state == "on" for s in l) if teko == "vaihto" else teko == "paalle"
        idt = [s.entity_id for s in l]
        if paalle:
            for e in idt:
                self.ajastukset.pop(e, None)
        await suojatut.kutsu(self.hass, "light", "turn_on" if paalle else "turn_off", {"entity_id": idt}, blocking=True, context=ctx)
        if not paalle:                          # vasta komennon jälkeen: jos valo ei sammunut, sen ajastettu sammutus jää voimaan
            for e in idt:
                self.ajastukset.pop(e, None)
        return idt, paalle

    @callback
    def _pito(self, ev):
        """Kaukosäätimen pitkä painallus alkoi tai loppui. Mikä tahansa saman kaukosäätimen uusi tapahtuma päättää edellisen pidon."""
        v, ieee = V.tunnista(ev.data), str(ev.data.get("device_ieee") or "").lower()
        if v is None:
            return
        self._pohjassa = {k: x for k, x in self._pohjassa.items() if x["ieee"] != ieee}
        if v[1] == "pitka" and v[0] in ("ylos", "alas"):
            pito = {"ieee": ieee}
            for p in ("ylos", "alas"):          # säännön tunnus tulee parin ensimmäisestä painikkeesta
                self._pohjassa[K.tunnus({"ieee": ieee, "painike": p, "tapa": "pitka"})] = pito

    async def _himmennys(self, kohde, teko, tunnus, ctx=None, vain=None):
        """Lyhyt painallus = yksi porras. Pitkä painallus liukuu, kunnes painike vapautetaan. Palauttaa, onko valo päällä.
        Huoneessa säädetään palavia valoja. Jos kaikki ovat pois, kirkastus sytyttää ne himmeimpään portaaseen."""
        pito = self._pohjassa.get(tunnus)
        if pito is None:
            return await self._liuku(kohde, teko, tunnus, ctx, vain, None, {}, set())
        ctx, sammutetut, matkalla, alku = ctx or Context(), {}, set(), time.monotonic()         # sammutetut: valo → (konteksti, aika, oliko oma porras matkalla), None = hoidettu
        palanut = {s.entity_id for s in self._tavoitettavat(kohde, vain) if s.state == "on"}

        @callback
        def muuttui(ev):
            """🔴 Joku sammutti valon kesken liu’un. Matkalla ollut porraskomento voi vielä sytyttää sen, joten valo sammutetaan uudelleen (`_pida_sammuksissa`)."""
            eid, uusi, vanha = ev.data["entity_id"], ev.data["new_state"], ev.data["old_state"]
            if uusi is None or vanha is None or uusi.state == vanha.state:
                return
            if uusi.state == "off" and vanha.state == "on" and uusi.context.id != ctx.id and (eid in palanut or time.monotonic() - alku > K.LIUKU_SYTTYY_S):
                sammutetut[eid] = (uusi.context.id, time.monotonic(), eid in matkalla)
            elif uusi.state == "on" and (m := sammutetut.get(eid)):
                oma = m[2] or eid in matkalla or time.monotonic() - m[1] < K.LIUKU_KAIKU_S
                if not oma or uusi.context.user_id and uusi.context.id not in (ctx.id, m[0]):
                    sammutetut[eid] = None                          # sytytetty uudelleen sovelluksesta tai seinästä: jää palamaan

        lopeta = async_track_state_change_event(self.hass, self.kohteet(kohde), muuttui)
        try:
            return await self._liuku(kohde, teko, tunnus, ctx, vain, pito, sammutetut, matkalla)
        finally:
            lopeta()
            await self._pida_sammuksissa(sammutetut, ctx)

    async def _pida_sammuksissa(self, sammutetut, ctx):
        """Kesken liu’un sammutetut valot uudelleen pois. 🚨 Hälytyksen aikana valoihin ei kosketa."""
        idt = [e for e, c in sammutetut.items() if c is not None]
        for e in idt:
            sammutetut[e] = None
            self._portaat.pop(e, None)
        if idt and not self._halytys():
            await asyncio.gather(*(suojatut.kutsu(self.hass, "light", "turn_off", {"entity_id": e}, blocking=True, context=ctx) for e in idt), return_exceptions=True)

    async def _liuku(self, kohde, teko, tunnus, ctx, vain, pito, sammutetut, matkalla):
        alku, ennen, paalla = time.monotonic(), None, False
        while True:
            await self._pida_sammuksissa(sammutetut, ctx)           # huoneen muut valot liukuvat, sammutettu ei jää palamaan
            l = [s for s in self._tavoitettavat(kohde, vain) if self._himmenee(s)]
            if not l:
                raise K.KohdeVirhe("ei_himmenny")
            l = [s for s in l if s.entity_id not in sammutetut]
            if not l:
                return False                # joku sammutti valon kesken liu’un: ei sytytetä uudelleen
            palavat = [s for s in l if s.state == "on"]
            if ennen is not None and not palavat and time.monotonic() - alku > K.LIUKU_SYTTYY_S:
                return False
            l = palavat or l
            vali = max(K.LIUKU_S, K.LIUKU_VALO_S * len(l))          # monta valoa: harvemmin ja isommin, jottei Zigbee-verkko tukkeudu
            liuku = (min(K.PORRAS + 5, round(K.LIUKU * vali / K.LIUKU_S)), vali) if pito is not None else None
            matkalla.update(s.entity_id for s in l)
            try:
                paalla = any(await asyncio.gather(*(self._himmenna(s.entity_id, s, teko, ctx, liuku) for s in l)))
            finally:
                matkalla.clear()
            tasot = {s.entity_id: self._portaat.get(s.entity_id, (0, 0))[1] for s in l}
            if pito is None or not paalla or tasot == ennen or time.monotonic() - alku > K.LIUKU_ENINTAAN_S:
                return paalla
            ennen = tasot
            await asyncio.sleep(vali)
            if self._pohjassa.get(tunnus) is not pito:
                return paalla

    async def _himmenna(self, eid, s, teko, ctx=None, liuku=None):
        """Yksi porras. Palauttaa, onko valo päällä. Himmennys ei sammuta eikä sytytä valoa, kirkastus sytyttää pimeän valon himmeimpään portaaseen."""
        if not self._himmenee(s):
            raise K.KohdeVirhe("ei_himmenny")
        ylos, nyt, m = teko == "kirkkaammaksi", time.monotonic(), self._portaat.get(eid)
        if s.state != "on" and not ylos:
            return False
        taso = m[1] if m and nyt - m[0] < K.PORRAS_MUISTI_S else 0 if s.state != "on" else round((s.attributes.get("brightness") or 255) / 2.55)
        porras = liuku[0] if liuku else K.PORRAS          # liuku = (porras, porrasten väli)
        uusi = min(100, taso + porras) if ylos else max(min(taso, K.HIMMEIN), taso - porras)
        siirtyma = {"transition": liuku[1]} if liuku and int(s.attributes.get("supported_features") or 0) & 32 else {}
        await suojatut.kutsu(self.hass, "light", "turn_on", {"entity_id": eid, "brightness_pct": max(1, uusi), **siirtyma}, blocking=True, context=ctx)
        self._portaat[eid] = (nyt, max(1, uusi))
        return True

    # ── Toinen painallus palauttaa edellisen tilan ──────────────────────

    @staticmethod
    def _tilakuva(s):
        a = s.attributes
        vari = TV.VARIT.get(TV.varitila(a))
        return {"id": s.entity_id, "tila": s.state, "kirkkaus": a.get("brightness"), "teho": a.get("percentage"),
                **({"vari": [vari, list(a[vari]) if isinstance(a[vari], (list, tuple)) else a[vari]]} if vari and a.get(vari) is not None else {})}

    # ── Sammuta kaikki valot ────────────────────────────────────────────

    def _halytys(self):
        return self._laitteet().halytys() or self._palohalytys()

    async def _valoille(self, idt, tee, kuvat, ctx=None, raja=None):
        """Sama komento monelle valolle, muutama kerrallaan. Vastaamaton valo ei estä muita. Palauttaa vastaamattomat.
        🚨 Hälytys tarkistetaan juuri ennen jokaista komentoa. Jos se alkoi kesken, loput jäävät tekemättä ja jo annetut komennot kumotaan: paloturva sytyttää valot vain kerran."""
        portti, jaivat, annetut, kesken = asyncio.Semaphore(K.RINNAN), [], [], [False]

        async def yksi(e):
            async with portti:
                if kesken[0] or self._halytys():
                    kesken[0] = True
                    return
                annetut.append(e)
                try:
                    ok = await asyncio.wait_for(tee(e), raja or K.KOMENTO_S)
                except Exception:  # noqa: BLE001
                    ok = False
                if ok is False:
                    jaivat.append(e)

        await asyncio.gather(*(yksi(e) for e in idt))
        if kesken[0] or self._halytys():
            await asyncio.gather(*(self._halytysvalo(e, kuvat.get(e), ctx) for e in annetut), return_exceptions=True)
            raise K.KohdeVirhe("halytys_valot")
        return jaivat

    async def _halytysvalo(self, e, kuva, ctx):
        """Palohälytys valoineen: täysi kirkkaus. Muuten tämän painalluksen sammuttama valo palaa ennalleen. Muuhun valoon ei kosketa: hälytyksen oma automaatio on voinut sytyttää sen."""
        p = getattr(self.hass.data.get("klevra_paloturva"), "p", None)
        if getattr(p, "aktiivinen", False) and (getattr(p, "asetukset", None) or {}).get("valot") and e.startswith("light."):
            await asyncio.wait_for(suojatut.kutsu(self.hass, "light", "turn_on", {"entity_id": e, "brightness_pct": 100}, blocking=True, context=ctx), K.KOMENTO_S)
        elif kuva is not None and kuva["tila"] == "on":
            await asyncio.wait_for(self._palauta_laite(kuva), K.KOMENTO_S)

    async def _sammuta_kaikki(self, valot, tunnus, ctx=None):
        """Jokin alueen valo palaa → kaikki pois ja muistiin. Kaikki pois ja muisti voimassa → vain muistetut takaisin. Muuten ei mitään."""
        nyt, ennen = time.monotonic(), self._sammutettu.get(tunnus, -1e9)
        self._sammutettu[tunnus] = nyt          # myös ohitettu painallus siirtää rajaa: pohjassa toistuva painike ei sytytä valoja
        if nyt - ennen < K.SAMMUTA_TUPLA_S:
            return
        try:
            if self._halytys():
                raise K.KohdeVirhe("halytys_valot")       # 🚨 hälytyksen valoihin ei kosketa
            idt = self._valot(valot)
            tilat = [s for s in map(self.hass.states.get, idt) if s is not None and s.state not in SULJETTU]
            if not tilat:                       # valot ilman virtaa: musiikki pysähtyy silti
                if idt and valot.get("musiikki"):
                    await self._musiikki_pois(valot)
                raise K.KohdeVirhe("laite_ei_tavoitettavissa" if idt else "kohdetta_ei_loydy")
            mika, m = json.dumps(valot, sort_keys=True), self.ennen.get(tunnus)
            m = m if m is not None and m.get("mika") == mika and valot["palautus_min"] and 0 <= time.time() - m["aika"] <= valot["palautus_min"] * 60 else None
            palavat = [s for s in tilat if s.state == "on"]
            if palavat:
                aani = self.hass.async_create_task(self._musiikki_pois(valot)) if valot.get("musiikki") else None
                try:
                    await self._sammuta_palavat(palavat, valot, tunnus, mika, m, ctx)
                finally:
                    syy = await aani if aani is not None else None
                if syy:
                    raise K.KohdeVirhe(syy)
                return
            if self.ennen.pop(tunnus, None) is not None:
                await self._tallenna()          # muisti käytetään kerran, myös jos virta katkeaa kesken
            if m is None:                       # mitään ei palauteta: musiikki voi silti soida pimeässä
                if valot.get("musiikki") and (syy := await self._musiikki_pois(valot)):
                    raise K.KohdeVirhe(syy)
                return
            # Valo, jonka «Sammuta itsestään» -aika ehti täyttyä pimeänä, olisi jo sammunut: sitä ei sytytetä, ettei se jää palamaan.
            takaisin = {x["id"]: x for x in m["laitteet"] if x["id"] in idt and (x.get("ajastus") or {}).get("asti", 1e12) > time.time()}
            for e, x in takaisin.items():
                if x.get("ajastus"):
                    self.ajastukset[e] = x["ajastus"]       # «Sammuta itsestään» jatkuu alkuperäisellä määräajalla
            if takaisin:
                await self._tallenna()
            jaivat = list(takaisin)                 # hälytys voi keskeyttää: silloin yksikään ei ole varmasti syttynyt
            try:
                jaivat = await self._valoille(takaisin, lambda e: self._palauta_laite(takaisin[e]), {s.entity_id: self._tilakuva(s) for s in tilat}, ctx)
            finally:
                for e in jaivat:
                    if getattr(self.hass.states.get(e), "state", None) != "on":
                        self.ajastukset.pop(e, None)       # ei syttynyt: asukkaan myöhempi sytytys ei saa vanhaa määräaikaa
                if jaivat:
                    await self._tallenna()
            if jaivat:
                raise K.KohdeVirhe("valo_ei_vastannut")
        finally:
            self._sammutettu[tunnus] = time.monotonic()

    async def _musiikki_pois(self, valot):
        """«Pysäytä myös musiikki»: kaiuttimet samoista huoneista kuin valot. Palauttaa syyn, jos jokin jäi soimaan."""
        async def tee(o):
            await o.musiikki_pois(None if valot["huoneet"] is None else [e for e in o._soivat() if (a := self._alue(e)) is not None and a.id in valot["huoneet"]])
        return (await self._musiikkiin(tee))[1]

    async def _sammuta_palavat(self, palavat, valot, tunnus, mika, m, ctx):
        """Muisti levylle ja sitten komennot. Valo, joka ei totellut edellistä sammutusta, yritetään uudelleen: muiden muisti säilyy."""
        jumissa = m is not None and {s.entity_id for s in palavat} <= {x["id"] for x in m["laitteet"]}
        self.ennen.pop(tunnus, None)
        if jumissa:
            self.ennen[tunnus] = m
        elif valot["palautus_min"]:
            self.ennen[tunnus] = {"aika": time.time(), "mika": mika, "odotettu": {}, "sammutus": True,
                                  "laitteet": [{**self._tilakuva(s), **({"ajastus": dict(self.ajastukset[s.entity_id])} if s.entity_id in self.ajastukset else {})} for s in palavat]}
            self.ennen = dict(list(self.ennen.items())[-TULOKSIA:])
        await self._tallenna()                  # 🔴 levyllä ennen ensimmäistä komentoa

        async def pois(e):
            await suojatut.kutsu(self.hass, e.split(".", 1)[0], "turn_off", {"entity_id": e}, blocking=True, context=ctx)

        ajat = {s.entity_id: dict(self.ajastukset[s.entity_id]) for s in palavat if s.entity_id in self.ajastukset}
        try:
            jaivat = await self._valoille([s.entity_id for s in palavat], pois, {s.entity_id: self._tilakuva(s) for s in palavat}, ctx)
        except K.KohdeVirhe:
            self.ajastukset.update({e: a for e, a in ajat.items() if getattr(self.hass.states.get(e), "state", None) == "on"})
            self.ennen.pop(tunnus, None)           # hälytys keskeytti ja valot palautettiin: seuraava painallus ei sytytä mitään vanhasta muistista
            await self._tallenna()
            raise
        for s in palavat:
            if s.entity_id not in jaivat:
                self.ajastukset.pop(s.entity_id, None)
        if jaivat:
            raise K.KohdeVirhe("valo_ei_vastannut", kohde=jaivat[0])

    @callback
    def _muistissa(self, data):
        e = data.get("entity_id")
        return any(m.get("sammutus") and any(x["id"] == e for x in m["laitteet"]) for m in self.ennen.values())

    @callback
    def _valo_syttyi(self, ev):
        """Joku muu sytytti muistissa olevan valon: se ei ole enää tämän painikkeen sammuttama, joten painike ei sytytä sitä myöhemmin."""
        v, u, e = ev.data.get("old_state"), ev.data.get("new_state"), ev.data["entity_id"]
        if v is None or u is None or v.state != "off" or u.state != "on":
            return
        for t, m in list(self.ennen.items()):
            if m.get("sammutus") and time.time() - m["aika"] > K.KUITTAUS_S and any(x["id"] == e for x in m["laitteet"]):
                m["laitteet"] = [x for x in m["laitteet"] if x["id"] != e]
                if not m["laitteet"]:
                    self.ennen.pop(t)
        self.hass.async_create_task(self._tallenna())

    async def _muista_edellinen(self, tunnus, laitteet, mika, tav):
        """Valojen, pistorasioiden ja puhaltimien tila ennen tilannetta. Musiikki ei kuulu tähän (`_toinen_painallus`). 🔴 Levyllä ennen ensimmäistä komentoa."""
        kuvat, vanha = {}, self.ennen.pop(tunnus, None) or {}
        jumissa = {x["id"]: x for x in vanha.get("laitteet") or [] if (vanha.get("kesken") or {}).get(x["id"]) is not None} if vanha.get("mika") == mika else {}
        for _p, e in laitteet:
            s = self.hass.states.get(e)
            if e.split(".", 1)[0] not in PALAUTUVAT or e in kuvat:
                continue
            if e in jumissa and (s is None or s.state in (*SULJETTU, vanha["kesken"][e])):
                kuvat[e] = jumissa[e]           # valo ei totellut edellistä palautusta: sen nykyinen tila ei ole asukkaan valinta
            elif s is not None and s.state not in SULJETTU:
                kuvat[e] = self._tilakuva(s)
        if kuvat:
            self.ennen[tunnus] = {"aika": time.time(), "mika": mika, "kohteet": sorted(tav), "laitteet": [] if TV.oma_tila(tav, list(kuvat.values())) else list(kuvat.values())}
            self.ennen = dict(list(self.ennen.items())[-TULOKSIA:])
        await self._tallenna()

    def _on_valo(self, e):
        return e.startswith("light.") or e in self._valoksi()

    async def _varmista(self, tunnus, tav, alku, edellinen, skripti=False):
        """Tottelivatko laitteet tilannetta? Vaiti jäänyttä valoa yritetään kerran uudelleen, ja se jää muistiin: seuraava painallus ei jää odottamaan sitä.
        🔴 Laite, jonka tila vaihtui ajon alettua, on vastannut: asukkaan sammuttamaa valoa ei sytytetä. Kytkimelle tai puhaltimelle ei koskaan toista komentoa: impulssi kumoaisi itsensä.
        Skripti voi ohjata laitteita omilla viiveillään, joten sen valoihin ei kosketa."""
        def perilla(e):
            return getattr(self.hass.states.get(e), "state", None) == tav[e]["tila"]

        async def saapui(idt):
            loppu, vaiti = time.monotonic() + VASTAUS_S, set(idt)
            while vaiti := {e for e in vaiti if not perilla(e) and ((s := self.hass.states.get(e)) is None or s.state in SULJETTU or s.last_changed < alku)}:
                if time.monotonic() > loppu:
                    break
                await asyncio.sleep(0.05)
            if (m := self.ennen.get(tunnus)) is not None:       # itsestään sammuva kytkin ei kerro, onko tilanne voimassa
                m["saavutettu"], m["vaiti"] = True, sorted(vaiti | {e for e in tav if not self._on_valo(e) and not perilla(e)})
            return vaiti

        vaiti = await saapui(tav)
        valot = {e for e in vaiti if self._on_valo(e)}
        if valot and not skripti and not self._halytys():
            await asyncio.gather(*(self._palauta_laite({"id": e, "tila": tav[e]["tila"], "kirkkaus": tav[e]["kirkkaus"], "vari": tav[e]["vari"]}, True) for e in valot))
            vaiti = await saapui(vaiti)
        uusin = self.tulokset.get(tunnus)
        if vaiti and not skripti and uusin is not None and uusin is not edellinen and uusin.get("vaikutus") == TV.TILANNE:
            uusin.update(self._syy(K.KohdeVirhe("osa_ei_vastannut", kohde=min(vaiti), vaikutus=TV.EI_VASTANNUT)))
            _LOGGER.info("Klevra: painikkeen %s tilanne: %d laitetta ei vastannut", tunnus, len(vaiti))
        self._varmistus.pop(tunnus, None)
        await self._tallenna()

    async def _toinen_painallus(self, tunnus, tilanne, mika, musiikki, palauta, tav, ctx=None):
        """Mitä painallus teki (palautus tai sammutus), jos tilanne oli voimassa. None = aja tilanne."""
        pysaytys = self.hass.async_create_task(self._musiikkiin(lambda o: o.tilanne_pysayta(tilanne))) if musiikki and musiikki.get("uudelleen") else None
        vaikutus, m = None, self._oma_ajo(tunnus, mika)
        try:
            if palauta and (m is not None or not musiikki or pysaytys is not None and (await asyncio.shield(pysaytys))[0]):       # valot olivat päällä jo ennen tilannetta: musiikki puuttuu, joten tilanne ajetaan
                vaikutus = await self._peru_tilanne(tunnus, m, tav, ctx)
        finally:
            hiljeni, syy = await pysaytys if pysaytys is not None else (False, None)
        if syy == "musiikki_ei_pysahtynyt":
            raise K.KohdeVirhe(syy, vaikutus=TV.EI_VASTANNUT)
        return vaikutus or (TV.SAMMUTUS if hiljeni else None)

    def _oma_ajo(self, tunnus, mika):
        """Tämän painikkeen muisti, jos se on samasta tilanteesta eikä liian vanha."""
        m = self.ennen.get(tunnus)
        return m if m is not None and m.get("mika") == mika and 0 <= time.time() - m["aika"] < K.PALAUTA_S else None

    async def _peru_tilanne(self, tunnus, m, tav, ctx=None):
        """Tilanne on voimassa → edellinen tila takaisin. Jos se ei muuttaisi mitään tai sitä ei tunneta → tilanteen sytyttämät valot pois. None = tilanne ei ole voimassa."""
        heti = m is not None and not m.get("saavutettu") and time.time() - m["aika"] < K.PALAUTA_HETI_S
        if not TV.voimassa(tav, self.hass.states.get, m, heti):
            return None
        kuvat = {x["id"]: x for x in m["laitteet"]} if m is not None else {}
        nyt = {s.entity_id: self._tilakuva(s) for s in map(self.hass.states.get, {*kuvat, *tav}) if s is not None and s.state not in SULJETTU}
        jumissa = (m or {}).get("kesken") or {}

        def nykyinen(e):
            """Laitteen tila nyt palautuksen vertailuun, tai None, jos palautus ei koske siihen."""
            n = nyt.get(e)
            if n is None or e in jumissa or self._ei_palauteta(kuvat[e]):
                return None
            if heti and (t := tav.get(e)) is not None:          # valo ei ole ehkä vielä kertonut uutta tilaansa
                n = {**n, "tila": t["tila"], **({"kirkkaus": t["kirkkaus"]} if t["kirkkaus"] is not None else {})}
            return n

        verrattavat = [(kuvat[e], n) for e in kuvat if (n := nykyinen(e)) is not None]
        if TV.palautus_nakyy([k for k, _n in verrattavat], [n for _k, n in verrattavat], sum(t["tila"] == "on" and e in nyt for e, t in tav.items())):
            vaikutus, tehtavat = TV.PALAUTUS, kuvat
        else:
            idt = [e for e, t in tav.items() if t["tila"] == "on" and e in nyt and (heti or nyt[e]["tila"] == "on")]
            idt = [e for e in idt if self._on_valo(e)] or idt
            vaikutus, tehtavat = TV.SAMMUTUS, {e: {"id": e, "tila": "off"} for e in idt}
        if not tehtavat:
            return None                             # tilanne vain sammuttaa eikä edellistä tilaa tunneta

        async def takaisin(e):
            for kerta in range(2 if self._on_valo(e) else 1):       # vastaamatonta valoa yritetään kerran uudelleen
                if await self._palauta_laite(tehtavat[e], heti or kerta > 0) and (self._ei_palauteta(tehtavat[e]) or await self._perilla(tehtavat[e])):
                    return True
            return False

        # 🚨 Hälytyksen aikana valoihin ei kosketa, ja kesken alkanut hälytys kumoaa jo annetut komennot (`_valoille`)
        jaivat = await self._valoille(tehtavat, takaisin, nyt, ctx, raja=2 * K.KOMENTO_S + 2)
        if jaivat and vaikutus == TV.PALAUTUS:      # 🔴 muisti säilyy, kunnes palautus on tehty
            m["kesken"] = {e: getattr(self.hass.states.get(e), "state", "unavailable") for e in jaivat}
        else:
            self.ennen.pop(tunnus, None)
        await self._tallenna()
        if jaivat:
            raise K.KohdeVirhe("osa_ei_vastannut", kohde=jaivat[0], vaikutus=TV.EI_VASTANNUT)
        return vaikutus

    def _ei_palauteta(self, x):
        """Laite, johon `_palauta_laite` ei koske: kielletty, tai puhallin palohälytyksen aikana."""
        return self.kielletty(x["id"]) or (x["tila"] == "on" and self._on_puhallin(x["id"]) and self._palohalytys())

    async def _perilla(self, x):
        """Onko laite pyydetyssä tilassa. Kirkkautta odotetaan hetki, mutta se ei ratkaise: valo voi pyöristää sen tai olla tukematta sitä."""
        loppu = time.monotonic() + min(1.0, VASTAUS_S)
        while (s := self.hass.states.get(x["id"])) is not None and s.state == x["tila"]:
            if x["tila"] != "on" or not TV.kirkkaus_eri(x.get("kirkkaus"), s.attributes.get("brightness")) or time.monotonic() > loppu:
                return True
            await asyncio.sleep(0.05)
        return False

    # ── Sammutus itsestään ──────────────────────────────────────────────

    @callback
    def _oma(self, data):
        return data.get("entity_id") in self.ajastukset

    @callback
    def _muuttui(self, ev):
        """Laite sammui muualta: ajastus loppuu, joten uusi käynnistys on asukkaan oma. Yhteyden katkeaminen ei ole sammutus,
        mutta sen jälkeen ei tiedetä varmasti, onko joku ohjannut laitetta. Sama koskee säätöä päällä ollessa (kirkkaus, puhaltimen teho), myös laitteen omasta napista."""
        v, u, eid = ev.data.get("old_state"), ev.data.get("new_state"), ev.data["entity_id"]
        if u is not None and u.state == "off" and v is not None and v.state == "on":
            self.ajastukset.pop(eid, None)
            self.hass.async_create_task(self._tallenna())
        elif (u is None or u.state in SULJETTU or (v is not None and v.state == "on" and (u.context.user_id or any(v.attributes.get(n) != u.attributes.get(n) for n in ("brightness", "percentage"))))) and not self.ajastukset[eid].get("epavarma"):
            self.ajastukset[eid]["epavarma"] = True
            self.hass.async_create_task(self._tallenna())

    def _puhallin(self, eid):
        p = self.hass.data.get("klevra_puhaltimet")
        return next((pid for pid, r in (p.data if p is not None else {}).items() if r["puhallin"] == eid and r.get("kosteus")), None)

    def _on_puhallin(self, eid):
        p = self.hass.data.get("klevra_puhaltimet")
        return eid.startswith("fan.") or any(r["puhallin"] == eid for r in (p.data if p is not None else {}).values())

    async def _tick(self, _x=None):
        if self._ajossa:
            return
        self._ajossa = True
        try:
            nyt, muuttui = time.time(), False
            if self.koe is not None and self.koe["kesken"] and nyt >= self.koe["asti"]:
                await self.kokeile_lopeta()
            elif self.palautus and nyt >= self.palautus.get("asti", 0):
                await self._palauta()
            kokeessa = {x["id"] for x in self.palautus.get("laitteet") or []} | (set(self.koe["laitteet"]) if self.koe is not None and self.koe["kesken"] else set())
            for eid, a in list(self.ajastukset.items()):
                if eid in kokeessa or nyt < a["asti"] or nyt - a.get("yritetty", 0) < K.YRITYS_S:
                    continue
                muuttui |= await self._sammuta(eid, a, nyt)
            if muuttui:
                await self._tallenna()
        except Exception:  # noqa: BLE001
            _LOGGER.exception("kytkinkohteet: kierros epäonnistui")
        finally:
            self._ajossa = False

    async def _sammuta(self, eid, a, nyt):
        """Määräaika täyttyi. True, jos ajastus muuttui."""
        s, pitka = self.hass.states.get(eid), nyt - a["asti"] > K.LUOVU_S
        if s is not None and s.state == "off":
            return self.ajastukset.pop(eid, None) is not None
        if pitka and (a.get("kaynnistys") != self._kaynnistys or a.get("epavarma")):
            return self._jai_paalle(eid, a)         # pitkän katkon jälkeen ei tiedetä, kenen sytyttämä laite on: ei sammuteta (päätös 29.12.2026)
        if s is None or s.state in SULJETTU:
            return False                    # laite tai integraatio ei ole vielä palannut
        if self._laitteet().halytys() and not self._on_puhallin(eid):
            return False                    # 🚨 hälytyksen aikana valoja ei sammuteta
        if self.kielletty(eid):
            return self._jai_paalle(eid, a) if pitka else False     # ryhmän jäsen voi puuttua vielä käynnistyksessä: ei ohjata, mutta yritetään myöhemmin
        pid, puhaltimet = self._puhallin(eid), self.hass.data.get("klevra_puhaltimet")
        if pid is not None:
            if puhaltimet.ajastus_ohi(pid, a.get("jatkaa") is True):
                _LOGGER.info("Klevra: %s jää päälle, koska kosteusohjaus tarvitsee sitä", eid)
                return self.ajastukset.pop(eid, None) is not None
        a["yritetty"] = nyt
        try:
            if pid is not None:
                await puhaltimet._ohjaa(pid, False)
            else:
                await suojatut.kutsu(self.hass, eid.split(".", 1)[0], "turn_off", {"entity_id": eid}, blocking=True)
        except Exception as e:  # noqa: BLE001 – yritetään minuutin päästä uudelleen
            _LOGGER.warning("Klevra: ajastettu sammutus ei onnistunut (%s)", type(e).__name__)
        return True

    def _jai_paalle(self, eid, a):
        """Ajastettu sammutus jäi tekemättä: laite jää päälle, ja se näkyy säännön tuloksessa ja Home Assistantin lokikirjassa."""
        self.ajastukset.pop(eid, None)
        self.tulokset[a.get("saanto") or eid] = {"aika": int(time.time()), "teko": "sammutus", "ok": False, "syy": "sammutus_jai"}
        self.hass.bus.async_fire("logbook_entry", {"name": self._nimi(eid), "message": "jäi päälle: ajastettua sammutusta ei voitu tehdä ajoissa", "domain": "klevra", "entity_id": eid})
        _LOGGER.warning("Klevra: painikkeen ajastettu sammutus jäi tekemättä, koska sitä ei voitu tehdä ajoissa (%s)", eid)
        return True

    # ── Kokeile ─────────────────────────────────────────────────────────

    def _koepurku_pois(self):
        if self._koepurku:
            for p in self._koepurku:
                p()
        self._koepurku = None

    async def kokeile(self, s, tilanne=None, samat=()):
        """Sääntö minuutiksi kokeeseen. Vain yksi kerrallaan: uusi kokeilu päättää vanhan ja palauttaa laitteen. `samat` = saman painikkeen säännöt, jotka odottavat kokeilun ajan."""
        await self.kokeile_lopeta()
        self.tarkista_saanto(s, tilanne if s["tilanne"] is not None else None)
        laite = s["kohde"] if s["kohde"] and s["kohde"].split(".", 1)[0] in (*K.LAITTEET, K.ALUE) else None
        laitteet = [x.entity_id for x in self._tavoitettavat(laite)] if laite else []
        nyt = time.time()
        self.koe = {"id": uuid.uuid4().hex[:12], "saanto": s, "laite": laite, "laitteet": laitteet, "alkoi": int(nyt), "asti": nyt + K.KOKEILU_S, "kesken": True, "muu": None, "samat": set(samat),
                    "painikkeet": [{"teko": x["teko"], "kuultu": None, "tulos": None, "syy": None} for x in s["laukaisimet"]]}
        kuunnellut = [x["entity_id"] for x in s["laukaisimet"] if x.get("entity_id")]
        purut = [self.hass.bus.async_listen("zha_event", self._koe_zha)]
        if kuunnellut:
            purut.append(self.hass.bus.async_listen(EVENT_STATE_CHANGED, self._koe_tapahtuma, event_filter=callback(lambda d: d.get("entity_id") in kuunnellut)))
        self._koepurku = purut
        return self.koe_ulos()

    def koe_ulos(self):
        k = self.koe
        if k is None:
            return None
        if k["kesken"] and time.time() >= k["asti"]:
            self.hass.async_create_task(self.kokeile_lopeta())
        return {"id": k["id"], "kesken": k["kesken"] and time.time() < k["asti"], "jaljella_s": max(0, round(k["asti"] - time.time())) if k["kesken"] else 0,
                "painikkeet": [dict(p) for p in k["painikkeet"]], "muu": k["muu"], "ajetaan": k["laite"] is not None}

    @callback
    def _koe_zha(self, ev):
        k, p = self.koe, KK.zha_painallus(ev.data)
        if k is None or not k["kesken"]:
            return
        d = ev.data
        for i, x in enumerate(k["saanto"]["laukaisimet"]):
            if x.get("ieee") == str(d.get("device_ieee") or "").lower():
                if x.get("painike") and O.NAPPI.fullmatch(x["painike"]):
                    if O.osuu(x, d):
                        return self._koe_kuultu(i)
                    if p is not None and p["tapa"] != "vapautus" and not any(O.osuu(y, d) for y in k["saanto"]["laukaisimet"]):
                        k["muu"] = {"kanava": p["kanava"], "tapa": p["tapa"], "komento": str(d.get("command"))[:40]}
                    continue
                if x.get("painike"):
                    v = V.tunnista(d)
                    if v == (x["painike"], x["tapa"]):
                        return self._koe_kuultu(i)
                    if v and v[1] != "vapautus" and not any((y.get("painike"), y.get("tapa")) == v for y in k["saanto"]["laukaisimet"]):
                        k["muu"] = {"painike": v[0], "tapa": v[1]}
                    continue
                if p is None:
                    continue
                if x["kanava"] == d.get("endpoint_id") and x["komento"] == d.get("command"):
                    return self._koe_kuultu(i)
                if not any(y.get("ieee") == x["ieee"] and y["kanava"] == d.get("endpoint_id") and y["komento"] == d.get("command") for y in k["saanto"]["laukaisimet"]):
                    k["muu"] = {"kanava": p["kanava"], "tapa": p["tapa"], "komento": str(d.get("command"))[:40]}

    @callback
    def _koe_tapahtuma(self, ev):
        k, v, u = self.koe, ev.data.get("old_state"), ev.data.get("new_state")
        if k is None or not k["kesken"] or v is None or u is None or v.state == "unavailable" or u.state in SULJETTU or v.state == u.state:
            return
        for i, x in enumerate(k["saanto"]["laukaisimet"]):
            if x.get("entity_id") == ev.data["entity_id"] and x["tyyppi"] in (None, u.attributes.get("event_type")):
                return self._koe_kuultu(i)

    @callback
    def _koe_kuultu(self, i):
        k = self.koe
        p, nyt = k["painikkeet"][i], time.time()
        if p["kuultu"] is not None and nyt - p["kuultu"] < K.TUPLA_S:
            return
        p["kuultu"], k["muu"] = nyt, None
        if k["laite"] is None:
            p["tulos"] = "kuultu"           # tilannetta ei ajeta kokeessa: sen vaikutusta ei voi palauttaa
            return
        p["tulos"] = "ajossa"
        self.hass.async_create_task(self._koe_ohjaa(k, p))

    async def _odota(self, eid, paalle):
        loppu = time.monotonic() + VASTAUS_S
        while (u := self.hass.states.get(eid)) is None or u.state != ("on" if paalle else "off"):
            if time.monotonic() > loppu:
                return False
            await asyncio.sleep(0.05)
        return True

    async def _koe_ohjaa(self, k, p):
        eid = k["laite"]
        async with self._lukot.setdefault(eid, asyncio.Lock()):
            if not k["kesken"]:
                return
            try:
                self.tarkista(eid)
                tilat = self._tavoitettavat(eid, k["laitteet"])
                laitteet = self.palautus.get("laitteet") or []
                uudet = [s for s in tilat if not any(x["id"] == s.entity_id for x in laitteet)]       # aiemman kokeilun laite voi odottaa vielä palautusta
                if uudet:
                    kuvat = [{**self._tilakuva(s), **({"ajastus": dict(self.ajastukset[s.entity_id])} if self.ajastukset.get(s.entity_id) else {})} for s in uudet]
                    self.palautus = {"asti": self.palautus.get("asti", k["asti"]), "laitteet": [*laitteet, *kuvat]}
                    await self._tallenna()      # 🔴 ennen ensimmäistä komentoa
                s, odotettavat = tilat[0], [eid]
                paalle = s.state != "on" if p["teko"] == "vaihto" else p["teko"] == "paalle"
                if paalle and self._on_puhallin(eid) and self._palohalytys():
                    raise K.KohdeVirhe("palohalytys")
                if p["teko"] in K.HIMMENNYS:
                    paalle = await self._himmennys(eid, p["teko"], k["saanto"]["tunnus"], vain=k["laitteet"])
                    odotettavat = [] if eid.startswith(K.ALUE + ".") else odotettavat       # huoneessa osa valoista voi olla pois
                elif eid.startswith(K.ALUE + "."):
                    odotettavat, paalle = await self._huone_paalle_pois(eid, p["teko"], vain=k["laitteet"])
                else:
                    await suojatut.kutsu(self.hass, eid.split(".", 1)[0], "turn_on" if paalle else "turn_off", {"entity_id": eid}, blocking=True)
                if not all([await self._odota(e, paalle) for e in odotettavat]):
                    raise K.KohdeVirhe("laite_ei_vastannut")
                p["tulos"], p["syy"] = "paalla" if paalle else "pois", None
            except K.KohdeVirhe as e:
                p["tulos"], p["syy"] = "virhe", str(e)
            except Exception:  # noqa: BLE001
                p["tulos"], p["syy"] = "virhe", "laite_ei_vastannut"

    async def kokeile_lopeta(self, tunnus=None):
        if self.koe is not None and (tunnus is None or tunnus == self.koe["id"]):
            k = self.koe
            k["kesken"] = False
            self._koepurku_pois()
            self._pohjassa.pop(k["saanto"]["tunnus"], None)         # painike voi olla yhä pohjassa: liuku loppuu ennen palautusta
            if k["laite"] and k["laite"].startswith(K.ALUE + "."):
                async with self._lukot.setdefault(k["laite"], asyncio.Lock()):      # `_palauta` lukitsee yksittäiset valot, ei huonetta
                    await self._palauta()
            else:
                await self._palauta()
        return self.koe_ulos()

    async def _palauta(self):
        """Kokeilun laite entiseen tilaansa. Laite, joka ei ole tavoitettavissa, odottaa seuraavaa kierrosta."""
        kesken = self.koe["laitteet"] if self.koe is not None and self.koe["kesken"] else ()     # käynnissä olevan kokeilun laite palautetaan vasta sen lopuksi
        for x in [x for x in self.palautus.get("laitteet") or [] if x["id"] not in kesken]:
            async with self._lukot.setdefault(x["id"], asyncio.Lock()):
                if not await self._palauta_laite(x):
                    x.setdefault("alkoi", time.time())
                    if time.time() - x["alkoi"] <= P.PALAUTUS_YRITYS_S:
                        continue
                if x.get("ajastus"):
                    self.ajastukset.setdefault(x["id"], x["ajastus"])       # «Sammuta itsestään» jatkuu alkuperäisellä määräajalla
                self.palautus["laitteet"] = [y for y in self.palautus.get("laitteet") or [] if y is not x]
        self.palautus = {"asti": 0, "laitteet": self.palautus["laitteet"]} if self.palautus.get("laitteet") else {}
        await self._tallenna()

    async def _palauta_laite(self, x, pakota=False):
        """True, kun laite on entisessä tilassaan tai sitä ei saa ohjata. False = yritä uudelleen."""
        eid = x["id"]
        s = self.hass.states.get(eid)
        if s is None or s.state in SULJETTU:
            return False
        if self.kielletty(eid):
            return True
        dom, paalle, data = eid.split(".", 1)[0], x["tila"] == "on", {"entity_id": eid}
        if paalle and self._on_puhallin(eid) and self._palohalytys():
            return True
        if paalle and dom == "light" and x.get("kirkkaus"):
            data["brightness"] = x["kirkkaus"]
        if paalle and dom == "light" and x.get("vari"):
            data[x["vari"][0]] = x["vari"][1]
        if paalle and dom == "fan" and x.get("teho") and int(s.attributes.get("supported_features") or 0) & 1:
            data["percentage"] = x["teho"]
        if pakota or (s.state == "on") != paalle or len(data) > 1:
            try:
                await suojatut.kutsu(self.hass, dom, "turn_on" if paalle else "turn_off", data, blocking=True)
                await self._odota(eid, paalle)      # puhaltimen ohjaus ei saa luulla palautusta asukkaan teoksi
            except Exception as e:  # noqa: BLE001
                _LOGGER.warning("Klevra: kokeilun palautus ei onnistunut (%s)", type(e).__name__)
                return False
        return True

    # ── Sovelluksen tilanteet ───────────────────────────────────────────

    async def aseta_tilanne(self, tunnus, tilanne):
        """Painikkeen ajaman tilanteen sisältö: tallennetaan ennen automaatiota ja päivitetään, kun asukas muuttaa tilannetta. Kielletty sisältö ei tallennu."""
        self.tarkista(tilanne=tilanne)
        m = self._musiikki(tilanne)
        self.tilanteet[str(tunnus)] = {"nimi": str(tilanne.get("nimi") or "")[:60], "toiminnot": tilanne["toiminnot"], **({"musiikki": m} if m else {})}
        await self._tallenna()

    async def poista_tilanne(self, tunnus):
        if self.tilanteet.pop(str(tunnus), None) is not None:
            await self._tallenna()

    async def siivoa(self, saannot):
        """Poistettujen sääntöjen tulokset ja tilanteet pois. Jos säännöstä poistettiin aika, sen kesken oleva ajastus perutaan; muutettu aika koskee seuraavaa käynnistystä."""
        ajattomat = {(s["tunnus"], s.get("kohde")) for s in saannot if not s.get("sammuu_min")}
        self.ajastukset = {e: a for e, a in self.ajastukset.items() if (a.get("saanto"), e) not in ajattomat}
        for m in self.ennen.values():              # myös sammutetun valon muistissa oleva ajastus
            for x in m["laitteet"]:
                if ((x.get("ajastus") or {}).get("saanto"), x["id"]) in ajattomat:
                    x.pop("ajastus")
        t, r = {s["tunnus"] for s in saannot}, {str(s.get("tilanne")) for s in saannot}
        self.tulokset = {k: v for k, v in self.tulokset.items() if k in t}
        self.tilanteet = {k: v for k, v in self.tilanteet.items() if k in r}
        self.ennen = {k: v for k, v in self.ennen.items() if any(s["tunnus"] == k and (s.get("palauta") or (s.get("valot") or {}).get("palautus_min")) for s in saannot)}
        await self._tallenna()
