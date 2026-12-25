"""💓 Sillan yhteyden elonmerkki (TCP keepalive) oikealla aiohttp:lla: asetukset pistokkeessa ja yhteys käyttää niitä."""
import socket

import aiohttp
import pytest

from custom_components.klevra import pikayhteys as P


@pytest.fixture(autouse=True)
def _oikea(monkeypatch):
    monkeypatch.undo()      # conftestin valeistunto pois


async def test_pistokkeen_asetukset(socket_enabled):
    s = P.elonmerkkipistoke((socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("127.0.0.1", 1)))
    try:
        assert s.getsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE) == 1
        assert [s.getsockopt(socket.IPPROTO_TCP, getattr(socket, n)) for n in ("TCP_KEEPIDLE", "TCP_KEEPINTVL", "TCP_KEEPCNT")] == [3, 3, 20]
    finally:
        s.close()


async def test_istunto_kayttaa_elonmerkkipistoketta(hass):
    s = P.luo()
    try:
        assert s.connector._socket_factory is P.elonmerkkipistoke
    finally:
        await s.close()


async def test_vanha_aiohttp_toimii_ilman(hass, monkeypatch):
    saadut = {}
    oikea = aiohttp.TCPConnector

    class Vanha(oikea):
        def __init__(self, *, keepalive_timeout, ssl):
            saadut["ok"] = True
            super().__init__(keepalive_timeout=keepalive_timeout, ssl=ssl)

    monkeypatch.setattr(aiohttp, "TCPConnector", Vanha)
    s = P.luo()
    try:
        assert saadut["ok"] and s.connector._socket_factory is None
    finally:
        await s.close()


async def test_avattu_yhteys_saa_elonmerkin(hass, socket_enabled):
    from aiohttp import web

    async def ok(_r):
        return web.Response(text="ok")

    app = web.Application()
    app.router.add_get("/", ok)
    runner = web.AppRunner(app)
    await runner.setup()
    sivusto = web.TCPSite(runner, "127.0.0.1", 0)
    await sivusto.start()
    s = P.luo()
    try:
        portti = sivusto._server.sockets[0].getsockname()[1]
        async with s.get(f"http://127.0.0.1:{portti}/") as r:
            assert await r.text() == "ok"
        [(yhteys, _)] = [x for jono in s.connector._conns.values() for x in jono]      # yhteys jäi pooliin
        pistoke = yhteys.transport.get_extra_info("socket")
        assert pistoke.getsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE) == 1
        assert pistoke.getsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPCNT) == 20
    finally:
        await s.close()
        await runner.cleanup()

@pytest.mark.parametrize("kaatuu", ["TCP_KEEPCNT", "SO_KEEPALIVE"])
def test_torjuttu_asetus_ei_katkaise_yhteytta(monkeypatch, socket_enabled, kaatuu):
    """Home 10: elonmerkki on lisä. Torjuttu asetus → sama pistoke avoimena ilman elonmerkkiä, eikä koti jää ilman yhteyttä."""
    oikea = socket.socket

    class Torjuva(oikea):
        def setsockopt(self, taso, nimi, arvo):
            if arvo and nimi == getattr(socket, kaatuu) and (kaatuu != "SO_KEEPALIVE" or taso == socket.SOL_SOCKET):
                raise OSError("torjuttu")
            return super().setsockopt(taso, nimi, arvo)

    monkeypatch.setattr(P.socket, "socket", Torjuva)
    s = P.elonmerkkipistoke((socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("127.0.0.1", 1)))
    try:
        assert s.fileno() >= 0 and s.getsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE) == 0
    finally:
        s.close()


def test_odottamaton_virhe_sulkee_pistokkeen(monkeypatch):
    class Rikki:
        suljettu = False

        def setsockopt(self, *_a):
            raise RuntimeError("odottamaton")

        def close(self):
            Rikki.suljettu = True

    monkeypatch.setattr(P.socket, "socket", lambda **_k: Rikki())
    with pytest.raises(RuntimeError):
        P.elonmerkkipistoke((socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("127.0.0.1", 1)))
    assert Rikki.suljettu
