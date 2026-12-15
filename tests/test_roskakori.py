"""Poistettujen automaatioiden roskakori (1.26.0). Ilman Home Assistantia."""
import importlib.util
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

_p = Path(__file__).parent.parent / "custom_components/klevra/roskakori.py"
_spec = importlib.util.spec_from_file_location("roskakori", _p)
R = importlib.util.module_from_spec(_spec)
sys.modules["roskakori"] = R
_spec.loader.exec_module(R)

T = datetime(2026, 12, 15, 8, 0, tzinfo=timezone.utc)
RIVI = {"id": "klevra_lvliike", "alias": "Liike · Liiketunnistin", "trigger": [{"platform": "state"}], "action": []}


def test_lisays_ja_listaus_ilman_yamlia():
    r = R.lisaa([], "lvliike", RIVI, T)
    l = R.listaus(r, T)
    assert l == [{"tunnus": "lvliike", "nimi": "Liike · Liiketunnistin", "poistettu": "2026-12-15T08:00:00Z"}]
    assert "rivi" not in l[0] and "trigger" not in str(l)


def test_sama_tunnus_korvaa_ja_uusin_ensin():
    r = R.lisaa([], "a", RIVI, T)
    r = R.lisaa(r, "b", {"alias": "B"}, T + timedelta(minutes=1))
    r = R.lisaa(r, "a", {"alias": "A2"}, T + timedelta(minutes=2))
    l = R.listaus(r, T + timedelta(minutes=3))
    assert [x["tunnus"] for x in l] == ["a", "b"] and l[0]["nimi"] == "A2"


def test_yli_30_vrk_siivotaan_ja_katto_50():
    r = R.lisaa([], "vanha", RIVI, T - timedelta(days=31))
    r = R.lisaa(r, "uusi", RIVI, T)
    assert [x["tunnus"] for x in R.listaus(r, T)] == ["uusi"]
    for i in range(60):
        r = R.lisaa(r, f"t{i}", RIVI, T + timedelta(seconds=i))
    assert len(r) == R.MAX and r[0]["tunnus"] == "t59"


def test_ota_palauttaa_rivin_ja_poistaa_listalta():
    r = R.lisaa([], "lvliike", RIVI, T)
    rivi, jaljelle = R.ota(r, "lvliike", T)
    assert rivi == RIVI and jaljelle == []
    rivi2, _ = R.ota(jaljelle, "lvliike", T)
    assert rivi2 is None


def test_rikkinaiset_rivit_ohitetaan():
    assert R.siivoa([None, {"tunnus": "x"}, {"tunnus": "y", "rivi": {}, "poistettu": "ei-aika"}], T) == []


def test_hallinta_poistaa_roskakoriin_ja_toiminnot_luettelossa():
    lahde = (Path(__file__).parent.parent / "custom_components/klevra/hallinta.py").read_text()
    const = (Path(__file__).parent.parent / "custom_components/klevra/const.py").read_text()
    poisto = lahde[lahde.index("async def _automaatio_poista"):lahde.index("# ── 🗑 Roskakori")]
    assert poisto.index("await self._roskakoriin(") < poisto.index("self._kirjoita_automaatiot, jaljelle")
    assert '"roskakoriin": True' in poisto
    for t in ("poistetut", "automaatio_palauta", "poistettu_poista"):
        assert f'"{t}"' in const and f"async def _{t}(" in lahde
    palauta = lahde[lahde.index("async def _automaatio_palauta"):lahde.index("async def _poistettu_poista")]
    assert 'Hylatty("ei_roskakorissa")' in palauta and 'Hylatty("automaatio_on_jo")' in palauta and 'Hylatty("liikaa_automaatioita")' in palauta
