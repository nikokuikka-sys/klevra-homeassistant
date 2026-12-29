"""🚶 Tunnistimen palautus (Niko 28.12.2026): kysely, rajaus ja etäkäynnistys oikealla Home Assistantin rekisterillä. Laitteet ovat tynkiä."""
import asyncio
import types

import pytest
from homeassistant.helpers import device_registry as dr, entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_mock_service

from custom_components.klevra import const, rinnakkain, suojatut, tunnistinpalautus as TP
from custom_components.klevra.hallinta import Hallinta

IEEE = "00:11:22:33:44:55:66:77"


class Muisti:
    async def async_load(self):
        return None

    async def async_save(self, _d):
        pass


@pytest.fixture
async def koti(hass):
    k = types.SimpleNamespace(hass=hass, r=er.async_get(hass), d=dr.async_get(hass), h=Hallinta(hass, rajattu=lambda: k.rajattu), rajattu=False, tasot={})

    def laite(domain, tunnus, entry=None):
        if entry is None:
            entry = MockConfigEntry(domain=domain, unique_id=tunnus)
            entry.add_to_hass(hass)
        return entry, k.d.async_get_or_create(config_entry_id=entry.entry_id, identifiers={(domain, tunnus)})

    def lisaa(entry, l, dom, uid, luokka=None, tila="on", kategoria=None, nimi=None):
        e = k.r.async_get_or_create(dom, entry.domain, uid, config_entry=entry, device_id=l.id, original_device_class=luokka, entity_category=kategoria, suggested_object_id=uid.replace("-", "_").replace(":", "_"))
        if tila is not None:
            hass.states.async_set(e.entity_id, tila, {"friendly_name": nimi or uid, **({"device_class": luokka} if luokka else {})})
        return e.entity_id
    k.laite, k.lisaa = laite, lisaa
    k.zha = types.SimpleNamespace(last_seen=1000.0, lqi=61)
    k.h._zha_gateway = lambda: types.SimpleNamespace(devices={IEEE: k.zha})
    k.ze, k.zl = laite("zha", IEEE)
    k.liike = lisaa(k.ze, k.zl, "binary_sensor", "eteinen", "occupancy")
    lisaa(k.ze, k.zl, "sensor", "eteinen_battery", "battery", "71", er.EntityCategory.DIAGNOSTIC)
    lisaa(k.ze, k.zl, "button", "eteinen_identify", "identify", "unknown", er.EntityCategory.DIAGNOSTIC)
    k.se, k.sl = laite("shelly", "AABBCC")
    k.terassi = lisaa(k.se, k.sl, "binary_sensor", "AABBCC-motion", "motion")
    k.nappi = lisaa(k.se, k.sl, "button", "AABBCC-reboot", "restart", "unknown", er.EntityCategory.CONFIG)
    _, k.kanava = laite("shelly", "AABBCC-1", k.se)
    k.valo = lisaa(k.se, k.kanava, "light", "AABBCC-light", None, "on", None, "Terassin valo")
    o = suojatut.Suojatut(hass, Muisti())
    k.o = hass.data[suojatut.SUOJATUT_AVAIN] = o
    k.paina = async_mock_service(hass, "button", "press")
    return k


async def aja(k, toiminto, eid, **t):
    return await k.h.suorita(toiminto, {"entiteetti": eid, **t})


async def test_tila_kertoo_mitatun_eika_tarjoa_kaynnistysta_paristolaitteelle(koti):
    ok, v = await aja(koti, "tunnistin_tila", koti.liike)
    t = v["tunnistin"]
    assert ok and t["tila"] == "on" and t["kuultu"] == "1970-01-01T00:16:40+00:00" and t["lqi"] == 61 and t["paristo"] == 71
    assert t["esto"] is None and t["kaynnistyy"] is False and t["muut"] == []


async def test_zha_restart_luokka_ei_ole_kaynnistys(koti):
    koti.lisaa(koti.ze, koti.zl, "button", "eteinen-reboot", "restart", "unknown", er.EntityCategory.CONFIG)
    assert (await aja(koti, "tunnistin_tila", koti.liike))[1]["tunnistin"]["kaynnistyy"] is False
    assert await aja(koti, "tunnistin_kaynnista", koti.liike, vahvistus=True) == (False, {"syy": "tunnistin_ei_kaynnisty"})
    assert koti.paina == []


async def test_kysely_jaa_taustalle_ja_kulkee_kerran(koti):
    portti, kutsut = asyncio.Event(), []

    async def hidas(call):
        kutsut.append(call.data["entity_id"])
        await portti.wait()
    koti.hass.services.async_register("homeassistant", "update_entity", hidas)
    ok, v = await asyncio.wait_for(aja(koti, "tunnistin_kysy", koti.liike), 2)
    assert ok and v["tunnistin"]["kuultu"].startswith("1970-01-01T00:16:40")
    await aja(koti, "tunnistin_kysy", koti.liike)
    await asyncio.sleep(0.05)
    assert kutsut == [[koti.liike]]
    koti.zha.last_seen = 2000.0
    portti.set()
    await asyncio.sleep(0.05)
    assert (await aja(koti, "tunnistin_tila", koti.liike))[1]["tunnistin"]["kuultu"].startswith("1970-01-01T00:33:20")
    await aja(koti, "tunnistin_kysy", koti.liike)
    await asyncio.sleep(0.05)
    assert len(kutsut) == 2 and koti.paina == []


@pytest.mark.parametrize("dom,luokka,syy", [("lock", None, "turvalaite"), ("siren", None, "turvalaite"), ("binary_sensor", "smoke", "turvalaite"),
                                            ("binary_sensor", "moisture", "turvalaite"), ("binary_sensor", None, "ei_tiedossa")])
async def test_turvalaitteelle_ei_mitaan(koti, dom, luokka, syy):
    koti.lisaa(koti.se, koti.kanava, dom, "AABBCC-muu", luokka, None)
    assert (await aja(koti, "tunnistin_tila", koti.terassi))[1]["tunnistin"]["esto"] == syy
    for x in ("tunnistin_kysy", "tunnistin_kaynnista"):
        assert await aja(koti, x, koti.terassi, vahvistus=True) == (False, {"syy": "tunnistin_" + syy})
    assert koti.paina == []


async def test_kodin_halytyksen_tunnistin(koti):
    koti.hass.data["klevra_halytin"] = types.SimpleNamespace(h=types.SimpleNamespace(anturit=[{"entity": koti.liike, "laji": "liike"}]))
    assert (await aja(koti, "tunnistin_kysy", koti.liike))[1]["syy"] == "tunnistin_halytin"
    koti.hass.data["klevra_halytin"] = types.SimpleNamespace()
    assert (await aja(koti, "tunnistin_kysy", koti.liike))[1]["syy"] == "tunnistin_ei_tiedossa"


async def test_shelly_kaynnistyy_vain_vahvistettuna(koti):
    t = (await aja(koti, "tunnistin_tila", koti.terassi))[1]["tunnistin"]
    assert t["kaynnistyy"] is True and t["muut"] == ["Terassin valo"] and t["kuultu"] is None
    for v in ({}, {"vahvistus": "true"}, {"vahvistus": 1}):
        assert (await aja(koti, "tunnistin_kaynnista", koti.terassi, **v))[1]["syy"] == "vahvistus_puuttuu"
    assert koti.paina == []
    ok, _ = await aja(koti, "tunnistin_kaynnista", koti.terassi, vahvistus=True)
    assert ok and [c.data["entity_id"] for c in koti.paina] == [koti.nappi]


async def test_suojattu_laite_ei_kaynnisty(koti):
    await koti.o.aseta([{"id": koti.valo, "laji": "kodinkone"}])
    assert (await aja(koti, "tunnistin_tila", koti.terassi))[1]["tunnistin"]["kaynnistyy"] is False
    assert (await aja(koti, "tunnistin_kaynnista", koti.terassi, vahvistus=True))[1]["syy"] == "tunnistin_ei_kaynnisty"
    await koti.o.aseta([])
    koti.hass.data.pop(suojatut.SUOJATUT_AVAIN)          # luetteloa ei ole: ei tiedetä, onko laite suojattu
    assert (await aja(koti, "tunnistin_kaynnista", koti.terassi, vahvistus=True))[1]["syy"] == "tunnistin_ei_kaynnisty"
    assert koti.paina == []


async def test_vieras_kohde_ja_rajattu_koti(koti):
    ovi = koti.lisaa(koti.ze, koti.zl, "binary_sensor", "ovi", "door")
    assert (await aja(koti, "tunnistin_kysy", ovi))[1]["syy"] == "tunnistin_ei_tunnistin"
    assert (await aja(koti, "tunnistin_kysy", koti.valo))[1]["syy"] == "tunnistinta_ei_loydy"
    koti.rajattu = True
    for x in ("tunnistin_kysy", "tunnistin_kaynnista"):
        assert (await aja(koti, x, koti.terassi, vahvistus=True))[1]["syy"] == "vain_omistaja"
    assert koti.paina == []


def test_luettelo_ja_kaistat():
    assert {"tunnistin_tila", "tunnistin_kysy", "tunnistin_kaynnista"} <= set(const.HALLINTA_TOIMINNOT)
    k = rinnakkain.Tehtavajako.kaista
    assert [k({"toiminto": x}) for x in ("tunnistin_tila", "tunnistin_kysy", "tunnistin_kaynnista")] == ["luku", "nopea", "nopea"]
