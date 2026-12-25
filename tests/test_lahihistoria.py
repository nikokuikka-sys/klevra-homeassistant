"""📈 Energian tuntihistoria kotiverkossa (lahihistoria.py): jakso, osat, puuttuvat tunnit ja kuluva tunti ilman Home Assistantia."""
import importlib.util
import pathlib
import sys
import types

import pytest

JUURI = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra"
PK = "klevra_lahihistoria_t"
if PK not in sys.modules:
    pk = types.ModuleType(PK)
    pk.__path__ = [str(JUURI)]
    sys.modules[PK] = pk
_s = importlib.util.spec_from_file_location(PK + ".lahihistoria", JUURI / "lahihistoria.py")
H = importlib.util.module_from_spec(_s)
sys.modules[PK + ".lahihistoria"] = H
_s.loader.exec_module(H)

T = 3600
NYT = 1_766_430_000 // T * T + 1500          # 25 min yli tasatunnin
KULUVA = NYT // T * T
VRK = 86400


def test_jakso_tasatunnit_ja_loppu_kuluvaan_tuntiin():
    assert H.jakso(str(KULUVA - 5 * T + 10), str(KULUVA - T + 1), NYT) == (KULUVA - 5 * T, KULUVA, None, KULUVA)
    assert H.jakso(KULUVA - T, KULUVA + 9 * T, NYT) == (KULUVA - T, KULUVA + T, None, KULUVA + T)


def test_jakso_osissa_ilman_aukkoja():
    alku, loppu = KULUVA - 62 * VRK, KULUVA
    osat, a = [], alku
    while a is not None:
        x, y, a, _ = H.jakso(a, loppu, NYT)
        osat.append((x, y))
    assert len(osat) == 9 and osat[0][0] == alku and osat[-1][1] == loppu
    assert all(o[1] == s[0] for o, s in zip(osat, osat[1:])) and max(y - x for x, y in osat) == H.OSA_TUNTEJA * T


@pytest.mark.parametrize("alku,loppu", [
    (None, KULUVA), (KULUVA, None), ("", KULUVA), ("x", KULUVA), ("-5", KULUVA), ("1e9", KULUVA), (KULUVA, KULUVA), (KULUVA, KULUVA - T),
    (KULUVA - 63 * VRK, KULUVA), (KULUVA + T, KULUVA + 2 * T), ("9" * 12, "9" * 12), ("١٢٣", KULUVA),
])
def test_jakso_ei_kelpaa(alku, loppu):
    with pytest.raises(H.HistoriaVirhe) as e:
        H.jakso(alku, loppu, NYT)
    assert str(e.value) == "jakso_ei_kelpaa"


def test_laitteet():
    assert H.laitteet(None) == [] and H.laitteet("sensor.a, sensor.b,sensor.a") == ["sensor.a", "sensor.b"]
    for huono in ("", "light.a", "sensor.A", "sensor.a;drop", "sensor.", "sensor.a,", ",".join(f"sensor.x{i}" for i in range(21))):
        with pytest.raises(H.HistoriaVirhe):
            H.laitteet(huono)


def test_sarja_puuttuva_ei_ole_nolla():
    a = KULUVA - 4 * T
    rivit = [{"start": a, "change": 0}, {"start": a + T, "change": -3}, {"start": a + 3 * T, "change": "1.23456"},
             {"start": a - T, "change": 9}, {"start": a + 9 * T, "change": 9}, {"start": a + 60, "change": 9}, {"start": None, "change": 9}]
    assert H.sarja(rivit, a, 4, "change") == [0, None, None, 1.2346]

    for x in (float("nan"), float("inf"), None, True, "x"):
        assert H.sarja([{"start": a, "mean": x}], a, 1, "mean") == [None]
    assert H.sarja(None, a, 2, "change") == [None, None]


def test_kesken_ja_summa():
    assert H.kesken_arvo([{"change": .1}, {"change": .2}, {"change": None}], "change") == .3
    assert H.kesken_arvo([{"mean": 1.2}] * 5, "mean") == .5             # 5 × 5 min × 1,2 kW
    assert H.kesken_arvo([], "change") is None and H.kesken_arvo([{"change": -1}], "change") is None
    assert H.summa([[1, 2, None], [.5, None, None]]) == [1.5, None, None]


def _koosta(alku, loppu, tunnit, viidet, lahteet=None, kysytyt=None):
    return H.koosta(alku, loppu, NYT, lahteet or {}, kysytyt or {}, tunnit, viidet)


def test_koosta_samanmittaiset_listat_ja_kuluva_tunti():
    a = KULUVA - 2 * T
    d = _koosta(a, KULUVA + T, {"sensor.v1": [{"start": a, "change": 1}, {"start": a + T, "change": 2}],
                                "sensor.v2": [{"start": a, "change": .5}],
                                "sensor.w": [{"start": a, "mean": .1}]},
                {"sensor.v1": [{"change": .1}], "sensor.v2": [{"change": .2}], "sensor.w": [{"mean": 1.2}]},
                {"verkosta": ["sensor.v1", "sensor.v2"], "aurinko": ["sensor.puuttuu"]},
                {"sensor.w": "teho", "sensor.outo": None})
    assert d["roolit"] == {"verkosta": [1.5, None, .3], "aurinko": [None, None, None]}
    assert d["laitteet"] == {"sensor.w": {"laji": "teho", "kwh": [.1, None, .1]}, "sensor.outo": {"syy": "ei_energiamittausta"}}
    assert (d["alku"], d["loppu"], d["askel_s"], d["energiapaneeli"], d["kesken"]) == (a, KULUVA + T, T, True, KULUVA)


def test_koosta_tuntitilasto_voittaa_keskeneraisen_ja_vanha_osa_ei_ole_kesken():
    a = KULUVA - T
    d = _koosta(a, KULUVA + T, {"sensor.e": [{"start": KULUVA, "change": 7}]}, {"sensor.e": [{"change": 1}]}, kysytyt={"sensor.e": "energia"})
    assert d["laitteet"]["sensor.e"]["kwh"] == [None, 7] and d["kesken"] is None and d["energiapaneeli"] is False
    v = _koosta(a - T, a, {}, {"sensor.e": [{"change": 1}]}, kysytyt={"sensor.e": "energia"})
    assert v["laitteet"]["sensor.e"]["kwh"] == [None] and v["kesken"] is None


def test_valmis_asti_ei_lupaa_juuri_paattynytta_tuntia():
    f = lambda nyt: H.koosta(KULUVA - 2 * T, KULUVA + T, nyt, {}, {}, {}, {})["valmis_asti"]      # noqa: E731
    assert f(KULUVA + 60) == KULUVA - T and f(KULUVA + 601) == KULUVA
    assert H.koosta(KULUVA - 9 * T, KULUVA - 5 * T, NYT, {}, {}, {}, {})["valmis_asti"] == KULUVA - 5 * T
