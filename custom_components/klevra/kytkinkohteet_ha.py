"""🔘 Kytkimen kohteet kotona (lisäosa 1.174.0). Säännöt: kytkinkohteet.py. Automaatiot kirjoittaa hallinta.py.

· Palvelu `klevra.kytkinkohde` on automaation ainoa toiminto. Se tarkistaa kiellot joka painalluksella ja ohjaa kohdetta.
· «Sammuta itsestään»: määräaika on levyllä ENNEN käynnistystä, joten sammutus tehdään myös Home Assistantin uudelleenkäynnistyksen jälkeen.
· Kokeile: minuutin kuuntelu omalla kuuntelijalla. Laite palaa entiseen tilaansa, ja palautus on levyllä ennen ensimmäistä komentoa. Tilannetta ei ajeta.
🔴 Ei koskaan lukkoa, ovea, kiuasta, lämmitystä, venttiiliä, laturia, hälytintä, liettä eikä kylmälaitetta: sama sanalista kuin Kotona/Poissa-laitteilla.
🔴 Skriptin ja tilanteen sisältö luetaan. Jos sitä ei voi lukea, sitä ei voi valita eikä ajaa."""
from __future__ import annotations

import asyncio
import logging
import time
import uuid
from datetime import timedelta

from homeassistant.const import EVENT_HOMEASSISTANT_STARTED, EVENT_STATE_CHANGED
from homeassistant.core import callback
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.storage import Store

from . import kytkinkohteet as K, kytkinkuuntelu as KK, poissalaitteet as P, suojatut, viisinappi as V

_LOGGER = logging.getLogger(__name__)
AVAIN, hae = K.AVAIN, K.hae
RYTMI_S = 10
VASTAUS_S = 5.0
SULJETTU = ("unavailable", "unknown")
TULOKSIA = 100


class KytkinKohteet:
    def __init__(self, hass):
        self.hass = hass
        self._varasto = Store(hass, 1, "klevra.kytkinkohteet")
        self.ajastukset = {}        # laite → {asti, jatkaa, saanto, yritetty, kaynnistys, epavarma}
        self.palautus = {}          # kokeilun palautus: {asti, laitteet: [{id, tila, kirkkaus, teho, ajastus, alkoi}]}
        self.tilanteet = {}         # sovelluksen tilanteet, joita jokin painike ajaa: tunnus → {nimi, toiminnot}
        self.tulokset = {}          # sääntö → viimeisin painallus {aika, ok, syy, kohde}
        self.koe = None
        self._kaynnistys = uuid.uuid4().hex     # ajastus tietää, onko Klevra seurannut laitetta koko ajan
        self._viimeksi = {}
        self._portaat = {}          # valo → (aika, prosentti): nopeat painallukset kertyvät, vaikka valon tila tulee myöhässä
        self._purut, self._lukot, self._koepurku = [], {}, None
        self._ajossa = False

    # ── Elinkaari ───────────────────────────────────────────────────────

    async def kaynnista(self):
        from .const import DOMAIN

        d = await self._varasto.async_load() or {}
        for k in ("ajastukset", "palautus", "tilanteet", "tulokset"):
            if isinstance(d.get(k), dict):
                setattr(self, k, d[k])
        if self.palautus:
            self.palautus["asti"] = 0           # kokeilu katkesi uudelleenkäynnistykseen: palautus heti
        self.hass.services.async_register(DOMAIN, K.PALVELU, self._palvelu)
        self._purut = [self.hass.bus.async_listen(EVENT_STATE_CHANGED, self._muuttui, event_filter=self._oma), async_track_time_interval(self.hass, self._tick, timedelta(seconds=RYTMI_S))]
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
        self._purut = []
        self._koepurku_pois()

    async def _tallenna(self):
        await self._varasto.async_save({"ajastukset": self.ajastukset, "palautus": self.palautus, "tilanteet": self.tilanteet, "tulokset": self.tulokset})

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
            tilat = next((getattr(getattr(a, "scene_config", None), "states", None) for a in getattr(self.hass.data.get("scene"), "entities", None) or [] if a.entity_id == eid), None)
            if not isinstance(tilat, dict) or not tilat:
                raise K.KohdeVirhe("sisalto_ei_luettavissa")        # integraation oma tilanne (esim. Hue) ei kerro laitteitaan
            for e, t in tilat.items():
                self._tarkista_kohde("turn_off" if getattr(t, "state", None) == "off" else "turn_on", e, releet, valoksi, polku, ulos)
            return ulos
        for p, e in K.sisalto(s._askeleet("script", eid), s._tarkenna):
            self._tarkista_kohde(p, e, releet, valoksi, polku, ulos)
        return ulos

    def _tilanne(self, t, releet, valoksi):
        """Sovelluksen tilanne {nimi, toiminnot} → [(domain, palvelu, data)]. Jokainen toiminto tarkistetaan, eikä mitään jätetä hiljaa pois."""
        from .skeneajastus import SkeneVirhe, puhdista, suunnittele

        try:
            t = puhdista([{**(t if isinstance(t, dict) else {}), "id": "x", "paivat": [0], "alku": {"laji": "kello", "kello": "00:00"}, "loppu": None, "ohita": []}])[0]
        except (SkeneVirhe, TypeError, ValueError):
            raise K.KohdeVirhe("sisalto_ei_luettavissa") from None
        kutsut, ohitetut = suunnittele(t["toiminnot"], set())
        if ohitetut or not kutsut:
            raise K.KohdeVirhe("sisalto_kielletty" if ohitetut else "sisalto_ei_luettavissa", kohde=ohitetut[0][0] if ohitetut else None)
        for _d, p, data in kutsut:
            self._tarkista_kohde(p if p in K.PAALLE_POIS else "turn_on", data["entity_id"], releet, valoksi, (), [])
        return kutsut

    @staticmethod
    def _himmenee(s):
        return s is not None and s.domain == "light" and any(str(getattr(m, "value", m)) not in ("onoff", "unknown") for m in s.attributes.get("supported_color_modes") or [])

    def tarkista_saanto(self, s, tilanne=None):
        """Sääntö ennen tallennusta ja kokeilua: kohteen kiellot ja himmennyksen tuki."""
        self.tarkista(s["kohde"], tilanne)
        if s["laukaisimet"][0]["teko"] in K.HIMMENNYS and not self._himmenee(self.hass.states.get(s["kohde"])):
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
        if self.kielletty(kohde, releet, valoksi):
            raise K.KohdeVirhe("kohde_kielletty")
        return []

    # ── Luettelo ────────────────────────────────────────────────────────

    def _huone(self, eid):
        from homeassistant.helpers import area_registry as ar, device_registry as dr

        r = self._laitteet()._rekisteri(eid)
        d = dr.async_get(self.hass).async_get(r.device_id) if r is not None and r.device_id else None
        a = ar.async_get(self.hass).async_get_area((r.area_id if r is not None else None) or (d.area_id if d is not None else None) or "")
        return a.name if a is not None else None

    def _nimi(self, eid):
        return str(self._laitteet()._nimi(eid) or eid.split(".", 1)[-1])[:80]

    def _syy(self, e):
        k = e.tiedot.get("kohde")
        return {"ok": False, "syy": str(e), **({"kohde": self._nimi(k) if "." in k and self.hass.states.get(k) else k} if k else {})}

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
        omat = []
        for t in tilanteet if isinstance(tilanteet, list) else []:
            if not isinstance(t, dict):
                continue
            try:
                kutsut = self._tilanne(t, releet, valoksi)
                omat.append({"id": t.get("id"), "ok": True, "sisalto": K.kuvaus([(p, d["entity_id"]) for _d, p, d in kutsut])})
            except K.KohdeVirhe as e:
                omat.append({"id": t.get("id"), **self._syy(e)})
        return {"kohteet": ulos, "kiellettyja": pois, "tilanteet": omat}

    def saanto_ulos(self, s, laitteet):
        """Automaatiosta luettu sääntö palvelimelle. `laitteet` = {ieee: laite_id}."""
        t = next((x for x in self.hass.states.async_all("automation") if x.attributes.get("id") == "klevra_" + s["tunnus"]), None)
        a = self.ajastukset.get(s.get("kohde"))
        return {**s, "laukaisimet": [{**{a: b for a, b in x.items() if a != "laite"}, **({"laite_id": laitteet.get(x["ieee"])} if x.get("ieee") else {}), **({"laitelaukaisin": bool(x.get("laite"))} if x.get("painike") else {})} for x in s.get("laukaisimet") or []],
                "paalla": t.state == "on" if t is not None else None, "entity_id": t.entity_id if t is not None else None, "tulos": self.tulokset.get(s["tunnus"]),
                "sammuu": int(a["asti"]) if a and a.get("saanto") == s["tunnus"] else None}

    # ── Ajo ─────────────────────────────────────────────────────────────

    async def _palvelu(self, kutsu):
        d = kutsu.data
        tunnus, teko = str(d.get("saanto") or "")[:60], d.get("teko")
        kohde, tilanne, aika = d.get("entity_id"), d.get("tilanne"), d.get("sammuu_min")
        kohde = kohde[0] if isinstance(kohde, list) and len(kohde) == 1 else kohde
        if self.koe is not None and self.koe["kesken"] and (tunnus in self.koe["samat"] or (kohde is not None and kohde == self.koe["laite"])):
            return              # kokeilu kuuntelee samaa painiketta ja ohjaa samaa laitetta itse; muut painikkeet toimivat
        try:
            if teko not in K.TEOT or (kohde is None) == (tilanne is None) or (kohde is not None and not (isinstance(kohde, str) and K.KOHDE.fullmatch(kohde))):
                raise K.KohdeVirhe("kohde_ei_kelpaa")
            if teko in ("vaihto", "aja"):
                nyt, ennen = time.monotonic(), self._viimeksi.get(tunnus, -1e9)
                self._viimeksi[tunnus] = nyt
                if nyt - ennen < K.TUPLA_S:
                    return
            async with self._lukot.setdefault(kohde or tilanne, asyncio.Lock()):
                await self._aja(kohde, tilanne, teko, tunnus, aika if aika in K.AJAT and not isinstance(aika, bool) else None, d.get("kosteus_jatkaa") is True, kutsu.context)
            tulos = {"ok": True}
        except K.KohdeVirhe as e:
            tulos = self._syy(e)
        except Exception as e:  # noqa: BLE001 – laite ei vastannut: syy talteen, automaatio ei kaadu
            _LOGGER.warning("Klevra: painikkeen ohjaus epäonnistui (%s)", type(e).__name__)
            tulos = {"ok": False, "syy": "laite_ei_vastannut"}
        self.tulokset.pop(tunnus, None)
        self.tulokset[tunnus] = {"aika": int(time.time()), "teko": teko, **tulos}
        self.tulokset = dict(list(self.tulokset.items())[-TULOKSIA:])
        await self._tallenna()

    def _palohalytys(self):
        p = self.hass.data.get("klevra_puhaltimet")
        return getattr(p, "palotauko", False) or bool(getattr(getattr(self.hass.data.get("klevra_paloturva"), "p", None), "aktiivinen", False))

    async def _aja(self, kohde, tilanne, teko, tunnus, aika, jatkaa, ctx):
        if tilanne is not None or kohde.split(".", 1)[0] in K.SISALTAVAT:
            if tilanne is not None and str(tilanne) not in self.tilanteet:
                raise K.KohdeVirhe("kohdetta_ei_loydy")
            sis = self.tarkista(kohde, self.tilanteet[str(tilanne)] if tilanne is not None else None)
            laitteet = [(p, d["entity_id"]) for _x, p, d in sis] if tilanne is not None else sis
            if self._palohalytys() and any(p != "turn_off" and self._on_puhallin(e) for p, e in laitteet):
                raise K.KohdeVirhe("palohalytys")          # 🔥 savu ei saa levitä
            if tilanne is None:
                return await suojatut.kutsu(self.hass, kohde.split(".", 1)[0], "turn_on", {"entity_id": kohde}, blocking=True, context=ctx)
            virhe = 0
            for dom, palv, data in sis:
                try:
                    await suojatut.kutsu(self.hass, dom, palv, data, blocking=True, context=ctx)
                except Exception:  # noqa: BLE001 – yksi vastaamaton laite ei jätä muita ohjaamatta
                    virhe += 1
            if virhe:
                raise K.KohdeVirhe("osa_ei_vastannut")
            return None
        self.tarkista(kohde)
        s = self.hass.states.get(kohde)
        if s is None or s.state in SULJETTU:
            raise K.KohdeVirhe("laite_ei_tavoitettavissa")
        if teko in K.HIMMENNYS:
            return await self._himmenna(kohde, s, teko, ctx)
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

    async def _himmenna(self, eid, s, teko, ctx=None):
        """Yksi porras. Palauttaa, onko valo päällä. Himmennys ei sammuta eikä sytytä valoa, kirkastus sytyttää pimeän valon himmeimpään portaaseen."""
        if not self._himmenee(s):
            raise K.KohdeVirhe("ei_himmenny")
        ylos, nyt, m = teko == "kirkkaammaksi", time.monotonic(), self._portaat.get(eid)
        if s.state != "on" and not ylos:
            return False
        taso = m[1] if m and nyt - m[0] < K.PORRAS_MUISTI_S else 0 if s.state != "on" else round((s.attributes.get("brightness") or 255) / 2.55)
        uusi = min(100, taso + K.PORRAS) if ylos else max(min(taso, K.HIMMEIN), taso - K.PORRAS)
        await suojatut.kutsu(self.hass, "light", "turn_on", {"entity_id": eid, "brightness_pct": max(1, uusi)}, blocking=True, context=ctx)
        self._portaat[eid] = (nyt, max(1, uusi))
        return True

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
            kokeessa = {x["id"] for x in self.palautus.get("laitteet") or []} | ({self.koe["laite"]} if self.koe is not None and self.koe["kesken"] else set())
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
        laite = s["kohde"] if s["kohde"] and s["kohde"].split(".", 1)[0] in K.LAITTEET else None
        if laite:
            st = self.hass.states.get(laite)
            if st is None or st.state in SULJETTU:
                raise K.KohdeVirhe("laite_ei_tavoitettavissa")
        nyt = time.time()
        self.koe = {"id": uuid.uuid4().hex[:12], "saanto": s, "laite": laite, "alkoi": int(nyt), "asti": nyt + K.KOKEILU_S, "kesken": True, "muu": None, "samat": set(samat),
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
                s = self.hass.states.get(eid)
                if s is None or s.state in SULJETTU:
                    raise K.KohdeVirhe("laite_ei_tavoitettavissa")
                self.tarkista(eid)
                laitteet = self.palautus.get("laitteet") or []
                if not any(x["id"] == eid for x in laitteet):       # aiemman kokeilun laite voi odottaa vielä palautusta
                    a, ajastus = s.attributes, self.ajastukset.get(eid)
                    self.palautus = {"asti": self.palautus.get("asti", k["asti"]), "laitteet": [*laitteet, {"id": eid, "tila": s.state, "kirkkaus": a.get("brightness"), "teho": a.get("percentage"), **({"ajastus": dict(ajastus)} if ajastus else {})}]}
                    await self._tallenna()      # 🔴 ennen ensimmäistä komentoa
                paalle = s.state != "on" if p["teko"] == "vaihto" else p["teko"] == "paalle"
                if paalle and self._on_puhallin(eid) and self._palohalytys():
                    raise K.KohdeVirhe("palohalytys")
                if p["teko"] in K.HIMMENNYS:
                    paalle = await self._himmenna(eid, s, p["teko"])
                else:
                    await suojatut.kutsu(self.hass, eid.split(".", 1)[0], "turn_on" if paalle else "turn_off", {"entity_id": eid}, blocking=True)
                if not await self._odota(eid, paalle):
                    raise K.KohdeVirhe("laite_ei_vastannut")
                p["tulos"], p["syy"] = "paalla" if paalle else "pois", None
            except K.KohdeVirhe as e:
                p["tulos"], p["syy"] = "virhe", str(e)
            except Exception:  # noqa: BLE001
                p["tulos"], p["syy"] = "virhe", "laite_ei_vastannut"

    async def kokeile_lopeta(self, tunnus=None):
        if self.koe is not None and (tunnus is None or tunnus == self.koe["id"]):
            self.koe["kesken"] = False
            self._koepurku_pois()
            await self._palauta()
        return self.koe_ulos()

    async def _palauta(self):
        """Kokeilun laite entiseen tilaansa. Laite, joka ei ole tavoitettavissa, odottaa seuraavaa kierrosta."""
        kesken = self.koe["laite"] if self.koe is not None and self.koe["kesken"] else None     # käynnissä olevan kokeilun laite palautetaan vasta sen lopuksi
        for x in [x for x in self.palautus.get("laitteet") or [] if x["id"] != kesken]:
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

    async def _palauta_laite(self, x):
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
        if paalle and dom == "fan" and x.get("teho") and int(s.attributes.get("supported_features") or 0) & 1:
            data["percentage"] = x["teho"]
        if (s.state == "on") != paalle or len(data) > 1:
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
        self.tilanteet[str(tunnus)] = {"nimi": str(tilanne.get("nimi") or "")[:60], "toiminnot": tilanne["toiminnot"]}
        await self._tallenna()

    async def poista_tilanne(self, tunnus):
        if self.tilanteet.pop(str(tunnus), None) is not None:
            await self._tallenna()

    async def siivoa(self, saannot):
        """Poistettujen sääntöjen tulokset ja tilanteet pois. Jos säännöstä poistettiin aika, sen kesken oleva ajastus perutaan; muutettu aika koskee seuraavaa käynnistystä."""
        ajattomat = {(s["tunnus"], s.get("kohde")) for s in saannot if not s.get("sammuu_min")}
        self.ajastukset = {e: a for e, a in self.ajastukset.items() if (a.get("saanto"), e) not in ajattomat}
        t, r = {s["tunnus"] for s in saannot}, {str(s.get("tilanne")) for s in saannot}
        self.tulokset = {k: v for k, v in self.tulokset.items() if k in t}
        self.tilanteet = {k: v for k, v in self.tilanteet.items() if k in r}
        await self._tallenna()
