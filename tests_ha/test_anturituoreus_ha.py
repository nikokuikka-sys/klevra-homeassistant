"""Bluetooth-kosteusanturi, jota kukaan ei enää kuule (Niko 30.12.2026). Oikealla HA-ytimellä; Bluetoothin kirjanpito on testin.

Kodissa puhallin seurasi 17 tuntia lukemaa, jonka uudelleenkäynnistys oli palauttanut: tila näytti tuoreelta, vaikka anturi mittasi jo 75 %."""
import time
from types import SimpleNamespace

import pytest
from conftest import KOS, PUH
from homeassistant.components import bluetooth
from homeassistant.helpers import device_registry as dr, entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed

from custom_components.klevra import Klevrasilta, anturituoreus
from custom_components.klevra.puhallin import OppivatPuhaltimet

OSOITE = "AA:BB:CC:00:11:22"
KOSTEUS = {"device_class": "humidity", "unit_of_measurement": "%"}


@pytest.fixture
async def anturi(hass, koti, hass_storage, freezer, monkeypatch):
    e = MockConfigEntry(domain="bthome", unique_id=OSOITE)
    e.add_to_hass(hass)
    laite = dr.async_get(hass).async_get_or_create(config_entry_id=e.entry_id, connections={(dr.CONNECTION_BLUETOOTH, OSOITE)})
    for nimi, eid in (("humidity", KOS), ("battery", "sensor.paristo")):
        hass.states.async_remove(eid)
        assert er.async_get(hass).async_get_or_create("sensor", "bthome", f"{OSOITE}-{nimi}", device_id=laite.id, config_entry=e,
                                                      suggested_object_id=eid.split(".")[1]).entity_id == eid

    class Anturi:
        kuultu = None
        kutsut = koti

        def __init__(self):
            self.alku = freezer.time_to_freeze

        def kello(self):
            return 1000.0 + (freezer.time_to_freeze - self.alku).total_seconds()

        async def laheta(self, arvo):
            self.kuultu = self.kello()
            hass.states.async_set(KOS, str(arvo), KOSTEUS)
            await hass.async_block_till_done()

        async def kulu(self, minuutteja, arvo=None):
            for _ in range(minuutteja):
                freezer.tick(60)
                if arvo is not None:
                    self.kuultu = self.kello()
                async_fire_time_changed(hass)
                await hass.async_block_till_done()

        async def puhaltimet(self, kosteus=KOS, **tila):
            nyt = time.time()
            hass_storage["klevra.puhaltimet"]["data"]["puhaltimet"] = {"kylpy": {
                "nimi": "Kylpy", "puhallin": PUH, "kosteus": kosteus, "oma": bool(tila), "asetukset": {"nousu": 16, "min_kaynti_min": 5, "max_kaynti_min": 30, "yla": 70},
                "tila": {"lokerot": [[nyt - i * 300, 42.0] for i in range(500, 0, -1)], "lyhyt": [[nyt - 60, 42.0]], "viimeisin": 42.0, **tila}}}
            self.p = OppivatPuhaltimet(hass)
            await self.p.lataa()
            return self.p

        def lajit(self):
            return [h["laji"] for h in self.p.huomiot["kylpy"]]

    a = Anturi()
    monkeypatch.setattr(anturituoreus, "_kello", a.kello)
    monkeypatch.setattr(bluetooth, "async_last_service_info",
                        lambda _h, osoite, connectable=True: SimpleNamespace(time=a.kuultu) if a.kuultu is not None and osoite == OSOITE and not connectable else None)
    anturituoreus.aloita(hass)
    hass.states.async_set(PUH, "off")
    hass.states.async_set(KOS, "42", KOSTEUS)           # uudelleenkäynnistyksen palauttama arvo
    hass.states.async_set("sensor.paristo", "90", {"device_class": "battery"})
    yield a
    if getattr(a, "p", None):
        a.p.lopeta()


async def test_palautettu_lukema_ei_ole_tuore(hass, anturi):
    t = anturituoreus.lue(hass, KOS)
    assert t["ble"] and t["vanha"] and t["vahintaan"] and not anturituoreus.ei_kuulu(t)      # käynnistyksen jälkeen odotetaan ensin
    await anturi.kulu(16)
    assert anturituoreus.ei_kuulu(anturituoreus.lue(hass, KOS))
    await anturi.laheta(42)
    t = anturituoreus.lue(hass, KOS)
    assert not t["vanha"] and t["ika_s"] == 0
    await anturi.kulu(60, arvo=42)                       # arvo ei muutu, mutta lähetys kuuluu: HA ei päivitä tilaa
    assert anturituoreus.tuore(hass, KOS)
    await anturi.kulu(15)
    assert anturituoreus.tuore(hass, KOS)
    await anturi.kulu(1)
    assert not anturituoreus.tuore(hass, KOS)
    anturi.kuultu = None                                 # Bluetooth unohti laitteen: viimeinen kuultu hetki muistetaan
    assert anturituoreus.lue(hass, KOS)["ika_s"] == 16 * 60


async def test_muuttumaton_mqtt_anturi_ei_ole_vanha(hass, anturi, freezer):
    hass.states.async_set("sensor.wifi", "50", KOSTEUS)
    freezer.tick(2 * 24 * 3600)                          # MQTT ei päivitä aikaa, kun arvo on sama
    assert anturituoreus.tuore(hass, "sensor.wifi")
    freezer.tick(24 * 3600 + 60)
    assert not anturituoreus.tuore(hass, "sensor.wifi")
    assert anturituoreus.lue(hass, "sensor.puuttuu") is None and not anturituoreus.tuore(hass, "sensor.puuttuu")


async def test_puhallin_kertoo_ettei_anturi_kuulu(hass, anturi):
    p = await anturi.puhaltimet()
    await anturi.kulu(1)
    k = p.kuvaus("kylpy")
    assert k["anturi"]["tila"] == "odotetaan" and k["kosteus"] is None and k["syy"] == "anturi_ei_kuulu"
    await anturi.kulu(20)
    k = p.kuvaus("kylpy")
    assert (k["tila"], k["syy"], k["kosteus"], k["anturi"]["tila"]) == ("odottaa", "anturi_ei_kuulu", None, "ei_kuulu")
    assert k["anturi"]["viimeksi"] is not None and k["kayra"][-1][1] is None
    s = hass.states.get("sensor.klevra_puhallin_kylpy_tila")
    assert s.attributes["anturi"] == "ei_kuulu" and s.attributes["kosteus"] is None
    assert anturi.lajit() == ["anturi_ei_kuulu"]
    lokeroita = len(p.oppivat["kylpy"].lokerot)
    await anturi.kulu(20)
    assert len(p.oppivat["kylpy"].lokerot) == lokeroita              # vanhasta lukemasta ei opita
    await p.tallenna()
    p.lopeta()
    p2 = anturi.p = OppivatPuhaltimet(hass)                          # uudelleenkäynnistys ei kirjaa samaa katkoa uudelleen
    await p2.lataa()
    await anturi.kulu(20)
    assert anturi.lajit() == ["anturi_ei_kuulu"]
    await anturi.laheta(43)
    k = p2.kuvaus("kylpy")
    assert (k["syy"], k["kosteus"], k["anturi"]["tila"]) == (None, 43.0, "kuuluu") and anturi.lajit() == ["anturi_ei_kuulu", "anturi_palasi"]


async def test_vanha_korkea_lukema_ei_kaynnista_ja_tuore_kaynnistaa(hass, anturi):
    hass.states.async_set(KOS, "75", KOSTEUS)
    p = await anturi.puhaltimet()
    await anturi.kulu(20)
    hass.states.async_set(KOS, "76", KOSTEUS)
    await hass.async_block_till_done()
    assert p.oppivat["kylpy"].tila == "odottaa"
    await anturi.laheta(75)
    assert p.oppivat["kylpy"].tila == "kay" and p.oppivat["kylpy"].syy == "yli_rajan"


async def test_kaynti_ilman_anturia_paattyy_enimmaisaikaan(hass, anturi):
    nyt = time.time()
    hass.states.async_set(PUH, "on")
    p = await anturi.puhaltimet(tila="kay", syy="akillinen_nousu", alkoi=nyt - 10 * 60, lahto=42.0)
    await anturi.kulu(15)                                # palautettu 42 % näyttäisi kuivalta
    assert p.oppivat["kylpy"].tila == "kay"
    await anturi.kulu(6)
    assert p.oppivat["kylpy"].tila == "tauko" and p.oppivat["kylpy"].tapahtumat[-1]["lopetus"] == "maksimiajan_tauko"
    await anturi.kulu(60)
    assert p.oppivat["kylpy"].tila == "odottaa"


async def test_palvelin_saa_todellisen_ian(hass, anturi):
    await anturi.kulu(20)
    silta = Klevrasilta(hass, "a" * 64, "https://x.invalid", [])

    def havainto(eid):
        return next(h for h in silta._kerää() if h["entiteetti"] == eid)

    for eid in (KOS, "sensor.paristo"):                               # laitteen kaikki entiteetit kertovat saman
        h = havainto(eid)
        assert h["kuultu"] == {"ika_s": h["raportoitu_ika_s"], "palautettu": True} and h["raportoitu_ika_s"] >= 1200
    await anturi.laheta(42)
    await anturi.kulu(2)
    assert havainto("sensor.paristo")["kuultu"] == {"ika_s": 120.0, "palautettu": False}
    hass.states.async_set("sensor.wifi", "50", KOSTEUS)
    assert "kuultu" not in havainto("sensor.wifi") and "raportoitu_ika_s" not in havainto("sensor.wifi")
    hass.states.async_set(KOS, "1", {"device_class": "door"})         # ovianturi lähettää vain tapahtumasta
    assert anturituoreus.kuultu(hass, KOS) is None


async def test_suihkuaani_ei_seuraa_vanhaa_lukemaa(hass, anturi):
    from custom_components.klevra.suihkuaani_ha import SuihkuaaniHa

    luettu = []
    o = SuihkuaaniHa.__new__(SuihkuaaniHa)
    o.hass, o._kello, o._ajasta, o._liike = hass, anturi.kello, lambda: None, lambda e: None
    o._lampokierros = o._saunakierros = lambda: None
    o.suihkut = {(KOS, "kosteus"): SimpleNamespace(havainto=lambda _n, c, _l: luettu.append(c), arvioi=lambda _n, _l, c: luettu.append(c))}
    o._kosteus(KOS, hass.states.get(KOS))
    o._minuutti()
    assert luettu == []
    await anturi.kulu(1)
    await anturi.laheta(60)
    o._kosteus(KOS, hass.states.get(KOS))
    o._minuutti()
    assert luettu == [60.0, 60.0]


async def _suihku(hass, anturi, eid, laheta):
    for x in (58, 59, 60, 60, 60):
        await laheta(x)
        await anturi.kulu(1)


@pytest.mark.parametrize("poissa", ["unavailable", "unknown"])
async def test_minuutin_poissaolo_ei_peita_suihkua(hass, anturi, poissa):
    """a1260 30.12.2026: katko suihkun alussa nollasi vertailukohdan, ja puhallin jäi odottamaan."""
    eid = "sensor.wifi"

    async def laheta(x):
        hass.states.async_set(eid, str(x), KOSTEUS)
        await hass.async_block_till_done()

    await laheta(42)
    p = await anturi.puhaltimet(kosteus=eid)
    await anturi.kulu(30)
    await laheta(poissa)
    await anturi.kulu(1)
    assert p.kuvaus("kylpy")["anturi"]["tila"] == "kuuluu" and anturi.lajit() == []
    await _suihku(hass, anturi, eid, laheta)
    assert p.oppivat["kylpy"].tila == "kay" and p.oppivat["kylpy"].syy == "akillinen_nousu"


@pytest.mark.parametrize(("hiljaa", "tila"), [(10, "kay"), (20, "odottaa")])
async def test_bluetooth_katkon_jalkeen_nousu_mitataan_alusta(hass, anturi, hiljaa, tila):
    """Alle 15 minuutin katko ei haittaa. Pidemmän jälkeen ei tiedetä, milloin kosteus nousi."""
    p = await anturi.puhaltimet()
    await anturi.kulu(1)
    await anturi.laheta(42)
    await anturi.kulu(30, arvo=42)
    await anturi.kulu(hiljaa)
    await _suihku(hass, anturi, KOS, anturi.laheta)
    assert p.oppivat["kylpy"].tila == tila


async def test_pitkaan_poissa_ollut_muu_anturi_ei_kuulu_eika_puhu_bluetoothista(hass, anturi):
    hass.states.async_set("sensor.wifi", "42", KOSTEUS)
    p = await anturi.puhaltimet(kosteus="sensor.wifi")
    await anturi.kulu(20)
    hass.states.async_set("sensor.wifi", "unavailable")
    await anturi.kulu(17)
    k = p.kuvaus("kylpy")
    assert k["anturi"]["tila"] == "ei_kuulu" and anturi.lajit() == ["anturi_ei_kuulu"]
    assert "Bluetooth" not in p.huomiot["kylpy"][0]["viesti"]
    assert 15 * 60 < time.time() - k["anturi"]["viimeksi"] <= 18 * 60


async def test_kaynnistyksessa_muistista_ladattu_lahetys_ei_ole_kuultu(hass, anturi):
    anturi.kuultu = anturi.kello()                       # HA antaa sille käynnistyshetken
    await anturi.kulu(1)
    assert anturituoreus.lue(hass, KOS)["vahintaan"] and not anturituoreus.tuore(hass, KOS)


async def test_suihkuaani_ei_kirjaa_vanhaa_huoneen_lampoa(hass, anturi):
    from custom_components.klevra.suihkuaani_ha import SuihkuaaniHa

    o = SuihkuaaniHa.__new__(SuihkuaaniHa)
    o.hass, o._kello, o._lammot, o.lupa = hass, anturi.kello, {}, True
    hass.states.async_set(KOS, "21", {"device_class": "temperature"})
    o._lampokierros()
    assert o._lammot[KOS] == []
    await anturi.kulu(1, arvo=21)
    o._lampokierros()
    assert [c for _t, c in o._lammot[KOS]] == [21.0]


async def test_lyhyt_uudelleenkaynnistys_ei_peita_suihkua(hass, anturi):
    """Käynnistyksen jälkeen odotetaan ensimmäistä lähetystä. Ennen käynnistystä mitattu lähtötaso on yhä voimassa."""
    p = await anturi.puhaltimet()
    p.oppivat["kylpy"].luettu = time.time() - 120
    await anturi.kulu(1)
    assert p.oppivat["kylpy"].anturi_vanha
    await _suihku(hass, anturi, KOS, anturi.laheta)
    assert p.oppivat["kylpy"].tila == "kay" and p.oppivat["kylpy"].syy == "akillinen_nousu"
