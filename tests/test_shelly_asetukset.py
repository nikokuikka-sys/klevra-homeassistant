"""🔌 HALLINTA 68 (Home 1 18.12.2026): shelly_asetukset – Shelly-laitteiden input-tyypit, in_mode ja laitteen omat
paikalliset toiminnot vain luettavaksi. Ei salaisuuksia: URL:stä vain isäntä, metodi ja id/on/turn."""
import asyncio
import json
import types

from test_silta import _lataa, hallinta

const = _lataa("const")
SA = _lataa("shellyasetukset")


def test_url_kohde_ei_salaisuuksia():
    k = SA.url_kohde("http://admin:salainen@192.168.1.50:8080/rpc/Switch.Set?id=0&on=true&auth=tokeni123")
    assert k == {"isanta": "192.168.1.50", "metodi": "Switch.Set", "parametrit": {"id": "0", "on": "true"}, "muita_parametreja": True}
    assert "salainen" not in json.dumps(k) and "tokeni123" not in json.dumps(k) and "8080" not in json.dumps(k)
    assert SA.url_kohde("http://10.0.0.7/relay/0?turn=toggle") == {"isanta": "10.0.0.7", "metodi": "relay/0", "parametrit": {"turn": "toggle"}, "muita_parametreja": False}
    assert SA.url_kohde("ftp://x/y") is None and SA.url_kohde("") is None and SA.url_kohde(None) is None


RPC_CONFIG = {
    "sys": {"device": {"name": "Eteinen"}},
    "input:0": {"id": 0, "type": "button", "name": "Kytkin", "enable": True},
    "input:1": {"id": 1, "type": "switch", "name": None},
    "switch:0": {"id": 0, "in_mode": "detached", "name": "Rele"},
    "wifi": {"sta": {"pass": "wlan-salasana"}},
}
HOOKS = {"hooks": [{"id": 1, "cid": 0, "enable": True, "event": "input.button_push", "name": "valo",
                    "urls": ["http://192.168.1.51/rpc/Switch.Toggle?id=0", "http://u:p@192.168.1.52/rpc/Switch.Set?id=1&on=false"]}],
         "rev": 3}


def test_rpc_kooste():
    k = SA.rpc_kooste("Eteinen", "SNSW-001X16EU", 2, "A8:03:2A:B1:23:45", "192.168.1.50", RPC_CONFIG, HOOKS)
    assert k["mac"] == "a8032ab12345" and k["gen"] == 2 and k["toiminnot_luettu"] is True
    assert k["inputit"] == [{"id": 0, "tyyppi": "button", "nimi": "Kytkin", "kaytossa": True}, {"id": 1, "tyyppi": "switch", "nimi": None, "kaytossa": True}]
    assert k["kytkimet"] == [{"id": 0, "laji": "switch", "in_mode": "detached", "nimi": "Rele"}]
    t = k["toiminnot"][0]
    assert t["tapahtuma"] == "input.button_push" and t["cid"] == 0
    assert [x["isanta"] for x in t["kohteet"]] == ["192.168.1.51", "192.168.1.52"] and t["kohteet"][1]["parametrit"] == {"id": "1", "on": "false"}
    assert "wlan-salasana" not in json.dumps(k) and ":p@" not in json.dumps(k)
    assert SA.rpc_kooste("x", "m", 2, None, None, {}, None)["toiminnot_luettu"] is False


def test_block_kooste_gen1():
    settings = {"relays": [{"name": "Valo", "btn_type": "detached"}, {"btn_type": "toggle"}], "login": {"password": "salainen"}}
    actions = {"actions": {"btn1_on_url": [{"index": 0, "enabled": True, "urls": ["http://192.168.1.60/relay/0?turn=on"]}],
                           "out_off_url": [{"index": 0, "enabled": False, "urls": []}]}}
    k = SA.block_kooste("Sauna", "SHSW-25", "E8DB84AABBCC", "192.168.1.61", settings, actions)
    assert k["gen"] == 1 and k["kytkimet"][0] == {"id": 0, "in_mode": "detached", "nimi": "Valo"} and k["kytkimet"][1]["in_mode"] == "toggle"
    assert k["toiminnot"] == [{"tapahtuma": "btn1_on_url", "cid": 0, "kaytossa": True, "ehtoja": False, "muita_parametreja": False,
                               "kohteet": [{"isanta": "192.168.1.60", "metodi": "relay/0", "parametrit": {"turn": "on"}, "muita_parametreja": False}]}]
    assert "salainen" not in json.dumps(k)


def _hook(**x):
    return SA.rpc_kooste("x", "m", 3, None, None, {}, {"hooks": [{"id": 1, "cid": 0, "enable": True, "event": "input.button_push", "name": "valo", "ssl_ca": "*",
                                                                  "urls": ["http://192.168.1.51/rpc/Light.Toggle?id=0"], **x}]})["toiminnot"][0]


def test_ehdot_ja_muut_parametrit_kerrotaan_ilman_arvoja():
    """🔀 Kaksoisohjaus (Niko 28.12.2026): palvelin ei saa pitää ehdollista tai muuta tekevää toimintoa pilviautomaation vastineena."""
    t = _hook()
    assert t["ehtoja"] is False and t["muita_parametreja"] is False
    assert _hook(condition=None, active_between=[], repeat_period=0)["ehtoja"] is False, "tyhjä ehto ei ole ehto"
    for x in ({"condition": "ev.tC > 21.7"}, {"active_between": ["21:43", "06:17"]}, {"repeat_period": 37}, {"uusi_kentta": "salasana1"}):
        t = _hook(**x)
        assert t["ehtoja"] is True, x
        assert not any(a in json.dumps(t) for a in ("21.7", "21:43", "37", "salasana1", "uusi_kentta")), "arvoja ei palauteta"
    for u in ("http://192.168.1.51/rpc/Light.Set?id=0&on=true&brightness=31", "http://192.168.1.51/rpc/Light.Set?id=0&on=true&toggle_after=31",
              "http://192.168.1.51:8131/rpc/Light.Toggle?id=0", "http://192.168.1.51/rpc/Light.Toggle?id=0&id=1", "http://192.168.1.51/rpc/Light.Set?id=0&on="):
        t = _hook(urls=[u])
        assert t["muita_parametreja"] is True and t["kohteet"][0]["muita_parametreja"] is True, u
        assert "31" not in json.dumps(t["kohteet"][0]["parametrit"]) and "brightness" not in json.dumps(t) and "8131" not in json.dumps(t)
    assert _hook(urls=["http://192.168.1.51/rpc/Light.Toggle?id=0", "coap://muu"])["muita_parametreja"] is True, "lukematon osoite kerrotaan"
    assert _hook(urls=["http://192.168.1.51/rpc/Light.Toggle?id=0"] * 6)["muita_parametreja"] is True, "kuudes osoite ei mahdu listaan"
    assert _hook(urls=["http://192.168.1.51:80/rpc/Light.Toggle?id=0"])["muita_parametreja"] is False, "oletusportti ei ole muuta"


def test_gen1_aikavali_on_ehto():
    def t(urls, **x):
        return SA.block_kooste("x", "m", None, None, {}, {"actions": {"btn1_shortpush_url": [{"index": 0, "enabled": True, "urls": urls, **x}]}})["toiminnot"][0]
    u = "http://192.168.1.60/relay/0?turn=toggle"
    assert t([u])["ehtoja"] is False and t([{"url": u}])["ehtoja"] is False
    k = t([{"url": u, "int": "2143-0617"}])
    assert k["ehtoja"] is True and "2143" not in json.dumps(k) and k["muita_parametreja"] is False
    assert t([u + "&timer=31"])["muita_parametreja"] is True


class Rpc:
    initialized = True
    model, gen, ip_address = "S3SW-001X16EU", 3, "192.168.1.50"
    shelly = {"mac": "A8032AB12345"}
    config = RPC_CONFIG

    def __init__(self):
        self.kutsut = []

    async def call_rpc(self, metodi, params=None):
        self.kutsut.append(metodi)
        return HOOKS


class Block:
    initialized = True
    model, ip_address = "SHSW-1", "192.168.1.70"
    shelly = {"mac": "E8DB84000001"}
    settings = {"relays": [{"btn_type": "edge"}]}

    async def http_request(self, metodi, polku):
        assert (metodi, polku) == ("get", "settings/actions")
        raise OSError("ei vastaa")


def _hass(entryt):
    ce = types.SimpleNamespace(async_entries=lambda domain=None: entryt if domain == "shelly" else [])
    return types.SimpleNamespace(config=types.SimpleNamespace(components=set()), config_entries=ce)


def test_toiminto_lukee_vain():
    rpc = Rpc()
    e1 = types.SimpleNamespace(title="Eteinen", runtime_data=types.SimpleNamespace(rpc=types.SimpleNamespace(device=rpc), block=None))
    e2 = types.SimpleNamespace(title="Sauna", runtime_data=types.SimpleNamespace(rpc=None, block=types.SimpleNamespace(device=Block())))
    nukkuu = Rpc()
    nukkuu.initialized = False
    e3 = types.SimpleNamespace(title="H&T", runtime_data=types.SimpleNamespace(rpc=types.SimpleNamespace(device=nukkuu), block=None))
    e4 = types.SimpleNamespace(title="Rikki", runtime_data=None)
    h = hallinta.Hallinta(_hass([e1, e2, e3, e4]))
    r = asyncio.run(h._shelly_asetukset({}))
    assert [x["nimi"] for x in r["laitteet"]] == ["Eteinen", "Sauna"] and r["shelly_integraatio"] is True
    assert rpc.kutsut == ["Webhook.List"], "vain lukukutsu laitteelle"
    assert r["laitteet"][1]["toiminnot_luettu"] is False and r["laitteet"][1]["kytkimet"][0]["in_mode"] == "edge"
    assert [x["nimi"] for x in r["ohitetut"]] == ["H&T", "Rikki"]
    assert "wlan-salasana" not in json.dumps(r)


def test_rekisteroity_ja_versio():
    assert "shelly_asetukset" in const.HALLINTA_TOIMINNOT and const.HALLINTA_VERSIO >= 68
    assert hasattr(hallinta.Hallinta, "_shelly_asetukset")


def test_tulon_kaanteisyys_luetaan():
    k = SA.rpc_kooste("x", "m", 2, None, None, {"input:0": {"type": "button", "invert": True}, "input:1": {"type": "button", "invert": False}, "input:2": {"type": "button"}}, None)
    assert [i.get("kaanteinen", "puuttuu") for i in k["inputit"]] == [True, False, "puuttuu"]
    t = _lataa("shellytulot").tiivista(k, "l", lambda x: None)
    assert [i.get("kaanteinen", "puuttuu") for i in t["tulot"]] == [True, False, "puuttuu"]


def test_toiminto_jonka_osoitetta_ei_voi_lukea_nakyy():
    k = SA.rpc_kooste("x", "m", 2, None, None, {}, {"hooks": [{"id": 1, "cid": 0, "enable": True, "event": "input.button_push", "urls": ["${status}"]}]})
    assert k["toiminnot"][0]["kohteet"] == [] and k["toiminnot"][0]["muita_parametreja"] is True
    assert _lataa("shellytulot").tiivista(k, "l", lambda x: None)["suorat"] == [{"tulo": 0, "kohde": "muu", "kanava": None}]


def test_poissa_oleva_laite_kertoo_tunnuksen_ja_osoitteen():
    e = types.SimpleNamespace(title="Rele", unique_id="A8:03:2A:B1:23:45", data={"host": "192.168.7.41", "password": "salainen"})
    assert SA.ohitettu(e, "ei_yhteytta") == {"nimi": "Rele", "syy": "ei_yhteytta", "mac": "a8032ab12345", "ip": "192.168.7.41"}
    assert SA.ohitettu(types.SimpleNamespace(title="X"), "s") == {"nimi": "X", "syy": "s", "mac": None, "ip": None}
