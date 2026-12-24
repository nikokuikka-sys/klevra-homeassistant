"""⚡ Sillan oma yhteys palvelimelle: KAIKKI pyynnöt (kysely, kodin kuva, tulokset, ilmoitukset). Home 10:n testikotilöydös 24.12.2026.

Jos kodin ja palvelimen välissä jokin unohtaa hiljaisen yhteyden, sitä uudelleen käyttävä pyyntö katoaa. Tässä istunnossa hiljaa ollut yhteys
suljetaan LEPO_S:n jälkeen. 🔴 Koko silta samassa istunnossa: kun vain tulokset siirrettiin omaansa, vanhin vapaa yhteys jäi pitkälle
kyselylle ja kotiin ei päässyt yksikään komento 25 s:aan. ⚠️ Unohtava välilaite on malli: sitä ei ole todettu yhdessäkään kodissa.
"""
from __future__ import annotations

LEPO_S = 5


def luo():
    """Uusi istunto; kutsuja sulkee sen. Sama varmennetarkistus ja User-Agent kuin Home Assistantin istunnolla."""
    import aiohttp
    from homeassistant.helpers.aiohttp_client import SERVER_SOFTWARE
    from homeassistant.util.ssl import client_context

    return aiohttp.ClientSession(connector=aiohttp.TCPConnector(keepalive_timeout=LEPO_S, ssl=client_context()),
                                 headers={"User-Agent": SERVER_SOFTWARE})
