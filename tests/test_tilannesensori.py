"""Ajastetun tilanteen seuraava ja viimeisin ajo (skeneajastus.py seuraava/viimeisin/hetki_teksti): puhdas logiikka."""
import importlib
import pathlib
import sys
import types
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

_pkg = types.ModuleType("klevrats")
_pkg.__path__ = [str(pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra")]
sys.modules["klevrats"] = _pkg
_c = types.ModuleType("klevrats.const")
_c.LISAOSA_VERSIO = "x"
sys.modules["klevrats.const"] = _c
sk = importlib.import_module("klevrats.skeneajastus")
SkeneAjastus, hetki_teksti = sk.SkeneAjastus, sk.hetki_teksti

TZ = ZoneInfo("Europe/Helsinki")
T = [{"entity_id": "switch.keitin", "kyky": "onoff", "arvo": True}]


def k(s):
    return {"laji": "kello", "kello": s}


def koti(alku, loppu=None, paivat=(0, 1, 2, 3, 4, 5, 6)):
    a = SkeneAjastus()
    a.aseta(1, [{"id": 7, "nimi": "Aamu kahvi", "paivat": list(paivat), "alku": alku, "loppu": loppu, "toiminnot": T, "lopeta_toiminnot": T}], 0)
    return a


def aurinko(laji, d):
    return datetime(d.year, d.month, d.day, 9 if laji == "sunrise" else 15, 0, tzinfo=TZ)


KE = datetime(2026, 12, 23, 7, 0, tzinfo=TZ)


def test_seuraava_tanaan_tai_huomenna():
    assert koti(k("07:30")).seuraava(7, KE, aurinko, True)[0] == KE.replace(minute=30)
    assert koti(k("06:45")).seuraava(7, KE, aurinko, True)[0] == datetime(2026, 12, 24, 6, 45, tzinfo=TZ)


def test_paivat_ja_puuttuva():
    assert koti(k("06:45"), paivat=(1,)).seuraava(7, KE, aurinko, True)[0] == datetime(2026, 12, 28, 6, 45, tzinfo=TZ)
    assert koti(k("06:45")).seuraava(8, KE, aurinko, True) == (None, None)


def test_yon_yli_loppu_on_viela_edessa():
    alku, loppu = koti(k("22:00"), k("08:00")).seuraava(7, KE, aurinko, True)
    assert alku == KE.replace(hour=22) and loppu == KE.replace(hour=8)


def test_aurinko_ja_sijainti():
    a = koti({"laji": "aurinko", "aurinko": "lasku", "siirto_min": -30})
    assert a.seuraava(7, KE, aurinko, True)[0] == KE.replace(hour=14, minute=30)
    assert a.seuraava(7, KE, aurinko, False) == (None, None)


def test_seuraava_on_sama_hetki_jonka_koti_ajaa():
    a = koti(k("07:30"), k("09:10"))
    a.viimeksi = KE.timestamp()
    nyt, ajot = KE, []
    odotus = a.seuraava(7, KE, aurinko, True)
    while nyt < KE + timedelta(hours=3):
        nyt += timedelta(seconds=20)
        for e in a.erat(nyt, aurinko, True):
            ajot.append(datetime.fromisoformat(e["aika"]))
            a.kirjaa(e, "ajettu", None, 1)
        a.viimeksi = nyt.timestamp()
    assert tuple(ajot) == odotus
    v = a.viimeisin(7)
    assert v["hetki"] == "loppu" and v["tulos"] == "ajettu" and v["aika"].startswith("2026-12-23T09:10")
    assert a.seuraava(7, nyt, aurinko, True)[0] == datetime(2026, 12, 24, 7, 30, tzinfo=TZ)


def test_jo_ajettu_ei_ole_tulossa():
    """Aika siirretty myöhemmäksi samana päivänä ajon jälkeen: koti ei aja toista kertaa, eikä anturi lupaa sitä."""
    a = koti(k("06:45"))
    a.viimeksi = KE.replace(hour=6, minute=44).timestamp()
    assert len(a.erat(KE.replace(hour=6, minute=45, second=10), aurinko, True)) == 1
    a.aseta(2, [{**a.tilanteet[0], "alku": k("07:30")}], 0)
    assert a.seuraava(7, KE, aurinko, True)[0] == datetime(2026, 12, 24, 7, 30, tzinfo=TZ)


def test_tekstit():
    assert hetki_teksti(k("06:45")) == "klo 6.45" and hetki_teksti(None) is None
    assert hetki_teksti({"laji": "aurinko", "aurinko": "lasku", "siirto_min": -30}) == "auringonlasku −30 min"
    assert hetki_teksti({"laji": "aurinko", "aurinko": "nousu", "siirto_min": 0}) == "auringonnousu"
