"""Http-asetuksen vahvistus Home Assistantin OMALLA kaupalla (2026.12: stable/pending, palautus 5 min). Vain uusissa HA-versioissa.

Klevra vahvistaa vain itse kirjoittamansa koekäytön ja vasta, kun yhteys toimii. Muuten HA perii asetuksen takaisin."""
import asyncio
from datetime import timedelta

import pytest

pytest.importorskip("homeassistant.components.http.config")

from homeassistant.components.http.config import HTTPConfigStore, async_get_and_load_store  # noqa: E402
from homeassistant.util import dt as dt_util  # noqa: E402

from custom_components.klevra import etayhteys as E, http_tallennus as H, portti8123 as P  # noqa: E402

OSOITE = "https://abcd1234-koti.klevra.io"


async def _kaynnista_uudelleen(hass, palautus=True):
    """Uusi käynnistys: kauppa luetaan levyltä ja asetus otetaan käyttöön kuten HA:n async_load_config tekee."""
    for avain in [a for a, v in hass.data.items() if isinstance(v, HTTPConfigStore)]:
        hass.data[avain].async_cancel_revert()
        hass.data.pop(avain)
    hass.data.pop(H.UUSI_AVAIN, None)
    k = await async_get_and_load_store(hass)
    await k.async_activate_config()
    if palautus and k.active_config_type.value == "pending":
        k.async_schedule_revert_to_stable()
    return k


@pytest.fixture
async def kauppa(hass, hass_storage):
    k = await _kaynnista_uudelleen(hass)
    yield k
    for v in list(hass.data.values()):
        if isinstance(v, HTTPConfigStore):
            v.async_cancel_revert()


def _vastaa(*tulokset):
    loki = []

    async def toimii(hass, merkki):
        loki.append(dict(merkki))
        return tulokset[min(len(loki), len(tulokset)) - 1]
    toimii.loki = loki
    return toimii


async def _heti(_s):
    return None


async def _vaihe(hass, kaytto=H.ETAYHTEYS):
    return (await H.asetuksen_tila(hass, kaytto))["http_vaihe"]


async def test_vahvistetaan_vasta_kun_yhteys_toimii(hass, kauppa):
    assert await _vaihe(hass) == "puuttuu"
    assert await H.varmista(hass, OSOITE) == "odottaa"
    assert await _vaihe(hass) == "odottaa_kaynnistysta" and await H.kunnossa(hass) is False
    ei = _vastaa(True)
    assert await H.vahvista_kun_toimii(hass, toimii=ei, odota=_heti) is False and not ei.loki   # ei vielä käytössä
    k = await _kaynnista_uudelleen(hass)
    t = await H.asetuksen_tila(hass)
    assert t["http_vaihe"] == "odottaa_vahvistusta" and t["http_peruuntuu"] == k.revert_deadline.isoformat()
    assert OSOITE not in str(t)
    koe, vaiheet = _vastaa(False, False, True), []

    async def odota(_s):
        vaiheet.append((k.pending is not None, await _vaihe(hass)))
    assert await H.vahvista_kun_toimii(hass, toimii=koe, odota=odota) is True
    assert vaiheet == [(True, "odottaa_vahvistusta")] * 2 and koe.loki[0]["osoite"] == OSOITE
    assert k.pending is None and k.revert_deadline is None and H.riittaa(k.stable)
    assert await _vaihe(hass) == "kunnossa"
    assert await H.varmista(hass, OSOITE) == "ok"


async def test_yhteys_ei_toimi_ha_perii_ja_tila_kertoo_sen(hass, kauppa):
    await H.varmista(hass, OSOITE)
    k = await _kaynnista_uudelleen(hass)
    kello = [dt_util.utcnow()]

    async def odota(s):
        kello[0] += timedelta(seconds=s)
    koe = _vastaa(False)
    assert await H.vahvista_kun_toimii(hass, toimii=koe, odota=odota, nyt=lambda: kello[0]) is False
    assert 50 <= len(koe.loki) <= 60 and k.pending is not None and k.revert_deadline is not None   # HA:n palautus jäi voimaan
    kutsut = []
    hass.services.async_register("homeassistant", "restart", lambda c: kutsut.append(c))
    await k._async_revert_to_stable(dt_util.utcnow())
    await hass.async_block_till_done()
    assert len(kutsut) == 1
    k = await _kaynnista_uudelleen(hass)
    assert k.active_config_type.value == "stable" and not H.riittaa(k.stable)
    assert await H.asetuksen_tila(hass) == {"http_vaihe": "peruuntunut", "http_syy": "ei_vahvistettu"}
    assert await H.vahvista_kun_toimii(hass, toimii=_vastaa(True), odota=_heti) is False
    assert await H.varmista(hass, OSOITE) == "odottaa" and await _vaihe(hass) == "odottaa_kaynnistysta"   # uusi yritys


async def test_kayttajan_muutosta_ei_vahvisteta_eika_korvata(hass, kauppa, monkeypatch):
    from homeassistant.components.http.config import HTTP_STORAGE_SCHEMA

    # Käyttäjän oma portti, ja käyttäjän käsin kirjoittama täsmälleen sama asetus kuin Klevran: kumpikaan ei ole Klevran.
    # Sama asetus ilman merkkiä on vahdille silti ehdokas (vanhan lisäosan kirjoittama näyttää samalta), joten tila kertoo saman kuin vahti.
    for oma, vaihe in (({"server_port": 8124}, "muu_muutos_odottaa"), (H.tavoite(kauppa.stable), "odottaa_vahvistusta")):
        k = await _kaynnista_uudelleen(hass)
        await k.async_set_pending(HTTP_STORAGE_SCHEMA(oma))
        k = await _kaynnista_uudelleen(hass)
        _ymparisto(monkeypatch, lisaosa=False)                    # täsmälleen sama asetus ei riitä ilman käynnissä olevaa etäyhteyttä
        hass.data[H.OSOITE_AVAIN] = OSOITE
        assert await _vahvista(hass) is False
        assert k.pending is not None and k.active_config_type.value == "pending"
        assert await _vaihe(hass) == vaihe
        k.async_cancel_revert()
    await k.async_set_pending(HTTP_STORAGE_SCHEMA({"server_port": 8124}))
    ennen = dict(k.pending)
    with pytest.raises(H.MuuMuutos):
        await H.varmista(hass, OSOITE)
    with pytest.raises(H.Ristiriita):
        await H.salli_silmukka(hass)
    assert await H.peru_oma(hass) is True and k.pending == ennen


async def test_vanha_merkki_ei_kelpaa_kayttajan_uuteen_muutokseen(hass, kauppa):
    """Klevran koekäyttö peruuntui, ja käyttäjä tallensi samat arvot itse: vahvistus on käyttäjän."""
    from homeassistant.components.http.config import HTTP_STORAGE_SCHEMA

    await H.varmista(hass, OSOITE)
    k = await _kaynnista_uudelleen(hass)
    merkki = await H._merkki(hass)
    await k.async_set_pending(None)
    await k.async_set_pending(HTTP_STORAGE_SCHEMA(H.tavoite(k.stable)))
    k = await _kaynnista_uudelleen(hass)
    assert await H.vahvista_kun_toimii(hass, toimii=_vastaa(True), odota=_heti) is False and k.pending is not None
    # Sama leima, mutta mukana jotain muuta kuin Klevran kentät.
    k.pending["created_at"] = merkki["luotu"]
    assert H.on_oma(k, merkki) is True
    k.pending["server_port"] = 8124
    assert await H.vahvista_kun_toimii(hass, toimii=_vastaa(True), odota=_heti) is False and k.pending is not None


async def test_asetus_vaihtuu_kokeilun_aikana(hass, kauppa):
    from homeassistant.components.http.config import HTTP_STORAGE_SCHEMA

    await H.varmista(hass, OSOITE)
    k = await _kaynnista_uudelleen(hass)

    async def toimii(_h, _m):
        await k.async_set_pending(HTTP_STORAGE_SCHEMA({**H.tavoite(k.stable), "server_port": 8124}))
        return True
    assert await H.vahvista_kun_toimii(hass, toimii=toimii, odota=_heti) is False
    assert k.pending["server_port"] == 8124 and not H.riittaa(k.stable)


async def test_talla_kaynnistyksella_kirjoitettu_ei_ole_kaytossa(hass, kauppa):
    """HA jättää active_config_type = pending, vaikka käyttäjän koekäyttö hylättiin: Klevran uusi asetus tarvitsee silti käynnistyksen."""
    from homeassistant.components.http.config import HTTP_STORAGE_SCHEMA

    await kauppa.async_set_pending(HTTP_STORAGE_SCHEMA({"server_port": 8124}))
    k = await _kaynnista_uudelleen(hass)
    await k.async_set_pending(None)
    assert k.active_config_type.value == "pending"
    assert await H.varmista(hass, OSOITE) == "odottaa" and await H.varmista(hass, OSOITE) == "odottaa"
    assert await H.kunnossa(hass) is False
    assert await H.vahvista_kun_toimii(hass, toimii=_vastaa(True), odota=_heti) is False and k.pending is not None


async def test_kaksi_kayttoa_molempien_on_toimittava(hass, kauppa, monkeypatch):
    await H.varmista(hass, OSOITE)
    assert await H.salli_silmukka(hass) == "odottaa"
    m = await H._merkki(hass)
    assert m["kaytot"] == ["etayhteys", "portti8123"] and m["osoite"] == OSOITE
    kysytyt, tulos = [], {}

    async def vastaako(_h, url):
        kysytyt.append(url)
        return tulos.get(url, False)

    async def portti(_h):
        return "kaynnissa"
    monkeypatch.setattr(H, "_vastaako", vastaako)
    monkeypatch.setattr(P, "kaynnista", portti)
    ulko, sisa = OSOITE, "http://127.0.0.1:8123"
    tulos[ulko] = True
    assert await H._toimii(hass, m) is False
    tulos.update({ulko: False, sisa: True})
    assert await H._toimii(hass, m) is False
    tulos[ulko] = True
    assert await H._toimii(hass, m) is True and set(kysytyt) == {ulko, sisa}
    for rikki in ({"kaytot": []}, {"kaytot": ["muu"]}, {"kaytot": ["etayhteys"], "osoite": None},
                  {"kaytot": ["etayhteys"], "osoite": "https://vieras.example.com"}):
        assert await H._toimii(hass, rikki) is False


@pytest.fixture
async def oma_koti(hass, socket_enabled):
    """Oikea HTTP-palvelin HA:n omalla sovelluksella; julkisen osoitteen tilalla 127.0.0.1."""
    from aiohttp.test_utils import TestServer
    from homeassistant.setup import async_setup_component

    assert await async_setup_component(hass, "http", {})
    hass.http.app._router.freeze = lambda: None                   # sama kuin HA:n omassa käynnistyksessä: reittejä voi lisätä myöhemmin
    p = TestServer(hass.http.app, host="127.0.0.1")
    await p.start_server()
    yield str(p.make_url("")).rstrip("/")
    await p.close()


async def test_osoite_vie_omaan_kotiin(hass, oma_koti):
    assert await H._vastaako(hass, oma_koti) is True
    assert hass.data[H.KOE_AVAIN] == {}                          # tunniste on käytetty


async def test_vieras_vastaus_ei_kelpaa(hass, aioclient_mock, monkeypatch):
    monkeypatch.setattr(H, "_rekisteroi_koe", lambda h: h.data.setdefault(H.KOE_AVAIN, {}))
    monkeypatch.setattr(H.secrets, "token_urlsafe", lambda n: "satunnainen")
    url = OSOITE + H.KOE_POLKU + "/satunnainen"
    for tila, runko, odotus in ((200, "satunnainen", True), (200, "muu", False), (200, "", False), (200, '{"start_url": "/"}', False),
                                (400, "satunnainen", False), (404, "", False), (502, "satunnainen", False), (302, "satunnainen", False)):
        aioclient_mock.clear_requests()
        aioclient_mock.get(url, status=tila, text=runko)
        assert await H._vastaako(hass, OSOITE) is odotus, (tila, runko)
    aioclient_mock.clear_requests()
    aioclient_mock.get(url, exc=asyncio.TimeoutError())
    assert await H._vastaako(hass, OSOITE) is False and hass.data[H.KOE_AVAIN] == {}


async def test_kokeen_tunniste_on_kertakayttoinen_lyhytikainen_eika_paljasta_mitaan(hass, oma_koti):
    from homeassistant.helpers.aiohttp_client import async_get_clientsession

    async def hae(tunniste):
        async with async_get_clientsession(hass).get(f"{oma_koti}{H.KOE_POLKU}/{tunniste}") as v:
            return v.status, await v.text(), v.headers.get("Cache-Control")
    async with async_get_clientsession(hass).get(oma_koti + "/api/klevra/olematon") as v:
        olematon = (v.status, await v.text(), v.headers.get("Cache-Control"))
    H._rekisteroi_koe(hass)
    H._rekisteroi_koe(hass)
    kokeet = hass.data[H.KOE_AVAIN]
    assert await hae("arvattu") == olematon and olematon[0] == 404
    kokeet["t"] = ("luku", hass.loop.time() + 5)
    assert await hae("t") == (200, "luku", "no-store")
    assert await hae("t") == olematon                             # toinen kerta
    kokeet["t"] = ("luku", hass.loop.time() - 1)
    assert await hae("t") == olematon and kokeet == {}            # vanhentunut


# ── Merkitön koekäyttö: vanha lisäosa kirjoitti asetuksen, uusi versio käynnistyy samalla ──

async def _merkiton(hass, silmukka=False, **muuta):
    from homeassistant.components.http.config import HTTP_STORAGE_SCHEMA

    k = await async_get_and_load_store(hass)
    await k.async_set_pending(HTTP_STORAGE_SCHEMA({**(H.tavoite_silmukka if silmukka else H.tavoite)(k.stable), **muuta}))
    return await _kaynnista_uudelleen(hass)


def _ymparisto(monkeypatch, *, lisaosa=True, osoite=True):
    kysytyt = []

    async def vastaako(_h, url):
        kysytyt.append(url)
        return osoite

    async def kaynnissa(_h):
        return lisaosa

    async def portti(_h):
        return "kaynnissa"
    monkeypatch.setattr(H, "_vastaako", vastaako)
    monkeypatch.setattr(E, "lisaosa_kaynnissa", kaynnissa)
    monkeypatch.setattr(P, "kaynnista", portti)
    return kysytyt


async def _vahvista(hass):
    """Kello kulkee odotusten mukana: kieltävä tulos tulee koko koekäytön kokeilemisen jälkeen."""
    kello = [dt_util.utcnow()]

    async def odota(s):
        kello[0] += timedelta(seconds=s)
    return await H.vahvista_kun_toimii(hass, odota=odota, nyt=lambda: kello[0])


async def test_merkiton_oma_asetus_vahvistetaan_kun_julkinen_osoite_toimii(hass, kauppa, monkeypatch):
    k = await _merkiton(hass)
    kysytyt = _ymparisto(monkeypatch)
    hass.data[H.OSOITE_AVAIN] = OSOITE
    assert await _vahvista(hass) is True and kysytyt == [OSOITE]
    assert k.pending is None and H.riittaa(k.stable)
    m = await H._merkki(hass)
    assert m["vahvistettu"] is True and m["kaytot"] == [H.ETAYHTEYS] and "merkiton" not in m


@pytest.mark.parametrize("vika", ["lisaosa", "osoite", "ei_osoitetta", "vieras_osoite", "muu_asetus", "merkki_on_ollut"])
async def test_merkitonta_ei_vahvisteta_ilman_naytettya_yhteytta(hass, kauppa, monkeypatch, vika):
    if vika == "merkki_on_ollut":                                 # uusi versio on jo ollut käytössä: asetus on käyttäjän oma
        await H.varmista(hass, OSOITE)
        await H.peru_oma(hass)
    k = await _merkiton(hass, **({"server_port": 8124} if vika == "muu_asetus" else {}))
    _ymparisto(monkeypatch, lisaosa=vika != "lisaosa", osoite=vika != "osoite")
    if vika != "ei_osoitetta":
        hass.data[H.OSOITE_AVAIN] = "https://vieras.example.com" if vika == "vieras_osoite" else OSOITE
    assert await _vahvista(hass) is False
    assert k.pending is not None and k.revert_deadline is not None and not H.riittaa(k.stable)


async def test_merkiton_osoite_asetuksista_ja_portti_mukana(hass, kauppa, monkeypatch):
    hass.config.external_url = OSOITE + "/"
    k = await _merkiton(hass, silmukka=True)
    kysytyt = _ymparisto(monkeypatch)
    assert await _vahvista(hass) is True and kysytyt == [OSOITE, "http://127.0.0.1:8123"]
    assert H.riittaa_silmukka(k.stable) and (await H._merkki(hass))["kaytot"] == [H.ETAYHTEYS, H.PORTTI]


async def test_osoite_tulee_kesken_koekayton(hass, kauppa, monkeypatch):
    """Vanha lisäosa ei tallentanut osoitetta: palvelin kertoo sen etayhteys_tila-pyynnössä."""
    k = await _merkiton(hass)
    _ymparisto(monkeypatch)

    async def odota(_s):
        with pytest.raises(E.EtayhteysVirhe):
            E._supervisor(hass)
        await E.tila(hass, {"osoite": "https://vieras.example.com"})
        assert H.OSOITE_AVAIN not in hass.data
        await E.tila(hass, {"osoite": OSOITE})
    assert await H.vahvista_kun_toimii(hass, odota=odota) is True and k.pending is None


@pytest.mark.parametrize("tila,odotus", [("running", True), ("not_running", False), (None, False)])
async def test_lisaosa_kaynnissa(hass, monkeypatch, tila, odotus):
    async def slug(_h, lisaa_varasto):
        assert lisaa_varasto is False
        return "x_klevra_etayhteys" if tila else None

    class Hallinta:
        async def async_get_addon_info(self):
            return type("I", (), {"state": tila})()
    assert await E.lisaosa_kaynnissa(hass) is False               # ei Supervisoria
    monkeypatch.setattr(E, "lisaosan_slug", slug)
    monkeypatch.setattr(E, "_hallinta", lambda h, s: Hallinta())
    assert await E.lisaosa_kaynnissa(hass) is odotus


async def test_etayhteyden_peruminen_sailyttaa_portin_osuuden(hass, kauppa, monkeypatch):
    assert await H.salli_silmukka(hass) == "odottaa"
    assert await H.varmista(hass, OSOITE) == "odottaa"
    ennen = dict(kauppa.pending)
    assert await H.peru_oma(hass) is True and kauppa.pending == ennen
    m = await H._merkki(hass)
    assert m["kaytot"] == [H.PORTTI] and m["osoite"] is None and m["luotu"] == ennen["created_at"]
    assert await _vaihe(hass, H.PORTTI) == "odottaa_kaynnistysta"
    k = await _kaynnista_uudelleen(hass)
    kysytyt = _ymparisto(monkeypatch)
    assert await _vahvista(hass) is True and kysytyt == ["http://127.0.0.1:8123"] and H.riittaa_silmukka(k.stable)


@pytest.mark.parametrize("este", ["ei_tarvita", "ei_ssl", "varattu", "ei_tietoa", None])
async def test_portin_este_ennen_kirjoitusta(hass, kauppa, monkeypatch, este, socket_enabled):
    from custom_components.klevra import hallinta

    varaaja = await asyncio.start_server(lambda *_a: None, "0.0.0.0", 0)
    portti = varaaja.sockets[0].getsockname()[1]
    if este != "varattu":
        varaaja.close()
        await varaaja.wait_closed()
    monkeypatch.setattr(P, "PORTTI", portti)
    monkeypatch.setattr(P.Portti8123.__init__, "__kwdefaults__", {"kuuntele_portti": portti, "osoite": "0.0.0.0"})
    hass.http = type("Http", (), {"server_port": {"ei_tarvita": portti, "ei_tietoa": None}.get(este, 80), "ssl_certificate": "x" if este == "ei_ssl" else None})()
    h = object.__new__(hallinta.Hallinta)
    h.hass = hass
    monkeypatch.setattr(hallinta.Hallinta, "_koko_koti_estetty", lambda self: False)
    t = await h._portti_8123_salli({"vahvistettu": True})
    if este:
        assert t["tila"] == este and t["uudelleenkaynnistys"] is False and kauppa.pending is None
        assert await H._merkkivarasto(hass).async_load() is None
    else:
        assert t["tila"] == "tarvitsee_valipalvelimen" and t["uudelleenkaynnistys"] is True and H.riittaa_silmukka(kauppa.pending)
        assert await P.Portti8123(80).kaynnista() == "kaynnissa"  # kokeilu vapautti portin
    varaaja.close()


@pytest.mark.parametrize("onnistuu", [True, False])
async def test_epaonnistunut_kayttoonotto_peruu_oman_muutoksen(hass, kauppa, monkeypatch, onnistuu):
    ajastetut = []

    async def slug(*_a, **_k):
        if onnistuu:
            return "x_klevra_etayhteys"
        raise RuntimeError("kauppa")

    class Hallinta:
        async def async_get_addon_info(self):
            return type("I", (), {"state": "running"})()

        async def async_set_addon_options(self, _o):
            return None

        async_restart_addon = async_start_addon = lambda self: asyncio.sleep(0)

    async def token(*_a):
        return "t" * 50
    monkeypatch.setattr(E, "_supervisor", lambda h: None)
    monkeypatch.setattr(E, "lisaosan_slug", slug)
    monkeypatch.setattr(E, "_hallinta", lambda h, s: Hallinta())
    monkeypatch.setattr(E, "nouda_token", token)
    monkeypatch.setattr(E, "ajastaa_uudelleenkaynnistys", lambda h: ajastetut.append(1))
    pyynto = {"nouto_koodi": "k" * 30, "osoite": OSOITE, "sovellus": "klevra"}
    if onnistuu:
        assert (await E.kaynnista(hass, pyynto))["uudelleenkaynnistys"] is True
        assert ajastetut == [1] and kauppa.pending is not None and (await H._merkki(hass))["osoite"] == OSOITE
    else:
        with pytest.raises(E.EtayhteysVirhe):
            await E.kaynnista(hass, pyynto)
        assert ajastetut == [] and kauppa.pending is None and await _vaihe(hass) == "puuttuu"


async def test_vahti_on_taustalla_ja_yksi(hass, monkeypatch):
    kerrat, portti = [], asyncio.Event()

    async def ajo(_h):
        kerrat.append(1)
        await portti.wait()
    monkeypatch.setattr(H, "vahvista_kun_toimii", ajo)
    H.aloita_vahvistus(hass)
    H.aloita_vahvistus(hass)
    await asyncio.sleep(0)
    assert kerrat == [1]
    portti.set()
    await hass.data[H.VAHTI_AVAIN]


async def test_kaynnissa_oleva_valitys_ei_ole_este(hass):
    """Klevra pitää itse porttia 8123 auki: porttia ei kokeilla toista kertaa eikä sitä ilmoiteta varatuksi."""
    hass.data[P.AVAIN] = object()
    try:
        assert await P.este(hass) is None
    finally:
        hass.data.pop(P.AVAIN)
