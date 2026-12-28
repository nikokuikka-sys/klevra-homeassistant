"""Entiteetin attribuuttien muunto Klevraan lähetettäväksi (puhdas, testattu tests/test_attribuutit.py).

🕘 Aikaleimat (datetime/date, esim. automaation `last_triggered`) ISO-tekstinä: ennen ne jäivät pois kokonaan, koska ne eivät
ole tekstiä eivätkä lukuja (klevra-home: Automaatiot → Historia, Niko 17.12.2026 hyväksytty näkymäluonnos)."""
from __future__ import annotations

from datetime import date, datetime

PUUTTUU = object()


def henkilon_lahde(lahde, tila_haku):
    """👤 Mistä Home Assistant tietää henkilön sijainnin: seuraajan laji (router, gps, bluetooth, bluetooth_le) tai None.

    🔴 Vain laji: ei sijaintia, verkon nimeä eikä osoitetta. `tila_haku` = hass.states.get."""
    seuraaja = tila_haku(lahde) if isinstance(lahde, str) and lahde.startswith("device_tracker.") else None
    laji = seuraaja.attributes.get("source_type") if seuraaja is not None else None
    laji = str(getattr(laji, "value", laji)) if laji is not None else None
    return laji if laji in ("router", "gps", "bluetooth", "bluetooth_le") else None


def arvo(x, merkki_katto: int):
    """Yksinkertainen arvo sellaisenaan, teksti ja aika katkaistuna, lyhyt lista yksinkertaisia alkioita. Muu → PUUTTUU."""
    if isinstance(x, (int, float, bool)) or x is None:
        return x
    if isinstance(x, str):
        return x[:merkki_katto]
    if isinstance(x, (datetime, date)):
        return x.isoformat()[:merkki_katto]
    if isinstance(x, (list, tuple)):
        alkiot = [a for a in x if isinstance(a, (int, float, bool, str))][:24]
        return [a[:60] if isinstance(a, str) else a for a in alkiot] if alkiot else PUUTTUU
    return PUUTTUU
