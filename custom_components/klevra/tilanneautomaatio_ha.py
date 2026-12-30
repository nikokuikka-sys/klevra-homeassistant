"""🎬 Ajastetut tilanteet automaatioina, Home Assistant -kerros (HALLINTA 125). Säännöt: tilanneautomaatio.py ja skeneajastus.py.

Kirjoitus on tehty vasta, kun Home Assistant on ladannut automaation ja se on luettu takaisin. Epäonnistunut kirjoitus palautetaan ennalleen.
Vanha oma ajastin luopuu tilanteesta vasta tämän jälkeen."""
from __future__ import annotations

import asyncio
import logging
import os
import time

from homeassistant.core import callback
from homeassistant.util import dt as dt_util

from .skeneajastus import SkeneVirhe, hetki_teksti, puhdista
from .tilanneautomaatio import ETULIITE, lue, pura_tunnus, rakenna, tunniste, tunnus

_LOGGER = logging.getLogger(__name__)
LATAUS_ODOTUS_S = 10
LISTA_VALI_S = 600             # koko lista palvelimelle vähintään näin usein, muuten vain muutoksesta
LISTA_MUUTOS_S = 90            # muutoksen jälkeen lista kulkee jokaisessa havainnossa näin kauan (yksi hukkunut viesti ei haittaa)


class TilanneAutomaatiot:
    ETULIITE = ETULIITE              # vahtiautomaatio_ha.py käyttää samaa pohjaa omalla etuliitteellään

    def __init__(self, hass, skene):
        self.hass, self.skene = hass, skene
        self.aikataulut = {}         # id (str) → lue()-rivi + paalla, viimeksi, entity_id
        self.luettu = False
        self._muuttui = 0.0
        self._lahetetty = 0.0
        self._purut = []
        self._tunniste = None

    # ── Luku ───────────────────────────────────────────────────────────

    def _tiedosto(self):
        polku = self.hass.config.path("automations.yaml")
        if not os.path.exists(polku):
            return []
        import yaml

        with open(polku, encoding="utf-8") as f:
            return yaml.safe_load(f) or []

    def _tilat(self):
        """{automaation id: State}: entiteetin nimi voi olla mitä vain, id on attribuutissa."""
        return {str(s.attributes.get("id")): s for s in self.hass.states.async_all("automation")
                if str(s.attributes.get("id") or "").startswith(self.ETULIITE) and s.state in ("on", "off")}

    def _rekisterista(self, idt):
        """Poistetun automaation entiteetti pois rekisteristä, kuten Home Assistantin oma editori tekee. Muuten se jäisi näkyviin «ei saatavilla»."""
        from homeassistant.helpers import entity_registry

        rek = entity_registry.async_get(self.hass)
        for i in idt:
            eid = rek.async_get_entity_id("automation", "automation", i)
            if eid:
                rek.async_remove(eid)

    async def paivita(self, rivit=None):
        """Lue automaatiot tiedostosta ja tilat Home Assistantista. Virheessä vanha tieto säilyy."""
        try:
            uudet = lue(rivit if rivit is not None else await self.hass.async_add_executor_job(self._tiedosto))
        except Exception as e:  # noqa: BLE001 – käyttäjän tiedosto voi olla kesken muokkauksen
            _LOGGER.warning("tilanneautomaatiot: tiedostoa ei saatu luettua (%s)", type(e).__name__)
            return self.aikataulut
        tilat = self._tilat()
        for i, t in uudet.items():
            s = tilat.get(tunnus(i))
            t["entity_id"] = s.entity_id if s else None
            t["paalla"] = (s.state == "on") if s and s.state in ("on", "off") else None
            v = s.attributes.get("last_triggered") if s else None
            t["viimeksi"] = v.isoformat(timespec="seconds") if hasattr(v, "isoformat") else None
            t["automaatio"] = True
        self.aikataulut, self.luettu = uudet, True
        uusi = [tunniste(t) + str(t["viimeksi"]) for t in uudet.values()], sorted(uudet)
        if uusi != self._tunniste:
            ensimmainen, self._tunniste = self._tunniste is None, uusi
            self._muuttui = time.time()
            self.skene._kerro()
            if not ensimmainen:          # käynnistyksessä lista kulkee pääsilmukan ensimmäisessä havainnossa
                self._heti()
        return uudet

    def _heti(self):
        """Muutos palvelimelle heti: yksi pieni havainto riittää, lista kulkee lisäosan tiedoissa."""
        from .const import DOMAIN

        eid = next((t["entity_id"] for t in self.aikataulut.values() if t["entity_id"]), "sun.sun")
        for silta in list((self.hass.data.get(DOMAIN) or {}).values()):
            if hasattr(silta, "laheta_heti"):
                self.hass.async_create_background_task(silta.laheta_heti([eid]), name="klevra-tilanteet")

    def kerro_heti(self):
        """Tilanteen laite poikkesi tilanteesta tai palasi siihen: lista palvelimelle seuraavassa havainnossa."""
        self._muuttui = time.time()
        self.skene._kerro()
        self._heti()

    def rivi(self, t):
        """Yksi tilanne palvelimelle: vain se, mitä Home Assistantissa on. Ei sijaintia. Laitteista vain voimassa olevan tilanteen poikkeamat (`poikkeamat`): palvelin tuntee tilanteen laitteet jo."""
        a = self.skene.a
        nyt = dt_util.now()
        alku = loppu = None
        if t.get("alku") and t.get("paalla") is not False:
            alku, loppu = a.seuraava(t, nyt, self.skene.aurinko, self.skene.sijainti())
        v = a.viimeisin(t["id"], kesken=True) or {}
        return {"id": t["id"], "nimi": t["nimi"], "entity_id": t["entity_id"], "alku": t["alku"], "loppu": t["loppu"], "paivat": t["paivat"], "paalla": t["paalla"], "muokattu": t["muokattu"],
                "ohjaa": t["ohjaa"], "laitteet": str(t["id"]) in a.sisallot, "tunniste": tunniste(t), "teksti": hetki_teksti(t["alku"]),
                "seuraava": alku.isoformat(timespec="minutes") if alku else None, "seuraava_loppu": loppu.isoformat(timespec="minutes") if loppu else None,
                "viimeksi": v.get("aika") or v.get("paiva"), "viimeksi_hetki": v.get("hetki"), "viimeksi_tulos": v.get("tulos"), "viimeksi_syy": v.get("syy"),
                "ajot": a.ajot(t["id"]), "poikkeamat": self.skene.poikkeamat(t["id"]) if hasattr(self.skene, "poikkeamat") else []}

    def lista(self):
        return {"tilanteet": [self.rivi(t) for t in self.aikataulut.values()], "sijainti_asetettu": self.skene.sijainti(),
                "vanhat": [x["id"] for x in self.skene.a.tilanteet], "luettu": self.luettu,
                "kello": int(dt_util.now().timestamp())}        # 🔴 kodin oma kello: palvelin tietää, onko 10 min kurontaikkuna ohi, vaikka lista viipyisi tai kellot eroaisivat

    def havaintoon(self):
        """Lista lisäosan tietoihin muutoksen jälkeen ja määräajoin; muuten None (havainto pysyy pienenä)."""
        nyt = time.time()
        if not self.luettu or (nyt - self._muuttui > LISTA_MUUTOS_S and nyt - self._lahetetty < LISTA_VALI_S):
            return None
        self._lahetetty = nyt
        return self.lista()

    # ── Kuuntelu ja ajo ────────────────────────────────────────────────

    async def aloita(self):
        @callback
        def tila(ev):
            s = ev.data.get("new_state") or ev.data.get("old_state")
            if str(ev.data.get("entity_id") or "").startswith("automation.") and s is not None and pura_tunnus(s.attributes.get("id")):
                self.hass.async_create_task(self.paivita())

        @callback
        def ladattu(_ev):
            self.hass.async_create_task(self.paivita())

        self._purut += [self.hass.bus.async_listen("state_changed", tila), self.hass.bus.async_listen("automation_reloaded", ladattu)]
        await self.paivita()
        katko = self.skene.a.viimeksi
        if getattr(self.hass, "is_running", False):
            await self._katkon_jalkeen(katko)
        else:
            async def kaynnistyi(_ev):
                await self._katkon_jalkeen(katko)

            self._purut.append(self.hass.bus.async_listen_once("homeassistant_started", kaynnistyi))

    def lopeta(self):
        for p in self._purut:
            try:
                p()
            except ValueError:       # kertakuuntelija on jo lauennut
                pass
        self._purut = []

    async def _katkon_jalkeen(self, katko):
        """Home Assistant oli pois hetken aikana: automaatio ei laukea jälkikäteen, joten enintään 10 min myöhässä oleva ajetaan tästä."""
        if katko is None:
            return
        await self.paivita()
        a, nyt = self.skene.a, dt_util.now()
        lista = []
        for i, t in self.aikataulut.items():
            s = a.sisallot.get(i)
            if s and t["alku"] and t["paalla"] and not t["muokattu"]:
                lista.append({**t, **s, "alku": t["alku"], "loppu": t["loppu"], "paivat": t["paivat"]})
        if not lista:
            return
        oma, a.viimeksi = a.viimeksi, katko
        try:
            erat = a.erat(nyt, self.skene.aurinko, self.skene.sijainti(), lista)
        finally:
            a.viimeksi = oma
        await self.skene._ajaa(erat)
        await self.skene.tallenna()

    async def aja(self, tilanne, hetki, laukaisin):
        """Palvelu klevra.aja_tilanne. `laukaisin` = automaation laukaisimen laji, «kasin» kun käyttäjä painoi Suorita."""
        i, hetki, a, nyt = str(tilanne), "loppu" if hetki == "loppu" else "alku", self.skene.a, dt_util.now()
        if i not in a.sisallot:
            a.kirjaa({"id": tilanne, "hetki": hetki, "paiva": nyt.date().isoformat(), "aika": nyt.isoformat(timespec="seconds")}, "ohitettu", "tilannetta_ei_loydy")
            self.skene._kerro()
            return
        t = self.aikataulut.get(i) or (await self.paivita()).get(i) or {"id": i, "alku": None, "loppu": None, "paivat": [0, 1, 2, 3, 4, 5, 6]}
        if laukaisin == "kasin" or (hetki == "loppu" and not (t["alku"] and t["loppu"])) or t.get("muokattu"):
            e = a.kasin(i, hetki, nyt)         # muokattu automaatio: käyttäjän oma ehto ratkaisee, milloin ajetaan
        else:
            e = a.automaatiosta(t, hetki, nyt, self.skene.aurinko, self.skene.sijainti())
        if e is None:
            return
        await self.skene._ajaa([e])
        await self.skene.tallenna()
        self._muuttui = time.time()
        self.skene._kerro()
        self._heti()

    # ── Kirjoitus (hallinta.py; kutsuja pitää automaatiolukon) ─────────

    async def _odota(self, ehto):
        for _ in range(LATAUS_ODOTUS_S * 10):
            if ehto(self._tilat()):
                return True
            await asyncio.sleep(0.1)
        return ehto(self._tilat())

    async def kirjoita(self, h, tiedot):
        """`h` = Hallinta (automaatiotiedoston luku, varmuuskopio ja kirjoitus). Palauttaa takaisin luetun rivin tai SkeneVirhe."""
        d = tiedot if isinstance(tiedot, dict) else {}
        t = puhdista([{k: d.get(k) for k in ("id", "nimi", "paivat", "alku", "loppu", "toiminnot", "lopeta_toiminnot", "ohita", "musiikki")}])[0]
        i, a = str(t["id"]), self.skene.a
        if not i.isalnum() or len(i) > 20:
            raise SkeneVirhe("tilanteet_ei_kelpaa")
        paalla = d.get("paalla") is not False
        vanhat = await self.hass.async_add_executor_job(h._lue_automaatiot)
        await self.paivita(vanhat)
        nyt = self.aikataulut.get(i)
        if nyt and nyt["muokattu"] and d.get("korvaa_muokattu") is not True:
            raise SkeneVirhe("muokattu_home_assistantissa")
        if d.get("odotettu") and nyt and d["odotettu"] != tunniste(nyt):
            raise SkeneVirhe("muuttunut_home_assistantissa")
        rivit, omat = rakenna(t), {tunnus(i), tunnus(i, "loppu")}
        uudet, jaljella = [], {r["id"]: r for r in rivit}
        for r in vanhat:
            rid = str(r.get("id") or "") if isinstance(r, dict) else ""
            if rid not in omat:
                uudet.append(r)
            elif rid in jaljella:
                uudet.append(jaljella.pop(rid))
        uudet += list(jaljella.values())
        if sum(1 for r in uudet if isinstance(r, dict) and str(r.get("id") or "").startswith(h.AUTOMAATIO_ETULIITE)) > h.AUTOMAATIO_KATTO and len(uudet) > len(vanhat):
            raise SkeneVirhe("liikaa_automaatioita")
        ennen = a.sisallot.get(i)
        a.aseta_sisalto(t)                      # laitteet ensin: automaatio ei saa laueta tyhjään
        await self.skene.tallenna()
        try:
            await self.hass.async_add_executor_job(h._kirjoita_automaatiot, uudet)
            await h._lataa_automaatiot()
            if not await self._odota(lambda s: all(r["id"] in s and s[r["id"]].state in ("on", "off") for r in rivit)):
                raise SkeneVirhe("automaatio_ei_latautunut")
            await self._kytke([r["id"] for r in rivit], paalla)
            luettu = (await self.paivita()).get(i)
            if not luettu or luettu["alku"] != t["alku"] or luettu["loppu"] != t["loppu"] or luettu["paivat"] != t["paivat"] or luettu["paalla"] is not paalla:
                raise SkeneVirhe("takaisinluku_ei_tasmaa")
        except Exception as e:
            await self._palauta(h, vanhat, i, ennen)
            raise e if isinstance(e, SkeneVirhe) else SkeneVirhe("automaation_kirjoitus_epaonnistui") from e
        self._rekisterista(omat - {r["id"] for r in rivit})      # lopetus otettiin pois
        # 🔴 Vasta takaisinluvun jälkeen. Hetki, joka meni kirjoituksen aikana, ajetaan tästä: automaatio ei laukea jälkikäteen, eikä oma ajastin ehdi enää.
        omat_t = [x for x in a.tilanteet if str(x["id"]) == i]
        erat = a.erat(dt_util.now(), self.skene.aurinko, self.skene.sijainti(), omat_t) if omat_t and a.viimeksi is not None else []
        siirretty = a.irrota(i)
        if erat:
            self.hass.async_create_task(self._aja_valiin(erat))       # «alkoi» kirjataan heti; hidas laite ei viivytä vastausta palvelimelle
        await self.skene.tallenna()
        self.skene._kerro()
        return {"tilanne": self.rivi(luettu), "siirretty": siirretty}

    async def _aja_valiin(self, erat):
        await self.skene._ajaa(erat)
        await self.skene.tallenna()
        self._muuttui = time.time()
        self.skene._kerro()
        self._heti()

    async def _palauta(self, h, vanhat, i, ennen):
        a = self.skene.a
        if ennen is None:
            a.sisallot.pop(i, None)
        else:
            a.sisallot[i] = ennen
        try:
            await self.hass.async_add_executor_job(h._kirjoita_automaatiot, vanhat)
            await h._lataa_automaatiot()
        except Exception:  # noqa: BLE001
            _LOGGER.exception("tilanneautomaatio: edellisen version palautus epäonnistui")
        await self.skene.tallenna()
        await self.paivita()

    async def _kytke(self, idt, paalla):
        haluttu = "on" if paalla else "off"
        s = self._tilat()
        eidit = [s[i].entity_id for i in idt if i in s and s[i].state != haluttu]
        if eidit:
            await self.hass.services.async_call("automation", "turn_on" if paalla else "turn_off", {"entity_id": eidit}, blocking=True)
            await self._odota(lambda x: all(i in x and x[i].state == haluttu for i in idt))

    async def poista(self, h, tiedot):
        i = str((tiedot or {}).get("id") or "")
        if not i.isalnum() or len(i) > 20:
            raise SkeneVirhe("tilanteet_ei_kelpaa")
        omat = {tunnus(i), tunnus(i, "loppu")}
        vanhat = await self.hass.async_add_executor_job(h._lue_automaatiot)
        jaljelle = [r for r in vanhat if not (isinstance(r, dict) and str(r.get("id") or "") in omat)]
        if len(jaljelle) != len(vanhat):
            await self.hass.async_add_executor_job(h._kirjoita_automaatiot, jaljelle)
            await h._lataa_automaatiot()
            if not await self._odota(lambda s: not (omat & set(s))):
                raise SkeneVirhe("automaatio_ei_poistunut")
        self._rekisterista(omat)
        self.skene.a.sisallot.pop(i, None)
        self.skene.a.irrota(i)
        await self.skene.tallenna()
        await self.paivita()
        self.skene._kerro()
        return {"poistettu": True, "id": i}

    async def sisalto(self, tiedot):
        """Laitteet ja ohita-lista ilman aikaa. Vain jo siirretyille; tuntematon id ohitetaan ja kerrotaan."""
        l = (tiedot or {}).get("tilanteet")
        if not isinstance(l, list) or len(l) > 100:
            raise SkeneVirhe("tilanteet_ei_kelpaa")
        puhtaat = puhdista([{**(x if isinstance(x, dict) else {}), "paivat": [0], "alku": {"laji": "kello", "kello": "00:00"}, "loppu": None} for x in l])
        ok = [t for t in puhtaat if str(t["id"]) in self.skene.a.sisallot]
        for t in ok:
            self.skene.a.aseta_sisalto(t)
        await self.skene.tallenna()
        return {"paivitetty": [t["id"] for t in ok], "tuntemattomat": [t["id"] for t in puhtaat if t not in ok]}


__all__ = ["TilanneAutomaatiot"]
