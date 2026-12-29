"""🔘 Opetettu kytkinmalli: laukaisimen tarkistus, tunnistus ja automaation rivi (kytkinoppi.py). Keksityt arvot."""
import pytest

from test_silta import _lataa

# Ilman Home Assistantia: CI:n tests-ajossa ei ole voluptuousia, jonka paketin __init__ tuo.
_lataa("suojatut")
O, K, KK = (_lataa(x) for x in ("kytkinoppi", "kytkinkohteet", "kytkinkuuntelu"))

IEEE = "00:11:22:33:44:55:66:77"


def zha(ele, komento, kanava=1, klusteri=6, **x):
    return {"ele": ele, "lahde": "zha", "komento": komento, "kanava": kanava, "klusteri": klusteri, **x}


NELJA = [{"paikka": 1, "laukaisimet": [zha("lyhyt", "on"), zha("pitka", "move_with_on_off", klusteri=8)]}, {"paikka": 2, "laukaisimet": [zha("lyhyt", "off")]},
         {"paikka": 3, "laukaisimet": [zha("lyhyt", "press", klusteri=5, params={"param1": 257})]}, {"paikka": 4, "laukaisimet": [zha("lyhyt", "press", klusteri=5, params={"param1": 256})]}]


def ev(komento, kanava=1, klusteri=6, **x):
    return {"device_ieee": IEEE, "endpoint_id": kanava, "cluster_id": klusteri, "command": komento, "args": [], "params": {}, **x}


def test_sama_kanava_eri_painikkeet():
    k = O.tarkista([{"avain": "acme|x4", "painikkeet": NELJA}])["acme|x4"]
    assert [KK.zha_painallus(e, oppi=k) for e in (ev("on"), ev("off"), ev("press", klusteri=5, params={"param1": 256, "param2": 13}), ev("move_with_on_off", klusteri=8, params={"rate": 84}))] == [
        {"kanava": 201, "tapa": "lyhyt"}, {"kanava": 202, "tapa": "lyhyt"}, {"kanava": 204, "tapa": "lyhyt"}, {"kanava": 201, "tapa": "pitka"}]
    # Tuntematon argumentti, toinen kanava ja toinen klusteri eivät ole opetettu painike.
    assert O.tunnista(k, ev("press", klusteri=5, params={"param1": 9})) is None and O.tunnista(k, ev("on", kanava=2)) is None and O.tunnista(k, ev("on", klusteri=8)) is None
    assert KK.zha_painallus(ev("toggle"), oppi=k) == {"kanava": 1, "tapa": "vaihto"}


def test_tarkin_ehto_voittaa():
    k = [{"paikka": 1, "laukaisimet": [zha("lyhyt", "step")]}, {"paikka": 2, "laukaisimet": [zha("lyhyt", "step", params={"step_mode": 1})]}]
    assert O.tunnista(k, ev("step", params={"step_mode": 1})) == (2, "lyhyt") and O.tunnista(k, ev("step", params={"step_mode": 0})) == (1, "lyhyt")


def test_sisakkaista_ehtoa_ei_vieda_automaatioon():
    """🔴 Automaatio ei valitse tarkinta ehtoa: väljempi laukeaisi myös toisesta painikkeesta."""
    k = [{"paikka": 1, "laukaisimet": [zha("lyhyt", "step", params={"a": 1})]}, {"paikka": 2, "laukaisimet": [zha("lyhyt", "step", params={"a": 1, "b": 2}), zha("pitka", "hold")]}]
    assert O.laukaisin(k, "o1", "lyhyt") is None and [p["ohjaa"] for p in O.painikkeet(k)] == [[], ["lyhyt", "pitka"]]
    # Myös saman painikkeen pitkä painallus, ja kanava, jota toinen laukaisin ei kerro.
    k = [{"paikka": 1, "laukaisimet": [zha("lyhyt", "press"), zha("pitka", "press", params={"pohjassa": 1})]}]
    assert O.painikkeet(k)[0]["ohjaa"] == ["pitka"]
    # Eri arvo, eri klusteri ja eri komento erottavat.
    assert all(O.painikkeet(NELJA)[i]["ohjaa"] for i in range(4))


def test_kirjaston_mallien_ohjaus_sailyy():
    """Zigbee2MQTT:n toiminnot eivät sekoitu Zigbee-tapahtumiin."""
    k = [{"paikka": 1, "laukaisimet": [zha("lyhyt", "on"), {"ele": "lyhyt", "lahde": "z2m", "toiminto": "on"}]}, {"paikka": 2, "laukaisimet": [zha("lyhyt", "off"), {"ele": "lyhyt", "lahde": "z2m", "toiminto": "off"}]}]
    assert [p["ohjaa"] for p in O.painikkeet(k)] == [["lyhyt"], ["lyhyt"]]


def test_siirra_koskee_vain_opetettua_painiketta():
    t = {"trigger": "event", "event_type": "zha_event", "event_data": O.tapahtuma(IEEE, O.laukaisin(NELJA, "o3", "lyhyt")), "variables": {"klevra_painike": "o3", "klevra_tapa": "lyhyt"}, "id": "vaihto"}
    oma = {"trigger": "event", "event_type": "zha_event", "event_data": {"device_ieee": IEEE, "endpoint_id": 1, "command": "on"}, "id": "vaihto"}
    r = {"id": "klevra_kohde_x", "triggers": [t, oma]}
    assert O.siirra(r, lambda _i: NELJA) == (r, []) and O.siirra(r, lambda _i: False) == (r, [])
    uusi, m = O.siirra(r, lambda _i: None)
    assert uusi["triggers"] == [oma] and m == [{"ieee": IEEE, "painike": "o3", "tapa": "lyhyt", "muutos": "poistuu"}]
    assert O.siirra({**r, "triggers": [t]}, lambda _i: None)[0] is None
    uusi, m = O.siirra(r, lambda _i: [{"paikka": 3, "laukaisimet": [zha("lyhyt", "uusi")]}])
    assert uusi["triggers"][0]["event_data"]["command"] == "uusi" and m[0]["muutos"] == "siirtyy" and r["triggers"][0] is t


@pytest.mark.parametrize("rikki", [
    None, {}, [{"avain": "a|b"}], [{"avain": "a|b", "painikkeet": []}], [{"avain": "a|b", "painikkeet": [{"paikka": 13, "laukaisimet": [zha("lyhyt", "on")]}]}],
    [{"avain": "a|b", "painikkeet": [{"paikka": True, "laukaisimet": [zha("lyhyt", "on")]}]}], [{"avain": "a|b", "painikkeet": [{"paikka": 1, "laukaisimet": [zha("muu", "on")]}]}],
    [{"avain": "a|b", "painikkeet": [{"paikka": 1, "laukaisimet": [zha("lyhyt", "on\n{{ x }}")]}]}], [{"avain": "a|b", "painikkeet": [{"paikka": 1, "laukaisimet": [zha("lyhyt", "on", kanava="1")]}]}],
    # Sama laukaisin kahdella painikkeella ja sama paikka kahdesti.
    [{"avain": "a|b", "painikkeet": [{"paikka": 1, "laukaisimet": [zha("lyhyt", "on")]}, {"paikka": 2, "laukaisimet": [zha("pitka", "on")]}]}],
    [{"avain": "a|b", "painikkeet": [{"paikka": 1, "laukaisimet": [zha("lyhyt", "on")]}, {"paikka": 1, "laukaisimet": [zha("lyhyt", "off")]}]}],
    [{"avain": "ok|ok", "painikkeet": NELJA}, {"avain": "a|b", "painikkeet": [{"paikka": 1, "laukaisimet": []}]}],
])
def test_virheellinen_hylataan_kokonaan(rikki):
    assert O.tarkista(rikki) is None


def test_raaka_ei_kerro_laitteen_omia_viesteja():
    assert O.raaka(ev("attribute_updated")) is None and O.raaka(ev("checkin")) is None and O.raaka({"command": 5}) is None
    r = O.raaka(ev("Outo_Komento", params={"a": 3}))
    assert r == {"lahde": "zha", "komento": "Outo_Komento", "kanava": 1, "klusteri": 6, "params": {"a": 3}} and IEEE not in str(r)
    assert O.raaka({**ev("x"), "args": [1, 2]})["args"] == [1, 2] and O.raaka({**ev("x"), "args": {"b": 1}})["args"] == {"b": 1}


def test_automaation_rivi_ja_takaisin():
    t = {"laukaisimet": [{"laite_id": "l1", "painike": "o3", "tapa": "lyhyt", "teko": "vaihto"}], "kohde": "light.a", "nimi": "N"}
    oppi = lambda l, p, e: O.laukaisin(NELJA, p, e) if l == "l1" else None  # noqa: E731
    s = K.tarkista(t, lambda _l: IEEE, oppi=oppi)
    r = K.rivi(s)
    assert r["triggers"][0]["event_data"] == {"device_ieee": IEEE, "endpoint_id": 1, "cluster_id": 5, "command": "press", "params": {"param1": 257}}
    l = K.lue(r)
    assert l["muokattu"] is False and l["laukaisimet"] == s["laukaisimet"]
    # Eri painikkeet samasta kanavasta ja komennosta ovat eri sääntöjä.
    assert s["tunnus"] != K.tarkista({**t, "laukaisimet": [{**t["laukaisimet"][0], "painike": "o4"}]}, lambda _l: IEEE, oppi=oppi)["tunnus"]
    for p, e in (("o5", "lyhyt"), ("o3", "tupla"), ("o13", "lyhyt"), ("o3", None)):
        with pytest.raises(K.KohdeVirhe):
            K.tarkista({**t, "laukaisimet": [{**t["laukaisimet"][0], "painike": p, "tapa": e}]}, lambda _l: IEEE, oppi=oppi)


def test_listana_tulevaa_arvoa_ei_viedä_automaatioon():
    k = [{"paikka": 1, "laukaisimet": [zha("lyhyt", "command_2", args=[1, 0])]}]
    assert O.laukaisin(k, "o1", "lyhyt") is None and O.painikkeet(k)[0]["ohjaa"] == [] and O.tunnista(k, ev("command_2", args=[1, 0])) == (1, "lyhyt") and O.tunnista(k, ev("command_2", args=[1, 1])) is None


def test_z2m_ja_avaimet():
    k = O.tarkista([{"avain": "a|b", "painikkeet": [{"paikka": 1, "laukaisimet": [{"ele": "lyhyt", "lahde": "z2m", "toiminto": "outo_a"}]}]}])["a|b"]
    assert O.painallus(O.tunnista_z2m(k, "outo_a")) == {"kanava": 201, "tapa": "lyhyt"} and O.tunnista_z2m(k, "outo_b") is None and O.painikkeet(k)[0]["ohjaa"] == []
    assert O.avaimet("d1", "  ACME  Oy ", "X|4") == ("laite:d1", "acme oy|x 4") and O.avaimet("d1", None, "X4") == ("laite:d1", "*|x4") and O.avaimet("d1", "A", None) == ("laite:d1",)


def test_automaatio_loytyy_opetetulle_painikkeelle():
    a = {"triggers": [{"trigger": "event", "event_type": "zha_event", "event_data": {"device_ieee": IEEE, "endpoint_id": 1, "cluster_id": 5, "command": "press", "params": {"param1": 257}}}]}
    assert KK.laukaisimet(a, {}, {IEEE: "l1"}, opit={"l1": NELJA}) == [{"laite": "l1", "kanava": 203, "tapa": "lyhyt"}]
    a["triggers"][0]["event_data"] = {"device_ieee": IEEE, "command": "recall"}
    assert KK.laukaisimet(a, {}, {IEEE: "l1"}, opit={"l1": NELJA}) == [{"laite": "l1", "kanava": None, "tapa": None}]
