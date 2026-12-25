"""1.106.1: Nikon HA 2026.12:n lokivaroitukset (device_registry.devices mappina, DeviceEntry.config_entries,
location_name, estävät tuonnit) ja Matter-tilat matter_jo_liitetty / matter_ei_loydy."""
import asyncio
import pathlib
import sys
import types

import pytest

from test_silta import _lataa, hallinta

LR = _lataa("laiterekisteri")


def _laite(i, entryt, alikohteet=True):
    d = types.SimpleNamespace(id=i, area_id=None)
    if alikohteet:
        d.config_entries_subentries = {e: {None} for e in entryt}
    d.config_entries = set(entryt)
    return d


def test_entryt_luetaan_alikohteista_ja_vanhasta_kentasta():
    assert LR.laitteen_entryt(_laite("a", ["x", "y"])) == {"x", "y"}
    assert LR.laitteen_entryt(_laite("a", ["x"], alikohteet=False)) == {"x"}
    # 🔴 uusi kenttä voittaa: vanhaa `config_entries`-kenttää ei lueta, kun alikohteet on olemassa
    d = _laite("a", ["uusi"])
    d.config_entries = {"vanha"}
    assert LR.laitteen_entryt(d) == {"uusi"}


class _Mappi(dict):
    """Vanhentuva `devices`-mappi: käyttö kirjataan, koska HA varoittaa siitä."""
    kaytetty = False

    def values(self):
        _Mappi.kaytetty = True
        return super().values()


def test_laitteet_haetaan_config_entryjen_kautta_ilman_devices_mappia(monkeypatch):
    laitteet = {"1": _laite("1", ["e1"]), "2": _laite("2", ["e1", "e2"]), "3": _laite("3", ["e3"])}
    dr = types.SimpleNamespace(devices=_Mappi(laitteet))
    hass = types.SimpleNamespace(config_entries=types.SimpleNamespace(
        async_entries=lambda *a: [types.SimpleNamespace(entry_id=e) for e in ("e1", "e2", "e3")]))
    modulit = types.ModuleType("homeassistant.helpers.device_registry")
    modulit.async_entries_for_config_entry = lambda rek, eid: [d for d in laitteet.values() if eid in d.config_entries]
    monkeypatch.setitem(sys.modules, "homeassistant.helpers.device_registry", modulit)
    _Mappi.kaytetty = False
    assert sorted(d.id for d in LR.kaikki_laitteet(hass, dr)) == ["1", "2", "3"]      # kaksoiskappaleet pois
    assert not _Mappi.kaytetty                                                        # 🔴 mappia ei käydä läpi
    assert sorted(d.id for d in LR.laitteet_entrylle(dr, "e1")) == ["1", "2"]


def test_varapolku_kun_helperia_ei_ole(monkeypatch):
    dr = types.SimpleNamespace(devices={"1": _laite("1", ["e1"]), "2": _laite("2", ["e2"])})
    modulit = types.ModuleType("homeassistant.helpers.device_registry")           # ei async_entries_for_config_entry
    monkeypatch.setitem(sys.modules, "homeassistant.helpers.device_registry", modulit)
    assert [d.id for d in LR.laitteet_entrylle(dr, "e2")] == ["2"]
    assert sorted(d.id for d in LR.kaikki_laitteet(types.SimpleNamespace(), dr)) == ["1", "2"]


def test_radiotyypit_ladataan_tuonti_executorissa():
    kutsut = []

    async def executor(f, *a):
        kutsut.append(f.__name__)
        return "tyypit"
    h = hallinta.Hallinta(types.SimpleNamespace(async_add_import_executor_job=executor))
    assert asyncio.run(h._radiotyypit_async()) == "tyypit" and kutsut == ["_radiotyypit"]   # 🔴 ei suoraan silmukassa


def test_usb_portit_tuonti_executorissa(monkeypatch):
    Z = _lataa("zwave")
    kutsut = []

    async def executor(f, *a):
        kutsut.append(a)
    modulit = types.ModuleType("homeassistant.components.zwave_js.config_flow")

    async def portit(_h):
        return {"/dev/ttyUSB0": "x"}
    modulit.async_get_usb_ports = portit
    monkeypatch.setitem(sys.modules, "homeassistant.components.zwave_js.config_flow", modulit)
    assert asyncio.run(Z._usb_portit(types.SimpleNamespace(async_add_import_executor_job=executor))) == {"/dev/ttyUSB0": "x"}
    assert kutsut == [("homeassistant.components.zwave_js.config_flow",)]


def _matter(virhe, monkeypatch):
    class Asiakas:
        async def commission_with_code(self, koodi, network_only):
            raise RuntimeError(virhe)
    m = types.ModuleType("homeassistant.components.matter.helpers")
    m.get_matter = lambda _h: types.SimpleNamespace(matter_client=Asiakas())
    monkeypatch.setitem(sys.modules, "homeassistant.components.matter.helpers", m)
    hass = types.SimpleNamespace(config_entries=types.SimpleNamespace(async_entries=lambda d: [1]))
    return hallinta.Hallinta(hass)


def test_matter_jo_liitetty_ja_ei_loydy(monkeypatch):
    with pytest.raises(hallinta.Hylatty, match="matter_jo_liitetty"):
        asyncio.run(_matter("This device is already commissioned into this fabric", monkeypatch)._matter_koodi({"koodi": "34970112332"}))
    with pytest.raises(hallinta.Hylatty, match="matter_ei_loydy") as e:
        asyncio.run(_matter("No commissionable device was discovered", monkeypatch)._matter_koodi({"koodi": "34970112332"}))
    assert "pariutustilaan" in e.value.tiedot["ohje"] and "34970112332" not in str(e.value.tiedot)   # koodia ei kirjata
    with pytest.raises(RuntimeError):                                                              # muu virhe ennallaan
        asyncio.run(_matter("jokin muu", monkeypatch)._matter_koodi({"koodi": "34970112332"}))


def test_seuraajan_tila_state_eika_location_name():
    koodi = (pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra" / "device_tracker.py").read_text()
    assert "def state(self)" in koodi and "def location_name" not in koodi
    # 🔴 vanha alias device_tracker.config_entry.TrackerEntity poistuu HA 2027.6; tuonti vain paketin juuresta
    assert "device_tracker.config_entry" not in koodi
    assert "from homeassistant.components.device_tracker import SourceType, TrackerEntity" in koodi


def test_ei_vanhentuvia_laiterekisterikutsuja_koodissa():
    """🔴 Vartija: `dr.devices` ja `.config_entries` laitteelta vain laiterekisteri.py:ssä (varapolku)."""
    juuri = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra"
    for nimi in ("hallinta.py", "radioosoite.py"):
        koodi = (juuri / nimi).read_text()
        assert "dr.devices" not in koodi, nimi
        assert "d.config_entries" not in koodi and "laite.config_entries" not in koodi, nimi


def test_alilaitteen_yksittainen_entry_kentta_voittaa_vanhentuvan():
    """1.106.2: config_entry_id luetaan ensin; vanhentuvaan config_entries_subentries-kenttään ei kosketa."""
    class Vartioitu:
        config_entry_id = "uusi"

        @property
        def config_entries_subentries(self):
            raise AssertionError("vanhentuvaa kenttää ei saa lukea")
    assert LR.laitteen_entryt(Vartioitu()) == {"uusi"}


def test_laitekentta_ei_kaadu_alilaitteella():
    """1.106.2: ChildDeviceEntry ei sisällä manufacturer/model/sw_version-kenttiä (HA 2027.9)."""
    import importlib
    # luetaan funktio lähdetekstistä, koska paketin tuonti vaatii HA:n
    lahde = (pathlib.Path(__file__).parent.parent / "custom_components/klevra/__init__.py").read_text()
    alku = lahde.index("def _laitekentta")
    loppu = lahde.index("\nclass ", alku)
    ns = {"laitekentta": _laitetunnus().laitekentta}
    exec(lahde[alku:loppu], ns)
    f = ns["_laitekentta"]
    assert f(types.SimpleNamespace(), "manufacturer", 60) is None
    assert f(None, "model", 60) is None
    assert f(types.SimpleNamespace(model="X" * 99), "model", 60) == "X" * 60

    class Kaatuva:
        @property
        def model(self):
            raise RuntimeError("poistettu")
    assert f(Kaatuva(), "model", 60) is None


def _laitetunnus():
    import importlib.util

    m = importlib.util.spec_from_file_location("laitetunnus", pathlib.Path(__file__).parent.parent / "custom_components/klevra/laitetunnus.py")
    moduuli = importlib.util.module_from_spec(m)
    m.loader.exec_module(moduuli)
    return moduuli


def test_alilaitteelta_ei_lueta_kenttia_joita_silla_ei_ole():
    """🔴 Koti B 25.12.2026: jokainen tällainen luku pysäytti Home Assistantin hetkeksi, ja niitä oli tuhansia koko kodin kuvassa."""
    LT = _laitetunnus()

    class Alilaite:
        id, parent_device_id, area_id, name, identifiers = "k0", "emo", None, "Kanava 1", {("shelly", "AABB-switch:0")}

        def __getattr__(self, nimi):
            raise AssertionError("alilaitteelta luettiin " + nimi)

    a = Alilaite()
    assert all(LT.laitekentta(a, k) is None for k in LT.EI_ALILAITTEELLA) and LT.laitekentta(a, "name") == "Kanava 1"
    assert LT.emo_id(a) == "emo" and LT.laitteen_alue_id(a, {"emo": types.SimpleNamespace(id="emo", area_id="eteinen")}.get) == "eteinen"
    paa = types.SimpleNamespace(id="x", via_device_id="silta", manufacturer="Shelly")
    assert LT.emo_id(paa) == "silta" and LT.laitekentta(paa, "manufacturer") == "Shelly" and LT.emo_id(None) is None and LT.laitekentta(None, "model") is None


def test_laiterekisterin_kentat_luetaan_vain_laitekentan_kautta():
    """Laitteen muuttuja on tässä koodissa laite, d, emo tai laitteet[0]. Suora luku toisi pysähdykset takaisin."""
    import re

    suora = re.compile(r"(?<![\w.])(?:laite|d|emo|laitteet\[0\])\.(?:%s)\b|getattr\((?:laite|d|emo), \"(?:%s)\"" % (("|".join(sorted(_laitetunnus().EI_ALILAITTEELLA)),) * 2))
    osumat = [f"{p.name}: {r.strip()[:90]}" for p in sorted((pathlib.Path(__file__).parent.parent / "custom_components/klevra").glob("*.py"))
              for r in p.read_text(encoding="utf-8").splitlines() if suora.search(r)]
    assert [o for o in osumat if not o.startswith(("suojatut.py", "binary_sensor.py"))] == []      # suojatut tarkistaa alilaitteen itse; binary_sensor: Klevran oma laite
