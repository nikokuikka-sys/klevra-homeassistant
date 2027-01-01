"""🧺 Kodinkoneen kertakäynnistys oikealla HA-ytimellä: laukaisun aika säilyy automaatioiden uudelleenlatauksen yli, vaikka automaation hetki vaihtuu.
Siihen nojaa ilmoitus «Kone ei käynnistynyt»: ilman tätä käynnistynyt kone näyttäisi käynnistymättömältä."""
from datetime import datetime, timedelta
from unittest.mock import patch

import pytest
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


@pytest.mark.parametrize("paiva", ["2027-01-01", "2027-07-01", "2027-03-28", "2027-10-31"])
async def test_jokainen_tunti_kaynnistaa_kerran_ja_oikealla_hetkella(hass, freezer, paiva):
    """🔴 Vuorokauden jokainen tunti, myös keskiyö ja kellonsiirto: painallus tulee kerran ja täsmälleen laskettuna hetkenä. Ilman ehtoa klo 3 laukesi 31.10. kahdesti."""
    await hass.config.async_set_time_zone("Europe/Helsinki")
    alku = int(datetime.fromisoformat(paiva).replace(tzinfo=K.HKI).timestamp())
    freezer.move_to(dt_util.utc_from_timestamp(alku - 1800))
    painallukset, h, hetket = {}, Hallinta(hass), {}
    hass.services.async_register("button", "press", lambda c: painallukset.setdefault(c.data["entity_id"][0], []).append(int(dt_util.utcnow().timestamp())))
    for n in range(26):
        hetket[f"button.b{n}"] = K.ikkuna({alku + n * 3600: 1.0}, 60, alku - 1800, alku + 40 * 3600)["alku"]
    rivit = [h._automaatio_yaml(K.paketti({"tunnus": f"k{e[8:]}", "nimi": e, "entiteetti": e, "alku": a})) for e, a in hetket.items()]
    assert await async_setup_component(hass, "automation", {"automation": rivit})
    await hass.async_block_till_done()
    for _ in range(52 * 6):                                                # kaksi vuorokautta 10 min välein: kerta ei toistu seuraavana päivänä
        freezer.tick(timedelta(minutes=10))
        async_fire_time_changed(hass, dt_util.utcnow())
        await hass.async_block_till_done()
    assert painallukset == {e: [a] for e, a in hetket.items()}


@pytest.mark.parametrize("paiva, kellot, alusta_h, odotus", [
    ("2027-10-31", ["03:20", "18:00"], 0, ["03:20+0300", "18:00+0200"]), ("2027-10-31", ["03:20", "18:00"], 3.5, ["03:20+0200", "18:00+0200"]), ("2027-10-31", ["03:10", "03:50"], 3.5, ["03:50+0300", "03:10+0200"]),
    ("2027-10-31", ["03:20"], 3.5, ["03:20+0200"]), ("2027-03-28", ["03:30"], 0, ["04:00+0300"]), ("2027-03-28", ["03:30", "04:00", "18:00"], 0, ["04:00+0300", "18:00+0300"])])
async def test_kerta_ajastus_kellonsiirtopaivana(hass, freezer, paiva, kellot, alusta_h, odotus):
    """🔴 Käyttäjän kerta-ajastus: jokainen kellonaika laukeaa täsmälleen kerran, myös kun samassa ajastuksessa on muita aikoja. `alusta_h` = tallennushetki tunteina keskiyöstä."""
    await hass.config.async_set_time_zone("Europe/Helsinki")
    nyt = int(datetime.fromisoformat(paiva).replace(tzinfo=K.HKI).timestamp() + alusta_h * 3600)
    freezer.move_to(dt_util.utc_from_timestamp(nyt))
    ajot = []
    hass.services.async_register("button", "press", lambda c: ajot.append(dt_util.now().strftime("%H:%M%z")))
    rivi = Hallinta(hass)._automaatio_yaml({"tunnus": "kx", "nimi": "Kerta", "paiva": paiva, "laukaisimet": [{"laji": "kello", "kello": k} for k in kellot], "nyt": nyt,
                                            "toiminnot": [{"entity_id": "button.x", "palvelu": "button.press", "data": {}}]})
    assert await async_setup_component(hass, "automation", {"automation": [rivi]})
    await hass.async_block_till_done()
    for _ in range(40 * 6):
        freezer.tick(timedelta(minutes=10))
        async_fire_time_changed(hass, dt_util.utcnow())
        await hass.async_block_till_done()
    assert ajot == odotus
