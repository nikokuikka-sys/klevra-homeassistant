"""Kodinkoneen kertakäynnistys kotona, Home Assistant -kerros (säännöt: koneajastus.py). Ominaisuus `kone_kotona`.

Kirjoittaa saman kerta-automaation kuin palvelin (`automaatio_kirjoita`), samoilla tarkistuksilla (suojatut laitteet, automaatioiden katto).
Ilman käyttäjän pyyntöä (`kone_ajastus`) ei ole sääntöjä, eikä tämä tee mitään.
🔴 Siirto (uudet hinnat) tehdään vain, jos automaatio on Home Assistantissa yhä olemassa, päällä ja täsmälleen sellainen kuin Klevra sen kirjoitti.
   Käyttäjä poisti, sammutti tai muokkasi sitä → sääntö raukeaa, eikä mitään kirjoiteta. Siirrosta kerrotaan puhelimeen.
🔴 Kirjoitus tai lataus, joka ei palaa: odotus päättyy 60 s:ssa. Työ jatkuu taustalla, aie jää, ja tiedosto ratkaisee, kun työ päättyy.
🔴 Sähkökatko kesken kirjoituksen (katselmus K3): aie tallennetaan ennen automaation kirjoitusta, ja käynnistyksessä automaatiotiedosto ratkaisee, kumpi
   hetki on voimassa. Täsmäytys vain lukee tiedostoa: se ei kirjoita automaatiota, joten se ei voi käynnistää konetta toista kertaa eikä palauttaa poistettua.
"""
import asyncio
import logging
import time

from homeassistant.helpers.storage import Store

from . import koneajastus as K
from .porssiohjaus import tuntihinnat

_LOGGER = logging.getLogger(__name__)
KONE_AVAIN = "klevra_koneajastus"
HINNAT_AVAIN = "klevra_hinnat"
ILMOITUS_S = 3600
RAJA_S = 60


class _Kesken(Exception):
    """Kirjoitus ei päättynyt ajassa. Se jatkuu taustalla, eikä sen tulosta vielä tiedetä."""


class KoneajastusKoti:
    def __init__(self, hass, kirjoita=None, siirra=None, kumpi=None):
        """`kirjoita(paketti)` = Hallinta._kone_kirjoita, `siirra(vanha, uusi)` = Hallinta._kone_siirra, `kumpi(paketit)` = Hallinta._kone_kumpi (testit antavat omat)."""
        self.hass = hass
        self._varasto = Store(hass, 1, "klevra.koneajastus")
        self.k = K.Koneajastukset()
        self._kirjoita = kirjoita
        self._siirra = siirra
        self._kumpi = kumpi
        self._kesken = {}   # tunnus → taustalla jatkuva kirjoitus: aietta ei täsmäytetä ennen kuin se on päättynyt
        self._lukko = asyncio.Lock()   # yksi muutos kerrallaan: kaksi hintatoimitusta peräkkäin ei saa nähdä toistensa keskeneräistä siirtoa
        self._ilmoitukset = []
        self._purut = []

    async def lataa(self):
        self.k = K.Koneajastukset(await self._varasto.async_load())
        await self.tasmaa()
        await self._tarkista_saannot()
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

    async def tasmaa(self):
        """Keskeytyneet kirjoitukset automaatiotiedoston mukaan. Ei kirjoita automaatioita. Tiedostoa ei voi lukea → aie jää, ja yritetään uudelleen myöhemmin."""
        if not self.k.aikeet or self._kumpi is None:
            return
        for t, aie in list(self.k.aikeet.items()):
            if t in self._kesken:
                continue
            vanha = self.k.a.get(t)
            try:
                n = await self._kumpi([K.paketti(x) for x in (aie, vanha) if x is not None])
            except Exception:  # noqa: BLE001
                _LOGGER.exception("kodinkoneen keskeytynyttä ajastusta ei voitu tarkistaa")
                continue
            if self.k.aikeet.get(t) is not aie:
                continue   # käyttäjä ehti muuttaa tai poistaa ajastuksen
            del self.k.aikeet[t]
            if n == 0:
                self.k.a[t] = aie      # kirjoitus ehti tiedostoon: uusi hetki on voimassa
                if vanha is not None and aie.get("siirto") and aie["alku"] > time.time():
                    self._kerro(vanha, aie)
            elif n is None:
                self.k.a.pop(t, None)  # tiedostossa on jotain muuta tai ei mitään: käyttäjän teko voittaa
            await self.tallenna()

    async def _tarkista_saannot(self):
        """Käynnistyksessä: sääntö, jonka automaatio ei ole tiedostossa sellaisenaan, raukeaa. Levyt eivät välttämättä tallentuneet kirjoitusjärjestyksessä, kun virta katkesi.
        Tiedostossa oleva Klevran kirjoittama hetki näkyy sen jälkeen kiinteänä ajastuksena (koneajastus.rivista), eikä koti siirrä sitä."""
        for t, s in list(self.k.a.items()) if self._kumpi is not None else []:
            try:
                if t in self.k.aikeet or await self._kumpi([K.paketti(s)]) is not None or self.k.a.get(t) is not s:
                    continue
            except Exception:  # noqa: BLE001 — tiedostoa ei voi lukea: ei päätellä mitään
                _LOGGER.exception("kodinkoneen ajastusta ei voitu tarkistaa käynnistyksessä")
                continue
            await self.unohda(t)

    async def _odota(self, t, tyo):
        """Odottaa kirjoitusta enintään RAJA_S. Työtä ei peruta: levyn kirjoitusta ei voi pysäyttää, ja keskeytetty lataus jättäisi automaatioita lataamatta."""
        tehtava = asyncio.ensure_future(tyo)
        self._kesken[t] = tehtava
        try:
            await asyncio.wait({tehtava}, timeout=RAJA_S)
        finally:
            if tehtava.done():
                self._kesken.pop(t, None)
            else:
                tehtava.add_done_callback(lambda x: self._paattyi(t, x))
        if tehtava.done():
            return tehtava.result()
        raise _Kesken

    def _paattyi(self, t, tehtava):
        self._kesken.pop(t, None)
        if not tehtava.cancelled() and tehtava.exception() is not None:
            _LOGGER.warning("kodinkoneen ajastuksen myöhästynyt kirjoitus päättyi virheeseen: %s", type(tehtava.exception()).__name__)
        self._jalki = asyncio.ensure_future(self._jalkeen())

    async def _jalkeen(self):
        async with self._lukko:
            await self.tasmaa()

    async def _vie(self, s):
        self.k.aikeet[s["tunnus"]] = s
        await self.tallenna()
        try:
            await self._odota(s["tunnus"], self._kirjoita(K.paketti(s)))
        except _Kesken:
            raise K.KoneVirhe("kirjoitus_kesken") from None   # palvelin ajastaa kuten ennen: sama tunnus, joten ajastuksia on yksi
        except BaseException:
            await self.tasmaa()
            raise
        if self.k.aikeet.pop(s["tunnus"], None) is s:
            self.k.a[s["tunnus"]] = s
        await self.tallenna()

    async def aseta(self, tiedot):
        async with self._lukko:
            await self.tasmaa()
            nyt = time.time()
            s = self.k.uusi(tiedot, self._hinnat(nyt), nyt)
            if s["tunnus"] in self._kesken:
                raise K.KoneVirhe("kirjoitus_kesken")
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
        self._laheta({"laji": "kone_siirto", "tunnus": uusi["tunnus"], "nimi": uusi["nimi"], **uusi["siirto"]})

    def ei_kaynnistynyt(self, paketti):
        """Luvattu hetki meni ohi, eikä automaatio lauennut (hallinta._kone_tarkista_kaynnistys). Yörauhan päättää palvelin lajin mukaan."""
        self._laheta({"laji": "kone_ei_kaynnistynyt", "tunnus": paketti["tunnus"], "nimi": paketti["nimi"], "kello": paketti["kello"], "paiva": paketti["paiva"],
                      "teksti": f"Kone ei käynnistynyt klo {int(paketti['kello'][:2])}.{paketti['kello'][3:]}. Käynnistä se itse tai ajasta uudelleen."})

    def _laheta(self, rivi):
        """Yksi rivi konetta kohden: uusin korvaa edellisen."""
        self._ilmoitukset = [x for x in self._ilmoitukset if x["tunnus"] != rivi["tunnus"]] + [{**rivi, "luotu": int(time.time())}]
        for silta in list((self.hass.data.get("klevra") or {}).values()):
            if hasattr(silta, "laheta_ilmoitukset_heti"):
                self.hass.async_create_task(silta.laheta_ilmoitukset_heti())

    async def unohda(self, tunnus):
        """Palvelin tai käyttäjä kirjoitti tai poisti saman tunnuksen ajastuksen: koti ei enää siirrä sitä."""
        if self.k.unohda(tunnus):
            await self._varasto.async_save(self.k.talteen())

    async def hinnat_muuttui(self):
        async with self._lukko:
            await self.tasmaa()
            nyt = time.time()
            for s in self.k.siirrot(self._hinnat(nyt), nyt):
                if s["tunnus"] in self.k.aikeet:
                    continue   # edellinen kirjoitus on yhä tarkistamatta
                try:
                    await self._siirto(s)
                except _Kesken:
                    _LOGGER.warning("kodinkoneen ajastuksen siirto ei valmistunut ajassa: %s", s["tunnus"])
                except Exception:  # noqa: BLE001 — tiedosto ratkaisee, kumpi hetki jäi voimaan
                    _LOGGER.exception("kodinkoneen ajastuksen siirto ei onnistunut")
                    await self.tasmaa()

    async def _siirto(self, s):
        t, vanha = s["tunnus"], self.k.a[s["tunnus"]]
        s["siirto"] = K.siirtotieto(vanha, s)   # levylle: näkymä kertoo viimeisimmän siirron myös uudelleenkäynnistyksen jälkeen
        self.k.aikeet[t] = s
        await self.tallenna()
        tulos = await self._odota(t, self._siirra(K.paketti(vanha), K.paketti(s)))
        if tulos == "lataus_kesken":
            return await self.tasmaa()   # tiedostossa on nyt aikaisempi hetki
        if self.k.aikeet.pop(t, None) is not s:
            return   # palvelin tai käyttäjä kirjoitti tai poisti ajastuksen samaan aikaan
        if tulos == "muuttunut":
            _LOGGER.info("kodinkoneen ajastus on poistettu tai muutettu Home Assistantissa, sitä ei enää siirretä: %s", t)
            self.k.unohda(t)
        elif tulos == "siirretty":
            self.k.a[t] = s
        await self.tallenna()
        if tulos == "siirretty":
            self._kerro(vanha, s)


__all__ = ["KONE_AVAIN", "KoneajastusKoti"]
