"""Saunatilan lopetus käsin [Niko 27.12.2026: «Poisto käsin ei poistanut tilaa vaan se odotti viilennystä»].

Ennen: «Lopeta saunatila» palautti valot ja automaatiot, mutta oppiva puhallin jäi tilaan «sauna», kunnes löylyhuone jäähtyi (enintään 6 h).
"""
import sys
import types

import pytest

import test_puhallin_pysaytys as T

O = sys.modules["klevra_pys.oppiva"]
P = T.P
T0 = 1_766_800_000


def _sauna(kosteus=60.0, anturi=True):
    """Tavallinen taso 40 %, sitten sauna kuumana."""
    o = O.Oppiva({})
    o.sauna_anturi = anturi
    for i in range(60):
        o.havainto(T0 + i * 600, 40.0, 22.0, 22.0)
    nyt = T0 + 60 * 600
    o.havainto(nyt, kosteus, 24.0 if anturi else 80.0, 80.0)
    assert o.tila == "sauna"
    return o, nyt


def test_ilman_lopetusta_kuuma_sauna_odottaa_jaahtymista():
    o, nyt = _sauna()
    assert o.havainto(nyt + 60, 60.0, 24.0, 79.0) is None and o.tila == "sauna"


def test_kostea_huone_kuivataan_heti():
    o, nyt = _sauna(60.0)
    assert o.lopeta_sauna(nyt + 60) == "paalle"
    assert o.tila == "kuivaus" and o.syy == "saunan_jalkeen"


@pytest.mark.parametrize("anturi", [True, False])
def test_kuuma_sauna_ei_aloita_tilaa_uudelleen(anturi):
    o, nyt = _sauna(40.0, anturi)
    assert o.lopeta_sauna(nyt + 60) is None and o.tila == "odottaa"
    for i in range(2, 60):
        o.havainto(nyt + i * 60, 40.0, 24.0 if anturi else 80.0, 80.0 + i / 10)
        assert o.tila == "odottaa"


def test_lopetus_kesken_lampenemisen_pitaa():
    """Lopetus 45 asteessa: lämpö nousee vielä, eikä nousu aloita tilaa uudelleen."""
    o = O.Oppiva({})
    o.sauna_anturi = True
    for i in range(60):
        o.havainto(T0 + i * 600, 40.0, 22.0, 22.0)
    nyt = T0 + 60 * 600
    o.havainto(nyt, 40.0, 22.0, 45.0)
    assert o.tila == "sauna"
    o.lopeta_sauna(nyt + 10)
    for i in range(1, 30):
        o.havainto(nyt + i * 60, 40.0, 22.0, 45.0 + i)
        assert o.tila == "odottaa"


def test_seuraava_sauna_tunnistetaan_jaahtymisen_jalkeen():
    o, nyt = _sauna(40.0)
    o.lopeta_sauna(nyt + 60)
    for i in range(1, 7):
        o.havainto(nyt + i * 1800, 40.0, 22.0, 80.0 - i * 9)
    assert o.sauna_ohi is None and o.tila == "odottaa"
    o.havainto(nyt + 5 * 3600, 40.0, 22.0, 25.0)
    o.havainto(nyt + 5 * 3600 + 900, 40.0, 22.0, 45.0)
    assert o.tila == "sauna"


def test_lopetus_kylmana_ei_esta_seuraavaa_saunaa():
    o = O.Oppiva({})
    o.sauna_anturi = True
    for i in range(60):
        o.havainto(T0 + i * 600, 40.0, 22.0, 24.0)
    nyt = T0 + 60 * 600
    assert o.lopeta_sauna(nyt) is None and o.sauna_ohi is None
    o.havainto(nyt + 300, 40.0, 22.0, 45.0)
    assert o.tila == "sauna"


def test_kuuma_sauna_ilman_tilaa_estetaan():
    """Puhallin kuivaa jo, kun asukas lopettaa: kuuma löylyhuone ei saa palauttaa saunatilaa."""
    o, nyt = _sauna()
    o.tila = "kuivaus"
    o.lopeta_sauna(nyt + 60)
    assert o.sauna_ohi is not None


def test_esto_paattyy_viimeistaan_ja_sailyy_uudelleenkaynnistyksen_yli():
    o, nyt = _sauna(40.0)
    o.lopeta_sauna(nyt + 60)
    u = O.Oppiva({}, o.talteen())
    u.sauna_anturi = True
    u.havainto(nyt + 120, 40.0, 22.0, 80.0)
    assert u.tila == "odottaa"
    u.havainto(nyt + O.SAUNA_OHI_S + 120, 40.0, 22.0, 80.0)
    assert u.tila == "sauna"


def _talo(tunnus, kosteus=60.0):
    o, nyt = _sauna(kosteus)
    h = T.Hass(["off"])
    puhallin = types.SimpleNamespace(state="off", attributes={})
    autom = types.SimpleNamespace(state="on", attributes={"id": tunnus})
    h.states = types.SimpleNamespace(get=lambda e: autom if e.startswith("automation.") else puhallin)
    p = P.OppivatPuhaltimet(h)
    p.data["kylpy"], p.oppivat["kylpy"] = {"nimi": "Kylpyhuone", "puhallin": "switch.puhallin"}, o
    p._paivita_anturit = lambda pid: None

    async def tallenna(pakota=True):
        return None
    p.tallenna = tallenna
    return h, p, o


def _aja(p, **data):
    p._saunatila_ajettu(types.SimpleNamespace(data={"entity_id": "automation.saunatila", **data}))


def test_lopeta_saunatila_nappi_paattaa_puhaltimen_tilan(monkeypatch):
    h, p, o = _talo("klevra_psaunatila1_pois")
    monkeypatch.setattr(P.time, "time", lambda: T0 + 60 * 600 + 60)
    _aja(p)
    assert o.tila == "kuivaus" and p.omat["kylpy"] is True
    T._aja(h)
    assert ("switch", "turn_on", "switch.puhallin") in h.kutsut


def test_itsestaan_paattynyt_ja_vieras_automaatio_eivat_muuta(monkeypatch):
    monkeypatch.setattr(P.time, "time", lambda: T0 + 60 * 600 + 60)
    _h, p, o = _talo("klevra_psaunatila1_pois")
    _aja(p, source="numeric state of sensor.sauna")
    assert o.tila == "sauna"
    _h, p, o = _talo("klevra_pmuu_pois")
    _aja(p)
    assert o.tila == "sauna"


def test_uusi_aloitus_purkaa_eston(monkeypatch):
    monkeypatch.setattr(P.time, "time", lambda: T0 + 60 * 600 + 60)
    _h, p, o = _talo("klevra_psaunatila1", 40.0)
    p.lopeta_sauna("kylpy")
    assert o.sauna_ohi is not None
    _aja(p)
    assert o.sauna_ohi is None


def test_tuntematon_puhallin_hylataan():
    _h, p, _o = _talo("x")
    with pytest.raises(P.PuhallinVirhe):
        p.lopeta_sauna("ei_ole")
