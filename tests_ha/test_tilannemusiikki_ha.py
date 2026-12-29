"""🎵 Musiikki tilanteessa oikean Home Assistantin palvelukutsujen läpi (Niko 29.12.2026 klo 19.33). Säännöt: tests/test_tilannemusiikki.py. Soittimet ja valot ovat tynkiä."""
import asyncio
from types import SimpleNamespace as N

import pytest
from homeassistant.core import Context
from homeassistant.helpers import area_registry as ar, entity_registry as er

from custom_components.klevra import hallinta, kytkinkohteet as K, kytkinkohteet_ha as KH, skeneajastus_ha as SH, suojatut, yhdessa
from custom_components.klevra.kotipoissa import KotiPoissaHallinta
from test_musiikkiajastus_ha import LISTA, koti  # noqa: F401 — samat soittimet

VALO, KEITTIOVALO = "light.olohuone_katto", "light.keittio_katto"


@pytest.fixture
async def talo(koti, monkeypatch):  # noqa: F811
    k, hass = koti, koti.hass
    monkeypatch.setattr(K, "TUPLA_S", 0)
    monkeypatch.setattr(K, "SAMMUTA_TUPLA_S", 0)
    k.halytin = hass.data["klevra_halytin"] = N(h=N(vaihe=None))
    k.rivit, k.nro, k.valoja, k.jono_vika = {"olo": [], "kei": []}, 0, [], False
    reg, alueet = er.async_get(hass), ar.async_get(hass)
    k.alue = {n: alueet.async_get_or_create(n).id for n in ("Olohuone", "Keittiö")}
    for e, n in ((VALO, "Olohuone"), (KEITTIOVALO, "Keittiö")):
        reg.async_get_or_create("light", "testi", e, suggested_object_id=e.split(".")[1])
        reg.async_update_entity(e, area_id=k.alue[n])
        hass.states.async_set(e, "off", {"supported_color_modes": ["onoff"], "color_mode": "onoff"})
    reg.async_update_entity(k.olo, area_id=k.alue["Olohuone"])
    reg.async_update_entity(k.kei, area_id=k.alue["Keittiö"])

    async def valo(c):
        for e in c.data["entity_id"] if isinstance(c.data["entity_id"], list) else [c.data["entity_id"]]:
            k.valoja.append((c.service, e))
            hass.states.async_set(e, "on" if c.service == "turn_on" else "off", hass.states.get(e).attributes)

    async def siirra(c):
        uusi, vanha = c.data["entity_id"], c.data["source_player"]
        k.kutsut.append(("siirra", uusi, {"mista": vanha}))
        jasenet = [e for e in hass.states.get(vanha).attributes["group_members"] if e != vanha]
        k.tila(vanha, "idle", group_members=[vanha])
        for e in jasenet:
            k.tila(e, "playing", group_members=jasenet)
    for x in ("turn_on", "turn_off"):
        hass.services.async_register("light", x, valo)
    hass.services.async_register("music_assistant", "transfer_queue", siirra)

    def uusi_jono(t):
        """Jokainen «soita» antaa jonon riveille uudet tunnukset, kuten Music Assistant."""
        if (t.data["domain"], t.data["service"]) == ("music_assistant", "play_media"):
            k.nro += 1
            e = t.data["service_data"]["entity_id"]
            k.rivit["olo" if (e[0] if isinstance(e, list) else e) == k.olo else "kei"] = [{"queue_item_id": f"q{k.nro}-{i}"} for i in range(9)]
    from homeassistant.core import callback
    hass.bus.async_listen("call_service", callback(uusi_jono))
    y = yhdessa.hae(hass)
    vanha_ma = y._ma

    async def ma(komento, raja=None, **t):
        if komento.endswith("/items"):
            if k.jono_vika:
                raise OSError
            return k.rivit[t["queue_id"]]
        return await vanha_ma(komento, raja=raja, **t)
    y._ma = ma
    s = hass.data[suojatut.SUOJATUT_AVAIN] = suojatut.Suojatut(hass)
    await s.lataa()
    k.kp = hass.data["klevra_kotipoissa"] = KotiPoissaHallinta(hass)
    await k.kp.lataa()
    k.kk = hass.data[KH.AVAIN] = KH.KytkinKohteet(hass)
    await k.kk.kaynnista()

    def musiikki(**x):
        return {"teko": "soita", "lista": {"uri": LISTA, "nimi": "Ilta"}, "kohteet": [{"id": k.olo, "taso": 25}, {"id": k.kei, "taso": 15}], "voimistuu": False, **x}

    async def tilanne(m, valot=(VALO,), tunnus="41"):
        await k.kk.aseta_tilanne(tunnus, {"nimi": "Leffa", "toiminnot": [{"entity_id": e, "kyky": "onoff", "arvo": True} for e in valot], **({"musiikki": m} if m else {})})

    async def paina(palauta=True, tunnus="41", saanto="kohde_a", **data):
        await k.kk._palvelu(N(data={"saanto": saanto, **data} if data else {"saanto": saanto, "teko": "aja", "tilanne": tunnus, "palauta": palauta}, context=Context()))
        await hass.async_block_till_done()
        return k.kk.tulokset[saanto]

    async def soimaan(**x):
        await tilanne(musiikki(**x))
        assert (await paina())["ok"]
        await k.odota(lambda: (k.o.m.tilanteet.get("41") or {}).get("jono"))

    async def tm(teko, m=None, tunnus="41"):
        ok, v = await hallinta.Hallinta(hass, getattr(k, "jaettu", None)).suorita("tilannemusiikki", {"teko": teko, "id": tunnus, "musiikki": m})
        return v["tilannemusiikki"]["tulos"] if ok else v["syy"]
    k.musiikki, k.tilanne, k.paina, k.soimaan, k.tm = musiikki, tilanne, paina, soimaan, tm
    k.soiko = lambda e: hass.states.get(e).state == "playing"
    k.palaa = lambda e: hass.states.get(e).state == "on"
    k.taso = lambda e: hass.states.get(e).attributes["volume_level"]
    yield k
    k.kk.lopeta(), k.kp.lopeta()


async def test_valot_ja_musiikki_ja_toinen_painallus(talo):
    await talo.soimaan()
    assert talo.palaa(VALO) and talo.soiko(talo.olo) and talo.soiko(talo.kei) and (talo.taso(talo.olo), talo.taso(talo.kei)) == (.25, .15)
    v = talo.o.kuvaus()
    assert v["soi"] == [] and v["tulos"] is None and v["tilanteet"]["41"]["laji"] == "musiikki" and not talo.o.ilmoitukset
    assert (await talo.paina())["ok"] and not talo.palaa(VALO) and not talo.soiko(talo.olo) and not talo.soiko(talo.kei)
    assert (await talo.paina())["ok"]                                   # kolmas aloittaa taas
    await talo.odota(lambda: len(talo.nimet("play")) == 2 and talo.soiko(talo.olo))


async def test_toinen_painallus_heti(talo):
    talo.viive = .1
    await talo.tilanne(talo.musiikki())
    await talo.paina()
    await talo.paina()
    await talo.odota(talo.loppui)
    await asyncio.sleep(.15)
    assert not talo.soiko(talo.olo) and not talo.palaa(VALO) and len(talo.nimet("play")) <= 1 and "41" in talo.o.m.tilanteet


async def test_seurannan_jalkeenkin_oma(talo):
    """Seuranta loppuu muutamassa minuutissa, mutta musiikki on yhä tilanteen."""
    await talo.soimaan()
    await talo.odota(talo.loppui)
    assert talo.soiko(talo.olo)
    talo.o.lopeta()
    await talo.uusi()                                                   # myös uudelleenkäynnistyksen jälkeen
    assert (await talo.paina(palauta=False))["ok"] and not talo.soiko(talo.olo) and talo.palaa(VALO)


@pytest.mark.parametrize("kesken", [True, False])
async def test_muun_aloittamaan_ei_kosketa(talo, kesken):
    await talo.soimaan()
    if not kesken:
        await talo.odota(talo.loppui)
    await talo.hass.services.async_call("music_assistant", "play_media", {"entity_id": talo.olo, "media_id": LISTA}, blocking=True)
    talo.kutsut.clear()
    await talo.paina()
    assert not talo.palaa(VALO) and talo.soiko(talo.olo) and not talo.nimet("media_stop") and not talo.nimet("play")      # valot palasivat, musiikki on asukkaan


async def test_epavarma_ei_pysayta(talo):
    await talo.soimaan()
    await talo.odota(talo.loppui)
    talo.jono_vika = True
    assert await talo.tm("pysayta") == "ei_soinut" and talo.soiko(talo.olo)


async def test_toinen_painallus_pois_valinnasta(talo):
    await talo.soimaan(uudelleen=False)
    await talo.paina()
    assert not talo.palaa(VALO) and talo.soiko(talo.olo) and len(talo.nimet("play")) == 1


@pytest.mark.parametrize("syy", ["palo", "murto"])
async def test_halytys_edella(talo, syy):
    await talo.tilanne(talo.musiikki())
    if syy == "palo":
        talo.halytys = True
    else:
        talo.halytin.h.vaihe = "halytys"
    r = await talo.paina()
    assert r["syy"] == "musiikki_halytys" and talo.palaa(VALO) and not talo.nimet("play") and not talo.nimet("volume_set")
    talo.halytys, talo.halytin.h.vaihe = False, None
    await talo.paina(palauta=False)
    await talo.odota(lambda: talo.soiko(talo.olo))
    talo.kutsut.clear()
    talo.halytin.h.vaihe = "halytys"
    await talo.odota(talo.loppui)
    assert ("player_queues/clear", {"queue_id": "olo", "skip_stop": True}) in talo.ma and not talo.kutsut


async def test_kaiutin_ei_vastaa(talo):
    talo.tila(talo.kei, "unavailable")
    await talo.soimaan()
    assert talo.palaa(VALO) and talo.soiko(talo.olo) and talo.o.kuvaus()["tilanteet"]["41"]["ei_vastaa"] == [talo.kei]
    talo.tila(talo.olo, "unavailable")
    await talo.odota(talo.loppui)
    await talo.paina(palauta=False)
    await talo.odota(lambda: talo.o.m.tilanteet["41"]["syy"] == "ei_vastaa")
    assert talo.palaa(VALO) and not talo.o.ilmoitukset


async def test_televisiota_ei_kaynnisteta(talo):
    talo.tila(talo.kei, device_class="tv")
    with pytest.raises(K.KohdeVirhe, match="sisalto_kielletty"):
        await talo.tilanne(talo.musiikki())
    assert await talo.tm("soita", talo.musiikki()) == "soi"             # suoraan pyydettynäkin televisio jää pois
    await talo.odota(lambda: talo.soiko(talo.olo))
    assert not talo.soiko(talo.kei) and talo.kei not in {x[1] for x in talo.kutsut}


async def test_hiljainen_aika_rajaa(talo):
    talo.hass.data["klevra_kaiuttimet"] = N(_hiljaista=lambda: True, kaytossa=False)
    await talo.soimaan(kohteet=[{"id": talo.olo, "taso": 80}, {"id": talo.kei, "taso": 15}])
    assert (talo.taso(talo.olo), talo.taso(talo.kei)) == (.4, .15)


async def test_voimistuu(talo):
    await talo.soimaan(voimistuu=True)
    assert talo.nimet("volume_set")[0][2]["volume_level"] == .05
    await talo.odota(lambda: talo.taso(talo.olo) == .25)


async def test_heratys_ei_laajene_tilanteen_huoneisiin(talo):
    """Yhteinen kaiutin vaihtuu herätykselle, mutta herätys ei ala soida tilanteen muissa huoneissa."""
    await talo.soimaan(voimistuu=True)
    await talo.soi(kohteet=[{"id": talo.kei, "taso": 20}])
    await talo.odota(lambda: talo.laji() == "musiikki" and talo.soiko(talo.kei))
    assert [x["id"] for x in talo.o._soitot["a1"]["a"]["kohteet"]] == [talo.kei] and talo.soiko(talo.olo)


async def test_ei_ala_uudelleenkaynnistyksesta(talo):
    talo.viive = .2
    await talo.tilanne(talo.musiikki())
    await talo.paina()
    talo.o.lopeta()
    await asyncio.sleep(.05)
    talo.kutsut.clear()
    await talo.uusi()
    await asyncio.sleep(.1)
    assert not talo.nimet("play") and not talo.o.m.kesken and not talo.o.ilmoitukset


async def test_pelkka_musiikki_ja_pelkka_pysaytys(talo):
    await talo.tilanne(talo.musiikki(), valot=())
    assert (await talo.paina())["ok"]
    await talo.odota(lambda: talo.soiko(talo.kei))
    await talo.tilanne({"teko": "pysayta", "kohteet": None}, valot=(), tunnus="42")
    assert (await talo.paina(tunnus="42", saanto="kohde_b"))["ok"] and not talo.soiko(talo.olo) and not talo.soiko(talo.kei) and not talo.valoja
    with pytest.raises(K.KohdeVirhe):
        await talo.tilanne(None, valot=())


async def test_pysaytys_yhdesta_huoneesta(talo):
    """Ryhmän johtaja hiljenee, ja muut huoneet jatkavat. Jäsen vain irrotetaan."""
    await talo.soimaan()
    await talo.odota(talo.loppui)
    await talo.o.musiikki_pois([talo.olo])
    assert not talo.soiko(talo.olo) and talo.soiko(talo.kei) and talo.nimet("siirra") and not talo.nimet("media_stop")
    talo.tila(talo.olo, "playing", group_members=[talo.olo, talo.kei]), talo.tila(talo.kei, "playing", group_members=[talo.olo, talo.kei])
    talo.kutsut.clear()
    await talo.o.musiikki_pois([talo.kei])
    assert talo.kutsut[0][:2] == ("unjoin", talo.kei) and talo.soiko(talo.olo) and talo.olo not in {x[1] for x in talo.kutsut}


@pytest.mark.parametrize(("musiikki", "jatkuu"), [(True, False), (None, True)])
async def test_sammuta_kaikki_ja_musiikki(talo, musiikki, jatkuu):
    for e in (VALO, KEITTIOVALO):
        talo.hass.states.async_set(e, "on", talo.hass.states.get(e).attributes)
    talo.tila(talo.olo, "playing"), talo.tila(talo.kei, "playing")
    d = {"saanto": "kohde_s", "teko": "sammuta", "valot": {"huoneet": [talo.alue["Olohuone"]], "pois": [], "palautus_min": 60, **({"musiikki": musiikki} if musiikki else {})}}
    assert (await talo.paina(**d))["ok"]
    assert not talo.palaa(VALO) and talo.palaa(KEITTIOVALO) and talo.soiko(talo.olo) is jatkuu and talo.soiko(talo.kei)
    assert (await talo.paina(**d))["ok"] and talo.palaa(VALO) and talo.soiko(talo.olo) is jatkuu and not talo.nimet("play")   # musiikki ei ala uudelleen


async def test_sammuta_pimeassa_pysayttaa_musiikin(talo):
    talo.tila(talo.olo, "playing")
    r = await talo.paina(saanto="kohde_s", teko="sammuta", valot={"huoneet": None, "pois": [], "palautus_min": 60, "musiikki": True})
    assert r["ok"] and not talo.soiko(talo.olo) and not talo.valoja


async def test_musiikkivika_ei_esta_valoja(talo):
    await talo.tilanne(talo.musiikki())
    del talo.hass.data["klevra_musiikkiajastus"]
    r = await talo.paina()
    assert r["syy"] == "musiikki_ei_kaytossa" and talo.palaa(VALO)


async def test_sovelluksen_nappi_ja_jako(talo):
    m = talo.musiikki()
    assert await talo.tm("vaihda", m) == "soi"
    await talo.odota(lambda: talo.o.m.tilanteet["41"]["jono"])
    assert await talo.tm("vaihda", m) == "pysaytetty" and not talo.soiko(talo.olo)
    assert await talo.tm("vaihda") == "musiikki_ei_kelpaa" and await talo.tm("x", m) == "musiikki_ei_kelpaa"
    talo.jaettu = lambda e: e != talo.kei
    assert await talo.tm("vaihda", m) == "laite_ei_jaettu" and await talo.tm("vaihda", {"teko": "pysayta", "kohteet": [talo.kei]}) == "laite_ei_jaettu"


async def test_kodin_ajastus(talo):
    s = SH.SkeneAjastusHa(talo.hass) if hasattr(SH, "SkeneAjastusHa") else next(v for n, v in vars(SH).items() if isinstance(v, type) and v.__module__ == SH.__name__)(talo.hass)
    s.a.aseta_sisalto({"id": 41, "nimi": "Ilta", "toiminnot": [], "lopeta_toiminnot": [], "ohita": [], "musiikki": talo.musiikki()})
    await s._ajaa_era(s.a.kasin(41, "alku", talo.nyt))
    assert s.a.kuittaukset[-1]["tulos"] == "ajettu"
    await talo.odota(lambda: talo.o.m.tilanteet["41"]["jono"])
    await s._ajaa_era(s.a.kasin(41, "loppu", talo.nyt))
    assert not talo.soiko(talo.olo) and s.a.kuittaukset[-1]["tulos"] == "ajettu"
