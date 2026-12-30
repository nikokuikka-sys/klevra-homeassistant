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
        # Kuten Music Assistant -integraatio: device_class on aina «speaker», ja oman jonon app_id «music_assistant» (music_assistant/media_player.py)
        tila(x, "idle", volume_level=.5, group_members=[x], device_class="speaker", mass_player_type="player", active_queue=reg.async_get(x).unique_id, app_id="music_assistant")
    k.soittimet = [{"player_id": t, "type": "player", "available": True, "name": t, "device_info": {"manufacturer": "Klevra", "model": "Kaiutin", "identifiers": {"mac_address": f"02:00:00:00:00:0{i}"}}} for i, t in enumerate(("olo", "kei"), 1)]
    k.ma_vika = False

    def boksi(ma_id="tv", mac="aa:bb:cc:dd:ee:ff", rivi=True, malli="Streamer", cast=None):
        """Tv-boksi kuten oikeassa kodissa: Music Assistantin rivi on kaiutin omalla laitteellaan, ja Android TV -rivi toisella laitteella."""
        from homeassistant.helpers import device_registry as dr
        eid = reg.async_get_or_create("media_player", "music_assistant", ma_id, suggested_object_id="boksi", config_entry=e, original_device_class="speaker",
                                      device_id=dr.async_get(hass).async_get_or_create(config_entry_id=e.entry_id, identifiers={("music_assistant", ma_id)}).id).entity_id
        tila(eid, "idle", volume_level=.5, group_members=[eid], device_class="speaker", mass_player_type="player", active_queue=ma_id, app_id="music_assistant")
        k.soittimet.append({"player_id": ma_id, "type": "player", "available": True, "name": "Boksi", "device_info": {"manufacturer": "Valmistaja", "model": malli, "identifiers": {"mac_address": mac, **({"cast_uuid": cast} if cast else {})}}})
        k.jonot[ma_id], k.jono_tila[ma_id] = [], {}
        if rivi:
            a = MockConfigEntry(domain="androidtv_remote", unique_id=mac)
            a.add_to_hass(hass)
            d = dr.async_get(hass).async_get_or_create(config_entry_id=a.entry_id, identifiers={("androidtv_remote", mac)}, connections={(dr.CONNECTION_NETWORK_MAC, mac)})
            r = reg.async_get_or_create("media_player", "androidtv_remote", mac, suggested_object_id="boksin_tv", config_entry=a, device_id=d.id, original_device_class="tv")
            tila(r.entity_id, "off", device_class="tv")
        return eid
    k.boksi = boksi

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
        if komento == "players/all":
            if k.ma_vika:
                raise OSError
            return k.soittimet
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
    y = yhdessa.Yhdessa(hass)
    y.halytys, y._ma = lambda: k.halytys, ma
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
    k.uusi, k.tee, k.odota, k.soi, k.nimet, k.loppui = uusi, tee, odota, soi, nimet, lambda: not k.o._soitot
    k.laji = lambda: next((x["laji"] for x in k.o._soitot.values()), None)
    await uusi()
    yield k
    k.halytys = False
    k.o.lopeta()
    if t := [x["tyo"] for x in k.o._soitot.values()]:
        await asyncio.wait(t, timeout=2)


async def test_soi_voimistuu_ja_loppuu(koti, monkeypatch):
    monkeypatch.setattr(M, "LOPETA_MIN", (30, 60, 120, .01))
    await koti.soi(lopeta_min=.01)
    await koti.odota(lambda: koti.laji())
    play = koti.nimet("play")
    assert play == [("play", koti.olo, {"uri": LISTA, "shuffle": True})] and koti.nimet("join") == [("join", koti.olo, {"group_members": [koti.kei]})]
    assert [x[2]["volume_level"] for x in koti.kutsut[:2]] == [.1, .04]                       # hiljaa ennen soittoa
    k = koti.o.kuvaus()
    assert k["soi"][0]["id"] == "a1" and k["soi"][0]["laji"] == "musiikki" and k["tulos"]["syy"] is None and k["ajastukset"][0]["paalla"] is False      # kerran soiva
    await koti.odota(koti.loppui)
    tasot = [x[2]["volume_level"] for x in koti.nimet("volume_set") if x[1] == koti.olo]
    assert tasot == sorted(tasot) and tasot[-1] == .5 and len(tasot) > 5 and koti.nimet("media_stop") == [("media_stop", koti.olo, {})]
    assert koti.o.kuvaus()["soi"] == [] and koti.o.m.kesken == {} and not koti.o.ilmoitukset


async def test_ei_kahdesti(koti):
    await koti.soi()
    await koti.o._kierros()
    await koti.odota(lambda: koti.laji())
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
    koti.o.m.kesken = {"a1": {"aika": time.time() - 60, "ajastus": a, "laji": None}}
    await koti.o._tallenna()
    koti.o.lopeta()
    koti.tila(koti.olo, "unavailable")
    await koti.uusi()
    await asyncio.sleep(.05)
    assert not koti.kutsut                                           # kaiutin ei ole vielä palannut
    koti.tila(koti.olo, "idle")
    await koti.odota(lambda: koti.nimet("play"))
    koti.o.lopeta()
    koti.o.m.kesken = {"a1": {"aika": time.time() - 700, "ajastus": a, "laji": None}}
    await koti.o._tallenna()
    await asyncio.sleep(.05)
    koti.o.m.kesken = {"a1": {"aika": time.time() - 700, "ajastus": a, "laji": None}}
    await koti.o._tallenna()
    koti.kutsut.clear()
    await koti.uusi()
    await asyncio.sleep(.1)
    assert not koti.nimet("play") and not koti.o.m.kesken         # yli 10 min: ei soi


async def test_spotify_ei_vastaa(koti, hass_client_no_auth):
    koti.spotify = False
    await koti.soi()
    await koti.odota(lambda: koti.laji())
    osoitteet = [x for x in koti.nimet("play") if x[2]["uri"] != LISTA]
    assert {x[1] for x in osoitteet} == {koti.olo, koti.kei} and koti.laji() == "klevra"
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
    await koti.odota(lambda: koti.laji())
    assert koti.nimet("play")[0][1] == koti.kei and koti.o.kuvaus()["soi"][0]["ei_vastaa"] == [koti.olo] and not koti.o.ilmoitukset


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
    await koti.odota(lambda: koti.laji())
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
    await koti.odota(lambda: koti.laji())
    await koti.hass.services.async_call("media_player", "media_pause", {"entity_id": koti.olo}, blocking=True, context=Context())
    n = len(koti.kutsut)
    await koti.odota(koti.loppui)
    assert len(koti.kutsut) <= n + 2 and not koti.nimet("media_stop") and not koti.o.ilmoitukset


async def test_kayttajan_voimakkuus_jaa(koti):
    await koti.soi()
    await koti.odota(lambda: koti.laji())
    await koti.hass.services.async_call("media_player", "volume_set", {"entity_id": koti.olo, "volume_level": .07}, blocking=True, context=Context())
    await asyncio.sleep(.45)
    assert koti.hass.states.get(koti.olo).attributes["volume_level"] == .07 and koti.hass.states.get(koti.kei).attributes["volume_level"] == .2


async def test_torkku(koti):
    await koti.soi()
    await koti.odota(lambda: koti.laji())
    k = await koti.tee("torkku")
    await koti.odota(koti.loppui)
    assert koti.nimet("media_stop") and 535 < k["torkut"][0]["aika"] - time.time() <= 540
    koti.o.lopeta()
    await koti.uusi()                                                 # torkku säilyy uudelleenkäynnistyksen yli
    koti.o.m.torkut["a1"]["aika"] = koti.nyt.timestamp()
    await koti.o._kierros()
    await koti.odota(lambda: len(koti.nimet("play")) == 2)
    assert koti.o.m.torkut == {}


async def test_kokeilu_palauttaa(koti):
    koti.jonot["olo"], koti.jono_tila["olo"] = ["spotify://track/a", "spotify://track/b"], {"state": "playing", "current_index": 1, "elapsed_time": 42, "repeat_mode": "all"}
    koti.tila(koti.olo, "playing")
    a = {**AIKA, "kohteet": [{"id": koti.olo, "taso": 30}, {"id": koti.kei, "taso": 20}]}
    k = await koti.tee("kokeile", ajastus=a)
    assert k["koe"]["tila"] == "kaynnissa" and k["soi"] == [] and k["ajastukset"] == [] and await koti.tee("kokeile", ajastus=a) == "heratys_soi"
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
    await koti.odota(lambda: koti.laji())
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
    await koti.odota(lambda: koti.laji())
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
    assert d["ajetut"] == ["a1:2026-12-29:07:00"] and d["kesken"]["a1"]["ajastus"]["id"] == "a1" and d["kesken"]["a1"]["laji"] is None


async def test_kaynnistys_kesken_soiton(koti):
    """Musiikki soi yhä Music Assistantissa: se loppuu ajallaan. Kesken jäänyt kokeilu loppuu heti."""
    a = M.puhdista({**AIKA, "lopeta_min": 30, "kohteet": [{"id": koti.olo, "taso": 50}]})
    for lisa in ({"aika": time.time() - 1800 + .3}, {"aika": time.time(), "koe": True}):
        koti.o.lopeta()
        koti.kutsut.clear()
        koti.tila(koti.olo, "playing")
        await koti.hass.async_block_till_done()
        koti.o.m.kesken = {"a1": {"ajastus": a, "laji": "musiikki", **lisa}}
        await koti.o._tallenna()
        await koti.uusi()
        await koti.odota(lambda: koti.nimet("media_stop"))
        await koti.odota(lambda: not koti.o.m.kesken)
        assert not koti.nimet("play")


async def test_ryhmaan_liittymaton_ei_esta(koti):
    koti.ei_liity = {koti.kei}
    await koti.soi()
    await koti.odota(lambda: koti.laji())
    assert koti.o.kuvaus()["soi"][0]["ei_vastaa"] == [koti.kei]


# ── a1260:n katselmus 29.12.2026 ──

async def _uudelleen(koti):
    """Home Assistant sammuu tavallisesti: taustatehtävät perutaan ja niiden finally ajetaan loppuun ennen uutta oliota."""
    koti.o.lopeta()
    await asyncio.wait([x["tyo"] for x in koti.o._soitot.values()], timeout=2)
    await asyncio.sleep(.02)
    await koti.uusi()


async def test_sammutus_ennen_soittoa(koti):
    """🔴 Sammutus nollasi levyltä kesken olevan herätyksen: se ei soinut eikä siitä ilmoitettu."""
    koti.viive = 5
    await koti.soi()
    await koti.odota(lambda: koti.nimet("play"))
    koti.kutsut.clear()
    koti.viive = 0
    await _uudelleen(koti)
    await koti.odota(lambda: koti.laji() == "musiikki")
    assert len(koti.nimet("play")) == 1


async def test_sammutus_kesken_musiikin(koti, hass_storage):
    """🔴 Jo soiva musiikki loppuu ajallaan myös tavallisen uudelleenkäynnistyksen jälkeen."""
    await koti.soi(lopeta_min=30)
    await koti.odota(koti.laji)
    koti.o._soitot["a1"]["alku"] = koti.o.m.kesken["a1"]["aika"] = time.time() - 1800 + .4
    await koti.o._tallenna()
    await _uudelleen(koti)
    assert [x["id"] for x in koti.o.kuvaus()["soi"]] == ["a1"] and hass_storage["klevra.musiikkiajastus"]["data"]["kesken"]
    await koti.odota(koti.loppui)
    assert koti.nimet("media_stop") and len(koti.nimet("play")) == 1 and koti.o.m.kesken == {}


async def test_kaynnistys_myohassa_kertoo(koti):
    koti.o.m.kesken = {"a1": {"aika": time.time() - 700, "ajastus": M.puhdista({**AIKA, "kohteet": [{"id": koti.olo, "taso": 50}]}), "laji": None}}
    await koti.o._tallenna()
    koti.o.lopeta()
    await koti.uusi()
    assert [x["syy"] for x in koti.o.ilmoitukset] == ["myohassa"] and not koti.kutsut


async def _kaksi(koti, a, b, kello_b="07:00"):
    for tunnus, kello, kohteet in (("a1", "07:00", a), ("a2", kello_b, b)):
        assert isinstance(await koti.tee("tallenna", ajastus={**AIKA, "id": tunnus, "kello": kello, "kohteet": kohteet}), dict)
    koti.nyt = datetime(2026, 12, 29, 7, 0, 1, tzinfo=HKI)
    await koti.o._kierros()


async def test_kaksi_huonetta_yhta_aikaa(koti):
    """🔴 Kaksi herätystä samaan aikaan eri huoneissa: kumpikin soi, ja kummankin voi lopettaa erikseen."""
    await _kaksi(koti, [{"id": koti.olo, "taso": 30}], [{"id": koti.kei, "taso": 20}])
    await koti.odota(lambda: [x["laji"] for x in koti.o.kuvaus()["soi"]] == ["musiikki"] * 2)
    assert {x[1] for x in koti.nimet("play")} == {koti.olo, koti.kei}
    k = await koti.tee("lopeta", id="a1")
    assert [x["id"] for x in k["soi"]] == ["a2"] and koti.nimet("media_stop") == [("media_stop", koti.olo, {})] and koti.hass.states.get(koti.kei).state == "playing"
    k = await koti.tee("torkku", id="a2")
    assert k["soi"] == [] and [x["id"] for x in k["torkut"]] == ["a2"] and await koti.tee("lopeta", id="a1") == "heratys_ei_soi"


async def test_sama_kaiutin_yhta_aikaa(koti):
    """Sama kaiutin kahdessa herätyksessä: yksi soi, ja se soi myös toisen huoneessa."""
    await _kaksi(koti, [{"id": koti.olo, "taso": 30}, {"id": koti.kei, "taso": 10}], [{"id": koti.olo, "taso": 20}])
    await koti.odota(koti.laji)
    assert len(koti.o._soitot) == 1 and len(koti.nimet("play")) == 1 and koti.hass.states.get(koti.kei).state == "playing" and not koti.o.ilmoitukset


async def test_myohempi_jatkaa_edellisen_huoneissa(koti):
    await _kaksi(koti, [{"id": koti.olo, "taso": 30}, {"id": koti.kei, "taso": 10}], [{"id": koti.olo, "taso": 20}], "07:05")
    await koti.odota(koti.laji)
    koti.nyt = datetime(2026, 12, 29, 7, 5, 1, tzinfo=HKI)
    await koti.o._kierros()
    await koti.odota(lambda: len(koti.nimet("play")) == 2 and koti.laji())
    k = koti.o.kuvaus()["soi"]
    assert [x["id"] for x in k] == ["a2"] and [x["id"] for x in koti.o._soitot["a2"]["a"]["kohteet"]] == [koti.olo, koti.kei] and list(koti.o.m.kesken) == ["a2"]


@pytest.mark.parametrize("tapa", ["alue", "laite", "label", "ma", "virta"])
async def test_pysaytys_muualta(koti, tapa):
    """🔴 Klevran ääni ei ala, kun musiikin pysäytti ihminen: huoneelle annettu komento, Music Assistantin sovellus tai virta pois."""
    from homeassistant.helpers import area_registry as ar, device_registry as dr

    reg = er.async_get(koti.hass)
    await koti.soi(voimistuu=False)
    await koti.odota(koti.laji)
    if tapa in ("alue", "laite", "label"):
        e = koti.hass.config_entries.async_entries("music_assistant")[0]
        d = dr.async_get(koti.hass).async_get_or_create(config_entry_id=e.entry_id, identifiers={("music_assistant", "olo")})
        alue = ar.async_get(koti.hass).async_create("Olohuone")
        dr.async_get(koti.hass).async_update_device(d.id, area_id=alue.id)
        reg.async_update_entity(koti.olo, device_id=d.id, labels={"musiikki"})
        koti.hass.bus.async_fire("call_service", {"domain": "media_player", "service": "media_stop", "service_data": {"alue": {"area_id": [alue.id]}, "laite": {"device_id": d.id}, "label": {"label_id": "musiikki"}}[tapa]}, context=Context())
    elif tapa == "ma":
        koti.jono_tila["olo"] = {"state": "idle", "resume_pos": 4}
    for x in (koti.olo, koti.kei):
        koti.tila(x, "off" if tapa == "virta" else "idle")
    await koti.odota(koti.loppui)
    assert len(koti.nimet("play")) == 1 and not koti.o.ilmoitukset


async def test_musiikki_sammuu_itsestaan(koti):
    """Ilman kenenkään komentoa Klevran ääni alkaa, ja tulos kertoo sen."""
    await koti.soi(voimistuu=False)
    await koti.odota(koti.laji)
    for x in (koti.olo, koti.kei):
        koti.tila(x, "idle")
    await koti.odota(lambda: koti.laji() == "klevra")
    assert koti.o.kuvaus()["tulos"]["syy"] == "musiikki_ei_alkanut" and koti.o.m.kesken["a1"]["laji"] == "klevra"


async def test_tallennus_kun_heratys_loppuu(koti, monkeypatch):
    """🔴 Kaksi tallennusta yhtä aikaa: ajastus ei epäonnistu turhaan, eikä epäonnistunut palauta loppunutta soittoa."""
    from homeassistant.helpers.storage import Store

    aito = Store.async_load

    async def hidas(self):
        await asyncio.sleep(.03)
        return await aito(self)
    a = {**AIKA, "id": "a9", "kohteet": [{"id": koti.olo, "taso": 30}]}
    with monkeypatch.context() as mp:
        mp.setattr(Store, "async_load", hidas)
        koti.o.m.tulos = {"id": "x", "aika": 1, "laji": None, "syy": None}

        async def loppuu():
            await asyncio.sleep(.01)
            koti.o.m.tulos = {"id": "y", "aika": 2, "laji": None, "syy": None}
            await koti.o._tallenna()
        v, _ = await asyncio.gather(koti.tee("tallenna", ajastus=a), loppuu())
    assert isinstance(v, dict)

    async def vaara(self):
        koti.o.m.kesken = {}
        return {}
    koti.o.m.kesken = {"a1": {"aika": time.time(), "ajastus": M.puhdista(a), "laji": None}}
    monkeypatch.setattr(Store, "async_load", vaara)
    assert await koti.tee("poista", id="a9") == "tallennus_ei_onnistunut" and koti.o.m.kesken == {} and "a9" in koti.o.m.ajastukset


async def test_vioittunut_ja_lukematon_tiedosto(koti, monkeypatch):
    """🔴 Herätykset eivät katoa hiljaa, eikä lukuvirhe kirjoita tyhjää niiden päälle."""
    a = {**AIKA, "kohteet": [{"id": koti.olo, "taso": 30}]}
    assert isinstance(await koti.tee("tallenna", ajastus=a), dict)

    async def ei_lue(_varasto):
        raise OSError
    with monkeypatch.context() as mp:
        mp.setattr(H, "lue", ei_lue)
        koti.o.lopeta()
        await koti.uusi()
        assert await koti.tee("tallenna", ajastus={**a, "id": "a2"}) == "tallennus_ei_onnistunut"
    await koti.o._kierros()                                          # seuraava kierros lukee uudelleen
    assert list(koti.o.m.ajastukset) == ["a1"]

    async def vioittunut(_varasto):
        return None, True
    monkeypatch.setattr(H, "lue", vioittunut)
    koti.o.lopeta()
    await koti.uusi()
    assert [x["syy"] for x in koti.o.ilmoitukset] == ["kadonnut"] == [koti.o.kuvaus()["tulos"]["syy"]]


async def test_osoite_vanhenee(koti, hass_client_no_auth, monkeypatch):
    koti.spotify = False
    await koti.soi()
    await koti.odota(lambda: koti.laji() == "klevra")
    r = koti.hass.data[H.AANET][koti.o._soitot["a1"]["aani"]]
    polku = f"/api/klevra/heratys/{koti.o._soitot['a1']['aani']}.wav"
    r["loppuu"] = time.monotonic() - 1
    assert (await (await hass_client_no_auth()).get(polku)).status == 404


async def test_halytys_ja_suora_kaiutin(koti):
    """Klevra Kaiuttimet -reitti ei soita hälytyksen aikana."""
    lahti = []

    class K:
        async def laheta(self, *a, **k):
            lahti.append(1)
            return {"t": None}
    koti.halytys = True
    assert await koti.o._omaan(None, {"id": koti.olo, "taso": 30}, K(), "t") is False and not lahti


def test_oma_kaista_ja_purku():
    from custom_components.klevra import rinnakkain, yksimerkinta

    assert rinnakkain.Tehtavajako.kaista({"toiminto": "musiikkiajastus_tee"}) == "heratys" and H.AVAIN in yksimerkinta.HALLINNAT


async def test_heratys_keskeyttaa_kokeilun(koti):
    """Kokeilu palautetaan loppuun ennen kuin herätys alkaa samassa kaiuttimessa."""
    koti.jonot["olo"], koti.jono_tila["olo"] = ["spotify://track/a"], {"state": "playing", "current_index": 0, "elapsed_time": 1}
    koti.tila(koti.olo, "playing")
    await koti.tee("tallenna", ajastus={**AIKA, "kohteet": [{"id": koti.olo, "taso": 50}]})
    await koti.tee("kokeile", ajastus={**AIKA, "id": "k", "kohteet": [{"id": koti.olo, "taso": 30}]})
    await koti.odota(koti.laji)
    koti.nyt = datetime(2026, 12, 29, 7, 0, 1, tzinfo=HKI)
    await koti.o._kierros()
    await koti.odota(lambda: "a1" in koti.o._soitot and koti.o._soitot["a1"]["laji"])
    assert koti.o.koe["tila"] == "valmis" and koti.nimet("play")[-1][2]["uri"] == LISTA and len(koti.nimet("play")) == 2 and list(koti.o._soitot) == ["a1"]


async def test_heratys_kesken_kokeilun_palautuksen(koti, monkeypatch):
    """Kokeilu palauttaa juuri entistä musiikkia, kun herätys tulee: herätys odottaa sen loppuun, eikä palautus soita herätyksen päälle."""
    aito, vaihe = koti.o._palauta, []

    async def hidas(s, kuva):
        vaihe.append("alkoi")
        await asyncio.sleep(.3)
        await aito(s, kuva)
        vaihe.append("loppui")
    koti.o._palauta = hidas
    await koti.tee("tallenna", ajastus={**AIKA, "kohteet": [{"id": koti.olo, "taso": 50}]})
    await koti.tee("kokeile", ajastus={**AIKA, "id": "k", "kohteet": [{"id": koti.olo, "taso": 30}]})
    await koti.odota(lambda: vaihe)
    n = len(koti.nimet("play"))
    koti.nyt = datetime(2026, 12, 29, 7, 0, 1, tzinfo=HKI)
    await koti.o._kierros()
    await asyncio.sleep(.1)
    assert vaihe == ["alkoi"] and len(koti.nimet("play")) == n
    await koti.odota(koti.laji)
    assert vaihe == ["alkoi", "loppui"] and len(koti.nimet("play")) == n + 1


async def test_oma_musiikki_uudelleenkaynnistyksen_jalkeen(koti):
    """🔴 Herätyksen lopetusaika ei pysäytä musiikkia, jonka käyttäjä aloitti itse uudelleenkäynnistyksen jälkeen."""
    await koti.soi(lopeta_min=30)
    await koti.odota(koti.laji)
    await _uudelleen(koti)
    await koti.hass.services.async_call("music_assistant", "play_media", {"entity_id": koti.olo, "media_id": "library://track/1"}, blocking=True, context=Context())
    await koti.odota(koti.loppui)
    assert not koti.nimet("media_stop") and koti.o.m.kesken == {}


async def test_kolme_perakkain_samaan_kaiuttimeen(koti):
    """Korvattu soitto ei jää luetteloon, vaikka se ei ehtinyt alkaa."""
    a = [M.puhdista({**AIKA, "id": f"a{n}", "kohteet": [{"id": koti.olo, "taso": 30}]}) for n in (1, 2, 3)]
    for x in a:
        koti.o._aloita(x)
        await asyncio.sleep(0)
    await koti.odota(koti.laji)
    assert list(koti.o._soitot) == ["a3"] and koti.nimet("play")


@pytest.mark.parametrize("sama", [True, False])
async def test_seuraava_soi_omalla_tasollaan(koti, sama):
    """🔴 Käyttäjä hiljensi klo 7.00 herätyksen. Klo 7.05 herätys soi silti omalla tasollaan, ja edelliseltä peritty huone jää käyttäjän tasolle."""
    await _kaksi(koti, [{"id": koti.olo, "taso": 50}, {"id": koti.kei, "taso": 40}], [{"id": koti.olo, "taso": 50 if sama else 60}], "07:05")
    await koti.odota(koti.laji)
    for x in (koti.olo, koti.kei):
        await koti.hass.services.async_call("media_player", "volume_set", {"entity_id": x, "volume_level": .02}, blocking=True, context=Context())
    koti.nyt = datetime(2026, 12, 29, 7, 5, 1, tzinfo=HKI)
    await koti.o._kierros()
    await koti.odota(lambda: list(koti.o._soitot) == ["a2"] and koti.laji())
    await koti.odota(lambda: koti.hass.states.get(koti.olo).attributes["volume_level"] == (.5 if sama else .6))
    assert koti.hass.states.get(koti.kei).attributes["volume_level"] == .02


async def test_luku_onnistuu_myohemmin(koti, monkeypatch):
    """🔴 Tiedosto aukeaa vasta seuraavalla kierroksella: keskeytynyt herätys jatkuu silloin."""
    koti.o.m.kesken = {"a1": {"aika": time.time() - 5, "ajastus": M.puhdista({**AIKA, "kohteet": [{"id": koti.olo, "taso": 50}]}), "laji": None}}
    await koti.o._tallenna()

    async def ei_lue(_varasto):
        raise OSError
    with monkeypatch.context() as mp:
        mp.setattr(H, "lue", ei_lue)
        koti.o.lopeta()
        await koti.uusi()
    assert not koti.o._soitot
    await koti.o._kierros()
    await koti.odota(lambda: koti.laji() == "musiikki")


@pytest.mark.parametrize("oma", [True, False])
async def test_voimistuminen_jatkuu_uudelleenkaynnistyksen_yli(koti, oma, monkeypatch):
    monkeypatch.setattr(H, "VOIMISTUU_S", 1.5)
    await koti.soi(lopeta_min=None)
    await koti.odota(koti.laji)
    if oma:
        await koti.hass.services.async_call("media_player", "volume_set", {"entity_id": koti.olo, "volume_level": .02}, blocking=True, context=Context())
        await asyncio.sleep(.05)
    await _uudelleen(koti)
    await koti.odota(lambda: koti.hass.states.get(koti.kei).attributes["volume_level"] == .2)
    assert koti.hass.states.get(koti.olo).attributes["volume_level"] == (.02 if oma else .5) and not koti.nimet("media_stop")


async def test_palo_uudelleenkaynnistyksen_jalkeen(koti):
    await koti.soi(lopeta_min=30)
    await koti.odota(koti.laji)
    await _uudelleen(koti)
    koti.halytys = True
    await koti.odota(koti.loppui)
    assert any(k == "player_queues/clear" for k, _ in koti.ma) and not koti.nimet("media_stop")


async def test_music_assistant_sammuu_itse(koti):
    """Music Assistant pysäyttää jonot myös sammuessaan: katkos ei ole käyttäjän pysäytys."""
    await koti.soi(voimistuu=False)
    await koti.odota(koti.laji)
    koti.jono_tila["olo"] = {"state": "idle", "resume_pos": 4}
    for x in (koti.olo, koti.kei):
        koti.tila(x, "unavailable")
    await asyncio.sleep(.01)
    for x in (koti.olo, koti.kei):
        koti.tila(x, "idle")
    await koti.odota(lambda: koti.laji() == "klevra")


@pytest.mark.parametrize("palvelu", ["play_media", "volume_set", "join"])
async def test_katkennut_yhteys_ei_vaienna_heratysta(koti, palvelu):
    """🔴 Music Assistantin kirjasto peruu odottavat vastaukset, kun yhteys katkeaa. Se ei ole Home Assistantin sammuminen: varaääni soi."""
    alue = "music_assistant" if palvelu == "play_media" else "media_player"
    s = koti.hass.services.async_services_for_domain(alue)[palvelu]
    vanha, katkot = s.job.target, []

    async def katkeaa(c):
        if palvelu != "play_media" and not katkot or LISTA in (c.data.get("media_id") or []):
            katkot.append(1)
            f = asyncio.get_running_loop().create_future()
            asyncio.get_running_loop().call_later(.01, f.cancel)
            await f
        await vanha(c)
    koti.hass.services.async_register(alue, palvelu, katkeaa, schema=s.schema)
    await koti.soi()
    await koti.odota(lambda: koti.laji() is not None)
    assert katkot and koti.laji() == ("klevra" if palvelu == "play_media" else "musiikki") and koti.o.m.tulos["laji"] == koti.laji()


async def test_yhteyden_katko_ja_oma_peruutus():
    from custom_components.klevra.peruutus import vastaus

    async def odota(raja=None):
        f = asyncio.get_running_loop().create_future()
        if raja is None:
            asyncio.get_running_loop().call_soon(f.cancel)
        async with asyncio.timeout(raja):
            await vastaus(f)
    with pytest.raises(ConnectionError):
        await odota()
    with pytest.raises(TimeoutError):
        await odota(.01)
    t = asyncio.ensure_future(odota(5))
    await asyncio.sleep(0)
    t.cancel()
    with pytest.raises(asyncio.CancelledError):
        await t


async def test_katkennut_yhteys_music_assistantin_omissa_kyselyissa():
    from custom_components.klevra import soittosyy

    async def send_command(_komento, **_t):
        f = asyncio.get_running_loop().create_future()
        asyncio.get_running_loop().call_soon(f.cancel)
        await f
    mass = N(send_command=send_command)
    assert await soittosyy._kysy(mass, "config/providers") is None
    with pytest.raises(yhdessa.YhdessaVirhe, match="ma_ei_vastaa"):
        await yhdessa.Yhdessa._ma(N(_mass=lambda: mass), "players/all")


async def test_kokeilu_ei_muista_suihkun_nostamaa_aanta(koti):
    """🚿 Kaiutin on suihkun takia tasolla 50, tavallisesti 30: kokeilun jälkeen palaa 30."""
    from custom_components.klevra.suihkuaani_ha import AVAIN, SuihkuaaniHa
    from custom_components.klevra.suihkuaani import Ohjain
    s = koti.hass.data[AVAIN] = SuihkuaaniHa(koti.hass)
    s.ohjaimet = {koti.olo: Ohjain({"ennen": 30, "tavoite": 50})}
    await koti.tee("kokeile", ajastus={**AIKA, "kohteet": [{"id": koti.olo, "taso": 20}]})
    await koti.odota(koti.loppui)
    assert koti.hass.states.get(koti.olo).attributes["volume_level"] == .3


async def test_heratys_soi_valitussa_boksissa(koti):
    """Asukas on valinnut boksin herätykseen itse: sitä ei jätetä pois. Sovellus saa tiedon huomautusta varten."""
    b = koti.boksi()
    ok, v = await hallinta.Hallinta(koti.hass, None).suorita("musiikkiajastus_tila", {})
    assert ok and v["musiikkiajastus"]["televisiot"] == [b]
    ok, v = await hallinta.Hallinta(koti.hass, lambda e: e != b).suorita("musiikkiajastus_tila", {})
    assert v["musiikkiajastus"]["televisiot"] == []
    await koti.soi(kohteet=[{"id": b, "taso": 20}])
    await koti.odota(lambda: koti.hass.states.get(b).state == "playing")


async def test_heratyksen_loppu_ei_pysayta_muuta_sovellusta(koti):
    b = koti.boksi()
    await koti.soi(kohteet=[{"id": b, "taso": 20}])
    await koti.odota(lambda: koti.laji() == "musiikki")
    koti.tila(b, "playing", app_id="com.elokuvat")
    await koti.o._pysayta([b])
    assert not koti.nimet("media_stop")
