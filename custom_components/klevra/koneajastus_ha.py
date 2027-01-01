"""Kodinkoneen kertakäynnistys kotona, Home Assistant -kerros (säännöt: koneajastus.py). Ominaisuus `kone_kotona`.

Kirjoittaa saman kerta-automaation kuin palvelin (`automaatio_kirjoita`), samoilla tarkistuksilla (suojatut laitteet, automaatioiden katto).
Ilman käyttäjän pyyntöä (`kone_ajastus`) ei ole sääntöjä, eikä tämä tee mitään.
🔴 Siirto (uudet hinnat) tehdään vain, jos automaatio on Home Assistantissa yhä olemassa, päällä ja täsmälleen sellainen kuin Klevra sen kirjoitti.
   Käyttäjä poisti, sammutti tai muokkasi sitä → sääntö raukeaa, eikä mitään kirjoiteta. Siirrosta kerrotaan puhelimeen.
"""
import logging
import time

from homeassistant.helpers.storage import Store

from . import koneajastus as K
from .porssiohjaus import tuntihinnat

_LOGGER = logging.getLogger(__name__)
KONE_AVAIN = "klevra_koneajastus"
HINNAT_AVAIN = "klevra_hinnat"
ILMOITUS_S = 3600


class KoneajastusKoti:
    def __init__(self, hass, kirjoita=None, siirra=None):
        """`kirjoita(paketti)` = Hallinta._kone_kirjoita, `siirra(vanha, uusi)` = Hallinta._kone_siirra (testit antavat omat)."""
        self.hass = hass
        self._varasto = Store(hass, 1, "klevra.koneajastus")
        self.k = K.Koneajastukset()
        self._kirjoita = kirjoita
        self._siirra = siirra
        self._ilmoitukset = []
        self._purut = []

    async def lataa(self):
        self.k = K.Koneajastukset(await self._varasto.async_load())
        h = self.hass.data.get(HINNAT_AVAIN)
        if h is not None and hasattr(h, "lisaa_kuuntelija"):
            self._purut.append(h.lisaa_kuuntelija(self.hinnat_muuttui))

    async def tallenna(self):
        await self._varasto.async_save(self.k.talteen())

    def lopeta(self):
        for p in self._purut:
            p()
        self._purut = []

    def _hinnat(self, nyt):
        h = self.hass.data.get(HINNAT_AVAIN)
        return tuntihinnat(h.vali(nyt - 3600, nyt + 8 * 86400)) if h is not None else {}

    async def _vie(self, s):
        await self._kirjoita(K.paketti(s))
        self.k.a[s["tunnus"]] = s
        await self._varasto.async_save(self.k.talteen())

    async def aseta(self, tiedot):
        nyt = time.time()
        s = self.k.uusi(tiedot, self._hinnat(nyt), nyt)
        await self._vie(s)
        p = K.paketti(s)
        return {"tunnus": s["tunnus"], "alku": int(s["alku"]), "loppu": int(s["alku"] + s["kesto_min"] * 60), "kello": p["kello"], "paiva": p["paiva"], "keskihinta_snt": s["snt"],
                "takaraja": int(s["takaraja"]), "voi_siirtya": s["siirto_max_min"] != 0, "siirto_max_min": s["siirto_max_min"]}

    @property
    def ilmoitukset(self):
        """Puhelimeen lähtevät (__init__._ilmoitukset_ulos)."""
        nyt = time.time()
        return [x for x in self._ilmoitukset if 0 <= nyt - x["luotu"] < ILMOITUS_S]

    @ilmoitukset.setter
    def ilmoitukset(self, x):
        self._ilmoitukset = list(x)

    def _kerro(self, vanha, uusi):
        """Käyttäjälle luvattu kellonaika muuttui."""
        v, u = K.paketti(vanha), K.paketti(uusi)
        self._ilmoitukset = [x for x in self._ilmoitukset if x["tunnus"] != uusi["tunnus"]] + [
            {"laji": "kone_siirto", "tunnus": uusi["tunnus"], "nimi": uusi["nimi"], "luotu": int(time.time()), "vanha": {"kello": v["kello"], "paiva": v["paiva"]},
             "uusi": {"kello": u["kello"], "paiva": u["paiva"]}, "snt": [vanha["snt"], uusi["snt"]]}]
        for silta in list((self.hass.data.get("klevra") or {}).values()):
            if hasattr(silta, "laheta_ilmoitukset_heti"):
                self.hass.async_create_task(silta.laheta_ilmoitukset_heti())

    async def unohda(self, tunnus):
        """Palvelin tai käyttäjä kirjoitti tai poisti saman tunnuksen ajastuksen: koti ei enää siirrä sitä."""
        if self.k.unohda(tunnus):
            await self._varasto.async_save(self.k.talteen())

    async def hinnat_muuttui(self):
        nyt = time.time()
        for s in self.k.siirrot(self._hinnat(nyt), nyt):
            try:
                vanha = self.k.a[s["tunnus"]]
                tulos = await self._siirra(K.paketti(vanha), K.paketti(s))
                if tulos == "muuttunut":
                    _LOGGER.info("kodinkoneen ajastus on poistettu tai muutettu Home Assistantissa, sitä ei enää siirretä: %s", s["tunnus"])
                    await self.unohda(s["tunnus"])
                elif tulos == "siirretty" and self.k.a.get(s["tunnus"]) is vanha:
                    self.k.a[s["tunnus"]] = s
                    await self.tallenna()
                    self._kerro(vanha, s)
            except Exception:  # noqa: BLE001 — vanha automaatio jää voimaan
                _LOGGER.exception("kodinkoneen ajastuksen siirto ei onnistunut")


__all__ = ["KONE_AVAIN", "KoneajastusKoti"]
