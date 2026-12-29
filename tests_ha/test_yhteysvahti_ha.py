"""🔙 Yhteysvahti aidossa Home Assistantissa: palauttaa edellisen version kerran, eikä koskaan netin, palvelimen tai tunnuksen takia."""
import asyncio
import json
from pathlib import Path

from conftest import UUSI
import pytest
from test_kaksi_merkintaa import kaynnista, tausta

from custom_components.klevra import DOMAIN, autopaivitys as AP, itsepaivitys as I, yhteysvahti as V
from custom_components.klevra.const import LISAOSA_VERSIO as NYT

VANHA = "1.100.0"


class Ymparisto:
    def __init__(self, hass):
        self.hass, self.tyo, self.cc = hass, Path(hass.config.path(".klevra_paivitys")), Path(hass.config.path("custom_components"))
        self.vastaus, self.tunnus, self.kello, self.restart = (200, {"ok": True}), (200, {"ok": True}), 1000.0, []
        hass.services.async_register("homeassistant", "restart", lambda c: self.restart.append(1))

    def versio(self):
        return json.loads((self.cc / "klevra/manifest.json").read_text())["version"]

    def vahti(self):
        return self.hass.data.get(V.AVAIN)

    async def hae(self, _vahti, polku, _otsakkeet=None):
        return self.vastaus if polku == "/healthz" else self.tunnus

    async def minuutit(self, n):
        for _ in range(n):
            self.kello += 60
            v = self.vahti()
            if v is None or v._valmis:
                return
            try:
                await v._kierros()
            except Exception:  # noqa: BLE001 — kuten _aja
                pass


@pytest.fixture
def y(hass, tmp_path, monkeypatch, koti, palvelin, pika):
    monkeypatch.setattr(hass.config, "config_dir", str(tmp_path))
    e = Ymparisto(hass)
    for polku, versio in ((e.cc / "klevra", NYT), (e.tyo / "vanha/klevra", VANHA)):
        polku.mkdir(parents=True)
        (polku / "manifest.json").write_text(json.dumps({"domain": "klevra", "version": versio}))
        (polku / "__init__.py").write_text("")
    (tmp_path / ".storage").mkdir(exist_ok=True)
    I.kirjoita_merkki(e.tyo, NYT, VANHA)
    monkeypatch.setattr(V.Yhteysvahti, "_hae", lambda s, *a: e.hae(s, *a))
    monkeypatch.setattr(V, "_kello", lambda: e.kello)
    monkeypatch.setattr(V.Yhteysvahti, "_aja", lambda s: asyncio.sleep(0))      # tikit ajetaan testistä
    monkeypatch.setattr(AP.AutoPaivitys, "_restart_myohemmin", lambda s, alku, viive=0, heti=False, palautus=False: hass.async_create_task(s._restart_jos_saa(alku, heti, palautus)))

    async def levylle(s):
        Path(hass.config.path(".storage", "klevra.autopaivitys")).write_text(json.dumps({"data": {"asetukset": s.asetukset, **s.tila}}))

    monkeypatch.setattr(AP.AutoPaivitys, "tallenna", levylle)
    monkeypatch.setattr(AP, "heti_esteet", lambda *_a: list(getattr(e, "este", [])))
    return e


async def alku(hass, palvelin, y, tila="verkko"):
    palvelin.tilat[UUSI] = tila
    e, = await kaynnista(hass, UUSI)
    await tausta(hass)
    return e


def levy(hass):
    return json.loads(Path(hass.config.path(".storage", "klevra.autopaivitys")).read_text())["data"]


async def test_silta_ei_toimi_yksi_palautus(hass, palvelin, y):
    await alku(hass, palvelin, y)
    assert y.vahti() is not None and I.lue_merkki(y.tyo) is None
    await y.minuutit(15)
    assert y.versio() == NYT and not y.restart
    await y.minuutit(1)
    await hass.async_block_till_done()
    assert y.versio() == VANHA and y.restart == [1]
    d = levy(hass)
    assert d["epaonnistuneet"][AP.ITSE_ENTITEETTI] == NYT and d["kesken"]["uusi"] == NYT
    # Vanha versio (1.159.0) lukee saman tilan: päivitys epäonnistui, eikä samaa versiota yritetä, vaikka palvelin tarjoaa sitä heti
    assert AP.tulos(d["kesken"], {"versio": VANHA, "uusin": NYT, "saatavilla": True, "kaynnissa": True}, V.time.time()) == "virhe"
    rivi = AP.itse_rivi([], {"versio": NYT, "sha256": "a" * 64}, VANHA)
    assert AP.seuraava([rivi], AP.asetukset(), {**d, "nahty": {}}, V.time.time(), heti=True) is None
    assert AP.seuraava([rivi], AP.asetukset(), {"nahty": {}, "epaonnistuneet": {}}, V.time.time(), heti=True) is not None
    assert V._lue(y.tyo / "palautettu.json")["syy"] == V.SYY and not (y.tyo / "yhteys.json").exists()
    assert V.aktivoi(y.tyo, VANHA) is None and V.aktivoi(y.tyo, NYT) is None
    await y.minuutit(40)
    assert y.restart == [1] and y.versio() == VANHA


@pytest.mark.parametrize("vastaus", [(None, None), (503, {"ok": False}), (200, None), (200, {"ok": False}), (502, None)])
async def test_netti_tai_palvelin_poikki_ei_palauta(hass, palvelin, y, vastaus):
    await alku(hass, palvelin, y)
    await y.minuutit(14)
    y.vastaus = vastaus
    await y.minuutit(180)
    assert y.versio() == NYT and not y.restart
    y.vastaus = (200, {"ok": True})
    await y.minuutit(15)
    assert y.versio() == NYT          # aika alkoi alusta


@pytest.mark.parametrize("tila", [401, 403, 429, 500, 503])
async def test_palvelimen_virhe_sillalle_ei_palauta(hass, palvelin, y, tila):
    await alku(hass, palvelin, y, tila)
    await y.minuutit(60)
    assert y.versio() == NYT and not y.restart


async def test_tunnus_tai_kanta_ei_kelpaa_viimeisessa_tarkistuksessa(hass, palvelin, y):
    await alku(hass, palvelin, y)
    for v in ((401, None), (500, None), (None, None)):
        y.tunnus = v
        await y.minuutit(20)
        assert y.versio() == NYT and not y.restart


async def test_onnistui_minuutissa_14(hass, palvelin, y):
    e = await alku(hass, palvelin, y)
    await y.minuutit(14)
    palvelin.tilat[UUSI] = 200
    silta = hass.data[DOMAIN][e.entry_id]
    t = asyncio.ensure_future(silta._kyselysilmukka())
    for _ in range(200):
        await asyncio.sleep(0.005)
        if y.vahti() is None:
            break
    t.cancel()
    await hass.async_block_till_done()
    assert y.vahti() is None and not (y.tyo / "yhteys.json").exists()
    await y.minuutit(60)
    assert y.versio() == NYT and not y.restart


async def test_uudelleenkaynnistys_kesken_odotuksen(hass, palvelin, y):
    e = await alku(hass, palvelin, y)
    await y.minuutit(14)
    await hass.config_entries.async_reload(e.entry_id)
    await tausta(hass)
    assert y.vahti() is not None
    await y.minuutit(15)
    assert y.versio() == NYT
    await y.minuutit(1)
    assert y.versio() == VANHA


async def test_este_lykkaa(hass, palvelin, y):
    await alku(hass, palvelin, y)
    y.este = ["halytin_viritetty"]
    await y.minuutit(40)
    assert y.versio() == NYT and not y.restart
    y.este = []
    await y.minuutit(1)
    await hass.async_block_till_done()
    assert y.versio() == VANHA and y.restart == [1]


async def test_palautus_ei_odota_toista_asennusta(hass, palvelin, y, monkeypatch):
    """🔴 Katselmus 28.12.2026: vanhentunut `in_progress` ei saa estää palautusta eikä sen käynnistystä."""
    await alku(hass, palvelin, y)
    hass.states.async_set("update.shelly_firmware", "on", {"in_progress": True})
    y.este = ["paivitys_kesken"]
    heti, kerrat = AP.AutoPaivitys._restart_myohemmin, []

    def enintaan_kolme(s, *args, **kw):                     # viive on testissä nolla: lykkäys ei saa jäädä ikuiseksi silmukaksi
        kerrat.append(1)
        if len(kerrat) <= 3:
            heti(s, *args, **kw)
    monkeypatch.setattr(AP.AutoPaivitys, "_restart_myohemmin", enintaan_kolme)
    await y.minuutit(16)
    await hass.async_block_till_done()
    assert y.versio() == VANHA and y.restart == [1]


@pytest.mark.parametrize("syy", ["ei_varakopiota", "vaara_versio", "ei_itsepaivitysta", "vanha_merkki"])
async def test_ei_vahtia(hass, palvelin, y, syy):
    if syy == "ei_varakopiota":
        (y.tyo / "vanha/klevra/__init__.py").unlink()
    elif syy == "vaara_versio":
        I.kirjoita_merkki(y.tyo, NYT, "1.99.0")
    elif syy == "ei_itsepaivitysta":
        I.vahvista(y.tyo)
    else:
        I.kirjoita_merkki(y.tyo, "1.99.9", VANHA)
    await alku(hass, palvelin, y)
    assert y.vahti() is None and not (y.tyo / "yhteys.json").exists()


async def test_kirjaus_ei_onnistu_ei_palauteta(hass, palvelin, y, monkeypatch):
    await alku(hass, palvelin, y)

    async def ei(_s):
        return None

    monkeypatch.setattr(AP.AutoPaivitys, "tallenna", ei)
    await y.minuutit(40)
    auto = hass.data["klevra_autopaivitys"]
    assert y.versio() == NYT and not y.restart and AP.ITSE_ENTITEETTI not in auto.tila["epaonnistuneet"] and auto._purut and not auto._kierroksella
    auto.lopeta()


async def test_yhteys_syntyy_kesken_kirjauksen(hass, palvelin, y, monkeypatch):
    await alku(hass, palvelin, y)
    v, alkup = y.vahti(), V._kirjoita

    def kirjoita(polku, sisalto):
        alkup(polku, sisalto)
        if polku.name == "palautettu.json":
            hass.loop.call_soon_threadsafe(v.onnistui)

    monkeypatch.setattr(V, "_kirjoita", kirjoita)
    await y.minuutit(16)
    await hass.async_block_till_done()
    assert y.versio() == NYT and not y.restart and AP.ITSE_ENTITEETTI not in levy(hass)["epaonnistuneet"]


async def test_hass_ei_viela_kaynnissa_ja_vahdin_vika(hass, palvelin, y, monkeypatch, caplog):
    monkeypatch.setattr(V, "aktivoi", lambda *_a: 1 / 0)
    await alku(hass, palvelin, y, 200)
    assert "yhteysvahti ei käynnistynyt" in caplog.text and I.lue_merkki(y.tyo) is None
    s = V.Laskuri(900)
    assert not any(s.tikki(t * 60, False, True, False) for t in range(60))
    assert not s.tikki(3600, True, True, False) and s.tikki(3600 + 60 * 60, True, True, False) is False       # tikkien väli liian pitkä
    assert [s.tikki(7200 + t * 60, True, True, False) for t in range(1, 16)][-1] is True


async def test_vaihdon_virhe_ei_jata_tilaa_rikki(hass, palvelin, y, monkeypatch, caplog):
    await alku(hass, palvelin, y)

    def ei(*_a):
        raise OSError("vain luku")

    monkeypatch.setattr(I, "palauta", ei)
    await y.minuutit(40)
    await hass.async_block_till_done()
    auto, d = hass.data["klevra_autopaivitys"], levy(hass)
    assert y.versio() == NYT and not y.restart and y.vahti() is None and "ei voitu" not in caplog.text and "voitu palauttaa (OSError)" in caplog.text
    assert AP.ITSE_ENTITEETTI not in d["epaonnistuneet"] and d["kesken"] is None and auto._purut and not auto._kierroksella
    assert not (y.tyo / "palautettu.json").exists() and not (y.tyo / "yhteys.json").exists()


async def test_kaynnistyva_home_assistant_ei_ole_kaynnissa(hass, palvelin, y):
    from homeassistant.core import CoreState

    await alku(hass, palvelin, y)
    hass.set_state(CoreState.starting)
    await y.minuutit(40)
    assert y.versio() == NYT and not y.restart
    hass.set_state(CoreState.running)
    await y.minuutit(15)
    assert y.versio() == NYT
    await y.minuutit(1)
    assert y.versio() == VANHA


async def test_purku_pysayttaa(hass, palvelin, y):
    e = await alku(hass, palvelin, y)
    v = y.vahti()
    await hass.config_entries.async_unload(e.entry_id)
    assert y.vahti() is None and v._tehtava is None and (y.tyo / "yhteys.json").exists()
