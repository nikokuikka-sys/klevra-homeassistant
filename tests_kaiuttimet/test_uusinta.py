"""Uusintakatselmuksen löydökset 27.12.2026: jokaisella oma vartija."""

import asyncio
import logging
import threading

import pulsectl
import pytest
from conftest import AVAIN, Talo, odota, vapaa_portti
from kaiuttimet import kuulutus as km
from kaiuttimet import loki, palvelu
from kaiuttimet.aani import AaniVirhe, Ohjaus
from kaiuttimet.kuulutus import Kuulutus
from test_kuulutus import puhe, taso
from test_soitin import A
from test_suojaus import pyyda, suljettu  # noqa: F401
from test_vikasieto import B, LYHYT, WAV, Virta, kuuluttaja  # noqa: F401
from tynka_bluez import Kaiutin


@pytest.fixture(autouse=True)
def puhdas_loki():
    loki._viimeksi.clear()


# ── 1: palohälytys ei kaadu sisältötyyppiin ──

@pytest.mark.parametrize("tyyppi", ["audio/x-wav", "audio/mpeg", "application/octet-stream", "text/plain", None])
async def test_palo_soi_kaikilla_sisaltotyypeilla(suljettu, tyyppi):  # noqa: F811
    ots = {"Authorization": f"Bearer {AVAIN}", **({"Content-Type": tyyppi} if tyyppi else {})}
    kw = {} if tyyppi else {"skip_auto_headers": ["Content-Type"]}
    koodi, runko = await pyyda(suljettu, "127.0.0.1", "/api/v1/kuulutus?laji=palo", "POST", data=puhe(0.2) if "wav" in str(tyyppi) else b"x", headers=ots, **kw)
    assert koodi == 200 and suljettu.p.palo_asti
    assert ('"varoitus": null' in runko) == (tyyppi == "audio/x-wav")


async def test_vieras_sivu_ei_laukaise_palohalytysta(suljettu):  # noqa: F811
    for tyyppi in ("text/plain", "application/x-www-form-urlencoded", "multipart/form-data"):
        koodi, _ = await pyyda(suljettu, "127.0.0.2", "/api/v1/kuulutus?laji=palo", "POST", data="x", headers={"Content-Type": tyyppi})
        assert koodi == 415
    koodi, _ = await pyyda(suljettu, "127.0.0.2", "/api/v1/kuulutus?laji=palo", "POST", data=b"x", skip_auto_headers=["Content-Type"])
    assert koodi == 415 and not suljettu.p.palo_asti


# ── 2: loki ja muistikortti ──

async def test_ilman_bluezia_loki_ei_tulvi(tmp_path, caplog, monkeypatch):
    monkeypatch.setattr(palvelu, "AVAUSVALIT", (0.1,))
    caplog.set_level(logging.INFO)
    t = await Talo(tmp_path / "data", "ws://127.0.0.1:1/x").auki()      # väylä on, BlueZia ei
    n = []
    oikea = t.p.bt.avaa
    t.p.bt.avaa = lambda: (n.append(1), oikea())[1]
    try:
        await odota(lambda: len(n) >= 4, 10, "avausta yritetään uudelleen")
    finally:
        await t.kiinni()
    assert len([r for r in caplog.records if "Bluetooth ei ole" in r.message]) == 1
    assert len([r for r in caplog.records if r.levelno >= logging.WARNING]) <= 2


async def test_avausvali_harvenee(tmp_path):
    t = await Talo(tmp_path / "data", "ws://127.0.0.1:1/x").auki()
    n = []
    t.p.bt.avaa = _kaatuu(n)
    try:
        await asyncio.sleep(5)
    finally:
        await t.kiinni()
    assert 1 <= len(n) <= 3, f"avausyrityksiä {len(n)} viidessä sekunnissa"


def _kaatuu(n):
    async def avaa():
        n.append(1)
        raise RuntimeError("ei")
    return avaa


async def test_a2dp_vaihto_harvenee_eika_tulvi(talo, bluez, caplog):
    k = bluez.lisaa(Kaiutin(A, "E"))
    x = await talo.lisaa(k, "Eteinen")
    n = []

    async def ei(_o):
        n.append(1)
        raise AaniVirhe("ei onnistu")
    talo.p.ohjaus.varmista_a2dp = ei
    from tynka_bluez import pactl
    pactl("unload-module", k.moduuli)          # Bluetooth on yhä kiinni, mutta ääntä ei ole
    k.moduuli = None
    await asyncio.sleep(6)
    assert 2 <= len(n) <= 4, f"vaihtoyrityksiä {len(n)}"
    assert len([r for r in caplog.records if "ääni ei vastaa" in r.message]) == 1
    assert (await talo.kaiutin(x["tunnus"]))["halytys"]["kuuluu"] is False


async def test_avaintiedosto_kirjoitetaan_vain_kerran(talo, bluez, monkeypatch):
    from aiosendspin.noise import trust_store
    kirjoitukset, yhteydet = [], []
    oikea = trust_store._atomic_write_json
    monkeypatch.setattr(trust_store, "_atomic_write_json", lambda *a: (kirjoitukset.append(1), oikea(*a)))
    monkeypatch.setattr("kaiuttimet.soitin.random.uniform", lambda *_a: 0.1)
    x = await talo.lisaa(bluez.lisaa(Kaiutin(A, "E")), "Eteinen")
    s = talo.p.kaiuttimet[x["tunnus"]].soitin
    oikea_kerran = s._kerran
    s._kerran = lambda: (yhteydet.append(1), oikea_kerran())[1]
    await odota(lambda: len(yhteydet) >= 3, 15, "yhteyttä yritetään uudelleen")
    n = len(kirjoitukset)
    await odota(lambda: len(yhteydet) >= 5, 15)
    assert len(kirjoitukset) == n <= 2


def test_harvaan_ja_kunnossa(caplog):
    lo = logging.getLogger("t")
    for _ in range(5):
        loki.harvaan(lo, logging.WARNING, "a", "vika")
    assert len(caplog.records) == 1
    loki.kunnossa("a")
    loki.harvaan(lo, logging.WARNING, "a", "vika")
    assert len(caplog.records) == 2


# ── 3 ja 4: jumi ja oletusulostulo ──

async def test_jumiutunut_kuulutus_ei_vuoda_saikeita(kuuluttaja, monkeypatch):  # noqa: F811
    seis, n = threading.Event(), []

    def jumi(*_a):
        n.append(1)
        seis.wait(20)
        return False
    monkeypatch.setattr(km, "soita_aani", jumi)
    monkeypatch.setattr(km, "YLIAIKA_S", -5.8)         # ulompi aikaraja noin 0,2 s
    try:
        for _ in range(4):
            assert await asyncio.wait_for(kuuluttaja.lisaa(Kuulutus("palo", 100, [LYHYT])), 5) is False
            await odota(lambda: kuuluttaja.nyt is None)
        assert len(n) == 1, "jumiutuneen päälle käynnistettiin uusia soittoja"
    finally:
        seis.set()


async def test_oletusulostulon_virhe_ei_irrota_kaiuttimia(talo, bluez, monkeypatch):
    x = await talo.lisaa(bluez.lisaa(Kaiutin(A, "E")), "Eteinen")
    kutsut = []

    def ei(*_a):
        kutsut.append(1)
        raise pulsectl.PulseOperationFailed(1)
    monkeypatch.setattr(Ohjaus, "_palauta_oletus", ei)
    k = talo.p.kaiuttimet[x["tunnus"]]
    for _ in range(25):
        assert k.nielu, "oletusulostulon virhe irrotti kaiuttimen"
        await asyncio.sleep(0.1)
    assert kutsut


# ── 5: osoite ei päädy lokiin ──

def test_osoite_ei_paady_lokiin():
    from kaiuttimet.bluez import _BluezVirhe
    for t in ("Device 00:00:5E:00:53:A1 failed", "/org/bluez/hci0/dev_00_00_5E_00_53_A1", "bluez_sink.00_00_5e_00_53_a1.a2dp_sink"):
        for ulos in (loki.siivoa(t), str(_BluezVirhe("org.bluez.Error.Failed", t)), _BluezVirhe("x", t).teksti):
            assert "5E" not in ulos.upper() and ("53:A1" in ulos.upper() or "53_A1" in ulos.upper()), ulos
    tietue = logging.LogRecord("x", 40, "f", 1, "vika %s", ("00:00:5E:00:53:A1",), None)
    assert loki.Muoto("%(message)s").format(tietue) == "vika …53:A1"


# ── 6: vastaus kertoo, alkoiko ääni ──

async def test_kaatuva_toisto_ei_vastaa_kuuluu(talo, bluez):
    x = await talo.lisaa(bluez.lisaa(Kaiutin(A, "E")), "Kylpyhuone")
    await talo.lisaa(bluez.lisaa(Kaiutin(B, "E")), "Eteinen", ylita_suositus=True)

    def rikki(*_a):
        raise AaniVirhe("ei aukea")
    talo.p.kaiuttimet[x["tunnus"]].kuuluttaja._virta = rikki
    o = (await talo("POST", "kuulutus", {"laji": "palo"}))[1]
    rivit = {r["nimi"]: r for r in o["kaiuttimet"]}
    assert (rivit["Kylpyhuone"]["kuuluu"], rivit["Kylpyhuone"]["syy"]) == (False, "aani_ei_valmis")
    assert "hälytys ei kuulu" in rivit["Kylpyhuone"]["selite"]
    assert rivit["Eteinen"]["kuuluu"] is True
    # Uusinta kesken soivan hälytyksen: kaiutin soi jo.
    o = (await talo("POST", "kuulutus", {"laji": "palo"}))[1]
    assert {r["nimi"]: r["kuuluu"] for r in o["kaiuttimet"]} == {"Kylpyhuone": False, "Eteinen": True}


async def test_kaiutin_joka_ei_kuluta_aanta_ei_kuulu(kuuluttaja):  # noqa: F811
    class Taysi(Virta):
        """Ottaa puskurin täyteen, mutta ei soita."""
        def vapaata(self):
            return 0 if self.n else 4096
    kuuluttaja._virta = Taysi
    alku = kuuluttaja.lisaa(Kuulutus("palo", 100, [km.MERKIT["palo"]]))
    await asyncio.sleep(1.5)
    assert not alku.done(), "täyttynyt puskuri laskettiin soimiseksi"
    await kuuluttaja.pysayta()
    assert alku.result() is False


# ── 7 ja 8: palovaihe ──

@pytest.mark.parametrize("vali,pito", [(None, 630), (10, 630), (30, 630), (300, 630), (99999, 630), ("x", 630)])
async def test_palovaihe_kestaa_kuulutusvalin_yli(talo, vali, pito):
    import time
    await talo("POST", "kuulutus", {"laji": "palo", **({} if vali is None else {"vali_s": vali})})
    assert abs(talo.p.palo_asti - time.monotonic() - pito) < 3
    if isinstance(vali, int):
        await talo("POST", "palo/ohi")
        await talo("POST", "kuulutus", data=puhe(0.2), params={"laji": "palo", "vali_s": str(vali)}, headers=WAV)
        assert abs(talo.p.palo_asti - time.monotonic() - pito) < 3


async def test_vanha_kuittaus_ei_katkaise_uutta(talo, bluez):
    await talo.lisaa(bluez.lisaa(Kaiutin(A, "E")), "Eteinen")
    await talo("POST", "kuulutus", {"laji": "palo", "halytys": "h1"})
    await talo("POST", "kuulutus", data=b"ei wav", params={"laji": "palo", "halytys": "h2"}, headers=WAV)
    assert (await talo("POST", "palo/ohi", {"halytys": "h1"}))[1] == {"palo_kaynnissa": True}
    assert (await talo("POST", "palo/ohi", {"halytys": "tuntematon"}))[1] == {"palo_kaynnissa": True}
    await asyncio.sleep(0.5)
    assert await taso(talo) == (100, False), "vanha kuittaus laski uuden hälytyksen tason"
    assert (await talo("POST", "palo/ohi", {"halytys": "h2"}))[1] == {"palo_kaynnissa": False}
    await talo("POST", "kuulutus", {"laji": "palo", "halytys": "h3"})
    assert (await talo("POST", "palo/ohi"))[1] == {"palo_kaynnissa": False}, "ilman tunnusta päättyvät kaikki"


async def test_vesivuodon_raja_on_lyhyempi_kuin_palon(talo):
    """Palon pidempi raja (Niko 28.12.2026) ei koske vesivuotoa."""
    import time
    await talo("POST", "kuulutus", {"laji": "vesi", "vali_s": 30})
    assert abs(max(talo.p.vedet.values()) - time.monotonic() - 90) < 3
