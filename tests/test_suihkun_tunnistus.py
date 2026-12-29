"""Äkillinen kosteuden nousu = suihku (Niko 29.12.2026: «syy ei ollut pelkästään kosteusprosentti vaan äkillinen kosteuden nousu lyhyessä
ajassa»). Kosteusraja +16 jää voimaan tavalliselle kosteudelle, koska puhallin «huuti koko ajan»: vain oikea suihku ohittaa sen.

Tavallinen taso 47 %. Anturi ilmoittaa vain muuttuneen arvon, `vali` minuutin välein."""
import sys

import pytest
import test_puhallin_pysaytys as T

O = sys.modules["klevra_pys.oppiva"]
P = T.P
T0 = 1_767_000_000 // 300 * 300


def nousu(huippu, kesto, alku=0):
    return lambda m: 47 + (huippu - 47) * min(1, max(0, m - alku) / kesto)


def heilahdus(n, kesto, palaa):
    return lambda m: 47 if m < 0 else 47 + n * m / kesto if m < kesto else 47 + n * max(0, 1 - (m - kesto) / palaa)


def uusi(raja=16, edellinen_min=None, **aset):
    o = O.Oppiva({"profiili": "kylpyhuone", "nousu": raja, "max_kaynti_min": 30, **aset})
    o.lokerot = [[T0 - i * 300, 47.0] for i in range(2000, 0, -1)]
    if edellinen_min is not None:
        o.tapahtumat = [{"alku": T0 - (edellinen_min + 20) * 60, "loppu": T0 - edellinen_min * 60, "syy": "akillinen_nousu", "laji": "suihku"}]
    return o


def aja(o, f, vali=1, pituus=70):
    """(käynnistyksen minuutti tai None, ohjauslokin rivit)"""
    edellinen, rivit = None, []
    for m in range(-30, pituus):
        k = round(f(m), 1)
        muuttui = m % vali == 0 and k != edellinen
        if muuttui:
            edellinen = k
        r = o.havainto(T0 + m * 60, k if muuttui else None)
        if o.ohitettu:
            rivit.append(o.ohitettu)
            o.ohitettu = None
        if r == "paalle":
            return m, rivit
    return None, rivit


@pytest.mark.parametrize("raja", [8, 16, 40])
@pytest.mark.parametrize("vali", [1, 5, 6, 10, 15])
def test_suihku_kaynnistaa_kosteusrajasta_ja_anturin_valista_riippumatta(raja, vali):
    m, rivit = aja(uusi(raja), nousu(60, 10), vali)
    assert m is not None and m <= max(7, 2 * vali) and rivit == []


def test_hidas_suihku_kaynnistaa():
    assert aja(uusi(), nousu(54, 8))[0] in (7, 8)


@pytest.mark.parametrize("vali", [1, 5, 6, 10, 15])
@pytest.mark.parametrize("f", [heilahdus(5, 2, 8), heilahdus(6, 3, 8), heilahdus(7, 3, 6), nousu(57, 60), nousu(57, 180), nousu(60, 180)],
                         ids=["kasienpesu", "kasienpesu6", "ovi", "pyykki", "saa", "saa13"])
def test_pieni_tai_hidas_nousu_ei_kaynnista(f, vali):
    assert aja(uusi(), f, vali, 200)[0] is None


@pytest.mark.parametrize("vali", [1, 5, 10, 15])
def test_pomppaus_kaynnin_jalkeen_ei_kaynnista_mutta_uusi_suihku_kaynnistaa(vali):
    assert aja(uusi(edellinen_min=5), heilahdus(9, 4, 15), vali)[0] is None
    for minuutit in (30, 60, 90):
        assert aja(uusi(edellinen_min=minuutit), nousu(65, 8), vali)[0] <= max(6, 2 * vali)


def test_tasainen_kosteus_yli_tavallisen_noudattaa_kosteusrajaa():
    assert aja(uusi(16), nousu(58, 40))[0] is None and aja(uusi(8), nousu(58, 40))[0] is not None


def test_kuivan_ilman_kaynti_ja_paluu_ei_ole_suihku():
    """Tuuletus laskee kosteuden 47 → 38, ja se palaa nopeasti."""
    assert aja(uusi(), lambda m: 47 if m < 0 else 38 if m < 15 else min(47, 38 + (m - 15) * 3))[0] is None


# ── Yhteinen funktio (puhallin ja suihkun ajan kaiutin) ─────────────────────

def _rivit(*arvot, vali=60):
    return [[T0 + i * vali, float(a)] for i, a in enumerate(arvot)]


def test_suihku_alkoi_ilman_puhallinta():
    n = _rivit(47, 47, 49, 52, 55, 58)
    assert O.suihku_alkoi(n, n[-1][0], 4.0) is True and O.suihku_alkoi(n, n[-1][0], 4.0, perus=47) is True
    assert O.suihku_alkoi(n, n[-1][0], 4.0, perus=56) is False
    assert O.suihku_alkoi([], T0, 4.0) is False and O.suihku_alkoi(_rivit(80), T0, 4.0) is False
    tasainen = _rivit(*[78, 78.5] * 20)
    assert O.suihku_alkoi(tasainen, tasainen[-1][0], 2.0) is False


def test_herkempi_kynnys_tunnistaa_aiemmin():
    n = _rivit(47, 47, 49, 51.5)
    assert O.suihku_alkoi(n, n[-1][0], 4.0) is False and O.suihku_alkoi(n, n[-1][0], 2.0) is True


def test_yksi_virheellinen_lukema_ei_ole_suihku():
    ylos = _rivit(47, 47, 90)
    assert O.suihku_alkoi(ylos, ylos[-1][0], 4.0) is False
    assert O.suihku_alkoi(ylos, ylos[-1][0] + 120, 4.0) is True          # lukema pysyi
    alas = _rivit(47, 47, 0, 47, 47, 47.5, 47, 47.5, 47, 47.5)
    for i in range(4, len(alas) + 1):                                    # myös kun virhe osuu 5 minuutin vertailuhetkeen
        assert O.suihku_alkoi(alas[:i], alas[i - 1][0], 4.0) is False


def test_pitkaan_hiljaa_ollut_anturi():
    """Edellinen lukema kolme tuntia sitten: se on yhä voimassa. Nousu jaetaan enintään 15 minuutille."""
    o = uusi()
    o.havainto(T0, 47.0)
    assert o.havainto(T0 + 3 * 3600, 60.0) == "paalle"
    o = uusi()
    o.havainto(T0, 47.0)
    assert o.havainto(T0 + 3 * 3600, 55.0) is None


# ── Ohjausloki ──────────────────────────────────────────────────────────────

def test_ohitettu_nousu_kirjataan_kerran_ja_suihku_ei_lainkaan():
    m, rivit = aja(uusi(), heilahdus(7, 3, 6))
    assert m is None and [r["syy"] for r in rivit] == ["pieni"] and rivit[0]["nousu"] == 7.0
    m, rivit = aja(uusi(edellinen_min=5), heilahdus(9, 4, 15))
    assert m is None and [r["syy"] for r in rivit] == ["pomppaus"]
    assert aja(uusi(), heilahdus(5.8, 3, 8))[1] == []                       # käsien pesu ei täytä lokia


def test_tauon_ja_hiljaisen_ajan_syy_kirjataan():
    o = uusi()
    o._tauolle(T0 - 60)
    o.tauko_asti = T0 + 7200
    assert [r["syy"] for r in aja(o, heilahdus(9, 4, 6))[1]] == ["tauko"]
    o = uusi()
    o.hiljaista = lambda nyt: True
    assert [r["syy"] for r in aja(o, nousu(65, 8))[1]] == ["hiljainen_aika"]


def test_puhallin_kirjaa_syyn_huomioihin():
    h, p = T._uusi("off")
    p._paivita_anturit = lambda pid: None
    o = p.oppivat["kylpy"] = uusi()
    p.data["kylpy"]["kosteus"] = None
    o.ohitettu = {"syy": "pomppaus", "nousu": 9.0, "raja": 10.0, "kosteus": 56.0}
    p._arvioi("kylpy", ajastettu=True)
    assert p.huomiot["kylpy"] == [{"aika": p.huomiot["kylpy"][0]["aika"], "laji": "nousu_ohitettu", "syy": "pomppaus", "viesti":
                                   "Kosteus nousi äkillisesti 9 %-yks. (56 %), mutta puhallinta ei käynnistetty: edellinen käynti päättyi alle 2 h sitten, "
                                   "suihkuun vaaditaan 10."}]
    assert o.ohitettu is None


# ── Opitut hetket ───────────────────────────────────────────────────────────

def test_kasin_kaynnistetyt_eivat_kerry_opituiksi_hetkiksi():
    o = uusi()
    for syy in ("kasin_paalle", "yli_perustason"):
        o.tapahtumat = [{"alku": T0 - p * 86400, "loppu": T0 - p * 86400 + 1800, "kesto_min": 30, "laji": "muu", "syy": syy} for p in range(1, 6)]
        assert len(o.piikit(T0)) == (syy == "yli_perustason") and len(o.tapahtumat) == 5
