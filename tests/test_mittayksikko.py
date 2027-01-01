"""Tehon, energian ja virran yksikkö (mittayksikko.py). Ilman Home Assistantia."""
import importlib.util
import pathlib

import pytest

spec = importlib.util.spec_from_file_location("mittayksikko", pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra" / "mittayksikko.py")
Y = importlib.util.module_from_spec(spec)
spec.loader.exec_module(Y)


@pytest.mark.parametrize("yks,k", [("W", 1), ("w", 1), (" W", 1), ("kW", 1000), ("KW", 1000), ("kw", 1000), ("Kw", 1000), ("k W", 1000), ("kW\u00a0", 1000), ("MW", 1e6), ("Mw", 1e6), ("mW", 0.001),
                                   ("mw", None), ("", None), (None, None), ("hv", None), ("kWh", None), ("VA", None), ("A", None)])
def test_teho(yks, k):
    assert Y.teho_kerroin(yks) == k


@pytest.mark.parametrize("yks,k", [("kWh", 1), ("KWH", 1), ("kwh", 1), ("Wh", 0.001), ("WH", 0.001), ("MWh", 1000), ("MWH", 1000), ("mWh", 1e-6), ("mwh", None), ("W", None), (None, None)])
def test_energia(yks, k):
    assert Y.energia_kerroin(yks) == (None if k is None else pytest.approx(k))


@pytest.mark.parametrize("yks,k", [("A", 1), ("a", 1), ("mA", 0.001), (" mA ", 0.001), ("MA", None), ("", None), (None, None), ("W", None)])
def test_virta(yks, k):
    assert Y.virta_kerroin(yks) == k
