"""🎵 Soiton syy aidolla Home Assistantilla: silta ei odota soittoa, virhe luokitellaan ja soittimen tilaa seurataan."""
import asyncio
import datetime
import json
import types

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

import custom_components.klevra as K
from custom_components.klevra import hallinta, soittosyy as S, yksimerkinta
from test_spotify_ha import h, lupa, ma, tee  # noqa: F401 – ma: Supervisorin ja Music Assistantin tynkä

LISTA = {"media_content_id": "spotify://playlist/0123456789ABCDEF", "media_content_type": "playlist", "enqueue": "replace"}


class MaVirhe(Exception):
    def __init__(self, koodi, teksti):
        super().__init__(teksti)
        self.error_code = koodi


class Mass:
    def __init__(self):
        self.providers, self.pyynnot = [types.SimpleNamespace(domain="spotify")], []
        self.server_info = types.SimpleNamespace(onboard_done=True, server_version="2.11.2")
        self.lahde = [{"domain": "spotify", "enabled": True, "status": "loaded", "last_error": None}]
        self.kohde = {"provider_mappings": [{"provider_domain": "spotify"}]}

    async def send_command(self, komento, **t):
        self.pyynnot.append((komento, t))
        v = {"config/providers": self.lahde, "music/item_by_uri": self.kohde}[komento]
        if isinstance(v, Exception):
            raise v
        return v


@pytest.fixture
async def koti(hass, monkeypatch):
    monkeypatch.setattr(S, "SEURANTA_S", 0.4)
    monkeypatch.setattr(S, "VALI_S", 0.02)
    monkeypatch.setattr(S, "HERAA_S", 0.05)
    k = types.SimpleNamespace(mass=Mass(), kutsut=[], virhe=None, portti=None, soi=True, ika=1)
    e = MockConfigEntry(domain="music_assistant", state=ConfigEntryState.LOADED)
    e.add_to_hass(hass)
    e.runtime_data = types.SimpleNamespace(mass=k.mass)
    r = er.async_get(hass)
    k.eid = r.async_get_or_create("media_player", "music_assistant", "x", suggested_object_id="keittio", config_entry=e).entity_id
    k.muu = r.async_get_or_create("media_player", "sonos", "y", suggested_object_id="olohuone").entity_id
    hass.states.async_set(k.eid, "idle")
    hass.states.async_set(k.muu, "idle")

    async def soita(kutsu):
        k.kutsut.append(kutsu)
        if k.portti:
            await k.portti.wait()
        if k.virhe:
            raise HomeAssistantError(str(k.virhe)) from k.virhe
        if k.soi:
            hass.states.async_set(kutsu.data["entity_id"], "playing")
    hass.services.async_register("media_player", "play_media", soita)

    async def muu(kutsu):
        hass.states.async_set(kutsu.data["entity_id"], "idle")
    for p in ("media_stop", "volume_set"):
        hass.services.async_register("media_player", p, muu if p == "media_stop" else (lambda _k: None))
    silta = types.SimpleNamespace(hass=hass, suodatin=False, lahetetyt=[], _jaettu=lambda _e: True)

    async def laheta_heti(eidit):
        s = hass.data.get(S.AVAIN)                 # purun jälkeen seurantaa ei luoda uudelleen
        if s is not None and s.kuvaus():
            silta.lahetetyt.append((list(eidit), s.kuvaus()[0]))
    silta.laheta_heti = laheta_heti
    silta._soitto = types.MethodType(K.Klevrasilta._soitto, silta)

    async def aja(palvelu="play_media", eid=None, tiedot=None):
        tiedot = (LISTA if palvelu == "play_media" else {}) if tiedot is None else tiedot
        await K.Klevrasilta._aja_komento(silta, {"palvelu": f"media_player.{palvelu}", "entiteetti": eid or k.eid, "tiedot": dict(tiedot), **({} if k.ika is None else {"ika_s": k.ika})})
    k.aja, k.silta, k.kuvaus = aja, silta, lambda: [(x["entiteetti"], x["tila"], x["syy"]) for x in S.hae(hass).kuvaus()]
    yield k
    await S.pysayta(hass)
    e.mock_state(hass, ConfigEntryState.NOT_LOADED)        # tynkää ei pureta oikealla integraatiolla


async def valmis(hass, k, tila, syy=None, n=200):
    for _ in range(n):
        if k.kuvaus() and k.kuvaus()[0][1:] == (tila, syy):
            return
        await asyncio.sleep(0.01)
    raise AssertionError(k.kuvaus())


async def test_soi_ja_silta_ei_odota(hass, koti):
    koti.portti = asyncio.Event()
    await asyncio.wait_for(koti.aja(), 0.2)
    await asyncio.sleep(0.02)
    assert koti.kuvaus() == [(koti.eid, "kesken", None)] and len(koti.kutsut) == 1
    koti.portti.set()
    await valmis(hass, koti, "soi")
    await asyncio.sleep(0.5)
    assert koti.kuvaus() == [(koti.eid, "soi", None)] and koti.silta.lahetetyt[-1][1]["tila"] == "soi" and koti.mass.pyynnot == []
    t = K._lisaosa_tiedot(hass)
    assert "soitot" not in t and len(t["soittovuorot"]) == 1                # yksi tulos pyyntöä kohden
    assert t["soittovuorot"][0]["tila"] == "ok" and t["soittovuorot"][0]["soitto"] == {"tila": "soi", "syy": None, "soitin": None, "ika_s": 0}


@pytest.mark.parametrize("koodi,teksti,syy", [
    (2, "Spotify is already streaming somewhere else - an account", "soi_muualla"), (6, "Spotify Soloist pairing lost", "spotify_kirjautuminen_vanhentunut"),
    (11, "Salainen lause", "soitin_ei_vastaa"), (2, "No playable items found", "lista_tyhja"), (7, "Salainen lause", "tuntematon")])
async def test_virhe_luokitellaan_eika_teksti_vuoda(hass, koti, caplog, koodi, teksti, syy):
    koti.virhe = MaVirhe(koodi, teksti)
    await koti.aja()
    await valmis(hass, koti, "virhe", syy)
    await asyncio.sleep(0.05)
    omat = " ".join(r.getMessage() for r in caplog.records if "klevra" in r.name)
    assert syy in omat and teksti not in omat and teksti not in json.dumps(K._lisaosa_tiedot(hass)) and koti.silta.lahetetyt[-1][1]["syy"] == syy


async def test_tili_soi_jo_toisessa_kaiuttimessa(hass, koti, ma):  # noqa: F811
    koti.mass.players = [types.SimpleNamespace(name="Olohuone")]
    for koodi, laite, syy in ((29, "Olohuone", "spotify_varattu"), (7, "Puhelin", "soi_muualla"), (7, "Olohuone", "spotify_varattu")):
        koti.virhe = MaVirhe(koodi, f"Spotify is already playing on {laite}. Stop playback there first.")
        await koti.aja()
        await valmis(hass, koti, "virhe", syy)
        assert S.hae(hass).kuvaus()[0]["soitin"] == laite
    koti.mass.players, koti.virhe = [], MaVirhe(29, "Spotify is already playing on Olohuone")
    await koti.aja()
    await valmis(hass, koti, "virhe", "spotify_varattu")            # koodi riittää, vaikka luettelo ei ole vielä tullut
    koti.mass.players = [types.SimpleNamespace(name="Olohuone")]
    koti.virhe, ma.loki = MaVirhe(2, "x"), rivi("Spotify is already playing on Olohuone")
    await koti.aja()
    await valmis(hass, koti, "virhe", "spotify_varattu")            # pitkä lista: syy vain lokissa
    assert S.hae(hass).kuvaus()[0]["soitin"] == "Olohuone"
    koti.virhe, koti.portti = None, asyncio.Event()
    await koti.aja()
    await valmis(hass, koti, "virhe", "spotify_varattu")            # Music Assistant yrittää yhä
    koti.portti.set()
    await valmis(hass, koti, "soi")
    assert S.hae(hass).kuvaus()[0]["soitin"] is None


async def test_palvelu_katkeaa_tai_ei_vastaa(hass, koti, ma, monkeypatch):  # noqa: F811
    """Vanha Home Assistantin asiakas kaatuu tuntemattomaan virhekoodiin: kutsu perutaan tai jää vastaamatta. Tulos ei jää kesken."""
    ma.loki = rivi("Spotify is already playing on Olohuone")
    koti.mass.players = [types.SimpleNamespace(name="Olohuone")]
    async def peru(_kutsu):
        raise asyncio.CancelledError
    hass.services.async_register("media_player", "play_media", peru)
    await koti.aja()
    await valmis(hass, koti, "virhe", "spotify_varattu")

    async def odota(_kutsu):
        await asyncio.sleep(99)
    monkeypatch.setattr(S, "PALVELU_S", 0.1)
    hass.services.async_register("media_player", "play_media", odota)
    await koti.aja()
    await valmis(hass, koti, "virhe", "spotify_varattu")
    await asyncio.sleep(0.3)
    assert not S.hae(hass)._tehtavat                       # tehtävä ei jää odottamaan ikuisesti


async def test_pitkan_listan_syy_lahteesta(hass, koti):
    koti.virhe = MaVirhe(2, "No playable item found to start playback")
    koti.mass.lahde = [{"domain": "spotify", "status": "auth_required", "last_error": {"error_code": 6, "message": "x"}}]
    kirjasto = {**LISTA, "media_content_id": "library://playlist/5"}
    await koti.aja(tiedot=kirjasto)
    await valmis(hass, koti, "virhe", "spotify_kirjautuminen_vanhentunut")
    assert ("music/item_by_uri", {"uri": "library://playlist/5"}) in koti.mass.pyynnot
    koti.mass.kohde = {"provider_mappings": [{"provider_domain": "filesystem_local"}]}
    await koti.aja(tiedot=kirjasto)
    await valmis(hass, koti, "virhe", "tuntematon")        # oma tiedosto: Spotifyn vika ei koske sitä
    koti.mass.kohde = koti.mass.lahde = RuntimeError("yhteys poikki")
    await koti.aja(tiedot=kirjasto)
    await valmis(hass, koti, "virhe", "tuntematon")


async def test_moottori_ei_anna_aanta(hass, koti, monkeypatch):
    monkeypatch.setattr(S, "MOOTTORI_S", 0.2)
    koti.portti = asyncio.Event()
    await koti.aja()
    await valmis(hass, koti, "virhe", "moottori_ei_kaynnisty")
    koti.virhe = MaVirhe(2, "Spotify is already streaming somewhere else")
    koti.portti.set()                                       # palvelu vastasi seurannan jälkeen: syy tarkentuu
    await valmis(hass, koti, "virhe", "soi_muualla")


async def test_hidas_alku_korjaa_tuloksen(hass, koti):
    koti.portti = asyncio.Event()
    await koti.aja()
    await valmis(hass, koti, "virhe", "tuntematon")
    koti.portti.set()
    await valmis(hass, koti, "soi")


async def test_soitin_ei_vastaa(hass, koti):
    koti.soi = False
    await koti.aja()
    await valmis(hass, koti, "virhe", "soitin_ei_vastaa")
    hass.states.async_set(koti.eid, "unavailable")
    await koti.aja()
    await valmis(hass, koti, "virhe", "soitin_ei_vastaa")
    assert len(koti.kuvaus()) == 2


async def test_loppuu_heti_vaihto_ei(hass, koti):
    await koti.aja()
    await valmis(hass, koti, "soi")
    hass.states.async_set(koti.eid, "idle")
    await asyncio.sleep(0.03)
    hass.states.async_set(koti.eid, "playing")
    await asyncio.sleep(0.1)
    assert koti.kuvaus()[0][1] == "soi"
    hass.states.async_set(koti.eid, "idle")
    await valmis(hass, koti, "virhe", "tuntematon")


async def test_oma_pysaytys_ei_ole_vika(hass, koti):
    await koti.aja()
    await valmis(hass, koti, "soi")
    await koti.aja("media_stop")
    await asyncio.sleep(0.5)
    assert koti.kuvaus() == [(koti.eid, "soi", None)]
    koti.soi = False
    await koti.aja()
    await koti.aja("volume_set", tiedot={"volume_level": 0.2})
    await valmis(hass, koti, "virhe", "soitin_ei_vastaa")  # äänenvoimakkuus ei lopeta seurantaa


async def test_uusi_soitto_korvaa_vanhan(hass, koti):
    koti.portti = asyncio.Event()
    await koti.aja()
    vanha, koti.portti = koti.portti, None
    await koti.aja()
    vanha.set()
    await valmis(hass, koti, "soi")
    await asyncio.sleep(0.5)
    assert [x[1] for x in koti.kuvaus()] == ["soi", "keskeytyi"]


async def test_muu_soitin_ja_jono(hass, koti):
    koti.soi = False
    await koti.aja(eid=koti.muu)                             # muu kuin Music Assistantin soitin: tavallinen komento, ei päätelmiä
    await asyncio.sleep(0.05)
    assert koti.kuvaus() == [] and len(koti.kutsut) == 1
    await koti.aja(tiedot={**LISTA, "enqueue": "next"})
    await valmis(hass, koti, "lahetetty")


async def test_este_ei_ole_soittoyritys(hass, koti, monkeypatch):
    """Palohälytys, vanhentunut pyyntö tai kuulutus: syy on komennon tuloksessa, eikä kaiutinta oteta Spotify-sovellukselta."""
    from custom_components.klevra import soittovuoro

    vapautettu = []

    async def vapauta(*a):
        vapautettu.append(a)
    monkeypatch.setattr(S.hae(hass), "vapauta", vapauta)
    sv = soittovuoro.hae(hass)
    monkeypatch.setattr(sv, "_palo", lambda: True)
    await K.Klevrasilta._aja_komento(koti.silta, {"id": 7, "palvelu": "music_assistant.play_index", "entiteetti": koti.eid, "tiedot": {"tunnus": "abc"}})
    await asyncio.sleep(0.05)
    t = K._lisaosa_tiedot(hass)["soittovuorot"]
    assert [(x["tila"], x["syy"], "soitto" in x) for x in t] == [("virhe", "palohalytys", False)] and koti.kuvaus() == [] and vapautettu == []
    await koti.aja()                                        # tavallinen soitto: sama este
    await asyncio.sleep(0.05)
    assert vapautettu == [] and koti.kutsut == []
    monkeypatch.setattr(sv, "_palo", lambda: False)
    await koti.aja()
    await asyncio.sleep(0.05)
    assert len(vapautettu) == 1


@pytest.mark.parametrize("sovelluksesta", [True, False])
async def test_sovelluksen_musiikkia_ei_siirreta(hass, koti, sovelluksesta):
    """Spotify-sovelluksen soitto ei ole Klevran jonossa: siirto toisi kaiuttimen vanhan jonon."""
    e = er.async_get(hass)
    m = e.entities[koti.eid]
    toinen = e.async_get_or_create("media_player", "music_assistant", "z", suggested_object_id="sauna", config_entry=hass.config_entries.async_get_entry(m.config_entry_id)).entity_id
    hass.states.async_set(koti.eid, "playing", {"media_content_id": "spotify_connect://audio_source/x" if sovelluksesta else "spotify://track/a", "source": "Spotify Connect" if sovelluksesta else "Music Assistant Queue"})
    siirrot = []

    async def siirra(kutsu):
        siirrot.append(dict(kutsu.data))
    hass.services.async_register("music_assistant", "transfer_queue", siirra)
    await K.Klevrasilta._aja_komento(koti.silta, {"id": 9, "palvelu": "music_assistant.transfer_queue", "entiteetti": toinen, "tiedot": {"source_player": koti.eid, "auto_play": True}})
    await asyncio.sleep(0.05)
    t = K._lisaosa_tiedot(hass)["soittovuorot"][0]
    assert (t["tila"], t["syy"], len(siirrot)) == (("virhe", "soi_spotify_sovelluksesta", 0) if sovelluksesta else ("ok", None, 1))


async def test_seuraava_ei_katkaise_seurantaa(hass, koti):
    await koti.aja()
    await valmis(hass, koti, "soi")
    y = S.hae(hass).yritykset[-1]
    for p in ("media_next_track", "volume_set", "shuffle_set"):
        S.muu_komento(hass, koti.eid, p)
        assert not y.get("ohitettu")
    S.muu_komento(hass, koti.eid, "media_pause")
    assert y["ohitettu"] is True


async def test_syy_nakyy_tunnin_ja_komento_kaksi_minuuttia(hass, koti, monkeypatch):
    from custom_components.klevra import soittovuoro

    await koti.aja()
    await valmis(hass, koti, "soi")
    t = soittovuoro.hae(hass).tulokset[-1]
    t["_aika"] -= 600
    assert [x["soitto"]["tila"] for x in soittovuoro.hae(hass).kuvaus()] == ["soi"]
    t["_soitto"]["aika"] -= 3700
    assert soittovuoro.hae(hass).kuvaus() == []


async def test_suojattu_ei_ole_soittimen_vika(hass, koti, monkeypatch, caplog):
    from custom_components.klevra import suojatut

    async def kutsu(*_a, **_k):
        raise suojatut.SuojattuVirhe([koti.eid])
    monkeypatch.setattr(suojatut, "kutsu", kutsu)
    await koti.aja()
    await asyncio.sleep(0.05)
    assert koti.kuvaus() == [] and "laite_suojattu" in caplog.text


def rivi(teksti, ero=10.0):
    from homeassistant.util import dt as dt_util

    a = dt_util.now() + datetime.timedelta(seconds=ero)
    return f"{a:%Y-%m-%d %H:%M:%S}.{a.microsecond // 1000:03d} WARNING (MainThread) [music_assistant.player_queues] Skipping unplayable item Laulu: {teksti}\n"


async def test_syy_lokista(hass, koti, ma, monkeypatch, caplog):
    """Music Assistant antaa vain yleisen virheen: oikea syy on sen lokissa."""
    monkeypatch.setattr(S, "LOKI_UUSINTA_S", 0.01)
    koti.virhe = MaVirhe(2, "The requested media item could not be found.")
    ma.loki = rivi("Spotify would not play this track: it is unavailable for this account", -60) + rivi("Spotify is already streaming somewhere else")
    await koti.aja()
    await valmis(hass, koti, "virhe", "soi_muualla")
    assert "Laulu" not in " ".join(r.getMessage() for r in caplog.records if "klevra" in r.name)
    koti.mass.kohde = {"provider_mappings": [{"provider_domain": "filesystem_local"}]}
    n = ma.lokiluvut
    await koti.aja(tiedot={**LISTA, "media_content_id": "library://track/5", "media_content_type": "track"})
    await valmis(hass, koti, "virhe", "tuntematon")
    assert ma.lokiluvut == n                                # oma tiedosto: Spotifyn rivit eivät koske sitä
    koti.virhe = None
    await koti.aja()
    await valmis(hass, koti, "soi")
    ma.loki = rivi("Spotify is already streaming somewhere else")
    hass.states.async_set(koti.eid, "idle")                 # tili otettiin käyttöön toisessa laitteessa
    await valmis(hass, koti, "virhe", "soi_muualla")
    ma.loki, koti.virhe = "", MaVirhe(2, "x")
    await koti.aja()
    await valmis(hass, koti, "virhe", "tuntematon")


async def test_muisti_ja_purku(hass, koti):
    for _ in range(7):
        await koti.aja()
        await valmis(hass, koti, "soi")
    assert len(koti.kuvaus()) == S.YRITYKSIA
    koti.portti = asyncio.Event()
    await koti.aja()
    await koti.aja()
    s = S.hae(hass)
    assert len(s._tehtavat) >= 2
    await yksimerkinta.pura_hallinnat(hass)
    assert not s._tehtavat and S.AVAIN not in hass.data


async def test_kunto_ilman_vahvistusta(hass, h, koti, ma):
    koti.virhe = MaVirhe(6, "Spotify Soloist pairing lost")
    hass.config_entries.async_entries("music_assistant")[0].runtime_data = types.SimpleNamespace(mass=koti.mass)
    await koti.aja()
    await valmis(hass, koti, "virhe", "spotify_kirjautuminen_vanhentunut")
    k = (await tee(h, "musiikki_kunto"))["musiikki_kunto"]
    assert k["music_assistant"] == {"yhdistetty": True, "versio": "2.11.2"} and k["spotify"] == {"tila": "kunnossa", "syy": None}
    assert k["moottori"] == {"tila": "vahvistus_tarvitaan"} and k["korjaus"] is None and len(k["soitot"]) == 1      # lähde on jo korjattu
    koti.mass.lahde = [{"domain": "spotify", "status": "auth_required", "last_error": {"error_code": 6, "message": "x", "translation_key": "librespot_account_refused"}}]
    k = (await tee(h, "musiikki_kunto"))["musiikki_kunto"]
    assert k["spotify"] == {"tila": "kirjautuminen", "syy": "moottori_vanhentunut"} and k["korjaus"] == "spotify_uudelleen"
    koti.mass.lahde, koti.virhe = [{"domain": "spotify", "status": "loaded"}], MaVirhe(7, "Spotify Soloist did not start")
    await koti.aja()
    await valmis(hass, koti, "virhe", "moottori_ei_kaynnisty")
    assert (await tee(h, "musiikki_kunto"))["musiikki_kunto"]["korjaus"] == "lahteen_uudelleenlataus"
    assert ma.istunnot == []                               # hallinnoijan yhteyttä ei avata ilman omistajan vahvistusta


async def test_kunto_moottori_vahvistettuna(hass, h, koti, ma, monkeypatch):
    raportti = {"sections": {"provider.spotify.spotify--1": {"playback_backend": "soloist", "paired": True, "soloist": {"installed": True, "version": "1.0.9"},
                "recent_runs": [{"outcome": "failed", "error": "Spotify Soloist did not start", "exit_code": None}]}}}
    ma.vastaus = {"diagnostics/get": raportti}
    lu = lupa("musiikki_kunto")
    m = (await tee(h, "musiikki_kunto", **lu))["musiikki_kunto"]["moottori"]
    await asyncio.sleep(0.05)
    assert m["versio"] == "1.0.9" and m["ajot"][0]["syy"] == "moottori_ei_kaynnisty" and ma.komennot == [("diagnostics/get", {})] and ma.auki == 0
    n = len(ma.istunnot)
    for vaara, syy in ((lu, "vahvistus_vanhentunut"), (lupa("spotify_aloita"), "vahvistus_tarvitaan"), (lupa("musiikki_kunto", vahvistettu_aika=1), "vahvistus_vanhentunut")):
        assert (await tee(h, "musiikki_kunto", **vaara))["musiikki_kunto"]["moottori"] == {"tila": "ei_tiedossa", "syy": syy}
    hass.data["klevra_spotify_sallittu"] = False
    assert (await tee(h, "musiikki_kunto", **lupa("musiikki_kunto")))["musiikki_kunto"]["moottori"]["syy"] == "ei_kaytossa" and len(ma.istunnot) == n
    monkeypatch.setattr(hallinta.Hallinta, "_koko_koti_estetty", lambda _s: True)
    assert await tee(h, "musiikki_kunto", **lupa("musiikki_kunto")) == "vain_omistaja"
    assert "musiikki_kunto" in await tee(h, "musiikki_kunto")


# ── Yksi uusi yritys, kun soitto hyväksyttiin mutta mitään ei kuulu (koti, 27.12.2026) ──
@pytest.fixture
def hiljaa(hass, koti, monkeypatch):
    for k_, v_ in (("SEURANTA_S", 1), ("UUSINTA_S", .15), ("UUSINNAN_ALKU_S", .3), ("HERAA_S", .3)):
        monkeypatch.setattr(S, k_, v_)
    koti.soi = False
    return koti


async def test_hiljainen_soitto_yritetaan_kerran_uudelleen(hass, hiljaa):
    await hiljaa.aja()
    await asyncio.sleep(.05)
    assert len(hiljaa.kutsut) == 1
    hiljaa.soi = True                                      # Spotifyn istunto vapautui
    await valmis(hass, hiljaa, "soi")
    assert [k.data["media_content_id"] for k in hiljaa.kutsut] == [LISTA["media_content_id"]] * 2 and len(hiljaa.kuvaus()) == 1


async def test_uusi_yritys_vain_kerran_ja_syy(hass, hiljaa):
    await hiljaa.aja()
    await valmis(hass, hiljaa, "virhe", "soitin_ei_vastaa")
    assert len(hiljaa.kutsut) == 2


async def test_hidas_alku_ei_ala_alusta(hass, hiljaa):
    await hiljaa.aja()
    await asyncio.sleep(.05)
    hass.states.async_set(hiljaa.eid, "playing")
    await asyncio.sleep(.4)
    assert len(hiljaa.kutsut) == 1


@pytest.mark.parametrize("este", ["komento", "suora", "toinen", "palo", "puskuri", "lisays", "puhelin", "kesken", "tauko", "tauko_kesken", "loppu_kesken", "vanha", "ei_ikaa"])
async def test_ei_uutta_yritysta(hass, hiljaa, monkeypatch, este):
    tiedot, muu = dict(LISTA), er.async_get(hass).async_get_or_create("media_player", "music_assistant", "z", suggested_object_id="sauna").entity_id
    if este == "lisays":
        tiedot["enqueue"] = "play"                         # lisää nykyiseen jonoon: toinen kerta tuplaisi sen
    if este in ("kesken", "tauko_kesken", "loppu_kesken"):
        hiljaa.portti = asyncio.Event()
    hiljaa.ika = {"vanha": 59.95, "ei_ikaa": None}.get(este, 1)
    await hiljaa.aja(tiedot=tiedot)
    await asyncio.sleep(.05)
    if este == "komento":
        await hiljaa.aja("media_stop")
    elif este in ("suora", "kesken"):                      # Home Assistantista, ei Klevrasta. «kesken»: ennen kuin palvelu vastasi
        await hass.services.async_call("media_player", "media_stop", {"entity_id": hiljaa.eid})
        if hiljaa.portti:
            hiljaa.portti.set()
    elif este.startswith(("tauko", "loppu")):              # kaiuttimesta tai Music Assistantista: Home Assistantiin ei tule komentoa
        if hiljaa.portti:
            hass.states.async_set(hiljaa.eid, "playing")
        hass.states.async_set(hiljaa.eid, "idle" if este == "loppu_kesken" else "paused")
        if hiljaa.portti:
            await asyncio.sleep(.02)
            hiljaa.portti.set()
    elif este == "toinen":
        hass.states.async_set(muu, "playing", {"media_content_id": "library://track/1"})
    elif este == "palo":
        hass.data["klevra_paloturva"] = types.SimpleNamespace(p=types.SimpleNamespace(aktiivinen=True))
    elif este == "puskuri":
        hass.states.async_set(hiljaa.eid, "buffering")
    elif este == "puhelin":
        monkeypatch.setattr(S, "puhelin_soittaa", lambda *_a: True)
    await asyncio.sleep(.4)
    assert len(hiljaa.kutsut) == 1


async def test_heraava_kaiutin_saa_soiton(hass, hiljaa):
    hass.states.async_set(hiljaa.eid, "unavailable")
    await hiljaa.aja()
    await asyncio.sleep(.08)
    hiljaa.soi = True
    hass.states.async_set(hiljaa.eid, "idle")
    await valmis(hass, hiljaa, "soi")
    assert len(hiljaa.kutsut) == 2


@pytest.mark.parametrize("lause,syy", [
    ("player_queues/play_media: No playable items found", "lista_tyhja"),
    ("Skipping spotify://playlist/0123456789ABCDEF: playlists/0123456789ABCDEF/items not found", "lista_tyhja"),
    ("Skipping spotify://playlist/0123456789ABCDEF: Connection timeout", "tuntematon")])
async def test_lista_ilman_kappaleita(hass, hiljaa, ma, lause, syy):  # noqa: F811
    """Music Assistant 2.11.2: palvelu antaa vain yleisen virheen. Toinen yritys ei auta, joten sitä ei tehdä."""
    ma.loki = rivi("x").replace("Spotify", "").split("[music_assistant")[0] + "[music_assistant.player_queues] " + lause + "\n"
    hiljaa.virhe = MaVirhe(2, "The requested media item could not be found.")
    await hiljaa.aja()
    await valmis(hass, hiljaa, "virhe", syy)
    hiljaa.virhe = MaVirhe(2, "There is nothing to play here.")
    await hiljaa.aja()
    await valmis(hass, hiljaa, "virhe", "lista_tyhja")
    await asyncio.sleep(.3)
    assert len(hiljaa.kutsut) == 2


async def test_syy_lokissa_ennen_uutta_yritysta(hass, hiljaa, ma):  # noqa: F811
    """Palvelu hyväksyi soiton, mutta loki kertoo pysyvän syyn: ei uutta yritystä."""
    ma.loki = rivi("Spotify would not play this track: it is unavailable for this account", 1)
    await hiljaa.aja()
    await valmis(hass, hiljaa, "virhe", "ei_oikeutta")
    assert len(hiljaa.kutsut) == 1


# ── Musiikki ei ala palohälytyksen tai kuulutuksen aikana ──
def halyta(hass):
    hass.data["klevra_paloturva"] = types.SimpleNamespace(p=types.SimpleNamespace(aktiivinen=True))


@pytest.mark.parametrize("este,syy", [("palo", "palohalytys"), ("kuulutus", "kuulutus_kesken")])
@pytest.mark.parametrize("soitin", ["ma", "muu"])
async def test_tavallinen_soitto_odottaa_halytysta_ja_kuulutusta(hass, koti, este, syy, soitin):
    from custom_components.klevra import soittovuoro as V
    eid, s, puhuttu = koti.eid if soitin == "ma" else koti.muu, V.hae(hass), []

    async def puhu(c):
        puhuttu.append(dict(c.data))
    hass.services.async_register("tts", "speak", puhu)
    if este == "palo":
        halyta(hass)
    await hass.services.async_call("tts", "speak", {"entity_id": "tts.x", "media_player_entity_id": eid, "message": "Koe"}, blocking=True)
    kuulutus = {"entity_id": eid, "media_content_id": "media-source://tts/x?message=Koe", "media_content_type": "music", "announce": True}
    await hass.services.async_call("media_player", "play_media", kuulutus, blocking=True)
    assert len(puhuttu) == 1 and len(koti.kutsut) == 1      # hälytyksen ja kuulutuksen oma ääni menee aina läpi
    await koti.aja(eid=eid)
    await asyncio.sleep(.05)
    assert len(koti.kutsut) == 1 and [(t["tila"], t["syy"]) for t in s.kuvaus()][:1] == [("virhe", syy)]


async def test_jatko_ei_ala_palohalytyksessa_mutta_tauko_toimii(hass, koti):
    n = []
    for p in ("media_play", "media_play_pause", "media_pause", "media_next_track", "media_previous_track"):
        hass.services.async_register("media_player", p, lambda c: n.append(c.service))
    halyta(hass)
    for tila, palvelu, menee in (("paused", "media_play", 0), ("paused", "media_play_pause", 0), ("playing", "media_next_track", 0), ("playing", "media_previous_track", 0), ("playing", "media_play_pause", 1), ("playing", "media_pause", 1)):
        n.clear()
        hass.states.async_set(koti.eid, tila)
        await koti.aja(palvelu)
        await hass.async_block_till_done()
        assert len(n) == menee, palvelu
    hass.data.pop("klevra_paloturva")
    hass.states.async_set(koti.eid, "paused")
    for p in ("media_play", "media_next_track", "media_previous_track"):
        await koti.aja(p)
        await hass.async_block_till_done()
        assert n[-1] == p


@pytest.mark.parametrize("tapahtuma,syy", [("palo", "palohalytys"), ("kuulutus", "kuulutus_kesken"), ("komento", "pyynto_vanhentunut"), (None, None)])
async def test_vapautuksen_aikana_tullut_este(hass, koti, monkeypatch, tapahtuma, syy):
    from custom_components.klevra import soittovuoro as V
    hass.services.async_register("tts", "speak", lambda _c: None)

    async def vapauta(_eid, _d):
        if tapahtuma == "palo":
            halyta(hass)
        elif tapahtuma == "kuulutus":
            await hass.services.async_call("tts", "speak", {}, blocking=True)
        elif tapahtuma == "komento":
            await hass.services.async_call("media_player", "media_stop", {"entity_id": koti.eid}, blocking=True)
    monkeypatch.setattr(S.hae(hass), "vapauta", vapauta)
    await koti.aja()
    await asyncio.sleep(.1)
    assert len(koti.kutsut) == (0 if tapahtuma else 1) and V.hae(hass).kuvaus()[0]["syy"] == syy
