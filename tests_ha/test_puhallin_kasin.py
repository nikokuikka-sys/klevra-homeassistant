"""Oikealla HA-ytimellä (Niko 24.12.2026): sovelluksen napin komento tunnistetaan, käsin sammutus ja hiljaisen ajan lupa näkyvät."""
import asyncio

from conftest import KOS, PUH, UUSI  # noqa: F401

from homeassistant.core import Context
from homeassistant.util.async_ import get_scheduled_timer_handles
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.klevra import komentokonteksti


async def _puhaltimet(hass):
    from custom_components.klevra.puhallin import OppivatPuhaltimet

    p = OppivatPuhaltimet(hass)
    await p.lataa()
    return p


async def test_sovelluksen_kaynnistys_ja_sammutus(hass, koti):
    p = await _puhaltimet(hass)
    await hass.services.async_call("fan", "turn_on", {"entity_id": PUH}, blocking=True, context=komentokonteksti.uusi(hass))
    await hass.async_block_till_done()
    assert p.kuvaus("kylpy")["loki"][0]["viesti"].startswith("Puhallin käynnistettiin: Klevra-sovellus")
    await hass.services.async_call("fan", "turn_off", {"entity_id": PUH}, blocking=True, context=komentokonteksti.uusi(hass))
    await hass.async_block_till_done()
    h = p.kuvaus("kylpy")["huomiot"][0]
    assert h["laji"] == "kasin_pois" and "Klevra-sovellus" in h["viesti"]
    p.lopeta()


async def test_muu_ohjaus_ei_ole_klevra(hass, koti):
    p = await _puhaltimet(hass)
    hass.states.async_set(PUH, "on", context=Context())
    await hass.async_block_till_done()
    assert "ulkopuolelta" in p.kuvaus("kylpy")["loki"][0]["viesti"]
    p.lopeta()


async def test_hiljaisena_aikana_kaynnistetty_saa_kayda(hass, koti):
    p = await _puhaltimet(hass)
    o = p.oppivat["kylpy"]
    o.aset["hiljainen_alku"], o.aset["hiljainen_loppu"] = 0.0, 1439.0
    await hass.services.async_call("fan", "turn_on", {"entity_id": PUH}, blocking=True, context=komentokonteksti.uusi(hass))
    await hass.async_block_till_done()
    p._arvioi("kylpy", ajastettu=True)
    await hass.async_block_till_done()
    assert hass.states.get(PUH).state == "on" and o.kasin_yo_asti is not None
    o.kasin_yo_asti = 1.0   # lupa käytetty
    p._arvioi("kylpy", ajastettu=True)
    await hass.async_block_till_done()
    assert hass.states.get(PUH).state == "off"
    p.lopeta()


async def test_odotus_kirjataan_kerran(hass, koti):
    p = await _puhaltimet(hass)
    o = p.oppivat["kylpy"]
    o.aset["hiljainen_alku"], o.aset["hiljainen_loppu"] = 0.0, 1439.0
    o.lokerot = [[__import__("time").time() - i * 300, 40.0] for i in range(200, 0, -1)]
    hass.states.async_set(KOS, "70", {"device_class": "humidity"})
    await hass.async_block_till_done()
    p._arvioi("kylpy", ajastettu=True)
    p._arvioi("kylpy", ajastettu=True)
    await hass.async_block_till_done()
    odotukset = [h for h in p.kuvaus("kylpy")["huomiot"] if h["laji"] == "odotti"]
    assert [h["syy"] for h in odotukset] == ["hiljainen_aika"] and hass.states.get(PUH).state == "off"
    p.lopeta()


def _kaynnin_tarkistukset():
    """Käynnissä olevan silmukan peruuttamattomat «call_later»-ajastimet, joiden työ on puhaltimen koodia. HA:n oma siivoustarkistus
    ei näe näitä joka ympäristössä, joten tämä katsoo suoraan."""
    loop = asyncio.get_running_loop()
    return [h for h in get_scheduled_timer_handles(loop) if not h.cancelled() and "call_later" in repr(h._args) and "OppivatPuhaltimet" in repr(h._args)]


async def test_purku_peruu_kaynnin_tarkistuksen(hass, koti):
    p = await _puhaltimet(hass)
    await p._ohjaa("kylpy", True)
    await hass.async_block_till_done()
    assert _kaynnin_tarkistukset()
    p.lopeta()
    assert _kaynnin_tarkistukset() == []


async def test_tarkistus_ajetaan_silmukassa_ja_uudelleenkuuntelu_sailyttaa_sen(hass, koti, freezer):
    p = await _puhaltimet(hass)
    await p._ohjaa("kylpy", True)
    await hass.async_block_till_done()
    p._kuuntele()   # asetusten muutos ei saa perua odottavaa tarkistusta
    hass.states.async_set(PUH, "off")
    await hass.async_block_till_done()
    p.oppivat["kylpy"].tila = "kay"
    freezer.tick(121)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert [r for r in p.loki["kylpy"] if r["tulos"] == "ei_kay"]
    p.lopeta()


async def test_sammutuksen_uusinta_ajetaan_silmukassa(hass, koti, freezer):
    """Ajastimen työ ajetaan HA:n silmukassa: säikeestä `async_create_task` kaatuisi eikä uutta sammutusta yritettäisi."""
    p = await _puhaltimet(hass)
    await p._ohjaa("kylpy", True)
    palvelu = hass.services.async_services_internal()["fan"]["turn_off"].job.target

    async def ei_tottele(_kutsu):
        return None
    hass.services.async_register("fan", "turn_off", ei_tottele)
    await p._ohjaa("kylpy", False)
    hass.services.async_register("fan", "turn_off", palvelu)
    await hass.async_block_till_done()
    p.oppivat["kylpy"].tila = "odottaa"
    freezer.tick(121)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert [r for r in p.loki["kylpy"] if r["tulos"] == "ei_pysahtynyt"]
    assert hass.states.get(PUH).state == "off"   # uusinta meni perille
    p.lopeta()


def test_jumiin_jaanyt_kuuma_lukema_on_puuttuva():
    """Anturi näyttää olevan paikalla, mutta sama kuuma lukema on vanha. Viileän huoneen vakaa lukema kelpaa vanhanakin."""
    import time
    from datetime import datetime, timedelta, timezone
    from types import SimpleNamespace as N

    from custom_components.klevra.puhallin import _lampo

    def st(c, tuntia):
        return N(state=str(c), last_reported=datetime.fromtimestamp(time.time(), timezone.utc) - timedelta(hours=tuntia))
    assert (_lampo(st(80, 5), 70), _lampo(st(80, 7), 70), _lampo(st(22, 70), 70), _lampo(st("unavailable", 0), 70), _lampo(None, 70)) == (80, None, 22, None, None)
    assert _lampo(N(state="80"), 70) == 80


async def test_kadonnut_loylyanturi_paattaa_saunatilan_kodissa(hass, koti, freezer):
    p = await _puhaltimet(hass)
    pid = next(iter(p.data))
    p.data[pid]["sauna_lampo"] = "sensor.loyly"
    o = p.oppivat[pid]
    o.viimeisin = 50.0
    hass.states.async_set("sensor.loyly", "80")
    p._arvioi(pid, ajastettu=True)
    assert o.tila == "sauna"
    hass.states.async_set("sensor.loyly", "unavailable")
    p._arvioi(pid, ajastettu=True)
    freezer.tick(29 * 60)
    p._arvioi(pid, ajastettu=True)
    assert o.tila == "sauna"
    freezer.tick(2 * 60)
    p._arvioi(pid, ajastettu=True)
    assert o.tila == "kuivaus"
    p.lopeta()
