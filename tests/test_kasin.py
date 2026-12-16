"""1.43.0: käsin tai muualta käynnistetty puhallin otetaan hoitoon ja sammutetaan kuivana (Niko 15.12.2026)."""
import importlib.util
import pathlib

JUURI = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra"
spec = importlib.util.spec_from_file_location("oppiva_kasin", JUURI / "oppiva.py")
O = importlib.util.module_from_spec(spec)
spec.loader.exec_module(O)
T0 = 1_800_000_000


def _tasainen(aset=None):
    o = O.Oppiva(aset or {"profiili": "kylpyhuone"})
    for m in range(0, 4 * 60, 5):
        o.havainto(T0 + m * 60, 40.0)
    return o, T0 + 4 * 3600


def test_kasin_kaynnistetty_sammuu_kuivana_vasta_minimin_jalkeen():
    o, t = _tasainen()
    assert o.kasin_kaynnissa(t) is True and o.tila == "kay" and o.syy == "kasin_paalle"
    r = None
    for m in range(1, 29):
        r = o.havainto(t + m * 60, 40.0) or r
    assert r is None and o.tila == "kay"                 # kuiva, mutta alle 30 min
    for m in range(29, 40):
        r = o.havainto(t + m * 60, 40.0) or r
    assert r == "pois" and o.tila == "odottaa" and o.tapahtumat[-1]["syy"] == "kasin_paalle"


def test_kasin_kaynnistetty_kosteana_kay_kunnes_kuiva():
    o, t = _tasainen()
    o.kasin_kaynnissa(t)
    for m in range(1, 45):
        assert o.havainto(t + m * 60, 65.0 - m * 0.2) is None      # kostea ja laskee yhä: jatkuu


def test_kasin_sammutus_pois_paalta_ja_ei_kesken_oman_kaynnin():
    o, t = _tasainen({"profiili": "kylpyhuone", "kasin_sammutus": 0})
    assert o.kasin_kaynnissa(t) is False and o.tila == "odottaa"
    o2, t2 = _tasainen()
    assert o2.havainto(t2, 60.0) == "paalle"
    assert o2.kasin_kaynnissa(t2 + 60) is False and o2.syy != "kasin_paalle"


def test_puhallin_ottaa_omistuksen_lahteessa():
    l = (JUURI / "puhallin.py").read_text()
    assert 'if uusi.state == "on" and not getattr(self, "_oma_ohjaus", False) and not self.omat.get(pid):' in l
    assert 'elif p is not None and o.aset.get("kasin_sammutus"):' in l
    assert 'if p is not None and p.state == "on" and not self._jarru(pid) and o.kasin_kaynnissa(time.time()):' in l   # + retake-jarru
