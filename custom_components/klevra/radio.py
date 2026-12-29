"""📻 RADIOKANAVAT (Niko 28.12.2026 klo 16.30, hyväksytty «Rakenna kaikki»). Sopimus: docs/RADIO.md.

`radio_aloita` {vahvistettu, vahvistettu_aika, vahvistus_id} → {radio: {tila: "kaytossa", lisatty}}: Music Assistantin RadioBrowser-lähde käyttöön
`radio_kanavat` {} → {radio: {ma, tila, kanavat: [{uri, nimi}], viimeksi: [{uri, nimi}]}}: vain luku

🔴 Rajat:
  · Käyttöönotto on kytkimen takana (palvelin: `radio: true`), oletus pois, ja vaatii omistajan juuri antaman vahvistuksen.
  · Lisätään vain `radiobrowser`. Kirjautumista, tunnuksia tai omia osoitteita ei ole.
  · Vain suomalaiset kanavat, vain tunnus ja nimi. Logon, kotisivun tai lähetyksen osoite ei lähde kotoa.
  · Kanavahaku tehdään sovelluksessa tästä luettelosta: hakuteksti ei tule kotiin eikä mene kanavaluetteloon.
  · Kuuntelua ei tallenneta eikä kirjata lokiin.
  · Hälytys pysäyttää radion, eikä radio jatku sen jälkeen itsestään (radiotauko.py).
"""
from __future__ import annotations

import asyncio
import logging

from . import kauppa, musiikki, spotify
from .radiotauko import LAHDE, uri
from .peruutus import vastaus

_LOGGER = logging.getLogger(__name__)

KYTKIN = "klevra_radio_sallittu"
SUOMI = f"{LAHDE}://category/country/fi"
KANAVIA, VIIMEKSI, NIMI = 400, 6, 80
LUETTELO_S = 25              # Music Assistant odottaa kanavaluetteloa ja yrittää uudelleen
NAKYY_S = 10                 # lisätty lähde näkyy Home Assistantin integraatiolle

#: Music Assistantin virheet, jotka eivät kerro kanavaluettelosta mitään.
_OMAT = ("ei_kaytossa", "ei_oikeutta", "ma_kirjautuminen_estetty", "ma_versio_ei_tuettu", "ma_ei_vastaa", "yhteys_katkesi", "komento_ei_sallittu")


def kanava(x):
    """Music Assistantin rivi → {uri, nimi} tai None. 🔴 Mitään muuta kenttää ei oteta."""
    if not isinstance(x, dict) or x.get("media_type") != "radio":
        return None
    u = uri(x.get("uri")) or uri(f"{x.get('provider')}://radio/{x.get('item_id')}")
    nimi = " ".join("".join(m if m.isprintable() else " " for m in str(x.get("name") or "")).split())[:NIMI].strip()
    return {"uri": u, "nimi": nimi} if u and nimi else None


def kanavat(rivit):
    """Luettelo suosituimmasta alkaen. Sama nimi on luettelossa usein monta kertaa (eri laatu): ensimmäinen eli kuunnelluin jää."""
    ulos, nimet = [], set()
    for r in map(kanava, rivit if isinstance(rivit, list) else []):
        if r is None or r["nimi"].casefold() in nimet:
            continue
        nimet.add(r["nimi"].casefold())
        ulos.append(r)
    return ulos[:KANAVIA]


def viimeksi(rivit, suomi):
    """Viimeksi kuunnellut. Vain suomalaiset: muualta Music Assistantissa soitettua ei tarjota Klevrassa."""
    sallitut = {r["uri"] for r in map(kanava, suomi if isinstance(suomi, list) else []) if r}
    ulos = {}
    for r in map(kanava, rivit if isinstance(rivit, list) else []):
        if r and r["uri"] in sallitut:
            ulos.setdefault(r["uri"], r)
    return list(ulos.values())[:VIIMEKSI]


def _mass(hass):
    m = musiikki._merkinta(hass)
    if m is None or str(getattr(getattr(m, "state", None), "value", getattr(m, "state", None))) != "loaded":
        return None
    return getattr(getattr(m, "runtime_data", None), "mass", None)


def lahteita(mass):
    """Käytössä olevat RadioBrowser-lähteet integraation tiedoista."""
    return [p for p in (getattr(mass, "providers", None) or []) if getattr(p, "domain", None) == LAHDE]


def aseta_kytkin(hass, paalla):
    hass.data[KYTKIN] = paalla is True


def _lupa(hass):
    if hass.data.get(KYTKIN) is not True:
        raise spotify.SpotifyVirhe("ei_kaytossa")


async def aloita(hass, tiedot, c=None):
    """Ota radio käyttöön. Jo käytössä oleva lähde ei ole virhe, eikä toista lisätä."""
    _lupa(hass)
    o = spotify.hae(hass)
    await o._vahvistus("radio_aloita", tiedot)
    async with o._lukko:                                       # sama vuoro kuin muilla omistajan yhteyksillä Music Assistantiin
        _lupa(hass)
        mass = _mass(hass)
        if mass is None:
            raise spotify.SpotifyVirhe("musiikki_ei_valmis")
        y = await spotify.MaYhteys.avaa(hass, c or kauppa.asiakas(hass), lambda: _lupa(hass))
        try:
            rivit = await y.komento("config/providers", {"provider_domain": LAHDE})
            oma = [r for r in rivit if isinstance(r, dict) and r.get("domain") == LAHDE] if isinstance(rivit, list) else []
            if any(r.get("enabled") is False for r in oma):    # käyttäjä on ottanut sen pois Music Assistantissa: ei käännetä päälle
                raise spotify.SpotifyVirhe("radio_pois")
            lisatty = not oma
            if lisatty:
                await _lisaa(y)
        finally:
            await y.sulje()
    for _ in range(NAKYY_S * 4):
        if lahteita(mass):
            break
        await asyncio.sleep(0.25)
    return {"radio": {"tila": "kaytossa", "lisatty": lisatty}}


async def _lisaa(y):
    try:
        askel = await y.komento("config/providers/setup", {"provider_domain": LAHDE})
    except spotify.SpotifyVirhe as e:
        if str(e) in _OMAT:
            raise
        raise spotify.SpotifyVirhe("radio_luettelo_ei_vastaa", e.tiedot) from None    # Music Assistant kokeilee luettelon ennen lisäystä
    laji, syy = (askel.get("type"), str(askel.get("reason") or "")) if isinstance(askel, dict) else (None, "")
    if laji == "finish" or (laji == "abort" and syy == "already_configured"):
        return
    raise spotify.SpotifyVirhe("ma_virhe")                     # uusi vaihe, jota Klevra ei tunne: siihen ei vastata


async def lue(hass):
    """Suomen kanavat ja viimeksi kuunnellut. Lukuoikeus riittää, joten kytkintä tai vahvistusta ei tarvita kotona."""
    mass = _mass(hass)
    if mass is None:
        return _kuvaus(False, None)
    if not lahteita(mass):
        return _kuvaus(True, "ei_kaytossa")
    try:
        async with asyncio.timeout(LUETTELO_S):
            suomi = await vastaus(mass.send_command("music/browse", path=SUOMI))
    except Exception as e:  # noqa: BLE001 — virheen tekstissä voi olla osoite
        _LOGGER.info("Klevra-radio: kanavaluettelo ei vastannut (%s)", type(e).__name__)
        return _kuvaus(True, "luettelo_ei_vastaa")
    try:
        async with asyncio.timeout(LUETTELO_S):
            # Suoraa lähetystä ei kuunnella «loppuun»: ilman fully_played_only-kenttää lista olisi aina tyhjä.
            soitetut = await vastaus(mass.send_command("music/recently_played_items", limit=30, media_types=["radio"], fully_played_only=False))
    except Exception as e:  # noqa: BLE001 — lisätieto ei kaada luetteloa
        _LOGGER.info("Klevra-radio: viimeksi kuunnellut puuttuvat (%s)", type(e).__name__)
        soitetut = []
    return _kuvaus(True, "kaytossa", kanavat(suomi), viimeksi(soitetut, suomi))


def _kuvaus(ma, tila, luettelo=(), soitetut=()):
    return {"radio": {"ma": ma, "tila": tila, "kanavat": list(luettelo), "viimeksi": list(soitetut)}}
