"""❄️ Vahdit automaatioina, Home Assistant -kerros (HALLINTA 126). Säännöt: vahtiautomaatio.py. Yhteiset osat: tilanneautomaatio_ha.py.

Kirjoitus on tehty vasta, kun Home Assistant on ladannut automaatiot ja ne on luettu takaisin. Epäonnistunut kirjoitus palautetaan ennalleen, joten
palvelin voi jatkaa vahtimista. Lisäosa ei itse ohjaa mitään: automaatiot toimivat ilman sitä."""
from __future__ import annotations

import logging
import time

from homeassistant.core import callback

from .tilanneautomaatio_ha import TilanneAutomaatiot
from .vahtiautomaatio import ETULIITE, VahtiVirhe, lue, puhdista, pura_tunnus, rakenna, tunniste, tunnus, viat

_LOGGER = logging.getLogger(__name__)
VAHTI_AVAIN = "klevra_vahdit"


class VahtiAutomaatiot(TilanneAutomaatiot):
    ETULIITE = ETULIITE

    def __init__(self, hass):
        super().__init__(hass, None)

    async def paivita(self, rivit=None):
        """Lue vahdit tiedostosta ja tilat Home Assistantista. Virheessä vanha tieto säilyy."""
        try:
            uudet = lue(rivit if rivit is not None else await self.hass.async_add_executor_job(self._tiedosto))
        except Exception as e:  # noqa: BLE001 – käyttäjän tiedosto voi olla kesken muokkauksen
            _LOGGER.warning("vahdit: tiedostoa ei saatu luettua (%s)", type(e).__name__)
            return self.aikataulut
        tilat = self._tilat()
        for i, v in uudet.items():
            omat = {n: tilat.get(tunnus(i, n)) for n in v["saannot"]}
            for n, s in v["saannot"].items():
                s["paalla"] = (omat[n].state == "on") if omat[n] else None
            arvot = {s["paalla"] for s in v["saannot"].values()}
            v["paalla"] = arvot.pop() if len(arvot) == 1 else None         # osa päällä, osa pois tai lataamatta: ei väitetä päällä olevaksi
            v["entity_id"] = next((s.entity_id for s in omat.values() if s), None)
            v["tunniste"] = tunniste(v)
            ajat = [s.attributes.get("last_triggered") for s in omat.values() if s]
            ajat = [a for a in ajat if hasattr(a, "isoformat")]
            v["viimeksi"] = max(ajat).isoformat(timespec="seconds") if ajat else None
        self.aikataulut, self.luettu = uudet, True
        uusi = sorted((i, v["tunniste"], v["nimi"]) for i, v in uudet.items())   # ei viimeisintä laukeamista: tarkistus 30 min välein ei ole muutos
        if uusi != self._tunniste:
            ensimmainen, self._tunniste = self._tunniste is None, uusi
            self._muuttui = time.time()
            if not ensimmainen:
                self._heti()
        return uudet

    def _tila(self, entity_id):
        s = self.hass.states.get(entity_id)
        return s.state if s is not None else None

    def rivi(self, v):
        """`viat` lasketaan lähetyshetken tiloista: laite, joka ei totellut automaatiota tai ei vastaa (esim. valmistajan pilvi alhaalla)."""
        return {**{k: v[k] for k in ("id", "nimi", "entity_id", "paalla", "muokattu", "tunniste", "viimeksi")},
                "viat": viat(v["saannot"].values(), self._tila),
                "saannot": [{"i": n, **s} for n, s in sorted(v["saannot"].items())]}

    def lista(self):
        return {"vahdit": [self.rivi(v) for v in self.aikataulut.values()], "luettu": self.luettu}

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

    # ── Kirjoitus (hallinta.py; kutsuja pitää automaatiolukon) ─────────

    async def kirjoita(self, h, tiedot):
        """`aja_heti` = tarkista rajat heti (käyttäjän tallennus); siirrossa palvelin on juuri tarkistanut ne itse. Palauttaa takaisin luetun rivin."""
        d = tiedot if isinstance(tiedot, dict) else {}
        v = puhdista(d)
        i, paalla = v["id"], d.get("paalla") is not False
        vanhat = await self.hass.async_add_executor_job(h._lue_automaatiot)
        await self.paivita(vanhat)
        nyt = self.aikataulut.get(i)
        if nyt and nyt["muokattu"] and d.get("korvaa_muokattu") is not True:
            raise VahtiVirhe("muokattu_home_assistantissa")
        if d.get("odotettu") and nyt and d["odotettu"] != nyt["tunniste"]:
            raise VahtiVirhe("muuttunut_home_assistantissa")
        rivit = rakenna(v)
        jaljella, uudet = {r["id"]: r for r in rivit}, []
        poistuvat = set()
        for r in vanhat:
            p = pura_tunnus(r.get("id")) if isinstance(r, dict) else None
            if p is None or p[0] != i:
                uudet.append(r)
            elif r["id"] in jaljella:
                uudet.append(jaljella.pop(r["id"]))
            else:
                poistuvat.add(r["id"])
        uudet += list(jaljella.values())
        if sum(1 for r in uudet if isinstance(r, dict) and str(r.get("id") or "").startswith(h.AUTOMAATIO_ETULIITE)) > h.AUTOMAATIO_KATTO and len(uudet) > len(vanhat):
            raise VahtiVirhe("liikaa_automaatioita")
        try:
            await self.hass.async_add_executor_job(h._kirjoita_automaatiot, uudet)
            await h._lataa_automaatiot()
            if not await self._odota(lambda s: all(r["id"] in s for r in rivit)):
                raise VahtiVirhe("automaatio_ei_latautunut")
            await self._kytke([r["id"] for r in rivit], paalla)
            luettu = (await self.paivita()).get(i)
            saannot = [{k: s[k] for k in ("anturi", "alle", "yli", "suunta", "laitteet")} for _, s in sorted(luettu["saannot"].items())] if luettu else None
            if saannot != v["saannot"] or luettu["muokattu"] or luettu["paalla"] is not paalla:
                raise VahtiVirhe("takaisinluku_ei_tasmaa")
        except Exception as e:
            await self._ennalleen(h, vanhat, nyt)
            raise e if isinstance(e, VahtiVirhe) else VahtiVirhe("automaation_kirjoitus_epaonnistui") from e
        self._rekisterista(poistuvat)
        if paalla and d.get("aja_heti") is True:
            tilat = self._tilat()
            # Raja tarkistetaan automaation omassa toiminnossa: rajojen välissä tämä ei tee mitään.
            await self.hass.services.async_call("automation", "trigger", {"entity_id": [tilat[r["id"]].entity_id for r in rivit if r["id"] in tilat], "skip_condition": True}, blocking=False)
        return {"vahti": self.rivi(luettu)}

    async def _ennalleen(self, h, vanhat, nyt):
        try:
            await self.hass.async_add_executor_job(h._kirjoita_automaatiot, vanhat)
            await h._lataa_automaatiot()
            if nyt and nyt["paalla"] is not None:
                await self._kytke([tunnus(nyt["id"], n) for n in nyt["saannot"]], nyt["paalla"])
        except Exception:  # noqa: BLE001
            _LOGGER.exception("vahti: edellisen version palautus epäonnistui")
        await self.paivita()

    async def kytke(self, tiedot):
        """Päälle tai pois koskematta rajoihin: toimii myös Home Assistantissa muokatulle vahdille."""
        i, paalla = str((tiedot or {}).get("id") or ""), (tiedot or {}).get("paalla")
        if not isinstance(paalla, bool):
            raise VahtiVirhe("paalla_ei_kelpaa")
        v = (await self.paivita()).get(i)
        if v is None:
            raise VahtiVirhe("vahtia_ei_loydy")
        idt = [tunnus(i, n) for n in v["saannot"]]
        await self._kytke(idt, paalla)
        v = (await self.paivita()).get(i)
        if v is None or v["paalla"] is not paalla:
            raise VahtiVirhe("takaisinluku_ei_tasmaa")
        if paalla:
            tilat = self._tilat()
            await self.hass.services.async_call("automation", "trigger", {"entity_id": [tilat[x].entity_id for x in idt if x in tilat], "skip_condition": True}, blocking=False)
        return {"vahti": self.rivi(v)}

    async def poista(self, h, tiedot):
        i = str((tiedot or {}).get("id") or "")
        if not i.isalnum() or len(i) > 20:
            raise VahtiVirhe("vahti_ei_kelpaa")
        vanhat = await self.hass.async_add_executor_job(h._lue_automaatiot)
        oma = lambda r: isinstance(r, dict) and (pura_tunnus(r.get("id")) or (None,))[0] == i  # noqa: E731
        poistuvat = {r["id"] for r in vanhat if oma(r)}
        if poistuvat:
            await self.hass.async_add_executor_job(h._kirjoita_automaatiot, [r for r in vanhat if not oma(r)])
            await h._lataa_automaatiot()
            if not await self._odota(lambda s: not (poistuvat & set(s))):
                raise VahtiVirhe("automaatio_ei_poistunut")
        self._rekisterista(poistuvat)
        await self.paivita()
        return {"poistettu": True, "id": i}


__all__ = ["VAHTI_AVAIN", "VahtiAutomaatiot"]
