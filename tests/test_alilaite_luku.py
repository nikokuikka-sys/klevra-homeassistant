"""🔴 Alilaitteen luku ei saa pysäyttää Home Assistantia (Home 1 25.12.2026).

HA 2026.12: monikanavaisen laitteen kanavat ovat alilaitteita (ChildDeviceEntry). Niiltä puuttuvan kentän luku (`via_device_id`, `model`,
`connections` …) ja jokainen `async_get_device`-kutsu käyvät läpi kutsupinon ja kaikki ladatut moduulit (mitattu n. 0,45 ms/luku HA 2026.12.3:n
lähdekoodilla). Keräys teki niitä 15 jokaista kanavaentiteettiä kohden silmukassa: 70 Shellyllä noin 3 s. Tässä tynkä laskee samat luvut."""
import ast
import pathlib
import re
import sys
import time
import types
from types import SimpleNamespace as N

import pytest

from test_silta import _lataa

POLKU = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra"
lt, lr, kn = _lataa("laitetunnus"), _lataa("laiterekisteri"), _lataa("kanavanimi")
# HA 2026.12.3 device_registry._CHILD_DEVICE_COMPAT_ATTRS (HA:n luettelo, ei Klevran: vartija huomaa, jos oma luettelo jää vajaaksi)
HA_PUUTTUVAT = ("configuration_url", "connections", "entry_type", "hw_version", "manufacturer", "model", "model_id", "serial_number",
                "sw_version", "via_device_id")
LUKU_S = 0.00045


class Laskuri:
    n = 0


class Alilaite:
    """ChildDeviceEntry: puuttuva kenttä palauttaa oletuksen, mutta käy ensin pinon läpi."""

    def __init__(self, **k):
        self.__dict__.update({"name_by_user": None, "area_id": None, "labels": set(), "disabled_by": None, "config_entry_id": "e", **k})

    def __getattr__(self, nimi):
        if nimi not in HA_PUUTTUVAT:
            raise AttributeError(nimi)
        Laskuri.n += 1
        time.sleep(LUKU_S)
        return set() if nimi == "connections" else None


def _paalaite(i, **k):
    return N(**{"name_by_user": None, "area_id": "keittio", "labels": set(), "config_entry_id": "e", "manufacturer": "Shelly", "model": "2PM",
                "sw_version": "1.0", "hw_version": "g3", "connections": {("mac", "aa:bb:cc:00:00:%02x" % i)}, "via_device_id": None, "entry_type": None, **k})


class Rekisteri:
    def __init__(self, laitteet, uusi):
        self.laitteet = laitteet
        if uusi:
            self.async_get_devices = lambda identifiers=None, **_k: self._osumat(identifiers)

    def _osumat(self, tunnisteet):
        return [d for d in self.laitteet.values() if d.identifiers & tunnisteet and not getattr(d, "parent_device_id", None)]

    def async_get(self, i):
        return self.laitteet.get(i)

    def async_get_device(self, identifiers=None, **_k):
        if hasattr(self, "async_get_devices"):
            Laskuri.n += 1                       # report_usage: pino läpi joka kutsulla
            time.sleep(LUKU_S)
        return next(iter(self._osumat(identifiers)), None)


def _luokka():
    """Keräyksen oikeat metodit lähdekoodista (paketin tuonti vaatisi HA:n)."""
    puu = ast.parse((POLKU / "__init__.py").read_text())
    silta = next(c for c in puu.body if isinstance(c, ast.ClassDef) and any(getattr(m, "name", "") == "_kerää" for m in c.body))
    nimet = {"_kerää", "_rekisteri", "_laitetunnus", "_isanta_laite", "_lisatiedot", "_kerros_ja_tunnisteet", "_kanavanimi", "_kanava_nro"}
    silta.body = [m for m in silta.body if getattr(m, "name", "") in nimet]
    assert {m.name for m in silta.body} == nimet
    silta.bases, silta.decorator_list, silta.name = [], [], "Silta"
    apu = next(f for f in puu.body if getattr(f, "name", "") == "_laitekentta")
    ns = {**vars(lt), **vars(lr), **vars(kn), "vain_ha": lambda *_a: False, "KIINNOSTAVAT": ("sensor.",), "_LOGGER": N(debug=print, warning=print)}
    exec(compile(ast.Module([apu, silta], []), "keraus", "exec"), ns)      # noqa: S102  oman repon lähdekoodia
    return type("S", (ns["Silta"],), {"_attribuutit": lambda s, t: {}, "_raportoitu": lambda s, t: {}, "_iot_luokka": lambda s, i: None})


def _kuva(monkeypatch, malli, laitteita=70, kanavallisia=35, per=6):
    """`malli`: uusi = alilaitteet ja async_get_devices, vanha = via_device-laitteet ja vain async_get_device."""
    laitteet, merkinnat, tilat = {}, {}, []
    for i in range(laitteita):
        mac = "AABBCC%06X" % i
        laitteet["l%d" % i] = _paalaite(i, id="l%d" % i, name="S%d" % i, identifiers={("shelly", mac)})
        omat = ["l%d" % i]
        for k in range(2 if i < kanavallisia else 0):
            avain = "l%d-%d" % (i, k)
            kentat = dict(id=avain, name="Output %d" % k, identifiers={("shelly", "%s-switch:%d" % (mac, k))})
            laitteet[avain] = Alilaite(parent_device_id="l%d" % i, **kentat) if malli == "uusi" else _paalaite(i, **{
                **kentat, "area_id": None, "manufacturer": None, "model": None, "sw_version": None, "hw_version": None, "connections": set(),
                "via_device_id": "l%d" % i})
            omat.append(avain)
        for avain in omat:
            for m in range(per):
                eid = "sensor.%s_%d" % (avain.replace("-", "_"), m)
                merkinnat[eid] = N(device_id=avain, platform="shelly", area_id=None, entity_category=None, labels=set(), unique_id="%s-%d" % (avain, m),
                                   hidden_by=None, translation_key=None, config_entry_id="e")
                tilat.append(N(entity_id=eid, state="1", attributes={}))
    rek = Rekisteri(laitteet, malli == "uusi")
    apu = types.ModuleType("homeassistant.helpers")
    for nimi, arvo in (("entity_registry", N(async_get=merkinnat.get)), ("device_registry", rek),
                       ("area_registry", N(async_get_area=lambda a: N(name=a.title(), floor_id=None)))):
        m = types.ModuleType("homeassistant.helpers." + nimi)
        m.async_get = lambda _h, arvo=arvo: arvo
        setattr(apu, nimi, m)
        monkeypatch.setitem(sys.modules, m.__name__, m)
    monkeypatch.setitem(sys.modules, "homeassistant", types.ModuleType("homeassistant"))
    monkeypatch.setitem(sys.modules, "homeassistant.helpers", apu)
    s = _luokka()()
    s.suodatin, s.hass, s._virheita = None, N(states=N(async_all=lambda: tilat), data={}, config_entries=N(async_get_entry=lambda _e: None)), 0
    Laskuri.n = 0
    alku = time.perf_counter()
    return s._kerää(), time.perf_counter() - alku, Laskuri.n


def test_keraus_70_shellylla_ei_pysayta_silmukkaa(monkeypatch):
    kuva, kesto, lapikaynteja = _kuva(monkeypatch, "uusi")
    assert len(kuva) == 70 * 6 + 70 * 6
    assert lapikaynteja == 0, "%d kutsupinon läpikäyntiä yhdessä keräyksessä" % lapikaynteja
    assert kesto < 0.2, "keräys pysäytti silmukan %.2f s" % kesto


def test_kanava_loytaa_emon_ja_alueen(monkeypatch):
    kuva, _s, _n = _kuva(monkeypatch, "uusi", 1, 1, 1)
    kanava = next(x for x in kuva if x["laite_nimi"] == "Output 1")
    assert (kanava["isanta_laite_id"], kanava["huone"], kanava["malli"]) == ("l0", "Keittio", None)
    emo = next(x for x in kuva if x["laite_nimi"] == "S0")
    assert (emo["isanta_laite_id"], emo["malli"], emo["valmistaja"], emo["laite_versio"], emo["laite_hw"]) == (None, "2PM", "Shelly", "1.0", "g3")
    assert emo["laite_tunnus"] == "AA:BB:CC:00:00:00"


def test_vanha_ha_antaa_saman_kuvan(monkeypatch):
    """Vanhassa HA:ssa kanavilla on kaikki kentät ja emo on `via_device_id`:ssä: kuva on kenttä kentältä sama."""
    assert _kuva(monkeypatch, "vanha", 6, 3, 2)[0] == _kuva(monkeypatch, "uusi", 6, 3, 2)[0]


@pytest.mark.parametrize("nimi", HA_PUUTTUVAT)
def test_yhtaan_puuttuvaa_kenttaa_ei_lueta_alilaitteelta(nimi):
    Laskuri.n = 0
    assert lt.laitekentta(Alilaite(parent_device_id="e", identifiers=set()), nimi) is None and Laskuri.n == 0
    assert lt.laitekentta(N(**{nimi: "x"}), nimi) == "x"                        # tavallinen laite: arvo luetaan
    assert lt.laitekentta(N(parent_device_id=None, **{nimi: "x"}), nimi) == "x"
    assert lt.laitekentta(None, nimi) is None


def test_laite_tunnisteella():
    a, b = _paalaite(1, id="a", identifiers={("zha", "x")}, config_entry_id="muu"), _paalaite(2, id="b", identifiers={("zha", "x")}, config_entry_id="oma")
    entryt = {"muu": N(domain="mqtt"), "oma": N(domain="zha")}
    r = Rekisteri({"a": a, "b": b}, True)
    r.hass = N(config_entries=N(async_get_entry=entryt.get))
    Laskuri.n = 0
    assert lr.laite_tunnisteella(r, "zha", "x").id == "b"                       # tunnisteen oma integraatio ensin
    assert lr.laite_tunnisteella(r, "zha", "puuttuu") is None and Laskuri.n == 0
    assert lr.laite_tunnisteella(Rekisteri({"a": a}, False), "zha", "x").id == "a"      # vanha HA


def test_vanhentunutta_hakua_ei_kutsuta_muualta():
    osumat = [p.name for p in POLKU.glob("*.py") if re.search(r"\.async_get_device\(", p.read_text())]
    assert osumat == ["laiterekisteri.py"]


def test_kayttaja_tuo_apufunktion():
    """Apufunktion käyttäjä tuo sen itse: puuttuva tuonti näkyisi vasta kodissa."""
    for p in POLKU.glob("*.py"):
        t = p.read_text()
        for nimi, moduuli in (("laite_tunnisteella", "laiterekisteri"), ("laitekentta", "laitetunnus"), ("emo_id", "laitetunnus")):
            if p.stem != moduuli and re.search(r"(?<![\w.])%s\(" % nimi, t):
                assert re.search(r"from \.%s import [^\n]*\b%s\b" % (moduuli, nimi), t), (p.name, nimi)
