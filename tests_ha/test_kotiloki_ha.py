"""🧾 Kotiloki oikealla Home Assistant -ytimellä (kotiloki_ha.py): tallentimen recorder_runs, system_log ilman lokitiedostoa, oikeat rekisterit,
Starlink-integraation oikeat tunnisteet, uudelleenkäynnistys, merkinnän purku, uudelleenlataus ja poisto. Puhtaat osat: tests/test_kotiloki.py.

Kaikki nimet, osoitteet ja tunnukset ovat keksittyjä. 🔴 Yksikään niistä ei saa näkyä tuloksessa eikä levyn puskurissa."""
import json
import logging
import os
import pathlib
import re

import pytest
import conftest
from conftest import UUSI
from homeassistant.config_entries import ConfigEntryState
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.klevra import kotiloki as KP, kotiloki_ha as KH

SALAT = ["maija.esimerkki@example.com", "AA:BB:CC:DD:EE:01", "192.168.68.117", "MokkiVerkko_5G", "sk_live_Salainen123", "Esimerkkitie 12 B", "Maijan puhelin", "Mökin rele",
         "switch.mokin_rele", "ut01000000-00000000-00aabbcc"]


def puhdasta(x):
    s = (x if isinstance(x, str) else json.dumps(x, ensure_ascii=False)).lower()
    return [y for y in SALAT if y.lower() in s]


@pytest.fixture(autouse=True)
async def _omat(recorder_mock, hass, enable_custom_integrations):
    """Conftestin samanniminen kiinnike tekisi `hass`in ennen tallenninta; testikehys vaatii tallentimen ensin."""
    yield
    for e in hass.config_entries.async_entries("klevra"):
        if e.state.recoverable:
            await hass.config_entries.async_unload(e.entry_id)
    await hass.async_block_till_done()


@pytest.fixture
def puskuri(tmp_path, monkeypatch):
    """Puskuri testin omaan kansioon: oikea tiedosto, ei testikehyksen yhteiseen asetuskansioon."""
    polku = str(tmp_path / "klevra_kotiloki.json")
    monkeypatch.setattr(KH, "TIEDOSTO", polku)
    return polku


@pytest.fixture
def lupa(monkeypatch):
    """Palvelimen vastauksen `kotiloki`-kenttä: puuttuu (vanha palvelin), True tai False."""
    tila = {}
    oikea = conftest.Vastaus.json

    async def json_(self):
        return {**(await oikea(self)), **tila}

    monkeypatch.setattr(conftest.Vastaus, "json", json_)
    return tila


async def tausta(hass):
    import asyncio

    for _ in range(20):
        await asyncio.sleep(0)
    await hass.async_block_till_done()
    await asyncio.sleep(0.05)
    await hass.async_block_till_done()


async def kaynnista(hass):
    e = MockConfigEntry(domain="klevra", title="Klevra Home", unique_id=UUSI[:16], data={"tunnus": UUSI, "palvelin": "https://x.invalid"})
    e.add_to_hass(hass)
    assert await hass.config_entries.async_setup(e.entry_id)
    await tausta(hass)
    assert e.state is ConfigEntryState.LOADED
    return e


def lajit(o):
    return [(e["l"], e.get("mika") or e.get("luokka") or e.get("syy")) for e in o.raportti({})["tapahtumat"]]


async def test_oletus_pois_vanha_palvelin_ei_keraa_mitaan(hass, palvelin, puskuri, lupa):
    await kaynnista(hass)
    o = KH.hae(hass)
    assert palvelin.havainnot and o is not None and o.r is None and o._purut == [] and not os.path.exists(puskuri)
    assert o.raportti({}) == {"versio": 2, "paalla": False, "tapahtumat": []}


async def test_paalla_recorder_runs_system_log_ilman_lokitiedostoa_ja_hallintatehtava(hass, palvelin, puskuri, lupa, caplog):
    lupa["kotiloki"] = True
    assert await async_setup_component(hass, "system_log", {})
    hass.config.components.add("shelly")
    e = await kaynnista(hass)
    o = KH.hae(hass)
    assert o.r is not None and os.path.exists(puskuri)
    assert not os.path.exists(hass.config.path("home-assistant.log"))          # uusi Home Assistant OS: lokitiedostoa ei ole
    for _ in range(2):
        logging.getLogger("homeassistant.components.shelly").error("Error fetching Mökin rele data: Timeout at 192.168.68.117 (AA:BB:CC:DD:EE:01)")
    logging.getLogger("maija.esimerkki@example.com").warning("Login attempt failed: sk_live_Salainen123 on MokkiVerkko_5G, Esimerkkitie 12 B")
    caplog.clear()
    await hass.async_block_till_done()
    await o._lokikierros()
    await o._lokikierros()                                                       # sama muistin merkintä ei kertaudu
    await o._ajot()
    await o._ajot()
    v = o.raportti({})
    loki = {(x["lahde"], x["luokka"], x["taso"]): x["n"] for x in v["tapahtumat"] if x["l"] == "loki"}
    assert v["loki"] == "loki_muistista" and ("keruu", "loki_muistista") in lajit(o)
    assert loki[("shelly", "aikakatkaisu", "error")] == 2 and loki[("muu", "kirjautuminen_epaonnistui", "warning")] == 1
    ha = [x for x in v["tapahtumat"] if x["l"] == "ha"]
    assert [x["mika"] for x in ha] == ["kaynnistys"]                            # tallentimen käynnissä oleva ajo, kerran
    # Edellinen ajo, joka päättyi väärin (sähkökatko): pysähdys näkyy ja on merkitty epäsiistiksi.
    from datetime import timedelta

    from homeassistant.components.recorder import get_instance
    from homeassistant.components.recorder.db_schema import RecorderRuns
    from homeassistant.components.recorder.util import session_scope
    from homeassistant.util import dt as dt_util

    def _lisaa():
        with session_scope(session=get_instance(hass).get_session()) as s:
            s.add(RecorderRuns(start=dt_util.utcnow() - timedelta(hours=5), end=dt_util.utcnow() - timedelta(hours=1), closed_incorrect=True))

    await get_instance(hass).async_add_executor_job(_lisaa)
    await o._ajot()
    ha = sorted((x for x in o.raportti({})["tapahtumat"] if x["l"] == "ha"), key=lambda x: x["t"])
    assert [(x["mika"], x.get("siisti")) for x in ha] == [("kaynnistys", None), ("pysahdys", False), ("kaynnistys", None)]
    v = o.raportti({})
    assert puhdasta(v) == []
    await o._kirjoita(pakko=True)
    assert puhdasta(pathlib.Path(puskuri).read_text(encoding="utf-8")) == []
    # Sama hallintatehtävän kautta, kuten palvelin sen pyytää.
    silta = hass.data["klevra"][e.entry_id]
    t = (await silta.hallinta._kotiloki({}))["kotiloki"]
    assert t["paalla"] is True and len(t["tapahtumat"]) == len(v["tapahtumat"]) and t["jatkuu"] is False and o.r.merkinta == e.entry_id
    uudet = (await silta.hallinta._kotiloki({"sarja": t["sarja"], "kohta": t["kohta"], "kerta": t["kerta"]}))["kotiloki"]
    assert uudet["tapahtumat"] == [] and uudet["kohta"] == t["kohta"]                # palvelin saa vain muuttuneet


async def test_laitteen_katoaminen_oikeilla_rekistereilla_ja_kielletyt_jaavat_pois(hass, palvelin, puskuri, lupa):
    lupa["kotiloki"] = True
    me = MockConfigEntry(domain="shelly", title="Mökin rele")
    me.add_to_hass(hass)
    laitteet, entiteetit = dr.async_get(hass), er.async_get(hass)
    rele = laitteet.async_get_or_create(config_entry_id=me.entry_id, identifiers={("shelly", "aabbccddee01")}, name="Mökin rele", manufacturer="Shelly", model="Plus 1PM")
    lukko = laitteet.async_get_or_create(config_entry_id=me.entry_id, identifiers={("shelly", "lukko")}, name="Ulko-oven lukko", manufacturer="X", model="Y")
    puhelin = laitteet.async_get_or_create(config_entry_id=me.entry_id, identifiers={("shelly", "puh")}, name="Maijan puhelin", manufacturer="X", model="Y")
    e_rele = entiteetit.async_get_or_create("switch", "shelly", "aabbccddee01-switch", device_id=rele.id, suggested_object_id="mokin_rele", config_entry=me).entity_id
    e_lukko = entiteetit.async_get_or_create("lock", "shelly", "lukko-1", device_id=lukko.id, config_entry=me).entity_id
    e_puh = entiteetit.async_get_or_create("switch", "shelly", "puh-1", device_id=puhelin.id, config_entry=me).entity_id
    for x in (e_rele, e_lukko, e_puh):
        hass.states.async_set(x, "on")
    await kaynnista(hass)
    o = KH.hae(hass)
    await o._minuutti()
    assert set(o._edustajat) == {e_rele}                                         # lukkoa ja puhelinta ei seurata lainkaan
    for x in (e_rele, e_lukko, e_puh):
        hass.states.async_set(x, "unavailable")
    await hass.async_block_till_done()
    hass.states.async_set(e_rele, "off")
    hass.states.async_set(e_rele, "on")                                          # tilan vaihto ei ole tapahtuma
    await hass.async_block_till_done()
    t = [x for x in o.raportti({})["tapahtumat"] if x["l"] == "laite"]
    assert [(x["mika"], x["laite"], x["lk"]) for x in t] == [("katosi", rele.id, "paikallinen"), ("palasi", rele.id, "paikallinen")]
    assert puhdasta(o.raportti({})) == [] and lukko.id not in json.dumps(t) and puhelin.id not in json.dumps(t)
    assert o.laite_id(e_rele) == rele.id and o.laite_id("switch.ei_ole") is None


async def test_starlink_oikeat_tunnisteet_muutoskohdat_eika_sijaintia(hass, palvelin, puskuri, lupa):
    """Tunnisteet ovat samat kuin Home Assistantin Starlink-integraatio antaa: «<antennin id>_<key>»."""
    lupa["kotiloki"] = True
    me = MockConfigEntry(domain="starlink", title="Starlink")
    me.add_to_hass(hass)
    rek, aid, eid = er.async_get(hass), "ut01000000-00000000-00aabbcc", {}
    for dom, avain in (("sensor", "ping"), ("sensor", "ping_drop_rate"), ("sensor", "last_boot_time"), ("sensor", "azimuth"), ("sensor", "elevation"),
                       ("binary_sensor", "connection"), ("binary_sensor", "currently_obstructed"), ("binary_sensor", "thermal_throttle"), ("binary_sensor", "update"),
                       ("binary_sensor", "unexpected_location"), ("binary_sensor", "power_save_idle"), ("switch", "stowed"), ("device_tracker", "device_location")):
        eid[avain] = rek.async_get_or_create(dom, "starlink", f"{aid}_{avain}", config_entry=me).entity_id
    aseta = lambda **k: [hass.states.async_set(eid[a], str(v)) for a, v in k.items()]  # noqa: E731
    aseta(ping=32.5, ping_drop_rate=0.0, last_boot_time="2027-01-02T08:00:00+00:00", azimuth=181.2, elevation=41.0, connection="on", currently_obstructed="off", thermal_throttle="off",
          update="off", unexpected_location="on", power_save_idle="off", stowed="off")
    hass.states.async_set(eid["device_location"], "home", {"latitude": 61.1234, "longitude": 25.4321})
    await kaynnista(hass)
    o = KH.hae(hass)
    await o._minuutti()
    aseta(ping=36.0, ping_drop_rate=0.01)                                        # sama luokka: ei uutta riviä
    o._nayte(100.0)
    aseta(connection="off", ping="unavailable", ping_drop_rate=35.0, currently_obstructed="on", update="on")
    o._nayte(160.0)
    aseta(connection="on", ping=240.0, ping_drop_rate=2.0, currently_obstructed="off", thermal_throttle="on", stowed="on", last_boot_time="2027-01-02T13:31:00+00:00")
    o._nayte(460.0)
    t = [x for x in o.raportti({})["tapahtumat"] if x["l"] in ("netti", "antenni")]
    tilat = [(x.get("viive"), x.get("havikki"), x.get("liput")) for x in t if x["l"] == "antenni" and x["mika"] == "tila"]
    assert tilat == [("alle_50", "0", []), (None, "yli_20", ["este", "paivitys"]), ("yli_200", "1_5", ["kuumuus", "paivitys", "pysakoity"])]
    netti = [(x["lahde"], x["mika"], x.get("kesto_s")) for x in t if x["l"] == "netti"]
    assert netti == [("antenni", "poikki", None), ("antenni", "palasi", 300)]
    assert [x["mika"] for x in t if x["l"] == "antenni"].count("uudelleenkaynnistys") == 1
    ulos = json.dumps(o.raportti({}))
    assert puhdasta(ulos) == [] and "sijainti" not in ulos and "61.12" not in ulos and "181" not in ulos and "azimuth" not in ulos
    # 🔴 Avaimet ovat asennetun Home Assistantin lähteessä: jos integraatio nimeää ne uudelleen, tämä kaatuu eikä antenni hiljene huomaamatta.
    import homeassistant.components as HC      # integraatiota ei tuoda: sen kirjasto (starlink_grpc) ei kuulu testiympäristöön

    lahde = {n: (pathlib.Path(HC.__file__).parent / "starlink" / f"{n}.py").read_text(encoding="utf-8") for n in ("sensor", "binary_sensor", "switch", "entity")}
    avaimet = lambda n: set(re.findall(r'key="([a-z_]+)"', lahde[n]))  # noqa: E731
    assert set(KP.ANTENNI_BINAARIT) <= avaimet("binary_sensor") and set(KP.ANTENNI_KYTKIMET) <= avaimet("switch") and set(KP.ANTENNI_MITTARIT) <= avaimet("sensor")
    assert "connection" in avaimet("binary_sensor") and "_{description.key}" in lahde["entity"]


async def test_uudelleenkaynnistys_purku_uudelleenlataus_ja_poisto(hass, palvelin, puskuri, lupa):
    lupa["kotiloki"] = True
    e = await kaynnista(hass)
    o = KH.hae(hass)
    KH.yhteys(hass, OSError("192.168.68.117"))
    KH.yhteys(hass)
    ennen, sarja = [x["id"] for x in o.raportti({})["tapahtumat"]], o.r.sarja
    assert ("yhteys", "poikki") in lajit(o) and len(o._purut) == 2
    # Merkintä puretaan (uudelleenlataus): kuuntelijat pois, puskuri levyllä, olio pois.
    assert await hass.config_entries.async_unload(e.entry_id)
    await hass.async_block_till_done()
    assert KH.hae(hass) is None and o.r is None and o._purut == [] and o._kuuntelu is None and os.path.exists(puskuri)
    assert len(json.loads(pathlib.Path(puskuri).read_text())["rivit"]) == len(ennen)
    # Uudelleenkäynnistys ilman palvelinta (nettikatko): puskuri on levyllä → keruu jatkuu heti, uusi käynnistyskerta, vanhat tunnisteet säilyvät.
    lupa.pop("kotiloki")
    palvelin.tilat[UUSI] = "verkko"
    assert await hass.config_entries.async_setup(e.entry_id)
    await tausta(hass)
    o2 = KH.hae(hass)
    assert o2 is not o and o2.r is not None and o2.r.istunto == 2 and o2.r.sarja == sarja
    # ⚡ Uusi käynnistyskerta on levyllä jo ennen ensimmäistä vastausta: sähkökatko nyt ei antaisi samaa numeroa uudestaan.
    assert json.loads(pathlib.Path(puskuri).read_text())["istunto"] == 2 and o2.r.levylla is True and o2.raportti({})["kerta"] == 2
    jalkeen = o2.raportti({})["tapahtumat"]
    assert [x["id"] for x in jalkeen][:len(ennen)] == ennen and jalkeen[-1]["id"].startswith(f"{sarja}-2-") and jalkeen[-1]["kello"] == "laite"
    # Omistaja kytkee pois: puskuri poistetaan levyltä ja muistista.
    await KH.vastaus(hass, {"kotiloki": False})
    assert o2.r is None and not os.path.exists(puskuri) and o2._purut == []
    # Uudelleen päälle ja Klevra poistetaan Home Assistantista: puskuri ei jää levylle.
    await KH.vastaus(hass, {"kotiloki": True}, e.entry_id)
    assert o2.r is not None and os.path.exists(puskuri) and o2.r.sarja != sarja          # uusi valinta = uusi sarja: vanhoja tunnisteita ei käytetä uudestaan
    assert await hass.config_entries.async_remove(e.entry_id)
    await hass.async_block_till_done()
    assert KH.hae(hass) is None and not os.path.exists(puskuri) and not os.path.exists(puskuri + ".tmp")


async def test_tunnus_hylatty_401_keruu_loppuu_ja_puskuri_poistuu(hass, palvelin, puskuri, lupa):
    """🔴 Paikka poistettu tai tunnus hylätty: palvelin vastaa 401. Omistajan valinta ei ole enää voimassa, joten mitään ei saa jäädä kerääntymään levylle."""
    lupa["kotiloki"] = True
    e = await kaynnista(hass)
    o, silta = KH.hae(hass), hass.data["klevra"][e.entry_id]
    assert o.r is not None and os.path.exists(puskuri) and o.r.merkinta == e.entry_id
    # Toisen merkinnän hylkäys ei koske tätä keruuta; oman hylkäys lopettaa. (Kyselysilmukan 401-haara kutsuu tätä: tests/test_kotiloki.py vahtii kutsun.)
    await KH.hylatty(hass, "jokin_toinen_merkinta")
    assert o.r is not None and os.path.exists(puskuri)
    await KH.hylatty(hass, silta.entry.entry_id)
    assert o.r is None and not os.path.exists(puskuri) and o._purut == [] and o.lupa.paalla is False
