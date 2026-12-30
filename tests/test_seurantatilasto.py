"""📊 Seurannan tuntitilasto (Niko 30.12.2026): monta anturia yhdellä haulla, vain valmiit tunnit, puuttuva ei ole nolla. Kaikki luvut keksittyjä."""
import asyncio
import pathlib
import sys
import types
from types import SimpleNamespace as N

import pytest

from test_silta import _lataa, const, hallinta

S = _lataa("seurantatilasto")
SH = _lataa("seurantatilasto_ha")
T = 3600
ALKU = 1_800_000_000 // T * T          # keksitty tasatunti
NYT = ALKU + 5 * T + 900               # viides tunti on kesken: valmiita tunteja 5


def test_jakso_vain_valmiit_tunnit_ja_rajat():
    assert S.jakso(ALKU + 5, ALKU + 2 * T - 5, NYT) == (ALKU, ALKU + 2 * T)
    assert S.jakso(ALKU, ALKU + 100 * T, NYT) == (ALKU, ALKU + 5 * T)                 # kuluva tunti ei kuulu mukaan
    assert S.jakso(ALKU, ALKU + 6 * T, ALKU + 5 * T + 300) == (ALKU, ALKU + 4 * T)      # tilasto syntyy vasta 10 min tasatunnin jälkeen
    for a, b, syy in ((ALKU, ALKU, "jakso_ei_kelpaa"), (ALKU + T, ALKU, "jakso_ei_kelpaa"), (ALKU, ALKU + (S.TUNTEJA_MAX + 1) * T, "jakso_ei_kelpaa"),
                      ("x", ALKU, "jakso_ei_kelpaa"), (True, ALKU, "jakso_ei_kelpaa"), (ALKU + 5 * T, ALKU + 6 * T, "ei_valmiita_tunteja")):
        with pytest.raises(S.TilastoVirhe, match=syy):
            S.jakso(a, b, NYT)


def test_entiteetit_vain_anturit_ja_enintaan_30():
    assert S.entiteetit(["sensor.a", "binary_sensor.b", "sensor.a"]) == ["sensor.a", "binary_sensor.b"]
    for huono in (None, [], "sensor.a", ["switch.a"], ["sensor.A"], ["sensor.a; DROP"], [1], [f"sensor.a{i}" for i in range(S.ENTITEETTEJA_MAX + 1)]):
        with pytest.raises(S.TilastoVirhe, match="entiteetit_eivat_kelpaa"):
            S.entiteetit(huono)


def test_mittaus_puuttuva_tunti_on_none_ei_nolla():
    rivit = [{"start": ALKU, "mean": 21.4567}, {"start": ALKU + 2 * T, "mean": 0.0}, {"start": ALKU + 3 * T, "mean": None}, {"start": ALKU + 1800, "mean": 5},
             {"start": ALKU - T, "mean": 9}, {"start": ALKU + 9 * T, "mean": 9}, {"start": ALKU + T, "mean": True}]
    assert S.mittaus(rivit, ALKU, 4) == {"ka": [21.457, None, 0.0, None]}


def test_kertyva_muutos_ja_lukema_nollaus_on_none():
    rivit = [{"start": ALKU, "change": 1.5, "state": 100.5}, {"start": ALKU + T, "change": -100.5, "state": 0.2}, {"start": ALKU + 2 * T, "change": 0, "state": 0.2}]
    assert S.kertyva(rivit, ALKU, 4) == {"muutos": [1.5, None, 0.0, None], "tila": [100.5, 0.2, 0.2, None]}


def test_osuudet_tilan_osuus_tunnista():
    # Tila jakson alussa tunnetaan (muutos ennen alkua). 1. tunti: 45 min talteenottoa ja 15 min ohitusta. 2. tunti: ohitus. 3. tunti: 30 min ei tietoa.
    muutokset = [(ALKU - 500, "heat_recovery"), (ALKU + 2700, "bypass"), (ALKU + 2 * T, "unavailable"), (ALKU + 2 * T + 1800, "heat_recovery")]
    r = S.osuudet(muutokset, ALKU, 4)
    assert r["tilat"]["heat_recovery"] == [0.75, 0.0, 0.5, 1.0] and r["tilat"]["bypass"] == [0.25, 1.0, 0.0, 0.0]
    assert r["tunnettu"] == [1.0, 1.0, 0.5, 1.0]
    # Ei tilaa jakson alussa (tallennin on jo siivonnut): alku on None, ei arvattu.
    r = S.osuudet([(ALKU + T + 1800, "on")], ALKU, 3)
    assert r["tilat"] == {"on": [None, 0.5, 1.0]} and r["tunnettu"] == [None, 0.5, 1.0]
    assert S.osuudet([], ALKU, 2) == {"tilat": {}, "tunnettu": [None, None]}
    # Tunnisteen näköinen tila kelpaa, muu ei: vapaa teksti ei kulje palvelimelle.
    assert S.osuudet([(ALKU, "Olohuone 21 °C")], ALKU, 1) == {"tilat": {}, "tunnettu": [None]}
    monta = [(ALKU + i * 60, f"tila{i}") for i in range(S.TILOJA_MAX + 3)]
    assert len(S.osuudet(monta, ALKU, 1)["tilat"]) == S.TILOJA_MAX


def test_koosta_muoto():
    r = S.koosta(ALKU, ALKU + 2 * T, NYT, {"sensor.t": "mittaus", "sensor.h": "kertyva", "binary_sensor.j": "tila"},
                 {"sensor.t": [{"start": ALKU, "mean": 4.0}], "sensor.h": [{"start": ALKU + T, "change": 1, "state": 5}]}, {"binary_sensor.j": [(ALKU, "on"), (ALKU + T, "off")]})
    assert r == {"muoto": 1, "alku": ALKU, "loppu": ALKU + 2 * T, "askel_s": T, "valmis_asti": ALKU + 5 * T, "sarjat": {
        "sensor.t": {"laji": "mittaus", "ka": [4.0, None]}, "sensor.h": {"laji": "kertyva", "muutos": [None, 1.0], "tila": [None, 5.0]},
        "binary_sensor.j": {"laji": "tila", "tilat": {"on": [1.0, 0.0], "off": [0.0, 1.0]}, "tunnettu": [1.0, 1.0]}}}
    assert S.laji("measurement") == "mittaus" and S.laji("total_increasing") == "kertyva" and S.laji("total") == "kertyva" and S.laji(None) == "tila"


class _Tallennin:
    def __init__(self):
        self.kutsut = []

    async def async_add_executor_job(self, f, *a):
        self.kutsut.append(f.__name__)
        return f(*a)


def _ha(monkeypatch, tilastot, historia, viive=0):
    """Keksitty Home Assistant: tilat, tallennin ja tilastohaku. Palauttaa (hass, tallennin)."""
    rec = _Tallennin()

    def statistics_during_period(hass, alku, loppu, idt, jakso, yksikot, tyypit):
        assert jakso == "hour" and tyypit == {"mean", "change", "state"} and yksikot == {"temperature": "°C"}
        return {e: tilastot[e] for e in idt if e in tilastot}

    def state_changes_during_period(hass, alku, loppu, eid, no_attributes, descending, limit, include_start_time_state):
        assert no_attributes is True and include_start_time_state is True
        return {eid: [N(state=s, last_changed=t) for t, s in historia.get(eid, [])]}

    paketti = types.ModuleType("homeassistant.components.recorder")
    paketti.get_instance = lambda hass: rec
    paketti.history = N(state_changes_during_period=state_changes_during_period)
    tilasto = types.ModuleType("homeassistant.components.recorder.statistics")
    tilasto.statistics_during_period = statistics_during_period
    for nimi, m in (("homeassistant", types.ModuleType("homeassistant")), ("homeassistant.components", types.ModuleType("homeassistant.components")),
                    ("homeassistant.components.recorder", paketti), ("homeassistant.components.recorder.statistics", tilasto)):
        monkeypatch.setitem(sys.modules, nimi, m)
    attr = {"sensor.ulko": {"state_class": "measurement"}, "sensor.tunnit": {"state_class": "total_increasing"}, "sensor.kenno": {}, "binary_sensor.jalki": {}, "sensor.salainen": {"state_class": "measurement"}}
    tehtavat = []

    def luo(koru):
        t = asyncio.ensure_future(koru)
        tehtavat.append(t)
        return t

    hass = N(states=N(get=lambda e: N(attributes=attr[e]) if e in attr else None), data={}, async_create_task=luo)
    return hass, rec


def test_ha_haku_yhdella_tilastohaulla_ja_jakamaton_puuttuu(monkeypatch):
    hass, rec = _ha(monkeypatch, {"sensor.ulko": [{"start": ALKU, "mean": -3.2}], "sensor.tunnit": [{"start": ALKU, "change": 0.5, "state": 4944.5}], "sensor.salainen": [{"start": ALKU, "mean": 1}]},
                    {"sensor.kenno": [(ALKU - 60, "heat_recovery")], "binary_sensor.jalki": [(ALKU - 60, "off"), (ALKU + 900, "on")]})
    idt = ["sensor.ulko", "sensor.tunnit", "sensor.kenno", "binary_sensor.jalki", "sensor.salainen", "sensor.ei_ole"]
    r = asyncio.run(SH.hae(hass, ALKU, ALKU + T, idt, NYT, lambda e: e != "sensor.salainen"))
    assert r["puuttuu"] == ["sensor.salainen", "sensor.ei_ole"] and "sensor.salainen" not in r["sarjat"]      # jakamaton ja puuttuva näyttävät samalta
    assert r["sarjat"]["sensor.ulko"] == {"laji": "mittaus", "ka": [-3.2]} and r["sarjat"]["sensor.tunnit"] == {"laji": "kertyva", "muutos": [0.5], "tila": [4944.5]}
    assert r["sarjat"]["sensor.kenno"]["tilat"] == {"heat_recovery": [1.0]} and r["sarjat"]["binary_sensor.jalki"]["tilat"] == {"off": [0.25], "on": [0.75]}
    assert rec.kutsut.count("statistics_during_period") == 1 and rec.kutsut.count("state_changes_during_period") == 2
    assert SH.VARATTU not in hass.data                                                                       # varaus vapautui


def test_ha_yksi_haku_kerrallaan_ja_tyhja_ei_hae(monkeypatch):
    hass, rec = _ha(monkeypatch, {}, {})
    hass.data[SH.VARATTU] = True
    with pytest.raises(SH.Liikaa):
        asyncio.run(SH.hae(hass, ALKU, ALKU + T, ["sensor.ulko"], NYT, lambda e: True))
    r = asyncio.run(SH.hae(hass, ALKU, ALKU + T, ["sensor.ei_ole"], NYT, lambda e: True))                    # ei yhtään luettavaa: tallenninta ei kysytä
    assert r["sarjat"] == {} and r["puuttuu"] == ["sensor.ei_ole"] and rec.kutsut == []


def test_hallintatoiminto_vain_luku_ja_syykoodit(monkeypatch):
    hass, _ = _ha(monkeypatch, {"sensor.ulko": [{"start": ALKU, "mean": 2.0}]}, {})
    monkeypatch.setattr(hallinta.time, "time", lambda: NYT)
    h = hallinta.Hallinta(hass)
    h.jaettu = None
    r = asyncio.run(h._seuranta_tilasto({"alku": ALKU, "loppu": ALKU + T, "entiteetit": ["sensor.ulko"]}))["seuranta_tilasto"]
    assert r["sarjat"]["sensor.ulko"]["ka"] == [2.0] and r["puuttuu"] == []
    h.jaettu = lambda e: False
    assert asyncio.run(h._seuranta_tilasto({"alku": ALKU, "loppu": ALKU + T, "entiteetit": ["sensor.ulko"]}))["seuranta_tilasto"]["puuttuu"] == ["sensor.ulko"]
    for tiedot, syy in (({"alku": ALKU, "loppu": ALKU + T, "entiteetit": ["switch.x"]}, "entiteetit_eivat_kelpaa"), ({"alku": ALKU, "loppu": ALKU + 999 * T, "entiteetit": ["sensor.ulko"]}, "jakso_ei_kelpaa"), ({}, "jakso_ei_kelpaa")):
        with pytest.raises(hallinta.Hylatty, match=syy):
            asyncio.run(h._seuranta_tilasto(tiedot))
    assert "seuranta_tilasto" in const.HALLINTA_TOIMINNOT and "seuranta_tilasto" in _lataa("rinnakkain").LUKUTOIMINNOT
    assert const.HALLINTA_VERSIO == 138          # 🔴 numero ei nouse: palvelin tunnistaa lisäosan versiosta
    lahde = pathlib.Path(S.__file__).read_text(encoding="utf-8") + pathlib.Path(SH.__file__).read_text(encoding="utf-8")
    for kielletty in ("async_call", "async_set", "services.", "requests", "aiohttp", "open("):                # vain luku: ei palveluja, ei verkkoa, ei tiedostoja
        assert kielletty not in lahde, kielletty
