"""Oikealla HA-ytimellä (Niko 25.12.2026): saunan alku tallentuu heti, jotta sähkökatkon jälkeen kuivaus ajetaan."""
from custom_components.klevra.puhallin import OppivatPuhaltimet


async def test_saunan_alku_talteen_heti(hass, hass_storage):
    hass.states.async_set("sensor.kosteus", "45")
    hass.states.async_set("sensor.loyly", "25")
    hass.states.async_set("fan.kylpy", "off")
    p = OppivatPuhaltimet(hass)
    await p.lataa()
    await p.aseta({"nimi": "Kylpy", "puhallin": "fan.kylpy", "kosteus": "sensor.kosteus", "sauna_lampo": "sensor.loyly"})
    await hass.async_block_till_done()
    hass.states.async_set("sensor.loyly", "90")
    await hass.async_block_till_done()
    (r,) = hass_storage["klevra.puhaltimet"]["data"]["puhaltimet"].values()
    assert r["tila"]["tila"] == "sauna" and r["tila"]["sauna_l"] == 90
    p.lopeta()
