"""🔁 Zigbee-radion vaihto HA:n OMALLA ZHA-siirrolla (config_flow.py) ja aidolla zha- ja zigpy-kirjastolla. Vain radion yhteys on korvattu.

Nikon koti 23.12.2026: Zigbee-verkko nollautui. Vanhaa radiota ei saa nollata ilman tuoretta, ehjää varmuuskopiota eikä ennen kuin
uusi radio vastaa Zigbeenä.
"""
import asyncio
import types

import pytest
import zigpy.backups
import zigpy.state
import zigpy.types as t
from homeassistant.components.zha import config_flow, helpers, radio_manager
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.klevra import radiovaihto as R

VANHA, UUSI = "socket://10.0.0.5:7638", "socket://10.0.0.6:7638"


def _kopio(avain=bytes(range(16)), kanava=15):
    return zigpy.backups.NetworkBackup(
        network_info=zigpy.state.NetworkInfo(
            extended_pan_id=t.EUI64.convert("11:22:33:44:55:66:77:88"), pan_id=t.PanId(0x1234), channel=t.uint8_t(kanava),
            network_key=zigpy.state.Key(key=t.KeyData(avain))),
        node_info=zigpy.state.NodeInfo(nwk=t.NWK(0), ieee=t.EUI64.convert("aa:bb:cc:dd:ee:ff:00:11"), logical_type=0))


@pytest.fixture
async def koti(hass, monkeypatch):
    monkeypatch.setattr(R, "ODOTUS_S", 0.01)
    monkeypatch.setattr(R, "_tehtava", None)
    k = types.SimpleNamespace(loki=[], kopio=_kopio(), zigbee=[True] * 9, vanha_vastaa=True, gateway=True)
    entry = MockConfigEntry(domain="zha", version=5, minor_version=2, unique_id="epid=11", data={"device": {"path": VANHA, "baudrate": 115200, "flow_control": None}, "radio_type": "znp"})
    entry.add_to_hass(hass)

    class Kopiot:
        async def create_backup(self, *, load_devices=False):
            k.loki.append("kopio")
            if isinstance(k.kopio, Exception):
                raise k.kopio
            return k.kopio

    def gateway(_hass):
        if not k.gateway:
            raise ValueError("No gateway object exists")
        return types.SimpleNamespace(application_controller=types.SimpleNamespace(backups=Kopiot()))
    monkeypatch.setattr(helpers, "get_zha_gateway", gateway)
    monkeypatch.setattr(config_flow, "get_zha_gateway", gateway, raising=False)

    async def tunnista(self):
        self.radio_type = radio_manager.RadioType.znp
        self.device_settings = {"path": self.device_path, "baudrate": 115200, "flow_control": None}
        return radio_manager.ProbeResult.RADIO_TYPE_DETECTED
    monkeypatch.setattr(radio_manager.ZhaRadioManager, "detect_radio_type", tunnista)

    async def vastaa(_asetukset):                              # HA 2026.2 kysyy tyypin käsin ja kokeilee kirjaston omalla kokeella
        return True
    monkeypatch.setattr(radio_manager.RadioType.znp.controller, "probe", vastaa)

    async def lue(self):
        self.backups = [_kopio()]
        self.chosen_backup = self.backups[0]
    monkeypatch.setattr(radio_manager.ZhaRadioManager, "async_read_backups_from_database", lue)

    async def nollaa(self):
        k.loki.append(("nollaus", self.device_path))
    monkeypatch.setattr(radio_manager.ZhaRadioManager, "async_reset_adapter", nollaa)

    async def palauta(self, *a, **kw):
        k.loki.append(("palautus", self.device_path))
    monkeypatch.setattr(radio_manager.ZhaRadioManager, "restore_backup", palauta)

    async def ei_kaynnisty(*_a, **_k):
        return True
    monkeypatch.setattr(hass.config_entries, "async_setup", ei_kaynnisty)

    async def portti(_polku):
        return k.vanha_vastaa
    monkeypatch.setattr(R, "_portti_vastaa", portti)

    async def koe():
        k.loki.append("koe")
        return k.zigbee.pop(0)

    async def aja():
        await R.aloita(hass, UUSI, "ZNP = Texas Instruments Z-Stack ZNP protocol: CC253x, CC26x2, CC13x2", 115200, [VANHA], koe)
        async with asyncio.timeout(20):
            await R._tehtava
        await hass.async_block_till_done()
        return R.tila()
    k.aja, k.entry = aja, entry
    return k


async def test_siirto_kopio_ja_koe_ennen_nollausta(koti):
    tila = await koti.aja()
    assert tila.get("valmis") is True, tila
    n = koti.loki.index(("nollaus", VANHA))
    assert koti.loki[:2] == ["koe", "kopio"] and koti.loki[n - 1] == "koe" and koti.loki[n + 1:] == [("palautus", UUSI)]
    assert koti.entry.data["device"]["path"] == UUSI


async def test_uusi_lakkaa_vastaamasta_vanha_sailyy(koti):
    for kokeet in ([False], [True, False]):
        koti.zigbee, koti.loki[:] = kokeet, []
        tila = await koti.aja()
        assert tila["virhe"] == "radio_uusi_ei_zigbee"
        assert not any(isinstance(x, tuple) for x in koti.loki) and koti.entry.data["device"]["path"] == VANHA


async def test_ilman_ehjaa_kopiota_ei_siirreta(koti):
    for kopio in (TimeoutError(), _kopio(kanava=0), _kopio(avain=R.TEHDASAVAIN)):
        koti.kopio, koti.loki[:], koti.zigbee = kopio, [], [True] * 9
        tila = await koti.aja()
        assert tila["virhe"] == "radio_varmuuskopio_ei_onnistu" and koti.loki == ["koe", "kopio"]


async def test_zha_pysahtynyt_mutta_vanha_elossa_ei_siirreta(koti):
    koti.gateway = False
    assert (await koti.aja())["virhe"] == "zha_ei_kaynnissa" and koti.loki == ["koe"]
    koti.vanha_vastaa, koti.zigbee = False, [True] * 9                     # vanha hajonnut: siirto tallennetulla kopiolla, kuten ennen
    assert (await koti.aja()).get("valmis") is True
