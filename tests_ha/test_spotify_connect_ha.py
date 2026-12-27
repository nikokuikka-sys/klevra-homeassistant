"""📱 Klevran kaiuttimet Spotify-sovelluksen laitelistaan ja soiton siirtyminen puhelimeen. Tynkien vaiheet ovat Music Assistant 2.11.2:sta
(providers/spotify_connect/setup_flow.py), jota vastaan sama polku on ajettu."""
import asyncio
import types

import pytest
from homeassistant.helpers import entity_registry as er

from custom_components.klevra import kaiuttimet, musiikki, soittosyy as SY, spotify as S
from test_soittosyy_ha import LISTA, koti, valmis  # noqa: F401
from test_spotify_ha import CFLOW, FLOW, avaimeen, h, lupa, ma, odota, salaa, tee  # noqa: F401

RIVI = {"domain": "spotify_connect", "instance_id": "spotify_connect", "enabled": True, "status": "loaded"}


@pytest.fixture
async def liitetty(hass, ma, monkeypatch):  # noqa: F811
    """Spotify on liitetty ja Klevralla on yksi kaiutin Music Assistantissa."""
    ma.providers.append(types.SimpleNamespace(domain="spotify"))
    ma.omat, ma.lahde = ["p1"], [{"domain": "spotify", "enabled": True, "status": "loaded"}]

    async def kysy(komento, **t):
        if komento == "config/providers":
            return ma.connect if t["provider_domain"] == "spotify_connect" else ma.lahde
        assert (komento, t) == ("config/providers/get_value", {"instance_id": "spotify_connect", "key": "connected_players"})
        return ma.valitut
    ma.entry.runtime_data.mass.send_command = kysy
    monkeypatch.setattr(S, "klevran_soittimet", lambda _h: list(ma.omat))
    monkeypatch.setattr(S, "KAIUTIN_VALI_S", 0.02)
    return ma


async def loppu(h):  # noqa: F811
    for _ in range(300):
        t = await tee(h, "spotify_tila")
        if t["tila"] != "kaynnissa":
            return t
        await asyncio.sleep(0.01)
    raise AssertionError(t)


async def tila(h):  # noqa: F811
    m = (await h.suorita("musiikki_tila", {}))[1]["musiikki"]
    return m["spotify_connect"], m["spotify_connect_toiminto"]


async def test_lisays_napista(hass, h, liitetty):  # noqa: F811
    ma = liitetty  # noqa: F811
    assert await tila(h) == ({"tila": "puuttuu", "kaiuttimia": 0, "puuttuu": 1}, "spotify_connect")
    assert await tee(h, "spotify_connect") == "vahvistus_tarvitaan" and await tee(h, "spotify_connect", **lupa("spotify_aloita")) == "vahvistus_tarvitaan"
    assert ma.istunnot == []
    await tee(h, "spotify_connect", **lupa("spotify_connect"))
    t = await loppu(h)
    assert (t["tila"], t["syy"], t["connect"]) == ("valmis", None, {"tila": "valmis", "kaiuttimia": 1, "syy": None})
    assert ma.lahetetyt("config/flows/submit") == [{"flow_id": CFLOW, "values": {"backend": "soloist"}}, {"flow_id": CFLOW, "values": {"connected_players": ["p1"]}}]
    assert not ma.lahetetyt("config/flows/abort") and await tila(h) == ({"tila": "kunnossa", "kaiuttimia": 1, "puuttuu": 0}, None)
    await asyncio.sleep(0.05)
    assert ma.auki == 0
    # Uusi painallus: valitut säilyvät, ja ilman puuttuvia mitään ei tallenneta (tallennus katkaisisi soiton).
    await tee(h, "spotify_connect", **lupa("spotify_connect"))
    await loppu(h)
    assert not ma.lahetetyt("config/providers/save") and len(ma.lahetetyt("config/providers/setup")) == 1
    ma.valitut, ma.omat = ["oma_televisio", "p1"], ["p1", "p2"]
    assert await tila(h) == ({"tila": "kunnossa", "kaiuttimia": 1, "puuttuu": 1}, "spotify_connect")
    await tee(h, "spotify_connect", **lupa("spotify_connect"))
    await loppu(h)
    assert ma.lahetetyt("config/providers/save") == [{"provider_domain": "spotify_connect", "instance_id": "spotify_connect", "values": {"connected_players": ["oma_televisio", "p1", "p2"]}}]


async def test_kytkin_pois_ei_mitaan(hass, h, liitetty):  # noqa: F811
    hass.data[S.KYTKIN] = False
    assert await tee(h, "spotify_connect", **lupa("spotify_connect")) == "ei_kaytossa"
    assert await tila(h) == (None, None) and liitetty.istunnot == [] and liitetty.komennot == []


@pytest.mark.parametrize("muutos,syy", [
    ({"avain_loytyy": False}, "connect_avain_puuttuu"), ({"omat": []}, "ei_kaiuttimia"), ({"tarjolla": ["muu"]}, "ei_kaiuttimia"),
    ({"connect": [{**RIVI, "enabled": False}]}, "connect_pois")])
async def test_syyt(hass, h, liitetty, muutos, syy):  # noqa: F811
    for k, v in muutos.items():
        setattr(liitetty, k, v)
    await tee(h, "spotify_connect", **lupa("spotify_connect"))
    t = await loppu(h)
    assert (t["tila"], t["syy"], t["connect"]["tila"]) == ("virhe", syy, "virhe") and not liitetty.lahetetyt("config/providers/save")
    await asyncio.sleep(0.05)
    kesken = bool(liitetty.lahetetyt("config/providers/setup"))
    assert bool(liitetty.lahetetyt("config/flows/abort")) is kesken and liitetty.auki == 0


async def test_lahde_ei_kaytettavissa(hass, h, liitetty):  # noqa: F811
    liitetty.lahde = [{"domain": "spotify", "status": "auth_required", "last_error": {"error_code": 6, "message": "x"}}]
    assert await tila(h) == (None, None) and await tee(h, "spotify_connect", **lupa("spotify_connect")) == "spotify_puuttuu" and liitetty.istunnot == []


@pytest.mark.parametrize("onnistuu", [True, False])
async def test_liitoksen_peraan_samalla_yhteydella(hass, h, ma, monkeypatch, onnistuu):  # noqa: F811
    monkeypatch.setattr(S, "klevran_soittimet", lambda _h: ["p1", "p2"])
    ma.avain_loytyy = onnistuu
    t = await avaimeen(h, ma)
    await tee(h, "spotify_jatka", liitos=FLOW, syote=salaa(t))
    await odota(h, "paritus")
    await ma.lomake("developer_optin")
    t = await odota(h, None, "valmis")
    # Lähde on liitetty, vaikka kaiuttimien lisäys epäonnistuisi.
    assert t["syy"] is None and t["connect"] == ({"tila": "valmis", "kaiuttimia": 2, "syy": None} if onnistuu
                                                else {"tila": "virhe", "kaiuttimia": 0, "syy": "connect_avain_puuttuu"})
    assert len(ma.istunnot) == 1 and ma.valitut == (["p1", "p2"] if onnistuu else [])


async def test_uusi_kaiutin_itsestaan(hass, h, liitetty):  # noqa: F811
    ma = liitetty  # noqa: F811
    ma.connect, ma.valitut = [RIVI], ["p1"]
    k = kaiuttimet.Kaiuttimet(hass)

    async def kutsu(metodi, polku, runko=None):
        return {"tehtava": {"id": "t", "laji": "liita", "tila": "kaynnissa"}}
    k._kutsu = kutsu
    k._loydot["l1"] = {"osoite": "x", "nahty": k._kello()}
    await k.liita({"loyto": "l1", "nimi": "Koe"})                              # ilman vahvistusta: vain kaiutin
    assert S.hae(hass)._kaiutintyo is None
    assert (await k.liita({"loyto": "l1", "nimi": "Koe", **lupa("spotify_aloita")}))["tehtava"]["id"] == "t"   # väärä vahvistus ei estä kaiutinta
    assert S.hae(hass)._kaiutintyo is None
    await k.liita({"loyto": "l1", "nimi": "Koe", **lupa("kaiutin_liita")})
    await asyncio.sleep(0.1)
    assert ma.istunnot == []                                                    # istunto vasta, kun kaiutin näkyy Music Assistantissa
    ma.omat.append("p2")
    for _ in range(100):
        await asyncio.sleep(0.01)
        if S.hae(hass)._kaiutintyo.done():
            break
    assert ma.valitut == ["p1", "p2"] and len(ma.istunnot) == 1 and ma.auki == 0 and S.hae(hass)._kaiutintyo.done()
    # Kytkin pois kesken odotuksen: ei istuntoa.
    await S.hae(hass).uusi_kaiutin(lupa("kaiutin_liita"))
    S.aseta_kytkin(hass, False)
    ma.omat.append("p3")
    await asyncio.sleep(0.1)
    assert len(ma.istunnot) == 1 and S.hae(hass)._kaiutintyo.done()


async def test_kaiuttimen_odotus_paattyy(hass, liitetty, monkeypatch):  # noqa: F811
    monkeypatch.setattr(S, "KAIUTIN_S", 0.1)
    await S.hae(hass).uusi_kaiutin(lupa("kaiutin_liita"))
    await asyncio.sleep(0.3)
    assert S.hae(hass)._kaiutintyo.done() and liitetty.istunnot == []


def siirto(teksti, ero=0.0, taso="INFO"):
    import datetime

    from homeassistant.util import dt as dt_util

    a = dt_util.now() + datetime.timedelta(seconds=ero)
    return f"{a:%Y-%m-%d %H:%M:%S}.{a.microsecond // 1000:03d} {taso} (MainThread) [music_assistant.Spotify] {teksti}\n"


@pytest.mark.parametrize("teksti,tila_,syy", [("Spotify plays elsewhere now, stopping queue x", "siirtyi", "spotify_siirtyi"),
                                              ("Spotify paused spotify:track:abc, stopping queue x", "tauolla", "spotify_tauko")])
async def test_puhelin_ottaa_soiton(hass, koti, ma, monkeypatch, teksti, tila_, syy):  # noqa: F811
    monkeypatch.setattr(SY, "LOKI_UUSINTA_S", 0.01)
    await koti.aja()
    await valmis(hass, koti, "soi")
    await asyncio.sleep(0.6)                                                    # seuranta-aika on ohi: soittoa seurataan silti
    ma.loki = siirto(teksti, -60)                                               # vanha siirto ei ole syy
    hass.states.async_set(koti.eid, "idle")
    await asyncio.sleep(0.2)
    assert koti.kuvaus()[0][1:] == ("soi", None)
    await koti.aja()
    await asyncio.sleep(0.6)
    ma.loki = siirto(teksti)
    hass.states.async_set(koti.eid, "idle")
    await valmis(hass, koti, tila_, syy)
    assert koti.silta.lahetetyt[-1][1]["syy"] == syy and SY.hae(hass).kuvaus()[0]["ika_s"] == 0


async def test_sama_kaiutin_jatkaa_puhelimesta(hass, koti, ma):  # noqa: F811
    """Puhelin valitsi saman kaiuttimen: tila pysyy, vain lähde vaihtuu. Klevran oma pysäytys ei ole siirto."""
    await koti.aja()
    await asyncio.sleep(0.6)
    ma.loki = siirto("Spotify plays elsewhere now, stopping queue x")
    hass.states.async_set(koti.eid, "playing", {"media_content_id": "spotify_connect://audio_source/x"})
    await valmis(hass, koti, "siirtyi", "spotify_siirtyi")
    hass.states.async_set(koti.eid, "idle")
    await koti.aja()
    await asyncio.sleep(0.6)
    await koti.aja("media_stop")
    await asyncio.sleep(0.2)
    assert koti.kuvaus()[0][1:] == ("soi", None)


async def test_oma_soitto_vapauttaa_kaiuttimen(hass, koti):  # noqa: F811
    vapautus = ("players/cmd/select_source", {"player_id": "x", "source": "x"})
    await koti.aja()
    await valmis(hass, koti, "soi")
    assert vapautus not in koti.mass.pyynnot
    hass.states.async_set(koti.eid, "playing", {"media_content_id": "spotify_connect://audio_source/x"})
    await koti.aja(tiedot={**LISTA, "enqueue": "add"})
    await asyncio.sleep(0.05)
    assert vapautus not in koti.mass.pyynnot
    hass.states.async_set(koti.eid, "playing", {"media_content_id": "spotify_connect://audio_source/x"})
    await koti.aja()
    await valmis(hass, koti, "soi")
    assert koti.mass.pyynnot.count(vapautus) == 1
    # Puhelimen soitto ei ole Klevran soittoa.
    koti.soi = False
    hass.states.async_set(koti.eid, "playing", {"media_content_id": "spotify_connect://audio_source/x"})
    await koti.aja()
    await valmis(hass, koti, "virhe", "soitin_ei_vastaa")


async def test_soittimien_tunnukset(hass, koti):  # noqa: F811
    """Kaikki Klevraan jaetut Music Assistantin kaiuttimet, ei televisioita, selainnäyttöjä, muita integraatioita eikä käytöstä poistettuja."""
    from homeassistant.helpers import device_registry as dr

    r = er.async_get(hass)
    e = hass.config_entries.async_get_entry(r.entities[koti.eid].config_entry_id)

    def soitin(tunnus, malli="Kaiutin", **lisa):
        laite = dr.async_get(hass).async_get_or_create(config_entry_id=e.entry_id, identifiers={("music_assistant", tunnus)}, model=malli)
        return r.async_get_or_create("media_player", "music_assistant", tunnus, config_entry=e, device_id=laite.id, **lisa).entity_id
    soitin("sauna")
    soitin("naytto", " dashboard DISPLAY ")
    soitin("telkkari", original_device_class="tv")
    soitin("pois", disabled_by=er.RegistryEntryDisabler.USER)
    jakamaton = soitin("jakamaton")
    assert S.klevran_soittimet(hass) == ["jakamaton", "sauna", "x"]
    hass.data["klevra_jaettu"] = lambda eid: eid != jakamaton
    assert S.klevran_soittimet(hass) == ["sauna", "x"]
    hass.data[kaiuttimet.AVAIN] = types.SimpleNamespace(omat=lambda: {jakamaton: "k_1", "media_player.poistettu": None})
    try:
        assert S.klevran_soittimet(hass) == ["jakamaton", "sauna", "x"]            # oma Bluetooth-kaiutin aina
    finally:
        del hass.data[kaiuttimet.AVAIN]


async def test_jakorajaus_koskee_connectia(hass):
    """Silta antaa oman jakorajauksensa: jakamaton soitin ei mene Spotifyn laitelistaan."""
    import custom_components.klevra as K

    silta = K.Klevrasilta(hass, "a" * 64, "https://x.invalid", ["media_player.jaettu"])
    assert hass.data["klevra_jaettu"] == silta._jaettu
    assert hass.data["klevra_jaettu"]("media_player.jaettu") and not hass.data["klevra_jaettu"]("media_player.muu")
