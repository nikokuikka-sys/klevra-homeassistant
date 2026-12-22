"""⚡ Arvio- ja johdannaisanturit kuuluvat LÄHDELAITTEELLE (Niko 22.12.2026: kymmeniä nimettömiä «Klevra Home» -laitteita).

Oikealla HA-ytimellä: sama koodi ajetaan CI:n versiolla ja uudemmalla, jossa laite kuuluu vain yhdelle config entrylle."""
import pytest
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry, mock_restore_cache_with_extra_data

from custom_components.klevra import binary_sensor as B
from custom_components.klevra import laiteliitos as L
from custom_components.klevra import sensor as S


_ALUSTAT = []


@pytest.fixture(autouse=True)
async def _pura_alustat(hass):
    yield
    while _ALUSTAT:
        await _ALUSTAT.pop().async_reset()     # ajastimet pois


async def _alusta(hass, entry, alusta, moduuli):
    """Ajaa lisäosan alustan async_setup_entryn oikean EntityPlatformin läpi (ilman siltaa ja palvelinta)."""
    from datetime import timedelta
    import logging

    from homeassistant.helpers import entity_platform

    ep = entity_platform.EntityPlatform(hass=hass, logger=logging.getLogger("t"), domain=alusta, platform_name="klevra",
                                        platform=moduuli, scan_interval=timedelta(seconds=30), entity_namespace=None)
    assert await ep.async_setup_entry(entry)
    _ALUSTAT.append(ep)
    await hass.async_block_till_done()
    return ep


def _lahde(hass, nimi="Pöytävalaisin", tunnus="l1", domain="light"):
    muu = MockConfigEntry(domain="hue")
    muu.add_to_hass(hass)
    laite = dr.async_get(hass).async_get_or_create(config_entry_id=muu.entry_id, identifiers={("hue", tunnus)}, name=nimi)
    e = er.async_get(hass).async_get_or_create(domain, "hue", tunnus, config_entry=muu, device_id=laite.id,
                                               suggested_object_id=tunnus, original_name=nimi)
    hass.states.async_set(e.entity_id, "on", {"friendly_name": nimi})
    return e.entity_id, laite


def _merkinta(hass, **optiot):
    entry = MockConfigEntry(domain="klevra", title="Klevra Home", options=optiot)
    entry.add_to_hass(hass)
    return entry


def _omat_laitteet(hass, entry):
    """Nimettömät laitteet lisäosan merkinnällä. Vanhassa HA:ssa lähdelaite on jaettu (nimellinen), eikä se ole vika."""
    return [d for d in dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id) if d.name in (None, "Klevra Home")]     # uudempi HA antaa nimettömälle laitteelle merkinnän otsikon


def _anturi(hass, unique_id, alusta="sensor"):
    eid = er.async_get(hass).async_get_entity_id(alusta, "klevra", unique_id)
    return er.async_get(hass).async_get(eid) if eid else None


async def test_arvio_kuuluu_lahdelaitteelle_eika_luo_nimetonta_laitetta(hass):
    eid, laite = _lahde(hass)
    entry = _merkinta(hass, tehot={eid: 40}, liitetyt={eid: [{"nimi": "Televisio", "teho_w": 155}]})
    await _alusta(hass, entry, "sensor", S)
    for u in (f"klevra_arvioitu_teho_{eid}", f"klevra_arvioitu_energia_{eid}"):
        assert _anturi(hass, u).device_id == laite.id
    assert _omat_laitteet(hass, entry) == []
    assert dr.async_get(hass).async_get(laite.id).name == "Pöytävalaisin"


async def test_puuttuvalle_lahteelle_ei_anturia_ennen_kuin_lahde_ilmestyy(hass):
    entry = _merkinta(hass, tehot={"light.poissa": 40})
    await _alusta(hass, entry, "sensor", S)
    assert _anturi(hass, "klevra_arvioitu_teho_light.poissa") is None and _omat_laitteet(hass, entry) == []
    hass.states.async_set("light.poissa", "on", {"friendly_name": "Myöhäinen valo"})
    await hass.async_block_till_done()
    assert _anturi(hass, "klevra_arvioitu_teho_light.poissa") is not None
    assert hass.states.get(_anturi(hass, "klevra_arvioitu_teho_light.poissa").entity_id).name == "Myöhäinen valo arvioitu teho"


async def test_paivitys_siirtaa_anturit_tyhjasta_laitteesta_ja_energia_sailyy(hass):
    """Vanha tapa (device_info = lähteen tunnisteet) tehtiin jo: rekisterissä anturi omassa nimettömässä laitteessa."""
    from homeassistant.core import State

    eid, laite = _lahde(hass)
    entry = _merkinta(hass, tehot={eid: 40})
    haamu = dr.async_get(hass).async_get_or_create(config_entry_id=entry.entry_id, identifiers={("klevra", "haamu")})
    vanha = er.async_get(hass).async_get_or_create("sensor", "klevra", f"klevra_arvioitu_energia_{eid}", config_entry=entry,
                                                   device_id=haamu.id, suggested_object_id="vanha_energia")
    mock_restore_cache_with_extra_data(hass, ((State(vanha.entity_id, "12.5"), {"native_value": 12.5, "native_unit_of_measurement": "kWh"}),))
    await _alusta(hass, entry, "sensor", S)
    uusi = _anturi(hass, f"klevra_arvioitu_energia_{eid}")
    assert (uusi.entity_id, uusi.device_id) == (vanha.entity_id, laite.id)
    assert float(hass.states.get(uusi.entity_id).state) == pytest.approx(12.5, abs=0.01)


@pytest.mark.skipif(L._ha_funktio() is None, reason="vanhassa HA:ssa nimettömiä laitteita ei synny")
async def test_puuttuvan_lahteen_vanha_anturi_irrotetaan_tyhjasta_laitteesta_muttei_poisteta(hass):
    entry = _merkinta(hass, tehot={"light.poissa": 40})
    haamu = dr.async_get(hass).async_get_or_create(config_entry_id=entry.entry_id, identifiers={("klevra", "haamu")})
    vanha = er.async_get(hass).async_get_or_create("sensor", "klevra", "klevra_arvioitu_energia_light.poissa", config_entry=entry,
                                                   device_id=haamu.id)
    await _alusta(hass, entry, "sensor", S)
    nyt = er.async_get(hass).async_get(vanha.entity_id)
    assert nyt is not None and nyt.device_id is None
    assert dr.async_get(hass).async_get(haamu.id) is not None     # laitetta ei poisteta automaattisesti


@pytest.mark.skipif(L._ha_funktio() is None, reason="vanhassa HA:ssa nimettömiä laitteita ei synny")
async def test_laitteeton_lahde_ei_jata_anturia_tyhjaan_laitteeseen(hass):
    hass.states.async_set("switch.yaml", "on", {"friendly_name": "Vanha kytkin"})
    entry = _merkinta(hass, tehot={"switch.yaml": 40})
    haamu = dr.async_get(hass).async_get_or_create(config_entry_id=entry.entry_id, identifiers={("klevra", "haamu")})
    vanha = er.async_get(hass).async_get_or_create("sensor", "klevra", "klevra_arvioitu_teho_switch.yaml", config_entry=entry,
                                                   device_id=haamu.id)
    await _alusta(hass, entry, "sensor", S)
    assert er.async_get(hass).async_get(vanha.entity_id).device_id is None


async def test_paristo_ja_vuoto_lahdelaitteelle(hass):
    muu = MockConfigEntry(domain="lksystems")
    muu.add_to_hass(hass)
    laite = dr.async_get(hass).async_get_or_create(config_entry_id=muu.entry_id, identifiers={("lksystems", "c1")}, name="CubicDetector")
    rek = er.async_get(hass)
    for uid, obj in (("LkUid_currentBattery_c1", "paristo_mv"), ("LkUid_leak.leakState_c1", "vuototila")):
        e = rek.async_get_or_create("sensor", "lksystems", uid, config_entry=muu, device_id=laite.id, suggested_object_id=obj)
        hass.states.async_set(e.entity_id, "3000")
    entry = _merkinta(hass)
    await _alusta(hass, entry, "sensor", S)
    await _alusta(hass, entry, "binary_sensor", B)
    omat = er.async_entries_for_config_entry(rek, entry.entry_id)
    assert omat and all(e.device_id == laite.id for e in omat), [(e.entity_id, e.device_id) for e in omat]
    assert _omat_laitteet(hass, entry) == []
