"""⏱ Integraation «ei käynnissä alkaen» (Home 1 18.12.2026, LK Systems jatkuva 401): sovellus kertoo 15 min jälkeen."""
import importlib.util
import pathlib
import sys
import types
from datetime import datetime, timedelta, timezone

POLKU = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra"
paketti = sys.modules.setdefault("klevra", types.ModuleType("klevra"))
paketti.__path__ = [str(POLKU)]
for nimi in ("const", "hallinta"):
    if f"klevra.{nimi}" not in sys.modules:
        spec = importlib.util.spec_from_file_location(f"klevra.{nimi}", POLKU / f"{nimi}.py")
        m = importlib.util.module_from_spec(spec); sys.modules[f"klevra.{nimi}"] = m; spec.loader.exec_module(m)
Hm = sys.modules["klevra.hallinta"]


def test_alkaen_pysyy_samana_ja_nollautuu():
    h = Hm.Hallinta.__new__(Hm.Hallinta); h._ei_kaynnissa = {}
    t0 = datetime(2026, 12, 18, 5, 22, tzinfo=timezone.utc)
    a = h._ei_kaynnissa_alkaen("e1", "setup_retry", t0)
    assert a == "2026-12-18T05:22:00+00:00"
    assert h._ei_kaynnissa_alkaen("e1", "setup_retry", t0 + timedelta(minutes=20)) == a      # sama tila → sama alku
    assert h._ei_kaynnissa_alkaen("e1", "loaded", t0 + timedelta(minutes=21)) is None        # käynnistyi → nollaus
    assert h._ei_kaynnissa_alkaen("e1", "setup_retry", t0 + timedelta(minutes=30)) == "2026-12-18T05:52:00+00:00"
    assert h._ei_kaynnissa_alkaen("e1", "setup_error", t0 + timedelta(minutes=31)) == "2026-12-18T05:53:00+00:00"  # tila vaihtui
    assert h._ei_kaynnissa_alkaen("e2", "not_loaded", t0) is None


def test_tila_lahettaa_kentan():
    src = (POLKU / "hallinta.py").read_text()
    assert 'rivi["ei_kaynnissa_alkaen"] = alkaen' in src and "self._ei_kaynnissa = {}" in src
