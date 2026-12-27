"""🎵 Miksi soitto ei ala: luokittelu Music Assistant 2.11.2:n lähdekoodin virheistä. Ei Home Assistantia."""
import datetime
import json

import pytest
from test_silta import _lataa

_lataa("kauppa"), _lataa("musiikki")
S = _lataa("soittosyy")

KUNNOSSA, EI = {"tila": "kunnossa", "syy": None}, {"tila": "ei_tiedossa", "syy": None}
PARITUS = {"tila": "kirjautuminen", "syy": "spotify_kirjautuminen_vanhentunut"}


# Lauseet: providers/spotify/backends/soloist.py ja controllers/player_queues/controller.py
@pytest.mark.parametrize("teksti,syy", [
    ("Spotify is already streaming somewhere else - an account can only play in one place at a time", "soi_muualla"),
    ("Spotify is already playing something else", "soi_muualla"),
    ("Spotify would not play this track: it is unavailable for this account or region, or Spotify refused it for now", "ei_oikeutta"),
    ("Spotify Soloist pairing lost", "spotify_kirjautuminen_vanhentunut"),
    ("Spotify Soloist is not paired with a Spotify account", "spotify_kirjautuminen_vanhentunut"),
    ("Spotify Soloist API key missing", "spotify_kirjautuminen_vanhentunut"),
    ("Spotify Soloist could not sign in for this track", "moottori_ei_kaynnisty"),
    ("Spotify Soloist binary unavailable: x", "moottori_ei_kaynnisty"),
    ("Spotify Soloist build expired; a replacement was installed, retry", "moottori_ei_kaynnisty"),
    ("Another Spotify Soloist session is still running for this provider", "moottori_ei_kaynnisty"),
    ("Spotify stopped before it played any of this track", "moottori_ei_kaynnisty"),
    ("Spotify playback stopped unexpectedly (engine exit code 1)", "moottori_ei_kaynnisty"),
    ("Spotify no longer lets this account play through librespot. Reconfigure Spotify and choose Spotify Soloist as the playback engine.", "moottori_vanhentunut"),
    ("Spotify refused this account's audio keys", "moottori_vanhentunut"),
    ("No playable items found", "lista_tyhja"),
    ("No playable item found to start playback", "tuntematon"),
    ("jotain muuta", "tuntematon"), ("", "tuntematon"), (None, "tuntematon"),
])
def test_teksti(teksti, syy):
    assert S.luokittele(7, teksti, True, KUNNOSSA) == syy


@pytest.mark.parametrize("koodi,spotifysta,lahde,kesti,syy", [
    (10, True, PARITUS, 0, "soitin_ei_vastaa"), (11, None, EI, 0, "soitin_ei_vastaa"),
    (8, None, EI, 0, "lista_tyhja"), (22, True, KUNNOSSA, 0, "ei_oikeutta"),
    (6, True, EI, 0, "spotify_kirjautuminen_vanhentunut"), (6, None, EI, 0, "spotify_kirjautuminen_vanhentunut"),
    (6, False, EI, 0, "tuntematon"),                                    # toisen lähteen kirjautuminen ei ole Spotifyn
    (2, True, PARITUS, 0, "spotify_kirjautuminen_vanhentunut"), (1, True, PARITUS, 0, "spotify_kirjautuminen_vanhentunut"),
    (2, False, PARITUS, 60, "tuntematon"), (2, None, PARITUS, 60, "tuntematon"),
    (2, True, KUNNOSSA, 60, "moottori_ei_kaynnisty"), (None, True, KUNNOSSA, 40, "moottori_ei_kaynnisty"),
    (2, True, KUNNOSSA, 5, "tuntematon"), (2, True, EI, 60, "tuntematon"), (2, False, KUNNOSSA, 60, "tuntematon"),
    (17, True, KUNNOSSA, 60, "tuntematon"), (999, True, KUNNOSSA, 60, "tuntematon"),
])
def test_koodi_ja_lahde(koodi, spotifysta, lahde, kesti, syy):
    assert S.luokittele(koodi, "No playable item found to start playback", spotifysta, lahde, kesti) == syy


@pytest.mark.parametrize("rivit,tila,syy", [
    (None, "ei_tiedossa", None), ({}, "ei_tiedossa", None), ([], "puuttuu", None),
    ([{"domain": "tidal", "status": "loaded"}], "puuttuu", None),
    ([{"domain": "spotify", "enabled": True, "status": "loaded", "last_error": None}], "kunnossa", None),
    ([{"domain": "spotify", "enabled": False, "status": "disabled"}], "pois", None),
    ([{"domain": "spotify", "status": "loading"}], "latautuu", None),
    ([{"domain": "spotify", "status": "auth_required", "last_error": {"error_code": 6, "message": "x"}}], "kirjautuminen", "spotify_kirjautuminen_vanhentunut"),
    ([{"domain": "spotify", "status": "auth_required", "last_error": {"error_code": 6, "message": "x", "translation_key": "librespot_account_refused"}}], "kirjautuminen", "moottori_vanhentunut"),
    ([{"domain": "spotify", "last_error": {"error_code": 6, "message": "x"}}], "kirjautuminen", "spotify_kirjautuminen_vanhentunut"),
    ([{"domain": "spotify", "status": "error", "last_error": {"error_code": 5, "message": "Spotify Soloist build expired"}}], "virhe", "moottori_ei_kaynnisty"),
    ([{"domain": "spotify", "status": "error", "last_error": {"error_code": 999, "message": "outo"}}], "virhe", "tuntematon"),
    ([{"domain": "spotify", "status": "uusi_tila"}], "ei_tiedossa", None),
    ([{"domain": "spotify", "status": "auth_required"}, {"domain": "spotify", "status": "loaded"}], "kunnossa", None),
])
def test_lahteen_tila(rivit, tila, syy):
    assert S.lahteen_tila(rivit) == {"tila": tila, "syy": syy}


def test_lokin_syy():
    r = lambda aika, taso, teksti, kuka="music_assistant.player_queues": f"\x1b[33m2026-12-27 {aika} {taso} (MainThread) [{kuka}] {teksti}\x1b[0m"  # noqa: E731
    UTC = datetime.timezone.utc
    alku = datetime.datetime(2026, 12, 27, 12, 0, 0, tzinfo=UTC).timestamp()
    muualla = "Skipping unplayable item Kappale: Spotify is already streaming somewhere else - an account can only play in one place at a time"
    assert S.lokin_syy(r("12:00:01.100", "WARNING", muualla), alku, UTC) == "soi_muualla"
    assert S.lokin_syy(r("11:59:59.100", "WARNING", muualla), alku, UTC) is None                       # edellinen yritys
    assert S.lokin_syy(r("12:00:01.100", "WARNING", muualla), alku, datetime.timezone(datetime.timedelta(hours=2))) is None
    assert S.lokin_syy(r("14:00:01.100", "WARNING", muualla), alku, datetime.timezone(datetime.timedelta(hours=2))) == "soi_muualla"
    assert S.lokin_syy(r("12:00:01.100", "INFO", muualla), alku, UTC) is None and S.lokin_syy(r("12:00:01.100", "ERROR", muualla, "ffmpeg.1"), alku, UTC) is None
    assert S.lokin_syy(r("12:00:01.100", "WARNING", "Skipping unplayable item Premium Soloist: marked unavailable"), alku, UTC) is None   # kappaleen nimi
    assert S.lokin_syy("\n".join([r("12:00:01.100", "ERROR", "Spotify Soloist did not start"), r("12:00:02.100", "ERROR", muualla), "roskaa", r("12:00:03.100", "ERROR", "muu")]), alku, UTC) == "soi_muualla"
    for x in (None, "", "2026-99-99 99:99:99.000 ERROR", b"x"):
        assert S.lokin_syy(x, alku, UTC) is None


def test_varattu():
    lause = "Spotify is already playing on Olohuone 2.0. Stop playback there first."
    assert S.varaaja(lause) == "Olohuone 2.0" and S.varaaja("Spotify is already playing on Keittiö") == "Keittiö"
    assert S.varaaja("muu") is None and S.varaaja(None) is None and S.varaaja("x is already playing on " + "a" * 150) == "a" * 60 and S.varaaja("x is already playing on a\nb") == "a b"
    assert S.luokittele(29, "", True, {"tila": "kunnossa", "syy": None}) == "spotify_varattu" == S.luokittele(29, "premium", None, {})
    assert S.luokittele(7, "Spotify Soloist did not start", True, {}) == "moottori_ei_kaynnisty"


def test_lokin_siirtyma():
    r = lambda teksti, aika="12:00:01.100", taso="INFO": f"2026-12-27 {aika} {taso} (MainThread) [music_assistant.Spotify] {teksti}"  # noqa: E731
    UTC = datetime.timezone.utc
    alku = datetime.datetime(2026, 12, 27, 12, 0, 0, tzinfo=UTC).timestamp()
    vei, tauko = "Spotify plays elsewhere now, stopping queue x", "Spotify paused spotify:track:abc, stopping queue x"
    assert S.lokin_siirtyma(r(vei), alku, UTC) == "spotify_siirtyi" and S.lokin_siirtyma(r(tauko), alku, UTC) == "spotify_tauko"
    assert S.lokin_siirtyma(r(tauko) + "\n" + r(vei, "12:00:02.000"), alku, UTC) == "spotify_siirtyi"
    assert S.lokin_siirtyma(r(vei, "11:59:59.000"), alku, UTC) is None and S.lokin_siirtyma(r("Kappale: " + vei), alku, UTC) is None
    assert S.lokin_siirtyma(None, alku, UTC) is None
    # Music Assistantin uudempi lause samasta asiasta (strings.json soloist_app_took_over, soloist_app_paused)
    assert S.tekstista("The Spotify app took over playback, so Keittiö stopped playing here. Try again in a moment to bring it back.") == "spotify_siirtyi"
    assert S.tekstista("Playback was paused from the Spotify app, so Keittiö stopped playing here.") == "spotify_tauko"


def test_virheen_koodi_alkuperaisesta():
    class Ma(Exception):
        error_code = 6
    e = RuntimeError("x")
    assert S.virheen_koodi(e) is None
    e.__cause__ = Ma()
    assert S.virheen_koodi(e) == 6 and S.virheen_koodi(None) is None


def test_moottorin_kuvaus_vain_nimetyt():
    aika = {"signed_in": 1.0, "first_audio": None}
    r = {"sections": {"core.x": {}, "provider.spotify.spotify--1": {
        "logged_in": True, "playback_backend": "soloist", "paired": True, "current_item": "spotify:track:SALAINEN",
        "soloist": {"installed": True, "version": "1.2.3", "sha256": "SALAINEN"},
        "recent_runs": [{"outcome": "played", "seconds_from_spawn": {"signed_in": 1, "first_audio": 2}, "exit_code": 0, "error": None}] * 5 + [
            {"outcome": "failed", "seconds_from_spawn": aika, "exit_code": 3, "error": "Spotify stopped sending audio", "engine_messages": ["SALAINEN"]}]}}}
    k = S.moottorin_kuvaus(r)
    assert (k["tila"], k["laji"], k["asennettu"], k["versio"], k["paritettu"], len(k["ajot"])) == ("luettu", "soloist", True, "1.2.3", True, 5)
    assert k["ajot"][-1] == {"tulos": "virhe", "syy": "moottori_ei_kaynnisty", "kirjautui": True, "aanta": False, "paattymiskoodi": 3}
    assert k["ajot"][0] == {"tulos": "soi", "syy": None, "kirjautui": True, "aanta": True, "paattymiskoodi": 0}
    assert "SALAINEN" not in json.dumps(k) and "sending audio" not in json.dumps(k)
    for x in (None, [], {}, {"sections": {}}, {"sections": {"provider.spotify.a": {"error": "TimeoutError"}}}):
        assert S.moottorin_kuvaus(x).get("versio") is None
    r["sections"]["provider.spotify.spotify--1"]["soloist"]["version"] = "http://sisainen/osoite"
    assert S.moottorin_kuvaus(r)["versio"] is None


def test_korjaus():
    assert [S.korjaus(x) for x in S.SYYT] == ["lahteen_uudelleenlataus", "spotify_uudelleen"] + [None] * 5 + ["spotify_uudelleen"] + [None] * 3 and S.korjaus(None) is None
