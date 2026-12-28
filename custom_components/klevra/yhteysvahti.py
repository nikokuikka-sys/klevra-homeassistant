"""🔙 Yhteysvahti: uusi versio, joka käynnistyy mutta ei saa yhteyttä Klevraan, palauttaa edellisen version kerran (Niko ja Home 1 25.12.2026).

Vain itsepäivityksen jälkeen (`.klevra_paivitys/tila.json`). Kun tällä versiolla on yksi onnistunut kysely, vahti poistuu pysyvästi.
Edellinen palautetaan vasta, kun Home Assistant on ollut käynnissä RAJA_S ja koko sen ajan Klevran palvelin on vastannut toista reittiä (/healthz)
mutta sillan kysely ei ole onnistunut. 🔴 EI palautusta: nettikatko, palvelimen katko tai virhe (5xx, 429), hylätty tunnus (401/403), lepäävä
kaksoismerkintä, HACS- tai käsin asennettu versio eikä puuttuva varakopio. Jokainen niistä aloittaa ajan alusta.
Kirjaus tehdään ENNEN tiedostojen vaihtoa: palautettu versio merkitään epäonnistuneeksi autopaivityksen tilaan, jota myös vanha versio lukee,
joten se ei asennu uudelleen ja omistaja saa ilmoituksen. Jos kirjaus ei onnistu (levy täynnä), mitään ei palauteta.

Raja: vahti on uuden version koodia. Jos koko integraatio ei lataudu, suojana on itsepäivityksen tuontitesti ja __init__-palautus.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
from pathlib import Path
import time

from . import itsepaivitys as I

_LOGGER = logging.getLogger(__name__)
AVAIN = "klevra_yhteysvahti"
RAJA_S = 15 * 60
TIKKI_S = 60
#: Pidempi väli tikkien välissä (kone nukkui tai silmukka oli jumissa) aloittaa ajan alusta.
KATKO_S = 180
_kello = time.monotonic
SYY = "ei_yhteytta_palautettu"
#: Vastaukset, joista tiedetään, ettei vika ole tässä versiossa.
EI_VERSION_VIKA = (401, 403, 429)


def _merkki(tyo: Path) -> Path:
    return tyo / "yhteys.json"


def _kirjoita(polku: Path, sisalto: dict) -> None:
    """Atominen kirjoitus levylle asti. Virhe → poikkeus."""
    vali = polku.with_suffix(".uusi")
    with open(vali, "w", encoding="utf-8") as f:
        json.dump(sisalto, f)
        f.flush()
        os.fsync(f.fileno())
    os.replace(vali, polku)
    if _lue(polku) != sisalto:
        raise OSError("kirjaus ei säilynyt")


def _lue(polku: Path):
    try:
        d = json.loads(polku.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else None
    except (OSError, ValueError):
        return None


def varakopio(tyo: Path):
    """Varakopion versio tai None."""
    m = _lue(tyo / "vanha" / "klevra" / "manifest.json")
    return str(m.get("version")) if m and m.get("domain") == "klevra" and (tyo / "vanha" / "klevra" / "__init__.py").is_file() else None


def aktivoi(tyo: Path, nykyinen: str):
    """Kutsutaan ennen kuin itsepäivityksen merkki poistuu. → odottava merkki tai None (vahtia ei tarvita)."""
    m = I.lue_merkki(tyo)
    if isinstance(m, dict) and m.get("versio") == nykyinen and m.get("edellinen") and m.get("edellinen") != nykyinen:
        merkki = {"versio": nykyinen, "edellinen": str(m["edellinen"])}
        _kirjoita(_merkki(tyo), merkki)
    else:
        merkki = _lue(_merkki(tyo))
    if merkki is None or merkki.get("versio") != nykyinen or varakopio(tyo) != merkki.get("edellinen"):
        poista(tyo)
        return None
    return merkki


def poista(tyo: Path) -> None:
    try:
        _merkki(tyo).unlink()
    except OSError:
        pass


class Laskuri:
    """Puhdas: kuinka kauan palvelin on vastannut mutta silta ei. `tikki` → True, kun palautuksen aika on."""

    def __init__(self, raja=RAJA_S):
        self._raja, self._alku, self._viime = raja, None, None

    def tikki(self, nyt, kaynnissa, palvelin_vastaa, ei_version_vika) -> bool:
        jatkuu = self._viime is not None and nyt - self._viime <= KATKO_S
        self._viime = nyt
        if not (kaynnissa and palvelin_vastaa) or ei_version_vika:
            self._alku = None
            return False
        if self._alku is None or not jatkuu:
            self._alku = nyt
        return nyt - self._alku >= self._raja


def ei_version_vika(hass) -> bool:
    """Palvelin vastasi sillalle virheellä, joka ei johdu lisäosan versiosta, tai mikään merkintä ei saa kysellä."""
    from .yksimerkinta import aktiiviset_sillat

    aktiiviset = aktiiviset_sillat(hass)
    if not aktiiviset:
        return False      # silta ei käynnistynyt lainkaan
    for s in aktiiviset:
        tila = getattr(s, "kysely_tila", None)
        if getattr(s, "tunnus_kelpaa", None) is not False and not (isinstance(tila, int) and (tila >= 500 or tila in EI_VERSION_VIKA)):
            return False
    return True


class Yhteysvahti:
    def __init__(self, hass, tyo: Path, merkki: dict, palvelin: str, tunnus):
        self.hass, self._tyo, self.merkki, self._palvelin, self._tunnus = hass, tyo, merkki, palvelin.rstrip("/"), tunnus
        self.laskuri = Laskuri(RAJA_S)
        self._tehtava = None
        self._valmis = self._palautetaan = False

    def kaynnista(self):
        self._tehtava = self.hass.async_create_background_task(self._aja(), "klevra-yhteysvahti")

    def lopeta(self):
        if self._tehtava is not None:
            self._tehtava.cancel()
            self._tehtava = None

    def onnistui(self):
        """Pääsilmukan kysely onnistui ja vastaus käsiteltiin: tämä versio toimii."""
        if self._valmis:
            return
        self._valmis = True
        if not self._palautetaan:       # kesken oleva kirjaus perutaan omassa tehtävässään
            self.lopeta()
        self.hass.data.pop(AVAIN, None)
        self.hass.async_add_executor_job(poista, self._tyo)

    async def _aja(self):
        while not self._valmis:
            await asyncio.sleep(TIKKI_S)
            try:
                if await self._kierros():
                    return
            except Exception as e:  # noqa: BLE001 — vahti ei saa pysäyttää mitään
                _LOGGER.debug("Klevra: yhteysvahdin kierros ei onnistunut (%s)", type(e).__name__)

    async def _hae(self, polku, otsakkeet=None):
        """Oma lyhyt istunto: ei sillan yhteyttä, joka voi olla juuri se rikki oleva osa. → (tila, runko) tai (None, None)."""
        import aiohttp
        from homeassistant.util.ssl import client_context

        try:
            async with aiohttp.ClientSession(connector=aiohttp.TCPConnector(ssl=client_context())) as s, \
                    s.get(self._palvelin + polku, headers=otsakkeet or {}, timeout=aiohttp.ClientTimeout(total=15)) as r:
                runko = await r.json(content_type=None)
                return r.status, runko if isinstance(runko, dict) else None
        except Exception:  # noqa: BLE001 — ei yhteyttä, aikakatkaisu tai muuta kuin JSONia
            return None, None

    async def palvelin_vastaa(self) -> bool:
        tila, runko = await self._hae("/healthz")
        return tila == 200 and bool(runko) and runko.get("ok") is True

    async def tunnus_kelpaa(self) -> bool:
        """Viimeinen tarkistus ennen palautusta: tunnus ja palvelimen kanta toimivat."""
        from .const import OTSAKE

        tila, runko = await self._hae("/api/silta/tila", {OTSAKE: self._tunnus()})
        return tila == 200 and bool(runko) and runko.get("ok") is True

    async def _kierros(self) -> bool:
        from homeassistant.core import CoreState

        # 🔴 ei is_running: se on tosi myös, kun Home Assistant vasta käynnistyy
        aika = self.laskuri.tikki(_kello(), self.hass.state is CoreState.running, await self.palvelin_vastaa(), ei_version_vika(self.hass))
        if not aika or self._valmis:
            return False
        if self._esteet():
            return False       # este lykkää, aika säilyy
        if not await self.tunnus_kelpaa():
            self.laskuri = Laskuri(RAJA_S)
            return False
        return await self._palauta()

    def _esteet(self):
        from .autopaivitys import palautuksen_esteet

        return palautuksen_esteet(self.hass)

    async def _palauta(self) -> bool:
        if self._valmis:
            return False
        uusi, vanha = self.merkki["versio"], self.merkki["edellinen"]
        auto = self.hass.data.get("klevra_autopaivitys")
        if auto is None or await self.hass.async_add_executor_job(varakopio, self._tyo) != vanha:
            return False
        self._palautetaan = True
        await self._kirjaa(auto, uusi, vanha)
        if self._valmis:       # yhteys syntyi juuri nyt: kirjaus takaisin, mitään ei vaihdettu
            await self._peru_kirjaus(auto)
            return False
        self._valmis = True

        def vaihda():
            poista(self._tyo)       # kerran: sekä onnistunut että epäonnistunut vaihto päättää vahdin
            return I.palauta(Path(self.hass.config.path("custom_components")), self._tyo)

        try:
            palautettu = await self.hass.async_add_executor_job(vaihda)
        except Exception as e:  # noqa: BLE001 — mitään ei vaihdettu (I.palauta): tämä versio jatkaa, eikä vahti yritä toista kertaa
            _LOGGER.warning("Klevra %s ei saanut yhteyttä palvelimeen, eikä edellistä versiota voitu palauttaa (%s)", uusi, type(e).__name__)
            self.hass.data.pop(AVAIN, None)
            await self._peru_kirjaus(auto)
            return True
        _LOGGER.warning("Klevra %s ei saanut yhteyttä palvelimeen %d minuutissa: palautettiin %s, Home Assistant käynnistyy uudelleen", uusi, RAJA_S // 60, palautettu)
        # esteet tarkistetaan vielä kerran juuri ennen käynnistystä, mutta palautus ei odota muita asennuksia
        auto._restart_myohemmin(time.time(), 5, heti=True, palautus=True)
        return True

    async def _kirjaa(self, auto, uusi, vanha):
        """Epäonnistunut versio pysyvästi muistiin. Vanha versio näkee keskeneräisen päivityksen, joka ei vaihtanut versiota:
        se ilmoittaa omistajalle ja palvelimelle eikä yritä samaa versiota enää."""
        from .autopaivitys import AIKARAJA_S, ITSE_ENTITEETTI

        auto.lopeta()
        auto._kierroksella = True       # tämä versio ei enää kuittaa omaa päivitystään onnistuneeksi
        self._ennen = (auto.tila.get("kesken"), dict(auto.tila["epaonnistuneet"]))
        auto.tila["epaonnistuneet"][ITSE_ENTITEETTI] = uusi
        auto.tila["kesken"] = {"entiteetti": ITSE_ENTITEETTI, "nimi": "Klevra Home", "ryhma": "klevra", "vanha": vanha, "uusi": uusi,
                               "aika": int(time.time()) - AIKARAJA_S - 60, "tapa": "heti", "syy": SYY}
        await auto.tallenna()
        polku = Path(self.hass.config.path(".storage", "klevra.autopaivitys"))

        def tarkista():
            d = (_lue(polku) or {}).get("data") or {}
            if (d.get("epaonnistuneet") or {}).get(ITSE_ENTITEETTI) != uusi:
                raise OSError("kirjaus ei säilynyt")
            _kirjoita(self._tyo / "palautettu.json", {"palautettu": uusi, "versioon": vanha, "syy": SYY, "aika": int(time.time())})

        try:
            await self.hass.async_add_executor_job(tarkista)
        except Exception:
            self._palautetaan = False
            await self._peru_kirjaus(auto)
            raise

    async def _peru_kirjaus(self, auto):
        auto.tila["kesken"], auto.tila["epaonnistuneet"] = self._ennen
        auto._kierroksella = False
        auto.kaynnista()
        await self.hass.async_add_executor_job(lambda: (self._tyo / "palautettu.json").unlink(missing_ok=True))
        await auto.tallenna()


async def kaynnista(hass, tyo: Path, nykyinen: str, palvelin: str, tunnus) -> None:
    """Ennen itsepäivityksen merkin poistoa. `tunnus` = funktio, joka antaa voimassa olevan tunnuksen."""
    vanha = hass.data.pop(AVAIN, None)
    if vanha is not None:
        vanha.lopeta()
    merkki = await hass.async_add_executor_job(aktivoi, tyo, nykyinen)
    if merkki is not None:
        hass.data[AVAIN] = v = Yhteysvahti(hass, tyo, merkki, palvelin, tunnus)
        v.kaynnista()
