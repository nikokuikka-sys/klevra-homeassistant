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


def _otsake(sekunnit):
    from email.utils import formatdate

    return formatdate(sekunnit, usegmt=True)


@pytest.fixture
def aika(hass, monkeypatch):
    """Laitteen kello ja käynnissäoloaika. Laitteen kello on 20 minuuttia jäljessä, kuten sähkökatkon jälkeen."""
    a = {"m": 30.0, "oikea": 1_800_000_000.0, "ero": 1200.0}
    monkeypatch.setattr(yhteysketju.time, "monotonic", lambda: a["m"])
    monkeypatch.setattr(yhteysketju.time, "time", lambda: a["oikea"] - a["ero"])
    a["kulje"] = lambda s: a.update(m=a["m"] + s, oikea=a["oikea"] + s)
    return a


async def _minuutti(hass, n):
    from homeassistant.util import dt as dt_util
    from pytest_homeassistant_custom_component.common import async_fire_time_changed

    async_fire_time_changed(hass, dt_util.utc_from_timestamp(yhteysketju.time.time() + 61 * n))
    await hass.async_block_till_done()


def _levylla(hass_storage, **d):
    hass_storage["klevra.yhteysketju"] = {"version": 1, "key": "klevra.yhteysketju", "data": {"elossa": 1_799_990_000, "hallittu": False, "rivit": [], **d}}


def _virta(hass):
    return [(x["alkoi_s"], x["kesti_s"]) for x in (_lisaosa_tiedot(hass).get("yhteysketju") or {}).get("katkot", []) if x["lahde"] == "koti"]


async def _kaynnista(hass):
    e = MockConfigEntry(domain="klevra", data={})
    e.add_to_hass(hass)
    await yhteysketju.kaynnista(hass, e)
    return e


async def test_sahkokatko_kerrotaan_oikealla_ajalla_kun_palvelin_vastaa(hass, reititin, hass_storage, aika):
    _levylla(hass_storage)
    await _kaynnista(hass)
    def levy():
        return hass_storage["klevra.yhteysketju"]["data"]
    assert levy()["elossa"] is None and [r["lahde"] for r in levy()["rivit"]] == ["koti"]      # kelloon ei vielä luoteta
    aika["kulje"](3000)      # netti on yhä poikki
    await _minuutti(hass, 1)
    assert _virta(hass) == [] and [r["lahde"] for r in levy()["rivit"]] == ["koti"]
    yhteysketju.kello(hass, "ei aika")
    yhteysketju.kello(hass, None)
    assert _virta(hass) == []
    yhteysketju.kello(hass, _otsake(aika["oikea"]))
    assert _virta(hass) == [(13_000, 9_970)]
    aika["ero"] = 0.0      # laitteen kello korjautuu netistä: ajat eivät siirry
    yhteysketju.kello(hass, "Thu, 01 Jan 1970 00:00:00 GMT")
    await _minuutti(hass, 2)
    assert levy()["elossa"] == 1_800_003_000 and _virta(hass) == [(13_000, 9_970)]
    aika["kulje"](60)
    await _minuutti(hass, 3)
    assert levy()["elossa"] == 1_800_003_000      # mikään ei muuttunut: levylle ei kirjoiteta joka minuutti
    aika["kulje"](300)
    await _minuutti(hass, 4)
    assert levy()["elossa"] == 1_800_003_360


async def test_uudelleenlataus_ei_ole_sahkokatko(hass, reititin, hass_storage, aika):
    """Katselmus 2.1.2027: asetuksen muutos alle 15 minuuttia laitteen käynnistyksestä."""
    _levylla(hass_storage, hallittu=True)
    e = await _kaynnista(hass)
    yhteysketju.kello(hass, _otsake(aika["oikea"]))
    hass.states.async_set(reititin["wan_status"], "off", {})
    _lisaosa_tiedot(hass)
    await _minuutti(hass, 1)
    assert hass_storage["klevra.yhteysketju"]["data"]["elossa"] == 1_800_000_000
    await e._async_process_on_unload(hass)
    aika["kulje"](270)
    await _kaynnista(hass)
    k = _lisaosa_tiedot(hass)["yhteysketju"]["katkot"]
    assert [(x["lahde"], x["alkoi_s"], x["kesti_s"]) for x in k] == [("reititin", 270, None)]      # kesken oleva katko jatkuu samana


async def test_hallittu_sammutus_jaa_viimeiseksi_merkiksi(hass, reititin, hass_storage, aika):
    from homeassistant.const import EVENT_HOMEASSISTANT_STOP

    _levylla(hass_storage)
    await _kaynnista(hass)
    yhteysketju.kello(hass, _otsake(aika["oikea"]))
    hass.bus.async_fire(EVENT_HOMEASSISTANT_STOP)
    await hass.async_block_till_done()
    hass.states.async_set(reititin["wan_status"], "off", {})
    aika["kulje"](400)
    await _minuutti(hass, 1)
    assert hass_storage["klevra.yhteysketju"]["data"]["hallittu"] is True


async def test_kirjan_virhe_ei_esta_kaynnistysta(hass, monkeypatch):
    monkeypatch.setattr("homeassistant.helpers.storage.Store.__init__", lambda *a, **k: (_ for _ in ()).throw(OSError("levy")))
    await _kaynnista(hass)


async def test_palvelimen_vastaus_antaa_ajan(hass, aika):
    """Oikea `_posti`: Date-otsake luetaan vastauksesta, ja vastaus ilman otsakkeita kelpaa."""
    from types import SimpleNamespace as ns

    hass.data[yhteysketju.AVAIN] = k = yhteysketju.Ketju()
    silta = Klevrasilta(hass, "a" * 64, "https://x.invalid", [])
    vastaukset = [ns(status=200), ns(status=200, headers={"Date": _otsake(aika["oikea"])})]

    async def post(*a, **kw):
        return vastaukset.pop(0)
    silta._pikaistunto = lambda: ns(post=post)
    await silta._posti({}, 5)
    assert k.ero is None
    await silta._posti({}, 5)
    assert k.ero == aika["oikea"] - aika["m"]


async def test_laitteen_kello_korjautuu_ennen_raporttia(hass, reititin, hass_storage, aika):
    """Katselmus 2.1.2027: netti ja laitteen kello palaavat samaan aikaan."""
    _levylla(hass_storage)
    await _kaynnista(hass)
    aika["kulje"](3000)
    yhteysketju.kello(hass, _otsake(aika["oikea"]))
    aika["ero"] = 0.0
    assert _virta(hass) == [(13_000, 9_970)]


async def test_home_assistantin_kaatuminen_ei_ole_sahkokatko(hass, reititin, hass_storage, aika):
    """Laite käynnistyi 300 s sitten ja oli elossa vielä 100 s sitten: virta ei katkennut."""
    aika["m"] = 300.0
    _levylla(hass_storage, elossa=1_799_999_900)
    await _kaynnista(hass)
    yhteysketju.kello(hass, _otsake(aika["oikea"]))
    assert _virta(hass) == []
    await _minuutti(hass, 1)
    assert hass_storage["klevra.yhteysketju"]["data"]["rivit"] == []
