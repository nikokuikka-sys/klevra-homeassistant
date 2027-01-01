"""🚗 Auton lisäyslomake ja rajaus (autotiedot.py). Aidoilla rekistereillä: tests_ha/test_autotiedot_ha.py. Valmistenumerot ovat keksittyjä."""
import asyncio
import json
from types import SimpleNamespace as N

from test_silta import hallinta, const

A = hallinta.autotiedot
V1, V2 = "LPSVSEDEEML000001", "LPSVSEDEEML000002"


def _hass(tulos, handler="polestar"):
    saadut = []

    async def configure(flow_id, syote):
        saadut.append(syote)
        return tulos
    flow = N(async_configure=configure, async_abort=lambda f: None, async_progress=lambda: [{"flow_id": "f1", "handler": handler, "step_id": "vehicle", "context": {"source": "user"}}])
    return N(data={}, config_entries=N(flow=flow, async_entries=lambda *_: [])), saadut


def _valinta(*vinit):
    return {"tyyppi": "form", "flow_id": "f1", "kentat": [
        {"name": "vin", "default": vinit[0], "options": [[v, f"Polestar {i} ({v})"] for i, v in enumerate(vinit, 2)]}, {"name": "update_interval"}, {"name": "demo"}]}


def test_valmistenumero_on_lomakkeessa_merkki_ja_palaa_takaisin():
    h, _ = _hass(None)
    ulos = A.lomake(h, "f1", _valinta(V1, V2))
    assert [k["name"] for k in ulos["kentat"]] == ["vin"] and V1 not in json.dumps(ulos) and V2 not in json.dumps(ulos)
    assert ulos["kentat"][0]["options"] == [["auto-1", "Polestar 2 · 1"], ["auto-2", "Polestar 3 · 2"]] and ulos["kentat"][0]["default"] == "auto-1"
    assert A.lomakkeen_syote(h, "f1", {"vin": "auto-2", "x": 5}) == {"vin": V2, "x": 5}
    assert A.lomakkeen_syote(h, "toinen", {"vin": "auto-2"}) == {"vin": "auto-2"}
    assert A.lomake(h, "f2", _valinta(V1))["kentat"][0]["options"] == [["auto-1", "Polestar 2"]]


def test_valmis_lisays_unohtaa_numeron():
    h, _ = _hass(None)
    A.lomake(h, "f1", _valinta(V1))
    ulos = A.lomake(h, "f1", {"tyyppi": "create_entry", "otsikko": f"Polestar ({V1})"})
    assert ulos["otsikko"] == "Polestar" and h.data[A.LOMAKE] == {}


def test_lisays_sovelluksesta_alusta_loppuun():
    for handler, odotus in (("polestar", V1), ("muu", "auto-1")):
        h, saadut = _hass({"type": "create_entry", "handler": handler, "title": f"Polestar ({V1})", "flow_id": "f1"}, handler)
        h.data[A.LOMAKE] = {"f1": {"auto-1": V1}}
        x = hallinta.Hallinta(h)
        x.omat_flowt.add("f1")
        ok, t = asyncio.run(x.suorita("flow_jatka", {"flow_id": "f1", "syote": {"vin": "auto-1"}}))
        assert ok and saadut == [{"vin": odotus}], t
        assert (V1 in json.dumps(t)) is (handler == "muu")          # muiden integraatioiden vastaus ennallaan


def test_koti_ilman_autoa_ennallaan():
    h, _ = _hass(None)
    arvo = {"a": f"Laite ({V1})", "b": ("x",)}
    assert A.peitto(h) == [] and A.peita([], arvo) is arvo and not A.koskee(h, "automaatio_kirjoita", "lock.ovi") and A.havainto(h, [], "sensor.x", {"a": 1}) is None


def test_luettelot():
    assert "polestar" in const.HALLINTA_KATALOGI and const.HACS_KATALOGI["kildahldev/unofficial-polestar-api"] == "polestar"
    assert A.AVAIMET == {"battery_level", "range", "charging_status", "charger_connection", "target_soc", "odometer"}


def test_havainto_ei_lahde_muusta_kuin_auton_kuudesta_tiedosta():
    import re

    h, _ = _hass(None)
    assert A.havainto(h, [(re.compile("X1"), "•••")], "sensor.muu", {"laite_tunnus": "abc", "nimi": "a X1"}) is None   # ei auton entiteetti: ei riviä


def test_lukuja_ei_muuteta_eika_saannoissa_ole_pelkkaa_numerosarjaa():
    import re

    assert A.peita([(re.compile("abc"), "x")], {"tila": 123456, "b": True, "c": None, "d": 1.5}) == {"tila": 123456, "b": True, "c": None, "d": 1.5}
    assert set(A.NIMET) == set(A.AVAIMET)


def test_yksi_kohde_kerrallaan():
    for huono in ("Lock.ovi", "lock.OVI", "lock.a,lock.b", "lock.a, lock.b", " lock.a", "lock.a\n", "lock.", ["lock.a"], "a" * 32, "lock.a.b"):
        assert not hallinta.kelpaa_tunnus(huono)
        assert hallinta.tarkista_palvelu(huono, "lock.unlock")[0] is None
    assert hallinta.tarkista_palvelu("lock.ovi_1", "lock.unlock") == (("lock", "unlock"), None)
    assert hallinta.tarkista_palvelu("light.klevra_ryhma_1", "light.turn_on", {"brightness_pct": 5}) == (("light", "turn_on"), None)
