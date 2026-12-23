"""⏸ HALLINTA 130: Klevran omien automaatioiden tauko, joka muistaa, mikä oli käytössä (saunatila, Home 1 23.12.2026).

Ongelma: loppu kytki päälle kaikki tallennushetkellä käytössä olleet automaatiot. Jos käyttäjä oli sen jälkeen ottanut kosteusautomaation
pois käytöstä, sauna toi sen takaisin oppivan puhaltimen rinnalle (kaksoisohjaus). Nyt tauko kirjaa alussa käytössä olevat, ja loppu
palauttaa vain ne.

🔴 Muisti levylle ENNEN sammutusta (`.storage/klevra.automaatiotauko`): HA:n uudelleenkäynnistys kesken tauon ei hukkaa palautusta.
🔴 Vain `klevra_`-automaatiot, haku tunnuksesta (`id`-attribuutti). Automaatio kutsuu palvelua `klevra.automaatio_tauko`, ei palvelinta."""
from __future__ import annotations

import asyncio
import re

PALVELU = "automaatio_tauko"
ETULIITE = "klevra_"
TUNNUS = re.compile(r"[A-Za-z0-9_-]{1,40}")
TUNNUKSIA_MAX = 20


def tarkista(tiedot):
    """(avain, [tunnus], tauko) tai ValueError. Puhdas."""
    avain, tunnukset, tauko = tiedot.get("avain"), tiedot.get("tunnukset"), tiedot.get("tauko")
    if not isinstance(avain, str) or not TUNNUS.fullmatch(avain):
        raise ValueError("avain_ei_kelpaa")
    if not isinstance(tauko, bool):
        raise ValueError("tauko_ei_kelpaa")
    if not isinstance(tunnukset, list) or not 1 <= len(tunnukset) <= TUNNUKSIA_MAX or not all(isinstance(t, str) and TUNNUS.fullmatch(t) for t in tunnukset):
        raise ValueError("tunnukset_ei_kelpaa")
    return avain, list(dict.fromkeys(tunnukset)), tauko


def askel(tiedot):
    """Paketin askel → HA:n palvelukutsu. Virhe ei katkaise automaatiota: saunan valot ja turva-aika toimivat silti. Puhdas."""
    avain, tunnukset, tauko = tarkista(tiedot)
    return {"service": "klevra." + PALVELU, "data": {"avain": avain, "tunnukset": tunnukset, "tauko": tauko}, "continue_on_error": True}


class Automaatiotauko:
    def __init__(self, hass):
        from homeassistant.helpers.storage import Store

        self.hass = hass
        self._varasto = Store(hass, 1, "klevra.automaatiotauko")
        self.muisti = None             # avain → [tunnus]: alussa käytössä olleet
        self._lukko = asyncio.Lock()

    def _tilat(self):
        return {str(s.attributes.get("id"))[len(ETULIITE):]: s for s in self.hass.states.async_all("automation")
                if str(s.attributes.get("id") or "").startswith(ETULIITE) and s.state in ("on", "off")}

    async def _kytke(self, tilat, tunnukset, paalle):
        for t in tunnukset:
            await self.hass.services.async_call("automation", "turn_on" if paalle else "turn_off", {"entity_id": tilat[t].entity_id}, blocking=True)

    async def aja(self, tiedot):
        avain, tunnukset, tauko = tarkista(tiedot)
        async with self._lukko:
            if self.muisti is None:
                d = await self._varasto.async_load() or {}
                self.muisti = {k: [str(t) for t in v] for k, v in d.items() if isinstance(v, list)}
            tilat, vanha = self._tilat(), self.muisti.get(avain, [])
            if tauko:
                kaytossa = [t for t in tunnukset if t in tilat and tilat[t].state == "on"]
                # Tauko voi alkaa uudelleen kesken tauon: jo tauolla olevat pysyvät muistissa.
                self.muisti[avain] = list(dict.fromkeys(vanha + kaytossa))
                await self._varasto.async_save(self.muisti)
                await self._kytke(tilat, kaytossa, False)
                return kaytossa
            # Muistista, ei listasta: automaatio palaa, vaikka saunatila olisi tallennettu uudelleen kesken tauon.
            palaa = [t for t in vanha if t in tilat]
            await self._kytke(tilat, [t for t in palaa if tilat[t].state == "off"], True)
            # Hetken ilman yhteyttä oleva jää muistiin seuraavaan palautukseen.
            jaa = [t for t in vanha if t not in tilat]
            if jaa:
                self.muisti[avain] = jaa
            else:
                self.muisti.pop(avain, None)
            await self._varasto.async_save(self.muisti)
            return palaa


def rekisteroi(hass):
    from .const import DOMAIN

    if hass.services.has_service(DOMAIN, PALVELU):
        return
    tauko = Automaatiotauko(hass)

    async def _palvelu(kutsu):
        from homeassistant.exceptions import ServiceValidationError

        try:
            await tauko.aja(dict(kutsu.data))
        except ValueError as e:
            raise ServiceValidationError(str(e)) from None

    hass.services.async_register(DOMAIN, PALVELU, _palvelu)
