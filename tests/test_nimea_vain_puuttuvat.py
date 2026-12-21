"""🔵 nimea_laite `vain_puuttuvat` (BLU, Home 1 21.12.2026): oma nimi ja jo asetettu huone säilyvät, aluetta ei luoda."""
import asyncio
from types import SimpleNamespace as N

from test_laite_huone_heti import _h, _ymp


def _aja(monkeypatch, laite, tiedot):
    dr = _ymp(monkeypatch, [])
    dr.laite = laite
    h = _h()
    h._laite_tunnisteesta = lambda _t: laite
    return asyncio.run(h._nimea_laite({"laite_id": "l1", "vain_puuttuvat": True, **tiedot})), dr


def L(area=None, nimi=None):
    return N(id="l1", area_id=area, name_by_user=nimi, name="BTHome sensor ADFC")


def test_asettaa_nimen_ja_huoneen_kun_molemmat_puuttuvat(monkeypatch):
    r, dr = _aja(monkeypatch, L(), {"nimi": "Sauna-anturi", "huone": "MH 2"})
    assert sorted(r["muutettu"]) == ["area_id", "name_by_user"] and dr.kutsut == [{"name_by_user": "Sauna-anturi", "area_id": "mh2"}]


def test_oma_nimi_ja_asetettu_huone_sailyvat(monkeypatch):
    r, dr = _aja(monkeypatch, L("vanha", "Oma nimi"), {"nimi": "Sauna-anturi", "huone": "MH 2"})
    assert r == {"laite_id": "l1", "muutettu": [], "ohitettu": ["nimi", "huone"]} and dr.kutsut == []


def test_nimi_asetetaan_vaikka_huone_on_asetettu(monkeypatch):
    r, dr = _aja(monkeypatch, L("vanha"), {"nimi": "Sauna-anturi", "huone": "MH 2"})
    assert dr.kutsut == [{"name_by_user": "Sauna-anturi"}] and r["ohitettu"] == ["huone"]


def test_aluetta_ei_luoda(monkeypatch):
    r, dr = _aja(monkeypatch, L(), {"huone": "Ei olemassa"})
    assert dr.kutsut == [] and r["ohitettu"] == ["huone_ei_loydy"]


def test_ilman_lippua_vanha_toiminta_ylikirjoittaa_ja_luo(monkeypatch):
    dr = _ymp(monkeypatch, [])
    h = _h()
    h._laite_tunnisteesta = lambda _t: L("vanha", "Oma nimi")
    r = asyncio.run(h._nimea_laite({"laite_id": "l1", "nimi": "Uusi", "huone": "Uusi huone"}))
    assert sorted(r["muutettu"]) == ["area_id", "name_by_user"] and dr.kutsut[0]["name_by_user"] == "Uusi"
