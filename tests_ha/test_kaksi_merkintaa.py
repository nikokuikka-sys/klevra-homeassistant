"""Kaksi Klevra-merkintää samassa Home Assistantissa (Home 1 22.12.2026). Yhteiset hallinnat ovat HA-kohtaisia: ne luodaan kerran,
401-merkintä lepää, eikä yhden merkinnän poisto vie toisen käyttämiä. Mitään merkintää ei poisteta automaattisesti."""
import logging

import pytest
from conftest import KOLMAS, KOS, NOLLA, PUH, UUSI, VANHA, YKSI, elavat
from homeassistant.config_entries import ConfigEntryState
from homeassistant.helpers import entity_registry as er, issue_registry as ir
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed

SEL, HAL = "select.klevra_kotona_poissa", "alarm_control_panel.klevra_halytin"


def merkinta(hass, tunnus, **k):
    e = MockConfigEntry(domain="klevra", title="Klevra Home", unique_id=tunnus[:16],
                        data={"tunnus": tunnus, "palvelin": "https://x.invalid"}, **k)
    e.add_to_hass(hass)
    return e


async def kaynnista(hass, *tunnukset):
    es = [merkinta(hass, t) for t in tunnukset]
    await hass.config_entries.async_setup(es[0].entry_id)
    await hass.async_block_till_done()
    assert all(e.state is ConfigEntryState.LOADED for e in es)
    return es


async def kulje(hass, freezer, minuutteja, kosteus=None):
    for m in range(minuutteja):
        freezer.tick(60)
        async_fire_time_changed(hass, dt_util.utcnow())
        if kosteus is not None:
            hass.states.async_set(KOS, str(kosteus(m)), {"device_class": "humidity"})
        await hass.async_block_till_done()


async def tausta(hass):
    """Sillan silmukka on taustatehtävä: anna sen käsitellä ensimmäinen vastaus."""
    import asyncio

    for _ in range(10):
        await asyncio.sleep(0)
    await hass.async_block_till_done()


# ── 1. Hallinnat kerran per HA ──────────────────────────────────────────────

@pytest.mark.parametrize("tunnukset", [(UUSI,), (VANHA, UUSI), (UUSI, VANHA), (UUSI, KOLMAS)])
async def test_hallinnat_kerran(hass, palvelin, koti, tunnukset):
    await kaynnista(hass, *tunnukset)
    assert elavat(hass) == YKSI


async def test_uudelleenlataus_ei_jata_orpoja(hass, palvelin, koti):
    """Myös yhdellä merkinnällä: kuormanhallinta jäi ennen ajamaan jokaisen uudelleenlatauksen jälkeen."""
    e, = await kaynnista(hass, UUSI)
    for _ in range(2):
        await hass.config_entries.async_reload(e.entry_id)
        await hass.async_block_till_done()
    assert elavat(hass) == YKSI
    await hass.config_entries.async_unload(e.entry_id)
    assert elavat(hass) == NOLLA


async def test_toinen_merkinta_ei_tuota_tuplia(hass, palvelin, koti, caplog):
    await kaynnista(hass, VANHA, UUSI)
    assert "does not generate unique IDs" not in caplog.text
    assert hass.states.get(SEL) and hass.states.get(HAL)


@pytest.mark.parametrize("poistettava", [0, 1])
async def test_poisto_ei_vie_toisen_hallintoja(hass, palvelin, koti, poistettava):
    es = await kaynnista(hass, VANHA, UUSI)
    jaa = es[1 - poistettava]
    er.async_get(hass).async_update_entity(SEL, name="Oma nimi")
    await hass.config_entries.async_remove(es[poistettava].entry_id)
    await hass.async_block_till_done()
    assert elavat(hass) == YKSI
    for avain in ("klevra_puhaltimet", "klevra_paloturva", "klevra_kuorma", "klevra_halytin", "klevra_kotipoissa", "klevra_paikka_tila"):
        assert avain in hass.data, avain
    # entiteetit (ja käyttäjän antama nimi) siirtyvät jäljelle jäävälle merkinnälle
    r = er.async_get(hass).async_get(SEL)
    assert r is not None and r.config_entry_id == jaa.entry_id and r.name == "Oma nimi"
    assert hass.states.get(SEL).state != "unavailable" and hass.states.get(HAL).state != "unavailable"
    await hass.config_entries.async_unload(jaa.entry_id)
    assert elavat(hass) == NOLLA


async def test_ei_omistajan_poisto_ei_keskeyta_hallintoja(hass, palvelin, koti):
    es = await kaynnista(hass, UUSI, VANHA)
    ennen = {k: hass.data[k] for k in ("klevra_puhaltimet", "klevra_paloturva", "klevra_halytin", "klevra_kuorma")}
    await hass.config_entries.async_remove(es[1].entry_id)
    await hass.async_block_till_done()
    assert all(hass.data[k] is v for k, v in ennen.items())


async def test_portin_8123_valitys_jaa_kayntiin(hass, palvelin, koti, monkeypatch):
    from custom_components.klevra import portti8123

    loki = []

    async def kaynnista_p(_h):
        loki.append("kay")
        return "kaynnissa"

    async def pysayta_p(_h):
        loki.append("seis")

    monkeypatch.setattr(portti8123, "kaynnista", kaynnista_p)
    monkeypatch.setattr(portti8123, "pysayta", pysayta_p)
    es = await kaynnista(hass, VANHA, UUSI)
    assert loki == ["kay"]
    await hass.config_entries.async_remove(es[0].entry_id)      # omistaja pois: uusi omistaja käynnistää
    await hass.async_block_till_done()
    assert loki == ["kay", "seis", "kay"]
    await hass.config_entries.async_unload(es[1].entry_id)
    await hass.async_block_till_done()
    assert loki[-1] == "seis"


async def test_molempien_samanaikainen_purku(hass, palvelin, koti):
    import asyncio

    es = await kaynnista(hass, VANHA, UUSI)
    await asyncio.gather(*(hass.config_entries.async_unload(e.entry_id) for e in es), return_exceptions=True)
    await hass.async_block_till_done()
    for e in es:
        if e.state is ConfigEntryState.LOADED:
            await hass.config_entries.async_unload(e.entry_id)
    assert elavat(hass) == NOLLA


async def test_omistajan_kaatuessa_toinen_saa_hallinnat(hass, palvelin, koti, monkeypatch):
    from custom_components.klevra.halytin import HalytinHallinta

    alkup, kerrat = HalytinHallinta.lataa, []

    async def kaatuu_kerran(self):
        kerrat.append(1)
        if len(kerrat) == 1:
            raise RuntimeError("testi")
        await alkup(self)

    monkeypatch.setattr(HalytinHallinta, "lataa", kaatuu_kerran)
    es = [merkinta(hass, VANHA), merkinta(hass, UUSI)]
    await hass.config_entries.async_setup(es[0].entry_id)
    await hass.async_block_till_done()
    assert [e.state for e in es] == [ConfigEntryState.SETUP_ERROR, ConfigEntryState.LOADED]
    assert elavat(hass) == YKSI and hass.states.get(SEL)


async def test_kaynnistyksen_kaatuminen_ei_jata_orpoja(hass, palvelin, koti, monkeypatch):
    from custom_components.klevra.puhallin import OppivatPuhaltimet

    async def kaatuu(self):
        raise RuntimeError("testi")

    monkeypatch.setattr(OppivatPuhaltimet, "lataa", kaatuu)
    e = merkinta(hass, UUSI)
    await hass.config_entries.async_setup(e.entry_id)
    await hass.async_block_till_done()
    assert e.state is ConfigEntryState.SETUP_ERROR
    assert elavat(hass) == NOLLA and not hass.data["klevra"]


# ── Puhallin: orpo ei ohjaa (simulaation kolme tapausta) ────────────────────

@pytest.mark.parametrize("tapaus", ["palotauko", "poistettu", "tauko_muutettu"])
async def test_puhallin_noudattaa_nykyista_tilaa(hass, palvelin, koti, freezer, tapaus):
    freezer.move_to("2026-12-22 10:00:00+00:00")
    await kaynnista(hass, VANHA, UUSI)
    p = hass.data["klevra_puhaltimet"]
    await kulje(hass, freezer, 180, lambda m: 40 + (m % 3) * .2)
    if tapaus == "palotauko":
        await p.aseta_palotauko(True)
    elif tapaus == "poistettu":
        await p.poista("kylpy")
    else:
        a = {**p.data["kylpy"]["asetukset"], "tauko_min": 240}
        await p.aseta({"id": "kylpy", "nimi": "Kylpy", "puhallin": PUH, "kosteus": KOS, "asetukset": a})
        await kulje(hass, freezer, 10, lambda m: 45 + m * 4)
        assert [s for _t, s in koti] == ["turn_on"]        # suihku käynnistää
        hass.states.async_set(PUH, "off")                  # asukas sammuttaa
        await hass.async_block_till_done()   # tilamuutos välitetään vasta seuraavalla kierroksella (call_soon)
        await kulje(hass, freezer, 90, lambda m: max(41, 80 - m))
    n = len(koti)
    # Tauon aikana nousu jää alle TAUKO_NOUSUn (10 %-yks.): uusi suihku saa katkaista tauon (#285), pienempi nousu ei.
    await kulje(hass, freezer, 15, lambda m: min(50, 41 + m * 4) if tapaus == "tauko_muutettu" else 41 + m * 4)
    assert koti[n:] == []


@pytest.mark.parametrize("tauko, katto, kaynnistyy", [(60, 50, 1), (240, 50, 0), (240, 101, 1)])
async def test_tauon_vertailu(hass, palvelin, koti, freezer, tauko, katto, kaynnistyy):
    """Vertailu edelliseen: vanhalla 60 min tauolla (orvon asetus) sama pieni nousu käynnistää, pidennetyllä 240 min ei. Uusi suihku
    katkaisee tauon, ja kahdesta merkinnästä huolimatta komento lähtee kerran."""
    freezer.move_to("2026-12-22 10:00:00+00:00")
    await kaynnista(hass, VANHA, UUSI)
    p = hass.data["klevra_puhaltimet"]
    await kulje(hass, freezer, 180, lambda m: 40 + (m % 3) * .2)
    a = {**p.data["kylpy"]["asetukset"], "tauko_min": tauko}
    await p.aseta({"id": "kylpy", "nimi": "Kylpy", "puhallin": PUH, "kosteus": KOS, "asetukset": a})
    await kulje(hass, freezer, 10, lambda m: 45 + m * 4)
    hass.states.async_set(PUH, "off")
    await hass.async_block_till_done()   # tilamuutos välitetään vasta seuraavalla kierroksella (call_soon)
    await kulje(hass, freezer, 90, lambda m: max(41, 80 - m))
    n = len(koti)
    await kulje(hass, freezer, 15, lambda m: min(katto, 41 + m * 4))
    assert [s for _t, s in koti[n:]] == ["turn_on"] * kaynnistyy


# ── 3–4. 401-merkintä lepää, ilmoitus, tunnus_kelpaa ────────────────────────

def korjaukset(hass):
    return {k[1]: v for k, v in ir.async_get(hass).issues.items() if k[0] == "klevra"}


async def test_tunnus_kelpaa(hass, palvelin, koti, monkeypatch):
    import custom_components.klevra as K

    s = K.Klevrasilta(hass, UUSI, "https://x.invalid", [])
    assert s.tunnus_kelpaa is None
    es = await kaynnista(hass, VANHA, UUSI)
    await tausta(hass)
    assert [hass.data["klevra"][e.entry_id].tunnus_kelpaa for e in es] == [False, True]


async def test_palvelinvirhe_ei_muuta_tunnuksen_tilaa(hass, palvelin, koti):
    palvelin.tilat[UUSI] = 500
    e, = await kaynnista(hass, UUSI)
    await tausta(hass)
    assert hass.data["klevra"][e.entry_id].tunnus_kelpaa is None


async def test_401_merkinta_lepaa_ja_ilmoitus(hass, palvelin, koti, caplog):
    es = await kaynnista(hass, VANHA, UUSI)
    await tausta(hass)
    n = palvelin.kutsut.count(VANHA)
    await hass.data["klevra"][es[0].entry_id].laheta_heti([PUH])
    assert palvelin.kutsut.count(VANHA) == n                 # ei lähetä tilamuutoksia
    k = korjaukset(hass)
    assert list(k) == [f"kaksoismerkinta_{es[0].entry_id}"]
    i = k[f"kaksoismerkinta_{es[0].entry_id}"]
    assert i.translation_key == "kaksoismerkinta" and i.translation_placeholders == {"nimi": es[0].title}
    assert es[0].title != es[1].title == "Klevra Home"       # käyttäjä tunnistaa, kumpi on vanha
    assert len(hass.config_entries.async_entries("klevra")) == 2      # 🔴 mitään ei poisteta
    assert es[0].state is ConfigEntryState.LOADED
    for t in (VANHA, UUSI):
        assert t not in caplog.text and t[:16] not in str(k)
    # käyttäjä poistaa vanhan → ilmoitus lähtee
    await hass.config_entries.async_remove(es[0].entry_id)
    await hass.async_block_till_done()
    assert korjaukset(hass) == {}


async def test_ainoa_401_merkinta_ei_ole_kaksoiskappale(hass, palvelin, koti):
    """Paikalliset hallinnat (paloturva) jatkavat, vaikka ainoan merkinnän tunnus ei kelpaisi."""
    e, = await kaynnista(hass, VANHA)
    await tausta(hass)
    assert korjaukset(hass) == {} and e.title == "Klevra Home" and elavat(hass) == YKSI


async def test_tunnus_kelpaa_taas(hass, palvelin, koti):

    es = await kaynnista(hass, VANHA, UUSI)
    await tausta(hass)
    s = hass.data["klevra"][es[0].entry_id]
    ennen = s
    palvelin.tilat[VANHA] = 200
    s.merkitse_tunnus(True)
    await tausta(hass)
    # nyt molemmat toimivat: vanhempi lepää, ja ilmoitus kertoo sen
    assert [i.translation_key for i in korjaukset(hass).values()] == ["kaksoismerkinta_lepaa"] and es[0].title == "Klevra Home (ei käytössä)"
    assert hass.data["klevra"][es[0].entry_id] is ennen      # nimen vaihto ei lataa siltaa uudelleen
    assert s.ohita_uudelleenlataus is False
