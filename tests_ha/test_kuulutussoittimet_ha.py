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

from custom_components.klevra import kaiuttimet as K, kuulutussoittimet as M, palotelevisio as T, tahdistus, yhdessa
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
    monkeypatch.setattr(K.Kaiuttimet, "_leike", lambda self, a, kieli="fi": _valmis(wav()))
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
                                  {"soittimet": {TV: {"muu": 1}}}, {"katselun_aikana": 1}, {"kuulutuskieli": "de"}, {"kuulutuskieli": None}, {"kuulutuskieli": ["sv"]}, {"hereilla_laturissa": "on"}, {}])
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
    monkeypatch.setattr(K.Kaiuttimet, "_leike", lambda self, a, kieli="fi": _valmis(wav(9)))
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


async def test_kuulutuskieli(koti, hass, monkeypatch):
    """🔴 Yksi kieli kaikille tavallisille ilmoituksille. Oletus on suomi, eikä Home Assistantin kieli vaikuta."""
    leikkeet, puheet = [], []
    monkeypatch.setattr(K.Kaiuttimet, "_leike", lambda self, a, kieli="fi": leikkeet.append(kieli) or _valmis(wav()))
    hass.config.language = "en"
    await valitse(koti, PANEELI)
    assert koti.k.kuulutuskieli == "fi" and await koti.k.tapahtuma("pesukone_valmis") is None
    assert {x[2]["kieli"] for x in koti.l.kuulutukset()} == {"fi"} and leikkeet == ["fi"]
    ok, r = await aja(koti.t, "kaiuttimet_asetukset", kuulutuskieli="sv")
    assert ok and r["asetukset"]["kuulutuskieli"] == "sv" and koti.k.asetukset["tapahtumat"] == ["pesukone_valmis"], "muut asetukset säilyvät"
    koti.l.pyynnot.clear(), leikkeet.clear()
    assert await koti.k.tapahtuma("pesukone_valmis") is None
    assert {x[2]["kieli"] for x in koti.l.kuulutukset()} == {"sv"} and leikkeet == ["sv"]
    koti.l.pyynnot.clear(), leikkeet.clear()
    assert await koti.k.ilmoita("sauna", "Ett. Två.", ("sauna_lammin", "pesukone_valmis"), kieli=koti.k.kuulutuskieli) is True
    assert [(x[2]["avaimet"], x[2]["kieli"]) for x in koti.l.kuulutukset()] == [(["sauna_lammin", "pesukone_valmis"], "sv")] and leikkeet == ["sv"]
    # Äänite puuttuu: sama teksti puhutaan samalla kielellä.
    async def puhe(self, _puhe, t, raja=None, kieli="fi"):
        puheet.append((t, kieli))
        return wav()
    monkeypatch.setattr(K.Kaiuttimet, "puhe", puhe)
    monkeypatch.setattr(K.Kaiuttimet, "_leike", lambda self, a, kieli="fi": _valmis(None))
    koti.l.valmiit = set()
    assert await koti.k.ilmoita("sauna", "Bastun är varm.", ("sauna_lammin",), kieli="sv") is True and set(puheet) == {("Bastun är varm.", "sv")} and len(puheet) == 2
    uusi = K.Kaiuttimet(hass)
    await uusi.lataa()
    assert uusi.kuulutuskieli == "sv", "säilyy uudelleenkäynnistyksen yli"


async def test_halytys_ei_seuraa_kuulutuskielta(koti):
    """Kaiutinlisäosa soittaa hälytyksen aina fi, sv ja en: kodin kieli ei muuta pyyntöä."""
    await aja(koti.t, "kaiuttimet_asetukset", kuulutuskieli="da")
    koti.l.pyynnot.clear()
    await koti.k.laheta("palo", avain="palo_savu")
    assert [x[2]["kieli"] for x in koti.l.kuulutukset()] == ["fi"]


@pytest.mark.parametrize("avain,ok", [("sauna_arvio_10", True), ("sauna_lammin", True), ("1sauna", False), ("a" * 41, False), ("Sauna", False), ("../x", False)])
def test_avain_saa_sisaltaa_numeron(avain, ok):
    assert bool(K._AANI.match(avain)) is ok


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


async def test_listalta_piilotettu_lisa_soi_perassa(koti, monkeypatch):
    """Lisäosa ei näytä «Siirrä koneet» -lausetta kuunneltavien listalla, mutta se soi tapahtuman perään."""
    await valitse(koti)
    puhutut = []

    async def puhe(self, _moottori, t, *_a, **_k):
        puhutut.append(t)
        return wav()
    monkeypatch.setattr(K.Kaiuttimet, "puhe", puhe)
    assert await koti.k.tapahtuma("pesukone_valmis", lisa="sahko_siirra") == "lisaosa_vanha", "avainta ei ole lisäosassa"
    koti.l.piilossa = [("sahko_siirra", "Käynnistä koneet myöhemmin, jos voit.")]
    assert await koti.k.tapahtuma("pesukone_valmis", lisa="sahko_siirra") is None and puhutut == ["Pesukone on valmis. Käynnistä koneet myöhemmin, jos voit."]
    koti.l.valmiit = {"pesukone_valmis", "sahko_siirra"}
    koti.l.pyynnot.clear()
    assert await koti.k.tapahtuma("pesukone_valmis", lisa="sahko_siirra") is None and len(puhutut) == 1
    assert [x[2]["avaimet"] for x in koti.l.kuulutukset()] == [["pesukone_valmis", "sahko_siirra"]]
    assert "sahko_siirra" not in str((await aja(koti.t, "kaiutin_kokeile", luettelo=True))[1])


async def test_epaonnistunut_ei_merkitse_kuulutetuksi(koti, monkeypatch):
    await valitse(koti)
    oma = K.OSOITE
    monkeypatch.setattr(K, "OSOITE", "http://127.0.0.1:9/api/v1")
    assert await koti.k.tapahtuma("pesukone_valmis", tunniste="a:2") == "lisaosa_ei_vastaa"
    monkeypatch.setattr(K, "OSOITE", oma)
    assert await koti.k.tapahtuma("pesukone_valmis", tunniste="a:2") is None


async def test_puuttuva_aanite_ei_viivasta_muita_kuulutuksia(koti, monkeypatch):
    """Saunan ja sähkön äänitteitä ei vielä ole: teksti puhutaan, ja hidas puhepalvelu koskee vain sitä kuulutusta."""
    koti.l.valmiit, puhutut = {"pesukone_valmis"}, []

    async def puhe(self, _moottori, t, *_a, **_k):
        puhutut.append(t)
        await asyncio.sleep(0.6)
        return wav()
    monkeypatch.setattr(K.Kaiuttimet, "puhe", puhe)
    alku = time.monotonic()
    hidas = asyncio.create_task(koti.k.ilmoita("sauna", "Se on lämmin noin 10 minuutin kuluttua.", ("sauna_arvio_10",)))
    await asyncio.sleep(0.05)
    assert await koti.k.ilmoita("muu", "Pesukone on valmis.", ("pesukone_valmis",)) is True
    assert time.monotonic() - alku < 0.5 and not hidas.done()
    assert await hidas is True and puhutut == ["Se on lämmin noin 10 minuutin kuluttua."], "puuttuva äänite puhutaan"


async def test_ilman_aanitetta_ja_puhepalvelua_ei_soi_ja_loki_kertoo_syyn(koti, monkeypatch, caplog):
    """🔴 Pelkkä merkkiääni ei kertoisi mitään: tavallinen kuulutus jää pois. Hälytysääni soi silti."""
    koti.l.valmiit = {"pesukone_valmis"}
    monkeypatch.setattr(K.Kaiuttimet, "_puhepalvelu", lambda self: None)
    await aja(koti.t, "kaiuttimet_asetukset", tapahtumat=["kuivausrumpu_valmis", "pesukone_valmis"])
    koti.l.piilossa = [("kuivausrumpu_valmis", "Kuivausrumpu on valmis.")]
    for _ in range(2):
        assert await koti.k.ilmoita("sauna", "Sauna lämpenee. Se on lämmin noin tunnin kuluttua.", ("sauna_lampenee", "sauna_arvio_60")) is False
        assert await koti.k.tapahtuma("kuivausrumpu_valmis", tunniste="a:9") == "aani_puuttuu"
    assert [x for x in koti.l.kuulutukset() if "avaimet" not in x[2] and "avain" not in x[2]] == [], "pelkkä merkkiääni soi"
    rivit = [r.getMessage() for r in caplog.records if "kuulutus jäi pois" in r.getMessage()]
    assert len(rivit) == 2 and all("kodissa ei ole puhepalvelua" in r for r in rivit) and "(sauna_lampenee, sauna_arvio_60)" in rivit[0] and "(kuivausrumpu_valmis)" in rivit[1]
    assert not [r for r in caplog.records if "Se on lämmin" in r.getMessage()], "tekstiä ei kirjata"
    assert await koti.k.tapahtuma("pesukone_valmis") is None, "muu kuulutus soi"
    koti.l.pyynnot.clear()
    assert (await koti.k.laheta("palo", None, halytys="h", avain="palo_savu"))["k_1"] is None and len(koti.l.kuulutukset()) == 1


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


@pytest.mark.parametrize("viive,sovellus", [(0.3, "com.esimerkki.kaynnistin"), (0.7, KOTI)])
async def test_kuittaus_ennen_heraamista_ei_jata_televisiota_paalle(tv, hass, monkeypatch, viive, sovellus):
    """Televisio herää vasta kuittauksen jälkeen: käynnistyksen aikarajan (0,5 s) sisällä tai vasta sen yli."""
    monkeypatch.setattr(T, "VALMIS_S", 0.1)
    tv.tila.heraa = False
    await halyta(tv.pt, hass)
    assert tv.nimet("turn_on") == [("turn_on", TV_OMA)]
    if viive < 0.5:
        hass.states.async_set(TV, "unavailable")               # Music Assistant tavoittaa television vasta myöhemmin: herätystyö on yhä kesken
    await loppuu(tv.pt, hass, viive - 0.15)
    hass.states.async_set(TV_OMA, "on", {})
    await asyncio.sleep(0.05)
    hass.states.async_set(TV_OMA, "on", {"app_id": sovellus})  # sovelluksen nimi tulee tilan jälkeen
    await asyncio.sleep(0.8)
    assert tv.nimet("turn_off") == [("turn_off", TV_OMA)] and tv.pt.tv.merkinnat == {}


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


# ── 📺📻🎯 Televisio, radio ja kaiuttimien mittaus samassa hälytyksessä ─────

class Mittaus:
    """Music Assistant 2.11: soittimella ei ole omaa mykistystä, joten mykistys on voimakkuus 0. Purku ei tee mitään, jos soitin ei ole mykkänä."""
    PIDT = {"p_paneeli": PANEELI, "p_nest": NEST}

    def __init__(self, hass):
        self.hass, self.taso, self.mykka, self.istunto = hass, {"p_paneeli": 60, "p_nest": 25}, {}, None

    def aseta(self, pid, taso):
        self.mykka.pop(pid, None)
        self.taso[pid] = taso
        self._nayta(pid)

    def _nayta(self, pid):
        t = self.hass.states.get(self.PIDT[pid])
        self.hass.states.async_set(t.entity_id, t.state, {**t.attributes, "volume_level": self.taso[pid] / 100})

    def mykista(self, pid, paalle):
        if paalle and pid not in self.mykka:
            ennen = self.taso[pid]
            self.aseta(pid, 0)
            self.mykka[pid] = ennen
        elif not paalle and pid in self.mykka:
            self.aseta(pid, self.mykka[pid])

    def soittimet(self):
        return [{"player_id": pid, "type": "player", "name": pid, "available": True, "group_members": [], "synced_to": None, "device_info": {"identifiers": {}},
                 "playback_state": "idle", "volume_muted": pid in self.mykka, "volume_level": self.taso[pid],
                 "output_protocols": [{"output_protocol_id": pid, "protocol_domain": "sendspin", "derived_from": None, "available": True}]} for pid in self.PIDT]

    async def send_command(self, komento, **t):
        if komento == "players/all":
            return self.soittimet()
        if komento == "sendspin/calibration/eligible_players":
            return [{"player_id": pid, "adjustable": True, "silent": self.taso[pid] == 0} for pid in self.PIDT]
        if komento == "players/cmd/volume_set":
            self.aseta(t["player_id"], t["volume_level"])
        elif komento == "players/cmd/volume_mute":
            self.mykista(t["player_id"], t["muted"])
        elif komento == "sendspin/calibration/start_session":
            self.istunto = list(t["player_ids"])
            for pid in self.istunto:
                self.mykista(pid, True)
        elif komento == "sendspin/calibration/stop_session":
            for pid in self.istunto or []:
                self.mykista(pid, False)
            self.istunto = None
        elif komento == "sendspin/calibration/keep_alive":
            return {"streaming": True}
        return None


@pytest.mark.parametrize("laji", ["palo", "vesi"])
async def test_televisio_radio_ja_mittaus_samassa_halytyksessa(tv, hass, monkeypatch, laji):
    for n, v in (("VAHTI_VALI_S", 0.01), ("SYKE_VALI_S", 0.02), ("PALAUTUS_VALI_S", 0.02), ("PALAUTUS_VALI_MAX_S", 0.05)):
        monkeypatch.setattr(tahdistus, n, v)
    m = Mittaus(hass)
    hass.config_entries.async_entries("music_assistant")[0].runtime_data = types.SimpleNamespace(mass=m)

    async def lue(_):
        return m.soittimet()
    monkeypatch.setattr(yhdessa.Yhdessa, "_soittimet", lue)
    for eid in (PANEELI, NEST):
        hass.states.async_set(eid, "idle", {"volume_level": m.taso[{v: k for k, v in m.PIDT.items()}[eid]] / 100})
    radio = "media_player.radio_ma"
    hass.states.async_set(radio, "playing", {"volume_level": 0.35, "media_content_id": "library://radio/1"})

    async def voimakkuus(c):
        for e in [c.data["entity_id"]] if isinstance(c.data["entity_id"], str) else c.data["entity_id"]:
            tasot.append((e, c.data["volume_level"]))
            pid = next((k for k, v in m.PIDT.items() if v == e), None)
            if pid:
                m.aseta(pid, round(c.data["volume_level"] * 100))
    tasot = []
    hass.services.async_register("media_player", "volume_set", voimakkuus)
    await tv.pt.aseta({"kaiuttimet": [TV, PANEELI, NEST, radio], "televisiot": [TV]})
    t = tahdistus.hae(hass)
    pois = t.kuuntele()
    try:
        await t.aloita({"media_playerit": [PANEELI, NEST], "vahvistettu": True})
        for _ in range(200):
            if t.istunto and t.istunto["tila"] == "valmis":
                break
            await asyncio.sleep(0.01)
        assert t.istunto["tila"] == "valmis" and m.taso == {"p_paneeli": 0, "p_nest": 0}, "mittaus on kesken"
        alku = time.monotonic()
        if laji == "palo":
            await halyta(tv.pt, hass)
        else:
            hass.states.async_set("binary_sensor.vuoto", "on", {"device_class": "moisture"})
            tv.pt._toimi(tv.pt.p.vuoto("binary_sensor.vuoto", True, time.time(), None, "Keittiö"))
            tv.pt._toimi(tv.pt.p.aika(time.time()))
            await asyncio.sleep(0.15)
        puheet = [e for _n, e in tv.nimet("speak")]
        assert puheet[0] == [PANEELI, NEST, radio] and [TV] in puheet and time.monotonic() - alku < 1
        assert tv.nimet("media_stop") == [("media_stop", radio)], "vain radio pysäytetään"
        await asyncio.sleep(0.1)
        assert t.istunto is None and not m.mykka and min(m.taso.values()) >= 70, "kuulutus kuuluu täydellä tasolla mittauksen purkamisen jälkeen"
        hass.states.async_set(radio, "idle", {"volume_level": 0.7})
        alku = time.monotonic()
        if laji == "palo":
            await loppuu(tv.pt, hass, 0)
        else:
            hass.states.async_set("binary_sensor.vuoto", "off", {"device_class": "moisture"})
            tv.pt._toimi(tv.pt.p.vuoto("binary_sensor.vuoto", False, time.time(), None, "Keittiö"))
            assert (await tv.pt.kuittaa_vuoto(["binary_sensor.vuoto"], "Koe"))["kuitattu"] is True
        assert not tv.pt.p.aktiivinen and not tv.pt.p.vuodot and time.monotonic() - alku < 0.3, "kuittaus ei odota palautusta"
        await asyncio.sleep(0.8)
        assert m.taso == {"p_paneeli": 60, "p_nest": 25} and not t._palautettavaa() and (radio, 0.35) in tasot
        assert tv.nimet("turn_off") == [("turn_off", TV_OMA)] and tv.pt.tv.merkinnat == {}
    finally:
        pois()
