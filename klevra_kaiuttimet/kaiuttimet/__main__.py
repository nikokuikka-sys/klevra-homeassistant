"""Käynnistys: python3 -m kaiuttimet."""

import asyncio
import json
import logging
import os
import signal
from pathlib import Path

from aiohttp import web

from .loki import Muoto
from .palvelu import Asetukset, Palvelu
from .rajapinta import AVAIN_MIN, sovellus


def lue_asetukset(polku=Path("/data/options.json")):
    try:
        o = json.loads(polku.read_text("utf-8"))
    except (OSError, ValueError):
        o = {}
    a = Asetukset(data=polku.parent)
    a.ma_osoite = o.get("music_assistant_osoite") or a.ma_osoite
    a.avain = (o.get("rajapinta_avain") or "").strip()
    return a


async def aja():
    kasittelija = logging.StreamHandler()
    kasittelija.setFormatter(Muoto("%(asctime)s %(levelname)s %(message)s"))
    logging.basicConfig(level=logging.INFO, handlers=[kasittelija])
    logging.getLogger("aiosendspin").setLevel(logging.WARNING)
    loki = logging.getLogger("kaiuttimet")
    a = lue_asetukset()
    if a.avain and len(a.avain) < AVAIN_MIN:
        loki.warning("Rajapinnan avain on liian lyhyt (vähintään %d merkkiä), joten rajapinta on kiinni.", AVAIN_MIN)
    p = Palvelu(a)
    await p.kaynnista()
    ajaja = web.AppRunner(sovellus(p), access_log=None)
    await ajaja.setup()
    await web.TCPSite(ajaja, a.isanta, a.portti).start()
    loki.info("Klevra Kaiuttimet on valmis. Kaiuttimia: %d.", len(p.kaiuttimet))
    seis = asyncio.Event()
    for s in (signal.SIGTERM, signal.SIGINT):
        asyncio.get_running_loop().add_signal_handler(s, seis.set)
    await seis.wait()
    await ajaja.cleanup()
    await p.sulje()


if __name__ == "__main__":
    asyncio.run(aja())
    logging.shutdown()
    os._exit(0)          # jumiutunut äänisäie ei saa estää sammumista
