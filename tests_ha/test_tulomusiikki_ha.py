"""🎵 Musiikki kotiin tullessa ja lähtiessä oikean Home Assistantin tapahtumien läpi (Niko 29.12.2026). Säännöt: tests/test_tulomusiikki.py."""
import asyncio
import time
from datetime import datetime
from types import SimpleNamespace as N

import pytest
from homeassistant.core import callback

from custom_components.klevra import kotipoissa as KP, musiikkiajastus_ha as H, tulomusiikki as T
from test_musiikkiajastus_ha import AIKA, HKI, LISTA, koti  # noqa: F401 — sama koti ja samat soittimet

OVI, LIIKE = "binary_sensor.ulko_ovi", "binary_sensor.eteinen_liike"


@pytest.fixture
async def talo(koti, monkeypatch):  # noqa: F811
    k = koti
    monkeypatch.setattr(H, "KUULUTUS_S", .03)
    monkeypatch.setattr(H, "HALYTIN_S", .02)
    k.nyt = datetime(2026, 12, 29, 17, 0, tzinfo=HKI)
    k.halytin = k.hass.data["klevra_halytin"] = N(h=N(vaihe=None))
    k.hass.states.async_set(OVI, "off", {"device_class": "door", "friendly_name": "Ulko-ovi"})
    k.hass.states.async_set(LIIKE, "off", {"device_class": "motion", "friendly_name": "Eteinen"})
    k.kp = KP.KotiPoissaHallinta(k.hass)
    await k.kp.lataa()

    def asetus(**x):
        return {"paalla": True, "aloitus": "ovi", "tunnistin": OVI, "alku": "07:00", "loppu": "22:00", "kuka": [], "lista": {"uri": LISTA, "nimi": "Ilta"}, "sekoita": True,
                "kohteet": [{"id": k.olo, "taso": 25}, {"id": k.kei, "taso": 15}], "nousu_s": 0, "lopeta_min": None, **x}

    async def ota(**x):
        v = await k.tee("tulo_tallenna", tulo=asetus(**x))
        assert isinstance(v, dict), v
        return v

    async def lahde(kesto=3600, laite="p1"):
        await k.kp.lasnaolo(laite, "Puhelin", "kotona")
        await k.kp.lasnaolo(laite, "Puhelin", "poissa")
        k.kp.k.jasenet[laite]["muutettu"] -= kesto
        await k.kp._tee(k.kp.k.aika(time.time()))

    async def saavu(laite="p1"):
        await k.kp.lasnaolo(laite, "Puhelin", "kotona")

    async def ovi(anturi=OVI):
        k.hass.states.async_set(anturi, "off", k.hass.states.get(anturi).attributes)
        k.hass.states.async_set(anturi, "on", k.hass.states.get(anturi).attributes)
        await k.hass.async_block_till_done()

    async def hiljaa(s=.25):
        await asyncio.sleep(s)
        assert not k.nimet("play") and not k.nimet("volume_set"), k.kutsut
        return (k.o.m.tulo_tulos or {}).get("syy")
    k.asetus, k.ota, k.lahde, k.saavu, k.ovi, k.hiljaa = asetus, ota, lahde, saavu, ovi, hiljaa
    yield k
    k.kp.lopeta()


async def test_ovi_aloittaa_kerran(talo):
    v = await talo.ota()
    assert v["tulo"]["paalla"] and [(x["id"], x["laji"]) for x in v["tunnistimet"]] == [(OVI, "ovi"), (LIIKE, "liike")]
    await talo.lahde()
    await talo.saavu()
    await talo.hiljaa(.1)                                             # pihalla ei vielä soi
    await talo.ovi()
    await talo.odota(lambda: talo.o.m.tulo_tulos and talo.o.m.tulo_tulos["laji"] == "musiikki")
    assert {x: talo.hass.states.get(x).attributes["volume_level"] for x in (talo.olo, talo.kei)} == {talo.olo: .25, talo.kei: .15}
    v = talo.o.kuvaus()
    assert v["soi"] == [] and v["tulos"] is None and not talo.o.ilmoitukset           # ei näy herätyksenä
    for x in (talo.olo, talo.kei):
        talo.tila(x, "idle")
    await talo.ovi()
    await asyncio.sleep(.1)
    assert len(talo.nimet("play")) == 1


@pytest.mark.parametrize("tapa", ["heti", "liike", "ovi_ensin"])
async def test_muut_aloitukset(talo, tapa):
    await talo.ota(**{"heti": {"aloitus": "heti"}, "liike": {"aloitus": "liike", "tunnistin": LIIKE}, "ovi_ensin": {}}[tapa])
    await talo.lahde()
    if tapa == "ovi_ensin":                                            # puhelin huomasi saapumisen vasta oven avaamisen jälkeen
        await talo.ovi()
    await talo.saavu()
    if tapa == "liike":
        await talo.ovi(LIIKE)
    await talo.odota(lambda: talo.nimet("play"))


@pytest.mark.parametrize("syy", ["pois", "kello", "hiljainen_aika", "tv", "musiikki", "palo", "murto", "vanha_ovi", "ikkuna", "yhteys", "lahti", "kasin", "nappi", "muu_asukas"])
async def test_ei_ala(talo, syy, monkeypatch):
    if syy == "pois":
        await talo.ota(paalla=False)
    else:
        await talo.ota(**{"kello": {"alku": "18:00"}, "muu_asukas": {"kuka": ["p2"]}}.get(syy, {}))
    await talo.lahde()
    if syy == "vanha_ovi":
        await talo.ovi()
        talo.o._tunnistin_aika -= 300
    if syy == "hiljainen_aika":
        talo.hass.data["klevra_kaiuttimet"] = N(_hiljaista=lambda: True, kaytossa=False)
    if syy == "tv":
        talo.hass.states.async_set("media_player.tv", "on", {"device_class": "tv"})
    if syy == "musiikki":
        talo.tila(talo.kei, "playing")
    talo.halytys = syy == "palo"
    if syy == "murto":
        talo.halytin.h.vaihe = "halytys"
    if syy == "nappi":
        await talo.kp.kasin("kotona")
    else:
        await talo.saavu()
    if syy == "ikkuna":
        talo.o._tulo_odottaa = time.time() - 1
    if syy == "lahti":
        await talo.kp.lasnaolo("p1", "Puhelin", "poissa")
    if syy == "kasin":
        await talo.tee("tulo_paalle", paalla=False)
    if syy == "yhteys":                                                # tunnistimen yhteys palasi, ovi ei avautunut
        for x in ("unavailable", "on"):
            talo.hass.states.async_set(OVI, x, {"device_class": "door"})
        await talo.hass.async_block_till_done()
    elif syy != "vanha_ovi":
        await talo.ovi()
    assert await talo.hiljaa() == {"kello": "kello", "hiljainen_aika": "hiljainen_aika", "tv": "jo_soi", "musiikki": "jo_soi", "palo": "halytys", "murto": "halytys"}.get(syy)


async def test_oven_kuulutus_ei_esta(talo):
    await talo.ota()
    await talo.lahde()
    await talo.saavu()
    talo.tila(talo.kei, "playing")
    await talo.ovi()
    talo.tila(talo.kei, "idle")
    await talo.odota(lambda: talo.nimet("play"))


async def test_halyttimen_koodi_ensin(talo):
    await talo.ota()
    await talo.lahde()
    await talo.saavu()
    talo.halytin.h.vaihe = "sisaantulo"
    await talo.ovi()
    await talo.hiljaa(.1)
    talo.halytin.h.vaihe = None
    await talo.odota(lambda: talo.nimet("play"))


async def test_muutos_peruu_odottavan(talo):
    await talo.ota(aloitus="heti")
    await talo.lahde()
    talo.halytin.h.vaihe = "sisaantulo"
    await talo.saavu()
    await talo.tee("tulo_paalle", paalla=False)
    talo.halytin.h.vaihe = None
    await talo.hiljaa()


async def test_murto_kesken_soiton(talo):
    await talo.ota(aloitus="heti", lopeta_min=30)
    await talo.lahde()
    await talo.saavu()
    await talo.odota(talo.laji)
    talo.halytin.h.vaihe = "halytys"
    await talo.odota(talo.loppui)
    assert any(k == "player_queues/clear" for k, _ in talo.ma) and not talo.nimet("media_stop")


async def test_toinen_saapuja_ei_aloita_uudelleen(talo):
    await talo.ota()
    await talo.lahde(laite="p2")
    await talo.lahde()
    await talo.saavu()
    await talo.saavu("p2")                                              # samalla ovenavauksella
    await talo.ovi()
    await talo.odota(talo.laji)
    await talo.odota(talo.loppui)
    for x in (talo.olo, talo.kei):
        talo.tila(x, "idle")
    await talo.kp.lasnaolo("p2", "Puhelin", "poissa")
    talo.kp.k.jasenet["p2"]["muutettu"] -= 3600
    await talo.saavu("p2")
    await talo.ovi()
    await asyncio.sleep(.1)
    assert len(talo.nimet("play")) == 1


async def test_uudelleenkaynnistys_ei_aloita(talo):
    await talo.ota()
    await talo.lahde()
    await talo.saavu()
    talo.o.m.kesken[T.TULO] = {"aika": time.time(), "ajastus": T.ajastukseksi(talo.o.m.tulo), "laji": None}
    await talo.o._tallenna()
    talo.o.lopeta()
    await talo.uusi()
    assert talo.o.m.tulo["paalla"] and T.TULO not in talo.o.m.kesken
    await talo.ovi()
    await talo.hiljaa()


async def test_ei_ala_eika_heratysaani(talo):
    """Musiikki ei ala: ei Klevran ääntä, ei ilmoitusta, ja voimakkuus palaa. Syy näkyy sivulla."""
    talo.spotify = False
    await talo.ota(aloitus="heti")
    await talo.lahde()
    await talo.saavu()
    await talo.odota(lambda: (talo.o.m.tulo_tulos or {}).get("syy") == "ei_vastaa")
    await talo.odota(talo.loppui)
    assert not talo.o.ilmoitukset and talo.hass.states.get(talo.olo).attributes["volume_level"] == .5 and len(talo.nimet("play")) == 1


async def test_pehmea_nousu(talo, monkeypatch):
    monkeypatch.setattr(H.MusiikkiajastusHa, "_nousu", staticmethod(lambda a: .3 if a.get("tulo") else 300))
    await talo.ota(aloitus="heti", nousu_s=10)
    await talo.lahde()
    await talo.saavu()
    await talo.odota(lambda: talo.hass.states.get(talo.olo).attributes["volume_level"] == .25)
    tasot = [x[2]["volume_level"] for x in talo.nimet("volume_set") if x[1] == talo.olo]
    assert tasot[0] == .05 and tasot == sorted(tasot) and len(tasot) > 3
    await talo.odota(talo.loppui)
    assert not talo.nimet("media_stop") and talo.hass.states.get(talo.olo).state == "playing"


async def test_kokeilu(talo):
    v = await talo.tee("kokeile", tulo=talo.asetus(paalla=False))
    assert v["koe"]["tila"] == "kaynnissa" and v["tulo"] is None
    await talo.odota(talo.loppui)
    assert talo.o.koe == {"tila": "valmis", "laji": "musiikki", "syy": None, "palautus": "ok"} and talo.o.m.tulo_tulos is None


@pytest.mark.parametrize("paalla", [True, False])
async def test_lahto(talo, paalla):
    """Musiikki pysähtyy, kun viimeinen lähtee. Televisio jää."""
    assert talo.o.kuvaus()["lahto"] == {"pysayta": False}
    await talo.tee("lahto_tallenna", pysayta=paalla)
    talo.tila(talo.olo, "playing")
    talo.hass.states.async_set("media_player.tv", "playing", {"device_class": "tv"})
    await talo.kp.lasnaolo("p2", "Puhelin", "kotona")
    await talo.kp.kasin("poissa")                                      # nappi, vaikka joku on kotona
    await asyncio.sleep(.05)
    assert not talo.nimet("media_stop")
    await talo.kp.kasin("kotona")
    await talo.kp.lasnaolo("p2", "Puhelin", "poissa")
    talo.kp.k.jasenet["p2"]["muutettu"] -= 3600
    await talo.kp._tee(talo.kp.k.aika(time.time()))
    await asyncio.sleep(.1)
    assert talo.nimet("media_stop") == ([("media_stop", talo.olo, {})] if paalla else [])


async def test_lahto_poissa_napin_jalkeen(talo):
    """Asukas valitsee ovella Poissa, ja puhelin lähtee vasta sitten: musiikki pysähtyy kerran."""
    await talo.tee("lahto_tallenna", pysayta=True)
    talo.tila(talo.olo, "playing")
    await talo.kp.lasnaolo("p1", "Puhelin", "kotona")
    await talo.kp.kasin("poissa")
    await asyncio.sleep(.05)
    assert not talo.nimet("media_stop")                               # joku on vielä kotona
    for _ in range(2):                                                 # toinen ilmoitus ei ole uusi lähtö
        await talo.kp.lasnaolo("p1", "Puhelin", "poissa")
        await asyncio.sleep(.05)
        talo.tila(talo.olo, "playing")
    assert talo.nimet("media_stop") == [("media_stop", talo.olo, {})]


async def test_lahto_estaa_alkavan(talo):
    """Lähtö ehtii, kun musiikki on vasta alkamassa: se ei jää soimaan tyhjään kotiin."""
    talo.viive = .1
    await talo.ota(aloitus="heti")
    await talo.tee("lahto_tallenna", pysayta=True)
    await talo.lahde()
    await talo.saavu()
    await talo.odota(lambda: talo.o._soitot)
    talo.o.lahdettiin()
    await talo.odota(lambda: not talo.o._soitot)
    await asyncio.sleep(.2)
    assert talo.hass.states.get(talo.olo).state != "playing"


async def test_spotify_autossa_ei_esta(talo):
    from homeassistant.helpers import entity_registry as er
    r = er.async_get(talo.hass).async_get_or_create("media_player", "spotify", "tili", suggested_object_id="tili")
    talo.hass.states.async_set(r.entity_id, "playing")
    await talo.ota(aloitus="heti")
    await talo.lahde()
    await talo.saavu()
    await talo.odota(lambda: talo.nimet("play"))


async def test_heti_odottaa_halyttimen_purkua(talo):
    """🔴 Hälytin on päällä: «heti» ei ala pihalla, vaan vasta kun koodi on annettu."""
    talo.halytin.h.tila = "poissa"
    await talo.ota(aloitus="heti")
    await talo.lahde()
    await talo.saavu()
    await talo.hiljaa(.15)
    talo.halytin.h.tila = "kotona"
    await talo.odota(lambda: talo.nimet("play"))


async def test_murto_soiton_alkaessa(talo):
    """🔴 Murtohälytys laukeaa, kun musiikki on vasta alkamassa."""
    @callback
    def murto(t):                                                       # komennon hetkellä eikä kellosta: kuormitettu kone ei muuta järjestystä
        if t.data["service"] == "volume_set":
            talo.halytin.h.vaihe = "halytys"
    await talo.ota(aloitus="heti")
    await talo.lahde()
    talo.hass.bus.async_listen("call_service", murto)
    await talo.saavu()
    await talo.odota(lambda: talo.halytin.h.vaihe)
    await talo.odota(lambda: not talo.o._soitot)
    await asyncio.sleep(.2)
    assert not talo.nimet("play") and talo.hass.states.get(talo.olo).state != "playing" and talo.o.m.tulo_tulos["laji"] is None


async def test_heratys_ei_laajene(talo):
    """Herätys korvaa kotiintulon musiikin omassa kaiuttimessaan eikä ota sen muita huoneita."""
    await talo.ota(aloitus="heti", lopeta_min=30)
    await talo.lahde()
    await talo.saavu()
    await talo.odota(talo.laji)
    await talo.tee("tallenna", ajastus={**AIKA, "kello": "18:00", "kohteet": [{"id": talo.olo, "taso": 40}]})
    talo.nyt = datetime(2026, 12, 29, 18, 0, 1, tzinfo=HKI)
    await talo.o._kierros()
    await talo.odota(lambda: list(talo.o._soitot) == ["a1"] and talo.laji())
    assert [x["id"] for x in talo.o._soitot["a1"]["a"]["kohteet"]] == [talo.olo]


async def test_jakamaton_ja_kelvoton(talo):
    talo.jaettu = lambda x: x not in (OVI, talo.kei)
    yksi = [{"id": talo.olo, "taso": 20}]
    assert await talo.tee("tulo_tallenna", tulo=talo.asetus()) == "laite_ei_jaettu" == await talo.tee("tulo_tallenna", tulo=talo.asetus(kohteet=yksi))
    v = await talo.tee("tulo_tallenna", tulo=talo.asetus(kohteet=yksi, aloitus="liike", tunnistin=LIIKE))
    assert [x["id"] for x in v["tunnistimet"]] == [LIIKE]
    talo.jaettu = None
    assert await talo.tee("tulo_tallenna", tulo={}) == "tulo_ei_kelpaa" == await talo.tee("lahto_tallenna", pysayta=1)


async def test_virhe_ei_esta_kotona_poissaa(talo):
    def rikki(_s):
        raise RuntimeError
    talo.o.saapui = rikki
    await talo.lahde()
    await talo.saavu()
    assert talo.kp.k.tila == "kotona"


@pytest.mark.parametrize("teko", ["tulo_tallenna", "kokeile"])
@pytest.mark.parametrize("ajastus", [{}, {"kohteet": []}])
async def test_kaksi_kenttaa_ei_ohita_jakoa(talo, teko, ajastus):
    talo.jaettu = lambda x: x not in (OVI, talo.kei)
    assert await talo.tee(teko, ajastus=ajastus, tulo=talo.asetus()) == "laite_ei_jaettu"
    talo.jaettu = lambda x: x != talo.kei                              # ovi on jaettu, kaiutin ei
    assert await talo.tee(teko, ajastus=ajastus, tulo=talo.asetus()) == "laite_ei_jaettu"
    assert talo.o.m.tulo is None and not talo.o._soitot


async def test_jaon_poisto_piilottaa(talo):
    await talo.ota()
    talo.jaettu = lambda x: x not in (OVI, talo.kei)
    t = (await talo.tee("lahto_tallenna", pysayta=True))["tulo"]
    assert t["tunnistin"] is None and [x["id"] for x in t["kohteet"]] == [talo.olo] and talo.o.m.tulo["tunnistin"] == OVI


async def test_ovi_heratyksen_tallennuksen_aikana(talo):
    """🔴 Herätys on alkamassa samassa kaiuttimessa: kotiintulo ei korvaa sitä."""
    talo.o._ajasta = lambda: None                                     # oikea kello voi olla jo yli 18.00: ajastin ajaisi kierroksen toiseen kertaan ja jäisi odottamaan porttia
    await talo.ota()
    await talo.tee("tallenna", ajastus={**AIKA, "kello": "18:00", "kohteet": [{"id": talo.olo, "taso": 40}]})
    await talo.lahde()
    await talo.saavu()
    oikea, portti = talo.o._tallenna, asyncio.Event()

    async def hidas():
        await portti.wait()
        await oikea()
    talo.o._tallenna = hidas
    talo.nyt = datetime(2026, 12, 29, 18, 0, 1, tzinfo=HKI)
    kierros = asyncio.create_task(talo.o._kierros())
    await asyncio.sleep(.01)
    await talo.ovi()
    await asyncio.sleep(.1)
    portti.set()
    await kierros
    await talo.odota(talo.laji)
    await asyncio.sleep(.1)
    assert list(talo.o._soitot) == ["a1"] and talo.hass.states.get(talo.olo).attributes["volume_level"] <= .4 and talo.o.m.tulo_tulos["syy"] == "jo_soi"


async def test_soiva_heratys_estaa(talo):
    """Herätys on alkamassa, mutta mikään ei vielä soi."""
    await talo.ota(aloitus="heti")
    await talo.lahde()
    talo.o._soitot["a1"] = {"a": T.ajastukseksi(talo.o.m.tulo), "avain": "a1", "tyo": asyncio.create_task(asyncio.sleep(0)), "koe": False}
    await talo.saavu()
    assert await talo.hiljaa() == "jo_soi"
    talo.o._soitot.clear()


async def test_halytin_kuulee_oven_vasta_musiikin_jalkeen(talo):
    await talo.ota()
    await talo.lahde()
    await talo.saavu()
    talo.hass.loop.call_later(.01, lambda: setattr(talo.halytin.h, "vaihe", "sisaantulo"))
    await talo.ovi()
    await talo.hiljaa(.1)
    talo.halytin.h.vaihe = None
    await talo.odota(lambda: talo.nimet("play"))


async def test_lahto_saapumisen_aikana(talo, monkeypatch):
    """Puhelin ilmoittaa lähdön, kun saapumisen toimet ovat vielä kesken."""
    await talo.ota(aloitus="heti")
    await talo.lahde()
    oikea, portti = talo.kp._tee, asyncio.Event()

    async def hidas(toimet):
        await portti.wait()
        await oikea(toimet)
    monkeypatch.setattr(talo.kp, "_tee", hidas)
    saapuu = asyncio.create_task(talo.saavu())
    await asyncio.sleep(0)
    monkeypatch.setattr(talo.kp, "_tee", oikea)
    await talo.kp.lasnaolo("p1", "Puhelin", "poissa")
    portti.set()
    await saapuu
    await talo.hiljaa()


async def test_lahto_tallennuksen_aikana(talo):
    """Peruttu soitto ei jää keskeneräiseksi."""
    await talo.ota(aloitus="heti")
    await talo.lahde()
    portti, oikea = asyncio.Event(), talo.o._tallenna

    async def hidas():
        await portti.wait()
    talo.o._tallenna = hidas
    await talo.saavu()
    await talo.odota(lambda: T.TULO in talo.o.m.kesken)
    talo.o._tallenna = oikea
    await talo.kp.lasnaolo("p1", "Puhelin", "poissa")
    await asyncio.sleep(.02)
    assert T.TULO not in talo.o.m.kesken
    await talo.hiljaa(.05)


async def test_lahto_ei_koske_jakamattomaan(talo):
    await talo.tee("lahto_tallenna", pysayta=True)
    for x in (talo.olo, talo.kei):
        talo.tila(x, "playing")
    talo.hass.data["klevra"] = {"x": N(hallinta=N(jaettu=lambda e: e != talo.kei))}
    talo.o.lahdettiin()
    await asyncio.sleep(.1)
    assert [x[1] for x in talo.nimet("media_stop")] == [talo.olo]
    talo.hass.data.pop("klevra")


async def test_nousu_paattyy_tayteen_hitaalla_yhteydella(talo, monkeypatch):
    """Voimakkuuskomento kestää pidempään kuin nousun viimeinen väli."""
    monkeypatch.setattr(H.MusiikkiajastusHa, "_nousu", staticmethod(lambda a: .1 if a.get("tulo") else 300))
    oikea = H.MusiikkiajastusHa._kutsu

    async def hidas(self, s, nimi, tiedot, *a, **k):
        if nimi == "volume_set" and s["laji"] == "musiikki":
            await asyncio.sleep(.09)
        return await oikea(self, s, nimi, tiedot, *a, **k)
    monkeypatch.setattr(H.MusiikkiajastusHa, "_kutsu", hidas)
    await talo.ota(aloitus="heti", nousu_s=10)
    await talo.lahde()
    await talo.saavu()
    await talo.odota(talo.laji)
    await talo.odota(talo.loppui)
    assert talo.hass.states.get(talo.olo).attributes["volume_level"] == .25


@pytest.mark.parametrize("vika", [False, True])
async def test_boksi_ei_kaynnisty_kotiin_tullessa(talo, vika):
    b = talo.boksi()
    talo.ma_vika = vika
    await talo.ota(aloitus="heti", kohteet=[{"id": talo.olo, "taso": 25}, {"id": b, "taso": 25}])
    await talo.lahde()
    await talo.saavu()
    if vika:                                                           # ei tiedetä, mikä on televisio
        assert await talo.hiljaa() == "ei_vastaa"
        return
    await talo.odota(lambda: talo.hass.states.get(talo.olo).state == "playing")
    assert b not in {x[1] for x in talo.kutsut}


async def test_pelkka_boksi_kotiin_tullessa(talo):
    await talo.ota(aloitus="heti", kohteet=[{"id": talo.boksi(), "taso": 25}])
    await talo.lahde()
    await talo.saavu()
    assert await talo.hiljaa() == "televisio"


async def test_lahto_jattaa_muun_sovelluksen(talo):
    """Boksissa katsotaan elokuvaa: Music Assistantin rivi soi, mutta lähde on muu sovellus."""
    b = talo.boksi()
    await talo.tee("lahto_tallenna", pysayta=True)
    talo.tila(b, "playing", app_id="com.elokuvat"), talo.tila(talo.olo, "playing"), talo.tila(talo.kei, "playing", app_id="line_in")
    await talo.o._lahto_pysayta()
    assert talo.nimet("media_stop") == [("media_stop", talo.olo, {})]
