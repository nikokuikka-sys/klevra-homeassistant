"""⚡ kaynnistystila: Shellyn initial_state ja valintojen tulkinta. Ei Home Assistantia."""
import asyncio

import pytest

from test_silta import _lataa

_lataa("suojatut")
K = _lataa("kaynnistystila")


class Rpc:
    def __init__(self, tila, jumissa=False):
        self.tila, self.jumissa, self.kirjoitetut = tila, jumissa, []

    async def call_rpc(self, metodi, runko):
        if metodi == "Switch.SetConfig":
            self.kirjoitetut.append(runko)
            if not self.jumissa:
                self.tila = runko["config"]["initial_state"]
            return {"restart_required": False}
        assert metodi == "Switch.GetConfig"
        return {"id": runko["id"], "initial_state": self.tila}


def aja(rpc, aseta):
    return asyncio.run(K.shelly(rpc, 1, aseta))


@pytest.mark.parametrize("arvo,tila", [("on", "paalle"), ("off", "pois"), ("restore_last", "entinen"), ("match_input", "kytkin"), ("uusi", "tuntematon"), (None, "tuntematon")])
def test_shelly_luku_ei_kirjoita(arvo, tila):
    r = Rpc(arvo)
    assert aja(r, False) == {"tulos": "luettu", "tila": tila} and r.kirjoitetut == []


def test_shelly_kirjoittaa_vain_paalle_ja_lukee_takaisin():
    r = Rpc("off")
    assert aja(r, True) == {"tulos": "asetettu", "tila": "paalle"}
    assert r.kirjoitetut == [{"id": 1, "config": {"initial_state": "on"}}]
    assert aja(r, True)["tulos"] == "luettu" and len(r.kirjoitetut) == 1      # jo oikein: ei turhaa kirjoitusta
    with pytest.raises(K.Virhe, match="ei_vahvistunut"):
        aja(Rpc("off", jumissa=True), True)


@pytest.mark.parametrize("arvo,tila", [
    ("On", "paalle"), ("power_on", "paalle"), ("Off", "pois"), ("power_off", "pois"), ("PreviousValue", "entinen"), ("previous", "entinen"),
    ("last", "entinen"), ("memory", "entinen"), ("restore", "entinen"), ("Toggle", "vaihto"), ("unknown", "tuntematon"), (None, "tuntematon"), ("online", "tuntematon")])
def test_valinnan_tulkinta(arvo, tila):
    assert K.tulkitse(arvo) == tila


K1, K2 = ("select.a", "00:11-1-6-StartUpOnOff", True), ("select.b", "00:11-2-6-StartUpOnOff", True)


def test_kanavaa_ei_arvata():
    assert K.valitse("zha", "x", [], 1) is None and K.valitse("zha", "00:11-1-6", [K1], 1) == "select.a"
    assert K.valitse("zha", "00:11-2", [K1, K2], 2) == "select.b"
    for tunnus in ("00:11", "00:11-3", None):
        with pytest.raises(K.Virhe, match="ei_tunnistu"):
            K.valitse("zha", tunnus, [K1, K2], 2)


def test_toisen_kanavan_ainoa_valinta_ei_kelpaa():
    with pytest.raises(K.Virhe, match="ei_tunnistu"):      # oma valinta puuttuu kokonaan
        K.valitse("zha", "00:11-1-6", [K2], 2)
    with pytest.raises(K.Virhe, match="ei_tunnistu"):      # vain yksi kytkin rekisterissä, mutta valinta on toisen päätepisteen
        K.valitse("zha", "00:11-1-6", [K2], 1)
    with pytest.raises(K.Virhe, match="valinta_pois_kaytosta"):      # oma valinta on pois käytöstä, toisen kanavan on käytössä
        K.valitse("zha", "00:11-1-6", [(K1[0], K1[1], False), K2], 2)


@pytest.mark.parametrize("alusta,kytkin,oma,vieras", [
    ("mqtt", "0xa1_switch_l1_zigbee2mqtt", "0xa1_power_on_behavior_l1_zigbee2mqtt", "0xa1_power_on_behavior_l2_zigbee2mqtt"),
    ("matter", "F-N-1-MatterSwitch-6-0", "F-N-1-MatterStartUpOnOff-6-16387", "F-N-2-MatterStartUpOnOff-6-16387"),
    ("tuya", "tuya.abc1switch_1", "tuya.abc1relay_status_1", "tuya.abc1relay_status_2")])
def test_monikanavainen_vain_varmasta_kanavasta(alusta, kytkin, oma, vieras):
    assert K.valitse(alusta, kytkin, [("select.o", oma, True)], 2) == "select.o"
    assert K.valitse(alusta, kytkin, [("select.v", vieras, True), ("select.o", oma, True)], 2) == "select.o"
    with pytest.raises(K.Virhe, match="ei_tunnistu"):
        K.valitse(alusta, kytkin, [("select.v", vieras, True)], 2)


@pytest.mark.parametrize("alusta,kytkin,valinta", [("mqtt", "0xa1_switch_zigbee2mqtt", "0xa1_power_on_behavior_zigbee2mqtt"), ("tuya", "tuya.abcswitch", "tuya.abcrelay_status"), ("muu", "a", "b")])
def test_yhteinen_valinta_kelpaa_vain_yksikanavaiselle(alusta, kytkin, valinta):
    assert K.valitse(alusta, kytkin, [("select.o", valinta, True)], 1) == "select.o"
    with pytest.raises(K.Virhe, match="ei_tunnistu"):      # koko laitteen valinta muuttaisi myös suojaamattoman kanavan
        K.valitse(alusta, kytkin, [("select.o", valinta, True)], 2)
    with pytest.raises(K.Virhe, match="valinta_pois_kaytosta"):
        K.valitse(alusta, kytkin, [("select.o", valinta, False)], 1)


@pytest.mark.parametrize("t", [None, {}, {"entiteetti": "lock.ovi"}, {"entiteetti": "switch.A"}, {"entiteetti": "switch.a", "aseta": "on"}, {"entiteetti": "switch.a", "aseta": 1}])
def test_pyynto_hylkaa(t):
    with pytest.raises(K.Virhe, match="kaynnistystila_ei_kelpaa"):
        K.pyynto(t)
