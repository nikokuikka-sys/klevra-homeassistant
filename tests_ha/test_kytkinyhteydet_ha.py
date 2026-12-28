"""🔘 Kytkinten yhteydet ja painallukset aidolla Home Assistantilla ja tallentimella: kaksi samanlaista Zigbee-kytkintä, nukkuva kytkin ja Shelly. Keksityt laitteet."""
import asyncio
import time
import types

import pytest
import zigpy.zdo.types as zdo_t
from homeassistant.components.recorder import get_instance
from homeassistant.core import Context
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.klevra import kytkinkuuntelu as KK, kytkinyhteydet as Y
from custom_components.klevra.hallinta import Hallinta, Hylatty

K1, K2, UNI, VALO = (f"00:11:22:33:44:55:66:{x}" for x in ("01", "02", "03", "0a"))


@pytest.fixture(autouse=True)
async def _omat(recorder_mock, hass, enable_custom_integrations):
    return


class Zdo:
    def __init__(self, sivut=None, virhe=None):
        self.sivut, self.virhe, self.kutsut = sivut or [], virhe, []

    async def request(self, komento, alku):
        self.kutsut.append((komento, alku))
        if self.virhe:
            raise self.virhe
        kaikki = [r for s in self.sivut for r in s]
        n = 0
        for s in self.sivut:
            if n == alku:
                return [0, len(kaikki), alku, s]
            n += len(s)
        return [0x84, 0, 0, []]


def sidos(ep, ieee=None, ryhma=None, kl=6):
    d = types.SimpleNamespace(addrmode=1, nwk=ryhma) if ryhma is not None else types.SimpleNamespace(addrmode=3, ieee=ieee, endpoint=1)
    return types.SimpleNamespace(ClusterId=kl, SrcEndpoint=ep, DstAddress=d)


@pytest.fixture
async def koti(hass, monkeypatch):
    zha = MockConfigEntry(domain="zha")
    zha.add_to_hass(hass)
    d, e = dr.async_get(hass), er.async_get(hass)
    laite = {n: d.async_get_or_create(config_entry_id=zha.entry_id, identifiers={("zha", i)}, name=nimi, model=malli)
             for n, i, nimi, malli in (("k1", K1, "Kytkin 1", "ZG2833K4_EU06"), ("k2", K2, "Kytkin 2", "ZG2833K4_EU06"), ("uni", UNI, "Kytkin 5", "ZG2833K8_EU05"), ("valo", VALO, "Kattovalo", "LCT"))}
    eid = {}
    for n in ("a", "b"):
        l = laite["valo"] if n == "a" else d.async_get_or_create(config_entry_id=zha.entry_id, identifiers={("zha", VALO + n)}, name=n)
        eid[n] = e.async_get_or_create("light", "zha", n, device_id=l.id, suggested_object_id=n).entity_id
        hass.states.async_set(eid[n], "off")
    e.async_get_or_create("sensor", "zha", "akku", device_id=laite["uni"].id, original_device_class="battery", suggested_object_id="akku")
    hass.states.async_set("sensor.akku", "4")
    zdo = {n: Zdo() for n in laite}

    def z(n, ulos, **x):
        kl = {ep: {"in": {0: 1}, "out": {k: 1 for k in ulos}} for ep in (1, 2)}
        return types.SimpleNamespace(is_coordinator=False, async_get_std_clusters=lambda: kl, device_automation_triggers={}, device=types.SimpleNamespace(zdo=zdo[n]), **x)

    nyt = time.time()
    laitteet = {K1: z("k1", (6, 8), last_seen=nyt, lqi=200, rssi=-50), K2: z("k2", (6, 8), last_seen=nyt, lqi=90, rssi=-80), UNI: z("uni", (6, 8), last_seen=nyt - 5 * 86400, lqi=None, rssi=None),
                VALO: z("valo", ())}
    gw = types.SimpleNamespace(devices=laitteet, coordinator_zha_device=types.SimpleNamespace(ieee="ko:or"),
                               groups={5: types.SimpleNamespace(group_id=5, name="Aula", members=[types.SimpleNamespace(device=types.SimpleNamespace(ieee=VALO))])},
                               application_controller=types.SimpleNamespace(topology=types.SimpleNamespace(neighbors={VALO: [types.SimpleNamespace(ieee=K2, relationship=types.SimpleNamespace(name="Child"))]})))
    monkeypatch.setattr("homeassistant.components.zha.helpers.get_zha_gateway", lambda _h: gw)
    monkeypatch.setattr(Y, "KOE_ODOTUS_S", .2)
    k = types.SimpleNamespace(hass=hass, laite=laite, eid=eid, zdo=zdo, gw=gw, kuuntelu=Y.hae(hass), h=Hallinta(hass), alusta=zha)

    def paina(n, komento, ep=1):
        c = Context()
        hass.bus.async_fire("zha_event", {"device_ieee": {"k1": K1, "k2": K2, "uni": UNI}[n], "device_id": laite[n].id, "endpoint_id": ep, "cluster_id": 6, "command": komento, "args": []}, context=c)
        return c

    k.paina = paina
    yield k
    k.kuuntelu.lopeta()
    await hass.async_block_till_done()


async def kaynnista(k):
    await k.kuuntelu.kaynnista()
    if k.kuuntelu._lukutehtava:
        await k.kuuntelu._lukutehtava
    await k.hass.async_block_till_done()


async def test_kaksi_samanlaista_ja_nukkuva(hass, koti, monkeypatch):
    monkeypatch.setattr(KK, "TUPLARIVI_S", 0)      # testin painallukset ovat millisekuntien päässä toisistaan
    await kaynnista(koti)
    for i in range(4):
        for n, v in (("k1", "a"), ("k2", "b")):
            for ele, tila in (("on", "on"), ("off", "off")):
                koti.paina(n, ele)
                await hass.async_block_till_done()
                hass.states.async_set(koti.eid[v], tila)
                await hass.async_block_till_done()
    # Painallukset ovat testissä lähekkäin: ajat levitetään, sisältö on aito.
    l, t = koti.kuuntelu.loki, time.time() - 50000
    for i, (p, v) in enumerate(zip(l.painallukset, l.vaihdot)):
        p[0], v[0] = t + 1000 * i, t + 1000 * i + .5
    l.alkoi = t - 10
    y = (await koti.h._kytkin_yhteydet({}))["kytkin_yhteydet"]
    ky = {x["nimi"]: x for x in y["kytkimet"]}
    assert set(ky) == {"Kytkin 1", "Kytkin 2", "Kytkin 5"}
    assert ky["Kytkin 5"]["paristo"] == 4 and ky["Kytkin 5"]["kuultu"] < time.time() - 4 * 86400 and ky["Kytkin 2"]["reititin"] == "Kattovalo"
    assert ky["Kytkin 1"]["kanavat"] == [1, 2] and ky["Kytkin 1"]["ulos"] == {"1": [6, 8], "2": [6, 8]} and ky["Kytkin 1"]["laitteen_eleet"] == []
    opitut = {(p["laite"], p["tapa"], v["entiteetti"]) for p in y["painallukset"] for v in p["vasteet"] if v["opittu"]}
    assert opitut == {(koti.laite[k].id, e, koti.eid[v]) for k, v in (("k1", "a"), ("k2", "b")) for e in ("paalle", "pois")}
    assert all(not z.kutsut for z in koti.zdo.values()), "lukeminen ei saa lähettää mitään"


async def test_automaatio_erotetaan_suorasta_ja_kohteet(hass, koti):
    async def _valo(call):
        if hass.states.get(call.data["entity_id"][0]) is None:
            return
        hass.states.async_set(call.data["entity_id"][0], "on" if call.service == "turn_on" else "off", context=call.context)

    hass.services.async_register("light", "turn_on", _valo)
    hass.services.async_register("light", "turn_off", _valo)
    assert await async_setup_component(hass, "automation", {"automation": [
        {"id": "x", "alias": "Kytkin 1 valo", "triggers": [{"trigger": "event", "event_type": "zha_event", "event_data": {"device_ieee": K1, "command": "on"}}],
         "actions": [{"action": "light.turn_on", "target": {"entity_id": koti.eid["a"]}}, {"action": "light.turn_on", "target": {"entity_id": "light.poistettu"}, "enabled": True}]},
        {"id": "p", "alias": "Pois päältä", "initial_state": False, "triggers": [{"trigger": "event", "event_type": "zha_event", "event_data": {"device_id": "x"}}], "actions": []}]})
    await kaynnista(koti)
    await koti.h._kytkin_kokeilu({})
    koti.paina("k1", "on")
    await hass.async_block_till_done()
    await hass.services.async_call("light", "turn_on", {"entity_id": [koti.eid["b"]]}, blocking=True)
    await hass.async_block_till_done()
    v = {x[1]: x[3:5] for x in koti.kuuntelu.loki.vaihdot}
    assert v[koti.eid["a"]] == ["automaatio", "automation.kytkin_1_valo"] and v[koti.eid["b"]] == ["muu", None]
    r = koti.kuuntelu.koe_tila()["painallukset"]
    assert len(r) == 1 and [x["entiteetti"] for x in r[0]["valot"]] == [koti.eid["a"]] and r[0]["valot"][0]["reitti"] == "automaatio"
    a = {x["nimi"]: x for x in (await koti.h._kytkin_yhteydet({}))["kytkin_yhteydet"]["automaatiot"]}
    assert a["Kytkin 1 valo"]["laukaisimet"] == [{"laite": koti.laite["k1"].id, "kanava": None, "tapa": "paalle"}]
    assert a["Kytkin 1 valo"]["kohteet"] == [koti.eid["a"]] and a["Kytkin 1 valo"]["puuttuvia"] == 1 and a["Kytkin 1 valo"]["paalla"]
    assert a["Pois päältä"]["paalla"] is False


async def test_kokeilu_vain_kuuntelee_ja_taulukko_vain_painalluksesta(hass, koti):
    await kaynnista(koti)
    kutsut = []
    hass.bus.async_listen("call_service", lambda e: kutsut.append(e))
    koti.zdo["k1"].sivut = [[sidos(1, VALO), sidos(1, VALO, kl=8)], [sidos(2, ryhma=5), sidos(1, "ko:or")]]
    k = (await koti.h._kytkin_kokeilu({"laite_id": koti.laite["k1"].id, "lue_yhteydet": True}))["kytkin_kokeilu"]
    assert k["yhteydet"] == "odottaa_painallusta" and k["tila"] == "kuuntelee" and 58 <= k["jaljella_s"] <= 60
    koti.paina("k2", "on")            # toinen kytkin: kerrotaan, mutta ei taulukon lukua
    await hass.async_block_till_done()
    assert [r["laite"] for r in koti.kuuntelu.koe_tila()["painallukset"]] == [koti.laite["k2"].id] and koti.kuuntelu.koe_tila()["yhteydet"] == "odottaa_painallusta"
    assert not koti.zdo["k1"].kutsut and not koti.zdo["k2"].kutsut
    odota = hass.async_create_task(koti.h._kytkin_kokeilu_tila({"id": k["id"], "versio": koti.kuuntelu.koe_tila()["versio"]}))
    await asyncio.sleep(0)
    koti.paina("k1", "off", 2)
    t = (await odota)["kytkin_kokeilu"]
    assert t["painallukset"][1]["kanava"] == 2 and t["painallukset"][1]["tapa"] == "pois"
    await hass.async_block_till_done(wait_background_tasks=True)
    assert koti.kuuntelu.koe_tila()["yhteydet"] == "luettu"
    assert koti.zdo["k1"].kutsut == [(zdo_t.ZDOCmd.Mgmt_Bind_req, 0), (zdo_t.ZDOCmd.Mgmt_Bind_req, 2)] and not koti.zdo["k2"].kutsut
    koti.paina("k1", "on")            # toinen painallus ei lue uudelleen
    await hass.async_block_till_done(wait_background_tasks=True)
    assert len(koti.zdo["k1"].kutsut) == 2 and kutsut == []
    y = (await koti.h._kytkin_yhteydet({}))["kytkin_yhteydet"]
    s = next(x for x in y["kytkimet"] if x["nimi"] == "Kytkin 1")["sidonnat"]
    assert [(x["kanava"], x["lahde"], x["ryhma"], x["kohteet"]) for x in s] == [(1, "kytkin", None, [koti.eid["a"]]), (2, "kytkin", 5, [koti.eid["a"]])]
    assert not any(x["poistettu"] for x in s)
    # Vain luettu tieto: kanavalla 1 on jo sidonta kotiin. Lukematon kytkin: kenttä puuttuu = ei tiedetä.
    kk = {x["nimi"]: x for x in y["kytkimet"]}
    assert kk["Kytkin 1"]["koti_kanavat"] == [1] and "koti_kanavat" not in kk["Kytkin 2"]
    koti.kuuntelu.taulut[koti.laite["k1"].id]["rivit"] = [{"kanava": 1, "kohde": VALO}]
    kk = {x["nimi"]: x for x in (await koti.h._kytkin_yhteydet({}))["kytkin_yhteydet"]["kytkimet"]}
    assert kk["Kytkin 1"]["koti_kanavat"] == []
    del koti.kuuntelu.taulut[koti.laite["k1"].id]["koti_tunnettu"]       # ennen 1.168.4 luettu taulukko ei todista puuttumista
    kk = {x["nimi"]: x for x in (await koti.h._kytkin_yhteydet({}))["kytkin_yhteydet"]["kytkimet"]}
    assert "koti_kanavat" not in kk["Kytkin 1"]
    koti.kuuntelu.taulut[koti.laite["k1"].id]["rivit"] = [{"kanava": 1, "kohde": VALO}, {"kanava": 2, "ryhma": 5}, {"kanava": 1, "koti": True}]
    # Klevrasta tehty sidonta: poistettu kohde kerrotaan poistettuna, sama yhteys ei tule kahdesti.
    y = await koti.kuuntelu.yhteydet([{"kytkin": koti.laite["k1"].id, "kanava": 1, "kohde": koti.laite["valo"].id}, {"kytkin": koti.laite["k1"].id, "kanava": 2, "kohde": "poissa", "kohde_nimi": "Vanha"}], koti.gw)
    s = next(x for x in y["kytkimet"] if x["nimi"] == "Kytkin 1")["sidonnat"]
    assert [(x["kanava"], x["lahde"], x["poistettu"], x["nimi"]) for x in s] == [(1, "klevra", False, None), (2, "klevra", True, "Vanha"), (2, "kytkin", False, None)]


async def test_valo_ilman_painallusta(hass, koti):
    """Painike, joka on sidottu vain valoon: mikään kytkin ei kuulu kotiin, mutta valon vaihto kerrotaan. Sovellus ja automaatio eivät ole painikkeita."""
    await kaynnista(koti)
    a, b = koti.eid["a"], koti.eid["b"]

    async def aseta(e, tila, ctx=None, **x):
        hass.states.async_set(e, tila, x, context=ctx)
        await hass.async_block_till_done()

    await aseta(a, "on")                   # ennen kokeilua: ei kuulu siihen
    k = (await koti.h._kytkin_kokeilu({}))["kytkin_kokeilu"]
    assert k["ilman_painallusta"] == [] and k["jatkettavissa"] is True
    await aseta(b, "on")
    t = koti.kuuntelu.koe_tila()
    assert [(x["entiteetti"], x["paalla"]) for x in t["ilman_painallusta"]] == [(b, True)] and t["painallukset"] == [] and t["versio"] > k["versio"]
    assert abs(t["ilman_painallusta"][0]["t"] - time.time()) < 5
    # Sovellus (käyttäjä) ja automaatio (kutsun konteksti) eivät tule listalle.
    await aseta(b, "off", Context(user_id="u1"))
    c = Context()
    hass.bus.async_fire("automation_triggered", {"entity_id": "automation.x", "name": "x"}, context=c)
    await hass.async_block_till_done()
    await aseta(b, "on", c)
    await aseta(b, "off", Context(parent_id=c.id))
    assert len(koti.kuuntelu.koe_tila()["ilman_painallusta"]) == 1
    # Kuultu painallus vie valonsa riville. Saman valon toinen vaihto samalla rivillä ei katoa.
    koti.paina("k1", "on")
    await hass.async_block_till_done()
    await aseta(b, "on")
    t = koti.kuuntelu.koe_tila()
    assert [v["entiteetti"] for v in t["painallukset"][0]["valot"]] == [b] and len(t["ilman_painallusta"]) == 1
    await aseta(b, "off")
    t = koti.kuuntelu.koe_tila()
    assert len(t["painallukset"][0]["valot"]) == 1 and [(x["entiteetti"], x["paalla"]) for x in t["ilman_painallusta"]] == [(b, True), (b, False)]
    assert len({x["id"] for x in t["ilman_painallusta"] + t["painallukset"]}) == 3
    # Painalluksesta käynnistynyt automaatio vaihtaa saman valon kahdesti: toinenkaan vaihto ei ole «ilman painallusta».
    for x in koti.kuuntelu._koe.irto:
        x["t"] -= 5
    c = koti.paina("k2", "on")
    au = Context(parent_id=c.id)
    hass.bus.async_fire("automation_triggered", {"entity_id": "automation.y", "name": "y"}, context=au)
    await hass.async_block_till_done()
    await aseta(b, "on", au)
    await aseta(b, "off", au)
    t = koti.kuuntelu.koe_tila()
    assert t["painallukset"][-1]["valot"][0]["reitti"] == "automaatio" and len(t["ilman_painallusta"]) == 2
    # Home Assistantin ryhmä seuraa jäseniään: siitä ei kysytä. Vilkkuva laite ei täytä listaa.
    koti.kuuntelu._koe.rivit.clear()
    hass.states.async_set("light.ryhma", "off", {"entity_id": [a, b]})
    await aseta("light.ryhma", "on", entity_id=[a, b])
    for i in range(12):
        await aseta(a, "off" if i % 2 == 0 else "on")
    irto = koti.kuuntelu.koe_tila()["ilman_painallusta"]
    assert "light.ryhma" not in {x["entiteetti"] for x in irto} and sum(x["entiteetti"] == a for x in irto) == Y.KOE_IRTO_SAMA
    assert koti.kuuntelu.koe_tila()["irto_katkaistu"] is False
    koti.kuuntelu._koe.irto[:] = [{"id": 100 + i, "entiteetti": f"light.x{i}", "paalla": True, "t": time.time(), "versio": 1} for i in range(Y.KOE_IRTO)]
    await aseta(b, "on")
    t = koti.kuuntelu.koe_tila()
    assert len(t["ilman_painallusta"]) == Y.KOE_IRTO and t["irto_katkaistu"] is True
    # Kokeilun jälkeen ei kerrota.
    koti.kuuntelu._koe.irto.clear()
    koti.kuuntelu._koe.asti = time.time() - 1
    await aseta(b, "off")
    assert koti.kuuntelu.koe_tila()["ilman_painallusta"] == []


async def test_valo_ennen_omaa_painallustaan(hass, koti):
    """Valon tila ehtii kotiin ennen painalluksen viestiä: enintään ETUAIKA_S vanha irtovalo siirtyy painallukselle, eikä yhteys vahvistu itsestään."""
    await kaynnista(koti)
    await koti.h._kytkin_kokeilu({})
    k = koti.kuuntelu._koe
    for e in ("a", "b"):
        hass.states.async_set(koti.eid[e], "on")
        await hass.async_block_till_done()
    k.irto[0]["t"] -= KK.ETUAIKA_S + .5          # a vaihtui selvästi aiemmin
    koti.paina("k1", "stop")
    await hass.async_block_till_done()
    assert len(k.irto) == 2                      # vapautus ei selitä valoa
    koti.paina("k1", "on")
    await hass.async_block_till_done()
    t = koti.kuuntelu.koe_tila()
    r = t["painallukset"][-1]
    assert [x["entiteetti"] for x in t["ilman_painallusta"]] == [koti.eid["a"]]
    assert r["tapa"] == "paalle" and r["lahella"] is True and r["valot"] == [{"entiteetti": koti.eid["b"], "paalla": True, "viive_ms": 0, "reitti": None}]
    # Juuri vaihtunut valo ja painalluksen oma automaatio: automaation vaihto korvaa arvauksen.
    hass.states.async_set(koti.eid["b"], "off")
    await hass.async_block_till_done()
    c = koti.paina("k2", "on")
    await hass.async_block_till_done()
    r = koti.kuuntelu.koe_tila()["painallukset"][-1]
    assert r["lahella"] is True and [(v["paalla"], v["reitti"]) for v in r["valot"]] == [(False, None)]
    au = Context(parent_id=c.id)
    hass.bus.async_fire("automation_triggered", {"entity_id": "automation.y", "name": "y"}, context=au)
    await hass.async_block_till_done()
    hass.states.async_set(koti.eid["b"], "on", context=au)
    await hass.async_block_till_done()
    assert [(v["paalla"], v["reitti"]) for v in koti.kuuntelu.koe_tila()["painallukset"][-1]["valot"]] == [(True, "automaatio")]
    for x in k.irto:
        x["t"] -= 5
    koti.paina("k1", "off")
    await hass.async_block_till_done()
    r = koti.kuuntelu.koe_tila()["painallukset"][-1]
    assert r["lahella"] is False and r["valot"] == []


async def test_jatko_ei_katkaise_kuuntelua(hass, koti, monkeypatch):
    """`jatka` antaa samalle kokeilulle aikaa: tunnus, rivit ja numerot säilyvät. Vain kuitattu ja valmis rivi poistuu."""
    await kaynnista(koti)
    u = koti.kuuntelu
    k = (await koti.h._kytkin_kokeilu({}))["kytkin_kokeilu"]
    koti.paina("k1", "on")
    await hass.async_block_till_done()
    koe = u._koe
    koe.asti = time.time() + 3
    j = (await koti.h._kytkin_kokeilu({"jatka": k["id"], "kuitattu": koe.versio}))["kytkin_kokeilu"]
    assert j["id"] == k["id"] and u._koe is koe and j["jaljella_s"] >= 59 and [r["id"] for r in j["painallukset"]] == [1]      # tuore rivi voi vielä saada valon
    koti.paina("k2", "on")
    await hass.async_block_till_done()
    hass.states.async_set(koti.eid["b"], "on")
    await hass.async_block_till_done()
    assert [(r["id"], len(r["valot"])) for r in u.koe_tila()["painallukset"]] == [(1, 0), (2, 1)]
    # Vanha rivi: poistuu vasta, kun palvelin on nähnyt sen viimeisen muutoksen, ja vain alusta.
    nahty = koe.rivit[0]["versio"]
    for r in koe.rivit:
        r["t"] -= 30
    j = await u.kokeile(jatka=k["id"])
    assert [r["id"] for r in j["painallukset"]] == [1, 2]
    j = await u.kokeile(jatka=k["id"], kuitattu=True)
    assert len(j["painallukset"]) == 2
    j = await u.kokeile(jatka=k["id"], kuitattu=nahty)
    assert [r["id"] for r in j["painallukset"]] == [2]
    j = await u.kokeile(jatka=k["id"], kuitattu=koe.versio)
    assert j["painallukset"] == []
    koti.paina("k1", "off")
    await hass.async_block_till_done()
    assert [r["id"] for r in u.koe_tila()["painallukset"]] == [3]
    # Juuri päättynyt jatkuu samana. Katto 16 min: sen jälkeen, tuntemattomalla tunnuksella ja ilman tunnusta alkaa uusi.
    koe.asti = time.time() - 2
    assert (await u.kokeile(jatka=k["id"]))["tila"] == "kuuntelee" and u._koe is koe
    koe.alku = time.time() - Y.KOE_ENINTAAN_S + 10
    koe.asti = time.time() + 1
    assert (await u.kokeile(jatka=k["id"]))["jaljella_s"] <= 10
    koe.alku -= 20
    await asyncio.sleep(.002)
    uusi = await u.kokeile(jatka=k["id"])
    assert uusi["id"] != k["id"] and uusi["painallukset"] == [] and koe.asti <= time.time()
    await asyncio.sleep(.002)
    assert (await u.kokeile(jatka="abc123"))["id"] != uusi["id"]
    # Seuranta pois: ei jatku.
    nyt = u._koe.id
    await u.aseta(False)
    with pytest.raises(Hylatty):
        await koti.h._kytkin_kokeilu({"jatka": nyt})


async def test_nukkuva_ei_vastaa_eika_uusita(hass, koti):
    await kaynnista(koti)
    koti.zdo["uni"].virhe = TimeoutError()
    await koti.h._kytkin_kokeilu({"laite_id": koti.laite["uni"].id, "lue_yhteydet": True})
    koti.paina("uni", "on")
    await hass.async_block_till_done(wait_background_tasks=True)
    assert koti.kuuntelu.koe_tila()["yhteydet"] == "ei_vastannut" and len(koti.zdo["uni"].kutsut) == 1 and koti.kuuntelu.taulut == {}


async def test_suoraan_valoon_sidottu_luetaan_ilman_painallusta(hass, koti, monkeypatch):
    """Painallus ei kuulu kotiin: enintään kolme yksittäistä kyselyä, ja vain omistajan pyytämässä kokeilussa."""
    monkeypatch.setattr(Y, "HILJAA_YRITYKSET_S", (0, 0, 0))
    await kaynnista(koti)
    koti.zdo["k1"].virhe = TimeoutError()
    await koti.h._kytkin_kokeilu({"laite_id": koti.laite["k1"].id, "lue_yhteydet": True})
    await hass.async_block_till_done(wait_background_tasks=True)
    assert len(koti.zdo["k1"].kutsut) == 3 and koti.kuuntelu.koe_tila()["yhteydet"] == "odottaa_painallusta"
    koti.zdo["k2"].sivut = [[sidos(1, VALO)]]
    await koti.h._kytkin_kokeilu({"laite_id": koti.laite["k2"].id, "lue_yhteydet": True})
    await hass.async_block_till_done(wait_background_tasks=True)
    assert len(koti.zdo["k2"].kutsut) == 1 and koti.kuuntelu.koe_tila()["yhteydet"] == "luettu"
    await koti.h._kytkin_kokeilu({"laite_id": koti.laite["uni"].id})
    await hass.async_block_till_done(wait_background_tasks=True)
    assert not koti.zdo["uni"].kutsut


def test_koordinaattorin_nimi_on_zhan_oma():
    """Tynkä ei saa peittää väärää nimeä: kentän pitää olla asennetussa ZHA-kirjastossa ja koodissa."""
    import inspect

    from zha.application.gateway import Gateway
    assert "self.coordinator_zha_device" in inspect.getsource(Gateway.__init__)
    assert '"coordinator_zha_device"' in inspect.getsource(Y) and '"coordinator_device"' not in inspect.getsource(Y)


async def test_lukuja_enintaan_kolme_ja_painallus_kesken_luvun(hass, koti, monkeypatch):
    monkeypatch.setattr(Y, "HILJAA_YRITYKSET_S", (0, 0, .3))
    await kaynnista(koti)
    portti, z = asyncio.Event(), koti.zdo["k1"]
    aito = z.request

    async def hidas(komento, alku):
        await portti.wait()
        return await aito(komento, alku)

    z.request, z.sivut = hidas, [[sidos(1, VALO)]]
    await koti.h._kytkin_kokeilu({"laite_id": koti.laite["k1"].id, "lue_yhteydet": True})
    await asyncio.sleep(.05)
    koti.paina("k1", "on")                       # hiljainen luku on kesken
    await asyncio.sleep(.05)
    assert koti.kuuntelu.koe_tila()["yhteydet"] == "luetaan"
    portti.set()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert koti.kuuntelu.koe_tila()["yhteydet"] == "luettu" and len(z.kutsut) == 1
    # Kesken ollut luku epäonnistui: painallus herätti kytkimen, joten yksi uusi luku.
    portti.clear()
    vastaukset = [TimeoutError(), None]

    async def eka_pettaa(komento, alku):
        await portti.wait()
        v = vastaukset.pop(0)
        if v:
            z.kutsut.append("virhe")
            raise v
        return await aito(komento, alku)

    z.request, z.kutsut = eka_pettaa, []
    await koti.h._kytkin_kokeilu({"laite_id": koti.laite["k1"].id, "lue_yhteydet": True})
    await asyncio.sleep(.05)
    koti.paina("k1", "off")
    await asyncio.sleep(.05)
    portti.set()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert koti.kuuntelu.koe_tila()["yhteydet"] == "luettu" and len(z.kutsut) == 2
    # Kiintiö on yhteinen: kolme hiljaista lukua, eikä painallus enää lisää neljättä.
    z.request, z.kutsut, z.virhe = aito, [], TimeoutError()
    await koti.h._kytkin_kokeilu({"laite_id": koti.laite["k1"].id, "lue_yhteydet": True})
    await hass.async_block_till_done(wait_background_tasks=True)
    koti.paina("k1", "on")
    await hass.async_block_till_done(wait_background_tasks=True)
    assert len(z.kutsut) == 3 and koti.kuuntelu.koe_tila()["yhteydet"] == "ei_vastannut"


def test_laiterekisteria_ei_lueta_vanhentuneella_tavalla():
    import inspect
    assert "rek.devices" not in inspect.getsource(Y) and "l.config_entries" not in inspect.getsource(Y)


async def test_zha_antaa_vuoron(hass, koti, monkeypatch):
    """Suuri Zigbee-verkko ei saa pysäyttää Home Assistantia: muut tehtävät pääsevät väliin."""
    await kaynnista(koti)
    for i in range(60):
        koti.gw.devices[f"ff:{i}"] = koti.gw.devices[K1]
    vuorot, kesken = [], True

    async def muu():
        while kesken:
            vuorot.append(1)
            await asyncio.sleep(0)
    t = hass.async_create_task(muu())
    await koti.kuuntelu._zha(koti.gw, dr.async_get(hass), lambda *a, **k: None, [], {}, {})
    kesken = False
    await t
    assert len(vuorot) >= 5


def test_uusinta_pois_vain_kun_zigpy_tukee():
    async def uusi(komento, *args, retries=3):
        return None

    async def vanha(komento, *args, **kwargs):
        return None
    assert Y._ilman_uusintaa(uusi) == {"retries": 0} and Y._ilman_uusintaa(vanha) == {}


async def test_luku_ilman_uusintaa_ja_korvattu_kokeilu_ei_lue(hass, koti, monkeypatch):
    monkeypatch.setattr(Y, "HILJAA_YRITYKSET_S", (0,))
    await kaynnista(koti)
    portti, uusinnat = asyncio.Event(), []

    async def uusi_zigpy(komento, alku, retries=5):
        uusinnat.append(retries)
        await portti.wait()
        return [0, 1, 0, [sidos(1, VALO)]]
    koti.zdo["k1"].request = uusi_zigpy
    for n in ("k1", "k2", "uni"):                # k2 jää odottamaan k1:n lukua, ja kokeilu vaihtuu ennen sen vuoroa
        await koti.h._kytkin_kokeilu({"laite_id": koti.laite[n].id, "lue_yhteydet": True})
        await asyncio.sleep(.05)
    portti.set()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert uusinnat == [0] and koti.zdo["k2"].kutsut == [] and len(koti.zdo["uni"].kutsut) == 1


async def test_poistettu_ei_palaa_tallentimesta(hass, koti, monkeypatch):
    koti.paina("k1", "on")
    await hass.async_block_till_done()
    await hass.async_add_executor_job(get_instance(hass).block_till_done)
    k = koti.kuuntelu
    await kaynnista(koti)
    assert len(k.loki.painallukset) == 1
    await koti.h._kytkin_seuranta({"kaytossa": False})
    koti.paina("k1", "off")                      # seuranta pois: ei saa näkyä koskaan
    await hass.async_block_till_done()
    await hass.async_add_executor_job(get_instance(hass).block_till_done)
    await koti.h._kytkin_seuranta({"kaytossa": True})
    if k._lukutehtava:
        await k._lukutehtava
    assert k.loki.painallukset == [] and k.historia == "tyhjennetty"
    # «Tyhjennä» ja poiskytkentä kesken luvun.
    aito = Y._lue_tallennin
    for teko in ({"tyhjenna": True}, {"kaytossa": False}):
        import threading
        alkoi, jatka = threading.Event(), threading.Event()

        def hidas(*a):
            alkoi.set()
            jatka.wait(5)
            return aito(*a)
        monkeypatch.setattr(Y, "_lue_tallennin", hidas)
        k.historia = None
        luku = hass.async_create_task(k.lue_historia())
        await hass.async_add_executor_job(alkoi.wait, 5)
        await koti.h._kytkin_seuranta(teko)
        if "kaytossa" in teko:
            await koti.h._kytkin_seuranta({"kaytossa": True})
        jatka.set()
        await luku
        assert k.loki.painallukset == [] and k.historia == "tyhjennetty", teko


async def test_hidas_valo_ei_vahvista_vaaraa_painiketta(hass, koti):
    """🔴 k2:n valo vaihtuu 4 s kuluttua, ja k1 painettiin juuri ennen: rivi näkyy, mutta sitä ei saa vahvistaa itsestään."""
    await kaynnista(koti)
    await koti.h._kytkin_kokeilu({"laite_id": koti.laite["k1"].id})
    koti.paina("k2", "on")
    await hass.async_block_till_done()
    for r in koti.kuuntelu.loki.painallukset:
        r[0] -= 4
    koti.paina("k1", "on")
    hass.states.async_set(koti.eid["a"], "on")
    await hass.async_block_till_done()
    r = koti.kuuntelu.koe_tila()["painallukset"][-1]
    assert len(r["valot"]) == 1 and r["sekava"] is False and r["lahella"] is True
    koti.kuuntelu.loki.painallukset.clear()
    await koti.h._kytkin_kokeilu({"laite_id": koti.laite["k1"].id})
    koti.paina("k1", "off")
    hass.states.async_set(koti.eid["a"], "off")
    await hass.async_block_till_done()
    assert koti.kuuntelu.koe_tila()["painallukset"][-1]["lahella"] is False
    # Toinen kytkin ei täytä listaa.
    await koti.h._kytkin_kokeilu({"laite_id": koti.laite["k1"].id})
    for i in range(30):
        koti.kuuntelu._painettu(time.time() + i * 0.3 / 30 + i, koti.laite["k2"].id, 1, "paalle")
    assert len(koti.kuuntelu.koe_tila()["painallukset"]) == 20


async def test_toinen_painike_samassa_ikkunassa_on_sekava(hass, koti):
    await kaynnista(koti)
    await koti.h._kytkin_kokeilu({"laite_id": koti.laite["k1"].id})
    koti.paina("k2", "on")                       # toinen kytkin, jota kokeilu ei näytä
    await hass.async_block_till_done()
    koti.paina("k1", "on")
    hass.states.async_set(koti.eid["a"], "on")
    await hass.async_block_till_done()
    assert [(r["sekava"], len(r["valot"])) for r in koti.kuuntelu.koe_tila()["painallukset"]] == [(False, 0), (True, 1)]   # toisen kytkimen painallus näkyy myös
    koti.kuuntelu.loki.painallukset.clear()
    await koti.h._kytkin_kokeilu({"laite_id": koti.laite["k1"].id})
    koti.paina("k1", "off")
    hass.states.async_set(koti.eid["a"], "off")
    await hass.async_block_till_done()
    assert koti.kuuntelu.koe_tila()["painallukset"][0]["sekava"] is False
    koti.paina("k2", "off")                      # heti valon jälkeen: valo saattoi olla tämän
    await hass.async_block_till_done()
    assert koti.kuuntelu.koe_tila()["painallukset"][0]["sekava"] is True
    # Automaation ketju todistaa painikkeen: toinen painallus ei sotke.
    await koti.h._kytkin_kokeilu({"laite_id": koti.laite["k1"].id})
    koti.paina("k2", "on")
    c = koti.paina("k1", "on")
    hass.states.async_set(koti.eid["b"], "on", context=Context(parent_id=c.id))
    await hass.async_block_till_done()
    r = koti.kuuntelu.koe_tila()["painallukset"][-1]
    assert r["valot"][0]["reitti"] == "automaatio" and r["sekava"] is False


async def test_katko_uudelleenkaynnistyksen_yli(hass, koti):
    await kaynnista(koti)
    k = koti.kuuntelu
    for e in ("light.palasi", "light.poissa", "light.poistettu"):
        hass.states.async_set(e, "on")
        hass.states.async_set(e, "unavailable")
    await hass.async_block_till_done()
    hass.states.async_remove("light.poistettu")
    await hass.async_block_till_done()
    assert {r[1] for r in k.loki.katkot if r[2] is None} == {"light.palasi", "light.poissa"}
    # Pelkkä merkinnän uudelleenlataus: sama olio, varastoa ei lueta.
    k.lopeta()
    hass.states.async_set("light.palasi", "on")   # kuuntelu ei ole käynnissä
    await k.kaynnista()
    assert {r[1] for r in k.loki.katkot if r[2] is None} == {"light.poissa"} and k.loki.painallukset == []
    hass.states.async_set("light.palasi", "unavailable")
    await hass.async_block_till_done()
    assert {r[1] for r in k.loki.katkot if r[2] is None} == {"light.palasi", "light.poissa"}
    await k.talleta()
    k.lopeta()
    hass.states.async_set("light.palasi", "on")
    uusi = Y.Kytkinkuuntelu(hass)
    await uusi.kaynnista()
    assert {r[1] for r in uusi.loki.katkot if r[2] is None} == {"light.poissa"}
    uusi.lopeta()


async def test_seuranta_pois_poistaa_ja_sailyy(hass, koti, hass_storage):
    await kaynnista(koti)
    koti.paina("k1", "on")
    await hass.async_block_till_done()
    await koti.kuuntelu.talleta()
    assert hass_storage[Y.VARASTO]["data"]["loki"]["painallukset"]
    assert (await koti.h._kytkin_seuranta({"kaytossa": False})) == {"kytkin_seuranta": {"kaytossa": False}}
    assert hass_storage[Y.VARASTO]["data"]["loki"] is None
    koti.paina("k1", "on")
    await hass.async_block_till_done()
    assert koti.kuuntelu.loki.painallukset == [] and (await koti.h._kytkin_yhteydet({}))["kytkin_yhteydet"]["painallukset"] == []
    with pytest.raises(Hylatty, match="seuranta_pois"):
        await koti.h._kytkin_kokeilu({})
    uusi = Y.Kytkinkuuntelu(hass)
    await uusi.kaynnista()
    assert uusi.kaytossa is False and uusi._irrota == []
    await koti.kuuntelu.poista()
    assert Y.VARASTO not in hass_storage


async def test_tyhjennys_ja_paivasummat(hass, koti, hass_storage):
    await kaynnista(koti)
    k, nyt = koti.kuuntelu, time.time()
    k.loki.alkoi = nyt - 6 * 86400
    k.loki.painallukset = [[nyt - 3 * 86400 + i * 60, koti.laite["k1"].id, 1, "paalle"] for i in range(3)]
    y = (await koti.h._kytkin_yhteydet({}))["kytkin_yhteydet"]
    assert sum(r["painalluksia"] for r in y["paivat"] if r["kohde"] is None) == 3 and all(len(r["paiva"]) == 10 for r in y["paivat"])
    assert (await koti.h._kytkin_seuranta({"tyhjenna": True}))["kytkin_seuranta"] == {"kaytossa": True, "tyhjennetty": True}
    assert k.loki.painallukset == [] and hass_storage[Y.VARASTO]["data"]["historia"] == "tyhjennetty" and (await koti.h._kytkin_yhteydet({}))["kytkin_yhteydet"]["paivat"] == []
    koti.paina("k1", "on")
    await hass.async_block_till_done()
    assert len(k.loki.painallukset) == 1          # seuranta jatkuu


async def test_katko_ei_ole_vaihto_eika_vanha_leima_painallus(hass, koti):
    await kaynnista(koti)
    k = koti.kuuntelu
    for tila in ("on", "unavailable", "off", "on"):
        hass.states.async_set("light.katko", tila)
        await hass.async_block_till_done()
    assert [v[2] for v in k.loki.vaihdot if v[1] == "light.katko"] == [True] and len(k.loki.katkot) == 1 and k.loki.katkot[0][2] is not None
    from homeassistant.helpers import entity_registry as er
    ev = er.async_get(hass).async_get_or_create("event", "shelly", "vanha-leima", device_id=koti.laite["k1"].id).entity_id
    hass.states.async_set(ev, "unknown", {"event_types": ["single_push"]})
    hass.states.async_set(ev, "2026-12-20T10:00:00.000+00:00", {"event_type": "single_push", "event_types": ["single_push"]})
    await hass.async_block_till_done()
    assert not k.loki.painallukset


async def test_osin_jaettu_koti_ei_nae(hass, koti):
    koti.h.rajattu = lambda: True
    for x in ("_kytkin_yhteydet", "_kytkin_kokeilu", "_kytkin_kokeilu_tila", "_kytkin_seuranta"):
        with pytest.raises(Hylatty, match="vain_omistaja"):
            await getattr(koti.h, x)({"kaytossa": True})


async def test_menneet_painallukset_tallentimesta(hass, koti):
    """Ennen päivitystä tehdyt painallukset: Zigbee ja Shelly. Sovelluksesta tehty vaihto ei opeta."""
    sh = MockConfigEntry(domain="shelly")
    sh.add_to_hass(hass)
    l = dr.async_get(hass).async_get_or_create(config_entry_id=sh.entry_id, identifiers={("shelly", "x")}, name="Shelly")
    ev = er.async_get(hass).async_get_or_create("event", "shelly", "e", device_id=l.id, suggested_object_id="sh").entity_id
    tyypit = {"event_types": ["btn_down", "btn_up", "single_push", "double_push"]}
    from homeassistant.util import dt as dt_util

    hass.states.async_set(ev, dt_util.utcnow().isoformat(), {"event_type": "single_push", **tyypit})
    koti.paina("k1", "on")
    hass.states.async_set(koti.eid["a"], "on")
    for ele in ("btn_down", "btn_up", "double_push"):
        await asyncio.sleep(.01)
        hass.states.async_set(ev, dt_util.utcnow().isoformat(), {"event_type": ele, **tyypit})
    hass.states.async_set(koti.eid["b"], "on", context=Context(user_id="ab" * 16))
    await hass.async_block_till_done()
    await hass.async_add_executor_job(get_instance(hass).block_till_done)
    await kaynnista(koti)
    k = koti.kuuntelu
    assert k.historia == "luettu"
    assert sorted((p[1], p[2], p[3]) for p in k.loki.painallukset) == sorted([(koti.laite["k1"].id, 1, "paalle"), (l.id, ev, "lyhyt"), (l.id, ev, "tupla")])
    assert {(v[1], v[3]) for v in k.loki.vaihdot} == {(koti.eid["a"], "suora"), (koti.eid["b"], "muu")}
    # Tallentimen ajat tulevat tarkkoina: raja oman seurannan alkuun lasketaan ennen pyöristystä.
    p, v = await get_instance(hass).async_add_executor_job(Y._lue_tallennin, hass, time.time() - 3600, {ev: l.id}, list(koti.eid.values()))
    assert len(p) == 3 and any(r[0] != round(r[0], 2) for r in p) and any(r[0] != round(r[0], 2) for r in v)
    # Uusi käynnistys ei lue samoja kahteen kertaan.
    k.lopeta()
    await kaynnista(koti)
    assert len(k.loki.painallukset) == 3


async def test_shellyn_tapahtuma_ja_yhteyden_paluu(hass, koti, monkeypatch):
    sh = MockConfigEntry(domain="shelly")
    sh.add_to_hass(hass)
    l = dr.async_get(hass).async_get_or_create(config_entry_id=sh.entry_id, identifiers={("shelly", "x")}, name="Shelly")
    ev = er.async_get(hass).async_get_or_create("event", "shelly", "e", device_id=l.id, suggested_object_id="sh").entity_id
    hass.states.async_set(ev, "unknown")
    await kaynnista(koti)
    from homeassistant.util import dt as dt_util

    leima = dt_util.utcnow().isoformat()
    hass.states.async_set(ev, leima, {"event_type": "triple_push"})
    await hass.async_block_till_done()
    monkeypatch.setattr(KK, "TUPLARIVI_S", 0)
    hass.states.async_set(ev, "unavailable")
    hass.states.async_set(ev, leima, {"event_type": "triple_push"})
    await hass.async_block_till_done()
    assert [(p[1], p[2], p[3]) for p in koti.kuuntelu.loki.painallukset] == [(l.id, ev, "tripla")]


def test_simulaatio_ryhmakytkin():
    """Ryhmä: yksi painike, kolme valoa. Kaikki opitaan, HA:n valoryhmää ei kerrota kahteen kertaan."""
    x = KK.Loki()
    x.alkoi = 1e9
    for i in range(5):
        t = 1e9 + 1000 * i
        x.painallus(t, "k", 1, "vaihto")
        for v in ("light.1", "light.2", "light.ryhma"):
            x.vaihto(t + .4, v, i % 2 == 0, "suora")
    o = KK.opi(x, 1e9 + 9000, {}, {"light.ryhma": {"light.1", "light.2"}})[0]["vasteet"]
    assert [v["entiteetti"] for v in o if v["opittu"]] == ["light.1", "light.2"]


async def test_zigbee2mqtt(hass, koti, mqtt_mock):
    """Yhteydet ja ryhmät Zigbee2MQTT:n omasta tiedosta, painallus action-aiheesta. Mitään ei lähetetä."""
    import json

    from pytest_homeassistant_custom_component.common import async_fire_mqtt_message

    m = hass.config_entries.async_entries("mqtt")[0]
    d, e = dr.async_get(hass), er.async_get(hass)
    k = d.async_get_or_create(config_entry_id=m.entry_id, identifiers={("mqtt", "zigbee2mqtt_0x1")}, name="Eteinen")
    v = d.async_get_or_create(config_entry_id=m.entry_id, identifiers={("mqtt", "zigbee2mqtt_0x2")}, name="Lamppu")
    eid = e.async_get_or_create("light", "mqtt", "l", device_id=v.id, suggested_object_id="lamppu").entity_id
    hass.states.async_set(eid, "off")
    laitteet = [{"ieee_address": "0x0", "type": "Coordinator", "friendly_name": "Coordinator"},
                {"ieee_address": "0x1", "friendly_name": "Eteinen", "endpoints": {"1": {"clusters": {"output": ["genOnOff"]}, "bindings": [
                    {"cluster": "genOnOff", "target": {"type": "endpoint", "ieee_address": "0x0", "endpoint": 1}}, {"cluster": "genOnOff", "target": {"type": "endpoint", "ieee_address": "0x2", "endpoint": 1}}]},
                    "2": {"clusters": {"output": ["genOnOff"]}, "bindings": [{"cluster": "genOnOff", "target": {"type": "group", "id": 7}}]}}},
                {"ieee_address": "0x2", "friendly_name": "Lamppu", "endpoints": {"1": {"clusters": {"output": []}, "bindings": []}}}]

    async def kerro():
        await asyncio.sleep(.05)
        async_fire_mqtt_message(hass, "zigbee2mqtt/bridge/devices", json.dumps(laitteet))
        async_fire_mqtt_message(hass, "zigbee2mqtt/bridge/groups", json.dumps([{"id": 7, "friendly_name": "Ala", "members": [{"ieee_address": "0x2", "endpoint": 1}]}]))

    t = hass.async_create_task(kerro())
    await kaynnista(koti)
    await t
    async_fire_mqtt_message(hass, "zigbee2mqtt/Eteinen/action", "on_l2")
    async_fire_mqtt_message(hass, "zigbee2mqtt/Eteinen/action", "off", retain=True)
    await hass.async_block_till_done()
    assert [p[1:] for p in koti.kuuntelu.loki.painallukset] == [[k.id, 2, "paalle"]]
    t = hass.async_create_task(kerro())
    y = (await koti.h._kytkin_yhteydet({}))["kytkin_yhteydet"]
    await t
    x = next(q for q in y["kytkimet"] if q["nimi"] == "Eteinen")
    assert y["zigbee2mqtt"] == "luettu" and x["kanavat"] == [1, 2] and [(s["kanava"], s["ryhma"], s["kohteet"], s["lahde"]) for s in x["sidonnat"]] == [(1, None, [eid], "verkko"), (2, 7, [eid], "verkko")] and x["koti_kanavat"] == [1]
    assert not any(q["nimi"] == "Lamppu" for q in y["kytkimet"]) and not mqtt_mock.async_publish.called
