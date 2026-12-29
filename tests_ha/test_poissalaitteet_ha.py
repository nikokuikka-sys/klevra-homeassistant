"""💡 Kotona/Poissa-laitteet oikealla Home Assistantin ytimellä (lisäosa 1.172.0). Lamput ovat keksittyjä: palvelukutsu muuttaa tilan samalla kontekstilla."""
import asyncio
import time
import types

import pytest
from homeassistant.core import Context
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.klevra import poissalaitteet as P, poissalaitteet_ha as PH, suojatut
from custom_components.klevra.hallinta import Hallinta, Hylatty
from custom_components.klevra.kotipoissa import KotiPoissaHallinta

A, B, C, D = "light.a", "light.b", "light.c", "light.d"
TULO = {"paalla": True, "valot": [{"id": A, "kirkkaus": 40}], "pimealla": False, "kuka": "ensimmainen", "sammuu_min": None}


class Lamput:
    def __init__(self, hass):
        self.hass, self.kutsut, self.rikki, self.askel = hass, [], set(), {}
        for dom in ("light", "switch"):
            for p in ("turn_on", "turn_off"):
                hass.services.async_register(dom, p, self._kutsu)

    def lisaa(self, eid, tila="off", kirkkaus=None, himmentyy=True, **a):
        attr = {**({"supported_color_modes": ["brightness" if himmentyy else "onoff"]} if eid.startswith("light.") else {}), **a}
        if tila == "on" and kirkkaus is not None:
            attr["brightness"] = kirkkaus
        self.hass.states.async_set(eid, tila, attr)

    async def _kutsu(self, call):
        idt = call.data["entity_id"]
        for e in [idt] if isinstance(idt, str) else idt:
            self.kutsut.append((e, call.service, call.data.get("brightness_pct"), call.data.get("brightness")))
            s = self.hass.states.get(e)
            if e in self.rikki or s is None:
                continue
            attr = {k: v for k, v in s.attributes.items() if k != "brightness"}
            if call.service == "turn_on" and "brightness" in (attr.get("supported_color_modes") or []):
                pct = call.data.get("brightness_pct")
                attr["brightness"] = self.askel.get(e) or call.data.get("brightness") or (round(pct * 255 / 100) if pct else s.attributes.get("brightness") or 255)
            self.hass.states.async_set(e, "on" if call.service == "turn_on" else "off", attr, context=call.context)

    def tila(self, e):
        s = self.hass.states.get(e)
        return (s.state, s.attributes.get("brightness"))


@pytest.fixture
async def talo(hass, monkeypatch):
    monkeypatch.setattr(PH, "RYTMI_S", 0.01)
    monkeypatch.setattr(P, "SEURANTA_S", 0.15)
    s = suojatut.Suojatut(hass)
    await s.lataa()
    hass.data[suojatut.SUOJATUT_AVAIN] = s
    l = Lamput(hass)
    l.lisaa(A), l.lisaa(B, "on", 200), l.lisaa(C, "on", 120), l.lisaa(D, "on", himmentyy=False)
    k = KotiPoissaHallinta(hass)
    await k.lataa()
    hass.data["klevra_kotipoissa"] = k
    k.k.aseta({"lahtoviive_min": 0})
    k.pimea = True
    monkeypatch.setattr(PH.PoissaLaitteet, "pimea", lambda _s: k.pimea)
    k.lamput = l
    yield k
    k.lopeta()


async def valmis(hass):
    await hass.async_block_till_done()
    await asyncio.sleep(0.3)
    await hass.async_block_till_done()


async def lahto(hass, k):
    if "p" not in k.k.jasenet:
        await k.lasnaolo("p", "P", "kotona")
    await k.lasnaolo("p", "P", "poissa")
    await valmis(hass)


async def tulo(hass, k):
    await k.lasnaolo("p", "P", "kotona")
    await valmis(hass)


def rivit(k, avain="siirtyma"):
    return {r["id"]: (r["teko"], r["tulos"], r.get("palautus")) for r in k.kuvaus()[avain]["laitteet"]}


# ── Vanha toiminta ──

async def test_vanha_asetus_yhdella_kutsulla_kuten_ennen(hass, talo):
    await lahto(hass, talo)
    assert [talo.lamput.tila(x)[0] for x in (A, B, C, D)] == ["off"] * 4
    kuvaus = talo.kuvaus()
    assert kuvaus["laitteet_tuki"] == 1 and kuvaus["siirtyma"] is None and kuvaus["viimeisin"]["teko"] == "Poissa: valot pois (4)"


async def test_vanha_valot_lista_ei_kulje_uuden_saannon_lapi(hass, talo):
    talo.lamput.lisaa("switch.pakastin", "on")
    await talo.aseta({"valot": ["switch.pakastin"]})      # vanha asetus: suojauksen tekee suojattujen luettelo kuten ennen
    await lahto(hass, talo)
    assert talo.lamput.tila("switch.pakastin")[0] == "off"


# ── Lähtö ──

async def test_kaikki_paitsi_poikkeukset(hass, talo):
    await talo.aseta({"sammutus": "kaikki", "paalla": [{"id": A, "kirkkaus": 30}], "ei_muutu": [C]})
    await lahto(hass, talo)
    assert talo.lamput.tila(A) == ("on", 76) and talo.lamput.tila(B)[0] == "off" and talo.lamput.tila(C) == ("on", 120) and talo.lamput.tila(D)[0] == "off"
    assert not any(x[0] == C for x in talo.lamput.kutsut)
    assert rivit(talo) == {A: ("paalle", "ok", None), B: ("pois", "ok", None), D: ("pois", "ok", None)}


async def test_valitut_ja_tyhja_lista(hass, talo):
    await talo.aseta({"sammutus": "valitut", "valot": []})
    await lahto(hass, talo)
    assert talo.lamput.kutsut == []
    await tulo(hass, talo)
    await talo.aseta({"valot": [B]})
    await lahto(hass, talo)
    assert [x[0] for x in talo.lamput.kutsut] == [B]


async def test_valot_pois_kiinni_mutta_paalla_syttyy(hass, talo):
    await talo.aseta({"sammutus": "kaikki", "valot_pois": False, "paalla": [{"id": A, "kirkkaus": None}]})
    await lahto(hass, talo)
    assert [x[0] for x in talo.lamput.kutsut] == [A] and talo.lamput.tila(B)[0] == "on"


async def test_ryhma_jossa_on_poikkeus_puretaan(hass, talo):
    talo.lamput.lisaa("light.ryhma", "on", entity_id=[B, C])
    await talo.aseta({"sammutus": "kaikki", "ei_muutu": [C]})
    await lahto(hass, talo)
    assert "light.ryhma" not in [x[0] for x in talo.lamput.kutsut] and C not in [x[0] for x in talo.lamput.kutsut] and talo.lamput.tila(B)[0] == "off"


async def test_hue_huone_ei_sammu_jos_siina_voi_olla_poikkeus(hass, talo):
    r, e = er.async_get(hass), MockConfigEntry(domain="hue")
    e.add_to_hass(hass)
    for x in ("huone", "lamppu"):
        r.async_get_or_create("light", "hue", x, config_entry=e, suggested_object_id=x)
    talo.lamput.lisaa("light.huone", "on", is_hue_group=True), talo.lamput.lisaa("light.lamppu", "on", 90)
    await talo.aseta({"sammutus": "kaikki", "ei_muutu": ["light.lamppu"]})
    await lahto(hass, talo)
    assert talo.lamput.tila("light.huone")[0] == "on" and talo.lamput.tila(B)[0] == "off"
    await tulo(hass, talo)
    await talo.aseta({"sammutus": "valitut", "valot": ["light.huone"]})
    await lahto(hass, talo)
    assert talo.lamput.tila("light.huone")[0] == "on" and rivit(talo)["light.huone"][1] == "ei_sallittu"
    await tulo(hass, talo)
    await talo.aseta({"ei_muutu": []})
    await lahto(hass, talo)
    assert talo.lamput.tila("light.huone")[0] == "off"


async def test_kytkin_valona_on_sama_laite(hass, talo):
    r, e = er.async_get(hass), MockConfigEntry(domain="testi")
    from homeassistant.helpers import device_registry as dr

    e.add_to_hass(hass)
    laite = dr.async_get(hass).async_get_or_create(config_entry_id=e.entry_id, identifiers={("testi", "1")})
    r.async_get_or_create("switch", "testi", "1", config_entry=e, device_id=laite.id, suggested_object_id="rele")
    r.async_get_or_create("light", "switch_as_x", "2", config_entry=e, device_id=laite.id, suggested_object_id="rele")
    talo.lamput.lisaa("switch.rele", "on"), talo.lamput.lisaa("light.rele", "on", himmentyy=False)
    await talo.aseta({"sammutus": "kaikki", "ei_muutu": ["switch.rele"]})
    await lahto(hass, talo)
    assert talo.lamput.tila("light.rele")[0] == "on" and talo.lamput.tila(B)[0] == "off"


async def test_laite_joka_ei_vastaa_ja_oma_kirkkausaskel(hass, talo):
    talo.lamput.rikki.add(B)
    talo.lamput.askel[A] = 128
    talo.lamput.lisaa(C, "unavailable")
    await talo.aseta({"sammutus": "kaikki", "paalla": [{"id": A, "kirkkaus": 30}]})
    await lahto(hass, talo)
    r = rivit(talo)
    assert r[B][1] == "ei_vastaa" and r[C][1] == "ei_vastaa" and r[A][1] == "ok" and r[D][1] == "ok" and talo.kuvaus()["viimeisin"]["tulos"] == "osittain"


async def test_halytys_estaa_komennot(hass, talo):
    await talo.aseta({"sammutus": "kaikki", "paalla": [{"id": A, "kirkkaus": None}]})
    for avain, o in (("klevra_paloturva", types.SimpleNamespace(p=types.SimpleNamespace(aktiivinen=True, vuodot={}))), ("klevra_paloturva", types.SimpleNamespace(p=types.SimpleNamespace(aktiivinen=False, vuodot={"x": {}}))),
                     ("klevra_halytin", types.SimpleNamespace(h=types.SimpleNamespace(vaihe="halytys", tila="poissa")))):
        hass.data[avain] = o
        await lahto(hass, talo)
        assert talo.lamput.kutsut == [] and {x[1] for x in rivit(talo).values()} == {"ohitettu_halytys"}
        hass.data.pop(avain)
        await talo.kasin("kotona")
        await tulo(hass, talo)


# ── Vain pimeällä ──

async def test_paalla_vain_pimealla(hass, talo):
    await talo.aseta({"sammutus": "kaikki", "paalla": [{"id": A, "kirkkaus": 30}], "paalla_pimealla": True})
    talo.pimea = False
    await lahto(hass, talo)
    assert talo.lamput.tila(A)[0] == "off"
    talo.pimea = True
    await talo.laitteet.tick(time.time())
    await valmis(hass)
    assert talo.lamput.tila(A) == ("on", 76)
    talo.pimea = False
    await talo.laitteet.tick(time.time())
    await valmis(hass)
    assert talo.lamput.tila(A)[0] == "off"


async def test_kasin_muutettu_paallalaite_jaa_rauhaan(hass, talo):
    await talo.aseta({"sammutus": "kaikki", "paalla": [{"id": A, "kirkkaus": 30}], "paalla_pimealla": True})
    await lahto(hass, talo)
    talo.lamput.lisaa(A, "on", 250)
    talo.pimea = False
    n = len(talo.lamput.kutsut)
    for _ in range(3):
        await talo.laitteet.tick(time.time())
    await valmis(hass)
    assert len(talo.lamput.kutsut) == n and talo.lamput.tila(A) == ("on", 250)


async def test_liikevalo_sytytetaan_kerran_uudelleen_ja_ihminen_voittaa(hass, talo):
    await talo.aseta({"sammutus": "kaikki", "paalla": [{"id": A, "kirkkaus": 30}]})
    await lahto(hass, talo)
    n = len(talo.lamput.kutsut)
    talo.lamput.hass.states.async_set(A, "off", {"supported_color_modes": ["brightness"]}, context=Context(user_id="u", parent_id="x"))
    await talo.laitteet.tick(time.time())
    talo.lamput.hass.states.async_set(A, "off", {"supported_color_modes": ["brightness"], "x": 1}, context=Context())
    await talo.laitteet.tick(time.time())
    await valmis(hass)
    assert len(talo.lamput.kutsut) == n                                # ihminen ja kellonaika
    talo.lamput.hass.states.async_set(A, "off", {"supported_color_modes": ["brightness"], "x": 2}, context=Context(parent_id="liike"))
    await talo.laitteet.tick(time.time())
    await valmis(hass)
    assert talo.lamput.tila(A) == ("on", 76)
    talo.lamput.hass.states.async_set(A, "off", {"supported_color_modes": ["brightness"], "x": 3}, context=Context(parent_id="liike2"))
    await talo.laitteet.tick(time.time())
    await valmis(hass)
    assert talo.lamput.tila(A)[0] == "off" and len(talo.lamput.kutsut) == n + 1


async def test_paluu_lopettaa_poissaolon_hoidon(hass, talo):
    await talo.aseta({"sammutus": "kaikki", "paalla": [{"id": A, "kirkkaus": 30}], "paalla_pimealla": True})
    await lahto(hass, talo)
    await tulo(hass, talo)
    n, talo.pimea = len(talo.lamput.kutsut), False
    assert talo.k.laitetila["poissa"] == {}
    await talo.laitteet.tick(time.time())
    await valmis(hass)
    assert len(talo.lamput.kutsut) == n and talo.lamput.tila(A)[0] == "on"


# ── Tulo ──

async def test_tulo_sytyttaa_ja_sammuttaa_vain_omansa(hass, talo):
    talo.lamput.lisaa("light.e")
    await talo.aseta({
        "sammutus": "valitut", "valot": [], "tulo": {**TULO, "valot": [{"id": A, "kirkkaus": 40}, {"id": B, "kirkkaus": 10}, {"id": "light.e", "kirkkaus": None}], "sammuu_min": 5}})
    await lahto(hass, talo)
    await tulo(hass, talo)
    assert talo.lamput.tila(A) == ("on", 102) and talo.lamput.tila(B) == ("on", 200) and talo.lamput.tila("light.e")[0] == "on"      # B paloi jo: siihen ei kosketa
    talo.lamput.lisaa("light.e", "on", 60)                     # ihminen himmensi
    await talo.laitteet.tick(time.time() + 299)
    assert talo.lamput.tila(A)[0] == "on"
    k2 = KotiPoissaHallinta(hass)                              # uudelleenkäynnistys: ajastus säilyy
    await k2.lataa()
    await k2.laitteet.tick(time.time() + 301)
    await valmis(hass)
    k2.lopeta()
    assert talo.lamput.tila(A)[0] == "off" and talo.lamput.tila(B)[0] == "on" and talo.lamput.tila("light.e") == ("on", 60)


async def test_tulo_valoisalla_ohitetaan(hass, talo):
    await talo.aseta({"sammutus": "valitut", "valot": [], "tulo": {**TULO, "pimealla": True}})
    talo.pimea = False
    await lahto(hass, talo)
    await tulo(hass, talo)
    assert talo.lamput.kutsut == [] and rivit(talo) == {A: ("paalle", "ohitettu_hamara", None)}


# ── Kielletyt laitteet ──

async def test_kielletyt_hylataan_tallennuksessa(hass, talo):
    r = er.async_get(hass)
    e = MockConfigEntry(domain="testi")
    e.add_to_hass(hass)
    asetus = r.async_get_or_create("switch", "testi", "1", config_entry=e, suggested_object_id="tilamerkki_x", entity_category=er.EntityCategory.CONFIG)
    talo.lamput.lisaa("switch.rele", "on", friendly_name="Kiuas"), talo.lamput.lisaa("light.sekaryhma", "on", entity_id=[A, "switch.rele"]), talo.lamput.lisaa("switch.mittari", "on"), talo.lamput.lisaa("switch.kuorma", "on")
    talo.lamput.lisaa(asetus.entity_id, "on")
    await hass.data[suojatut.SUOJATUT_AVAIN].aseta([{"id": "switch.mittari", "laji": "kodinkone"}])
    hass.data["klevra_kuorma"] = types.SimpleNamespace(k=types.SimpleNamespace(talteen=lambda: {"kytkin": "switch.kuorma"}))
    for x in ("switch.rele", "light.sekaryhma", "switch.mittari", "switch.kuorma", asetus.entity_id, "light.ei_ole"):
        for a in ({"paalla": [{"id": x, "kirkkaus": None}]}, {"ei_muutu": [x]}, {"sammutus": "valitut", "valot": [x]}, {"tulo": {**TULO, "valot": [{"id": x, "kirkkaus": None}]}}):
            with pytest.raises(P.LaiteVirhe, match="laite_ei_sallittu") as v:
                await talo.aseta(a)
            assert v.value.kohde == x and not P.kaytossa(talo.k.asetukset)
    with pytest.raises(P.LaiteVirhe, match="kirkkaus_ei_kelpaa"):
        await talo.aseta({"paalla": [{"id": D, "kirkkaus": 50}]})


async def test_myohemmin_kielletyksi_muuttunut_ei_saa_komentoa(hass, talo):
    talo.lamput.lisaa("switch.rele", "off", friendly_name="Radio")
    await talo.aseta({"sammutus": "valitut", "valot": [], "paalla": [{"id": "switch.rele", "kirkkaus": None}]})
    talo.lamput.lisaa("switch.rele", "off", friendly_name="Kiuas")
    await lahto(hass, talo)
    assert talo.lamput.kutsut == [] and rivit(talo) == {"switch.rele": ("paalle", "ei_sallittu", None)}


async def test_tallennettu_kielletty_ei_kaada_muuta_tallennusta(hass, talo):
    """Lista tiukkenee päivityksessä: vanha valinta jää, mutta laite ei saa yhtään komentoa. Uusi kielletty hylätään yhä."""
    talo.lamput.lisaa("switch.rele", "off", friendly_name="Radio"), talo.lamput.lisaa("switch.toinen", "off", friendly_name="Kiuas")
    await talo.aseta({"paalla": [{"id": "switch.rele", "kirkkaus": None}]})
    talo.lamput.lisaa("switch.rele", "off", friendly_name="Kiuas")
    await talo.aseta({"ei_muutu": [B], "tulo": TULO})
    assert talo.k.asetukset["ei_muutu"] == [B] and talo.k.asetukset["paalla"][0]["id"] == "switch.rele"
    with pytest.raises(P.LaiteVirhe, match="laite_ei_sallittu") as v:
        await talo.aseta({"ei_muutu": [B, "switch.toinen"]})
    assert v.value.kohde == "switch.toinen"
    await lahto(hass, talo)
    assert all(x[0] != "switch.rele" for x in talo.lamput.kutsut) and rivit(talo)["switch.rele"] == ("paalle", "ei_sallittu", None)


async def test_paikkakytkin_vain_valoksi_merkittyna(hass, talo):
    """Merkintä on voimassa samassa tallennuksessa, koskee myös ryhmän jäseniä, ja sen poisto estää komennot heti."""
    talo.lamput.lisaa("switch.rele", "on", friendly_name="Ulko-oven valo"), talo.lamput.lisaa("switch.kiuas", "on", friendly_name="Kiuas ja valot")
    talo.lamput.lisaa("light.piha", "on", entity_id=[A, "switch.rele"]), talo.lamput.lisaa("light.sekaisin", "on", entity_id=[A, "switch.kiuas"])
    valitut = lambda *x: {"sammutus": "valitut", "valot": list(x)}
    for x in ("switch.rele", "light.piha"):
        with pytest.raises(P.LaiteVirhe, match="laite_ei_sallittu"):
            await talo.aseta(valitut(x))
    for x in ("switch.kiuas", "light.sekaisin"):             # merkintä ei salli kiuasta
        with pytest.raises(P.LaiteVirhe, match="laite_ei_sallittu"):
            await talo.aseta({**valitut(x), "valoksi": ["switch.kiuas"]})
    assert talo.k.asetukset["valoksi"] == []
    await talo.aseta({**valitut("switch.rele", "light.piha"), "valoksi": ["switch.rele"]})
    await lahto(hass, talo)
    assert talo.lamput.tila("switch.rele")[0] == "off" and rivit(talo)["switch.rele"] == ("pois", "ok", None)
    await tulo(hass, talo)
    talo.lamput.lisaa("switch.rele", "on", friendly_name="Ulko-oven valo")
    await talo.aseta({"valoksi": []})                        # merkintä yksinään: tallennettu valinta ei kaada sitä
    n = len(talo.lamput.kutsut)
    await lahto(hass, talo)
    assert all(x[0] != "switch.rele" for x in talo.lamput.kutsut[n:]) and rivit(talo)["switch.rele"] == ("pois", "ei_sallittu", None)


@pytest.mark.parametrize("nimi,sallittu", [("Kiuas", False), ("Etuoven lukko", False), ("Ulko-oven valo", True), ("Seinävalo", True)])
async def test_valona_naytettavan_kytkimen_oma_nimi_ratkaisee(hass, talo, nimi, sallittu):
    """🔴 Katselmus 29.12.2026: kytkin «Kiuas» oli kielletty, mutta sen valokopio «Kiuas valo» ohjasi samaa relettä. Kopio kelpaa valomerkinnäksi."""
    from homeassistant.helpers import device_registry as dr

    e = MockConfigEntry(domain="testi")
    e.add_to_hass(hass)
    laite = dr.async_get(hass).async_get_or_create(config_entry_id=e.entry_id, identifiers={("testi", "rele")})
    r = er.async_get(hass)
    kytkin = r.async_get_or_create("switch", "testi", "r", config_entry=e, device_id=laite.id, suggested_object_id="rele", original_name=nimi).entity_id
    valo = r.async_get_or_create("light", "switch_as_x", "r", device_id=laite.id, suggested_object_id="rele").entity_id
    talo.lamput.lisaa(valo, "on", friendly_name=nimi + " valo")
    assert talo.laitteet.kielletty(valo) is not sallittu     # kytkimellä ei ole tilaa: nimi rekisteristä
    talo.lamput.lisaa(kytkin, "on", friendly_name=nimi)
    assert talo.laitteet.kielletty(valo) is not sallittu
    talo.lamput.lisaa("light.ryhma", "on", entity_id=[A, valo])
    assert talo.laitteet.kielletty("light.ryhma") is not sallittu
    await talo.aseta({"sammutus": "kaikki"})
    await lahto(hass, talo)
    assert any(x[0] in (valo, "light.ryhma") for x in talo.lamput.kutsut) is sallittu


async def test_kopion_kytkin_luetaan_kopion_asetuksista(hass, talo):
    """Kaksikanavainen rele: valokanavan kopio on sallittu, vaikka toinen kanava on kiuas. Laitteeton kytkin löytyy myös."""
    from homeassistant.helpers import device_registry as dr

    r, laite = er.async_get(hass), None
    e = MockConfigEntry(domain="testi")
    e.add_to_hass(hass)
    laite = dr.async_get(hass).async_get_or_create(config_entry_id=e.entry_id, identifiers={("testi", "kaksi")})

    def kopio(tunnus, nimi, laitteessa, uuid):
        k = r.async_get_or_create("switch", "testi", tunnus, config_entry=e, device_id=laite.id if laitteessa else None, suggested_object_id=tunnus, original_name=nimi)
        m = MockConfigEntry(domain="switch_as_x", options={"entity_id": k.id if uuid else k.entity_id, "target_domain": "light"})
        m.add_to_hass(hass)
        v = r.async_get_or_create("light", "switch_as_x", tunnus, config_entry=m, device_id=k.device_id, suggested_object_id=tunnus).entity_id
        talo.lamput.lisaa(v, "on", friendly_name="Seinävalo")
        return k.entity_id, v

    _, kiuas = kopio("kanava_1", "Kiuas", True, True)
    kytkin, valo = kopio("kanava_2", "Kattovalo", True, False)
    _, irrallinen = kopio("oma", "Kiuas", False, True)
    assert [talo.laitteet.kielletty(x) for x in (kiuas, valo, irrallinen)] == [True, False, True]
    hass.data["klevra_kuorma"] = types.SimpleNamespace(k=types.SimpleNamespace(talteen=lambda: {"kytkin": "switch.oma"}))
    r.async_update_entity("switch.oma", name="Pistorasia")
    assert talo.laitteet.kielletty(irrallinen)               # Klevran oma kuorma
    hass.data.pop("klevra_kuorma")
    assert not talo.laitteet.kielletty(irrallinen) and kytkin
    # 🔴 Katselmus 29.12.2026: kopion kytkin voi olla ryhmä, jonka jäsen on kiuas.
    ryhma, ryhman_valo = kopio("pesutilat", "Pesutilat", False, True)
    for jasen, nimi, kielto in (("switch.sahko", "Kiuas", True), ("switch.sahko", "Ulko-oven valo", False)):
        talo.lamput.lisaa(jasen, "on", friendly_name=nimi), talo.lamput.lisaa("switch.sisempi", "on", entity_id=[jasen])
        for jasenet in ([jasen], ["switch.sisempi"]):
            talo.lamput.lisaa(ryhma, "on", entity_id=jasenet)
            assert talo.laitteet.kielletty(ryhman_valo) is kielto, (nimi, jasenet)


async def test_poissa_oleva_valittu_laite_ei_kaada_tallennusta(hass, talo):
    await talo.aseta({"paalla": [{"id": A, "kirkkaus": 30}]})
    hass.states.async_remove(A)
    await talo.aseta({"ei_muutu": [B]})
    assert talo.k.asetukset["ei_muutu"] == [B]


# ── Kokeile ──

KOE = {"sammutus": "kaikki", "paalla": [{"id": A, "kirkkaus": 30}], "ei_muutu": [C]}


async def test_kokeilu_palauttaa_vain_koskemansa(hass, talo):
    await talo.aseta(KOE)
    await talo.kokeile("lahto")
    await valmis(hass)
    assert talo.lamput.tila(A)[0] == "on" and talo.lamput.tila(B)[0] == "off" and talo.k.tila == "kotona"
    with pytest.raises(P.LaiteVirhe, match="kokeilu_kaynnissa"):
        await talo.kokeile("lahto")
    talo.lamput.lisaa(D, "on", himmentyy=False)               # ihminen sytytti D:n takaisin: käsin
    await talo.laitteet.palauta("palautettu")
    k = talo.kuvaus()["kokeilu"]
    assert k["tila"] == "palautettu" and rivit(talo, "kokeilu") == {A: ("paalle", "ok", "ok"), B: ("pois", "ok", "ok"), D: ("pois", "ok", "kasin")}
    assert talo.lamput.tila(A)[0] == "off" and talo.lamput.tila(B) == ("on", 200) and talo.lamput.tila(C) == ("on", 120)
    assert not any(x[0] == C for x in talo.lamput.kutsut)


async def test_kokeilu_palautuu_ajastimella_ja_uudelleenkaynnistyksen_jalkeen(hass, talo):
    await talo.aseta(KOE)
    await talo.kokeile("lahto")
    await valmis(hass)
    talo.lopeta()                                             # HA sammuu kesken
    hass.states.async_set(B, "unavailable")
    k2 = KotiPoissaHallinta(hass)
    await k2.lataa()
    await k2.laitteet.tick(time.time())
    assert talo.lamput.tila(A)[0] == "on"                     # minuutti ei ole vielä kulunut
    await k2.laitteet.tick(time.time() + 61)
    assert talo.lamput.tila(A)[0] == "off" and k2.kuvaus()["kokeilu"]["tila"] == "kaynnissa" and rivit(k2, "kokeilu")[B][2] == "kesken"
    talo.lamput.lisaa(B, "off")
    await k2.laitteet.tick(time.time() + 91)
    await valmis(hass)
    k2.lopeta()
    assert talo.lamput.tila(B) == ("on", 200) and k2.kuvaus()["kokeilu"]["tila"] == "palautettu"


async def test_kokeilun_tila_on_levylla_ennen_komentoa(hass, talo, hass_storage):
    await talo.aseta(KOE)
    nahty = []
    alkup = talo.laitteet._komento

    async def komento(*a, **k):
        nahty.append(hass_storage["klevra.kotipoissa"]["data"]["laitetila"]["kokeilu"]["tila"])
        return await alkup(*a, **k)

    talo.laitteet._komento = komento
    await talo.kokeile("lahto")
    await valmis(hass)
    assert nahty and set(nahty) == {"kaynnissa"}


async def test_halytys_voittaa_kokeilun(hass, talo):
    await talo.aseta(KOE)
    await talo.kokeile("lahto")
    await valmis(hass)
    n = len(talo.lamput.kutsut)
    hass.data["klevra_paloturva"] = types.SimpleNamespace(p=types.SimpleNamespace(aktiivinen=True, vuodot={}))
    await talo.laitteet.palauta("palautettu")
    assert len(talo.lamput.kutsut) == n and talo.kuvaus()["kokeilu"]["tila"] == "halytys"
    with pytest.raises(P.LaiteVirhe, match="halytys_paalla"):
        await talo.kokeile("lahto")


@pytest.mark.parametrize("uusi", [True, False])
async def test_oikea_lahto_palauttaa_kokeilun_ensin(hass, talo, uusi):
    await talo.lasnaolo("p", "P", "kotona")
    await talo.aseta({"tulo": TULO, **({"sammutus": "kaikki"} if uusi else {})})
    await talo.kokeile("tulo")
    await valmis(hass)
    assert talo.lamput.tila(A)[0] == "on"
    await lahto(hass, talo)
    assert talo.kuvaus()["kokeilu"]["tila"] == "keskeytetty" and rivit(talo, "kokeilu") == {A: ("paalle", "ok", "ok")}
    assert [talo.lamput.tila(x)[0] for x in (A, B, C, D)] == ["off"] * 4


async def test_kokeilu_ei_koske_lampoon_eika_halyttimeen(hass, talo):
    await talo.aseta({**KOE, "termostaatit": ["climate.x"], "lampo_poissa_c": 15, "halytin_poissa": True})
    hass.states.async_set("climate.x", "heat", {"temperature": 21})
    lampo = []
    hass.services.async_register("climate", "set_temperature", lambda c: lampo.append(c))
    await talo.kokeile("lahto")
    await valmis(hass)
    assert lampo == [] and talo.k.tila == "kotona" and talo.k.muistetut == {}


async def test_hallintakanava(hass, talo):
    h = Hallinta.__new__(Hallinta)
    h.hass = hass
    for tiedot, syy in (({"suunta": "lahto"}, "vahvistus_puuttuu"), ({"suunta": "lahto", "vahvistettu": "true"}, "vahvistus_puuttuu"), ({"suunta": "x", "vahvistettu": True}, "asetus_ei_kelpaa"), ({"suunta": "tulo", "vahvistettu": True}, "ei_kokeiltavaa")):
        with pytest.raises(Hylatty, match=syy):
            await h._kotipoissa_kokeile(tiedot)
    talo.lamput.lisaa("switch.rele", "on", friendly_name="Kiuas")
    with pytest.raises(Hylatty, match="laite_ei_sallittu") as v:
        await h._kotipoissa_asetukset({"asetukset": {"ei_muutu": ["switch.rele"]}})
    assert v.value.tiedot == {"kohde": "switch.rele"}
    r = await h._kotipoissa_asetukset({"asetukset": KOE})
    assert r["kotipoissa"]["asetukset"]["paalla"] == KOE["paalla"]
    r = await h._kotipoissa_kokeile({"suunta": "lahto", "vahvistettu": True})
    assert r["kotipoissa"]["kokeilu"]["tila"] == "kaynnissa" and {x["tulos"] for x in r["kotipoissa"]["kokeilu"]["laitteet"]} <= {"kesken", "ok"}
    r = await h._kotipoissa_kokeile_lopeta({})
    assert r["kotipoissa"]["kokeilu"]["tila"] == "keskeytetty" and talo.lamput.tila(B) == ("on", 200)
    await valmis(hass)


async def test_person_ja_zone_eivat_vaikuta(hass, talo):
    await talo.aseta({"sammutus": "kaikki", "tulo": TULO})
    for tila in ("home", "not_home", "home"):
        hass.states.async_set("person.x", tila)
        hass.states.async_set("zone.home", "1" if tila == "home" else "0")
        talo._tick(None)
        await valmis(hass)
    assert talo.lamput.kutsut == [] and talo.k.tila == "kotona"
