"""🏠 Kerrosten hallinta (HALLINTA 89, Home 5, Home 1 19.12.2026): kerros_tallenna, kerros_poista, kerros_jarjesta.

Kerros pois vapauttaa alueet (floor_id=None) eikä poista huoneita. Järjestys = floor-rekisterin `level`."""
import asyncio
import sys
import types
from types import SimpleNamespace as N

import pytest

from test_silta import const, hallinta


class _Kerrokset:
    def __init__(self, rivit):
        self.rivit = {f.floor_id: f for f in rivit}
        self.poistetut = []

    def async_list_floors(self):
        return list(self.rivit.values())

    def async_get_floor(self, i):
        return self.rivit.get(i)

    def async_get_floor_by_name(self, nimi):
        return next((f for f in self.rivit.values() if f.name.lower() == nimi.lower()), None)

    def async_create(self, nimi, level=None):
        f = N(floor_id=f"uusi_{len(self.rivit)}", name=nimi, level=level)
        self.rivit[f.floor_id] = f
        return f

    def async_update(self, i, name=None, level="ei", **_kw):
        f = self.rivit[i]
        if name is not None:
            f.name = name
        if level != "ei":
            f.level = level
        return f

    def async_delete(self, i):
        self.poistetut.append(i)
        del self.rivit[i]


class _Alueet:
    def __init__(self, rivit):
        self.rivit = {a.id: a for a in rivit}
        self.poistetut = []

    def async_list_areas(self):
        return list(self.rivit.values())

    def async_update(self, i, floor_id=None, **_kw):
        self.rivit[i].floor_id = floor_id

    def async_delete(self, i):
        self.poistetut.append(i)


def _ymparisto(monkeypatch, kerrokset, alueet=()):
    fr, ar = _Kerrokset(kerrokset), _Alueet(alueet)
    frm, arm = types.ModuleType("homeassistant.helpers.floor_registry"), types.ModuleType("homeassistant.helpers.area_registry")
    frm.async_get, arm.async_get = (lambda _h: fr), (lambda _h: ar)
    apu = types.ModuleType("homeassistant.helpers")
    apu.floor_registry, apu.area_registry = frm, arm
    for nimi, m in (("homeassistant", types.ModuleType("homeassistant")), ("homeassistant.helpers", apu),
                    ("homeassistant.helpers.floor_registry", frm), ("homeassistant.helpers.area_registry", arm)):
        monkeypatch.setitem(sys.modules, nimi, m)
    return fr, ar


def _h():
    return hallinta.Hallinta(N(states=N(get=lambda _e: None)))


def _k(i, nimi, taso=None):
    return N(floor_id=i, name=nimi, level=taso)


def test_toiminnot_tunnetaan():
    assert {"kerros_tallenna", "kerros_poista", "kerros_jarjesta"} <= set(const.HALLINTA_TOIMINNOT)


def test_tallenna_luo_uuden_ja_nimeaa_vanhan(monkeypatch):
    fr, _ = _ymparisto(monkeypatch, [_k("a", "Alakerta", 0)])
    r = asyncio.run(_h()._kerros_tallenna({"nimi": "  Yläkerta ", "taso": 1}))["kerros"]
    assert r["nimi"] == "Yläkerta" and r["taso"] == 1 and len(fr.rivit) == 2
    asyncio.run(_h()._kerros_tallenna({"id": "a", "nimi": "Pohjakerros", "taso": -1}))
    assert fr.rivit["a"].name == "Pohjakerros" and fr.rivit["a"].level == -1
    # taso pois tiedoista → taso ei muutu
    asyncio.run(_h()._kerros_tallenna({"id": "a", "nimi": "Kellari"}))
    assert fr.rivit["a"].level == -1


def test_tallenna_hylkaa_tyhja_tuplanimi_tuntematon_ja_huono_taso(monkeypatch):
    _ymparisto(monkeypatch, [_k("a", "Alakerta"), _k("b", "Yläkerta")])
    for tiedot, koodi in (({"nimi": "  "}, "kerroksen_nimi_puuttuu"),
                          ({"nimi": "alakerta"}, "kerros_on_jo"),
                          ({"id": "b", "nimi": "Alakerta"}, "kerros_on_jo"),
                          ({"id": "x", "nimi": "Uusi"}, "kerrosta_ei_loydy"),
                          ({"nimi": "Uusi", "taso": "1"}, "taso_virheellinen"),
                          ({"nimi": "Uusi", "taso": True}, "taso_virheellinen")):
        with pytest.raises(hallinta.Hylatty, match=koodi):
            asyncio.run(_h()._kerros_tallenna(tiedot))


def test_poista_vapauttaa_alueet_eika_poista_huoneita(monkeypatch):
    fr, ar = _ymparisto(monkeypatch, [_k("a", "Alakerta"), _k("b", "Yläkerta")],
                        [N(id="r1", floor_id="a"), N(id="r2", floor_id="a"), N(id="r3", floor_id="b")])
    r = asyncio.run(_h()._kerros_poista({"id": "a"}))
    assert r == {"poistettu": "a", "vapautettu_alueita": 2}
    assert fr.poistetut == ["a"] and ar.poistetut == []
    assert [a.floor_id for a in ar.rivit.values()] == [None, None, "b"]


def test_poista_hylkaa_tuntemattoman(monkeypatch):
    fr, _ = _ymparisto(monkeypatch, [_k("a", "Alakerta")])
    for tiedot in ({}, {"id": "x"}):
        with pytest.raises(hallinta.Hylatty, match="kerrosta_ei_loydy"):
            asyncio.run(_h()._kerros_poista(tiedot))
    assert fr.poistetut == []


def test_jarjesta_ylin_ensin_saa_suurimman_tason(monkeypatch):
    fr, _ = _ymparisto(monkeypatch, [_k("a", "A"), _k("b", "B"), _k("c", "C")])
    asyncio.run(_h()._kerros_jarjesta({"idt": ["c", "a", "b"]}))  # c ylimpänä
    assert [fr.rivit[i].level for i in ("c", "a", "b")] == [2, 1, 0]


def test_jarjesta_sailyttaa_tasojen_joukon_kellari_pysyy_miinuksena(monkeypatch):
    fr, _ = _ymparisto(monkeypatch, [_k("kellari", "Kellari", -1), _k("maa", "Maantaso", 0), _k("ylos", "Yläkerta", 1)])
    asyncio.run(_h()._kerros_jarjesta({"idt": ["ylos", "maa", "kellari"]}))  # sama järjestys kuin ennen
    assert [fr.rivit[i].level for i in ("kellari", "maa", "ylos")] == [-1, 0, 1]
    asyncio.run(_h()._kerros_jarjesta({"idt": ["maa", "ylos", "kellari"]}))  # maantaso ja yläkerta vaihtavat paikkaa
    assert (fr.rivit["maa"].level, fr.rivit["ylos"].level, fr.rivit["kellari"].level) == (1, 0, -1)


def test_jarjesta_tuplatasot_tai_puuttuva_taso_numeroidaan_alhaalta(monkeypatch):
    fr, _ = _ymparisto(monkeypatch, [_k("a", "A", 5), _k("b", "B", 5), _k("c", "C")])
    asyncio.run(_h()._kerros_jarjesta({"idt": ["c", "a", "b"]}))
    assert [fr.rivit[i].level for i in ("c", "a", "b")] == [2, 1, 0]


def test_jarjesta_hylkaa_virheellisen_eika_muuta_mitaan(monkeypatch):
    fr, _ = _ymparisto(monkeypatch, [_k("a", "A", 7), _k("b", "B", 8)])
    for idt, koodi in ((None, "jarjestys_virheellinen"), ([], "jarjestys_virheellinen"), (["a", "a"], "jarjestys_virheellinen"),
                       ([1, 2], "jarjestys_virheellinen"), (["a", "x"], "kerrosta_ei_loydy"), (["a"], "jarjestys_vaillinainen")):
        with pytest.raises(hallinta.Hylatty, match=koodi):
            asyncio.run(_h()._kerros_jarjesta({"idt": idt}))
    assert (fr.rivit["a"].level, fr.rivit["b"].level) == (7, 8)
