"""1.41.0: käyrä, saunan tunnistus huoneen lämmönnoususta ja ohjauksen uusinta (Niko 15.12.2026)."""
import importlib.util
import pathlib

JUURI = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra"
spec = importlib.util.spec_from_file_location("oppiva_kayra", JUURI / "oppiva.py")
O = importlib.util.module_from_spec(spec)
spec.loader.exec_module(O)

T0 = 1_800_000_000 - (1_800_000_000 % 600)


def _lammin(profiili="kylpyhuone"):
    o = O.Oppiva({"profiili": profiili})
    for m in range(0, 6 * 60, 5):           # 6 h tasaista: 40 %, 22 °C
        o.havainto(T0 + m * 60, 40.0, 22.0)
    return o, T0 + 6 * 3600


def test_kayra_10_min_pisteet_ja_kaynti():
    o, t = _lammin()
    assert len(o.kayra) == 36 and o.kayra[-1][1:3] == [40.0, 22.0] and o.kayra[-1][3] == 0
    assert o.havainto(t, 60.0, 22.0) == "paalle"
    assert o.kayra[-1][3] == 1 and len(o.kuvaus(t)["kayra"]) <= 144
    assert O.Oppiva(None, o.talteen()).kayra == o.kayra


def test_huoneen_lammon_nousu_on_sauna_ja_jaahtyminen_kuivaa():
    o, t = _lammin()
    r = None
    for m in range(0, 21, 5):                # +4 °C 20 minuutissa
        r = o.havainto(t + m * 60, 41.0, 22.0 + m / 5)
    assert o.tila == "sauna" and o.syy == "sauna_lampo" and r is None
    t2 = t + 60 * 60
    assert o.havainto(t2, 55.0, 27.0) is None and o.tila == "sauna"       # lämpenee yhä, kosteus nousee: odotetaan
    assert o.havainto(t2 + 600, 55.0, 25.4) == "paalle" and o.tila == "kuivaus"


def test_kaynnissa_oleva_puhallin_sammuu_kun_sauna_lampenee():
    o, t = _lammin()
    assert o.havainto(t, 60.0, 22.0) == "paalle"
    r = None
    for m in range(5, 26, 5):
        r = o.havainto(t + m * 60, 60.0, 22.0 + m / 5) or r
    assert r == "pois" and o.tila == "sauna"


def test_loylyhuoneen_anturi_ei_lopu_oven_avaukseen():
    o, t = _lammin()
    for m in range(0, 61, 5):
        o.havainto(t + m * 60, 41.0, 22.0 + m)   # 22 → 82 °C
    assert o.tila == "sauna"
    assert o.havainto(t + 70 * 60, 41.0, 68.0) is None and o.tila == "sauna"   # −14 °C mutta yli rajan − 10


def test_ilman_saunaa_profiili_ohittaa_lammon():
    o, t = _lammin("autotalli")
    for m in range(0, 21, 5):
        o.havainto(t + m * 60, 41.0, 22.0 + m / 5)
    assert o.tila == "odottaa"


def test_ohjaus_uusitaan_ja_virhe_naytetaan():
    lahde = (JUURI / "puhallin.py").read_text()
    assert 'elif toimi is None and o.tila in ("kay", "kuivaus") and self.omat.get(pid):' in lahde
    assert 'p.state != "on" and time.time() - self._yritetty.get(pid, 0) >= 60' in lahde
    assert 'self.ohjausvirheet[pid] = {"aika"' in lahde and '"ohjausvirhe": self.ohjausvirheet.get(pid)' in lahde
