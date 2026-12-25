"""⚡ kaynnistystila oikealla HA-ytimellä: rekisteri ja select-palvelu ovat oikeita, laite on keksitty."""
import pytest
from homeassistant.helpers import device_registry as dr, entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_mock_service

from custom_components.klevra import kaynnistystila as K, suojatut as S
from custom_components.klevra.hallinta import Hallinta, Hylatty

VALINNAT = {"options": ["Off", "On", "Toggle", "PreviousValue"]}


def laite(hass, alusta, osat):
    e = MockConfigEntry(domain=alusta)
    e.add_to_hass(hass)
    d = dr.async_get(hass).async_get_or_create(config_entry_id=e.entry_id, identifiers={(alusta, "x")})
    return [er.async_get(hass).async_get_or_create(dom, p, uid, device_id=d.id, suggested_object_id=nimi, translation_key=tk).entity_id for dom, p, uid, nimi, tk in osat]


@pytest.fixture
async def h(hass):
    o = S.Suojatut(hass)
    await o.aseta([{"id": "switch.jk", "laji": "kodinkone"}])
    hass.data[S.SUOJATUT_AVAIN] = o
    x = Hallinta.__new__(Hallinta)
    x.hass = hass
    return x


async def test_zigbee_luku_ja_kirjoitus(hass, h, monkeypatch):
    monkeypatch.setattr(K, "ODOTUS_S", 1)
    laite(hass, "zha", [("switch", "zha", "00:11-1", "jk", None), ("select", "zha", "00:11-1-6-StartUpOnOff", "jk_start", "start_up_on_off"), ("select", "zha", "00:11-1-muu", "jk_muu", "backlight_mode")])
    hass.states.async_set("select.jk_start", "PreviousValue", VALINNAT)
    kutsut = async_mock_service(hass, "select", "select_option")
    assert await h._kaynnistystila({"entiteetti": "switch.jk"}) == {"tulos": "luettu", "tila": "entinen"} and not kutsut
    with pytest.raises(Hylatty, match="ei_vahvistunut"):      # laite ei ottanut arvoa: ei väitetä onnistuneeksi
        await h._kaynnistystila({"entiteetti": "switch.jk", "aseta": True})
    assert [dict(c.data) for c in kutsut] == [{"entity_id": "select.jk_start", "option": "On"}]

    async def ota(c):
        hass.states.async_set(c.data["entity_id"], c.data["option"], VALINNAT)

    hass.services.async_register("select", "select_option", ota)
    assert await h._kaynnistystila({"entiteetti": "switch.jk", "aseta": True}) == {"tulos": "asetettu", "tila": "paalle"}


async def test_vain_suojatulle_ja_ei_yhteytta(hass, h):
    laite(hass, "mqtt", [("switch", "mqtt", "0x1_switch", "muu", None), ("select", "mqtt", "0x1_power_on_behavior_z2m", "muu_pb", None)])
    hass.states.async_set("select.muu_pb", "off", {"options": ["off", "previous", "on"]})
    kutsut = async_mock_service(hass, "select", "select_option")
    assert (await h._kaynnistystila({"entiteetti": "switch.muu"}))["tila"] == "pois"
    with pytest.raises(Hylatty, match="vain_suojatulle"):
        await h._kaynnistystila({"entiteetti": "switch.muu", "aseta": True})
    hass.states.async_set("select.muu_pb", "unavailable")
    with pytest.raises(Hylatty, match="ei_yhteytta"):
        await h._kaynnistystila({"entiteetti": "switch.muu"})
    assert not kutsut


async def test_shelly_kanava_ja_gen1(hass, h):
    laite(hass, "shelly", [("switch", "shelly", "A8032AB12345-switch:1", "jk", None)])
    nahty = []

    class Rpc:
        async def call_rpc(self, metodi, runko):
            nahty.append((metodi, runko["id"]))
            return {"initial_state": "off"}

    h._shelly_suora_rpc = lambda mac: nahty.append(mac) or Rpc()
    assert await h._kaynnistystila({"entiteetti": "switch.jk"}) == {"tulos": "luettu", "tila": "pois"}
    assert nahty == ["a8032ab12345", ("Switch.GetConfig", 1)]
    er.async_get(hass).async_get_or_create("switch", "shelly", "A8032AB12399-relay_0", suggested_object_id="vanha", device_id=er.async_get(hass).async_get("switch.jk").device_id)
    with pytest.raises(Hylatty, match="ei_tuettu"):
        await h._kaynnistystila({"entiteetti": "switch.vanha"})


async def test_valona_nakyva_kytkin(hass, h):
    laite(hass, "shelly", [("switch", "shelly", "A8032AB12345-switch:0", "rele", None), ("light", "switch_as_x", "z", "valona", None)])

    class Rpc:
        async def call_rpc(self, _m, _r):
            return {"initial_state": "on"}

    h._shelly_suora_rpc = lambda _mac: Rpc()
    assert (await h._kaynnistystila({"entiteetti": "light.valona"}))["tila"] == "paalle"
    er.async_get(hass).async_get_or_create("switch", "shelly", "A8032AB12345-switch:1", suggested_object_id="rele2", device_id=er.async_get(hass).async_get("switch.rele").device_id)
    with pytest.raises(Hylatty, match="ei_tunnistu"):
        await h._kaynnistystila({"entiteetti": "light.valona"})


async def test_ilman_valintaa_ei_tuettu(hass, h):
    laite(hass, "zha", [("switch", "zha", "00:11-1", "jk", None)])
    with pytest.raises(Hylatty, match="ei_tuettu"):
        await h._kaynnistystila({"entiteetti": "switch.jk"})


async def test_kaksikanavainen_ei_kirjoita_toiseen_kanavaan(hass, h):
    """Pääkoodari 2:n löydös 25.12.2026: suojatun kanavan valinta pois käytöstä, toisen kanavan käytössä."""
    laite(hass, "zha", [("switch", "zha", "00:11-1-6", "jk", None), ("switch", "zha", "00:11-2-6", "toinen", None),
                        ("select", "zha", "00:11-1-6-StartUpOnOff", "jk_start", "start_up_on_off"), ("select", "zha", "00:11-2-6-StartUpOnOff", "toinen_start", "start_up_on_off")])
    r = er.async_get(hass)
    hass.states.async_set("select.jk_start", "Off", VALINNAT)
    hass.states.async_set("select.toinen_start", "Off", VALINNAT)
    kutsut = []

    async def ota(c):
        kutsut.append(c.data["entity_id"])
        hass.states.async_set(c.data["entity_id"], c.data["option"], VALINNAT)

    hass.services.async_register("select", "select_option", ota)
    r.async_update_entity("select.jk_start", disabled_by=er.RegistryEntryDisabler.USER)
    for t in ({"entiteetti": "switch.jk"}, {"entiteetti": "switch.jk", "aseta": True}):
        with pytest.raises(Hylatty, match="valinta_pois_kaytosta"):
            await h._kaynnistystila(t)
    r.async_remove("select.jk_start")
    with pytest.raises(Hylatty, match="ei_tunnistu"):
        await h._kaynnistystila({"entiteetti": "switch.jk", "aseta": True})
    assert kutsut == []
    r.async_get_or_create("select", "zha", "00:11-1-6-StartUpOnOff", device_id=r.async_get("switch.jk").device_id, suggested_object_id="jk_uusi", translation_key="start_up_on_off")
    hass.states.async_set("select.jk_uusi", "Off", VALINNAT)
    assert (await h._kaynnistystila({"entiteetti": "switch.jk", "aseta": True}))["tulos"] == "asetettu" and kutsut == ["select.jk_uusi"]


async def test_pois_kaytosta_oleva_kanava_lasketaan_ja_lapsilukko_ei(hass, h):
    laite(hass, "mqtt", [("switch", "mqtt", "0xa1_switch_zigbee2mqtt", "jk", None), ("switch", "mqtt", "0xa1_child_lock_zigbee2mqtt", "jk_lukko", None), ("select", "mqtt", "0xa1_power_on_behavior_zigbee2mqtt", "jk_pb", None)])
    r = er.async_get(hass)
    r.async_update_entity("switch.jk_lukko", entity_category=er.EntityCategory.CONFIG)
    hass.states.async_set("select.jk_pb", "off", {"options": ["off", "previous", "on"]})
    assert (await h._kaynnistystila({"entiteetti": "switch.jk"}))["tila"] == "pois"
    r.async_get_or_create("switch", "mqtt", "0xa1_switch_l2_zigbee2mqtt", device_id=r.async_get("switch.jk").device_id, disabled_by=er.RegistryEntryDisabler.USER)
    with pytest.raises(Hylatty, match="ei_tunnistu"):
        await h._kaynnistystila({"entiteetti": "switch.jk", "aseta": True})
