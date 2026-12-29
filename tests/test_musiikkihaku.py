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
    for t in ("musiikki_haku", "musiikki_jono", "musiikki_lista"):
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
    ("https://musiikki.example.com/imageproxy?path=%252Fdata%252Fa.jpg&provider=spotify--abc&size=0", None), ("https://x.fi:abc/", None), (None, None), ("https://x.fi/" + "a" * 500, None)])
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
    assert ok and r["nyt"] == {"nimi": "track 4", "alarivi": "Artisti · Levy", "tunnus": "4", "kuva": KUVA, "uri": r["nyt"]["uri"]} and r["seuraavat"][0]["tunnus"] == "5" and r["yhteensa"] == 30
    assert r["nyt"]["uri"].startswith("spotify://track/")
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
    assert MH.jonorivi(jonoalkio(1, media=False)) == {"nimi": "Artisti - track 1", "alarivi": "", "tunnus": "1", "kuva": None, "uri": None} and MH.jonorivi(None) is None
    assert MH.jonorivi({"name": "x", "queue_item_id": 5})["tunnus"] is None


SISAINEN = "http://192.168.1.5:8095/imageproxy?path=%252Fdata%252Fa.jpg&provider=filesystem_local--abc&size=0"


@pytest.mark.parametrize("oma, albumin, ulos", [(KUVA, None, KUVA), (None, KUVA, KUVA), (SISAINEN, KUVA, KUVA), (SISAINEN, SISAINEN, None),
                                                 (SISAINEN.replace("http://192.168.1.5:8095", "https://musiikki.example.com"), None, None), (None, None, None)])
def test_jonon_kuva_vain_julkisesta_osoitteesta(oma, albumin, ulos):
    """🔴 Kodin sisäinen osoite, tiedostopolku tai tilin tunnus ei lähde jonon mukana (Niko 28.12.2026: soivan kappaleen varakansi)."""
    a = jonoalkio(1)
    a["media_item"].update(image=oma, album={"name": "Levy", "image": albumin})
    assert MH.jonorivi(a)["kuva"] == ulos


# ── Listan kappaleet: rivin muoto on Music Assistant 2.11.2:n vastaus komentoon music/playlists/playlist_tracks (27.12.2026) ──
LISTA = "spotify://playlist/listaA0000000001"


def kappale(n, lahde="spotify--abc", kuvat=(), albumin=(), **lisa):
    def kuvina(k):
        return {"images": [{"type": "thumb", "path": p, "provider": lahde, "remotely_accessible": True, "proxy_id": None} for p in k] or None}
    return {"item_id": f"listaAkpl{n:05d}xx", "provider": lahde, "name": f"Kappale {n}", "version": "", "uri": f"{lahde}://track/listaAkpl{n:05d}xx", "media_type": "track",
            "is_playable": True, "provider_mappings": [{"item_id": f"listaAkpl{n:05d}xx", "provider_domain": "spotify", "provider_instance": lahde, "available": True}],
            "metadata": kuvina(kuvat), "position": n, "duration": 180.4, "artists": [{"name": "Artisti", "media_type": "artist"}],
            "album": {"name": "Levy", "media_type": "album", "metadata": kuvina(albumin)}, **lisa}


def _lista(kappaleet, sivutus=True, ladattu=True):
    kutsut = []

    async def komento(nimi, **t):
        kutsut.append((nimi, t))
        if isinstance(kappaleet, Exception):
            raise kappaleet
        return kappaleet[t["offset"]:t["offset"] + t["limit"]] if sivutus else kappaleet
    e = N(state=N(value="loaded" if ladattu else "setup_retry"), entry_id="ma1", runtime_data=N(mass=N(send_command=komento)))
    hass = N(config_entries=N(async_entries=lambda d: [e] if d == "music_assistant" else []), data={}, tyot=[])
    hass.async_create_background_task = lambda tyo, _nimi: hass.tyot.append(asyncio.ensure_future(tyo))
    return hass, kutsut


def test_listan_sivut():
    hass, kutsut = _lista([kappale(n, albumin=[KUVA]) for n in range(120)])
    ok, r = suorita(hass, "musiikki_lista", {"uri": LISTA})
    assert ok and len(r["kappaleet"]) == 50 and (r["ma"], r["alku"], r["lisaa"], r["yhteensa"]) == (True, 0, True, None)
    assert r["kappaleet"][0] == {"uri": "spotify://track/listaAkpl00000xx", "nimi": "Kappale 0", "alarivi": "Artisti · Levy", "kesto_s": 180, "kuva": KUVA}
    assert kutsut[:1] == [("music/playlists/playlist_tracks", {"item_id": "listaA0000000001", "provider_instance_id_or_domain": "spotify", "limit": 51, "offset": 0})]
    r = suorita(hass, "musiikki_lista", {"uri": LISTA, "alku": 100, "raja": 20})[1]
    assert r["kappaleet"][0]["nimi"] == "Kappale 100" and len(r["kappaleet"]) == 20 and (r["alku"], r["lisaa"], r["yhteensa"]) == (100, False, 120)
    assert suorita(hass, "musiikki_lista", {"uri": LISTA, "alku": 200})[1] == {"ma": True, "kappaleet": [], "alku": 200, "lisaa": False, "yhteensa": None}


def test_albumi_ja_kirjaston_lista():
    for uri, odotus in (("library://album/12", ("music/albums/album_tracks", "12", "library")), ("spotify:album:albumiX000000001", ("music/albums/album_tracks", "albumiX000000001", "spotify")),
                        ("library://playlist/7", ("music/playlists/playlist_tracks", "7", "library"))):
        hass, kutsut = _lista([kappale(0)])
        assert suorita(hass, "musiikki_lista", {"uri": uri})[1]["yhteensa"] == 1
        assert (kutsut[0][0], kutsut[0][1]["item_id"], kutsut[0][1]["provider_instance_id_or_domain"]) == odotus


def test_vanha_music_assistant_ilman_sivutusta():
    hass, _ = _lista([kappale(n) for n in range(120)], sivutus=False)
    r = suorita(hass, "musiikki_lista", {"uri": LISTA, "alku": 50, "raja": 50})[1]
    assert [x["nimi"] for x in r["kappaleet"]][::49] == ["Kappale 50", "Kappale 99"] and r["lisaa"] is True


def test_kappale_jota_ei_voi_soittaa_jaa_pois_mutta_sivu_etenee():
    pois = [kappale(0, lahde="tidal--x"), kappale(1, media_type="podcast_episode"), kappale(2, provider_mappings=[{"available": False}]), kappale(3, name="")]
    hass, _ = _lista([*pois, kappale(4), kappale(5)])
    r = suorita(hass, "musiikki_lista", {"uri": LISTA, "raja": 5})[1]
    assert [x["nimi"] for x in r["kappaleet"]] == ["Kappale 4"] and r["lisaa"] is True


def test_listan_kuva_ja_kesto():
    assert MH.listarivi(kappale(1, kuvat=["http://192.168.1.2/x.png", KUVA]))["kuva"] == KUVA
    r = MH.listarivi(kappale(1, kuvat=["/data/x.png"], duration=None, album=None))
    assert (r["kuva"], r["kesto_s"], r["alarivi"]) == (None, None, "Artisti") and MH.listarivi(kappale(1, duration=0))["kesto_s"] is None


@pytest.mark.parametrize("tiedot", [{}, {"uri": "spotify://track/listaAkpl00001xx"}, {"uri": "library://artist/1"}, {"uri": "http://x/playlist"}, {"uri": "spotify://playlist/x"}, {"uri": LISTA, "alku": -1},
                                    {"uri": LISTA, "alku": True}, {"uri": LISTA, "alku": "0"}, {"uri": LISTA, "alku": 20_001}, {"uri": LISTA, "raja": 0}, {"uri": LISTA, "raja": 51},
                                    {"uri": LISTA, "tuore": "true"}, {"uri": LISTA, "tuore": 1}])
def test_kelvoton_lista(tiedot):
    hass, kutsut = _lista([kappale(0)])
    assert suorita(hass, "musiikki_lista", tiedot) == (False, {"syy": "lista_ei_kelpaa"}) and kutsut == []


def test_listan_virheet(caplog):
    caplog.set_level(logging.DEBUG)
    puuttuu = RuntimeError("salainenlista")
    assert suorita(_lista(puuttuu)[0], "musiikki_lista", {"uri": LISTA}) == (False, {"syy": "music_assistant_virhe"})
    puuttuu.error_code = 2
    assert suorita(_lista(puuttuu)[0], "musiikki_lista", {"uri": LISTA}) == (False, {"syy": "lista_ei_loydy"}) and "salainenlista" not in caplog.text
    assert suorita(_lista([], ladattu=False)[0], "musiikki_lista", {"uri": LISTA})[1]["ma"] is False


# ── Kappaleet uudelleen Spotifysta (Niko 28.12.2026 klo 16.22). Music Assistantin välimuisti kuten 2.11.2:ssa: vain force_refresh vaihtaa sisällön ──
class Koti:
    def __init__(self, kpl=3):
        self.spotify, self.muisti = [kappale(n) for n in range(kpl)], [kappale(n) for n in range(kpl)]
        self.pakotetut, self.virhe, self.vajaa, self.portti = [], None, False, None
        self.hass, _ = _lista([])
        self.hass.config_entries.async_entries("music_assistant")[0].runtime_data.mass.send_command = self.komento

    async def komento(self, nimi, item_id, limit, offset, force_refresh=False, **_t):
        if force_refresh:
            self.pakotetut.append((nimi, item_id, offset))
            if self.portti:
                await self.portti.wait()
            if self.virhe:
                raise self.virhe
            if self.vajaa:
                return self.spotify[:1]
            self.muisti = list(self.spotify)
        return self.muisti[offset:offset + limit]

    async def avaa(self, valmis=True, **t):
        ok, r = await hallinta.Hallinta(self.hass, lambda _e: True).suorita("musiikki_lista", {"uri": LISTA, **t})
        if valmis:
            await asyncio.gather(*self.hass.tyot)
        return [x["nimi"][8:] for x in r["kappaleet"]], r.get("haettu"), r.get("haku")


@pytest.fixture
def kello(monkeypatch):
    k = N(nyt=1000.0)
    monkeypatch.setattr(MH, "time", N(monotonic=lambda: k.nyt, time=lambda: 1_798_460_000 + k.nyt))
    return k


def test_muokattu_soittolista_paivittyy(kello):
    async def aja():
        k = Koti()
        k.spotify = [k.spotify[2], k.spotify[0], kappale(9)]
        assert await k.avaa() == (["0", "1", "2"], None, "kaynnissa")       # vastaus ei odota Spotifya
        assert await k.avaa() == (["2", "0", "9"], 1_798_461_000, "valmis")
        assert k.pakotetut == [("music/playlists/playlist_tracks", "listaA0000000001", 0)]
    asyncio.run(aja())


def test_spotifya_ei_kysyta_turhaan(kello):
    async def aja():
        k = Koti()
        await k.avaa()
        kello.nyt += 299
        await k.avaa()
        assert len(k.pakotetut) == 1                    # avaus: 5 minuutin välein
        await k.avaa(tuore=True)
        assert len(k.pakotetut) == 2                    # käyttäjän pyyntö hakee heti
        kello.nyt += 19
        await k.avaa(tuore=True)
        assert len(k.pakotetut) == 2
        kello.nyt += 1
        await k.avaa(tuore=True)
        kello.nyt += 300
        await k.avaa()
        assert len(k.pakotetut) == 4
        for t in ({"alku": 50, "tuore": True}, {"uri": "library://album/12", "tuore": True}):
            assert (await k.avaa(**t))[1:] == (None, None)
        assert len(k.pakotetut) == 4                    # seuraava sivu ja albumi eivät hae
    asyncio.run(aja())


def test_sama_lista_vain_kerran_kerrallaan(kello):
    async def aja():
        k = Koti()
        k.portti = asyncio.Event()
        await k.avaa(valmis=False)
        kello.nyt += 1000
        assert (await k.avaa(valmis=False, tuore=True))[2] == "kaynnissa"
        await asyncio.sleep(0)
        assert len(k.pakotetut) == 1
        k.portti.set()
        kello.nyt = 1010.0
        assert (await k.avaa(valmis=False))[2] == "kaynnissa"
        await asyncio.gather(*k.hass.tyot)
        assert (await k.avaa())[2] == "valmis" and len(k.pakotetut) == 1
    asyncio.run(aja())


def test_epaonnistunut_haku_ei_vaita_tuoretta(kello, caplog):
    caplog.set_level(logging.DEBUG)

    async def aja():
        k = Koti()
        await k.avaa()
        eka = (await k.avaa())[1]
        for lisa in ({"virhe": RuntimeError("salainenlista")}, {"virhe": None, "vajaa": True}):
            vars(k).update(lisa)
            kello.nyt += 400
            await k.avaa()
            assert await k.avaa() == (["0", "1", "2"], eka, "virhe")        # vanha sisältö ja sen oma aika jäävät
    asyncio.run(aja())
    assert "salainenlista" not in caplog.text


def test_listojen_muisti_ei_kasva(kello):
    async def aja():
        k = Koti()
        for n in range(MH.LISTOJA + 30):
            await k.avaa(uri=f"library://playlist/{n}")
        await k.avaa()
        assert len(MH.Tuoreus.hae(k.hass)._listat) <= MH.LISTOJA + 1 and (await k.avaa())[2] == "valmis"
    asyncio.run(aja())


def test_enintaan_kaksi_hakua_ja_viimeksi_avattu_ensin(kello):
    async def aja():
        k = Koti()
        portit, valmiit = {n: asyncio.Event() for n in "12345"}, []

        async def komento(_nimi, item_id, force_refresh=False, **_t):
            if force_refresh:
                k.pakotetut.append(item_id)
                await portit[item_id].wait()
                valmiit.append(item_id)
            return k.muisti
        k.hass.config_entries.async_entries("music_assistant")[0].runtime_data.mass.send_command = komento

        async def avaa(n):
            r = await k.avaa(valmis=False, uri=f"library://playlist/{n}")
            for _ in range(5):
                await asyncio.sleep(0)
            return r[2]
        assert [await avaa(n) for n in "12345"] == ["kaynnissa"] * 5 and k.pakotetut == ["1", "2"]
        await avaa("3")                                 # avattiin uudelleen: ohittaa jonon
        await avaa("3")
        for n, seuraavaksi in (("1", "3"), ("2", "5"), ("3", "4")):
            portit[n].set()
            for _ in range(20):
                await asyncio.sleep(0)
            assert k.pakotetut[-1] == seuraavaksi and len(k.pakotetut) - len(valmiit) == 2
        portit["4"].set()
        portit["5"].set()
        while len(valmiit) < 5:
            await asyncio.sleep(0)
        await asyncio.gather(*k.hass.tyot)
        t = MH.Tuoreus.hae(k.hass)
        assert sorted(k.pakotetut) == list("12345") and [await avaa(n) for n in "12345"] == ["valmis"] * 5 and (t._haussa, t._jono) == (0, [])
    asyncio.run(aja())


def test_virhe_vapauttaa_paikan_ja_sammutus_ei_aloita_uutta(kello):
    async def aja():
        k = Koti()
        k.virhe = RuntimeError("x")
        for n in range(4):
            await k.avaa(valmis=False, uri=f"library://playlist/{n}")
        while MH.Tuoreus.hae(k.hass)._haussa:
            await asyncio.sleep(0)
        assert len(k.pakotetut) == 4
        k = Koti()
        k.portti = asyncio.Event()
        for n in range(4):
            await k.avaa(valmis=False, uri=f"library://playlist/{n}")
        await asyncio.sleep(0)
        for t in k.hass.tyot:
            t.cancel()
        await asyncio.gather(*k.hass.tyot, return_exceptions=True)
        assert len(k.hass.tyot) == 2 and len(k.pakotetut) == 2
    asyncio.run(aja())


def test_pitkan_listan_haulla_on_viisi_minuuttia():
    """1 400 kappaletta = noin 60 pyyntöä, ja Music Assistant lähettää yhden kahdessa sekunnissa: kaksi rinnakkaista mahtuu aikarajaan."""
    sivuja = 1400 // 50 + 1
    assert (1 + 2 * sivuja) * 2 * MH.HAKUJA <= MH.TUORE_S
