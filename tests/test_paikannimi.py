"""📍 Paikan nimi kodin omissa palo- ja vuotoilmoituksissa (paikannimi.py, omistajan toive 25.12.2026)."""
import asyncio
import json
import pathlib

import pytest

from test_palo_simulaatio import Varasto, aja, const, koti, kutsut
from test_silta import _lataa

N = _lataa("paikannimi")
AINEISTO = json.loads((pathlib.Path(__file__).parent / "fixtuurit" / "ilmoitus_paikka.json").read_text())


@pytest.mark.parametrize("otsikko,teksti,nimi,o,t", AINEISTO)
def test_muoto_on_sama_kuin_palvelimen_ilmoituksissa(otsikko, teksti, nimi, o, t):
    assert N.muotoile(otsikko, teksti, nimi) == (o, t)


def _nimella(hass, nimi):
    p = N.PaikanNimi(hass, Varasto(hass, 1, "klevra.paikannimi"))
    asyncio.run(p.vastaus({"paikan_nimi": nimi}))
    hass.data[N.PAIKANNIMI_AVAIN] = p
    return p


def _puhelin(hass):
    return [(k[2]["title"], k[2]["message"]) for k in kutsut(hass, "notify", "mobile_app_niko")]


def test_palohalytys_puhelimeen_paikalla_ja_klevralle_ilman():
    hass, _pt = koti()
    _nimella(hass, "Mökki")
    hass.aseta("binary_sensor.keittio_savu", "on")
    aja(hass)
    assert [o for o, _ in _puhelin(hass)] == ["🔥 Mökki · Palohälytys: Keittiö"]
    # 🔴 Palvelin lisää nimen itse: muuten otsikossa olisi kaksi nimeä.
    assert hass.data[const.DOMAIN]["entry"].lahetetyt[0]["otsikko"] == "🔥 Palohälytys: Keittiö"


def test_vuoto_puhelimeen_paikalla():
    hass, _pt = koti()
    _nimella(hass, "Mökki")
    hass.aseta("binary_sensor.kph_vuoto", "on")
    aja(hass)
    assert _puhelin(hass) and all(o.startswith(("💧 Mökki", "🚰 Mökki")) for o, _ in _puhelin(hass))


@pytest.mark.parametrize("tila", ["puuttuu", "tyhja", "rikki"])
def test_ilman_nimea_teksti_ennallaan_ja_halytys_lahtee(tila):
    hass, _pt = koti()
    if tila == "tyhja":
        _nimella(hass, "")
    elif tila == "rikki":
        hass.data[N.PAIKANNIMI_AVAIN] = object()
    hass.aseta("binary_sensor.keittio_savu", "on")
    aja(hass)
    assert [o for o, _ in _puhelin(hass)] == ["🔥 Palohälytys: Keittiö"]


def test_nimi_sailyy_ja_vain_tyhja_teksti_poistaa_sen():
    Varasto.levy = {}
    p = _nimella(type("H", (), {"data": {}})(), " Mökki\n")
    for d in ({}, {"paikan_nimi": None}, {"paikan_nimi": 5}):
        asyncio.run(p.vastaus(d))
        assert p.nimi == "Mökki"
    uusi = N.PaikanNimi(None, Varasto(None, 1, "klevra.paikannimi"))
    asyncio.run(uusi.lataa())
    assert uusi.nimi == "Mökki"
    asyncio.run(uusi.vastaus({"paikan_nimi": ""}))
    assert uusi.nimi == "" and Varasto.levy["klevra.paikannimi"] == {"nimi": ""}


def test_levylle_vain_muutos():
    n = []

    class V:
        async def async_save(self, d):
            n.append(d)
    p = N.PaikanNimi(None, V())
    for x in ("Mökki", "Mökki", "Koti", "Koti"):
        asyncio.run(p.vastaus({"paikan_nimi": x}))
    assert n == [{"nimi": "Mökki"}, {"nimi": "Koti"}]


def test_rikkinainen_levy_ei_esta_kaynnistysta():
    class V:
        async def async_load(self):
            raise OSError("levy")
    p = N.PaikanNimi(None, V())
    asyncio.run(p.lataa())
    assert p.nimi == ""


def test_nimi_ei_lokiin():
    lahde = (pathlib.Path(__file__).parents[1] / "custom_components/klevra/paikannimi.py").read_text()
    assert [r for r in lahde.splitlines() if "_LOGGER." in r and "type(e).__name__" not in r] == []
