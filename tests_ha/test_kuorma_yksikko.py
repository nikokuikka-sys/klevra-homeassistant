"""Kuormanhallinnan mittarin ja laturin yksikkö oikealla HA-ytimellä (katselmus 1.1.2027): «KW» luettiin watteina, ja laturi olisi saanut täyden virran."""
import pytest

from custom_components.klevra.kuormanhallinta_ha import KuormaHa
from custom_components.klevra.lataus_aikataulu_ha import LATAUS_AVAIN, LatausHallinta

from test_kuorma_sokkona import L, M, S, V, Koti, dt_util, timedelta

T = "sensor.talo_teho"


@pytest.fixture
async def koti(hass, hass_storage, freezer):
    k = Koti(hass, freezer)
    hass.data[LATAUS_AVAIN] = LatausHallinta(hass)
    k.k = KuormaHa(hass)
    await k.k.lataa()
    yield k
    k.k.lopeta()


@pytest.mark.parametrize("arvo,yks,tulos", [("6.9", "kW", 6900), ("6.9", "KW", 6900), ("6.9", " kw", 6900), ("690", "w", 690), ("5000", "mA", 5), ("5", "A", 5),
                                            ("6.9", None, None), ("6.9", "", None), ("6.9", "hv", None), ("6.9", "mw", None)])
async def test_lukema(koti, arvo, yks, tulos):
    koti.hass.states.async_set("sensor.x", arvo, {} if yks is None else {"unit_of_measurement": yks})
    v, ika = koti.k.lukema("sensor.x")
    assert (v is None if tulos is None else v == pytest.approx(tulos)) and ika is not None


@pytest.mark.parametrize("laji,arvo,yks,tulos", [("teho", "30", "A", None), ("teho", "5000", "mA", None), ("teho", "30", "W", 30), ("teho", "0.03", "MW", 30000), ("vaiheet", "230", "W", None), ("vaiheet", "2", "kW", None),
                                                 ("vaiheet", "5000", "mA", 5), ("vaiheet", "5", "A", 5), ("teho", "30", "kWh", None)])
async def test_suureen_on_oltava_kysytty(koti, laji, arvo, yks, tulos):
    koti.hass.states.async_set("sensor.x", arvo, {"unit_of_measurement": yks})
    assert koti.k.lukema("sensor.x", laji)[0] == (None if tulos is None else pytest.approx(tulos))


async def test_laturin_virran_saato_ilman_yksikkoa_luetaan(koti):
    koti.hass.states.async_set(V, "13", {"min": 6, "max": 16})
    assert koti.k.lukema(V)[0] == 13


def _yksivaiheinen(koti, mittari_yks, laturi_yks, kerroin=0.001):
    """Muu kuorma 16 A laturin vaiheella, sulake 25 A: laturi saa 7 A."""
    def mittaa():
        for e, w, y in ((T, (koti.muu + koti.a) * 230, mittari_yks), (L, koti.a * 230, laturi_yks)):
            koti.hass.states.async_set(e, str(w * kerroin), {"device_class": "power", **({} if y is None else {"unit_of_measurement": y})})
    koti.mittaa = mittaa
    mittaa()


async def _aseta(koti):
    await koti.k.aseta({"virta_entity": V, "kytkin_entity": S, "kh": "home_kuorma_1", "versio": 1, "voimassa_asti": (dt_util.utcnow() + timedelta(hours=20)).isoformat(),
                        "asetukset": {"mittari_teho": T, "vienti": False, "laturi_teho": L, "laturin_vaiheet": [1], "paasulake_a": 25, "marginaali_a": 2, "min_a": 6, "max_a": 16}})
    await koti.kulje(8)


@pytest.mark.parametrize("m,lat", [("kW", "kW"), ("KW", "KW"), ("kw", "kW"), ("kW", "KW")])
async def test_kirjoitusasu_ei_muuta_saatoa(koti, m, lat):
    _yksivaiheinen(koti, m, lat)
    await _aseta(koti)
    assert koti.a == 7 and koti.a + koti.muu <= 25


@pytest.mark.parametrize("m,lat,syy", [(None, "kW", "mittari_ei_vastaa"), ("hv", "kW", "mittari_ei_vastaa"), ("kW", None, "ei_laturin_tehoa"), ("kW", "mw", "ei_laturin_tehoa"), ("A", "kW", "mittari_ei_vastaa"), ("kW", "A", "ei_laturin_tehoa")])
async def test_tuntematon_yksikko_pitaa_pienimman_virran(koti, m, lat, syy):
    _yksivaiheinen(koti, m, lat)
    await _aseta(koti)
    assert koti.a == 6 and koti.k.sydan()["tilat"][0]["tila"] == syy


@pytest.mark.parametrize("attr", [{}, {"unit_of_measurement": "W"}])
async def test_vaihevirta_ilman_yksikkoa_pitaa_pienimman_virran(koti, attr):
    await koti.aseta()
    assert koti.a == 7
    alku = koti.mittaa

    def mittaa():
        alku()
        koti.hass.states.async_set(M[1], "2", {"device_class": "current", **attr})
    koti.mittaa = mittaa
    await koti.kulje(3)
    assert koti.a == 6 and koti.k.sydan()["tilat"][0]["tila"] == "mittari_ei_vastaa"
