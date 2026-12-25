"""🧊 HALLINTA 127 oikealla HA-ytimellä: automaatio-, skripti-, ryhmä- ja kytkinkomponentit ovat oikeita."""
import pytest
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.klevra import suojatut as S
from custom_components.klevra.hallinta import Hallinta, Hylatty
from custom_components.klevra.kotipoissa import KotiPoissaHallinta
from custom_components.klevra.skeneajastus_ha import SkeneHa

JK, VALO = "input_boolean.jk", "input_boolean.valo"
LISTA = [{"id": JK, "laji": "kodinkone"}]


@pytest.fixture
async def talo(hass):
    assert await async_setup_component(hass, "homeassistant", {})
    assert await async_setup_component(hass, "input_boolean", {"input_boolean": {"jk": {"initial": True}, "valo": {"initial": True}}})
    assert await async_setup_component(hass, "group", {"group": {"talo": {"entities": [JK, VALO]}, "muu": {"entities": [VALO]}}})
    o = S.Suojatut(hass)
    await o.lataa()
    hass.data[S.SUOJATUT_AVAIN] = o
    yield o
    if hass.services.has_service("automation", "turn_off"):          # ajastimet pois: uusi HA ei salli auki jäävää ajastinta
        await hass.services.async_call("automation", "turn_off", {"entity_id": "all"}, blocking=True)
        await hass.async_block_till_done()


def on(hass, e):
    return hass.states.get(e).state


async def test_esto_ja_paalle_kytkenta(hass, talo):
    await talo.aseta(LISTA)
    with pytest.raises(S.SuojattuVirhe):
        await S.kutsu(hass, "input_boolean", "turn_off", {"entity_id": JK}, blocking=True)
    with pytest.raises(S.SuojattuVirhe):
        await S.kutsu(hass, "homeassistant", "turn_off", {"entity_id": "group.talo"}, blocking=True)
    assert on(hass, JK) == "on"
    await S.kutsu(hass, "homeassistant", "turn_off", {"entity_id": [JK, VALO]}, blocking=True)
    assert (on(hass, JK), on(hass, VALO)) == ("on", "off")
    await hass.services.async_call("input_boolean", "turn_off", {"entity_id": JK}, blocking=True)     # käsin sammutettu
    await S.kutsu(hass, "input_boolean", "turn_on", {"entity_id": JK}, blocking=True)
    assert on(hass, JK) == "on"


async def test_ilman_luetteloa_ei_estoa(hass, talo):
    await S.kutsu(hass, "input_boolean", "turn_off", {"entity_id": JK}, blocking=True)
    assert on(hass, JK) == "off"


async def test_sailyy_levylla(hass, talo, hass_storage):
    r = await talo.aseta(LISTA)
    uusi = S.Suojatut(hass)
    await uusi.lataa()
    assert uusi.laitteet == {JK: "kodinkone"} and uusi.tunniste() == r["tunniste"]
    with pytest.raises(ValueError):
        await uusi.aseta([{"id": "x"}])
    assert uusi.laitteet == {JK: "kodinkone"}      # kelvoton luettelo ei pura suojausta


async def test_viittaukset_kertovat_ha_saannot(hass, talo):
    entry = MockConfigEntry(domain="testi")
    entry.add_to_hass(hass)
    d = dr.async_get(hass).async_get_or_create(config_entry_id=entry.entry_id, identifiers={("testi", "1")})
    r = er.async_get(hass)
    rivi = r.async_get_or_create("switch", "testi", "u1", device_id=d.id, config_entry=entry, suggested_object_id="pakastin")
    hass.states.async_set(rivi.entity_id, "on")
    kello = {"trigger": [{"platform": "time", "at": "07:00"}]}
    assert await async_setup_component(hass, "automation", {"automation": [
        {"id": "1", "alias": "Sammuttaa", **kello, "action": [{"service": "input_boolean.turn_off", "target": {"entity_id": JK}}]},
        {"id": "2", "alias": "Sytyttää", **kello, "action": [{"service": "input_boolean.turn_on", "target": {"entity_id": JK}}]},
        {"id": "3", "alias": "Vahtii tehoa", "trigger": [{"platform": "state", "entity_id": JK}], "action": [{"service": "input_boolean.turn_off", "target": {"entity_id": VALO}}]},
        {"id": "4", "alias": "Laitteena", **kello, "action": [{"service": "homeassistant.turn_off", "target": {"device_id": d.id}}]},
    ]})
    assert await async_setup_component(hass, "script", {"script": {"yo": {"alias": "Yö", "sequence": [{"service": "homeassistant.turn_off", "target": {"entity_id": "group.talo"}}]}}})
    await hass.async_block_till_done()
    v = (await talo.aseta([*LISTA, {"id": rivi.entity_id, "laji": "kodinkone"}]))["viittaukset"]
    assert sorted((x["laji"], x["nimi"], x["varma"]) for x in v) == [
        ("automaatio", "Laitteena", True), ("automaatio", "Sammuttaa", True), ("ryhma", "talo", True), ("skripti", "Yö", True)]
    assert {x["nimi"]: x.get("tunnus") for x in v} == {"Laitteena": "4", "Sammuttaa": "1", "talo": None, "Yö": None}


async def test_klevran_automaatio_ei_kirjoitu(hass, talo, tmp_path, monkeypatch):
    await talo.aseta([{"id": "switch.jk", "laji": "kodinkone"}])
    h = Hallinta(hass) if Hallinta.__init__.__code__.co_argcount == 2 else Hallinta(hass, None)
    kirjoitettu = []
    monkeypatch.setattr(h, "_lue_automaatiot", lambda: [], raising=False)
    monkeypatch.setattr(h, "_kirjoita_automaatiot", kirjoitettu.append, raising=False)

    async def lataa():
        return None

    monkeypatch.setattr(h, "_lataa_automaatiot", lataa, raising=False)

    def paketti(palvelu):
        return {"tunnus": "x", "nimi": "X", "laukaisimet": [{"laji": "kello", "kello": "08:00"}], "toiminnot": [{"entity_id": "switch.jk", "palvelu": palvelu, "data": {}}]}

    for p in ("switch.turn_off", "switch.toggle"):
        with pytest.raises(Hylatty, match="laite_suojattu"):
            await h._automaatio_kirjoita(paketti(p))
    assert not kirjoitettu
    await h._automaatio_kirjoita(paketti("switch.turn_on"))
    assert len(kirjoitettu) == 1
    assert (await h._suojatut_tila({}))["suojattuja"] == 1
    with pytest.raises(Hylatty, match="suojatut_ei_kelpaa"):
        await h._suojatut_aseta({"laitteet": "x"})


async def test_tilanne_ohittaa_suojatun_ja_ajaa_muut(hass, talo):
    await talo.aseta(LISTA)
    s = SkeneHa(hass)
    kirjatut = []
    s.a.kirjaa = lambda e, t, syy, ok, muut: kirjatut.append((t, syy, ok, muut))
    era = {"id": 1, "hetki": "alku", "paiva": "2026-12-23", "myohassa_s": 0, "ohita": [], "toiminnot": [{"entity_id": JK, "kyky": "onoff", "arvo": False}, {"entity_id": VALO, "kyky": "onoff", "arvo": False}]}
    await s._ajaa_era(era)
    assert (on(hass, JK), on(hass, VALO)) == ("on", "off") and kirjatut == [("ajettu", None, 1, 1)]


async def test_poissa_tila_ei_kaadu_suojattuun(hass, talo):
    kutsut = []

    async def ota(k):
        kutsut.append((k.domain, k.data["entity_id"]))

    hass.services.async_register("light", "turn_off", ota)
    hass.services.async_register("switch", "turn_off", ota)
    await talo.aseta([{"id": "light.vitriini", "laji": "kodinkone"}])
    k = KotiPoissaHallinta(hass)
    k.k.asetukset = {**k.k.asetukset, "valot": ["light.vitriini", "switch.tahti"]}
    await k._toimi("valot_pois", None)
    await hass.async_block_till_done()
    assert kutsut == [("switch", ["switch.tahti"])]


async def test_komento_palvelimelta(hass, talo):
    """Palvelimen komento: tavallinen sammutus estyy, asetuksista tehty menee läpi, eikä lupakenttä päädy Home Assistantille."""
    from types import SimpleNamespace

    from custom_components.klevra import Klevrasilta

    hass.states.async_set("switch.keitin", "on")
    kutsut = []

    async def ota(k):
        kutsut.append((k.service, dict(k.data)))

    hass.services.async_register("switch", "turn_off", ota)
    await talo.aseta([{"id": "switch.keitin", "laji": "kodinkone"}, {"id": "switch.mittari", "laji": "energiamittari"}])
    silta = SimpleNamespace(hass=hass, suodatin=None)

    async def aja(eid, tiedot):
        await Klevrasilta._aja_komento(silta, {"palvelu": "switch.turn_off", "entiteetti": eid, "tiedot": tiedot})
        await hass.async_block_till_done()

    await aja("switch.keitin", {})
    await aja("switch.mittari", {S.VIRTA_KENTTA: True})
    assert kutsut == []
    await aja("switch.keitin", {S.VIRTA_KENTTA: True})
    assert kutsut == [("turn_off", {"entity_id": ["switch.keitin"]})] or kutsut == [("turn_off", {"entity_id": "switch.keitin"})]


async def test_sisalto_luetaan_ajon_hetkella(hass, talo):
    """🔴 Skripti, automaatio ja tilanne: `turn_on` ei kerro, mitä sisällä tapahtuu."""
    assert await async_setup_component(hass, "script", {"script": {
        "paha": {"sequence": [{"service": "input_boolean.turn_off", "target": {"entity_id": JK}}]},
        "hyva": {"sequence": [{"service": "input_boolean.turn_off", "target": {"entity_id": VALO}}, {"service": "input_boolean.turn_on", "target": {"entity_id": JK}}]},
        "ketju": {"sequence": [{"service": "script.paha"}]}, "malli": {"sequence": [{"service": "input_boolean.turn_off", "target": {"entity_id": "{{ states.input_boolean | map(attribute='entity_id') | list }}"}}]},
        "kerros": {"sequence": [{"service": "input_boolean.turn_off", "target": {"floor_id": "ala"}}]}, "itse": {"sequence": [{"service": "script.itse"}]}}})
    assert await async_setup_component(hass, "automation", {"automation": [
        {"id": "klevra_ajo", "alias": "Ajo", "trigger": [{"platform": "time", "at": "07:00"}], "action": [{"service": "script.turn_on", "target": {"entity_id": "script.paha"}}]}]})
    assert await async_setup_component(hass, "scene", {"scene": [{"name": "Yo", "entities": {JK: "off", VALO: "off"}}, {"name": "Aamu", "entities": {JK: "on", VALO: "off"}}]})
    await hass.async_block_till_done()
    await talo.aseta(LISTA)
    for e, estyy in (("script.paha", True), ("script.hyva", False), ("script.ketju", True), ("script.malli", True), ("script.kerros", True), ("script.itse", False), ("script.puuttuu", True),
                     ("automation.ajo", True), ("scene.yo", True), ("scene.aamu", False)):
        assert talo.estetty(e, "turn_on") is estyy, e
    assert not talo.estetty("script.paha", "turn_off") and not talo.estetty("automation.ajo", "turn_off")
    with pytest.raises(S.SuojattuVirhe):
        await S.kutsu(hass, "script", "turn_on", {"entity_id": "script.ketju"}, blocking=True)
    assert on(hass, JK) == "on"
    h = Hallinta(hass)
    with pytest.raises(Hylatty, match="laite_suojattu"):
        await h._automaatio_aja({"tunnus": "ajo"})
    assert {x["nimi"] for x in talo.viittaukset()} == {"Ajo", "paha", "ketju", "malli", "kerros", "Yo", "talo"}
    await talo.aseta([])
    assert not any(talo.estetty(e, "turn_on") for e in ("script.paha", "script.puuttuu", "scene.yo"))


async def test_kytkin_naytettyna_valona(hass, talo):
    entry = MockConfigEntry(domain="testi")
    entry.add_to_hass(hass)
    dev = dr.async_get(hass).async_get_or_create(config_entry_id=entry.entry_id, identifiers={("testi", "9")})
    r = er.async_get(hass)
    idt = [r.async_get_or_create(d, "testi", n, device_id=dev.id, config_entry=entry, suggested_object_id=n).entity_id for d, n in (("switch", "rele"), ("light", "keittion_valo"), ("switch", "toinen_kanava"))]
    for e in idt:
        hass.states.async_set(e, "on")
    hass.states.async_set("light.muu", "on")
    await talo.aseta([{"id": idt[0], "laji": "kodinkone"}])
    assert [talo.estetty(e, "turn_off") for e in (*idt, "light.muu")] == [True, True, False, False]
    h = Hallinta(hass)
    assert h._oikeat_valot() == ["light.muu"]
    from homeassistant.helpers import area_registry as ar

    ar.async_get(hass).async_create("Keittio")
    a = h._huoneen_valot_askel({"laji": "huoneen_valot", "huone": "Keittio", "kyky": "onoff", "arvo": False})
    assert "light.keittion_valo" in a["target"]["entity_id"] and "sequence" not in a
    h._tarkista_suojatut({"action": [a]})       # mallista nimeltä poissuljettu laite ei estä kirjoitusta
    with pytest.raises(Hylatty):
        h._tarkista_suojatut({"action": [{"service": "light.turn_off", "target": {"entity_id": "{{ states.light }}"}}]})


async def test_integraation_oma_ryhma_ja_kaksi_integraatiota(hass, talo):
    e1, e2 = MockConfigEntry(domain="mqtt"), MockConfigEntry(domain="hue")
    e1.add_to_hass(hass)
    e2.add_to_hass(hass)
    d, r = dr.async_get(hass), er.async_get(hass)
    rele = d.async_get_or_create(config_entry_id=e1.entry_id, identifiers={("mqtt", "rele")})
    ryhma = d.async_get_or_create(config_entry_id=e1.entry_id, identifiers={("mqtt", "ryhma")}, model="Group")
    luo = lambda dom, i, n, laite, entry: r.async_get_or_create(dom, i, n, device_id=laite and laite.id, config_entry=entry, suggested_object_id=n).entity_id  # noqa: E731
    jk, z2m, kanava, toinen = luo("switch", "mqtt", "jk", rele, e1), luo("switch", "mqtt", "z2m", ryhma, e1), luo("switch", "mqtt", "kanava", rele, e1), luo("switch", "hue", "toinen", rele, e2)
    huone = luo("light", "hue", "huone", None, e2)
    for e in (jk, z2m, kanava, toinen):
        hass.states.async_set(e, "on")
    hass.states.async_set(huone, "on", {"is_hue_group": True})
    await talo.aseta([{"id": jk, "laji": "kodinkone"}])
    assert [talo.estetty(e, "turn_off") for e in (jk, z2m, kanava, toinen, huone)] == [True, True, False, True, False]
    assert not talo.estetty(z2m, "turn_on")


async def test_integraation_oma_ryhma_jasenena_ja_oma_tilanne(hass, talo):
    e1, e2 = MockConfigEntry(domain="hue"), MockConfigEntry(domain="mqtt")
    e1.add_to_hass(hass)
    e2.add_to_hass(hass)
    r = er.async_get(hass)
    luo = lambda dom, i, n, entry: r.async_get_or_create(dom, i, n, config_entry=entry, suggested_object_id=n).entity_id  # noqa: E731
    jk, huone, hue_ilta, z2m_ilta = luo("switch", "hue", "jk", e1), luo("light", "hue", "huone", e1), luo("scene", "hue", "hue_ilta", e1), luo("scene", "mqtt", "z2m_ilta", e2)
    hass.states.async_set(jk, "on")
    hass.states.async_set(huone, "on", {"is_hue_group": True})
    for e in (hue_ilta, z2m_ilta):
        hass.states.async_set(e, "unknown")
    hass.states.async_set("light.kaikki", "on", {"entity_id": ["light.muu", huone]})
    hass.states.async_set("group.ylin", "on", {"entity_id": ["light.kaikki"]})
    await talo.aseta([{"id": jk, "laji": "kodinkone"}])
    assert [talo.estetty(e, "turn_off") for e in ("light.kaikki", "group.ylin", "light.muu")] == [True, True, False]
    assert not talo.estetty("group.ylin", "turn_on")
    assert [talo.estetty(e, "turn_on") for e in (hue_ilta, z2m_ilta)] == [True, False]
    # Suojattu laite, jota rekisteri ei tunne: integraatiota ei tiedetä, joten sen omaa ryhmää ei sammuteta.
    hass.states.async_set("switch.tuntematon", "on")
    await talo.aseta([{"id": "switch.tuntematon", "laji": "kodinkone"}])
    assert talo.estetty(huone, "turn_off")
    await talo.aseta([{"id": "switch.poissa", "laji": "kodinkone"}])
    assert not talo.estetty(huone, "turn_off")


async def test_kaikki_ja_valmis_pohja(hass, talo):
    await talo.aseta(LISTA)
    with pytest.raises(S.SuojattuVirhe):
        await S.kutsu(hass, "input_boolean", "turn_off", {"entity_id": "all"}, blocking=True)
    with pytest.raises(S.SuojattuVirhe):
        await S.kutsu(hass, "input_boolean", "turn_off", {"entity_id": JK.upper()}, blocking=True)
    h = Hallinta.__new__(Hallinta)
    h.hass = hass
    for rivi in ({"use_blueprint": {"path": "a.yaml"}}, {"actions": [{"action": "input_boolean.turn_off", "target": {"entity_id": "all"}}]}, {"actions": [{"action": "{{ x }}"}]}):
        with pytest.raises(Hylatty, match="laite_suojattu"):
            h._tarkista_suojatut(rivi)
    h._tarkista_suojatut({"actions": [{"action": "light.turn_off", "target": {"entity_id": "light.a"}}]})
    await talo.aseta([])
    h._tarkista_suojatut({"use_blueprint": {"path": "a.yaml"}})


async def test_lapsilukko_ei_katkaise_virtaa(hass, talo):
    from homeassistant.const import EntityCategory

    e = MockConfigEntry(domain="zha")
    e.add_to_hass(hass)
    d = dr.async_get(hass).async_get_or_create(config_entry_id=e.entry_id, identifiers={("zha", "p")})
    luo = lambda n, luokka: er.async_get(hass).async_get_or_create("switch", "zha", n, device_id=d.id, suggested_object_id=n, entity_category=luokka).entity_id  # noqa: E731
    c = EntityCategory.CONFIG
    rele, lukko, led, muu, vale = luo("p", None), luo("p_child_lock", c), luo("p_led_indication", c), luo("p_power_outage_memory", c), luo("p_2_child_lock", None)
    await talo.aseta([{"id": rele, "laji": "energiamittari"}])
    for palvelu in ("turn_on", "turn_off"):
        assert [talo.estetty(x, palvelu) for x in (rele, lukko, led, muu, vale)] == [True, False, False, True, True]
    await talo.aseta([{"id": rele, "laji": "energiamittari"}, {"id": lukko, "laji": "kodinkone"}])
    assert talo.estetty(lukko, "turn_off")


async def test_myohassa_pistorasia_jossa_voi_olla_kylmalaite_jaa_rauhaan(hass):
    from pytest_homeassistant_custom_component.common import async_mock_service

    kutsut = async_mock_service(hass, "switch", "turn_off")
    for eid, nimi in (("switch.a", "Autotallin pakastin"), ("switch.pumppu", "Rele"), ("switch.b", "Terassin valot")):
        hass.states.async_set(eid, "on", {"friendly_name": nimi})
    s = SkeneHa(hass)
    s.a.kirjaa = lambda *a: None
    await s._ajaa_era({"id": 1, "hetki": "loppu", "paiva": "2026-12-23", "myohassa_s": 3600, "rajattu": True, "ohita": [],
                       "toiminnot": [{"entity_id": e, "kyky": "onoff", "arvo": "pois"} for e in ("switch.a", "switch.pumppu", "switch.b")]})
    assert [k.data["entity_id"] for k in kutsut] == ["switch.b"]
