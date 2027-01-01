"""❄️ HALLINTA 126 oikealla HA-ytimellä ja OIKEALLA automaatiokomponentilla: vahti kirjoitetaan, luetaan takaisin ja se ohjaa laitteita ilman lisäosaa."""
import copy
from datetime import timedelta

import pytest
import yaml
from homeassistant.exceptions import HomeAssistantError
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.klevra.hallinta import Hallinta, Hylatty
from custom_components.klevra.vahtiautomaatio_ha import VAHTI_AVAIN, VahtiAutomaatiot

OMA = {"id": "1700000000000", "alias": "Käyttäjän oma", "trigger": [{"platform": "state", "entity_id": "input_boolean.x"}], "condition": [], "action": []}
PAKKAS = {"anturi": "sensor.ulko", "alle": 2, "yli": 5, "suunta": "ala", "laitteet": ["switch.kaapeli"]}
KOSTEUS = {"anturi": "sensor.kosteus", "alle": 55, "yli": 70, "suunta": "yla", "laitteet": ["switch.puhallin"]}
ON, OFF = ("turn_on", "switch.kaapeli"), ("turn_off", "switch.kaapeli")


def v(*saannot, **kw):
    return {"id": 7, "nimi": "Pakkasvahti", "saannot": list(saannot) or [PAKKAS], **kw}


class Koti:
    def __init__(self, hass, tmp_path, freezer):
        self.hass, self.polku, self.freezer, self.ajot, self.rikki = hass, tmp_path / "automations.yaml", freezer, [], set()

    def tiedosto(self):
        return yaml.safe_load(self.polku.read_text()) or []

    async def ha_muokkaa(self, muutos):
        rivit = self.tiedosto()
        muutos(rivit)
        self.polku.write_text(yaml.safe_dump(rivit))
        await self.hass.services.async_call("automation", "reload", blocking=True)
        await self.hass.async_block_till_done()

    async def tee(self, nimi, tiedot=None):
        r = await getattr(self.h, "_" + nimi)(tiedot or {})
        await self.hass.async_block_till_done()
        return r

    async def rivi(self, i="7"):
        return next((x for x in (await self.tee("vahdit"))["vahdit"] if x["id"] == i), None)

    async def lukema(self, arvo, eid="sensor.ulko"):
        self.hass.states.async_set(eid, str(arvo))
        await self.hass.async_block_till_done()

    async def kulu(self, minuutteja):
        for _ in range(minuutteja):
            self.freezer.tick(timedelta(minutes=1))
            async_fire_time_changed(self.hass, dt_util.utcnow())
            await self.hass.async_block_till_done()


@pytest.fixture
async def koti(hass, tmp_path, freezer):
    freezer.move_to("2026-12-23T03:01:00+00:00")
    hass.config.config_dir = str(tmp_path)
    (tmp_path / "configuration.yaml").write_text("automation: !include automations.yaml\n")
    o = Koti(hass, tmp_path, freezer)
    o.polku.write_text(yaml.safe_dump([OMA], allow_unicode=True))
    assert await async_setup_component(hass, "automation", {"automation": [copy.deepcopy(OMA)]})   # HA muuttaa annettua sanakirjaa

    def palvelu(p):
        def f(c):
            for e in [c.data["entity_id"]] if isinstance(c.data["entity_id"], str) else c.data["entity_id"]:
                if e in o.rikki:
                    raise HomeAssistantError("laite ei vastaa")
                o.ajot.append((p, e))
        return f

    for p in ("turn_on", "turn_off"):
        hass.services.async_register("switch", p, palvelu(p))
    o.vahdit = hass.data[VAHTI_AVAIN] = VahtiAutomaatiot(hass)
    await o.vahdit.aloita()
    o.h = Hallinta(hass)
    await hass.async_block_till_done()
    yield o
    o.vahdit.lopeta()
    await hass.services.async_call("automation", "turn_off", {"entity_id": "all"}, blocking=True)
    await hass.async_block_till_done()


async def test_kirjoitus_luetaan_takaisin_ja_rajat_ohjaavat(koti):
    await koti.lukema(10)
    x = (await koti.tee("vahti_kirjoita", v()))["vahti"]
    assert x["paalla"] is True and not x["muokattu"] and x["entity_id"] == "automation.pakkasvahti" and x["saannot"][0]["alle"] == 2
    assert koti.tiedosto()[0]["alias"] == "Käyttäjän oma" and koti.ajot == []
    await koti.lukema(4)
    assert koti.ajot == []                                                   # rajojen välissä ei tehdä mitään
    await koti.lukema(1)
    assert koti.ajot == [ON]
    await koti.lukema(3)
    assert koti.ajot == [ON]
    await koti.lukema(6)
    assert koti.ajot == [ON, OFF]


async def test_kosteusvahti_kaynnistyy_ylarajasta(koti):
    await koti.lukema(60, "sensor.kosteus")
    await koti.tee("vahti_kirjoita", v(KOSTEUS))
    await koti.lukema(80, "sensor.kosteus")
    await koti.lukema(50, "sensor.kosteus")
    assert koti.ajot == [("turn_on", "switch.puhallin"), ("turn_off", "switch.puhallin")]


async def test_jo_rajan_alla_luotu_kaynnistyy(koti):
    await koti.lukema(-3)
    await koti.tee("vahti_kirjoita", v(aja_heti=True))
    assert koti.ajot == [ON]


async def test_siirrossa_ei_kaskya_heti_mutta_tarkistus_30_min_sisalla(koti):
    await koti.lukema(-3)
    await koti.tee("vahti_kirjoita", v())
    assert koti.ajot == []                                                   # palvelin on juuri tehnyt tämän tarkistuksen
    await koti.kulu(30)
    assert koti.ajot == [ON]


async def test_ilman_lisaosaa_toimii(koti):
    await koti.lukema(10)
    await koti.tee("vahti_kirjoita", v())
    koti.vahdit.lopeta()
    koti.hass.data.pop(VAHTI_AVAIN)
    await koti.lukema(-1)
    assert koti.ajot == [ON]


async def test_ilman_lukemaa_ei_kosketa_ja_paluu_toimii(koti):
    await koti.tee("vahti_kirjoita", v(aja_heti=True))                       # anturia ei ole vielä olemassa
    for tila in ("unavailable", "unknown"):
        await koti.lukema(tila)
        await koti.kulu(31)
    assert koti.ajot == []
    await koti.lukema(-3)
    assert koti.ajot == [ON]


async def test_viallinen_laite_ei_esta_muita(koti):
    koti.rikki.add("switch.rikki")
    await koti.lukema(10)
    await koti.tee("vahti_kirjoita", v({**PAKKAS, "laitteet": ["switch.rikki", "switch.kaapeli"]}))
    await koti.lukema(-3)
    assert koti.ajot == [ON]


async def test_pois_paalta_ei_ohjaa_ja_kytkin_nakyy(koti):
    await koti.lukema(-3)
    assert (await koti.tee("vahti_kirjoita", v(paalla=False, aja_heti=True)))["vahti"]["paalla"] is False
    await koti.kulu(31)
    assert koti.ajot == []
    assert (await koti.tee("vahti_kytke", {"id": 7, "paalla": True}))["vahti"]["paalla"] is True
    assert koti.ajot == [ON]                                                 # raja on jo ylittynyt: tarkistetaan heti
    await koti.hass.services.async_call("automation", "turn_off", {"entity_id": "automation.pakkasvahti"}, blocking=True)
    await koti.hass.async_block_till_done()
    assert (await koti.rivi())["paalla"] is False and koti.vahdit.havaintoon()["vahdit"][0]["paalla"] is False


async def test_ha_ssa_muutettu_raja_nakyy_ja_vanha_muokkaus_hylataan(koti):
    x = (await koti.tee("vahti_kirjoita", v()))["vahti"]

    def muuta(r):
        r[1]["trigger"][0]["below"] = r[1]["action"][0]["choose"][0]["conditions"][0]["below"] = 0

    await koti.ha_muokkaa(muuta)
    y = koti.vahdit.havaintoon()["vahdit"][0]
    assert y["saannot"][0]["alle"] == 0 and not y["muokattu"]
    with pytest.raises(Hylatty, match="muuttunut_home_assistantissa"):
        await koti.tee("vahti_kirjoita", v(odotettu=x["tunniste"]))
    assert (await koti.rivi())["saannot"][0]["alle"] == 0


async def test_muokattua_ei_ylikirjoiteta_mutta_sen_voi_kytkea(koti):
    await koti.tee("vahti_kirjoita", v())
    await koti.ha_muokkaa(lambda r: r[1].update(condition=[{"condition": "state", "entity_id": "person.a", "state": "home"}]))
    with pytest.raises(Hylatty, match="muokattu_home_assistantissa"):
        await koti.tee("vahti_kirjoita", v())
    assert koti.tiedosto()[1]["condition"] and (await koti.tee("vahti_kytke", {"id": 7, "paalla": False}))["vahti"]["paalla"] is False
    assert (await koti.tee("vahti_kirjoita", v(korvaa_muokattu=True)))["vahti"]["muokattu"] is False


async def test_epaonnistunut_kirjoitus_palauttaa_vanhan(koti, monkeypatch):
    await koti.lukema(10)
    await koti.tee("vahti_kirjoita", v())
    ennen = koti.tiedosto()

    async def odota(_ehto):
        return False

    monkeypatch.setattr(koti.vahdit, "_odota", odota)
    with pytest.raises(Hylatty, match="automaatio_ei_latautunut"):
        await koti.tee("vahti_kirjoita", v({**PAKKAS, "alle": -10, "yli": -5}))
    monkeypatch.undo()
    assert koti.tiedosto() == ennen
    await koti.lukema(1)
    assert koti.ajot == [ON]                                                 # vanha raja on yhä voimassa


async def test_saannon_poisto_ja_koko_vahdin_poisto(koti):
    x = (await koti.tee("vahti_kirjoita", v(PAKKAS, KOSTEUS)))["vahti"]
    assert len(x["saannot"]) == 2 and len(koti.tiedosto()) == 3
    assert len((await koti.tee("vahti_kirjoita", v()))["vahti"]["saannot"]) == 1 and len(koti.tiedosto()) == 2
    await koti.tee("vahti_poista", {"id": 7})
    assert koti.tiedosto() == [OMA] and await koti.rivi() is None and not [s for s in koti.hass.states.async_all("automation") if "vahti" in s.entity_id]


async def test_toisen_vahdin_ja_automaatiolistan_rauha(koti):
    await koti.tee("vahti_kirjoita", v())
    await koti.tee("vahti_kirjoita", v(KOSTEUS, id=71, nimi="Puhallin"))
    await koti.tee("vahti_poista", {"id": 7})
    assert await koti.rivi("71") and (await koti.tee("automaatiot"))["klevran"] == []


async def test_lista_ei_kulje_jokaisessa_havainnossa(koti):
    await koti.tee("vahti_kirjoita", v())
    assert koti.vahdit.havaintoon()
    koti.vahdit._muuttui -= 3600
    assert koti.vahdit.havaintoon() is None


async def test_lista_kertoo_laitteen_joka_ei_totellut(koti):
    """1.1.2027: epäonnistunut laitekutsu (esim. valmistajan pilvi alhaalla) näkyy kodin listassa, josta palvelin kertoo omistajalle."""
    await koti.lukema(-3)
    await koti.tee("vahti_kirjoita", v(aja_heti=True))
    assert koti.ajot == [ON]                                                 # automaatio kutsui laitetta, mutta tynkä ei vaihda tilaa
    koti.hass.states.async_set("switch.kaapeli", "off")
    assert (await koti.rivi())["viat"] == [{"laite": "switch.kaapeli", "syy": "vaara_tila"}]
    assert koti.vahdit.havaintoon()["vahdit"][0]["viat"] == [{"laite": "switch.kaapeli", "syy": "vaara_tila"}]
    koti.hass.states.async_set("switch.kaapeli", "unavailable")
    assert (await koti.rivi())["viat"] == [{"laite": "switch.kaapeli", "syy": "ei_vastaa"}]
    koti.hass.states.async_set("switch.kaapeli", "on")
    assert (await koti.rivi())["viat"] == []
    await koti.lukema(3)                                                     # rajojen välissä: ei odotusta
    koti.hass.states.async_set("switch.kaapeli", "off")
    assert (await koti.rivi())["viat"] == []
