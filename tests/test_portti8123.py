"""🔌 Portti 8123 rinnalle: välitys Coren oikeaan porttiin, asiakkaan oikea IP otsakkeessa (Niko 21.12.2026, Shelly Wall Display)."""
import asyncio

import pytest

from test_silta import _lataa, const, hallinta

P = _lataa("portti8123")
HT = _lataa("http_tallennus")


def run(c):
    return asyncio.run(c)


# ── päätös ──
def test_paata_kaikki_haarat():
    p = lambda **k: P.paata(**{"ha_portti": 80, "ssl": False, "luotettu": True, **k})
    assert p() == "kaynnissa"
    assert p(ha_portti=8123) == "ei_tarvita"
    assert p(ssl=True) == "ei_ssl"
    assert p(luotettu=False) == "tarvitsee_valipalvelimen" and p(luotettu=None) == "tarvitsee_valipalvelimen"
    assert p(vapaa=False) == "varattu"
    assert p(ha_portti=None) == "ei_tietoa" and p(ha_portti=True) == "ei_tietoa"


# ── otsakkeet ──
def _paa(*rivit):
    return b"\r\n".join(r.encode() for r in rivit) + b"\r\n\r\n"


def test_asiakkaan_omat_forwarded_otsakkeet_poistetaan_ja_oikea_ip_asetetaan():
    uusi, t = P.kirjoita_otsakkeet(_paa("GET /api/ HTTP/1.1", "Host: koti.local:8123", "X-Forwarded-For: 1.2.3.4", "x-real-ip: 5.6.7.8",
                                         "Forwarded: for=9.9.9.9", "X-Forwarded-Proto: https", "Accept: */*"), "192.168.1.50")
    s = uusi.decode()
    assert "1.2.3.4" not in s and "5.6.7.8" not in s and "9.9.9.9" not in s and "https" not in s
    assert s.count("X-Forwarded-For:") == 1 and "X-Forwarded-For: 192.168.1.50" in s
    assert "X-Forwarded-Proto: http\r\n" in s and "X-Forwarded-Host: koti.local:8123" in s and "Accept: */*" in s
    assert s.startswith("GET /api/ HTTP/1.1\r\n") and s.endswith("\r\n\r\n")
    assert t == {"upgrade": False, "chunked": False, "pituus": None}


@pytest.mark.parametrize("rivit", [
    ("POST / HTTP/1.1", "Content-Length: 5", "Transfer-Encoding: chunked"),
    ("POST / HTTP/1.1", "Content-Length: 5", "Content-Length: 6"),
    ("POST / HTTP/1.1", "Content-Length: abc"),
    ("POST / HTTP/1.1", "Transfer-Encoding: gzip, chunked"),
    ("POST / HTTP/1.1", "Transfer-Encoding: chunked", "Transfer-Encoding: chunked"),
    ("POST / HTTP/1.1", "Host : x"),
    ("POST / HTTP/1.1", " jatko: x"),
    ("GET /",),
])
def test_epaselvat_kehykset_hylataan(rivit):
    with pytest.raises(P.Virheellinen):
        P.kirjoita_otsakkeet(_paa(*rivit), "1.1.1.1")


def test_upgrade_tunnistetaan_vain_connection_upgrade_kanssa():
    _, t = P.kirjoita_otsakkeet(_paa("GET /api/websocket HTTP/1.1", "Upgrade: websocket", "Connection: keep-alive, Upgrade"), "1.1.1.1")
    assert t["upgrade"] is True
    _, t = P.kirjoita_otsakkeet(_paa("GET / HTTP/1.1", "Upgrade: h2c"), "1.1.1.1")
    assert t["upgrade"] is False


# ── välitys oikeilla pistorasioilla ──
async def _core(vastaus=b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok"):
    """Tekaistu Core: tallentaa saadut tavut ja vastaa kiinteästi."""
    saadut = []

    async def kasittele(l, k):
        data = b""
        try:
            while True:
                pala = await asyncio.wait_for(l.read(65536), 0.4)
                if not pala:
                    break
                data += pala
                saadut.append(pala)
                if b"\r\n\r\n" in data and not data.startswith(b"UPG"):
                    k.write(vastaus)
                    await k.drain()
                    data = b""
        except asyncio.TimeoutError:
            pass
        k.close()

    s = await asyncio.start_server(kasittele, "127.0.0.1", 0)
    return s, s.sockets[0].getsockname()[1], saadut


async def _kokeile(pyynto: bytes, odota=0.3):
    core, cp, saadut = await _core()
    p = P.Portti8123(cp, kuuntele_portti=0, osoite="127.0.0.1")
    assert await p.kaynnista() == "kaynnissa"
    portti = p._palvelin.sockets[0].getsockname()[1]
    l, k = await asyncio.open_connection("127.0.0.1", portti)
    k.write(pyynto)
    await k.drain()
    await asyncio.sleep(odota)
    try:
        vast = await asyncio.wait_for(l.read(65536), 1)
    except asyncio.TimeoutError:
        vast = b""
    k.close()
    await p.pysayta()
    core.close()
    return b"".join(saadut), vast


def test_pyynto_valittyy_oikealla_ip_lla_ja_vastaus_palaa():
    saadut, vast = run(_kokeile(b"GET /x HTTP/1.1\r\nHost: a\r\nX-Forwarded-For: 6.6.6.6\r\n\r\n"))
    assert b"X-Forwarded-For: 127.0.0.1" in saadut and b"6.6.6.6" not in saadut
    assert vast.startswith(b"HTTP/1.1 200 OK") and vast.endswith(b"ok")


def test_content_length_runko_etenee_sellaisenaan():
    saadut, _ = run(_kokeile(b"POST /u HTTP/1.1\r\nHost: a\r\nContent-Length: 5\r\n\r\nhello"))
    assert saadut.endswith(b"\r\n\r\nhello")


def test_chunked_runko_etenee_sellaisenaan():
    runko = b"5\r\nhello\r\n3;x=1\r\nabc\r\n0\r\nTrailer: t\r\n\r\n"
    saadut, _ = run(_kokeile(b"POST /u HTTP/1.1\r\nHost: a\r\nTransfer-Encoding: chunked\r\n\r\n" + runko))
    assert saadut.endswith(runko)


def test_toinen_pyynto_samassa_yhteydessa_kirjoitetaan_myos_uusiksi():
    kaksi = (b"GET /a HTTP/1.1\r\nHost: a\r\n\r\n" b"GET /b HTTP/1.1\r\nHost: a\r\nX-Forwarded-For: 6.6.6.6\r\n\r\n")
    saadut, _ = run(_kokeile(kaksi))
    assert saadut.count(b"X-Forwarded-For: 127.0.0.1") == 2 and b"6.6.6.6" not in saadut


def test_upgrade_jalkeinen_liikenne_kulkee_sellaisenaan():
    saadut, _ = run(_kokeile(b"GET /ws HTTP/1.1\r\nHost: a\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n\r\n\x81\x05hello"))
    assert saadut.endswith(b"\r\n\r\n\x81\x05hello") and b"X-Forwarded-For: 127.0.0.1" in saadut


def test_smuggling_yritys_sulkee_yhteyden_eika_valita_mitaan():
    saadut, vast = run(_kokeile(b"POST / HTTP/1.1\r\nHost: a\r\nContent-Length: 4\r\nTransfer-Encoding: chunked\r\n\r\n0\r\n\r\n"))
    assert saadut == b"" and vast == b""


def test_varattu_portti_kertoo_varattu_eika_kaada():
    async def f():
        s = await asyncio.start_server(lambda l, k: None, "127.0.0.1", 0)
        busy = s.sockets[0].getsockname()[1]
        p = P.Portti8123(80, kuuntele_portti=busy, osoite="127.0.0.1")
        tila = await p.kaynnista()
        s.close()
        return tila
    assert run(f()) == "varattu"


def test_pysaytys_vapauttaa_portin_ja_katkaisee_yhteydet():
    async def f():
        core, cp, _ = await _core()
        p = P.Portti8123(cp, kuuntele_portti=0, osoite="127.0.0.1")
        await p.kaynnista()
        portti = p._palvelin.sockets[0].getsockname()[1]
        l, k = await asyncio.open_connection("127.0.0.1", portti)
        await asyncio.sleep(0.1)
        n = p.yhteyksia
        await p.pysayta()
        core.close()
        k.close()
        return n, p.tila
    assert run(f()) == (1, "pysaytetty")


# ── toiminnot, kytkentä ja http_tallennus-lisäykset ──
def test_toiminnot_rekisteroity():
    assert "portti_8123_tila" in const.HALLINTA_TOIMINNOT and "portti_8123_salli" in const.HALLINTA_TOIMINNOT


def test_salli_vaatii_vahvistuksen_ja_ristiriita_hylataan():
    import inspect

    lahde = inspect.getsource(hallinta.Hallinta._portti_8123_salli)
    assert 'tiedot.get("vahvistettu") is not True' in lahde
    assert "http_asetus_ristiriita" in lahde


def test_silmukka_riittaa():
    h = HT
    assert h.riittaa_silmukka({"use_x_forwarded_for": True, "trusted_proxies": ["127.0.0.1/32"]})
    assert h.riittaa_silmukka({"use_x_forwarded_for": True, "trusted_proxies": ["127.0.0.0/8"]})
    assert not h.riittaa_silmukka({"use_x_forwarded_for": True, "trusted_proxies": ["172.30.33.0/24"]})
    assert not h.riittaa_silmukka({"use_x_forwarded_for": False, "trusted_proxies": ["127.0.0.1/32"]})
    assert not h.riittaa_silmukka({})


def test_tavoite_silmukka_lisaa_ja_sailyttaa():
    h = HT
    with pytest.raises(h.Ristiriita):  # käyttäjän tietoinen pois-valinta kunnioitetaan
        h.tavoite_silmukka({"use_x_forwarded_for": False, "trusted_proxies": ["10.0.0.0/8"], "server_port": 80})
    t = h.tavoite_silmukka({"trusted_proxies": ["10.0.0.0/8"], "server_port": 80})
    assert t["use_x_forwarded_for"] is True
    assert "10.0.0.0/8" in t["trusted_proxies"] and h.SILMUKKA in t["trusted_proxies"]
    assert t["server_port"] == 80


def test_on_klevran_muutos_hyvaksyy_silmukan():
    h = HT
    vakaa = {"use_x_forwarded_for": True, "trusted_proxies": ["10.0.0.0/8"]}
    assert h.on_klevran_muutos(vakaa, h.tavoite_silmukka(vakaa))


import asyncio


class _Hass:
    def __init__(self, portti=80, ssl=None):
        self.data = {}
        self.http = type("H", (), {"server_port": portti, "ssl_certificate": ssl})()


def test_selvita_ja_kaynnista_ei_tarvita_kun_8123(monkeypatch):
    http_tallennus, portti8123 = HT, P
    async def kunnossa(_h):
        return True
    monkeypatch.setattr(http_tallennus, "silmukka_kunnossa", kunnossa)
    hass = _Hass(portti=8123)
    assert asyncio.run(portti8123.kaynnista(hass)) == "ei_tarvita"
    assert portti8123.AVAIN not in hass.data


def test_kaynnista_ei_ilman_luottoa_eika_ssl(monkeypatch):
    http_tallennus, portti8123 = HT, P
    async def ei(_h):
        return False
    monkeypatch.setattr(http_tallennus, "silmukka_kunnossa", ei)
    assert asyncio.run(portti8123.kaynnista(_Hass())) == "tarvitsee_valipalvelimen"

    async def on(_h):
        return True
    monkeypatch.setattr(http_tallennus, "silmukka_kunnossa", on)
    assert asyncio.run(portti8123.kaynnista(_Hass(ssl="x"))) == "ei_ssl"


def test_kaynnista_ja_pysayta_oikealla_portilla(monkeypatch):
    http_tallennus, portti8123 = HT, P
    async def on(_h):
        return True
    monkeypatch.setattr(http_tallennus, "silmukka_kunnossa", on)
    monkeypatch.setattr(portti8123, "PORTTI", 0)  # vapaa portti testiin

    async def aja():
        hass = _Hass()
        # Portti8123 käyttää oletuksena moduulin PORTTI-vakiota määrittelyhetkellä → välitetään suoraan
        v = portti8123.Portti8123(80, kuuntele_portti=0, osoite="127.0.0.1")
        assert await v.kaynnista() == "kaynnissa"
        hass.data[portti8123.AVAIN] = v
        assert (await portti8123.selvita(hass))["tila"] == "kaynnissa"
        await portti8123.pysayta(hass)
        assert portti8123.AVAIN not in hass.data
    asyncio.run(aja())
