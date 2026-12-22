"""Niko 22.12.2026 klo 8.47: uusi suihku tauon aikana (83 %) ei käynnistänyt puhallinta, ja puhallin kävi suihkun jälkeen vähän väliä.

Simulaatio minuutin välein: tavallinen taso 40 %, kylpyhuoneen profiili, kosteusraja +16 (kuten videossa)."""
import sys

import test_puhallin_pysaytys as T  # noqa: F401 — lataa moduulit

O = sys.modules["klevra_pys.oppiva"]
T0 = 1_766_000_100 // 300 * 300


def uusi(**aset):
    o = O.Oppiva({"profiili": "kylpyhuone", "nousu": 16, **aset})
    o.lokerot = [[T0 - i * 300, 40.0] for i in range(2000, 0, -1)]
    return o


def vali(a, b, n):
    return [a + (b - a) * i / n for i in range(n)]


def aja(o, kosteudet, alku=0):
    """[(minuutti, toimi, syy)]"""
    ulos = []
    for i, k in enumerate(kosteudet):
        r = o.havainto(T0 + (alku + i) * 60, k)
        if r:
            ulos.append((alku + i, r, o.syy))
    return ulos


SUIHKU = [40.0] * 15 + vali(40, 62, 6) + vali(62, 45.5, 26)


def test_uusi_suihku_katkaisee_enimmaisajan_tauon():
    o = uusi(max_kaynti_min=30)
    r = aja(o, SUIHKU + vali(45.5, 45, 5) + vali(45, 83, 8) + [82.0] * 10)
    assert [x[1] for x in r] == ["paalle", "pois", "paalle"]
    assert r[1][2] == "maksimiajan_tauko" and r[2][0] <= 58, r   # alle 6 min suihkun alusta (min 52), ei tauon lopussa (min 77)


def test_tasaisen_kostea_tila_pitaa_tauon():
    o = uusi(max_kaynti_min=30)
    r = aja(o, [40.0] * 15 + vali(40, 75, 6) + [75.0, 76.0] * 25)
    pois = [x for x in r if x[1] == "pois"][0][0]
    assert all(x[0] >= pois + 30 for x in r if x[0] > pois), r


def test_kasin_sammutus_pitaa_mutta_uusi_suihku_kaynnistaa():
    o = uusi()
    k = [40.0] * 15 + vali(40, 62, 6) + vali(62, 50, 10)
    aja(o, k)
    n = len(k)
    o.sammutettu_kasin(T0 + n * 60)
    assert aja(o, [50.0] * 5 + vali(50, 58, 4) + [58.0] * 6, n + 1) == []      # sama suihku ei käynnistä uudelleen
    r = aja(o, vali(58, 83, 6) + [82.0] * 5, n + 16)
    assert r and r[0][1] == "paalle" and o.tila == "kay"
    assert o.kasin_pois is False


def test_kosteuden_pomppaus_ei_kaynnista_alle_rajan():
    k = [40.0] * 15 + vali(40, 61, 6) + vali(61, 43, 25)
    for h in (52, 50, 49, 49, 48):
        k += vali(43, h, 4) + [float(h)] * 6 + vali(h, 42.8, 15)
    r = aja(uusi(), k)
    assert [x[1] for x in r] == ["paalle", "pois"], r


def test_uusi_suihku_kaynnin_jalkeen_kaynnistaa():
    r = aja(uusi(), [40.0] * 15 + vali(40, 61, 6) + vali(61, 42, 25) + [42.0] * 5 + vali(42, 70, 8))
    assert [x[1] for x in r] == ["paalle", "pois", "paalle"], r


def test_asukkaan_kaynnistys_paattaa_tauon():
    o = uusi()
    aja(o, SUIHKU[:30])
    o.sammutettu_kasin(T0 + 30 * 60)
    assert o.kasin_kaynnissa(T0 + 35 * 60) is True and o.tila == "kay" and o.tauko_asti is None


def test_hiljainen_aika_voittaa_uuden_suihkun():
    o = uusi(max_kaynti_min=30)
    aja(o, SUIHKU + [45.0] * 2)
    assert o.tila == "tauko"
    o.hiljaista = lambda nyt: True
    assert aja(o, vali(45, 83, 8) + [83.0] * 5, 49) == [] and o.tila == "tauko"


def test_tauon_tiedot_sailyvat_uudelleenkaynnistyksessa():
    o = uusi(max_kaynti_min=30)
    aja(o, SUIHKU + [45.0] * 2)
    u = O.Oppiva({"profiili": "kylpyhuone", "nousu": 16, "max_kaynti_min": 30}, o.talteen())
    assert u.tauko_pohja == 45.0 and u.tauko_alkoi == o.tauko_alkoi
    assert aja(u, vali(45, 83, 8), 49)[0][1] == "paalle"


def test_kasin_sammutus_kesken_suihkun_pitaa_kymmenen_minuuttia():
    """Asukas sammuttaa, vaikka kosteus nousee yhä jyrkästi: puhallin ei saa käynnistyä heti uudelleen."""
    o = uusi()
    k = [40.0] * 15 + vali(40, 60, 6)
    aja(o, k)
    n = len(k)
    o.sammutettu_kasin(T0 + n * 60)
    assert aja(o, vali(60, 86, 8), n + 1) == [] and o.tila == "tauko"
