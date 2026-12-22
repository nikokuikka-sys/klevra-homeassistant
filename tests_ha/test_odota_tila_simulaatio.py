"""⏳ `odota_tila` oikealla HA-ytimellä (#1378, Niko 20.12.2026: valot sammuivat suihkussa 5 min on-reunasta).

Automaatio kootaan lisäosan omalla `_askel`-muunnoksella ja ajetaan HA:n automaatiokomponentissa; aika siirretään testikellolla."""
import asyncio
from datetime import timedelta

import pytest
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.klevra import hallinta as H

ANTURI, VALO = "binary_sensor.kylpy_liike", "light.kylpy"
N = 5 * 60          # sammutusviive
KATTO = 7200


@pytest.fixture
async def koti(hass, freezer):
    async def kytke(kutsu):
        hass.states.async_set(VALO, "on" if kutsu.service == "turn_on" else "off")

    hass.services.async_register("light", "turn_on", kytke)
    hass.services.async_register("light", "turn_off", kytke)
    hass.states.async_set(ANTURI, "off")
    hass.states.async_set(VALO, "off")
    h = H.Hallinta(hass)
    odotus = h._askel({"laji": "odota_tila", "id": ANTURI, "on": "off", "enintaan_s": KATTO})
    viive = h._askel({"laji": "odota", "sekuntia": N})
    assert await async_setup_component(hass, "automation", {"automation": {
        "alias": "liike", "mode": "restart",
        "trigger": {"platform": "state", "entity_id": ANTURI, "to": "on"},
        "action": [{"service": "light.turn_on", "target": {"entity_id": VALO}}, odotus, viive,
                   {"service": "light.turn_off", "target": {"entity_id": VALO}}]}})
    await hass.async_block_till_done()

    async def asetu():
        for _ in range(20):
            await asyncio.sleep(0)          # EI async_block_till_done: se jäisi odottamaan `wait_template`-vaiheessa olevaa automaatiota

    class Koti:
        async def liike(self, tila):
            hass.states.async_set(ANTURI, tila)
            await asetu()

        async def kulu(self, s):
            while s > 0:                       # portaittain: yksi iso hyppy käynnistäisi seuraavan viiveen vasta hypyn lopusta
                askel = min(s, 10)
                s -= askel
                freezer.tick(timedelta(seconds=askel))
                async_fire_time_changed(hass)
                await asetu()

        def valo(self):
            return hass.states.get(VALO).state

    yield Koti()
    await hass.services.async_call("automation", "turn_off", {"entity_id": "automation.liike"}, blocking=True)


async def test_viive_lasketaan_off_hetkesta_eika_on_reunasta(koti):
    await koti.liike("on")
    await koti.kulu(3 * 60)
    await koti.liike("off")
    await koti.kulu(N - 10)
    assert koti.valo() == "on"                  # 7 min 50 s on-reunasta, alle N min off-hetkestä
    await koti.kulu(20)
    assert koti.valo() == "off"


async def test_pitka_lasnaolo_ei_sammuta(koti):
    await koti.liike("on")
    await koti.kulu(4 * N)
    assert koti.valo() == "on"
    await koti.liike("off")
    await koti.kulu(N + 10)
    assert koti.valo() == "off"


async def test_hukkunut_off_paketti_sammuttaa_katon_jalkeen(koti):
    await koti.liike("on")
    await koti.kulu(KATTO - 60)
    assert koti.valo() == "on"
    await koti.kulu(70)                          # katto täyttyi → sammutusviive alkaa
    assert koti.valo() == "on"
    await koti.kulu(N + 10)
    assert koti.valo() == "off"


async def test_uusi_liike_viiveen_aikana_aloittaa_alusta(koti):
    await koti.liike("on")
    await koti.liike("off")
    await koti.kulu(N - 60)
    await koti.liike("on")
    await koti.kulu(2 * N)
    assert koti.valo() == "on"
    await koti.liike("off")
    await koti.kulu(N + 10)
    assert koti.valo() == "off"
