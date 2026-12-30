"""🎵 «Hae uudet Spotifysta» (Niko 28.12.2026) aidolla Home Assistantilla. Music Assistantin vastaukset ovat 2.11.2:n lähdekoodin muotoa
(controllers/music/controller.py start_sync, controllers/tasks/controller.py)."""
import asyncio
import types

import pytest

from custom_components.klevra import soittolistahaku as SH, spotify as S
from test_spotify_ha import h, lupa, ma  # noqa: F401

LAHDE = {"domain": "spotify", "instance_id": "spotify--Ab1", "enabled": True, "status": "loaded"}
TEHTAVA = "music_sync_spotify--Ab1_playlist"
LUPA = "musiikki_synkkaa"


@pytest.fixture
async def liitetty(hass, ma, monkeypatch, request, hass_storage):  # noqa: F811
    """Napin testeissä haku avattaessa on pois, jotta avaus ei hae itse. `test_itsestaan_*` käyttää oletusta."""
    if not request.node.name.startswith("test_itsestaan"):
        hass_storage[SH.VARASTO] = {"version": 1, "minor_version": 1, "key": SH.VARASTO, "data": {"itse": False}}
    monkeypatch.setattr(SH, "KYSELY_S", 0.01)
    ma.lahteet = [LAHDE]
    ma.providers.append(types.SimpleNamespace(domain="spotify"))
    ma.vastaus = {"music/sync": [{"id": TEHTAVA, "status": "pending"}], "tasks/get": {"id": TEHTAVA, "status": "running"}}

    async def kirjasto(_kutsu):
        return {"items": [{"name": "Aamu", "uri": "library://playlist/1"}]}
    from homeassistant.core import SupportsResponse

    hass.services.async_register("music_assistant", "get_library", kirjasto, supports_response=SupportsResponse.ONLY)
    return ma


async def tee(h, **tiedot):  # noqa: F811
    ok, t = await h.suorita(LUPA, tiedot)
    return t["soittolistahaku"] if ok else t["syy"]


async def haku(h):  # noqa: F811
    ok, t = await h.suorita("musiikki_soittolistat", {})
    assert ok and t["soittolistat"] == [{"nimi": "Aamu", "uri": "library://playlist/1"}]
    return t["haku"]


async def loppu(h):  # noqa: F811
    for _ in range(300):
        t = await haku(h)
        if t["tila"] != "kaynnissa":
            return t
        await asyncio.sleep(0.01)
    raise AssertionError(t)


async def test_haku_heti_ja_viimeksi(hass, h, liitetty, hass_storage):  # noqa: F811
    ma = liitetty  # noqa: F811
    assert await haku(h) == {"tila": "ei_tiedossa", "viimeksi": None, "uudelleen_s": 0, "syy": None, "itse": False, "itse_syy": None} and ma.istunnot == []
    t = await tee(h, **lupa(LUPA))
    assert t["aloitettu"] is True and t["haku"]["tila"] == "kaynnissa" and t["haku"]["viimeksi"] is None and 290 <= t["haku"]["uudelleen_s"] <= 300
    assert ma.lahetetyt("music/sync") == [{"media_types": ["playlist"], "providers": ["spotify--Ab1"]}]
    await asyncio.sleep(0.05)
    assert (await haku(h))["tila"] == "kaynnissa" and ma.lahetetyt("tasks/get")[0] == {"task_id": TEHTAVA}
    ma.vastaus["tasks/get"] = {"id": TEHTAVA, "status": "success"}
    t = await loppu(h)
    assert t["tila"] == "valmis" and t["viimeksi"] > 1.7e9 and t["syy"] is None
    await asyncio.sleep(0.05)
    assert ma.auki == 0 and {k for k, _ in ma.komennot} == {"config/providers", "music/sync", "tasks/get"}
    # Uudelleenkäynnistys: viimeinen haku ja väli muistetaan.
    await S.pysayta(hass)
    hass.data[S.KYTKIN] = True
    u = await haku(h)
    assert u["viimeksi"] == t["viimeksi"] and u["uudelleen_s"] > 290 and u["tila"] == "ei_tiedossa"
    assert (await tee(h, **lupa(LUPA)))["aloitettu"] is False and len(ma.lahetetyt("music/sync")) == 1


async def test_enintaan_kerran_viidessa_minuutissa(hass, h, liitetty, monkeypatch):  # noqa: F811
    ma = liitetty  # noqa: F811
    ma.vastaus["tasks/get"] = {"status": "success"}
    tulokset = await asyncio.gather(*(tee(h, **lupa(LUPA)) for _ in range(3)))
    assert sorted(t["aloitettu"] for t in tulokset) == [False, False, True] and len(ma.lahetetyt("music/sync")) == 1
    await loppu(h)
    assert (await tee(h, **lupa(LUPA)))["aloitettu"] is False and len(ma.istunnot) == 1
    k = hass.data[S.AVAIN].haku
    k._muisti["alku"] -= SH.VALI_S - 5
    assert (await tee(h, **lupa(LUPA)))["aloitettu"] is False
    k._muisti["alku"] -= 6
    assert (await haku(h))["uudelleen_s"] == 0 and (await tee(h, **lupa(LUPA)))["aloitettu"] is True and len(ma.lahetetyt("music/sync")) == 2
    await loppu(h)
    k._muisti["alku"] += 9000                              # kello siirtyi taaksepäin: ei esty pysyvästi
    assert (await haku(h))["uudelleen_s"] == 0


async def test_vain_omistajan_vahvistuksella_ja_kytkimella(hass, h, liitetty):  # noqa: F811
    ma = liitetty  # noqa: F811
    assert await tee(h) == "vahvistus_tarvitaan" and await tee(h, **lupa("spotify_aloita")) == "vahvistus_tarvitaan"
    assert await tee(h, **lupa(LUPA, vahvistettu_aika=1)) == "vahvistus_vanhentunut"
    h.rajattu = lambda: True
    assert await tee(h, **lupa(LUPA)) == "vain_omistaja" and await haku(h) is None
    h.rajattu = lambda: False
    hass.data[S.KYTKIN] = False
    assert await tee(h, **lupa(LUPA)) == "ei_kaytossa" and await haku(h) is None
    assert ma.istunnot == [] and ma.komennot == []


@pytest.mark.parametrize("muutos,syy,haettu", [
    ({"lahteet": []}, "spotify_puuttuu", False), ({"lahteet": [{**LAHDE, "enabled": False}]}, "spotify_puuttuu", False),
    ({"lahteet": [{**LAHDE, "status": "auth_required"}]}, "spotify_puuttuu", False),
    ({"virhe": {"music/sync": 22}}, "ei_oikeutta", True), ({"vastaus": {"music/sync": []}}, "soittolistahaku_pois", True), ({"versio": "2.10.9"}, "ma_versio_ei_tuettu", False)])
async def test_ei_alkanut(hass, h, liitetty, muutos, syy, haettu):  # noqa: F811
    ma = liitetty  # noqa: F811
    for k, v in muutos.items():
        setattr(ma, k, v)
    assert await tee(h, **lupa(LUPA)) == syy
    await asyncio.sleep(0.05)
    t = await haku(h)
    assert ma.auki == 0 and t["tila"] == "ei_tiedossa" and t["viimeksi"] is None and (t["uudelleen_s"] > 0) is haettu


@pytest.mark.parametrize("vastaus,syy", [({"status": "failed", "last_error": "Salainen teksti"}, "ma_virhe"), ({"status": "cancelled"}, "ma_virhe"), (None, "ma_virhe")])
async def test_epaonnistunut_haku_ei_ole_viimeisin(hass, h, liitetty, vastaus, syy):  # noqa: F811
    liitetty.vastaus["tasks/get"] = vastaus
    await tee(h, **lupa(LUPA))
    t = await loppu(h)
    assert (t["tila"], t["syy"], t["viimeksi"]) == ("virhe", syy, None) and "Salainen" not in str(t)


async def test_seuranta_loppuu(hass, h, liitetty, monkeypatch):  # noqa: F811
    monkeypatch.setattr(SH, "KESTO_S", 0.05)
    await tee(h, **lupa(LUPA))
    assert (await loppu(h))["syy"] == "aikaraja"
    await asyncio.sleep(0.05)
    assert liitetty.auki == 0


@pytest.mark.parametrize("purku", [True, False])
async def test_kytkin_pois_tai_purku_sulkee_yhteyden(hass, h, liitetty, purku):  # noqa: F811
    ma = liitetty  # noqa: F811
    await tee(h, **lupa(LUPA))
    await asyncio.sleep(0.03)
    assert ma.auki == 1
    s = hass.data[S.AVAIN]
    if purku:
        await S.pysayta(hass)
        assert not s.haku.kesken                           # purku odottaa seurannan loppuun
    else:
        S.aseta_kytkin(hass, False)
    await asyncio.sleep(0.1)
    n = len(ma.komennot)
    await asyncio.sleep(0.05)
    assert ma.auki == 0 and len(ma.komennot) == n and s.haku.syy == "peruttu"


async def test_itsestaan_oletuksena_ja_omistaja_ottaa_pois(hass, h, liitetty):  # noqa: F811
    """🔴 Oletus päällä: avaus hakee taustalla enintään viiden minuutin välein. Omistajan «ei» pysyy uudelleenkäynnistyksen yli."""
    ma = liitetty  # noqa: F811
    ma.vastaus["tasks/get"] = {"status": "success"}

    async def avaa():
        t = await haku(h)
        await asyncio.sleep(0.05)
        return t
    t = await avaa()
    assert t["itse"] is True and t["tila"] == "kaynnissa" and len(ma.lahetetyt("music/sync")) == 1     # lukija jää seuraamaan
    assert (await loppu(h))["tila"] == "valmis"
    await avaa()
    assert len(ma.lahetetyt("music/sync")) == 1                    # juuri haettu
    await S.pysayta(hass)
    hass.data[S.KYTKIN] = True
    assert (await avaa())["itse"] is True and len(ma.lahetetyt("music/sync")) == 1
    k = hass.data[S.AVAIN].haku
    k._muisti["alku"] -= SH.VALI_S - 5
    await avaa()
    assert len(ma.lahetetyt("music/sync")) == 1
    k._muisti["alku"] -= 10
    await asyncio.gather(haku(h), haku(h))                         # kaksi avausta, yksi haku
    await loppu(h)
    await asyncio.sleep(0.05)
    assert len(ma.lahetetyt("music/sync")) == 2 and ma.auki == 0
    # Omistaja ottaa pois, vain vahvistettuna: ei hakua nyt, avattaessa eikä uudelleenkäynnistyksen jälkeen.
    k._muisti["alku"] -= 2 * SH.VALI_S
    k._itse_yritys = None
    assert await tee(h, itse=False) == "vahvistus_tarvitaan" and k.itse is True
    t = await tee(h, **lupa(LUPA, itse=False))
    assert t["aloitettu"] is False and t["haku"]["itse"] is False
    await avaa()
    await S.pysayta(hass)
    hass.data[S.KYTKIN] = True
    assert (await avaa())["itse"] is False and len(ma.lahetetyt("music/sync")) == 2
    t = await tee(h, **lupa(LUPA, itse=True))                      # takaisin päälle hakee heti
    assert t["aloitettu"] is True and t["haku"]["itse"] is True
    await loppu(h)


async def test_itsestaan_kytkin_pois_ja_virhe(hass, h, liitetty):  # noqa: F811
    ma = liitetty  # noqa: F811
    ma.vastaus["tasks/get"] = {"status": "success"}
    await haku(h)
    await loppu(h)
    k = hass.data[S.AVAIN].haku
    k._muisti["alku"] -= 2 * SH.VALI_S
    hass.data[S.KYTKIN] = False
    assert await haku(h) is None
    await asyncio.sleep(0.05)
    assert len(ma.lahetetyt("music/sync")) == 1
    hass.data[S.KYTKIN] = True
    lahteet = ma.lahteet
    ma.lahteet = []
    k._itse_yritys = None
    n0 = len(ma.istunnot)
    await haku(h)
    await asyncio.sleep(0.05)
    n = len(ma.istunnot)
    t = await haku(h)                                              # jokainen avaus ei yritä uudelleen, eikä liittämätön Spotify ole vika
    await asyncio.sleep(0.05)
    assert (t["tila"], t["syy"]) == ("valmis", None) and len(ma.istunnot) == n == n0 + 1
    assert t["itse_syy"] == "spotify_puuttuu"                      # mutta omistaja näkee, miksi uudet listat eivät tule
    k._itse_yritys, ma.lahteet = None, lahteet
    k._muisti["alku"] -= 2 * SH.VALI_S
    await haku(h)
    assert (await loppu(h))["itse_syy"] is None                    # onnistunut haku poistaa syyn
    k._muisti["alku"] -= 2 * SH.VALI_S
    k._itse_yritys = None
    ma.vastaus["music/sync"] = []
    await haku(h)
    await asyncio.sleep(0.05)
    t = await haku(h)                                              # oikea vika näkyy syynä
    assert (t["tila"], t["syy"]) == ("virhe", "soittolistahaku_pois")
    # 🔴 a1260 30.12.2026: vanha «Spotify puuttuu» ei jää näkyviin, kun uusi yritys epäonnistuu muusta syystä.
    k._itse_yritys, k._itse_syy = None, "spotify_puuttuu"
    k._muisti["alku"] -= 2 * SH.VALI_S
    await haku(h)
    await asyncio.sleep(0.05)
    t = await haku(h)
    assert (t["syy"], t["itse_syy"]) == ("soittolistahaku_pois", None) and 110 <= t["uudelleen_s"] <= 120      # toinen virhe: väli kasvaa
    k._muisti["virheita"] = 0
    await k._kirjaa(**k._virhe())
    k._muisti["alku"] = SH.time.time()
    t = await haku(h)
    assert 50 <= t["uudelleen_s"] <= 60                            # mitään ei haettu: omistaja korjaa asetuksen ja yrittää heti
    k._itse_yritys = None
    k._muisti["alku"] -= 2 * SH.VALI_S
    ma.lahteet = []
    await haku(h)
    await asyncio.sleep(0.05)
    assert (await haku(h))["itse_syy"] == "spotify_puuttuu"
    t = await tee(h, **lupa(LUPA, itse=False))                     # haku avattaessa on pois: sen syy ei kiinnosta
    assert t["haku"]["itse"] is False and t["haku"]["itse_syy"] is None


async def test_itsestaan_uusi_haku_viiden_minuutin_paasta(hass, h, liitetty):  # noqa: F811
    """🔴 Niko 30.12.2026: paneeli luki listat klo 8.16, ja sovellus avattiin klo 8.21. Uusi lista ei tullut, koska väli oli puoli tuntia."""
    ma = liitetty  # noqa: F811
    ma.vastaus["tasks/get"] = {"status": "success"}
    await haku(h)
    await loppu(h)
    k = hass.data[S.AVAIN].haku
    for siirto, hakuja in ((290, 1), (15, 2)):
        k._muisti["alku"] -= siirto
        k._itse_yritys -= siirto
        await haku(h)
        await loppu(h)
        await asyncio.sleep(0.05)                                  # yhteys sulkeutuu tilan jälkeen
        assert len(ma.lahetetyt("music/sync")) == hakuja and ma.auki == 0


async def test_itsestaan_epaonnistunut_yritys_ei_vie_vuoroa(hass, h, liitetty):  # noqa: F811
    ma = liitetty  # noqa: F811
    ma.vastaus["tasks/get"] = {"status": "failed"}
    await haku(h)
    t = await loppu(h)
    assert (t["tila"], t["syy"], t["viimeksi"]) == ("virhe", "ma_virhe", None) and 50 <= t["uudelleen_s"] <= 60
    k = hass.data[S.AVAIN].haku
    ma.vastaus["tasks/get"] = {"status": "success"}
    k._muisti["alku"] -= 70
    k._itse_yritys -= 70
    await haku(h)
    t = await loppu(h)
    assert t["tila"] == "valmis" and len(ma.lahetetyt("music/sync")) == 2 and t["uudelleen_s"] > 280
    # Yhteys ei auennut: yritys ei päässyt Spotifyhin asti.
    k._muisti["alku"] -= 310
    lahteet, ma.lahteet = ma.lahteet, []
    k._itse_yritys -= 310
    await haku(h)
    await asyncio.sleep(0.05)
    n, ma.lahteet = len(ma.istunnot), lahteet
    await haku(h)
    await asyncio.sleep(0.05)
    assert len(ma.istunnot) == n
    k._itse_yritys -= 70
    await haku(h)
    await asyncio.sleep(0.05)
    assert len(ma.istunnot) == n                                   # Spotify puuttui: hallinnoijan yhteyttä ei avata minuutin välein
    k._itse_yritys -= 240
    await haku(h)
    await loppu(h)
    assert len(ma.lahetetyt("music/sync")) == 3


async def test_itsestaan_perakkaiset_virheet_harventavat(hass, h, liitetty):  # noqa: F811
    """🔴 a1260 30.12.2026: Spotifyn pyyntörajan jälkeen ei yritetä minuutin välein. Laskuri säilyy uudelleenkäynnistyksen yli, onnistuminen nollaa."""
    ma = liitetty  # noqa: F811
    ma.vastaus["tasks/get"] = {"status": "failed"}
    for vali in (60, 120, 240, 300, 300):
        await haku(h)
        t = await loppu(h)
        await asyncio.sleep(0.05)
        assert vali - 10 <= t["uudelleen_s"] <= vali
        if vali == 120:
            await _alusta(hass)
            assert vali - 10 <= (await haku(h))["uudelleen_s"] <= vali
        k = hass.data[S.AVAIN].haku
        k._muisti["alku"] -= vali + 5
        k._itse_yritys = None
    ma.vastaus["tasks/get"] = {"status": "success"}
    await haku(h)
    await loppu(h)
    assert k._muisti["virheita"] == 0


async def _alusta(hass):
    await S.pysayta(hass)
    hass.data[S.KYTKIN] = True


async def test_itsestaan_lukuvirhe_ei_hae_eika_havita_valintaa(hass, h, liitetty, hass_storage, monkeypatch):  # noqa: F811
    """🔴 a1260 29.12.2026: omistajan «ei» on levyllä, mutta sitä ei voi lukea."""
    from homeassistant.helpers.storage import Store

    ma = liitetty  # noqa: F811
    ma.vastaus["tasks/get"] = {"status": "success"}
    hass_storage[SH.VARASTO] = {"version": 1, "minor_version": 1, "key": SH.VARASTO, "data": {"itse": False}}
    await _alusta(hass)
    aito = Store.async_load

    async def kaatuu(self):
        if self.key == SH.VARASTO:
            raise OSError
        return await aito(self)
    with monkeypatch.context() as mp:
        mp.setattr(Store, "async_load", kaatuu)
        assert (await haku(h))["itse"] is False
        await asyncio.sleep(0.05)
        assert ma.istunnot == []
        assert (await tee(h, **lupa(LUPA)))["aloitettu"] is True               # omistajan oma painallus toimii
        await loppu(h)
    assert hass_storage[SH.VARASTO]["data"] == {"itse": False}
    await _alusta(hass)
    assert (await haku(h))["itse"] is False


async def test_itsestaan_vioittunut_tiedosto_ei_hae(hass, h, liitetty, monkeypatch, tmp_path):  # noqa: F811
    """🔴 Home Assistant siirtää vioittuneen tiedoston sivuun ja palauttaa None: valinta voi olla «ei»."""
    from homeassistant.helpers.storage import Store

    (tmp_path / f"{SH.VARASTO}.corrupt.2026").write_text("{")
    with monkeypatch.context() as mp:
        mp.setattr(Store, "path", property(lambda self: str(tmp_path / self.key)))
        assert (await haku(h))["itse"] is False
        await asyncio.sleep(0.05)
        assert liitetty.istunnot == []


async def test_itsestaan_tallennusvirhe_kerrotaan(hass, h, liitetty, monkeypatch):  # noqa: F811
    from homeassistant.helpers.storage import Store
    from homeassistant.util.file import WriteError

    ma = liitetty  # noqa: F811
    ma.vastaus["tasks/get"] = {"status": "success"}
    await haku(h)
    await loppu(h)

    aito = Store._async_write_data

    async def kaatuu(self, d):
        """Home Assistant ottaa tämän itse kiinni ja vain kirjaa sen lokiin."""
        if self.key == SH.VARASTO:
            raise WriteError
        await aito(self, d)
    with monkeypatch.context() as mp:
        mp.setattr(Store, "_async_write_data", kaatuu)
        assert await tee(h, **lupa(LUPA, itse=False)) == "tallennus_ei_onnistunut" and (await haku(h))["itse"] is True
    assert (await tee(h, **lupa(LUPA, itse=False)))["haku"]["itse"] is False


async def test_itsestaan_valinta_ja_kirjaus_yhta_aikaa(hass, h, liitetty, hass_storage, monkeypatch):  # noqa: F811
    """🔴 a1260 29.12.2026: taustahaku kirjaa ajan samalla, kun omistaja ottaa haun pois. Levy on hidas."""
    from homeassistant.helpers.storage import Store

    liitetty.vastaus["tasks/get"] = {"status": "success"}
    await haku(h)
    await loppu(h)
    k, aito = hass.data[S.AVAIN].haku, Store._async_write_data

    async def hidas(self, d):
        if self.key == SH.VARASTO:
            await asyncio.sleep(0.02)
        await aito(self, d)
    with monkeypatch.context() as mp:
        mp.setattr(Store, "_async_write_data", hidas)
        for viive in (0, 0.005, 0.015):
            async def kirjaa():
                await asyncio.sleep(viive)
                await k._kirjaa(viimeksi=1.0)
            await k._valitse(True)
            await asyncio.gather(k._valitse(False), kirjaa())
            assert k.itse is False and hass_storage[SH.VARASTO]["data"] == {**k._muisti, "itse": False}
            await k._valitse(True)
            await asyncio.gather(k._kirjaa(viimeksi=2.0), k._valitse(False))
            assert k.itse is False and hass_storage[SH.VARASTO]["data"]["itse"] is False


async def test_vahvistus_levylla(hass, h, liitetty, hass_storage, monkeypatch):  # noqa: F811
    from homeassistant.helpers.storage import Store
    from homeassistant.util.file import WriteError

    s, lataus = S.hae(hass), Store.async_load
    a, b, c = (lupa(LUPA) for _ in range(3))

    async def hidas(self):
        await asyncio.sleep(0.03)                 # toinen ehtii kirjoittaa ennen kuin ensimmäinen lukee takaisin
        return await lataus(self)

    async def kaatuu(self, d):
        raise WriteError
    with monkeypatch.context() as mp:
        mp.setattr(Store, "async_load", hidas)
        await asyncio.gather(s._vahvistus(LUPA, a), s._vahvistus(LUPA, b))         # kaksi eri painallusta yhtä aikaa
        assert {a["vahvistus_id"], b["vahvistus_id"]} <= set(hass_storage[S.VARASTO]["data"])
        mp.setattr(Store, "_async_write_data", kaatuu)
        with pytest.raises(S.SpotifyVirhe, match="vahvistus_tarvitaan"):              # käyttöä ei saatu levylle: työtä ei aloiteta
            await s._vahvistus(LUPA, c)


async def test_itsestaan_ei_tuen_luvusta_eika_kesken_liitoksen(hass, h, liitetty):  # noqa: F811
    ma = liitetty  # noqa: F811
    ma.vastaus["tasks/get"] = {"status": "success"}
    ok, t = await h.suorita("musiikki_soittolistat", {"ei_hakua": True})
    await asyncio.sleep(0.05)
    assert ok and t["haku"]["tila"] == "ei_tiedossa" and ma.istunnot == []
    s = hass.data[S.AVAIN]
    s.tila_ = "kaynnissa"
    await haku(h)
    await asyncio.sleep(0.05)
    assert ma.istunnot == []
    s.tila_ = "ei_kaynnissa"
    assert (await haku(h))["tila"] == "kaynnissa"
    await loppu(h)


@pytest.mark.parametrize("syy,vika", [("omistajalla_ei_tunnusta", False), ("omistaja_puuttuu", False), ("ma_versio_ei_tuettu", False), ("ma_ei_vastaa", True)])
async def test_itsestaan_puute_ei_ole_avaajan_vika(hass, h, liitetty, monkeypatch, syy, vika):  # noqa: F811
    async def ei(*_a, **_k):
        raise S.SpotifyVirhe(syy)
    monkeypatch.setattr(S.MaYhteys, "avaa", ei)
    await haku(h)
    await asyncio.sleep(0.05)
    t = await haku(h)
    assert (t["tila"], t["syy"]) == (("virhe", syy) if vika else ("ei_tiedossa", None))
    assert await tee(h, **lupa(LUPA)) == syy                       # omistajan painallus kertoo syyn aina


async def test_valinta_ja_kirjaus_yhta_aikaa(hass, h, liitetty, monkeypatch):  # noqa: F811
    """🔴 a1260 29.12.2026: omistaja ottaa haun pois samalla hetkellä, kun taustahaku kirjaa aikansa. Valinta jää levylle eikä turhaa virhettä tule."""
    from homeassistant.helpers.storage import Store

    liitetty.vastaus["tasks/get"] = {"status": "success"}
    await haku(h)
    await loppu(h)
    x = hass.data[S.AVAIN].haku
    aito = Store._async_write_data

    async def hidas(self, d):
        if self.key == SH.VARASTO:
            await asyncio.sleep(0.03)
        await aito(self, d)
    for viive in (0, 0.01):
        await x._valitse(True)
        with monkeypatch.context() as mp:
            mp.setattr(Store, "_async_write_data", hidas)
            for eka, toka in ((x._valitse(False), x._kirjaa(viimeksi=111.0)), (x._kirjaa(viimeksi=222.0), x._valitse(False))):
                a = asyncio.ensure_future(eka)
                await asyncio.sleep(viive)
                await asyncio.gather(a, toka)
                assert x._muisti["itse"] is False
                levy = await Store(hass, 1, SH.VARASTO).async_load()
                assert levy["itse"] is False and levy["viimeksi"] == x._muisti["viimeksi"]
