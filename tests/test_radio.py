"""📻 Radiokanavat (radio.py) ja radion pysäytys hälytyksessä (radiotauko.py). Rivien muoto: Music Assistant 2.11.2, music/browse ja recently_played_items."""
import asyncio
import json
import logging
import re
import sys
import types

import pytest

import test_palo_simulaatio as palo
from test_silta import _lataa, const, hallinta

# 🔴 Jo ladattua moduulia ei ladata uudelleen: muut testit muuttavat sitä, ja toinen kappale rikkoisi ne.
R, RT, MH, rinnakkain, spotify, mediakuva = (sys.modules.get(f"klevra.{x}") or _lataa(x) for x in ("radio", "radiotauko", "musiikkihaku", "rinnakkain", "spotify", "mediakuva"))
N = types.SimpleNamespace
UU = "0a1b2c3d-0000-4000-8000-{:012x}"
LOGO = "https://logot.example.com/kanava.png"


def u(n):
    return "radiobrowser://radio/" + UU.format(n)


def rivi(n, nimi=None, **lisa):
    return {"media_type": "radio", "item_id": UU.format(n), "provider": "radiobrowser", "uri": u(n), "name": nimi or f"Kanava {n}", "version": "", "image": {"type": "thumb", "path": LOGO},
            "metadata": {"images": [{"path": LOGO}], "links": [{"url": "https://kanava.example.com"}]}, **lisa}


# ── Osoite ──

@pytest.mark.parametrize("osoite", [
    "radiobrowser://radio/", "radiobrowser://radio/abc", u(1).upper(), u(1) + "/x", u(1) + "?a=1", u(1) + "\n", "radiobrowser://category/country/fi", "radiobrowser--x://radio/" + UU.format(1),
    "radiobrowser://track/" + UU.format(1), "builtin://radio/http://192.168.1.5/a", "https://lahetys.example.com/a.aac", "http://192.168.1.5/a.mp3", "tunein://radio/s65185"])
def test_vain_kanavan_tunnus_soitetaan(osoite):
    def kelpaa(x):
        return hallinta.tarkista_kentat("media_player", "play_media", {"media_content_id": x, "media_content_type": "music", "enqueue": "replace"}) is None
    assert kelpaa(u(1)) and not kelpaa(osoite)
    assert not re.fullmatch(const.MEDIA_URI, osoite)


def test_osoite_music_assistantista():
    assert R.uri("radiobrowser--aB3_x://radio/" + UU.format(1)) == u(1) == R.uri(u(1))
    assert R.uri(None) is R.uri("library://radio/1") is R.uri("spotify://track/4uLU6hMCjMI75M1A2tKUQC") is None
    assert RT.on_radio(u(1)) and RT.on_radio("library://radio/12") and not RT.on_radio("library://track/12") and not RT.on_radio(None)


def test_toiminnot_ja_kaistat():
    assert {"radio_aloita", "radio_kanavat"} <= set(const.HALLINTA_TOIMINNOT)
    assert "radio_kanavat" in rinnakkain.LUKUTOIMINNOT and "radio_aloita" not in rinnakkain.LUKUTOIMINNOT


def test_vain_radiobrowser_voidaan_lisata():
    assert spotify._sallittu("config/providers/setup", {"provider_domain": "radiobrowser"})
    for d in ({"provider_domain": "tunein"}, {"provider_domain": "builtin"}, {"provider_domain": "radiobrowser", "values": {}}, {}):
        assert not spotify._sallittu("config/providers/setup", d)
    assert not spotify._sallittu("config/providers/reconfigure", {"instance_id": "radiobrowser"})
    assert not spotify._sallittu("config/providers/remove", {"instance_id": "radiobrowser"})


# ── Luettelo ──

def hass_(vastaukset, lahteet=("radiobrowser",), tila="loaded"):
    kutsut = []

    async def send_command(komento, **t):
        kutsut.append((komento, t))
        v = vastaukset.get(komento, [])
        if isinstance(v, Exception):
            raise v
        return v
    m = N(state=N(value=tila), entry_id="ma", disabled_by=None, runtime_data=N(mass=N(send_command=send_command, providers=[N(domain=x) for x in lahteet])))
    return N(config_entries=N(async_entries=lambda d: [m] if d == "music_assistant" else []), data={}), kutsut


def lue(hass):
    ok, t = asyncio.run(hallinta.Hallinta(hass).suorita("radio_kanavat", {}))
    assert ok
    return t["radio"]


def test_luettelo_ilman_logoja_ja_tuplia():
    hass, kutsut = hass_({"music/browse": [{"media_type": "folder", "name": "..", "path": "x"}, rivi(1, "Koe FM"), rivi(2, " koe  fm "), rivi(3, "Toinen\x00 kanava"), rivi(4, "  "), rivi(5, uri="https://a.b/c", provider="builtin"), None],
                          "music/recently_played_items": [rivi(3, "Toinen kanava"), rivi(3, "Toinen kanava"), rivi(99, "Ulkomaa"), rivi(2, "koe fm")]})
    r = lue(hass)
    assert r == {"ma": True, "tila": "kaytossa", "kanavat": [{"uri": u(1), "nimi": "Koe FM"}, {"uri": u(3), "nimi": "Toinen kanava"}],
                 "viimeksi": [{"uri": u(3), "nimi": "Toinen kanava"}, {"uri": u(2), "nimi": "koe fm"}]}
    # 🔴 Logon tai kotisivun osoite ei pääse vastaukseen.
    assert "http" not in json.dumps(r)
    # 🔴 Vain Suomi, ja suora lähetys näkyy viimeksi kuunnelluissa vain ilman «loppuun kuunneltu» -ehtoa.
    assert kutsut == [("music/browse", {"path": "radiobrowser://category/country/fi"}), ("music/recently_played_items", {"limit": 30, "media_types": ["radio"], "fully_played_only": False})]


def test_luettelon_koko():
    hass, _ = hass_({"music/browse": [rivi(n, "x" * 200 + str(n) if n == 0 else None) for n in range(900)]})
    r = lue(hass)
    assert len(r["kanavat"]) == R.KANAVIA and len(r["kanavat"][0]["nimi"]) == R.NIMI and len(json.dumps(r)) < 60_000


def test_tilat(caplog):
    caplog.set_level(logging.DEBUG)
    tyhja = {"kanavat": [], "viimeksi": []}
    assert lue(hass_({}, tila="setup_retry")[0]) == {"ma": False, "tila": None, **tyhja}
    hass, kutsut = hass_({}, lahteet=("spotify",))
    assert lue(hass) == {"ma": True, "tila": "ei_kaytossa", **tyhja} and kutsut == []
    assert lue(hass_({"music/browse": RuntimeError("https://salainen.example.com")})[0]) == {"ma": True, "tila": "luettelo_ei_vastaa", **tyhja}
    r = lue(hass_({"music/browse": [rivi(1)], "music/recently_played_items": RuntimeError("https://salainen.example.com")})[0])
    assert r["tila"] == "kaytossa" and len(r["kanavat"]) == 1 and r["viimeksi"] == []
    assert "salainen" not in caplog.text and "Kanava 1" not in caplog.text


# ── Musiikin haku ──

def test_musiikkihaku_ei_tarjoa_maailman_radioita_eika_logoa():
    assert MH.hakutulokset({"radio": [rivi(1), {**rivi(2), "uri": "library://radio/7", "image": LOGO}]}, 5) == [{"uri": "library://radio/7", "nimi": "Kanava 2", "alarivi": "", "laji": "radio", "kuva": None}]
    r = MH.jonorivi({"queue_item_id": "1", "name": "x", "media_item": {**rivi(1), "image": LOGO}})
    assert r["nimi"] == "Kanava 1" and r["kuva"] is None


@pytest.mark.parametrize("lahteet, radio", [(("spotify", "radiobrowser"), False), (("spotify",), True), (None, True)])
def test_musiikkihaun_sanat_eivat_mene_kanavaluetteloon(lahteet, radio):
    kutsut = []

    async def kutsu(_d, _p, d, **_k):
        kutsut.append(d["media_type"])
        return {}
    m = N(state="loaded", entry_id="ma", **({"runtime_data": N(mass=N(providers=[N(domain=x) for x in lahteet]))} if lahteet else {}))
    hass = N(services=N(async_call=kutsu), config_entries=N(async_entries=lambda _d: [m]), data={})
    assert asyncio.run(hallinta.Hallinta(hass).suorita("musiikki_haku", {"haku": "juha tapio"}))[0]
    assert ("radio" in kutsut[0]) is radio and "track" in kutsut[0]


# ── Kansikuva ──

def test_kanavan_logoa_ei_nayteta():
    kuvallinen = {"entity_picture": "/api/x", "media_image_hash": "abc", "media_title": "x"}
    assert mediakuva.kentat({**kuvallinen, "media_content_id": "spotify://track/4uLU6hMCjMI75M1A2tKUQC"})["kuva"] is True
    for osoite in (u(1), "library://radio/7"):
        k = mediakuva.kentat({**kuvallinen, "media_content_id": osoite})
        assert (k["kuva"], k["kuva_v"]) == (False, "")
    hass = N(states=N(get=lambda _e: N(attributes={"media_content_id": u(1)})), data={})
    assert asyncio.run(hallinta.Hallinta(hass).suorita("media_kuva", {"entiteetti": "media_player.keittio"})) == (False, {"syy": "ei_kuvaa"})


# ── 🚨 Hälytys ──

KEI, OLO, SAVU, VUOTO = "media_player.keittio", "media_player.olohuone", "binary_sensor.keittio_savu", "binary_sensor.kph_vuoto"


def soimaan(hass, eid, osoite, tila="playing"):
    hass.aseta(eid, tila, {"volume_level": 0.3, "media_content_id": osoite})


def seis(hass):
    return [k[2]["entity_id"] for k in palo.kutsut(hass, "media_player", "media_stop") if isinstance(k[2]["entity_id"], str)]


@pytest.fixture
def koti():
    hass, pt = palo.koti()
    pt.radio._kello = lambda: palo.Kello.t
    soimaan(hass, KEI, u(1))
    soimaan(hass, OLO, "spotify://track/4uLU6hMCjMI75M1A2tKUQC")
    return hass, pt


def test_palo_pysayttaa_vain_radion_eika_viivasta_kuulutusta(koti):
    hass, pt = koti
    hass.services.rikki.add(("media_player", "media_stop"))                       # pysäytys epäonnistuu: hälytys etenee silti
    hass.aseta(SAVU, "on")
    palo.aja(hass)
    assert seis(hass) == [KEI] and len(palo.kuulutukset(hass)) == 1 and pt.p.aktiivinen
    palo.sekunnit(hass, pt, 4)
    assert seis(hass) == [KEI, KEI]                                               # yritetään uudelleen, mutta ei joka sekunti


def test_radio_ei_jatku_halytyksen_aikana_eika_jalkeen(koti):
    hass, pt = koti
    hass.aseta(SAVU, "on")
    palo.aja(hass)
    hass.aseta(KEI, "idle")
    hass.services.kutsut.clear()
    palo.sekunnit(hass, pt, 10)
    assert seis(hass) == []
    hass.aseta(KEI, "playing")                                                     # Music Assistant jatkaa kuulutuksensa jälkeen
    palo.sekunnit(hass, pt, 1)
    assert seis(hass) == [KEI]
    hass.aseta(KEI, "idle")
    palo.aja(hass, pt.kuittaa(kuka="x"))
    hass.services.kutsut.clear()
    palo.sekunnit(hass, pt, 5)
    hass.aseta(KEI, "playing")                                                     # kaiutinlisäosa palauttaa kaiuttimen
    palo.sekunnit(hass, pt, 1)
    assert seis(hass) == [KEI]
    hass.aseta(KEI, "idle")
    palo.sekunnit(hass, pt, RT.Radiotauko.VARTIO_S)
    hass.services.kutsut.clear()
    hass.aseta(KEI, "playing")                                                     # vartio on ohi
    palo.sekunnit(hass, pt, 5)
    assert seis(hass) == []


def test_kayttaja_saa_kaynnistaa_radion_heti_halytyksen_jalkeen(koti):
    hass, pt = koti
    hass.aseta(SAVU, "on")
    palo.aja(hass)
    hass.aseta(KEI, "idle")
    kutsu = {"domain": "media_player", "service": "play_media", "service_data": {"entity_id": KEI, "media_content_id": u(2)}}
    hass.bus.async_fire("call_service", kutsu)                                     # 🔴 hälytyksen aikana soitto ei lopeta vartiointia
    palo.aja(hass, pt.kuittaa(kuka="x"))
    assert pt.radio._loppuu is not None
    hass.bus.async_fire("call_service", {"domain": "media_player", "service": "play_media", "service_data": {"entity_id": KEI, "media_content_id": "media-source://tts/x"}})
    hass.bus.async_fire("call_service", {"domain": "media_player", "service": "volume_set", "service_data": {"entity_id": KEI}})
    assert pt.radio._loppuu is not None                                            # kuulutus ja voimakkuus eivät ole käyttäjän soitto
    hass.bus.async_fire("call_service", kutsu)
    soimaan(hass, KEI, u(2))
    hass.services.kutsut.clear()
    palo.sekunnit(hass, pt, 5)
    assert seis(hass) == []


def test_muu_kaiutin_saa_aloittaa_radion_vartion_aikana(koti):
    hass, pt = koti
    hass.aseta(SAVU, "on")
    palo.aja(hass)
    hass.aseta(KEI, "idle")
    palo.aja(hass, pt.kuittaa(kuka="x"))
    hass.services.kutsut.clear()
    soimaan(hass, OLO, u(5))                                                       # Music Assistantin omasta näkymästä: ei tullut hälytyksestä
    palo.sekunnit(hass, pt, 3)
    assert seis(hass) == []


def test_vesivuoto_pysayttaa_radion(koti):
    hass, _pt = koti
    hass.aseta(VUOTO, "on")
    palo.aja(hass)
    assert seis(hass) == [KEI]


def test_ilman_halytysta_radioon_ei_kosketa(koti):
    hass, pt = koti
    palo.sekunnit(hass, pt, 5)
    palo.aja(hass, pt.testaa())                                                    # kokeilukuulutus ei ole hälytys
    assert seis(hass) == []


def test_radion_virhe_ei_esta_halytysta(koti):
    hass, pt = koti

    def rikki(*_a):
        raise RuntimeError("x")
    pt.radio.halytys = pt.radio.sekunti = pt.radio.kaynnistetty = rikki
    hass.aseta(SAVU, "on")
    palo.aja(hass)
    hass.bus.async_fire("call_service", {"domain": "media_player", "service": "play_media", "service_data": {}})
    palo.sekunnit(hass, pt, 30)
    assert len(palo.kuulutukset(hass)) == 2
