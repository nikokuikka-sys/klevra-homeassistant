"""⏰ Ajastettu musiikki ja herätys oikean Home Assistantin palvelukutsujen läpi (musiikkiajastus_ha.py). Soittimet ovat tynkiä, joiden vastaus valitaan tapauksittain."""
import asyncio
import time
from datetime import datetime
from types import SimpleNamespace as N
from zoneinfo import ZoneInfo

import pytest
import voluptuous as vol
from homeassistant.core import Context
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv, entity_registry as er
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.klevra import Klevrasilta, hallinta, musiikkiajastus as M, musiikkiajastus_ha as H, yhdessa

HKI = ZoneInfo("Europe/Helsinki")
LISTA = "spotify://playlist/listaB0000000001"
AIKA = {"id": "a1", "kello": "07:00", "paivat": [], "lista": {"uri": LISTA, "nimi": "Aamu"}, "sekoita": True, "voimistuu": True, "lopeta_min": 60, "vara": True, "paalla": True}


@pytest.fixture
async def koti(hass, hass_client_no_auth, monkeypatch, tmp_path):
    for nimi, arvo in (("VALI_S", .01), ("SOITTO_S", .15), ("VARA_S", .1), ("KOE_S", .25), ("KOE_VOIMISTUU_S", .2), ("ODOTA_S", .15), ("PYSYY_S", .4), ("VOIMISTUU_S", .4), ("ILMAN_VARAA_S", .2),
                       ("VARA_LOPPU_S", .5), ("HALYTYS_VALI_S", .01), ("KUTSU_S", .3)):
        monkeypatch.setattr(H, nimi, arvo)
    await async_setup_component(hass, "http", {})
    hass.config.internal_url = "http://127.0.0.1:8123"
    e = MockConfigEntry(domain="music_assistant", unique_id="x")
    e.add_to_hass(hass)
    reg = er.async_get(hass)
    olo, kei = (reg.async_get_or_create("media_player", "music_assistant", t, suggested_object_id=n, config_entry=e).entity_id for t, n in (("olo", "olohuone"), ("kei", "keittio")))
    k = N(hass=hass, olo=olo, kei=kei, kutsut=[], ma=[], spotify=True, url=True, mykat=set(), ei_liity=set(), halytys=False, viive=0, nyt=datetime(2026, 12, 29, 6, 59, 50, tzinfo=HKI),
          jonot={"olo": [], "kei": []}, jono_tila={"olo": {}, "kei": {}})

    def tila(eid, st=None, **a):
        vanha = hass.states.get(eid)
        hass.states.async_set(eid, st or vanha.state, {**(vanha.attributes if vanha else {}), **a})
    k.tila = tila
    for x in (olo, kei):
        tila(x, "idle", volume_level=.5, group_members=[x])

    def ryhma(x):
        return hass.states.get(x).attributes["group_members"]

    async def mp(c):
        x = c.data["entity_id"]
        for y in x if isinstance(x, list) else [x]:
            k.kutsut.append((c.service, y, {a: b for a, b in c.data.items() if a != "entity_id"}))
            if c.service == "volume_set":
                tila(y, volume_level=c.data["volume_level"])
            elif c.service == "media_stop":
                for z in ryhma(y):
                    tila(z, "idle")
            elif c.service == "unjoin":
                for z in ryhma(y):
                    tila(z, group_members=[g for g in ryhma(z) if g != y] if z != y else [y])
            elif c.service == "join":
                if set(c.data["group_members"]) & k.ei_liity:
                    raise HomeAssistantError("ei")
                for z in [y, *c.data["group_members"]]:
                    tila(z, group_members=[y, *c.data["group_members"]])

    async def soita(c):
        x = c.data["entity_id"][0] if isinstance(c.data["entity_id"], list) else c.data["entity_id"]
        uri = c.data["media_id"][0] if isinstance(c.data["media_id"], list) else c.data["media_id"]
        k.kutsut.append(("play", x, {"uri": uri, "shuffle": c.data.get("shuffle")}))
        await asyncio.sleep(k.viive)
        if not (k.spotify if uri == LISTA else k.url):
            raise HomeAssistantError("ei")
        for y in ryhma(x):
            if y not in k.mykat:
                tila(y, "playing")
    for x in ("volume_set", "media_stop", "media_pause", "unjoin", "join"):
        hass.services.async_register("media_player", x, mp)
    hass.services.async_register("music_assistant", "play_media", soita, schema=vol.Schema({
        vol.Required("entity_id"): cv.entity_ids, vol.Required("media_id"): vol.All(cv.ensure_list, [str]), vol.Optional("media_type"): str, vol.Optional("enqueue"): str, vol.Optional("shuffle"): bool}))

    async def ma(komento, raja=None, **t):
        k.ma.append((komento, t))
        p = t["queue_id"]
        if komento.endswith("/get"):
            return {"items": len(k.jonot[p]), **k.jono_tila[p]}
        if komento.endswith("/items"):
            return [{"media_item": {"uri": u}} for u in k.jonot[p]]
        if komento.endswith("/clear"):
            k.jonot[p] = []
        elif komento.endswith("/play_media"):
            k.jonot[p] = list(t["media"])
        elif komento.endswith("/play_index"):
            tila(olo if p == "olo" else kei, "playing")
    y = N(halytys=lambda: k.halytys, _ma=ma)
    monkeypatch.setattr(yhdessa, "hae", lambda _h: y)
    monkeypatch.setattr(H, "dt_util", N(now=lambda: k.nyt, utc_from_timestamp=H.dt_util.utc_from_timestamp))

    async def uusi():
        k.o = H.MusiikkiajastusHa(hass)
        hass.data[H.AVAIN] = k.o
        await k.o.lataa()
        await hass.async_block_till_done()
        return k.o

    async def tee(teko, **t):
        ok, v = await hallinta.Hallinta(hass, getattr(k, "jaettu", None)).suorita("musiikkiajastus_tee", {"teko": teko, **t})
        return v["musiikkiajastus"] if ok else v["syy"]

    async def odota(ehto, raja=3):
        loppu = time.monotonic() + raja
        while not ehto():
            assert time.monotonic() < loppu, (k.kutsut, k.o.kuvaus())
            await asyncio.sleep(.01)

    async def soi(**lisa):
        """Ajastus kahteen huoneeseen, ja kello seitsemään."""
        v = await tee("tallenna", ajastus={**AIKA, "kohteet": [{"id": olo, "taso": 50}, {"id": kei, "taso": 20}], **lisa})
        assert isinstance(v, dict), v
        k.nyt = datetime(2026, 12, 29, 7, 0, 1, tzinfo=HKI)
        await k.o._kierros()

    def nimet(n):
        return [x for x in k.kutsut if x[0] == n]
    k.uusi, k.tee, k.odota, k.soi, k.nimet, k.loppui = uusi, tee, odota, soi, nimet, lambda: k.o._tyo.done()
    await uusi()
    yield k
    k.halytys = False
    k.o.lopeta()
    if k.o._tyo:
        await asyncio.wait([k.o._tyo], timeout=2)


async def test_soi_voimistuu_ja_loppuu(koti, monkeypatch):
    monkeypatch.setattr(M, "LOPETA_MIN", (30, 60, 120, .01))
    await koti.soi(lopeta_min=.01)
    await koti.odota(lambda: koti.o._soitto and koti.o._soitto["laji"])
    play = koti.nimet("play")
    assert play == [("play", koti.olo, {"uri": LISTA, "shuffle": True})] and koti.nimet("join") == [("join", koti.olo, {"group_members": [koti.kei]})]
    assert [x[2]["volume_level"] for x in koti.kutsut[:2]] == [.1, .04]                       # hiljaa ennen soittoa
    k = koti.o.kuvaus()
    assert k["soi"]["id"] == "a1" and k["soi"]["laji"] == "musiikki" and k["tulos"]["syy"] is None and k["ajastukset"][0]["paalla"] is False      # kerran soiva
    await koti.odota(koti.loppui)
    tasot = [x[2]["volume_level"] for x in koti.nimet("volume_set") if x[1] == koti.olo]
    assert tasot == sorted(tasot) and tasot[-1] == .5 and len(tasot) > 5 and koti.nimet("media_stop") == [("media_stop", koti.olo, {})]
    assert koti.o.kuvaus()["soi"] is None and koti.o.m.kesken is None and not koti.o.ilmoitukset


async def test_ei_kahdesti(koti):
    await koti.soi()
    await koti.o._kierros()
    await koti.odota(lambda: koti.o._soitto and koti.o._soitto["laji"])
    # Home Assistant käynnistyy uudelleen: musiikki jatkuu, soittoa ei aloiteta toista kertaa
    koti.o.lopeta()
    await koti.uusi()
    await koti.o._kierros()
    await asyncio.sleep(.3)
    assert len(koti.nimet("play")) == 1
    assert isinstance(await koti.tee("lopeta"), dict) and koti.nimet("media_stop")


async def test_kaatui_ennen_soittoa(koti):
    """Merkintä oli levyllä, mutta soitto ei ehtinyt alkaa: soi uudelleenkäynnistyksen jälkeen."""
    a = M.puhdista({**AIKA, "kohteet": [{"id": koti.olo, "taso": 50}]})
    koti.o.m.kesken = {"aika": time.time() - 60, "ajastus": a, "laji": None}
    await koti.o._tallenna()
    koti.o.lopeta()
    koti.tila(koti.olo, "unavailable")
    await koti.uusi()
    await asyncio.sleep(.05)
    assert not koti.kutsut                                           # kaiutin ei ole vielä palannut
    koti.tila(koti.olo, "idle")
    await koti.odota(lambda: koti.nimet("play"))
    koti.o.lopeta()
    koti.o.m.kesken = {"aika": time.time() - 700, "ajastus": a, "laji": None}
    await koti.o._tallenna()
    await asyncio.wait([koti.o._tyo])
    koti.o.m.kesken = {"aika": time.time() - 700, "ajastus": a, "laji": None}
    await koti.o._tallenna()
    koti.kutsut.clear()
    await koti.uusi()
    await asyncio.sleep(.1)
    assert not koti.nimet("play") and koti.o.m.kesken is None         # yli 10 min: ei soi


async def test_spotify_ei_vastaa(koti, hass_client_no_auth):
    koti.spotify = False
    await koti.soi()
    await koti.odota(lambda: koti.o._soitto and koti.o._soitto["laji"])
    osoitteet = [x for x in koti.nimet("play") if x[2]["uri"] != LISTA]
    assert {x[1] for x in osoitteet} == {koti.olo, koti.kei} and koti.o._soitto["laji"] == "klevra"
    polku = osoitteet[0][2]["uri"].split(":8123")[1]
    c = await hass_client_no_auth()
    r = await c.get(polku)
    alku = await r.content.readexactly(44)
    assert r.status == 200 and alku[:4] == b"RIFF" and alku[8:12] == b"WAVE" and (await c.get("/api/klevra/heratys/x.wav")).status == 404
    r.close()
    assert koti.o.kuvaus()["tulos"]["syy"] == "musiikki_ei_alkanut" and not koti.o.ilmoitukset
    await koti.tee("lopeta")
    await koti.odota(koti.loppui)
    assert (await c.get(polku)).status == 404                         # osoite ei jää voimaan


async def test_spotify_vaiti(koti):
    """Music Assistant ei vastaa lainkaan."""
    koti.viive = .5
    await koti.soi()
    await koti.odota(lambda: [x for x in koti.nimet("play") if x[2]["uri"] != LISTA])


async def test_vara_pois(koti):
    koti.spotify = False
    await koti.soi(vara=False)
    await koti.odota(koti.loppui)
    assert len(koti.nimet("play")) == 1 and [x["syy"] for x in koti.o.ilmoitukset] == ["ei_vastaa"]


async def test_yksi_kaiutin_ei_vastaa(koti):
    koti.tila(koti.olo, "unavailable")
    await koti.soi()
    await koti.odota(lambda: koti.o._soitto and koti.o._soitto["laji"])
    assert koti.nimet("play")[0][1] == koti.kei and koti.o.kuvaus()["soi"]["ei_vastaa"] == [koti.olo] and not koti.o.ilmoitukset


async def test_mikaan_ei_vastaa(koti):
    for x in (koti.olo, koti.kei):
        koti.tila(x, "unavailable")
    lahti = []

    class Silta:
        async def laheta_ilmoitukset_heti(self):
            lahti.append(1)
    koti.hass.data["klevra"] = {"x": Silta()}
    await koti.soi()
    await koti.odota(koti.loppui)
    await koti.hass.async_block_till_done()
    i = koti.o.ilmoitukset
    assert len(i) == 1 and i[0]["laji"] == "heratys" and i[0]["syy"] == "ei_vastaa" and i[0]["kello"] == "07:00" and lahti
    s = Klevrasilta.__new__(Klevrasilta)
    s.hass = koti.hass
    ulos = s._ilmoitukset_ulos()
    assert [x["laji"] for x in ulos] == ["heratys"]
    s._ilmoitukset_valmis(ulos, True)
    assert not koti.o.ilmoitukset


async def test_palo_ennen(koti):
    koti.halytys = True
    await koti.soi()
    await koti.odota(koti.loppui)
    assert not koti.kutsut and koti.o.ilmoitukset[0]["syy"] == "halytys"


async def test_palo_kesken(koti):
    await koti.soi()
    await koti.odota(lambda: koti.o._soitto and koti.o._soitto["laji"])
    koti.halytys, n = True, len(koti.kutsut)
    await koti.odota(koti.loppui)
    assert ("player_queues/clear", {"queue_id": "olo", "skip_stop": True}) in koti.ma
    assert len(koti.kutsut) == n                                      # ei voimakkuutta eikä pysäytystä: kaiuttimessa soi jo hälytys


async def test_palo_soiton_alkaessa(koti):
    koti.viive = .08
    await koti.soi()
    await koti.odota(lambda: koti.nimet("play"))
    koti.halytys = True
    await koti.odota(koti.loppui)
    assert len(koti.nimet("play")) == 1 and any(k == "player_queues/clear" for k, _ in koti.ma) and koti.o.ilmoitukset[0]["syy"] == "halytys"


async def test_kayttaja_pysayttaa(koti):
    await koti.soi()
    await koti.odota(lambda: koti.o._soitto and koti.o._soitto["laji"])
    await koti.hass.services.async_call("media_player", "media_pause", {"entity_id": koti.olo}, blocking=True, context=Context())
    n = len(koti.kutsut)
    await koti.odota(koti.loppui)
    assert len(koti.kutsut) <= n + 2 and not koti.nimet("media_stop") and not koti.o.ilmoitukset


async def test_kayttajan_voimakkuus_jaa(koti):
    await koti.soi()
    await koti.odota(lambda: koti.o._soitto and koti.o._soitto["laji"])
    await koti.hass.services.async_call("media_player", "volume_set", {"entity_id": koti.olo, "volume_level": .07}, blocking=True, context=Context())
    await asyncio.sleep(.45)
    assert koti.hass.states.get(koti.olo).attributes["volume_level"] == .07 and koti.hass.states.get(koti.kei).attributes["volume_level"] == .2


async def test_torkku(koti):
    await koti.soi()
    await koti.odota(lambda: koti.o._soitto and koti.o._soitto["laji"])
    k = await koti.tee("torkku")
    await koti.odota(koti.loppui)
    assert koti.nimet("media_stop") and 535 < k["torkku"]["aika"] - time.time() <= 540
    koti.o.lopeta()
    await koti.uusi()                                                 # torkku säilyy uudelleenkäynnistyksen yli
    koti.o.m.torkku["aika"] = koti.nyt.timestamp()
    await koti.o._kierros()
    await koti.odota(lambda: len(koti.nimet("play")) == 2)
    assert koti.o.m.torkku is None


async def test_kokeilu_palauttaa(koti):
    koti.jonot["olo"], koti.jono_tila["olo"] = ["spotify://track/a", "spotify://track/b"], {"state": "playing", "current_index": 1, "elapsed_time": 42, "repeat_mode": "all"}
    koti.tila(koti.olo, "playing")
    a = {**AIKA, "kohteet": [{"id": koti.olo, "taso": 30}, {"id": koti.kei, "taso": 20}]}
    k = await koti.tee("kokeile", ajastus=a)
    assert k["koe"]["tila"] == "kaynnissa" and k["soi"] is None and k["ajastukset"] == [] and await koti.tee("kokeile", ajastus=a) == "heratys_soi"
    await koti.odota(koti.loppui)
    assert koti.o.koe == {"tila": "valmis", "laji": "musiikki", "syy": None, "palautus": "ok"}
    assert {x: koti.hass.states.get(x).attributes["volume_level"] for x in (koti.olo, koti.kei)} == {koti.olo: .5, koti.kei: .5}
    assert koti.hass.states.get(koti.kei).attributes["group_members"] == [koti.kei] and koti.hass.states.get(koti.olo).state == "playing" and koti.hass.states.get(koti.kei).state == "idle"
    assert ("player_queues/play_index", {"queue_id": "olo", "index": 1, "seek_position": 42}) in koti.ma and koti.jonot["olo"] == ["spotify://track/a", "spotify://track/b"]
    assert ("player_queues/set_repeat", {"queue_id": "olo", "repeat_mode": "all"}) in koti.ma


async def test_kokeilu_ja_palo(koti):
    koti.jonot["olo"], koti.jono_tila["olo"] = ["spotify://track/a"], {"state": "playing", "current_index": 0, "elapsed_time": 1}
    koti.tila(koti.olo, "playing")
    await koti.tee("kokeile", ajastus={**AIKA, "kohteet": [{"id": koti.olo, "taso": 30}]})
    await koti.odota(lambda: koti.o._soitto and koti.o._soitto["laji"])
    koti.halytys = True
    await asyncio.sleep(.1)
    n = len(koti.kutsut)
    await asyncio.sleep(.1)
    assert len(koti.kutsut) == n and koti.o.koe["tila"] == "kaynnissa"        # hälytyksen aikana mitään ei palauteta
    koti.halytys = False
    await koti.odota(koti.loppui)
    assert koti.hass.states.get(koti.olo).attributes["volume_level"] == .5 and not any(k == "player_queues/play_index" for k, _ in koti.ma) and koti.o.koe["syy"] == "halytys"


async def test_kokeilu_kayttaja_jatkaa(koti):
    await koti.tee("kokeile", ajastus={**AIKA, "kohteet": [{"id": koti.olo, "taso": 30}]})
    await koti.odota(lambda: koti.o._soitto and koti.o._soitto["laji"])
    await koti.hass.services.async_call("music_assistant", "play_media", {"entity_id": koti.olo, "media_id": "library://track/1"}, blocking=True, context=Context())
    await koti.odota(koti.loppui)
    assert not koti.nimet("media_stop") and not any(k == "player_queues/clear" for k, _ in koti.ma) and koti.o.koe["palautus"] == "ohitettu"


async def test_jakamaton_ja_kelvoton(koti):
    a = {**AIKA, "kohteet": [{"id": koti.olo, "taso": 30}, {"id": koti.kei, "taso": 20}]}
    koti.jaettu = lambda x: x == koti.olo
    assert await koti.tee("tallenna", ajastus=a) == "laite_ei_jaettu" == await koti.tee("kokeile", ajastus=a)
    koti.jaettu = None
    assert await koti.tee("tallenna", ajastus={**a, "kello": "25:00"}) == "kello_ei_kelpaa" and await koti.tee("x") == "teko_ei_kelpaa" and await koti.tee("lopeta") == "heratys_ei_soi"
    assert not koti.kutsut


async def test_levyvirhe_kerrotaan(koti, monkeypatch):
    from homeassistant.helpers.storage import Store
    from homeassistant.util.file import WriteError

    a = {**AIKA, "kohteet": [{"id": koti.olo, "taso": 30}]}
    assert isinstance(await koti.tee("tallenna", ajastus=a), dict)

    async def kaatuu(self, d):
        raise WriteError
    with monkeypatch.context() as mp:
        mp.setattr(Store, "_async_write_data", kaatuu)
        assert await koti.tee("tallenna", ajastus={**a, "id": "a2"}) == "tallennus_ei_onnistunut" == await koti.tee("paalle", id="a1", paalla=False)
    k = koti.o.kuvaus()["ajastukset"]
    assert [x["id"] for x in k] == ["a1"] and k[0]["paalla"] is True


async def test_merkinta_levylla_ennen_soittoa(koti, hass_storage):
    koti.viive = .1
    await koti.soi()
    await koti.odota(lambda: koti.nimet("play"))
    d = hass_storage["klevra.musiikkiajastus"]["data"]
    assert d["ajetut"] == ["a1:2026-12-29"] and d["kesken"]["ajastus"]["id"] == "a1" and d["kesken"]["laji"] is None


async def test_kaynnistys_kesken_soiton(koti):
    """Musiikki soi yhä Music Assistantissa: se loppuu ajallaan. Kesken jäänyt kokeilu loppuu heti."""
    a = M.puhdista({**AIKA, "lopeta_min": 30, "kohteet": [{"id": koti.olo, "taso": 50}]})
    for lisa in ({"aika": time.time() - 1800 + .3}, {"aika": time.time(), "koe": True}):
        koti.o.lopeta()
        koti.kutsut.clear()
        koti.tila(koti.olo, "playing")
        await koti.hass.async_block_till_done()
        koti.o.m.kesken = {"ajastus": a, "laji": "musiikki", **lisa}
        await koti.o._tallenna()
        await koti.uusi()
        await koti.odota(lambda: koti.nimet("media_stop"))
        await koti.odota(lambda: koti.o.m.kesken is None)
        assert not koti.nimet("play")


async def test_ryhmaan_liittymaton_ei_esta(koti):
    koti.ei_liity = {koti.kei}
    await koti.soi()
    await koti.odota(lambda: koti.o._soitto and koti.o._soitto["laji"])
    assert koti.o.kuvaus()["soi"]["ei_vastaa"] == [koti.kei]
