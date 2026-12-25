"""⚡ Sillan oma yhteys palvelimelle: KAIKKI pyynnöt (kysely, kodin kuva, tulokset, ilmoitukset). Home 10:n testikotilöydös 24.12.2026.

Jos kodin ja palvelimen välissä jokin unohtaa hiljaisen yhteyden, sitä uudelleen käyttävä pyyntö katoaa. Tässä istunnossa hiljaa ollut yhteys
suljetaan LEPO_S:n jälkeen. 🔴 Koko silta samassa istunnossa: kun vain tulokset siirrettiin omaansa, vanhin vapaa yhteys jäi pitkälle
kyselylle ja kotiin ei päässyt yksikään komento 25 s:aan. ⚠️ Unohtava välilaite on malli: sitä ei ole todettu yhdessäkään kodissa.

💓 Elonmerkki (Home 10, koti B): avoin pitkä kysely on hiljaa, ja hiljainen yhteys voi unohtua matkalla. TCP keepalive lähettää kodista merkin
3 s hiljaisuuden jälkeen, 3 s välein. Yhteys suljetaan vasta, kun 20 merkkiä jää vastauksetta (noin 60 s).
🔴 Lyhyempää luovutusta (3/3/3) ei saa käyttää: mittauksessa se hukkasi tehtäviä.
"""
from __future__ import annotations

import inspect
import logging
import socket

_LOGGER = logging.getLogger(__name__)
LEPO_S = 5
HILJAA_S, VALI_S, KERRAT = 3, 3, 20


def elonmerkkipistoke(addr_info):
    """aiohttp:n socket_factory (3.12+). Puuttuva TCP-asetus (muu kuin Linux) jätetään väliin."""
    perhe, tyyppi, protokolla = addr_info[:3]
    s = socket.socket(family=perhe, type=tyyppi, proto=protokolla)
    try:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
        for nimi, arvo in (("TCP_KEEPIDLE", HILJAA_S), ("TCP_KEEPINTVL", VALI_S), ("TCP_KEEPCNT", KERRAT)):
            if hasattr(socket, nimi):
                s.setsockopt(socket.IPPROTO_TCP, getattr(socket, nimi), arvo)
    except OSError as e:
        # 🔴 Elonmerkki on lisä: jos ydin tai kontti torjuu asetuksen, koti toimii ilman sitä (kuten 1.159.0). Keskeneräinen asetus pois,
        #    ettei yhteys luovuta laitteen oletusarvoilla 60 s aiemmin.
        _LOGGER.debug("Klevra: elonmerkki ei käytössä (%s)", type(e).__name__)
        try:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 0)
        except OSError:
            pass
    except BaseException:
        s.close()      # odottamaton virhe: pistoke ei jää auki
        raise
    return s


def luo(jaljitys=None):
    """Uusi istunto; kutsuja sulkee sen. Sama varmennetarkistus ja User-Agent kuin Home Assistantin istunnolla."""
    import aiohttp
    from homeassistant.helpers.aiohttp_client import SERVER_SOFTWARE
    from homeassistant.util.ssl import client_context

    lisa = {}
    if "socket_factory" in inspect.signature(aiohttp.TCPConnector.__init__).parameters:     # vanhempi aiohttp: ilman elonmerkkiä
        lisa["socket_factory"] = elonmerkkipistoke
    return aiohttp.ClientSession(connector=aiohttp.TCPConnector(keepalive_timeout=LEPO_S, ssl=client_context(), **lisa),
                                 headers={"User-Agent": SERVER_SOFTWARE}, trace_configs=[jaljitys] if jaljitys is not None else None)
