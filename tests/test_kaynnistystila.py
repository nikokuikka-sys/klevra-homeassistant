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


def test_kanavaa_ei_arvata():
    kaksi = [("select.a", "00:11-1-6-StartUpOnOff"), ("select.b", "00:11-2-6-StartUpOnOff")]
    assert K.valitse("x", []) is None and K.valitse("x", kaksi[:1]) == "select.a"
    assert K.valitse("00:11-2", kaksi) == "select.b"
    for tunnus in ("00:11", "00:11-3", None):
        with pytest.raises(K.Virhe, match="ei_tunnistu"):
            K.valitse(tunnus, kaksi)


@pytest.mark.parametrize("t", [None, {}, {"entiteetti": "lock.ovi"}, {"entiteetti": "switch.A"}, {"entiteetti": "switch.a", "aseta": "on"}, {"entiteetti": "switch.a", "aseta": 1}])
def test_pyynto_hylkaa(t):
    with pytest.raises(K.Virhe, match="kaynnistystila_ei_kelpaa"):
        K.pyynto(t)
