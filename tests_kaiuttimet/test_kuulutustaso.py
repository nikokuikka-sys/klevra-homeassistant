"""Tavallisen kuulutuksen taso: päivällä selvästi kuultava, yöllä entinen, ei soivaa musiikkia hiljaisempi. Palo ja vesi ennallaan."""

import asyncio

import pytest
from conftest import odota
from kaiuttimet import kuulutus as km
from test_kuulutus import puhe, taso
from test_soitin import koti, liitetty  # noqa: F401

WAV = {"Content-Type": "audio/wav"}


@pytest.mark.parametrize("tunti,sauna,muu", [(7, 70, 70), (12, 70, 70), (21, 70, 70), (22, 45, 40), (0, 45, 40), (6, 45, 40)])
def test_oletustasot(monkeypatch, tunti, sauna, muu):
    monkeypatch.setattr(km, "_tunti", lambda: tunti)
    assert [km.oletustaso(x) for x in ("palo", "vesi", "sauna", "muu")] == [100, 80, sauna, muu]


@pytest.mark.parametrize("tunti,oma,odotettu", [(12, 85, 85), (12, 50, 70), (23, 60, 60), (23, 30, 45)])
async def test_ei_soivaa_musiikkia_hiljaisempi_ja_taso_palautuu(koti, bluez, monkeypatch, tunti, oma, odotettu):  # noqa: F811
    monkeypatch.setattr(km, "_tunti", lambda: tunti)
    _k, x = await liitetty(koti, bluez)
    await koti("PATCH", f"kaiuttimet/{x['tunnus']}", {"voimakkuus": oma})
    soitto = asyncio.create_task(koti.ma.soita(x["soitin"]["tunnus"], 30))
    kaiutin = koti.p.kaiuttimet[x["tunnus"]]
    await odota(lambda: kaiutin.soitin.soi)
    await koti("POST", "kuulutus", data=puhe(1), params={"laji": "sauna"}, headers=WAV)
    await nousee(koti, x, odotettu)
    assert kaiutin.vaimennus == pytest.approx(0.15 * min(1, oma / odotettu) ** 3)
    async def ennallaan():
        return (await taso(koti, x_osoite(koti, x)), kaiutin.vaimennus) == ((oma, False), 1.0)
    await odota(ennallaan, 20, "taso ja musiikki palautuvat")
    soitto.cancel()


async def test_hiljainen_kaiutin_ilman_musiikkia_ja_halytys_ennallaan(koti, bluez, monkeypatch):  # noqa: F811
    monkeypatch.setattr(km, "_tunti", lambda: 12)
    _k, x = await liitetty(koti, bluez)                                          # oma taso 100, musiikki ei soi
    await koti("POST", "kuulutus", data=puhe(1), params={"laji": "sauna"}, headers=WAV)
    await nousee(koti, x, 70)
    kaiutin = koti.p.kaiuttimet[x["tunnus"]]
    await odota(lambda: not kaiutin.kuuluttaja.varattu, 15, "kuulutus loppuu")
    kaiutin.soitin.soi = True
    await koti("POST", "kuulutus", data=puhe(1), params={"laji": "vesi"}, headers=WAV)
    await nousee(koti, x, 80)
    await koti("POST", "vesi/ohi", {})


async def nousee(koti, x, odotettu):  # noqa: F811
    """Kaiutin voi olla hetken omalla tasollaan, jos ääni alkaa hitaasti."""
    async def valmis():
        return await taso(koti, x_osoite(koti, x)) == (odotettu, False)
    await odota(valmis, 4, f"taso {odotettu}")


def x_osoite(koti, x):  # noqa: F811
    return koti.p.kaiuttimet[x["tunnus"]].tieto.osoite
