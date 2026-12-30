"""🔒 Laite, jota Klevra Home tai Varttivahti ohjaa, ei saa laiteohjelmistopäivitystä «Päivitä kaikki» -erässä eikä yöpäivityksessä (30.12.2026).

Oikea Home Assistantin ydin ja oikeat rekisterit. Monikanavaisen Shellyn kanava on kolmessa muodossa:
  · «alilaite»: HA 2026.9+:n ChildDeviceEntry (async_get_or_create_child). Vanhassa HA:ssa tämä muoto ohitetaan.
  · «via»: oma laite, jonka emo on päälaite (via_device). Vanha malli.
  · «sama»: kanavan kytkin on päälaitteessa itsessään.
Laitteet ovat keksittyjä; yhtään oikeaa kotia ei kosketa."""
import asyncio
import inspect
from types import SimpleNamespace as N

import pytest
from homeassistant.helpers import device_registry as dr, entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.klevra import autopaivitys as A, paivitapalatessa as P, paivitystulos as PT, suojatut
from custom_components.klevra.hallinta import KESKEN, Hallinta
from custom_components.klevra.kotipoissa import KotiPoissaHallinta

VANHA, UUSI = "1.5.99", "1.6.0"
ALILAITTEET = hasattr(dr.DeviceRegistry, "async_get_or_create_child")
TAVAT = [pytest.param("alilaite", marks=pytest.mark.skipif(not ALILAITTEET, reason="alilaitteet vain uudessa HA:ssa")), "via", "sama"]


def test_uusi_home_assistant_ajaa_alilaitetestit():
    """🔴 Alilaitetestit eivät saa ohittua hiljaa: HA 2026.9+:ssa rajapinnan on löydyttävä, muuten vian 1 vartija ei aja lainkaan."""
    from homeassistant.const import MAJOR_VERSION, MINOR_VERSION

    assert ALILAITTEET == ((MAJOR_VERSION, MINOR_VERSION) >= (2026, 9))
    assert not ALILAITTEET or hasattr(dr, "async_entries_for_parent_device")


class Varasto:
    def __init__(self, d=None):
        self.d = d

    async def async_load(self):
        return self.d

    async def async_save(self, d):
        import json

        self.d = json.loads(json.dumps(d))


@pytest.fixture
async def koti(hass, monkeypatch):
    k = N(hass=hass, asennukset=[], kello=1_800_000_000.0)
    monkeypatch.setattr(PT, "VARMISTUS_VALI_S", 0.001)
    monkeypatch.setattr(PT, "VARMISTUS_ODOTUS_S", 0.002)
    monkeypatch.setitem(KESKEN, "n", 0)
    s = suojatut.Suojatut(hass)
    await s.lataa()
    hass.data[suojatut.SUOJATUT_AVAIN] = s
    kp = KotiPoissaHallinta(hass)
    await kp.lataa()
    hass.data["klevra_kotipoissa"] = kp
    k.p = hass.data[P.AVAIN] = P.PaivitaPalatessa(hass, Varasto())
    await k.p.lataa()

    def laite(tunnus, tapa="sama", nimi="Olohuoneen valo", kanavat=("switch", "switch"), alusta="shelly", malli="Shelly 2PM Gen3", antureita=1):
        """→ (päivitysentiteetti, [kanavien entiteetit]). Päivitys ja anturit ovat päälaitteessa, kanavat `tapa`-muodossa."""
        e = MockConfigEntry(domain=alusta, title=nimi, data={"gen": 3, "sleep_period": 0}, unique_id=tunnus)
        e.add_to_hass(hass)
        d, r = dr.async_get(hass), er.async_get(hass)
        emo = d.async_get_or_create(config_entry_id=e.entry_id, identifiers={(alusta, tunnus)}, name=nimi, model=malli, sw_version=VANHA)
        up = r.async_get_or_create("update", alusta, f"{tunnus}-fw", suggested_object_id=f"{tunnus}_firmware", device_id=emo.id, config_entry=e).entity_id
        for i in range(antureita):
            a = r.async_get_or_create("sensor", alusta, f"{tunnus}-s{i}", suggested_object_id=f"{tunnus}_anturi_{i:02d}", device_id=emo.id, config_entry=e).entity_id
            hass.states.async_set(a, "-60", {"device_class": "signal_strength"})
        osat = []
        for i, dom in enumerate(kanavat):
            if tapa == "alilaite":
                kohde = d.async_get_or_create_child(config_entry_id=e.entry_id, parent_device_id=emo.id, identifiers={(alusta, f"{tunnus}-{i}")}, name=f"{nimi} {i + 1}")
                assert kohde.parent_device_id == emo.id and kohde not in dr.async_entries_for_config_entry(d, e.entry_id)
            elif tapa == "via":
                uusi = "via_device_id" in inspect.signature(d.async_get_or_create).parameters
                kohde = d.async_get_or_create(config_entry_id=e.entry_id, identifiers={(alusta, f"{tunnus}-{i}")}, name=f"{nimi} {i + 1}",
                                              **({"via_device_id": emo.id} if uusi else {"via_device": (alusta, tunnus)}))
                assert kohde.via_device_id == emo.id
            else:
                kohde = emo
            x = r.async_get_or_create(dom, alusta, f"{tunnus}-{dom}:{i}", suggested_object_id=f"{tunnus}_{i + 1}", device_id=kohde.id, config_entry=e).entity_id
            hass.states.async_set(x, "off", {})
            osat.append(x)
        tila(up)
        return up, osat

    def tila(eid, versio=VANHA, uusin=UUSI):
        hass.states.async_set(eid, "on" if uusin != versio else "off", {"installed_version": versio, "latest_version": uusin, "in_progress": False, "supported_features": 1})

    async def asenna(c):
        eid = c.data["entity_id"]
        eid = eid[0] if isinstance(eid, list) else eid
        k.asennukset.append(eid)
        tila(eid, UUSI, UUSI)

    hass.services.async_register("update", "install", asenna)
    k.laite, k.tila, k.h = laite, tila, Hallinta(hass)
    yield k
    kp.lopeta()
    k.p.lopeta()


async def kaikki(k, **tiedot):
    """«Päivitä kaikki» loppuun. → {entiteetti: syy} ohitetuista."""
    ok, t = await k.h.suorita("paivita_kaikki", tiedot)
    assert ok, t
    for _ in range(500):
        t = (await k.h.suorita("paivita_era_tila", {}))[1]
        if t["tila"] == "valmis":
            break
        await asyncio.sleep(0.005)            # erä on taustatehtävä: async_block_till_done ei odota sitä
    assert t["tila"] == "valmis"
    return {o["entiteetti"]: o["syy"] for o in t["ohitetut"]}


def yo(k, monkeypatch, varatut=None):
    """Yöpäivitys: ikkuna on auki, versio on odottanut tarpeeksi eikä muita esteitä ole."""
    a = A.AutoPaivitys(k.hass)
    a._varasto = Varasto()
    monkeypatch.setattr(A, "_nyt", lambda: k.kello)
    monkeypatch.setattr(A, "ikkunassa", lambda *_a: True)
    monkeypatch.setattr(A, "esteet", lambda _h: [])

    async def ei_esteita(*_a):
        return []

    monkeypatch.setattr(A, "esteet_ja_asennukset", ei_esteita)
    a.tila["nahty"] = {s.entity_id: {"versio": UUSI, "aika": 0} for s in k.hass.states.async_all("update")}
    return a


async def kierros(k, a, kertoja=1):
    """5 minuutin kierros. Edellinen asennus on valmis, kun laite kertoo uuden version (palvelu `asenna`). → kuvauksen `ohitetut` {entiteetti: syy}."""
    for _ in range(kertoja):
        k.kello += 300
        await a.kierros()
        await k.hass.async_block_till_done()
    return {x["entiteetti"]: x["syy"] for x in a.kuvaus()["ohitetut"]}


class Ohjaus:
    """Lisäosan oman ohjauksen asetukset sellaisina kuin ne ovat levyllä (talteen)."""

    def __init__(self, d):
        self.d = d

    def talteen(self):
        return self.d


# ── VIKA 1: kanavan varaus ei näkynyt, kun kanava on alilaite ────────────────

@pytest.mark.parametrize("tapa", TAVAT)
async def test_palvelimen_varaama_kanava_ohittaa_laitteen_erassa(koti, tapa):
    """Varttivahti ohjaa kanavaa 2. Kanava on pois päältä, joten vain palvelimen lista kertoo varauksen."""
    up, (_k1, k2) = koti.laite("lammitys", tapa)
    vapaa, _ = koti.laite("eteinen", tapa)
    assert await kaikki(koti, varatut={k2: "varttivahti"}) == {up: "varttivahti"}
    assert koti.asennukset == [vapaa]


@pytest.mark.parametrize("tapa", TAVAT)
async def test_paalla_oleva_kanava_ohittaa_laitteen_erassa(koti, tapa):
    up, (_k1, k2) = koti.laite("lammitys", tapa)
    vapaa, _ = koti.laite("eteinen", tapa)
    koti.hass.states.async_set(k2, "on", {})
    assert await kaikki(koti) == {up: "kaytossa"}
    assert koti.asennukset == [vapaa]


async def test_kytkin_nakyy_vaikka_laitteella_on_yli_20_entiteettia(koti):
    """Päivitysrivin lista katkeaa 20 entiteettiin aakkosjärjestyksessä: «switch» jäi «sensor»-rivien taakse."""
    up, (k1,) = koti.laite("pro4pm", "sama", kanavat=("switch",), antureita=25)
    koti.hass.states.async_set(k1, "on", {})
    assert await kaikki(koti) == {up: "kaytossa"}
    assert koti.asennukset == []


@pytest.mark.parametrize("tapa", TAVAT)
async def test_tilaus_nakee_kanavan_kayton(koti, tapa):
    """«Päivitä, kun laite palaa»: kanavan nimi kertoo kiukaan, vaikka laitteen nimi on valo."""
    up, (k1, _k2) = koti.laite("lamppu", tapa)
    assert koti.p.kielto(up) is None
    er.async_get(koti.hass).async_update_entity(k1, name="Kiuas")
    assert koti.p.kielto(up) == "suojattu"


# ── VIKA 2: yöpäivitys ei tarkistanut varauksia ──────────────────────────────

@pytest.mark.parametrize("tapa", TAVAT)
async def test_yopaivitys_ei_paivita_lampopiirin_relettä(koti, monkeypatch, tapa):
    """Lämpöpiiri ohjaa kanavaa 2 kodin omilla tiedoilla. Rele on juuri nyt pois päältä, ja nimi on valo."""
    up, (_k1, k2) = koti.laite("valo", tapa)
    koti.hass.data["klevra_lampopiiri"] = N(j=Ohjaus({"1": {"id": 1, "rele": k2, "anturi": "sensor.lattia", "kaytossa": True}}))
    a = yo(koti, monkeypatch)
    assert await kierros(koti, a) == {up: "lampopiiri"}
    assert koti.asennukset == [] and a.tila["kesken"] is None


# ── Laitteen osat rekisteristä ───────────────────────────────────────────────

@pytest.mark.parametrize("tapa", TAVAT[:2])
async def test_osalaitteet_loytaa_kanavat_mutta_ei_muiden_laitteita(koti, tapa):
    from custom_components.klevra import laiterekisteri as LR

    up, osat = koti.laite("a", tapa)
    muu, muun_osat = koti.laite("b", tapa)
    r, d = er.async_get(koti.hass), dr.async_get(koti.hass)
    emo, entry = r.async_get(up).device_id, r.async_get(up).config_entry_id
    kanavat = {r.async_get(x).device_id for x in osat}
    assert {x.id for x in LR.osalaitteet(koti.hass, d, emo)} == kanavat and len(kanavat) == 2
    assert {x.id for x in LR.osalaitteet(koti.hass, d, emo, entry)} == kanavat
    assert LR.osalaitteet(koti.hass, d, emo, r.async_get(muu).config_entry_id) == []          # toisen merkinnän laite ei ole tämän osa
    assert LR.osalaitteet(koti.hass, d, next(iter(kanavat))) == []                            # kanavalla ei ole omia osia
    # Toisen laitteen kanava ei varaa tätä laitetta.
    assert await kaikki(koti, varatut={muun_osat[0]: "varttivahti"}) == {muu: "varttivahti"}
    assert koti.asennukset == [up]


# ── «Päivitä kaikki»: kodin omat ohjaukset, tilat ja fail-closed ─────────────

OHJAUKSET = [("klevra_lampopiiri", "j", lambda e: {"1": {"id": 1, "rele": e, "anturi": "sensor.lattia", "kaytossa": True}}, "lampopiiri"),
             ("klevra_lammitys", "a", lambda e: {"aikataulut": {e: {"versio": 3, "jaksot": []}}}, "porssiohjaus"),
             ("klevra_lataus", "a", lambda e: {"hallinnat": {"number.laturi_virta": {"kytkin": e}}}, "alylataus"),
             ("klevra_kuorma", "k", lambda e: {"kuormat": [{"kytkin": e, "prioriteetti": 1}]}, "kuormanhallinta"),
             ("klevra_laturivahti", "v", lambda e: {"number.laturi_virta": {"kytkin": e, "min_a": 6}}, "alylataus")]


@pytest.mark.parametrize("avain,kentta,asetus,syy", OHJAUKSET, ids=[o[0] for o in OHJAUKSET])
@pytest.mark.parametrize("tapa", TAVAT)
async def test_kodin_oma_ohjaus_ohittaa_laitteen_erassa_ilman_palvelimen_listaa(koti, tapa, avain, kentta, asetus, syy):
    up, (_k1, k2) = koti.laite("ohjattu", tapa)
    vapaa, _ = koti.laite("vapaa", tapa)
    koti.hass.data[avain] = N(**{kentta: Ohjaus(asetus(k2))})
    assert await kaikki(koti) == {up: syy}
    assert koti.asennukset == [vapaa]


async def test_oppivan_puhaltimen_rele_ja_anturi_varaavat_laitteensa(koti):
    """Puhaltimen asetukset ovat tavallinen sanakirja (ei talteen-metodia). Myös ohjauksen anturi varaa laitteensa."""
    rele, (k1,) = koti.laite("puhallin", kanavat=("switch",))
    anturi, _ = koti.laite("kosteus", kanavat=(), alusta="zha")
    vapaa, _ = koti.laite("vapaa", kanavat=(), alusta="zha")
    koti.hass.data["klevra_puhaltimet"] = N(data={"kylpy": {"nimi": "Kylpy", "puhallin": k1, "kosteus": "sensor.kosteus_anturi_00", "asetukset": {"profiili": "kylpyhuone"}}})
    assert await kaikki(koti) == {rele: "puhallin", anturi: "puhallin"}
    assert koti.asennukset == [vapaa]


@pytest.mark.parametrize("tapa", TAVAT)
async def test_kaytosta_poistettu_kanava_palvelimen_listalla_varaa(koti, tapa):
    up, (_k1, k2) = koti.laite("lammitys", tapa)
    er.async_get(koti.hass).async_update_entity(k2, disabled_by=er.RegistryEntryDisabler.USER)
    koti.hass.states.async_remove(k2)
    assert await kaikki(koti, varatut={k2: "varttivahti"}) == {up: "varttivahti"}
    assert await kaikki(koti) == {} and koti.asennukset == [up]            # ilman varausta käytöstä poistettu kanava ei estä: sillä ei ole tilaa


@pytest.mark.parametrize("tapa", TAVAT)
@pytest.mark.parametrize("tila,syy", [(None, "tila_ei_tiedossa"), ("unknown", "tila_ei_tiedossa"), ("unavailable", "ei_tavoitettavissa"), ("on", "kaytossa"), ("off", None)])
async def test_kanavan_tila_ratkaisee(koti, tapa, tila, syy):
    """Käytössä oleva kanava, jolla ei ole tilaa lainkaan, ei ole «vapaa»."""
    up, (_k1, k2) = koti.laite("valo", tapa)
    if tila is None:
        koti.hass.states.async_remove(k2)
    else:
        koti.hass.states.async_set(k2, tila, {})
    assert await kaikki(koti) == ({up: syy} if syy else {})
    assert koti.asennukset == ([] if syy else [up])


@pytest.mark.parametrize("tapa", TAVAT)
async def test_kanavan_teho_kertoo_kuormasta(koti, tapa):
    up, (k1, _k2) = koti.laite("mittari", tapa)
    r = er.async_get(koti.hass)
    teho = r.async_get_or_create("sensor", "shelly", "mittari-teho", suggested_object_id="mittari_teho", device_id=r.async_get(k1).device_id, config_entry=None).entity_id
    koti.hass.states.async_set(teho, "1.2", {"device_class": "power", "unit_of_measurement": "kW"})
    assert await kaikki(koti) == {up: "kuormaa"}
    koti.hass.states.async_set(teho, "2", {"device_class": "power", "unit_of_measurement": "W"})
    assert await kaikki(koti) == {} and koti.asennukset == [up]


@pytest.mark.parametrize("ohjauksia", [True, False])
async def test_rekisterin_virhe_ei_ole_vapaa(koti, monkeypatch, ohjauksia):
    """Osia ei saada luettua: laite ohitetaan, eikä sitä päätellä vapaaksi päälaitteen entiteeteistä."""
    from custom_components.klevra import laiterekisteri as LR

    up, _ = koti.laite("valo", "sama")
    if ohjauksia:
        koti.hass.data["klevra_kuorma"] = N(k=Ohjaus({"kuormat": [{"kytkin": "switch.muu"}]}))

    def rikki(*_a, **_k):
        raise RuntimeError("rekisteri")

    monkeypatch.setattr(LR, "osalaitteet", rikki)
    assert await kaikki(koti) == {up: "varaus_ei_tiedossa" if ohjauksia else "tila_ei_tiedossa"}
    assert koti.asennukset == []


async def test_ohjauksen_asetusten_virhe_ei_ole_vapaa(koti):
    up, _ = koti.laite("valo", "sama")

    class Rikki:
        def talteen(self):
            raise RuntimeError("asetukset")

    koti.hass.data["klevra_lampopiiri"] = N(j=Rikki())
    assert await kaikki(koti) == {up: "varaus_ei_tiedossa"} and koti.asennukset == []


async def test_era_tarkistaa_kanavan_uudelleen_juuri_ennen_asennusta(koti):
    """Toisen laitteen kanava menee päälle, kun ensimmäistä asennetaan."""
    eka, _ = koti.laite("a", "sama")
    toka, (k1, _k2) = koti.laite("b", "alilaite" if ALILAITTEET else "via")
    oikea = koti.tila

    def tila(eid, *a):
        oikea(eid, *a)
        if eid == eka and a:
            koti.hass.states.async_set(k1, "on", {})
    koti.tila = tila
    koti.hass.services.async_remove("update", "install")

    async def asenna(c):
        koti.asennukset.append(c.data["entity_id"])
        tila(c.data["entity_id"], UUSI, UUSI)
    koti.hass.services.async_register("update", "install", asenna)
    assert await kaikki(koti) == {toka: "kaytossa"}
    assert koti.asennukset == [eka]


async def test_era_paivittaa_epaselvan_releen_koska_omistaja_painoi_nappia(koti):
    """Yön käyttösääntö («epäselvä rele jää väliin») ei koske erää: omistaja on paikalla ja päätti itse. Vapaa, sammutettu rele päivittyy."""
    up, _ = koti.laite("rele", "alilaite" if ALILAITTEET else "via", nimi="Rele 0")
    assert await kaikki(koti) == {} and koti.asennukset == [up]


# ── Yöpäivitys ───────────────────────────────────────────────────────────────

async def test_yo_paivittaa_tavalliset_laitteet_yksi_kerrallaan(koti, monkeypatch):
    """Anturi, sammutettu valo (Zigbee), valoa ohjaava Shellyn rele ja kaihdin päivittyvät. Mitään ei ohiteta."""
    anturi, _ = koti.laite("a_anturi", kanavat=(), alusta="zha", nimi="Kiukaan lämpötila", malli="TS0201")
    lamppu, _ = koti.laite("b_lamppu", kanavat=("light",), alusta="zha", nimi="Hue white lamp", malli="LWB010")
    rele, _ = koti.laite("c_rele", "alilaite" if ALILAITTEET else "via", nimi="Eteisen valo")
    verho, _ = koti.laite("d_verho", kanavat=("cover",), nimi="Olohuoneen kaihdin", malli="Shelly 2PM Gen3")
    a = yo(koti, monkeypatch)
    assert await kierros(koti, a) == {} and koti.asennukset == [anturi]
    assert await kierros(koti, a, 3) == {} and koti.asennukset == [anturi, lamppu, rele, verho]
    assert [x["tulos"] for x in a.tila["loki"]] == ["ok", "ok", "ok"] and a.tila["epaonnistuneet"] == {}


async def test_yo_asetuskytkin_ei_tee_anturista_reletta(koti, monkeypatch):
    """Anturin lapsilukko tai merkkivalo on asetus (entity_category), ei rele: nimisääntöä ei sovelleta. Päällä oleva asetuskytkin lykkää silti
    päivitystä kuten erässä («käytössä»-sääntö ei tunne asetuksia): varovainen suunta."""
    up, _ = koti.laite("anturi", kanavat=(), alusta="zha", nimi="Kiukaan lämpötila", malli="TS0201")
    r = er.async_get(koti.hass)
    lukko = r.async_get_or_create("switch", "zha", "anturi-lukko", suggested_object_id="anturi_child_lock", device_id=r.async_get(up).device_id,
                                  entity_category=er.EntityCategory.CONFIG).entity_id
    koti.hass.states.async_set(lukko, "on", {})
    y = yo(koti, monkeypatch)
    assert await kierros(koti, y) == {up: "kaytossa"} and koti.asennukset == []
    koti.hass.states.async_set(lukko, "off", {})
    assert await kierros(koti, y) == {} and koti.asennukset == [up]


YOLLA_OHI = [
    (dict(nimi="Rele 0"), None, "kaytto_epaselva"),                                              # Shellyn rele, jonka käyttöä ei tiedetä
    (dict(nimi="Pistorasia", alusta="zha", malli="TS011F", kanavat=("switch",)), None, "kaytto_epaselva"),   # sama sääntö muillekin kuin Shellylle
    (dict(nimi="Kiuas"), None, "suojattu"),
    (dict(nimi="Olohuone", alusta="zha", malli="TRVZB", kanavat=("climate",)), None, "suojattu"),
    (dict(nimi="Autotalli", alusta="zha", malli="EV Charger EVE01", kanavat=()), None, "suojattu"),         # ei relettä, mutta malli kertoo laturin
    (dict(nimi="Eteisen valo"), "on", "kaytossa"),
    (dict(nimi="Keittiön valo", alusta="zha", malli="LWB010", kanavat=("light",)), "on", "kaytossa"),
    (dict(nimi="Eteisen valo"), "unavailable", "ei_tavoitettavissa"),
    (dict(nimi="Eteisen valo"), None, "tila_ei_tiedossa"),
]


@pytest.mark.parametrize("a,tila,syy", YOLLA_OHI, ids=lambda x: str(x))
async def test_yo_ohittaa_ja_kertoo_syyn(koti, monkeypatch, caplog, a, tila, syy):
    """Ohitettu laite ei estä seuraavaa: aakkosissa myöhempi anturi päivittyy samalla kierroksella."""
    up, osat = koti.laite("a_ohitettava", **{"tapa": "alilaite" if ALILAITTEET and a.get("kanavat", 1) else "sama", **a})
    anturi, _ = koti.laite("b_anturi", kanavat=(), alusta="zha", nimi="Makuuhuoneen lämpötila")
    if osat and tila is None and syy == "tila_ei_tiedossa":
        koti.hass.states.async_remove(osat[-1])
    elif osat and tila:
        koti.hass.states.async_set(osat[-1], tila, {})
    y = yo(koti, monkeypatch)
    with caplog.at_level("INFO", logger="custom_components.klevra.autopaivitys"):
        assert await kierros(koti, y) == {up: syy}
        assert koti.asennukset == [anturi]
        assert await kierros(koti, y, 2) == {up: syy} and koti.asennukset == [anturi]
    rivit = [r.getMessage() for r in caplog.records if "yöpäivitys ohitti" in r.getMessage()]
    assert len(rivit) == 1 and up in rivit[0] and rivit[0].endswith(syy)                        # syy lokissa, kerran
    assert y.kuvaus()["ohitetut"][0] | {"aika": 0} == {"entiteetti": up, "nimi": a["nimi"], "versio": UUSI, "syy": syy, "aika": 0}
    assert y.tila["kesken"] is None and y.tila["epaonnistuneet"] == {}                          # ohitus ei ole epäonnistunut päivitys


@pytest.mark.parametrize("avain,kentta,asetus,syy", OHJAUKSET, ids=[o[0] for o in OHJAUKSET])
async def test_yo_ei_paivita_kodin_ohjaamaa_laitetta_ilman_nettia(koti, monkeypatch, avain, kentta, asetus, syy):
    """Palvelimelta ei ole saatu mitään. Kodin omat asetukset riittävät, vaikka rele on pois päältä ja nimeltään valo."""
    up, (_k1, k2) = koti.laite("valo", "alilaite" if ALILAITTEET else "via")
    koti.hass.data[avain] = N(**{kentta: Ohjaus(asetus(k2))})
    y = yo(koti, monkeypatch)
    assert y.tila["varatut"] is None
    assert await kierros(koti, y, 2) == {up: syy} and koti.asennukset == []


@pytest.mark.parametrize("tapa", TAVAT)
async def test_yo_kayttaa_palvelimelta_viimeksi_saatua_listaa(koti, monkeypatch, tapa):
    """«Päivitä kaikki» toi palvelimen listan. Yö muistaa sen myös Home Assistantin käynnistyksen yli ja ilman nettiä."""
    up, (_k1, k2) = koti.laite("valo", tapa)
    vapaa, _ = koti.laite("vapaa", tapa)
    y = koti.hass.data[A.AUTO_AVAIN] = yo(koti, monkeypatch)
    assert await kaikki(koti, varatut={k2: "varttivahti"}) == {up: "varttivahti"} and koti.asennukset == [vapaa]
    assert y._varasto.d["varatut"] == {"aika": int(koti.kello), "lista": {k2: "varttivahti"}, "nahty": {k2: int(koti.kello)}}
    uusi = koti.hass.data[A.AUTO_AVAIN] = yo(koti, monkeypatch)
    uusi._varasto = Varasto(y._varasto.d)
    await uusi.lataa()
    uusi.tila["nahty"] = y.tila["nahty"]
    assert await kierros(koti, uusi, 2) == {up: "varttivahti"} and koti.asennukset == [vapaa]
    # Uusi pyyntö ilman riviä ei vapauta laitetta heti: lista on omistajakohtainen, ja toinen omistaja on voinut pyytää erän. Rivi vanhenee 30 vrk:ssa.
    assert await kaikki(koti, entiteetit=[], varatut={"switch.toisen_omistajan": "lampopiiri"}) == {}
    assert uusi.tila["varatut"]["lista"] == {k2: "varttivahti", "switch.toisen_omistajan": "lampopiiri"}
    assert await kierros(koti, uusi) == {up: "varttivahti"} and koti.asennukset == [vapaa]
    koti.kello = uusi.tila["varatut"]["nahty"][k2] + A.VARATUT_SAILYTYS_S - 1
    assert await kaikki(koti, entiteetit=[]) == {} and k2 in uusi.tila["varatut"]["lista"]
    koti.kello += 1
    assert await kaikki(koti, entiteetit=[]) == {} and uusi.tila["varatut"]["lista"] == {"switch.toisen_omistajan": "lampopiiri"}
    uusi.tila["nahty"] = {up: {"versio": UUSI, "aika": 0}}
    assert await kierros(koti, uusi) == {} and koti.asennukset == [vapaa, up]


@pytest.mark.parametrize("rikki", [{"aika": 1}, {"aika": 1, "lista": ["switch.x"]}, {"aika": 1, "lista": {"switch.x": "EI KOODI"}}, "lista", []])
async def test_yo_lukukelvoton_lista_ei_ole_tyhja_lista(koti, monkeypatch, rikki):
    up, _ = koti.laite("valo")
    y = yo(koti, monkeypatch)
    y._varasto = Varasto({"varatut": rikki})
    await y.lataa()
    y.tila["nahty"] = {up: {"versio": UUSI, "aika": 0}}
    assert await kierros(koti, y) == {up: "varaus_ei_tiedossa"} and koti.asennukset == []


async def test_yo_tarkistaa_varauksen_uudelleen_juuri_ennen_komentoa(koti, monkeypatch):
    """Rele menee päälle sen jälkeen, kun laite valittiin, mutta ennen komentoa (tallennuksen aikana)."""
    up, (k1, _k2) = koti.laite("valo", "alilaite" if ALILAITTEET else "via")
    y = yo(koti, monkeypatch)
    oikea, kerrat = y.tallenna, []

    async def tallenna():
        kerrat.append(dict(y.tila["kesken"] or {}))
        if len(kerrat) == 1:
            koti.hass.states.async_set(k1, "on", {})
        await oikea()

    y.tallenna = tallenna
    assert await kierros(koti, y) == {up: "kaytossa"}
    assert kerrat[0]["entiteetti"] == up                                                        # laite oli jo valittu, kun rele meni päälle
    assert koti.asennukset == [] and y.tila["kesken"] is None and y.tila["epaonnistuneet"] == {}
    koti.hass.states.async_set(k1, "off", {})
    assert await kierros(koti, y) == {} and koti.asennukset == [up]                             # ohitus ei jää voimaan


async def test_yo_tarkistuksen_virhe_ohittaa_laitteen(koti, monkeypatch):
    up, _ = koti.laite("valo")
    y = yo(koti, monkeypatch)

    def rikki(*_a, **_k):
        raise RuntimeError("tarkistus")

    monkeypatch.setattr(Hallinta, "_varaus", rikki)
    assert await kierros(koti, y) == {up: "varaus_ei_tiedossa"} and koti.asennukset == []


async def test_yo_ilman_laitesaantoja_rele_jaa_valiin_mutta_anturi_paivittyy(koti, monkeypatch):
    rele, _ = koti.laite("a_valo")
    anturi, _ = koti.laite("b_anturi", kanavat=(), alusta="zha")
    koti.hass.data.pop("klevra_kotipoissa")
    y = yo(koti, monkeypatch)
    assert await kierros(koti, y) == {rele: "ei_tiedossa"} and koti.asennukset == [anturi]


async def test_yo_ohitettu_poistuu_listalta_kun_paivitysta_ei_enaa_tarjota(koti, monkeypatch):
    up, (k1, _k2) = koti.laite("valo")
    koti.hass.states.async_set(k1, "on", {})
    y = yo(koti, monkeypatch)
    assert await kierros(koti, y) == {up: "kaytossa"}
    koti.tila(up, UUSI, UUSI)                                                                   # päivitetty käsin
    assert await kierros(koti, y) == {} and koti.asennukset == []


async def test_yo_ei_kysy_varausta_muilta_ryhmilta(koti, monkeypatch):
    """Home Assistantin oma päivitys ei ole laite: sillä ei ole kanavia eikä releitä, eikä varaus koske sitä."""
    e = MockConfigEntry(domain="hassio")
    e.add_to_hass(koti.hass)
    core = er.async_get(koti.hass).async_get_or_create("update", "hassio", "core", suggested_object_id="home_assistant_core_update", config_entry=e).entity_id
    assert core == "update.home_assistant_core_update"
    koti.tila(core)
    y = yo(koti, monkeypatch)
    y.asetukset["ryhmat"]["ha"] = True
    y._kaynnistyy = lambda _k: None
    kysytyt = []
    monkeypatch.setattr(Hallinta, "_varaus", lambda _s, r, *_a, **_k: kysytyt.append(r["entiteetti"]) or "kaytossa")
    assert await kierros(koti, y) == {} and koti.asennukset == [core] and kysytyt == []


# ── «Päivitä, kun laite palaa» ───────────────────────────────────────────────

@pytest.mark.parametrize("tapa", TAVAT)
async def test_tilaus_nakee_klevran_ohjaaman_kanavan(koti, tapa):
    up, (_k1, k2) = koti.laite("lamppu", tapa)
    assert koti.p.kielto(up) is None
    koti.hass.data["klevra_kuorma"] = N(k=Ohjaus({"kuormat": [{"kytkin": k2}]}))
    assert koti.p.kielto(up) == "suojattu"
