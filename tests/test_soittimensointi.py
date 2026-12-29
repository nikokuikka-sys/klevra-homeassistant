"""🎚️ Sointi Music Assistantin suotimilla (Niko 29.12.2026): sama käyrä kuin Klevran kaiuttimilla, eikä kuulutus heikkene."""
import importlib.util
import itertools
import math
from pathlib import Path

import pytest

JUURI = Path(__file__).resolve().parent.parent


def _lataa(polku, nimi):
    s = importlib.util.spec_from_file_location(nimi, JUURI / polku)
    m = importlib.util.module_from_spec(s)
    s.loader.exec_module(m)
    return m


S = _lataa("custom_components/klevra/soittimensointi.py", "klevra_soittimensointi")
KAIKKI = [a for a in itertools.product((-6, -3, 0, 4, 6), repeat=3) if any(a)]


def _kaiuttimen_kayra():
    import sys
    sys.path.insert(0, str(JUURI / "klevra_kaiuttimet"))
    try:
        from kaiuttimet import sointi
        return sointi
    finally:
        sys.path.pop(0)


def test_sama_kayra_ja_rajat_kuin_klevran_kaiuttimilla():
    k = _kaiuttimen_kayra()
    assert S.SOINTI == k.KENTAT and S.SOINTI_RAJA == k.RAJA_DB and S.KUULUTUSALUE == k.HALYTYSALUE
    for a in KAIKKI:
        for hz in (40, 120, 400, 1000, 2500, 5000, 12000):
            assert S.vahvistus_db(a, hz) == pytest.approx(k.vahvistus_db(a, hz), abs=1e-6), (a, hz)


def test_kuulutuksen_taso_ei_muutu():
    for a in KAIKKI:
        eq, _ = S.suotimet(a)
        teho = [10 ** ((S.vahvistus_db(a, 300 * (4000 / 300) ** (i / 200)) + eq["preamp"]) / 10) for i in range(201)]
        assert abs(10 * math.log10(sum(teho) / 201)) < 0.1, a


def test_suotimet_ovat_music_assistantin_muotoa():
    eq, rajoitin = S.suotimet((4, 0, -1))
    assert [(b["type"], b["frequency"], b["gain"], b["channel"]) for b in eq["bands"]] == [("low_shelf", 120.0, 4.0, "ALL"), ("peak", 1000.0, 0.0, "ALL"), ("high_shelf", 5000.0, -1.0, "ALL")]
    assert rajoitin == {"type": "safety_limiter", "enabled": True, "ceiling": -1.0} and S.suotimet((0, 0, 0)) == []


def test_oma_suodin_loytyy_ja_muut_sailyvat():
    omat, muu = S.suotimet((6, 0, 0)), {"type": "safety_limiter", "enabled": True, "ceiling": -3.0}
    luetut = [muu, {**omat[0], "uusi_kentta": 1}, omat[1], omat[1]]
    assert S.ilman(luetut, omat) == ([muu, omat[1]], 2), "käyttäjän samanlainen suodin jää"
    assert S.ilman([{**omat[0], "enabled": False}], omat)[1] == 0 and S.ilman(None, omat) == ([], 0)
    assert not S.kelpaa((7, 0, 0)) and not S.kelpaa((1.0, 0, 0)) and not S.kelpaa((True, 0, 0)) and S.kelpaa((-6, 0, 6))


def test_vaimennin_on_tunnistettava_ja_music_assistantin_rajoissa():
    assert S.vaimennin(-12.0) == {"type": "gain", "enabled": True, "gain": -12.001}
    for db in (0.0, -0.1, -12.0, -60.0, 60.0):
        g = S.vaimennin(db)["gain"]
        assert -60 <= g <= 60 and abs(g - db) <= 0.0011
        assert S.ilman([{"type": "gain", "enabled": True, "gain": db}], [S.vaimennin(db)])[1] == 0, "käyttäjän oma vahvistus ei ole Klevran"
