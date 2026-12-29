"""Testit OIKEALLA Home Assistant -ytimellä (pytest-homeassistant-custom-component). Kansio `tests/` ajetaan ilman HA:ta;
nämä ovat erikseen, koska merkintöjen elinkaarta (kaksi merkintää, poisto, uudelleenlataus) ei voi todentaa tyngillä.

Aja: pip install -r tests_ha/vaatimukset.txt && python -m pytest tests_ha -c tests_ha/pytest.ini"""
import json
import gzip
import asyncio
import gc
import pathlib
import sys
import threading

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import custom_components.klevra as K  # noqa: E402  ennen HA:n omaa testikansiota
import custom_components.klevra.config_flow as CF  # noqa: E402


@pytest.fixture(autouse=True)
def pysahdysvahti_loppuun(verify_cleanup):
    """Pysähdysvahdin säie saa lopetuspyynnön, kun merkintä puretaan, mutta kuormitetulla koneella se ehtii loppua vasta hetken päästä.
    Ilman odotusta verify_cleanup kaatoi satunnaisen testin. Säie, joka ei lopu lainkaan, kaataa testin yhä."""
    vanhat = set(threading.enumerate())
    yield
    for s in set(threading.enumerate()) - vanhat:
        if s.name == "klevra-pysahdysvahti":
            s.join(5)


VANHA, UUSI, KOLMAS = "klv_vanha" + "a" * 27, "klv_uusi_" + "b" * 27, "klv_kolmas" + "c" * 26
PUH, KOS = "fan.kylpy", "sensor.kosteus"


class Vastaus:
    def __init__(self, status):
        self.status, self.komennot, self.kierto = status, [], None

    async def json(self):
        return {"ok": True, "koti_id": 1, "komennot": self.komennot, "hallinta": [], "seuraava_s": 300,
                **({"uusi_tunnus": self.kierto} if self.kierto else {})}


class Palvelin:
    """Klevran palvelin: tunnus → HTTP-tila (oletus 401). `kutsut` = käytetyt tunnukset järjestyksessä."""

    def __init__(self):
        self.tilat = {UUSI: 200, VANHA: 401, KOLMAS: 200}
        self.kutsut = []
        self.havainnot = []      # tunnukset, joilla lähetettiin havaintoja (= otetaan vastaan komentoja)
        self.kierto = None       # seuraavan havaintovastauksen `uusi_tunnus` (kerran)
        self.komennot = {}       # tunnus → kerran annettavat komennot

    async def _kutsu(self, headers):
        t = next(iter(headers.values()))
        self.kutsut.append(t)
        await asyncio.sleep(0)
        st = self.tilat.get(t, 401)
        if st == "verkko":
            raise OSError("ei yhteyttä")
        return Vastaus(st)

    async def post(self, url, headers=None, **_k):
        t = next(iter(headers.values()))
        self.havainnot.append(t)
        v = await self._kutsu(headers)
        v.komennot = self.komennot.pop(t, []) if v.status == 200 else []
        if v.status == 200:
            v.kierto, self.kierto = self.kierto, None
        return v

    async def get(self, url, headers=None, **_k):
        return await self._kutsu(headers)


@pytest.fixture(autouse=True)
async def _omat(pysahdysvahti_loppuun, hass, enable_custom_integrations):
    yield
    # Testikehys purkaisi kaikki merkinnät samalla hetkellä; käyttäjä poistaa ne yksi kerrallaan.
    for e in hass.config_entries.async_entries("klevra"):
        if e.state.recoverable:
            await hass.config_entries.async_unload(e.entry_id)
    await hass.async_block_till_done()


@pytest.fixture(autouse=True)
def ei_laitteen_lukuja(monkeypatch):
    """Laitteen mittarit lukisivat testikoneen oikeita tietoja taustalla, ja anturit syntyisivät kesken testin. test_laitemittari_ha antaa omat lukunsa."""
    from custom_components.klevra import laitemittari

    monkeypatch.setattr(laitemittari, "lue", lambda _k=None: {})


@pytest.fixture(autouse=True)
def pika(monkeypatch):
    """Tulosten oma istunto (pikayhteys.py) ohjataan samaan valepalvelimeen kuin muutkin; `rungot` = mitä sen kautta kulki."""
    from custom_components.klevra import pikayhteys

    class Pika:
        def __init__(self):
            self.rungot, self.suljettu = [], False

        async def post(self, *a, **k):
            data = k.get("data")
            if (k.get("headers") or {}).get("Content-Encoding") == "gzip":
                data = gzip.decompress(data)
            self.rungot.append(json.loads(data))
            return await K.async_get_clientsession(None).post(*a, **k)

        async def get(self, *a, **k):
            return await K.async_get_clientsession(None).get(*a, **k)

        async def close(self):
            self.suljettu = True

    p = Pika()
    monkeypatch.setattr(pikayhteys, "luo", lambda *_: p)
    return p


@pytest.fixture
def palvelin(monkeypatch):
    p = Palvelin()
    monkeypatch.setattr(K, "async_get_clientsession", lambda h: p)
    monkeypatch.setattr(CF, "async_get_clientsession", lambda h: p)
    return p


@pytest.fixture
def koti(hass, hass_storage):
    """Puhallin, kosteusanturi ja tallennettu oppiva puhallin. Palauttaa puhaltimen palvelukutsut."""
    import time

    hass.config.components.add("http")
    kutsut = []

    async def ohjaa(kutsu):
        kutsut.append((time.time(), kutsu.service))
        hass.states.async_set(PUH, "on" if kutsu.service == "turn_on" else "off", context=kutsu.context)

    hass.services.async_register("fan", "turn_on", ohjaa)
    hass.services.async_register("fan", "turn_off", ohjaa)
    hass.states.async_set(PUH, "off")
    hass.states.async_set(KOS, "40", {"device_class": "humidity"})
    hass_storage["klevra.puhaltimet"] = {"version": 1, "key": "klevra.puhaltimet", "data": {"puhaltimet": {
        "kylpy": {"nimi": "Kylpy", "puhallin": PUH, "kosteus": KOS, "asetukset": {"profiili": "kylpyhuone", "tauko_min": 60},
                  "tila": None, "oma": False}}}}
    return kutsut


# Yhteiset hallinnat: moduuli, luokka ja kenttä, jossa elävän olion ajastimet ovat.
LUOKAT = [("halytin", "HalytinHallinta"), ("paloturva", "PaloturvaHallinta"), ("radioosoite", "RadioOsoite"),
          ("paivitysvahti", "PaivitysVahti"), ("ipvahti", "IpVahti"), ("autopaivitys", "AutoPaivitys"), ("paivitapalatessa", "PaivitaPalatessa"),
          ("kotipoissa", "KotiPoissaHallinta"), ("lampopiiri_ha", "LampopiiriHallinta"),
          ("lammitysaikataulu_ha", "LammitysHallinta"), ("lataus_aikataulu_ha", "LatausHallinta"),
          ("skeneajastus_ha", "SkeneHa"), ("kuormanhallinta_ha", "KuormaHa"), ("puhallin", "OppivatPuhaltimet"), ("saunaoppi_ha", "SaunaOppi")]


def elavat(hass):
    """{luokka: montako oliota, joilla on käynnissä olevia ajastimia tai kuuntelijoita tässä HA:ssa}"""
    import importlib

    gc.collect()
    luokat = {getattr(importlib.import_module("custom_components.klevra." + m), n): n for m, n in LUOKAT}
    r = {n: 0 for n in luokat.values()}
    for o in gc.get_objects():
        n = luokat.get(type(o))
        if n and o.hass is hass and o._purut:
            r[n] += 1
    return r


YKSI = {n: 1 for _m, n in LUOKAT}
NOLLA = {n: 0 for _m, n in LUOKAT}
