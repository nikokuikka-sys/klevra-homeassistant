"""🎛️ IKEA TRÅDFRI E1810 oikealla Home Assistantilla: viisi painiketta yhdestä kanavasta, laitelaukaisin ja zha_event, himmennys portaittain. Keksityt laitteet."""
import json
import time
import types

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.helpers import device_registry as dr
from test_kytkinkohteet_ha import LAMPPU, PUH, RASIA, talo, valmis  # noqa: F401

from custom_components.klevra import kytkinkohteet as K, kytkinkohteet_ha as KH, kytkinyhteydet as Y, viisinappi as V
from custom_components.klevra.hallinta import Hallinta

IKEA = "00:0d:6f:ff:fe:00:00:10"
#: Tapahtumat niin kuin ZHA ne lähettää (args ja params), klusteri mukana.
EVENTIT = {
    ("keski", "lyhyt"): ("toggle", 6, {}), ("keski", "pitka"): ("release", 5, {"param1": 0}),
    ("ylos", "lyhyt"): ("step_with_on_off", 8, {"step_mode": 0, "step_size": 43, "transition_time": 5}), ("ylos", "pitka"): ("move_with_on_off", 8, {"move_mode": 0, "rate": 84}),
    ("alas", "lyhyt"): ("step", 8, {"step_mode": 1, "step_size": 43, "transition_time": 5}), ("alas", "pitka"): ("move", 8, {"move_mode": 1, "rate": 84}),
    ("vasen", "lyhyt"): ("press", 5, {"param1": 257, "param2": 13, "param3": 0}), ("vasen", "pitka"): ("hold", 5, {"param1": 3329, "param2": 0}),
    ("oikea", "lyhyt"): ("press", 5, {"param1": 256, "param2": 13, "param3": 0}), ("oikea", "pitka"): ("hold", 5, {"param1": 3328, "param2": 0}),
}


def quirkin_laukaisimet():
    from zhaquirks.ikea import fivebtnremote as Q

    return [c.device_automation_triggers for c in vars(Q).values() if isinstance(c, type) and c.__module__ == Q.__name__ and hasattr(c, "device_automation_triggers")]


def test_arvot_ovat_zha_quirksista():
    kaikki = quirkin_laukaisimet()
    assert len(kaikki) >= 5
    oma = {(ty, su): {"command": c, "cluster_id": kl, "endpoint_id": V.KANAVA, **({"params": p} if p else {})} for ty, su, c, kl, p in V.ELEET.values()}
    for q in kaikki:
        assert {k: {a: b for a, b in v.items()} for k, v in q.items()} == oma


@pytest.fixture(params=["laite", "tapahtuma"])
async def ikea(request, hass, talo, monkeypatch):  # noqa: F811
    talo.alusta.mock_state(hass, ConfigEntryState.LOADED)
    d = dr.async_get(hass).async_get_or_create(config_entry_id=talo.alusta.entry_id, identifiers={("zha", IKEA)}, name="Kaukosäädin", manufacturer="IKEA of Sweden", model="TRADFRI remote control")
    trig = dict(quirkin_laukaisimet()[0]) if request.param == "laite" else {}
    kl = {1: {"in": {0: 1, 1: 1}, "out": {5: 1, 6: 1, 8: 1}}}
    z = types.SimpleNamespace(is_coordinator=False, async_get_std_clusters=lambda: kl, device_automation_triggers=trig, last_seen=time.time(), lqi=120, rssi=-60)
    gw = types.SimpleNamespace(devices={IKEA: z}, groups={}, application_controller=types.SimpleNamespace(topology=types.SimpleNamespace(neighbors={})))
    monkeypatch.setattr("homeassistant.components.zha.helpers.get_zha_gateway", lambda _h: gw)
    monkeypatch.setattr("homeassistant.components.zha.device_trigger._get_device_trigger_data", lambda _h, _d: (IKEA, trig))
    talo.aseta(LAMPPU, "off", supported_color_modes=["brightness"])
    talo.ikea, talo.muoto = d.id, request.param

    async def nappi(painike, tapa="lyhyt"):
        c, k, p = EVENTIT[(painike, tapa)]
        hass.bus.async_fire("zha_event", {"device_ieee": IKEA, "device_id": d.id, "unique_id": f"{IKEA}:1:0x{k:04x}", "endpoint_id": 1, "cluster_id": k, "command": c, "args": list(p.values()), "params": p})
        await valmis(hass)

    async def _valo(call):
        talo.kutsut.append((call.data["entity_id"], dict(call.data)))
        if call.data["entity_id"] not in talo.rikki:
            talo.aseta(call.data["entity_id"], "on", call.context, brightness=round(call.data.get("brightness_pct", 100) * 2.55))

    hass.services.async_register("light", "turn_on", _valo)
    talo.nappi = nappi
    talo.l = lambda painike, teko="vaihto", tapa="lyhyt": {"laite_id": d.id, "painike": painike, "tapa": tapa, "teko": teko}
    return talo


def _pyynto(kohde, *l, **x):
    return {"nimi": "Kaukosäädin", "kohde": kohde, "laukaisimet": list(l), "sammuu_min": None, "kosteus_jatkaa": False, **x}


async def test_jokainen_painike_ohjaa_vain_omaansa(hass, ikea):
    ikea.aseta("switch.b", "off")
    for painike, tapa, kohde in (("keski", "lyhyt", PUH), ("vasen", "lyhyt", RASIA), ("oikea", "lyhyt", "switch.b"), ("vasen", "pitka", LAMPPU)):
        r = await ikea.tee("kytkinkohde_kirjoita", _pyynto(kohde, ikea.l(painike, tapa=tapa)))
        l = r["saanto"]["laukaisimet"][0]
        assert (l["laite_id"], l["painike"], l["tapa"], l["laitelaukaisin"]) == (ikea.ikea, painike, tapa, ikea.muoto == "laite") and "laite" not in l
    assert [x["triggers"][0]["trigger"] for x in ikea.rivit()] == [{"laite": "device", "tapahtuma": "event"}[ikea.muoto]] * 4
    tila = lambda: [ikea.tila(e) for e in (PUH, RASIA, "switch.b", LAMPPU)]
    await ikea.nappi("vasen")
    assert tila() == ["off", "on", "off", "off"]
    await ikea.nappi("oikea")
    assert tila() == ["off", "on", "on", "off"]
    await ikea.nappi("vasen", "pitka")
    assert tila() == ["off", "on", "on", "on"]
    for p, t in (("ylos", "lyhyt"), ("alas", "lyhyt"), ("keski", "pitka"), ("oikea", "pitka"), ("ylos", "pitka"), ("alas", "pitka")):
        await ikea.nappi(p, t)
    assert tila() == ["off", "on", "on", "on"]
    await ikea.nappi("keski")
    assert tila() == ["on", "on", "on", "on"]


async def test_varattu_painike_ja_kiellot(hass, ikea):
    await ikea.tee("kytkinkohde_kirjoita", _pyynto(RASIA, ikea.l("vasen")))
    assert await ikea.syy("kytkinkohde_kirjoita", _pyynto(PUH, ikea.l("vasen"))) == "painike_varattu"
    await ikea.tee("kytkinkohde_kirjoita", _pyynto(PUH, ikea.l("oikea")))
    for e in ("switch.kiuas", "switch.autolaturi", "switch.ulko_oven_lukko"):
        ikea.aseta(e, "off")
        assert await ikea.syy("kytkinkohde_kirjoita", _pyynto(e, ikea.l("keski"))) == "kohde_kielletty"
    assert len(ikea.rivit()) == 2


def _taso(talo):
    return round(hass_attr(talo) / 2.55)


def hass_attr(talo):
    return talo.hass.states.get(LAMPPU).attributes["brightness"]


async def test_himmennys_portaittain(hass, ikea, monkeypatch):
    await ikea.tee("kytkinkohde_kirjoita", _pyynto(LAMPPU, ikea.l("ylos", "kirkkaammaksi"), ikea.l("alas", "himmeammaksi")))
    await ikea.nappi("alas")
    assert ikea.tila(LAMPPU) == "off", "himmennys ei sytytä"
    await ikea.nappi("ylos")
    assert ikea.tila(LAMPPU) == "on" and _taso(ikea) == 20
    ikea.rikki.add(LAMPPU)                  # valon tila tulee myöhässä: portaat kertyvät silti
    for _ in range(2):
        await ikea.nappi("ylos")
    assert [x[1]["brightness_pct"] for x in ikea.kutsut[-2:]] == [40, 60]
    ikea.rikki.clear()
    monkeypatch.setattr(K, "PORRAS_MUISTI_S", 0)
    ikea.aseta(LAMPPU, "on", brightness=230)
    await ikea.nappi("ylos")
    assert _taso(ikea) == 100
    for odotus in (80, 60, 40, 20, 5, 5):
        await ikea.nappi("alas")
        assert _taso(ikea) == odotus and ikea.tila(LAMPPU) == "on", "himmennys ei sammuta"
    ikea.aseta(LAMPPU, "on", supported_color_modes=["onoff"])
    n = len(ikea.kutsut)
    await ikea.nappi("alas")
    assert len(ikea.kutsut) == n and ikea.tulos()["syy"] == "ei_himmenny"


async def test_himmennys_vain_himmenevalle(hass, ikea):
    assert next(x for x in (await ikea.tee("kytkinkohteet"))["kohteet"] if x["id"] == LAMPPU)["himmenee"] is True
    ikea.aseta(LAMPPU, "off", supported_color_modes=["onoff"])
    p = _pyynto(LAMPPU, ikea.l("ylos", "kirkkaammaksi"))
    assert await ikea.syy("kytkinkohde_kirjoita", p) == "ei_himmenny" and await ikea.syy("kytkinkohde_kokeile", p) == "ei_himmenny" and ikea.rivit() == []
    assert "himmenee" not in next(x for x in (await ikea.tee("kytkinkohteet"))["kohteet"] if x["id"] == LAMPPU)


async def test_kokeilu_kertoo_vaaran_painikkeen_ja_palauttaa(hass, ikea):
    ikea.aseta(LAMPPU, "on", brightness=128)
    await ikea.tee("kytkinkohde_kokeile", _pyynto(LAMPPU, ikea.l("ylos", "kirkkaammaksi"), ikea.l("alas", "himmeammaksi")))
    await ikea.nappi("oikea")
    k = (await ikea.tee("kytkinkohde_kokeile_tila"))["koe"]
    assert k["muu"] == {"painike": "oikea", "tapa": "lyhyt"} and all(p["kuultu"] is None for p in k["painikkeet"])
    await ikea.nappi("alas")
    k = (await ikea.tee("kytkinkohde_kokeile_tila"))["koe"]
    assert k["painikkeet"][1]["tulos"] == "paalla" and k["painikkeet"][0]["kuultu"] is None and _taso(ikea) == 30
    await ikea.tee("kytkinkohde_kokeile_lopeta")
    assert hass_attr(ikea) in (128, 255) and any(x[1].get("brightness") == 128 for x in ikea.kutsut if isinstance(x[1], dict)), "kirkkaus palautettiin"


async def test_historia_ja_kartta(hass, ikea):
    await ikea.tee("kytkinkohde_kirjoita", _pyynto(RASIA, ikea.l("vasen")))
    q = Y.hae(hass)
    await q.kaynnista()
    try:
        for (p, t) in EVENTIT:
            await ikea.nappi(p, t)
        assert {(r[2], r[3]) for r in q.loki.painallukset} == {(V.NUMERO[p], t) for p, t in EVENTIT}
        y = (await ikea.h._kytkin_yhteydet({}))["kytkin_yhteydet"]
    finally:
        q.lopeta()
        await valmis(hass)
    k = next(x for x in y["kytkimet"] if x["laite_id"] == ikea.ikea)
    assert k["kanavat"] == [1] and [x["nimi"] for x in k["painikkeet"]] == list(V.PAINIKKEET) and {"kanava": V.NUMERO["vasen"], "tapa": "pitka"} in k["laitteen_eleet"]
    a = next(x for x in y["automaatiot"] if x["kohteet"] == [RASIA])
    assert a["laukaisimet"] == [{"laite": ikea.ikea, "kanava": V.NUMERO["vasen"], "tapa": "lyhyt"}]
    assert json.dumps(y)


#: Home Assistant 2026.12.3:n (zha 2.5.2, zha-quirks 2.5.1) tapahtumaentiteetit tälle laitteelle: unique_id-pääte ja tyypit paketista. Asennettu testiympäristö on vanhempi, joten ne luodaan tässä.
UUDET = {"button_toggle": ["press_start", "long_press_start"], "button_dim_up": ["press_end", "long_press_start", "long_press_end"], "button_dim_down": ["press_end", "long_press_start", "long_press_end"],
         "button_left": ["press_end", "long_press_start", "long_press_end"], "button_right": ["press_end", "long_press_start", "long_press_end"]}


async def test_tapahtumaentiteetti_ei_ole_toinen_painallus(hass, ikea):
    from homeassistant.helpers import entity_registry as er

    k = ikea.h._kytkinkuuntelu()
    k._kuuntele()
    k.loki.tyhjenna()
    e = er.async_get(hass).async_get_or_create("event", "zha", f"{IKEA}-1-button_left", device_id=ikea.ikea).entity_id
    hass.states.async_set(e, "unknown", {"event_types": UUDET["button_left"]})
    await ikea.nappi("vasen")
    hass.states.async_set(e, time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime()), {"event_type": "press_end", "event_types": UUDET["button_left"]})
    await valmis(hass)
    assert [r[1:] for r in k.loki.painallukset] == [[ikea.ikea, V.NUMERO["vasen"], "lyhyt"]]


async def test_vanha_kanavasaanto_korvautuu_keskipainikkeella(hass, ikea):
    """Kartta oli luettu vanhalla lisäosalla: sääntö syntyi kanavalle 1. Siirrossa se poistuu, eikä sama painallus ohjaa kahta asiaa."""
    vanha = (await ikea.tee("kytkinkohde_kirjoita", _pyynto(RASIA, {"laite_id": ikea.ikea, "kanava": 1, "komento": "toggle", "teko": "vaihto"})))["saanto"]["tunnus"]
    assert await ikea.syy("kytkinkohde_kirjoita", _pyynto(PUH, ikea.l("keski"))) == "painike_varattu"
    r = await ikea.tee("kytkinkohde_kirjoita", {**_pyynto(PUH, ikea.l("keski")), "korvaa": [vanha]})
    assert r["korvattu"] == [vanha] and len(ikea.rivit()) == 1
    ennen = [ikea.tila(e) for e in (PUH, RASIA)]
    await ikea.nappi("keski")
    assert ikea.tila(PUH) != ennen[0] and ikea.tila(RASIA) == ennen[1]
