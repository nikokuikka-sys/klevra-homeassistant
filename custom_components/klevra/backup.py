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
from .const import DOMAIN, OTSAKE, VARMUUS_VIIMEISIN

_LOGGER = logging.getLogger(__name__)
POLKU = "/api/silta/varmuus"
KUUNTELIJAT = "klevra_varmuus_kuuntelijat"
OSAN_YRITYKSET = 5
OSAN_ODOTUKSET = (10, 20, 30, 60)         # s yritysten välissä (yhteensä 120 s): kodin lyhyt nettikatko ei saa kaataa kopiota
# Latausketju uusii (aloita, osat, valmis, peru); lukukutsut ja poisto yrittävät kerran, ettei HA:n Varmuuskopiot-sivu jumitu palvelimen ollessa alhaalla.
UUSITTAVAT = ("aloita", "osat", "valmis", "peru")
# 5xx-vastauksen syy: ohimenevät uusitaan, kaikki muut (pilvivarmuus_ei_kaytossa, aula_hylkasi, aula_avain_ei_kelpaa, aula_pyynto_ei_kelpaa…) ulos heti.
OHIMENEVAT_SYYT = ("aula_ei_vastaa", "virhe", "ei_kantaa")
AULA_VIRHE_UUSINTOJA = 2                  # aula_virhe voi olla Aulan oma 5xx: enintään kaksi uusintaa
VIIMEISIN = VARMUUS_VIIMEISIN   # hass.data: viimeisin lataus-yritys {tulos, syy, aika}; ei nimiä, osoitteita eikä tunnisteita
# 🔁 Palvelinkutsun uusinnat (Niko 22.12.2026: «automatic_backup_failed_upload_agents»): lyhyt palvelin- tai verkkokatko ei saa hylätä yön kopiota.
# Juurisyytä ei ole todettu: uusinnat eivät korjaa pysyvää vikaa, siksi pysyvä syy luetaan palvelimen vastauksesta ja pidetään näkyvillä.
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


def _sillat(hass: HomeAssistant) -> list:
    """Kaikki liitetyt Klevra-sillat (config entryt). Kaksi merkintää samassa HA:ssa on mahdollinen, ja vanhentunut tunnus ei saa estää toista."""
    d = hass.data.get(DOMAIN)
    ehdokkaat = list(d.values()) if isinstance(d, dict) else [d]
    return [x for x in ehdokkaat if getattr(x, "palvelin", None) and getattr(x, "tunnus", None)]


def _lepaa(hass: HomeAssistant, silta) -> bool:
    """👥 Toinen Klevra-merkintä ohjaa (yksimerkinta.py). Virhe ei saa estää varmuuskopiota."""
    try:
        from .yksimerkinta import lepaa
        return lepaa(hass, silta)
    except Exception:  # noqa: BLE001
        return False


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

    async def kutsu(self, toiminto: str, *, uusinta: bool | None = None, **runko) -> dict:
        """Palvelinkutsu sillan tunnuksella. 🔑 Jos palvelin ei tunne tunnusta (401 tunnus_ei_kelpaa), kokeillaan seuraavaa liitettyä siltaa
        (kaksi Klevra-merkintää samassa HA:ssa: vanhentunut tunnus ei saa estää toimivaa); toimiva muistetaan seuraavia kutsuja varten.
        Kaikki hylätty → virhe tunnus_ei_kelpaa (syy näkyy)."""
        sillat = _sillat(self.hass)
        if not sillat:
            raise BackupAgentError("Klevra ei ole liitetty")
        toimiva = getattr(self, "_toimiva_tunnus", None)
        # Ohjaava silta ensin: kahden voimassa olevan tunnuksen kodissa kopio ei saa mennä vanhemman kodin pilveen. Sitten viimeksi toiminut.
        sillat.sort(key=lambda x: (_lepaa(self.hass, x), x.tunnus != toimiva))
        for i, silta in enumerate(sillat):
            try:
                tulos = await self._kutsu_sillalla(silta, toiminto, uusinta, runko)
            except BackupAgentError as e:
                if "tunnus_ei_kelpaa" in str(e) and i < len(sillat) - 1:
                    continue
                raise
            self._toimiva_tunnus = silta.tunnus
            return tulos
        raise BackupAgentError("Klevra ei ole liitetty")   # ei tässä (sillat ei tyhjä); varalta

    async def _kutsu_sillalla(self, s, toiminto: str, uusinta: bool | None, runko: dict) -> dict:
        """Yksi palvelinkutsu. 🔁 Latausketjun kutsut (UUSITTAVAT) uusivat aikakatkaisun, yhteysvirheen ja 502/503/504:n kasvavalla odotuksella
        (KUTSUN_ODOTUKSET); lukukutsut ja poisto yrittävät kerran. 4xx ei koskaan: pyyntö on väärä tai lataus vanhentunut.
        5xx-vastauksen `syy` luetaan ja säilytetään: pysyvä syy (esim. aula_hylkasi) päättää heti, ohimenevä uusitaan (OHIMENEVAT_SYYT),
        aula_virhe enintään kahdesti. 🔴 Virheviesti ja loki kertovat vain virheen lajin ja syykoodin: aiohttp-viesti voi sisältää osoitteen."""
        istunto = async_get_clientsession(self.hass)
        odotukset = KUTSUN_ODOTUKSET if (toiminto in UUSITTAVAT if uusinta is None else uusinta) else ()
        aula_virheita = 0
        for yritys in range(len(odotukset) + 1):
            try:
                r = await istunto.post(f"{s.palvelin}{POLKU}", json={"toiminto": toiminto, **runko},
                                       headers={OTSAKE: s.tunnus}, timeout=VALMIS_AIKARAJA if toiminto == "valmis" else KUTSUN_AIKARAJA)
                if r.status in UUDELLEEN_TILAT:
                    try:
                        syy_data = await r.json(content_type=None)   # lukeminen vapauttaa yhteyden
                    except (ValueError, TypeError, _YhteysVirhe, OSError):
                        syy_data = None
                    syy = syy_data.get("syy") if isinstance(syy_data, dict) else None
                    syy = syy if isinstance(syy, str) and P.syy_kelpaa(syy) else None
                    raise _Ohimeneva(f"HTTP {r.status}", r.status, syy)
                data = await r.json(content_type=None)
            except _Ohimeneva as e:
                virhe, syy = e, f"Klevra-pilvi: {e.syy or e.status}"
                if e.syy is not None and e.syy not in OHIMENEVAT_SYYT:
                    if e.syy != "aula_virhe":
                        raise BackupAgentError(syy) from None     # pysyvä syy: ulos heti, syy pysyy
                    aula_virheita += 1
                    if aula_virheita > AULA_VIRHE_UUSINTOJA:
                        raise BackupAgentError(syy) from None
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
    def __init__(self, viesti: str, status: int, syy: str | None = None):
        super().__init__(viesti)
        self.status, self.syy = status, syy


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
            if not any(b.backup_id == backup_id for b in await self._lista(uusinta=True)):   # valmiin tarkistus kuuluu latausketjuun: uusii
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
                vapauta = getattr(r, "release", None)
                if callable(vapauta):
                    vapauta()   # hylätty vastaus ei saa jättää yhteyttä auki
            except (asyncio.TimeoutError, OSError, _YhteysVirhe) as e:
                virhe = type(e).__name__
            if yritys == OSAN_YRITYKSET:
                _LOGGER.warning("Klevra-pilvi: osa %s epäonnistui (%s), yritykset käytetty", n, virhe)
                break
            _LOGGER.warning("Klevra-pilvi: osa %s epäonnistui (%s), yritys %s/%s", n, virhe, yritys, OSAN_YRITYKSET)
            await asyncio.sleep(OSAN_ODOTUKSET[yritys - 1])
            if vanhentunut and tuore is not None:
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
        return await self._lista(uusinta=False)   # HA:n Varmuuskopiot-sivu: ei odotella uusintoja palvelimen ollessa alhaalla

    async def _lista(self, *, uusinta: bool) -> list[AgentBackup]:
        data = await self.palvelin.kutsu("lista", uusinta=uusinta)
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
            vapauta = getattr(r, "release", None)
            if callable(vapauta):
                vapauta()
            raise BackupAgentError(f"Nouto epäonnistui: HTTP {r.status}")

        async def virta():
            async for pala in r.content.iter_chunked(1024 * 1024):
                yield pala

        return virta()

    async def async_delete_backup(self, backup_id: str, **kwargs: Any) -> None:
        if not P.tunnus_kelpaa(backup_id):
            raise BackupNotFound("Varmuuskopion tunnus ei kelpaa")
        await self.palvelin.kutsu("poista", backup_id=backup_id)
