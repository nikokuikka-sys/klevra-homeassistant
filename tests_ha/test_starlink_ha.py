"""🛰 Starlink aidoilla HA-rekistereillä: sijainti ei lähde kodista, antennin ohjaukset eivät kulje Klevran kautta. Tunnisteet ovat keksittyjä."""
import json

import pytest
from homeassistant.helpers import device_registry as dr, entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.klevra import Klevrasilta, starlink, suojatut, vainha
from custom_components.klevra.hallinta import Hallinta, Hylatty

TUNNISTE = "ut01000000-00000000-00aabbcc"
# Sama joukko kuin Home Assistantin integraatiossa 2026.12: avain → (laji, tila)
OSAT = {"ping": ("sensor", "38"), "ping_drop_rate": ("sensor", "0.5"), "downlink_throughput": ("sensor", "12000000"), "uplink_throughput": ("sensor", "900000"),
        "last_boot_time": ("sensor", "2027-01-01T05:00:00+00:00"), "currently_obstructed": ("binary_sensor", "off"), "connection": ("binary_sensor", "on"),
        "stowed": ("switch", "off"), "sleep_schedule": ("switch", "off"), "reboot": ("button", "unknown"), "sleep_start": ("time", "01:00:00"),
        "device_location": ("device_tracker", "home")}


@pytest.fixture
def antenni(hass):
    d, r, idt = dr.async_get(hass), er.async_get(hass), {}
    e = MockConfigEntry(domain="starlink", title="Starlink", unique_id=TUNNISTE, data={"ip_address": "192.168.100.1:9200"})
    e.add_to_hass(hass)
    laite = d.async_get_or_create(config_entry_id=e.entry_id, identifiers={("starlink", TUNNISTE)}, name="Starlink", manufacturer="SpaceX", model="Starlink")
    for avain, (dom, tila) in OSAT.items():
        x = r.async_get_or_create(dom, "starlink", f"{TUNNISTE}_{avain}", config_entry=e, device_id=laite.id, suggested_object_id=f"starlink {avain}", original_name=avain)
        hass.states.async_set(x.entity_id, tila, {"friendly_name": f"Starlink {avain}", **({"latitude": 61.1234, "longitude": 25.5678, "altitude": 120, "source_type": "gps"} if dom == "device_tracker" else {})})
        idt[avain] = x.entity_id
    m = MockConfigEntry(domain="shelly", title="Shelly")
    m.add_to_hass(hass)
    hass.states.async_set(r.async_get_or_create("switch", "shelly", "x1", config_entry=m, suggested_object_id="keittio").entity_id, "on", {})
    return idt


def _silta(hass):
    return Klevrasilta(hass, "a" * 64, "https://x.invalid", [])


async def test_sijainti_ei_lahde_ja_muut_lahtevat(hass, antenni):
    rivit = [r for r in _silta(hass)._kerää() if r["integraatio"] == "starlink"]
    lahteneet = {r["entiteetti"] for r in rivit}
    assert antenni["device_location"] not in lahteneet and vainha.vain_ha(hass, antenni["device_location"])
    assert lahteneet == {v for k, v in antenni.items() if k not in ("device_location", "sleep_start")}      # aika-asetus ei ole Klevran laji
    teksti = json.dumps(rivit, default=str)
    assert "61.1234" not in teksti and "25.5678" not in teksti and "latitude" not in teksti
    assert next(r for r in rivit if r["entiteetti"] == antenni["ping"])["tila"] == "38"


async def test_komento_antennille_ei_mene(hass, antenni, caplog):
    kutsut = []

    async def ota(k):
        kutsut.append((k.domain, k.service, k.data.get("entity_id")))
    for dom, pal in (("switch", "turn_on"), ("switch", "turn_off"), ("switch", "toggle"), ("button", "press")):
        hass.services.async_register(dom, pal, ota)
    s, kytkin = _silta(hass), antenni["stowed"]
    for eid, pal in ((kytkin, "switch.turn_on"), (kytkin, "switch.turn_off"), (kytkin, "switch.toggle"), (kytkin.upper(), "switch.turn_on"), (f"switch.keittio,{kytkin}", "switch.turn_on"),
                     (er.async_get(hass).async_get(kytkin).id, "switch.turn_on"), (antenni["sleep_schedule"], "switch.turn_on"), (antenni["reboot"], "button.press")):
        await s._aja_komento({"id": 1, "entiteetti": eid, "palvelu": pal, "tiedot": {}})
    await hass.async_block_till_done()
    assert kutsut == [] and caplog.text.count("Starlink-antennia ei ohjata Klevrasta") == 5      # pysähtyy jo komennon portilla; kolme muuta kirjoitusasua hylkää tunnuksen tarkistus
    await s._aja_komento({"id": 2, "entiteetti": "switch.keittio", "palvelu": "switch.turn_off", "tiedot": {}})
    await hass.async_block_till_done()
    assert [k[:2] for k in kutsut] == [("switch", "turn_off")]


async def test_klevran_omat_kutsut_jattavat_antennin_pois(hass, antenni):
    kutsut = []

    async def ota(k):
        kutsut.append(k.data.get("entity_id"))
    for dom, pal in (("switch", "turn_off"), ("button", "press"), ("homeassistant", "turn_off")):
        hass.services.async_register(dom, pal, ota)
    with pytest.raises(suojatut.SuojattuVirhe):
        await suojatut.kutsu(hass, "switch", "turn_off", {"entity_id": antenni["stowed"]}, blocking=True)
    with pytest.raises(suojatut.SuojattuVirhe):
        await suojatut.kutsu(hass, "button", "press", {"entity_id": antenni["reboot"]}, blocking=True)
    with pytest.raises(suojatut.SuojattuVirhe):
        await suojatut.kutsu(hass, "switch", "turn_off", {"entity_id": "all"}, blocking=True)
    with pytest.raises(suojatut.SuojattuVirhe):
        await suojatut.kutsu(hass, "homeassistant", "turn_off", {"entity_id": "all"}, blocking=True)
    assert kutsut == []
    await suojatut.kutsu(hass, "switch", "turn_off", {"entity_id": ["switch.keittio", antenni["stowed"]]}, blocking=True)
    assert kutsut == [["switch.keittio"]]


async def test_koti_ilman_starlinkia_toimii_kuten_ennen(hass):
    kutsut = []

    async def ota(k):
        kutsut.append(k.data.get("entity_id"))
    hass.services.async_register("switch", "turn_off", ota)
    await suojatut.kutsu(hass, "switch", "turn_off", {"entity_id": "all"}, blocking=True)
    assert kutsut == ["all"] and not starlink.on_ohjaus(hass, "switch.starlink_stowed")


@pytest.fixture
def suoja(hass):
    """Suojattujen luettelo on tyhjä: palvelin ei ole lähettänyt mitään."""
    o = hass.data[suojatut.SUOJATUT_AVAIN] = suojatut.Suojatut(hass, varasto=False)
    assert o._palvelimen == {}
    return o


async def test_antenni_on_suojattu_vaikka_palvelimen_luettelo_on_tyhja(hass, antenni, suoja):
    kutsut = []

    async def ota(k):
        kutsut.append(k.data.get("entity_id"))
    for dom, pal in (("switch", "turn_off"), ("switch", "turn_on"), ("button", "press"), ("homeassistant", "turn_off")):
        hass.services.async_register(dom, pal, ota)
    kytkin, nappi = antenni["stowed"], antenni["reboot"]
    assert suoja.laitteet == {e: suojatut.MITTARI for e in (kytkin, antenni["sleep_schedule"], nappi, antenni["sleep_start"])} and suoja.tunniste() == suojatut.tunniste({})
    for pal in ("turn_on", "turn_off", "toggle"):
        assert suoja.estetty(kytkin, pal)
    assert suoja.estetty(nappi, "press") and suoja.estetty("switch.*", "turn_off") and suoja.estetty("homeassistant.*", "turn_off") and not suoja.estetty("switch.keittio", "turn_off")
    # Kytkinryhmä, jossa antenni on jäsenenä
    hass.states.async_set("switch.kaikki", "on", {"entity_id": ["switch.keittio", kytkin]})
    assert suoja.estetty("switch.kaikki", "turn_off")
    with pytest.raises(suojatut.SuojattuVirhe):
        await suojatut.kutsu(hass, "switch", "turn_off", {"entity_id": "switch.kaikki"}, blocking=True)
    assert kutsut == []
    # Automaatio: nappi, pysäköintikytkin, laitetunnus ja all
    h, laite = Hallinta(hass), er.async_get(hass).async_get(kytkin).device_id
    for askel in ({"action": "button.press", "target": {"entity_id": nappi}}, {"action": "switch.turn_on", "target": {"entity_id": kytkin}},
                  {"action": "switch.turn_off", "target": {"device_id": laite}}, {"action": "switch.turn_off", "target": {"entity_id": "all"}},
                  {"action": "homeassistant.turn_off", "data": {"entity_id": er.async_get(hass).async_get(kytkin).id}}):
        with pytest.raises(Hylatty, match=suojatut.SYY):
            h._tarkista_suojatut({"actions": [askel]})
    h._tarkista_suojatut({"actions": [{"action": "switch.turn_off", "target": {"entity_id": "switch.keittio"}}, {"action": "light.turn_off", "target": {"entity_id": "all"}}]})


async def test_koti_ilman_antennia_luettelo_on_palvelimen(hass, suoja):
    assert suoja.laitteet == {} and not suoja.estetty("switch.keittio", "turn_off")
    suoja.laitteet = {"switch.jk": suojatut.KODINKONE}
    assert suoja.laitteet == {"switch.jk": suojatut.KODINKONE} and suoja.tunniste() == suojatut.tunniste({"switch.jk": suojatut.KODINKONE})


async def test_hallinta_ei_lue_antennin_sijaintia(hass, antenni):
    h, sijainti = Hallinta(hass), antenni["device_location"]
    for toiminto, t in (("ha_historia", {"entiteetit": [antenni["ping"], sijainti]}), ("automaatio_kirjoita", {"malli": "{{ state_attr('%s', 'latitude') }}" % sijainti}),
                        ("ha_historia", {"entiteetit": [sijainti.upper()]}), ("ha_historia", {"entiteetit": [er.async_get(hass).async_get(sijainti).id]})):
        ok, v = await h.suorita(toiminto, t)
        assert not ok and v["syy"] == starlink.SIJAINTI_SYY, (toiminto, v)
    assert not starlink.koskee(hass, {"entiteetit": [antenni["ping"], antenni["stowed"]]})


async def test_antennin_suojaa_ei_voi_heikentaa_eika_kiertaa(hass, antenni, suoja):
    """Palvelimen väärä laji ei avaa antennia, releen katkaisu ei koske siihen, eikä juuri lisätyn antennin tyhjä luettelo jää muistiin."""
    from custom_components.klevra import starlink, suojatut as sj

    kytkin = next(e for e in antenni.values() if e.startswith("switch."))
    sj.olio(hass).laitteet = {kytkin: "kodinkone"}
    assert sj.olio(hass).laitteet[kytkin] == sj.MITTARI
    with pytest.raises(sj.SuojattuVirhe):
        await sj.katkaise(hass, "switch", "turn_off", {"entity_id": kytkin})
    hass.data.pop("klevra_starlink_ohjaukset", None)
    aito, starlink.OHJAUSLAJIT = starlink.OHJAUSLAJIT, ()
    try:
        assert starlink.ohjaukset(hass) == ()
    finally:
        starlink.OHJAUSLAJIT = aito
    assert kytkin in starlink.ohjaukset(hass)
