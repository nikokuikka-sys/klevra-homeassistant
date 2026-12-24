"""⚡ Oma yhteys tehtävien tuloksille ja hälytysilmoituksille (Home 10:n testikotilöydös 24.12.2026).

Yhteisessä istunnossa pitkä kysely ottaa juuri vapautuneen yhteyden, ja tulos saa vanhemman, joka on ollut hiljaa edellisen kyselyn ajan.
Jos kodin ja palvelimen välissä jokin unohtaa hiljaisen yhteyden, pyyntö katoaa ja lähtee vasta uusinnalla. Tässä istunnossa hiljaa ollut
yhteys suljetaan LEPO_S:n jälkeen. ⚠️ Unohtava välilaite on malli: sitä ei ole todettu yhdessäkään kodissa.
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
