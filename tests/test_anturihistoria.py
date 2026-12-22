"""📈 Anturin historia HA:n tilastoista (HALLINTA 72, klevra-home tekniset tiedot erä 2)."""
import importlib.util
import pathlib
from datetime import datetime, timezone

JUURI = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra"
spec = importlib.util.spec_from_file_location("anturihistoria", JUURI / "anturihistoria.py")
A = importlib.util.module_from_spec(spec)
spec.loader.exec_module(A)
T0 = 1_797_976_800.0


def test_jakso_tuntematon_on_24h():
    assert A.jakso("7pv") == "7pv" and A.jakso("vuosi") == "24h" and A.jakso(None) == "24h"
    assert A.JAKSOT["24h"][1] == "5minute" and A.JAKSOT["365pv"][1] == "month"


def test_mittaus_ka_min_max_ja_tyhja_pois():
    rivit = [{"start": T0 + 3600, "mean": 21.04, "min": 20.5, "max": 22},
             {"start": T0, "mean": -61.5, "min": None, "max": -58},
             {"start": T0 + 7200, "mean": None}]
    p = A.koosta_tilastot(rivit, False)
    assert p == [{"t": T0, "ka": -61.5, "max": -58.0}, {"t": T0 + 3600, "ka": 21.04, "min": 20.5, "max": 22.0}]


def test_kertyva_muutos_ja_nollaus_ei_ole_nolla():
    rivit = [{"start": datetime.fromtimestamp(T0, timezone.utc), "change": 0.135},
             {"start": T0 + 86400, "change": -1203.0}, {"start": T0 + 2 * 86400, "change": None}]
    p = A.koosta_tilastot(rivit, True)
    assert p == [{"t": T0, "muutos": 0.135}, {"t": T0 + 86400, "muutos": None}]


def test_tilat_vain_numeeriset():
    t = [{"state": "unavailable", "last_changed": T0}, {"state": "-62", "last_changed": T0 + 60},
         {"state": "nan", "last_changed": T0 + 90}, {"state": "1.4.2", "last_changed": T0 + 120}, {"state": "3.3", "last_changed": None}]
    assert A.koosta_tilat(t) == [{"t": T0 + 60, "arvo": -62.0}]


def test_harvenna_pitaa_paat_ja_rajan():
    p = [{"t": i} for i in range(1200)]
    h = A.harvenna(p, 500)
    assert len(h) == 500 and h[0] == p[0] and h[-1] == p[-1]
    assert A.harvenna(p[:10], 500) == p[:10]


def test_toiminto_rekisteroity_ja_rinnakkain():
    const = (JUURI / "const.py").read_text()
    import re
    assert '"anturi_historia",' in const and int(re.search(r"^HALLINTA_VERSIO = (\d+)", const, re.M).group(1)) >= 72
    assert '"anturi_historia"' in (JUURI / "rinnakkain.py").read_text()
    h = (JUURI / "hallinta.py").read_text()
    assert "async def _anturi_historia(self, tiedot):" in h and 'raise Hylatty("laite_ei_jaettu")' in h.split("async def _anturi_historia")[1][:900]


def test_havainnot_lisatiedot():
    i = (JUURI / "__init__.py").read_text()
    assert "**self._lisatiedot(eid)," in i and 'ulos = {"piilotettu": True} if getattr(merkinta, "hidden_by", None) else {}' in i
    assert 'ulos["laite_versio"] = _laitekentta(laite, "sw_version", 40)' in i
