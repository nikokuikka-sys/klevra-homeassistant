"""💓 Sillan yhteys lähettää itse elonmerkin eikä katkea lyhyessä verkkokatkossa (Home 10 24.12.2026)."""
import socket

from aiohttp import web


async def _vastaus(_q):
    return web.json_response({"ok": True})


async def test_elonmerkki_on_oikealla_yhteydella(monkeypatch, socket_enabled):
    from custom_components.klevra import pikayhteys as p

    monkeypatch.undo()      # conftestin valeistunto pois: tässä katsotaan oikeaa
    app = web.Application()
    app.router.add_get("/", _vastaus)
    r = web.AppRunner(app)
    await r.setup()
    await web.TCPSite(r, "127.0.0.1", 0).start()
    luodut, oikea = [], p._pistoke
    monkeypatch.setattr(p, "_pistoke", lambda o: luodut.append(oikea(o)) or luodut[-1])
    s = p.luo()
    try:
        async with s.get("http://127.0.0.1:%d/" % r.addresses[0][1]) as v:
            assert len(luodut) == 1      # yhteys syntyi omasta pistokkeesta
            k = luodut[0]
            assert k.getsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE) == 1
            assert k.getsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPIDLE) == 3
            assert k.getsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPINTVL) == 3
            assert await v.json() == {"ok": True}
    finally:
        await s.close()
        await r.cleanup()


def test_lyhyt_katko_ei_sulje_yhteytta():
    """🔴 Suljettu yhteys hävittää tehtävän, jonka palvelin jo antoi: raja selvästi yli tavallisen katkon, mutta alle kyselyn oman aikarajan (70 s)."""
    from custom_components.klevra import pikayhteys as p
    from custom_components.klevra.const import ODOTUS_S

    kesto = p.ELOSSA_S + p.ELOSSA_VALI_S * p.ELOSSA_YRITYKSIA
    assert 45 <= kesto <= ODOTUS_S + 15
    assert p.ELOSSA_S < p.LEPO_S


async def test_vanha_aiohttp_toimii_ilman_elonmerkkia(monkeypatch, socket_enabled):
    import aiohttp

    from custom_components.klevra import pikayhteys as p

    monkeypatch.undo()
    alku = aiohttp.TCPConnector.__init__

    def vanha(self, *, keepalive_timeout, ssl):
        alku(self, keepalive_timeout=keepalive_timeout, ssl=ssl)

    monkeypatch.setattr(aiohttp.TCPConnector, "__init__", vanha)
    s = p.luo()
    await s.close()
