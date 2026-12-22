"""⬆️ Palvelimen `varatut` oikeilla rekistereillä: myös alalaitteen (Shellyn kanava) ja yli 20 entiteetin laitteen ohjattu kytkin ohitetaan."""
import inspect

from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.klevra import hallinta as H


def _rakenna(hass):
    entry = MockConfigEntry(domain="shelly")
    entry.add_to_hass(hass)
    d, e = dr.async_get(hass), er.async_get(hass)
    emo = d.async_get_or_create(config_entry_id=entry.entry_id, identifiers={("shelly", "emo")}, name="Emo")
    # Uusi HA: via_device_id; vanha: via_device (tunniste).
    uusi = "via_device_id" in inspect.signature(d.async_get_or_create).parameters
    emolaite = {"via_device_id": emo.id} if uusi else {"via_device": ("shelly", "emo")}
    kanava = d.async_get_or_create(config_entry_id=entry.entry_id, identifiers={("shelly", "emo_1")}, name="Kanava",
                                   **emolaite)
    assert kanava.via_device_id == emo.id
    muu = d.async_get_or_create(config_entry_id=entry.entry_id, identifiers={("shelly", "muu")}, name="Muu")

    def ent(domain, tunnus, laite):
        return e.async_get_or_create(domain, "shelly", tunnus, config_entry=entry, device_id=laite.id, suggested_object_id=tunnus).entity_id
    return ent("update", "emo_fw", emo), ent("switch", "kanava_kytkin", kanava), ent("switch", "muu_kytkin", muu)


async def test_alalaitteen_ohjattu_kytkin_ohittaa_emolaitteen_paivityksen(hass):
    paivitys, kanava, muu = _rakenna(hass)
    h = H.Hallinta(hass)
    r = {"entiteetti": paivitys, "laitteen_entiteetit": []}
    h._era_varatut = {kanava: "varttivahti"}
    assert h._palvelimen_varaus(r) == "varttivahti"
    h._era_varatut = {muu: "varttivahti"}                      # toisen laitteen kytkin ei varaa
    assert h._palvelimen_varaus(r) is None


async def test_kun_rekisteria_ei_saada_luettua_laite_ohitetaan_omalla_syylla(hass, monkeypatch):
    paivitys, kanava, muu = _rakenna(hass)
    h = H.Hallinta(hass)
    r = {"entiteetti": paivitys, "laitteen_entiteetit": []}
    h._era_varatut = {muu: "varttivahti"}

    def rikki(*_a, **_k):
        raise RuntimeError("rekisteri")

    monkeypatch.setattr(er, "async_entries_for_device", rikki)
    assert h._palvelimen_varaus(r) == "varaus_ei_tiedossa"
    h._era_varatut = {paivitys: "lampopiiri"}                  # suoraan listalla oleva päivitys ei tarvitse rekisteriä
    assert h._palvelimen_varaus(r) == "lampopiiri"
    h._era_varatut = {}                                        # tyhjä lista: rekisteriä ei lueta eikä ketään ohiteta
    assert h._palvelimen_varaus(r) is None
