"""🌡 Laitteen mittarit aidossa Home Assistantissa: päällä itsestään, anturit diagnostiikkaa eikä Klevran laitteita, vika ei näy sillassa."""
import asyncio
from datetime import timedelta
from types import SimpleNamespace

from conftest import UUSI, Vastaus
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
import pytest
from pytest_homeassistant_custom_component.common import async_fire_time_changed
from test_kaksi_merkintaa import kaynnista, tausta

from custom_components.klevra import DOMAIN, laitemittari as L

LUVUT = {"lampo_c": 61.5, "levy_vapaa_pros": 40, "levy_vapaa_gt": 12.0, "muisti_pros": 55, "malli": "Raspberry Pi 4 Model B", "alijannite": False}
NIMET = {"sensor.home_assistant_laitteen_lampotila": "61.5", "sensor.home_assistant_laitteen_vapaa_levytila": "40", "sensor.home_assistant_laitteen_muistin_kaytto": "55"}


@pytest.fixture
def luvut(monkeypatch):
    l = dict(LUVUT)
    monkeypatch.setattr(L.Laitemittari.__init__, "__defaults__", (None, None, lambda _k: dict(l), L.time.time))
    return l


async def valmis(hass):
    await tausta(hass)
    await hass.async_block_till_done(wait_background_tasks=False)


async def minuutti(hass, n=1, ehto=None):
    """Seuraava luku. `ehto`: odotetaan sitä, koska luku valmistuu taustalla omaan tahtiinsa."""
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=61 * n))
    await valmis(hass)
    for _ in range(300):
        if ehto is None or ehto():
            return
        await asyncio.sleep(0.02)
    raise AssertionError("ehto ei täyttynyt 6 s:ssa")


def tila(hass, arvo, eid="sensor.home_assistant_laitteen_lampotila"):
    return lambda: (hass.states.get(eid) or SimpleNamespace(state=None)).state == arvo


async def test_paalla_itsestaan_ja_vain_diagnostiikkaa(hass, palvelin, koti, pika, luvut):
    e, = await kaynnista(hass, UUSI)
    await minuutti(hass, ehto=tila(hass, "61.5"))
    rek = er.async_get(hass)
    for eid, arvo in NIMET.items():
        assert hass.states.get(eid).state == arvo and rek.async_get(eid).entity_category == "diagnostic" and rek.async_get(eid).disabled_by is None
        assert hass.states.get(eid).attributes["state_class"] == "measurement"
    silta = hass.data[DOMAIN][e.entry_id]
    assert not [h for h in silta._kerää() if "home_assistant_laitteen" in str(h)] and not silta._jaettu("sensor.home_assistant_laitteen_lampotila")
    assert hass.data[L.AVAIN].lahteva("testi")["laite"]["malli"] == "Raspberry Pi 4 Model B"


async def test_puuttuva_lukema_ei_tee_anturia(hass, palvelin, koti, pika, luvut):
    luvut.pop("lampo_c")
    await kaynnista(hass, UUSI)
    await minuutti(hass, ehto=tila(hass, "55", "sensor.home_assistant_laitteen_muistin_kaytto"))
    assert hass.states.get("sensor.home_assistant_laitteen_lampotila") is None and hass.states.get("sensor.home_assistant_laitteen_muistin_kaytto").state == "55"


async def test_palvelimelle_kerran_ja_etapysaytys(hass, palvelin, koti, pika, luvut, monkeypatch):
    e, = await kaynnista(hass, UUSI)
    await minuutti(hass, ehto=tila(hass, "61.5"))
    silta, m = hass.data[DOMAIN][e.entry_id], hass.data[L.AVAIN]
    await hass.data["klevra_yhteysmittari"]._paivita_linkki()
    pika.rungot.clear()
    m._lahetetty.clear()
    for _ in range(3):
        await silta._laheta_kuva()
    lahti = [r["lisaosa"]["yhteysmittari"] for r in pika.rungot if "yhteysmittari" in r["lisaosa"]]
    assert len(pika.rungot) == 3 and len(lahti) == 1 and lahti[0]["laite"]["lampo_c"] == 61.5
    alkup = Vastaus.json

    async def pois(self):
        return {**await alkup(self), "mittarit_pois": True}

    monkeypatch.setattr(Vastaus, "json", pois)
    await silta._laheta_kuva()
    await minuutti(hass, 2, tila(hass, "unavailable"))
    assert m.arvot == {} and hass.states.get("sensor.home_assistant_laitteen_lampotila").state == "unavailable" and hass.data["klevra_yhteysmittari"].pois
    monkeypatch.setattr(Vastaus, "json", alkup)
    await silta._laheta_kuva()
    await minuutti(hass, 3, tila(hass, "61.5"))
    assert hass.states.get("sensor.home_assistant_laitteen_lampotila").state == "61.5" and not hass.data["klevra_yhteysmittari"].pois


async def test_epaonnistunut_kutsu_lahettaa_luvut_uudelleen(hass, palvelin, koti, pika, luvut):
    e, = await kaynnista(hass, UUSI)
    await minuutti(hass, ehto=tila(hass, "61.5"))
    silta, m = hass.data[DOMAIN][e.entry_id], hass.data[L.AVAIN]
    m._lahetetty.clear()
    palvelin.tilat[UUSI] = "verkko"
    with pytest.raises(OSError):
        await silta._laheta_kuva()
    palvelin.tilat[UUSI] = 200
    pika.rungot.clear()
    await silta._laheta_kuva()
    assert pika.rungot[-1]["lisaosa"]["yhteysmittari"]["laite"]["lampo_c"] == 61.5


@pytest.mark.parametrize("rikki", ["kaynnista", "kierros", "lahteva", "aseta_pois"])
async def test_mittarin_vika_ei_nay_sillassa(hass, palvelin, koti, pika, luvut, monkeypatch, caplog, rikki):
    def virhe(*_a, **_k):
        raise RuntimeError("mittari rikki")

    monkeypatch.setattr(L if rikki == "kaynnista" else L.Laitemittari, rikki, virhe)
    e, = await kaynnista(hass, UUSI)
    await minuutti(hass)
    await hass.data[DOMAIN][e.entry_id]._laheta_kuva()
    assert [r for r in pika.rungot if r.get("odota_s")] and "yhteysvirhe" not in caplog.text


async def test_uudelleenlataus_ja_purku(hass, palvelin, koti, pika, luvut):
    e, = await kaynnista(hass, UUSI)
    eka = hass.data[L.AVAIN]
    await hass.config_entries.async_reload(e.entry_id)
    await minuutti(hass, ehto=tila(hass, "61.5"))
    assert hass.data[L.AVAIN] is not eka and eka._purut == [] and hass.states.get("sensor.home_assistant_laitteen_lampotila").state == "61.5"
    await hass.config_entries.async_unload(e.entry_id)
    assert L.AVAIN not in hass.data


async def test_anturit_eivat_vuoda_klevraan_poissa_tilassa(hass, palvelin, koti, pika, luvut):
    """Etäpysäytys ja Home Assistantin käynnistys: lisäattribuutit puuttuvat, joten tunnistus tulee rekisteristä."""
    e, = await kaynnista(hass, UUSI)
    await minuutti(hass, ehto=tila(hass, "61.5"))
    silta, eid = hass.data[DOMAIN][e.entry_id], "sensor.home_assistant_laitteen_lampotila"
    skene = er.async_get(hass).async_get_or_create("sensor", "klevra", "klevra_tilanteen_ajastus_7", suggested_object_id="ilta_ajastus", config_entry=e)
    muu = er.async_get(hass).async_get_or_create("sensor", "klevra", "klevra_puhallin_1", suggested_object_id="klevra_oma", config_entry=e)
    hass.data[L.AVAIN].aseta_pois(True)
    await hass.async_block_till_done()
    assert hass.states.get(eid).state == "unavailable" and "klevra_mittari" not in hass.states.get(eid).attributes
    for x in (skene.entity_id, muu.entity_id):
        hass.states.async_set(x, "unavailable", {"restored": True, "device_class": "temperature"})
    lahtevat = {h.get("entiteetti") for h in silta._kerää()}
    assert not lahtevat & {eid, skene.entity_id} and muu.entity_id in lahtevat
    assert not silta._jaettu(eid) and not silta._jaettu(skene.entity_id) and silta._jaettu(muu.entity_id)
    await hass.config_entries.async_unload(e.entry_id)
    for x in list(NIMET):
        hass.states.async_remove(x)
    er.async_get(hass).async_get(eid).write_unavailable_state(hass)
    assert hass.states.get(eid).attributes.get("restored") and not silta._jaettu(eid) and eid not in {h.get("entiteetti") for h in silta._kerää()}
