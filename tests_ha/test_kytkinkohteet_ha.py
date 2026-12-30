"""🔘 Kytkimen kohteet oikealla Home Assistantin ytimellä ja automaatiokomponentilla: zha_event → automaatio → palvelu → laite. Keksityt laitteet, ei komentoja oikeaan kotiin."""
import asyncio
import time

import pytest
import yaml
from conftest import KOS, PUH
from homeassistant.const import EntityCategory
from homeassistant.core import Context
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.klevra import kytkinkohteet as K, kytkinkohteet_ha as KH, puhallin as PU, suojatut
from custom_components.klevra.hallinta import Hallinta, Hylatty
from custom_components.klevra.kotipoissa import KotiPoissaHallinta

IEEE = "00:11:22:33:44:55:66:03"
LAMPPU, RASIA = "light.katto", "switch.pistorasia"


async def valmis(hass):
    """Tilan seuranta (async_track_state_change_event) kuulee muutoksen vasta seuraavalla kierroksella."""
    await hass.async_block_till_done()
    await asyncio.sleep(0)
    await hass.async_block_till_done()


class Talo:
    def __init__(self, hass, tmp_path):
        self.hass, self.polku, self.kutsut, self.rikki, self.kello = hass, tmp_path / "automations.yaml", [], set(), 0.0
        for dom in ("light", "switch", "fan"):
            for p in ("turn_on", "turn_off"):
                hass.services.async_register(dom, p, self._kutsu)

    async def _kutsu(self, call):
        idt = call.data["entity_id"]
        for e in [idt] if isinstance(idt, str) else idt:
            self.kutsut.append((e, call.service))
            if e not in self.rikki:
                self.aseta(e, "on" if call.service == "turn_on" else "off", call.context, **({"brightness": call.data["brightness"]} if "brightness" in call.data else {}))

    def aseta(self, e, tila, ctx=None, **a):
        s = self.hass.states.get(e)
        self.hass.states.async_set(e, tila, {**(s.attributes if s else {}), **a}, context=ctx)

    def tila(self, e):
        return self.hass.states.get(e).state

    async def paina(self, komento="on", kanava=4, ieee=IEEE):
        self.hass.bus.async_fire("zha_event", {"device_ieee": ieee, "device_id": self.laite, "endpoint_id": kanava, "cluster_id": 6, "command": komento, "args": []})
        await valmis(self.hass)

    def p(self, kohde=PUH, **x):
        sis = kohde is None or kohde.split(".")[0] in ("scene", "script")
        l = [{"laite_id": self.laite, "kanava": 4, "komento": "on", "teko": "aja"}] if sis else [
            {"laite_id": self.laite, "kanava": 4, "komento": "on", "teko": "paalle"}, {"laite_id": self.laite, "kanava": 4, "komento": "off", "teko": "pois"}]
        return {"nimi": "Kylpyhuone, painikkeet 7 ja 8", "laukaisimet": l, "kohde": kohde, "sammuu_min": None if sis else 30, "kosteus_jatkaa": not sis, **x}

    def vaihto(self, kohde=PUH, komento="on", **x):
        return self.p(kohde, laukaisimet=[{"laite_id": self.laite, "kanava": 4, "komento": komento, "teko": "vaihto"}], **x)

    async def tee(self, nimi, tiedot=None):
        r = (await getattr(self.h, "_" + nimi)(tiedot or {}))
        await valmis(self.hass)
        return r.get("kytkinkohteet", r)

    async def syy(self, nimi, tiedot):
        with pytest.raises(Hylatty) as e:
            await self.tee(nimi, tiedot)
        return str(e.value)

    def rivit(self):
        return yaml.safe_load(self.polku.read_text()) or []

    async def aikaa(self, minuutit):
        """Kello eteenpäin: määräaika siirtyy, ei tapahtumasilmukka."""
        for a in self.k.ajastukset.values():
            a["asti"] -= minuutit * 60
            if "yritetty" in a:
                a["yritetty"] -= minuutit * 60
        await self.k._tick()
        await valmis(self.hass)

    async def uudelleen(self):
        """Home Assistant käynnistyy uudelleen: uusi olio lukee levyn."""
        self.k.lopeta()
        self.k = self.hass.data[KH.AVAIN] = KH.KytkinKohteet(self.hass)
        await self.k.kaynnista()
        await valmis(self.hass)

    def tulos(self):
        return next(iter(self.k.tulokset.values()), None)


@pytest.fixture
async def talo(hass, koti, tmp_path, monkeypatch):
    monkeypatch.setattr(K, "TUPLA_S", 0)
    monkeypatch.setattr(KH, "VASTAUS_S", 0.2)
    hass.config.config_dir = str(tmp_path)
    (tmp_path / "configuration.yaml").write_text("automation: !include automations.yaml\n")
    (tmp_path / "automations.yaml").write_text("[]\n")
    assert await async_setup_component(hass, "automation", {"automation": []})
    zha = MockConfigEntry(domain="zha")
    zha.add_to_hass(hass)
    d = dr.async_get(hass).async_get_or_create(config_entry_id=zha.entry_id, identifiers={("zha", IEEE)}, name="Kytkin", model="ZG2833K8_EU05")
    t = Talo(hass, tmp_path)
    t.laite, t.alusta = d.id, zha
    t.aseta(LAMPPU, "off", friendly_name="Kattovalot"), t.aseta(RASIA, "off", friendly_name="Pistorasia")
    s = hass.data[suojatut.SUOJATUT_AVAIN] = suojatut.Suojatut(hass)
    await s.lataa()
    kp = hass.data["klevra_kotipoissa"] = KotiPoissaHallinta(hass)
    await kp.lataa()
    t.puh = hass.data[PU.PUHALLIN_AVAIN] = PU.OppivatPuhaltimet(hass)
    await t.puh.lataa()
    t.k = hass.data[KH.AVAIN] = KH.KytkinKohteet(hass)
    await t.k.kaynnista()
    t.h = Hallinta(hass)
    yield t
    t.k.lopeta(), t.puh.lopeta(), kp.lopeta()
    await hass.services.async_call("automation", "turn_off", {"entity_id": "all"}, blocking=True)
    await valmis(hass)


async def test_pari_ohjaa_puhallinta_ja_nakyy_listoissa(hass, talo):
    r = await talo.tee("kytkinkohde_kirjoita", talo.p())
    assert r["saanto"]["paalla"] is True and r["korvattu"] == [] and r["saanto"]["laukaisimet"][0]["laite_id"] == talo.laite
    await talo.paina("on")
    assert talo.tila(PUH) == "on" and talo.k.ajastukset[PUH]["asti"] == pytest.approx(time.time() + 1800, abs=5)
    await talo.paina("off")
    assert talo.tila(PUH) == "off" and talo.k.ajastukset == {} and talo.tulos()["ok"] is True
    await talo.paina("on", kanava=3), await talo.paina("on", ieee="00:11:22:33:44:55:66:99")
    assert talo.tila(PUH) == "off", "muut painikkeet eivät ohjaa"
    l = await talo.tee("kytkinkohteet")
    assert l["tuki"] == 4 and {x["id"] for x in l["kohteet"]} == {PUH, LAMPPU, RASIA} and next(x for x in l["kohteet"] if x["id"] == PUH)["kosteus"] is True
    assert l["saannot"][0]["kohde"] == PUH and l["saannot"][0]["muokattu"] is False
    a = (await talo.h._automaatiot({}))["klevran"]
    assert len(a) == 1 and a[0]["tunnus"] == r["saanto"]["tunnus"] and PUH in a[0]["entiteetit"]
    await talo.h._automaatio_poista({"tunnus": a[0]["tunnus"]})
    await talo.paina("on")
    assert talo.tila(PUH) == "off" and (await talo.tee("kytkinkohde_saannot"))["saannot"] == []


async def test_vaihto_ja_tuplapainallus(hass, talo, monkeypatch):
    await talo.tee("kytkinkohde_kirjoita", talo.vaihto(LAMPPU, sammuu_min=None, kosteus_jatkaa=False))
    await talo.paina("on")
    assert talo.tila(LAMPPU) == "on" and talo.k.ajastukset == {}
    await talo.paina("on")
    assert talo.tila(LAMPPU) == "off"
    monkeypatch.setattr(K, "TUPLA_S", 5)
    await talo.paina("on")
    assert talo.tila(LAMPPU) == "off", "sama painallus kahdesti ei vaihda kahdesti"


async def test_sama_painike_ei_kahta_saantoa(hass, talo):
    v = (await talo.tee("kytkinkohde_kirjoita", talo.p()))["saanto"]["tunnus"]
    uusi = talo.vaihto(RASIA, komento="off", sammuu_min=15, kosteus_jatkaa=False)      # painike 8 yksin: osuu parin toiseen painikkeeseen
    assert await talo.syy("kytkinkohde_kirjoita", uusi) == "painike_varattu"
    assert await talo.syy("kytkinkohde_kirjoita", talo.p(RASIA)) == "painike_varattu"
    r = await talo.tee("kytkinkohde_kirjoita", {**uusi, "korvaa": [v]})
    assert r["korvattu"] == [v] and [x["id"] for x in talo.rivit()] == ["klevra_" + r["saanto"]["tunnus"]]
    await talo.paina("on")
    assert talo.kutsut == []
    await talo.paina("off")
    assert talo.tila(RASIA) == "on" and talo.tila(PUH) == "off"


# ── Kiellot ──

async def test_kielletyt_laitteet(hass, talo):
    for e, n in (("switch.a1", "Kiuas"), ("switch.a2", "Lattialämmitys"), ("switch.a3", "Auton laturi"), ("switch.a4", "Ulko-ovi"), ("switch.a5", "Pakastin"), ("switch.a6", "Vesiventtiili"),
                 ("switch.a7", "Hälytin"), ("switch.a8", "Liesi"), ("fan.a9", "Kiuas"), ("light.a10", "Kiuas")):
        talo.aseta(e, "off", friendly_name=n)
        assert await talo.syy("kytkinkohde_kirjoita", talo.p(e)) == "kohde_kielletty", n
        assert await talo.syy("kytkinkohde_kokeile", talo.p(e)) == "kohde_kielletty", n
    l = await talo.tee("kytkinkohteet")
    assert {x["id"] for x in l["kohteet"]} == {PUH, LAMPPU, RASIA} and l["kiellettyja"] == 10
    assert await talo.syy("kytkinkohde_kirjoita", talo.p("lock.ovi")) == "kohde_ei_kelpaa" and talo.rivit() == []


async def test_kielto_tarkistetaan_ajossa(hass, talo):
    await talo.tee("kytkinkohde_kirjoita", talo.p(RASIA))
    talo.aseta(RASIA, "off", friendly_name="Pakastin")
    await talo.paina("on")
    assert talo.kutsut == [] and talo.tulos()["syy"] == "kohde_kielletty"
    talo.aseta(RASIA, "off", friendly_name="Pistorasia")
    await hass.data[suojatut.SUOJATUT_AVAIN].aseta([{"id": RASIA, "laji": "kodinkone"}])
    await talo.paina("on")
    assert talo.kutsut == [] and talo.tulos()["syy"] == "kohde_kielletty"


async def test_merkkivalo_ei_ole_kohde(hass, talo):
    r = er.async_get(hass).async_get_or_create("light", "zha", "led", suggested_object_id="tunnistin_led", original_name="LED-laukaisimen merkkivalo", config_entry=talo.alusta)
    er.async_get(hass).async_update_entity(r.entity_id, entity_category=EntityCategory.CONFIG)
    talo.aseta(r.entity_id, "on")
    assert r.entity_id not in {x["id"] for x in (await talo.tee("kytkinkohteet"))["kohteet"]}
    assert await talo.syy("kytkinkohde_kirjoita", talo.p(r.entity_id)) == "kohde_kielletty"


async def _skriptit(hass, **x):
    assert await async_setup_component(hass, "script", {"script": x})
    await valmis(hass)


async def _tilanteet(hass, *x):
    assert await async_setup_component(hass, "scene", {"scene": list(x)})
    await valmis(hass)


async def test_skriptin_sisalto_ja_sisakkaiset(hass, talo):
    talo.aseta("switch.a1", "off", friendly_name="Kiuas")
    valo = {"action": "light.turn_on", "target": {"entity_id": LAMPPU}}
    await _tilanteet(hass, {"name": "ilta", "entities": {LAMPPU: "on", RASIA: "off"}}, {"name": "loyly", "entities": {LAMPPU: "on", "switch.a1": "on"}}, {"name": "ovi", "entities": {"lock.ulko": "unlocked"}})
    await _skriptit(hass, hyva={"sequence": [valo, {"scene": "scene.ilta"}]}, kiuas={"sequence": [{"action": "switch.turn_on", "target": {"entity_id": "switch.a1"}}]}, kutsuu={"sequence": [valo, {"action": "script.kiuas"}]},
                    skene={"sequence": [{"action": "scene.turn_on", "target": {"entity_id": "scene.loyly"}}]}, malli={"sequence": [{"action": "light.turn_on", "target": {"entity_id": "{{ x }}"}}]},
                    lukko={"sequence": [{"if": [{"condition": "state", "entity_id": LAMPPU, "state": "on"}], "then": [{"action": "lock.unlock", "target": {"entity_id": "lock.a"}}]}]})
    l = {x["id"]: x for x in (await talo.tee("kytkinkohteet"))["kohteet"]}
    assert l["script.hyva"]["ok"] and l["scene.ilta"]["ok"] and l["scene.ilta"]["sisalto"] == [{"laji": "light", "teko": "paalle", "n": 1}, {"laji": "switch", "teko": "pois", "n": 1}]
    assert {k: (x["syy"], x.get("kohde")) for k, x in l.items() if not x["ok"]} == {
        "script.kiuas": ("sisalto_kielletty", "Kiuas"), "script.kutsuu": ("sisalto_kielletty", "Kiuas"), "script.skene": ("sisalto_kielletty", "Kiuas"), "scene.loyly": ("sisalto_kielletty", "Kiuas"),
        "scene.ovi": ("sisalto_kielletty", "lock.ulko"), "script.malli": ("sisalto_ei_luettavissa", None), "script.lukko": ("sisalto_tuntematon", "lock.unlock")}
    for e in ("script.kutsuu", "script.skene", "scene.ovi", "script.malli", "script.lukko"):
        assert (await talo.syy("kytkinkohde_kirjoita", talo.p(e))).startswith("sisalto_")
    await talo.tee("kytkinkohde_kirjoita", talo.p("script.hyva"))
    await talo.paina("on")
    assert (LAMPPU, "turn_on") in talo.kutsut and talo.tulos()["ok"]


async def test_skriptin_muutos_estaa_ajossa(hass, talo, monkeypatch):
    talo.aseta("switch.a1", "off", friendly_name="Kiuas")
    await _skriptit(hass, a={"sequence": [{"action": "light.turn_on", "target": {"entity_id": LAMPPU}}]})
    await talo.tee("kytkinkohde_kirjoita", talo.p("script.a"))
    monkeypatch.setattr(suojatut.Suojatut, "_askeleet", lambda *_: [{"action": "switch.turn_on", "target": {"entity_id": "switch.a1"}}])
    await talo.paina("on")
    assert talo.kutsut == [] and talo.tulos()["syy"] == "sisalto_kielletty"


async def test_integraation_oma_tilanne_ei_valittavissa(hass, talo):
    talo.aseta("scene.hue_ilta", "2026-12-29T00:00:00", friendly_name="Hue ilta")
    x = next(x for x in (await talo.tee("kytkinkohteet"))["kohteet"] if x["id"] == "scene.hue_ilta")
    assert (x["ok"], x["syy"]) == (False, "sisalto_ei_luettavissa")
    assert await talo.syy("kytkinkohde_kirjoita", talo.p("scene.hue_ilta")) == "sisalto_ei_luettavissa"


async def test_klevran_tilanne(hass, talo):
    talo.aseta("switch.a1", "off", friendly_name="Kiuas")
    hyva = {"nimi": "Hyvää yötä", "toiminnot": [{"entity_id": LAMPPU, "kyky": "onoff", "arvo": True}]}
    paha = {"nimi": "Löyly", "toiminnot": [*hyva["toiminnot"], {"entity_id": "switch.a1", "kyky": "onoff", "arvo": True}]}
    lampo = {"nimi": "Lämpö", "toiminnot": [{"entity_id": "climate.a", "kyky": "tavoite", "arvo": 21}]}
    lukko = {"nimi": "Lukko", "toiminnot": [{"entity_id": "lock.a", "kyky": "lukko", "arvo": "lukitse"}]}
    l = (await talo.tee("kytkinkohteet", {"tilanteet": [{"id": i, **t} for i, t in enumerate((hyva, paha, lampo, lukko))]}))["tilanteet"]
    assert [(x["ok"], x.get("syy")) for x in l] == [(True, None), (False, "sisalto_kielletty"), (False, "sisalto_kielletty"), (False, "sisalto_kielletty")]
    p = {**talo.p(None), "tilanne": "41"}
    assert await talo.syy("kytkinkohde_kirjoita", {**p, "tilanteen_sisalto": paha}) == "sisalto_kielletty"
    await talo.tee("kytkinkohde_kirjoita", {**p, "tilanteen_sisalto": hyva})
    await talo.uudelleen()
    await talo.paina("on")
    assert talo.kutsut == [(LAMPPU, "turn_on")]
    assert await talo.tee("kytkinkohde_tilanne", {"id": "77", "tilanne": hyva}) == {"kaytossa": False}
    assert await talo.syy("kytkinkohde_tilanne", {"id": "41", "tilanne": paha}) == "sisalto_kielletty"
    await talo.paina("on")
    assert len(talo.kutsut) == 1 and talo.tulos()["syy"] == "kohdetta_ei_loydy", "kielletyksi muutettua ei ajeta vanhalla sisällöllä"
    await talo.tee("kytkinkohde_tilanne", {"id": 41, "tilanne": hyva})
    await talo.paina("on")
    assert len(talo.kutsut) == 2


# ── Sammutus itsestään ──

async def test_sammuu_ajallaan_ja_uudelleenkaynnistyksen_yli(hass, talo):
    await talo.tee("kytkinkohde_kirjoita", talo.p(RASIA))
    await talo.paina("on")
    await talo.aikaa(29)
    assert talo.tila(RASIA) == "on"
    talo.k.ajastukset[RASIA]["asti"] -= 120
    await talo.k._tallenna()
    await talo.uudelleen()
    assert talo.tila(RASIA) == "off" and talo.k.ajastukset == {}


async def test_ajastus_levylla_ennen_kaynnistysta(hass, talo, hass_storage):
    await talo.tee("kytkinkohde_kirjoita", talo.p(RASIA))
    levy = []

    async def _on(call):
        levy.append(dict(hass_storage["klevra.kytkinkohteet"]["data"]["ajastukset"]))

    hass.services.async_register("switch", "turn_on", _on)
    await talo.paina("on")
    assert RASIA in levy[0]


async def test_kasin_sammutus_peruu_ajastuksen(hass, talo):
    await talo.tee("kytkinkohde_kirjoita", talo.p(RASIA))
    await talo.paina("on")
    talo.aseta(RASIA, "unavailable"), talo.aseta(RASIA, "on")
    await valmis(hass)
    assert RASIA in talo.k.ajastukset, "yhteyskatko ei ole sammutus"
    talo.aseta(RASIA, "off"), talo.aseta(RASIA, "on")
    await valmis(hass)
    await talo.aikaa(60)
    assert talo.tila(RASIA) == "on" and talo.k.ajastukset == {}


async def test_vastaamaton_laite_sammutetaan_myohemmin(hass, talo):
    await talo.tee("kytkinkohde_kirjoita", talo.p(RASIA))
    await talo.paina("on")
    talo.aseta(RASIA, "unavailable")
    await talo.aikaa(31)
    assert ("switch.pistorasia", "turn_off") not in talo.kutsut
    talo.aseta(RASIA, "on")
    talo.rikki.add(RASIA)
    await talo.aikaa(0)
    n = talo.kutsut.count((RASIA, "turn_off"))
    await talo.aikaa(0)
    assert n == 1 and talo.kutsut.count((RASIA, "turn_off")) == 1, "uusi yritys vasta minuutin päästä"
    talo.rikki.clear()
    await talo.aikaa(2)
    assert talo.tila(RASIA) == "off"


def _kosteus(talo, arvo):
    o = talo.puh.oppivat["kylpy"]
    nyt = time.time()
    o.lokerot = type(o.lokerot)([[int(nyt) - 300 * i, 40.0] for i in range(60, 0, -1)])
    o.viimeisin = arvo
    return o


@pytest.mark.parametrize("arvo,jatkaa,tila", [(70.0, True, "on"), (70.0, False, "off"), (40.0, True, "off")])
async def test_kosteusautomaatio_jatkaa(hass, talo, arvo, jatkaa, tila):
    await talo.tee("kytkinkohde_kirjoita", talo.p(kosteus_jatkaa=jatkaa))
    await talo.paina("on")
    o = _kosteus(talo, arvo)
    await talo.aikaa(31)
    assert talo.tila(PUH) == tila and talo.k.ajastukset == {}
    if tila == "on":
        assert talo.puh.omat["kylpy"] is True and o.tila == "kay", "kosteusohjaus sammuttaa sen kuivana"
    else:
        assert talo.puh.omat["kylpy"] is False and o.tila != "kay" and o.kasin_pois is (arvo == 70.0)


async def test_kosteusohjaus_ei_sammuta_ennen_painikkeen_aikaa(hass, talo):
    await talo.tee("kytkinkohde_kirjoita", talo.p(sammuu_min=120))
    await talo.paina("on")
    o = talo.puh.oppivat["kylpy"]
    assert talo.puh.omat["kylpy"] is True
    o.havainto = lambda *_: "pois"
    talo.puh._arvioi("kylpy", ajastettu=True)
    await valmis(hass)
    assert talo.tila(PUH) == "on"
    await talo.aikaa(121)
    assert talo.tila(PUH) == "off"


async def test_palohalytyksen_aikana_puhallinta_ei_kaynnisteta(hass, talo):
    await talo.tee("kytkinkohde_kirjoita", talo.p())
    await talo.puh.aseta_palotauko(True)
    await talo.paina("on")
    assert talo.tila(PUH) == "off" and talo.tulos()["syy"] == "palohalytys" and talo.k.ajastukset == {}


# ── Kokeilu ──

async def _koe(talo):
    return (await talo.tee("kytkinkohde_kokeile_tila"))["koe"]


async def test_kokeilu_ohjaa_ja_palauttaa(hass, talo):
    talo.aseta(LAMPPU, "on", brightness=120)
    k = (await talo.tee("kytkinkohde_kokeile", talo.p(LAMPPU)))["koe"]
    assert k["kesken"] and 55 <= k["jaljella_s"] <= 60 and k["painikkeet"][0]["kuultu"] is None
    await talo.paina("on", kanava=1)
    assert (await _koe(talo))["muu"] == {"kanava": 1, "tapa": "paalle", "komento": "on"}
    await talo.paina("off")
    k = await _koe(talo)
    assert talo.tila(LAMPPU) == "off" and k["painikkeet"][1]["tulos"] == "pois" and k["muu"] is None and talo.rivit() == []
    k = (await talo.tee("kytkinkohde_kokeile_lopeta"))["koe"]
    assert not k["kesken"] and talo.tila(LAMPPU) == "on" and talo.k.palautus == {}
    await talo.paina("off")
    assert talo.tila(LAMPPU) == "on", "päättynyt kokeilu ei ohjaa"


async def test_kokeilu_palautuu_ajallaan_ja_uudelleenkaynnistyksessa(hass, talo):
    await talo.tee("kytkinkohde_kokeile", talo.p(RASIA))
    await talo.paina("on")
    assert talo.tila(RASIA) == "on"
    talo.k.koe["asti"] = 0
    await talo.k._tick()
    assert talo.tila(RASIA) == "off" and talo.k.koe["kesken"] is False
    await talo.tee("kytkinkohde_kokeile", talo.p(RASIA))
    await talo.paina("on")
    talo.aseta(RASIA, "unavailable")
    await talo.uudelleen()
    talo.aseta(RASIA, "on")
    await talo.k._tick()
    assert talo.tila(RASIA) == "off" and talo.k.palautus == {}


async def test_kokeilu_ei_sekoita_kosteusohjausta(hass, talo):
    o = _kosteus(talo, 70.0)
    ennen = (o.tila, o.kasin_pois, talo.puh.omat["kylpy"])
    await talo.tee("kytkinkohde_kokeile", talo.p())
    await talo.paina("on")
    talo.puh._arvioi("kylpy", ajastettu=True)
    assert talo.tila(PUH) == "on" and (o.tila, o.kasin_pois, talo.puh.omat["kylpy"]) == ennen
    await talo.tee("kytkinkohde_kokeile_lopeta")
    assert talo.tila(PUH) == "off" and (o.tila, o.kasin_pois, talo.puh.omat["kylpy"]) == ennen


async def test_kokeilun_aikana_vanha_saanto_ei_ohjaa(hass, talo):
    await talo.tee("kytkinkohde_kirjoita", talo.p(RASIA))
    await talo.tee("kytkinkohde_kokeile", talo.p(LAMPPU))
    await talo.paina("on")
    assert talo.tila(LAMPPU) == "on" and talo.tila(RASIA) == "off"
    await talo.tee("kytkinkohde_kokeile_lopeta")
    await talo.paina("on")
    assert talo.tila(RASIA) == "on"


async def test_kokeilun_aikana_muut_painikkeet_toimivat(hass, talo):
    """Katselmus 29.12.2026: kokeilu pysäytti koko kodin painikkeet minuutiksi."""
    await talo.tee("kytkinkohde_kirjoita", talo.p(RASIA, laukaisimet=[{"laite_id": talo.laite, "kanava": 2, "komento": "on", "teko": "vaihto"}]))
    await talo.tee("kytkinkohde_kokeile", talo.p(LAMPPU))
    await talo.paina("on", kanava=2)
    assert talo.tila(RASIA) == "on" and talo.tulos()["ok"]
    await talo.tee("kytkinkohde_kokeile", talo.p(RASIA))
    await talo.paina("off")
    assert talo.tila(RASIA) == "off"
    await talo.paina("on", kanava=2)
    assert talo.tila(RASIA) == "off", "kokeiltavaa laitetta ei ohjaa muu painike"
    await talo.tee("kytkinkohde_kokeile_lopeta")
    assert talo.tila(RASIA) == "on"


async def test_toinen_kokeilu_palautuu_vaikka_edellinen_odottaa(hass, talo):
    """Katselmus 29.12.2026: edellisen kokeilun laite ei ole tavoitettavissa → uuden laitteen tila jäi tallentamatta."""
    await talo.tee("kytkinkohde_kokeile", talo.p(RASIA))
    await talo.paina("on")
    talo.aseta(RASIA, "unavailable")
    await talo.tee("kytkinkohde_kokeile", talo.p(LAMPPU))
    await talo.paina("on")
    await talo.k._tick()
    assert talo.tila(LAMPPU) == "on" and (await _koe(talo))["kesken"], "odottava palautus ei päätä uutta kokeilua"
    talo.aseta(RASIA, "on")
    await talo.k._tick()
    assert talo.tila(RASIA) == "off" and talo.tila(LAMPPU) == "on" and (await _koe(talo))["kesken"]
    await talo.tee("kytkinkohde_kokeile_lopeta")
    assert talo.tila(LAMPPU) == "off" and talo.k.palautus == {}


async def test_kokeilu_sailyttaa_ajastuksen(hass, talo):
    """Katselmus 29.12.2026: kokeilu sammutti ajastetun valon, jolloin «Sammuta itsestään» katosi."""
    await talo.tee("kytkinkohde_kirjoita", talo.p(LAMPPU))
    await talo.paina("on")
    asti = talo.k.ajastukset[LAMPPU]["asti"]
    await talo.tee("kytkinkohde_kokeile", talo.p(LAMPPU))
    await talo.paina("off")
    assert talo.tila(LAMPPU) == "off"
    await talo.tee("kytkinkohde_kokeile_lopeta")
    assert talo.tila(LAMPPU) == "on" and talo.k.ajastukset[LAMPPU]["asti"] == asti
    await talo.tee("kytkinkohde_kokeile", talo.p(LAMPPU))
    await talo.paina("on")
    n = len(talo.kutsut)
    await talo.aikaa(31)
    assert talo.tila(LAMPPU) == "on" and len(talo.kutsut) == n, "ei sammutusta kesken kokeilun"
    await talo.tee("kytkinkohde_kokeile_lopeta")
    await talo.k._tick()
    await valmis(hass)
    assert talo.tila(LAMPPU) == "off" and talo.k.ajastukset == {}


async def test_hetkellinen_kielto_ei_havita_ajastusta(hass, talo, monkeypatch):
    await talo.tee("kytkinkohde_kirjoita", talo.p(RASIA))
    await talo.paina("on")
    aito = talo.k.kielletty
    monkeypatch.setattr(talo.k, "kielletty", lambda *a, **k: True)
    await talo.aikaa(31)
    assert talo.tila(RASIA) == "on" and (RASIA, "turn_off") not in talo.kutsut
    monkeypatch.setattr(talo.k, "kielletty", aito)
    await talo.aikaa(0)
    assert talo.tila(RASIA) == "off"


@pytest.mark.parametrize("valissa, tila", [("ei", "off"), ("uudelleen", "on"), ("poissa", "on"), ("asukas", "on"), ("nappi", "on")])
async def test_pitkan_katkon_jalkeen_sammutus_vain_varmasti(hass, talo, valissa, tila):
    """Päätös 29.12.2026: yli 6 tunnin jälkeen sammutetaan vain, jos laite on ollut päällä koko ajan eikä kukaan ole ohjannut sitä."""
    loki = []
    hass.bus.async_listen("logbook_entry", lambda e: loki.append(e.data))
    await talo.tee("kytkinkohde_kirjoita", talo.p(LAMPPU))
    await talo.paina("on")
    if valissa == "uudelleen":
        await talo.uudelleen()
    if valissa == "poissa":
        talo.aseta(LAMPPU, "unavailable"), talo.aseta(LAMPPU, "on")
    if valissa == "asukas":
        talo.aseta(LAMPPU, "on", Context(user_id="a" * 32), color_temp=300)
    if valissa == "nappi":
        talo.aseta(LAMPPU, "on", brightness=9)
    await valmis(hass)
    await talo.aikaa(30 + 6 * 60 + 5)
    assert talo.tila(LAMPPU) == tila and talo.k.ajastukset == {}
    assert (talo.tulos()["syy"] == "sammutus_jai" and loki[0]["entity_id"] == LAMPPU) if tila == "on" else (talo.tulos()["ok"] and not loki)


async def test_saannon_ajan_poisto_peruu_ajastuksen(hass, talo):
    s = (await talo.tee("kytkinkohde_kirjoita", talo.p(LAMPPU)))["saanto"]
    await talo.paina("on")
    asti = talo.k.ajastukset[LAMPPU]["asti"]
    s = (await talo.tee("kytkinkohde_kirjoita", talo.p(LAMPPU, sammuu_min=60, korvaa=[s["tunnus"]])))["saanto"]
    await talo.tee("kytkinkohde_kirjoita", talo.p(RASIA, sammuu_min=None, korvaa=[s["tunnus"]]))
    assert talo.k.ajastukset[LAMPPU]["asti"] == asti, "muutettu aika koskee seuraavaa käynnistystä, eikä kohteen vaihto jätä vanhaa laitetta päälle"
    await talo.tee("kytkinkohde_kirjoita", talo.p(LAMPPU, sammuu_min=None, korvaa=[s["tunnus"]]))
    assert talo.k.ajastukset == {} and talo.tila(LAMPPU) == "on"


async def test_tilannetta_ei_ajeta_kokeessa(hass, talo):
    await _skriptit(hass, a={"sequence": [{"action": "light.turn_on", "target": {"entity_id": LAMPPU}}]})
    k = (await talo.tee("kytkinkohde_kokeile", talo.p("script.a")))["koe"]
    assert k["ajetaan"] is False
    await talo.paina("on")
    assert (await _koe(talo))["painikkeet"][0]["tulos"] == "kuultu" and talo.kutsut == []
    await talo.tee("kytkinkohde_kokeile_lopeta")


async def test_kokeilu_kertoo_vastaamattoman_laitteen(hass, talo):
    talo.rikki.add(RASIA)
    await talo.tee("kytkinkohde_kokeile", talo.p(RASIA))
    await talo.paina("on")
    await asyncio.sleep(0.3)
    assert (await _koe(talo))["painikkeet"][0] | {"kuultu": 0} == {"teko": "paalle", "kuultu": 0, "tulos": "virhe", "syy": "laite_ei_vastannut"}
    await talo.tee("kytkinkohde_kokeile_lopeta")


async def test_event_entiteetti_laukaisee_vain_oikealla_tyypilla(hass, talo):
    talo.aseta("event.nappi", "2026-12-29T10:00:00", event_type="short_press")
    await talo.tee("kytkinkohde_kirjoita", talo.p(LAMPPU, sammuu_min=None, kosteus_jatkaa=False, laukaisimet=[{"entity_id": "event.nappi", "tyyppi": "short_press", "teko": "vaihto"}]))
    talo.aseta("event.nappi", "2026-12-29T10:00:05", event_type="long_press")
    await valmis(hass)
    assert talo.tila(LAMPPU) == "off"
    talo.aseta("event.nappi", "2026-12-29T10:00:09", event_type="short_press")
    await valmis(hass)
    assert talo.tila(LAMPPU) == "on"
