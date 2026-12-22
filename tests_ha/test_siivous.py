"""🧹 Tyhjien laitteiden siivous oikealla HA-ytimellä: mikä poistetaan ja ennen kaikkea mikä EI."""
import pytest
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.klevra import siivous as S


def _koti(hass):
    merkinnat = [MockConfigEntry(domain="klevra", title="Klevra Home") for _ in range(2)]
    muu = MockConfigEntry(domain="shelly")
    for e in (*merkinnat, muu):
        e.add_to_hass(hass)
    rek, ent = dr.async_get(hass), er.async_get(hass)

    def laite(entry, tunnus, **k):
        return rek.async_get_or_create(config_entry_id=entry.entry_id, identifiers={tunnus}, **k)

    tyhja1 = laite(merkinnat[0], ("shelly", "t1"))
    tyhja2 = laite(merkinnat[1], ("shelly", "t2"), name="Lamppu")
    anturillinen = laite(merkinnat[0], ("shelly", "a"))
    ent.async_get_or_create("sensor", "klevra", "u1", config_entry=merkinnat[0], device_id=anturillinen.id)
    pois = laite(merkinnat[0], ("shelly", "p"))
    ent.async_get_or_create("sensor", "klevra", "u2", config_entry=merkinnat[0], device_id=pois.id,
                            disabled_by=er.RegistryEntryDisabler.USER)
    oma = laite(merkinnat[0], ("klevra", "keskus"))
    emo = laite(merkinnat[0], ("shelly", "e"))
    lapsi = laite(muu, ("shelly", "l"))
    rek.async_update_device(lapsi.id, via_device_id=emo.id)
    vieras = laite(muu, ("shelly", "v"))
    jaa = {d.id for d in (anturillinen, pois, oma, emo, lapsi, vieras)}
    return rek, {tyhja1.id, tyhja2.id}, jaa


async def test_vain_tyhjat_omat_laitteet(hass):
    _rek, tyhjat, _jaa = _koti(hass)
    assert {x["id"] for x in S.tyhjat(hass)} == tyhjat


async def test_siivous_poistaa_vain_pyydetyt_ja_yha_tyhjat(hass, caplog):
    rek, tyhjat, jaa = _koti(hass)
    a, b = sorted(tyhjat)
    ent = er.async_get(hass)
    ennen = {e.entity_id for e in ent.entities.values()}
    assert S.siivoa(hass, [a, a, *jaa, "ei-ole"]) == {"poistettu": 1, "ohitettu": len(jaa) + 1}
    assert rek.async_get(a) is None and rek.async_get(b) is not None
    assert all(rek.async_get(i) is not None for i in jaa)
    assert {e.entity_id for e in ent.entities.values()} == ennen
    # luettelon jälkeen saatu entiteetti estää poiston
    ent.async_get_or_create("sensor", "klevra", "u3", device_id=b)
    assert S.siivoa(hass, [b]) == {"poistettu": 0, "ohitettu": 1} and rek.async_get(b) is not None
    assert "deprecated" not in caplog.text


@pytest.mark.skipif(not hasattr(dr, "async_entries_for_parent_device"), reason="alilaitteet vain uudessa HA:ssa")
async def test_emoa_jolla_on_alilaite_ei_poisteta(hass):
    """Vanhemman poisto veisi alilaitteet mukanaan."""
    rek, tyhjat, _jaa = _koti(hass)
    emo = sorted(tyhjat)[0]
    entry = hass.config_entries.async_get_entry(rek.async_get(emo).config_entry_id)     # alilaite samalle merkinnälle kuin emo
    lapsi = rek.async_get_or_create_child(config_entry_id=entry.entry_id, parent_device_id=emo, identifiers={("shelly", "c")}, name="C")
    ent = er.async_get(hass)
    ent.async_get_or_create("sensor", "klevra", "u9", config_entry=entry, device_id=lapsi.id)
    assert emo not in {x["id"] for x in S.tyhjat(hass)}
    assert S.siivoa(hass, [emo]) == {"poistettu": 0, "ohitettu": 1} and rek.async_get(emo) is not None


async def test_komento_vaatii_vahvistuksen_ja_omistajan(hass):
    from custom_components.klevra.hallinta import Hallinta

    rek, tyhjat, _jaa = _koti(hass)
    h = Hallinta(hass)
    ok, tila = await h.suorita("tyhjat_laitteet_tila", {})
    assert ok and tila["tyhjat_laitteet"]["maara"] == 2
    idt = [x["id"] for x in tila["tyhjat_laitteet"]["laitteet"]]
    for tiedot, syy in (({"laitteet": idt}, "vahvistus_tarvitaan"), ({"laitteet": idt, "vahvistettu": "kyllä"}, "vahvistus_tarvitaan"),
                        ({"vahvistettu": True}, "laite_ei_kelpaa"), ({"vahvistettu": True, "laitteet": []}, "laite_ei_kelpaa")):
        assert await h.suorita("tyhjat_laitteet_siivoa", tiedot) == (False, {"syy": syy})
    rajattu = Hallinta(hass, jaettu=lambda _x: True, rajattu=lambda: True)
    for t in ("tyhjat_laitteet_tila", "tyhjat_laitteet_siivoa"):
        assert await rajattu.suorita(t, {"laitteet": idt, "vahvistettu": True}) == (False, {"syy": "vain_omistaja"})
    assert all(rek.async_get(i) is not None for i in tyhjat)
    assert await h.suorita("tyhjat_laitteet_siivoa", {"laitteet": idt, "vahvistettu": True}) == (
        True, {"tyhjat_laitteet": {"poistettu": 2, "ohitettu": 0}})
