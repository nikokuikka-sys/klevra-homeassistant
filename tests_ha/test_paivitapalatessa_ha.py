"""🔁 «Päivitä, kun laite palaa» oikealla Home Assistantin ytimellä (Niko 29.12.2026 klo 9.58). Laitteet ovat keksittyjä; kello on testin oma."""
from types import SimpleNamespace as N

import pytest
from homeassistant.helpers import device_registry as dr, entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.klevra import paivitapalatessa as P, paivitysjono as J, paivitystulos as PT, suojatut
from custom_components.klevra.const import HALLINTA_TOIMINNOT
from custom_components.klevra.hallinta import KESKEN, Hallinta, Hylatty
from custom_components.klevra.kotipoissa import KotiPoissaHallinta

UP, KYTKIN = "update.lamppu_firmware", "switch.lamppu"
VANHA, UUSI = "1.5.99", "2.2.2"


class Varasto:
    def __init__(self, d=None):
        self.d, self.n = d, 0

    async def async_load(self):
        return self.d

    async def async_save(self, d):
        import json

        self.d, self.n = json.loads(json.dumps(d)), self.n + 1


@pytest.fixture
async def koti(hass, monkeypatch):
    k = N(hass=hass, kello=1_800_000_000.0, mono=1000.0, asennukset=[], uusi=UUSI, vie=True, rpc=[], vastaus={"stable": {"version": UUSI}})
    monkeypatch.setattr(P, "_nyt", lambda: k.kello)
    monkeypatch.setattr(P, "_mono", lambda: k.mono)
    monkeypatch.setattr(PT, "VARMISTUS_VALI_S", 0.001)
    monkeypatch.setattr(PT, "VARMISTUS_ODOTUS_S", 0.002)
    monkeypatch.setitem(KESKEN, "n", 0)
    s = suojatut.Suojatut(hass)
    await s.lataa()
    hass.data[suojatut.SUOJATUT_AVAIN] = s
    kp = KotiPoissaHallinta(hass)
    await kp.lataa()
    hass.data["klevra_kotipoissa"] = k.kp = kp

    async def call_rpc(m, runko=None):
        k.rpc.append(m)
        if isinstance(k.vastaus, Exception):
            raise k.vastaus
        return k.vastaus

    def laite(nimi="Lamppu", malli="Shelly 1PM Mini Gen4", tunnus="lamppu", osat=(("switch", None),), alilaite=None, **data):
        e = MockConfigEntry(domain="shelly", title=nimi, data={"gen": 4, "sleep_period": 0, **data}, unique_id=tunnus)
        e.add_to_hass(hass)
        e.runtime_data = N(rpc=N(device=N(initialized=True, call_rpc=call_rpc)))
        d, r = dr.async_get(hass), er.async_get(hass)
        dev = d.async_get_or_create(config_entry_id=e.entry_id, identifiers={("shelly", tunnus)}, name=nimi, model=malli, sw_version=VANHA)
        kohde = dev
        if alilaite:
            kohde = d.async_get_or_create(config_entry_id=e.entry_id, identifiers={("shelly", tunnus + "-0")}, name=alilaite, via_device=("shelly", tunnus))
        r.async_get_or_create("update", "shelly", f"{tunnus}-sys-fwupdate", suggested_object_id=f"{tunnus}_firmware", device_id=dev.id, config_entry=e)
        for i, (dom, luokka) in enumerate(osat):
            r.async_get_or_create(dom, "shelly", f"{tunnus}-{dom}:{i}", suggested_object_id=tunnus, device_id=kohde.id, config_entry=e, original_device_class=luokka)
        return e

    def tila(eid=UP, versio=VANHA, uusin=UUSI, poissa=False, kesken=False):
        hass.states.async_set(eid, "unavailable" if poissa else "on" if uusin != versio else "off",
                              {} if poissa else {"installed_version": versio, "latest_version": uusin, "in_progress": kesken, "supported_features": 1})

    async def asenna(c):
        eid = c.data["entity_id"]
        eid = eid[0] if isinstance(eid, list) else eid
        k.asennukset.append(eid)
        if isinstance(k.vie, Exception):
            raise k.vie
        if k.vie:
            tila(eid, k.uusi, k.uusi)
        else:
            tila(eid, poissa=True)

    async def kulu(s, askel=5):
        """Aika etenee ajastimen rytmissä; jokainen kierros loppuun."""
        for _ in range(int(s / askel)):
            k.kello += askel
            k.mono += askel
            await k.p.kierros()
            if k.p._ajossa is not None:
                await k.p._ajossa

    hass.services.async_register("update", "install", asenna)
    k.laite, k.tila, k.kulu = laite, tila, kulu
    k.varasto = Varasto()
    k.p = hass.data[P.AVAIN] = P.PaivitaPalatessa(hass, k.varasto)
    await k.p.lataa()
    k.h = Hallinta(hass)
    yield k
    kp.lopeta()
    k.p.lopeta()


async def tilaa(k, eid=UP):
    return await k.h._paivita_palatessa({"entiteetti": eid, "vahvistettu": True})


def rivi(k, eid=UP):
    return next(x for x in k.p.kuvaus() if x["entiteetti"] == eid)


async def test_asentaa_kun_laite_on_ollut_yhteydessa_puoli_minuuttia(koti):
    koti.laite()
    koti.tila(poissa=True)
    assert (await tilaa(koti))["tilaukset"][0]["tila"] == "odottaa" and rivi(koti)["ennen"] == VANHA
    await koti.kulu(120)
    assert koti.asennukset == []
    koti.tila()
    await koti.kulu(30)
    assert koti.asennukset == []                    # ensimmäinen havainto 5 s kohdalla: 25 s yhteyttä
    await koti.kulu(5)
    assert koti.asennukset == [UP]
    r = rivi(koti)
    assert (r["tila"], r["versio"], r["yrityksia"], r["syy"]) == ("valmis", UUSI, 1, None)
    i, = koti.p.ilmoitukset
    assert i["aihe"] == "paivitys_tehty" and "Lamppu" in i["otsikko"] and VANHA in i["teksti"] and UUSI in i["teksti"]
    await koti.kulu(600)
    assert koti.asennukset == [UP] and len(koti.p.ilmoitukset) == 1


async def test_lyhyt_katko_aloittaa_vakauden_alusta(koti):
    """Katko kahden tarkistuksen välissä: vain tapahtuma kertoo siitä."""
    koti.laite()
    koti.tila()
    await tilaa(koti)
    koti.p.kaynnista()
    await koti.kulu(25)
    koti.tila(poissa=True)
    koti.tila()
    await koti.hass.async_block_till_done()
    await koti.kulu(25)
    assert koti.asennukset == []
    await koti.kulu(10)
    assert koti.asennukset == [UP]


async def test_yritys_on_levylla_ennen_komentoa_ja_sailyy_kaynnistyksen_yli(koti):
    koti.laite()
    koti.tila()
    await tilaa(koti)
    levylla = []
    alkup = Hallinta._asenna

    async def asenna(h, eid, data, ennen=None):
        levylla.append(koti.varasto.d["tilaukset"][UP])
        koti.tila(poissa=True)
        h._paivitystulokset().loppu(eid, False, "laite_ei_vastaa", 1)

    Hallinta._asenna = asenna
    try:
        await koti.kulu(35)
    finally:
        Hallinta._asenna = alkup
    assert levylla[0]["tila"] == "asentaa" and levylla[0]["yrityksia"] == 1
    # Home Assistant käynnistyi kesken asennuksen.
    koti.varasto.d["tilaukset"][UP] = levylla[0]
    koti.p = koti.hass.data[P.AVAIN] = P.PaivitaPalatessa(koti.hass, koti.varasto)
    await koti.p.lataa()
    assert rivi(koti)["tila"] == "varmistaa" and rivi(koti)["yrityksia"] == 1
    koti.tila(versio=UUSI)
    await koti.kulu(5)
    assert rivi(koti)["tila"] == "valmis" and koti.asennukset == [] and koti.p.ilmoitukset[0]["aihe"] == "paivitys_tehty"


async def test_enintaan_kaksi_yritysta_ja_ilmoitus_epaonnistumisesta(koti):
    koti.laite()
    koti.tila()
    koti.vie = False                                # laite putoaa asennuksen alkuun
    await tilaa(koti)
    await koti.kulu(35)
    assert koti.asennukset == [UP] and rivi(koti)["tila"] == "varmistaa"
    koti.tila()
    await koti.kulu(290)                            # kaksivaiheinen asennus: vanha versio ei vielä ole epäonnistuminen
    assert rivi(koti)["tila"] == "varmistaa" and koti.p.ilmoitukset == [] and koti.asennukset == [UP]
    await koti.kulu(50)
    assert koti.asennukset == [UP, UP] and rivi(koti)["yrityksia"] == 2
    koti.tila()
    await koti.kulu(310)
    r = rivi(koti)
    assert r["tila"] == "epaonnistui" and r["syy"] == "versio_ei_vaihtunut"
    assert [i["aihe"] for i in koti.p.ilmoitukset] == ["paivitys_virhe"] and "2 kertaa" in koti.p.ilmoitukset[0]["teksti"]
    await koti.kulu(600)
    assert len(koti.asennukset) == 2


async def test_kesken_oleva_asennus_odottaa_varmistusta(koti):
    koti.laite()
    koti.tila()
    koti.vie = False
    await tilaa(koti)
    await koti.kulu(35)
    koti.tila(kesken=True)
    await koti.kulu(600)
    assert rivi(koti)["tila"] == "varmistaa" and koti.asennukset == [UP]


async def test_vanhenee_14_vuorokaudessa(koti):
    koti.laite()
    koti.tila(poissa=True)
    await tilaa(koti)
    koti.kello += 14 * 86400 - 10
    await koti.kulu(5)
    assert rivi(koti)["tila"] == "odottaa"
    await koti.kulu(10)
    assert rivi(koti)["tila"] == "vanhentunut" and koti.p.ilmoitukset[0]["aihe"] == "paivitys_virhe" and "14 päivän" in koti.p.ilmoitukset[0]["teksti"]
    koti.tila()
    await koti.kulu(60)
    assert koti.asennukset == []


async def test_peruttu_ei_asenna_eika_ilmoita(koti):
    koti.laite()
    koti.tila()
    await tilaa(koti)
    await koti.kulu(25)
    await koti.h._paivita_palatessa_peru({"entiteetti": UP})
    await koti.kulu(60)
    assert koti.asennukset == [] and rivi(koti)["tila"] == "peruttu" and koti.p.ilmoitukset == []
    with pytest.raises(Hylatty, match="tilausta_ei_loydy"):
        await koti.h._paivita_palatessa_peru({"entiteetti": UP})


async def test_peruutus_esteiden_tarkistuksen_aikana(koti, monkeypatch):
    koti.laite()
    koti.tila()
    await tilaa(koti)

    async def hidas(_s):
        await koti.p.peru({"entiteetti": UP})
        return []

    monkeypatch.setattr(P.PaivitaPalatessa, "_esteet", hidas)
    await koti.kulu(60)
    assert koti.asennukset == []


@pytest.mark.parametrize("este", ["halytin", "palo", "sauna", "vuoto", "asennus", "kopio", "virhe"])
async def test_esteet(koti, monkeypatch, este):
    hass = koti.hass
    koti.laite()
    koti.tila()
    await tilaa(koti)
    tee, pois = {
        "halytin": (lambda: hass.data.update(klevra_halytin=N(h=N(tila="poissa"))), lambda: hass.data.pop("klevra_halytin")),
        "palo": (lambda: hass.data.update(klevra_paloturva=N(p=N(aktiivinen=True))), lambda: hass.data.pop("klevra_paloturva")),
        "sauna": (lambda: hass.states.async_set("switch.kiuas", "on"), lambda: hass.states.async_set("switch.kiuas", "off")),
        "vuoto": (lambda: hass.states.async_set("binary_sensor.v", "on", {"device_class": "moisture"}), lambda: hass.states.async_set("binary_sensor.v", "off")),
        "asennus": (lambda: koti.h._paivitystulokset().alku("update.x", "1", "2", 1), lambda: koti.h._paivitystulokset().loppu("update.x", True, None, 2)),
        "kopio": (lambda: hass.states.async_set("sensor.backup_backup_manager_state", "create_backup"), lambda: hass.states.async_set("sensor.backup_backup_manager_state", "idle")),
        "virhe": (lambda: monkeypatch.setattr(J, "kesken", None), lambda: monkeypatch.undo()),
    }[este]
    tee()
    await koti.kulu(60)
    assert koti.asennukset == [] and rivi(koti)["esteet"] and rivi(koti)["yrityksia"] == 0
    if este == "virhe":
        assert rivi(koti)["esteet"] == ["ei_tiedossa"]
        return
    pois()
    await koti.kulu(10)
    assert koti.asennukset == [UP] and rivi(koti)["esteet"] == []


async def test_yksi_asennus_kerrallaan(koti):
    koti.laite()
    koti.laite("Toinen valo", tunnus="toinen")
    koti.tila()
    koti.tila("update.toinen_firmware")
    await tilaa(koti)
    await tilaa(koti, "update.toinen_firmware")
    yhta_aikaa, alkup = [], Hallinta._asenna

    async def asenna(h, eid, data, ennen=None):
        await koti.p.kierros()                      # ajastin kesken asennuksen
        yhta_aikaa.append([e for e, t in h._paivitystulokset().kaikki().items() if t["tila"] == "kaynnissa"])
        await alkup(h, eid, data, ennen)

    Hallinta._asenna = asenna
    try:
        await koti.kulu(45)
    finally:
        Hallinta._asenna = alkup
    assert koti.asennukset == [UP, "update.toinen_firmware"] and [len(x) for x in yhta_aikaa] == [1, 1]


KIELLETYT = [
    dict(nimi="Kiuas"), dict(nimi="Kiuas valot"), dict(nimi="Autolaturi"), dict(nimi="Jääkaappi"), dict(nimi="Pakastin"), dict(nimi="Ulko-oven lukko"),
    dict(nimi="Lattialämmitys"), dict(nimi="Vesiventtiili"), dict(nimi="Kylpyhuone", alilaite="Pakastin"), dict(nimi="Kiuas", alilaite="Kanava 1"),
    dict(osat=(("climate", None),)), dict(osat=(("valve", None),)), dict(osat=(("lock", None),)), dict(osat=(("cover", "garage"),)),
    dict(sleep_period=3600),
    # Käyttö ei näy nimestä vaan mallista tai tehdasnimestä. Valosana ei pelasta.
    dict(nimi="Autokatoksen valo", malli="Shelly Pro 3EM EV Charger"), dict(nimi="Valo", malli="Top EV Charger EVE01"), dict(nimi="shellyevse-1234 valo", malli=None),
    dict(nimi="Valo", malli="Shelly FRANKEVER Water Valve"), dict(nimi="Valo", malli="Shelly Thermostat"),
]


@pytest.mark.parametrize("a", KIELLETYT, ids=lambda a: str(a))
async def test_kielletty_laite(koti, a):
    koti.laite(**a)
    koti.tila()
    with pytest.raises(Hylatty, match="laite_ei_sallittu"):
        await tilaa(koti)
    assert koti.p.tilaukset == {}


@pytest.mark.parametrize("a", [dict(), dict(nimi="Olohuoneen kaihdin", osat=(("cover", "shutter"),)), dict(osat=()), dict(nimi="Keittiön valo", osat=(("light", None),))], ids=str)
async def test_sallittu_laite(koti, a):
    koti.laite(**a)
    koti.tila()
    assert (await tilaa(koti))["tilaukset"]


async def test_kaytosta_poistettu_rele_ja_klevran_ohjaama_rele(koti):
    koti.laite()
    koti.tila()
    r = er.async_get(koti.hass)
    r.async_update_entity(KYTKIN, name="Kiuas", disabled_by=er.RegistryEntryDisabler.USER)
    assert koti.p.kielto(UP) == "suojattu"
    r.async_update_entity(KYTKIN, name=None, disabled_by=None)
    assert koti.p.kielto(UP) is None
    koti.kp.laitteet._releet = lambda: {KYTKIN}     # kuormanhallinta tai lataus
    assert koti.p.kielto(UP) == "suojattu"


async def test_nimi_vaihtui_kielletyksi_tilauksen_jalkeen(koti):
    koti.laite()
    koti.tila()
    await tilaa(koti)
    d = dr.async_get(koti.hass)
    d.async_update_device(rivi(koti)["laite_id"], name_by_user="Kiuas")
    await koti.kulu(60)
    assert koti.asennukset == [] and (rivi(koti)["tila"], rivi(koti)["syy"]) == ("epaonnistui", "laite_ei_sallittu")


async def test_saantojen_puute_estaa_mutta_ei_hylkaa_tilausta(koti):
    koti.laite()
    koti.tila()
    await tilaa(koti)
    koti.hass.data.pop("klevra_kotipoissa")
    await koti.kulu(60)
    assert koti.asennukset == [] and rivi(koti)["tila"] == "odottaa"


@pytest.mark.parametrize("malli,versio,estetty", [("Shelly 1PM Mini Gen4", "2.2.0", True), ("Shelly 1PM Mini Gen3", "v2.2.0-abc", True), (None, "2.2.0", True),
                                                  ("Shelly 1PM Mini Gen4", "2.2.1", False), ("Shelly 1PM Mini Gen4", "2.2.2", False), ("Shelly Plus 2PM", "2.2.0", False)])
def test_estetty_versio(malli, versio, estetty):
    assert P.estetty_versio(malli, versio) is estetty


async def test_estettya_versiota_ei_asenneta(koti):
    koti.laite()
    koti.tila(uusin="2.2.0")
    with pytest.raises(Hylatty, match="versio_estetty"):
        await tilaa(koti)
    koti.tila(poissa=True)
    await tilaa(koti)
    koti.tila(uusin="2.2.0")
    await koti.kulu(60)
    assert koti.asennukset == [] and rivi(koti)["esteet"] == ["versio_estetty"]
    koti.tila(uusin="2.2.1")
    koti.uusi, koti.vastaus = "2.2.1", {"stable": {"version": "2.2.1"}}
    await koti.kulu(10)
    assert koti.asennukset == [UP] and rivi(koti)["versio"] == "2.2.1"


async def test_laite_ei_muista_uutta_versiota(koti):
    """Käynnistyksen jälkeen laite ei kerro uutta versiota: sitä pyydetään tarkistamaan, enintään kerran minuutissa."""
    koti.laite()
    koti.tila(uusin=VANHA)
    await tilaa(koti)
    await koti.kulu(80)
    assert koti.rpc == ["Shelly.CheckForUpdate"] and koti.asennukset == [] and rivi(koti)["tila"] == "odottaa"
    koti.tila()
    await koti.kulu(5)
    assert koti.asennukset == [UP]


async def test_laite_on_jo_ajan_tasalla(koti):
    koti.laite()
    koti.tila(uusin=VANHA)
    koti.vastaus = {}
    await tilaa(koti)
    await koti.kulu(40)
    assert (rivi(koti)["tila"], rivi(koti)["syy"]) == ("valmis", "jo_ajan_tasalla") and koti.asennukset == []
    i, = koti.p.ilmoitukset
    assert "→" not in i["teksti"] and "Päivitetty" not in i["otsikko"] and "jo uusin" in i["teksti"] and VANHA in i["teksti"]


async def test_kysely_epaonnistuu(koti):
    koti.laite()
    koti.tila(uusin=VANHA)
    koti.vastaus = TimeoutError()
    await tilaa(koti)
    await koti.kulu(40)
    assert rivi(koti)["tila"] == "odottaa"


async def test_tilauksen_ehdot(koti):
    koti.laite()
    koti.tila()
    with pytest.raises(Hylatty, match="vahvista"):
        await koti.h._paivita_palatessa({"entiteetti": UP})
    with pytest.raises(Hylatty, match="paivitysta_ei_loydy"):
        await tilaa(koti, "update.muu")
    await tilaa(koti)
    koti.p.tilaukset[UP]["yrityksia"] = 1
    await tilaa(koti)                               # sama tilaus toisen kerran ei anna lisää yrityksiä
    assert rivi(koti)["yrityksia"] == 1 and len(koti.p.tilaukset) == 1
    assert {"paivita_palatessa", "paivita_palatessa_peru", "paivita_palatessa_tila"} <= set(HALLINTA_TOIMINNOT)


def test_lue_hylkaa_rikkinaisen_ja_vanhan():
    hyva = {"tila": "odottaa", "tilattu": 1, "vanhenee": 2, "yrityksia": 0}
    d = {UP: hyva, "switch.x": hyva, "update.a": {"tila": "odottaa"}, "update.b": 5, "update.c": {**hyva, "tila": "valmis", "paattyi": 1}, "update.d": {**hyva, "tila": "asentaa"}}
    assert set(P.lue(d, 1e9)) == {UP} and P.lue([], 1) == {} and P.lue(None, 1) == {}


async def test_jakamaton_laite(koti):
    """«Jaettavat laitteet»: Klevralta piilotettua laitetta ei voi tilata eikä se näy."""
    koti.laite()
    koti.tila()
    await tilaa(koti)
    from custom_components.klevra import _lisaosa_tiedot
    assert [x["tila"] for x in _lisaosa_tiedot(koti.hass, koti.h)["paivita_palatessa"]] == ["odottaa"]
    koti.h.jaettu = lambda e: e != UP
    assert _lisaosa_tiedot(koti.hass, koti.h)["paivita_palatessa"] == []
    assert (await koti.h._paivita_palatessa_tila({}))["tilaukset"] == []
    for f in (koti.h._paivita_palatessa, koti.h._paivita_palatessa_peru):
        with pytest.raises(Hylatty, match="laite_ei_jaettu"):
            await f({"entiteetti": UP, "vahvistettu": True})


@pytest.mark.parametrize("nimi", ["Rele 0", "Autokatos", "shelly1pmminig4-1234", "Olohuone", "Pistorasia"])
async def test_epaselva_rele_on_kielletty_ja_syy_neuvoo(koti, nimi):
    koti.laite(nimi)
    koti.tila()
    with pytest.raises(Hylatty, match="kaytto_epaselva"):
        await tilaa(koti)
    d = dr.async_get(koti.hass)
    laite = d.async_get_device(identifiers={("shelly", "lamppu")})
    d.async_update_device(laite.id, name_by_user="Eteisen valo")          # «Nimeä laitteet»
    assert koti.p.kielto(UP) is None


async def test_kayttajan_merkinta_valoksi_riittaa(koti):
    koti.laite("Rele 0", tunnus="rele")
    assert koti.p.kielto("update.rele_firmware") == "kaytto_epaselva"
    koti.kp.laitteet._k().asetukset["valoksi"] = ["switch.rele"]
    assert koti.p.kielto("update.rele_firmware") is None


async def test_huone_kieltaa(koti):
    from homeassistant.helpers import area_registry as ar

    koti.laite("Valo", tunnus="valo")
    d = dr.async_get(koti.hass)
    laite = d.async_get_device(identifiers={("shelly", "valo")})
    assert koti.p.kielto("update.valo_firmware") is None
    d.async_update_device(laite.id, area_id=ar.async_get(koti.hass).async_create("Sauna").id)
    assert koti.p.kielto("update.valo_firmware") == "suojattu"


@pytest.mark.parametrize("tapa", ["asetus", "yaml", "ryhma"])
async def test_termostaatin_kohde_on_kielletty(koti, tapa):
    koti.laite()
    assert koti.p.kielto(UP) is None
    if tapa == "yaml":
        koti.hass.data.setdefault("entity_components", {})["climate"] = N(entities=[N(heater_entity_id=KYTKIN)])
    else:
        kohde = KYTKIN if tapa == "asetus" else "switch.ryhma"
        koti.hass.states.async_set("switch.ryhma", "on", {"entity_id": [KYTKIN]})
        MockConfigEntry(domain="generic_thermostat", options={"heater": kohde, "target_sensor": "sensor.x"}).add_to_hass(koti.hass)
    assert koti.p.kielto(UP) == "suojattu"
    koti.hass.data.get("entity_components", {}).pop("climate", None)


async def test_peruminen_versiokyselyn_aikana_jaa_voimaan(koti):
    koti.laite()
    koti.tila(uusin=VANHA)
    await tilaa(koti)

    alkup = koti.p._kysy_versio

    async def kysy(eid):
        await alkup(eid)
        await koti.p.peru({"entiteetti": UP})
        return ""

    koti.p._kysy_versio = kysy
    await koti.kulu(60)
    assert rivi(koti)["tila"] == "peruttu" and koti.p.ilmoitukset == [] and koti.asennukset == []


@pytest.mark.parametrize("muutos", ["nimi", "palo", "poissa", "versio"])
async def test_viimeinen_tarkistus_vuoron_odotuksen_jalkeen(koti, monkeypatch, muutos):
    """Tilanne muuttuu, kun asennus odottaa vuoroaan: komento ei lähde eikä yritystä kulu."""
    koti.laite()
    koti.tila()
    await tilaa(koti)
    laite_id = rivi(koti)["laite_id"]

    async def vuoro(*_a):
        if muutos == "nimi":
            dr.async_get(koti.hass).async_update_device(laite_id, name_by_user="Kiuas")
        elif muutos == "palo":
            koti.hass.data["klevra_paloturva"] = N(p=N(aktiivinen=True))
        elif muutos == "versio":
            koti.tila(uusin="2.2.0")
        else:
            koti.tila(poissa=True)
        return True

    monkeypatch.setattr(J, "odota_vuoroa", vuoro)
    await koti.kulu(35)
    koti.hass.data.pop("klevra_paloturva", None)
    assert koti.asennukset == [] and rivi(koti)["tila"] == "odottaa" and rivi(koti)["yrityksia"] == 0
    assert koti.varasto.d["tilaukset"][UP]["tila"] == "odottaa"


async def test_laitteelta_varmistettu_versio_ratkaisee(koti):
    """Home Assistant näyttää 2.2.2:n, mutta laite hakisi 2.2.0:n."""
    koti.laite()
    koti.tila()
    koti.vastaus = {"stable": {"version": "2.2.0"}}
    await tilaa(koti)
    await koti.kulu(60)
    assert koti.asennukset == [] and rivi(koti)["esteet"] == ["versio_estetty"]
    koti.vastaus = TimeoutError()
    await koti.kulu(120)
    assert koti.asennukset == []


async def test_versio_220_estetaan_joka_tiella(koti):
    """Päivitykset-sivun nappi, luettelo (yöpäivitys, ilmoitus ja «Päivitä kaikki» lukevat sen) ja asennus itse."""
    from custom_components.klevra import paivitysvahti as V

    koti.laite("Kiuas")                                         # nimi ei vaikuta: esto koskee versiota
    koti.tila(uusin="2.2.0")
    with pytest.raises(Hylatty, match="versio_estetty"):
        await koti.h._paivita({"entiteetti": UP})
    r = next(x for x in V.lue_rivit(koti.hass) if x["entiteetti"] == UP)
    assert (r["saatavilla"], r["estetty"], V.uudet({}, [r])) == (False, "versio_estetty", [])
    koti.h._paivitystulokset().alku(UP, VANHA, "2.2.0", 1)
    await koti.h._asenna(UP, {"entity_id": UP})
    assert koti.asennukset == [] and koti.h._paivitystulokset().hae(UP)["syy"] == "versio_estetty"
    koti.tila(uusin="2.2.1")
    r = next(x for x in V.lue_rivit(koti.hass) if x["entiteetti"] == UP)
    assert r["saatavilla"] is True and "estetty" not in r


@pytest.mark.parametrize("vaihtuu", ["2.2.0", None])
async def test_yopaivitys_tarkistaa_version_viela_ennen_komentoa(koti, monkeypatch, vaihtuu):
    """Tarjottu versio vaihtuu 2.2.0:ksi, kun yöpäivitys tarkistaa esteitä."""
    from custom_components.klevra import autopaivitys as A

    koti.laite()
    koti.tila()
    koti.hass.states.async_set(KYTKIN, "off")                   # yöpäivitys lukee releen tilan: tilaton rele on «tila ei tiedossa» (paivitysvaraus)
    a = A.AutoPaivitys(koti.hass)
    a._varasto = Varasto()
    a.tila["nahty"] = {UP: {"versio": UUSI, "aika": 0}}

    async def ei_esteita(*_a):
        if vaihtuu:
            koti.tila(uusin=vaihtuu)
        return []

    monkeypatch.setattr(A, "ikkunassa", lambda *_a: True)
    monkeypatch.setattr(A, "esteet", lambda _h: [])
    monkeypatch.setattr(A, "esteet_ja_asennukset", ei_esteita)
    await a.kierros()
    await koti.hass.async_block_till_done()
    assert koti.asennukset == ([] if vaihtuu else [UP])
    assert (a.tila["kesken"] is None) == bool(vaihtuu) and a.tila["epaonnistuneet"] == {}
