"""📻 Radion käyttöönotto Music Assistantiin Home Assistantin omistajana (radio.py). Tekaistu Music Assistant ja apurit: test_spotify_ha.py."""
import asyncio
import types

import pytest

from custom_components.klevra import radio
from custom_components.klevra import spotify as S
from test_spotify_ha import h, lupa, ma, tee  # noqa: F401 — h ja ma ovat fixtureja

RIVI = {"domain": "radiobrowser", "instance_id": "radiobrowser", "enabled": True}
VALMIS = {"type": "finish", "step_id": "finish", "result": {"instance_id": "radiobrowser"}}


@pytest.fixture
def paalla(hass, ma, monkeypatch):  # noqa: F811
    monkeypatch.setattr(radio, "NAKYY_S", 0)
    radio.aseta_kytkin(hass, True)
    ma.vastaus["config/providers/setup"] = VALMIS
    return ma


def aloita(h, **k):  # noqa: F811
    return tee(h, "radio_aloita", **{**lupa("radio_aloita"), **k})


async def test_lisaa_vain_radiobrowserin(h, paalla):  # noqa: F811
    assert await aloita(h) == {"radio": {"tila": "kaytossa", "lisatty": True}}
    assert paalla.komennot == [("config/providers", {"provider_domain": "radiobrowser"}), ("config/providers/setup", {"provider_domain": "radiobrowser"})]
    await asyncio.sleep(0.05)
    assert paalla.auki == 0                                       # yhteys suljetaan heti


async def test_tuplaa_ei_lisata(h, paalla):  # noqa: F811
    paalla.lahteet = [RIVI]
    assert await aloita(h) == {"radio": {"tila": "kaytossa", "lisatty": False}} and not paalla.lahetetyt("config/providers/setup")
    paalla.lahteet, paalla.vastaus["config/providers/setup"] = [], {"type": "abort", "reason": "already_configured"}
    assert (await aloita(h))["radio"]["tila"] == "kaytossa"
    paalla.lahteet = [{**RIVI, "enabled": False}]
    paalla.komennot.clear()
    assert await aloita(h) == "radio_pois" and not paalla.lahetetyt("config/providers/setup")


async def test_luettelo_ei_vastaa_ja_tuntematon_vaihe(h, paalla):  # noqa: F811
    paalla.virhe["config/providers/setup"] = 999
    assert await aloita(h) == "radio_luettelo_ei_vastaa"
    paalla.virhe["config/providers/setup"] = 22
    assert await aloita(h) == "ei_oikeutta"
    paalla.virhe.clear()
    paalla.vastaus["config/providers/setup"] = {"type": "form", "step_id": "uusi_kysymys"}
    assert await aloita(h) == "ma_virhe" and not paalla.lahetetyt("config/flows/submit")
    await asyncio.sleep(0.05)
    assert paalla.auki == 0


async def test_kytkin_ja_vahvistus(hass, h, paalla):  # noqa: F811
    assert await tee(h, "radio_aloita") == "vahvistus_tarvitaan"
    assert await tee(h, "radio_aloita", **lupa("spotify_aloita")) == "vahvistus_tarvitaan"       # toisen toiminnon vahvistus ei kelpaa
    v = lupa("radio_aloita")
    assert (await tee(h, "radio_aloita", **v))["radio"]["tila"] == "kaytossa"
    assert await tee(h, "radio_aloita", **v) == "vahvistus_vanhentunut"
    n = len(paalla.istunnot)
    for arvo in (None, False, "true", 1):                         # puuttuva kenttä palvelimen vastauksessa = pois
        radio.aseta_kytkin(hass, arvo)
        assert await aloita(h) == "ei_kaytossa"
    assert len(paalla.istunnot) == n and hass.data[S.KYTKIN] is True                              # Spotifyn kytkin on eri


async def test_kytkin_pois_kesken_estaa_lisayksen(hass, h, paalla):  # noqa: F811
    paalla.koukku["config/providers"] = lambda: radio.aseta_kytkin(hass, False)
    assert await aloita(h) == "ei_kaytossa" and not paalla.lahetetyt("config/providers/setup")


async def test_rajattu_koti_ja_keskenerainen_music_assistant(hass, h, paalla):  # noqa: F811
    from custom_components.klevra import hallinta

    assert await tee(hallinta.Hallinta(hass, lambda _e: True), "radio_aloita", **lupa("radio_aloita")) == "vain_omistaja"
    paalla.entry.runtime_data = types.SimpleNamespace(mass=None)
    assert await aloita(h) == "musiikki_ei_valmis" and paalla.istunnot == []


async def test_lahde_naytetaan_kun_integraatio_nakee_sen(hass, h, paalla, monkeypatch):  # noqa: F811
    monkeypatch.setattr(radio, "NAKYY_S", 5)
    paalla.koukku["config/providers/setup"] = lambda: hass.loop.call_later(0.1, paalla.providers.append, types.SimpleNamespace(domain="radiobrowser"))
    await aloita(h)
    assert radio.lahteita(paalla.entry.runtime_data.mass)
