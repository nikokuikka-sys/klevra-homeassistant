"""💡 Kotona/Poissa-laitteet kotona (lisäosa 1.172.0, Niko 28.12.2026 klo 23.39). Säännöt: poissalaitteet.py. Omistaja: kotipoissa.py.

· Lähtö: valitut sammuvat, «Päällä»-laitteet syttyvät (halutessa vain pimeällä, auringonlaskusta nousuun).
· Tulo: valitut valot syttyvät puhelimen saapumisesta, ja Klevra sammuttaa halutessa vain ne, jotka se itse sytytti ja joihin kukaan ei ole koskenut.
· Kokeile: sama kuin oikea siirtymä, mutta minuutin kuluttua jokainen laite palaa entiseen tilaansa. Tila on levyllä ENNEN ensimmäistä komentoa, joten
  palautus tehdään myös Home Assistantin uudelleenkäynnistyksen jälkeen.
🔴 Palo-, vesi- tai murtohälytyksen aikana tämä ei lähetä yhtään komentoa.
🔴 Käsin tehty muutos voittaa: laite, joka ei ole enää siinä tilassa, johon Klevra sen jätti, jää rauhaan.
"""
from __future__ import annotations

import asyncio
import re
import time

from homeassistant.core import Context

from . import poissalaitteet as P, suojatut
from .laitetunnus import laitekentta

RYTMI_S = 1.0          # seurannan väli; testi lyhentää


class PoissaLaitteet:
    def __init__(self, hass, k, tallenna):
        self.hass, self._k, self._tallenna = hass, k, tallenna      # k() = KotiPoissa-olio, joka vaihtuu latauksessa
        self._lukko = asyncio.Lock()
        self._ajastin = None
        self._alku = time.time()         # laite saa palata käynnistyksen jälkeen rauhassa
        self._kaynnissa = set()          # tämän käynnistyskerran seurannat: levyltä luettu «kesken» ei ole niiden joukossa

    @property
    def m(self):
        return self._k().laitetila

    def lopeta(self):
        if self._ajastin:
            self._ajastin()
            self._ajastin = None

    # ── Luku ─────────────────────────────────────────────────────────────────

    def halytys(self):
        d = self.hass.data
        p = getattr(d.get("klevra_paloturva"), "p", None)
        h = getattr(d.get("klevra_halytin"), "h", None)
        return bool(getattr(p, "aktiivinen", False) or getattr(p, "vuodot", None) or getattr(h, "vaihe", None) == "halytys")

    def pimea(self):
        from homeassistant.helpers.sun import is_up

        return not is_up(self.hass)

    def nyt(self, eid):
        s = self.hass.states.get(eid)
        return P.lukema(s.state, s.attributes) if s is not None else None

    def _jasenet(self, eid):
        s = self.hass.states.get(eid)
        a = s.attributes if s is not None else {}
        x = a.get("entity_id") or (a.get("jasenet") if a.get("klevra_ryhma") else None) or ()
        return [e for e in ([x] if isinstance(x, str) else x) if isinstance(e, str) and e != eid]

    def _oma_ryhma(self, eid):
        """Integraation huone tai vyöhyke, joka ei kerro jäseniään (Hue, Zigbee2MQTT)."""
        s = self.hass.states.get(eid)
        a = s.attributes if s is not None else {}
        if self._jasenet(eid):
            return False
        if a.get("is_hue_group") is True or str(a.get("hue_type") or "").lower() in ("room", "zone", "bridge_home"):
            return True
        from homeassistant.helpers import device_registry as dr

        rivi = self._rekisteri(eid)
        laite = dr.async_get(self.hass).async_get(rivi.device_id) if rivi is not None and rivi.device_id else None
        return bool(re.fullmatch(r"(zigbee )?group", str(laitekentta(laite, "model") or "").strip(), re.I))

    def _rekisteri(self, eid):
        from homeassistant.helpers import entity_registry as er

        return er.async_get(self.hass).async_get(eid)

    def pura(self, idt, syvyys=0):
        """Ryhmät jäseniksi, jotta ryhmän komento ei koske laitteeseen, jota ei valittu."""
        ulos = []
        for e in idt:
            j = self._jasenet(e) if syvyys < 4 else []
            ulos += self.pura(j, syvyys + 1) if j else [e]
        return list(dict.fromkeys(ulos))

    def _samat(self, idt):
        """Sama rele toisella tunnuksella: kytkin, joka näytetään valona (switch_as_x)."""
        from homeassistant.helpers import entity_registry as er

        r, ulos = er.async_get(self.hass), set(idt)
        for e in idt:
            rivi = r.async_get(e)
            if rivi is None or not rivi.device_id:
                continue
            for x in er.async_entries_for_device(r, rivi.device_id):
                if x.entity_id != e and x.domain in P.DOMAINIT and "switch_as_x" in (x.platform, rivi.platform):
                    ulos.add(x.entity_id)
        return ulos

    def _releet(self):
        """Laitteet, joita Klevra itse ohjaa lämmityksenä, latauksena tai kuormana."""
        d, ulos = self.hass.data, set()

        def kay(x, syvyys=0):
            if syvyys > 6:
                return
            if isinstance(x, dict):
                for k, v in x.items():
                    kay(k, syvyys + 1)
                    kay(v, syvyys + 1)
            elif isinstance(x, (list, tuple, set)):
                for v in x:
                    kay(v, syvyys + 1)
            elif isinstance(x, str) and P.ID.fullmatch(x):
                ulos.add(x)

        for avain, kentta in (("klevra_lampopiiri", "j"), ("klevra_lammitys", "a"), ("klevra_lataus", "a"), ("klevra_kuorma", "k"), ("klevra_laturivahti", "v")):
            o = getattr(d.get(avain), kentta, None)
            if o is not None and hasattr(o, "talteen"):
                kay(o.talteen())
        return ulos

    def _puu(self, eid, syvyys=0):
        """Laite ja sen ryhmän kaikki jäsenet, myös sisäkkäisten ryhmien."""
        return [eid, *(x for j in (self._jasenet(eid) if syvyys < 4 else ()) for x in self._puu(j, syvyys + 1))]

    def _kopion_kytkimet(self, eid):
        """Kytkin, jonka kopio (switch_as_x) tämä on. Kopion oma asetus kertoo sen; ellei, laitteen kaikki kytkimet paitsi asetuskytkimet."""
        from homeassistant.helpers import entity_registry as er

        rivi, r = self._rekisteri(eid), er.async_get(self.hass)
        if rivi is None or rivi.platform != "switch_as_x":
            return []
        merkinta = self.hass.config_entries.async_get_entry(rivi.config_entry_id) if rivi.config_entry_id else None
        kytkin = er.async_resolve_entity_id(r, str((merkinta.options if merkinta else {}).get("entity_id") or ""))
        if kytkin:
            return [kytkin]
        return [x.entity_id for x in (er.async_entries_for_device(r, rivi.device_id) if rivi.device_id else ()) if x.domain == "switch" and x.entity_category is None]

    def _nimi(self, eid):
        s, rivi = self.hass.states.get(eid), self._rekisteri(eid)
        return (s.attributes.get("friendly_name") if s is not None else None) or getattr(rivi, "name", None) or getattr(rivi, "original_name", None) or ""

    def kielletty(self, eid, releet=None, syvyys=0, valoksi=None):
        """Onko laite kielletty täällä? Tuntematon laite on. `valoksi` = käyttäjän valoiksi merkitsemät kytkimet (oletus: tallennetut)."""
        valoksi = self._k().asetukset["valoksi"] if valoksi is None else valoksi
        if not isinstance(eid, str) or not P.ID.fullmatch(eid):
            return True
        releet = self._releet() if releet is None else releet
        s, rivi = self.hass.states.get(eid), self._rekisteri(eid)
        if s is None and rivi is None:
            return True
        if eid in releet or P.nimen_kielto(eid, self._nimi(eid), eid in valoksi) or (rivi is not None and rivi.entity_category is not None):
            return True
        if any(suojatut.estaa(self.hass, eid, p) for p in ("turn_on", "turn_off")):
            return True
        if any(e in releet for e in self._samat([eid]) - {eid}):
            return True
        # 🔴 Sama rele toisella tunnuksella: kytkin «Kiuas» on kiuas, vaikka sen valokopion nimi olisi «Kiuas valo».
        if any(e in releet or P.nimen_kielto(e, self._nimi(e)) == "a" for k in self._kopion_kytkimet(eid) for e in self._puu(k)):
            return True
        return syvyys < 4 and any(self.kielletty(j, releet, syvyys + 1, valoksi) for j in self._jasenet(eid))

    def himmentyy(self, eid):
        """True / False / None (tilaa ei ole juuri nyt)."""
        s = self.hass.states.get(eid)
        if s is None or not eid.startswith("light."):
            return None if s is None and eid.startswith("light.") else False
        m = s.attributes.get("supported_color_modes")
        if not isinstance(m, (list, tuple, set)) or not m:
            return None if s.state in ("unavailable", "unknown") else False
        return any(str(getattr(x, "value", x)) not in ("onoff", "unknown") for x in m)

    def tarkista(self, uudet, vanhat):
        """Laitesääntö ennen tallennusta. 🔴 Jo tallennettu laite ei kaada muuta tallennusta, vaikka se olisi kielletty tai poissa kodista:
        se ei saa komentoja, ja siirtymä kertoo syyn (`_rivi`: ei_sallittu). Uusi kielletty laite hylätään."""
        P.ristiriita(uudet)
        ennen, releet = {e for e, _ in P.valitut(vanhat)}, self._releet()
        for eid, kirkkaus in P.valitut(uudet):
            if eid not in ennen and self.kielletty(eid, releet, valoksi=uudet["valoksi"]):
                raise P.LaiteVirhe("laite_ei_sallittu", eid)
            if kirkkaus is not None and self.himmentyy(eid) is False:
                raise P.LaiteVirhe("kirkkaus_ei_kelpaa", eid)

    # ── Mitä tehdään ─────────────────────────────────────────────────────────

    def lahdon_kohteet(self, kokeilu=False):
        a = self._k().asetukset
        paalla = {x["id"]: x["kirkkaus"] for x in a["paalla"]}
        pois_listalta = self._samat({*paalla, *a["ei_muutu"], *self.pura([*paalla, *a["ei_muutu"]])})
        ulos = []
        if a["valot_pois"]:
            kaikki = a["sammutus"] == "kaikki" or (a["sammutus"] is None and not a["valot"])
            idt = [s.entity_id for s in self.hass.states.async_all("light")] if kaikki else a["valot"]
            if kaikki:
                releet = self._releet()
                idt = [e for e in idt if not self._oma_ryhma(e) and not self.kielletty(e, releet)]
            ulos = [{"id": e, "teko": "pois", "kirkkaus": None} for e in self.pura(idt) if e not in pois_listalta and P.ID.fullmatch(e)]
            # Integraation oma huone ei kerro lamppujaan: jos siinä voi olla poikkeus, huonetta ei sammuteta.
            alusta = lambda e: getattr(self._rekisteri(e), "platform", None)
            for x in ulos:
                if self._oma_ryhma(x["id"]) and any(alusta(e) == alusta(x["id"]) for e in pois_listalta):
                    x["ohitus"] = "ei_sallittu"
        valoisa = a["paalla_pimealla"] and not kokeilu and not self.pimea()
        for e, kirkkaus in paalla.items():
            if valoisa and not a["valot_pois"]:
                ulos.append({"id": e, "teko": "paalle", "kirkkaus": kirkkaus, "ohitus": "ohitettu_hamara"})
            else:
                ulos.append({"id": e, "teko": "pois" if valoisa else "paalle", "kirkkaus": None if valoisa else kirkkaus})
        return ulos

    def tulon_kohteet(self, kokeilu=False):
        t = self._k().asetukset["tulo"]
        valoisa = t["pimealla"] and not kokeilu and not self.pimea()
        return [{"id": x["id"], "teko": "paalle", "kirkkaus": x["kirkkaus"], **({"ohitus": "ohitettu_hamara"} if valoisa else {})} for x in t["valot"]]

    # ── Komennot ─────────────────────────────────────────────────────────────

    async def _komento(self, eid, teko, konteksti, lisa=None):
        """True = lähti. Yhden laitteen virhe ei estä muita."""
        try:
            await suojatut.kutsu(self.hass, eid.split(".", 1)[0], "turn_on" if teko == "paalle" else "turn_off", {"entity_id": eid, **(lisa or {})}, blocking=False, context=konteksti)
            return True
        except Exception:  # noqa: BLE001 – suojattu tai laite ei ole käytettävissä
            return False

    def _rivi(self, x, releet, halytys, vain_pois_olevat=False):
        """Rivi ja tarvitaanko komento."""
        eid, r = x["id"], {"id": x["id"], "teko": x["teko"], "kirkkaus": x["kirkkaus"], "tulos": "kesken"}
        s, nyt = self.hass.states.get(eid), self.nyt(eid)
        r["tulos"] = ("ohitettu_halytys" if halytys else x.get("ohitus") or ("ei_loydy" if s is None else "ei_sallittu" if self.kielletty(eid, releet) else "ei_vastaa" if nyt is None
                      else "ok" if P.perilla(x["teko"], x["kirkkaus"], nyt) or (vain_pois_olevat and nyt[0] == "on") else "kesken"))
        r["ennen"] = nyt
        return r

    @staticmethod
    def _lisa(r):
        return {"brightness_pct": r["kirkkaus"]} if r["teko"] == "paalle" and r["kirkkaus"] is not None and r["id"].startswith("light.") else None

    async def _aja(self, rivit, konteksti):
        for r in rivit:
            if r["tulos"] == "kesken" and not await self._komento(r["id"], r["teko"], konteksti, self._lisa(r)):
                r["tulos"] = "ei_vastaa"

    async def _seuraa(self, tunnus, rivit, valmis=None):
        """Laitteiden oma vastaus enintään SEURANTA_S. Laite, joka ehti perille ja vaihtoi sen jälkeen tilaa, on ihmisen muuttama."""
        self._kaynnissa.add(tunnus)
        try:
            alku = time.monotonic()
            while True:
                for r in rivit:
                    nyt = self.nyt(r["id"])
                    if r["tulos"] == "kesken" and P.perilla(r["teko"], r["kirkkaus"], nyt):
                        r["tulos"], r["jatti"] = "ok", nyt
                if time.monotonic() - alku >= P.SEURANTA_S or not any(r["tulos"] == "kesken" for r in rivit):
                    break
                await asyncio.sleep(RYTMI_S)
            for r in rivit:
                if r["tulos"] == "kesken":
                    nyt = self.nyt(r["id"])
                    ok = bool(nyt) and nyt[0] == ("on" if r["teko"] == "paalle" else "off")      # syttyi, mutta oma kirkkausaskel
                    r["tulos"] = "ok" if ok else "ei_vastaa"
                    if ok:
                        r["jatti"] = nyt
            if valmis:
                valmis()
            await self._tallenna()
        finally:
            self._kaynnissa.discard(tunnus)

    def _taustalle(self, coro, nimi):
        self.hass.async_create_background_task(coro, f"klevra {nimi}")

    # ── Oikea siirtymä ───────────────────────────────────────────────────────

    async def siirtyma(self, suunta, konteksti):
        """Lähtö tai tulo. Palauttaa (teksti, onnistui)."""
        async with self._lukko:
            await self._palauta("keskeytetty", odota_s=3)
            tulo, halytys, releet = suunta == "tulo", self.halytys(), self._releet()
            a, hetki = self._k().asetukset, time.time()
            rivit = [self._rivi(x, releet, halytys, vain_pois_olevat=tulo) for x in (self.tulon_kohteet() if tulo else self.lahdon_kohteet())]
            tunnus = f"s{hetki}"
            self.m["siirtyma"] = {"id": tunnus, "suunta": suunta, "aika": hetki, "laitteet": rivit}
            omat = [r for r in rivit if r["tulos"] == "kesken"]
            if tulo:
                m = a["tulo"]["sammuu_min"]
                if m:
                    self.m["ajastetut"] = {**self.m.get("ajastetut", {}), **{r["id"]: {"asti": hetki + m * 60, "kirkkaus": r["kirkkaus"], "jatti": None} for r in omat}}
            else:
                self.m["ajastetut"] = {}
                pimea = self.pimea() if a["paalla_pimealla"] else True
                self.m["poissa"] = {} if halytys else {x["id"]: {"pimea": pimea, "jatti": None, "uusittu": False} for x in a["paalla"]}
            await self._tallenna()
            await self._aja(rivit, konteksti)

        def valmis():
            if (self.m.get("siirtyma") or {}).get("id") != tunnus:
                return
            for r in rivit:
                for joukko in ("poissa", "ajastetut"):
                    y = self.m.get(joukko, {}).get(r["id"])
                    if y is not None and y["jatti"] is None:
                        y["jatti"] = r.get("jatti") or (r["ennen"] if r["tulos"] == "ok" else None)

        self._taustalle(self._seuraa(tunnus, rivit, valmis), "kotona/poissa: laitteiden vastaus")
        n = sum(r["tulos"] in ("kesken", "ok") for r in rivit)
        return f"{'valot päälle' if tulo else 'valot'} ({n})", not any(r["tulos"] in ("ei_vastaa", "ei_loydy", "ei_sallittu") for r in rivit)

    async def vaihtui(self, tila, hoidetaan):
        """Kotona/Poissa-tila vaihtui. `hoidetaan` = tätä siirtymää seuraa `siirtyma`, joka palauttaa kokeilun itse."""
        if not hoidetaan:
            await self.palauta("keskeytetty", odota_s=3)
            self.m["siirtyma"] = None
        if tila == "kotona":
            self.m["poissa"] = {}           # poissaolon valoja ei enää hoideta; mitään ei sammuteta
        else:
            self.m["ajastetut"] = {}

    async def tick(self, hetki):
        """30 s välein: palautus, ajastettu sammutus, hämärän vaihtuminen ja kerran uudelleen syttyvä valo."""
        k = self.m.get("kokeilu")
        if k and k["tila"] == "kaynnissa" and hetki >= k["palautuu"]:
            await self.palauta("palautettu")
        ajat, poissa = self.m.get("ajastetut") or {}, self.m.get("poissa") or {}
        if self._lukko.locked() or self._kokeillaan() or not (ajat or poissa) or self.halytys() or not self.hass.is_running:
            return
        async with self._lukko:
            muuttui, a, releet, konteksti = False, self._k().asetukset, None, Context()
            for eid, y in list(ajat.items()):
                nyt = self.nyt(eid)
                if hetki < y["asti"] or (nyt is None and hetki < max(y["asti"], self._alku) + P.PALAUTUS_YRITYS_S):
                    continue
                ajat.pop(eid)
                muuttui = True
                koskematon = P.sama(nyt, y["jatti"]) if y["jatti"] else P.perilla("paalle", y["kirkkaus"], nyt)
                if nyt and nyt[0] == "on" and koskematon and not self.kielletty(eid):
                    await self._komento(eid, "pois", konteksti)
            if self._k().tila == "poissa":
                valitut = {x["id"]: x["kirkkaus"] for x in a["paalla"]}
                for eid, y in list(poissa.items()):
                    if eid not in valitut:
                        poissa.pop(eid)
                        muuttui = True
                        continue
                    s, nyt = self.hass.states.get(eid), self.nyt(eid)
                    if nyt is None or y["jatti"] is None:
                        continue
                    pimea = self.pimea() if a["paalla_pimealla"] else True
                    koskematon, teko = P.sama(nyt, y["jatti"]), None
                    if pimea != y["pimea"]:
                        y["pimea"], muuttui = pimea, True
                        teko = ("paalle" if pimea else "pois") if koskematon else None
                        if not koskematon:
                            poissa.pop(eid)      # ihminen on muuttanut valoa: se jää hänelle tämän poissaolon ajaksi
                            continue
                    elif not koskematon and nyt[0] == "off" and y["jatti"][0] == "on" and not y["uusittu"] and s.context.parent_id and not s.context.user_id:
                        # Liikkeen automaatio sammutti valon. Kellonajan automaatiolla ja ihmisellä ei ole edeltävää tapahtumaa (parent_id), joten ne voittavat.
                        y["uusittu"], teko, muuttui = True, "paalle", True
                    if teko:
                        releet = self._releet() if releet is None else releet
                        if not self.kielletty(eid, releet):
                            kirkkaus = valitut[eid] if teko == "paalle" else None
                            await self._komento(eid, teko, konteksti, self._lisa({"id": eid, "teko": teko, "kirkkaus": kirkkaus}))
                            y["jatti"] = ["on" if teko == "paalle" else "off", None if teko == "pois" or kirkkaus is None else round(kirkkaus * 255 / 100)]
            if muuttui:
                await self._tallenna()

    # ── Kokeile ──────────────────────────────────────────────────────────────

    def _kokeillaan(self):
        return (self.m.get("kokeilu") or {}).get("tila") == "kaynnissa"

    async def kokeile(self, suunta):
        if suunta not in ("lahto", "tulo"):
            raise P.LaiteVirhe("asetus_ei_kelpaa")
        async with self._lukko:
            if self._kokeillaan():
                raise P.LaiteVirhe("kokeilu_kaynnissa")
            if self.halytys():
                raise P.LaiteVirhe("halytys_paalla")
            kohteet = self.lahdon_kohteet(True) if suunta == "lahto" else self.tulon_kohteet(True)
            if not kohteet:
                raise P.LaiteVirhe("ei_kokeiltavaa")
            releet, hetki = self._releet(), time.time()
            rivit = [self._rivi(x, releet, False, vain_pois_olevat=suunta == "tulo") for x in kohteet]
            for r in rivit:
                r["koskettu"] = r["tulos"] == "kesken"
            tunnus = f"k{int(hetki * 1000)}"
            self.m["kokeilu"] = {"id": tunnus, "suunta": suunta, "alkoi": hetki, "palautuu": hetki + P.KOKEILU_S, "tila": "kaynnissa", "laitteet": rivit}
            await self._tallenna()          # 🔴 entinen tila levylle ennen ensimmäistä komentoa
            await self._aja(rivit, Context())
        self._taustalle(self._seuraa(tunnus, rivit), "kokeilu: laitteiden vastaus")
        self.lopeta()

        async def ohi(_nyt):
            self._ajastin = None
            if (self.m.get("kokeilu") or {}).get("id") == tunnus:
                await self.palauta("palautettu")

        from homeassistant.helpers.event import async_call_later

        self._ajastin = async_call_later(self.hass, P.KOKEILU_S, ohi)

    async def palauta(self, lopputila, odota_s=None):
        async with self._lukko:
            await self._palauta(lopputila, odota_s)

    async def _palauta(self, lopputila, odota_s=None):
        """Vain laitteet, joihin kokeilu koski ja joiden tila on yhä kokeilun jättämä."""
        k = self.m.get("kokeilu")
        if not k or k["tila"] != "kaynnissa":
            return
        if self.halytys():
            k["tila"] = "halytys"           # hälytys saa valot: mitään ei palauteta sen aikana eikä jälkeen
            await self._tallenna()
            return
        konteksti, releet = Context(), self._releet()
        for r in k["laitteet"]:
            if not r.get("koskettu") or r.get("palautus") in ("ok", "kasin", "ei_vastaa"):
                continue
            nyt = self.nyt(r["id"])
            if nyt is None:
                r["palautus"] = "kesken"
                continue
            if r.get("palautus") == "kesken" and P.sama(nyt, r["ennen"]):
                r["palautus"] = "ok"        # palautus jäi kesken, ja laite on jo entisellään
                continue
            jatti = r.get("jatti")
            koskematon = P.sama(nyt, jatti) if jatti else P.perilla(r["teko"], r["kirkkaus"], nyt) or P.sama(nyt, r["ennen"])
            if not koskematon:
                r["palautus"] = "kasin"
                continue
            if self.kielletty(r["id"], releet):
                r["palautus"] = "ei_vastaa"
                continue
            r["palautus"] = "kesken"
            r["palautettu"] = True
        await self._tallenna()
        lahti = [r for r in k["laitteet"] if r.get("palautus") == "kesken" and r.pop("palautettu", False)]
        for r in lahti:
            paalle = r["ennen"][0] == "on"
            lisa = {"brightness": r["ennen"][1]} if paalle and r["ennen"][1] is not None and r["id"].startswith("light.") else None
            await self._komento(r["id"], "paalle" if paalle else "pois", konteksti, lisa)
        alku = time.monotonic()
        while True:
            for r in lahti:
                if r["palautus"] == "kesken" and P.sama(self.nyt(r["id"]), r["ennen"]):
                    r["palautus"] = "ok"
            if time.monotonic() - alku >= (odota_s or P.SEURANTA_S) or not any(r["palautus"] == "kesken" for r in lahti):
                break
            await asyncio.sleep(RYTMI_S)
        for r in lahti:
            if r["palautus"] == "kesken":
                r["palautus"] = "ei_vastaa"
        # Laite, jonka tilaa ei vielä ole (Home Assistant käynnistyy): uusi yritys seuraavalla kierroksella.
        odottaa = [r for r in k["laitteet"] if r.get("palautus") == "kesken"]
        if odottaa and lopputila == "palautettu" and time.time() < max(k["palautuu"], self._alku) + P.PALAUTUS_YRITYS_S:
            await self._tallenna()
            return
        for r in odottaa:
            r["palautus"] = "ei_vastaa"
        k["tila"] = lopputila
        self.lopeta()
        await self._tallenna()

    # ── Kuvaus ───────────────────────────────────────────────────────────────

    def kuvaus(self, iso):
        s, k = self.m.get("siirtyma"), self.m.get("kokeilu")
        return {"laitteet_tuki": P.KYKY,
                "siirtyma": None if not s else {"suunta": s["suunta"], "aika": iso(s["aika"]), "laitteet": P.rivit_ulos(s["laitteet"], s["id"] not in self._kaynnissa and time.time() - s["aika"] > 2)},
                "kokeilu": None if not k else {"id": k["id"], "suunta": k["suunta"], "alkoi": iso(k["alkoi"]), "palautuu": iso(k["palautuu"]), "tila": k["tila"],
                                               "laitteet": P.rivit_ulos(k["laitteet"], k["id"] not in self._kaynnissa and time.time() - k["alkoi"] > 2)}}


__all__ = ["PoissaLaitteet"]
