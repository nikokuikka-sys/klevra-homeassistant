"""🔥💧 HALLINTA 131 aidolla HA-ytimellä ja koko integraatiolla: oikea silta, tehtäväjako, laite- ja entiteettirekisteri sekä tapahtumat.
Palvelin on tynkä, joka antaa tehtäviä ja kirjaa vastaukset (Home 1 23.12.2026). Ei oikeita laitteita."""
import asyncio
import gzip
import json as jsonlib

import pytest
from conftest import UUSI
from homeassistant.config_entries import ConfigEntryState
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_mock_service

import custom_components.klevra as K
from custom_components.klevra import lahi

SAVU, SAVU2, VUOTO = "binary_sensor.keittio_savu", "binary_sensor.makuuhuone_savu", "binary_sensor.kph_vuoto"


class Vastaus:
    status = 200

    def __init__(self, tehtavat):
        self.tehtavat = tehtavat

    async def json(self):
        return {"ok": True, "komennot": [], "hallinta": self.tehtavat, "seuraava_s": 0 if self.tehtavat else 300}


class Palvelin:
    """Antaa jonon tehtävät ensimmäiselle kutsulle, kuten Klevran palvelin (nouto merkitsee lähetetyksi)."""

    def __init__(self):
        self.jono, self.tulokset, self.ilmoitukset, self.kutsut = [], [], [], []
        self.herata = asyncio.Event()

    async def post(self, url, data=None, headers=None, **_k):
        json = jsonlib.loads(gzip.decompress(data) if headers.get("Content-Encoding") == "gzip" else data)
        self.kutsut.append(json)
        self.tulokset += json.get("hallinta_tulokset") or []
        self.ilmoitukset += json.get("ilmoitukset") or []
        if json.get("odota_s") and not self.jono:       # pitkä kysely
            self.herata.clear()
            await self.herata.wait()
        t, self.jono = self.jono, []
        await asyncio.sleep(0)
        return Vastaus(t)

    async def get(self, *_a, **_k):
        return Vastaus([])

    def anna(self, *tehtavat):
        self.jono += tehtavat
        self.herata.set()


@pytest.fixture
async def talo(hass, monkeypatch):
    p = Palvelin()
    monkeypatch.setattr(K, "async_get_clientsession", lambda h: p)
    hass.config.components.add("http")
    muu = MockConfigEntry(domain="testi")
    muu.add_to_hass(hass)
    d = dr.async_get(hass).async_get_or_create(config_entry_id=muu.entry_id, identifiers={("testi", "vuoto")})
    r = er.async_get(hass)
    for dom, oid, nimi in (("binary_sensor", "kph_vuoto", "Suihkun vuotoanturi"), ("button", "kph_vuoto_silence", "Silence"), ("siren", "kph_vuoto", "Siren"),
                           ("switch", "kph_alarm_valve", "Alarm valve"), ("valve", "vesi", "Vesiventtiili")):
        r.async_get_or_create(dom, "testi", f"{dom}{oid}", device_id=d.id, config_entry=muu, suggested_object_id=oid, original_name=nimi)
    for e in (SAVU, SAVU2):
        hass.states.async_set(e, "off", {"device_class": "smoke"})
    hass.states.async_set(VUOTO, "off", {"device_class": "moisture"})
    hass.states.async_set("switch.kph_alarm_valve", "on", {"friendly_name": "Alarm valve"})
    hass.states.async_set("valve.vesi", "open", {"device_class": "water"})
    kutsut = {f"{a}.{b}": async_mock_service(hass, a, b) for a, b in
              (("button", "press"), ("siren", "turn_off"), ("switch", "turn_off"), ("switch", "turn_on"), ("valve", "open_valve"))}

    async def sulje(_k):
        hass.states.async_set("valve.vesi", "closed", {"device_class": "water"})
    hass.services.async_register("valve", "close_valve", sulje)
    e = MockConfigEntry(domain="klevra", title="Klevra Home", unique_id=UUSI[:16], data={"tunnus": UUSI, "palvelin": "https://x.invalid"})
    e.add_to_hass(hass)
    await hass.config_entries.async_setup(e.entry_id)
    await hass.async_block_till_done()
    assert e.state is ConfigEntryState.LOADED
    p.pt, p.toimet = hass.data["klevra_paloturva"], kutsut
    yield p
    p.herata.set()


async def kulje(hass, n=30):
    for _ in range(n):
        await asyncio.sleep(0)
        await hass.async_block_till_done()


async def tulos(hass, p, tid):
    for _ in range(60):
        await kulje(hass, 3)
        t = [x for x in p.tulokset if x["id"] == tid]
        if t:
            return t[-1]
    raise AssertionError(f"tehtävän {tid} tulos ei tullut")


def teht(tid, toiminto="palo_kuittaa", **tiedot):
    return {"id": tid, "toiminto": toiminto, "tiedot": tiedot}


async def test_kuittaus_kulkee_ja_vanha_ei_osu_uuteen(hass, talo, freezer):
    p = talo
    hass.states.async_set(SAVU, "on", {"device_class": "smoke"})
    await kulje(hass)
    eka = p.pt.p.alkoi
    assert [i["alkoi"] for i in p.ilmoitukset if i["aihe"] == "palo"] == [eka]
    p.anna(teht(1, kuka="Niko", halytys=eka))
    t = await tulos(hass, p, 1)
    assert t["ok"] and t["tulos"]["kuitattu"] is True and t["tulos"]["palo"]["aktiivinen"] is False
    hass.states.async_set(SAVU, "off", {"device_class": "smoke"})
    await kulje(hass)
    freezer.tick(90)
    hass.states.async_set(SAVU2, "on", {"device_class": "smoke"})
    await kulje(hass)
    # 🔴 Uusi hälytys: vanhan tunniste ei kuittaa sitä.
    p.anna(teht(2, kuka="Niko", halytys=eka))
    t = await tulos(hass, p, 2)
    assert t["tulos"]["kuitattu"] is False and t["tulos"]["syy"] == "eri_halytys" and t["tulos"]["palo"]["aktiivinen"] is True


async def test_sama_tehtava_ajetaan_kerran_ja_tulos_annetaan_uudelleen(hass, talo):
    p = talo
    hass.states.async_set(SAVU, "on", {"device_class": "smoke"})
    await kulje(hass)
    ajot, alkup = [], p.pt.kuittaa

    async def laske(**k):
        ajot.append(k)
        return await alkup(**k)
    p.pt.kuittaa = laske
    p.anna(teht(7, halytys=p.pt.p.alkoi))
    eka = await tulos(hass, p, 7)
    p.tulokset.clear()
    p.anna(teht(7, halytys=p.pt.p.alkoi))
    toka = await tulos(hass, p, 7)
    assert len(ajot) == 1 and toka["toisto"] is True and toka["tulos"]["kuitattu"] is True and eka["tulos"]["kuitattu"] is True
    assert [i["aihe"] for i in p.ilmoitukset].count("palo_kuitattu") == 1


async def test_ilmoituksen_vastauksessa_tullut_kuittaus_ei_katoa(hass, talo):
    """🔴 Palvelin antaa jonon tehtävät myös heti lähetetyn hälytysilmoituksen vastauksessa. Lisäosa ei lukenut sitä: kuittaus katosi."""
    p = talo
    hass.states.async_set(SAVU, "on", {"device_class": "smoke"})
    await kulje(hass)
    p.jono.append(teht(9, halytys=p.pt.p.alkoi))          # ei herätetä pitkää kyselyä: ensimmäinen kutsu on seuraava ilmoitus
    hass.states.async_set(SAVU2, "on", {"device_class": "smoke"})
    t = await tulos(hass, p, 9)
    assert t["tulos"]["kuitattu"] is True and p.pt.p.aktiivinen is False


async def test_vuodon_kuittaus_oikealla_laiterekisterilla(hass, talo):
    p = talo
    hass.states.async_set(VUOTO, "on", {"device_class": "moisture"})
    await kulje(hass)
    assert hass.states.get("valve.vesi").state == "closed"
    p.ilmoitukset.clear()
    p.anna(teht(5, "vuoto_kuittaa", anturit=[VUOTO], kuka="Niko", aika=p.pt.p.vuodot[VUOTO]["aika"] - 60))
    assert (await tulos(hass, p, 5))["tulos"]["syy"] == "eri_halytys" and p.pt.p.vuodot
    p.anna(teht(3, "vuoto_kuittaa", anturit=[VUOTO], kuka="Niko", aika=p.pt.p.vuodot[VUOTO]["aika"]))
    t = (await tulos(hass, p, 3))["tulos"]
    a = next(x for x in t["palo"]["vuotoanturit"] if x["entity"] == VUOTO)
    assert t["kuitattu"] is True and a["tila"] == "marka" and a["kuitattu"] is True and t["palo"]["venttiili"]["tila"] == "kiinni"
    # 🔴 Ääni pois napilla ja sireenillä. Saman laitteen «Alarm valve» -kytkimeen ja venttiiliin ei kosketa.
    assert {k: len(v) for k, v in p.toimet.items()} == {"button.press": 1, "siren.turn_off": 1, "switch.turn_off": 0, "switch.turn_on": 0, "valve.open_valve": 0}
    p.anna(teht(4, "vesi_avaa"))
    t = await tulos(hass, p, 4)
    assert t["ok"] is False and t["tulos"]["syy"] == "vuoto_aktiivinen"            # vuotolukko pysyy
    hass.states.async_set(VUOTO, "off", {"device_class": "moisture"})
    hass.states.async_set(VUOTO, "on", {"device_class": "moisture"})
    await kulje(hass)
    assert "vuoto" in [i["aihe"] for i in p.ilmoitukset]                            # uusi vuoto ilmoittaa taas


async def test_pois_kaytosta_otettu_varoitin_oikealla_rekisterilla(hass, talo):
    """Käytöstä otetun entiteetin tila poistuu, mutta rivi jää rekisteriin. Ilmanvaihto ei jää odottamaan sitä."""
    pt, r = talo.pt, er.async_get(hass)
    rivi = r.async_get_or_create("binary_sensor", "testi", "savu3", suggested_object_id="olohuone_savu")
    e = rivi.entity_id
    hass.states.async_set(e, "on", {"device_class": "smoke"})
    await kulje(hass)
    await pt.kuittaa(kuka="Niko")
    assert pt.p.kuitatut == {e} and pt.p.toimet_paalla
    hass.states.async_remove(e)
    assert pt._poistettu(e) is False                    # rivi on yhä käytössä: integraatio latautuu
    r.async_update_entity(e, disabled_by=er.RegistryEntryDisabler.USER)
    assert pt._poistettu(e) is True
    pt._siivottu = 0
    pt._sekunti(None)
    await kulje(hass)
    assert not pt.p.kuitatut and not pt.p.toimet_paalla


async def test_kotiverkon_kuittaus_tunnisteella(hass, hass_client_no_auth):
    from custom_components.klevra.paloturva import PALOTURVA_AVAIN, PaloturvaHallinta

    assert await async_setup_component(hass, "http", {})
    avain = lahi.LahiAvain(hass)
    await avain.lataa()
    lahi.rekisteroi(hass, avain)
    pt = PaloturvaHallinta(hass)
    await pt.lataa()
    hass.data[PALOTURVA_AVAIN] = pt
    pt.aloita()
    for e, c in ((SAVU, "smoke"), (VUOTO, "moisture")):
        hass.states.async_set(e, "off", {"device_class": c})
        hass.states.async_set(e, "on", {"device_class": c})
    await hass.async_block_till_done()
    c = await hass_client_no_auth()

    async def post(otsake=None, **runko):
        r = await c.post(lahi.POLKU, json=runko, headers={lahi.OTSAKE: otsake or avain.avain})
        return r.status, await r.json()
    assert (await post("vaara", kyky="palo_kuittaa"))[0] == 401
    st, j = await post(kyky="palo_kuittaa", halytys=pt.p.alkoi - 100)
    assert st == 200 and j["kuitattu"] is False and j["syy"] == "eri_halytys" and pt.p.aktiivinen
    aika = next(x["aika"] for x in pt.kuvaus()["vuotoanturit"] if x["entity"] == VUOTO)
    st, j = await post(kyky="vuoto_kuittaa", anturit=[VUOTO], aika=aika - 100)
    assert st == 200 and j["kuitattu"] is False and j["syy"] == "eri_halytys" and pt.p.vuodot and j["ajat"] == {VUOTO: aika}
    st, j = await post(kyky="vuoto_kuittaa", anturit=[VUOTO], aika=aika)
    assert st == 200 and j["kuitattu"] is True and pt.p.aktiivinen               # 🔴 vuodon kuittaus ei kuittaa paloa
    st, j = await post(kyky="palo_kuittaa", halytys=pt.p.alkoi)
    assert st == 200 and j["kuitattu"] is True and not pt.p.aktiivinen
    pt.lopeta()
