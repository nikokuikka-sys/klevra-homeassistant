"""🔐 Lisäyslomakkeiden kentät salattuina kotiin. Koti kertoo palvelimelle julkisen avaimensa (`lisaosa.lomakeavain`), ja lomakkeen kentät
tulevat kenttänä `salattu` {julkinen, sinetti}, jonka vain tämä Home Assistant avaa.

Avainpari syntyy muistiin jokaisessa Home Assistantin käynnistyksessä eikä tallennu levylle. Salaus on sama kuin pilvivarmuus.avaa. Salattuun
sisältöön kuuluu toiminto ja lisäyksen tunnus: paketti kelpaa vain siihen tehtävään, johon se tehtiin."""
import json
import logging

_LOGGER = logging.getLogger(__name__)
AVAIN = "klevra_lomakeavain"
INFO = b"klevra-lomake-1"
KENTAT = ("syote", "salasana")


class EiAvaudu(Exception):
    """Paketti ei ole tälle kodille tai tälle tehtävälle."""


def _pari(hass):
    from . import pilvivarmuus

    pari = hass.data.get(AVAIN)
    if pari is None:
        pari = hass.data[AVAIN] = pilvivarmuus.uusi_avainpari()
    return pari


def julkinen(hass):
    """Julkinen avain palvelimelle, tai None (silloin lomake tulee kuten ennen)."""
    try:
        return _pari(hass)[1]
    except Exception as e:  # noqa: BLE001 — lisätieto ei saa estää havaintoja
        _LOGGER.warning("Klevra: lomakeavainta ei saatu (%s)", type(e).__name__)
        return None


def avaa(hass, toiminto, tiedot):
    """Tehtävän tiedot selväkielisinä. Ilman `salattu`-kenttää sellaisenaan. EiAvaudu, jos paketti ei kelpaa."""
    if not isinstance(tiedot, dict) or "salattu" not in tiedot:
        return tiedot
    from . import pilvivarmuus

    ulos = {k: v for k, v in tiedot.items() if k != "salattu" and k not in KENTAT}
    paketti = tiedot["salattu"]
    try:
        x = json.loads(pilvivarmuus.avaa(_pari(hass)[0], paketti["julkinen"], paketti["sinetti"], INFO))
        oikea = x["toiminto"] == str(toiminto) and x["flow_id"] == (None if tiedot.get("flow_id") is None else str(tiedot["flow_id"]))
        kentat = x["kentat"] if oikea else None
    except Exception:  # noqa: BLE001 — syytä ei kerrota tarkemmin
        raise EiAvaudu from None
    if not isinstance(kentat, dict):
        raise EiAvaudu
    return {**ulos, **{k: kentat[k] for k in KENTAT if k in kentat}}
