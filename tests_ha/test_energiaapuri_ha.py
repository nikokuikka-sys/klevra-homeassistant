"""⚡ «Laske energia tehosta» aidolla Home Assistantilla: monikanavaisen laitteen kWh-mittari voi olla emolaitteella.
Tunnisteet ovat Home Assistantin Shelly-integraation muotoa. Uudessa Home Assistantissa kanava on alilaite, vanhassa via_device-laite."""
import pytest
from homeassistant.helpers import device_registry as dr, entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.klevra import energiaapuri as E

MAC = "AABBCCDDEEFF"


class Koti:
    def __init__(self, hass):
        self.hass, self.dev, self.ent = hass, dr.async_get(hass), er.async_get(hass)
        self.merkinta = MockConfigEntry(domain="shelly")
        self.merkinta.add_to_hass(hass)
        self.emo = self.dev.async_get_or_create(config_entry_id=self.merkinta.entry_id, identifiers={("shelly", MAC)}, connections={("mac", "aa:bb:cc:dd:ee:ff")})

    def kanava(self, avain, **lisa):
        t = {"config_entry_id": self.merkinta.entry_id, "identifiers": {("shelly", f"{MAC}-{avain}")}, "name": avain}
        if hasattr(self.dev, "async_get_or_create_child"):
            return self.dev.async_get_or_create(via_device_id=self.emo.id, **t, **lisa) if lisa else self.dev.async_get_or_create_child(parent_device_id=self.emo.id, **t)
        return self.dev.async_get_or_create(via_device=("shelly", MAC), **t, **lisa)

    def anturi(self, laite, tunnus, luokka, *, alusta="shelly", avain=None):
        yks = "W" if luokka == "power" else "kWh"
        r = self.ent.async_get_or_create("sensor", alusta, tunnus, config_entry=self.merkinta, device_id=laite.id, original_device_class=luokka,
                                         unit_of_measurement=yks, translation_key=avain)
        self.hass.states.async_set(r.entity_id, "5", {"device_class": luokka, "unit_of_measurement": yks})
        return r.entity_id

    def apurit(self):
        return len(self.hass.config_entries.async_entries("integration"))


async def kokeile(koti, teho):
    ennen = koti.apurit()
    try:
        tulos = await E.luo(koti.hass, teho)
    except ValueError as e:
        assert koti.apurit() == ennen, "hylätty apuri syntyi silti"
        return str(e)
    await koti.hass.async_block_till_done()
    assert koti.apurit() == ennen + 1
    assert tulos["uusi"]
    return "luotu"


# (kanava, tehon tunnus, emon mittarit [(tunnus, translation_key)], tulos)
TAPAUKSET = {
    "ei_mittaria": ("switch:0", "switch:0-power", [], "luotu"),
    "sama_kanava": ("switch:0", "switch:0-power", [("switch:0-energy", None)], "on_jo_energia"),
    "sama_kanava_gen1": ("relay_0", "relay_0-power", [("relay_0-energy", None)], "on_jo_energia"),
    "toinen_kanava": ("switch:0", "switch:0-power", [("switch:1-energy", None)], "luotu"),
    "toinen_ja_sama": ("switch:0", "switch:0-power", [("switch:1-energy", None), ("switch:0-energy", None)], "on_jo_energia"),
    "toinen_kanava_em1": ("em1:0", "em1:0-power_em1", [("em1data:1-total_act_energy", None)], "luotu"),
    "sama_em1": ("em1:0", "em1:0-power_em1", [("em1data:0-total_act_energy", None)], "on_jo_energia"),
    "toinen_vaihe": ("em:0-a", "em:0-a_act_power", [("emdata:0-b_total_act_energy", None)], "luotu"),
    "sama_vaihe": ("em:0-a", "em:0-a_act_power", [("emdata:0-a_total_act_energy", None)], "on_jo_energia"),
    "vaiheiden_summa": ("em:0-a", "em:0-a_act_power", [("emdata:0-total_act", None)], "on_jo_energia"),
    "lahde_summa_mittari_vaihe": ("em:0-a", "em:0-total_act_power", [("emdata:0-b_total_act_energy", None)], "epaselva_emon_mittari"),
    "palautettu_sama_kanava": ("switch:0", "switch:0-power", [("switch:0-ret_energy", "energy_returned")], "luotu"),
    "palautettu_ilman_avainta": ("em:0-a", "em:0-a_act_power", [("emdata:0-total_act_ret", None)], "luotu"),
    "paamittari_ja_rele": ("switch:100", "switch:100-power", [("emdata:0-total_act", None)], "epaselva_emon_mittari"),
    "epaselva_ja_varma": ("switch:0", "switch:0-power", [("emdata:0-total_act", None), ("switch:0-energy", None)], "on_jo_energia"),
    "tuntematon_muoto": ("switch:0", "switch:0-power", [("jotain", None)], "epaselva_emon_mittari"),
}


@pytest.mark.parametrize("nimi", TAPAUKSET)
async def test_emolaitteen_mittari(hass, nimi):
    kanava, teho, mittarit, odotus = TAPAUKSET[nimi]
    koti = Koti(hass)
    lahde = koti.anturi(koti.kanava(kanava), f"{MAC}-{teho}", "power")
    for tunnus, avain in mittarit:
        koti.anturi(koti.emo, f"{MAC}-{tunnus}", "energy", avain=avain)
    assert await kokeile(koti, lahde) == odotus


async def test_emon_tehoanturi_ei_ole_energiamittari(hass):
    koti = Koti(hass)
    lahde = koti.anturi(koti.kanava("switch:0"), f"{MAC}-switch:0-power", "power")
    koti.anturi(koti.emo, f"{MAC}-switch:0-apower", "power")
    assert await kokeile(koti, lahde) == "luotu"


async def test_toisen_integraation_mittari_emolla_on_epaselva(hass):
    koti = Koti(hass)
    lahde = koti.anturi(koti.kanava("switch:0"), f"{MAC}-switch:0-power", "power")
    koti.anturi(koti.emo, f"{MAC}-switch:1-energy", "energy", alusta="toinen")
    assert await kokeile(koti, lahde) == "epaselva_emon_mittari"


async def test_erillinen_laite_emon_takana_ei_ole_kanava(hass):
    """Bluetooth-laite kulkee Shellyn kautta, mutta sillä on oma yhteys: Shellyn oma kWh ei mittaa sitä."""
    koti = Koti(hass)
    laite = koti.kanava("blu", connections={("bluetooth", "11:22:33:44:55:66")})
    lahde = koti.anturi(laite, "11:22:33:44:55:66-teho", "power")
    koti.anturi(koti.emo, f"{MAC}-switch:0-energy", "energy")
    assert await kokeile(koti, lahde) == "luotu"


@pytest.mark.parametrize(("emon_teho", "odotus"), [("switch:1-power", "luotu"), ("switch:0-power", "on_jo_energia")])
async def test_emon_oma_klevran_apuri_tunnistetaan_lahteestaan(hass, emon_teho, odotus):
    """Emolle aiemmin luotu apuri mittaa sen lähdeanturia, ei tuntematonta kohdetta."""
    koti = Koti(hass)
    emon = koti.anturi(koti.emo, f"{MAC}-{emon_teho}", "power")
    assert await kokeile(koti, emon) == "luotu"
    apuri = er.async_entries_for_device(koti.ent, koti.emo.id)
    assert any(x.platform == "integration" for x in apuri), "apuri liittyy lähteen laitteeseen"
    lahde = koti.anturi(koti.kanava("switch:0"), f"{MAC}-switch:0-apower", "power")
    assert await kokeile(koti, lahde) == odotus


async def test_saman_laitteen_mittari_estaa_yha(hass):
    koti = Koti(hass)
    kanava = koti.kanava("switch:0")
    lahde = koti.anturi(kanava, f"{MAC}-switch:0-power", "power")
    koti.anturi(kanava, f"{MAC}-switch:0-energy", "energy")
    assert await kokeile(koti, lahde) == "on_jo_energia"
