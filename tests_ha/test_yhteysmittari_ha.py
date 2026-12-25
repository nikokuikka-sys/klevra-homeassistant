"""📏 Pyynnön vaihe aidolla aiohttp:lla: nimi, yhdistäminen ja vastaus."""
import asyncio
import socket

import aiohttp
from aiohttp import web
from aiohttp.abc import AbstractResolver
import pytest

from custom_components.klevra import yhteysmittari as Y


class Nimet(AbstractResolver):
    def __init__(self, viive=0.0, virhe=False):
        self.viive, self.virhe = viive, virhe

    async def resolve(self, host, port=0, family=socket.AF_INET):
        await asyncio.sleep(self.viive)
        if self.virhe:
            raise OSError("nimeä ei löydy")
        return [{"hostname": host, "host": "127.0.0.1", "port": port, "family": socket.AF_INET, "proto": 0, "flags": 0}]

    async def close(self):
        pass


@pytest.fixture
async def portti(socket_enabled):
    async def hidas(_):
        await asyncio.sleep(5)
        return web.Response(text="myöhässä")

    app = web.Application()
    app.router.add_get("/hidas", hidas)
    app.router.add_get("/ok", lambda _: web.Response(text="ok"))
    r = web.AppRunner(app)
    await r.setup()
    s = web.TCPSite(r, "127.0.0.1", 0)
    await s.start()
    yield s._server.sockets[0].getsockname()[1]
    await r.cleanup()


async def hae(m, url, nimet, raja=1.0):
    async with aiohttp.ClientSession(connector=aiohttp.TCPConnector(resolver=nimet), trace_configs=[m.jaljita()]) as s:
        try:
            async with s.get(url, timeout=aiohttp.ClientTimeout(total=raja)) as v:
                return await v.text()
        except Exception as e:  # noqa: BLE001
            return type(e).__name__


async def test_vaiheet(portti, monkeypatch):
    monkeypatch.setattr(Y, "HIDAS_S", 0.2)
    m = Y.Yhteysmittari()
    await hae(m, f"http://koti.test:{portti}/ok", Nimet())
    assert not m.hairiot
    await hae(m, f"http://koti.test:{portti}/ok", Nimet(virhe=True))
    await hae(m, f"http://koti.test:{portti}/ok", Nimet(viive=5), 0.3)
    await hae(m, "http://koti.test:1/ok", Nimet())
    await hae(m, f"http://koti.test:{portti}/hidas", Nimet(), 0.5)
    await hae(m, f"http://koti.test:{portti}/ok", Nimet(viive=0.4))
    assert [(h["laji"], h["vaihe"]) for h in m.hairiot] == [("virhe", "nimi"), ("virhe", "nimi"), ("virhe", "yhdistaminen"), ("virhe", "vastaus"), ("hidas", "nimi")]
    assert m.hairiot[3]["aikaraja"] is True and m.hairiot[0]["aikaraja"] is False
    assert "koti.test" not in str(list(m.hairiot))


async def test_torjuttu_yhteys_on_vastaus(portti):
    assert await Y.reititin_vastaa("127.0.0.1") is True      # portti 80 kiinni: laite vastaa silti
    assert await Y.reititin_vastaa(None) is None
