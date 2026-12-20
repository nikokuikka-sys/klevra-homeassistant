"""📷 KAMERAN KUVA PYYNNÖSTÄ (HALLINTA-numero annetaan julkaisussa, kamerat-1220 vaihe 1; Niko 20.12.2026).

Sillan yli ei kulje binäärikuvia, joten palvelin pyytää kuvan komennolla: lisäosa hakee HA:n camera-entiteetin tuoreimman
still-kuvan (`camera.async_get_image`), pienentää sen (leveys ≤ 640 px, JPEG) ja palauttaa base64:nä komennon tuloksessa.
🔴 Kuvaa EI tallenneta (ei levylle, ei lokiin, ei tilaan): se elää vain tämän kutsun muistissa ja palvelimen 60 s:n muistivälimuistissa.
🔴 Vain `camera.*`, yksi kuva per kutsu, ei URL-parametreja. Kuvan ikää ei tiedetä varmasti (akkukamera voi palauttaa vanhan
kuvan): HA:n `last_updated`-arvoa EI esitetä kuvan ikänä, vaan palautetaan vain se, mitä HA kertoo (`kuvan_aika`, jos entiteetin
attribuutti sen antaa) tai ei mitään. `rajaa`, `tarkista_tyyppi` ja `koodaa` ovat puhtaita ja testattuja; HA-kutsu on `hae`-funktiossa."""
from __future__ import annotations

import base64
import io
import re

TUNNUS = re.compile(r"camera\.[a-z0-9_]{1,250}")
LEVEYS_OLETUS = 640
LEVEYS_MIN = 160
LEVEYS_MAX = 1280
LAATU = 70
ENIMMAIS_TAVUA = 400_000        # lähetettävä kuva (pienennyksen jälkeen)
LAHDE_ENIMMAIS_TAVUA = 8_000_000  # HA:lta luettu raakakuva, jota ei kannata edes pienentää
TYYPIT = ("image/jpeg", "image/png", "image/webp")
AIKARAJA_S = 12


def leveys(arvo):
    """Pyydetty leveys rajoihin; kelvoton tai puuttuva → oletus."""
    if isinstance(arvo, bool) or not isinstance(arvo, (int, float)) or arvo != arvo:
        return LEVEYS_OLETUS
    return max(LEVEYS_MIN, min(int(arvo), LEVEYS_MAX))


def tarkista_tyyppi(tyyppi):
    """Kuvatyyppi ilman parametreja pienillä kirjaimilla, tai None, jos se ei ole sallittu."""
    t = str(tyyppi or "").split(";")[0].strip().lower()
    return t if t in TYYPIT else None


def koodaa(tyyppi, data):
    """(tyyppi, base64-merkkijono) tai ValueError, jos tyyppi ei kelpaa, kuva on tyhjä tai liian iso."""
    t = tarkista_tyyppi(tyyppi)
    if t is None:
        raise ValueError("kuva_tyyppi")
    if not isinstance(data, (bytes, bytearray)) or not data:
        raise ValueError("kuva_tyhja")
    if len(data) > ENIMMAIS_TAVUA:
        raise ValueError("kuva_liian_iso")
    return t, base64.b64encode(bytes(data)).decode("ascii")


def pienenna(data, tyyppi, lev):
    """Pienentää kuvan JPEGiksi (Pillow, jos HA:ssa on; on). Palauttaa (tyyppi, data). Ilman Pillow'ta tai virheellä alkuperäinen."""
    try:
        from PIL import Image  # type: ignore
    except Exception:  # noqa: BLE001
        return tyyppi, data
    try:
        with Image.open(io.BytesIO(data)) as k:
            k = k.convert("RGB")
            if k.width > lev:
                k = k.resize((lev, max(1, round(k.height * lev / k.width))))
            ulos = io.BytesIO()
            k.save(ulos, format="JPEG", quality=LAATU, optimize=True)
            return "image/jpeg", ulos.getvalue()
    except Exception:  # noqa: BLE001
        return tyyppi, data


async def hae(hass, eid, lev=None):
    """Hae kameran tuoreimman kuvan pienennetty versio. Palauttaa {entiteetti, tyyppi, kuva_base64, leveys_pyydetty}."""
    from homeassistant.components.camera import async_get_image

    w = leveys(lev)
    kuva = await async_get_image(hass, eid, timeout=AIKARAJA_S, width=w)
    data = bytes(kuva.content or b"")
    if len(data) > LAHDE_ENIMMAIS_TAVUA:
        raise ValueError("kuva_liian_iso")
    t = tarkista_tyyppi(kuva.content_type)
    if t is None:
        raise ValueError("kuva_tyyppi")
    t, data = pienenna(data, t, w)
    t, b64 = koodaa(t, data)
    return {"entiteetti": eid, "tyyppi": t, "kuva_base64": b64, "leveys_pyydetty": w}
