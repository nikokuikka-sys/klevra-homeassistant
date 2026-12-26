"""🛟 Shellyjen verkkokartta: vain luku, laite kerrallaan, ei osoitteita eikä verkkojen nimiä, yhteyden tarkistus haun jälkeen."""
import asyncio
import hashlib
import hmac
import json
import sys
from types import SimpleNamespace as N

import pytest

from test_silta import _lataa, const, hallinta

VK = _lataa("shellyverkkokartta")
rinnakkain = _lataa("rinnakkain")

SUOLA, VARA, KOTI, VIERAS = "00112233445566778899aabbccddeeff", "Varäverkko IoT", "KotiVerkko", "Naapurin netti"
VERKKO = {"suola": SUOLA, "tiiviste": hmac.new(bytes.fromhex(SUOLA), VARA.encode(), hashlib.sha256).hexdigest()}
IP, BSSID = "192.168.7.41", "aa:bb:cc:dd:ee:01"


def mac(i):
    return f"a8032ab100{i:02x}"


def tulos(*rivit):
    return {"results": [{"ssid": s, "bssid": BSSID, "auth": 3, "channel": 6, "rssi": r} for s, r in rivit]}


class DeviceConnectionError(Exception):
    pass


class RpcCallError(Exception):
    def __init__(self, code):
        super().__init__(f"{code} {IP}")
        self.code = code


class Rpc:
    initialized = True

    def __init__(self, haku=None, tila=None, virhe=None, jalkeen=None, kesto=0, katkeaa=False, laskuri=None, wifi=None):
        self.config = {"wifi": wifi} if wifi is not None else {}
        self.connected, self.kutsut, self.haettu = True, [], False
        self.haku, self.virhe, self.jalkeen, self.kesto, self.katkeaa, self.laskuri = haku or tulos((KOTI, -50)), virhe, jalkeen, kesto, katkeaa, laskuri
        self.tila = tila or {"sta_ip": IP, "status": "got ip", "ssid": KOTI, "bssid": BSSID, "rssi": -61}

    async def call_rpc(self, metodi, params=None, timeout=10):
        self.kutsut.append(metodi)
        if metodi == "WiFi.GetStatus":
            if self.haettu and self.jalkeen:
                raise self.jalkeen
            return self.tila
        assert metodi == "WiFi.Scan" and params is None, metodi
        self.haettu = True
        if self.laskuri is not None:
            self.laskuri["nyt"] += 1
            self.laskuri["max"] = max(self.laskuri["max"], self.laskuri["nyt"])
        await asyncio.sleep(self.kesto)
        if self.laskuri is not None:
            self.laskuri["nyt"] -= 1
        if self.katkeaa:
            self.connected = False
        if self.virhe:
            raise self.virhe
        return self.haku


def entry(i, rpc=None, block=None, **kw):
    return N(entry_id=f"e{i}", unique_id=mac(i).upper(), disabled_by=None, data={"host": IP, **kw},
             runtime_data=N(rpc=N(device=rpc) if rpc else None, block=N(device=block) if block else None))


def h(entryt, monkeypatch):
    kielto = lambda *a, **k: pytest.fail("ei saa muuttaa")  # noqa: E731
    rekisteri = N(async_get=lambda hass: "dr", async_entries_for_config_entry=lambda dr, eid: [N(id=f"ala_{eid}", via_device_id=f"laite_{eid}"), N(id=f"laite_{eid}", via_device_id=None)])
    for nimi, m in (("homeassistant", N()), ("homeassistant.helpers", N(device_registry=rekisteri)), ("homeassistant.helpers.device_registry", rekisteri)):
        monkeypatch.setitem(sys.modules, nimi, m)
    return hallinta.Hallinta(N(config_entries=N(async_entries=lambda d: entryt, async_update_entry=kielto, async_reload=kielto)))


def pyynto(*nrot, **kw):
    return {"laitteet": [{"id": f"l{i}", "mac": mac(i)} for i in nrot], "verkko": VERKKO, **kw}


def aja(hh, tiedot):
    return asyncio.run(hh._shelly_verkkokartta(tiedot))["verkkokartta"]


def test_signaalit_varaverkko_ja_naapurit_laitetunnuksin(monkeypatch):
    r = Rpc(tulos((KOTI, -60), (VARA, -74), (VARA, -70), (VIERAS, -80), (None, -40), (f"ShellyPlus1-{mac(2).upper()}", -66),
                  (f"ShellyPlus1-{mac(2).upper()}", -71), (f"ShellyPro4PM-{mac(1).upper()}", -30), ("ShellyPlus1-FFFFFFFFFFFF", -45)))
    t = aja(h([entry(1, r), entry(2, Rpc())], monkeypatch), pyynto(1))[0]
    assert r.kutsut == ["WiFi.GetStatus", "WiFi.Scan", "WiFi.GetStatus"]
    assert t["tulos"] == "valmis" and t["rssi"] == -61 and t["vara"] == {"nakyy": True, "rssi": -70} and t["on_varaverkossa"] is False
    assert t["naapurit"] == [{"laite_id": "laite_e2", "rssi": -66}]   # ei itseään, ei vierasta Shellyä, vahvin lukema
    assert t["yhteys"] == "sailyi" and t["vastasi_jalkeen"] is True and t["haku_ms"] >= 0 and t["verkkoja"] == 9


def test_tulos_ei_vuoda_osoitteita_eika_verkkojen_nimia(monkeypatch, caplog):
    laitteet = [entry(1, Rpc(tulos((VARA, -70), (VIERAS, -80), (f"ShellyPlus1-{mac(2)}", -66)))), entry(2, Rpc(virhe=RuntimeError(f"{IP} {KOTI} {mac(2)}"))),
                entry(3, Rpc(haku={"results": KOTI}))]
    s = json.dumps(aja(h(laitteet, monkeypatch), pyynto(1, 2, 3)), ensure_ascii=False) + caplog.text
    for x in (IP, "192.168", BSSID, KOTI, VARA, VIERAS, "ShellyPlus1", "a8032a", "A8032A", SUOLA, VERKKO["tiiviste"]):
        assert x not in s, x
    assert '"syy": "RuntimeError"' in s and '"syy": "ValueError"' in s


def test_varaverkko_ei_nay_ja_ei_kysytty_ovat_eri_asia(monkeypatch):
    hh = h([entry(1, Rpc())], monkeypatch)
    assert aja(hh, pyynto(1))[0]["vara"] == {"nakyy": False, "rssi": None}
    t = aja(hh, pyynto(1, verkko=None))[0]
    assert t["vara"] is None and t["on_varaverkossa"] is None
    assert aja(h([entry(1, Rpc(tila={"ssid": VARA, "rssi": -55}))], monkeypatch), pyynto(1))[0]["on_varaverkossa"] is True


def wifi(ap, paalla=True, sta=KOTI, sta1=None, sta1_paalla=False):
    return {"ap": {"ssid": ap, "enable": paalla, "is_open": False}, "sta": {"ssid": sta, "enable": True}, "sta1": {"ssid": sta1, "enable": sta1_paalla}}


def test_uudelleen_nimetty_naapuri_tunnistetaan_muistin_asetuksista(monkeypatch):
    r = Rpc(tulos(("Eteisen valo", -66), ("Sama nimi", -50), (KOTI, -40), ("Oma", -20)), wifi=wifi("Oma"))
    muut = [entry(2, Rpc(wifi=wifi("Eteisen valo"))), entry(3, Rpc(wifi=wifi("Sama nimi"))), entry(4, Rpc(wifi=wifi("Sama nimi"))), entry(5, Rpc(wifi=wifi(KOTI)))]
    t = aja(h([entry(1, r), *muut], monkeypatch), pyynto(1))[0]
    assert t["naapurit"] == [{"laite_id": "laite_e2", "rssi": -66}]   # kahden laitteen nimi, kodin verkon nimi ja oma verkko eivät kelpaa
    assert "Eteisen" not in json.dumps(t) and [len(x.runtime_data.rpc.device.kutsut) for x in muut] == [0, 0, 0, 0]


def test_oma_verkko_ja_wifi2_muistista(monkeypatch):
    def k(w):
        t = aja(h([entry(1, Rpc(wifi=w))], monkeypatch), pyynto(1))[0]
        return t["oma_verkko"], t["wifi2"]
    assert k(wifi("x")) == (True, False) and k(wifi("x", paalla=False, sta1_paalla=True)) == (False, True) and k(wifi("x", sta1="toinen")) == (True, True)
    assert k(None) == (None, None) and k({"ap": None, "sta1": None}) == (None, None)


def test_yhteys_haun_jalkeen(monkeypatch):
    def y(rpc):
        t = aja(h([entry(1, rpc)], monkeypatch), pyynto(1))[0]
        return t["tulos"], t["yhteys"], t["vastasi_jalkeen"]
    assert y(Rpc()) == ("valmis", "sailyi", True)
    assert y(Rpc(katkeaa=True)) == ("valmis", "katkesi", True)
    assert y(Rpc(virhe=DeviceConnectionError(IP))) == ("ei_vastaa", "katkesi", True)
    assert y(Rpc(virhe=asyncio.TimeoutError())) == ("ei_vastaa", "sailyi", True)     # haku ei valmistunut, mutta laite vastaa yhä
    assert y(Rpc(jalkeen=asyncio.TimeoutError())) == ("valmis", None, False)         # syytä ei väitetä
    assert y(Rpc(virhe=RpcCallError(404))) == ("ei_tuettu", "sailyi", True)
    assert y(Rpc(virhe=RpcCallError(500)))[0] == "syy_ei_selvinnyt"


def test_laite_joka_ei_palaa_pysayttaa_loput(monkeypatch):
    a, b, c = Rpc(), Rpc(jalkeen=asyncio.TimeoutError()), Rpc()
    t = aja(h([entry(1, a), entry(2, b), entry(3, c)], monkeypatch), pyynto(1, 2, 3))
    assert [x["tulos"] for x in t] == ["valmis", "valmis", "ei_kysytty"] and c.kutsut == []


def test_nukkuva_vanha_poissa_ja_puuttuva_ilman_kutsua(monkeypatch):
    uni, poissa, irti = Rpc(), Rpc(), Rpc()
    poissa.initialized, irti.connected = False, False
    t = aja(h([entry(1, uni, sleep_period=3600), entry(2, block=object()), entry(3, poissa), entry(4, irti)], monkeypatch), pyynto(1, 2, 3, 4, 5))
    assert [x["tulos"] for x in t] == ["nukkuu", "ei_tuettu", "ei_vastaa", "ei_vastaa", "ei_loydy"]
    assert uni.kutsut == poissa.kutsut == irti.kutsut == [] and all("yhteys" not in x for x in t)


def test_laite_kerrallaan_myos_kahdesta_tehtavasta(monkeypatch):
    laskuri = {"nyt": 0, "max": 0}
    hh = h([entry(i, Rpc(kesto=0.01, laskuri=laskuri)) for i in range(1, 7)], monkeypatch)

    async def kaksi():
        return await asyncio.gather(hh._shelly_verkkokartta(pyynto(1, 2, 3)), hh._shelly_verkkokartta(pyynto(4, 5, 6)))
    assert [len(x["verkkokartta"]) for x in asyncio.run(kaksi())] == [3, 3] and laskuri["max"] == 1


def test_era_loppuu_ajoissa():
    aika = iter([0, 0, VK.ALOITUSRAJA_S + 1])
    a, b = Rpc(), Rpc()
    e = {mac(1): entry(1, a), mac(2): entry(2, b)}
    t = asyncio.run(VK.lue_era([{"id": "l1", "mac": mac(1)}, {"id": "l2", "mac": mac(2)}], e.get, None, {}, kello=lambda: next(aika)))
    assert [x["tulos"] for x in t] == ["valmis", "ei_kysytty"] and b.kutsut == []
    assert VK.ALOITUSRAJA_S + 2 * (VK.TILA_AIKARAJA_S + 1) + VK.HAKU_AIKARAJA_S + 1 < 300   # palvelin odottaa 5 min


def test_hidas_haku_paattyy_aikarajaan():
    t = asyncio.run(VK.lue_yksi(entry(1, Rpc(kesto=5)), None, {}, tila_s=1, haku_s=-0.95))
    assert t["tulos"] == "ei_vastaa" and t["yhteys"] == "sailyi"


def test_epakelpo_pyynto_hylataan(monkeypatch):
    r = Rpc()
    hh = h([entry(1, r)], monkeypatch)
    for t in ({}, {"laitteet": []}, pyynto(1, 2, 3, 4, 5, 6), {"laitteet": [{"id": "x", "mac": "12"}]}, pyynto(1, verkko={"nimi": VARA}), pyynto(1, verkko={"suola": "00", "tiiviste": VERKKO["tiiviste"]})):
        with pytest.raises(hallinta.Hylatty):
            aja(hh, t)
    assert r.kutsut == []


def test_tiiviste_on_sama_kuin_palvelimella():
    # Sama vektori laskuhelposti-repon testissä test/shelly-varaverkko.mjs. NFD-muotoinen nimi antaa saman tuloksen.
    assert VK.tiiviste(SUOLA, "Vara\u0308verkko IoT") == VERKKO["tiiviste"] == "68956e7d527743b5a189ee9d6b2d97f8ac9d8157c6512834093d53441a68d68a"


def test_rekisteroity_ja_omalla_kaistalla():
    assert "shelly_verkkokartta" in const.HALLINTA_TOIMINNOT and hasattr(hallinta.Hallinta, "_shelly_verkkokartta")
    assert rinnakkain.Tehtavajako.kaista({"toiminto": "shelly_verkkokartta"}) == "luku"
