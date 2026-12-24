"""📦 Kysely ja koko kodin kuva omilla yhteyksillään aidolla Home Assistantilla (Home 10 24.12.2026). Palvelin on pitkä kysely, joka vastaa
heti, kun tehtävä jonotetaan, kuten oikea palvelin. Kuva tai tulos voi jumittua: komento ja seuraava tehtävä eivät saa odottaa sitä."""
import asyncio
import gzip
import json
import time

import custom_components.klevra as K
import pytest
from conftest import UUSI, Vastaus
from custom_components.klevra import lahetys
from test_kaksi_merkintaa import merkinta


class Vast(Vastaus):
    def __init__(self, status, hallinta=(), komennot=()):
        super().__init__(status)
        self.hallinta, self.komennot = list(hallinta), list(komennot)

    async def json(self):
        return {"ok": True, "komennot": self.komennot, "hallinta": self.hallinta, "seuraava_s": 1 if self.hallinta or self.komennot else 5}


class Koti:
    def __init__(self):
        self.jono, self.heratys = [], asyncio.Event()
        self.kyselyt, self.kuvat, self.osittaiset, self.valmiit = [], [], [], {}
        self.kuva_kestaa = 0.0
        self.tulos_virheita = 0
        self.ei_pakkausta = False
        self.raakoja = 0

    def tehtava(self, tid, toiminto):
        self.jono.append({"id": tid, "toiminto": toiminto, "tiedot": {}})
        self.heratys.set()

    def nouda(self):
        ulos, self.jono = self.jono, []
        self.heratys.clear()
        return ulos

    async def get(self, *_a, **_k):
        return Vast(200)

    async def post(self, url, data=None, headers=None, timeout=None, **_k):
        if headers.get("Content-Encoding") == "gzip":
            if self.ei_pakkausta:
                return Vast(415)
            data = gzip.decompress(data)
        elif len(data) >= lahetys.PAKKAUSRAJA:
            self.raakoja += 1
        r = json.loads(data)
        if r.get("osittainen") is not True:
            await asyncio.sleep(self.kuva_kestaa)
            self.kuvat.append(r)
            return Vast(200)
        if r["odota_s"] == 0 and r["hallinta_tulokset"] and self.tulos_virheita:
            self.tulos_virheita -= 1
            raise OSError("yhteys katkesi")
        for t in r["hallinta_tulokset"]:
            self.valmiit.setdefault(t["id"], time.monotonic())
        if not r["odota_s"]:
            self.osittaiset.append(r)
            return Vast(200)
        self.kyselyt.append(r)
        if not self.jono:
            try:
                await asyncio.wait_for(self.heratys.wait(), r["odota_s"])
            except asyncio.TimeoutError:
                return Vast(200)
        return Vast(200, self.nouda())


@pytest.fixture
async def koti2(hass, monkeypatch, koti):
    k = Koti()
    monkeypatch.setattr(K, "async_get_clientsession", lambda h: k)
    monkeypatch.setattr(lahetys, "TULOS_TAUOT_S", (0.05, 0.05))
    monkeypatch.setattr(lahetys, "KUVA_MIN_S", 0.2)
    monkeypatch.setattr(lahetys, "KUVA_KOOSTE_S", 0.05)
    for i in range(60):
        hass.states.async_set(f"sensor.teho_{i}", str(i), {"device_class": "power", "unit_of_measurement": "W", "friendly_name": f"Teho {i}"})
    e = merkinta(hass, UUSI)
    k.silta = None

    async def kaynnista():
        await hass.config_entries.async_setup(e.entry_id)
        k.silta = hass.data["klevra"][e.entry_id]
        await odota(lambda: k.kyselyt)
    k.kaynnista = kaynnista
    return k


async def odota(ehto, raja=3.0):
    alku = time.monotonic()
    while not ehto():
        assert time.monotonic() - alku < raja, "ei toteutunut ajoissa"
        await asyncio.sleep(0.01)
    return time.monotonic() - alku


async def test_kysely_kevyt_ja_koko_kuva_erikseen(hass, koti2):
    await koti2.kaynnista()
    await odota(lambda: koti2.kuvat)
    assert all(k["havainnot"] == [] and k["osittainen"] is True for k in koti2.kyselyt)
    assert len([h for h in koti2.kuvat[0]["havainnot"] if h["entiteetti"].startswith("sensor.teho_")]) == 60
    assert koti2.raakoja == 0                                   # iso runko pakattiin


async def test_hidas_kuva_ei_viivasta_tehtavaa(hass, koti2):
    koti2.kuva_kestaa = 2.0
    await koti2.kaynnista()
    assert not koti2.kuvat
    for i, t in enumerate(("palo_tila", "halytin", "kotipoissa")):
        koti2.tehtava(i, t)
    kesto = await odota(lambda: len(koti2.valmiit) == 3)
    assert kesto < 0.5 and not koti2.kuvat                      # tulokset perillä, kun kuva on vielä matkalla


async def test_tyhja_heratys_ei_tee_koti_kuuroksi(hass, koti2):
    """Kysely herää, mutta tehtävä lähti jo toisen kutsun vastauksessa: seuraava tehtävä ei saa odottaa 5 s taukoa (simulaatio 24.12.)."""
    await koti2.kaynnista()
    alkup = koti2.nouda
    koti2.nouda = lambda: (alkup(), [])[1]
    koti2.tehtava(1, "palo_tila")
    await asyncio.sleep(0.1)
    koti2.nouda = alkup
    koti2.tehtava(2, "halytin")
    assert await odota(lambda: 2 in koti2.valmiit) < 1.0


async def test_epaonnistunut_tulos_uusitaan_heti(hass, koti2):
    """Nikon koti 24.12.2026: tulos odotti pitkän kyselyn loppua (26–80 s), kun pikalähetys epäonnistui."""
    await koti2.kaynnista()
    koti2.tulos_virheita = 2
    koti2.tehtava(7, "palo_tila")
    assert await odota(lambda: 7 in koti2.valmiit) < 1.0


async def test_kaista_ei_odota_tuloksen_lahetysta(hass, koti2, monkeypatch):
    await koti2.kaynnista()
    ajetut, alkup = [], koti2.silta.hallinta.suorita

    async def suorita(t, d):
        ajetut.append(t)
        return await alkup(t, d)

    async def jumissa():
        await asyncio.sleep(5)
    monkeypatch.setattr(koti2.silta.hallinta, "suorita", suorita)
    monkeypatch.setattr(koti2.silta._jako, "_laheta", jumissa)
    koti2.tehtava(1, "palo_tila")
    koti2.tehtava(2, "halytin")
    assert await odota(lambda: ajetut == ["palo_tila", "halytin"]) < 0.5


async def test_kuvan_aikana_muuttunut_laite_lahtee_uudelleen(hass, koti2):
    """🔴 Vanhempi kuva voi saapua uudemman pikapäivityksen jälkeen: ohjattavan laitteen uusin tila lähetetään kuvan perään."""
    hass.states.async_set("light.eteinen", "off", {"friendly_name": "Eteinen"})
    koti2.kuva_kestaa = 1.5
    await koti2.kaynnista()
    hass.states.async_set("light.eteinen", "on", {"friendly_name": "Eteinen"})
    await odota(lambda: koti2.osittaiset)                       # pikapäivitys ehti perille ennen kuvaa
    assert not koti2.kuvat
    n = len(koti2.osittaiset)
    await odota(lambda: koti2.kuvat)
    assert any(h["entiteetti"] == "light.eteinen" and h["tila"] == "off" for h in koti2.kuvat[0]["havainnot"])
    await odota(lambda: any(h["entiteetti"] == "light.eteinen" and h["tila"] == "on" for r in koti2.osittaiset[n:] for h in r["havainnot"]))


async def test_muuttava_tehtava_pyytaa_kuvan_ja_luku_ei(hass, koti2):
    await koti2.kaynnista()
    await odota(lambda: koti2.kuvat)
    await asyncio.sleep(0.4)
    n = len(koti2.kuvat)
    koti2.tehtava(1, "anturi_historia")
    await odota(lambda: 1 in koti2.valmiit)
    await asyncio.sleep(0.4)
    assert len(koti2.kuvat) == n
    koti2.tehtava(2, "kerros_tallenna")
    await odota(lambda: len(koti2.kuvat) > n)


async def test_palvelin_joka_ei_huoli_pakattua(hass, koti2):
    koti2.ei_pakkausta = True
    await koti2.kaynnista()
    await odota(lambda: koti2.kuvat)
    assert koti2.raakoja >= 1 and koti2.silta._pakkaus is False


async def test_purku_pysayttaa_kuvan(hass, koti2):
    await koti2.kaynnista()
    await odota(lambda: koti2.kuvat)
    await hass.config_entries.async_unload(koti2.silta.entry.entry_id)
    await asyncio.sleep(0.05)
    n = len(koti2.kuvat)
    koti2.silta.pyyda_kuva()
    await asyncio.sleep(0.5)
    assert len(koti2.kuvat) == n


async def test_uusi_laite_kuvaan_heti(hass, koti2):
    """Ennen uusi entiteetti näkyi palvelimella vasta seuraavassa koko kuvassa (jopa minuutti), ja sen ohjaus vastasi 404."""
    await koti2.kaynnista()
    await odota(lambda: koti2.kuvat)
    await asyncio.sleep(0.4)
    hass.states.async_set("light.uusi", "off")
    await odota(lambda: any(h["entiteetti"] == "light.uusi" for h in koti2.kuvat[-1]["havainnot"]))


async def test_kaikki_sillan_pyynnot_kulkevat_omaa_istuntoa(hass, koti2, pika):
    """Home 10, testikoti 24.12.2026: kun vain tulokset siirrettiin, pitkä kysely sai jaetun poolin vanhan yhteyden. Kaikki samaan istuntoon."""
    await koti2.kaynnista()
    koti2.tehtava(9, "palo_tila")
    await odota(lambda: 9 in koti2.valmiit and koti2.kuvat)
    assert any(t["id"] == 9 for r in pika.rungot for t in r["hallinta_tulokset"])
    assert any(r.get("odota_s") for r in pika.rungot)       # pitkä kysely
    assert any(r.get("havainnot") for r in pika.rungot)     # kodin kuva
    assert len(pika.rungot) >= len(koti2.kyselyt) + len(koti2.kuvat)
    await koti2.silta.sulje_pikaistunto()
    assert pika.suljettu


async def test_pikayhteys_sulkee_hiljaisen_yhteyden_ennen_kuin_se_voi_vanheta(monkeypatch):
    import importlib

    from custom_components.klevra import pikayhteys

    monkeypatch.undo()      # conftestin valeistunto pois: tässä katsotaan oikeaa
    s = importlib.reload(pikayhteys).luo()
    try:
        assert s.connector._keepalive_timeout == 5 and "HomeAssistant" in s.headers["User-Agent"]
    finally:
        await s.close()

