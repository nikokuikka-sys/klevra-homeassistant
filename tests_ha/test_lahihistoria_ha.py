"""📈 Energian tuntihistoria kotiverkossa oikealla HA-ytimellä: tallennin, energiapaneeli ja HTTP-näkymä."""
import asyncio
import threading
import time
from datetime import datetime, timezone

import pytest
from homeassistant.components.recorder import get_instance
from homeassistant.setup import async_setup_component

from custom_components.klevra import lahi, lahihistoria as H

T = 3600
POLKU = lahi.POLKU + "/historia"
ENERGIA = {"unit_of_measurement": "Wh", "device_class": "energy", "state_class": "total_increasing"}


@pytest.fixture(autouse=True)
async def _omat(recorder_mock, hass, enable_custom_integrations):
    """Conftestin samanniminen kiinnike tekisi `hass`in ennen tallenninta; testikehys vaatii tallentimen ensin."""
    return


@pytest.fixture
def ei_jaettu():
    return set()


@pytest.fixture
async def koti(recorder_mock, hass, hass_client_no_auth, ei_jaettu):
    """Klevran näkymä, kaksi tuontimittaria paneelissa ja yksi laite. Palauttaa (hae, viime kokonainen tunti)."""
    from homeassistant.components.energy.data import async_get_manager

    assert await async_setup_component(hass, "http", {})
    assert await async_setup_component(hass, "energy", {})
    avain = lahi.LahiAvain(hass)
    await avain.lataa()
    lahi.rekisteroi(hass, avain)

    class Silta:
        def _jaettu(self, eid):
            return eid not in ei_jaettu

    hass.data["klevra"] = {"m": Silta()}
    m = await async_get_manager(hass)
    m.data = {"energy_sources": [{"type": "grid", "flow_from": [{"stat_energy_from": "sensor.yo"}, {"stat_energy_from": "sensor.paiva"}],
                                  "flow_to": []}], "device_consumption": []}
    for e in ("sensor.yo", "sensor.paiva", "sensor.laite"):
        hass.states.async_set(e, "1", ENERGIA)
    hass.states.async_set("sensor.lampo", "20", {"unit_of_measurement": "°C"})
    nyt = int(time.time()) // T * T
    loppu = nyt - T
    # kumulatiivinen summa Wh: tunti 0 lähtötaso, tunnit 1–4 100 Wh; `paiva`-mittarilta puuttuu tunti 3
    await _tuo(hass, "sensor.yo", loppu, [0, 100, 200, 300, 400])
    await _tuo(hass, "sensor.paiva", loppu, [0, 50, 100, None, 200])
    await _tuo(hass, "sensor.laite", loppu, [0, 1000, 900, 2000, 2500])
    asiakas = await hass_client_no_auth()

    async def hae(avain_teksti=avain.avain, **q):
        r = await asiakas.get(POLKU, params=q, headers={lahi.OTSAKE: avain_teksti} if avain_teksti else {})
        return r.status, await r.json()

    return hae, loppu


async def _tuo(hass, eid, viimeinen, summat):
    from homeassistant.components.recorder import statistics as S

    meta = {"has_mean": False, "has_sum": True, "name": None, "source": "recorder", "statistic_id": eid, "unit_of_measurement": "Wh"}
    if hasattr(S, "StatisticMeanType"):
        meta |= {"mean_type": S.StatisticMeanType.NONE, "unit_class": "energy"}
    alku = viimeinen - (len(summat) - 1) * T
    S.async_import_statistics(hass, meta, [{"start": datetime.fromtimestamp(alku + i * T, timezone.utc), "sum": s, "state": s}
                                           for i, s in enumerate(summat) if s is not None])
    await hass.async_block_till_done()
    await get_instance(hass).async_add_executor_job(get_instance(hass).block_till_done)


async def test_tunnit_wh_kwh_ja_puuttuva(koti):
    hae, viime = koti
    st, d = await hae(alku=viime - 5 * T, loppu=viime + T, id="sensor.laite,sensor.lampo,sensor.olematon")
    assert st == 200 and d["ok"] is True and d["seuraava"] is None and d["energiapaneeli"] is True
    assert (d["alku"], d["loppu"], d["askel_s"]) == (viime - 5 * T, viime + T, T)
    v = d["roolit"]["verkosta"]
    assert len(v) == 6 and v[0] is None and v[2] == v[3] == .15 and v[4] is None, v      # toiselta mittarilta puuttuu tunti → None
    k = d["laitteet"]["sensor.laite"]
    assert k["laji"] == "energia" and k["kwh"][2] == 1.0 and k["kwh"][3] is None and k["kwh"][5] == .5, k   # nollaus (−100 Wh) → None
    assert d["laitteet"]["sensor.lampo"] == {"syy": "ei_energiamittausta"} and d["laitteet"]["sensor.olematon"] == {"syy": "laitetta_ei_loydy"}
    assert "sensor.yo" not in str(d)


async def test_energiapaneelin_oma_tallennusmuoto(koti, hass):
    """Paneeli tallennetaan HA:n omalla tarkistuksella siinä muodossa, jota tämä HA-versio käyttää: verkko löytyy aina."""
    from homeassistant.components.energy import data as ED

    hae, viime = koti
    vanha = {"type": "grid", "flow_from": [{"stat_energy_from": "sensor.yo", "stat_cost": None, "entity_energy_price": None, "number_energy_price": None}],
             "flow_to": [], "cost_adjustment_day": 0.0}
    muunna = getattr(ED, "_migrate_legacy_grid_to_unified", None)
    m = await ED.async_get_manager(hass)
    m.data = {"energy_sources": muunna(vanha) if muunna else [vanha], "device_consumption": []}
    st, d = await hae(alku=viime - T, loppu=viime + T)
    assert st == 200 and d["roolit"] == {"verkosta": [.1, .1]}, (m.data, d)


async def test_ilman_laitteita_vain_roolit_ja_osa(koti):
    hae, viime = koti
    st, d = await hae(alku=viime - 20 * 86400, loppu=viime + T)
    assert st == 200 and d["laitteet"] == {} and list(d["roolit"]) == ["verkosta"]
    assert len(d["roolit"]["verkosta"]) == H.OSA_TUNTEJA and d["seuraava"] == d["loppu"] == d["alku"] + H.OSA_TUNTEJA * T


async def test_avain_tahti_ja_kelvoton_pyynto(koti, hass):
    hae, viime = koti
    q = {"alku": viime - T, "loppu": viime}
    assert await hae(avain_teksti=None, **q) == (401, {"ok": False, "syy": "avain"}) and (await hae(avain_teksti="vaara", **q))[0] == 401
    assert await hae(alku="x", loppu=viime) == (400, {"ok": False, "syy": "jakso_ei_kelpaa"})
    assert await hae(**q, id="lock.ovi") == (400, {"ok": False, "syy": "id"})
    hass.data[lahi.LAHI_AVAIN]._tahti = [time.monotonic()] * lahi.TILAT_TAHTI
    assert await hae(**q) == (429, {"ok": False, "syy": "liikaa"})


async def test_jakamaton_laite_ei_nay(koti, hass, ei_jaettu):
    hae, viime = koti
    ei_jaettu.add("sensor.laite")
    q = {"alku": viime - T, "loppu": viime, "id": "sensor.laite"}
    assert (await hae(**q))[1]["laitteet"] == {"sensor.laite": {"syy": "laitetta_ei_loydy"}}
    ei_jaettu.clear()
    assert "kwh" in (await hae(**q))[1]["laitteet"]["sensor.laite"]
    hass.data["klevra"] = {}                                                                # siltaa ei ole: ei tiedetä → ei näytetä
    assert (await hae(**q))[1]["laitteet"] == {"sensor.laite": {"syy": "laitetta_ei_loydy"}}


async def test_yksi_haku_kerrallaan_ja_varaus_vapautuu_vasta_kun_haku_loppuu(koti, hass, monkeypatch):
    hae, viime = koti
    q = {"alku": viime - T, "loppu": viime}
    from homeassistant.components.recorder import statistics as S

    portti, oma, saikeet = threading.Event(), S.statistics_during_period, []

    def hidas(*a, **k):
        saikeet.append(threading.current_thread() is threading.main_thread())
        portti.wait(5)
        return oma(*a, **k)

    monkeypatch.setattr(S, "statistics_during_period", hidas)
    monkeypatch.setattr(H, "AIKARAJA_S", .2)
    try:
        eka = asyncio.create_task(hae(**q))
        await asyncio.sleep(.05)
        toka = await asyncio.wait_for(hae(**q), 2)
        assert toka == (429, {"ok": False, "syy": "liikaa"})
        assert await eka == (503, {"ok": False, "syy": "aikaraja"})
        assert (await asyncio.wait_for(hae(**q), 2))[0] == 429                              # säie on yhä käynnissä
    finally:
        portti.set()
    for _ in range(100):
        await asyncio.sleep(.02)
        if H.VARATTU not in hass.data:
            break
    assert (await hae(**q))[0] == 200 and not any(saikeet)                                  # ei koskaan HA:n pääsäikeessä


async def test_virhe_ei_vuoda_sisaltoa_ja_vapauttaa(koti, hass, monkeypatch):
    hae, viime = koti
    from homeassistant.components.recorder import statistics as S

    def rikki(*a, **k):
        raise RuntimeError("sensor.salainen /config/x")

    with monkeypatch.context() as m:
        m.setattr(S, "statistics_during_period", rikki)
        assert await hae(alku=viime - T, loppu=viime) == (503, {"ok": False, "syy": "virhe", "viesti": "RuntimeError"})
    assert (await hae(alku=viime - T, loppu=viime))[0] == 200


async def test_vain_luku(koti, hass):
    hae, viime = koti
    kutsut = []
    hass.bus.async_listen("call_service", lambda e: kutsut.append(e))
    ennen = {s.entity_id: s.state for s in hass.states.async_all()}
    await hae(alku=viime - T, loppu=viime, id="sensor.laite")
    await hass.async_block_till_done()
    assert not kutsut and {s.entity_id: s.state for s in hass.states.async_all()} == ennen


async def test_ilman_tallenninta_503(koti, monkeypatch):
    hae, viime = koti
    from homeassistant.components import recorder

    def puuttuu(_hass):
        raise KeyError("recorder_instance")

    monkeypatch.setattr(recorder, "get_instance", puuttuu)
    assert await hae(alku=viime - T, loppu=viime) == (503, {"ok": False, "syy": "ei_historiaa"})


async def test_nopea_haku_vapauttaa_varauksen_heti(hass, monkeypatch):
    """Haku, joka valmistuu odottamatta, ei jätä varausta seuraavalle pyynnölle (oli satunnainen 429 uudella HA:lla)."""
    async def heti(*_a):
        return {"laitteet": {}}

    monkeypatch.setattr(H, "_lue", heti)
    nyt = time.time()
    for _ in range(3):
        assert (await H.hae(hass, int(nyt) - 5 * T, int(nyt), None, nyt, lambda _e: True))["laitteet"] == {}


async def test_etahistoria_on_sama_kuin_kotiverkossa(koti, hass, ei_jaettu, monkeypatch, caplog):
    from custom_components.klevra.hallinta import Hallinta
    from custom_components.klevra.rinnakkain import LUKUTOIMINNOT

    hae, viime = koti
    q = {"alku": viime - 5 * T, "loppu": viime + T}
    monkeypatch.setattr(time, "time", lambda t=time.time(): t)                              # sama hetki molemmille
    h = Hallinta(hass, jaettu=lambda e: e not in ei_jaettu)
    _, lahi_d = await hae(**q, id="sensor.laite,sensor.lampo")
    ok, d = await h.suorita("energia_historia", {**q, "laitteet": ["sensor.laite", "sensor.lampo"]})
    assert ok and {k: v for k, v in lahi_d.items() if k not in ("ok", "versio")} == d["energia_historia"]
    ok, d = await h.suorita("energia_historia", q)
    assert ok and d["energia_historia"]["laitteet"] == {} and "energia_historia" in LUKUTOIMINNOT
    ei_jaettu.add("sensor.laite")
    ok, d = await h.suorita("energia_historia", {**q, "laitteet": ["sensor.laite"]})
    assert ok and d["energia_historia"]["laitteet"] == {"sensor.laite": {"syy": "laitetta_ei_loydy"}}
    for tiedot, syy in (({}, "jakso_ei_kelpaa"), ({**q, "laitteet": "sensor.a"}, "id"), ({**q, "laitteet": ["lock.ovi"]}, "id"), ({**q, "laitteet": [1]}, "id"),
                        ({**q, "laitteet": ["sensor.a,sensor.b"] * 11}, "id")):
        assert await h.suorita("energia_historia", tiedot) == (False, {"syy": syy})
    hass.data[H.VARATTU] = True
    assert await h.suorita("energia_historia", q) == (False, {"syy": "liikaa"})
    assert (await hae(**q))[0] == 429                                                       # yhteinen varaus kotiverkon kanssa
    hass.data.pop(H.VARATTU)
    from homeassistant.components.recorder import statistics as S

    def rikki(*_a, **_k):
        raise RuntimeError("sensor.salainen 12.34 kWh")

    monkeypatch.setattr(S, "statistics_during_period", rikki)
    caplog.clear()
    assert await h.suorita("energia_historia", q) == (False, {"syy": "virhe"})
    assert "salainen" not in caplog.text and "12.34" not in caplog.text
