"""Tavallisen kuulutuksen taso: päivällä selvästi kuultava, yöllä entinen, ei soivaa musiikkia hiljaisempi. Palo ja vesi ennallaan."""

import asyncio
import time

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
    assert kaiutin.vaimennus == pytest.approx(0.2 * min(1, oma / odotettu) ** 3)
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


async def _aloita_musiikki(koti, bluez):  # noqa: F811
    _k, x = await liitetty(koti, bluez)
    await koti("PATCH", f"kaiuttimet/{x['tunnus']}", {"voimakkuus": 70})
    soitto = asyncio.create_task(koti.ma.soita(x["soitin"]["tunnus"], 30))
    kaiutin = koti.p.kaiuttimet[x["tunnus"]]
    await odota(lambda: kaiutin.soitin.soi)
    t, muutokset = kaiutin.soitin.toistin, []
    liu_uta, heti = t.liu_uta, t.aseta_vaimennus
    t.liu_uta = lambda taso, s: (muutokset.append((round(taso, 3), s, time.monotonic())), liu_uta(taso, s))
    t.aseta_vaimennus = lambda taso: (muutokset.append((round(taso, 3), 0.0, time.monotonic())), heti(taso))
    return x, kaiutin, muutokset, soitto


async def test_tavallinen_liukuu_ennen_puhetta_ja_takaisin(koti, bluez):  # noqa: F811
    x, kaiutin, muutokset, soitto = await _aloita_musiikki(koti, bluez)
    vastaus = asyncio.create_task(koti("POST", "kuulutus", data=puhe(1), params={"laji": "sauna"}, headers=WAV))
    await odota(lambda: kaiutin.kuuluttaja.soi, 5, "puhe alkaa")
    assert time.monotonic() - muutokset[0][2] >= km.LIUKU_ALAS_S, "puhe alkoi ennen liu'un loppua"
    assert (await vastaus)[1]["kaiuttimet"][0]["kuuluu"] is True
    await odota(lambda: not kaiutin.kuuluttaja.varattu, 15, "kuulutus loppuu")
    await odota(lambda: len(muutokset) == 2, 2)
    assert [m[:2] for m in muutokset] == [(0.2, km.LIUKU_ALAS_S), (1.0, km.LIUKU_YLOS_S)]
    soitto.cancel()


@pytest.mark.parametrize("laji", ("palo", "vesi"))
async def test_halytys_hiljentaa_heti_myos_kesken_liukua(koti, bluez, laji):  # noqa: F811
    x, kaiutin, muutokset, soitto = await _aloita_musiikki(koti, bluez)
    sauna = asyncio.create_task(koti("POST", "kuulutus", data=puhe(1), params={"laji": "sauna"}, headers=WAV))
    await odota(lambda: muutokset)
    alku = time.monotonic()
    await koti("POST", "kuulutus", data=puhe(1), params={"laji": laji}, headers=WAV)
    hiljeni = next(m for m in muutokset if m[0] == 0.0)
    assert hiljeni[1] == 0.0 and hiljeni[2] - alku < 0.35, "hälytys odotti liukua"
    await sauna
    await koti("POST", f"{laji}/ohi", {})
    await odota(lambda: not kaiutin.kuuluttaja.varattu and kaiutin.vaimennus == 1.0, 15)
    assert muutokset[-1][:2] == (1.0, 0.0)
    soitto.cancel()


async def test_nollatasolla_ei_liukua(koti, bluez):  # noqa: F811
    """Kaiuttimen oma taso on 0: liukuva musiikki kuuluisi, jos hälytys nostaisi tason kesken liu'un."""
    x, _k, muutokset, soitto = await _aloita_musiikki(koti, bluez)
    await koti("PATCH", f"kaiuttimet/{x['tunnus']}", {"voimakkuus": 0})
    await koti("POST", "kuulutus", data=puhe(1), params={"laji": "sauna"}, headers=WAV)
    assert muutokset[0][:2] == (0.0, 0.0)
    soitto.cancel()
