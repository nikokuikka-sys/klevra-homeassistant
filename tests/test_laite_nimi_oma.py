"""🏷️ 1.88.2: havainnoissa laite_nimi_oma (name_by_user asetettu). Shelly Cloudin nimi ei yliaja HA:ssa annettua nimeä."""
import pathlib
import types

from test_silta import _lataa

lt = _lataa("laitetunnus")
const = _lataa("const")
INIT = (pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra" / "__init__.py").read_text()


def test_nimi_oma():
    assert lt.nimi_oma(types.SimpleNamespace(name_by_user="Olohuoneen valo")) is True
    assert lt.nimi_oma(types.SimpleNamespace(name_by_user=None)) is False
    assert lt.nimi_oma(types.SimpleNamespace(name_by_user="  ")) is False
    assert lt.nimi_oma(types.SimpleNamespace()) is False
    assert lt.nimi_oma(None) is None


def test_kentta_havainnoissa_ja_kolme_arvoa():
    assert '"laite_nimi_oma": laite_nimi_oma,' in INIT
    assert "laite_tunnus, integraatio, laite_nimi_oma = self._laitetunnus(eid)" in INIT
    i = INIT.index("def _laitetunnus(self, eid):")
    runko = INIT[i:INIT.index("def _kerros_ja_tunnisteet")]
    assert "return None, None\n" not in runko and "nimi_oma(laite)" in runko


def test_versio():
    assert tuple(map(int, const.LISAOSA_VERSIO.split("."))) >= (1, 88, 2) and const.HALLINTA_VERSIO == 67
