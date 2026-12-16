"""Klevra-home #416 (Niko 16.12.2026: «lataisi vain uusimmat»): historiat `jalkeen`-rajauksella.

Sovellus pitää edellisen tuloksen puhelimessa ja pyytää vain sen jälkeiset. Vastaus kertoo käytetyn rajan (`jalkeen`
tai `alkaen_tunti`), joten sovellus yhdistää vain silloin; vanha lisäosa palauttaa koko jakson ilman rajaa.
"""
import asyncio
import importlib.util
import pathlib
import types
from datetime import datetime, timedelta, timezone

from test_silta import hallinta

JUURI = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra"


def _lataa(nimi):
    spec = importlib.util.spec_from_file_location(nimi + "_jalkeen", JUURI / f"{nimi}.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


LH = _lataa("laitehistoria")
PH = _lataa("puhallinhistoria")
ET = _lataa("energiatunnit")
NYT = 1_800_000_000 - (1_800_000_000 % 86400) + 12 * 3600


# ── laite_historia ──
def test_laite_rajat_jalkeen_jakson_sisalla():
    loppu = datetime.fromtimestamp(NYT, tz=timezone.utc)
    alku, kaytetty = LH.rajat(loppu, 24, NYT - 3600)
    assert alku == loppu - timedelta(hours=1) and kaytetty == NYT - 3600


def test_laite_rajat_ilman_tai_kelvoton_jalkeen_koko_jakso():
    loppu = datetime.fromtimestamp(NYT, tz=timezone.utc)
    koko = loppu - timedelta(hours=24)
    for j in (None, NYT - 25 * 3600, NYT + 60, NYT, float("nan"), "abc", True):
        assert LH.rajat(loppu, 24, j) == (koko, None), j


def test_laite_kasittelija_hylkaa_kelvottoman_jalkeen():
    for j in ("123", True, float("nan"), float("inf"), [1]):
        try:
            hallinta.Hallinta._jalkeen({"jalkeen": j})
            assert False, j
        except hallinta.Hylatty as e:
            assert str(e) == "asetus_ei_kelpaa"
    assert hallinta.Hallinta._jalkeen({}) is None
    assert hallinta.Hallinta._jalkeen({"jalkeen": 1_800_000_000}) == 1_800_000_000.0


# ── puhallin_historia ──
def _puhallin():
    kos = [(NYT - 86400 + i * 600, 50 + (i % 5)) for i in range(144)]
    # Käynti, joka alkoi ennen rajaa ja on yhä käynnissä (NYT − 4000 →), on rajatapaus.
    tilat = [(NYT - 7200, "on"), (NYT - 6600, "off"), (NYT - 4000, "on")]
    tap = [{"alku": NYT - 7200, "loppu": NYT - 6600, "laji": "suihku"}, {"alku": NYT - 4000, "loppu": None, "laji": "suihku"},
           {"alku": NYT - 50000, "loppu": NYT - 49000, "laji": "muu"}]
    return PH.koosta("24h", NYT, kos, None, tilat, 30, tap)


def test_puhallin_jalkeen_rajaa_pisteet_kaynnit_ja_tapahtumat_yhteenveto_koko_jaksolta():
    koko = _puhallin()
    j = NYT - 3000 + 123    # 48 min sitten → lokeron (600 s) alku NYT − 3000
    r = PH.rajaa_jalkeen(koko, j)
    raja = int(j // 600) * 600
    assert raja == NYT - 3000 and r["jalkeen"] == raja and r["pisteet"][0][0] == raja
    assert r["pisteet"] and all(p[0] >= raja for p in r["pisteet"]) and r["pisteet"][-1] == koko["pisteet"][-1]
    assert len(r["pisteet"]) < len(koko["pisteet"])
    assert r["kaynnit"] == [[NYT - 4000, NYT]]           # päättynyt käynti 2 h sitten jää pois, rajan yli käynnissä oleva mukaan
    assert [e["alku"] for e in r["tapahtumat"]] == [NYT - 4000]
    for k in ("kayntiaika_h", "kaynnistyksia", "energia_kwh", "alku", "loppu", "lokero_s"):
        assert r[k] == koko[k], k


def test_puhallin_jalkeen_rajaa_myos_saunan_sarjan():
    koko = {**_puhallin()}
    koko["sauna_pisteet"] = [[p[0], 80.0] for p in koko["pisteet"]]
    raja = NYT - 3000
    r = PH.rajaa_jalkeen(koko, raja + 123)
    assert r["sauna_pisteet"] and all(p[0] >= raja for p in r["sauna_pisteet"]) and len(r["sauna_pisteet"]) == len(r["pisteet"])
    assert "sauna_pisteet" not in PH.rajaa_jalkeen(_puhallin(), raja + 123)


def test_puhallin_jalkeen_jakson_ulkopuolella_tai_kelvoton_ennallaan():
    koko = _puhallin()
    for j in (NYT - 90000, NYT + 10, "x", float("nan")):
        assert PH.rajaa_jalkeen(koko, j) is koko, j


# ── energia_tunnit ──
def test_energia_jalkeen_tunti_saman_paivan_sisalla():
    paiva = 1_797_976_800      # 23.12. 00:00 Helsinki
    assert ET.jalkeen_tunti(paiva + 9 * 3600 + 120, paiva, 7200) == 9        # 9.02 Helsingin aikaa
    assert ET.jalkeen_tunti(paiva + 23 * 3600 + 3599, paiva, 7200) == 23
    for j in (paiva - 1, paiva + 86400, "x", float("nan"), None):
        assert ET.jalkeen_tunti(j, paiva, 7200) is None, j


def test_energia_rajaa_tunnit_yhteensa_koko_paivalta():
    t = {"tunnit": [{"tunti": h, "kwh": 0.5} for h in range(12)], "yhteensa": 6.0}
    r = ET.rajaa_jalkeen(t, 9)
    assert [x["tunti"] for x in r["tunnit"]] == [9, 10, 11] and r["yhteensa"] == 6.0 and r["alkaen_tunti"] == 9
    assert ET.rajaa_jalkeen(t, None) is t


def test_kasittelijat_valittavat_jalkeen():
    """Lähde: käsittelijät antavat `jalkeen`-arvon kaikille kolmelle (ei unohdu yhdestä)."""
    s = (JUURI / "hallinta.py").read_text(encoding="utf-8")
    assert "laitehistoria.hae(self.hass, eid, tunnit, self._jalkeen(tiedot))" in s
    assert "energiatunnit.hae(self.hass, eid, self._jalkeen(tiedot))" in s
    assert "jalkeen=self._jalkeen(tiedot))" in s
    p = (JUURI / "puhallin.py").read_text(encoding="utf-8")
    assert "k = puhallinhistoria.rajaa_jalkeen(k, jalkeen) if jalkeen is not None else k" in p
    lh = (JUURI / "laitehistoria.py").read_text(encoding="utf-8")
    assert "kaytetty is None)" in lh   # tallentimen alkutila vain koko jaksolle
