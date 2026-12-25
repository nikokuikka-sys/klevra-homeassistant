"""1.37.1: Klevran arvioitu teho/energia jaetaan, kun lähdelaite on jaettu (Niko 15.12.2026 «syötetty kulutus ei näy»).

`__init__.py` tarvitsee Home Assistantin, joten `_jaettu` luetaan lähteestä ast:lla ja ajetaan valekohteella."""
import ast
import pathlib
import types

LAHDE = (pathlib.Path(__file__).parent.parent / "custom_components" / "klevra" / "__init__.py").read_text()


def _jaettu():
    puu = ast.parse(LAHDE)
    for luokka in (n for n in puu.body if isinstance(n, ast.ClassDef) and n.name == "Klevrasilta"):
        for f in luokka.body:
            if isinstance(f, ast.FunctionDef) and f.name == "_jaettu":
                ns = {"vain_ha": lambda *_a: False}
                exec(compile(ast.Module(body=[f], type_ignores=[]), "jaettu", "exec"), ns)
                return ns["_jaettu"]
    raise AssertionError("_jaettu puuttuu")


class Tila:
    def __init__(self, **a):
        self.attributes = a


def _silta(suodatin, tilat):
    return types.SimpleNamespace(suodatin=suodatin, hass=types.SimpleNamespace(states=types.SimpleNamespace(get=tilat.get)))


def test_arvioanturi_jaetaan_kun_lahde_jaettu():
    f = _jaettu()
    tilat = {
        "sensor.tyotaso_arvioitu_teho": Tila(arvio=True, lahde="light.tyotaso"),
        "sensor.muu_arvioitu_teho": Tila(arvio=True, lahde="light.muu"),
        "sensor.vieras": Tila(lahde="light.tyotaso"),
    }
    s = _silta({"light.tyotaso"}, tilat)
    assert f(s, "sensor.tyotaso_arvioitu_teho") is True
    assert f(s, "sensor.muu_arvioitu_teho") is False      # lähde ei jaettu
    assert f(s, "sensor.vieras") is False                  # ei Klevran arvio
    assert f(s, "sensor.puuttuu") is False


def test_ilman_suodatinta_kaikki_jaettu_ja_ryhmat_aina():
    f = _jaettu()
    assert f(_silta(None, {}), "sensor.mika_tahansa") is True
    assert f(_silta({"x"}, {"light.ryhma": Tila(klevra_ryhma=True)}), "light.ryhma") is True
