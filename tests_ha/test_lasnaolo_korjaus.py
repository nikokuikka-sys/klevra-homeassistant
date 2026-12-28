"""👤 Läsnäolon puuttuva kesto oikealla HA-ytimellä ja automaatiokomponentilla: valo ei sammu heti liikkeen loputtua korjauksen jälkeen."""
import copy
from datetime import timedelta

import pytest
import yaml
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.klevra.hallinta import Hallinta

OLO, VALO = "binary_sensor.olo", "light.katto"
OMA = {"id": "1700000000000", "alias": "Käyttäjän oma", "trigger": [{"platform": "state", "entity_id": "input_boolean.x"}], "condition": [], "action": []}
VANHA = {"id": "klevra_lpolo", "alias": "Läsnäolo", "mode": "single",
         "trigger": [{"platform": "state", "entity_id": OLO, "to": "off", "for": "00:10:00"},
                     {"platform": "state", "entity_id": VALO, "to": "on", "for": "00:10:00"}],
         "condition": [{"condition": "state", "entity_id": OLO, "state": "off"}],
         "action": [{"service": "light.turn_off", "target": {"entity_id": VALO}}]}


@pytest.fixture
async def koti(hass, tmp_path, freezer):
    hass.config.config_dir = str(tmp_path)
    (tmp_path / "configuration.yaml").write_text("automation: !include automations.yaml\n")
    polku = tmp_path / "automations.yaml"
    polku.write_text(yaml.safe_dump([OMA, VANHA], allow_unicode=True))
    ajot = []
    hass.services.async_register("light", "turn_off", lambda c: ajot.append(c.data["entity_id"]))
    hass.states.async_set(OLO, "off")
    hass.states.async_set(VALO, "off")
    assert await async_setup_component(hass, "automation", {"automation": copy.deepcopy([OMA, VANHA])})
    await hass.async_block_till_done()
    yield Hallinta(hass), polku, ajot
    await hass.services.async_call("automation", "turn_off", {"entity_id": "all"}, blocking=True)
    await hass.async_block_till_done()


async def _sammutus(hass, freezer, ajot):
    """Valo ja liike alkavat, liike loppuu 9 min kohdalla → minuutti, jolla valo sammutetaan."""
    ajot.clear()
    hass.states.async_set(VALO, "off")
    hass.states.async_set(OLO, "on")
    hass.states.async_set(VALO, "on")
    await hass.async_block_till_done()
    for minuutti in range(1, 31):
        freezer.tick(timedelta(minutes=1))
        async_fire_time_changed(hass, dt_util.utcnow())
        await hass.async_block_till_done()
        if minuutti == 9:
            hass.states.async_set(OLO, "off")
            await hass.async_block_till_done()
        if ajot:
            return minuutti
    return None


async def test_korjaus_ja_peruutus_oikeassa_automaatiossa(hass, koti, freezer):
    h, polku, ajot = koti
    ok, d = await h.suorita("lasnaolo_tarkista", {})
    assert ok and [x["tunnus"] for x in d["korjattavat"]] == ["lpolo"]
    assert await _sammutus(hass, freezer, ajot) == 10
    k = [{"tunnus": x["tunnus"], "tunniste": x["tunniste"]} for x in d["korjattavat"]]
    ok, d = await h.suorita("lasnaolo_korjaa", {"vahvistettu": True, "korjattavat": k})
    assert ok and d == {"tulokset": [{"tunnus": "lpolo", "tulos": "korjattu"}], "korjattu": 1}
    rivit = yaml.safe_load(polku.read_text())
    assert rivit[0] == OMA and rivit[1]["condition"][0]["for"] == "00:09:55"
    assert await _sammutus(hass, freezer, ajot) == 19
    ok, d = await h.suorita("lasnaolo_korjaus_peru", {"vahvistettu": True, "tunnukset": ["lpolo"]})
    assert ok and d["peruttu"] == 1 and yaml.safe_load(polku.read_text()) == [OMA, VANHA]


async def test_sammutettu_automaatio_pysyy_sammutettuna(hass, koti):
    h, _polku, _ajot = koti
    eid = next(s.entity_id for s in hass.states.async_all("automation") if s.attributes.get("id") == "klevra_lpolo")
    await hass.services.async_call("automation", "turn_off", {"entity_id": eid}, blocking=True)
    _ok, d = await h.suorita("lasnaolo_tarkista", {})
    ok, d = await h.suorita("lasnaolo_korjaa", {"vahvistettu": True, "korjattavat": d["korjattavat"]})
    assert ok and d["korjattu"] == 1
    await hass.async_block_till_done()
    assert hass.states.get(eid).state == "off"
