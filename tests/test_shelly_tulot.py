"""🔗 shelly_tulot (Niko 24.12.2026): vain luku, enintään 5 kerralla, ei herätystä, ei osoitteita eikä salaisuuksia."""
import asyncio
import json
import types

from test_silta import _lataa, hallinta

const = _lataa("const")
_lataa("shellyasetukset")
ST = _lataa("shellytulot")

CONFIG = {"input:0": {"id": 0, "type": "button", "name": "Salainen nimi", "enable": True}, "input:1": {"id": 1, "type": "switch", "enable": False},
          "switch:0": {"id": 0, "in_mode": "follow", "name": "Salainen rele"}, "switch:1": {"id": 1, "in_mode": "detached"},
          "wifi": {"sta": {"ssid": "KotiverkkoX", "pass": "wlan-salasana"}}, "script:1": {"name": "skripti", "code": "salainen koodi"}}
HOOKS = {"hooks": [
    {"id": 1, "cid": 0, "enable": True, "event": "input.button_push", "name": "valo", "urls": ["http://admin:pw@192.168.1.2/rpc/Switch.Toggle?id=0", "http://192.168.1.99/rpc/Light.Toggle?id=1"]},
    {"id": 2, "cid": 0, "enable": False, "event": "input.button_push", "urls": ["http://192.168.1.2/rpc/Switch.Toggle?id=0"]},
    {"id": 3, "cid": 0, "enable": True, "event": "switch.on", "urls": ["http://192.168.1.2/rpc/Switch.Toggle?id=0"]}]}


class Rpc:
    initialized, connected, gen = True, True, 3
    config = CONFIG

    def __init__(self, ip, kesto=0.0, virhe=None, laskuri=None):
        self.ip_address, self.kesto, self.virhe, self.kutsut, self.laskuri = ip, kesto, virhe, [], laskuri
        self.shelly = {"mac": "A8032AB12345"}

    async def call_rpc(self, metodi, params=None):
        self.kutsut.append(metodi)
        if self.laskuri is not None:
            self.laskuri["nyt"] += 1
            self.laskuri["max"] = max(self.laskuri["max"], self.laskuri["nyt"])
        await asyncio.sleep(self.kesto)
        if self.laskuri is not None:
            self.laskuri["nyt"] -= 1
        if self.virhe:
            raise self.virhe
        return HOOKS


class Block:
    initialized, ip_address = True, "192.168.1.70"
    settings = {"relays": [{"btn_type": "toggle", "name": "Salainen"}], "wifi_sta": {"ssid": "KotiverkkoX"}}

    def __init__(self):
        self.kutsut = []

    async def http_request(self, metodi, polku):
        self.kutsut.append((metodi, polku))
        return {"actions": {"btn_on_url": [{"index": 0, "enabled": True, "urls": ["http://192.168.1.2/relay/0?turn=on"]}]}}


def entry(i, rpc=None, block=None, **data):
    return types.SimpleNamespace(entry_id=f"e{i:03}", title="Salainen laite", data=data, disabled_by=None,
                                 runtime_data=types.SimpleNamespace(rpc=types.SimpleNamespace(device=rpc) if rpc else None, block=types.SimpleNamespace(device=block) if block else None))


def aja(entryt, tiedot=None, **kw):
    return asyncio.run(ST.lue_era(entryt, {e.entry_id: "laite_" + e.entry_id for e in entryt}, tiedot or {}, **kw))


def test_tulot_releet_ja_suorat_ilman_osoitteita():
    r1, r2, b = Rpc("192.168.1.1"), Rpc("192.168.1.2"), Block()
    r = aja([entry(1, r1), entry(2, r2), entry(3, block=b)])
    eka = r["laitteet"][0]
    assert eka["laite_id"] == "laite_e001" and eka["gen"] == 3
    assert eka["tulot"] == [{"id": 0, "tyyppi": "button", "pois": False}, {"id": 1, "tyyppi": "switch", "pois": True}]
    assert eka["releet"] == [{"id": 0, "in_mode": "follow"}, {"id": 1, "in_mode": "detached"}]
    assert eka["suorat"] == [{"tulo": 0, "kohde": "laite_e002", "kanava": 0}, {"tulo": 0, "kohde": "muu", "kanava": None}]
    assert r["laitteet"][2]["gen"] == 1 and r["laitteet"][2]["releet"] == [{"id": 0, "in_mode": "toggle"}] and r["laitteet"][2]["suorat"] == [{"tulo": 0, "kohde": "laite_e002", "kanava": 0}]
    teksti = json.dumps(r)
    for x in ("192.168", "admin", "pw", "Salainen", "wlan", "KotiverkkoX", "skripti", "koodi", "A8032AB12345", "a8032ab12345", "valo"):
        assert x not in teksti, x


def test_vain_lukukutsut():
    r1, b = Rpc("192.168.1.1"), Block()
    aja([entry(1, r1), entry(2, block=b)])
    assert r1.kutsut == ["Webhook.List"] and b.kutsut == [("get", "settings/actions")]


def test_nukkuvalta_ei_kysyta_mitaan_edes_hereilla():
    uni = Rpc("192.168.1.3")
    r = aja([entry(1, uni, sleep_period=3600)])
    assert uni.kutsut == [] and r["ohitetut"] == [{"laite_id": "laite_e001", "syy": "nukkuu"}] and r["laitteet"] == []


def test_puuttuva_ja_hidas_laite_eivat_kaada_muita():
    poissa, hidas, rikki = Rpc("192.168.1.4"), Rpc("192.168.1.5", kesto=5), Rpc("192.168.1.6", virhe=OSError("192.168.1.6 ei vastaa"))
    poissa.initialized = False
    irti = Rpc("192.168.1.7")
    irti.connected = False
    r = aja([entry(1, poissa), entry(2, hidas), entry(3, rikki), entry(4, irti), entry(5, Rpc("192.168.1.8"))], aikaraja=0.05)
    assert [x["syy"] for x in r["ohitetut"]] == ["ei_yhteytta", "ei_yhteytta"] and len(r["laitteet"]) == 3 and irti.kutsut == []
    assert [x["toiminnot_luettu"] for x in r["laitteet"]] == [False, False, True] and "192.168" not in json.dumps(r)


def test_enintaan_viisi_kerralla_ja_erat_kattavat_kaikki():
    laskuri = {"nyt": 0, "max": 0}
    entryt = [entry(i, Rpc(f"192.168.1.{i}", kesto=0.01, laskuri=laskuri)) for i in range(1, 13)]
    nahty, alku = [], 0
    while True:
        r = aja(list(reversed(entryt)), {"alku": alku, "maara": 50})
        assert r["yhteensa"] == 12 and r["luettu"] <= 5
        nahty += [x["laite_id"] for x in r["laitteet"]]
        alku += r["luettu"]
        if alku >= r["yhteensa"]:
            break
    assert laskuri["max"] == 5 and nahty == [f"laite_e{i:03}" for i in range(1, 13)]
    assert aja(entryt, {"alku": 99})["luettu"] == 0 and ST.rajat({"alku": -3, "maara": 0}) == (0, 1) and ST.rajat({"alku": "x", "maara": True}) == (0, 5) and ST.rajat(None) == (0, 5)


def test_rekisteroity():
    assert "shelly_tulot" in const.HALLINTA_TOIMINNOT and hasattr(hallinta.Hallinta, "_shelly_tulot")
