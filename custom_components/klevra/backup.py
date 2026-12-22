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
from datetime import datetime, timezone
from typing import Any

try:  # aiohttp ja yarl ovat HA:n mukana; pelkkä varalta, ettei tuonti kaada moduulia
    from aiohttp import ClientError as _YhteysVirhe
except ImportError:  # pragma: no cover
    _YhteysVirhe = OSError
try:
    from yarl import URL as _URL
except ImportError:  # pragma: no cover
    _URL = None

from homeassistant.components.backup import AgentBackup, BackupAgent, BackupAgentError, BackupNotFound
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from . import pilvivarmuus as P
from .const import DOMAIN, OTSAKE

_LOGGER = logging.getLogger(__name__)
POLKU = "/api/silta/varmuus"
KUUNTELIJAT = "klevra_varmuus_kuuntelijat"
OSAN_YRITYKSET = 3
VIIMEISIN = "klevra_varmuus_viimeisin"   # hass.data: viimeisin lataus-yritys {tulos, syy, aika}; ei nimiä, osoitteita eikä tunnisteita
# 🔁 Palvelinkutsun uusinnat (Niko 22.12.2026: «automatic_backup_failed_upload_agents»): yksi Renderin julkaisu tai katkos ei saa hylätä yön kopiota.
# Odotus sekunteina ennen kutakin uusintaa (yhteensä 200 s + kutsujen omat aikakatkaisut); vain aikakatkaisu, yhteysvirhe ja 502/503/504, ei 4xx.
KUTSUN_ODOTUKSET = (5, 15, 30, 60, 90)
KUTSUN_AIKARAJA = 60                     # s; «valmis»: Aula kokoaa osat R2:ssa (Aulan oma R2-kutsu katkeaa 60 s:ssa), joten oma raja on selvästi pidempi
VALMIS_AIKARAJA = 180
UUDELLEEN_TILAT = (502, 503, 504)


def _osoite(url: str):
    """🔴 Allekirjoitettu osoite aiohttp:lle MUUTTUMATTOMANA: yarl muuttaisi kyselyn %2F-merkit /-merkeiksi (esim. X-Amz-Credential),
    ja allekirjoitettu merkkijono voisi poiketa lähetetystä. encoded=True lähettää osoitteen sellaisenaan."""
    return _URL(url, encoded=True) if _URL is not None else url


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

    async def kutsu(self, toiminto: str, *, uusinta: bool = True, **runko) -> dict:
        """Yksi palvelinkutsu. 🔁 Aikakatkaisu, yhteysvirhe ja 502/503/504 uusitaan kasvavalla odotuksella (KUTSUN_ODOTUKSET).
        4xx ei koskaan: pyyntö on väärä tai lataus vanhentunut, ja toisto vain viivyttäisi virhettä.
        Toisto on turvallinen: aloita ja osat voi pyytää uudelleen, valmis tarkistetaan lataus_ei_kelpaa-vastauksen jälkeen (async_upload_backup).
        🔴 Virheviesti ja loki kertovat vain virheen lajin: aiohttp-viesti voi sisältää osoitteen."""
        s = _silta(self.hass)
        if s is None:
            raise BackupAgentError("Klevra ei ole liitetty")
        istunto = async_get_clientsession(self.hass)
        odotukset = KUTSUN_ODOTUKSET if uusinta else ()
        for yritys in range(len(odotukset) + 1):
            try:
                r = await istunto.post(f"{s.palvelin}{POLKU}", json={"toiminto": toiminto, **runko},
                                       headers={OTSAKE: s.tunnus}, timeout=VALMIS_AIKARAJA if toiminto == "valmis" else KUTSUN_AIKARAJA)
                if r.status in UUDELLEEN_TILAT:
                    raise _Ohimeneva(f"HTTP {r.status}", r.status)
                data = await r.json(content_type=None)
            except _Ohimeneva as e:
                virhe, syy = e, f"Klevra-pilvi: {e.status}"
            except (asyncio.TimeoutError, OSError, _YhteysVirhe, ValueError) as e:
                virhe, syy = e, f"Klevran palvelin ei vastannut ({type(e).__name__})"
            else:
                if r.status == 404 and data.get("syy") == "ei_loydy":
                    raise BackupNotFound("Varmuuskopiota ei löydy Klevra-pilvestä")
                if r.status != 200 or not data.get("ok", True):
                    raise BackupAgentError(f"Klevra-pilvi: {data.get('syy') or r.status}")
                return data
            if yritys >= len(odotukset):
                raise BackupAgentError(syy) from None
            _LOGGER.warning("Klevra-pilvi: %s-kutsu epäonnistui (%s), uusinta %s/%s", toiminto, type(virhe).__name__, yritys + 1, len(odotukset))
            await asyncio.sleep(odotukset[yritys])


class _Ohimeneva(Exception):
    """Palvelin vastasi 502/503/504: uusitaan."""
    def __init__(self, viesti: str, status: int):
        super().__init__(viesti)
        self.status = status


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
        kuvaus = backup.as_dict()
        istunto = async_get_clientsession(self.hass)
        osoitteet: dict[int, str] = {}
        n = 0
        lataus = None
        try:
            osia = P.osia(int(backup.size))   # liian suuri (yli 2 Gt) → EiKelpaa, syy «varmuuskopio_liian_suuri» talteen
            a = await self.palvelin.kutsu("aloita", backup_id=backup.backup_id, koko=int(backup.size), osia=osia, kuvaus=kuvaus)
            lataus, osan_koko = a["lataus"], int(a.get("osan_koko") or P.OSAN_KOKO)
            osia = int(a.get("osia") or P.osia(int(backup.size), osan_koko))   # Aulan osan koko ratkaisee
            async for osa in P.paloittele(await open_stream(), osan_koko):
                n += 1
                if n not in osoitteet:
                    numerot = list(range(n, min(n + P.OSIA_KERRALLA, osia + 1)))
                    o = await self.palvelin.kutsu("osat", backup_id=backup.backup_id, lataus=lataus, numerot=numerot)
                    osoitteet = {int(x["numero"]): x["put"] for x in o.get("osat") or []}

                async def tuore(numero: int = n) -> str:
                    o = await self.palvelin.kutsu("osat", backup_id=backup.backup_id, lataus=lataus, numerot=[numero])
                    return {int(x["numero"]): x["put"] for x in o.get("osat") or []}[numero]

                await self._laheta(istunto, osoitteet.pop(n), osa, n, tuore)
            await self._valmis(backup.backup_id, lataus, n, kuvaus)
        except BaseException as e:
            self._kirjaa_yritys("epaonnistui", P.syykoodi(e))
            try:
                if lataus is None:
                    raise BackupAgentError("ei latausta")   # aloitus ei onnistunut: ei perutta mitään

                # Peruutuksessa (CancelledError) ei odotella uusintoja; muuten sama kestävyys kuin muilla kutsuilla.
                await self.palvelin.kutsu("peru", backup_id=backup.backup_id, lataus=lataus, syy=P.syykoodi(e),
                                          uusinta=not isinstance(e, asyncio.CancelledError))
            except Exception:  # noqa: BLE001 — Aula siivoaa keskeneräisen 7 vrk:n jälkeen
                pass
            raise
        self._kirjaa_yritys("onnistui")
        await self._karsi()

    async def _valmis(self, backup_id: str, lataus: str, osia: int, kuvaus: dict) -> None:
        """«Valmis» kestää toiston: jos palvelin kertoo latauksen jo päättyneen (lataus_ei_kelpaa), kopio on perillä vain, kun se
        näkyy palvelimen valmiiden listassa. Muuten virhe jää voimaan (ja lataus perutaan)."""
        try:
            await self.palvelin.kutsu("valmis", backup_id=backup_id, lataus=lataus, osia=osia, kuvaus=kuvaus)
        except BackupAgentError as e:
            if "lataus_ei_kelpaa" not in str(e):
                raise
            if not any(b.backup_id == backup_id for b in await self.async_list_backups()):
                raise

    def _kirjaa_yritys(self, tulos: str, syy: str | None = None) -> None:
        """Viimeisin yritys muistiin (näkyy Varmuuskopiot-näkymässä hallinnan kautta, vaikka palvelin ei vastaisi). Vain koodit ja aika."""
        data = getattr(self.hass, "data", None)
        if isinstance(data, dict):
            data[VIIMEISIN] = {"tulos": tulos, "syy": syy, "aika": datetime.now(timezone.utc).isoformat()}

    async def _laheta(self, istunto, url: str, osa: bytes, n: int, tuore: Callable[[], Coroutine[Any, Any, str]] | None = None) -> None:
        """Osa R2:een. 🔁 403 = osoite vanhentunut: seuraava yritys käyttää tuoretta osoitetta (`tuore`), ei samaa uudelleen.
        🔴 Lokiin ei osoitetta eikä virheviestiä (aiohttp-viesti sisältää osoitteen): vain osan numero ja syyn laji."""
        for yritys in range(1, OSAN_YRITYKSET + 1):
            vanhentunut = False
            try:
                r = await istunto.put(_osoite(url), data=osa, timeout=300)
                if r.status in (200, 201):
                    return
                vanhentunut = r.status == 403
                virhe = f"HTTP {r.status}"
            except (asyncio.TimeoutError, OSError, _YhteysVirhe) as e:
                virhe = type(e).__name__
            _LOGGER.warning("Klevra-pilvi: osa %s epäonnistui (%s), yritys %s", n, virhe, yritys)
            await asyncio.sleep(2 * yritys)
            if vanhentunut and tuore is not None and yritys < OSAN_YRITYKSET:
                try:
                    url = await tuore()
                except (BackupAgentError, KeyError):
                    pass   # sama osoite ei parane, mutta jäljellä olevat yritykset käytetään silti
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
        r = await istunto.get(_osoite(url), timeout=None)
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
