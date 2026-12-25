"""🔒 Radion lukitus HA:n aidoilla kirjastoilla: ZHA:n laitteet (zha), Z-Wave JS -merkintä ja sovelluksen asetukset Supervisorin kautta."""
import types

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.klevra import radioosoite as RO
from custom_components.klevra import zwave


async def test_ajastimet_kaynnistyvat_ja_purkautuvat(hass):
    ro = RO.RadioOsoite(hass)
    await ro.lataa()
    ro.kaynnista()
    assert len(ro._purut) == 3
    ro.lopeta()
    assert ro._purut == []


async def test_lukitus_sailyy_uudelleenkaynnistyksen_yli(hass):
    ro = RO.RadioOsoite(hass)
    ro.lukitut = {"zha": {"polku": "socket://10.0.0.5:7638", "mac": "aabbcc000001", "nimi": "x.local"}}
    ro.lukitus_ei = {"zwave": "tcp://x.local:6638"}
    await ro.tallenna()
    uusi = RO.RadioOsoite(hass)
    await uusi.lataa()
    assert uusi.lukitut == ro.lukitut and uusi.lukitus_ei == ro.lukitus_ei


@pytest.mark.parametrize("laitteet,odotus", [([(True, True)], False), ([(True, True), (False, False)], False), ([(True, True), (True, False)], True)])
async def test_zha_oikea_vain_kun_laite_on_tavoitettavissa(hass, monkeypatch, laitteet, odotus):
    from homeassistant.components.zha import helpers
    from zha.zigbee.device import Device

    assert isinstance(Device.is_coordinator, property) or hasattr(Device, "is_coordinator")      # kentät ovat aidossa kirjastossa
    assert hasattr(Device, "available")
    monkeypatch.setattr(helpers, "get_zha_gateway", lambda _h: types.SimpleNamespace(
        devices={i: types.SimpleNamespace(available=a, is_coordinator=c) for i, (a, c) in enumerate(laitteet)}))
    e = MockConfigEntry(domain="zha", data={"device": {"path": "socket://x.local:7638"}})
    ro = RO.RadioOsoite(hass)
    monkeypatch.setattr(ro, "_toimii", lambda _e: True)
    assert ro._verkko_oikea("zha", e) is odotus


async def test_zwave_vain_polku_muuttuu_ja_keskeytynyt_vaihto_perutaan(hass, monkeypatch):
    """Avaimet eivät muutu. Jos sovellus ehti saada uuden polun mutta merkintä ei, palautus korjaa molemmat."""
    vanha, uusi = "tcp://x.local:6638", "tcp://10.0.0.5:6638"
    e = MockConfigEntry(domain="zwave_js", unique_id="4000000001", data={"use_addon": True, "socket_path": vanha, "usb_path": None, "s2_authenticated_key": "avain"})
    e.add_to_hass(hass)
    sovellus = {"socket": vanha, "s2_authenticated_key": "avain", "device": None}
    kutsut = []

    class Hallinta:
        rikki = True

        async def async_get_addon_info(self):
            return types.SimpleNamespace(options=dict(sovellus))

        async def async_set_addon_options(self, o):
            sovellus.clear()
            sovellus.update(o)

        async def async_restart_addon(self):
            kutsut.append("uudelleen")
            if Hallinta.rikki:
                raise RuntimeError("aikakatkaisu")
    monkeypatch.setattr(zwave, "_sovellushallinta", lambda _h: Hallinta())

    async def lataa(eid):
        kutsut.append("lataus")
    monkeypatch.setattr(hass.config_entries, "async_reload", lataa)
    ro = RO.RadioOsoite(hass)
    with pytest.raises(RuntimeError):
        await ro._paivita_zwave(e, vanha, uusi)
    assert sovellus["socket"] == uusi and e.data["socket_path"] == vanha
    Hallinta.rikki = False
    await ro._paivita_zwave(e, uusi, vanha)
    assert sovellus == {"socket": vanha, "s2_authenticated_key": "avain", "device": None} and e.data["socket_path"] == vanha
    await ro._paivita_zwave(e, vanha, uusi)
    assert sovellus["socket"] == e.data["socket_path"] == uusi and e.data["s2_authenticated_key"] == "avain" and kutsut[-1] == "lataus"
