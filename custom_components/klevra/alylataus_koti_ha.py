"""Auton latauksen suunnitelma kotona, Home Assistant -kerros (säännöt: alylataus_asetus.py, laskenta: alylataus_koti.py). Ominaisuus `alylataus_kotona`.

🔴 EI KYTKETTY LATURIIN: tämä tiedosto ei kutsu yhtään palvelua, ei kuuntele laturia eikä anna aikataulua moottorille (lataus_aikataulu_ha.py).
Asetukset säilyvät levyllä (Store «klevra.alylataus»). Suunnitelma lasketaan, kun sitä kysytään, kodin hintavarastosta.
"""
import time

from homeassistant.helpers.storage import Store

from . import alylataus_asetus as S

ALYLATAUS_AVAIN = "klevra_alylataus"
HINNAT_AVAIN = "klevra_hinnat"
JULKAISTUT_S = 48 * 3600


class AlylatausKoti:
    def __init__(self, hass):
        self.hass = hass
        self._varasto = Store(hass, 1, "klevra.alylataus")
        self.s = S.Asetukset()

    async def lataa(self):
        self.s = S.Asetukset(await self._varasto.async_load())

    async def tallenna(self):
        await self._varasto.async_save(self.s.talteen())

    def lopeta(self):
        """Ei ajastimia eikä kuuntelijoita."""

    async def aseta(self, tiedot):
        self.s.aseta(tiedot, time.time())
        await self._varasto.async_save(self.s.talteen())
        return self.kuvaus()

    def _anturi(self, eid):
        st = self.hass.states.get(eid) if eid else None
        try:
            v = float(st.state) if st is not None else None
        except (TypeError, ValueError):
            return None   # unavailable, unknown
        return v if v is not None and 0 <= v <= 100 else None

    def kuvaus(self):
        nyt = time.time()
        h = self.hass.data.get(HINNAT_AVAIN)
        hinnat = {t: x for t, x in h.vali(nyt, nyt + JULKAISTUT_S) if x is not None} if h is not None else {}
        ennuste = h.ennuste(nyt, nyt + S.LISA_S) if h is not None and hasattr(h, "ennuste") else {}
        return [S.suunnitelma(a, self.s.varaus_nyt(t, self._anturi(a["soc_anturi"]), nyt), hinnat, ennuste, nyt) for t, a in sorted(self.s.a.items())]


__all__ = ["ALYLATAUS_AVAIN", "AlylatausKoti"]
