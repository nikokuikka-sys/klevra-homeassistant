"""🎬 HALLINTA 125: automaation muoto ja luku (tilanneautomaatio.py), sekä ajon säännöt (skeneajastus.py). Ilman Home Assistantia."""
import importlib
import pathlib
import sys
import types
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

_pkg = types.ModuleType("klevrata")
_pkg.__path__ = [str(pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra")]
sys.modules["klevrata"] = _pkg
_c = types.ModuleType("klevrata.const")
_c.LISAOSA_VERSIO = "x"
sys.modules["klevrata.const"] = _c
sk = importlib.import_module("klevrata.skeneajastus")
ta = importlib.import_module("klevrata.tilanneautomaatio")
TZ = ZoneInfo("Europe/Helsinki")


def k(s):
    return {"laji": "kello", "kello": s}


def aur(a, s=0):
    return {"laji": "aurinko", "aurinko": a, "siirto_min": s}


def t(**kw):
    return sk.puhdista([{"id": 41, "nimi": "Aamu kahvi", "paivat": [1, 2, 3], "alku": k("06:45"), "loppu": None,
                         "toiminnot": [{"entity_id": "switch.keitin", "kyky": "onoff", "arvo": True}],
                         "lopeta_toiminnot": [{"entity_id": "switch.keitin", "kyky": "onoff", "arvo": False}], "ohita": [], **kw}])[0]


@pytest.mark.parametrize("kw", [{}, {"loppu": k("08:00")}, {"paivat": [0, 1, 2, 3, 4, 5, 6]}, {"paivat": [0]}, {"alku": aur("lasku", -30), "loppu": k("23:30")},
                                {"alku": aur("nousu", 180)}, {"alku": aur("nousu"), "loppu": aur("lasku", 15)}, {"alku": k("22:00"), "loppu": k("06:00")}])
def test_kirjoitettu_luetaan_samana_takaisin(kw):
    x = t(**kw)
    r = ta.lue(ta.rakenna(x))["41"]
    assert (r["alku"], r["loppu"], r["paivat"], r["muokattu"], r["ohjaa"], r["nimi"]) == (x["alku"], x["loppu"], x["paivat"], False, True, "Aamu kahvi")


def test_ha_editorin_muoto_ja_muutettu_aika():
    r = {"id": "klevra_tilanne_41", "alias": "Aamu kahvi", "mode": "single", "triggers": [{"trigger": "time", "at": "07:30:00", "weekday": ["mon", "sun"]}], "conditions": [],
         "actions": [{"action": "klevra.aja_tilanne", "data": {"tilanne": "41", "hetki": "alku"}}]}
    x = ta.lue([r])["41"]
    assert x["alku"] == k("07:30") and x["paivat"] == [0, 1] and not x["muokattu"]
    assert ta.lue([{**r, "triggers": [{"trigger": "time", "at": 63000}]}])["41"]["alku"] == k("17:30")         # lainaamaton 17:30:00


@pytest.mark.parametrize("muutos", [
    {"trigger": [{"platform": "time", "at": "06:45:00"}, {"platform": "time", "at": "07:45:00"}]}, {"trigger": [{"platform": "time", "at": "06:45:30"}]},
    {"trigger": [{"platform": "time", "at": "input_datetime.heratys"}]}, {"trigger": [{"platform": "state", "entity_id": "x.y"}]}, {"trigger": []},
    {"condition": [{"condition": "state", "entity_id": "person.a", "state": "home"}]}, {"condition": [{"condition": "time", "weekday": ["mon"], "after": "06:00:00"}]},
    {"action": [{"service": "klevra.aja_tilanne", "data": {"tilanne": "41", "hetki": "alku"}}, {"service": "light.turn_on"}]}, {"action": [{"service": "light.turn_on"}]},
    {"trigger": [{"platform": "time", "at": "06:45:00", "enabled": False}]}])
def test_muu_kuin_sovelluksen_muoto_on_muokattu_eika_sita_arvata(muutos):
    x = ta.lue([{**ta.rakenna(t())[0], **muutos}])["41"]
    assert x["muokattu"] is True


def test_vain_omat_tunnukset_ja_pelkka_loppu():
    rivit = ta.rakenna(t(loppu=k("08:00")))
    assert ta.lue([{"id": "klevra_t41"}, {"id": "klevra_tilanne_"}, {"id": 5}, "x", {"alias": "oma"}]) == {}
    assert ta.lue(rivit[1:])["41"]["muokattu"] is True
    assert ta.lue(None) == {}


def test_tunniste_muuttuu_ajasta_paivista_ja_tilasta():
    a = {**ta.lue(ta.rakenna(t()))["41"], "paalla": True}
    assert ta.tunniste(a) == ta.tunniste({**a, "nimi": "Muu"})
    for m in ({"alku": k("07:30")}, {"paivat": [1]}, {"paalla": False}, {"loppu": k("08:00")}, {"muokattu": True}):
        assert ta.tunniste({**a, **m}) != ta.tunniste(a)


def _a(x):
    a = sk.SkeneAjastus()
    a.aseta_sisalto(x)
    return a, {**ta.lue(ta.rakenna(x))["41"], "paalla": True, "automaatio": True}


KE = datetime(2026, 12, 23, 6, 45, tzinfo=TZ)


def aurinko(laji, d):
    return datetime(d.year, d.month, d.day, 9 if laji == "sunrise" else 15, 0, tzinfo=TZ)


def test_oma_ajastin_ja_automaatio_eivat_aja_samaa_kahdesti():
    x = t()
    for ensin in ("oma", "automaatio"):
        a, r = _a(x)
        a.tilanteet, a.viimeksi = [x], KE.timestamp() - 20
        if ensin == "oma":
            assert len(a.erat(KE, aurinko, True)) == 1 and a.automaatiosta(r, "alku", KE + timedelta(seconds=5), aurinko, True) is None
        else:
            assert a.automaatiosta(r, "alku", KE, aurinko, True)["toiminnot"] and a.erat(KE + timedelta(seconds=10), aurinko, True) == []


def test_sama_paiva_uusi_aika_ajetaan_automaatiosta():
    a, r = _a(t())
    assert a.automaatiosta(r, "alku", KE, aurinko, True)
    assert a.automaatiosta({**r, "alku": k("07:30")}, "alku", KE.replace(hour=7, minute=30), aurinko, True)


def test_yon_yli_loppu_kuuluu_alkupaivaan():
    a, r = _a(t(alku=k("22:00"), loppu=k("06:45"), paivat=[2]))                 # tiistai 22.12. → loppu ke aamulla
    assert a.automaatiosta(r, "loppu", KE, aurinko, True)["paiva"] == "2026-12-22"
    a, r = _a(t(alku=k("22:00"), loppu=k("06:45"), paivat=[3]))                 # vain keskiviikko: ke aamun loppu ei kuulu sille
    assert a.automaatiosta(r, "loppu", KE, aurinko, True) is None


def test_alku_pois_paalta_loppu_vain_jos_alku_ajoi():
    x = t(alku=k("06:00"), loppu=k("06:45"), paivat=[3])
    a, r = _a(x)
    assert a.automaatiosta({**r, "paalla": False}, "loppu", KE, aurinko, True) is None
    assert a.automaatiosta(r, "alku", KE.replace(hour=6, minute=0), aurinko, True)
    assert a.automaatiosta({**r, "paalla": False}, "loppu", KE, aurinko, True)


def test_kasin_ajo_ei_kuluta_paivan_ajoa():
    a, r = _a(t())
    assert a.kasin(41, "alku", KE - timedelta(minutes=1))["toiminnot"] and a.automaatiosta(r, "alku", KE, aurinko, True)
    assert a.kasin(99, "alku", KE) is None


def test_siirretty_ei_palaa_omaan_ajastimeen_ja_sailyy_levylla():
    a, _r = _a(t())
    b = sk.SkeneAjastus(a.talteen())
    assert "41" in b.sisallot
    assert b.aseta(5, [t(), t(id=42)], 0)["voimassa"] == [42]


def test_katkon_jalkeen_vain_kerran():
    a, r = _a(t())
    lista = [{**r, **a.sisallot["41"], "alku": r["alku"], "loppu": None, "paivat": r["paivat"]}]
    a.viimeksi = KE.timestamp() - 120
    assert len(a.erat(KE + timedelta(minutes=3), aurinko, True, lista)) == 1
    assert a.erat(KE + timedelta(minutes=4), aurinko, True, lista) == []
    b, r = _a(t())
    b.automaatiosta(r, "alku", KE, aurinko, True)                                # automaatio ehti ajaa ennen katkoa
    b.viimeksi = KE.timestamp() - 5
    assert b.erat(KE + timedelta(minutes=3), aurinko, True, lista) == []
