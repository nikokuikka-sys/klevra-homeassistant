"""🔎 Laitteen haku lähiverkosta (laitehaku.py, HALLINTA 70): Vallox ilman IP-osoitetta [Niko 18.12.2026, Home 1].

Puhtaat säännöt (aliverkon rajaus, WebSocket-kättely) ja koko haku tynkäskannerilla ja oikealla paikallisella WebSocket-kättelypalvelimella (127.0.0.1).
Oikeaa Valloxia ei pilvessä ole: kättelyn tunnistus testataan tynkäpalvelimella, ensimmäinen oikea käyttö on kotona."""
import types
import asyncio
import sys

from test_silta import _lataa

L = _lataa("laitehaku")


def aja(c):
    return asyncio.run(c)


def test_aliverkko_vain_oma_yksityinen_24():
    ip = L.aliverkon_osoitteet("192.168.1.50")
    assert len(ip) == 253 and "192.168.1.50" not in ip and "192.168.1.1" in ip and "192.168.1.254" in ip and "192.168.1.0" not in ip and "192.168.1.255" not in ip
    assert all(a.startswith("192.168.1.") for a in ip)
    # laaja prefix ei laajenna hakua yli /24:n
    assert len(L.aliverkon_osoitteet("10.4.7.9", 16)) == 253 and all(a.startswith("10.4.7.") for a in L.aliverkon_osoitteet("10.4.7.9", 8))
    # kapeampi prefix kutistaa
    assert len(L.aliverkon_osoitteet("10.0.0.9", 28)) == 13


def test_ei_skannata_julkista_loopbackia_eika_dockeria():
    for ei in ("8.8.8.8", "1.1.1.1", "127.0.0.1", "169.254.1.1", "172.30.32.2", "172.17.0.5", "172.18.0.3", "ei-ip", "", None, "::1", "fe80::1"):
        assert L.aliverkon_osoitteet(ei) == [], ei
    assert L.aliverkon_osoitteet("172.20.1.5")                      # oikea 172.16/12-lähiverkko sallitaan


def test_kattely_pyynto_ja_vastaus():
    p = L.kattelypyynto("192.168.1.7", "/", avain="dGhlIHNhbXBsZSBub25jZQ==").decode()
    assert p.startswith("GET / HTTP/1.1\r\n") and "Upgrade: websocket" in p and "Sec-WebSocket-Version: 13" in p and "Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==" in p and p.endswith("\r\n\r\n")
    assert L.kattely_onnistui(b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\n\r\n")
    for ei in (b"HTTP/1.1 200 OK\r\n", b"HTTP/1.1 400 Bad Request\r\n", b"HTTP/1.1 426 Upgrade Required\r\n", b"", b"SSH-2.0-OpenSSH", None):
        assert not L.kattely_onnistui(ei), ei


async def _palvelin(vastaus):
    async def kasittele(r, w):
        await r.read(200)
        w.write(vastaus); await w.drain(); w.close()
    s = await asyncio.start_server(kasittele, "127.0.0.1", 0)
    return s, s.sockets[0].getsockname()[1]


def test_kokeile_hyvaksyy_vain_websocket_kattelyn():
    async def t():
        ws, p1 = await _palvelin(b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n\r\n")
        http, p2 = await _palvelin(b"HTTP/1.1 200 OK\r\nContent-Length: 0\r\n\r\n")      # reititin / tulostin: ei WebSocketia
        try:
            assert await L._kokeile("127.0.0.1", p1, "/") is True
            assert await L._kokeile("127.0.0.1", p2, "/") is False
            assert await L._kokeile("127.0.0.1", 1, "/") is False                        # suljettu portti
        finally:
            ws.close(); http.close()
    aja(t())


def test_skannaa_palauttaa_loydetyt_jarjestyksessa_ja_rajaa_rinnakkaisuuden():
    huiput = {"n": 0, "max": 0}

    async def kokeile(host, portti, polku):
        huiput["n"] += 1; huiput["max"] = max(huiput["max"], huiput["n"])
        await asyncio.sleep(0.01)
        huiput["n"] -= 1
        return host in ("192.168.1.107", "192.168.1.9")
    osoitteet = L.aliverkon_osoitteet("192.168.1.50")
    r = aja(L.skannaa(osoitteet, 80, "/", kokeile=kokeile, rinnakkain=16))
    assert r == ["192.168.1.9", "192.168.1.107"]
    assert huiput["max"] <= 16


def test_skannaa_koko_haun_aikaraja_palauttaa_loydetyt():
    async def kokeile(host, portti, polku):
        if host.endswith(".9"):
            return True
        await asyncio.sleep(5)
        return False
    r = aja(L.skannaa(["192.168.1.9", "192.168.1.10", "192.168.1.11"], 80, "/", kokeile=kokeile, aikaraja=0.3))
    assert r == ["192.168.1.9"]


def test_hae_vain_tuettu_domain_ja_vain_oma_aliverkko():
    kutsut = []

    async def skanneri(osoitteet, portti, polku):
        kutsut.append((len(osoitteet), portti, polku))
        return ["192.168.1.107"]

    async def varmistaja(domain, host):
        return None
    try:
        aja(L.hae("kamera", [("192.168.1.5", 24)], skanneri, varmistaja))
        assert False, "tuntematon domain pitää hylätä"
    except ValueError as e:
        assert str(e) == "laitehaku_ei_tuettu"
    r = aja(L.hae("vallox", [("192.168.1.5", 24), ("172.30.32.1", 23), ("8.8.8.8", 24)], skanneri, varmistaja))
    assert r["osoitteet"] == [{"host": "192.168.1.107", "varmistettu": None}] and r["aliverkot"] == ["192.168.1.0/24"]
    assert kutsut == [(253, 80, "/")] and r["skannattu"] == 253


def test_hae_kaksi_aliverkkoa_ja_omat_osoitteet_pois():
    async def skanneri(osoitteet, portti, polku):
        assert "192.168.1.5" not in osoitteet and "10.0.0.2" not in osoitteet
        return []
    r = aja(L.hae("vallox", [("192.168.1.5", 24), ("10.0.0.2", 24), ("192.168.1.5", 24)], skanneri))
    assert r["aliverkot"] == ["192.168.1.0/24", "10.0.0.0/24"] and r["osoitteet"] == []


def test_kirjasto_varmistaa_tai_hylkaa_ja_puuttuva_kirjasto_ei_estä():
    class Vallox:
        def __init__(self, host):
            self.host = host

        async def fetch_metric_data(self):
            if self.host.endswith(".9"):
                raise OSError("ei vastaa")
            return {"A_CYC_STATE": 0}

    class Moduuli:
        pass
    m = Moduuli(); m.Vallox = Vallox
    tuonti = lambda nimi: m
    assert aja(L.varmista("vallox", "192.168.1.107", tuonti=tuonti)) is True
    assert aja(L.varmista("vallox", "192.168.1.9", tuonti=tuonti)) is False

    def puuttuu(nimi):
        raise ImportError(nimi)
    assert aja(L.varmista("vallox", "192.168.1.107", tuonti=puuttuu)) is None        # ei kirjastoa: ei voida varmistaa, ei hylätä
    assert aja(L.varmista("tuntematon", "192.168.1.107")) is None

    async def skanneri(osoitteet, portti, polku):
        return ["192.168.1.9", "192.168.1.107"]

    async def varmistaja(domain, host):
        return await L.varmista(domain, host, tuonti=tuonti)
    r = aja(L.hae("vallox", [("192.168.1.5", 24)], skanneri, varmistaja))
    assert r["osoitteet"] == [{"host": "192.168.1.107", "varmistettu": True}]         # kirjaston hylkäämä .9 pois


def _hallinta(adapterit):
    """Hallinta tynkä-HA:lla: verkkoadapterit annetaan; muu ei kuulu testiin."""
    import types

    async def async_get_adapters(hass):
        return adapterit
    for nimi in ("homeassistant", "homeassistant.components", "homeassistant.components.network"):
        sys.modules.setdefault(nimi, types.ModuleType(nimi))
    sys.modules["homeassistant.components.network"].async_get_adapters = async_get_adapters
    h = sys.modules["klevra.hallinta"].Hallinta.__new__(sys.modules["klevra.hallinta"].Hallinta)
    h.hass = types.SimpleNamespace()
    return h


def test_hallinta_laitehaku_kayttaa_oletusadapteria_ja_hylkaa_tuntemattoman():
    from test_silta import hallinta as H

    sys.modules["klevra.hallinta"] = H
    loydettiin = []

    async def hae(domain, osoitteet):
        loydettiin.append((domain, osoitteet))
        return {"osoitteet": [{"host": "192.168.1.107", "varmistettu": None}], "skannattu": 253, "aliverkot": ["192.168.1.0/24"]}
    alkup_hae = sys.modules["klevra.laitehaku"].hae
    sys.modules["klevra.laitehaku"].hae = hae
    adapterit = [{"enabled": True, "default": True, "ipv4": [{"address": "192.168.1.5", "network_prefix": 24}]},
                 {"enabled": True, "default": False, "ipv4": [{"address": "172.30.32.1", "network_prefix": 23}]},
                 {"enabled": False, "default": False, "ipv4": [{"address": "10.9.9.9", "network_prefix": 24}]}]
    h = _hallinta(adapterit)
    try:
        ok, t = aja(h.suorita("laitehaku", {"domain": "vallox"}))
        assert ok and t["domain"] == "vallox" and t["osoitteet"][0]["host"] == "192.168.1.107"
        assert loydettiin == [("vallox", [("192.168.1.5", 24)])]                   # vain oletusadapteri
        ok, t = aja(h.suorita("laitehaku", {"domain": "kamera"}))
        assert not ok and t["syy"] == "laitehaku_ei_tuettu"
        ok, t = aja(_hallinta([]).suorita("laitehaku", {"domain": "vallox"}))
        assert not ok and t["syy"] == "verkkoa_ei_loytynyt"
    finally:
        sys.modules["klevra.laitehaku"].hae = alkup_hae


def test_vallox_haku_kattaa_kodin_22_verkon_muttei_laajempaa():
    o = L.aliverkon_osoitteet("192.168.1.10", 22, 22)
    assert len(o) == 1021 and "192.168.0.62" in o and "192.168.3.254" in o and all(a.startswith("192.168.1.") for a in o[:253])
    assert len(L.aliverkon_osoitteet("10.4.7.9", 8, 22)) == 1021 and len(L.aliverkon_osoitteet("192.168.1.10", 24, 22)) == 253
    assert L.KOHTEET["vallox"]["min_prefix"] == 22


def test_vallox_uuid_kirjastosta():
    class Vallox:
        def __init__(self, host):
            self.host = host

        async def fetch_metric_data(self):
            if self.host == "x":
                raise OSError
            return types.SimpleNamespace(uuid="ABC-1")

    tuonti = lambda _m: types.SimpleNamespace(Vallox=Vallox)  # noqa: E731
    assert aja(L.vallox_uuid("192.168.0.62", tuonti)) == "abc-1" and aja(L.vallox_uuid("x", tuonti)) is None
