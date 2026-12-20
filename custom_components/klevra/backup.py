"""☁️ Home Assistantin varmuuskopioagentti «Klevra-pilvi» (pilvivarmuus.py, HA 2025.1+).

HA löytää tämän alustan itse (`backup`-integraation alustahaku). Vanhempi HA ei lataa tiedostoa lainkaan, joten
tuontivirhe ei kaada lisäosaa: kaikki `homeassistant.components.backup`-tuonnit ovat tämän moduulin sisällä.

Tiedosto ei kulje Klevran palvelimen kautta: palvelin antaa allekirjoitetut osoitteet (Aulan osalataus, R2), ja
agentti lähettää osat suoraan R2:een. Palvelimelle menee vain kuvaus (AgentBackup.as_dict: aika, koko, HA-versio).
"""
from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator, Callable, Coroutine
from typing import Any

from homeassistant.components.backup import AgentBackup, BackupAgent, BackupAgentError, BackupNotFound
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from . import pilvivarmuus as P
from .const import DOMAIN, OTSAKE

_LOGGER = logging.getLogger(__name__)
POLKU = "/api/silta/varmuus"
KUUNTELIJAT = "klevra_varmuus_kuuntelijat"
OSAN_YRITYKSET = 3


def _silta(hass: HomeAssistant):
    d = hass.data.get(DOMAIN)
    if isinstance(d, dict):
        return next((s for s in d.values() if getattr(s, "palvelin", None)), None)
    return d if getattr(d, "palvelin", None) else None


async def async_get_backup_agents(hass: HomeAssistant, **kwargs: Any) -> list[BackupAgent]:
    return [KlevraPilvi(hass)] if _silta(hass) is not None else []


@callback
def async_register_backup_agents_listener(hass: HomeAssistant, *, listener: Callable[[], None], **kwargs: Any) -> Callable[[], None]:
    hass.data.setdefault(KUUNTELIJAT, []).append(listener)

    @callback
    def poista() -> None:
        hass.data.get(KUUNTELIJAT, []).remove(listener)

    return poista


class Palvelin:
    """Klevran palvelimen varmuuskopioreitti (sillan tunnuksella). Palvelin rajaa polun kotiin."""

    def __init__(self, hass: HomeAssistant):
        self.hass = hass

    async def kutsu(self, toiminto: str, **runko) -> dict:
        s = _silta(self.hass)
        if s is None:
            raise BackupAgentError("Klevra ei ole liitetty")
        istunto = async_get_clientsession(self.hass)
        try:
            r = await istunto.post(f"{s.palvelin}{POLKU}", json={"toiminto": toiminto, **runko},
                                   headers={OTSAKE: s.tunnus}, timeout=60)
            data = await r.json(content_type=None)
        except (asyncio.TimeoutError, OSError, ValueError) as e:
            raise BackupAgentError(f"Klevran palvelin ei vastannut: {e}") from e
        if r.status == 404 and data.get("syy") == "ei_loydy":
            raise BackupNotFound("Varmuuskopiota ei löydy Klevra-pilvestä")
        if r.status != 200 or not data.get("ok", True):
            raise BackupAgentError(f"Klevra-pilvi: {data.get('syy') or r.status}")
        return data


class KlevraPilvi(BackupAgent):
    domain = DOMAIN
    name = P.AGENTTI_NIMI
    unique_id = P.AGENTTI_ID

    def __init__(self, hass: HomeAssistant):
        super().__init__()
        self.hass = hass
        self.palvelin = Palvelin(hass)

    async def async_upload_backup(self, *, open_stream: Callable[[], Coroutine[Any, Any, AsyncIterator[bytes]]],
                                  backup: AgentBackup, **kwargs: Any) -> None:
        if not P.tunnus_kelpaa(backup.backup_id):
            raise BackupAgentError("Varmuuskopion tunnus ei kelpaa")
        osia = P.osia(int(backup.size))
        kuvaus = backup.as_dict()
        a = await self.palvelin.kutsu("aloita", backup_id=backup.backup_id, koko=int(backup.size), osia=osia, kuvaus=kuvaus)
        lataus, osan_koko = a["lataus"], int(a.get("osan_koko") or P.OSAN_KOKO)
        osia = int(a.get("osia") or P.osia(int(backup.size), osan_koko))   # Aulan osan koko ratkaisee
        istunto = async_get_clientsession(self.hass)
        osoitteet: dict[int, str] = {}
        n = 0
        try:
            async for osa in P.paloittele(await open_stream(), osan_koko):
                n += 1
                if n not in osoitteet:
                    numerot = list(range(n, min(n + P.OSIA_KERRALLA, osia + 1)))
                    o = await self.palvelin.kutsu("osat", backup_id=backup.backup_id, lataus=lataus, numerot=numerot)
                    osoitteet = {int(x["numero"]): x["put"] for x in o.get("osat") or []}
                await self._laheta(istunto, osoitteet.pop(n), osa, n)
            await self.palvelin.kutsu("valmis", backup_id=backup.backup_id, lataus=lataus, osia=n, kuvaus=kuvaus)
        except BaseException as e:
            try:
                await self.palvelin.kutsu("peru", backup_id=backup.backup_id, lataus=lataus, syy=P.syykoodi(e))
            except Exception:  # noqa: BLE001 — Aula siivoaa keskeneräisen 7 vrk:n jälkeen
                pass
            raise
        await self._karsi()

    async def _laheta(self, istunto, url: str, osa: bytes, n: int) -> None:
        for yritys in range(1, OSAN_YRITYKSET + 1):
            try:
                r = await istunto.put(url, data=osa, timeout=300)
                if r.status in (200, 201):
                    return
                virhe = f"HTTP {r.status}"
            except (asyncio.TimeoutError, OSError) as e:
                virhe = str(e)
            _LOGGER.warning("Klevra-pilvi: osa %s epäonnistui (%s), yritys %s", n, virhe, yritys)
            await asyncio.sleep(2 * yritys)
        raise BackupAgentError(f"Osa {n} ei mennyt perille")

    async def _karsi(self) -> None:
        """7 yötä + 4 viikkoa (pilvivarmuus.karsi). Virhe ei kaada juuri onnistunutta varmuuskopiota."""
        try:
            asetus = (await self.palvelin.kutsu("lista")).get("asetus") or {}
            kopiot = [b.as_dict() for b in await self.async_list_backups()]
            # 🔴 0 viikkoa on oikea asetus, ei «puuttuu» (`or` vaihtaisi sen oletukseksi 4).
            yot = asetus.get("yot") if asetus.get("yot") is not None else P.OLETUS_YOT
            viikot = asetus.get("viikot") if asetus.get("viikot") is not None else P.OLETUS_VIIKOT
            for bid in P.karsi(kopiot, int(yot), int(viikot)):
                await self.async_delete_backup(bid)
        except Exception as e:  # noqa: BLE001
            _LOGGER.warning("Klevra-pilvi: vanhojen karsinta ei onnistunut: %s", e)

    async def async_list_backups(self, **kwargs: Any) -> list[AgentBackup]:
        data = await self.palvelin.kutsu("lista")
        ulos = []
        for k in data.get("varmuuskopiot") or []:
            try:
                ulos.append(AgentBackup.from_dict(k))
            except Exception:  # noqa: BLE001 — rikkinäinen kuvaus ohitetaan, muut näkyvät
                continue
        return ulos

    async def async_get_backup(self, backup_id: str, **kwargs: Any) -> AgentBackup:
        for b in await self.async_list_backups():
            if b.backup_id == backup_id:
                return b
        raise BackupNotFound(f"Varmuuskopiota {backup_id} ei löydy")

    async def async_download_backup(self, backup_id: str, **kwargs: Any) -> AsyncIterator[bytes]:
        if not P.tunnus_kelpaa(backup_id):
            raise BackupNotFound("Varmuuskopion tunnus ei kelpaa")
        url = (await self.palvelin.kutsu("nouto", backup_id=backup_id))["get"]
        istunto = async_get_clientsession(self.hass)
        r = await istunto.get(url, timeout=None)
        if r.status != 200:
            raise BackupAgentError(f"Nouto epäonnistui: HTTP {r.status}")

        async def virta():
            async for pala in r.content.iter_chunked(1024 * 1024):
                yield pala

        return virta()

    async def async_delete_backup(self, backup_id: str, **kwargs: Any) -> None:
        if not P.tunnus_kelpaa(backup_id):
            raise BackupNotFound("Varmuuskopion tunnus ei kelpaa")
        await self.palvelin.kutsu("poista", backup_id=backup_id)
