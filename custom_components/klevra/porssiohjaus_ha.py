"""Pörssiohjaus kotona, Home Assistant -kerros (säännöt: porssiohjaus.py). Ominaisuus `porssi_kotona`.

Säännöt tulevat palvelimelta hallinnan toiminnolla `porssi_saannot` ja säilyvät levyllä (Store «klevra.porssiohjaus»), joten ohjaus jatkuu
Home Assistantin uudelleenkäynnistyksen ja palvelimen katkon yli. Hinnat luetaan kodin hintavarastosta (`hass.data["klevra_hinnat"]`);
ilman varastoa tai hintoja mitään ei suunnitella. Komennot tekee lämmitysaikataulun moottori (lammitysaikataulu_ha.py), ei tämä tiedosto.
"""
from datetime import timedelta
import logging
import time

from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.storage import Store

from . import kotiloki_ha, porssiohjaus as P
from .lammitysaikataulu_ha import LAMMITYS_AVAIN

_LOGGER = logging.getLogger(__name__)
PORSSI_AVAIN = "klevra_porssi"
HINNAT_AVAIN = "klevra_hinnat"
KIERROS_S = 300


class PorssiHallinta:
    def __init__(self, hass):
        self.hass = hass
        self._varasto = Store(hass, 1, "klevra.porssiohjaus")
        self.p = P.Porssiohjaus()
        self._purut = []

    async def lataa(self):
        self.p = P.Porssiohjaus(await self._varasto.async_load())
        self._purut.append(async_track_time_interval(self.hass, self._tick, timedelta(seconds=KIERROS_S)))
        h = self.hass.data.get(HINNAT_AVAIN)
        if h is not None and hasattr(h, "lisaa_kuuntelija"):
            self._purut.append(h.lisaa_kuuntelija(self.aja))   # uusi hinta → suunnitelma heti uudelleen
        await self.aja()

    def lopeta(self):
        for p in self._purut:
            p()
        self._purut = []

    async def tallenna(self):
        await self._varasto.async_save(self.p.talteen())

    async def _tick(self, _nyt):
        await self.aja()

    def _hinnat(self, nyt):
        """→ (tuntihinnat, haettu). Ilman varastoa ({}, None): ei suunnitella."""
        h = self.hass.data.get(HINNAT_AVAIN)
        if h is None:
            return {}, None
        alku = P.paivan_alku(P.paiva(nyt) - timedelta(days=1))
        return P.tuntihinnat(h.vali(alku, nyt + P.KATTO_S + P.TUNTI)), (h.tila(nyt) or {}).get("haettu")

    async def aja(self):
        lam = self.hass.data.get(LAMMITYS_AVAIN)
        if lam is None or not self.p.saannot:
            return
        nyt = time.time()
        th, haettu = self._hinnat(nyt)
        toimet = P.aja(self.p, lam.a, th, nyt, lam.laite, haettu)
        if toimet:
            kotiloki_ha.merkitse(self.hass, {"l": "porssi", "mika": "ohjaus", "toimia": len(toimet), "saantoja": len(self.p.saannot), "versio": self.p.versio})
        await lam._tee(toimet)
        await lam._aja()
        await self._varasto.async_save(self.p.talteen())

    async def aseta(self, tiedot):
        t = tiedot or {}
        lam = self.hass.data.get(LAMMITYS_AVAIN)
        if lam is None:
            raise P.PorssiVirhe("lammitys_ei_kaytossa")
        pois = self.p.aseta(t.get("versio"), t.get("saannot"))
        jatkaa = t.get("palvelin_jatkaa")
        toimet = P.luovuta(self.p, lam.a, pois, time.time(), {x for x in jatkaa if isinstance(x, str)} if isinstance(jatkaa, list) else set())
        await self._varasto.async_save(self.p.talteen())
        await lam._tee(toimet)
        await lam.tallenna()
        await self.aja()
        _LOGGER.info("pörssiohjauksen säännöt: %s kpl, versio %s", len(self.p.saannot), self.p.versio)
        kotiloki_ha.merkitse(self.hass, {"l": "porssi", "mika": "saannot", "saantoja": len(self.p.saannot), "versio": self.p.versio})
        return self.kuvaus(nakyma=False)

    def kuvaus(self, nakyma=True):
        """Kuittaus palvelimelle; `nakyma` lisää sovelluksen viikon näkymän (hintakäyrä, sitova ja alustava suunnitelma)."""
        nyt = time.time()
        h = self.hass.data.get(HINNAT_AVAIN)
        k = self.p.kuvaus(nyt)
        k["hinnat_asti"] = h.asti(nyt) if h is not None else None
        if not nakyma:
            return k
        # 🔮 Alustava näkymä ennusteesta (enintään vuorokausi julkaistun yli): vain sovelluksen näytettäväksi, merkitty arvioksi. Ei ohjaa mitään.
        ennuste = h.ennuste(nyt, nyt + P.ALUSTAVA_S) if h is not None and hasattr(h, "ennuste") else {}
        k["ennuste"] = h.ennuste_tila(nyt) if h is not None and hasattr(h, "ennuste_tila") else None
        th, _ = self._hinnat(nyt)
        for r in k["saannot"]:
            r["sitova"] = self.p.sitova(r["entity_id"], th, nyt)
        # 📈 Hintakäyrä 7 vrk: julkaistut tunnit ja niiden jälkeen arvio. `ennuste: True` = katkoviiva («Arvio, voi muuttua»).
        viikko = h.ennuste(nyt, nyt + P.ALUSTAVA_S) if h is not None and hasattr(h, "ennuste") else {}
        h0 = int(nyt // P.TUNTI * P.TUNTI)
        k["hinnat"] = [{"alku": t, "snt": round(x, 3), "ennuste": False} for t, x in sorted(th.items()) if t >= h0] + \
            [{"alku": t, "snt": round(x, 3), "ennuste": True} for t, x in sorted(viikko.items()) if t not in th]
        if ennuste:
            for r in k["saannot"]:
                r["alustava"] = P.alustava(self.p.saannot[r["entity_id"]], th, ennuste, nyt, laite_max=self.p.laite_max.get(r["entity_id"]))
        return k


__all__ = ["PORSSI_AVAIN", "PorssiHallinta"]
