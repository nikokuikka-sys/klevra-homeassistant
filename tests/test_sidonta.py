"""Kytkimen kanavan sidonta (1.18.0). Ilman Home Assistantia ja zigpyä."""
import enum
import importlib.util
import pathlib

import pytest

POLKU = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra" / "sidonta.py"
spec = importlib.util.spec_from_file_location("sidonta", POLKU)
S = importlib.util.module_from_spec(spec)
spec.loader.exec_module(S)

# Neljän kanavan seinäkytkin: kanavat 1–4 lähettävät On/Off ja himmennyksen (out), ep 1:llä myös virta (in).
KYTKIN = {
    1: {"in": [0x0000, 0x0001], "out": [0x0006, 0x0008, 0x0019]},
    2: {"in": [], "out": [0x0006, 0x0008]},
    3: {"in": [], "out": [0x0006, 0x0008]},
    4: {"in": [], "out": [0x0006]},
}
HIMMENNIN = {1: {"in": [0x0000, 0x0004, 0x0005, 0x0006, 0x0008, 0x0300], "out": [0x0019]}, 242: {"in": [], "out": [0x0021]}}
ANTURI = {1: {"in": [0x0000, 0x0001, 0x0406], "out": [0x0019]}}


def test_kanavat():
    assert S.kanavat(KYTKIN) == [1, 2, 3, 4]
    assert S.kanavat(HIMMENNIN) == []


def test_valittu_kanava_sidotaan_ja_muut_jaavat_vapaiksi():
    assert S.parit(KYTKIN, HIMMENNIN, 1) == [(1, 0x0006, 1), (1, 0x0008, 1)]
    assert S.parit(KYTKIN, HIMMENNIN, "2") == [(2, 0x0006, 1), (2, 0x0008, 1)]
    assert S.parit(KYTKIN, HIMMENNIN, 4) == [(4, 0x0006, 1)]  # ei himmennystä tällä kanavalla


@pytest.mark.parametrize("kanava", [0, 5, "x", None])
def test_kelvoton_kanava(kanava):
    with pytest.raises(S.SidontaVirhe, match="kanava_ei_kelpaa"):
        S.parit(KYTKIN, HIMMENNIN, kanava)


def test_kohde_ilman_onoff_hylataan():
    with pytest.raises(S.SidontaVirhe, match="kohde_ei_ohjattava"):
        S.parit(KYTKIN, ANTURI, 1)


class Tila(enum.IntEnum):
    SUCCESS = 0
    NOT_SUPPORTED = 0x84
    NO_ENTRY = 0x88


def test_vastaus():
    assert S.onnistui([Tila.SUCCESS])
    assert not S.onnistui([Tila.NOT_SUPPORTED])
    assert not S.onnistui(TimeoutError())
    assert not S.onnistui(None)
    assert not S.onnistui([Tila.NO_ENTRY])
    assert S.onnistui([Tila.NO_ENTRY], purku=True)
