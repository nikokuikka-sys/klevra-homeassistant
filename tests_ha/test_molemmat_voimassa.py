"""Kaksi voimassa olevaa tunnusta samassa HA:ssa (sama koti tai eri kodit): vain yksi silta ohjaa, sama joka käynnistyksessä."""
import asyncio
from datetime import datetime, timedelta, timezone

import pytest
from conftest import KOLMAS, PUH, UUSI, YKSI, elavat
from homeassistant.config_entries import ConfigEntryDisabler
from homeassistant.const import EVENT_HOMEASSISTANT_STARTED
from homeassistant.core import CoreState
from pytest_homeassistant_custom_component.common import MockConfigEntry
from test_kaksi_merkintaa import korjaukset, merkinta, tausta

import custom_components.klevra.yksimerkinta as Y

T0 = datetime(2026, 12, 1, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def _nopea(monkeypatch):
    monkeypatch.setattr(Y, "VAIHTO_S", 0)


async def kaksi(hass, uusin_ensin=False, tila=CoreState.not_running):
    """UUSI on myöhemmin luotu merkintä, KOLMAS vanhempi; käynnistysjärjestys vaihtelee."""
    v = [(KOLMAS, T0), (UUSI, T0 + timedelta(days=5))]
    es = {}
    for t, c in (reversed(v) if uusin_ensin else v):
        es[t] = merkinta(hass, t)
        object.__setattr__(es[t], "created_at", c)
    # Kuten oikea käynnistys: merkinnät ladataan ennen kuin HA on käynnissä, sitten homeassistant_started.
    hass.set_state(tila)
    await hass.config_entries.async_setup(next(iter(es.values())).entry_id)
    await tausta(hass)
    hass.set_state(CoreState.running)
    hass.bus.async_fire(EVENT_HOMEASSISTANT_STARTED)
    await tausta(hass)
    return es


@pytest.mark.parametrize("uusin_ensin", [False, True])
@pytest.mark.parametrize("tila", [CoreState.not_running, CoreState.starting])
async def test_vain_uusin_ohjaa(hass, palvelin, koti, uusin_ensin, tila):
    es = await kaksi(hass, uusin_ensin, tila)
    assert elavat(hass) == YKSI
    assert set(palvelin.havainnot) == {UUSI}                  # lepäävä ei koskaan ota vastaan komentoja
    s = hass.data["klevra"]
    assert [s[es[t].entry_id].tunnus_kelpaa for t in (UUSI, KOLMAS)] == [True, True]
    assert Y.aktiiviset_sillat(hass) == [s[es[UUSI].entry_id]]
    for silta in s.values():
        await silta.laheta_heti([PUH])
        await silta.laheta_ilmoitukset_heti()
    assert set(palvelin.havainnot) == {UUSI}
    # ilmoitus kertoo, kumpi ei ole käytössä; mitään ei poisteta
    k = korjaukset(hass)
    assert list(k) == [f"kaksoismerkinta_{es[KOLMAS].entry_id}"]
    assert next(iter(k.values())).translation_key == "kaksoismerkinta_lepaa"
    assert es[KOLMAS].title == "Klevra Home (ei käytössä)" and es[UUSI].title == "Klevra Home"
    assert len(hass.config_entries.async_entries("klevra")) == 2


async def test_komento_ajetaan_vain_aktiiviselta(hass, palvelin, koti):
    palvelin.komennot = {t: [{"palvelu": "fan.turn_on", "entiteetti": PUH, "tiedot": {}}] for t in (UUSI, KOLMAS)}
    await kaksi(hass)
    assert KOLMAS in palvelin.komennot and UUSI not in palvelin.komennot


@pytest.mark.parametrize("tapa", ["poisto", "kaytosta", "401"])
async def test_lepaava_ottaa_vastuun(hass, palvelin, koti, tapa):
    es = await kaksi(hass)
    if tapa == "poisto":
        await hass.config_entries.async_remove(es[UUSI].entry_id)
    elif tapa == "kaytosta":
        await hass.config_entries.async_set_disabled_by(es[UUSI].entry_id, ConfigEntryDisabler.USER)
    else:
        hass.data["klevra"][es[UUSI].entry_id].merkitse_tunnus(False)
    await tausta(hass)
    await asyncio.sleep(0.01)
    await tausta(hass)
    assert palvelin.havainnot[-1] == KOLMAS and elavat(hass) == YKSI
    assert es[KOLMAS].title == "Klevra Home"
    k = korjaukset(hass)
    assert [i.translation_key for i in k.values()] == (["kaksoismerkinta"] if tapa == "401" else [])


@pytest.mark.parametrize("tila", [500, "verkko"])
async def test_verkkovirhe_ei_vaihda_aktiivista(hass, palvelin, koti, tila):
    palvelin.tilat[UUSI] = tila
    es = await kaksi(hass)
    assert set(palvelin.havainnot) == {UUSI}
    assert hass.data["klevra"][es[UUSI].entry_id].tunnus_kelpaa is None


async def test_uudelleenlataus_ei_vaihda_aktiivista(hass, palvelin, koti, monkeypatch):
    monkeypatch.setattr(Y, "VAIHTO_S", 5)
    es = await kaksi(hass)
    await hass.config_entries.async_reload(es[UUSI].entry_id)
    await tausta(hass)
    assert set(palvelin.havainnot) == {UUSI} and Y.aktiiviset_sillat(hass)[0].entry is es[UUSI]


async def test_vanha_ha_ilman_luontiaikaa(hass, palvelin, koti):
    """HA 2024.4 (hacs.json) ei tunne created_at-kenttää: järjestys entry_id:stä, joka on aikajärjestyksessä."""
    import types

    a, b = (types.SimpleNamespace(entry_id=i) for i in ("01A", "01B"))
    assert Y.ikajarjestys(b) > Y.ikajarjestys(a)


async def test_palohalytys_lahtee_vain_aktiivisesta(hass, palvelin, koti):
    """Lepäävä ei saa viedä ilmoitusta: se lähtisi väärään kotiin ja poistuisi jonosta."""
    es = await kaksi(hass)
    s, pt = hass.data["klevra"], hass.data["klevra_paloturva"]
    pt.ilmoitukset = [{"laji": "palo", "id": 1}]
    await s[es[KOLMAS].entry_id].laheta_ilmoitukset_heti()
    assert KOLMAS not in palvelin.havainnot and len(pt.ilmoitukset) == 1
    await s[es[UUSI].entry_id].laheta_ilmoitukset_heti()
    assert pt.ilmoitukset == []


@pytest.mark.parametrize("tila", [500, 403, "verkko"])
async def test_vain_401_hylkaa_lepaavan(hass, palvelin, koti, tila):
    palvelin.tilat[KOLMAS] = tila
    es = await kaksi(hass)
    assert KOLMAS in palvelin.kutsut
    assert hass.data["klevra"][es[KOLMAS].entry_id].tunnus_kelpaa is None and korjaukset(hass) == {}


async def test_paivitysilmoitus_aktiiviselta_vaikka_lepaava_on_ensin(hass, palvelin, koti, monkeypatch):
    es = await kaksi(hass)
    assert next(iter(hass.data["klevra"])) == es[KOLMAS].entry_id      # lepäävä on ensimmäinen
    kutsutut = []

    async def heti(self):
        kutsutut.append(self.entry)

    monkeypatch.setattr("custom_components.klevra.Klevrasilta.laheta_ilmoitukset_heti", heti)
    auto = hass.data["klevra_autopaivitys"]
    auto._kaynnistyy({"nimi": "Core", "uusi": "1"})
    await tausta(hass)
    assert kutsutut == [es[UUSI]]


async def test_nimen_paate_ei_nimea_laitteita_ja_poistuu(hass, palvelin, koti):
    """Viimeksi lisätty saa 401 → «(vanha tunnus)». Entiteetit ja laitteet ennallaan; pääte poistuu, kun tunnus taas kelpaa."""
    from homeassistant.helpers import device_registry as dr, entity_registry as er

    def nimet():
        e = {x.entity_id: (x.unique_id, x.name, x.original_name, x.device_id) for x in er.async_get(hass).entities.values()}
        d = {x.id: (x.name, x.name_by_user) for m in hass.config_entries.async_entries()
             for x in dr.async_entries_for_config_entry(dr.async_get(hass), m.entry_id)}
        return e, d, {t.entity_id: t.attributes.get("friendly_name") for t in hass.states.async_all()}

    # Oikea lähdelaite: nimetön, kuten HA:n sivulla nähdyt.
    muu = MockConfigEntry(domain="shelly", title="Shelly-koti")
    muu.add_to_hass(hass)
    laite = dr.async_get(hass).async_get_or_create(config_entry_id=muu.entry_id, identifiers={("shelly", "x1")})
    er.async_get(hass).async_get_or_create("light", "shelly", "x1", suggested_object_id="a", config_entry=muu, device_id=laite.id)
    hass.states.async_set("light.a", "on", {"friendly_name": "Lamppu"})
    es = {}
    hass.set_state(CoreState.not_running)
    for t, c in ((KOLMAS, T0), (UUSI, T0 + timedelta(days=5))):
        es[t] = merkinta(hass, t, options={"tehot": {"light.a": 9}} if t == UUSI else {})
        object.__setattr__(es[t], "created_at", c)
    await hass.config_entries.async_setup(es[KOLMAS].entry_id)
    await tausta(hass)
    hass.set_state(CoreState.running)
    ennen = nimet()
    # valo + 2 arviota. HA 2026.10 antaa arvioille oman Klevra-laitteen, vanhempi HA lähdelaitteen.
    assert laite.id in ennen[1] and sum("_arvioitu_" in x for x in ennen[0]) == 2, sorted(ennen[0])
    s = hass.data["klevra"][es[UUSI].entry_id]
    palvelin.tilat[UUSI] = 401
    s.merkitse_tunnus(False)
    await tausta(hass)
    assert es[UUSI].title == "Klevra Home (vanha tunnus)" and nimet() == ennen
    await hass.config_entries.async_reload(es[UUSI].entry_id)      # nimi myös uudelleenlatauksen jälkeen
    await tausta(hass)
    assert nimet() == ennen
    palvelin.tilat[UUSI] = 200
    hass.data["klevra"][es[UUSI].entry_id].merkitse_tunnus(True)
    await tausta(hass)
    assert es[UUSI].title == "Klevra Home" and nimet() == ennen


async def test_sama_tunnus_molemmissa_ja_kierto(hass, palvelin, koti, hass_storage):
    """Palvelin antaa kodille aina saman tunnuksen ja voi kierrättää sen. Aktiivinen saa uuden; uuden ensimmäinen käyttö katkaisee
    vanhan (kotiSilta.katkaiseKorvatut), joten lepäävä saa 401 ja jää lepäämään. Sama myös uudelleenkäynnistyksen jälkeen."""
    es = [merkinta(hass, UUSI), merkinta(hass, UUSI)]
    for i, e in enumerate(es):
        object.__setattr__(e, "created_at", T0 + timedelta(days=i))
    vanha, uusin = es
    alkup = palvelin._kutsu
    palvelin.tilat[KOLMAS] = 200

    async def kutsu(headers):
        t = next(iter(headers.values()))
        if t == KOLMAS:
            palvelin.tilat[UUSI] = 401
        return await alkup(headers)

    palvelin._kutsu = kutsu
    hass.set_state(CoreState.not_running)
    await hass.config_entries.async_setup(vanha.entry_id)
    await tausta(hass)
    hass.set_state(CoreState.running)
    s = hass.data["klevra"]
    assert [s[e.entry_id].tunnus_kelpaa for e in es] == [True, True]
    for _ in range(200):                                       # kuva pakataan säikeessä: odotetaan ehtoa, ei ajoitusta
        if len(palvelin.havainnot) >= 2:
            break
        await asyncio.sleep(0.01)
    await tausta(hass)
    assert palvelin.havainnot == [UUSI, UUSI]                  # aktiivisen kysely ja koko kuva; lepäävä (sama tunnus) ei lähetä mitään

    palvelin.kierto = KOLMAS                                   # seuraava vastaus tarjoaa uuden tunnuksen
    await s[uusin.entry_id].laheta_heti([PUH])
    await tausta(hass)
    assert uusin.data["tunnus"] == KOLMAS and vanha.data["tunnus"] == UUSI
    await s[uusin.entry_id].laheta_heti([PUH])                 # uuden ensimmäinen käyttö katkaisee vanhan
    assert palvelin.tilat[UUSI] == 401
    n = len(palvelin.havainnot)
    Y.heraa(hass)                                              # lepäävän seuraava tarkistus
    await tausta(hass)
    await asyncio.sleep(0.01)
    await tausta(hass)
    assert [s[e.entry_id].tunnus_kelpaa for e in es] == [False, True]
    assert UUSI not in palvelin.havainnot[n:] and Y.aktiiviset_sillat(hass) == [s[uusin.entry_id]]
    assert [i.translation_key for i in korjaukset(hass).values()] == ["kaksoismerkinta"]

    for e in es:                                               # uudelleenkäynnistys
        await hass.config_entries.async_unload(e.entry_id)
    n = len(palvelin.havainnot)
    hass.set_state(CoreState.not_running)
    for e in es:
        await hass.config_entries.async_setup(e.entry_id)
    await tausta(hass)
    hass.set_state(CoreState.running)
    assert set(palvelin.havainnot[n:]) == {KOLMAS} and [s[e.entry_id].tunnus_kelpaa for e in es] == [False, True]
    assert elavat(hass) == YKSI
