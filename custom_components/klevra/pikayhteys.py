"""⚡ Sillan oma yhteys palvelimelle: KAIKKI pyynnöt (kysely, kodin kuva, tulokset, ilmoitukset). Home 10:n testikotilöydös 24.12.2026.

Jos kodin ja palvelimen välissä jokin unohtaa hiljaisen yhteyden, sitä uudelleen käyttävä pyyntö katoaa. Tässä istunnossa hiljaa ollut yhteys
suljetaan LEPO_S:n jälkeen. 🔴 Koko silta samassa istunnossa: kun vain tulokset siirrettiin omaansa, vanhin vapaa yhteys jäi pitkälle
kyselylle ja kotiin ei päässyt yksikään komento 25 s:aan. ⚠️ Unohtava välilaite on malli: sitä ei ole todettu yhdessäkään kodissa.
💓 Kone lähettää itse elonmerkin (TCP keepalive) 3 s:n hiljaisuuden jälkeen, joten välilaite ei ehdi unohtaa yhteyttä pitkän kyselyn aikana. Se kulkee
kodista ulospäin, joten Cloudflare ei voi pidättää sitä kuten palvelimen sykettä.
"""
from __future__ import annotations

import socket

LEPO_S = 5
#: 🔴 Yhteys suljetaan vasta noin minuutin (3 + 3 × 20 s) vastaamattomuuden jälkeen. Kolmella yrityksellä (12 s) 14 s:n verkkokatko hävitti testikodissa
#: viisi tehtävää viidestätoista: palvelin antaa tehtävän kerran, ja suljettu yhteys ei enää saa uudelleenlähetystä.
ELOSSA_S, ELOSSA_VALI_S, ELOSSA_YRITYKSIA = 3, 3, 20


def _pistoke(osoite):
    s = socket.socket(osoite[0], osoite[1], osoite[2])
    try:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
        for nimi, arvo in (("TCP_KEEPIDLE", ELOSSA_S), ("TCP_KEEPINTVL", ELOSSA_VALI_S), ("TCP_KEEPCNT", ELOSSA_YRITYKSIA)):
            if hasattr(socket, nimi):
                s.setsockopt(socket.IPPROTO_TCP, getattr(socket, nimi), arvo)
    except OSError:
        pass      # elonmerkki on lisä: yhteys toimii ilmankin
    s.setblocking(False)
    return s


def luo():
    """Uusi istunto; kutsuja sulkee sen. Sama varmennetarkistus ja User-Agent kuin Home Assistantin istunnolla."""
    import inspect

    import aiohttp
    from homeassistant.helpers.aiohttp_client import SERVER_SOFTWARE
    from homeassistant.util.ssl import client_context

    osaa = "socket_factory" in inspect.signature(aiohttp.TCPConnector.__init__).parameters      # aiohttp ≥ 3.12
    return aiohttp.ClientSession(connector=aiohttp.TCPConnector(keepalive_timeout=LEPO_S, ssl=client_context(), **({"socket_factory": _pistoke} if osaa else {})),
                                 headers={"User-Agent": SERVER_SOFTWARE})
