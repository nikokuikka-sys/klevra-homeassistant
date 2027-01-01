"""🧺 Kodinkoneen kertakäynnistys oikealla HA-ytimellä: laukaisun aika säilyy automaatioiden uudelleenlatauksen yli, vaikka automaation hetki vaihtuu.
Siihen nojaa ilmoitus «Kone ei käynnistynyt»: ilman tätä käynnistynyt kone näyttäisi käynnistymättömältä."""
from datetime import timedelta
from unittest.mock import patch

from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_fire_time_changed, async_mock_service

from custom_components.klevra import koneajastus as K
from custom_components.klevra.hallinta import Hallinta


async def test_laukaisun_aika_sailyy_latauksen_yli(hass, freezer):
    await hass.config.async_set_time_zone("Europe/Helsinki")
    freezer.move_to("2026-12-15T12:00:30+00:00")
    painallukset = async_mock_service(hass, "button", "press")
    h = Hallinta(hass)
    nyt = dt_util.utcnow().timestamp()
    eka, toka = (K.paketti({"tunnus": "kpesu", "nimi": "Pesu", "entiteetti": "button.pesu_start", "alku": nyt // 3600 * 3600 + n * 3600}) for n in (1, 5))
    assert await async_setup_component(hass, "automation", {"automation": [h._automaatio_yaml(eka)]})
    await hass.async_block_till_done()
    assert h._kone_ajettu(eka) is False
    freezer.move_to("2026-12-15T13:00:01+00:00")
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()
    assert len(painallukset) == 1 and h._kone_ajettu(eka) is True
    for rivi in (toka, eka):                                              # molempiin suuntiin vaihtunut sisältö
        with patch("homeassistant.config.async_hass_config_yaml", return_value={"automation": [h._automaatio_yaml(rivi)]}):
            await h._lataa_automaatiot()
            await hass.async_block_till_done()
        assert h._kone_ajettu(eka) is True
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(minutes=5))
    await hass.async_block_till_done()
    assert len(painallukset) == 1                                         # menneen hetken lataus ei käynnistä uudelleen
