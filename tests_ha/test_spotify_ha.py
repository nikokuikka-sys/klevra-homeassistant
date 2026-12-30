"""🎧 Spotifyn liitos aidolla Home Assistantilla ja oikean HTTP:n ja WebSocketin yli. Supervisor ja Music Assistant ovat tynkiä, joiden vaiheet, kentät ja
virhetekstit ovat Music Assistant 2.11.2:n lähdekoodista (providers/spotify/setup_flow.py, strings.json, controllers/config/flows.py)."""
import asyncio
import json
import logging
import time
import types
import uuid

import pytest
from aiohttp import web
from homeassistant.auth.models import Credentials
from homeassistant.config_entries import ConfigEntryState
from pytest_homeassistant_custom_component.common import MockConfigEntry, MockUser

from custom_components.klevra import autopaivitys, hallinta, kauppa, musiikki, pilvivarmuus as PV, spotify as S

ISTUNTO, INGRESS, FLOW = "ab" * 64, "Ingress_tunnus-0123456789", "0123456789abcdef0123456789abcdef"
CFLOW = "c" * 32
KEY = "TESTIAVAIN-ei-oikea-0123456789"
OSOITE = S.KIRJAUTUMISOSOITE + "client_id=x&state=paikallinen"


class Ma:
    """Supervisor (/ingress) ja Music Assistant (/ws) samassa palvelimessa."""

    def __init__(self):
        self.versio, self.onboard, self.istunnot, self.komennot, self.ws, self.auki = "2.11.2", True, [], [], None, 0
        self.virhe, self.vaihe, self.tapahtumat, self.hiljaa, self.lisa = {}, None, True, set(), {}
        self.yhteydet, self.koukku, self.vastaus = [], {}, {}
        self.lahteet, self.loki, self.lokiluvut = [], "", 0
        # Spotify Connect: rivi, valitut soittimet ja Music Assistantin tarjoamat soittimet
        self.connect, self.valitut, self.tarjolla, self.cvaihe, self.avain_loytyy = [], [], ["p1", "p2"], None, True
        self.nimimalli = "player_mass"
        self.jatko = {"playback_backend": lambda a: self.lomake("soloist_terms") if a == {"playback_backend": "soloist"} else self.loppu("abort", reason="librespot"),
                      "soloist_terms": lambda a: self.lomake("soloist_api_key") if a == {"soloist_download_consent": True} else self.lomake("playback_backend"),
                      "soloist_repair": lambda a: self.lomake("soloist_api_key") if a == {"soloist_repair": True} else None,
                      "soloist_api_key": lambda a: self.askel("progress", "soloist_pairing", expires_at=time.time() + 300),
                      "developer_optin": lambda a: self.loppu("finish", result={"instance_id": "spotify--1"}) if a == {"use_developer_key": False} else None}

    async def istunto(self, p):
        self.istunnot.append((p.headers.get("Authorization"), await p.json()))
        self.koukku.pop("istunto", lambda: None)()
        return web.json_response({"result": "ok", "data": {"session": ISTUNTO}})

    async def lokit(self, p):
        assert p.headers.get("Authorization") == "Bearer supertunnus"
        self.lokiluvut += 1
        return web.Response(text=self.loki)

    async def yhteys(self, p):
        if p.cookies.get("ingress_session") != ISTUNTO or p.match_info["tunnus"] != INGRESS:
            return web.Response(status=401)
        self.yhteydet.append(p.transport)
        self.ws = ws = web.WebSocketResponse()
        await ws.prepare(p)
        self.auki += 1
        self.koukku.pop("tervehdys", lambda: None)()
        await ws.send_json({"server_id": "x", "server_version": self.versio, "schema_version": 130, "onboard_done": self.onboard})
        try:
            async for m in ws:
                await self.komento(json.loads(m.data))
        finally:
            self.auki -= 1
        return ws

    async def komento(self, d):
        k, a = d["command"], d["args"]
        self.komennot.append((k, a))
        self.koukku.pop("komento", lambda: None)()
        self.koukku.pop(k, lambda: None)()
        if k in self.hiljaa:
            return
        if k in self.virhe:
            return await self.ws.send_json({"message_id": d["message_id"], "error_code": self.virhe[k], "details": "Salainen teksti"})
        tulos = None
        if a.get("provider_domain") == "spotify_connect" or str(a.get("instance_id")).startswith("spotify_connect") or a.get("flow_id") == CFLOW:
            tulos = await self.connectin(k, a)
        elif k == "config/providers/setup":
            tulos = await self.askel("external", "authenticate", url=OSOITE, expires_at=time.time() + 600)
        elif k == "config/providers":
            tulos = self.lahteet
        elif k == "config/providers/reconfigure":
            tulos = await self.askel("external", "authenticate", url=OSOITE, expires_at=time.time() + 600)
        elif k == "config/flows/submit":
            tulos = await self.jatko[self.vaihe["step_id"]](a["values"])
        elif k == "config/flows/get":
            tulos = self.vaihe
        elif k == "config/onboard_complete":
            self.onboard = True
        tulos = self.vastaus.get(k, tulos)
        await self.ws.send_json({"message_id": d["message_id"], "result": tulos})

    async def connectin(self, k, a):
        if k == "config/providers":
            return self.connect
        if k == "config/providers/get_value":
            return self.nimimalli if a["key"] == "publish_name_template" else self.valitut
        if k == "config/providers/save":
            self.valitut = a["values"].get("connected_players", self.valitut)
            self.nimimalli = a["values"].get("publish_name_template", self.nimimalli)
            return {}
        if k == "config/providers/setup":
            return await self.cvaiheeseen("form", "backend")
        if k == "config/flows/submit":
            if self.cvaihe["step_id"] == "backend":
                return await (self.cvaiheeseen("form", "players", entries=[{"key": "connected_players", "options": [{"value": x} for x in self.tarjolla]}])
                              if self.avain_loytyy else self.cvaiheeseen("form", "soloist_terms"))
            self.valitut = a["values"]["connected_players"]
            self.connect = [{"domain": "spotify_connect", "instance_id": "spotify_connect", "enabled": True, "status": "loaded"}]
            return await self.cvaiheeseen("finish", "finish")
        return self.cvaihe

    async def cvaiheeseen(self, laji, nimi, **kentat):
        self.cvaihe = {"flow_id": CFLOW, "step_id": nimi, "type": laji, "errors": {}, "entries": [], **kentat}
        for _ in range(2):                                          # sama vaihe voi tulla kahdesti
            await self.ws.send_json({"event": "setup_flow_updated", "object_id": CFLOW, "data": self.cvaihe})
        return self.cvaihe

    async def askel(self, laji, nimi, **kentat):
        self.vaihe = {"flow_id": FLOW, "step_id": nimi, "type": laji, "errors": {}, "entries": [], **self.lisa.pop(nimi, {}), **kentat}
        if self.tapahtumat and self.ws is not None and not self.ws.closed:
            await self.ws.send_json({"event": "player_updated", "object_id": "p", "data": {}})
            await self.ws.send_json({"event": "setup_flow_updated", "object_id": "toinen", "data": {"type": "abort", "reason": "aborted"}})
            await self.ws.send_json({"event": "setup_flow_updated", "object_id": FLOW, "data": self.vaihe})
        return self.vaihe

    def lomake(self, nimi, **virheet):
        return self.askel("form", nimi, errors=virheet)

    def loppu(self, laji, **kentat):
        return self.askel(laji, laji, **kentat)

    def lahetetyt(self, nimi):
        return [a for k, a in self.komennot if k == nimi]


@pytest.fixture
async def ma(hass, aiohttp_server, socket_enabled, monkeypatch):
    m = Ma()
    app = web.Application()
    app.router.add_post("/ingress/session", m.istunto)
    app.router.add_get("/ingress/{tunnus}/ws", m.yhteys)
    app.router.add_get(f"/addons/{musiikki.MA_SLUG}/logs", m.lokit)
    palvelin = await aiohttp_server(app)
    from homeassistant.helpers.aiohttp_client import async_get_clientsession

    monkeypatch.setenv("SUPERVISOR_TOKEN", "supertunnus")
    monkeypatch.setenv("SUPERVISOR", f"{palvelin.host}:{palvelin.port}")      # uusi Home Assistant (2026.12) lukee osoitteen tästä
    hass.data["hassio"] = types.SimpleNamespace(websession=async_get_clientsession(hass), base_url=str(palvelin.make_url("")))
    m.kayttaja = MockUser(id="omistaja", is_owner=True).add_to_hass(hass)
    m.kayttaja.credentials.append(Credentials(auth_provider_type="homeassistant", auth_provider_id=None, data={"username": "koe"}))

    class Lisaosat:
        async def addon_info(self, slug):
            assert slug == musiikki.MA_SLUG
            return {"slug": slug, "state": "started", "ingress_url": f"/api/hassio_ingress/{INGRESS}/"}

    class Kauppa:
        async def addon_info(self, slug):
            return {"slug": slug, "installed": True}

    m.c = types.SimpleNamespace(addons=Lisaosat(), store=Kauppa())
    monkeypatch.setattr(kauppa, "asiakas", lambda _h: m.c)
    m.entry = MockConfigEntry(domain="music_assistant")
    m.entry.add_to_hass(hass)
    m.providers = []
    m.entry.runtime_data = types.SimpleNamespace(mass=types.SimpleNamespace(server_info=types.SimpleNamespace(onboard_done=True), providers=m.providers))
    m.entry.mock_state(hass, ConfigEntryState.LOADED)
    monkeypatch.setattr(S, "HILJAA_S", 0.2)
    hass.data[S.KYTKIN] = True
    yield m
    s = hass.data.get(S.AVAIN)
    if s is not None:
        await s.pysayta()
    for y in m.yhteydet:
        if y is not None:
            y.abort()                                                  # auki jäänyt yhteys kaataa väitteen, ei jumita purkua
    m.entry.mock_state(hass, ConfigEntryState.NOT_LOADED)          # tynkää ei pureta oikealla integraatiolla


def lupa(toiminto="spotify_aloita", **k):
    """Palvelimen osuus: aika palvelimen kellosta ja uusi kertakäyttöinen tunniste."""
    return {"vahvistettu": True, "vahvistettu_aika": int(time.time()), "vahvistus_id": f"{toiminto}:{uuid.uuid4().hex}", **k}


@pytest.fixture
def h(hass):
    return hallinta.Hallinta(hass)


async def tee(h, nimi, **tiedot):
    ok, t = await h.suorita(nimi, tiedot)
    return t["spotify"] if ok and "spotify" in t else (t if ok else t["syy"])


async def odota(h, vaihe=None, tila="kaynnissa"):
    for _ in range(200):
        t = await tee(h, "spotify_tila")
        if t["tila"] == tila and t["vaihe"] == vaihe:
            return t
        await asyncio.sleep(0.01)
    raise AssertionError(t)


def salaa(t, avain=KEY, liitos=FLOW):
    """Sovelluksen osuus docs/SPOTIFY-LIITOS.md:n mukaan."""
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    oma, koti = X25519PrivateKey.generate(), PV._unb64(t["avain_julkinen"], 32)
    julkinen = oma.public_key().public_bytes_raw()
    k = PV._avain(oma, koti, julkinen + koti, b"klevra-spotify-avain-v1|" + liitos.encode())
    return {"julkinen": PV._b64(julkinen), "sinetti": PV._b64(b"n" * 12 + AESGCM(k).encrypt(b"n" * 12, avain.encode(), None))}


async def avaimeen(h, ma):
    await tee(h, "spotify_aloita", **lupa())
    await odota(h, "kirjautuminen")
    await ma.askel("progress", "working")
    await ma.lomake("playback_backend")
    await odota(h, "lupa")
    await tee(h, "spotify_jatka", liitos=FLOW, lupa=True)
    return await odota(h, "avain")


async def test_koko_polku(hass, h, ma, caplog):
    caplog.set_level(logging.DEBUG)
    t = await tee(h, "spotify_aloita", **lupa())
    assert (t["tila"], t["liitos"], t["vaihe"], t["osoite"]) == ("kaynnissa", FLOW, "kirjautuminen", OSOITE) and t["paattyy"] > time.time()
    assert ma.istunnot == [("Bearer supertunnus", {"user_id": "omistaja"})]
    assert "spotify_liitos" in autopaivitys.esteet(hass)
    assert (await tee(h, "spotify_aloita"))["liitos"] == FLOW and len(ma.istunnot) == 1          # toinen painallus: sama liitos
    await ma.askel("progress", "working")
    assert (await odota(h, "tyostaa"))["osoite"] is None
    await ma.lomake("playback_backend")
    await odota(h, "lupa")
    assert await tee(h, "spotify_jatka", liitos=FLOW) == "vahvistus_tarvitaan"
    assert await tee(h, "spotify_jatka", liitos=FLOW, syote={}) == "vaara_vaihe"
    await tee(h, "spotify_jatka", liitos=FLOW, lupa=True)
    t = await odota(h, "avain")
    assert t["huomautus"] is None
    await tee(h, "spotify_jatka", liitos=FLOW, syote=salaa(t))
    t = await odota(h, "paritus")
    assert hass.data[S.AVAIN]._pari is None                                                            # kertakäyttöinen
    assert t["laite"] == "Music Assistant Pairing" and t["avain_julkinen"] is None and t["paattyy"] > time.time()
    await ma.lomake("developer_optin")
    t = await odota(h, None, "valmis")
    assert t["syy"] is None
    await asyncio.sleep(0.05)
    assert ma.lahetetyt("config/flows/submit") == [{"flow_id": FLOW, "values": v} for v in (
        {"playback_backend": "soloist"}, {"soloist_download_consent": True}, {"soloist_api_key": KEY}, {"use_developer_key": False})]
    assert ma.auki == 0 and not ma.lahetetyt("config/flows/abort") and not autopaivitys.esteet(hass)
    assert {k for k, _a in ma.komennot} <= {"config/providers", "config/providers/setup", "config/flows/submit", "config/flows/get"}
    # 🔴 Avain, istunto, ingress-tunnus ja osoite eivät jää lokiin, tilaan eivätkä olioon.
    s = hass.data[S.AVAIN]
    omat = " ".join(r.getMessage() for r in caplog.records if r.name.startswith("custom_components"))
    for salaisuus in (KEY, ISTUNTO, INGRESS, OSOITE):
        assert salaisuus not in omat and salaisuus not in repr(vars(s)) and salaisuus not in json.dumps(t)
    assert s._pari is None and s._yhteys is None


@pytest.mark.parametrize("teksti,koodi", [
    ("This does not look like a complete API key. Copy the entire key from the Spotify page and paste it again.", "avain_lyhyt"),
    ("Music Assistant Pairing wasn't selected in the Spotify app in time. Try again.", "paritus_ei_valmis"),
    ("Pairing with Spotify didn't work. Check that the API key is complete and try again.", "paritus_epaonnistui"),
    ("Music Assistant was paired from a Spotify app signed in to a different account than the one you connected.", "eri_tili"),
    ("The Spotify Soloist app could not be downloaded from Spotify. Check the server's internet connection and try again.", "lataus_epaonnistui"),
    ("Jotain muuta: " + KEY, "muu")])
async def test_avain_uudelleen(h, ma, teksti, koodi):
    eka = await avaimeen(h, ma)
    await tee(h, "spotify_jatka", liitos=FLOW, syote=salaa(eka))
    await odota(h, "paritus")
    await ma.lomake("soloist_api_key", base=teksti)
    t = await odota(h, "avain")
    assert t["huomautus"] == koodi and t["avain_julkinen"] != eka["avain_julkinen"]
    assert await tee(h, "spotify_jatka", liitos=FLOW, syote=salaa(eka)) == "avain_ei_kelpaa"         # vanhalla avaimella salattu
    assert (await tee(h, "spotify_jatka", liitos=FLOW, syote=salaa(t)))["tila"] == "kaynnissa"


async def test_kelvoton_avain_ei_lahde(h, ma):
    t = await avaimeen(h, ma)
    for syote in (salaa(t, "lyhyt"), salaa(t, "väli lyönti ja ääkkönen"), salaa(t, liitos="f" * 32), {"julkinen": "x", "sinetti": "y"}, KEY, {}):
        assert await tee(h, "spotify_jatka", liitos=FLOW, syote=syote) == "avain_ei_kelpaa"
    assert (await tee(h, "spotify_tila"))["avain_julkinen"] == t["avain_julkinen"]                    # sama vaihe jatkuu
    assert len(ma.lahetetyt("config/flows/submit")) == 2


async def test_sama_painallus_kahdesti(h, ma):
    t = await avaimeen(h, ma)
    s = salaa(t)
    a, b = await asyncio.gather(tee(h, "spotify_jatka", liitos=FLOW, syote=s), tee(h, "spotify_jatka", liitos=FLOW, syote=s))
    assert b == "vaara_vaihe" and len(ma.lahetetyt("config/flows/submit")) == 3 and a["tila"] == "kaynnissa"


@pytest.mark.parametrize("laji,kentat,syy", [
    ("abort", {"reason": "A Spotify Premium account is required to use Spotify within Music Assistant."}, "premium_vaaditaan"),
    ("abort", {"reason": "This Spotify account is already set up in Music Assistant."}, "tili_jo_liitetty"),
    ("abort", {"reason": "timed_out"}, "aikaraja"), ("abort", {"reason": "replaced"}, "peruttu"),
    ("abort", {"reason": "Failed to get access token: salainen"}, "ma_virhe"),
    ("form", {"step_id": "uusi_kysymys"}, "tuntematon_vaihe"), ("external", {"step_id": "authenticate", "url": "https://accounts.spotify.com.paha.example/authorize?"}, "tuntematon_vaihe"),
    ("form", {"step_id": "playback_backend", "errors": {"base": "Spotify Soloist is not available for this system."}}, "soloist_ei_tueta")])
async def test_paattyy_syyhyn(h, ma, laji, kentat, syy):
    await tee(h, "spotify_aloita", **lupa())
    await ma.askel(laji, kentat.pop("step_id", "abort"), **kentat)
    t = await odota(h, None, "virhe")
    await asyncio.sleep(0.05)
    assert t["syy"] == syy and t["osoite"] is None and ma.auki == 0
    assert len(ma.lahetetyt("config/flows/abort")) == (0 if laji == "abort" else 1)                   # kesken jäänyt perutaan Music Assistantissa
    assert (await tee(h, "spotify_aloita", **lupa()))["tila"] == "kaynnissa"                          # uusi yritys


async def test_viimeinen_vaihe_ei_onnistu(h, ma):
    """Music Assistant käynnistää Spotifyn viimeisen vaiheen tallennuksessa. Virhe palauttaa saman lomakkeen: ei silmukkaa, liitos päättyy."""
    await tee(h, "spotify_aloita", **lupa())
    ma.jatko["developer_optin"] = lambda a: ma.lomake("developer_optin", base="Lataus ei onnistunut: " + KEY)
    await ma.lomake("developer_optin")
    t = await odota(h, None, "virhe")
    assert t["syy"] == "ma_virhe" and KEY not in json.dumps(t) and len(ma.lahetetyt("config/flows/submit")) == 1


async def test_kytkin_tulee_havaintovastauksesta(hass, ma, palvelin, monkeypatch):
    from conftest import UUSI, Vastaus
    from test_kaksi_merkintaa import merkinta

    del hass.data[S.KYTKIN]
    lisa = {}
    oma = Vastaus.json

    async def vastaus(self):
        return {**await oma(self), **lisa, "seuraava_s": 1}
    monkeypatch.setattr(Vastaus, "json", vastaus)
    e = merkinta(hass, UUSI)
    assert await hass.config_entries.async_setup(e.entry_id)

    async def odota_kytkin(arvo):
        for _ in range(400):
            if hass.data.get(S.KYTKIN) is arvo:
                return
            await asyncio.sleep(0.01)
        raise AssertionError(hass.data.get(S.KYTKIN))
    await asyncio.sleep(0.3)
    assert S.KYTKIN not in hass.data and S.AVAIN not in hass.data        # oletus pois
    lisa["spotify_liitos"] = True
    await odota_kytkin(True)
    lisa.clear()
    await odota_kytkin(False)


async def test_peru_ja_kytkin_sulkevat(hass, h, ma):
    await tee(h, "spotify_aloita", **lupa())
    assert await tee(h, "spotify_peru", liitos="f" * 32) == "liitosta_ei_ole"
    t = await tee(h, "spotify_peru", liitos=FLOW)
    await asyncio.sleep(0.05)
    assert (t["tila"], t["syy"], ma.auki) == ("virhe", "peruttu", 0) and ma.lahetetyt("config/flows/abort") == [{"flow_id": FLOW}]
    await tee(h, "spotify_aloita", **lupa())
    S.aseta_kytkin(hass, True)                                   # jokainen havaintovastaus: ei saa katkaista
    assert (await tee(h, "spotify_tila"))["tila"] == "kaynnissa"
    S.aseta_kytkin(hass, None)
    await asyncio.sleep(0.05)
    assert ma.auki == 0 and len(ma.lahetetyt("config/flows/abort")) == 2 and await tee(h, "spotify_tila") == "ei_kaytossa"


async def test_yhteys_katkeaa_ja_aikaraja(h, ma, monkeypatch):
    await tee(h, "spotify_aloita", **lupa())
    await ma.ws.close()
    assert (await odota(h, None, "virhe"))["syy"] == "yhteys_katkesi"
    monkeypatch.setattr(S, "KOKO_S", 0.1)
    await tee(h, "spotify_aloita", **lupa())
    assert (await odota(h, None, "virhe"))["syy"] == "aikaraja"
    await asyncio.sleep(0.05)
    assert ma.auki == 0


async def test_kadonnut_tapahtuma_kysytaan(h, ma):
    await tee(h, "spotify_aloita", **lupa())
    ma.tapahtumat = False
    await ma.lomake("soloist_terms")
    await odota(h, "lupa")
    n = len(ma.lahetetyt("config/flows/submit"))
    await asyncio.sleep(0.5)                                                                           # sama vaihe kysytään uudelleen, mutta mitään ei lähetetä
    assert (await tee(h, "spotify_tila"))["vaihe"] == "lupa" and len(ma.lahetetyt("config/flows/submit")) == n == 0


async def test_avain_ei_vaihdu_kysyttaessa(h, ma):
    """Käyttäjä hakee avainta minuutteja. Hiljaisuuden aikana kysytty sama vaihe ei saa vaihtaa salausavainta."""
    t = await avaimeen(h, ma)
    await asyncio.sleep(0.5)
    assert ma.lahetetyt("config/flows/get") and (await tee(h, "spotify_tila"))["avain_julkinen"] == t["avain_julkinen"]


async def test_automaattinen_vaihe_vain_kerran(h, ma):
    await tee(h, "spotify_aloita", **lupa())
    ma.jatko["playback_backend"] = lambda a: ma.askel("form", "playback_backend", expires_at=time.time())
    await ma.lomake("playback_backend")
    await asyncio.sleep(0.6)
    assert len(ma.lahetetyt("config/flows/submit")) == 1


@pytest.mark.parametrize("toiminto", ["spotify_aloita", "musiikki_kayttoonotto"])
async def test_istuntoa_ei_ilman_ehtoja(hass, h, ma, toiminto):
    nyt, muu = time.time(), {"spotify_aloita": "musiikki_kayttoonotto", "musiikki_kayttoonotto": "spotify_aloita"}[toiminto]
    ok = lupa(toiminto)
    tarvitaan = [{}, {"vahvistettu": True}, *({**ok, "vahvistettu": x} for x in ("true", 1, None)),
                 *({**ok, "vahvistettu_aika": x} for x in (True, None, "1", 0, -5, 10 ** 400, 10 ** 12, float("nan"), float("inf"))),
                 *({**ok, "vahvistus_id": x} for x in (None, 5, "", "f" * 32, lupa(muu)["vahvistus_id"], ok["vahvistus_id"] + "\n", ok["vahvistus_id"][:-1], ok["vahvistus_id"].upper()))]
    for tiedot, syy in [(x, "vahvistus_tarvitaan") for x in tarvitaan] + [({**ok, "vahvistettu_aika": nyt - 125}, "vahvistus_vanhentunut"), ({**ok, "vahvistettu_aika": nyt + 60}, "vahvistus_vanhentunut")]:
        assert await tee(h, toiminto, **tiedot) == syy
    hass.data[S.KYTKIN] = False
    assert await tee(h, toiminto, **lupa(toiminto)) == "ei_kaytossa"
    del hass.data[S.KYTKIN]
    assert await tee(h, toiminto, **lupa(toiminto)) == "ei_kaytossa"
    hass.data[S.KYTKIN] = True
    assert await tee(hallinta.Hallinta(hass, rajattu=lambda: True), toiminto, **lupa(toiminto)) == "vain_omistaja"
    assert ma.istunnot == []
    sama = lupa(toiminto)
    await tee(h, toiminto, **sama)
    if toiminto == "spotify_aloita":
        await tee(h, "spotify_peru", liitos=FLOW)
    assert await tee(h, toiminto, **sama) == "vahvistus_vanhentunut" and len(ma.istunnot) == 1


async def test_kaksi_painallusta_samassa_sekunnissa(h, ma):
    """Eri painallukset kelpaavat, sama vain kerran, vaikka se tulisi kahdesti yhtä aikaa."""
    aika, sama = int(time.time()), lupa()
    a, b = await asyncio.gather(tee(h, "spotify_aloita", **sama), tee(h, "spotify_aloita", **sama))
    assert sorted(isinstance(x, dict) for x in (a, b)) == [False, True] and "vahvistus_vanhentunut" in (a, b) and len(ma.istunnot) == 1
    await tee(h, "spotify_peru", liitos=FLOW)
    assert (await tee(h, "spotify_aloita", **lupa(vahvistettu_aika=aika)))["tila"] == "kaynnissa"


async def test_kaytetty_vahvistus_muistetaan_uudelleenkaynnistyksen_yli(hass, h, ma, hass_storage):
    sama = lupa()
    await tee(h, "spotify_aloita", **sama)
    levy = hass_storage[S.VARASTO]["data"]
    assert list(levy) == [sama["vahvistus_id"]]
    hass_storage[S.VARASTO]["data"] = {**levy, "vanha": time.time() - S.MUISTI_S - 5}
    await S.pysayta(hass)
    hass.data[S.KYTKIN] = True                                         # uusi prosessi: olio syntyy uudelleen, levy säilyy
    n = len(ma.istunnot)
    assert await tee(h, "spotify_aloita", **sama) == "vahvistus_vanhentunut" and len(ma.istunnot) == n
    assert (await tee(h, "spotify_aloita", **lupa()))["tila"] == "kaynnissa"
    levy = hass_storage[S.VARASTO]["data"]
    assert sama["vahvistus_id"] in levy and "vanha" not in levy and len(levy) == 2 and S.MUISTI_S > S.VAHVISTUS_S + S.KELLOERO_S


async def test_kayttoa_ei_voi_kirjata(h, ma, monkeypatch):
    from homeassistant.helpers.storage import Store

    async def rikki(*_a):
        raise OSError("levy täynnä")
    monkeypatch.setattr(Store, "async_save", rikki)
    assert await tee(h, "spotify_aloita", **lupa()) == "vahvistus_tarvitaan" and ma.istunnot == []


async def test_kayttoa_ei_voi_kirjata_ja_home_assistant_vaikenee(h, ma, monkeypatch):
    """Levyvirhe, jonka Home Assistant ottaa itse kiinni ja vain kirjaa lokiin: työtä ei silti aloiteta."""
    from homeassistant.helpers.storage import Store
    from homeassistant.util.file import WriteError

    async def kaatuu(*_a):
        raise WriteError
    with monkeypatch.context() as mp:
        mp.setattr(Store, "_async_write_data", kaatuu)
        assert await tee(h, "spotify_aloita", **lupa()) == "vahvistus_tarvitaan" and ma.istunnot == []


async def test_kaksi_eri_vahvistusta_yhta_aikaa(hass, h, ma, monkeypatch):
    """Eri kaistojen vahvistukset samalla hetkellä: kumpikin kelpaa ja kumpikin jää levylle."""
    from homeassistant.helpers.storage import Store

    await tee(h, "spotify_tila")
    s, aito = S.Spotify(hass), Store.async_load

    async def hidas(self):
        await asyncio.sleep(0.02)                                      # toinen ehtii kirjata ennen takaisinlukua
        return await aito(self)
    a, b = lupa("spotify_aloita"), lupa("musiikki_synkkaa")
    with monkeypatch.context() as mp:
        mp.setattr(Store, "async_load", hidas)
        await asyncio.gather(s._vahvistus("spotify_aloita", a), s._vahvistus("musiikki_synkkaa", b))
    assert {a["vahvistus_id"], b["vahvistus_id"]} <= set(await Store(hass, 1, S.VARASTO).async_load())


@pytest.mark.parametrize("takaisin", [False, True])
@pytest.mark.parametrize("toiminto", ["spotify_aloita", "musiikki_kayttoonotto"])
@pytest.mark.parametrize("kohta", ["levy", "osoite", "istunto", "tervehdys", "komento"])
async def test_kytkin_pois_kesken_avauksen(hass, h, ma, monkeypatch, kohta, toiminto, takaisin):
    """Kytkin sammuu odotuksen aikana, ja ehkä palaa heti. Seuraavaa pyyntöä ei lähde, yhteys sulkeutuu eikä liitosta synny."""
    liitot = []

    async def liita(_h, c=None):
        liitot.append(1)
    monkeypatch.setattr(musiikki, "liita", liita)
    ma.onboard = False

    def pois():
        S.aseta_kytkin(hass, None)
        if takaisin:
            S.aseta_kytkin(hass, True)

    def kesken(olio, nimi):
        oikea = getattr(olio, nimi)

        async def f(*a, **k):
            t = await oikea(*a, **k)
            pois()
            return t
        monkeypatch.setattr(olio, nimi, f)
    if kohta == "levy":
        from homeassistant.helpers.storage import Store
        kesken(Store, "async_save")
    elif kohta == "osoite":
        kesken(ma.c.addons, "addon_info")
    else:
        ma.koukku["config/providers/setup" if (kohta, toiminto) == ("komento", "spotify_aloita") else kohta] = pois
    assert await tee(h, toiminto, **lupa(toiminto)) == "ei_kaytossa"
    await asyncio.sleep(0.05)
    maara = {"levy": (0, 0), "osoite": (0, 0), "istunto": (1, 0), "tervehdys": (1, 1), "komento": (1, 1)}[kohta]
    assert (len(ma.istunnot), len(ma.yhteydet)) == maara and ma.auki == 0 and liitot == []
    kaikki = ["config/providers", "config/providers/setup", "config/flows/abort"] if toiminto == "spotify_aloita" else ["config/onboard_complete"]
    assert [k for k, _a in ma.komennot] == ([] if kohta != "komento" else kaikki)
    assert not hass.data[S.AVAIN].kesken


@pytest.mark.parametrize("toiminto", ["spotify_aloita", "spotify_uudelleen"])
async def test_kytkin_pois_lahteiden_luvun_aikana(hass, h, ma, toiminto):
    ma.lahteet = [RIKKI] if toiminto == "spotify_uudelleen" else []
    ma.koukku["config/providers"] = lambda: S.aseta_kytkin(hass, None)
    assert await tee(h, toiminto, **lupa(toiminto)) == "ei_kaytossa"
    await asyncio.sleep(0.05)
    assert [k for k, _a in ma.komennot] == ["config/providers"] and ma.auki == 0


async def test_kytkin_pois_estaa_jatkon_heti(hass, h, ma):
    t = await avaimeen(h, ma)
    n = len(ma.lahetetyt("config/flows/submit"))
    S.aseta_kytkin(hass, None)
    assert await tee(h, "spotify_jatka", liitos=FLOW, syote=salaa(t)) == "ei_kaytossa"
    await asyncio.sleep(0.05)
    assert len(ma.lahetetyt("config/flows/submit")) == n and ma.auki == 0


async def test_kytkin_pois_ennen_kuin_peruutus_ehtii(hass, h, ma, monkeypatch):
    """Music Assistantin seuraava vaihe tulee kytkimen sammumisen ja taustalla kulkevan peruutuksen välissä: automaattinen vastaus ei lähde."""
    oikea = S.Spotify._lopeta

    async def hidas(self, syy):
        await asyncio.sleep(0.3)
        await oikea(self, syy)
    await tee(h, "spotify_aloita", **lupa())
    monkeypatch.setattr(S.Spotify, "_lopeta", hidas)
    S.aseta_kytkin(hass, None)
    await ma.lomake("playback_backend")
    await asyncio.sleep(0.1)
    s = hass.data[S.AVAIN]
    assert (s.tila_, s.syy) == ("virhe", "peruttu") and not ma.lahetetyt("config/flows/submit") and len(ma.lahetetyt("config/flows/abort")) == 1 and ma.auki == 0


async def test_toinen_peruutus_ei_katkaise_sulkemista(hass, h, ma, monkeypatch):
    oikea = S.MaYhteys.sulje

    async def hidas(self):
        await asyncio.sleep(0.2)
        await oikea(self)
    monkeypatch.setattr(S.MaYhteys, "sulje", hidas)
    await tee(h, "spotify_aloita", **lupa())
    peru = asyncio.ensure_future(tee(h, "spotify_peru", liitos=FLOW))
    await asyncio.sleep(0.1)
    await S.pysayta(hass)
    await peru
    await asyncio.sleep(0.05)
    assert ma.auki == 0


async def test_kytkimen_sulku_ei_viivyta(hass, h, ma, palvelin, monkeypatch):
    """Music Assistant ei vastaa peruutukseen. Havaintovastauksen komennot ja tehtävät ajetaan silti heti."""
    from conftest import UUSI
    from test_kaksi_merkintaa import merkinta

    e = merkinta(hass, UUSI)
    assert await hass.config_entries.async_setup(e.entry_id)
    silta = hass.data["klevra"][e.entry_id]
    hass.data[S.KYTKIN] = True
    await tee(h, "spotify_aloita", **lupa())
    ma.hiljaa.add("config/flows/abort")
    ajettu = []

    async def jaa(x):
        ajettu.append((x, ma.auki))
    monkeypatch.setattr(silta._jako, "jaa", jaa)
    alku = time.monotonic()
    await silta._kasittele({"hallinta": [{"toiminto": "palohaly_kuittaa"}]})
    assert ajettu and time.monotonic() - alku < 1 and ma.auki == 1
    assert await tee(h, "spotify_tila") == "ei_kaytossa"
    await silta._kasittele({"hallinta": []})                              # seuraava vastaus ei katkaise siivousta
    await asyncio.wait_for(hass.data[S.AVAIN]._sulku, 10)
    await asyncio.sleep(0.05)
    assert ma.auki == 0 and len(ma.lahetetyt("config/flows/abort")) == 1


@pytest.mark.parametrize("vaihe", ["liitos", "aloitus", "kayttoonotto"])
async def test_purku_sulkee(hass, h, ma, vaihe):
    from custom_components.klevra import yksimerkinta

    tyo = None
    if vaihe == "liitos":
        await tee(h, "spotify_aloita", **lupa())
    else:
        ma.onboard = False
        toiminto, komento = ("spotify_aloita", "config/providers/setup") if vaihe == "aloitus" else ("musiikki_kayttoonotto", "config/onboard_complete")
        ma.hiljaa.add(komento)
        tyo = asyncio.ensure_future(tee(h, toiminto, **lupa(toiminto)))
        while not ma.komennot:
            await asyncio.sleep(0.01)
    vanha = hass.data[S.AVAIN]
    await asyncio.wait_for(yksimerkinta.pura_hallinnat(hass), 5)
    if tyo is not None:
        assert isinstance(await asyncio.wait_for(tyo, 2), str)
    await asyncio.sleep(0.05)
    assert ma.auki == 0 and S.AVAIN not in hass.data and S.KYTKIN not in hass.data and not vanha.kesken and vanha._pari is None
    assert len(ma.lahetetyt("config/flows/abort")) == (1 if vaihe == "liitos" else 0)
    hass.data[S.KYTKIN] = True                                          # uusi merkintä sai kytkimen: vanha olio ei silti herää
    with pytest.raises(S.SpotifyVirhe, match="ei_kaytossa"):
        await vanha.aloita(lupa())


async def test_omistaja_vaaditaan(hass, h, ma):
    ma.kayttaja.credentials[:] = [Credentials(auth_provider_type="trusted_networks", auth_provider_id=None, data={"username": "koe"})]
    assert await tee(h, "spotify_aloita", **lupa()) == "omistajalla_ei_tunnusta"
    ma.kayttaja.is_active = False
    assert await tee(h, "spotify_aloita", **lupa()) == "omistaja_puuttuu" and ma.istunnot == []


async def test_olemassa_olevaa_ei_kosketa(h, ma):
    ma.providers.append(types.SimpleNamespace(domain="spotify"))
    assert await tee(h, "spotify_aloita", **lupa()) == "spotify_jo_liitetty"
    ma.providers.clear()
    ma.entry.runtime_data.mass.server_info.onboard_done = False
    assert await tee(h, "spotify_aloita", **lupa()) == "musiikki_ei_valmis"
    ma.entry.runtime_data = None
    assert await tee(h, "spotify_aloita", **lupa()) == "musiikki_ei_valmis" and ma.istunnot == []


@pytest.mark.parametrize("koodi,syy", [(20, "ma_kirjautuminen_estetty"), (22, "ei_oikeutta"), (12, "ma_versio_ei_tuettu"), (999, "ma_virhe")])
async def test_music_assistant_kieltaytyy(h, ma, koodi, syy):
    ma.virhe["config/providers/setup"] = koodi
    ok, t = await h.suorita("spotify_aloita", lupa())
    await asyncio.sleep(0.05)
    assert not ok and t["syy"] == syy and "Salainen" not in json.dumps(t) and ma.auki == 0


async def test_vanha_ja_vastaamaton(hass, h, ma, monkeypatch, caplog):
    ma.versio = "2.10.4"
    assert await tee(h, "spotify_aloita", **lupa()) == "ma_versio_ei_tuettu"
    ma.versio = "2.11.2"
    ma.hiljaa.add("config/providers/setup")
    monkeypatch.setattr(S.MaYhteys.komento, "__defaults__", (None, 0.1))
    assert await tee(h, "spotify_aloita", **lupa()) == "ma_ei_vastaa"
    await asyncio.sleep(0.05)
    assert ma.auki == 0
    hass.data["hassio"].base_url = "http://127.0.0.1:1"
    monkeypatch.setenv("SUPERVISOR", "127.0.0.1:1")
    assert await tee(h, "spotify_aloita", **lupa()) == "ma_ei_vastaa"
    assert INGRESS not in " ".join(r.getMessage() for r in caplog.records if "klevra" in r.name)


RIKKI = {"instance_id": "spotify--vanha", "domain": "spotify", "enabled": True, "status": "auth_required", "last_error": {"error_code": 6, "message": "x"}}
EHJA = {"instance_id": "spotify--ehja", "domain": "spotify", "enabled": True, "status": "loaded", "last_error": None}


async def test_uudelleenmaaritys(hass, h, ma):
    """Rikkinäinen lähde: uutta ei lisätä rinnalle, vaan sama lähde käy samat vaiheet Soloistilla."""
    ma.lahteet = [RIKKI, EHJA]
    assert await tee(h, "spotify_aloita", **lupa()) == "spotify_uudelleen_tarvitaan" and not ma.lahetetyt("config/providers/setup")
    assert await tee(h, "spotify_uudelleen", **lupa()) == "vahvistus_tarvitaan"          # toisen toiminnon vahvistus ei kelpaa
    ma.providers.append(types.SimpleNamespace(domain="spotify"))                        # ehjä tili ei estä rikkinäisen korjausta
    t = await tee(h, "spotify_uudelleen", **lupa("spotify_uudelleen"))
    assert ma.lahetetyt("config/providers/reconfigure") == [{"instance_id": "spotify--vanha"}] and t["tila"] == "kaynnissa"
    await odota(h, "kirjautuminen")
    await ma.lomake("playback_backend")
    t = await odota(h, "lupa")
    ma.jatko["soloist_terms"] = lambda a: ma.lomake("soloist_repair")
    await tee(h, "spotify_jatka", liitos=t["liitos"], lupa=True)
    t = await odota(h, "avain")                                                         # vanha paritus korvataan ilman lisäkysymystä
    await tee(h, "spotify_jatka", liitos=t["liitos"], syote=salaa(t))
    await odota(h, "paritus")
    await ma.lomake("developer_optin")
    await odota(h, None, "valmis")
    assert {"playback_backend": "soloist"} in [a["values"] for a in ma.lahetetyt("config/flows/submit")]


@pytest.mark.parametrize("lahteet,syy", [([], "spotify_puuttuu"), ([{**RIKKI, "enabled": False}], "spotify_puuttuu"), ([RIKKI, {**RIKKI, "instance_id": "spotify--b"}], "spotify_useita"),
                                         ([EHJA, {**EHJA, "instance_id": "spotify--b"}], "spotify_useita"), ([{**RIKKI, "domain": "tidal"}], "spotify_puuttuu")])
async def test_uudelleenmaaritys_ei_arvaa(h, ma, lahteet, syy):
    ma.lahteet = lahteet
    assert await tee(h, "spotify_uudelleen", **lupa("spotify_uudelleen")) == syy and not ma.lahetetyt("config/providers/reconfigure")
    await asyncio.sleep(0.05)
    assert ma.auki == 0


async def test_oma_kehittajaavain_sailyy(h, ma):
    ma.lahteet = [EHJA]
    await tee(h, "spotify_uudelleen", **lupa("spotify_uudelleen"))
    await odota(h, "kirjautuminen")
    await ma.askel("form", "developer_optin", entries=[{"key": "use_developer_key", "value": True}])
    assert (await odota(h, None, "virhe"))["syy"] == "oma_kehittajaavain" and not ma.lahetetyt("config/flows/submit")


@pytest.mark.parametrize("rivi,liitetty,toiminto", [(RIKKI, False, "spotify_uudelleen"), (EHJA, True, None), (None, False, "spotify_aloita"), ({**EHJA, "enabled": False}, False, None)])
async def test_rikkinainen_lahde_ei_ole_liitetty(h, ma, rivi, liitetty, toiminto):
    async def kysy(komento, **_t):
        assert komento == "config/providers"
        return [rivi] if rivi else []
    ma.entry.runtime_data.mass.send_command = kysy
    ma.providers.append(types.SimpleNamespace(domain="spotify", available=True))        # integraatio näyttää lähteen yhä
    t = (await h.suorita("musiikki_tila", {}))[1]["musiikki"]
    assert (t["spotify"], t["spotify_toiminto"], t["vaihe"]) == (liitetty, toiminto, "valmis" if liitetty else "spotify")
    ma.providers[-1].available = False
    ma.entry.runtime_data.mass.send_command = None
    assert (await h.suorita("musiikki_tila", {}))[1]["musiikki"]["spotify"] is False


async def test_kayttoonotto(hass, h, ma, monkeypatch):
    liitot = []

    async def liita(_h, c=None):
        liitot.append(ma.auki)
    monkeypatch.setattr(musiikki, "liita", liita)
    ma.onboard = False
    assert await tee(h, "musiikki_kayttoonotto", **lupa("musiikki_kayttoonotto")) == {"kayttoonotto": "valmis"}
    await asyncio.sleep(0.05)
    assert ma.komennot == [("config/onboard_complete", {})] and ma.auki == 0 and len(liitot) == 1
    assert await tee(h, "musiikki_kayttoonotto", **lupa("musiikki_kayttoonotto")) == {"kayttoonotto": "jo_valmis"} and len(ma.komennot) == 1
    ma.onboard, ma.virhe = False, {"config/onboard_complete": 3}
    assert await tee(h, "musiikki_kayttoonotto", **lupa("musiikki_kayttoonotto")) == {"kayttoonotto": "jo_valmis"}
    ma.virhe = {"config/onboard_complete": 20}
    assert await tee(h, "musiikki_kayttoonotto", **lupa("musiikki_kayttoonotto")) == "ma_kirjautuminen_estetty" and ma.auki <= 1

    async def ei(_c):
        return True, "stopped"
    n = len(ma.istunnot)
    monkeypatch.setattr(musiikki, "_sovellus", ei)
    assert await tee(h, "musiikki_kayttoonotto", **lupa("musiikki_kayttoonotto")) == "musiikki_ei_valmis" and len(ma.istunnot) == n
