"""🌐 ETÄYHTEYS HOME ASSISTANTIIN (1.28.0, hallinta 18) [Niko 15.12.2026].

Kulku (sopimus K-20261215-klevra-home-etayhteys, owella-io docs/kanava/):
1. Klevran palvelin pyytää Aulalta tunnelin ja välittää sillalle kertakäyttöisen `nouto_koodi`n ja osoitteen.
2. Silta tarkistaa ja tarvittaessa täydentää HA:n `http:`-asetuksen (etayhteysasetus.py): varmuuskopio →
   muutos → `async_check_ha_config_file` → virheessä varmuuskopio takaisin.
3. Silta noutaa tunnelin tokenin suoraan Aulalta koodilla (token ei kulje Klevran palvelimen kautta).
4. Silta lisää Owellan lisäosavaraston, asentaa `klevra_etayhteys`-lisäosan, asettaa tokenin ja käynnistää sen.
5. Jos http-asetusta muutettiin, Home Assistant käynnistetään kerran uudelleen vasta, kun kuittaus on lähtenyt.

🔴 Token ei koskaan lokiin eikä paluuarvoon. Purku pysäyttää lisäosan ja tyhjentää tokenin; tunnelin poistaa Aula.
"""
from __future__ import annotations

import logging
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path

from . import etayhteysasetus as asetus

_LOGGER = logging.getLogger(__name__)

# 🔴 Aulan osoite on kiinteä sillassa: palvelin ei voi ohjata koodia eikä tokenia muualle.
AULA_PALVELIN = "https://owella-hub-api-ps4a.onrender.com"
SOVELLUKSET = ("klevra", "klevra-home")
VARASTO = "https://github.com/nikokuikka-sys/klevra-homeassistant"
# 🔁 Repon siirto R7media-organisaatioon (Niko 19.12.2026): jo lisätty varasto tunnistetaan kummalla nimellä tahansa (kirjainkoolla ei väliä).
# Lisättävä on edelleen vanha osoite, kunnes siirto on vahvistettu.
VARASTOT = (VARASTO.lower(), "https://github.com/r7media/klevra-homeassistant")
LISAOSA = "klevra_etayhteys"
# 1.103.0 (Niko 18.12.2026): myös klevra.io (Klevra Homen oma osoite), owella.io toimii rinnalla.
OSOITE = re.compile(r"^https://[a-z0-9]{4,32}-koti\.(owella|klevra)\.io$")
KOODI = re.compile(r"^[A-Za-z0-9_-]{20,128}$")
TOKEN = re.compile(r"^[A-Za-z0-9_=+/.-]{40,4096}$")
UUDELLEENKAYNNISTYS_VIIVE_S = 8


class EtayhteysVirhe(Exception):
    """Syykoodi hallinnalle (sama tapa kuin Hylatty). `tiedot` kulkee tulokseen (esim. Supervisorin virheteksti)."""

    def __init__(self, syy, tiedot=None):
        super().__init__(syy)
        self.tiedot = tiedot or {}


def _syy(e: Exception) -> dict:
    return {"viesti": (type(e).__name__ + ": " + str(e))[:240]}


def tarkista_pyynto(tiedot: dict) -> tuple[str, str, str]:
    koodi = str(tiedot.get("nouto_koodi") or "")
    osoite = str(tiedot.get("osoite") or "")
    sovellus = str(tiedot.get("sovellus") or "klevra-home")
    if not KOODI.match(koodi):
        raise EtayhteysVirhe("koodi_vanhentunut")
    if not OSOITE.match(osoite):
        raise EtayhteysVirhe("osoite_ei_kelpaa")
    if sovellus not in SOVELLUKSET:
        raise EtayhteysVirhe("sovellus_ei_kelpaa")
    return koodi, osoite, sovellus


def nouto_url(sovellus: str) -> str:
    return f"{AULA_PALVELIN}/alusta/v1/{sovellus}/etayhteys/nouto"


# ── http-asetus ─────────────────────────────────────────────────────────────

def _kirjoita_asetus(polku: Path) -> tuple[bool, Path | None]:
    """Levytyö (executorissa). Palauttaa (muutettiin, varmuuskopio)."""
    teksti = polku.read_text(encoding="utf-8") if polku.exists() else ""
    uusi = asetus.suunnittele(teksti)  # nostaa Ristiriita
    if uusi is None:
        return False, None
    leima = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
    varmuus = polku.with_name(f"{polku.name}.klevra-{leima}.bak")
    if polku.exists():
        shutil.copy2(polku, varmuus)
    polku.write_text(uusi, encoding="utf-8")
    return True, varmuus


def _palauta(polku: Path, varmuus: Path | None) -> None:
    if varmuus and varmuus.exists():
        shutil.copy2(varmuus, polku)


def _poista_oma_lohko(polku: Path) -> bool:
    """Levytyö: Klevran oma, muuttamaton YAML-lohko pois (HA:n uusi malli ohittaa sen ja näyttää korjausilmoituksen)."""
    if not polku.exists():
        return False
    uusi = asetus.poista_oma(polku.read_text(encoding="utf-8"))
    if uusi is None:
        return False
    leima = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
    shutil.copy2(polku, polku.with_name(f"{polku.name}.klevra-{leima}.bak"))
    polku.write_text(uusi, encoding="utf-8")
    return True


async def varmista_http(hass, osoite: str | None = None) -> bool:
    """Täydentää http-asetuksen. Palauttaa True, jos uudelleenkäynnistys tarvitaan.

    1.33.0: HA 2026.12 ja uudemmat pitävät asetuksen omassa tallennuksessaan (http_tallennus.py); YAML-lohko
    ohitettaisiin. Vanhemmissa HA-versioissa jatketaan YAML-polulla."""
    from homeassistant.config import async_check_ha_config_file

    from . import http_tallennus

    polku = Path(hass.config.path("configuration.yaml"))
    try:
        uusi_malli = await http_tallennus.varmista(hass, osoite)
    except http_tallennus.MuuMuutos as e:
        raise EtayhteysVirhe("ha_asetus_puuttuu", {"viesti": "Home Assistantin verkkoasetuksissa odottaa vahvistamaton muutos. "
                                                             "Vahvista tai hylkää se ensin Home Assistantissa."}) from e
    except http_tallennus.Ristiriita as e:
        raise EtayhteysVirhe("ha_asetus_puuttuu") from e
    if uusi_malli is not None:
        try:
            if await hass.async_add_executor_job(_poista_oma_lohko, polku):
                _LOGGER.info("Klevra-etäyhteys: vanha http-lohko poistettu configuration.yaml:sta (varmuuskopio jäi)")
        except Exception as e:  # noqa: BLE001  siivous ei estä etäyhteyttä
            _LOGGER.warning("Klevra-etäyhteys: vanhan http-lohkon poisto ohitettiin: %s", e)
        return uusi_malli == "odottaa"

    try:
        muutettu, varmuus = await hass.async_add_executor_job(_kirjoita_asetus, polku)
    except asetus.Ristiriita as e:
        raise EtayhteysVirhe("ha_asetus_puuttuu") from e
    if not muutettu:
        return False
    virhe = await async_check_ha_config_file(hass)
    # HA:n tarkistus ei aina validoi http:-lohkon arvoja (mitattu HA 2026.2), joten luetaan tiedosto myös itse.
    if not virhe and not await http_kunnossa(hass):
        virhe = "http-asetus ei lukeutunut takaisin"
    if virhe:
        await hass.async_add_executor_job(_palauta, polku, varmuus)
        _LOGGER.warning("Klevra-etäyhteys: http-asetus palautettiin, tarkistus epäonnistui: %s", str(virhe)[:300])
        raise EtayhteysVirhe("ha_asetus_puuttuu")
    return True


async def _peru_http(hass) -> bool:
    from . import http_tallennus

    try:
        return await http_tallennus.peru_oma(hass)
    except Exception as e:  # noqa: BLE001  alkuperäinen virhe kerrotaan käyttäjälle, ei tätä
        _LOGGER.warning("Klevra-etäyhteys: http-asetuksen peruminen epäonnistui: %s", type(e).__name__)
        return False


async def http_kunnossa(hass) -> bool:
    from . import http_tallennus

    uusi = await http_tallennus.kunnossa(hass)
    if uusi is not None:
        return uusi
    polku = Path(hass.config.path("configuration.yaml"))

    def _lue():
        return polku.read_text(encoding="utf-8") if polku.exists() else ""

    return asetus.kunnossa(await hass.async_add_executor_job(_lue))


# ── Aula ────────────────────────────────────────────────────────────────────

def ha_kohde(hass) -> dict:
    """Home Assistantin oma portti ja SSL tunnelin kohteeksi (1.33.3, Niko 15.12.2026).

    🔴 Tunneli osoitti aina `homeassistant:8123`:een, mutta Rukotien HA kuuntelee porttia 80 → Cloudflare 502,
    vaikka tunneli oli ylhäällä. Silta kertoo noudossa todellisen portin, ja Aula asettaa tunnelin kohteen sen mukaan.
    Tuntematon arvo jätetään pois (Aula käyttää silloin oletusta 8123)."""
    api = getattr(getattr(hass, "config", None), "api", None)
    portti = getattr(api, "port", None)
    if not isinstance(portti, int) or isinstance(portti, bool):
        portti = getattr(getattr(hass, "http", None), "server_port", None)
    ulos: dict = {}
    if isinstance(portti, int) and not isinstance(portti, bool) and 1 <= portti <= 65535:
        ulos["portti"] = portti
    ssl = getattr(api, "use_ssl", None)
    if isinstance(ssl, bool):
        ulos["ssl"] = ssl
    return ulos


async def nouda_token(hass, koodi: str, sovellus: str) -> str:
    import aiohttp
    from homeassistant.helpers.aiohttp_client import async_get_clientsession

    istunto = async_get_clientsession(hass)
    try:
        async with istunto.post(nouto_url(sovellus), json={"nouto_koodi": koodi, **ha_kohde(hass)},
                                timeout=aiohttp.ClientTimeout(total=20)) as v:
            if v.status in (400, 404, 410):
                raise EtayhteysVirhe("koodi_vanhentunut")
            if v.status != 200:
                raise EtayhteysVirhe("cloudflare_virhe")
            data = await v.json(content_type=None)
    except aiohttp.ClientError as e:
        raise EtayhteysVirhe("cloudflare_virhe") from e
    token = str((data or {}).get("tunnel_token") or "")
    if not TOKEN.match(token):
        raise EtayhteysVirhe("cloudflare_virhe")
    return token


# ── Supervisor ──────────────────────────────────────────────────────────────

def _supervisor(hass):
    if "hassio" not in set(getattr(hass.config, "components", set()) or set()):
        raise EtayhteysVirhe("ei_supervisoria")
    from homeassistant.components.hassio.handler import get_supervisor_client

    return get_supervisor_client(hass)


async def lisaosan_slug(hass, lisaa_varasto: bool, lisaosa: str = LISAOSA) -> str | None:
    """Etsii Klevran lisäosan (oletus: etäyhteys) Supervisorin kaupasta; lisää varaston tarvittaessa."""
    asiakas = _supervisor(hass)

    async def _etsi():
        for a in await asiakas.store.addons_list():
            if str(a.slug).endswith("_" + lisaosa) or a.slug == lisaosa:
                return a.slug
        return None

    slug = await _etsi()
    if slug or not lisaa_varasto:
        return slug
    from aiohasupervisor.models import StoreAddRepository

    varastot = [str(getattr(r, "source", "")).rstrip("/") for r in await asiakas.store.repositories_list()]
    if not any(v.lower() in VARASTOT for v in varastot):
        await asiakas.store.add_repository(StoreAddRepository(repository=VARASTO))
    else:
        await asiakas.store.reload()
    return await _etsi()


def _hallinta(hass, slug, nimi="Klevra Home etäyhteys"):
    from homeassistant.components.hassio import AddonManager

    return AddonManager(hass, _LOGGER, nimi, slug)


def _tila(info) -> str:
    s = getattr(info, "state", None)
    return str(getattr(s, "value", s) or "tuntematon")


async def kaynnista(hass, tiedot: dict) -> dict:
    """1.30.2 [Rukotie 15.12.2026: tunneli luotiin, mutta lisäosa ei käynnistynyt ja sovellus näki vain «virhe»]:
    lisäosa asennetaan ENNEN noutokoodin käyttöä (Supervisor rakentaa sen kotona, mikä voi kestää minuutteja),
    Supervisorin virheet palautetaan syykoodina tekstin kera, ja muutettu http-asetus otetaan käyttöön
    uudelleenkäynnistyksellä myös silloin, kun jokin myöhempi vaihe epäonnistuu."""
    import asyncio

    koodi, osoite, sovellus = tarkista_pyynto(tiedot)
    _supervisor(hass)
    http_muutettu = await varmista_http(hass, osoite)
    onnistui = False
    try:
        try:
            slug = await lisaosan_slug(hass, lisaa_varasto=True)
        except EtayhteysVirhe:
            raise
        except Exception as e:  # noqa: BLE001  varaston lisäys Supervisoriin
            raise EtayhteysVirhe("lisaosa_ei_kaynnisty", _syy(e)) from e
        if not slug:
            raise EtayhteysVirhe("lisaosa_ei_kaynnisty", {"viesti": "Lisäosaa ei löytynyt Supervisorin kaupasta."})
        m = _hallinta(hass, slug)
        try:
            if _tila(await m.async_get_addon_info()) == "not_installed":
                # 1.33.2 [Rukotie 15.12.2026]: kauppa päivitetään ennen asennusta. Supervisor muistaa varaston vanhan
                # version, ja asennus rakensi sen (rikkinäisen) rakennusohjeen, vaikka korjaus oli jo julkaistu.
                try:
                    await _supervisor(hass).store.reload()
                except Exception as e:  # noqa: BLE001  päivitys on varmistus, ei este
                    _LOGGER.warning("Klevra-etäyhteys: lisäosakaupan päivitys ohitettiin: %s", e)
                await m.async_install_addon()
        except Exception as e:  # noqa: BLE001
            raise EtayhteysVirhe("lisaosa_ei_kaynnisty", _syy(e)) from e
        # Koodi käytetään vasta, kun asetus ja asennettu lisäosa ovat valmiina: virhe aiemmin ei polta koodia.
        token = await nouda_token(hass, koodi, sovellus)
        try:
            await m.async_set_addon_options({"tunnel_token": token})
            del token
            if _tila(await m.async_get_addon_info()) == "running":
                await m.async_restart_addon()
            else:
                await m.async_start_addon()
        except Exception as e:  # noqa: BLE001
            raise EtayhteysVirhe("lisaosa_ei_kaynnisty", _syy(e)) from e
        for _ in range(60):
            if _tila(await m.async_get_addon_info()) == "running":
                break
            await asyncio.sleep(2)
        else:
            raise EtayhteysVirhe("lisaosa_ei_kaynnisty", {"viesti": "Lisäosa ei käynnistynyt kahdessa minuutissa."})
        onnistui = True
    finally:
        # 🔴 Muutettu http-asetus ei ole voimassa ennen uudelleenkäynnistystä: ilman sitä tunnelin pyynnöt hylätään.
        # Epäonnistunut käyttöönotto: uuden mallin HA perisi toimimattoman koekäytön ja käynnistyisi kahdesti, joten oma muutos perutaan.
        if http_muutettu and (onnistui or not await _peru_http(hass)):
            ajastaa_uudelleenkaynnistys(hass)
    return {"osoite": osoite, "lisaosa": slug, "http_muutettu": http_muutettu,
            "uudelleenkaynnistys": http_muutettu}


async def lisaosa_kaynnissa(hass) -> bool:
    """Klevran etäyhteyslisäosa on asennettu ja käynnissä. Virhe tai epävarmuus = ei."""
    try:
        slug = await lisaosan_slug(hass, lisaa_varasto=False)
        return bool(slug) and _tila(await _hallinta(hass, slug).async_get_addon_info()) == "running"
    except Exception:  # noqa: BLE001  Supervisor ei vastaa vielä käynnistyksen aikana
        return False


def ajastaa_uudelleenkaynnistys(hass) -> None:
    """Yksi uudelleenkäynnistys vasta, kun hallinnan kuittaus on ehtinyt lähteä."""
    def _kaynnista():
        from . import paivitysjono as J

        hass.async_create_background_task(J.kaynnista_vuorollaan(hass, J.jono(hass).tulokset), "klevra_kaynnistys")   # kesken oleva asennus ensin loppuun

    hass.loop.call_later(UUDELLEENKAYNNISTYS_VIIVE_S, _kaynnista)


async def pura(hass, _tiedot: dict) -> dict:
    slug = await lisaosan_slug(hass, lisaa_varasto=False)
    if not slug:
        return {"purettu": True, "lisaosa": None}
    m = _hallinta(hass, slug)
    tila = _tila(await m.async_get_addon_info())
    if tila != "not_installed":
        if tila == "running":
            await m.async_stop_addon()
        await m.async_set_addon_options({"tunnel_token": ""})
    return {"purettu": True, "lisaosa": slug}


async def tila(hass, tiedot: dict) -> dict:
    from . import http_tallennus

    # Vanha lisäosa ei tallentanut julkista osoitetta. Palvelin voi kertoa sen, ja se kelpaa vain kokeiltavaksi: osoitteen on vietävä tähän kotiin.
    osoite = str((tiedot or {}).get("osoite") or "")
    if OSOITE.match(osoite):
        hass.data[http_tallennus.OSOITE_AVAIN] = osoite

    ulos = {"http_kunnossa": await http_kunnossa(hass), **await http_tallennus.asetuksen_tila(hass), "lisaosa": None, "lisaosa_tila": "ei_asennettu", **ha_kohde(hass)}
    try:
        slug = await lisaosan_slug(hass, lisaa_varasto=False)
    except EtayhteysVirhe:
        return {**ulos, "supervisor": False}
    if slug:
        info = await _hallinta(hass, slug).async_get_addon_info()
        ulos.update(lisaosa=slug, lisaosa_tila=_tila(info), lisaosa_versio=getattr(info, "version", None))
    return {**ulos, "supervisor": True}
