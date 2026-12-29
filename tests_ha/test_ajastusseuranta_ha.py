"""🕘 Ajastusten seuranta oikealla Home Assistantin ytimellä ja automaatiokomponentilla: kello → automaatio → palvelu → laite. Keksityt laitteet."""
import asyncio
import json
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
import yaml
from homeassistant.core import Context, CoreState
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import area_registry as ar, entity_registry as er
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed

from custom_components.klevra import ajastusseuranta as A, ajastusseuranta_ha as AH, suojatut
from custom_components.klevra.hallinta import Hallinta, Hylatty

VV = ZoneInfo("Europe/Helsinki")
ETU, TAKA = "light.etupiha", "switch.takapihan_valo"
VARASTO = "klevra.ajastusseuranta"


def rivi(tunnus="ulko", kello="18:00:00", palvelu="turn_on", idt=(ETU, TAKA), **k):
    return {"id": "klevra_" + tunnus, "alias": tunnus, "mode": "single", "trigger": [{"platform": "time", "at": kello}], "condition": [],
            "action": [{"service": f"{e.split('.')[0]}.{palvelu}", "target": {"entity_id": e}, "data": {}, **({"continue_on_error": True} if palvelu == "turn_off" else {})} for e in idt], **k}


class Piha:
    def __init__(self, hass, freezer, polku):
        self.hass, self.freezer, self.polku = hass, freezer, polku
        self.kutsut, self.mykat, self.rikki = [], set(), set()
        for dom in ("light", "switch"):
            for p in ("turn_on", "turn_off"):
                hass.services.async_register(dom, p, self._kutsu)

    async def _kutsu(self, call):
        idt = call.data.get("entity_id") or []
        for e in [idt] if isinstance(idt, str) else idt:
            self.kutsut.append((e, call.service, dict(call.data)))
            if e in self.rikki:
                raise HomeAssistantError("ei vastaa")
            if e not in self.mykat and self.hass.states.get(e).state != "unavailable":
                self.aseta(e, "on" if call.service == "turn_on" else "off", call.context)

    def aseta(self, e, tila, ctx=None):
        s = self.hass.states.get(e)
        self.hass.states.async_set(e, tila, s.attributes if s else {"friendly_name": {ETU: "Etupiha", TAKA: "Takapihan valo"}.get(e, e)}, context=ctx)

    async def kirjoita(self, *rivit):
        self.polku.write_text(yaml.safe_dump(list(rivit)))
        await self.hass.services.async_call("automation", "reload", blocking=True)
        await self.hass.async_block_till_done()

    async def kulu(self, s, askel=10, viive=False):
        """Kello eteenpäin kuten oikeasti: jokainen ajastin ja kierros laukeaa."""
        for _ in range(int(s // askel)):
            self.freezer.tick(askel)
            async_fire_time_changed(self.hass, dt_util.utcnow())
            if viive:                       # viivettä odottava automaatio ei ole koskaan «valmis», kun kello seisoo
                for _ in range(30):
                    await asyncio.sleep(0)
            else:
                await self.hass.async_block_till_done()

    async def klo(self, *x):
        self.freezer.move_to(datetime(*x, tzinfo=VV))

    def irrota(self):
        """Automaatio on päällä, mutta ei kuuntele kelloa: kuin Home Assistant olisi ollut pois."""
        k = self.hass.data["automation"].get_entity("automation.ulko")
        k._async_detach_triggers()
        k._async_detach_triggers = None

    @property
    def o(self):
        return AH.hae(self.hass)

    async def uusi_olio(self):
        if self.o is not None:
            self.o.lopeta()
        o = self.hass.data[AH.AVAIN] = AH.AjastusSeuranta(self.hass, Hallinta(self.hass)._lue_automaatiot)
        await o.kaynnista()
        await self.hass.async_block_till_done()

    def tulokset(self):
        return {r["laite"]: (r["tulos"], r["syy"]) for r in self.o.rivit}

    def lupa(self, s=3600):
        self.o.aseta({"lupa_s": s, "valot": []})


@pytest.fixture
async def piha(hass, freezer, tmp_path, hass_storage):
    await hass.config.async_set_time_zone("Europe/Helsinki")
    freezer.move_to(datetime(2026, 12, 29, 17, 55, tzinfo=VV))
    hass.config.config_dir = str(tmp_path)
    (tmp_path / "configuration.yaml").write_text("automation: !include automations.yaml\n")
    (tmp_path / "automations.yaml").write_text("[]\n")
    assert await async_setup_component(hass, "automation", {"automation": []})
    p = Piha(hass, freezer, tmp_path / "automations.yaml")
    p.aseta(ETU, "off"), p.aseta(TAKA, "off")
    await p.kirjoita(rivi(), rivi("ulko_pois", "23:00:00", "turn_off"))
    await p.uusi_olio()
    yield p
    p.o.lopeta()


async def test_ajallaan(piha):
    await piha.kulu(400)
    assert piha.tulokset() == {ETU: ("ajallaan", None), TAKA: ("ajallaan", None)}
    r = piha.o.rivit[0]
    assert r["oma"] is True and r["jo"] is False and r["hetki"] == datetime(2026, 12, 29, 18, 0, tzinfo=VV).timestamp() and r["nimi"] == "ulko"
    assert len(piha.kutsut) == 2 and piha.o.avoimet == {}


async def test_jo_paalla_ollut_ei_ole_klevran_sytyttama(piha):
    piha.aseta(ETU, "on")
    await piha.kulu(400)
    r = next(r for r in piha.o.rivit if r["laite"] == ETU)
    assert (r["tulos"], r["jo"], r["oma"]) == ("ajallaan", True, False)


async def test_ilman_lupaa_ei_yriteta(piha):
    piha.mykat.add(ETU)
    await piha.kulu(900)
    assert piha.tulokset() == {ETU: ("tekematta", "ei_vastannut"), TAKA: ("ajallaan", None)}
    assert len(piha.kutsut) == 2


async def test_uusi_yritys_vain_puuttuvalle(piha):
    piha.lupa()
    piha.mykat.add(ETU)
    await piha.kulu(310)
    piha.mykat.clear()
    await piha.kulu(60)
    assert piha.tulokset() == {ETU: ("uudella", None), TAKA: ("ajallaan", None)}
    assert [k[0] for k in piha.kutsut] == [ETU, TAKA, ETU]


async def test_enintaan_kolme_yritysta(piha):
    piha.lupa()
    piha.mykat.add(ETU)
    await piha.kulu(3000)
    assert piha.tulokset()[ETU] == ("tekematta", "ei_vastannut") and len(piha.kutsut) == 5
    assert piha.o.rivit[-1]["yrityksia"] + piha.o.rivit[0]["yrityksia"] == 3


async def test_lupa_vanhenee(piha):
    piha.lupa(200)
    piha.mykat.add(ETU)
    await piha.kulu(900)
    assert len(piha.kutsut) == 2 and piha.o.kuvaus()["uusinta"] is False


@pytest.mark.parametrize("tapa", ["komento", "seina"])
async def test_ihmisen_muutos_ei_ole_vika(piha, tapa):
    piha.lupa()
    piha.mykat.add(ETU)
    await piha.kulu(310)
    if tapa == "komento":
        await piha.hass.services.async_call("light", "turn_off", {"entity_id": ETU}, blocking=True, context=Context(user_id=None))
    else:
        # Seinäkytkin: laite kertoo itse vaihtuneensa vastakkaiseen suuntaan.
        x = next(x for x in piha.o.avoimet.values() if x["laite"] == ETU)
        piha.hass.states.async_set(ETU, "auto")
        piha.aseta(ETU, "off")
        assert x["koskettu"] is True
    n = len(piha.kutsut)
    await piha.kulu(600)
    assert piha.tulokset()[ETU] == ("muutettu", None) and len(piha.kutsut) == n


async def test_sammutus_sytytyksen_jalkeen_ei_ole_vika(piha):
    await piha.kulu(300)
    piha.aseta(ETU, "off")
    await piha.kulu(60)
    assert piha.tulokset()[ETU] == ("ajallaan", None)


async def test_poissa_verkosta_ja_paluu_jakson_aikana(piha):
    piha.lupa(20 * 3600)
    await piha.kulu(130)
    piha.aseta(ETU, "unavailable")
    poissa = dt_util.utcnow().timestamp()
    await piha.kulu(600)
    r = next(r for r in piha.o.rivit if r["laite"] == ETU)
    assert (r["tulos"], r["syy"], r["viimeksi"], r["yrityksia"]) == ("tekematta", "poissa_verkosta", poissa, 0)
    assert len(piha.kutsut) == 2 and piha.o.kuvaus()["rivit"][0]["odottaa"] != piha.o.kuvaus()["rivit"][1]["odottaa"]
    await piha.kulu(3600, 60)
    piha.aseta(ETU, "off")
    await piha.kulu(30)
    assert piha.tulokset()[ETU] == ("uudella", None) and piha.hass.states.get(ETU).state == "on" and piha.o.odottavat == {}


@pytest.mark.parametrize("este", ["lupa", "jakso", "koskettu", "lopeta", "ei_paria"])
async def test_palaavaa_valoa_ei_sytyteta(piha, este):
    if este == "ei_paria":
        await piha.kirjoita(rivi())
    if este != "lupa":
        piha.lupa(20 * 3600)
    piha.aseta(ETU, "unavailable")
    await piha.kulu(700)
    assert (len(piha.o.odottavat) == 1) is (este not in ("lupa", "ei_paria"))
    if este == "jakso":
        await piha.klo(2026, 12, 29, 23, 30)
    if este == "koskettu":
        await piha.hass.services.async_call("light", "turn_off", {"entity_id": ETU}, blocking=True)
    if este == "lopeta":
        assert piha.o.lopeta_odotus(next(iter(piha.o.odottavat))) and not piha.o.lopeta_odotus("x")
    n = len([k for k in piha.kutsut if k[:2] == (ETU, "turn_on")])
    piha.aseta(ETU, "off")
    await piha.kulu(120)
    assert len([k for k in piha.kutsut if k[:2] == (ETU, "turn_on")]) == n
    assert piha.o.odottavat == {}


async def test_virhe_ensimmaisessa_valossa_kerrotaan_myos_muista(piha):
    """Home Assistant lopettaa ajon ensimmäiseen virheeseen: toista valoa ei koskaan ohjattu."""
    piha.rikki.add(ETU)
    await piha.kulu(900)
    assert piha.tulokset() == {ETU: ("tekematta", "ei_vastannut"), TAKA: ("tekematta", "ajo_keskeytyi")}


async def test_keskeytynyt_ajo_korjataan_luvalla(piha):
    piha.lupa()
    piha.rikki.add(ETU)
    await piha.kulu(900)
    assert piha.tulokset()[TAKA] == ("uudella", None) and len([k for k in piha.kutsut if k[0] == ETU]) == 4


async def test_kasin_ajettu_automaatio_ei_ole_ajastus(piha):
    await piha.hass.services.async_call("automation", "trigger", {"entity_id": "automation.ulko"}, blocking=True)
    await piha.hass.async_block_till_done()
    assert len(piha.kutsut) == 2 and piha.o.avoimet == {}


async def test_ei_kaynnistynyt(piha):
    # Automaatio on päällä, mutta sen ajo ei koskaan ala: poistetaan sen kuuntelu.
    piha.irrota()
    await piha.kulu(600)
    assert piha.tulokset() == {ETU: ("tekematta", "ei_kaynnistynyt"), TAKA: ("tekematta", "ei_kaynnistynyt")}
    assert len(piha.o.rivit) == 2


@pytest.mark.parametrize("tapa", ["pois", "ehto", "vaara_paiva"])
async def test_oikein_ajamaton_ei_ole_vika(piha, tapa):
    if tapa == "pois":
        await piha.hass.services.async_call("automation", "turn_off", {"entity_id": "automation.ulko"}, blocking=True)
    else:
        await piha.kirjoita(rivi(condition=[{"condition": "state", "entity_id": ETU, "state": "on"}] if tapa == "ehto" else [{"condition": "time", "weekday": ["sat"]}]))
    await piha.kulu(900)
    assert piha.o.rivit == [] and piha.kutsut == []


async def test_koti_oli_pois_ajastuksen_hetkella(piha, hass_storage):
    await piha.kulu(20)
    piha.o.lopeta()
    piha.irrota()
    await piha.klo(2026, 12, 29, 20, 0)
    await piha.uusi_olio()
    assert piha.tulokset() == {ETU: ("tekematta", "ha_poissa"), TAKA: ("tekematta", "ha_poissa")}
    await piha.uusi_olio()
    assert len(piha.o.rivit) == 2


async def test_ajettu_mutta_tulos_jai_nakematta(piha):
    """Automaatio ajettiin, mutta seuranta ei ollut käynnissä: tulosta ei tiedetä, eikä sitä sanota viaksi."""
    await piha.kulu(20)
    piha.o.lopeta()
    await piha.kulu(400)
    assert len(piha.kutsut) == 2
    await piha.uusi_olio()
    assert piha.tulokset() == {ETU: ("ei_tiedossa", "ha_kaynnistyi"), TAKA: ("ei_tiedossa", "ha_kaynnistyi")}


async def test_kaynnistys_kesken_seurannan(piha):
    piha.mykat.add(ETU)
    await piha.kulu(320)
    await piha.o._sammuu(None)
    piha.freezer.tick(60)
    await piha.uusi_olio()
    assert piha.tulokset() == {ETU: ("ei_tiedossa", "ha_kaynnistyi"), TAKA: ("ajallaan", None)}


async def test_ennen_kaynnistymista_ei_paatella(piha):
    piha.o.lopeta()
    piha.hass.set_state(CoreState.starting)
    o = piha.hass.data[AH.AVAIN] = AH.AjastusSeuranta(piha.hass, Hallinta(piha.hass)._lue_automaatiot)
    await o.kaynnista()
    piha.irrota()
    await piha.kulu(600)
    assert o._valmiina is False and o.rivit == [] and o._viimeksi == o._kaynnistyi


async def test_uusi_ajastus_ei_saa_menneita_vikoja(piha):
    await piha.klo(2026, 12, 29, 18, 30)
    await piha.kirjoita(rivi("uusi", "18:29:00"))
    await piha.kulu(300)
    assert not [r for r in piha.o.rivit if r["tunnus"] == "uusi"]


async def test_historia_sailyy_ja_vioittunut_tiedosto_ei_kaada(piha, hass_storage):
    await piha.kulu(400)
    await piha.o._sammuu(None)
    json.dumps(hass_storage[VARASTO]["data"])
    await piha.uusi_olio()
    assert len(piha.o.rivit) == 2
    hass_storage[VARASTO]["data"] = {"rivit": "x", "nahty": {"a": 1}, "lupa_asti": True, "kesken": [1], "valot": [2], "elossa": "x"}
    await piha.uusi_olio()
    assert piha.o.rivit == [] and piha.o.lupa_asti == 0


async def test_kielletty_kytkin_ei_ole_valo(piha):
    piha.hass.states.async_set("switch.kiuas", "off", {"friendly_name": "Kiuas ja valot"})
    piha.hass.states.async_set("switch.pumppu", "off", {"friendly_name": "Pumppu"})
    piha.hass.states.async_set("switch.luiska", "off", {"friendly_name": "Autotallin luiska"})
    piha.o.aseta({"lupa_s": 3600, "valot": ["switch.kiuas", "switch.luiska"]})
    assert [piha.o.onko_valo("switch." + x) for x in ("kiuas", "pumppu", "luiska")] == [False, False, True]
    piha.mykat |= {"switch.kiuas", "switch.pumppu"}
    await piha.kirjoita(rivi(idt=("switch.kiuas", "switch.pumppu", ETU)))
    await piha.kulu(900)
    assert set(piha.tulokset()) == {ETU} and len(piha.kutsut) == 3


async def test_suojattua_ei_yriteta(piha):
    s = piha.hass.data[suojatut.SUOJATUT_AVAIN] = suojatut.Suojatut(piha.hass)
    s.laitteet = {TAKA: "kodinkone"}
    piha.lupa()
    assert piha.o.saa_yrittaa(ETU) and not piha.o.saa_yrittaa(TAKA)


async def test_palohalytys_estaa_yritykset(piha, monkeypatch):
    from custom_components.klevra import yhdessa
    piha.lupa()
    monkeypatch.setattr(yhdessa, "hae", lambda _h: type("Y", (), {"halytys": lambda s: True})())
    assert not piha.o.saa_yrittaa(ETU)


async def test_huoneen_valot_ja_viive(piha):
    piha.hass.states.async_remove(ETU)
    alue = ar.async_get(piha.hass).async_create("Piha")
    r = er.async_get(piha.hass).async_get_or_create("light", "koe", "1", suggested_object_id="etupiha")
    er.async_get(piha.hass).async_update_entity(r.entity_id, area_id=alue.id)
    assert r.entity_id == ETU
    piha.aseta(ETU, "off")
    await piha.kirjoita(rivi(action=[{"delay": {"minutes": 10}}, {"service": "light.turn_on", "target": {"area_id": alue.id}, "data": {}}]))
    await piha.kulu(700, viive=True)
    assert piha.tulokset() == {} and len(piha.o.ajot) == 1
    await piha.kulu(600, viive=True)
    assert set(piha.tulokset()) == {ETU}


async def test_ajastuksen_tila_kerrotaan(piha):
    """Pilven ajastusta ei kytketä pois, jos Klevran ajastus on pois päältä: tila luetaan automaatiosta, ei oleteta."""
    await piha.kirjoita(rivi(), rivi("ulko_pois", "23:00:00", "turn_off"))
    tila = lambda: {a["tunnus"]: a["paalla"] for a in piha.o.kuvaus()["ajastukset"]}  # noqa: E731
    assert len(tila()) == 2 and set(tila().values()) == {True}
    alku = {a["tunnus"]: a["alkaen"] for a in piha.o.kuvaus()["ajastukset"]}
    await piha.kulu(120)
    await piha.kirjoita(rivi(), rivi("ulko_pois", "22:00:00", "turn_off"))
    nyt = {a["tunnus"]: a["alkaen"] for a in piha.o.kuvaus()["ajastukset"]}
    assert [t for t in nyt if nyt[t] != alku[t]] == [t for t in nyt if t.endswith("ulko_pois")] and all(nyt[t] >= alku[t] > 0 for t in nyt)
    s = next(s for s in piha.hass.states.async_all("automation") if s.attributes["id"].endswith("ulko_pois"))
    piha.hass.states.async_set(s.entity_id, "off", s.attributes)
    assert sorted(tila().values()) == [False, True]
    piha.hass.states.async_remove(s.entity_id)
    assert sorted(tila().values()) == [False, True]


async def test_aseta_tarkistetaan(piha):
    for t in ({}, {"lupa_s": True, "valot": []}, {"lupa_s": AH.LUPA_ENINT_S + 1, "valot": []}, {"lupa_s": -1, "valot": []}, {"lupa_s": 1, "valot": ["lock.ovi"]}, {"lupa_s": 1}):
        with pytest.raises(ValueError):
            piha.o.aseta(t)
    h = Hallinta(piha.hass, jaettu=lambda e: e == ETU)
    await piha.kulu(400)
    ok, v = await h.suorita("ajastusseuranta_tila", {})
    assert ok, v
    v = v["ajastusseuranta"]
    assert {r["laite"] for r in v["rivit"]} == {ETU} and v["tuki"] == A.KYKY and v["ajastukset"][0]["laitteet"] == [ETU]


async def test_shellyn_ajastukset(piha):
    class Rpc:
        initialized = True

        async def call_rpc(self, m):
            assert m == "Schedule.List"
            return {"jobs": [{"id": 1, "enable": True, "timespec": "0 0 22 * * *", "calls": [{"method": "switch.set", "params": {"id": 1, "on": False}}]}]}

    e = MockConfigEntry(domain="shelly")
    e.add_to_hass(piha.hass)
    r = [er.async_get(piha.hass).async_get_or_create("switch", "shelly", f"AABBCCDDEEFF-switch:{i}", config_entry=e, suggested_object_id=f"rele_{i}").entity_id for i in (0, 1)]
    h = Hallinta(piha.hass)
    with pytest.raises(Hylatty, match="ei_yhteytta"):
        await h._shelly_ajastukset({"entity_id": r[0]})
    dev = type("D", (), {"rpc": type("C", (), {"device": Rpc()})(), "block": None})()
    e.runtime_data = dev
    v = (await h._shelly_ajastukset({"entity_id": r[0]}))["shelly_ajastukset"]
    assert [(x["entity_id"], x["kanava"], x["suunta"]) for x in v] == [(r[1], 1, "off")]
    with pytest.raises(Hylatty, match="laitetta_ei_loydy"):
        await h._shelly_ajastukset({"entity_id": "switch.ei"})
    with pytest.raises(Hylatty, match="laitetta_ei_loydy"):
        await Hallinta(piha.hass, jaettu=lambda _e: False)._shelly_ajastukset({"entity_id": r[0]})


# ── Katselmoinnin löydökset 29.12.2026 ──

async def poissa(piha):
    """Etupiha putosi verkosta juuri ennen ajastusta, ja Klevra odottaa sen paluuta."""
    piha.lupa(20 * 3600)
    await piha.kirjoita(rivi(), rivi("ulko_pois", "23:50:00", "turn_off"))
    await piha.kulu(130)
    piha.aseta(ETU, "unavailable")
    await piha.kulu(700)
    assert len(piha.o.odottavat) == 1


@pytest.mark.parametrize("kosketaan", [False, True])
async def test_kosketus_nakyy_viela_tuntien_paasta(piha, kosketaan):
    await poissa(piha)
    await piha.kulu(4 * 3600, 60)
    assert not piha.o.ajot and len(piha.o.odottavat) == 1
    if kosketaan:
        await piha.hass.services.async_call("light", "turn_off", {"entity_id": ETU}, blocking=True)
    n = len(piha.kutsut)
    piha.aseta(ETU, "off")
    await piha.kulu(120)
    assert len(piha.kutsut) == n + (0 if kosketaan else 1)


@pytest.mark.parametrize("dom,kohde", [("light", "all"), ("light", ["all"]), ("homeassistant", "all"), ("light", "Light.Etupiha, light.muu"), ("light", "0123456789abcdef0123456789abcdef")])
async def test_epaselva_tai_kaikkia_koskeva_komento_on_kosketus(piha, dom, kohde):
    piha.lupa()
    piha.mykat.add(ETU)
    await piha.kulu(310)
    piha.hass.bus.async_fire("call_service", {"domain": dom, "service": "turn_off", "service_data": {"entity_id": kohde}}, context=Context())
    n = len(piha.kutsut)
    await piha.kulu(600)
    assert len(piha.kutsut) == n and piha.tulokset()[ETU] == ("muutettu", None)


async def test_muun_lajin_komento_ei_ole_kosketus(piha):
    piha.lupa()
    piha.mykat.add(ETU)
    await piha.kulu(310)
    piha.hass.bus.async_fire("call_service", {"domain": "switch", "service": "turn_off", "service_data": {"entity_id": "all"}}, context=Context())
    await piha.kulu(600)
    assert len(piha.kutsut) == 5


@pytest.mark.parametrize("tapa", ["poisto", "pois", "muutos"])
async def test_ajastuksen_muutos_peruu_odotuksen(piha, tapa):
    await poissa(piha)
    if tapa == "pois":
        await piha.hass.services.async_call("automation", "turn_off", {"entity_id": "automation.ulko"}, blocking=True)
    else:
        await piha.kirjoita(*([rivi(kello="21:00:00")] if tapa == "muutos" else []), rivi("ulko_pois", "23:50:00", "turn_off"))
    n = len(piha.kutsut)
    piha.aseta(ETU, "off")
    await piha.kulu(120)
    assert len(piha.kutsut) == n and piha.o.odottavat == {}


async def test_pois_kytketty_ajastus_ei_yrita(piha):
    piha.lupa()
    piha.mykat.add(ETU)
    await piha.kulu(310)
    await piha.hass.services.async_call("automation", "turn_off", {"entity_id": "automation.ulko"}, blocking=True)
    await piha.kulu(600)
    assert len(piha.kutsut) == 2


@pytest.mark.parametrize("tapa", ["komento", "seina", "kaikki"])
async def test_muutos_heti_keskeytyneen_ajon_jalkeen_ei_katoa(piha, tapa):
    piha.lupa()
    piha.rikki.add(ETU)
    await piha.kulu(300)
    assert len(piha.kutsut) == 1
    if tapa == "komento":
        for p in ("turn_on", "turn_off"):
            await piha.hass.services.async_call("switch", p, {"entity_id": TAKA}, blocking=True)
    elif tapa == "seina":
        piha.aseta(TAKA, "on"), piha.aseta(TAKA, "off")
        await piha.hass.async_block_till_done()
    else:
        piha.hass.bus.async_fire("call_service", {"domain": "homeassistant", "service": "turn_off", "service_data": {"entity_id": "all"}}, context=Context())
    n = [k[0] for k in piha.kutsut].count(TAKA)
    await piha.kulu(600)
    assert [k[0] for k in piha.kutsut].count(TAKA) == n and piha.tulokset()[TAKA] == ("muutettu", None)


async def test_sammutus_kesken_kierroksen_peruu_vanhan_komennon(piha):
    """Ensimmäisen valon komento kestää. Sen aikana ajastus sammuttaa toisen valon."""
    piha.lupa()
    piha.mykat |= {ETU, TAKA}
    await piha.kulu(300)
    alkup, tehty = piha.o._komento, []

    async def hidas(x):
        tehty.append((x["laite"], x["suunta"]))
        if len(tehty) == 1:
            piha.o._pois({TAKA}, "uusi ajo")
        await alkup(x)

    piha.o._komento = hidas
    await piha.kulu(30)
    assert tehty == [(ETU, "on")]


async def test_kayttajan_sytytys_yrityksen_jalkeen_ei_ole_klevran(piha):
    piha.lupa()
    piha.mykat.add(ETU)
    await piha.kulu(330)
    piha.mykat.clear()
    await piha.hass.services.async_call("light", "turn_on", {"entity_id": ETU}, blocking=True, context=Context())
    await piha.kulu(60)
    assert piha.tulokset()[ETU] == ("muutettu", None)


async def test_epavarma_syttyminen_yrityksen_jalkeen(piha):
    piha.lupa()
    piha.mykat.add(ETU)
    await piha.kulu(400)
    piha.aseta(ETU, "on")
    await piha.kulu(60)
    assert piha.tulokset()[ETU] == ("myohassa", None)


def huone(piha):
    """Alue, jossa on vain takapihan valo."""
    alue = ar.async_get(piha.hass).async_create("Takapiha")
    piha.hass.states.async_remove(TAKA)
    r = er.async_get(piha.hass).async_get_or_create("switch", "koe", "2", suggested_object_id="takapihan_valo")
    er.async_get(piha.hass).async_update_entity(r.entity_id, area_id=alue.id)
    piha.aseta(TAKA, "off")
    return alue.id


@pytest.fixture
def purku_rikki(monkeypatch):
    def rikki(*_a, **_k):
        raise RuntimeError("uusi Home Assistant")
    monkeypatch.setattr("homeassistant.helpers.target.async_extract_referenced_entity_ids", rikki)


async def test_lukematon_kohde_ei_ole_ajastuksen_oma(piha, purku_rikki):
    """🔴 Toisen ajastuksen aluekomento, jonka kohteita ei saatu luettua, ei tee etupihasta sen kohdetta."""
    piha.lupa(6 * 3600)
    alue = huone(piha)
    await piha.kirjoita(rivi(idt=(ETU,)), rivi("sisa", "18:30:00", action=[{"service": "switch.turn_off", "target": {"area_id": alue}, "data": {}}, {"service": "light.turn_off", "target": {"area_id": alue}, "data": {}}]))
    await piha.kulu(3600)
    assert piha.hass.states.get(ETU).state == "on" and [k[:2] for k in piha.kutsut if k[0] == ETU] == [(ETU, "turn_on")]
    assert [r["laite"] for r in piha.o.rivit if r["tunnus"] == "sisa"] == []


async def test_kayttajan_lukematon_aluekomento_on_kosketus(piha, purku_rikki):
    piha.lupa()
    piha.mykat.add(ETU)
    await piha.kulu(310)
    piha.hass.bus.async_fire("call_service", {"domain": "light", "service": "turn_off", "service_data": {"area_id": "mika_tahansa"}}, context=Context())
    n = len(piha.kutsut)
    await piha.kulu(600)
    assert len(piha.kutsut) == n and piha.tulokset()[ETU] == ("muutettu", None)


@pytest.mark.parametrize("poissa", ["service", "target"])
async def test_alueen_purku_ilman_toista_moduulia(piha, monkeypatch, poissa):
    alue = huone(piha)
    if poissa == "target":
        from homeassistant.helpers import target
        aito = target.async_extract_referenced_entity_ids      # vanha Home Assistant: sama luku on vielä service-moduulissa
        monkeypatch.setattr("homeassistant.helpers.service.async_extract_referenced_entity_ids", lambda h, call, *_: aito(h, target.TargetSelection(call.data)))
        monkeypatch.delattr("homeassistant.helpers.target.async_extract_referenced_entity_ids")
    else:
        monkeypatch.delattr("homeassistant.helpers.service.async_extract_referenced_entity_ids")
    assert piha.o._idt("switch", {"area_id": alue}) == ({TAKA}, False) and piha.o._idt("light", {"area_id": [alue]}) == (set(), False)
