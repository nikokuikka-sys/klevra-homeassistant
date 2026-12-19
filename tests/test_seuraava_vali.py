"""🔴 1.110.0: seuraava_s 0 = kysy heti (palvelimen hallittu sulkeutuminen), ei oletusväli. Funktio luetaan lähteestä
(__init__ vaatii HA:n), ja sen käyttö silmukassa tarkistetaan."""
import ast
from pathlib import Path

LAHDE = (Path(__file__).resolve().parents[1] / "custom_components" / "klevra" / "__init__.py").read_text(encoding="utf-8")


def _funktio():
    puu = ast.parse(LAHDE)
    f = next(n for n in puu.body if isinstance(n, ast.FunctionDef) and n.name == "seuraava_vali")
    nimet = {"OLETUS_VALI": 5}
    exec(compile(ast.Module(body=[f], type_ignores=[]), "seuraava_vali", "exec"), nimet)
    return nimet["seuraava_vali"]


def test_nolla_on_heti():
    assert _funktio()(0) == 0


def test_puuttuva_ja_kelvoton_oletus():
    f = _funktio()
    assert f(None) == 5 and f("x") == 5


def test_rajat():
    f = _funktio()
    assert f(-5) == 0 and f(10_000) == 300 and f(7) == 7


def test_silmukka_kayttaa_funktiota():
    assert 'seuraava_vali(data.get("seuraava_s"))' in LAHDE
    assert 'data.get("seuraava_s") or' not in LAHDE
