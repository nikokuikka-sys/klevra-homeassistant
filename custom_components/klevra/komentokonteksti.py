"""Klevra-sovelluksen komentojen tunnistus (Home 9 24.12.2026). Oppiva puhallin erottaa näin sovelluksesta painetun napin muusta
ulkopuolisesta ohjauksesta (Shelly, Varttivahti), joka muuten näyttäisi täsmälleen samalta."""
from collections import deque


AVAIN = "klevra_komentokontekstit"
MUISTI = 50


def uusi(hass):
    """Uusi konteksti sovelluksen komennolle; tunnus jää muistiin."""
    from homeassistant.core import Context   # vasta tässä: puhaltimen testit ajetaan ilman HA:ta

    c = Context()
    hass.data.setdefault(AVAIN, deque(maxlen=MUISTI)).append(c.id)
    return c


def klevran(hass, konteksti):
    tunnus = getattr(konteksti, "id", None)
    return tunnus is not None and tunnus in hass.data.get(AVAIN, ())
