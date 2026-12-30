"""Puhaltimen sammutus tarkistetaan [Home 1 / Niko 16.12.2026: loki «Pysäytti puhaltimen», vaikka puhallin pysyi päällä].

`turn_off`-kutsun «ok» kertoo vain, ettei kutsu heittänyt poikkeusta. Nyt kahden minuutin päästä tarkistetaan tila: yhä päällä →
`ei_pysahtynyt`-kirjaus ja yksi uusintayritys; vieläkään päällä → toinen kirjaus ja `ohjausvirhe` sovellukselle. Testi ajaa
`puhallin.py`:n Home Assistantin tynkillä (ei HA:ta testiympäristössä).
"""
import asyncio
import importlib.util
import pathlib
import sys
import types

POLKU = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra"
_KIRJAT = []


def _lataa():
    ha = types.ModuleType("homeassistant")
    core = types.ModuleType("homeassistant.core")
    core.callback = lambda f: f
    helpers = types.ModuleType("homeassistant.helpers")
    event = types.ModuleType("homeassistant.helpers.event")
    event.async_call_later = lambda hass, s, f: _KIRJAT.append((s, f))
    event.async_track_state_change_event = lambda *a, **k: (lambda: None)
    event.async_track_time_interval = lambda *a, **k: (lambda: None)
    storage = types.ModuleType("homeassistant.helpers.storage")
    storage.Store = lambda *a, **k: None
    for n, m in (("homeassistant", ha), ("homeassistant.core", core), ("homeassistant.helpers", helpers),
                 ("homeassistant.helpers.event", event), ("homeassistant.helpers.storage", storage)):
        sys.modules[n] = m
    paketti = sys.modules.setdefault("klevra_pys", types.ModuleType("klevra_pys"))
    paketti.__path__ = [str(POLKU)]
    for nimi in ("oppiva", "puhallinhistoria", "puhallin"):
        spec = importlib.util.spec_from_file_location(f"klevra_pys.{nimi}", POLKU / f"{nimi}.py")
        m = importlib.util.module_from_spec(spec)
        sys.modules[f"klevra_pys.{nimi}"] = m
        spec.loader.exec_module(m)
    return sys.modules["klevra_pys.puhallin"]


P = _lataa()


class Hass:
    def __init__(self, tila):
        self.tila = tila
        self.data = {}
        self.kutsut = []
        self.tehtavat = []
        self.states = types.SimpleNamespace(get=lambda eid: types.SimpleNamespace(state=self.tila[0]))
        self.services = types.SimpleNamespace(async_call=self._kutsu)

    async def _kutsu(self, domain, palvelu, data, blocking=False):
        self.kutsut.append((domain, palvelu, data["entity_id"]))

    def async_create_task(self, c):
        self.tehtavat.append(c)


def _uusi(tila="on", oppiva_tila="odottaa"):
    h = Hass([tila])
    p = P.OppivatPuhaltimet(h)
    p.data["kylpy"] = {"nimi": "Kylpyhuone", "puhallin": "switch.puhallin"}
    p.oppivat["kylpy"] = types.SimpleNamespace(tila=oppiva_tila, syy="kuiva")
    _KIRJAT.clear()
    return h, p


def _aja(h):
    while h.tehtavat:
        asyncio.run(h.tehtavat.pop(0))


def test_sammutus_ajastaa_tarkistuksen_kahden_minuutin_paahan():
    h, p = _uusi()
    asyncio.run(p._ohjaa("kylpy", False))
    assert h.kutsut == [("switch", "turn_off", "switch.puhallin")]
    assert [s for s, _ in _KIRJAT] == [P.TARKISTUS_S]


def test_pysahtynyt_ei_jatkotoimia():
    h, p = _uusi()
    asyncio.run(p._ohjaa("kylpy", False))
    h.tila[0] = "off"
    _KIRJAT[0][1](None)
    _aja(h)
    assert len(h.kutsut) == 1 and p.ohjausvirheet == {} and [x["tulos"] for x in p.loki["kylpy"]] == ["ok"]


def test_yha_paalla_kirjataan_yritetaan_kerran_uudelleen_ja_ilmoitetaan():
    h, p = _uusi()
    asyncio.run(p._ohjaa("kylpy", False))
    _KIRJAT.pop(0)[1](None)           # ensimmäinen tarkistus: yhä päällä
    assert p.loki["kylpy"][-1]["tulos"] == "ei_pysahtynyt" and p.ohjausvirheet == {}
    _aja(h)                            # uusintayritys ajetaan
    assert len(h.kutsut) == 2 and h.kutsut[1][1] == "turn_off"
    _KIRJAT.pop(0)[1](None)           # toinen tarkistus: yhä päällä → ilmoitus
    _aja(h)
    assert len(h.kutsut) == 2          # ei kolmatta yritystä
    assert "ei sammu" in p.ohjausvirheet["kylpy"]["viesti"] and p.loki["kylpy"][-1]["tulos"] == "ei_pysahtynyt"


def test_uusi_kaynti_ei_ole_ristiriita():
    h, p = _uusi(oppiva_tila="kay")
    asyncio.run(p._ohjaa("kylpy", False))
    _KIRJAT[0][1](None)
    _aja(h)
    assert len(h.kutsut) == 1 and p.ohjausvirheet == {}


def test_toinen_yritys_ei_ajasta_kolmatta_tarkistusta_loopiksi():
    h, p = _uusi()
    asyncio.run(p._ohjaa("kylpy", False, P.PYSAYTYS_YRITYKSIA))
    _KIRJAT.pop(0)[1](None)
    _aja(h)
    assert len(h.kutsut) == 1 and "ei sammu" in p.ohjausvirheet["kylpy"]["viesti"]


def test_retake_jarru_sammutuksen_epaonnistuttua_ei_oteta_uudelleen_hoitoon():
    h, p = _uusi()
    ottoja = []
    p.oppivat["kylpy"] = types.SimpleNamespace(tila="odottaa", syy="kuiva", kasin_kaynnissa=lambda t: ottoja.append(t) or True)
    p._paivita_anturit = lambda pid: None
    off, on = types.SimpleNamespace(state="off"), types.SimpleNamespace(state="on")
    p._kasin("kylpy", off, on)                       # ennen epäonnistumista: otetaan hoitoon
    assert len(ottoja) == 1
    p.omat["kylpy"] = False
    asyncio.run(p._ohjaa("kylpy", False, P.PYSAYTYS_YRITYKSIA))
    _KIRJAT.pop(0)[1](None)                           # kakkoskierroksen tarkistus: yhä päällä → jarru
    _aja(h)
    assert "kylpy" in p._ei_sammu
    p._kasin("kylpy", off, on)
    assert len(ottoja) == 1                           # jarru: ei uutta hoitoonottoa
    p._ei_sammu["kylpy"] -= P.EI_SAMMU_JARRU_S + 1     # jarru vanhenee
    p._kasin("kylpy", off, on)
    assert len(ottoja) == 2


def test_jarru_puretaan_kun_laite_pysahtyy():
    h, p = _uusi()
    p._ei_sammu["kylpy"] = 1.0
    asyncio.run(p._ohjaa("kylpy", False))
    h.tila[0] = "off"
    _KIRJAT.pop(0)[1](None)
    assert "kylpy" not in p._ei_sammu
