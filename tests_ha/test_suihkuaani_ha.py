"""🚿 Kovemmalle suihkun ajaksi oikean Home Assistantin palvelukutsujen läpi (suihkuaani_ha.py). Kaiuttimet ovat tynkiä, ja kello on testin oma."""
from datetime import timedelta
from types import SimpleNamespace as N

import pytest
from homeassistant.core import Context
from homeassistant.helpers import area_registry as ar, entity_registry as er
from homeassistant.util import dt
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.klevra import hallinta, musiikkiajastus_ha, soittovuoro, suihkuaani_ha as H, tallennus, yhdessa
from custom_components.klevra.palotelevisio import oma_taso


@pytest.fixture
async def koti(hass, monkeypatch):
    monkeypatch.setattr(H, "VALI_S", 3600)
    monkeypatch.setattr(H, "KIERROS_S", 3600)
    e = MockConfigEntry(domain="music_assistant", unique_id="x")
    e.add_to_hass(hass)
    reg, alueet = er.async_get(hass), ar.async_get(hass)
    kylpy = alueet.async_create("Kylpyhuone").id
    k = N(hass=hass, reg=reg, alueet=alueet, t=10000., kutsut=[], halytys=False, kuulutus=False)
    k.kph, k.olo, k.ryhma = (reg.async_get_or_create("media_player", "music_assistant", n, suggested_object_id=n, config_entry=e).entity_id for n in ("kylpyhuone", "olohuone", "koko_koti"))
    k.kosteus = reg.async_get_or_create("sensor", "shelly", "h", suggested_object_id="kylpy_kosteus").entity_id
    k.lampo = reg.async_get_or_create("sensor", "shelly", "t", suggested_object_id="kylpy_lampo").entity_id
    k.liike = reg.async_get_or_create("binary_sensor", "shelly", "m", suggested_object_id="kylpy_liike").entity_id
    for x in (k.kosteus, k.lampo, k.kph):
        reg.async_update_entity(x, area_id=kylpy)

    def tila(eid, st=None, **a):
        vanha = hass.states.get(eid)
        hass.states.async_set(eid, st if st is not None else vanha.state, {**(vanha.attributes if vanha else {}), **a})
    k.tila = tila
    tila(k.kph, "playing", volume_level=.4, group_members=[k.olo, k.kph])
    tila(k.olo, "playing", volume_level=.35, group_members=[k.olo, k.kph])
    tila(k.ryhma, "playing", volume_level=.4, mass_player_type="group")
    tila(k.kosteus, "45", device_class="humidity", friendly_name="Kylpyhuoneen kosteus")
    tila(k.lampo, "22", device_class="temperature")

    async def volume_set(c):
        x = c.data["entity_id"]
        for y in x if isinstance(x, list) else [x]:
            k.kutsut.append((y, round(c.data["volume_level"] * 100)))
            tila(y, volume_level=c.data["volume_level"])
    hass.services.async_register("media_player", "volume_set", volume_set)
    monkeypatch.setattr(yhdessa, "hae", lambda _h: N(halytys=lambda: k.halytys))
    monkeypatch.setattr(soittovuoro, "hae", lambda _h: N(_kuuluttaa=lambda: k.kuulutus))

    async def uusi(tuore=False):
        k.o = H.SuihkuaaniHa(hass, kello=lambda: k.t)
        hass.data[H.AVAIN] = k.o
        await k.o.lataa()
        await hass.async_block_till_done()
        if not tuore:                                                  # Home Assistant on ollut käynnissä pitkään
            kauan()
        return k.o

    def kauan():
        """Nykyisiä saunan laitteita on seurattu katkotta yli 3 tuntia ilman kuumaa."""
        k.o.saunan_tila()
        k.o.vahti.esto_t, k.o.vahti.paalla_t, k.o._saunasyy = k.t - H.SAUNA_JAAHTYY_S, None, {}
    k.kauan = kauan

    def saunakoti():
        """Koti, jossa on sauna, kylmä kiuas ja omistajan vastaus «On»."""
        k.o.saunamittari = "on"
        tila("climate.kiuas", "off")
        vanhenna()
        kauan()
    k.saunakoti = saunakoti

    def vanhenna(s=660):
        for _ in range(s // 60):
            k.t += 60
            k.o._minuutti()
    k.vanhenna = vanhenna

    def lupa(paalla):
        k.o.aseta_lupa(paalla)
    k.lupa = lupa

    async def aja(s):
        for _ in range(s):
            k.t += 1
            await k.o._kierros()
            await hass.async_block_till_done(wait_background_tasks=True)
        return k

    async def tee(teko, eid=None, **t):
        ok, v = await hallinta.Hallinta(hass, getattr(k, "jaettu", None)).suorita("suihkuaani_tee", {"teko": teko, "id": eid or k.kph, **t})
        return v["suihkuaani"] if ok else v["syy"]

    async def suihku(c=60):
        k.t += 30
        tila(k.kosteus, str(c))
        await hass.async_block_till_done()

    def taso(eid=None):
        return round(hass.states.get(eid or k.kph).attributes["volume_level"] * 100)
    k.uusi, k.aja, k.tee, k.suihku, k.taso = uusi, aja, tee, suihku, taso
    k.rivi = lambda: next(x for x in k.o.kuvaus()["kaiuttimet"] if x["id"] == k.kph)
    k.sulje = lambda: suihku(50)
    await uusi()
    k.lupa(True)
    k.o.saunamittari = "ei_saunaa"
    vanhenna()
    await hass.async_block_till_done(wait_background_tasks=True)
    yield k
    k.o.lopeta()


async def paalle(k, **a):
    v = await k.tee("aseta", asetukset={"paalla": True, "anturi": k.kosteus, **a})
    assert isinstance(v, dict), v


async def test_oletus_pois(koti):
    await koti.suihku()
    await koti.aja(60)
    assert koti.kutsut == [] and koti.o._ajastin is None and koti.rivi()["asetukset"]["paalla"] is False
    assert [x["id"] for x in koti.o.kuvaus()["kaiuttimet"]] == [koti.kph, koti.olo]            # ryhmäsoitinta ei voi valita
    assert koti.o.kuvaus()["anturit"] == [{"id": koti.kosteus, "nimi": "Kylpyhuoneen kosteus", "huone": "Kylpyhuone", "kosteus": 60, "liike": False}]


async def test_suihku_nostaa_vain_valittua_kaiutinta(koti):
    await paalle(koti)
    await koti.aja(20)
    assert koti.kutsut == []
    await koti.suihku()
    await koti.aja(40)
    assert koti.kutsut == [(koti.kph, x) for x in (45, 50, 55, 60)] and koti.taso(koti.olo) == 35
    r = koti.rivi()
    assert (r["suihku"], r["nostettu"], r["ennen"], r["taso"], r["huone"]) == (True, True, 40, 60, "Kylpyhuone")
    await koti.sulje()
    await koti.aja(60)
    assert koti.taso() == 40 and koti.o._ajastin is None and {x[0] for x in koti.kutsut} == {koti.kph}
    await koti.suihku(65)
    await koti.aja(40)
    assert koti.taso() == 60


async def test_ennen_arvo_levylla_ennen_ensimmaista_porrasta(koti, monkeypatch):
    await paalle(koti)
    nahty = []
    alku = koti.o._aseta_taso

    async def aseta(eid, taso):
        nahty.append((await koti.o._varasto.async_load())["kesken"])
        await alku(eid, taso)
    monkeypatch.setattr(koti.o, "_aseta_taso", aseta)
    await koti.suihku()
    await koti.aja(40)
    assert nahty[0] == {koti.kph: {"ennen": 40, "tavoite": 60}}


async def test_ei_nosteta_jos_levy_on_taynna(koti, monkeypatch):
    await paalle(koti)

    async def taynna(*_a):
        raise tallennus.TallennusVirhe
    monkeypatch.setattr(tallennus, "varma", taynna)
    await koti.suihku()
    await koti.aja(40)
    assert koti.kutsut == []


@pytest.mark.parametrize("hetki", [5, 40])
async def test_uudelleenkaynnistys_palauttaa(koti, hetki):
    await paalle(koti)
    await koti.suihku()
    await koti.aja(hetki)
    assert koti.taso() > 40
    koti.o.lopeta()
    koti.tila(koti.kph, "unavailable")
    await koti.uusi()
    await koti.aja(30)
    assert koti.rivi()["nostettu"]
    koti.tila(koti.kph, "playing")
    await koti.aja(60)
    assert koti.taso() == 40 and (await koti.o._varasto.async_load())["kesken"] == {}


@pytest.mark.parametrize("lahde", ["lampo", "nousu", "kiuas", "puhallin", "oppi", "saunatila", "kytkin", "huone", "mittari_poissa", "alue"])
@pytest.mark.parametrize("kesken", [False, True])
async def test_sauna(koti, lahde, kesken, monkeypatch):
    """🔴 Nikon ehto: sauna päällä ja kosteus nousee → ääni ei nouse. Kesken noston alkava sauna palauttaa äänen."""
    await paalle(koti)
    koti.saunakoti()

    async def sauna():
        syy = "sauna_paalla"
        if lahde == "lampo":
            koti.tila("sensor.loylyhuone", "60", device_class="temperature")
        elif lahde == "nousu":
            koti.tila("sensor.sauna", "20", device_class="temperature")
            koti.o._lampokierros()
            koti.t += 1
            koti.tila("sensor.sauna", "24", device_class="temperature")
            koti.o._lampokierros()
        elif lahde == "kiuas":
            koti.tila("sensor.k", "lampenee", kiuas_tila_anturi=True)
        elif lahde == "puhallin":
            koti.hass.data["klevra_puhaltimet"] = N(oppivat={"x": N(tila="kuivaus")}, data={})
        elif lahde == "oppi":
            koti.hass.data["klevra_saunaoppi"] = N(asetukset={"paalla": True, "anturi": None}, sauna=N(tila="lampenee"))
        elif lahde == "saunatila":
            koti.tila("automation.a", "on", id="klevra_psaunatila1", last_triggered=dt.utcnow() - timedelta(hours=1))
            koti.tila("automation.b", "on", id="klevra_psaunatila1_pois", last_triggered=dt.utcnow() - timedelta(hours=9))
        elif lahde == "kytkin":
            koti.tila("climate.kiuas", "on")
        elif lahde == "huone":
            koti.t += 1
            koti.tila(koti.lampo, "26")
            koti.o._lampokierros()
            syy = "huone_lampenee"
        elif lahde == "mittari_poissa":
            koti.tila("sensor.sauna", "unavailable", device_class="temperature")
            syy = "sauna_ei_tietoa"
        else:
            koti.hass.states.async_remove("climate.kiuas")              # ainoa kiuas poistui
            syy = "sauna_ei_mittaria"
        koti.t += H.SAUNA_VALI_S
        return syy
    if kesken:
        await koti.suihku()
        await koti.aja(40)
        assert koti.taso() == 60
        syy = await sauna()
        await koti.aja(60)
    else:
        syy = await sauna()
        await koti.suihku()
        await koti.aja(60)
        assert koti.kutsut == []
    r = koti.rivi()
    assert koti.taso() == 40 and r["syy"] == r["este"] == syy and r["suihku"]
    koti.hass.data.pop("klevra_puhaltimet", None), koti.hass.data.pop("klevra_saunaoppi", None)


async def test_kylma_sauna_ei_esta(koti):
    await paalle(koti)
    koti.saunakoti()
    koti.tila("sensor.sauna", "21", device_class="temperature")
    koti.tila("climate.kiuas", "off")
    koti.tila("light.saunan_valo", "on")
    koti.tila("automation.a", "on", id="klevra_psaunatila1", last_triggered=dt.utcnow() - timedelta(hours=5))
    koti.tila("automation.b", "on", id="klevra_psaunatila1_pois", last_triggered=dt.utcnow() - timedelta(hours=3))
    koti.vanhenna()
    koti.kauan()
    await koti.suihku()
    await koti.aja(40)
    assert koti.taso() == 60


async def test_virhe_saunan_luvussa_ei_nosta(koti, monkeypatch):
    await paalle(koti)
    monkeypatch.setattr(koti.o, "_saunan_mittarit", lambda: 1 / 0)
    await koti.suihku()
    await koti.aja(40)
    assert koti.kutsut == [] and koti.rivi()["este"] == "sauna_ei_tietoa"


@pytest.mark.parametrize("kohde", ["entiteetti", "huone"])
async def test_oma_saato(koti, kohde):
    await paalle(koti)
    await koti.suihku()
    await koti.aja(6)
    d = {"entity_id": koti.kph} if kohde == "entiteetti" else {"area_id": koti.reg.async_get(koti.kph).area_id}
    if kohde == "huone":      # tynkä ei osaa huoneita: vain komennon tunnistus
        koti.hass.bus.async_fire("call_service", {"domain": "media_player", "service": "volume_down", "service_data": d})
        koti.tila(koti.kph, volume_level=.3)
        await koti.hass.async_block_till_done()
    else:
        await koti.hass.services.async_call("media_player", "volume_set", {**d, "volume_level": .3}, blocking=True)
    n = len(koti.kutsut)
    await koti.aja(120)
    assert koti.taso() == 30 and len(koti.kutsut) == n and koti.rivi()["syy"] == "oma_saato"
    await koti.sulje()
    await koti.aja(60)
    assert koti.taso() == 30 and (await koti.o._varasto.async_load())["kesken"] == {}


async def test_oma_saato_samaan_tasoon_jaa(koti):
    """Asukas valitsi itse juuri sen tason, johon Klevra oli nostanut."""
    await paalle(koti)
    await koti.suihku()
    await koti.aja(40)
    await koti.hass.services.async_call("media_player", "volume_set", {"entity_id": koti.kph, "volume_level": .6}, blocking=True)
    await koti.sulje()
    await koti.aja(60)
    assert koti.taso() == 60


async def test_uudelleenkaynnistys_siivoaa_vanhan_merkinnan(koti):
    await paalle(koti)
    await koti.suihku()
    await koti.aja(40)
    koti.o.lopeta()
    koti.tila(koti.kph, volume_level=.2)
    await koti.uusi()
    await koti.aja(5)
    assert koti.taso() == 20 and (await koti.o._varasto.async_load())["kesken"] == {}


async def test_toisen_huoneen_saato_ei_lopeta(koti):
    await paalle(koti)
    await koti.suihku()
    await koti.aja(6)
    await koti.hass.services.async_call("media_player", "volume_set", {"entity_id": koti.olo, "volume_level": .3}, blocking=True)
    await koti.aja(40)
    assert koti.taso() == 60 and koti.taso(koti.olo) == 30


async def test_automaation_ilmoitus_ei_ole_kayttajan_saato(koti):
    """Automaatio: ääni 80, ilmoitus, ääni takaisin siihen, mikä se oli."""
    await paalle(koti)
    await koti.suihku()
    await koti.aja(40)
    c = Context(parent_id="automaatio")
    await koti.hass.services.async_call("media_player", "volume_set", {"entity_id": koti.kph, "volume_level": .8}, blocking=True, context=c)
    koti.kuulutus = True
    await koti.aja(20)
    await koti.hass.services.async_call("media_player", "volume_set", {"entity_id": koti.kph, "volume_level": .6}, blocking=True, context=c)
    koti.kuulutus = False
    await koti.aja(20)
    assert koti.rivi()["nostettu"]
    await koti.sulje()
    await koti.aja(60)
    assert koti.taso() == 40


@pytest.mark.parametrize("palautus", [40, 60])
async def test_halytys_kesken_noston(koti, palautus):
    """Hälytys muistaa tavallisen voimakkuuden. 60 = toinen soitin palautti sen, minkä se näki."""
    await paalle(koti)
    await koti.suihku()
    await koti.aja(40)
    assert oma_taso(koti.hass, koti.kph, .6) == .4 and oma_taso(koti.hass, koti.olo, .35) == .35
    koti.halytys = True
    await koti.hass.services.async_call("media_player", "volume_set", {"entity_id": koti.kph, "volume_level": 1}, blocking=True)
    n = len(koti.kutsut)
    await koti.aja(120)
    assert len(koti.kutsut) == n and koti.taso() == 100
    koti.tila(koti.kph, volume_level=palautus / 100)
    koti.halytys = False
    await koti.aja(120)
    assert koti.taso() == 40


async def test_mittaus_saa_tavallisen_tason(koti):
    await paalle(koti)
    await koti.suihku()
    await koti.aja(40)
    assert koti.o.taso_ennen(koti.kph, .6) == .4
    await koti.o.luovuta({koti.kph})
    n = len(koti.kutsut)
    await koti.aja(120)
    assert len(koti.kutsut) == n and koti.o.taso_ennen(koti.kph, .6) == .6 and (await koti.o._varasto.async_load())["kesken"] == {}


async def test_heratys_voimistuu_rauhassa(koti):
    await paalle(koti)
    h = koti.hass.data[musiikkiajastus_ha.AVAIN] = N(saataa=lambda e: e == koti.kph)
    await koti.suihku()
    await koti.aja(40)
    assert koti.kutsut == [] and koti.rivi()["syy"] == "varattu"
    h.saataa = lambda e: False
    await koti.aja(40)
    assert koti.taso() == 60


async def test_kokeilu(koti):
    v = await koti.tee("kokeile")
    assert next(x for x in v["kaiuttimet"] if x["id"] == koti.kph)["koe"] is True
    assert await koti.tee("kokeile") == "kesken"
    await koti.aja(18)
    assert koti.taso() == 60
    await koti.aja(50)
    assert koti.taso() == 40 and koti.rivi()["asetukset"]["paalla"] is False and koti.o._ajastin is None
    koti.tila(koti.kph, "paused")
    assert await koti.tee("kokeile") == "musiikki_ei_soi"
    koti.tila(koti.kph, "playing")
    koti.o.saunamittari = "on"
    koti.tila("climate.kiuas", "on")
    koti.t += H.SAUNA_VALI_S
    assert await koti.tee("kokeile") == "sauna_paalla"
    koti.halytys = True
    assert await koti.tee("kokeile") == "halytys"


async def test_palauta_ja_pois_kytkenta(koti):
    await paalle(koti)
    await koti.suihku()
    await koti.aja(40)
    assert isinstance(await koti.tee("palauta"), dict)
    await koti.aja(120)
    assert koti.taso() == 40
    await koti.sulje()
    await koti.aja(5)
    await koti.suihku(66)
    await koti.aja(40)
    assert koti.taso() == 60
    await koti.tee("aseta", asetukset={"paalla": False})
    await koti.aja(60)
    assert koti.taso() == 40


async def test_minuuttikierros_vahvistaa(koti, monkeypatch):
    monkeypatch.setattr(H, "suihku_alkoi", lambda n, nyt, *_a: n[-1][1] == 60 and nyt - n[-1][0] >= 120)
    await paalle(koti)
    await koti.suihku()
    await koti.aja(120)
    assert koti.kutsut == [] and koti.o._ajastin is None
    koti.o._minuutti()
    assert koti.o._ajastin is not None
    await koti.aja(40)
    assert koti.taso() == 60


async def test_liike(koti):
    assert await koti.tee("aseta", asetukset={"paalla": True, "anturi": koti.kosteus, "tunnistus": "liike"}) == "ei_liiketunnistinta"
    koti.reg.async_update_entity(koti.liike, area_id=koti.reg.async_get(koti.kph).area_id)
    koti.tila(koti.liike, "on", device_class="motion")
    await paalle(koti, tunnistus="liike")
    await koti.aja(40)
    assert koti.kutsut == []                                            # liike yksin ei nosta ääntä
    await koti.suihku(51)                                              # kosteudella yksin vasta 53
    await koti.aja(40)
    assert koti.taso() == 60


async def test_ilman_liiketta_pieni_nousu_ei_riita(koti):
    await paalle(koti)
    await koti.suihku(51)
    await koti.aja(40)
    assert koti.kutsut == []
    await koti.suihku(54)
    await koti.aja(40)
    assert koti.taso() == 60


async def test_anturin_hyppy_odottaa_vahvistusta(koti):
    """Yhteinen tunnistus: yhden lukeman yli 25 %-yksikön hyppy voi olla virhe. Toista lukemaa ei tarvita, jos arvo pysyy."""
    await paalle(koti)
    await koti.suihku(75)
    await koti.aja(40)
    assert koti.kutsut == []
    koti.t += 120
    koti.o._minuutti()
    await koti.aja(40)
    assert koti.taso() == 60


async def test_hylatyt(koti):
    assert await koti.tee("aseta", eid=koti.ryhma, asetukset={}) == "kaiutinta_ei_loydy"
    assert await koti.tee("aseta", asetukset={"paalla": True, "anturi": koti.lampo}) == "anturia_ei_loydy"
    assert await koti.tee("aseta", asetukset={"paalla": True}) == "anturi_puuttuu"
    assert await koti.tee("muu") == "ei_kelpaa"
    koti.jaettu = lambda e, *_: e != koti.kosteus
    assert await koti.tee("aseta", asetukset={"paalla": True, "anturi": koti.kosteus}) == "anturia_ei_loydy"
    koti.jaettu = lambda e, *_: e != koti.kph
    assert await koti.tee("palauta") == "kaiutinta_ei_loydy"
    assert koti.o.kaiuttimet == {}


# ── Palvelimen kytkin (koordinaattori 29.12.2026: lipun sulkeminen sammuttaa toiminnon myös kotona) ──

async def test_lippu_pois_kesken_noston(koti):
    await paalle(koti)
    await koti.suihku()
    await koti.aja(5)
    assert 40 < koti.taso() < 60                                       # nosto on kesken
    koti.lupa(False)
    await koti.aja(40)
    assert koti.taso() == 40 and not koti.o.ohjaimet[koti.kph].nostettu
    n = len(koti.kutsut)
    await koti.suihku(45)
    await koti.suihku(80)
    koti.t += 120
    koti.o._minuutti()
    await koti.aja(40)
    assert len(koti.kutsut) == n and koti.o._anturit is None           # uusi suihku ei nosta ääntä
    assert koti.o.kaiuttimet[koti.kph]["paalla"] is True               # asukkaan valinta säilyy


async def test_lippu_pois_ylhaalla_ja_kokeilussa(koti):
    await paalle(koti)
    await koti.suihku()
    await koti.aja(40)
    assert koti.taso() == 60
    koti.lupa(False)
    assert koti.o.ohjaimet[koti.kph].suunta == -1                      # heti, ei vasta suihkun jälkeen
    await koti.aja(40)
    assert koti.taso() == 40
    koti.lupa(True)
    await koti.suihku(45)
    await koti.tee("kokeile", asetukset={})
    await koti.aja(4)
    assert koti.taso() > 40
    koti.lupa(False)
    await koti.aja(40)
    assert koti.taso() == 40


async def test_lippu_pois_estaa_asetuksen_ja_kokeilun(koti):
    koti.lupa(False)
    assert await koti.tee("aseta", asetukset={"paalla": True, "anturi": koti.kosteus}) == "suihkuaani_ei_kaytossa"
    assert await koti.tee("kokeile", asetukset={}) == "suihkuaani_ei_kaytossa"
    assert koti.kutsut == [] and koti.kph not in koti.o.kaiuttimet


async def test_lippu_sailyy_kaynnistyksessa_ja_avautuu_uudelleen(koti, hass):
    await paalle(koti)
    koti.o.lopeta()
    await koti.uusi()
    assert koti.o.lupa is True                                         # nettikatko käynnistyksessä ei sammuta
    koti.lupa(False)
    await hass.async_block_till_done(wait_background_tasks=True)
    koti.o.lopeta()
    await koti.uusi()
    assert koti.o.lupa is False
    await koti.suihku()
    await koti.aja(40)
    assert koti.kutsut == []
    await koti.suihku(45)
    koti.lupa(True)
    koti.vanhenna()
    await koti.suihku(60)
    await koti.aja(40)
    assert koti.taso() == 60


async def test_lippu_tulee_jokaisesta_vastauksesta(koti, hass, monkeypatch):
    """🔴 Puuttuva kenttä = pois, sama reitti kuin radiolla."""
    import custom_components.klevra as K
    silta = next(c for c in vars(K).values() if isinstance(c, type) and "_kasittele" in vars(c))

    async def tyhja(*_a):
        return None
    monkeypatch.setattr(K, "kierra_tunnus", tyhja)
    s = N(hass=hass, _laturivahti=tyhja, _nettinopeus=tyhja, _mittarit_pois=lambda _d: None, _jako=N(jaa=tyhja))
    for data, odotus in (({"suihkuaani": True}, True), ({}, False), ({"suihkuaani": True}, True), ({"suihkuaani": "true"}, False)):
        await silta._kasittele(s, data)
        assert koti.o.lupa is odotus


@pytest.mark.parametrize("minuutti", [False, True])
async def test_anturin_katko_ei_ole_suihku(koti, minuutti):
    """Tunnin poissa ollut anturi palaa kosteampana: nousu mitataan alusta. Oikea suihku sen jälkeen tunnistuu."""
    await paalle(koti)
    koti.tila(koti.kosteus, "unavailable")
    koti.t += 3600
    koti.o._minuutti()
    if minuutti:
        koti.o.suihkut and koti.hass.states.async_set(koti.kosteus, "56", {"device_class": "humidity"}, True)
        koti.o._minuutti()
    await koti.suihku(56)
    koti.t += 120
    koti.o._minuutti()
    await koti.aja(40)
    assert koti.kutsut == []
    await koti.suihku(70)
    await koti.aja(40)
    assert koti.taso() == 60


async def test_harva_anturi_ei_ole_katko(koti):
    """Anturi, joka ilmoittaa vain muutoksesta, on koko ajan luettavissa."""
    await paalle(koti)
    for _ in range(40):
        koti.t += 60
        koti.o._minuutti()
    await koti.suihku(60)
    await koti.aja(40)
    assert koti.taso() == 60


# ── Saunan muisti (katselmus 29.12.2026: kiukaan «pois» ei kerro kylmästä saunasta) ──

TEHO = {"device_class": "power", "unit_of_measurement": "W", "friendly_name": "Kiuas teho"}


async def kokeile_suihku(k):
    n = len(k.kutsut)
    await k.suihku(k.kosteus_nyt)
    await k.aja(60)
    nousi = len(k.kutsut) > n
    await k.suihku(45)
    await k.aja(60)
    return nousi


@pytest.mark.parametrize("lahde", ["teho", "kytkin", "kytkin_mittari_poissa"])
async def test_kiuas_juuri_pois_estaa(koti, lahde):
    """Termostaatin tauko (6000 → 0 W) tai sammutettu kiuas: sauna on kuuma vielä tunteja."""
    koti.kosteus_nyt = 60
    await paalle(koti)
    koti.o.saunamittari = "on"

    def aseta(paalla):
        if lahde == "teho":
            koti.tila("sensor.k", "6000" if paalla else "0", **TEHO)
        else:
            koti.tila("climate.kiuas", "on" if paalla else "off")
        if lahde == "kytkin_mittari_poissa":
            koti.tila("sensor.sauna", "80" if paalla else "unavailable", device_class="temperature")
    aseta(True)
    koti.o.saunamittari = "on"
    koti.vanhenna()
    aseta(False)
    koti.vanhenna(60)
    assert not await kokeile_suihku(koti)
    koti.vanhenna(2 * 3600)
    assert not await kokeile_suihku(koti)
    koti.vanhenna(3600)
    assert await kokeile_suihku(koti) is (lahde != "kytkin_mittari_poissa")       # mittaria ei saada luettua: estää aina
    assert koti.taso() == 40


@pytest.mark.parametrize("lahde", ["saunatila", "valo", "termostaatti", "teho"])
async def test_saunan_tilaa_ei_saada_luettua(koti, lahde):
    await paalle(koti)
    koti.o.saunamittari = "on"
    if lahde == "saunatila":
        koti.tila("input_boolean.saunatila", "off")
    elif lahde == "valo":
        koti.tila("switch.harvia_light", "off")
        koti.tila("climate.harvia_sauna", "unavailable")
    elif lahde == "termostaatti":
        koti.tila("climate.kiuas", "off")
        koti.tila("climate.sauna", "unavailable")
    else:
        koti.tila("sensor.k", "unavailable", **TEHO)
    koti.vanhenna(4 * 3600)
    await koti.suihku()
    await koti.aja(40)
    assert koti.kutsut == [] and koti.rivi()["este"] == ("sauna_ei_mittaria" if lahde == "saunatila" else "sauna_ei_tietoa")


async def test_kiukaan_valo_ja_lattialammitys_eivat_ole_kiuas(koti):
    await paalle(koti)
    koti.o.saunamittari = "on"
    koti.tila("climate.kiuas", "off")
    koti.tila("switch.harvia_light", "on")
    koti.tila("climate.sauna_lattia", "heat", friendly_name="Saunan lattialämmitys", current_temperature=27)
    koti.tila("sensor.sauna_lattia", "38", device_class="temperature", friendly_name="Saunan lattia")
    koti.vanhenna()
    koti.kauan()
    await koti.suihku()
    await koti.aja(40)
    assert koti.taso() == 60


@pytest.mark.parametrize("c,este", [(24, None), (60, "sauna_paalla")])
async def test_termostaatin_lampo(koti, c, este):
    koti.o.saunamittari = "on"
    koti.tila("climate.harvia_sauna", "off", current_temperature=c)
    koti.kauan()
    assert koti.o.saunan_tila() == este


async def test_jakamaton_anturi_ei_nay(koti):
    await paalle(koti)
    assert koti.o.kuvaus(lambda e: e != koti.kosteus)["kaiuttimet"][0]["asetukset"]["anturi"] is None
    assert koti.o.kuvaus(lambda e: True)["kaiuttimet"][0]["asetukset"]["anturi"] == koti.kosteus
    assert koti.o.kaiuttimet[koti.kph]["anturi"] == koti.kosteus


# ── Eston sääntö (koordinaattorin linjaus 29.12.2026): 3 h aina, 20 min vain asukkaan valitsemalla kuumenneella mittarilla ──

LAMPO = {"device_class": "temperature"}


async def lammita(k, *mittarit, c="80", minuutit=60, jalkeen="25"):
    """Kiuas päällä ja pois. Annetut mittarit kuumenevat ja jäähtyvät."""
    k.tila("climate.kiuas", "on")
    for m in mittarit:
        k.tila(m, c)
    k.vanhenna(minuutit * 60)
    k.tila("climate.kiuas", "off")
    for m in mittarit:
        k.tila(m, jalkeen)


@pytest.mark.parametrize("valinta,kuumeni,vapaa_min", [(None, False, 180), (None, True, 180), ("valittu", False, 180), ("valittu", True, 21), ("option", True, 21), ("puhallin", True, 21), ("oppi", True, 21)])
async def test_eston_kesto(koti, valinta, kuumeni, vapaa_min):
    """«Saunan pukuhuone» 23 °C ei lyhennä estoa, eikä nimestä arvattu kuuma mittarikaan."""
    koti.o.saunamittari = "on"
    m = "sensor.saunan_pukuhuone"
    koti.tila(m, "23", **LAMPO)
    koti.tila("climate.kiuas", "off")
    if valinta == "valittu":
        assert (await koti.tee("sauna", omistaja=True, sauna=m))["sauna"]["valinta"] == m
    elif valinta == "option":
        MockConfigEntry(domain="klevra", options={"kiukaat": {m: {}}}).add_to_hass(koti.hass)
    elif valinta == "puhallin":
        koti.hass.data["klevra_puhaltimet"] = N(oppivat={}, data={"x": {"sauna_lampo": m}})
    elif valinta == "oppi":
        koti.hass.data["klevra_saunaoppi"] = N(asetukset={"paalla": True, "anturi": m}, sauna=N(tila="lepo"))
    await lammita(koti, *([m] if kuumeni else []))
    koti.vanhenna(19 * 60)
    assert koti.o.saunan_tila() == "sauna_paalla"
    koti.vanhenna((vapaa_min - 21) * 60)
    assert koti.o.saunan_tila() == ("sauna_paalla" if vapaa_min > 21 else None) or vapaa_min == 21
    koti.vanhenna(3 * 60)
    assert koti.o.saunan_tila() is None
    koti.hass.data.pop("klevra_puhaltimet", None), koti.hass.data.pop("klevra_saunaoppi", None)


async def test_uusi_lammitys_vaatii_mittarin_kuumenemisen(koti):
    koti.o.saunamittari = "on"
    m = "sensor.sauna"
    koti.tila(m, "23", **LAMPO)
    await koti.tee("sauna", omistaja=True, sauna=m)
    await lammita(koti, m)
    koti.vanhenna(3600)
    assert koti.o.saunan_tila() is None
    await lammita(koti, minuutit=10)
    koti.vanhenna(3600)
    assert koti.o.saunan_tila() == "sauna_paalla"


@pytest.mark.parametrize("ika,odotus", [(0, None), (20 * 60, "sauna_paalla"), (4 * 3600, "sauna_mittari_harva")])
async def test_vanha_viilea_lukema_ei_lyhenna(koti, ika, odotus):
    m = "sensor.sauna"
    koti.tila(m, "23", **LAMPO)
    await koti.tee("sauna", omistaja=True, sauna=m)
    await lammita(koti, m)
    koti.hass.states.async_set(m, "24", LAMPO, timestamp=dt.utcnow().timestamp() - ika)
    koti.vanhenna(3600)
    assert koti.o.saunan_tila() == odotus


@pytest.mark.parametrize("kohde", ["mittari", "kiuas"])
async def test_mittarin_katko_alkaa_alusta(koti, kohde):
    """Löylyhuoneen mittari tai kiuas oli hetken poissa: sauna on voinut lämmetä sillä välin."""
    koti.o.saunamittari = "on"
    eid = "sensor.sauna" if kohde == "mittari" else "climate.kiuas"
    koti.tila(eid, "23" if kohde == "mittari" else "off", **(LAMPO if kohde == "mittari" else {}))
    if kohde == "mittari":
        await koti.tee("sauna", omistaja=True, sauna=eid)
    koti.kauan()
    assert koti.o.saunan_tila() is None
    vanha = koti.hass.states.get(eid).state
    koti.tila(eid, "unavailable")
    koti.vanhenna(60)
    assert koti.o.saunan_tila() == "sauna_ei_tietoa"
    koti.tila(eid, vanha)
    koti.vanhenna(3 * 3600 - 120)
    assert koti.o.saunan_tila() == "sauna_seurataan"
    koti.vanhenna(120)
    assert koti.o.saunan_tila() is None


async def test_kaynnistys_alkaa_alusta(koti, hass):
    koti.o.saunamittari = "on"
    koti.tila("climate.kiuas", "off")
    koti.kauan()
    assert koti.o.saunan_tila() is None
    await koti.tee("sauna", omistaja=True, sauna="on")
    koti.o.lopeta()
    await koti.uusi(tuore=True)
    assert koti.o.saunan_tila() == "sauna_seurataan"
    koti.vanhenna(3 * 3600 - 60)
    assert koti.o.saunan_tila() == "sauna_seurataan"
    koti.vanhenna(60)
    assert koti.o.saunan_tila() is None


async def test_arvattu_mittari_ei_salli(koti):
    """Kodista löytyy vain nimestä arvattu mittari tai «Sauna»-termostaatti: asukas valitsee mittarin."""
    koti.o.saunamittari = "on"
    koti.tila("sensor.sauna", "21", **LAMPO)
    koti.tila("climate.sauna", "off", current_temperature=21)
    koti.kauan()
    assert koti.o.saunan_tila() == "sauna_ei_mittaria"
    await koti.tee("sauna", omistaja=True, sauna="sensor.sauna")
    koti.kauan()
    assert koti.o.saunan_tila() is None


async def test_kuollut_vanha_mittari_vaihdetaan(koti):
    koti.o.saunamittari = "on"
    await paalle(koti)
    koti.tila("sensor.vanha_sauna", "unavailable", friendly_name="Vanha sauna", **LAMPO)
    koti.tila("sensor.uusi", "21", friendly_name="Löylyhuone", **LAMPO)
    koti.tila("climate.kiuas", "off")
    koti.kauan()
    k = koti.o.kuvaus()
    assert next(x for x in k["kaiuttimet"] if x["id"] == koti.kph)["este"] == "sauna_ei_tietoa" and k["sauna"]["laite"] == "Vanha sauna" and k["sauna"]["valinta"] == "on"
    assert [m["id"] for m in k["sauna"]["mittarit"]] == ["sensor.uusi", "sensor.vanha_sauna", koti.lampo] and k["sauna"]["mittarit"][0]["lampo"] == 21
    assert koti.o.kuvaus(lambda e: e != "sensor.vanha_sauna")["sauna"]["laite"] is None          # jakamaton laite ei näy
    await koti.tee("sauna", omistaja=True, sauna="sensor.uusi")
    koti.kauan()
    assert koti.o.saunan_tila() is None
    koti.tila("sensor.vanha_sauna", "70")                              # arvattu saa yhä estää
    assert koti.o.saunan_tila() == "sauna_paalla"


async def test_ei_saunaa(koti, hass):
    """Asukas merkitsee, ettei saunaa ole. Hänen itse ottamansa saunatoiminto estää silti."""
    koti.o.saunamittari = "on"
    await paalle(koti)
    koti.t += 1
    koti.tila("switch.harvia_muu", "on")
    koti.tila("sensor.sauna", "unavailable", **LAMPO)
    koti.tila("input_boolean.saunatila", "on")
    assert koti.o.saunan_tila() == "sauna_paalla"
    await koti.tee("sauna", omistaja=True, sauna="ei_saunaa")
    assert koti.o.saunan_tila() is None
    await koti.suihku()
    await koti.aja(40)
    assert koti.taso() == 60
    koti.tila("sensor.k", "lampenee", kiuas_tila_anturi=True)
    assert koti.o.saunan_tila() == "sauna_paalla"
    koti.tila("sensor.k", "pois")
    koti.vanhenna(3 * 3600 - 60)
    assert koti.o.saunan_tila() == "sauna_paalla"                       # 🔴 sauna jäähtyy, vaikka lähde katosi
    koti.vanhenna(60)
    assert koti.o.saunan_tila() is None
    koti.o.lopeta()
    await koti.uusi()
    assert koti.o.saunamittari == "ei_saunaa"
    await koti.tee("sauna", omistaja=True, sauna="on")
    assert koti.o.saunamittari == "on" and koti.o.saunan_tila() == "sauna_paalla"


async def test_saunan_valinta_hylatyt(koti, monkeypatch):
    assert await koti.tee("sauna", omistaja=True, sauna=koti.kosteus) == await koti.tee("sauna", omistaja=True, sauna="x") == await koti.tee("sauna", omistaja=True, sauna=["x"]) == "mittaria_ei_loydy"
    assert await koti.tee("sauna", omistaja=True, sauna=None) == "mittaria_ei_loydy"
    for o in ({}, {"omistaja": False}, {"omistaja": "true"}):
        assert await koti.tee("sauna", sauna="ei_saunaa", **o) == "vain_omistaja"       # 🔴 jaetun kodin asukas ei poista saunan estoa
    koti.jaettu = lambda e, *_: e != koti.lampo
    assert await koti.tee("sauna", omistaja=True, sauna=koti.lampo) == "mittaria_ei_loydy"
    koti.jaettu = None
    assert (await koti.tee("sauna", omistaja=True, sauna=koti.lampo))["sauna"]["valinta"] == koti.lampo
    assert koti.o.kuvaus(lambda e: e != koti.lampo)["sauna"]["valinta"] == "on"

    async def taynna(*_a):
        raise tallennus.TallennusVirhe
    monkeypatch.setattr(tallennus, "varma", taynna)
    assert await koti.tee("sauna", omistaja=True, sauna="on") == "ei_tallentunut" and koti.o.saunamittari == koti.lampo
    koti.lupa(False)
    assert await koti.tee("sauna", omistaja=True, sauna="on") == "suihkuaani_ei_kaytossa"


@pytest.mark.parametrize("sauna", [False, "arvattu", "valittu"])
async def test_lammin_suihku_lammittaa_huonetta(koti, sauna):
    """22 → 25 °C suihkun aikana. Saunakodissa se voi olla sauna, ellei valittu löylyhuoneen mittari näytä viileää."""
    if sauna:
        koti.o.saunamittari = "on"
        koti.tila("climate.kiuas", "off")
        koti.tila("sensor.sauna", "21", **LAMPO)
    if sauna == "valittu":
        await koti.tee("sauna", omistaja=True, sauna="sensor.sauna")
    await paalle(koti)
    koti.kauan()
    await koti.suihku()
    await koti.aja(40)
    assert koti.taso() == 60
    koti.tila(koti.lampo, "25")
    koti.o._lampokierros()
    koti.t += H.SAUNA_VALI_S
    await koti.aja(60)
    assert (koti.taso() == 40) is (sauna == "arvattu")


async def test_huoneen_lammon_katko_saunakodissa(koti, monkeypatch):
    monkeypatch.setattr(H, "KIERROS_S", 60)
    await paalle(koti)
    koti.saunakoti()
    a = koti.o.kaiuttimet[koti.kph]
    assert koti.o._lue_sauna(a) is None
    koti.o._lammot = {koti.lampo: [[koti.t - 1500, 22.], [koti.t, 24.]]}
    assert koti.o._lue_sauna(a) == "sauna_seurataan"


@pytest.mark.parametrize("nimi", ["harvia_steamer", "harvia_aroma", "kiuas_valo"])
async def test_kiukaan_muu_kytkin_ei_esta(koti, nimi):
    koti.saunakoti()
    koti.tila(f"switch.{nimi}", "on")
    koti.kauan()
    assert koti.o.saunan_tila() is None


async def test_sauna_kysytaan_ennen_kayttoonottoa(koti):
    """🔴 Ilman omistajan vastausta toiminto ei mene päälle, ja vanha päällä oleva asetus ei nosta ääntä."""
    koti.o.saunamittari = None
    assert koti.o.kuvaus()["sauna"]["valinta"] is None
    assert await koti.tee("aseta", asetukset={"paalla": True, "anturi": koti.kosteus}) == "sauna_kysymatta" and koti.kph not in koti.o.kaiuttimet
    assert await koti.tee("kokeile") == "sauna_kysymatta"
    assert isinstance(await koti.tee("aseta", asetukset={"anturi": koti.kosteus}), dict)      # muut asetukset saa valita
    await koti.tee("sauna", omistaja=True, sauna="ei_saunaa")
    await paalle(koti)
    koti.o.saunamittari = None
    await koti.suihku()
    await koti.aja(40)
    assert koti.kutsut == [] and koti.rivi()["este"] == "sauna_kysymatta"
    koti.tila("climate.kiuas", "on")
    assert koti.o.saunan_tila() == "sauna_paalla"


async def test_vastaus_on_ilman_kiuasta_vaatii_mittarin(koti):
    """Mikään laite, nimi tai huone ei kerro saunasta."""
    await koti.tee("sauna", omistaja=True, sauna="on")
    await paalle(koti)
    koti.vanhenna(4 * 3600)
    await koti.suihku()
    await koti.aja(40)
    assert koti.kutsut == [] and koti.rivi()["este"] == "sauna_ei_mittaria"
    koti.tila("sensor.anturi_7", "22", **LAMPO)
    await koti.tee("sauna", omistaja=True, sauna="sensor.anturi_7")
    koti.vanhenna(3 * 3600 + 60)
    assert koti.o.saunan_tila() is None


@pytest.mark.parametrize("vastaus", ["on", "ei_saunaa"])
@pytest.mark.parametrize("alku", ["sauna", "kuivaus"])
async def test_lopeta_sauna_ei_poista_estoa(koti, vastaus, alku):
    """🔴 Vain oppiva puhallin tietää saunasta. «Lopeta sauna» tai kuivauksen loppu ei jäähdytä saunaa."""
    puhallin = N(tila=alku)
    koti.hass.data["klevra_puhaltimet"] = N(oppivat={"x": puhallin}, data={})
    koti.o.saunamittari = vastaus
    koti.vanhenna()
    assert koti.o.saunan_tila() == "sauna_paalla"
    puhallin.tila = "odottaa"
    for s in (60, 3 * 3600 - 120):
        koti.vanhenna(s)
        assert koti.o.saunan_tila() == "sauna_paalla"
    koti.vanhenna(120)
    assert koti.o.saunan_tila() == ("sauna_ei_mittaria" if vastaus == "on" else None)
    koti.hass.data.pop("klevra_puhaltimet", None)


async def test_harvoin_ilmoittava_mittari_ei_esta_ikuisesti(koti):
    m = "sensor.sauna"
    koti.tila(m, "21", **LAMPO)
    await koti.tee("sauna", omistaja=True, sauna=m)
    koti.vanhenna(3 * 3600 + 60)
    assert koti.o.saunan_tila() is None
    koti.hass.states.async_set(m, "22", LAMPO, timestamp=dt.utcnow().timestamp() - 61 * 60)
    koti.vanhenna(60)
    await paalle(koti)
    assert koti.o.saunan_tila() == "sauna_mittari_harva" and koti.o.kuvaus()["sauna"]["laite"] == m
    koti.tila(m, "21")
    assert koti.o.saunan_tila() is None                                # uusi lukema vapauttaa heti


async def test_kiukaan_kytkin_vain_estaa(koti):
    """Harvian etäkäytön salliva kytkin «off» ei kerro kylmästä saunasta."""
    koti.o.saunamittari = "on"
    koti.tila("switch.harvia_remote", "off")
    koti.vanhenna(4 * 3600)
    assert koti.o.saunan_tila() == "sauna_ei_mittaria"
    koti.tila("switch.harvia_remote", "on")
    assert koti.o.saunan_tila() == "sauna_paalla"


@pytest.mark.parametrize("kiuas", [None, "off", "unavailable"])
@pytest.mark.parametrize("ika,harva", [(50 * 60, False), (70 * 60, True)])
async def test_mykistynyt_mittari(koti, kiuas, ika, harva):
    """🔴 Mittari jäi 21 asteeseen juuri ennen saunaa. Lukema kelpaa vain tunnin, myös kun kiuas on pois."""
    m = "sensor.sauna"
    koti.tila(m, "21", **LAMPO)
    if kiuas:
        koti.tila("climate.kiuas", kiuas)
    await koti.tee("sauna", omistaja=True, sauna=m)
    koti.kauan()
    koti.hass.states.async_set(m, "21.5", LAMPO, timestamp=dt.utcnow().timestamp() - ika)
    assert koti.o.saunan_tila() == ("sauna_mittari_harva" if harva else None)


# ── Sabotaasien jättämät aukot (29.12.2026) ──

async def test_arvatun_mittarin_kuumuus_ei_lyhenna_valitun_estoa(koti):
    """🔴 Valittu mittari pysyi viileänä koko lämmityksen: se ei ole löylyhuoneessa, vaikka nimestä arvattu kuumeni."""
    koti.tila("sensor.anturi_7", "23", **LAMPO)
    koti.tila("sensor.sauna", "23", **LAMPO)
    await koti.tee("sauna", omistaja=True, sauna="sensor.anturi_7")
    await lammita(koti, "sensor.sauna")
    koti.vanhenna(3600)
    assert koti.o.saunan_tila() == "sauna_paalla"
    koti.vanhenna(2 * 3600)
    assert koti.o.saunan_tila() is None


async def test_uusi_valinta_syrjayttaa_vanhan_valinnan(koti):
    """Saunatoiminnon rikkoutunut mittari ei estä, kun omistaja on valinnut tähän toisen."""
    koti.tila("sensor.vanha", "unavailable", **LAMPO)
    koti.tila("sensor.uusi", "21", **LAMPO)
    MockConfigEntry(domain="klevra", options={"kiukaat": {"sensor.vanha": {}}}).add_to_hass(koti.hass)
    koti.o.saunamittari = "on"
    koti.kauan()
    assert koti.o.saunan_tila() == "sauna_ei_tietoa"
    await koti.tee("sauna", omistaja=True, sauna="sensor.uusi")
    koti.kauan()
    assert koti.o.saunan_tila() is None


async def test_arvattu_vanha_kuuma_lukema_estaa(koti):
    """🔴 Tunnin raja koskee vain valitun mittarin viileää lukemaa: arvatun mittarin vanha 70 °C estää yhä."""
    koti.tila("sensor.anturi_7", "21", **LAMPO)
    koti.tila("sensor.sauna", "21", **LAMPO)
    await koti.tee("sauna", omistaja=True, sauna="sensor.anturi_7")
    koti.kauan()
    assert koti.o.saunan_tila() is None
    koti.hass.states.async_set("sensor.sauna", "70", LAMPO, timestamp=dt.utcnow().timestamp() - 70 * 60)
    assert koti.o.saunan_tila() == "sauna_paalla"


@pytest.mark.parametrize("ika,este", [(0, None), (30 * 60, "huone_lampenee")])
async def test_vain_tuore_viilea_lukema_selittaa_huoneen_lampenemisen(koti, ika, este):
    """🔴 Puoli tuntia vanha viileä lukema ei todista, että kylpyhuonetta lämmittää suihku eikä sauna."""
    koti.tila("sensor.sauna", "21", **LAMPO)
    await koti.tee("sauna", omistaja=True, sauna="sensor.sauna")
    await paalle(koti)
    koti.kauan()
    koti.hass.states.async_set("sensor.sauna", "21.5", LAMPO, timestamp=dt.utcnow().timestamp() - ika)
    koti.o._lampokierros()
    koti.t += 1
    koti.tila(koti.lampo, "26")
    koti.o._lampokierros()
    assert koti.o._lue_sauna(koti.o.kaiuttimet[koti.kph]) == este
