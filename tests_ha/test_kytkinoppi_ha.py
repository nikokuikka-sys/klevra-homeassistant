"""🔘 Kytkimen opettaminen aidolla Home Assistantilla: raakalaukaisin vain opetettavalta, kartta kodin muistiin ja painike yhteyksiin. Keksityt laitteet."""
import asyncio
import json
import types

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.helpers import device_registry as dr
from test_kytkinkohteet_ha import LAMPPU, talo, valmis  # noqa: F401

from custom_components.klevra import kytkinyhteydet as Y
from custom_components.klevra.hallinta import Hallinta, Hylatty

OMA, MUU = "00:0d:6f:ff:fe:00:00:20", "00:0d:6f:ff:fe:00:00:21"


def z(ele, komento, klusteri=6, **x):
    return {"ele": ele, "lahde": "zha", "komento": komento, "kanava": 1, "klusteri": klusteri, **x}


KARTTA = [{"paikka": 1, "laukaisimet": [z("lyhyt", "on")]}, {"paikka": 2, "laukaisimet": [z("lyhyt", "outo_2", 64512, params={"nappi": 2})]}, {"paikka": 3, "laukaisimet": [z("lyhyt", "outo_2", 64512, params={"nappi": 3})]}]


@pytest.fixture
async def oppi(hass, talo, monkeypatch):  # noqa: F811
    talo.alusta.mock_state(hass, ConfigEntryState.LOADED)
    d = {i: dr.async_get(hass).async_get_or_create(config_entry_id=talo.alusta.entry_id, identifiers={("zha", i)}, name="Kytkin", manufacturer=v, model="X4") for i, v in ((OMA, "ACME"), (MUU, "Muu"))}
    kl = {1: {"in": {0: 1}, "out": {6: 1}}}
    zl = lambda: types.SimpleNamespace(is_coordinator=False, async_get_std_clusters=lambda: kl, device_automation_triggers={}, last_seen=1.0, lqi=100, rssi=-50)  # noqa: E731
    gw = types.SimpleNamespace(devices={OMA: zl(), MUU: zl()}, groups={}, application_controller=types.SimpleNamespace(topology=types.SimpleNamespace(neighbors={})))
    monkeypatch.setattr("homeassistant.components.zha.helpers.get_zha_gateway", lambda _h: gw)
    monkeypatch.setattr(Y, "KOE_ODOTUS_S", .1)
    k = Y.hae(hass)
    await k.kaynnista()
    talo.k, talo.d, talo.h2 = k, d, Hallinta(hass)

    async def paina(komento, ieee=OMA, klusteri=6, **p):
        hass.bus.async_fire("zha_event", {"device_ieee": ieee, "device_id": d[ieee].id, "endpoint_id": 1, "cluster_id": klusteri, "command": komento, "args": list(p.values()), "params": p})
        await valmis(hass)

    talo.paina = paina
    talo.zl = gw.devices
    yield talo
    k.lopeta()


async def test_raaka_vain_opettaessa_ja_vain_valitulta(oppi):
    k = (await oppi.h2._kytkin_kokeilu({"laite_id": oppi.d[OMA].id}))["kytkin_kokeilu"]
    assert k["opeta"] is False
    await oppi.paina("outo_2", klusteri=64512, nappi=2)
    await oppi.paina("on")
    r = oppi.k.koe_tila()["painallukset"]
    assert len(r) == 1 and "raaka" not in r[0]
    k = (await oppi.h2._kytkin_kokeilu({"laite_id": oppi.d[OMA].id, "opeta": True}))["kytkin_kokeilu"]
    assert k["opeta"] is True
    await oppi.paina("outo_2", klusteri=64512, nappi=2)
    await oppi.paina("outo_2", MUU, 64512, nappi=2)
    await oppi.paina("attribute_updated")
    await oppi.paina("off")
    await oppi.paina("off", MUU)
    r = oppi.k.koe_tila()["painallukset"]
    assert [(x["laite"] == oppi.d[OMA].id, x["tapa"], x.get("raaka", {}).get("komento")) for x in r] == [(True, "muu", "outo_2"), (True, "pois", "off"), (False, "pois", None)]
    assert r[0]["raaka"] == {"lahde": "zha", "komento": "outo_2", "kanava": 1, "klusteri": 64512, "params": {"nappi": 2}}
    # Tuntematon komento ei jää painallushistoriaan, eikä opettaminen ohjannut mitään.
    assert [p[3] for p in oppi.k.loki.painallukset] == ["paalle", "pois", "pois"] and oppi.kutsut == []


async def test_kartta_muistiin_ja_painikkeet(hass, oppi):
    with pytest.raises(Hylatty):
        await oppi.h2._kytkin_mallit({"tiiviste": "ab" * 8, "mallit": [{"avain": "acme|x4", "painikkeet": [{"paikka": 1, "laukaisimet": []}]}]})
    with pytest.raises(Hylatty):
        await oppi.h2._kytkin_mallit({"tiiviste": "", "mallit": []})
    r = await oppi.h2._kytkin_mallit({"tiiviste": "ab" * 8, "mallit": [{"avain": "acme|x4", "painikkeet": KARTTA}]})
    assert r == {"kytkin_mallit": {"tiiviste": "ab" * 8, "malleja": 1, "siirretty": 0}}
    await oppi.paina("outo_2", klusteri=64512, nappi=3)
    await oppi.paina("on", MUU)
    y = (await oppi.h2._kytkin_yhteydet({}))["kytkin_yhteydet"]
    json.dumps(y)
    k = {x["laite_id"]: x for x in y["kytkimet"]}
    oma, muu = k[oppi.d[OMA].id], k[oppi.d[MUU].id]
    assert y["mallit"] == "ab" * 8 and oma["valmistaja"] == "ACME" and [(p["kanava"], p["nimi"], p["sidottava"], p["ohjaa"]) for p in oma["painikkeet"]] == [
        (201, "o1", True, ["lyhyt"]), (202, "o2", False, ["lyhyt"]), (203, "o3", False, ["lyhyt"])]
    assert "painikkeet" not in muu and {(p["laite"], p["kanava"]) for p in y["painallukset"]} == {(oppi.d[OMA].id, 203), (oppi.d[MUU].id, 1)}
    # Säilyy uudelleenkäynnistyksen yli.
    uusi = Y.Kytkinkuuntelu(hass)
    await uusi.kaynnista()
    uusi.lopeta()
    assert uusi.opit == oppi.k.opit and uusi.opit_tiiviste == "ab" * 8
    # Laitteen oma opetus voittaa mallin, ja tyhjä lista poistaa kartan.
    await oppi.h2._kytkin_mallit({"tiiviste": "cd" * 8, "mallit": [{"avain": "acme|x4", "painikkeet": KARTTA}, {"avain": "laite:" + oppi.d[OMA].id, "painikkeet": KARTTA[:1]}]})
    assert len(oppi.k._oppi(oppi.d[OMA].id)) == 1
    await oppi.h2._kytkin_mallit({"tiiviste": "ef" * 8, "mallit": []})
    assert oppi.k._oppi(oppi.d[OMA].id) is None


async def test_opetettu_painike_ohjaa_valoa(hass, oppi):
    await oppi.h2._kytkin_mallit({"tiiviste": "ab" * 8, "mallit": [{"avain": "acme|x4", "painikkeet": KARTTA}]})
    oppi.aseta(LAMPPU, "off")
    s = {"nimi": "Valo", "laukaisimet": [{"laite_id": oppi.d[OMA].id, "painike": "o3", "tapa": "lyhyt", "teko": "vaihto"}], "kohde": LAMPPU, "sammuu_min": None, "kosteus_jatkaa": False}
    r = (await oppi.h2._kytkinkohde_kirjoita(s))["kytkinkohteet"]["saanto"]
    assert r["laukaisimet"][0]["painike"] == "o3" and r["laukaisimet"][0]["laite_id"] == oppi.d[OMA].id and not r["muokattu"]
    await valmis(hass)
    await oppi.paina("outo_2", klusteri=64512, nappi=2)
    assert oppi.kutsut == []
    await oppi.paina("outo_2", klusteri=64512, nappi=3)
    assert len(oppi.kutsut) == 1
    a = (await oppi.h2._kytkin_yhteydet({}))["kytkin_yhteydet"]["automaatiot"]
    assert [x["laukaisimet"] for x in a] == [[{"laite": oppi.d[OMA].id, "kanava": 203, "tapa": "lyhyt"}]]


def saanto(oppi, painike, tapa="lyhyt", kohde=LAMPPU):
    return {"nimi": f"Kytkin · {painike} → Valo", "laukaisimet": [{"laite_id": oppi.d[OMA].id, "painike": painike, "tapa": tapa, "teko": "vaihto"}], "kohde": kohde, "sammuu_min": None, "kosteus_jatkaa": False}


def malli(kartta, t="ab"):
    return {"tiiviste": t * 8, "mallit": [{"avain": "acme|x4", "painikkeet": kartta}]}


async def test_toinen_painike_ei_laukaise_saantoa(oppi):
    """🔴 o2:n tapahtuma täyttää myös o1:n ehdon: o1 ei ole ohjattavissa, eikä o2 laukaise mitään muuta kuin omansa."""
    await oppi.h2._kytkin_mallit(malli([{"paikka": 1, "laukaisimet": [z("lyhyt", "step", 8)]}, {"paikka": 2, "laukaisimet": [z("lyhyt", "step", 8, params={"step_mode": 1})]}]))
    oppi.aseta(LAMPPU, "off")
    with pytest.raises(Hylatty):
        await oppi.h2._kytkinkohde_kirjoita(saanto(oppi, "o1"))
    await oppi.h2._kytkinkohde_kirjoita(saanto(oppi, "o2"))
    await oppi.paina("step", klusteri=8, step_mode=0)
    assert oppi.kutsut == []
    await oppi.paina("step", klusteri=8, step_mode=1)
    assert len(oppi.kutsut) == 1


UUSI = [{"paikka": 1, "laukaisimet": [z("lyhyt", "on")]}, {"paikka": 2, "laukaisimet": [z("lyhyt", "outo_2", 64512, params={"nappi": 3})]}, {"paikka": 3, "laukaisimet": [z("lyhyt", "outo_2", 64512, params={"nappi": 2})]}]


async def test_uudelleenopetus_kysyy_ja_siirtaa_saannon(hass, oppi):
    await oppi.h2._kytkin_mallit(malli(KARTTA))
    oppi.aseta(LAMPPU, "off")
    for p in ("o1", "o3"):
        await oppi.h2._kytkinkohde_kirjoita(saanto(oppi, p))
    ennen = oppi.rivit()
    # Muuttumaton kartta ei kysy mitään.
    assert (await oppi.h2._kytkin_mallit({**malli(KARTTA, "cd"), "esikatselu": True}))["kytkin_mallit"] == {"muuttuvat": [], "vahvistus": None}
    e = (await oppi.h2._kytkin_mallit({**malli(UUSI, "cd"), "esikatselu": True}))["kytkin_mallit"]
    assert [(x["painike"], x["tapa"], x["muutos"], x["laite_id"], x["nimi"]) for x in e["muuttuvat"]] == [("o3", "lyhyt", "siirtyy", oppi.d[OMA].id, "Kytkin · o3 → Valo")]
    # Ilman vahvistusta tai väärällä tunnuksella mikään ei muutu.
    for x in ({}, {"vahvistus": "0" * 16}):
        with pytest.raises(Hylatty) as v:
            await oppi.h2._kytkin_mallit({**malli(UUSI, "cd"), **x})
        assert str(v.value) == "saannot_muuttuvat"
    assert oppi.rivit() == ennen and oppi.k.opit_tiiviste == "ab" * 8
    await oppi.paina("outo_2", klusteri=64512, nappi=3)
    assert len(oppi.kutsut) == 1
    r = (await oppi.h2._kytkin_mallit({**malli(UUSI, "cd"), "vahvistus": e["vahvistus"]}))["kytkin_mallit"]
    await valmis(hass)
    assert r == {"tiiviste": "cd" * 8, "malleja": 1, "siirretty": 1} and oppi.rivit()[0] == ennen[0]
    await oppi.paina("outo_2", klusteri=64512, nappi=3)
    assert len(oppi.kutsut) == 1
    await oppi.paina("outo_2", klusteri=64512, nappi=2)
    assert len(oppi.kutsut) == 2
    s = (await oppi.h2._kytkinkohde_saannot({}))["kytkinkohteet"]["saannot"]
    assert [(x["laukaisimet"][0]["painike"], x["muokattu"]) for x in s] == [("o1", False), ("o3", False)]
    # Sama painike korvaa siirretyn säännön, ei jää sen rinnalle.
    r = (await oppi.h2._kytkinkohde_kirjoita({**saanto(oppi, "o3"), "korvaa": [s[1]["tunnus"]]}))["kytkinkohteet"]
    assert r["korvattu"] == [s[1]["tunnus"]] and len(oppi.rivit()) == 2


async def test_poistuva_painike_vie_saantonsa(hass, oppi):
    await oppi.h2._kytkin_mallit(malli(KARTTA))
    oppi.aseta(LAMPPU, "off")
    await oppi.h2._kytkinkohde_kirjoita(saanto(oppi, "o3"))
    tyhja = {"tiiviste": "cd" * 8, "mallit": []}
    e = (await oppi.h2._kytkin_mallit({**tyhja, "esikatselu": True}))["kytkin_mallit"]
    assert [x["muutos"] for x in e["muuttuvat"]] == ["poistuu"]
    await oppi.h2._kytkin_mallit({**tyhja, "vahvistus": e["vahvistus"]})
    await valmis(hass)
    await oppi.paina("outo_2", klusteri=64512, nappi=3)
    assert oppi.kutsut == [] and oppi.rivit() == []


@pytest.mark.parametrize("vika", ["virhe", "hiljaa"])
async def test_levyvirhe_jattaa_vanhan_kartan_ja_saannot(hass, oppi, monkeypatch, vika):
    """Home Assistantin varasto voi nostaa virheen tai vain kirjata sen lokiin."""
    await oppi.h2._kytkin_mallit(malli(KARTTA))
    oppi.aseta(LAMPPU, "off")
    await oppi.h2._kytkinkohde_kirjoita(saanto(oppi, "o3"))
    ennen, kartta = oppi.rivit(), oppi.k.opit
    e = (await oppi.h2._kytkin_mallit({**malli(UUSI, "cd"), "esikatselu": True}))["kytkin_mallit"]

    async def rikki(_d):
        if vika == "virhe":
            raise OSError("levy täynnä")

    monkeypatch.setattr(oppi.k.varasto, "async_save", rikki)
    with pytest.raises(Hylatty if vika == "hiljaa" else OSError):
        await oppi.h2._kytkin_mallit({**malli(UUSI, "cd"), "vahvistus": e["vahvistus"]})
    await valmis(hass)
    assert oppi.k.opit is kartta and oppi.k.opit_tiiviste == "ab" * 8 and oppi.rivit() == ennen
    await oppi.paina("outo_2", klusteri=64512, nappi=3)
    assert len(oppi.kutsut) == 1


async def test_opetetun_painikkeen_kokeilu(hass, oppi):
    await oppi.h2._kytkin_mallit({"tiiviste": "ab" * 8, "mallit": [{"avain": "acme|x4", "painikkeet": KARTTA}]})
    oppi.aseta(LAMPPU, "off")
    s = {"nimi": "Valo", "laukaisimet": [{"laite_id": oppi.d[OMA].id, "painike": "o3", "tapa": "lyhyt", "teko": "vaihto"}], "kohde": LAMPPU, "sammuu_min": None, "kosteus_jatkaa": False}
    await oppi.h2._kytkinkohde_kokeile(s)
    await oppi.paina("outo_2", klusteri=64512, nappi=2)
    k = (await oppi.h2._kytkinkohde_kokeile_tila({}))["kytkinkohteet"]["koe"]
    assert k["painikkeet"][0]["kuultu"] is None and oppi.kutsut == []
    await oppi.paina("on")
    assert (await oppi.h2._kytkinkohde_kokeile_tila({}))["kytkinkohteet"]["koe"]["muu"]["komento"] == "on"
    await oppi.paina("outo_2", klusteri=64512, nappi=3)
    k = (await oppi.h2._kytkinkohde_kokeile_tila({}))["kytkinkohteet"]["koe"]
    assert k["painikkeet"][0]["kuultu"] is not None and len(oppi.kutsut) == 1
    await oppi.h2._kytkinkohde_kokeile_lopeta({"id": k["id"]})


async def test_laitteen_omat_laukaisimet(oppi):
    """Palvelin päättelee painikkeet niistä, kun mallia ei ole kirjastossa. Liian pitkä lista ei ole kytkin."""
    oppi.zl[OMA].device_automation_triggers = {("remote_button_short_press", "button_1"): {"command": "on", "endpoint_id": 1, "cluster_id": 6}, ("remote_button_long_press", "button_2"): {"command": "outo_2", "params": {"nappi": 2}}, ("remote_button_short_press", "button_3"): {"endpoint_id": 1}, ("device_offline", "device_offline"): {"device_event_type": "device_offline"}}
    oppi.zl[MUU].device_automation_triggers = {("remote_button_short_press", f"button_{i}"): {"command": f"p{i}"} for i in range(61)}
    k = {x["laite_id"]: x for x in (await oppi.h2._kytkin_yhteydet({}))["kytkin_yhteydet"]["kytkimet"]}
    assert k[oppi.d[OMA].id]["laukaisimet"] == [["remote_button_short_press", "button_1", {"lahde": "zha", "komento": "on", "kanava": 1, "klusteri": 6}], ["remote_button_long_press", "button_2", {"lahde": "zha", "komento": "outo_2", "params": {"nappi": 2}}]]
    assert "laukaisimet" not in k[oppi.d[MUU].id]


async def test_peruutus_ei_jata_vaihtoa_kesken(hass, oppi, monkeypatch):
    """Pyyntö perutaan, kun säännöt on jo kirjoitettu: kartta tallentuu silti samalla kertaa."""
    await oppi.h2._kytkin_mallit(malli(KARTTA))
    await oppi.h2._kytkinkohde_kirjoita(saanto(oppi, "o3"))
    e = (await oppi.h2._kytkin_mallit({**malli(UUSI, "cd"), "esikatselu": True}))["kytkin_mallit"]
    ennen, kirjoitettu, jatka, aito = oppi.rivit(), asyncio.Event(), asyncio.Event(), oppi.k.aseta_mallit

    async def hidas(*a):
        kirjoitettu.set()
        await jatka.wait()
        return await aito(*a)

    monkeypatch.setattr(oppi.k, "aseta_mallit", hidas)
    t = asyncio.ensure_future(oppi.h2._kytkin_mallit({**malli(UUSI, "cd"), "vahvistus": e["vahvistus"]}))
    await kirjoitettu.wait()
    t.cancel()
    for _ in range(5):
        await asyncio.sleep(0)
    kesken = not t.done()
    jatka.set()
    assert kesken   # peruutus odottaa: automaatiolukko ei vapaudu kesken vaihdon
    with pytest.raises(asyncio.CancelledError):
        await t
    await valmis(hass)
    assert oppi.rivit() != ennen and oppi.k.opit_tiiviste == "cd" * 8


async def test_outo_automaatiotiedosto_ei_vaihda_karttaa(hass, oppi):
    """Tiedosto ei ole hetken lista: sääntöjä ei nähdä, joten opetettu kartta ei vaihdu. Ensimmäinen kartta tallentuu."""
    def outo():
        raise Hylatty("automaatiotiedosto_ei_lista")

    aito, oppi.h2._lue_automaatiot = oppi.h2._lue_automaatiot, outo
    await oppi.h2._kytkin_mallit(malli(KARTTA))
    kartta = oppi.k.opit
    with pytest.raises(Hylatty) as v:
        await oppi.h2._kytkin_mallit(malli(UUSI, "cd"))
    assert str(v.value) == "automaatiotiedosto_ei_lista" and oppi.k.opit is kartta and oppi.k.opit_tiiviste == "ab" * 8
    oppi.h2._lue_automaatiot = aito
