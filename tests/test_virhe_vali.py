"""⏱ Tauko peräkkäisten yhteysvirheiden välillä: yrityshetket sisältävät kaikki aiemman kaavan hetket ja lisäksi aikaisia."""
import ast
from pathlib import Path

LAHDE = (Path(__file__).resolve().parents[1] / "custom_components" / "klevra" / "__init__.py").read_text(encoding="utf-8")


def _funktio():
    puu = ast.parse(LAHDE)
    osat = [n for n in puu.body if (isinstance(n, ast.FunctionDef) and n.name == "virhe_vali")
            or (isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") == "VIRHE_PORTAAT")]
    nimet = {"VIRHE_KATTO_S": 300}
    exec(compile(ast.Module(body=osat, type_ignores=[]), "virhe_vali", "exec"), nimet)
    return nimet["virhe_vali"]


def _hetket(vali, loppu=1200):
    t, n, ulos = 0, 0, [0]
    while t < loppu:
        n += 1
        t += vali(n)
        ulos.append(t)
    return ulos


def _aiempi(n):
    return 1 if n == 1 else min(300, 5 * 2 ** min(n - 1, 6))


def test_portaat():
    f = _funktio()
    assert [f(n) for n in range(1, 9)] == [1, 2, 5, 3, 20, 40, 80, 160]
    assert f(9) == 300 and f(30) == 300 and f(0) == 1


def test_mikaan_katko_ei_toivu_aiempaa_hitaammin():
    uudet, vanhat = _hetket(_funktio()), _hetket(_aiempi)
    for katko in range(1, 600):
        assert next(t for t in uudet if t >= katko) <= next(t for t in vanhat if t >= katko), katko
    assert [next(t for t in uudet if t >= k) for k in (2, 5)] == [3, 8]


def test_silmukka_kayttaa_funktiota():
    assert "self.vali = virhe_vali(self._virheita)" in LAHDE
