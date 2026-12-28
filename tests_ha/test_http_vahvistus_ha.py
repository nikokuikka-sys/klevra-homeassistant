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


async def test_kayttajan_muutosta_ei_vahvisteta_eika_korvata(hass, kauppa):
    from homeassistant.components.http.config import HTTP_STORAGE_SCHEMA

    # Käyttäjän oma portti, ja käyttäjän käsin kirjoittama täsmälleen sama asetus kuin Klevran: kumpikaan ei ole Klevran.
    for oma in ({"server_port": 8124}, H.tavoite(kauppa.stable)):
        k = await _kaynnista_uudelleen(hass)
        await k.async_set_pending(HTTP_STORAGE_SCHEMA(oma))
        k = await _kaynnista_uudelleen(hass)
        koe = _vastaa(True)
        assert await H.vahvista_kun_toimii(hass, toimii=koe, odota=_heti) is False and not koe.loki
        assert k.pending is not None and k.active_config_type.value == "pending"
        assert await _vaihe(hass) == "muu_muutos_odottaa"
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
    ulko, sisa = OSOITE + "/manifest.json", "http://127.0.0.1:8123/manifest.json"
    tulos[ulko] = True
    assert await H._toimii(hass, m) is False
    tulos.update({ulko: False, sisa: True})
    assert await H._toimii(hass, m) is False
    tulos[ulko] = True
    assert await H._toimii(hass, m) is True and set(kysytyt) == {ulko, sisa}
    for rikki in ({"kaytot": []}, {"kaytot": ["muu"]}, {"kaytot": ["etayhteys"], "osoite": None},
                  {"kaytot": ["etayhteys"], "osoite": "https://vieras.example.com"}):
        assert await H._toimii(hass, rikki) is False


async def test_vastaus_on_home_assistantin(hass, aioclient_mock):
    url = OSOITE + "/manifest.json"
    for tila, runko, odotus in ((200, {"start_url": "/"}, True), (400, {"start_url": "/"}, False), (502, {}, False), (302, {"start_url": "/"}, False), (200, {"muu": 1}, False)):
        aioclient_mock.clear_requests()
        aioclient_mock.get(url, status=tila, json=runko)
        assert await H._vastaako(hass, url) is odotus
    aioclient_mock.clear_requests()
    aioclient_mock.get(url, exc=asyncio.TimeoutError())
    assert await H._vastaako(hass, url) is False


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
