"""📍 Paikan nimi Home Assistantin omaan palo- ja vuotoilmoitukseen (omistajan toive 25.12.2026).

Companion-ilmoitus lähtee kotoa ilman palvelinta, joten nimi on tallessa täällä. Palvelin antaa sen havaintovastauksessa
(`paikan_nimi`) vain, kun omistajalla on useampi koti; tyhjä teksti poistaa nimen ja puuttuva kenttä jättää sen ennalleen.
Muoto on sama kuin palvelimen omissa ilmoituksissa (ilmoitusPaikka.js `muotoile`), aineisto tests/fixtuurit/ilmoitus_paikka.json.
🔴 Klevralle lähtevään ilmoitukseen nimeä ei lisätä: palvelin lisää sen itse vastaanottajan mukaan. Nimeä ei kirjoiteta lokiin.
"""
import logging
import re
import unicodedata

_LOGGER = logging.getLogger(__name__)
PAIKANNIMI_AVAIN = "klevra_paikannimi"
KENTTA = "paikan_nimi"
NIMI_MAX, OTSIKKO_MAX = 22, 46
PIENELLA = re.compile(r"(Päivitys|Päivitykset|Palohälytys|Vesivuoto|Vuoto|Vesi|Veden|Hälytys|Lataus|Ajastus|Ajastuksen|Pilvivarmuuskopio|Auto|Joku"
                      r"|Kutsu|Tilanteen|Uusi|Tarkista)(?=[\s:]|$)")


def siisti(s):
    """Yksi rivi: ohjausmerkit pois, välit yhdeksi."""
    return " ".join(re.sub(r"[\x00-\x1f\x7f\u2028\u2029]", " ", s).split()) if isinstance(s, str) else ""


def lyhenna(nimi):
    """Pitkästä nimestä lyhenee alku, jotta lopun numero erottaa saman kadun kodit («Pitkänesimerk… 12 A 34»)."""
    n = siisti(nimi)
    if len(n) <= NIMI_MAX:
        return n
    m = re.search(r" [0-9].{0,9}$", n)
    loppu = m[0] if m else ""
    return n[:NIMI_MAX - 1 - len(loppu)].rstrip() + "…" + loppu


def _emoji(s):
    """Otsikon alun kuvamerkit väleineen."""
    i = 0
    while i < len(s) and (unicodedata.category(s[i]) == "So" or s[i] in "\ufe0f\u200d"):
        i += 1
    return s[:i] + " " * (len(s[i:]) - len(s[i:].lstrip())) if i else ""


def muotoile(otsikko, teksti, nimi):
    """(otsikko, teksti) paikan nimellä. Tapahtuma ei katkea: jos otsikko ei mahdu, sen loppuosa siirtyy tekstin alkuun. Puhdas."""
    n = lyhenna(nimi)
    if not n:
        return otsikko, teksti
    alku = siisti(otsikko)
    e = _emoji(alku)
    o = alku[len(e):]

    def yhdista(x):
        if ": " in x:
            return f"{e}{n} · {x}"
        return f"{e}{n}: " + (x[0].lower() + x[1:] if PIENELLA.match(x) else x)

    def liita(x):
        return (x if re.search(r"[.!?…]$", x) else x + ".") + (" " + teksti if teksti else "")

    if len(yhdista(o)) <= OTSIKKO_MAX:
        return yhdista(o), teksti
    paa, erotin, loppu = o.partition(": ")
    if erotin and paa and len(yhdista(paa)) <= OTSIKKO_MAX:
        return yhdista(paa), liita(loppu)
    return f"{e}{n}", liita(o)


class PaikanNimi:
    """Nimi muistissa ja levyllä: hälytys voi tulla heti uudelleenkäynnistyksen jälkeen, ennen ensimmäistä vastausta."""

    def __init__(self, hass, varasto=None):
        if varasto is None:
            from homeassistant.helpers.storage import Store

            varasto = Store(hass, 1, "klevra.paikannimi")
        self._varasto, self.nimi = varasto, ""

    async def lataa(self):
        try:
            self.nimi = lyhenna((await self._varasto.async_load() or {}).get("nimi"))
        except Exception as e:  # noqa: BLE001 — ilmoitus toimii ilman nimeä
            _LOGGER.warning("Klevra: paikan nimeä ei voitu lukea (%s)", type(e).__name__)

    async def vastaus(self, data):
        """Palvelimen vastaus. Kirjoitetaan levylle vain muutos."""
        if not isinstance(data.get(KENTTA), str):
            return
        uusi = lyhenna(data[KENTTA])
        if uusi != self.nimi:
            self.nimi = uusi
            await self._varasto.async_save({"nimi": uusi})


def ilmoitukseen(hass, otsikko, teksti):
    """🔴 Ei heitä: palohälytys lähtee ilman nimeä, jos jokin menee vikaan."""
    try:
        o = hass.data.get(PAIKANNIMI_AVAIN)
        return muotoile(otsikko, teksti, o.nimi) if o is not None and o.nimi else (otsikko, teksti)
    except Exception as e:  # noqa: BLE001
        _LOGGER.warning("Klevra: paikan nimeä ei voitu lisätä ilmoitukseen (%s)", type(e).__name__)
        return otsikko, teksti
