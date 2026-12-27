"""🎵 Haku ja soittojono (musiikkihaku.py). Vastausten muoto on tallennettu Home Assistant 2026.12.3:n palveluista
music_assistant.search ja .get_queue (Music Assistant 2.11.2, 27.12.2026)."""
import asyncio
import logging
import types

import pytest

from test_silta import _lataa, const, hallinta

MH, rinnakkain, soittovuoro = _lataa("musiikkihaku"), _lataa("rinnakkain"), _lataa("soittovuoro")

N = types.SimpleNamespace
KUVA = "https://i.scdn.co/image/ab67616d0000b273aa"
EID = "media_player.olohuone"


def alkio(laji, n, nimi=None, lahde="spotify--abc", **lisa):
    return {"media_type": laji, "uri": f"{lahde}://{laji}/haku{laji}{n:011d}", "name": nimi or f"{laji} {n}", "version": "", "image": KUVA, "favorite": None, "explicit": None, **lisa}


def raita(n, **lisa):
    artisti = {"media_type": "artist", "uri": "spotify--abc://artist/artisti000000000", "name": "Artisti", "version": "", "image": None}
    albumi = {"media_type": "album", "uri": "spotify--abc://album/albumi0000000000", "name": "Levy", "version": "", "image": KUVA}
    return alkio("track", n, **{"artists": [artisti], "album": albumi, **lisa})


def vastaus(n=3, **muut):
    return {"artists": [alkio("artist", i) for i in range(n)], "albums": [alkio("album", i, artists=[{"name": "Artisti"}]) for i in range(n)],
            "tracks": [raita(i) for i in range(n)], "playlists": [alkio("playlist", i) for i in range(n)],
            "radio": [alkio("radio", i, lahde="library") for i in range(n)], "audiobooks": [], "podcasts": [], **muut}


def test_toiminnot_sallittu_ja_lukukaistalla():
    for t in ("musiikki_haku", "musiikki_jono"):
        assert t in const.HALLINTA_TOIMINNOT and t in rinnakkain.LUKUTOIMINNOT


def test_tulokset():
    r = MH.hakutulokset(vastaus(), 25)
    assert [x["laji"] for x in r] == [x for x in ("track", "artist", "album", "playlist", "radio") for _ in range(3)]
    assert r[0] == {"uri": "spotify://track/hakutrack00000000000", "nimi": "track 0", "alarivi": "Artisti · Levy", "laji": "track", "kuva": KUVA}
    assert r[3]["alarivi"] == "" and r[6]["alarivi"] == "Artisti" and r[-1]["uri"].startswith("library://radio/")
    # Jokaisen tuloksen voi soittaa samalla säännöllä kuin soittolistan
    for x in r:
        assert hallinta.tarkista_kentat("media_player", "play_media", {"media_content_id": x["uri"], "media_content_type": "music" if x["laji"] == "radio" else x["laji"]}) is None


def test_raja_ja_kiintiot():
    r = MH.hakutulokset(vastaus(20), 25)
    assert len(r) == 25 and [x["laji"] for x in r].count("track") == 13 and {x["laji"] for x in r} == {"track", "artist", "album", "playlist", "radio"}
    assert [x["laji"] for x in MH.hakutulokset(vastaus(), 1)] == ["track"]
    assert len(MH.hakutulokset(vastaus(20, tracks=[]), 25)) == 25        # ilman kappaleita muut täyttävät
    assert MH.hakutulokset(None, 25) == [] and MH.hakutulokset({"tracks": ["x", {}, {"uri": None, "name": "x"}]}, 25) == []


@pytest.mark.parametrize("uri, ulos", [
    ("spotify--aB3_-x://track/4uLU6hMCjMI75M1A2tKUQC", "spotify://track/4uLU6hMCjMI75M1A2tKUQC"), ("library://track/12", "library://track/12"),
    ("tidal--abc://track/4uLU6hMCjMI75M1A2tKUQC", None), ("http://192.168.1.2/a.mp3", None), ("filesystem_local--x://track/a/b.mp3", None),
    ("spotify--abc://podcast/4uLU6hMCjMI75M1A2tKUQC", None), ("spotify--abc://track/lyhyt", None), (None, None)])
def test_vain_soitettavat_osoitteet(uri, ulos):
    assert MH.osoite(uri) == ulos
    assert [x["uri"] for x in MH.hakutulokset({"tracks": [{"uri": uri, "name": "x"}]}, 5)] == ([ulos] if ulos else [])


@pytest.mark.parametrize("osoite, ulos", [
    (KUVA, KUVA), ({"path": KUVA}, KUVA), ("http://i.scdn.co/a.jpg", None), ("https://192.168.1.5/imageproxy?path=x", None), ("http://192.168.1.5:8095/imageproxy", None),
    ("https://homeassistant.local/x.png", None), ("https://ha/x.png", None), ("https://[fe80::1]/x", None), ("https://koti.example.com:8123/x", None), ("https://a:b@x.fi/y", None),
    ("https://x.fi:abc/", None), (None, None), ("https://x.fi/" + "a" * 500, None)])
def test_kuva_vain_julkisesta_osoitteesta(osoite, ulos):
    assert MH.kuva(osoite) == ulos


def test_kappaleen_kuva_albumilta():
    assert MH.hakutulokset({"tracks": [raita(1, image=None)]}, 5)[0]["kuva"] == KUVA


def test_nimi_ja_versio():
    assert MH.rivi(raita(1, version="Live"))["nimi"] == "track 1 (Live)"
    assert MH.rivi({"name": None}) == {"nimi": "", "alarivi": ""}


def _hass(vastaukset, merkinnat=(N(state=N(value="loaded"), entry_id="ma1"),)):
    kutsut = []

    async def kutsu(domain, palvelu, d, blocking=False, return_response=False):
        kutsut.append((domain, palvelu, d, blocking, return_response))
        v = vastaukset(palvelu, d) if callable(vastaukset) else vastaukset
        if isinstance(v, Exception):
            raise v
        return v
    return N(services=N(async_call=kutsu), config_entries=N(async_entries=lambda d: list(merkinnat) if d == "music_assistant" else []), data={}), kutsut


def suorita(hass, toiminto, tiedot, jaettu=lambda _e: True):
    return asyncio.run(hallinta.Hallinta(hass, jaettu).suorita(toiminto, tiedot))


def test_haku():
    hass, kutsut = _hass(vastaus())
    ok, r = suorita(hass, "musiikki_haku", {"haku": "  juha   tapio "})
    assert ok and r["ma"] is True and len(r["tulokset"]) == 15
    assert kutsut == [("music_assistant", "search", {"config_entry_id": "ma1", "name": "juha tapio", "media_type": ["track", "artist", "album", "playlist", "radio"], "limit": 25}, True, True)]
    hass, kutsut = _hass(None, [N(state="setup_retry", entry_id="x")])
    assert suorita(hass, "musiikki_haku", {"haku": "xx"}) == (True, {"ma": False, "tulokset": []}) and kutsut == []


@pytest.mark.parametrize("tiedot", [{}, {"haku": "x"}, {"haku": "  x "}, {"haku": "a" * 81}, {"haku": ["xx"]}, {"haku": "a\x00b"}, {"haku": "xx", "raja": 26}, {"haku": "xx", "raja": 0},
                                    {"haku": "xx", "raja": True}, {"haku": "xx", "raja": "5"}])
def test_kelvoton_haku(tiedot):
    hass, kutsut = _hass(vastaus())
    assert suorita(hass, "musiikki_haku", tiedot) == (False, {"syy": "haku_ei_kelpaa"}) and kutsut == []


def test_hakuteksti_ei_lokiin_eika_virheeseen(caplog):
    caplog.set_level(logging.DEBUG)
    hass, _ = _hass(RuntimeError("No results for salainensana"))
    assert suorita(hass, "musiikki_haku", {"haku": "salainensana"}) == (False, {"syy": "music_assistant_virhe"})
    assert "salainensana" not in caplog.text


def jonoalkio(n, media=True):
    return {"queue_item_id": str(n), "name": f"Artisti - track {n}", "duration": 180, "media_item": raita(n) if media else None, "stream_title": None}


def _jono(monkeypatch, vastaukset, ryhma=None, platform="music_assistant"):
    hass, kutsut = _hass(vastaukset)
    johtaja = (ryhma or [EID])[0]
    hass.data[soittovuoro.AVAIN] = N(merkinta=lambda e: N() if platform == "music_assistant" and e.startswith("media_player.") else None, johtaja=lambda _e, _j: johtaja)
    return hass, kutsut


def jonovastaus(n=30, i=0, kohde=EID, uusi=True):
    def f(_palvelu, d):
        if "limit" in d and not uusi:
            return ValueError("extra keys not allowed @ data['limit']")
        ulos = {"queue_id": "x", "active": True, "name": "Olohuone", "items": n, "current_index": i, "current_item": jonoalkio(i), "next_item": jonoalkio(i + 1)}
        if d.get("limit"):
            ulos["queue_items"] = [jonoalkio(k) for k in range(d["offset"], min(n, d["offset"] + d["limit"]))]
        return {kohde: ulos}
    return f


def test_jono(monkeypatch):
    hass, kutsut = _jono(monkeypatch, jonovastaus(i=4))
    ok, r = suorita(hass, "musiikki_jono", {"entity_id": EID})
    assert ok and r["nyt"] == {"nimi": "track 4", "alarivi": "Artisti · Levy"} and r["yhteensa"] == 30
    assert [x["nimi"] for x in r["seuraavat"]] == [f"track {k}" for k in range(5, 25)]
    assert [k[2] for k in kutsut] == [{"entity_id": EID}, {"entity_id": EID, "limit": 20, "offset": 5}] and all(k[1] == "get_queue" and k[4] for k in kutsut)


def test_jono_vanhassa_home_assistantissa(monkeypatch):
    hass, _ = _jono(monkeypatch, jonovastaus(uusi=False))
    r = suorita(hass, "musiikki_jono", {"entity_id": EID})[1]
    assert [x["nimi"] for x in r["seuraavat"]] == ["track 1"] and r["yhteensa"] == 30


def test_jono_johtajalta_ja_tyhja(monkeypatch):
    hass, kutsut = _jono(monkeypatch, jonovastaus(kohde="media_player.johtaja"), ryhma=["media_player.johtaja", EID])
    assert suorita(hass, "musiikki_jono", {"entity_id": EID})[1]["nyt"]["nimi"] == "track 0" and kutsut[0][2]["entity_id"] == "media_player.johtaja"
    hass, _ = _jono(monkeypatch, RuntimeError("no active queue"))
    assert suorita(hass, "musiikki_jono", {"entity_id": EID}) == (True, {"nyt": None, "seuraavat": [], "yhteensa": 0})


def test_jono_vain_jaetusta_music_assistantin_soittimesta(monkeypatch):
    hass, kutsut = _jono(monkeypatch, jonovastaus())
    assert suorita(hass, "musiikki_jono", {"entity_id": EID}, lambda _e: False) == (False, {"syy": "soitin_ei_kelpaa"})
    assert suorita(hass, "musiikki_jono", {}) == (False, {"syy": "soitin_ei_kelpaa"})
    hass, k2 = _jono(monkeypatch, jonovastaus(), platform="sonos")
    assert suorita(hass, "musiikki_jono", {"entity_id": EID}) == (False, {"syy": "soitin_ei_kelpaa"}) and kutsut == k2 == []


def test_radion_nimi_ilman_kappaletta():
    assert MH.jonorivi(jonoalkio(1, media=False)) == {"nimi": "Artisti - track 1", "alarivi": ""} and MH.jonorivi(None) is None
