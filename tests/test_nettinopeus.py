"""🌐 Internetin nopeusmittaus: oikea siirto paikallista palvelinta vastaan, datan yläraja, aikaraja, ajastus kodin ajassa ja esteet."""
import asyncio
import importlib.util
import json
import pathlib
import re
import subprocess
import sys
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from zoneinfo import ZoneInfo

import pytest

KANSIO = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra"


def _lataa(nimi):
    s = importlib.util.spec_from_file_location(nimi, KANSIO / f"{nimi}.py")
    m = importlib.util.module_from_spec(s)
    s.loader.exec_module(m)
    return m


N, A = _lataa("nettinopeus"), _lataa("nettinopeus_ajo")
HKI = ZoneInfo("Europe/Helsinki")


class Palvelin(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    tahti = None        # tavua sekunnissa yhteyttä kohti
    tila = 200
    lahetetty = vastaanotettu = 0
    lukko = threading.Lock()

    def log_message(self, *_):
        pass

    def _laske(self, kentta, n):
        with Palvelin.lukko:
            setattr(Palvelin, kentta, getattr(Palvelin, kentta) + n)

    def do_GET(self):
        n = int(self.path.rsplit("=", 1)[1]) if self.tila == 200 else 0
        self.send_response(self.tila)
        self.send_header("Content-Length", str(n))
        self.send_header("cf-meta-ip", "203.0.113.7")
        self.end_headers()
        pala = b"\0" * 16384
        try:
            while n > 0:
                self.wfile.write(pala[:n])
                self._laske("lahetetty", min(n, len(pala)))
                n -= len(pala)
                if self.tahti:
                    time.sleep(len(pala) / self.tahti)
        except OSError:
            self.close_connection = True

    def do_POST(self):
        n = int(self.headers["Content-Length"])
        try:
            while n > 0:
                d = self.rfile.read1(min(n, 65536))
                if not d:
                    self.close_connection = True
                    return
                self._laske("vastaanotettu", len(d))
                n -= len(d)
            self.send_response(200)
            self.send_header("Content-Length", "0")
            self.end_headers()
        except OSError:
            self.close_connection = True


@pytest.fixture
def piste():
    Palvelin.tahti, Palvelin.tila, Palvelin.lahetetty, Palvelin.vastaanotettu = None, 200, 0, 0
    p = ThreadingHTTPServer(("127.0.0.1", 0), Palvelin)
    p.daemon_threads = True
    threading.Thread(target=p.serve_forever, daemon=True).start()
    yield {"piste": f"http://127.0.0.1:{p.server_address[1]}", "lataus": "/__down?bytes=", "lahetys": "/__up"}
    p.shutdown()
    p.server_close()


def aja(*a, **k):
    return asyncio.run(N.aja(*a, **k))


# ── Siirto omassa prosessissaan ──
def test_mittaus_ja_datan_ylaraja(piste):
    t = aja(True, piste)
    assert t["lataus"] > 1 and t["lahetys"] > 1 and t["viive"] > 0 and t["syy"] is None
    assert 0 < t["tavut"] <= N.KEVYT["lataus_max"] + N.KEVYT["lahetys_max"]
    # Palvelimen laskuri todistaa rajan: siirretty data ei ylitä sitä eikä tulos kerro liian vähän.
    assert Palvelin.lahetetty <= N.KEVYT["lataus_max"] and Palvelin.vastaanotettu <= N.KEVYT["lahetys_max"]
    assert t["tavut"] >= Palvelin.vastaanotettu + N.KEVYT["lataus_max"] // 4


def test_kevyt_siirtaa_selvasti_vahemman(piste):
    tavallinen, kevyt = aja(False, piste)["tavut"], aja(True, piste)["tavut"]
    assert tavallinen <= 200 * N.MT and kevyt * 4 < tavallinen
    yht = lambda x: x["lataus_max"] + x["lahetys_max"]  # noqa: E731
    assert yht(N.KEVYT) * 4 <= yht(N.TAVALLINEN)


def test_nopeus_on_oikea(piste, monkeypatch):
    """Tunnettu tahti: 4 yhteyttä × 1 Mt/s = 32 Mbit/s."""
    Palvelin.tahti = 1_000_000
    monkeypatch.setitem(N.KEVYT, "suunta_s", 2)
    t = aja(True, piste)
    assert 24 < t["lataus"] <= 34


def test_vastausotsakkeet_eivat_paady_tulokseen(piste):
    t = aja(True, piste)
    assert set(t) == {"lataus", "lahetys", "viive", "tavut", "syy"} and "203.0.113" not in json.dumps(t)
    koodi = (KANSIO / "nettinopeus_ajo.py").read_text()
    assert "getheader" not in koodi and ".headers" not in koodi and ".msg" not in koodi


def test_hylkays_ei_ole_nolla(piste):
    Palvelin.tila = 429
    t = aja(True, piste)
    assert t["lataus"] is None and t["lahetys"] is None and t["syy"] == "mittauspiste_hylkasi"


def test_ei_yhteytta():
    t = aja(True, {**N.MITTAUSPISTE, "piste": "http://127.0.0.1:1"})
    assert t["lataus"] is None and t["syy"] == "ei_yhteytta"


def test_aikaraja_lopettaa_prosessin():
    alku = time.monotonic()
    t = aja(raja=0.5, komento=[sys.executable, "-I", "-c", "import time; time.sleep(77.125)"])
    assert t == {"lataus": None, "lahetys": None, "viive": None, "tavut": 0, "syy": "aikaraja"} and time.monotonic() - alku < 3
    assert b"77.125" not in subprocess.run(["ps", "ax", "-o", "args"], capture_output=True).stdout


def test_oma_raja_ennen_pakkolopetusta(piste):
    """Hidas verkko: prosessi lopettaa itse, ja saatu lataus säilyy."""
    Palvelin.tahti = 20_000
    alku = time.monotonic()
    t = aja(True, piste, oma_raja=2)
    assert t["lataus"] is not None and time.monotonic() - alku < 6
    assert N.OMA_RAJA_S < N.AIKARAJA_S == 30 and 5 + 2 * N.TAVALLINEN["suunta_s"] < N.OMA_RAJA_S


def test_peruttu_mittaus_lopettaa_prosessin():
    async def koe():
        t = asyncio.create_task(N.aja(komento=[sys.executable, "-I", "-c", "import time; time.sleep(78.125)"]))
        await asyncio.sleep(0.3)
        t.cancel()
        with pytest.raises(asyncio.CancelledError):
            await t

    asyncio.run(koe())
    assert b"78.125" not in subprocess.run(["ps", "ax", "-o", "args"], capture_output=True).stdout


def test_silmukka_ei_odota(piste):
    """Home Assistantin silmukka pyörii koko siirron ajan: pisin väli jää lyhyeksi."""
    async def koe():
        pisin, seis = 0.0, False

        async def syke():
            nonlocal pisin
            ed = time.monotonic()
            while not seis:
                await asyncio.sleep(0.005)
                nyt = time.monotonic()
                pisin, ed = max(pisin, nyt - ed), nyt

        s = asyncio.create_task(syke())
        t = await N.aja(False, piste)
        seis = True
        await s
        return pisin, t

    pisin, t = asyncio.run(koe())
    assert t["lataus"] and pisin < 0.5


def test_eristetty_kaynnistys():
    """Kansion select.py ei saa peittää Pythonin omaa moduulia, eikä HA:n ympäristö (Supervisorin tunnus) mene prosessille."""
    koodi = (KANSIO / "nettinopeus.py").read_text()
    assert (KANSIO / "select.py").exists() and 'sys.executable, "-I"' in koodi and "env={}" in koodi


# ── Puhtaat ──
def test_nopeus_puhdas():
    assert A.nopeus([], 100) is None and A.nopeus([(0, 5)], 100) is None
    # Hidas ensimmäinen sekunti ei laske tulosta: 1 Mt ensin, sitten 10 Mt/s.
    assert A.nopeus([(0, 1), (1, 1_000_000), (2, 11_000_000), (3, 21_000_000)], 1e9) == 80.0
    assert A.nopeus([(0, 0), (0.01, 1_000_000)], 1_000_000) == 800.0


@pytest.mark.parametrize("d", [None, [], {}, {"lataus": 0}, {"lataus": -1}, {"lataus": True}, {"lataus": "900"}, {"lataus": float("nan")}, {"lataus": 1e9}])
def test_outo_tuloste_on_puuttuva(d):
    t = N.puhdista(d)
    assert t["lataus"] is None and t["syy"] == "virhe"


def test_puhdista_vain_tunnetut():
    t = N.puhdista({"lataus": 920.44, "lahetys": 0, "viive": 9.2, "tavut": 5, "ip": "203.0.113.7", "syy": "203.0.113.7"})
    assert t == {"lataus": 920.4, "lahetys": None, "viive": 9.2, "tavut": 5, "syy": None}


AIKA = {"kello": "12:00", "paivat": [1, 2, 3, 4, 5, 6, 7], "paalla": True}


def test_asetusten_tarkistus():
    assert N.asetukset({"yo": True, "kevyt": False, "lisaajat": [AIKA]}) == {"yo": True, "kevyt": False, "lisaajat": [AIKA]}
    assert N.asetukset({}) == {"yo": False, "kevyt": False, "lisaajat": []}
    for huono in ({**AIKA, "kello": "24:00"}, {**AIKA, "kello": "9:00"}, {**AIKA, "paivat": [0]}, {**AIKA, "paivat": [8]}, {**AIKA, "paivat": [1, 1]}, {**AIKA, "paivat": "ma"}, "12:00"):
        assert N.asetukset({"yo": True, "lisaajat": [huono]}) is None
    assert N.asetukset({"lisaajat": [AIKA] * 5}) is None and N.asetukset({"lisaajat": [AIKA] * 4}) and N.asetukset(None) is None


def e(a, nyt, yo=222, tehty=None, tz=HKI):
    return N.eraantyneet(N.asetukset(a), yo, tehty or {}, datetime.fromisoformat(nyt).replace(tzinfo=tz))


def test_yoaika():
    yo = {"yo": True}
    assert e(yo, "2026-12-26T03:41:59") == {} and e(yo, "2026-12-26T03:42:00") == {"yo": "2026-12-26"}
    assert e(yo, "2026-12-26T04:59:00") and e(yo, "2026-12-26T05:00:00") == {}
    assert e(yo, "2026-12-26T03:50:00", tehty={"yo": "2026-12-26"}) == {} and e(yo, "2026-12-26T03:50:00", tehty={"yo": "2026-12-25"})
    assert e({"yo": False}, "2026-12-26T03:42:00") == {} and N.eraantyneet(None, 222, {}, datetime.now(HKI)) == {}


def test_lisaaika_ja_viikonpaiva():
    a = {"lisaajat": [{**AIKA, "kello": "20:00", "paivat": [1, 2, 3, 4, 5]}]}
    assert e(a, "2026-12-25T20:00:00") == {"20:00": "2026-12-25"}       # perjantai
    assert e(a, "2026-12-26T20:00:00") == {}                             # lauantai
    assert e(a, "2026-12-25T20:29:00") and e(a, "2026-12-25T20:30:00") == {}
    assert e({"lisaajat": [{**AIKA, "paalla": False}]}, "2026-12-26T12:00:00") == {}
    # Keskiyön yli: perjantain 23.50 saa siirtyä lauantain puolelle.
    assert e({"lisaajat": [{**AIKA, "kello": "23:50", "paivat": [5]}]}, "2026-12-26T00:10:00") == {"23:50": "2026-12-25"}


def test_kesaaika():
    """28.3.2027 klo 3 → 4: puuttuva 3.42 mitataan 4.42. 31.10.2027 klo 4 → 3: 3.42 tulee kahdesti, mitataan kerran."""
    utc = lambda s: datetime.fromisoformat(s + "+00:00").astimezone(HKI)  # noqa: E731
    a, f = N.asetukset({"yo": True}), lambda n, t=None: N.eraantyneet(a, 222, t or {}, n)  # noqa: E731
    assert f(utc("2027-03-28T01:41:00")) == {} and f(utc("2027-03-28T01:42:00")) == {"yo": "2027-03-28"}
    assert f(utc("2027-10-31T00:42:00")) == {"yo": "2027-10-31"} and f(utc("2027-10-31T01:42:00"), {"yo": "2027-10-31"}) == {}
    # Kello 12 on 12 kodin aikaa kesällä ja talvella.
    b = N.asetukset({"lisaajat": [AIKA]})
    assert N.eraantyneet(b, 222, {}, utc("2027-07-01T09:00:00")) and N.eraantyneet(b, 222, {}, utc("2027-01-04T10:00:00"))
    assert not N.eraantyneet(b, 222, {}, utc("2027-01-04T09:00:00"))


def test_kodin_vyohyke():
    assert e({"yo": True}, "2026-12-26T03:42:00", tz=ZoneInfo("Atlantic/Canary")) and N.YO_ALKU_MIN + N.YO_ARVONTA_MIN <= N.YO_LOPPU_MIN - 30


def test_mittauspiste_vain_yhdessa_paikassa():
    osumat = [p.name for p in KANSIO.rglob("*.py") if "speed.cloudflare.com" in p.read_text(encoding="utf-8")]
    assert osumat == ["nettinopeus.py"] and (KANSIO / "nettinopeus.py").read_text().count("speed.cloudflare.com") == 1


def test_ei_uusia_riippuvuuksia():
    tuonnit = {m for p in ("nettinopeus.py", "nettinopeus_ajo.py") for m in re.findall(r"^\s*(?:from|import) ([a-z_]+)", (KANSIO / p).read_text(), re.M)}
    assert tuonnit - set(sys.stdlib_module_names) <= {"homeassistant", "certifi"}
