"""1.47.0: hiljainen aika (korjausehdotus #179)."""
import importlib.util
import pathlib
from datetime import datetime

POLKU = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra" / "oppiva.py"
spec = importlib.util.spec_from_file_location("oppiva_hiljainen", POLKU)
O = importlib.util.module_from_spec(spec)
spec.loader.exec_module(O)


def _klo(h, m=0):
    return datetime(2026, 12, 16, h, m).astimezone().timestamp()


def test_hiljainen_yli_keskiyon():
    o = O.Oppiva({"hiljainen_alku": 22 * 60, "hiljainen_loppu": 7 * 60})
    assert o.hiljaista(_klo(23)) and o.hiljaista(_klo(3)) and not o.hiljaista(_klo(12)) and not o.hiljaista(_klo(7, 30))


def test_ei_kaynnisty_yolla_ja_kaynti_loppuu():
    o = O.Oppiva({"hiljainen_alku": 22 * 60, "hiljainen_loppu": 7 * 60})
    t = _klo(1)
    for m in range(0, 30, 5):
        o.havainto(t - 3600 * 3 + m * 60, 40.0)
    assert o.havainto(t, 70.0) is None and o.syy == "hiljainen_aika"      # suihku yöllä: ei käynnistystä
    p = O.Oppiva({"hiljainen_alku": 22 * 60, "hiljainen_loppu": 7 * 60})
    t2 = _klo(21, 50)
    for m in range(0, 30, 5):
        p.havainto(t2 - 3600 + m * 60, 40.0)
    assert p.havainto(t2, 70.0) == "paalle"
    assert p.havainto(_klo(22, 1), 70.0) == "pois" and p.tapahtumat[-1]["lopetus"] == "hiljainen_aika"


def test_ilman_asetusta_ennallaan():
    o = O.Oppiva({})
    assert not o.hiljaista(_klo(3))
