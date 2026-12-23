"""HALLINTA 118: skenejen paikallinen ajastus (skeneajastus.py) – kello/aurinko, yön yli, myöhästyneet, kiinteät rajat, kertaajo."""
import importlib.util
import pathlib
import sys
import types
from datetime import date, datetime, timedelta, timezone

import pytest

KOTI = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra"
_pkg = types.ModuleType("klevrask")
_pkg.__path__ = [str(KOTI)]
sys.modules["klevrask"] = _pkg
for _n in ("lahi", "skeneajastus"):
    _s = importlib.util.spec_from_file_location("klevrask." + _n, KOTI / (_n + ".py"))
    _m = importlib.util.module_from_spec(_s)
    sys.modules["klevrask." + _n] = _m
    if _n == "lahi":
        _c = types.ModuleType("klevrask.const"); _c.LISAOSA_VERSIO = "x"; sys.modules["klevrask.const"] = _c
    _s.loader.exec_module(_m)
sk = sys.modules["klevrask.skeneajastus"]

TZ = timezone(timedelta(hours=2))


def t(**kw):
    return {"id": 1, "nimi": "Ilta", "paivat": [0, 1, 2, 3, 4, 5, 6], "alku": {"laji": "kello", "kello": "18:00"},
            "loppu": {"laji": "kello", "kello": "23:00"},
            "toiminnot": [{"entity_id": "light.a", "kyky": "onoff", "arvo": "paalla"}],
            "lopeta_toiminnot": [{"entity_id": "light.a", "kyky": "onoff", "arvo": "pois"}], "ohita": [], **kw}


def luo(*tilanteet, viimeksi=None):
    a = sk.SkeneAjastus()
    a.aseta(1, list(tilanteet), 0)
    a.viimeksi = viimeksi
    return a


def klo(h, m=0, s=0, paiva=21):   # 21.12.2026 on maanantai
    return datetime(2026, 12, paiva, h, m, s, tzinfo=TZ)


def aja(a, nyt, aurinko=lambda l, p: None, sij=True):
    e = a.erat(nyt, aurinko, sij)
    a.viimeksi = nyt.timestamp()
    return e


def test_alku_ja_loppu_ajetaan_kerran():
    a = luo(t(), viimeksi=klo(17, 59).timestamp())
    e = aja(a, klo(18, 0, 10))
    assert [(x["hetki"], x["myohassa_s"]) for x in e] == [("alku", 10)]
    assert aja(a, klo(18, 0, 40)) == []
    e = aja(a, klo(23, 0, 5))
    assert [x["hetki"] for x in e] == ["loppu"] and e[0]["toiminnot"][0]["arvo"] == "pois"
    a.viimeksi = klo(17, 59).timestamp()          # sama hetki uudelleen: avain estää tuplan
    assert aja(a, klo(18, 0, 10)) == []


def test_viikonpaiva_alkupaivan_mukaan_ja_yon_yli():
    # maanantai = 1, loppu 02:00 → tiistaina vaikka tiistai ei ole listalla
    a = luo(t(paivat=[1], loppu={"laji": "kello", "kello": "02:00"}), viimeksi=klo(23, 0, paiva=21).timestamp())
    assert aja(a, klo(1, 59, paiva=22)) == []
    e = aja(a, klo(2, 0, 3, paiva=22))
    assert [(x["hetki"], x["paiva"]) for x in e] == [("loppu", "2026-12-21")]
    a2 = luo(t(paivat=[2]), viimeksi=klo(17, 59).timestamp())     # ma ei ole listalla
    assert aja(a2, klo(18, 0, 5)) == []


def test_myohastynyt_yli_10_min_vain_kirjataan():
    a = luo(t(), viimeksi=klo(17, 0).timestamp())
    assert aja(a, klo(18, 10, 1)) == []
    k = a.kuittaukset[-1]
    assert (k["tulos"], k["syy"], k["hetki"]) == ("myohassa", "myohassa", "alku")
    b = luo(t(), viimeksi=klo(17, 0).timestamp())
    e = aja(b, klo(18, 9, 59))
    assert len(e) == 1 and e[0]["myohassa_s"] == 599


def test_katkon_yli_tulevat_hetket_loytyvat_ja_jarjestyksessa():
    a = luo(t(), t(id=2, alku={"laji": "kello", "kello": "18:05"}, loppu=None), viimeksi=klo(17, 59).timestamp())
    assert [(x["id"]) for x in aja(a, klo(18, 8))] == [1, 2]


def test_aurinko_siirto_ei_sijaintia_ja_kaamos():
    nousu = klo(8, 0)
    au = lambda laji, p: datetime.combine(p, nousu.timetz()).replace(hour=8 if laji == "sunrise" else 15)
    a = luo(t(alku={"laji": "aurinko", "aurinko": "nousu", "siirto_min": -30}, loppu=None), viimeksi=klo(7, 0).timestamp())
    assert aja(a, klo(7, 29), au) == []
    assert len(aja(a, klo(7, 31), au)) == 1
    b = luo(t(alku={"laji": "aurinko", "aurinko": "lasku", "siirto_min": 0}, loppu=None), viimeksi=klo(10, 0).timestamp())
    assert aja(b, klo(15, 1), au, sij=False) == []
    assert (b.kuittaukset[-1]["tulos"], b.kuittaukset[-1]["syy"]) == ("ohitettu", "ei_sijaintia")
    c = luo(t(alku={"laji": "aurinko", "aurinko": "nousu", "siirto_min": 0}, loppu=None), viimeksi=klo(10, 0).timestamp())
    assert aja(c, klo(11, 0)) == [] and c.kuittaukset[-1]["syy"] == "aurinko_ei_nouse"


def test_aurinkoloppu_yon_yli():
    au = lambda laji, p: datetime.combine(p, klo(0).timetz()).replace(hour=7 if laji == "sunrise" else 15)
    a = luo(t(alku={"laji": "aurinko", "aurinko": "lasku", "siirto_min": 0}, loppu={"laji": "aurinko", "aurinko": "nousu", "siirto_min": 0}),
            viimeksi=klo(14, 0).timestamp())
    assert len(aja(a, klo(15, 1), au)) == 1
    e = aja(a, klo(7, 1, paiva=22), au)
    assert [x["hetki"] for x in e] == ["loppu"]


@pytest.mark.parametrize("a,syy", [
    ({"entity_id": "lock.ovi", "kyky": "lukko", "arvo": "avaa"}, "ajastus_ei_avaa"),
    ({"entity_id": "alarm_control_panel.k", "kyky": "halytin", "arvo": "purettu"}, "ajastus_ei_avaa"),
    ({"entity_id": "alarm_control_panel.k", "kyky": "onoff", "arvo": "pois"}, "ajastus_ei_avaa"),
    ({"entity_id": "lock.ovi", "kyky": "onoff", "arvo": "paalla"}, "ajastus_ei_avaa"),
    ({"entity_id": "cover.autotalli", "kyky": "kansi", "arvo": "avaa"}, "ajastus_ei_avaa"),
    ({"entity_id": "climate.olohuone", "kyky": "tavoite", "arvo": 21}, "lampopiiri"),
    ({"entity_id": "water_heater.vv", "kyky": "onoff", "arvo": "paalla"}, "lampopiiri"),
    ({"entity_id": "light.a", "kyky": "onoff", "arvo": "vaihda"}, "kyky_ei_tuettu"),
    ({"entity_id": "media_player.a", "kyky": "soita", "arvo": 1}, "kyky_ei_tuettu"),
    ({"entity_id": "light.a", "kyky": "kirkkaus", "arvo": 500}, "laite_ei_kelpaa"),
])
def test_kiinteat_rajat(a, syy):
    kutsut, ohitetut = sk.suunnittele([a], set())
    assert kutsut == [] and ohitetut == [(a["entity_id"], syy)]


def test_sallitut_kutsut_ja_ohita_lista():
    ok = [{"entity_id": "light.a", "kyky": "onoff", "arvo": "paalla"}, {"entity_id": "light.b", "kyky": "kirkkaus", "arvo": 40},
          {"entity_id": "light.c", "kyky": "vari", "arvo": "#ff8000"}, {"entity_id": "lock.ovi", "kyky": "lukko", "arvo": "lukitse"},
          {"entity_id": "light.d", "kyky": "onoff", "arvo": "pois"}]
    kutsut, ohitetut = sk.suunnittele(ok, {"light.d"})
    assert kutsut == [("light", "turn_on", {"entity_id": "light.a"}), ("light", "turn_on", {"entity_id": "light.b", "brightness_pct": 40}),
                      ("light", "turn_on", {"entity_id": "light.c", "rgb_color": [255, 128, 0]}), ("lock", "lock", {"entity_id": "lock.ovi"})]
    assert ohitetut == [("light.d", "ohita_lista")]


def test_tulos_syyt():
    assert sk.tulos(2, [], 0, 5) == ("ajettu", None)
    assert sk.tulos(2, [], 0, 300) == ("ajettu", "myohassa_ajettu")
    assert sk.tulos(1, [], 1, 5) == ("ajettu", "laite_ei_vastaa")
    assert sk.tulos(0, [], 1, 5) == ("ohitettu", "laite_ei_vastaa")
    assert sk.tulos(0, [("a", "lampopiiri")], 0, 5) == ("ohitettu", "lampopiiri")


@pytest.mark.parametrize("huono", [
    t(paivat=[7]), t(paivat=[]), t(alku={"laji": "kello", "kello": "25:00"}), t(alku={"laji": "aurinko", "aurinko": "nousu", "siirto_min": 181}),
    t(toiminnot=[{"entity_id": "ei kelpaa", "kyky": "onoff", "arvo": 1}]), t(ohita=["x"]), t(id=True),
])
def test_huono_joukko_hylataan_kokonaan(huono):
    a = sk.SkeneAjastus()
    with pytest.raises(sk.SkeneVirhe):
        a.aseta(1, [t(id=9), huono], 0)
    assert a.tilanteet == []


def test_versio_kuittaus_poista_ja_levytys():
    a = sk.SkeneAjastus()
    assert a.aseta(5, [t()], 100)["voimassa"] == [1]
    with pytest.raises(sk.SkeneVirhe):
        a.aseta(4, [], 100)
    b = sk.SkeneAjastus(a.talteen())
    assert b.versio == 5 and [x["id"] for x in b.tilanteet] == [1] and b.viimeksi == 100
    assert b.poista(6)["voimassa"] == [] and b.tilanteet == []
    for i in range(60):
        b.kirjaa({"id": 1, "hetki": "alku", "paiva": "2026-12-21"}, "ajettu", None)
    assert len(b.kuittaukset) == 50 and len(sk.SkeneAjastus(b.talteen()).kuittaukset) == 50


def test_sijainti():
    assert sk.sijainti_ok(60.1, 24.9) and not sk.sijainti_ok(0, 0) and not sk.sijainti_ok(None, 5) and not sk.sijainti_ok("x", 1)


def test_rekisteroinnit_118():
    c = (KOTI / "const.py").read_text()
    import json
    import re

    versio = re.search(r'^LISAOSA_VERSIO = "([^"]+)"', c, re.M).group(1)
    assert int(re.search(r"^HALLINTA_VERSIO = (\d+)", c, re.M).group(1)) >= 118
    for n in ("skene_ajastus_aseta", "skene_ajastus_poista", "skene_ajastus_tila"):
        assert f'"{n}",' in c and f"async def _{n}" in (KOTI / "hallinta.py").read_text()
    assert json.loads((KOTI / "manifest.json").read_text())["version"] == versio      # manifest ja const yhtä pitävät
    i = (KOTI / "__init__.py").read_text()
    assert "SKENE_AVAIN" in i and '"klevra_skene_ajastus"' in (KOTI / "yksimerkinta.py").read_text()


def test_sunnuntai_on_nolla():
    a = luo(t(paivat=[0], loppu=None), viimeksi=klo(17, 59, paiva=20).timestamp())    # 20.12.2026 on sunnuntai
    assert len(aja(a, klo(18, 0, 5, paiva=20))) == 1


def test_sama_versio_eri_sisallolla_hylataan():
    """Home 1 23.12.2026: viisi poistoa samalla versiolla käänteisessä järjestyksessä jätti kotiin poistettuja ajastuksia."""
    a = sk.SkeneAjastus()
    a.aseta(5, [t(id=1)], 0)
    assert a.aseta(5, [t(id=1)], 0)["voimassa"] == [1]                  # toisto on sallittu
    for yritys in (lambda: a.aseta(5, [t(id=1), t(id=2)], 0), lambda: a.poista(5)):
        with pytest.raises(sk.SkeneVirhe, match="versio_vanha"):
            yritys()
    assert a.versio == 5 and [x["id"] for x in a.tilanteet] == [1]
    assert a.poista(6)["voimassa"] == [] and a.poista(6)["voimassa"] == []


def test_sama_versio_levylta_luettuna():
    a = sk.SkeneAjastus()
    a.aseta(5, [t(id=1)], 0)
    b = sk.SkeneAjastus(a.talteen())
    assert b.aseta(5, [t(id=1)], 0)["voimassa"] == [1]


def test_ohita_lista_koskee_alkua_ja_loppua():
    """🧊 Palvelin luottaa tähän (HALLINTA 127): ohita-listan laite ei saa komentoa tilanteen alussa, lopussa eikä käsin ajettuna."""
    x = [{"entity_id": "switch.jk", "kyky": "onoff", "arvo": "pois"}, {"entity_id": "light.a", "kyky": "onoff", "arvo": "pois"}]
    s = t(toiminnot=x, lopeta_toiminnot=x, ohita=["switch.jk"])
    a = luo(s, viimeksi=klo(17, 59).timestamp())
    erat = aja(a, klo(18, 0, 10)) + aja(a, klo(23, 0, 5))
    a.aseta_sisalto({k: v for k, v in s.items() if k in ("id", "nimi", "toiminnot", "lopeta_toiminnot", "ohita")})
    erat += [a.kasin(1, h, klo(23, 1)) for h in ("alku", "loppu")]
    assert [e["hetki"] for e in erat] == ["alku", "loppu", "alku", "loppu"]
    for e in erat:
        kutsut, ohitetut = sk.suunnittele(e["toiminnot"], set(e["ohita"]))
        assert kutsut == [("light", "turn_off", {"entity_id": "light.a"})] and ohitetut == [("switch.jk", "ohita_lista")]
