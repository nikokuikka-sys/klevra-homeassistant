"""🧊 Kuka pysäytti Home Assistantin? (Home 1 ja Home 10 25.12.2026: koti B, pisin pysähdys 28 s, verkko ehjä)

Home Assistant ajaa kaikki integraatiot samassa silmukassa. Kun yksi niistä jää odottamaan tai laskemaan, koko koti pysähtyy. Oma säie katsoo kerran
sekunnissa, eteneekö silmukka. Kun se ei ole edennyt VIIVE_S:iin, säie katsoo sekunnin välein, mitä koodia silmukka juuri ajaa ja mitä säie odottaa.
Tavallisesti säie vain nukkuu.

🔴 Talteen vain ohjelmakoodin nimiä: integraatio, moduuli ja funktio, sekä kesto ja odotuksen laji. Ei arvoja, polkuja, osoitteita eikä laitteita.
Säie ei muuta mitään, eikä sen virhe näy Home Assistantissa.
"""
from __future__ import annotations

import re
import sys
import threading
import time
from collections import Counter
from pathlib import Path

VIIVE_S = 2.0
VALI_S = 1.0
NAYTTEITA = 60
SYVYYS = 80
LAJIT = ("suoritin", "levy", "verkko", "lukko", "odotus", "kone")
_INTEGRAATIO = re.compile(r"^(?:homeassistant\.components|custom_components)\.([a-z0-9_]{1,40})(?:\.|$)")
_NIMI = re.compile(r"[^A-Za-z0-9_.]")
#: Python itse ja Home Assistantin ydin: eivät kerro, kuka työn antoi.
_YDIN = frozenset({"homeassistant", "asyncio", "threading", "concurrent", "selectors", "__main__", "runpy", "contextvars", "functools", "logging", "uvloop"})
_VERKKO = frozenset({"socket", "ssl", "http", "urllib", "urllib3", "requests", "aiohttp", "httpx", "httpcore", "serial", "serialx", "_socket"})
_LEVY = frozenset({"sqlite3", "aiosqlite", "sqlalchemy", "shutil", "pathlib", "tempfile", "atomicwrites"})


def _siisti(x, n=60) -> str:
    return _NIMI.sub("", str(x or ""))[:n]


def _kehykset(kehys):
    """Sisin ensin: (moduuli, funktio)."""
    ulos = []
    while kehys is not None and len(ulos) < SYVYYS:
        ulos.append((str(kehys.f_globals.get("__name__") or ""), kehys.f_code.co_name))
        kehys = kehys.f_back
    return ulos


def tekija(kehykset) -> dict | None:
    """Kutsupinosta (sisin ensin) → {integraatio, moduuli, funktio}. Integraatio on lähin, joka pinossa on; muuten sisin kirjasto. Puhdas."""
    for moduuli, funktio in kehykset:
        m = _INTEGRAATIO.match(moduuli)
        if m:
            return {"integraatio": m.group(1), "moduuli": _siisti(kehykset[0][0].split(".")[0], 40), "funktio": _siisti(funktio)}
    for moduuli, funktio in kehykset:
        juuri = moduuli.split(".")[0]
        if juuri and juuri not in _YDIN and juuri not in sys.stdlib_module_names:
            return {"integraatio": None, "moduuli": _siisti(juuri, 40), "funktio": _siisti(funktio)}
    return {"integraatio": None, "moduuli": _siisti(kehykset[0][0], 40), "funktio": _siisti(kehykset[0][1])} if kehykset else None


def odotuksen_laji(tila, suoritin_osuus, kehykset) -> str:
    """Mitä säie odottaa? `tila` = ytimen kirjain (R ajossa, D levy), `suoritin_osuus` 0–1 edellisestä näytteestä. Puhdas."""
    if suoritin_osuus is not None and suoritin_osuus >= 0.5:
        return "suoritin"
    if tila == "D":
        return "levy"
    juuret = {m.split(".")[0] for m, _ in kehykset[:8]}
    if juuret & _VERKKO:
        return "verkko"
    if juuret & _LEVY:
        return "levy"
    if kehykset and kehykset[0][0].split(".")[0] in ("threading", "queue", "concurrent"):
        return "lukko"
    return "suoritin" if tila == "R" and suoritin_osuus is None else "odotus"


def lue_saikeet(juuri="/proc/self/task") -> dict:
    """{säikeen numero: (tila, käytetyt suoritinyksiköt)}. Vain Linux; muualla tyhjä."""
    ulos = {}
    try:
        for p in Path(juuri).iterdir():
            try:
                o = (p / "stat").read_text(encoding="ascii", errors="replace").rpartition(")")[2].split()
                ulos[int(p.name)] = (o[0], int(o[11]) + int(o[12]))
            except (OSError, ValueError, IndexError):
                continue
    except OSError:
        return {}
    return ulos


class Pysahdysvahti:
    """`syke()` kutsutaan silmukasta. `ota()` antaa pysähdyksen syyn ja tyhjentää näytteet."""

    def __init__(self, kello=time.monotonic, saikeet=lue_saikeet, pinot=sys._current_frames, hertsi=100, suoritin=time.process_time):
        self._kello, self._saikeet, self._pinot, self._hertsi, self._suoritin = kello, saikeet, pinot, hertsi, suoritin
        self.pois = False
        self._viime = None
        self._ident = self._native = None
        self._lukko = threading.Lock()
        self._naytteet = []
        self._jumi = None               # (kesto, suorittimen osuus), kun tämäkään säie ei päässyt ajoon
        self._edellinen = None          # (aika, {säie: suoritinyksiköt})
        self._loppu = threading.Event()
        self._saie = None

    # ── Silmukasta ──
    def syke(self):
        if self._ident is None:
            self._ident, self._native = threading.get_ident(), threading.get_native_id()
        self._viime = self._kello()

    def ota(self) -> dict | None:
        with self._lukko:
            n, self._naytteet, self._edellinen = self._naytteet, [], None
            jumi, self._jumi = self._jumi, None
        y = yhteenveto(n)
        if jumi is not None and (y is None or jumi[0] > y["naytteita"] * VALI_S):
            # Koko ohjelma seisoi: joko pitkä laskenta ei päästänyt muita ajoon tai kone (levy, muisti) pysähtyi. Tekijää ei tiedetä.
            return {**(y or {"integraatio": None, "moduuli": None, "funktio": None, "osuus": 0, "naytteita": 0}), "saie": "kaikki", "laji": "suoritin" if jumi[1] >= 0.5 else "kone"}
        return y

    # ── Oma säie ──
    def kaynnista(self):
        if self._saie is None or self._loppu.is_set() or not self._saie.is_alive():
            self._viime, self._ident = None, None
            self._loppu = threading.Event()      # oma jokaiselle säikeelle: juuri pysäytetty vanha säie päättyy omaansa
            self._saie = threading.Thread(target=self._aja, args=(self._loppu,), name="klevra-pysahdysvahti", daemon=True)
            self._saie.start()

    def lopeta(self):
        self._loppu.set()

    def _aja(self, loppu):
        while True:
            alku, suoritin = self._kello(), self._suoritin()
            if loppu.wait(VALI_S):
                return
            kesti = self._kello() - alku
            if kesti >= VALI_S + VIIVE_S:
                self._jumi = (kesti, (self._suoritin() - suoritin) / kesti)
            try:
                self.katso()
            except Exception:  # noqa: BLE001, S112 — mittaus on lisä
                continue

    def katso(self):
        """Yksi katsaus. Silmukka etenee → ei mitään."""
        if self.pois or self._viime is None or self._kello() - self._viime < VIIVE_S:
            return
        with self._lukko:
            if len(self._naytteet) >= NAYTTEITA:
                return
        nyt, saikeet, pinot = self._kello(), self._saikeet(), self._pinot()
        oma = _kehykset(pinot.get(self._ident))
        ennen = self._edellinen
        osuudet = {}
        if ennen is not None and nyt > ennen[0]:
            osuudet = {t: (k - ennen[1][t]) / self._hertsi / (nyt - ennen[0]) for t, (_, k) in saikeet.items() if t in ennen[1]}
        tila = saikeet.get(self._native, (None, 0))[0]
        nayte = {"tekija": tekija(oma), "laji": odotuksen_laji(tila, osuudet.get(self._native), oma), "saie": "silmukka"}
        # Silmukka odottaa vuoroaan, koska toinen säie laskee: Python ajaa yhtä säiettä kerrallaan. Silloin syy on tuo toinen.
        vilkkain = max((t for t in osuudet if t not in (self._native, threading.get_native_id())), key=osuudet.get, default=None)
        if vilkkain is not None and osuudet[vilkkain] >= 0.5 and osuudet.get(self._native, 0) < 0.3 and tila != "D":
            ident = next((s.ident for s in threading.enumerate() if s.native_id == vilkkain), None)
            t = tekija(_kehykset(pinot.get(ident)))
            if t:
                nayte = {"tekija": t, "laji": "suoritin", "saie": "tausta"}
        del pinot
        with self._lukko:
            self._edellinen = (nyt, {t: k for t, (_, k) in saikeet.items()})
            self._naytteet.append(nayte)


def yhteenveto(naytteet) -> dict | None:
    """Näytteet → yleisin tekijä, sen osuus ja yleisin odotuksen laji. Puhdas."""
    n = [x for x in naytteet if x.get("tekija")]
    if not n:
        return None
    avain = lambda x: (x["tekija"]["integraatio"], x["tekija"]["moduuli"], x["tekija"]["funktio"], x["saie"])  # noqa: E731
    (integraatio, moduuli, funktio, saie), kpl = Counter(map(avain, n)).most_common(1)[0]
    laji = Counter(x["laji"] for x in n if avain(x) == (integraatio, moduuli, funktio, saie)).most_common(1)[0][0]
    return {"integraatio": integraatio, "moduuli": moduuli, "funktio": funktio, "saie": saie, "laji": laji, "osuus": round(100 * kpl / len(n)), "naytteita": len(n)}
