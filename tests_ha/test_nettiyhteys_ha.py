"""🌐 Nettiyhteys reitittimestä aidoilla HA-rekistereillä: julkinen IP-osoite ei lähde kodista, ja katkot kirjataan kotona. Osoite ja tunnisteet ovat keksittyjä (dokumentaatioalue)."""
import json

import pytest
from homeassistant.helpers import device_registry as dr, entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.klevra import Klevrasilta, _lisaosa_tiedot, nettiyhteys, yhteysketju
from custom_components.klevra.hallinta import Hallinta

UDN, IP = "uuid:11111111-2222-3333-4444-555555555555", "203.0.113.77"
# Sama joukko kuin Home Assistantin upnp-integraatiossa 2026.12: tunnisteen loppu → (laji, tila)
OSAT = {"ip": ("sensor", IP), "KiB/sec_received": ("sensor", "512.5"), "KiB/sec_sent": ("sensor", "40.1"), "wan_status": ("binary_sensor", "on")}


@pytest.fixture
def reititin(hass):
    d, r, idt = dr.async_get(hass), er.async_get(hass), {}
    e = MockConfigEntry(domain="upnp", title="Deco X50", unique_id=UDN + "::urn:schemas-upnp-org:device:InternetGatewayDevice:1", data={})
    e.add_to_hass(hass)
    laite = d.async_get_or_create(config_entry_id=e.entry_id, identifiers={("upnp", UDN)}, name="Deco X50", manufacturer="TP-Link")
    for avain, (dom, tila) in OSAT.items():
        x = r.async_get_or_create(dom, "upnp", f"{UDN}_{avain}", config_entry=e, device_id=laite.id, suggested_object_id=f"deco x50 {avain}", original_name=avain)
        hass.states.async_set(x.entity_id, tila, {"friendly_name": f"Deco X50 {avain}"})
        idt[avain] = x.entity_id
    s = MockConfigEntry(domain="starlink", title="Starlink", unique_id="ut1")
    s.add_to_hass(hass)
    for avain, dom, tila in (("connection", "binary_sensor", "on"), ("currently_obstructed", "binary_sensor", "off"), ("stowed", "switch", "off")):
        x = r.async_get_or_create(dom, "starlink", f"ut1_{avain}", config_entry=s, suggested_object_id=f"starlink {avain}")
        hass.states.async_set(x.entity_id, tila, {})
        idt["sl_" + avain] = x.entity_id
    return idt


async def test_julkinen_osoite_ei_lahde_kodista(hass, reititin):
    rivit = Klevrasilta(hass, "a" * 64, "https://x.invalid", [])._kerää()
    omat = {r["entiteetti"] for r in rivit if r["integraatio"] == "upnp"}
    assert omat == {reititin["KiB/sec_received"], reititin["KiB/sec_sent"], reititin["wan_status"]}
    assert IP not in json.dumps(rivit, default=str) and IP not in json.dumps(_lisaosa_tiedot(hass), default=str)


async def test_hallinta_ei_lue_osoitetta(hass, reititin):
    h, osoite = Hallinta(hass), reititin["ip"]
    for toiminto, t in (("ha_historia", {"entiteetit": [reititin["wan_status"], osoite]}), ("automaatio_kirjoita", {"malli": "{{ states('%s') }}" % osoite}),
                        ("ha_historia", {"entiteetit": [osoite.upper()]}), ("ha_historia", {"entiteetit": [er.async_get(hass).async_get(osoite).id]})):
        ok, v = await h.suorita(toiminto, t)
        assert not ok and v["syy"] == nettiyhteys.SYY, (toiminto, v)
    assert not nettiyhteys.koskee(hass, {"entiteetit": [reititin["wan_status"], reititin["KiB/sec_received"]]})


async def test_katko_kirjataan_kotona(hass, reititin, monkeypatch):
    kello = [1000.0]
    monkeypatch.setattr(yhteysketju.time, "monotonic", lambda: kello[0])
    assert _lisaosa_tiedot(hass)["yhteysketju"] == {"nyt": {"antenni": True, "reititin": True}, "katkot": []}
    hass.states.async_set(reititin["sl_connection"], "off", {})
    hass.states.async_set(reititin["sl_currently_obstructed"], "on", {})
    hass.states.async_set(reititin["wan_status"], "unavailable", {})      # puuttuva tieto ei ole katko
    kello[0] = 1100.0
    k = _lisaosa_tiedot(hass)["yhteysketju"]
    assert k["nyt"] == {"antenni": False, "reititin": None} and [(x["lahde"], x["kesti_s"], x["syyt"]) for x in k["katkot"]] == [("antenni", None, ["currently_obstructed"])]
    hass.states.async_set(reititin["sl_connection"], "on", {})
    kello[0] = 1400.0
    k = _lisaosa_tiedot(hass)["yhteysketju"]
    assert [(x["lahde"], x["alkoi_s"], x["kesti_s"], x["syyt"]) for x in k["katkot"]] == [("antenni", 300, 300, ["currently_obstructed"])]


async def test_koti_ilman_reititinta_ja_antennia_ei_laheta_ketjua(hass):
    assert "yhteysketju" not in _lisaosa_tiedot(hass)


async def test_kirja_levylla_ja_hallittu_sammutus(hass, reititin, hass_storage, monkeypatch):
    """Oikea Store: käynnissä-merkki syntyy heti, sähkökatko näkyy seuraavassa käynnistyksessä ja hallittu sammutus ei."""
    from datetime import timedelta

    from homeassistant.const import EVENT_HOMEASSISTANT_STOP
    from homeassistant.util import dt as dt_util
    from pytest_homeassistant_custom_component.common import async_fire_time_changed

    aika = {"m": 30.0, "s": 5_000_000.0}
    monkeypatch.setattr(yhteysketju.time, "monotonic", lambda: aika["m"])
    monkeypatch.setattr(yhteysketju.time, "time", lambda: aika["s"])
    hass_storage["klevra.yhteysketju"] = {"version": 1, "key": "klevra.yhteysketju", "data": {"elossa": 4_990_000, "hallittu": False, "rivit": []}}
    e = MockConfigEntry(domain="klevra", data={})
    e.add_to_hass(hass)
    await yhteysketju.kaynnista(hass, e)
    levy = lambda: hass_storage["klevra.yhteysketju"]["data"]      # noqa: E731
    assert levy()["elossa"] == 5_000_000 and levy()["hallittu"] is False and [r["lahde"] for r in levy()["rivit"]] == ["koti"]
    aika.update(m=90.0, s=5_000_060.0)
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=61))
    await hass.async_block_till_done()
    assert levy()["elossa"] == 5_000_000      # mikään ei muuttunut: levylle ei kirjoiteta joka minuutti
    aika.update(m=700.0, s=5_000_670.0)
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=122))
    await hass.async_block_till_done()
    assert levy()["elossa"] == 5_000_670
    k = _lisaosa_tiedot(hass)["yhteysketju"]["katkot"]
    assert [(x["lahde"], x["kesti_s"]) for x in k] == [("koti", 9_970)]
    hass.bus.async_fire(EVENT_HOMEASSISTANT_STOP)
    await hass.async_block_till_done()
    assert levy()["hallittu"] is True
