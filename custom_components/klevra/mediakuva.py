"""🖼 MEDIASOITTIMEN KANSIKUVA JA TILA (HALLINTA 113, Home 3 / Niko 20.12.2026 klo 18.52: «Media-näkymän kortit ovat tylsiä»).

1) Havaintoon lisäkentät (`kentat`): kesto, positio, päivitysaika, sovelluksen nimi, albumi ja `kuva` / `kuva_v`.
   🔴 `entity_picture`, `entity_picture_local` ja `access_token` EIVÄT lähde kotoa (eikä `media_image_url`): palvelin ei saa kuvaosoitetta.
   `kuva` on vain totuusarvo «kuva on olemassa», `kuva_v` kuvan versiotunniste (`media_image_hash`) välimuistin avaimeksi.
2) Lukutehtävä `media_kuva` {entiteetti}: kuva haetaan HA:n SISÄLLÄ (`async_get_media_image()`, ei HTTP-pyyntöä ulos eikä tunnuksia),
   pienennetään (leveys ≤ 400 px, JPEG, ≤ 150 kt) ja palautetaan base64:nä.
🔴 Kuvaa EI tallenneta (ei levylle, ei lokiin, ei tilaan). Puhtaat funktiot testattu tests/test_media_kuva.py."""
from __future__ import annotations

import base64
import re

from . import kamerakuva
from .radiotauko import on_radio

TUNNUS = re.compile(r"media_player\.[a-z0-9_]{1,250}")
VERSIO = re.compile(r"[A-Za-z0-9_-]{1,32}")
LEVEYS = 400
ENIMMAIS_TAVUA = 150_000
LAHDE_ENIMMAIS_TAVUA = 8_000_000
AIKARAJA_S = 10
SIVU_ATTR = frozenset({"entity_picture", "entity_picture_local", "access_token", "media_image_url"})


def _luku(x):
    return x if isinstance(x, (int, float)) and not isinstance(x, bool) and x == x else None


def kentat(attr):
    """media_player-attribuuteista lisäkentät palvelimelle (puhdas). Kelvoton arvo jää pois."""
    ulos = {}
    kesto = _luku(attr.get("media_duration"))
    if kesto is not None and 0 < kesto < 86400:
        ulos["media_duration"] = kesto
        pos = _luku(attr.get("media_position"))
        if pos is not None and 0 <= pos <= kesto + 5:
            ulos["media_position"] = pos
            aika = attr.get("media_position_updated_at")
            if hasattr(aika, "isoformat"):
                aika = aika.isoformat()
            if isinstance(aika, str) and aika:
                ulos["media_position_updated_at"] = aika[:40]
    app = attr.get("app_name")
    if isinstance(app, str) and app:
        ulos["app_name"] = app[:40]
    alb = attr.get("media_album_name")
    if isinstance(alb, str) and alb:
        ulos["media_album_name"] = alb[:120]
    # 📻 Radiokanavan kuva on kanavan logo, jota Klevra ei näytä (docs/RADIO.md).
    on_kuva = bool(attr.get("entity_picture") or attr.get("entity_picture_local")) and not on_radio(attr.get("media_content_id"))
    ulos["kuva"] = on_kuva
    h = attr.get("media_image_hash")
    ulos["kuva_v"] = h if on_kuva and isinstance(h, str) and VERSIO.fullmatch(h) else ""
    return ulos


def koodaa(tyyppi, data):
    """(tyyppi, base64) tai ValueError (kuva_tyyppi | kuva_tyhja | kuva_liian_iso)."""
    t = kamerakuva.tarkista_tyyppi(tyyppi)
    if t is None:
        raise ValueError("kuva_tyyppi")
    if not isinstance(data, (bytes, bytearray)) or not data:
        raise ValueError("kuva_tyhja")
    if len(data) > ENIMMAIS_TAVUA:
        raise ValueError("kuva_liian_iso")
    return t, base64.b64encode(bytes(data)).decode("ascii")


def _entiteetti(hass, eid):
    from homeassistant.components.media_player import DATA_COMPONENT

    return hass.data[DATA_COMPONENT].get_entity(eid)


async def hae(hass, eid):
    """Soittimen kansikuva pienennettynä: {tyyppi, kuva_base64}. ValueError('ei_kuvaa') jos soitin ei anna kuvaa."""
    import asyncio

    ent = _entiteetti(hass, eid)
    if ent is None:
        raise ValueError("laitetta_ei_loydy")
    try:
        async with asyncio.timeout(AIKARAJA_S):
            data, tyyppi = await ent.async_get_media_image()
    except Exception:  # noqa: BLE001  soitin ei anna kuvaa tai ei vastaa; syy ilman poikkeuksen tekstiä (voi sisältää osoitteen)
        raise ValueError("ei_kuvaa") from None
    if not data:
        raise ValueError("ei_kuvaa")
    data = bytes(data)
    if len(data) > LAHDE_ENIMMAIS_TAVUA:
        raise ValueError("kuva_liian_iso")
    t = kamerakuva.tarkista_tyyppi(tyyppi)
    if t is None:
        raise ValueError("kuva_tyyppi")
    t, data = kamerakuva.pienenna(data, t, LEVEYS)
    t, b64 = koodaa(t, data)
    return {"tyyppi": t, "kuva_base64": b64}
