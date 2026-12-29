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
    monkeypatch.setattr(H, "time", N(time=lambda: 1.7e9 + k.t, monotonic=None))
    monkeypatch.setattr(yhdessa, "hae", lambda _h: N(halytys=lambda: k.halytys))
    monkeypatch.setattr(soittovuoro, "hae", lambda _h: N(_kuuluttaa=lambda: k.kuulutus))

    async def uusi(tuore=False):
        k.o = H.SuihkuaaniHa(hass, kello=lambda: k.t)
        hass.data[H.AVAIN] = k.o
        await k.o.lataa()
        await hass.async_block_till_done()
        k.o._alku = k.t - H.ALKU_S
        if not tuore:                                                  # Home Assistant on ollut käynnissä pitkään
            k.o._seuranta_t, k.o._seurattu_t = k.t - H.SAUNA_JAAHTYY_S, k.t
        return k.o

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
            koti.tila("switch.kiuas", "on")
        elif lahde == "huone":
            koti.t += 1
            koti.tila(koti.lampo, "26")
            koti.o._lampokierros()
            syy = "huone_lampenee"
        elif lahde == "mittari_poissa":
            koti.tila("sensor.sauna", "unavailable", device_class="temperature")
            syy = "sauna_ei_tietoa"
        else:
            koti.alueet.async_create("Sauna")
            syy = "sauna_ei_tietoa"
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
    koti.tila("sensor.sauna", "21", device_class="temperature")
    koti.tila("switch.kiuas", "off")
    koti.tila("light.saunan_valo", "on")
    koti.tila("automation.a", "on", id="klevra_psaunatila1", last_triggered=dt.utcnow() - timedelta(hours=5))
    koti.tila("automation.b", "on", id="klevra_psaunatila1_pois", last_triggered=dt.utcnow() - timedelta(hours=3))
    koti.vanhenna()
    await koti.suihku()
    await koti.aja(40)
    assert koti.taso() == 60


async def test_kaynnistyksen_jalkeen_saunan_nousua_ei_tiedeta(koti):
    await paalle(koti)
    koti.tila("sensor.sauna", "25", device_class="temperature")
    koti.o._alku = koti.t
    await koti.suihku()
    await koti.aja(40)
    assert koti.kutsut == [] and koti.rivi()["este"] == "sauna_ei_tietoa"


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
    koti.tila("switch.kiuas", "on")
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

    def aseta(paalla):
        if lahde == "teho":
            koti.tila("sensor.k", "6000" if paalla else "0", **TEHO)
        else:
            koti.tila("switch.kiuas", "on" if paalla else "off")
        if lahde == "kytkin_mittari_poissa":
            koti.tila("sensor.sauna", "80" if paalla else "unavailable", device_class="temperature")
    aseta(True)
    koti.vanhenna()
    aseta(False)
    koti.vanhenna(60)
    assert not await kokeile_suihku(koti)
    koti.vanhenna(2 * 3600)
    assert not await kokeile_suihku(koti)
    koti.vanhenna(3600)
    assert await kokeile_suihku(koti) is (lahde != "kytkin_mittari_poissa")       # mittaria ei saada luettua: estää aina
    assert koti.taso() == 40


async def test_viilea_loylyhuone_vapauttaa_tauon_jalkeen(koti):
    koti.kosteus_nyt = 60
    await paalle(koti)
    koti.tila("sensor.sauna", "22", device_class="temperature")
    koti.tila("switch.kiuas", "on")
    koti.vanhenna()
    koti.tila("switch.kiuas", "off")
    koti.vanhenna(300)
    assert not await kokeile_suihku(koti)
    koti.vanhenna(1200)
    assert await kokeile_suihku(koti)


@pytest.mark.parametrize("lahde", ["saunatila", "valo", "termostaatti", "teho"])
async def test_saunan_tilaa_ei_saada_luettua(koti, lahde):
    await paalle(koti)
    if lahde == "saunatila":
        koti.tila("input_boolean.saunatila", "off")
    elif lahde == "valo":
        koti.tila("switch.harvia_light", "off")
        koti.tila("climate.harvia_sauna", "unavailable")
    elif lahde == "termostaatti":
        koti.tila("switch.kiuas", "off")
        koti.tila("climate.sauna", "unavailable")
    else:
        koti.tila("sensor.k", "unavailable", **TEHO)
    koti.vanhenna(4 * 3600)
    await koti.suihku()
    await koti.aja(40)
    assert koti.kutsut == [] and koti.rivi()["este"] == "sauna_ei_tietoa"


async def test_kiukaan_valo_ja_lattialammitys_eivat_ole_kiuas(koti):
    await paalle(koti)
    koti.tila("switch.kiuas", "off")
    koti.tila("switch.harvia_light", "on")
    koti.tila("climate.sauna_lattia", "heat", friendly_name="Saunan lattialämmitys", current_temperature=27)
    koti.tila("sensor.sauna_lattia", "38", device_class="temperature", friendly_name="Saunan lattia")
    koti.vanhenna()
    await koti.suihku()
    await koti.aja(40)
    assert koti.taso() == 60


@pytest.mark.parametrize("c,este", [(24, None), (60, "sauna_paalla")])
async def test_termostaatin_lampo(koti, c, este):
    koti.tila("climate.harvia_sauna", "off", current_temperature=c)
    assert koti.o.saunan_tila() == este


async def test_toiminto_paalle_kesken_lampenemisen(koti):
    """Lämpö 24 → 32 °C ennen kuin toiminto otettiin käyttöön: seuranta on jo käynnissä, ja uusi mittari odottaa lukemia."""
    for c in range(24, 33):
        koti.tila("sensor.sauna", str(c), device_class="temperature")
        koti.vanhenna(60)
    await paalle(koti)
    assert koti.rivi()["este"] == "sauna_paalla"
    koti.o._lammot = {}
    koti.o._saunasyy = {}
    koti.o._lampokierros()
    koti.o._kuuma_t = None
    assert koti.o._lue_sauna(koti.o.kaiuttimet[koti.kph]) == "sauna_ei_tietoa"
    koti.tila("sensor.sauna", "20", device_class="temperature")
    koti.o._lammot = {"sensor.sauna": [[koti.t - H.ALKU_S, 20.]]}                    # huoneen oma lämpö vasta alkaa kertyä
    assert koti.o._lue_sauna(koti.o.kaiuttimet[koti.kph]) == "sauna_ei_tietoa"


async def test_saunan_muisti_kestaa_kaynnistyksen(koti, hass):
    koti.kosteus_nyt = 60
    await paalle(koti)
    koti.tila("switch.kiuas", "on")
    koti.vanhenna()
    viimeksi = koti.t
    koti.tila("switch.kiuas", "off")
    koti.vanhenna(60)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert (await koti.o._varasto.async_load())["sauna"]["kuuma"] == round(1.7e9 + viimeksi)      # sammuminen heti levylle
    koti.o.lopeta()
    await koti.uusi(tuore=True)
    assert koti.o.saunan_tila() == "sauna_paalla"
    koti.vanhenna(3 * 3600 + 60)
    assert await kokeile_suihku(koti)


@pytest.mark.parametrize("katko,este", [(600, None), (2 * 3600, "sauna_ei_tietoa")])
async def test_pitka_seurannan_katko(koti, hass, katko, este):
    """Sammuksissa ollut Home Assistant ei tiedä, lämpenikö sauna sillä välin."""
    koti.tila("switch.kiuas", "off")
    koti.vanhenna(2 * H.MUISTI_S + 60)
    await hass.async_block_till_done(wait_background_tasks=True)
    koti.o.lopeta()
    koti.t += katko
    await koti.uusi(tuore=True)
    assert koti.o.saunan_tila() == este


async def test_jakamaton_anturi_ei_nay(koti):
    await paalle(koti)
    assert koti.o.kuvaus(lambda e: e != koti.kosteus)["kaiuttimet"][0]["asetukset"]["anturi"] is None
    assert koti.o.kuvaus(lambda e: True)["kaiuttimet"][0]["asetukset"]["anturi"] == koti.kosteus
    assert koti.o.kaiuttimet[koti.kph]["anturi"] == koti.kosteus


async def test_kaynnistyksessa_saunan_laitteet_puuttuvat_viela(koti):
    """Kiuas näkyy jo, mutta löylyhuoneen mittarin integraatio ei ole vielä latautunut."""
    koti.tila("switch.kiuas", "off")
    koti.o._alku = koti.t - H.ALKU_S + 1
    assert koti.o.saunan_tila() == "sauna_ei_tietoa"
    koti.t += 1
    assert koti.o.saunan_tila() is None


@pytest.mark.parametrize("lahde", ["uusi_mittari", "termostaatti"])
async def test_yksikin_lukematon_lampo_estaa(koti, lahde):
    koti.tila("sensor.sauna", "21", device_class="temperature")
    koti.vanhenna()
    assert koti.o.saunan_tila() is None
    if lahde == "uusi_mittari":
        koti.tila("sensor.loylyhuone", "24", device_class="temperature")             # voi olla jo lämpenemässä
        koti.o._lampokierros()
    else:
        koti.tila("climate.sauna", "unavailable")
    assert koti.o.saunan_tila() == "sauna_ei_tietoa"
