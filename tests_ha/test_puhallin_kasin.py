"""Oikealla HA-ytimellä (Niko 24.12.2026): sovelluksen napin komento tunnistetaan, käsin sammutus ja hiljaisen ajan lupa näkyvät."""
from conftest import KOS, PUH, UUSI  # noqa: F401

from homeassistant.core import Context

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
