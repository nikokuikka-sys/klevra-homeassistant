"""💡 shelly_sammutusaika: Shellyn oma auto_off (vain Gen2+, luetaan takaisin). Ei Home Assistantia."""
import asyncio

import pytest

from test_silta import _lataa, hallinta

const = _lataa("const")
SA = _lataa("shellysammutus")

MAC = "a8032ab12345"


class Rpc:
    initialized = True

    def __init__(self, in_mode="flip", jumissa=False):
        self.config = {"switch:0": {}, "light:1": {}}
        self.c = {"auto_off": False, "auto_off_delay": 60, "in_mode": in_mode}
        self.jumissa, self.kutsut = jumissa, []

    async def call_rpc(self, metodi, runko=None):
        self.kutsut.append((metodi, runko))
        if metodi.endswith(".SetConfig"):
            if not self.jumissa:
                self.c.update(runko["config"])
            return {"restart_required": False}
        return dict(self.c)


def aja(rpc, **kw):
    return asyncio.run(SA.aja(rpc, SA.pyynto({"mac": MAC, "kanava": 0, **kw})))


def test_luku_ei_kirjoita():
    rpc = Rpc()
    assert aja(rpc) == {"tulos": "luettu", "paalla": False, "sekunnit": 60, "in_mode": "flip"}
    assert [m for m, _ in rpc.kutsut] == ["Switch.GetConfig"]


def test_aseta_ja_pois_vain_auto_off():
    rpc = Rpc()
    assert aja(rpc, sekunnit=600) == {"tulos": "asetettu", "paalla": True, "sekunnit": 600, "in_mode": "flip"}
    assert rpc.kutsut[1] == ("Switch.SetConfig", {"id": 0, "config": {"auto_off": True, "auto_off_delay": 600}})
    assert aja(rpc, sekunnit=0)["paalla"] is False and rpc.kutsut[-2][1]["config"] == {"auto_off": False}


def test_light_komponentti_kanavalla():
    rpc = Rpc()
    asyncio.run(SA.aja(rpc, SA.pyynto({"mac": MAC, "kanava": 1, "sekunnit": 60})))
    assert rpc.kutsut[1][0] == "Light.SetConfig"


@pytest.mark.parametrize("rpc,kw,syy", [
    (Rpc(in_mode="detached"), {"sekunnit": 60}, "irrotettu_tulo"),
    (Rpc(jumissa=True), {"sekunnit": 60}, "ei_vahvistunut"),
])
def test_hylkaykset(rpc, kw, syy):
    with pytest.raises(SA.Virhe, match=syy):
        aja(rpc, **kw)
    if syy == "irrotettu_tulo":
        assert not any(m.endswith(".SetConfig") for m, _ in rpc.kutsut)


def test_pyynnon_rajat():
    for huono in ({"sekunnit": 10}, {"sekunnit": 90000}, {"sekunnit": True}, {"sekunnit": "60"}, {"kanava": 16}, {"mac": "x"}):
        with pytest.raises(SA.Virhe):
            SA.pyynto({"mac": MAC, "kanava": 0, **huono})
    with pytest.raises(SA.Virhe, match="kanava_ei_loydy"):
        asyncio.run(SA.aja(Rpc(), SA.pyynto({"mac": MAC, "kanava": 3})))


def test_rekisteroity():
    assert "shelly_sammutusaika" in const.HALLINTA_TOIMINNOT and const.HALLINTA_VERSIO >= 121
    assert hasattr(hallinta.Hallinta, "_shelly_sammutusaika")


def test_vertaa_ja_kirjoita():
    """Klevra kirjoittaa vain, kun laitteessa on yhä se arvo, jonka se luki (Home 1 24.12.2026)."""
    luettu = {"paalla": False, "sekunnit": 60}
    assert aja(Rpc(), sekunnit=600, odotettu=luettu)["sekunnit"] == 600
    muutettu = Rpc()
    muutettu.c.update(auto_off=True, auto_off_delay=900)      # asetettu muualla lukemisen jälkeen
    for s in (600, 0):
        with pytest.raises(SA.Virhe, match="sammutusaika_muuttunut"):
            aja(muutettu, sekunnit=s, odotettu=luettu)
    assert muutettu.c["auto_off_delay"] == 900 and not [m for m, _ in muutettu.kutsut if m.endswith("SetConfig")]
    assert aja(muutettu, sekunnit=900, odotettu=luettu)["tulos"] == "asetettu"      # jo halutussa arvossa
    assert aja(muutettu, odotettu=luettu)["tulos"] == "luettu"
    assert aja(muutettu, sekunnit=600)["sekunnit"] == 600                             # ilman lukemaa kuten ennen
    vanha_viive = Rpc()                                                                # pois päältä: viiveellä ei väliä
    vanha_viive.c.update(auto_off_delay=123)
    assert aja(vanha_viive, sekunnit=600, odotettu=luettu)["sekunnit"] == 600


@pytest.mark.parametrize("o", [1, {"paalla": "true"}, {"paalla": True, "sekunnit": "60"}])
def test_vertaa_hylkaa_epakelvon(o):
    with pytest.raises(SA.Virhe, match="sammutusaika_ei_kelpaa"):
        SA.pyynto({"mac": MAC, "kanava": 0, "sekunnit": 60, "odotettu": o})
