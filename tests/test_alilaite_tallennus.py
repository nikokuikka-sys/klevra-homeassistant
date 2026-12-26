"""🏷️ Monikanavaisen Shellyn kanavan nimi ja huone (Niko 26.12.2026, HA 2026.12.3: «Device … is a child device; use async_update_child_device»).

Rekisterin sijainen hylkää väärän metodin samoin kuin HA 2026.12.3:n helpers/device_registry.py (luettu lähteestä 26.12.2026):
alilaite ei kelpaa async_update_device-metodille eikä tavallinen laite async_update_child_device-metodille."""
import asyncio
import pathlib
import re
from types import SimpleNamespace as N

import pytest

import test_laite_huone_heti as pohja
from test_silta import hallinta

LR = hallinta.laiterekisteri
SALLITUT_ALILAITTEELLA = {"area_id", "disabled_by", "labels", "name_by_user", "name", "new_identifiers"}


class Rekisteri:
    def __init__(self, laite):
        self.laite, self.kutsut = laite, []

    def async_get(self, i):
        return self.laite if i == self.laite.id else None

    def _tee(self, metodi, muutos):
        self.kutsut.append(metodi)
        self.laite = N(**{**vars(self.laite), **muutos})
        return self.laite

    def async_update_device(self, i, **muutos):
        if getattr(self.laite, "parent_device_id", None):
            raise RuntimeError(f"Device {i} is a child device; use async_update_child_device")
        return self._tee("laite", muutos)

    def async_update_child_device(self, i, **muutos):
        if not getattr(self.laite, "parent_device_id", None):
            raise RuntimeError(f"Device {i} is a main device; use async_update_device")
        assert set(muutos) <= SALLITUT_ALILAITTEELLA
        return self._tee("alilaite", muutos)


def _laite(emo=None):
    return N(id="l1", area_id="vanha", name_by_user=None, name="Output 0", disabled_by=None, **({"parent_device_id": emo} if emo else {}))


def _aja(monkeypatch, laite, tiedot):
    dr = Rekisteri(laite)
    pohja._ymp(monkeypatch, [])
    import homeassistant.helpers as apu
    apu.device_registry.async_get = lambda _h: dr
    h = pohja._h()
    h._laite_tunnisteesta = lambda _t: dr.laite
    return asyncio.run(h._nimea_laite({"laite_id": "l1", **tiedot})), dr


def test_kanavan_nimi_ja_huone_tallentuvat(monkeypatch):
    r, dr = _aja(monkeypatch, _laite("emo"), {"nimi": "Kattovalaisin", "huone": "MH 2"})
    assert dr.kutsut == ["alilaite"] and r["nimi"] == "Kattovalaisin" and r["huone"] == "MH 2"


def test_tavallinen_laite_ennallaan(monkeypatch):
    r, dr = _aja(monkeypatch, _laite(), {"nimi": "Sauna"})
    assert dr.kutsut == ["laite"] and r["nimi"] == "Sauna"


def test_vanha_home_assistant_ilman_uutta_metodia():
    kutsut = []
    LR.paivita_laite(N(async_update_device=lambda i, **m: kutsut.append((i, m))), _laite("emo"), name_by_user="A")
    assert kutsut == [("l1", {"name_by_user": "A"})]


def test_sijainen_hylkaa_vanhan_tavan():
    """Sabotaasi: ilman korjausta sama virhe kuin Nikon puhelimessa."""
    with pytest.raises(RuntimeError, match="is a child device; use async_update_child_device"):
        Rekisteri(_laite("emo")).async_update_device("l1", name_by_user="A")


def test_kanavaa_ei_poisteta_yksin(monkeypatch):
    pohja._ymp(monkeypatch, [])
    import sys
    import types
    lataaja = types.ModuleType("homeassistant.loader")
    lataaja.async_get_integration = None
    monkeypatch.setitem(sys.modules, "homeassistant.loader", lataaja)
    h = pohja._h()
    h._laite_tunnisteesta = lambda _t: _laite("emo")
    with pytest.raises(hallinta.Hylatty, match="laitetta_ei_voi_poistaa"):
        asyncio.run(h._poista_laite({"laite_id": "l1"}))


def _suorat(teksti):
    """Kohdat, joissa laitetta päivitetään ohi apurin (paitsi poisto, joka on estetty alilaitteelta)."""
    return [r for r in re.findall(r"async_update_device\([^\n]*", teksti) if "remove_config_entry_id" not in r]


def test_kaikki_tallennukset_apurin_kautta():
    juuri = pathlib.Path(hallinta.__file__).parent
    for f in juuri.glob("*.py"):
        if f.name != "laiterekisteri.py":
            assert _suorat(f.read_text(encoding="utf-8")) == [], f.name
    assert _suorat("dr.async_update_device(laite.id, area_id=x)")   # sabotaasi
