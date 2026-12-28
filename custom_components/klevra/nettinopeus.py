"""🌐 Internetin nopeusmittaus kodin laitteesta (omistaja hyväksyi mallin 26.12.2026, klevra-home docs/suunnitelmat/INTERNET-NOPEUS-1226.md).

Lataus, lähetys ja viive joka yö klo 3–5 ja omistajan valitsemina lisäaikoina. Mittaus on omassa prosessissaan (nettinopeus_ajo.py), jotta
Home Assistantin silmukka ei odota sitä. Asetukset tulevat palvelimelta havaintovastauksessa (`nettinopeus`), tulokset lähtevät lisäosan tiedoissa ja
poistuvat jonosta vasta, kun palvelin kuittaa ne.

🔴 Mitään ei mitata, ennen kuin palvelin on antanut asetukset. `pois: true` lopettaa mittaukset.
🔴 Yksi mittaus kerrallaan, aikaraja AIKARAJA_S, ei koskaan `esteet_nyt`-tilanteessa (hälytys, palo, vuoto, päivitys, varmuuskopio …).
🔴 Viritetty hälytin ja sauna eivät estä mittausta (Niko 28.12.2026: tyhjässä mökissä ei voinut mitata koskaan). Mittaus täyttää nettiyhteyden, ja hälytyksen
   ilmoitus kulkee samaa yhteyttä, joten alkava hälytys lopettaa mittauksen heti (`_mittaa_vahdittuna`).
🔴 Vain luvut: ei IP-osoitetta, operaattoria eikä mittauspalvelimen sijaintia. 🔴 Epäonnistunut mittaus ei ole nolla: tulosta ei synny, vain syy.
"""
from __future__ import annotations

import asyncio
import json
import logging
import math
import random
import re
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

_LOGGER = logging.getLogger(__name__)
AVAIN = "klevra_nettinopeus"

#: 🔴 AINOA paikka, jossa mittauspiste on: oma ohjelma Cloudflaressa (klevra-home mittauspiste/, Niko 26.12.2026). Ei tallenna mitään.
MITTAUSPISTE = {"piste": "https://mittaus.klevra.io", "lataus": "/__down?bytes=", "lahetys": "/__up"}
OHJELMA = "nopeusmittaus/1"
MT = 1_000_000
#: Siirretyn datan yläraja yhdessä mittauksessa (tavua). Hitaalla verkolla `suunta_s` lopettaa aiemmin.
TAVALLINEN = {"lataus_max": 150 * MT, "lahetys_max": 50 * MT, "suunta_s": 6, "yhteyksia": 4}
KEVYT = {"lataus_max": 20 * MT, "lahetys_max": 5 * MT, "suunta_s": 4, "yhteyksia": 4}
AIKARAJA_S = 30
#: Prosessi lopettaa itse ennen pakkolopetusta, jotta jo saatu lataus ei katoa.
OMA_RAJA_S = 24
YO_ALKU_MIN, YO_ARVONTA_MIN, YO_LOPPU_MIN = 3 * 60, 90, 5 * 60
#: Este (sauna, päivitys …) siirtää lisäaikaa enintään näin paljon. Sen jälkeen mittaus jää väliin.
IKKUNA_S = 30 * 60
LISAAIKOJA = 4
JONO = 60
LAHTEE = 10
ODOTA_TEHTAVAA_S = 5
#: Asennusten tarkistus kysyy Supervisorilta. «Mittaa nyt» vastaa palvelimelle alle 8 sekunnissa, joten hidas vastaus ei saa viedä sitä aikaa.
ASENNUKSET_RAJA_S = 2
#: Hälytys huomataan tilan muutoksesta heti. Klevran oma palo- ja hälytintila luetaan lisäksi näin usein.
HALYTYS_VALI_S = 0.5
#: Päivityksen ja uudelleenkäynnistyksen esteet, jotka eivät koske mittausta (Niko 28.12.2026): mittaus ei vaikuta saunaan eikä viritykseen, ja
#: nimeen perustuva saunaeste tai aina viritetty hälytin voi olla päällä pysyvästi.
EI_ESTA = {"halytin_viritetty", "saunatila", "sauna"}
#: Esteet tärkeysjärjestyksessä: vastauksen ensimmäinen on se, joka kerrotaan käyttäjälle.
ESTEET = ("palohalytys", "vuoto_tai_palo", "halytys", "paivitys_kesken", "varmuuskopiointi", "spotify_liitos",
          "hallintatehtava", "komento_aivan_aiemmin")
LAJIT = ("yo", "lisa", "nyt")
SYYT = ("aikaraja", "ei_yhteytta", "mittauspiste_hylkasi", "virhe")
_KELLO = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
_TUNNISTE = re.compile(r"^[0-9a-f]{8,64}$")


class NettinopeusVirhe(ValueError):
    """Syykoodi käyttäjälle. `tiedot` kulkee vastaukseen (`este`: syykoodit, tärkein ensin)."""

    def __init__(self, syy, tiedot=None):
        super().__init__(syy)
        self.tiedot = tiedot or {}


class _Halytys(Exception):
    """Hälytys alkoi kesken mittauksen."""


def _luku(x, enintaan):
    return round(float(x), 1) if isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) and 0 < x <= enintaan else None


def puhdista(d) -> dict:
    """Prosessin tuloste → vain tunnetut luvut. Nolla ja outo arvo ovat puuttuva mittaus. Puhdas."""
    d = d if isinstance(d, dict) else {}
    tavut = d.get("tavut")
    lataus = _luku(d.get("lataus"), 100_000)
    syy = d.get("syy") if d.get("syy") in SYYT else None
    return {"lataus": lataus, "lahetys": _luku(d.get("lahetys"), 100_000), "viive": _luku(d.get("viive"), 60_000),
            "tavut": tavut if isinstance(tavut, int) and not isinstance(tavut, bool) and tavut >= 0 else 0, "syy": syy or ("virhe" if lataus is None else None)}


def asetukset(d) -> dict | None:
    """Palvelimen asetukset tarkistettuina, tai None (kelvotonta ei oteta käyttöön osittainkaan). Puhdas."""
    if not isinstance(d, dict) or not isinstance(d.get("lisaajat", []), list) or len(d.get("lisaajat", [])) > LISAAIKOJA:
        return None
    ajat = []
    for x in d.get("lisaajat", []):
        if not isinstance(x, dict) or not _KELLO.match(str(x.get("kello") or "")) or not isinstance(x.get("paivat"), list):
            return None
        paivat = sorted({p for p in x["paivat"] if type(p) is int and 1 <= p <= 7})
        if len(paivat) != len(x["paivat"]):
            return None
        ajat.append({"kello": x["kello"], "paivat": paivat, "paalla": x.get("paalla") is True})
    return {"yo": d.get("yo") is True, "kevyt": d.get("kevyt") is True, "lisaajat": ajat}


def eraantyneet(a, yo_min, tehty, nyt: datetime) -> dict:
    """Nyt mitattavat ajat {avain: päivä}. `nyt` on kodin aikaa. Puhdas.

    Suunniteltu hetki lasketaan kodin vyöhykkeellä: kesäaikaan siirryttäessä puuttuva 3.42 on 4.42, ja syksyn kahdesta samasta kellonajasta mitataan
    vain ensimmäisellä, koska päivä merkitään tehdyksi. Eilinen on mukana, jotta klo 23.50 mittaus voi siirtyä keskiyön yli."""
    if not a:
        return {}
    ulos, t = {}, nyt.timestamp()
    for ero in (1, 0):
        pv = nyt.date() - timedelta(days=ero)

        def hetki(minuutti, pv=pv):
            return datetime(pv.year, pv.month, pv.day, minuutti // 60, minuutti % 60, tzinfo=nyt.tzinfo).timestamp()

        ajat = []
        if a["yo"]:
            alku = hetki(yo_min)
            ajat.append(("yo", alku, max(hetki(YO_LOPPU_MIN), alku + 300)))
        for x in a["lisaajat"]:
            if x["paalla"] and pv.isoweekday() in x["paivat"]:
                alku = hetki(int(x["kello"][:2]) * 60 + int(x["kello"][3:]))
                ajat.append((x["kello"], alku, alku + IKKUNA_S))
        for avain, alku, loppu in ajat:
            if alku <= t < loppu and tehty.get(avain, "") < pv.isoformat():
                ulos[avain] = pv.isoformat()
    return ulos


async def aja(kevyt: bool = False, piste=None, raja: float = AIKARAJA_S, oma_raja: float = OMA_RAJA_S, komento=None) -> dict:
    """Yksi mittaus omassa prosessissaan. Ei heitä: virhe on `syy`. Prosessi lopetetaan aina, myös perutussa mittauksessa."""
    a = {**(piste or MITTAUSPISTE), **(KEVYT if kevyt else TAVALLINEN), "ohjelma": OHJELMA, "aikaraja_s": oma_raja}
    komento = komento or [sys.executable, "-I", str(Path(__file__).with_name("nettinopeus_ajo.py")), json.dumps(a)]
    p = None
    try:
        # Tyhjä ympäristö: Home Assistantin ympäristömuuttujissa on Supervisorin tunnus, jota mittaus ei tarvitse.
        p = await asyncio.create_subprocess_exec(*komento, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL, env={})
        ulos, _ = await asyncio.wait_for(p.communicate(), raja)
        return puhdista(json.loads(ulos))
    except asyncio.TimeoutError:
        return puhdista({"syy": "aikaraja"})
    except (OSError, ValueError):
        return puhdista({"syy": "virhe"})
    finally:
        if p is not None and p.returncode is None:
            try:
                p.kill()
            except ProcessLookupError:
                pass
            await p.wait()


class Nettinopeus:
    def __init__(self, hass, mittaa=aja, kello=time.time, arvo=random.randrange):
        from homeassistant.helpers.storage import Store

        self.hass, self._mittaa, self._kello, self._arvo = hass, mittaa, kello, arvo
        self._varasto = Store(hass, 1, "klevra.nettinopeus")
        self.asetukset, self.tunniste, self.yo_min = None, None, None
        self.tehty, self.jono, self.virhe = {}, [], None
        self.kesken = False
        self._tyo = None
        self._purut = []

    async def lataa(self):
        d = await self._varasto.async_load()
        d = d if isinstance(d, dict) else {}
        self.asetukset = asetukset(d.get("asetukset"))
        self.tunniste = d.get("tunniste") if self.asetukset and _TUNNISTE.match(str(d.get("tunniste") or "")) else None
        self.tehty = {k: v for k, v in d["tehty"].items() if isinstance(v, str)} if isinstance(d.get("tehty"), dict) else {}
        self.jono = [x for x in d["jono"] if isinstance(x, dict)][-JONO:] if isinstance(d.get("jono"), list) else []
        y = d.get("yo_min")
        if type(y) is int and YO_ALKU_MIN <= y < YO_ALKU_MIN + YO_ARVONTA_MIN:
            self.yo_min = y
        else:
            # Arvotaan kerran kotia kohden ja talletetaan: kodit eivät mittaa yhtä aikaa, ja saman kodin yöt ovat vertailukelpoisia.
            self.yo_min = YO_ALKU_MIN + self._arvo(YO_ARVONTA_MIN)
            await self.tallenna()

    async def tallenna(self):
        await self._varasto.async_save({"asetukset": self.asetukset, "tunniste": self.tunniste, "yo_min": self.yo_min, "tehty": self.tehty, "jono": self.jono})

    def kaynnista(self):
        from homeassistant.helpers.event import async_track_time_interval

        self._purut.append(async_track_time_interval(self.hass, self.kierros, timedelta(minutes=1)))

    def lopeta(self):
        for p in self._purut:
            p()
        self._purut = []
        if self._tyo is not None:
            self._tyo.cancel()

    def _nyt(self) -> datetime:
        """Kodin aika (Home Assistantin vyöhyke, kesäaika mukana)."""
        from homeassistant.util import dt as dt_util

        return datetime.fromtimestamp(self._kello(), dt_util.get_default_time_zone())

    # ── Palvelin ──
    def tiedot(self) -> dict:
        """Lisäosan tietoihin jokaisessa kutsussa. Sama tulos voi lähteä monta kertaa: palvelin tunnistaa sen ajasta."""
        return {"tunniste": self.tunniste, "kesken": self.kesken, **({"tulokset": self.jono[:LAHTEE]} if self.jono else {}), **({"virhe": self.virhe} if self.virhe else {})}

    async def vastaus(self, data):
        """Palvelimen `nettinopeus`: {saatu?: [aika], asetukset?, tunniste?, pois?}. Puuttuva kenttä ei muuta mitään."""
        d = data.get("nettinopeus") if isinstance(data, dict) else None
        if not isinstance(d, dict):
            return
        muuttui = False
        if isinstance(d.get("saatu"), list):
            jaa = [x for x in self.jono if x.get("aika") not in d["saatu"]]
            muuttui, self.jono = len(jaa) != len(self.jono), jaa
        if d.get("pois") is True:
            muuttui = muuttui or self.asetukset is not None or bool(self.jono)
            self.asetukset, self.tunniste, self.jono, self.virhe = None, None, [], None
        elif _TUNNISTE.match(str(d.get("tunniste") or "")) and d["tunniste"] != self.tunniste:
            uusi = asetukset(d.get("asetukset"))
            if uusi is not None:
                self.asetukset, self.tunniste, muuttui = uusi, d["tunniste"], True
                # Juuri lisätty, jo mennyt kellonaika ei käynnistä mittausta heti.
                self.tehty = {**{k: v for k, v in self.tehty.items() if k == "yo" or k in {x["kello"] for x in uusi["lisaajat"]}},
                              **eraantyneet(uusi, self.yo_min, self.tehty, self._nyt())}
        if muuttui:
            await self.tallenna()

    # ── Mittaus ──
    def _esteet(self, hiljaa_s=None) -> list:
        """Päivityksen esteet ilman viritettyä hälytintä ja saunaa, käynnissä olevat hälytykset mukana."""
        from .autopaivitys import HETI_HILJAA_S, halytykset, heti_esteet

        # Palo ja vuoto vain `halytykset`-listasta: siellä kuitattu anturi ei enää estä.
        syyt = set(heti_esteet(self.hass, hiljaa_s=HETI_HILJAA_S if hiljaa_s is None else hiljaa_s)) - EI_ESTA - {"vuoto_tai_palo"}
        return sorted(syyt | set(halytykset(self.hass)), key=lambda x: (ESTEET.index(x) if x in ESTEET else len(ESTEET), x))

    async def esteet_nyt(self, hiljaa_s=None) -> list:
        """Esteet tärkein ensin. Vanhentunut `in_progress` ei estä (paivitysjono.kesken), eikä hidas Supervisor pidä vastausta."""
        from .autopaivitys import esteet_ja_asennukset

        syyt = self._esteet(hiljaa_s)
        try:
            syyt = await asyncio.wait_for(esteet_ja_asennukset(self.hass, syyt), ASENNUKSET_RAJA_S)
        except asyncio.TimeoutError:
            pass
        return sorted(syyt, key=lambda x: (ESTEET.index(x) if x in ESTEET else len(ESTEET), x))

    async def _mittaa_vahdittuna(self, kevyt):
        """Mittaus, joka loppuu heti hälytykseen. 🔴 Mittaus täyttää nettiyhteyden, jota hälytyksen ilmoitus ja kuulutus tarvitsevat."""
        from homeassistant.core import callback

        from .autopaivitys import _halyttaa, halytykset

        seis = asyncio.Event()

        @callback
        def muuttui(e):
            st = e.data.get("new_state")
            if st is not None and _halyttaa(self.hass, st):
                seis.set()

        async def vahti():
            while not seis.is_set() and not halytykset(self.hass):
                try:
                    await asyncio.wait_for(seis.wait(), HALYTYS_VALI_S)
                except asyncio.TimeoutError:
                    pass

        if halytykset(self.hass):
            raise _Halytys
        pura = self.hass.bus.async_listen("state_changed", muuttui)
        tyot = [asyncio.ensure_future(vahti()), asyncio.ensure_future(self._mittaa(kevyt))]
        try:
            await asyncio.wait(tyot, return_when=asyncio.FIRST_COMPLETED)
            if tyot[1].done():
                return tyot[1].result()
            tyot[0].result()                # vahdin oma virhe on epäonnistunut mittaus, ei hälytys
            raise _Halytys
        finally:
            pura()
            for t in tyot:
                t.cancel()
            await asyncio.gather(*tyot, return_exceptions=True)      # prosessi on lopetettu, ennen kuin tästä palataan

    async def kierros(self, _hetki=None):
        """Minuutin välein. Este ei peru mittausta: sitä yritetään ikkunan loppuun asti, ja sitten se jää väliin."""
        if self.kesken:
            return
        nyt = eraantyneet(self.asetukset, self.yo_min, self.tehty, self._nyt())
        if not nyt:
            return
        if await self.esteet_nyt() or self.kesken:
            return
        self.tehty = {**self.tehty, **nyt}
        self._aloita("yo" if "yo" in nyt else "lisa")

    async def pyyda(self) -> dict:
        """«Mittaa nyt»: aloittaa taustalla ja palaa heti. Este on virhe `mittaus_ei_nyt`, jonka `este` kertoo tarkan syyn. Samat esteet kuin ajastetussa, mutta ilman jälkirauhaa: sivun avaaminen on itsekin
        juuri valmistunut tehtävä, ja kahden minuutin odotus estäisi napin aina."""
        for _ in range(ODOTA_TEHTAVAA_S * 2):
            if self.kesken:
                raise NettinopeusVirhe("mittaus_kesken")
            este = self._esteet(0)
            if este != ["hallintatehtava"]:
                break
            await asyncio.sleep(0.5)
        este = await self.esteet_nyt(0)
        if self.kesken:                     # toinen pyyntö ehti ensin tarkistuksen aikana
            raise NettinopeusVirhe("mittaus_kesken")
        if este:
            raise NettinopeusVirhe("mittaus_ei_nyt", {"este": este})
        self._aloita("nyt")
        return {"aloitettu": True}

    def _aloita(self, laji):
        # Lippu ennen tehtävää: toinen pyyntö samassa silmukan kierroksessa ei saa aloittaa rinnalle.
        self.kesken = True
        self._tyo = self.hass.async_create_background_task(self._aja(laji), "klevra-nettinopeus")
        self._tyo.add_done_callback(self._loppui)

    def _loppui(self, tyo):
        """Myös peruttu tai kaatunut mittaus vapauttaa vuoron. Vanha tehtävä ei vapauta uuden vuoroa."""
        if self._tyo is tyo:
            self.kesken, self._tyo = False, None

    async def _aja(self, laji):
        kevyt, aika = bool(self.asetukset and self.asetukset["kevyt"]), int(self._kello())
        try:
            t = await self._mittaa_vahdittuna(kevyt)
        except _Halytys:
            _LOGGER.info("Klevra: nopeusmittaus lopetettiin, koska hälytys alkoi")
            t = {**puhdista(None), "syy": "halytys"}
        except Exception as e:  # noqa: BLE001 — odottamaton virhe on epäonnistunut mittaus, ei jumiin jäänyt vuoro
            _LOGGER.warning("Klevra: nopeusmittaus keskeytyi (%s)", type(e).__name__)
            t = puhdista(None)
        self.kesken = False
        if t["lataus"] is None:
            self.virhe = {"aika": aika, "syy": t["syy"]}
            _LOGGER.info("Klevra: internetin nopeutta ei saatu mitattua (%s)", t["syy"])
        else:
            self.virhe = None
            self.jono = (self.jono + [{"aika": aika, "laji": laji, "kevyt": kevyt, **{k: t[k] for k in ("lataus", "lahetys", "viive", "tavut")}}])[-JONO:]
        await self.tallenna()
        await self._laheta()

    async def _laheta(self):
        """Tulos palvelimelle heti. Virhe ei haittaa: jono lähtee seuraavan kutsun mukana."""
        from .yksimerkinta import aktiiviset_sillat

        for silta in aktiiviset_sillat(self.hass):
            if hasattr(silta, "laheta_heti"):
                await silta.laheta_heti([])
                break
