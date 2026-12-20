"""⏱ 1.134.2 (HALLINTA 101, ei uusia toimintoja; nouto-hanta-1219 V3): ensimmäinen yhteysvirhe → uusi yritys 1 s päästä; toisesta eksponentiaalinen tauko kuten ennen."""
import ast
from pathlib import Path

LAHDE = (Path(__file__).resolve().parents[1] / "custom_components" / "klevra" / "__init__.py").read_text(encoding="utf-8")


def _funktio():
    puu = ast.parse(LAHDE)
    f = next(n for n in puu.body if isinstance(n, ast.FunctionDef) and n.name == "virhe_vali")
    nimet = {"OLETUS_VALI": 5, "VIRHE_KATTO_S": 300}
    exec(compile(ast.Module(body=[f], type_ignores=[]), "virhe_vali", "exec"), nimet)
    return nimet["virhe_vali"]


def test_ensimmainen_virhe_yrittaa_heti_uudelleen():
    assert _funktio()(1) == 1


def test_toisesta_virheesta_eksponentiaalinen_kuten_ennen():
    f = _funktio()
    assert [f(n) for n in (2, 3, 4, 5)] == [10, 20, 40, 80]


def test_katto_ja_ei_nollaa():
    f = _funktio()
    assert f(7) == 300 and f(20) == 300 and f(0) == 1


def test_silmukka_kayttaa_funktiota_eika_vanhaa_kaavaa():
    assert "self.vali = virhe_vali(self._virheita)" in LAHDE
    assert "OLETUS_VALI * (2 ** min(self._virheita, 6))" not in LAHDE.split("def virhe_vali")[0] + LAHDE.split("def virhe_vali")[1].split("def _laitekentta")[1]
