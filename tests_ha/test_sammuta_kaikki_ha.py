"""🌙 «Sammuta kaikki valot» oikealla Home Assistantin ytimellä: zha_event → automaatio → palvelu → valot. Keksityt laitteet, ei komentoja oikeaan kotiin."""
import json
import time

import pytest
from homeassistant.helpers import area_registry as ar, entity_registry as er
from test_kytkinkohteet_ha import IEEE, LAMPPU, RASIA, talo, valmis  # noqa: F401

from custom_components.klevra import kytkinkohteet as K, kytkinkohteet_ha as KH

OLO, ULKO, KEITTIO = "light.olohuone", "light.terassi", "light.keittio"


def valot(huoneet=None, pois=(), minuutit=60):
    return {"huoneet": huoneet, "pois": list(pois), "palautus_min": minuutit}


@pytest.fixture
async def koti4(hass, talo, monkeypatch):  # noqa: F811
    """Neljä valoa kolmessa huoneessa, ja kello, jota testi siirtää."""
    a, r = ar.async_get(hass), er.async_get(hass)
    talo.alueet = {}
    for e, huone in ((LAMPPU, "Aula"), (OLO, "Olohuone"), (ULKO, "Piha"), (KEITTIO, "Olohuone")):
        alue = a.async_get_or_create(huone)
        talo.alueet[huone] = alue.id
        hass.states.async_remove(e)                 # muuten rekisteri antaisi tunnuksen perään «_2»
        r.async_get_or_create("light", "testi", e, suggested_object_id=e.split(".")[1])
        r.async_update_entity(e, area_id=alue.id)
        talo.aseta(e, "off", friendly_name=e, supported_color_modes=["brightness"], color_mode="brightness")
    talo.nyt = [time.monotonic(), time.time()]

    class Kello:
        monotonic, time = staticmethod(lambda: talo.nyt[0]), staticmethod(lambda: talo.nyt[1])

    monkeypatch.setattr(KH, "time", Kello)

    def kulu(s):
        talo.nyt[0] += s
        talo.nyt[1] += s

    async def pitka(odota=60):
        kulu(odota)
        talo.kutsut.clear()
        await talo.paina("on")
        return list(talo.kutsut)

    async def ota(v=None, **x):
        return (await talo.tee("kytkinkohde_kirjoita", saanto(v, **x)))["saanto"]

    def saanto(v=None, **x):
        return {"nimi": "Vasen, pitkä", "kohde": K.VALOT, "laukaisimet": [{"laite_id": talo.laite, "kanava": 4, "komento": "on", "teko": "sammuta"}], "valot": v or valot(), **x}

    talo.kulu, talo.pitka, talo.ota, talo.saanto = kulu, pitka, ota, saanto
    talo.palaa = lambda: {e for e in (LAMPPU, OLO, ULKO, KEITTIO, RASIA) if talo.tila(e) == "on"}
    return talo


async def test_sammuttaa_muistaa_ja_palauttaa_vain_palaneet(hass, koti4):
    t = koti4
    s = await t.ota(valot(pois=[ULKO]))
    assert s["muokattu"] is False and s["valot"] == valot(pois=[ULKO]) and s["kohde"] == K.VALOT
    t.aseta(OLO, "on", brightness=77), t.aseta(LAMPPU, "on", brightness=200), t.aseta(ULKO, "on")
    assert {e for e, _ in await t.pitka()} == {OLO, LAMPPU} and t.palaa() == {ULKO}        # pois jätetty valo jää palamaan
    k = await t.pitka()
    assert sorted(k) == sorted([(OLO, "turn_on"), (LAMPPU, "turn_on")]) and t.palaa() == {ULKO, OLO, LAMPPU}
    assert hass.states.get(OLO).attributes["brightness"] == 77 and hass.states.get(LAMPPU).attributes["brightness"] == 200
    t.aseta(OLO, "off"), t.aseta(LAMPPU, "off")
    assert await t.pitka() == []                    # 🔴 muisti käytetään kerran


async def test_ei_koskaan_sytyta_ilman_omaa_muistia(hass, koti4):
    t = koti4
    await t.ota()
    assert await t.pitka() == [] and t.palaa() == set() and t.tulos()["ok"] is True
    t.aseta(OLO, "on")
    await t.pitka()
    t.kulu(3600)
    assert await t.pitka() == []                    # raja 1 h on ohi
    t.kulu(-7200)
    assert await t.pitka() == []


@pytest.mark.parametrize(("minuutit", "kulunut", "palaa"), [(10, 500, True), (10, 700, False), (720, 11 * 3600, True), (None, 60, False)])
async def test_palautuksen_raja(hass, koti4, minuutit, kulunut, palaa):
    t = koti4
    await t.ota(valot(minuutit=minuutit))
    t.aseta(OLO, "on")
    await t.pitka()
    assert bool(await t.pitka(kulunut)) is palaa


async def test_valissa_sytytetty_sammuu_ja_muisti_uusiutuu(hass, koti4):
    t = koti4
    await t.ota()
    t.aseta(OLO, "on"), t.aseta(LAMPPU, "on")
    await t.pitka()
    t.kulu(30), t.aseta(KEITTIO, "on")
    await valmis(hass)
    assert await t.pitka() == [(KEITTIO, "turn_off")]
    assert await t.pitka() == [(KEITTIO, "turn_on")]


async def test_valissa_kaynyt_valo_ei_ole_enaa_painikkeen_sammuttama(hass, koti4):
    t = koti4
    await t.ota()
    t.aseta(OLO, "on"), t.aseta(LAMPPU, "on")
    await t.pitka()
    t.kulu(30), t.aseta(OLO, "on")
    await valmis(hass)
    t.aseta(OLO, "off")
    await valmis(hass)
    assert await t.pitka() == [(LAMPPU, "turn_on")]


async def test_tupla_ja_jumi(hass, koti4):
    t = koti4
    await t.ota()
    t.aseta(OLO, "on")
    await t.pitka()
    for _ in range(6):                              # pohjassa toistuva painike: yhteensä yli kaksi sekuntia
        assert await t.pitka(0.9) == []
    assert await t.pitka(2.1) == [(OLO, "turn_on")]
    assert await t.pitka(1) == [] and t.palaa() == {OLO}


async def test_hidas_kasittely_ei_kumoa_itseaan(hass, koti4):
    """Jonossa odottanut toinen painallus käsitellään vasta, kun hidas sammutus on valmis: raja lasketaan käsittelyn lopusta."""
    t = koti4
    await t.ota()
    t.aseta(OLO, "on")
    vanha = t._kutsu

    async def hidas(call):
        t.kulu(6)
        await vanha(call)

    hass.services.async_register("light", "turn_off", hidas)
    t.kulu(60)
    for _ in range(2):
        hass.bus.async_fire("zha_event", {"device_ieee": IEEE, "device_id": t.laite, "endpoint_id": 4, "cluster_id": 6, "command": "on", "args": []})
    await valmis(hass)
    assert t.palaa() == set()


async def test_muisti_levylla_ennen_komentoa_ja_uudelleenkaynnistys(hass, koti4, hass_storage):
    t = koti4
    await t.ota()
    t.aseta(OLO, "on", brightness=33)
    levylla, vanha = [], t._kutsu

    async def katso(call):
        levylla.append(json.dumps(hass_storage.get("klevra.kytkinkohteet", {}).get("data", {}).get("ennen")))
        await vanha(call)

    hass.services.async_register("light", "turn_off", katso)
    await t.pitka()
    assert OLO in levylla[0] and "33" in levylla[0]
    await t.uudelleen()
    assert await t.pitka(1800) == [(OLO, "turn_on")] and hass.states.get(OLO).attributes["brightness"] == 33
    t.kulu(60), t.aseta(OLO, "off")
    await t.uudelleen()
    assert await t.pitka() == []                    # käytetty muisti ei palaa levyltä


async def test_vastaamaton_valo_ei_esta_muita(hass, koti4):
    t = koti4
    await t.ota()
    t.aseta(OLO, "on"), t.aseta(LAMPPU, "on"), t.aseta(KEITTIO, "unavailable")
    vanha = t._kutsu

    async def vika(call):
        if call.data["entity_id"] == OLO:
            raise RuntimeError("ei vastaa")
        await vanha(call)

    hass.services.async_register("light", "turn_off", vika)
    await t.pitka()
    assert t.palaa() == {OLO} and t.tulos()["syy"] == "valo_ei_vastannut" and t.tulos()["kohde"]
    await t.pitka()
    assert t.palaa() == {OLO}                       # jumissa: yritetään uudelleen, muiden muisti säilyy
    hass.services.async_register("light", "turn_off", vanha)
    assert await t.pitka() == [(OLO, "turn_off")]
    assert {e for e, _ in await t.pitka()} == {OLO, LAMPPU}


async def test_huoneet(hass, koti4):
    t = koti4
    s = await t.ota(valot([t.alueet["Olohuone"]]))
    assert s["valot"]["huoneet"] == [t.alueet["Olohuone"]]
    for e in (OLO, KEITTIO, LAMPPU, ULKO):
        t.aseta(e, "on")
    assert {e for e, _ in await t.pitka()} == {OLO, KEITTIO} and t.palaa() == {LAMPPU, ULKO}


async def test_kiellot_kytkimet_ja_ryhmat(hass, koti4):
    t = koti4
    for e, n in (("light.kiuas", "Kiuas"), ("switch.kiuas", "Kiuas")):
        t.aseta(e, "on", friendly_name=n)
    t.aseta("light.kaikki", "on", friendly_name="Ryhmä", entity_id=[OLO, ULKO])
    t.aseta("light.hue", "on", friendly_name="Hue-huone", is_hue_group=True)
    t.aseta(RASIA, "on"), t.aseta(OLO, "on"), t.aseta(ULKO, "on")
    await t.ota(valot(pois=[ULKO]))
    idt = {x["id"] for x in (await t.tee("kytkinkohteet"))["valot"]}
    assert idt == {LAMPPU, OLO, ULKO, KEITTIO}
    assert await t.pitka() == [(OLO, "turn_off")]   # 🔴 ryhmän komento sammuttaisi myös pois jätetyn valon
    k = hass.data["klevra_kotipoissa"].k.asetukset
    k["valoksi"] = [RASIA, "switch.kiuas"]
    t.aseta(OLO, "on")
    assert {e for e, _ in await t.pitka()} == {OLO, RASIA} and hass.states.get("switch.kiuas").state == "on"
    k["valoksi"] = []


async def test_halytyksen_valoihin_ei_kosketa(hass, koti4, monkeypatch):
    t = koti4
    await t.ota()
    t.aseta(OLO, "on")
    with monkeypatch.context() as m:
        m.setattr("custom_components.klevra.poissalaitteet_ha.PoissaLaitteet.halytys", lambda _s: True)
        assert await t.pitka() == [] and t.palaa() == {OLO} and t.tulos()["syy"] == "halytys_valot"


async def test_tilanteen_palautus_ei_sekoitu(hass, koti4):
    """Lyhyt = tilanne palautuksella, pitkä = sammuta kaikki: kummallakin oma muisti."""
    t = koti4
    await t.ota()
    sisalto = {"nimi": "Leffa", "toiminnot": [{"entity_id": OLO, "kyky": "onoff", "arvo": False}, {"entity_id": LAMPPU, "kyky": "onoff", "arvo": True}]}
    await t.tee("kytkinkohde_kirjoita", {"nimi": "Leffa", "laukaisimet": [{"laite_id": t.laite, "kanava": 3, "komento": "on", "teko": "aja"}], "tilanne": "7", "tilanteen_sisalto": sisalto, "palauta": True})
    t.aseta(OLO, "on", brightness=90)
    await t.paina(kanava=3)
    assert t.palaa() == {LAMPPU}
    await t.pitka()
    assert t.palaa() == set() and len(t.k.ennen) == 2
    await t.pitka()
    assert t.palaa() == {LAMPPU}                    # pitkä palautti leffan, ei sitä edeltänyttä tilaa
    t.kulu(60)
    await t.paina(kanava=3)
    assert t.palaa() == {OLO}                       # ja lyhyt palauttaa yhä oman edellisen tilansa


async def test_kokeilu_ei_sammuta(hass, koti4):
    t = koti4
    t.aseta(OLO, "on")
    k = (await t.tee("kytkinkohde_kokeile", t.saanto()))["koe"]
    await t.paina("on")
    assert k["ajetaan"] is False and t.k.koe_ulos()["painikkeet"][0]["tulos"] == "kuultu" and t.palaa() == {OLO}


async def test_ajastettu_sammutus_jatkuu_palautuksen_jalkeen(hass, koti4):
    t = koti4
    await t.ota()
    t.aseta(OLO, "on")
    t.k.ajastukset[OLO] = {"asti": t.nyt[1] + 1800, "jatkaa": False, "saanto": "x", "kaynnistys": "x"}
    asti = t.k.ajastukset[OLO]["asti"]
    await t.pitka()
    assert OLO not in t.k.ajastukset
    await t.pitka()
    assert t.palaa() == {OLO} and t.k.ajastukset[OLO]["asti"] == asti


async def test_sopimaton_pyynto_hylataan(hass, koti4):
    t = koti4
    for v, syy in ((valot(huoneet=[]), "kohde_ei_kelpaa"), (valot(pois=["lock.ovi"]), "kohde_ei_kelpaa"), (valot(minuutit=30), "aika_ei_kelpaa"), (valot(["ei_ole"]), "kohdetta_ei_loydy")):
        assert await t.syy("kytkinkohde_kirjoita", t.saanto(v)) == syy
    assert await t.syy("kytkinkohde_kirjoita", t.saanto(sammuu_min=30)) == "teko_ei_kelpaa"
    assert await t.syy("kytkinkohde_kirjoita", {**t.p(OLO), "valot": valot()}) == "teko_ei_kelpaa"
    assert await t.syy("kytkinkohde_kirjoita", t.saanto(laukaisimet=[{"laite_id": t.laite, "painike": "keski", "tapa": "pitka", "teko": "sammuta"}])) == "keskipainike_ei_sovi"
    assert (await t.tee("kytkinkohde_kirjoita", t.saanto(laukaisimet=[{"laite_id": t.laite, "painike": "vasen", "tapa": "pitka", "teko": "sammuta"}])))["saanto"]["muokattu"] is False


async def test_saannon_poisto_vie_muistin(hass, koti4):
    t = koti4
    s = await t.ota()
    t.aseta(OLO, "on")
    await t.pitka()
    assert s["tunnus"] in t.k.ennen
    await t.k.siivoa([])
    assert not t.k.ennen


async def test_palautuksen_poisto_vie_muistin(hass, koti4):
    t = koti4
    s = await t.ota()
    t.aseta(OLO, "on")
    await t.pitka()
    await t.k.siivoa([{**s, "valot": valot(minuutit=None)}])
    assert not t.k.ennen


async def test_muisti_kerran_vaikka_valo_ei_totellut(hass, koti4):
    t = koti4
    await t.ota()
    t.aseta(OLO, "on")
    await t.pitka()
    t.rikki.add(OLO)                               # valo ei syty: seuraava painallus ei silti sytytä sitä yllättäen
    assert await t.pitka() == [(OLO, "turn_on")] and t.palaa() == set()
    assert await t.pitka() == []


async def test_taaksepain_siirtynyt_kello_ei_palauta(hass, koti4):
    t = koti4
    await t.ota()
    t.aseta(OLO, "on")
    await t.pitka()
    t.nyt[1] -= 7200
    assert await t.pitka() == []


async def test_halytys_kesken_ajon(hass, koti4, monkeypatch):
    """🔴 Palohälytys alkaa ensimmäisen komennon aikana: jono pysähtyy, ja jo sammutettu valo syttyy täysille."""
    import types

    t = koti4
    lisaa = [f"light.lisa{i}" for i in range(12)]
    for e in lisaa:
        er.async_get(hass).async_get_or_create("light", "testi", e, suggested_object_id=e.split(".")[1])
        t.aseta(e, "on", brightness=50, friendly_name=e, supported_color_modes=["brightness"], color_mode="brightness")
    s = await t.ota()
    palo, vanha = types.SimpleNamespace(aktiivinen=False, vuodot=None, asetukset={"valot": True}), t._kutsu

    async def sammutus(call):
        palo.aktiivinen = True                      # hälytys: paloturva sytytti valot juuri nyt
        await vanha(call)

    tasot = {}

    async def sytytys(call):
        tasot[call.data["entity_id"]] = call.data.get("brightness_pct")
        await vanha(call)

    hass.data["klevra_paloturva"] = types.SimpleNamespace(p=palo)
    hass.services.async_register("light", "turn_on", sytytys)
    hass.services.async_register("light", "turn_off", sammutus)
    k = await t.pitka()
    pois, paalle = [e for e, x in k if x == "turn_off"], [e for e, x in k if x == "turn_on"]
    assert 1 <= len(pois) <= K.RINNAN and sorted(paalle) == sorted(pois) and set(lisaa) <= {x.entity_id for x in hass.states.async_all("light") if x.state == "on"}
    assert tasot == dict.fromkeys(pois, 100)
    assert t.tulos()["syy"] == "halytys_valot" and s["tunnus"] not in t.k.ennen
    hass.data.pop("klevra_paloturva")


async def test_taytetty_ajastus_ei_sytyta(hass, koti4):
    t = koti4
    await t.ota()
    t.aseta(OLO, "on"), t.aseta(LAMPPU, "on")
    t.k.ajastukset[OLO] = {"asti": t.nyt[1] + 300, "jatkaa": False, "saanto": "x", "kaynnistys": "x"}
    await t.pitka()
    await t.pitka(600)
    assert t.palaa() == {LAMPPU}


async def test_vanha_ajastus_ei_jaa_valolle(hass, koti4):
    t = koti4
    s = await t.ota()
    t.aseta(OLO, "on")
    t.k.ajastukset[OLO] = {"asti": t.nyt[1] + 1800, "jatkaa": False, "saanto": "x", "kaynnistys": "x"}
    await t.pitka()
    await t.k.siivoa([s, {"tunnus": "x", "kohde": OLO}])                # säännöltä x poistettiin aika
    assert "ajastus" not in t.k.ennen[s["tunnus"]]["laitteet"][0]
    t.k.ennen[s["tunnus"]]["laitteet"][0]["ajastus"] = {"asti": t.nyt[1] + 1800, "jatkaa": False, "saanto": "x", "kaynnistys": "x"}

    async def vika(_call):
        raise RuntimeError("ei vastaa")

    hass.services.async_register("light", "turn_on", vika)
    await t.pitka()
    assert t.tulos()["syy"] == "valo_ei_vastannut" and OLO not in t.k.ajastukset


@pytest.mark.parametrize("palo", [True, False])
async def test_halytys_kesken_palautuksen(hass, koti4, palo):
    """Yksi muistetuista valoista ei vastaa. Palohälytys → täysille, muu hälytys → tämän sytyttämään ei kosketa uudelleen."""
    import types

    t = koti4
    s = await t.ota()
    t.aseta(OLO, "on", brightness=50), t.aseta(LAMPPU, "on", brightness=50)
    t.k.ajastukset[LAMPPU] = {"asti": t.nyt[1] + 1800, "jatkaa": False, "saanto": "x", "kaynnistys": "x"}
    await t.pitka()
    t.aseta(LAMPPU, "unavailable")
    p, vanha, tasot = types.SimpleNamespace(aktiivinen=False, vuodot=None, asetukset={"valot": True}), t._kutsu, []
    hass.data["klevra_paloturva"] = types.SimpleNamespace(p=p)

    async def sytytys(call):
        if palo:
            p.aktiivinen = True
        else:
            p.vuodot = ["vuoto"]
        tasot.append((call.data["entity_id"], call.data.get("brightness_pct")))
        if call.data["entity_id"] == LAMPPU:
            raise RuntimeError("ei vastaa")
        await vanha(call)

    hass.services.async_register("light", "turn_on", sytytys)
    k = await t.pitka()
    assert t.tulos()["syy"] == "halytys_valot" and OLO in t.palaa() and not [x for x in k if x[1] == "turn_off"]
    assert ((OLO, 100) in tasot) is palo and ((LAMPPU, 100) in tasot) is palo
    assert LAMPPU not in t.k.ajastukset and s["tunnus"] not in t.k.ennen
    hass.data.pop("klevra_paloturva")


async def test_halytys_kesken_sammutuksen_palauttaa_ajastuksen(hass, koti4):
    import types

    t = koti4
    await t.ota()
    t.aseta(OLO, "on", brightness=50)
    t.k.ajastukset[OLO] = {"asti": t.nyt[1] + 1800, "jatkaa": False, "saanto": "x", "kaynnistys": "x"}
    p, vanha = types.SimpleNamespace(aktiivinen=False, vuodot=None, asetukset={"valot": True}), t._kutsu
    hass.data["klevra_paloturva"] = types.SimpleNamespace(p=p)

    async def sammutus(call):
        p.vuodot = ["vuoto"]
        await vanha(call)

    hass.services.async_register("light", "turn_off", sammutus)
    await t.pitka()
    assert t.palaa() == {OLO} and hass.states.get(OLO).attributes["brightness"] == 50 and OLO in t.k.ajastukset
    hass.data.pop("klevra_paloturva")
