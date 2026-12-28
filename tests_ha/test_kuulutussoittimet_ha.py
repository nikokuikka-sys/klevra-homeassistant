"""🔊 Tavalliset ilmoitukset muihin soittimiin ja 📺 hälytyksen televisio aidolla Home Assistantilla (Niko 28.12.2026).
Music Assistantin ja television tilalla on tynkä: palvelukutsut kirjataan, eikä mitään oikeaa laitetta ohjata."""
import asyncio
import io
import time
import types
import wave

import pytest
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry
from test_kaiuttimet_ha import AVAIN, aja, talo, yhdistetty  # noqa: F401

from custom_components.klevra import kaiuttimet as K, kuulutussoittimet as M, palotelevisio as T, yhdessa
from custom_components.klevra.paloturva import PALOTURVA_AVAIN, PaloturvaHallinta
from custom_components.klevra.paloturvasaannot import PaloVirhe

TV, PANEELI, NEST, TV_OMA = "media_player.boksi_ma", "media_player.paneeli_ma", "media_player.nest_ma", "media_player.boksi_tv"
KOTI, KATSELU = "com.google.android.apps.tv.launcherx", "com.esimerkki.elokuvat"


def wav(s=1.0):
    u = io.BytesIO()
    with wave.open(u, "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(24000), w.writeframes(b"\1\0" * int(24000 * s))
    return u.getvalue()


@pytest.fixture
async def koti(hass, yhdistetty, monkeypatch):  # noqa: F811
    assert await async_setup_component(hass, "http", {})
    yhdistetty.l.versio, yhdistetty.l.valmiit = "0.5.0", {"sauna_lammin", "pesukone_valmis"}
    assert await yhdistetty.k.paivita()
    merkinta = MockConfigEntry(domain="music_assistant")
    merkinta.add_to_hass(hass)
    r, d = er.async_get(hass), dr.async_get(hass)
    for eid, pid in ((TV, "p_tv"), (PANEELI, "p_paneeli"), (NEST, "p_nest")):
        laite = d.async_get_or_create(config_entry_id=merkinta.entry_id, identifiers={("music_assistant", pid)}, name="Ohjauspaneeli" if eid == PANEELI else pid)
        r.async_get_or_create("media_player", "music_assistant", pid, suggested_object_id=eid.split(".")[1], config_entry=merkinta, device_id=laite.id)
        hass.states.async_set(eid, "idle", {"volume_level": 0.3, "friendly_name": pid})
    tvm = MockConfigEntry(domain="androidtv_remote")
    tvm.add_to_hass(hass)
    laite = d.async_get_or_create(config_entry_id=tvm.entry_id, identifiers={("androidtv_remote", "x")}, connections={("mac", "00:00:5e:00:53:01")})
    r.async_get_or_create("media_player", "androidtv_remote", "x", suggested_object_id="boksi_tv", config_entry=tvm, device_id=laite.id)
    hass.states.async_set(TV_OMA, "on", {"app_id": KOTI})

    def cast(pid, malli, mac):
        return {"player_id": pid, "type": "player", "available": True, "device_info": {"model": malli, "identifiers": {"mac_address": mac}},
                "output_protocols": [{"protocol_domain": "chromecast", "output_protocol_id": pid}]}
    soittimet = [cast("p_tv", "Boksi", "00:00:5e:00:53:01"), cast("p_nest", "Nest Mini", "00:00:5e:00:53:02"), {"player_id": "p_paneeli", "type": "player", "output_protocols": []}]

    async def lue(self):
        if soittimet is None:
            raise yhdessa.YhdessaVirhe("ma_ei_vastaa")
        return list(soittimet)
    monkeypatch.setattr(yhdessa.Yhdessa, "_soittimet", lue)
    monkeypatch.setattr(M, "VASTAUS_S", 0.3)
    monkeypatch.setattr(K.Kaiuttimet, "_hiljaista", lambda self: False)
    monkeypatch.setattr(K.Kaiuttimet, "_leike", lambda self, a: _valmis(wav()))
    kutsut, tila = [], types.SimpleNamespace(viive={}, rikki=set())

    async def kuuluta(c):
        for e in [c.data["entity_id"]] if isinstance(c.data["entity_id"], str) else c.data["entity_id"]:
            kutsut.append((e, dict(c.data)))
            await asyncio.sleep(tila.viive.get(e, 0))
            if e in tila.rikki:
                raise RuntimeError("ei vastaa")
    hass.services.async_register("music_assistant", "play_announcement", kuuluta)
    pt = PaloturvaHallinta(hass)
    monkeypatch.setitem(hass.data, PALOTURVA_AVAIN, pt)
    yhdistetty.l.pyynnot.clear()
    yield types.SimpleNamespace(t=yhdistetty, k=yhdistetty.k, l=yhdistetty.l, kutsut=kutsut, tila=tila, pt=pt, soittimet=soittimet)


async def _valmis(x):
    return x


async def valitse(koti, *eidt, **muut):
    ok, r = await aja(koti.t, "kaiuttimet_asetukset", soittimet={e: {"kuulutukset": True} for e in eidt}, tapahtumat=["pesukone_valmis"], **muut)
    assert ok, r


# ── Valinta ja tila ──────────────────────────────────────────────────────

async def test_oletus_pois_ja_rivit(koti):
    assert (await koti.k.tapahtuma("pesukone_valmis")) == "pois"
    await aja(koti.t, "kaiuttimet_asetukset", tapahtumat=["pesukone_valmis"])
    assert await koti.k.tapahtuma("pesukone_valmis") is None and koti.kutsut == [], "soitin on mukana vain omistajan valinnasta"
    rivit = {r["media_player"]: r for r in (await aja(koti.t, "kaiuttimet_tila"))[1]["kaiuttimet_tila"]["kuulutussoittimet"]}
    assert set(rivit) == {TV, PANEELI, NEST}, "television oma rivi ei ole toinen laite"
    assert [rivit[e]["voi_herattaa"] for e in (TV, PANEELI, NEST)] == [True, False, False] and rivit[PANEELI]["paneeli"] is True
    assert all(r["kuulutukset"] is False and r["halytys"] is True and r["heratys"] is False and r["este"] is None and r["tila"] == "paalla" for r in rivit.values())


@pytest.mark.parametrize("arvo", [{"kuulutustaso": 9}, {"kuulutustaso": True}, {"kuulutustaso": "70"}, {"soittimet": {"light.x": {"ero": 1}}}, {"soittimet": {TV: {"ero": 21}}},
                                  {"soittimet": {TV: {"muu": 1}}}, {"katselun_aikana": 1}, {"hereilla_laturissa": "on"}, {}])
async def test_kelvoton_asetus(koti, arvo):
    ennen = dict(koti.k.asetukset)
    assert not (await aja(koti.t, "kaiuttimet_asetukset", **arvo))[0] and koti.k.asetukset == ennen


async def test_asetukset_yhdistyvat_ja_sailyvat(koti, hass):
    await valitse(koti, TV)
    await aja(koti.t, "kaiuttimet_asetukset", soittimet={TV: {"ero": -10}, "k_1": {"ero": 5}})
    assert koti.k.asetukset["soittimet"] == {TV: {"kuulutukset": True, "ero": -10}, "k_1": {"ero": 5}}
    uusi = K.Kaiuttimet(hass)
    await uusi.lataa()
    assert uusi.asetukset == koti.k.asetukset


# ── Soitto ───────────────────────────────────────────────────────────────

async def test_ilmoitus_valittuihin_ja_aani_haettavissa(koti, hass, hass_client_no_auth):
    await valitse(koti, TV, PANEELI)
    asiakas = await hass_client_no_auth()
    assert await koti.k.ilmoita("sauna", "Sauna on lämmin.", ("sauna_lammin",)) is True
    assert sorted(e for e, _ in koti.kutsut) == [TV, PANEELI] and len(koti.l.kuulutukset()) == 1
    d = koti.kutsut[0][1]
    assert d["use_pre_announce"] is True
    polku = "/" + d["url"].split("/", 3)[3]
    v = await asiakas.get(polku)
    assert v.status == 200 and (await v.read())[:4] == b"RIFF" and (await asiakas.get("/api/klevra/kuulutus/arvaus.wav")).status == 404
    tunniste = polku.rsplit("/", 1)[1][:-4]
    hass.data[M.AVAIN][tunniste] = (0, b"x")
    assert (await asiakas.get(polku)).status == 404, "osoite vanhenee"


@pytest.mark.parametrize("tila,app,katselun_aikana,syy", [("off", None, False, "kiinni"), ("off", None, True, "kiinni"), ("on", KATSELU, False, "katselu"), ("on", KATSELU, True, None),
                                                          ("on", KOTI, False, None), ("on", None, False, "ei_tiedeta"), ("unavailable", None, False, "ei_tiedeta")])
async def test_ei_kaynnista_televisiota_eika_katkaise_katselua(koti, hass, tila, app, katselun_aikana, syy):
    await valitse(koti, TV, katselun_aikana=katselun_aikana)
    hass.states.async_set(TV_OMA, tila, {"app_id": app} if app else {})
    assert await koti.k.tapahtuma("pesukone_valmis") is None, "omat kaiuttimet soivat silti"
    assert [e for e, _ in koti.kutsut] == ([] if syy else [TV]) and koti.k.soittimet.tulokset[TV]["syy"] == syy


async def test_cast_televisio_ilman_android_tv_liitosta_ei_soi_mutta_kaiutin_soi(koti, hass):
    koti.soittimet[0]["device_info"]["identifiers"] = {}
    await valitse(koti, TV, NEST)
    await koti.k.tapahtuma("pesukone_valmis")
    assert [e for e, _ in koti.kutsut] == [NEST] and koti.k.soittimet.tulokset[TV]["syy"] == "ei_tiedeta"


async def test_jumissa_oleva_televisio_ei_viivasta_muita(koti):
    await valitse(koti, TV, PANEELI, NEST)
    koti.tila.viive[TV], koti.tila.rikki = 30, {NEST}
    t = time.monotonic()
    omat, muut = await koti.k._kaikkiin("muu", "Pesukone on valmis.", ("pesukone_valmis",))
    assert time.monotonic() - t < 2 and omat["k_1"] is None
    assert {x["media_player"]: (x["kuuluu"], x["syy"]) for x in muut} == {TV: (None, "odottaa"), PANEELI: (True, None), NEST: (False, "ei_vastaa")}
    _omat, muut = await koti.k._kaikkiin("muu", "Pesukone on valmis.", ("pesukone_valmis",))
    assert next(x for x in muut if x["media_player"] == TV)["syy"] == "varattu", "samaan laitteeseen ei jonoteta"


async def test_ei_halytyksen_paalle_eika_pitkaa(koti, monkeypatch):
    await valitse(koti, PANEELI)
    koti.pt.p.aktiivinen = True
    await koti.k.ilmoita("muu", "x", ("pesukone_valmis",))
    assert koti.kutsut == [] and koti.k.soittimet.tulokset[PANEELI]["syy"] == "halytys"
    koti.pt.p.aktiivinen = False
    monkeypatch.setattr(K.Kaiuttimet, "_leike", lambda self, a: _valmis(wav(9)))
    await koti.k.ilmoita("muu", "x", ("pesukone_valmis",))
    assert koti.kutsut == [] and koti.k.soittimet.tulokset[PANEELI]["syy"] == "pitka"


# ── Voimakkuus ───────────────────────────────────────────────────────────

@pytest.mark.parametrize("tunti,taso,ero,soi,odotus", [(12, None, 0, None, 70), (12, 60, 10, None, 70), (12, 100, 20, None, 75), (12, 50, 0, 0.65, 65), (23, 90, 0, None, 40), (23, None, -20, None, 20),
                                                        (12, 10, -20, None, 15)])
async def test_taso_soittimessa(koti, hass, monkeypatch, tunti, taso, ero, soi, odotus):
    import datetime

    monkeypatch.setattr("homeassistant.util.dt.now", lambda *_: datetime.datetime(2026, 12, 28, tunti))
    await valitse(koti, PANEELI, kuulutustaso=taso)
    await aja(koti.t, "kaiuttimet_asetukset", soittimet={PANEELI: {"ero": ero}})
    if soi:
        hass.states.async_set(PANEELI, "playing", {"volume_level": soi})
    await koti.k.ilmoita("muu", "x", ("pesukone_valmis",))
    assert koti.kutsut[0][1]["announce_volume"] == odotus


async def test_taso_omiin_kaiuttimiin(koti, monkeypatch):
    import datetime

    monkeypatch.setattr("homeassistant.util.dt.now", lambda *_: datetime.datetime(2026, 12, 28, 12))
    await koti.k.ilmoita("sauna", "x", ("sauna_lammin",))
    assert "voimakkuus" not in koti.l.kuulutukset()[0][2] and "kaiuttimet" not in koti.l.kuulutukset()[0][2], "oletus on lisäosan oma"
    koti.l.pyynnot.clear()
    await aja(koti.t, "kaiuttimet_asetukset", kuulutustaso=80, soittimet={"k_1": {"ero": -15}})
    await koti.k.ilmoita("sauna", "x", ("sauna_lammin",))
    assert sorted((x[2]["kaiuttimet"], x[2]["voimakkuus"]) for x in koti.l.kuulutukset()) == [("k_1", 65), ("k_2", 80)]


# ── Sopimukset: ilmoita, lisa, tunniste ──────────────────────────────────

async def test_ilmoita_monta_leiketta(koti):
    assert await koti.k.ilmoita("sauna", "Yksi. Kaksi.", ("sauna_lammin", "pesukone_valmis"), tapahtuma="pesukone_valmis") is False, "ei valittu"
    assert koti.l.kuulutukset() == []
    assert await koti.k.ilmoita("sauna", "Yksi. Kaksi.", ("sauna_lammin", "pesukone_valmis")) is True
    assert [x[2]["avaimet"] for x in koti.l.kuulutukset()] == [["sauna_lammin", "pesukone_valmis"]]


async def test_sama_tunniste_soi_kerran_myos_kaynnistyksen_yli(koti, hass):
    await valitse(koti)
    assert (await aja(koti.t, "kaiutin_kokeile", aani="pesukone_valmis", tapahtuma=True, tunniste="a:1"))[1]["tapahtuma"]["syy"] is None
    assert (await aja(koti.t, "kaiutin_kokeile", aani="pesukone_valmis", tapahtuma=True, tunniste="a:1"))[1]["tapahtuma"]["syy"] == "jo_kuulutettu"
    uusi = K.Kaiuttimet(hass, kello=lambda: koti.t.kello[0])
    await uusi.lataa()
    assert await uusi.tapahtuma("pesukone_valmis", tunniste="a:1") == "jo_kuulutettu"
    koti.t.kello[0] += K.KUULUTETTU_S + 1
    assert await uusi.tapahtuma("pesukone_valmis", tunniste="a:1") is None
    assert not (await aja(koti.t, "kaiutin_kokeile", aani="pesukone_valmis", tapahtuma=True, lisa="palo_savu"))[0]


async def test_epaonnistunut_ei_merkitse_kuulutetuksi(koti, monkeypatch):
    await valitse(koti)
    oma = K.OSOITE
    monkeypatch.setattr(K, "OSOITE", "http://127.0.0.1:9/api/v1")
    assert await koti.k.tapahtuma("pesukone_valmis", tunniste="a:2") == "lisaosa_ei_vastaa"
    monkeypatch.setattr(K, "OSOITE", oma)
    assert await koti.k.tapahtuma("pesukone_valmis", tunniste="a:2") is None


async def test_kuuntele_yhdesta_laitteesta(koti):
    r = (await aja(koti.t, "kaiutin_kokeile", aani="sauna_lammin", media_player=PANEELI))[1]["kokeilu"]["soittimet"]
    assert [(x["media_player"], x["kuuluu"]) for x in r] == [(PANEELI, True)] and koti.l.kuulutukset() == []
    assert not (await aja(koti.t, "kaiutin_kokeile", aani="palo_savu", media_player=PANEELI))[0]
    assert not (await aja(koti.t, "kaiutin_kokeile", aani="sauna_lammin", media_player="media_player.muu"))[0]


async def test_laturiasetus_kaiutinlisaosalle(koti):
    ok, r = await aja(koti.t, "kaiuttimet_asetukset", hereilla_laturissa=True)
    assert not ok and r["syy"] == "lisaosa_vanha" and [x[2] for x in koti.l.pyynnot if x[1] == "/asetukset"] == [{"pida_laturissa": True}]


# ── 📺 Hälytys televisiosta ──────────────────────────────────────────────

@pytest.fixture
async def tv(koti, hass, monkeypatch):
    kutsut, tila = [], types.SimpleNamespace(heraa=True)
    monkeypatch.setattr(T, "VALI_S", 0.02), monkeypatch.setattr(T, "VALMIS_S", 0), monkeypatch.setattr(T, "KAYNNISTYS_S", 0.5)
    hass.states.async_set("tts.puhe", "x")
    hass.states.async_set(TV_OMA, "off")

    def kirjaa(nimi):
        async def f(c):
            kutsut.append((nimi, c.data.get("media_player_entity_id") or c.data.get("entity_id"), dict(c.data)))
            if nimi == "turn_on" and tila.heraa:
                hass.states.async_set(TV_OMA, "on", {"app_id": KOTI})
            if nimi == "turn_off":
                hass.states.async_set(TV_OMA, "off")
        return f
    for n in ("turn_on", "turn_off", "volume_set", "media_stop", "select_source"):
        hass.services.async_register("media_player", n, kirjaa(n))
    hass.services.async_register("tts", "speak", kirjaa("speak"))
    koti.k._avain = None                                        # vain muut kuin Klevran omat kaiuttimet
    await koti.pt.aseta({"kaiuttimet": [TV, PANEELI], "televisiot": [TV]})
    yield types.SimpleNamespace(kutsut=kutsut, tila=tila, pt=koti.pt, nimet=lambda *n: [(a, b) for a, b, _ in kutsut if a in n])
    for t in koti.pt.tv._tyot.values():
        t.cancel()


async def halyta(pt, hass):
    hass.states.async_set("binary_sensor.savu", "on", {"device_class": "smoke"})
    pt._toimi(pt.p.savu("binary_sensor.savu", True, time.time(), "Keittiö", "savu"))
    pt._toimi(pt.p.aika(time.time()))
    await asyncio.sleep(0.15)


async def loppuu(pt, hass, s=0.6):
    hass.states.async_set("binary_sensor.savu", "off", {"device_class": "smoke"})
    pt._toimi(pt.p.savu("binary_sensor.savu", False, time.time()))
    await pt.kuittaa("Koe")
    await asyncio.sleep(s)


async def test_halytys_kaynnistaa_valitun_ja_sammuttaa_sen(tv, hass, hass_storage):
    await halyta(tv.pt, hass)
    puheet = [e for _n, e in tv.nimet("speak")]
    assert puheet[0] == [PANEELI] and [TV] in puheet and tv.nimet("turn_on") == [("turn_on", TV_OMA)], "muut heti, televisio käynnistyksen jälkeen"
    assert hass_storage["klevra.paloturva"]["data"]["televisiot_tila"]["merkinnat"][TV]["kaynnisti"] is True
    assert hass_storage["klevra.paloturva"]["data"]["televisiot_tila"]["merkinnat"][TV]["taso"] == 0.3
    await loppuu(tv.pt, hass)
    assert tv.nimet("turn_off") == [("turn_off", TV_OMA)] and tv.pt.tv.merkinnat == {}
    assert [d["volume_level"] for n, e, d in tv.kutsut if n == "volume_set" and e == TV][-1] == 0.3


async def test_televisio_joka_ei_heraa_saa_kuulutuksen_silti(tv, hass):
    tv.tila.heraa = False
    await halyta(tv.pt, hass)
    assert [e for _n, e in tv.nimet("speak")][0] == [PANEELI]
    await asyncio.sleep(0.7)
    assert [TV] in [e for _n, e in tv.nimet("speak")]


@pytest.mark.parametrize("muutos", ["sovellus", "ei_sovellusta", "soi", "uusi_halytys"])
async def test_kaytettya_televisiota_ei_sammuteta(tv, hass, muutos):
    await halyta(tv.pt, hass)
    if muutos == "sovellus":
        hass.states.async_set(TV_OMA, "on", {"app_id": KATSELU})
    elif muutos == "ei_sovellusta":
        hass.states.async_set(TV_OMA, "on", {})
    elif muutos == "soi":
        hass.states.async_set(TV_OMA, "playing", {"app_id": KOTI})
    await loppuu(tv.pt, hass, 0.02 if muutos == "uusi_halytys" else 0.6)
    if muutos == "uusi_halytys":
        await halyta(tv.pt, hass)
        await asyncio.sleep(0.5)
        assert tv.pt.tv.merkinnat[TV]["kaynnisti"] is True, "merkintä jää seuraavaan palautukseen"
    assert tv.nimet("turn_off") == []


async def test_paalla_olevaa_ei_kaynnisteta_eika_sammuteta(tv, hass):
    hass.states.async_set(TV_OMA, "on", {"app_id": KATSELU, "source": "HDMI 1"})
    await halyta(tv.pt, hass)
    assert tv.nimet("turn_on") == [] and [TV, PANEELI] in [e for _n, e in tv.nimet("speak")]
    hass.states.async_set(TV_OMA, "on", {"app_id": KOTI, "source": "Cast"})
    await loppuu(tv.pt, hass)
    assert tv.nimet("turn_off") == [] and tv.nimet("select_source") == [("select_source", TV_OMA)]


async def test_uudelleenkaynnistys_ei_jata_televisiota_paalle(tv, hass):
    await halyta(tv.pt, hass)
    tv.pt.p.aktiivinen, tv.pt.p.laukaisijat = False, {}
    hass.states.async_set("binary_sensor.savu", "off", {"device_class": "smoke"})
    await tv.pt.tallenna()
    uusi = PaloturvaHallinta(hass)
    await uusi.lataa()
    uusi.aloita()
    await asyncio.sleep(0.5)
    uusi.lopeta()
    assert tv.nimet("turn_off") == [("turn_off", TV_OMA)] and uusi.tv.merkinnat == {}


async def test_vain_valittu_televisio_ja_ei_testissa(tv, hass):
    await tv.pt.testaa()
    await asyncio.sleep(0.05)
    assert tv.nimet("turn_on") == []
    await tv.pt.aseta({"televisiot": []})
    await halyta(tv.pt, hass)
    assert tv.nimet("turn_on") == []


async def test_vesivuoto_kaynnistaa(tv, hass):
    hass.states.async_set("binary_sensor.vuoto", "on", {"device_class": "moisture"})
    tv.pt._toimi(tv.pt.p.vuoto("binary_sensor.vuoto", True, time.time(), None, "Keittiö"))
    tv.pt._toimi(tv.pt.p.aika(time.time()))
    await asyncio.sleep(0.2)
    assert tv.nimet("turn_on") == [("turn_on", TV_OMA)] and [TV] in [e for _n, e in tv.nimet("speak")]


async def test_halytyksen_laitevalinta(koti, hass):
    await koti.pt.aseta({"kaiuttimet_pois": [TV]})
    assert TV not in koti.pt.kaiuttimet()[1] and PANEELI in koti.pt.kaiuttimet()[1]
    assert {r["media_player"]: r["halytys"] for r in koti.k.soittimet.rivit()} == {TV: False, PANEELI: True, NEST: True}
    with pytest.raises(PaloVirhe, match="televisio_ei_kaynnisty"):
        await koti.pt.aseta({"televisiot": [PANEELI]})
    assert koti.pt.p.asetukset["televisiot"] == []
