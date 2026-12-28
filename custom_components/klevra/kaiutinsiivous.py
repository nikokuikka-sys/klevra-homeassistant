"""🧹 Poistetun kaiuttimen soitin pois myös Music Assistantista (Niko 28.12.2026 klo 15.15: «Eteinen – Ei vastaa nyt» jäi Mediaan).

Music Assistant pitää kadonneen soittimen asetuksissaan, joten Home Assistantin entiteetti jää näkyviin, vaikka kaiutin on unohdettu.

🔴 Vain Klevra Kaiuttimien tekemä soitin: laiterekisterissä valmistaja VALMISTAJA ja mallin lopussa kaiuttimen oma satunnainen tunnus (k_xxxxxxxx),
   joka ei ole enää lisäosan listalla. Nimestä ei päätellä. Ohjauspaneeli on samaa valmistajaa, mutta sillä ei ole tätä tunnusta.
🔴 Ei soitinta, johon Music Assistantilla on yhteys tai jolla on muukin ulostulo kuin Sendspin.
🔴 Vain tuoreesta ja onnistuneesta lisäosan vastauksesta. Aiemmin poistettu poistetaan vasta, kun se on puuttunut jokaisesta luvusta VARMA_S ajan.
   Epäonnistunut luku, puuttuva tai vajaa lista ja tyhjä lista aloittavat odotuksen alusta: tyhjä lista ei poista mitään ajastetusti, koska
   käynnistyvä tai tallennuksensa menettänyt lisäosa vastaa samoin. Vain nimenomainen «unohda» poistaa viimeisenkin.
🔴 Kaksi kotia voi käyttää samaa Music Assistantia. Ajastetusti poistetaan kaiutin, joka on ollut tämän kodin listalla (muistissa). Ennen tätä versiota
   poistetusta ei ole muistia: se poistetaan vasta VIERAS_S:n kuluttua ja vain, kun Music Assistant on tämän kodin oma lisäosa eikä yhtään
   toisen kodin Klevra-kaiutinta ole näkynyt.
Music Assistant ei vastaa → uusi yritys minuutin välein kaiutinlistan päivityksessä. Mitään ei tarvitse muistaa: jäänyt soitin tunnistetaan uudelleen.
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
from urllib.parse import urlsplit

from .kaiuttimet import VALMISTAJA

_LOGGER = logging.getLogger(__name__)

VARMA_S = 900
VIERAS_S = 3600
YRITYKSET_S = (2, 5, 15)           # heti unohtamisen jälkeen: kaiuttimen yhteys katkeaa hetken päästä
SIIVOUS_S = 2                      # Home Assistantin integraatio poistaa entiteetin yleensä itse
_SISAINEN = re.compile(r"[a-z0-9-]*music-assistant|172\.30\.3[23]\.\d{1,3}")
_MALLI = re.compile(r"\((k_[0-9a-f]{8})\)$")


def tunnus_mallista(valmistaja, malli):
    """Kaiuttimen tunnus laiterekisterin tiedoista, tai None = ei varmasti Klevra Kaiuttimien tekemä."""
    m = _MALLI.search(str(malli or "")) if valmistaja == VALMISTAJA else None
    return m[1] if m else None


def saa_poistaa(p):
    """Music Assistantin soitin, jonka laite on poissa ja jolla on vain Sendspin-ulostulo."""
    laajat = [str(o.get("protocol_domain") or "") for o in p.get("output_protocols") or [] if isinstance(o, dict)]
    return p.get("type") == "player" and p.get("available") is False and all(x == "sendspin" for x in laajat) \
        and (bool(laajat) or str(p.get("provider") or "").startswith("sendspin"))


class Kaiutinsiivous:
    def __init__(self, hass, kello=time.monotonic):
        self.hass, self._kello = hass, kello
        self._puuttunut = {}               # tunnus → aika, josta alkaen se on puuttunut jokaisesta luvusta
        self._vieraat = set()              # toisen kodin kaiuttimet: Music Assistantilla on niihin yhteys, mutta ne eivät ole olleet tämän kodin listalla
        self._lukko = asyncio.Lock()

    def havaitse(self, listattu, omat=()):
        """Jokaisesta luvusta. `listattu`: tunnukset täydestä luettelosta. None = luku epäonnistui tai luettelo oli vajaa."""
        if not listattu:
            self._puuttunut = {}
            return
        nyt, jaaneet = self._kello(), self.jaaneet(listattu)
        self._puuttunut = {t: self._puuttunut.get(t, nyt) for t, _ in jaaneet}
        for t, e in jaaneet:
            st = self.hass.states.get(e.entity_id)
            if t not in omat and st is not None and st.state not in ("unavailable", "unknown"):
                self._vieraat.add(t)

    def _vanhentunut(self, t, omat):
        if t not in self._puuttunut:
            return False
        ika = self._kello() - self._puuttunut[t]
        return ika >= VARMA_S if t in omat else ika >= VIERAS_S and not self._vieraat - set(omat) and self._oma_ma()

    def _oma_ma(self):
        """Onko Music Assistant tämän Home Assistantin lisäosa? Lisäosan osoite on Supervisorin sisäverkossa. Muu on epävarma."""
        for m in self.hass.config_entries.async_entries("music_assistant"):
            mass = getattr(getattr(m, "runtime_data", None), "mass", None)
            isanta = urlsplit(str(m.data.get("url") or "")).hostname or ""
            if getattr(getattr(mass, "server_info", None), "homeassistant_addon", None) is not True or not _SISAINEN.fullmatch(isanta):
                return False
        return True

    def jaaneet(self, nykyiset):
        """[(tunnus, entiteetti)]: Klevra Kaiuttimien tekemät soittimet, joiden kaiutinta ei ole enää."""
        from homeassistant.helpers import device_registry, entity_registry

        from .laitetunnus import laitekentta

        dr, ulos = device_registry.async_get(self.hass), []
        for e in entity_registry.async_get(self.hass).entities.values():
            if e.platform != "music_assistant" or e.domain != "media_player" or not e.device_id or (d := dr.async_get(e.device_id)) is None:
                continue
            t = tunnus_mallista(laitekentta(d, "manufacturer"), laitekentta(d, "model"))
            if t and t not in nykyiset:
                ulos.append((t, e))
        return ulos

    async def siivoa(self, nykyiset, heti=(), omat=()):
        """`nykyiset`: lisäosan kaiuttimien tunnukset tuoreesta vastauksesta. `heti`: juuri unohdetut, joita ei odoteta. `omat`: tämän kodin listalla
        joskus olleet. → jäikö jokin poistamatta."""
        async with self._lukko:
            tyo = [(t, e) for t, e in self.jaaneet(nykyiset) if t in heti or nykyiset and self._vanhentunut(t, omat)]
            if not tyo:
                return False
            from . import yhdessa

            y = yhdessa.hae(self.hass)
            try:
                soittimet = {p["player_id"]: p for p in await y.soittimet()}
            except yhdessa.YhdessaVirhe:
                return True
            kesken = False
            for _t, e in tyo:
                p = soittimet.get(e.unique_id)
                try:
                    if p is not None:
                        if not saa_poistaa(p):
                            kesken = True
                            continue
                        await y.poista_soitin(e.unique_id)
                    elif not soittimet:
                        kesken = True              # Music Assistant on vasta käynnistymässä
                        continue
                except yhdessa.YhdessaVirhe:
                    kesken = True
                    continue
                await asyncio.sleep(SIIVOUS_S)
                self._poista_entiteetti(e)
                _LOGGER.info("Klevra-kaiuttimet: poistetun kaiuttimen soitin poistettiin Music Assistantista")
            return kesken

    def _poista_entiteetti(self, e):
        """Entiteetti ja sen laite, jos ne jäivät. Laitteen muiden integraatioiden tietoihin ei kosketa."""
        from homeassistant.helpers import device_registry, entity_registry

        er, dr = entity_registry.async_get(self.hass), device_registry.async_get(self.hass)
        nyt = er.async_get(e.entity_id)
        if nyt is not None and nyt.platform == "music_assistant" and nyt.unique_id == e.unique_id:
            er.async_remove(e.entity_id)
        d = dr.async_get(e.device_id)
        if d is not None and not entity_registry.async_entries_for_device(er, d.id, include_disabled_entities=True):
            dr.async_update_device(d.id, remove_config_entry_id=e.config_entry_id)
