"""Entiteetin attribuuttien muunto Klevraan lähetettäväksi (puhdas, testattu tests/test_attribuutit.py).

🕘 Aikaleimat (datetime/date, esim. automaation `last_triggered`) ISO-tekstinä: ennen ne jäivät pois kokonaan, koska ne eivät
ole tekstiä eivätkä lukuja (klevra-home: Automaatiot → Historia, Niko 17.12.2026 hyväksytty näkymäluonnos)."""
from __future__ import annotations

from datetime import date, datetime

PUUTTUU = object()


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
