"""
Klevra Home — Home Assistant -integraatio (silta).

Yhdistää Home Assistantin Klevra Homeen **ilman pilvipalvelua, porttiohjausta tai
julkista IP-osoitetta**: tämä komponentti ottaa LÄHTEVÄN yhteyden Klevraan, eikä
lähtevää yhteyttä estä operaattorin CGNAT eikä se vaadi reitittimen asetuksia.

🔴 MIKSI TÄMÄ ON OMA LISÄOSA EIKÄ `ohjaamo`-LISÄOSAN KOPIO.
Mitattu 14.11.2026 tiedostosta `ha-komponentti/custom_components/ohjaamo/__init__.py`:

  | mitä | ohjaamo-lisäosa | tämä |
  |---|---|---|
  | lähetetyt kentät | 4 (`entity_id`, `state`, `yksikko`, `nimi`) | tila + attribuutit + huone + laji |
  | attribuutit | **ei yhtään** | lähetetään (katkaistuna) |
  | komennot | 4 avainta (`tila`, `tavoite_c`, `kirkkaus`, `arvo`) | palvelu + tiedot, domainkohtainen sallittu lista |
  | kysely | 30 s kiinteä | pitkä kysely, vastaus heti kun komento tulee |

Ilman attribuutteja Klevra EI voi laskea laitteen kykyjä: `min_temp`, `max_temp`,
`supported_color_modes`, `options`, `hvac_modes` ja `percentage_step` tulevat
kaikki attribuuteista. Siksi vanhalla lisäosalla laite näkyy lukemana jota ei voi
ohjata — ja juuri sen Niko pyysi korjattavaksi 13.11.2026 klo 20.46.

Asennus: ks. `ha-lisaosa-klevra/README.md`.

🔴 TÄTÄ EI ASENNETA `nikokuikka-sys/laskuhelposti`-reposta. Se on YKSITYINEN, ja
HACS vastaa yksityiselle repolle `GitHub returned 404` silloinkin kun olet itse
sen omistaja — se hakee tiedot `api.github.com`-rajapinnasta ilman oikeuksia.
[Mitattu 14.11.2026 klo 06.58 Nikon puhelimesta.] Tämä kansio on sellaisenaan
JULKISEN repon sisältö: `hacs.json`, `README.md` ja `custom_components/klevra/`.
"""
import asyncio
import logging
import time

import voluptuous as vol
import homeassistant.helpers.config_validation as cv
from homeassistant.const import EVENT_HOMEASSISTANT_STARTED
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .const import (
    OMINAISUUDET,
    SIJAINTI_ATTR,
    ATTR_MAARA_KATTO,
    ATTR_MERKKI_KATTO,
    DOMAIN,
    HALLINTA_VERSIO,
    LISAOSA_VERSIO,
    KIINNOSTAVAT,
    ODOTUS_S,
    OLETUS_PALVELIN,
    OLETUS_VALI,
    OTSAKE,
    POLKU_HAVAINNOT,
    POLKU_TILA,
    VIRHE_KATTO_S,
)
from .hallinta import Hallinta, kelpaa_tunnus, puhdista_tiedot, tarkista_palvelu
from .liitos import vahdi
from .kanavanimi import emon_tunniste, kanava_avain, kanava_numero, kanavan_nimi
from .laitetunnus import emo_id, laitekentta, laitetunnus, laitteen_alue_id, ma_soittimen_tunnukset, nimi_oma, soitin_tunnus
from .tunnuskierto import kierra as kierra_tunnus
from .vainha import vain_ha
from . import anturituoreus, attribuutit, autotiedot, lahetys, laiterekisteri, lomakesalaus, tilatyonto, yksimerkinta
from . import kotiloki_ha, yhteysketju

_LOGGER = logging.getLogger(__name__)
# 🌙 1.71.0: lisäosan käynnistyshetki havaintoon. Palvelin tietää siitä, että koti palasi automaattisen päivityksen
# uudelleenkäynnistyksen jälkeen (muuten se ilmoittaa 15 minuutin kuluttua, ettei koti palannut).
_KAYNNISTETTY = int(__import__("time").time())
# 🔁 HALLINTA 131: näin kauan muistetaan ajetut palokuittaukset (palvelin toistaa enintään 2 minuutin ajan).
KUITTAUSMUISTI_S = 600

# ⚡ 1.16.0: arvioidun tehon ja energian anturit (sensor.py).
# 🧩 1.17.0: laiteryhmät kytkiminä (switch.py).
# 💧 HALLINTA 62: binary_sensor (CubicSecuren vuoto vuotoanturiksi, cubicsecure.py).
PLATFORMS = ["sensor", "switch", "alarm_control_panel", "select", "device_tracker", "binary_sensor"]

CONFIG_SCHEMA = vol.Schema(
    {
        DOMAIN: vol.Schema(
            {
                # 🔴 EI PAKOLLINEN. Kortilla on pelkkä `klevra:` ilman tunnusta:
                # tunnusta ei ole olemassa kortin kirjoitushetkellä. Rivi on se,
                # mikä saa Home Assistantin lataamaan tämän integraation, jotta
                # `liitos.vahdi` pääsee odottamaan QR-skannausta. [SALMI 18.11.2026]
                vol.Optional("tunnus"): cv.string,
                vol.Optional("palvelin", default=OLETUS_PALVELIN): cv.string,
                vol.Optional("entiteetit", default=[]): vol.All(cv.ensure_list, [cv.string]),
            }
        )
    },
    extra=vol.ALLOW_EXTRA,
)


def _lisaosa_tiedot(hass, hallinta=None):
    """⚡ HALLINTA 86: lisäosan versiot + paikallisen kuormanhallinnan sydämenlyönti (`kuorma`), josta palvelin näkee, ettei sen omaa
    kuormasilmukkaa ajeta tälle kodille (yksi ohjaaja).
    🩺 `ei_kaynnissa` (Home 1 / Niko 19.12.2026): käynnistymättömät integraatiot (domain, tila, alkaen, iot_class), jotta palvelin voi
    ajaa diagnoosin itse. Vain kun niitä on; ks. Hallinta.ei_kaynnissa_koonti."""
    t = {"versio": LISAOSA_VERSIO, "hallinta": HALLINTA_VERSIO, "kaynnistetty": _KAYNNISTETTY, "ominaisuudet": list(OMINAISUUDET)}   # 🧩 1.187.0: nimet, ks. const.py
    # 🕚 1.153.5: kodin vyöhyke, jotta palvelimen yöraja (ilmoitukset 22–8) lasketaan kodin ajassa (klevra-home #1724).
    # 🔐 Lisäyslomakkeiden kentät salataan tällä avaimella (lomakesalaus.py). Palvelin ohittaa vanhana.
    pari = (getattr(hass, "data", None) or {}).get("klevra_lomakeavain")
    if pari:
        t["lomakeavain"] = pari[1]
    vyohyke = getattr(getattr(hass, "config", None), "time_zone", None)
    if vyohyke:
        t["aikavyohyke"] = str(vyohyke)
    # 🔗 Antennin ja reitittimen katkot kirjataan kotona ja kerrotaan, kun yhteys palaa (yhteysketju.py). Vain kodissa, jossa on Starlink tai reititin liitettynä.
    ketju = yhteysketju.raportti(hass)
    if ketju:
        t["yhteysketju"] = ketju
    ei = hallinta.ei_kaynnissa_koonti() if hallinta is not None else []
    if ei:
        t["ei_kaynnissa"] = ei
    # 🎬 HALLINTA 125: Home Assistantissa olevat ajastetut tilanteet, muutoksesta heti ja muuten 10 min välein.
    s = hass.data.get("klevra_skene_ajastus")
    if s is not None:
        try:
            lista = s.automaatiot.havaintoon()
            if lista is not None:
                t["tilanneajastukset"] = lista
        except Exception:  # noqa: BLE001 – lisätieto ei saa estää havaintoja
            pass
    # ❄️ HALLINTA 126: Home Assistantissa olevat vahdit samalla tahdilla.
    v = hass.data.get("klevra_vahdit")
    if v is not None:
        try:
            lista = v.havaintoon()
            if lista is not None:
                t["vahdit"] = lista
        except Exception:  # noqa: BLE001 – lisätieto ei saa estää havaintoja
            pass
    # 🧊 HALLINTA 127: suojattujen laitteiden tiiviste, josta palvelin näkee, onko kodin luettelo ajan tasalla.
    su = hass.data.get("klevra_suojatut")
    if su is not None:
        t["suojatut"] = su.tunniste()
    # 🔥 1.167.0: kuittaamaton palohälytys ja vesivuoto. Palvelin toistaa ilmoitusta puhelimiin, kunnes tieto muuttuu.
    pt = hass.data.get("klevra_paloturva")
    if pt is not None:
        try:
            t["kuittaamatta"] = pt.kuittaamatta()
        except Exception as e:  # noqa: BLE001 – lisätieto ei saa estää havaintoja
            _LOGGER.warning("Klevra: kuittaamattomia hälytyksiä ei saatu palvelimelle: %s", type(e).__name__)
    # 🔁 1.174.0: «Päivitä, kun laite palaa» -tilaukset, jotta sovellus näkee tilan kysymättä.
    pp = hass.data.get("klevra_paivita_palatessa")
    if pp is not None:
        jaettu = getattr(hallinta, "jaettu", None)
        t["paivita_palatessa"] = [x for x in pp.kuvaus() if jaettu is None or jaettu(x["entiteetti"])]
    # 🎵 Viimeisten soittopyyntöjen tulos, siirto toisesta huoneesta (soittovuoro.py) ja syy, miksi musiikki ei soi (soittosyy.py). Yksi rivi pyyntöä kohden.
    sv = hass.data.get("klevra_soittovuoro")
    if sv is not None:
        vuorot = sv.kuvaus()
        if vuorot:
            t["soittovuorot"] = vuorot
    k = hass.data.get("klevra_kuorma")
    if k is not None:
        try:
            t["kuorma"] = k.sydan()
        except Exception:  # noqa: BLE001
            pass
    # 🌐 Nopeusmittauksen tulokset ja asetusten tunniste (nettinopeus.py).
    n = hass.data.get("klevra_nettinopeus")
    if n is not None:
        t["nettinopeus"] = n.tiedot()
    # 🌡 Laitteen kunto ja yhteysmittari: vain muutos tai 5 min välein (laitemittari.py).
    m = hass.data.get("klevra_laitemittari")
    if m is not None and hallinta is not None:
        try:
            y = hass.data.get("klevra_yhteysmittari")
            s = m.lahteva(id(hallinta), y.tiedot() if y is not None else None)
            if s is not None:
                t["yhteysmittari"] = s
        except Exception:  # noqa: BLE001 – mittaus ei saa estää havaintoja
            pass
    return t


async def async_setup_entry(hass, entry):
    """🔄 1.86.0 (HALLINTA 65, itsepaivitys.py): onnistunut käynnistys vahvistaa itsepäivityksen. Jos käynnistys kaatuu
    tuoreen itsepäivityksen jälkeen (≤ 30 min, sama versio), edellinen versio palautetaan ja HA käynnistyy uudelleen,
    jottei laite jää ilman toimivaa Klevraa. Hetkellinen «ei vielä valmis» (verkko) ei palauta mitään."""
    from pathlib import Path

    from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady

    from . import itsepaivitys as I
    from .const import LISAOSA_VERSIO as _VERSIO

    tyo = Path(hass.config.path(".klevra_paivitys"))

    async def merkitse():
        """Palautuksen aikaraja alkaa ensimmäisestä käynnistysyrityksestä. 🔴 Vasta yrityksen jälkeen: odotus ennen sitä vaihtaisi, kumpi
        kahdesta merkinnästä ehtii hallintojen omistajaksi (yksimerkinta.py)."""
        try:
            await hass.async_add_executor_job(I.merkitse_kaynnistys, tyo, _VERSIO)
        except Exception as e:  # noqa: BLE001 — esim. levy täynnä: palautuksen aika lasketaan vaihdosta
            _LOGGER.warning("Klevra: päivityksen merkkiä ei voitu kirjoittaa (%s)", type(e).__name__)

    try:
        tulos = await _async_setup_entry_sisus(hass, entry)
    except (ConfigEntryNotReady, ConfigEntryAuthFailed):
        await merkitse()
        raise
    except Exception:
        await merkitse()
        if await hass.async_add_executor_job(I.tuore_paivitys, tyo, _VERSIO):
            try:
                await hass.async_add_executor_job(I.palauta, Path(hass.config.path("custom_components")), tyo)
                await hass.async_add_executor_job(I.vahvista, tyo)

                async def kaynnista():
                    await hass.services.async_call("homeassistant", "restart", {}, blocking=False)

                hass.loop.call_later(5, lambda: hass.async_create_task(kaynnista()))
            except Exception:  # noqa: BLE001 – alkuperäinen virhe on tärkeämpi
                pass
        raise
    # 🔙 Käynnistyi. Saako tämä versio myös yhteyden palvelimeen? (yhteysvahti.py; ennen merkin poistoa)
    try:
        if yksimerkinta.omistaa(hass, entry):
            from . import yhteysvahti

            silta = hass.data[DOMAIN][entry.entry_id]
            await yhteysvahti.kaynnista(hass, tyo, _VERSIO, silta.palvelin, lambda: silta.tunnus)
    except Exception as e:  # noqa: BLE001 — vahti ei saa estää käynnistystä
        _LOGGER.warning("Klevra: yhteysvahti ei käynnistynyt (%s)", type(e).__name__)
    await hass.async_add_executor_job(I.vahvista, tyo)
    return tulos


async def _async_setup_entry_sisus(hass, entry):
    """Käynnistä merkintä. Kaatunut käynnistys ei jätä ajastimia eikä siltaa jälkeensä, ja toinen merkintä saa hallinnat."""
    try:
        return await _kaynnista_merkinta(hass, entry)
    except Exception:
        yksimerkinta.sillat(hass).pop(entry.entry_id, None)
        if yksimerkinta.omistaa(hass, entry):
            await yksimerkinta.pura_hallinnat(hass)
            yksimerkinta.vapauta(hass)
            hass.async_create_task(yksimerkinta.luovuta(hass, entry))
        raise


async def _kaynnista_merkinta(hass, entry):
    """Käynnistä silta käyttöliittymästä tehdystä asennuksesta."""
    omistaja = yksimerkinta.ota_omistus(hass, entry)
    # 🔁 1.81.0 (HALLINTA 60): kesken jäänyt tunnuksen kierto palautetaan varmuustallenteesta (tunnuskierto.py).
    from .tunnuskierto import palauta as _palauta_tunnus

    tunnus = await _palauta_tunnus(hass, entry)
    silta = Klevrasilta(
        hass,
        tunnus=tunnus,
        palvelin=entry.data.get("palvelin", OLETUS_PALVELIN).rstrip("/"),
        # 🔓 1.44.0 [Niko 15.12.2026: «Ota tuo ominaisuus pois joka rajoittaa!!!!»]: «Jaettavat laitteet» -rajaus ei
        # enää rajaa mitään. Kaikki tuetut laitteet jaetaan Klevraan aina; vanha tallennettu valinta ohitetaan.
        entiteetit=[],
        jatka_lisays=omistaja,
    )
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = silta
    silta.entry = entry   # 🔁 tunnuksen kierto tallentaa uuden tunnuksen tähän entryyn
    # ⚡ 1.22.0: laitteen teho sovelluksesta (`teho_aseta`) kirjoittaa samaan asetukseen kuin «Laitteiden tehot».
    silta.hallinta.entry = entry
    # 🔴 TAUSTATEHTÄVÄ, EI TAVALLINEN TEHTÄVÄ. [SALMI 21.11.2026, Nikon loki]
    #
    # Tässä luki `hass.async_create_task(silta.aja())`, ja Home Assistant
    # ODOTTAA sellaista tehtävää ennen kuin julistaa käynnistyksen valmiiksi.
    # `aja()` on ikuinen silmukka, joten se ei lopu koskaan. Mitattu Nikon
    # lokista 19.11.2026:
    #
    #     22:10:08  Klevrasilta.aja() kaynnistyy
    #     22:15:15  Setup timed out for bootstrap waiting on Klevrasilta.aja()
    #     22:15:30  Something is blocking Home Assistant from wrapping up
    #               the start up phase
    #
    # Viisi minuuttia puolivalmista Home Assistanttia JOKA käynnistyksellä —
    # ja käyttäjälle se näyttää siltä, ettei uudelleenkäynnistys tehnyt mitään.
    # `async_create_background_task` on nimenomaan tätä varten: se ei kuulu
    # käynnistyksen odotuslistaan ja se peruutetaan entryn mukana.
    silta._tehtava = entry.async_create_background_task(
        hass, silta.aja(), name="klevra-silta"
    )
    # ⚡ 1.65.0: ohjattavan laitteen muutos Klevraan heti (tilatyonto.py). Ennen HA:ssa tehty muutos näkyi 5–10 s viiveellä.
    _kytke_tilatyonto(hass, entry, silta)
    # 🏠 Erä 1: «Jaettavat laitteet» (asetukset, config_flow.KlevraOptionsFlow). Muutos käynnistää
    # sillan uudelleen uudella suodattimella. Tyhjä valinta = kaikki tuetut laitteet (kuten ennen).
    entry.async_on_unload(entry.add_update_listener(_asetukset_muuttuivat))
    # 👥 Toinen merkintä samassa HA:ssa (yksimerkinta.py): vain oma silta ja omat tehoarviot. Yhteiset hallinnat ovat jo käynnissä.
    if not omistaja:
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
        return True
    # 🚨 1.24.0: Klevran oma hälytin (halytin.py). Ladataan ENNEN alustoja: hälytinpaneeli tarvitsee sen.
    from .halytin import HALYTIN_AVAIN, HalytinHallinta

    halytin = HalytinHallinta(hass)
    await halytin.lataa()
    hass.data[HALYTIN_AVAIN] = halytin
    # 🔥 1.57.0: paloturva ja vesivuoto (paloturva.py). Toimii kotona myös nettikatkossa.
    from .paloturva import PALOTURVA_AVAIN, PaloturvaHallinta

    paloturva = PaloturvaHallinta(hass)
    await paloturva.lataa()
    hass.data[PALOTURVA_AVAIN] = paloturva
    from . import soittovuoro

    soittovuoro.hae(hass)        # 🎵 kuulutukset ja soitinkomennot muistiin heti alusta
    if getattr(hass, "is_running", False):
        paloturva.aloita()
    else:
        entry.async_on_unload(hass.bus.async_listen_once("homeassistant_started", paloturva.aloita))
    if not hass.services.has_service(DOMAIN, "palo_kuittaa"):
        async def _palo_kuittaa(kutsu):
            pt = hass.data.get(PALOTURVA_AVAIN)
            if pt is not None:
                await pt.kuittaa(kuka=str(kutsu.data.get("kuka") or "Home Assistant"), vaara=bool(kutsu.data.get("vaara")))

        hass.services.async_register(DOMAIN, "palo_kuittaa", _palo_kuittaa)
    # 📡 Radion osoite pysyy, vaikka IP vaihtuu (radioosoite.py): tarkistus kerran tunnissa ja käynnistyksessä.
    from .radioosoite import RadioOsoite

    radioosoite = RadioOsoite(hass)
    await radioosoite.lataa()
    hass.data["klevra_radioosoite"] = radioosoite
    radioosoite.kaynnista()

    async def _radio_alussa(_e=None):
        await radioosoite._tunneittain()

    if getattr(hass, "is_running", False):
        hass.async_create_task(_radio_alussa())
    else:
        entry.async_on_unload(hass.bus.async_listen_once("homeassistant_started", _radio_alussa))
    # ⬆️ 1.71.0: ilmoitus uudesta laitteen tai Home Assistantin päivityksestä kerran per versio (paivitysvahti.py).
    from .paivitysvahti import PAIVITYS_AVAIN, PaivitysVahti

    paivitysvahti = PaivitysVahti(hass)
    await paivitysvahti.lataa()
    hass.data[PAIVITYS_AVAIN] = paivitysvahti
    paivitysvahti.kaynnista()

    # 🔁 HALLINTA 73: laitteen IP-osoitteen vaihtuminen (ipvahti.py): sama MAC uudessa osoitteessa → entryn host vaihtuu itsestään.
    from .ipvahti import IpVahti

    ipvahti = IpVahti(hass)
    await ipvahti.lataa()
    hass.data["klevra_ipvahti"] = ipvahti
    ipvahti.kaynnista()

    async def _paivitykset_alussa(_e=None):
        try:
            await paivitysvahti.tarkista()
        except Exception as e:  # noqa: BLE001 — ilmoitus ei saa estää käynnistystä
            _LOGGER.debug("Klevra: päivitysten tarkistus ei onnistunut: %s", e)

    if getattr(hass, "is_running", False):
        hass.async_create_task(_paivitykset_alussa())
    else:
        entry.async_on_unload(hass.bus.async_listen_once("homeassistant_started", _paivitykset_alussa))
    # ⏳ Ennen uudelleenkäynnistystä kesken jääneet asennukset: valmistui, jatkuu tai keskeytyi (paivitysjono.py).
    from . import paivitysjono

    await paivitysjono.kaynnista(hass, Hallinta(hass).hacs_versio)
    # 🌙 1.71.0: automaattiset päivitykset yöllä (autopaivitys.py).
    from .autopaivitys import AUTO_AVAIN, AutoPaivitys

    autopaivitys = AutoPaivitys(hass)
    await autopaivitys.lataa()
    hass.data[AUTO_AVAIN] = autopaivitys
    autopaivitys.kaynnista()
    # 🔁 «Päivitä, kun laite palaa»: omistajan kertatilaus laitteelle, joka putoaa verkosta (paivitapalatessa.py).
    from .paivitapalatessa import AVAIN as PALATESSA_AVAIN, PaivitaPalatessa

    palatessa = PaivitaPalatessa(hass)
    await palatessa.lataa()
    hass.data[PALATESSA_AVAIN] = palatessa
    palatessa.kaynnista()
    # 🏠 1.25.0: Kotona/Poissa ja läsnäolo (kotipoissa.py). Ennen alustoja: valinta ja seuraajat tarvitsevat sen.
    from .kotipoissa import KOTIPOISSA_AVAIN, KotiPoissaHallinta

    kotipoissa = KotiPoissaHallinta(hass)
    await kotipoissa.lataa()
    hass.data[KOTIPOISSA_AVAIN] = kotipoissa
    # 📍 Suljettu paikka omistaa lämmön (paikkatila.py); ladataan ennen Kotona/Poissa-toimia.
    from .paikkatila import PAIKKA_AVAIN, PaikkaTilaHallinta

    paikka_tila = PaikkaTilaHallinta(hass)
    await paikka_tila.lataa()
    hass.data[PAIKKA_AVAIN] = paikka_tila
    # 🔥 1.151.0 / HALLINTA 117: paikalliset lämpöpiirit (lampopiiri_ha.py); jatkavat uudelleenkäynnistyksen jälkeen ilman palvelinta.
    # 🧊 HALLINTA 127: suojatut laitteet ENNEN ohjaavia hallintoja, joista osa ajaa heti latautuessaan (suojatut.py).
    from .suojatut import SUOJATUT_AVAIN, Suojatut

    await yhteysketju.kaynnista(hass, entry)      # 🔗 katkojen kirja levyltä ennen sillan ensimmäistä pyyntöä
    await kotiloki_ha.kaynnista(hass)             # 🧾 kotiloki: tyhjä, kunnes palvelin välittää omistajan valinnan (tai puskuri on jo levyllä)
    suojatut = Suojatut(hass)
    await suojatut.lataa()
    hass.data[SUOJATUT_AVAIN] = suojatut
    from .lampopiiri import LAMPOPIIRI_AVAIN
    from .lampopiiri_ha import LampopiiriHallinta

    lampopiirit = LampopiiriHallinta(hass)
    await lampopiirit.lataa()
    hass.data[LAMPOPIIRI_AVAIN] = lampopiirit
    # 🌡️ Huonelämmitys, vaihe 1 (huonelammitys_ha.py): huoneen asetukset ja palaute kodin omassa tallessa. Ei ohjaa mitään.
    from .huonelammitys_ha import HUONELAMMITYS_AVAIN, HuonelammitysHallinta

    huonelammitys = HuonelammitysHallinta(hass)
    await huonelammitys.lataa()
    hass.data[HUONELAMMITYS_AVAIN] = huonelammitys
    # 🔥 1.55.0: lämmityksen aikataulu kotona (lammitysaikataulu_ha.py): vanhentuneet palautetaan heti käynnistyksessä.
    from .lammitysaikataulu_ha import LAMMITYS_AVAIN, LammitysHallinta

    lammitys = LammitysHallinta(hass)
    await lammitys.lataa()
    hass.data[LAMMITYS_AVAIN] = lammitys
    # 💶 Kodin yhteinen hintavarasto ENNEN lukijoita (pörssiohjaus, latauskirja, älylataus). Virhe ei saa estää käynnistystä: ilman varastoa ei suunnitella.
    try:
        from .hintavarasto_ha import HINTA_AVAIN, HintaHallinta

        hinnat = HintaHallinta(hass)
        await hinnat.lataa()
        hass.data[HINTA_AVAIN] = hinnat
    except Exception:  # noqa: BLE001
        _LOGGER.exception("hintavarasto ei käynnistynyt")
    # ⚡ Pörssiohjaus kotona (porssiohjaus_ha.py, ominaisuus `porssi_kotona`): säännöt levyltä, suunnitelma kodin hintavarastosta. Ilman sääntöjä ei tee mitään.
    from .porssiohjaus_ha import PORSSI_AVAIN, PorssiHallinta

    porssi = PorssiHallinta(hass)
    await porssi.lataa()
    hass.data[PORSSI_AVAIN] = porssi
    # 🚗 Auton latauksen suunnitelma ja 🧺 kodinkoneen kertakäynnistys: laskenta kotona. Ilman asetuksia eivät tee mitään. Virhe ei saa estää käynnistystä.
    try:
        from .alylataus_koti_ha import ALYLATAUS_AVAIN, AlylatausKoti
        from .koneajastus_ha import KONE_AVAIN, KoneajastusKoti

        alylataus = AlylatausKoti(hass)
        await alylataus.lataa()
        hass.data[ALYLATAUS_AVAIN] = alylataus
        kh = Hallinta(hass)
        kone = KoneajastusKoti(hass, kh._kone_kirjoita, kh._kone_siirra, kh._kone_kumpi)
        await kone.lataa()
        hass.data[KONE_AVAIN] = kone
    except Exception:  # noqa: BLE001
        _LOGGER.exception("latauksen suunnitelma tai koneen ajastus ei käynnistynyt")
    # 🔌 HALLINTA 82: laturin älylataus kotona (lataus_aikataulu_ha.py): vanhentuneet palautetaan heti käynnistyksessä.
    lomakesalaus.julkinen(hass)          # 🔐 avain syntyy ennen ensimmäistä havaintoa
    from .lataus_aikataulu_ha import LATAUS_AVAIN, LatausHallinta

    lataus = LatausHallinta(hass)
    await lataus.lataa()
    hass.data[LATAUS_AVAIN] = lataus
    # 📒 HALLINTA 142: latauskirja (latauskirja_ha.py): laturin mittarin varttikirja kotona. Virhe ei saa estää käynnistystä.
    try:
        from .latauskirja_ha import KIRJA_AVAIN, LatausKirja

        kirja = LatausKirja(hass)
        await kirja.lataa()
        hass.data[KIRJA_AVAIN] = kirja
    except Exception:  # noqa: BLE001
        _LOGGER.exception("latauskirja ei käynnistynyt")
    # 🎬 HALLINTA 118: skenejen ajastus paikallisesti (skeneajastus_ha.py).
    from .skeneajastus_ha import SKENE_AVAIN, SkeneHa

    skene = SkeneHa(hass)
    await skene.lataa()
    hass.data[SKENE_AVAIN] = skene
    # ⏰ Ajastettu musiikki ja herätys (musiikkiajastus_ha.py). Virhe ei saa estää käynnistystä.
    try:
        from .musiikkiajastus_ha import AVAIN as HERATYS_AVAIN, MusiikkiajastusHa

        if hass.data.get(HERATYS_AVAIN) is not None:
            hass.data[HERATYS_AVAIN].lopeta()          # merkinnän uudelleenlataus: vanha ajastin pois, ettei herätys soi kahdesti
        heratys = MusiikkiajastusHa(hass)
        await heratys.lataa()
        hass.data[HERATYS_AVAIN] = heratys
    except Exception:  # noqa: BLE001
        _LOGGER.exception("ajastettu musiikki ei käynnistynyt")
    # 🚿 Kovemmalle suihkun ajaksi (suihkuaani_ha.py). Virhe ei saa estää käynnistystä.
    try:
        from .suihkuaani_ha import AVAIN as SUIHKU_AVAIN, SuihkuaaniHa

        if hass.data.get(SUIHKU_AVAIN) is not None:
            hass.data[SUIHKU_AVAIN].lopeta()
        suihku = SuihkuaaniHa(hass)
        await suihku.lataa()
        hass.data[SUIHKU_AVAIN] = suihku
    except Exception:  # noqa: BLE001
        _LOGGER.exception("suihkuääni ei käynnistynyt")
    # ❄️ HALLINTA 126: vahdit automaatioina (vahtiautomaatio_ha.py). Automaatiot toimivat ilman tätä, joten virhe ei saa estää käynnistystä.
    try:
        from .vahtiautomaatio_ha import VAHTI_AVAIN, VahtiAutomaatiot

        if hass.data.get(VAHTI_AVAIN) is not None:
            hass.data[VAHTI_AVAIN].lopeta()          # merkinnän uudelleenlataus: vanhat kuuntelijat pois
        vahdit = VahtiAutomaatiot(hass)
        await vahdit.aloita()
        hass.data[VAHTI_AVAIN] = vahdit
    except Exception:  # noqa: BLE001
        _LOGGER.exception("vahtien luku ei käynnistynyt")
    # ⚡ HALLINTA 86: paikallinen kuormanhallinta (kuormanhallinta_ha.py); ladataan aikataulun jälkeen (rajaa sen komennot).
    from .kuormanhallinta_ha import KUORMA_AVAIN, KuormaHa

    kuorma = KuormaHa(hass)
    hass.data[KUORMA_AVAIN] = kuorma
    await kuorma.lataa()
    # 🛟 Laturin katkosuoja (laturivahti_ha.py, testikoti): virhe ei saa estää käynnistystä.
    try:
        from .laturivahti_ha import VAHTI_AVAIN as LATURI_AVAIN, LaturivahtiHa

        if hass.data.get(LATURI_AVAIN) is not None:
            hass.data[LATURI_AVAIN].lopeta()
        laturivahti = LaturivahtiHa(hass)
        await laturivahti.lataa()
        hass.data[LATURI_AVAIN] = laturivahti
    except Exception:  # noqa: BLE001
        _LOGGER.exception("laturin katkosuoja ei käynnistynyt")
    # 🌡 Talon laitteiden asetus (taloasetus_ha.py): kesken jäänyt suodattimen päivän tarkistus jatkuu. Virhe ei saa estää käynnistystä.
    try:
        from . import taloasetus_ha

        if hass.data.get(taloasetus_ha.AVAIN) is not None:
            hass.data.pop(taloasetus_ha.AVAIN).lopeta()          # merkinnän uudelleenlataus: vanha ajastin pois
        await taloasetus_ha.hae(hass).kaynnista()
    except Exception as e:  # noqa: BLE001
        _LOGGER.warning("Klevra: talon asetusten tarkistus ei käynnistynyt (%s)", type(e).__name__)
    # 🌡 Laitteen kunto: aina päällä, käyttäjä ei tee mitään. Virhe ei saa estää käynnistystä.
    try:
        from . import laitemittari

        await laitemittari.kaynnista(hass, _KAYNNISTETTY)
    except Exception as e:  # noqa: BLE001
        _LOGGER.warning("Klevra: laitteen mittarit eivät käynnistyneet (%s)", type(e).__name__)
    # 🌐 Internetin nopeusmittaus (nettinopeus.py). Ei mittaa ennen palvelimen asetuksia. Virhe ei saa estää käynnistystä.
    try:
        from .nettinopeus import AVAIN as NOPEUS_AVAIN, Nettinopeus

        if hass.data.get(NOPEUS_AVAIN) is not None:
            hass.data[NOPEUS_AVAIN].lopeta()          # merkinnän uudelleenlataus: vanha ajastin pois
        nettinopeus = Nettinopeus(hass)
        await nettinopeus.lataa()
        nettinopeus.kaynnista()
        hass.data[NOPEUS_AVAIN] = nettinopeus
    except Exception as e:  # noqa: BLE001
        _LOGGER.warning("Klevra: nopeusmittaus ei käynnistynyt (%s)", type(e).__name__)
    # 🔊 Kaiutinlisäosa (kaiuttimet.py). Ilman lisäosaa ei tee mitään. Virhe ei saa estää käynnistystä.
    try:
        from .kaiuttimet import AVAIN as KAIUTIN_AVAIN, Kaiuttimet

        if hass.data.get(KAIUTIN_AVAIN) is not None:
            hass.data[KAIUTIN_AVAIN].lopeta()          # merkinnän uudelleenlataus: vanha kuuntelija pois
        kaiuttimet = Kaiuttimet(hass)
        await kaiuttimet.lataa()
        kaiuttimet.kaynnista()
        hass.data[KAIUTIN_AVAIN] = kaiuttimet
    except Exception as e:  # noqa: BLE001
        _LOGGER.warning("Klevra: kaiuttimet eivät käynnistyneet (%s)", type(e).__name__)
    # 🔘 Kytkinten painallukset (kytkinyhteydet.py). Pelkkä kuuntelu. Virhe ei saa estää käynnistystä.
    try:
        from . import kytkinyhteydet

        kytkinyhteydet.hae(hass).lopeta()               # merkinnän uudelleenlataus: vanhat kuuntelijat pois
        await kytkinyhteydet.hae(hass).kaynnista()
        entry.async_on_unload(kytkinyhteydet.hae(hass).lopeta)
    except Exception as e:  # noqa: BLE001
        _LOGGER.warning("Klevra: kytkinten kuuntelu ei käynnistynyt (%s)", type(e).__name__)
    # 🔊 «Soi yhdessä»: kesken jäänyt koe palautetaan (yhdessa.py). Taustalla: Music Assistant käynnistyy usein Klevran jälkeen.
    from . import yhdessa

    entry.async_create_background_task(hass, yhdessa.hae(hass).kaynnistys(), "klevra_yhdessa_palautus")
    entry.async_on_unload(yhdessa.hae(hass).kuuntele())
    # 🎯 Kaiuttimien tahdistus: kesken jäänyt mittaus palautetaan, ja hälytykset keskeyttävät sen (tahdistus.py).
    from . import tahdistus

    entry.async_create_background_task(hass, tahdistus.hae(hass).kaynnistys(), "klevra_tahdistus_palautus")
    entry.async_on_unload(tahdistus.hae(hass).kuuntele())
    # 🔊 Yhteissoitto jatkuu muissa, kun yksi laite lähtee ryhmästä (ryhmavahti.py). Virhe ei saa estää käynnistystä.
    try:
        from . import ryhmavahti

        ryhmavahti.hae(hass).lopeta()                   # merkinnän uudelleenlataus: vanhat kuuntelijat pois
        ryhmavahti.hae(hass).kaynnista()
        entry.async_on_unload(ryhmavahti.hae(hass).lopeta)
    except Exception as e:  # noqa: BLE001
        _LOGGER.warning("Klevra: yhteissoiton seuranta ei käynnistynyt (%s)", type(e).__name__)
    # 🔗 Asukkaan kaiutinryhmä takaisin katkon ja uudelleenkäynnistyksen jälkeen (ryhmamuisti.py). Virhe ei saa estää käynnistystä.
    try:
        from . import ryhmamuisti

        ryhmamuisti.hae(hass).lopeta()                  # merkinnän uudelleenlataus: vanhat kuuntelijat pois
        await ryhmamuisti.hae(hass).kaynnista()
        entry.async_on_unload(ryhmamuisti.hae(hass).lopeta)
    except Exception as e:  # noqa: BLE001
        _LOGGER.warning("Klevra: kaiutinryhmien muisti ei käynnistynyt (%s)", type(e).__name__)
    # 🧖 Milloin sauna on lämmin (saunaoppi_ha.py): vain lukee mittaria ja kuuluttaa. Ennen antureita. Virhe ei saa estää käynnistystä.
    try:
        from .saunaoppi_ha import AVAIN as SAUNA_AVAIN, SaunaOppi

        if hass.data.get(SAUNA_AVAIN) is not None:
            hass.data[SAUNA_AVAIN].lopeta()             # merkinnän uudelleenlataus: vanhat kuuntelijat pois
        saunaoppi = SaunaOppi(hass)
        await saunaoppi.lataa()
        saunaoppi.kaynnista()
        hass.data[SAUNA_AVAIN] = saunaoppi
        entry.async_on_unload(saunaoppi.lopeta)
    except Exception as e:  # noqa: BLE001
        _LOGGER.warning("Klevra: saunan lämpenemisen seuranta ei käynnistynyt (%s)", type(e).__name__)
    # ⚡ 1.16.0: arvioitu teho ja energia laitteille ilman omaa mittausta (sensor.py, asetus «Laitteiden tehot»).
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    # 🌀 1.23.0: oppiva kylpyhuoneen puhallin kotona (puhallin.py, oppiva.py).
    anturituoreus.aloita(hass)
    from .puhallin import PUHALLIN_AVAIN, OppivatPuhaltimet

    puhaltimet = OppivatPuhaltimet(hass)
    await puhaltimet.lataa()
    hass.data[PUHALLIN_AVAIN] = puhaltimet
    # 🔘 Kytkimen kohteet (kytkinkohteet_ha.py). Kohteen ohjaus tarvitsee kiellot, joten tämä käynnistyy suojattujen luettelon, läsnäolon ja puhaltimien jälkeen.
    try:
        from . import kytkinkohteet_ha

        if hass.data.get(kytkinkohteet_ha.AVAIN) is not None:
            hass.data[kytkinkohteet_ha.AVAIN].lopeta()
        kohteet = kytkinkohteet_ha.KytkinKohteet(hass)
        hass.data[kytkinkohteet_ha.AVAIN] = kohteet
        await kohteet.kaynnista()
        entry.async_on_unload(kohteet.lopeta)
    except Exception as e:  # noqa: BLE001
        _LOGGER.warning("Klevra: kytkimen kohteet eivät käynnistyneet (%s)", type(e).__name__)
    # 🔌 Kesken jäänyt vaiheen tunnistuksen koe (vaihekoe_ha.py): laite palautetaan kirjattuun alkutilaan. Virhe ei saa estää käynnistystä.
    try:
        from . import vaihekoe_ha

        await vaihekoe_ha.palauta_kesken(hass)
    except Exception as e:  # noqa: BLE001
        _LOGGER.warning("Klevra: kesken jääneen kokeen palautus ei onnistunut (%s)", type(e).__name__)
    # 🕘 Ajastusten seuranta (ajastusseuranta_ha.py): vain kuuntelee, uusi yritys tarvitsee palvelimen luvan. Virhe ei saa estää käynnistystä.
    try:
        from . import ajastusseuranta_ha

        if hass.data.get(ajastusseuranta_ha.AVAIN) is not None:
            hass.data[ajastusseuranta_ha.AVAIN].lopeta()
        seuranta = ajastusseuranta_ha.AjastusSeuranta(hass, Hallinta(hass)._lue_automaatiot)
        hass.data[ajastusseuranta_ha.AVAIN] = seuranta
        await seuranta.kaynnista()
        entry.async_on_unload(seuranta.lopeta)
    except Exception as e:  # noqa: BLE001
        _LOGGER.warning("Klevra: ajastusten seuranta ei käynnistynyt (%s)", type(e).__name__)
    # 🧖 HALLINTA 132: saunatilan keskeyttämät automaatiot (saunaohitukset.py). Kirjaus on lisä, virhe ei saa estää käynnistystä.
    try:
        from .saunaohitukset import AVAIN as OHITUS_AVAIN, SaunaOhitukset

        if hass.data.get(OHITUS_AVAIN) is not None:
            hass.data[OHITUS_AVAIN].lopeta()          # merkinnän uudelleenlataus: vanhat kuuntelijat pois
        ohitukset = SaunaOhitukset(hass)
        await ohitukset.lataa()
        hass.data[OHITUS_AVAIN] = ohitukset
    except Exception:  # noqa: BLE001
        _LOGGER.exception("saunatilan ohitusten kirjaus ei käynnistynyt")
    # 🚗📒 HALLINTA 144: ajokirja (ajokirja_ha.py): auton matkamittarin lukemat kotona. Vain luku antureista. Virhe ei saa estää käynnistystä.
    try:
        from .ajokirja_ha import KIRJA_AVAIN as AJOKIRJA_AVAIN, AjoKirja

        if hass.data.get(AJOKIRJA_AVAIN) is not None:
            hass.data[AJOKIRJA_AVAIN].pura()          # merkinnän uudelleenlataus: vanhat kuuntelijat pois
        ajokirja = AjoKirja(hass)
        await ajokirja.lataa()
        hass.data[AJOKIRJA_AVAIN] = ajokirja
    except Exception:  # noqa: BLE001
        _LOGGER.exception("ajokirja ei käynnistynyt")
    # 🏠 1.50.0: lähiverkko-ohjaus (lahi.py) — kotiverkossa sovellus ohjaa suoraan, muuten pilven kautta.
    try:
        from .lahi import LahiAvain, rekisteroi

        lahi = LahiAvain(hass)
        await lahi.lataa()
        rekisteroi(hass, lahi)
        # 🔐 Seinätaulujen omat vain luku -avaimet (laiteavain.py). Sama olio uudelleenlatauksen yli: käytetyt kerrat eivät unohdu.
        from .laiteavain import LAITEAVAIMET, Laiteavaimet

        if LAITEAVAIMET not in hass.data:
            laiteavaimet = Laiteavaimet(hass)
            await laiteavaimet.lataa()
            hass.data[LAITEAVAIMET] = laiteavaimet
    except Exception as e:  # noqa: BLE001 — lähiverkko on nopeutus, ei saa estää sillan käynnistystä
        _LOGGER.warning("Klevra: lähiverkko-ohjausta ei saatu käyttöön: %s", e)
    # 🌐 Etäyhteyden http-asetus on HA:n uudessa mallissa koekäytössä viisi minuuttia. Klevra vahvistaa vain oman muutoksensa ja
    # vasta, kun yhteys toimii (28.12.2026). Vahti alkaa heti eikä odota käynnistyksen loppua: hidas koti ehtisi muuten yli viiden minuutin.
    from . import http_tallennus

    http_tallennus.aloita_vahvistus(hass)

    # 🔌 Portti 8123 rinnalle (Niko 21.12.2026): jos HA kuuntelee muuta porttia (HAOS: 80), välitetään 8123 sinne, kun
    # 127.0.0.1 on luotettu välityspalvelin (oikea asiakas-IP säilyy) ja portti on vapaa. Ei kosketa HA:n omaan asetukseen.
    async def _kaynnista_portti8123(_e=None):
        from . import portti8123

        try:
            tulos = await portti8123.kaynnista(hass)
            if tulos == "kaynnissa":
                _LOGGER.info("Klevra: portti 8123 välitetään HA:n porttiin")
        except Exception as e:  # noqa: BLE001  välitys on lisä, ei saa kaataa siltaa
            _LOGGER.warning("Klevra: portin 8123 välitystä ei saatu käyntiin: %s", e)

    if getattr(hass, "is_running", False):
        hass.async_create_task(_kaynnista_portti8123())
    else:
        entry.async_on_unload(hass.bus.async_listen_once("homeassistant_started", _kaynnista_portti8123))
    return True


def _kytke_tilatyonto(hass, entry, silta):
    """state_changed → kooste (0,5 s) ja tahti (≤ 1 / 2 s) → silta.laheta_heti. Kahva perutaan entryn mukana."""
    from homeassistant.core import callback

    from .tilatyonto import Arvokooste, Tyonto, merkittava, turva

    tyonto, arvot = Tyonto(), Arvokooste()
    kahva = {"h": None, "arvot": None}

    def _ajasta(viive):
        kahva["h"] = hass.loop.call_later(viive, lambda: hass.async_create_task(_pura()))

    async def _pura():
        eidit = tyonto.pura()
        if eidit:
            await silta.laheta_heti(eidit)
        lisaa = tyonto.jatka()
        if lisaa is not None:
            _ajasta(lisaa)

    def _ajasta_arvot(viive):
        if viive is not None:
            kahva["arvot"] = hass.loop.call_later(viive, lambda: hass.async_create_task(_pura_arvot()))

    async def _pura_arvot():
        eidit = arvot.pura()
        if eidit:
            await silta.laheta_heti(eidit)
        _ajasta_arvot(arvot.jatka())

    # 🔴 @callback: ilman sitä HA ajaa kuuntelijan säikeessä, eikä call_later ole säieturvallinen.
    @callback
    def _muutos(ev):
        d = ev.data or {}
        eid = str(d.get("entity_id") or "")
        if vain_ha(hass, eid, d.get("new_state")):
            return
        if d.get("old_state") is None and d.get("new_state") is not None:
            silta.pyyda_kuva()              # uusi laite sovellukseen sekunneissa; pyynnöt kootaan yhdeksi kuvaksi
        if eid == getattr(hass.data.get("klevra_saunaoppi"), "entiteetti", None):      # 🧖 saunan kuulutus näkyy paneelissa samaan aikaan kuin se kuuluu
            from .saunaoppi_ha import uutinen

            if uutinen(d.get("old_state"), d.get("new_state")) and silta._jaettu(eid, d.get("new_state")):
                viive = tyonto.tapahtuma(eid, False)
                if viive is not None:
                    _ajasta(viive)
            return
        if eid.startswith("sensor."):       # 🌡️ mittaukset kootusti (≤ 1 / 10 s, vain merkittävä muutos)
            if not silta.suodatin or silta._jaettu(eid):
                _ajasta_arvot(arvot.tapahtuma(d.get("old_state"), d.get("new_state")))
            return
        if not merkittava(d.get("old_state"), d.get("new_state")):
            return
        if silta.suodatin and not silta._jaettu(eid):
            return
        viive = tyonto.tapahtuma(eid, turva(d.get("new_state")))
        if viive is not None:
            _ajasta(viive)

    def _lopeta():
        for h in kahva.values():
            if h is not None:
                h.cancel()

    entry.async_on_unload(hass.bus.async_listen("state_changed", _muutos))
    entry.async_on_unload(_lopeta)
    return tyonto


async def _asetukset_muuttuivat(hass, entry):
    # 🔁 1.81.0: tunnuksen kierto päivittää entryn, mutta silta käyttää jo uutta tunnusta. Uudelleenkäynnistys
    # kesken komentojen käsittelyn pudottaisi tehtäviä, joten tämä yksi päivitys ohitetaan.
    from .tunnuskierto import ohita_uudelleenlataus

    if ohita_uudelleenlataus(hass.data.get(DOMAIN, {}).get(entry.entry_id)):
        return
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass, entry):
    """Sammuta silta kun integraatio poistetaan."""
    silta = hass.data.get(DOMAIN, {}).pop(entry.entry_id, None)
    if silta and getattr(silta, "_tehtava", None):
        silta._tehtava.cancel()
    if silta:
        await silta.sulje_pikaistunto()
    omistaja = yksimerkinta.omistaa(hass, entry)
    if omistaja:
        await yksimerkinta.pura_hallinnat(hass)
    purettu = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    yksimerkinta.poista_ilmoitus(hass, entry)
    if omistaja:
        yksimerkinta.vapauta(hass)
        await yksimerkinta.luovuta(hass, entry)
    return purettu


async def async_remove_entry(hass, entry):
    """Klevra poistettiin: kytkinten painallukset pois levyltä (ne kertovat, milloin kotona on oltu). Toinen Klevra-merkintä pitää ne."""
    muita = bool([e for e in hass.config_entries.async_entries(DOMAIN) if e.entry_id != entry.entry_id])
    await kotiloki_ha.merkinta_poistettu(hass, entry.entry_id, not muita)      # 🧾 tämän merkinnän kytkemä kotiloki loppuu ja puskuri poistetaan levyltä
    if muita:
        return
    from . import kytkinyhteydet

    await kytkinyhteydet.hae(hass).poista()


async def async_setup(hass, config):
    """YAML-asennus ja kortilta liittyminen.

    Kolme tapausta, tässä järjestyksessä:
      1. `klevra:` puuttuu configuration.yaml:ista → ei tehtävää. (Ilman entryä
         Home Assistant ei kutsu tätä lainkaan.)
      2. `klevra:` on, mutta tunnusta ei → 🪪 KORTTI. Jäädään vahtimaan tunnusta
         (`liitos.vahdi`) ja asennus syntyy itsestään kun QR skannataan.
      3. `klevra:` ja tunnus → vanha YAML-polku, muuttumattomana.
    """
    # 🏷️ 1.84.0: vuokralaitteen tunnistus haltuunotolle (vuokralaite.py). Kaikissa poluissa, myös ennen lunastusta.
    try:
        from .vuokralaite import rekisteroi as rekisteroi_vuokralaite

        rekisteroi_vuokralaite(hass, DOMAIN)
    except Exception:  # noqa: BLE001 - tunnistus ei saa estää integraation käynnistystä
        _LOGGER.debug("Klevra: vuokralaitteen tunnistusta ei rekisteröity", exc_info=True)
    # 🔑 1.87.0: haltuunoton omistajan merkintä (haltuunotto.py). HA:n oma tunnistautuminen, merkitään kutsuja.
    try:
        from .haltuunotto import rekisteroi as rekisteroi_haltuunotto

        rekisteroi_haltuunotto(hass)
    except Exception:  # noqa: BLE001
        _LOGGER.debug("Klevra: haltuunoton merkintää ei rekisteröity", exc_info=True)
    if DOMAIN not in config:
        return True
    asetukset = config[DOMAIN] or {}
    if not asetukset.get("tunnus"):
        # 🪪 Kortin polku. Taustatehtävä, jotta käynnistys ei jää odottamaan:
        # laite voi seisoa nurkassa viikon ennen kuin tarra skannataan.
        #
        # 🔴 KOMMENTTI OLI OIKEASSA, KOODI EI. [SALMI 21.11.2026]
        # Yllä oleva perustelu on ollut tässä alusta asti, mutta kutsu oli
        # `hass.async_create_task`, jota Home Assistant NIMENOMAAN odottaa
        # käynnistyksessä. Väite kirjoitettiin, ei todennettu — sääntö 6.
        hass.async_create_background_task(vahdi(hass), name="klevra-kortti")
        _LOGGER.info("Klevra: odotetaan liitostunnusta (kortti-asennus)")
        return True
    silta = Klevrasilta(
        hass,
        tunnus=asetukset["tunnus"],
        palvelin=asetukset.get("palvelin", OLETUS_PALVELIN).rstrip("/"),
        entiteetit=[],   # 🔓 1.44.0: ei rajausta (kuten käyttöliittymäasennuksessa)
    )

    async def kaynnista(_event):
        hass.async_create_task(silta.aja())

    hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STARTED, kaynnista)
    hass.data[DOMAIN] = silta
    return True



def seuraava_vali(arvo):
    """Palvelimen pyytämä tauko ennen seuraavaa kyselyä. 🔴 1.110.0 (Home 4, nouto-hanta-1219): 0 on kelvollinen arvo
    (palvelin sulkeutuu ja pyytää heti uuden kyselyn), eikä sitä saa tulkita puuttuvaksi; puuttuva tai kelvoton → OLETUS_VALI."""
    try:
        return OLETUS_VALI if arvo is None else max(0, min(int(arvo), 300))
    except (TypeError, ValueError):
        return OLETUS_VALI

VIRHE_PORTAAT = (1, 2, 5, 3, 20, 40, 80, 160)


def virhe_vali(virheita):
    """⏱ Tauko n:nnen peräkkäisen yhteysvirheen jälkeen (Home 1 21.12.2026, docs/suunnitelmat/lisaosa-virhetauko.md repossa klevra-home).
    Yritykset hetkillä 0, 1, 3, 8, 11, 31, 71, 151, 311 s: mukana kaikki aiemmat (0, 1, 11, 31, 71, 151) ja lisäksi 3 ja 8 s, joten
    minkään pituinen katko ei toivu aiempaa hitaammin ja lyhyt (2–8 s) toipuu nopeammin. Portaiden jälkeen katto VIRHE_KATTO_S."""
    n = max(1, int(virheita))
    if n <= len(VIRHE_PORTAAT):
        return min(VIRHE_KATTO_S, VIRHE_PORTAAT[n - 1])
    return VIRHE_KATTO_S


def _laitekentta(laite, nimi, raja):
    """Laiterekisterin kentän luku turvallisesti: alilaitteilla (ChildDeviceEntry) ei ole kaikkia kenttiä (manufacturer,
    model, connections, sw_version, hw_version), ja HA 2027.9 poistaa niiden lukemisen. Puuttuva kenttä → None, ei poikkeusta,
    jotta huoneen ja kerroksen tiedot eivät katoa yhden puuttuvan kentän vuoksi."""
    if laite is None:
        return None
    try:
        arvo = laitekentta(laite, nimi)
    except Exception:  # noqa: BLE001
        return None
    return str(arvo)[:raja] if arvo else None


KOMENTOJONO_S = 10      # saman laitteen seuraava komento odottaa edellistä enintään näin kauan


class Klevrasilta:
    """Lähettää tilat attribuutteineen ja suorittaa komennot."""

    def __init__(self, hass, tunnus, palvelin, entiteetit, jatka_lisays=True):
        self.hass = hass
        self.tunnus = tunnus
        # None = ei vielä tiedossa, True = palvelin hyväksyi, False = 401. Yhteysvirhe ei muuta tietoa.
        self.tunnus_kelpaa = None
        self.kysely_tila = None      # pääsilmukan viimeisin HTTP-tila; None = ei vastausta (yhteysvahti.py)
        self.heratys = asyncio.Event()     # lepäävän sillan herätys (yksimerkinta.heraa)
        self.entry = None
        self.ohita_uudelleenlataus = False
        self.palvelin = palvelin
        self.suodatin = set(entiteetit)
        self.vali = OLETUS_VALI
        self._virheita = 0
        self._huoneet = {}
        # 🛠 Hallintakanava [RANTA 17.11.2026]. Tulokset lähtevät SEURAAVALLA
        # havaintokutsulla — ei omaa reittiä, ei omaa yhteyttä.
        try:
            hass.data["klevra_jaettu"] = self._jaettu       # spotify.klevran_soittimet
        except (AttributeError, TypeError):  # puutteellinen hass-olio
            pass
        self.hallinta = Hallinta(hass, jaettu=self._jaettu, rajattu=lambda: bool(self.suodatin))
        self._tulokset = lahetys.Matkalla()
        # 📦 Koko kodin kuva omalla yhteydellään (lahetys.py).
        self._kuvapyynto = asyncio.Event()
        self._pakkaus = True
        # ➕ HALLINTA 110: kesken jäänyt «Lisää kaikki» jatkuu käynnistyksen jälkeen
        try:
            if jatka_lisays:
                hass.async_create_background_task(self.hallinta._lisaa_kaikki().jatka_kaynnistyksessa(), "klevra_lisaa_kaikki_jatka")
        except Exception:  # noqa: BLE001  testit ja puutteelliset hass-oliot
            pass
        # ⚡ klevra-home #569/#570: lukutoiminnot rinnakkain taustalla, tulos heti (rinnakkain.py). Muuttavat järjestyksessä.
        from .rinnakkain import Tehtavajako

        self._kuittaukset = {}      # tehtävän id → (monotonic, ok, tulos), 10 min
        self._jako = Tehtavajako(self._aja_hallinta, self.laheta_tulokset_heti,
                                 lambda coro: hass.async_create_background_task(coro, "klevra_luku"))

    def merkitse_tunnus(self, kelpaa):
        """Palvelimen vastaus tunnukseen. Muutos kirjataan lokiin kerran ja päivittää HA:n korjaukset (yksimerkinta.py)."""
        if self.tunnus_kelpaa is kelpaa:
            return
        if kelpaa and self.tunnus_kelpaa is False:
            self.pyyda_kuva()
        self.tunnus_kelpaa = kelpaa
        if not kelpaa:
            _LOGGER.error(
                "Klevra: tunnus ei kelpaa. Luo uusi: Klevra Home -> "
                "Kodin asetukset -> Home Assistant."
            )
        yksimerkinta.paivita_ilmoitukset(self.hass)
        yksimerkinta.heraa(self.hass)

    async def _lepaa_kierros(self):
        """Toinen Klevra-merkintä ohjaa. Kysytään vain, kelpaako tunnus: ei havaintoja, ei komentoja. Sitten odotetaan
        VIRHE_KATTO_S tai herätystä. Vain 401 merkitsee tunnuksen kelpaamattomaksi."""
        self.heratys.clear()
        try:
            vastaus = await self._pikaistunto().get(f"{self.palvelin}{POLKU_TILA}", headers={OTSAKE: self.tunnus}, timeout=15)
            if vastaus.status in (200, 401):
                self.merkitse_tunnus(vastaus.status == 200)
        except Exception as e:  # noqa: BLE001
            _LOGGER.debug("Klevra: lepäävän merkinnän tunnusta ei voitu tarkistaa (%s)", type(e).__name__)
        yksimerkinta.paivita_ilmoitukset(self.hass)
        try:
            await asyncio.wait_for(self.heratys.wait(), VIRHE_KATTO_S)
            await asyncio.sleep(yksimerkinta.VAIHTO_S)
        except asyncio.TimeoutError:
            pass

    def _jaettu(self, eid, tila=None):
        """Onko entiteetti jaettu Klevraan. Klevran omat ryhmät ovat aina jaettuja (1.17.0)."""
        if vain_ha(self.hass, eid, tila or self.hass.states.get(eid)):
            return False
        if not self.suodatin or eid in self.suodatin:
            return True
        if eid == "sun.sun":  # 🌙 HALLINTA 101 (attribuutit rajattu _attribuutit:ssa)
            return True
        tila = tila if tila is not None else self.hass.states.get(eid)
        if tila is None:
            return False
        if eid.startswith("sensor.") and tila.attributes.get("device_class") == "illuminance":  # 🌙 HALLINTA 101
            return True
        if tila.attributes.get("klevra_ryhma"):
            return True
        # ⚡ 1.37.1 (Niko 15.12.2026 «miksi laitteille syötetty energian kulutus ei näy»): Klevran oma arvioitu teho/energia
        # jaetaan, kun sen lähdelaite on jaettu. Ennen ne jäivät «Jaettavat laitteet» -rajauksen ulkopuolelle, eikä
        # sovelluksessa annettu teho näkynyt Energiassa koskaan.
        lahde = tila.attributes.get("lahde")
        # 🧖 HALLINTA 50: kiukaan tila-anturi jaetaan samoin kuin arvio (saunan lämpöanturi jaettu → saunatila näkee tilan).
        # 💧 HALLINTA 62: CubicSecure-vuotoanturi samoin (lähteenä ha-lksystemsin vuototila).
        # ♨️ HALLINTA 84: varaajan «lämmittää» samoin (lähteenä water_heater).
        return bool((tila.attributes.get("arvio") or tila.attributes.get("kiuas_tila_anturi") or tila.attributes.get("cubicsecure")
                     or tila.attributes.get("varaaja_tila_anturi") or tila.attributes.get("klevra_sauna"))
                    and isinstance(lahde, str) and lahde in self.suodatin)

    # ── Havainnot ────────────────────────────────────────────────────────────

    def _rekisteri(self, eid):
        """Entiteetin alue (huone) JA laite Home Assistantin rekistereistä.

        🔴 ALUE EI OLE ATTRIBUUTTI. Se on entiteetti-, laite- ja aluerekisterin
        yhdistelmä, eikä se näy `/api/states`-vastauksessa lainkaan. Siksi
        palvelimen puolella huonetta joudutaan hakemaan templatella — mutta
        lisäosa pyörii Home Assistantin SISÄLLÄ, jossa tieto on ilmaiseksi.

        🔴 SAMA PÄTEE LAITTEESEEN. [SALMI 14.11.2026, Nikon havainto]
        «sähköauton laturi eve01 jossa on eri toimintoja pitäisi olla yksi
        laite jonka sisällä on nämä kaikki toiminnot tai arvot» — laite on
        oma rekisteri, eikä yksikään entiteetin attribuutti kerro mihin
        laitteeseen se kuuluu. `device_id` on se tieto, ja se on tässä
        funktiossa jo käsillä: sitä käytettiin vain alueen hakuun ja
        heitettiin sen jälkeen pois.

        Palauttaa (huone, luokka, laite_id, laite_nimi, valmistaja, malli, kerros, tunnisteet).

        🏠 KERROS JA TUNNISTEET [erä 1, 14.12.2026]: alueen kerros (floor, HA 2024.4+) ja
        entiteetin sekä laitteen tunnisteet (labels) nimillä. Vanhemmassa HA:ssa ne ovat
        None ja [] eivätkä kaada huoneen hakua.
        """
        tyhja = (None, None, None, None, None, None, None, [])
        try:
            from homeassistant.helpers import area_registry, device_registry, entity_registry

            er = entity_registry.async_get(self.hass)
            merkinta = er.async_get(eid)
            if merkinta is None:
                return tyhja
            alue_id = merkinta.area_id
            laite = None
            if merkinta.device_id:
                dr = device_registry.async_get(self.hass)
                laite = dr.async_get(merkinta.device_id)
                if alue_id is None:
                    # 🏠 21.12.2026: alalaite perii emon alueen, kun omaa ei ole (laitetunnus.laitteen_alue_id).
                    alue_id = laitteen_alue_id(laite, dr.async_get)
            nimi = None
            alue = None
            if alue_id:
                ar = area_registry.async_get(self.hass)
                alue = ar.async_get_area(alue_id)
                nimi = alue.name if alue else None
            kerros, tunnisteet = self._kerros_ja_tunnisteet(alue, merkinta, laite)
            # entity_category: 'config' tai 'diagnostic' = ei käyttäjän ohjain.
            luokka = merkinta.entity_category
            # 🔴 name_by_user ENSIN: jos asukas on nimennyt laitteen HA:ssa,
            # se nimi on se jonka hän odottaa näkevänsä myös Klevrassa.
            laite_nimi = None
            if laite is not None:
                laite_nimi = getattr(laite, "name_by_user", None) or getattr(laite, "name", None)
            return (
                nimi,
                (luokka.value if hasattr(luokka, "value") else luokka),
                merkinta.device_id or None,
                (str(laite_nimi)[:80] if laite_nimi else None),
                (_laitekentta(laite, "manufacturer", 60)),
                (_laitekentta(laite, "model", 60)),
                kerros,
                tunnisteet,
            )
        except Exception as e:  # noqa: BLE001
            # Rekisterin rakenne on vaihtunut Home Assistantin versioiden välillä.
            # Huoneen puuttuminen ei ole syy jättää tilat lähettämättä.
            if self._virheita == 0:
                _LOGGER.debug("Klevra: rekisteritietoa ei saatu (%s)", e)
            return tyhja

    def _laitetunnus(self, eid):
        """🔍 Laitteen yksilöivä tunnus ja integraatio laitehakua varten (Niko 16.12.2026: Shelly BLU H&T näkyi nimellä
        «BTHome sensor ADFC» eikä löytynyt MAC-osoitteella). Tunnus: MAC tai Bluetooth-osoite laitteen yhteyksistä, muuten
        Zigbee-IEEE tai muu laitteen tunniste. Integraatio: entiteetin alusta (bthome, zha, zwave_js, shelly…).
        Palauttaa (tunnus, integraatio, nimi_oma); puuttuvat None. Ei kaada havaintoja.
        🏷️ 1.88.2: nimi_oma = laitteelle on annettu oma nimi HA:ssa (name_by_user), Shelly Cloudin nimiä varten."""
        try:
            from homeassistant.helpers import device_registry, entity_registry

            merkinta = entity_registry.async_get(self.hass).async_get(eid)
            if merkinta is None:
                return None, None, None
            integraatio = str(merkinta.platform)[:40] if getattr(merkinta, "platform", None) else None
            laite = device_registry.async_get(self.hass).async_get(merkinta.device_id) if merkinta.device_id else None
            if laite is None:
                return None, integraatio, None
            return (laitetunnus(laitekentta(laite, "connections"), getattr(laite, "identifiers", None)), integraatio,
                    nimi_oma(laite))
        except Exception:  # noqa: BLE001  rekisterin rakenne vaihtelee versioittain; tunnus on lisätieto
            return None, None, None

    def _isanta_laite(self, eid):
        """🔗 Kanava-alalaitteen emolaite (via_device_id) [Home 1 21.12.2026: Shelly 2PM G3:n Output 0/1 näkyivät omina laitteinaan emon
        «Keittiön valaistus» rinnalla]. Palautetaan vain, kun entiteetin laitteella on emo; muuten None. Ei kaada havaintoja."""
        try:
            from homeassistant.helpers import device_registry, entity_registry

            merkinta = entity_registry.async_get(self.hass).async_get(eid)
            if merkinta is None or not getattr(merkinta, "device_id", None):
                return None
            laite = device_registry.async_get(self.hass).async_get(merkinta.device_id)
            emo = emo_id(laite)
            if not emo and laite is not None:
                # 🔗 Toissijainen tunnistus (Home 1 21.12.2026): via_device puuttuu → emo laitteen tunnisteesta «<MAC>-switch:N»
                # (sama tunniste ilman kanava-avainta = emolaite). Deterministinen, ei arvausta nimestä.
                tunniste = emon_tunniste(getattr(laite, "identifiers", None))
                if tunniste:
                    rek = device_registry.async_get(self.hass)
                    for t in (tunniste, tunniste.upper(), tunniste.lower()):
                        emolaite = laiterekisteri.laite_tunnisteella(rek, "shelly", t)
                        if emolaite is not None:
                            emo = emolaite.id
                            break
            return str(emo)[:80] if emo and emo != merkinta.device_id else None
        except Exception:  # noqa: BLE001  rekisterin rakenne vaihtelee versioittain; emo on lisätieto
            return None

    def _kanava_nro(self, eid):
        """🔢 Shelly-kanavan numero (0-pohjainen) laitteen tunnisteesta «<MAC>-switch:N»; None = ei kanava-alalaite. Ei kaada havaintoja."""
        try:
            from homeassistant.helpers import device_registry, entity_registry

            merkinta = entity_registry.async_get(self.hass).async_get(eid)
            if merkinta is None or not getattr(merkinta, "device_id", None) or str(getattr(merkinta, "platform", "")) != "shelly":
                return None
            laite = device_registry.async_get(self.hass).async_get(merkinta.device_id)
            return kanava_numero(kanava_avain(getattr(laite, "identifiers", None))) if laite is not None else None
        except Exception:  # noqa: BLE001
            return None

    def _kanavanimi(self, eid):
        """🏷️ Kanava-alalaitteen nimi laitteen omasta configista (Shelly Gen2+, `switch:N` name). Palauttaa:
        nimi (teksti) = laitteella on kanavan nimi; "" = config luettiin, mutta kanavalla ei ole nimeä; None = ei Shelly-kanava tai ei luettavissa.
        Vain paikallinen luku (entry.runtime_data.rpc.device.config), ei pilveä. Ei kaada havaintoja."""
        try:
            from homeassistant.helpers import device_registry, entity_registry

            merkinta = entity_registry.async_get(self.hass).async_get(eid)
            if merkinta is None or not getattr(merkinta, "device_id", None) or str(getattr(merkinta, "platform", "")) != "shelly":
                return None
            laite = device_registry.async_get(self.hass).async_get(merkinta.device_id)
            if laite is None:
                return None
            avain = kanava_avain(getattr(laite, "identifiers", None))
            if not avain:
                return None
            entry = self.hass.config_entries.async_get_entry(getattr(merkinta, "config_entry_id", None))
            rpc = getattr(getattr(getattr(entry, "runtime_data", None), "rpc", None), "device", None)
            nimi, luettu = kanavan_nimi(getattr(rpc, "config", None), avain)
            return nimi if nimi else ("" if luettu else None)
        except Exception:  # noqa: BLE001  integraation sisäinen rakenne vaihtelee versioittain; nimi on lisätieto
            return None

    def _iot_luokka(self, domain):
        """🌐 Integraation iot_class manifestista (välimuisti domainia kohden). Ei kaada havaintoja: puuttuva → None."""
        if not domain:
            return None
        muisti = self.__dict__.setdefault("_iot_luokat", {})
        if domain in muisti:
            return muisti[domain]
        try:
            from homeassistant.loader import async_get_loaded_integration

            from .laitetunnus import iot_luokka

            arvo = iot_luokka(async_get_loaded_integration(self.hass, domain))
        except Exception:  # noqa: BLE001  integraatio ei vielä ladattu (käynnistys) tai vanha HA: ei välimuistiin, kokeillaan uudelleen
            return None
        muisti[domain] = arvo
        return arvo

    def _lisatiedot(self, eid):
        """📈 HALLINTA 72 (klevra-home tekniset tiedot): {piilotettu, translation_key, laite_versio, laite_hw} vain kun tiedossa. Piilotettu =
        HA:n hidden_by (asukas tai integraatio piilotti); laitteen firmware ja rautaversio laiterekisteristä. Ei kaada havaintoja."""
        try:
            from homeassistant.helpers import device_registry, entity_registry

            merkinta = entity_registry.async_get(self.hass).async_get(eid)
            if merkinta is None:
                return {}
            ulos = {"piilotettu": True} if getattr(merkinta, "hidden_by", None) else {}
            # 🔑 translation_key (entity registry, vain luku): integraation oma entiteettiavain, ei käyttäjän nimeämä. Ei unique_id:tä (sisältää laitteen tunnisteen).
            avain = getattr(merkinta, "translation_key", None)
            if isinstance(avain, str) and 0 < len(avain) <= 80:
                ulos["translation_key"] = avain
            # 🔊 Music Assistantin soittimen tiiviste: palvelin tunnistaa siitä ohjauspaneelin (laitetunnus.py). Palvelin ohittaa vanhana.
            if getattr(merkinta, "platform", None) == "music_assistant" and eid.startswith("media_player."):
                tunnus = soitin_tunnus(ma_soittimen_tunnukset(self.hass, merkinta))
                if tunnus:
                    ulos["soitin_tunnus"] = tunnus
            laite = device_registry.async_get(self.hass).async_get(merkinta.device_id) if merkinta.device_id else None
            if laite is not None:
                if _laitekentta(laite, "sw_version", 40):
                    ulos["laite_versio"] = _laitekentta(laite, "sw_version", 40)
                if _laitekentta(laite, "hw_version", 40):
                    ulos["laite_hw"] = _laitekentta(laite, "hw_version", 40)
            return ulos
        except Exception:  # noqa: BLE001  rekisterin rakenne vaihtelee versioittain; lisätieto
            return {}

    def _kerros_ja_tunnisteet(self, alue, merkinta, laite):
        """(kerroksen nimi | None, [tunnisteiden nimet]). Ei koskaan heitä: rekisterit puuttuvat vanhasta HA:sta."""
        kerros = None
        try:
            kid = getattr(alue, "floor_id", None) if alue is not None else None
            if kid:
                from homeassistant.helpers import floor_registry

                k = floor_registry.async_get(self.hass).async_get_floor(kid)
                kerros = str(k.name)[:60] if k and k.name else None
        except Exception:  # noqa: BLE001
            kerros = None
        tunnisteet = []
        try:
            ids = set(getattr(merkinta, "labels", None) or ()) | set(getattr(laite, "labels", None) or ())
            if ids:
                from homeassistant.helpers import label_registry

                lr = label_registry.async_get(self.hass)
                for lid in sorted(ids)[:10]:
                    t = lr.async_get_label(lid)
                    if t and t.name:
                        tunnisteet.append(str(t.name)[:40])
        except Exception:  # noqa: BLE001
            tunnisteet = []
        return kerros, tunnisteet

    def _attribuutit(self, tila):
        """Attribuutit katkaistuina. Ei kuvia, ei soittolistoja, ei tokeneita."""
        ulos = {}
        if tila.entity_id == "sun.sun":
            # 🌙 HALLINTA 101: vain seuraava lasku ja nousu (ISO-aika); azimut, korkeus ja muut jäävät kotiin.
            return {k: str(tila.attributes[k])[:40] for k in ("next_setting", "next_rising") if tila.attributes.get(k)}
        for avain, arvo in list(tila.attributes.items())[:ATTR_MAARA_KATTO]:
            if avain in ("entity_picture", "entity_picture_local", "media_image_url", "access_token", "friendly_name") or avain in SIJAINTI_ATTR:
                continue
            # Lista pidetään vain jos se on lyhyt ja alkiot yksinkertaisia (hvac_modes, options, rgb_color …);
            # 🕘 aikaleimat (last_triggered) ISO-tekstinä. Säännöt: attribuutit.arvo (testattu).
            a = attribuutit.arvo(arvo, ATTR_MERKKI_KATTO)
            if a is not attribuutit.PUUTTUU:
                ulos[avain] = a
        if tila.entity_id.startswith("person."):
            laji = attribuutit.henkilon_lahde(tila.attributes.get("source"), self.hass.states.get)
            if laji:
                ulos["klevra_lahde"] = laji
                ulos.pop("source", None)      # seuraajan tunnusta ei lueta missään
        if tila.entity_id.startswith("media_player."):
            # 🖼 HALLINTA 113: kesto/positio/sovellus/kuva-merkintä tarkistettuina; kuvaosoite ei lähde (mediakuva.kentat)
            from . import mediakuva

            for avain in ("media_duration", "media_position", "media_position_updated_at", "app_name", "media_album_name"):
                ulos.pop(avain, None)
            ulos.update(mediakuva.kentat(tila.attributes))
        return ulos

    @staticmethod
    def _raportoitu(tila, aina=False):
        if not aina and tila.attributes.get("device_class") not in ("power", "current"):
            return {}
        aika = getattr(tila, "last_reported", None) or getattr(tila, "last_updated", None)
        return {"raportoitu_ika_s": round(max(0.0, time.time() - aika.timestamp()), 1)} if aika is not None else {}

    def _kerää(self, vain=None):
        """Kerää lähetettävät entiteettitilat attribuutteineen. `vain` = vain nämä entiteetit (1.50.0 heti-päivitys)."""
        ulos = []
        auton = None       # 🚗 korvaukset, kun kodissa on auton entiteettejä (autotiedot.py)
        tilat = [t for t in (self.hass.states.get(e) for e in vain) if t is not None] if vain is not None else self.hass.states.async_all()
        for tila in tilat:
            eid = tila.entity_id
            if vain_ha(self.hass, eid, tila):     # 🎬 tilannesensori.py, 🌡 laiteanturit.py: ei sovelluksen laitteeksi
                continue
            if self.suodatin:
                if not self._jaettu(eid, tila):
                    continue
            elif not (eid.startswith(KIINNOSTAVAT) or eid == "sun.sun"):
                continue
            huone, luokka, laite_id, laite_nimi, valmistaja, malli, kerros, tunnisteet = self._rekisteri(eid)
            laite_tunnus, integraatio, laite_nimi_oma = self._laitetunnus(eid)
            rivi = (
                {
                    "entiteetti": eid,
                    "tila": tila.state,
                    "yksikko": tila.attributes.get("unit_of_measurement"),
                    "nimi": tila.attributes.get("friendly_name"),
                    "huone": huone,
                    # 🏠 Erä 1: kerros ja tunnisteet (palvelin ohittaa tuntemattomat kentät).
                    "kerros": kerros,
                    "tunnisteet": tunnisteet,
                    # 🔴 LAITE, EI ENTITEETTI. Nämä neljä kenttää ovat se tieto,
                    # jolla palvelin yhdistää kahdeksan entiteettiä yhdeksi
                    # latauslaitteeksi (src/services/laiteryhmat.js). Ilman
                    # niitä ryhmä on pakko arvata nimestä.
                    "laite_id": laite_id,
                    "laite_nimi": laite_nimi,
                    "valmistaja": valmistaja,
                    "malli": malli,
                    # 🔍 1.65.0 (versio Home 1:ltä): MAC/IEEE ja integraatio laitehakuun (palvelin ohittaa vanhana).
                    "laite_tunnus": laite_tunnus,
                    "integraatio": integraatio,
                    # 🏷️ 1.88.2: laitteella on HA:ssa käyttäjän antama nimi (name_by_user); Shelly Cloudin nimi ei yliaja sitä.
                    "laite_nimi_oma": laite_nimi_oma,
                    # 🔗 Alalaitteen emolaite (via_device): palvelin ryhmittelee kanavat emon alle. Palvelin ohittaa vanhana.
                    "isanta_laite_id": self._isanta_laite(eid),
                    # 🏷️ Shelly-kanavan nimi laitteen omasta configista ("" = ei nimeä laitteella, None = ei tiedossa). Palvelin ohittaa vanhana.
                    "kanavanimi": self._kanavanimi(eid),
                    # 🔢 Kanavan numero (0-pohjainen, switch:N). Palvelin ohittaa vanhana.
                    "kanava_nro": self._kanava_nro(eid),
                    # 🌐 1.92.x: integraation iot_class (local_push / cloud_polling …), laitesivun «Ohjaus»-kortille. Palvelin ohittaa vanhana.
                    "iot_class": self._iot_luokka(integraatio),
                    # 🔴 `laji` ON device_class, EI entity_category.
                    # Palvelin kirjoittaa `laji`:n suoraan `device_class`-
                    # attribuuttiin (kotiSilta.js), ja device_class ratkaisee
                    # laitteen kategorian. Jos tähän laittaisi 'diagnostic',
                    # jokainen diagnostiikkaentiteetti luokiteltaisiin väärin.
                    # entity_category kulkee omassa kentässään `luokka`.
                    "laji": tila.attributes.get("device_class"),
                    "luokka": luokka,
                    "attribuutit": self._attribuutit(tila),
                    # 🕒 Tehon ja virran todellinen ikä (last_reported: muuttuu joka raportilla, myös samalla arvolla). Ilman tätä palvelin laskee
                    # iän kuvan saapumisesta, ja jäätynyt mittari näyttää tuoreelta. Ikä sekunteina, ei kellonaikana: kodin kello voi olla väärässä.
                    # Palvelin ohittaa vanhana.
                    **self._raportoitu(tila),
                    # Bluetooth-anturin lämpö ja kosteus: milloin sen lähetys on viimeksi kuultu (palautettu arvo ei ole tuore, Niko 30.12.2026).
                    **({"raportoitu_ika_s": ble["ika_s"], "kuultu": ble} if (ble := anturituoreus.kuultu(self.hass, eid)) is not None else {}),
                    # 📈 HALLINTA 72: piilotettu, laite_versio, laite_hw (palvelin ohittaa vanhana).
                    **self._lisatiedot(eid),
                }
            )
            if autotiedot.on_auton(self.hass, eid):
                try:
                    auton = autotiedot.peitto(self.hass) if auton is None else auton
                    rivi = autotiedot.havainto(self.hass, auton, eid, {**rivi, **self._raportoitu(tila, True)})
                except Exception as e:  # noqa: BLE001 — muut laitteet lähtevät silti
                    _LOGGER.warning("Klevra: auton tietoja ei lähetetty (%s)", type(e).__name__)
                    rivi = None
            if rivi is not None:
                ulos.append(rivi)
        return ulos

    # ── Komennot ─────────────────────────────────────────────────────────────

    async def _aja_komento(self, komento):
        """Suorita Klevran lähettämä komento paikallisesti.

        Komennon muoto on `{palvelu: "domain.service", entiteetti, tiedot}` —
        sama kuin palvelin jonottaa (`src/services/kotiSilta.js`).
        """
        self.hass.data["klevra_viime_komento"] = time.time()   # 🌙 heti-päivitys ei käynnistä HA:ta heti käyttäjän komennon jälkeen
        try:
            entiteetti = komento.get("entiteetti") or komento.get("entity_id")
            palvelu = str(komento.get("palvelu") or "")
            tiedot = komento.get("tiedot") or {}
            if not entiteetti or "." not in palvelu:
                _LOGGER.warning("Klevra: vaillinainen komento, ohitetaan")
                return

            if not kelpaa_tunnus(entiteetti):
                _LOGGER.warning("Klevra: komennon kohde ei kelpaa, ohitetaan")
                return
            if autotiedot.on_auton(self.hass, entiteetti):      # 🚗 auto on vain nähtävillä
                _LOGGER.warning("Klevra: auton entiteettiä ei ohjata, komento ohitetaan")
                return
            from . import starlink

            if starlink.on_ohjaus(self.hass, entiteetti) or starlink.piilossa(self.hass, entiteetti):      # 🛰 pysäköinti ja uudelleenkäynnistys katkaisevat netin
                _LOGGER.warning("Klevra: Starlink-antennia ei ohjata Klevrasta, komento ohitetaan")
                return
            # 🔴 KAKSI PORTTIA, JA KUMPIKIN TARVITAAN — mutta ne EIVÄT OLE
            # TÄÄLLÄ. Sääntö on `hallinta.tarkista_palvelu`:ssa, koska sillä on
            # kolme kutsujaa: suora komento (tämä), automaation kirjoitus ja
            # tuleva paikallinen ohjaus. Kolme kopiota ajautuu erilleen; kolmas
            # kopio ajautuu ensimmäisenä. [SALMI 19.11.2026]
            # 🏠 Erä 1: jaettavien laitteiden rajaus koskee myös komentoja. Laitetta, jota
            # käyttäjä ei jakanut, ei ohjata, vaikka palvelin pyytäisi.
            if self.suodatin and not self._jaettu(entiteetti):
                _LOGGER.warning("Klevra: %s ei ole jaettu Klevraan, komento ohitetaan", entiteetti)
                return
            # 🎵 Musiikin siirto huoneesta toiseen ja kappaleen valinta: ainoat komennot, joiden palvelu on eri lajia kuin laite. Kentät tarkistaa soittovuoro.
            if palvelu in ("music_assistant.transfer_queue", "music_assistant.play_media", "music_assistant.play_index"):
                if not str(entiteetti).startswith("media_player.") or not self._soitto(entiteetti, tiedot, komento, palvelu):
                    _LOGGER.warning("Klevra: %s / %s hylattiin (soitin_ei_kelpaa), ohitetaan", palvelu, entiteetti)
                return
            pari, syy = tarkista_palvelu(entiteetti, palvelu, tiedot)   # 🎵 HALLINTA 51: myös kentät (play_media, join)
            if pari is None:
                _LOGGER.warning(
                    "Klevra: %s / %s hylattiin (%s), ohitetaan", palvelu, entiteetti, syy
                )
                return
            domain, nimi = pari
            # 🔐 Avaava komento ei toteudu jälkikäteen (komentoika.py): lukon avaus, venttiilin avaus, hälyttimen purku ja oven avaus vain tuoreena.
            from . import komentoika

            tila_nyt = self.hass.states.get(entiteetti)
            if komentoika.vanhentunut(palvelu, komento.get("ika_s"), tila_nyt.attributes.get("device_class") if tila_nyt is not None else None):
                _LOGGER.warning("Klevra: %s hylattiin (komento_vanhentunut), ohitetaan", palvelu)
                return
            puhdas = puhdista_tiedot(tiedot, entiteetti)
            from . import komentokonteksti
            from .suojatut import VIRTA_KENTTA, SuojattuVirhe, kutsu

            virta = puhdas.pop(VIRTA_KENTTA, False)      # aina pois: Home Assistant hylkäisi tuntemattoman kentän

            if nimi == "play_media" and self._soitto(entiteetti, puhdas, komento):
                return
            if nimi == "join":
                # 🔴 Boksi, jonka televisio on kiinni, ei vastaa liittämiseen, ja Music Assistant voisi estää sen yhteissoiton pysyvästi (yhdessa.py).
                from . import soittovuoro, yhdessa

                kiinni = await yhdessa.hae(self.hass).nukkuvat([entiteetti, *puhdas["group_members"]])
                puhdas["group_members"] = [x for x in puhdas["group_members"] if x not in kiinni]
                if entiteetti in kiinni or not puhdas["group_members"]:
                    _LOGGER.warning("Klevra: %s hylattiin (tv_kiinni), ohitetaan", palvelu)
                    soittovuoro.hae(self.hass).hylkaa(entiteetti, komento.get("id"), "tv_kiinni")
                    self.hass.async_create_background_task(self.laheta_heti([entiteetti]), "klevra_soiton_tulos")
                    return
                from . import ryhmavahti

                entiteetti, puhdas["group_members"] = await ryhmavahti.hae(self.hass).johtajaksi(entiteetti, puhdas["group_members"])
                puhdas["entity_id"] = entiteetti
            if domain == "media_player":
                from . import soittosyy, soittovuoro

                # 🔴 Sama este muillekin soittimille kuin Music Assistantin. Jatko («media_play») estyy vain palohälytyksessä.
                if nimi in ("play_media", "media_play", "media_play_pause", "media_next_track", "media_previous_track"):
                    s, tila = soittovuoro.hae(self.hass), self.hass.states.get(entiteetti)
                    este = None if nimi == "media_play_pause" and tila is not None and tila.state == "playing" else s.este()
                    if este and (nimi == "play_media" or este == "palohalytys"):
                        _LOGGER.warning("Klevra: %s hylattiin (%s), ohitetaan", palvelu, este)
                        s.hylkaa(entiteetti, komento.get("id"), este)
                        self.hass.async_create_background_task(self.laheta_heti([entiteetti]), "klevra_soiton_tulos")
                        return

                soittosyy.muu_komento(self.hass, entiteetti, nimi)
            # 🔁 Saman laitteen komennot peräkkäin (simulaatio 30.12.2026): kaksi yhtä aikaa lähtenyttä kutsua voi toteutua kummassa tahansa järjestyksessä,
            # ja katkon jälkeen laite jäi väärään tilaan. Ensimmäinen lähtee heti kuten ennen; seuraava odottaa edellistä enintään JONO_S sekuntia.
            # Muiden laitteiden komennot ja silta eivät odota.
            jono = self.hass.data.setdefault("klevra_komentojono", {})
            edellinen = jono.get(entiteetti)
            konteksti = komentokonteksti.uusi(self.hass)

            async def aja():
                if edellinen is not None and not edellinen.done():
                    await asyncio.wait([edellinen], timeout=KOMENTOJONO_S)      # jumissa oleva laite ei pidätä seuraavaa loputtomiin
                # 🧾 Kotilokiin ajalla vain laturin virta ja kytkin. Muusta komennosta ei jää mitään, paitsi epäonnistuneiden tuntisumma ilman laitetta.
                arvo = puhdas.get("value") if nimi == "set_value" else "on" if nimi == "turn_on" else "off" if nimi == "turn_off" else None
                try:
                    await kutsu(self.hass, domain, nimi, puhdas, virta_asetuksista=virta, blocking=True, context=konteksti)
                    kotiloki_ha.siltakomento(self.hass, entiteetti, arvo, "ok")
                except SuojattuVirhe:
                    _LOGGER.warning("Klevra: %s / %s hylattiin (laite_suojattu), ohitetaan", palvelu, entiteetti)
                    kotiloki_ha.siltakomento(self.hass, entiteetti, arvo, "suojattu")
                except Exception as e:  # noqa: BLE001 – laitteen virhe ei saa pysäyttää siltaa
                    _LOGGER.error("Klevra: komennon suoritus epaonnistui: %s", e)
                    kotiloki_ha.siltakomento(self.hass, entiteetti, arvo, "virhe")
                finally:
                    if jono.get(entiteetti) is tyo:
                        jono.pop(entiteetti, None)

            tyo = self.hass.async_create_task(aja(), "klevra_komento", eager_start=False)      # ei heti: `tyo` on oltava olemassa, kun työ päättyy
            jono[entiteetti] = tyo
            await asyncio.sleep(0)          # komento lähtee liikkeelle ennen seuraavaa, kuten ennen
        except Exception as e:  # noqa: BLE001
            # Sivuvaikutus: yhden komennon kaatuminen ei saa pysäyttää siltaa.
            _LOGGER.error("Klevra: komennon suoritus epaonnistui: %s", e)

    def _soitto(self, entiteetti, tiedot, komento, palvelu="media_player.play_media"):
        """🎵 Music Assistantin soitto tai siirto tai kappaleen valinta taustalla: silta ei odota, mutta virhe ja siirtynyt huone kerrotaan palvelimelle (soittovuoro.py).
        False = muu soitin, tavallinen komento."""
        from . import komentokonteksti, soittosyy, soittovuoro
        from .suojatut import SuojattuVirhe, kutsu

        s = soittovuoro.hae(self.hass)
        if s.merkinta(entiteetti) is None:
            return False
        valittu = palvelu in (soittovuoro.LISTASTA, soittovuoro.JONOSTA)
        if valittu and (tiedot := soittovuoro.valinta(palvelu, tiedot)) is None:
            return False

        kohde, syyt, viime = s.johtaja(entiteetti, self._jaettu), soittosyy.hae(self.hass), []
        alku = time.monotonic()

        async def laheta(d):
            # Kaiutin takaisin Spotify-sovellukselta vasta, kun soittovuoron esteet on tarkistettu. Hälytykseen ja kuulutukseen ei kosketa.
            if s.vapaa():
                n = s.jarjestys
                await syyt.vapauta(d["entity_id"], d)
                # 🔴 Vapautus voi kestää sekunteja: sen aikana on voinut tulla hälytys, kuulutus tai uudempi komento.
                if n != s.jarjestys or not s.vapaa():
                    raise soittosyy.Ohita(s.este() or "pyynto_vanhentunut")
            if palvelu == soittovuoro.JONOSTA:
                return await s.jonosta(d)
            viime.append((dict(d), s.jarjestys))      # ennen lähetystä: sen aikana tullut komento on uudempi
            await kutsu(self.hass, *palvelu.split("."), d, blocking=True, context=komentokonteksti.uusi(self.hass))

        async def uusi():
            """Sama soitto kerran uudelleen. Vain jonon korvaava soitto: se ei voi tuplata jonoa. Ei hälytykseen, kuulutukseen eikä uudemman komennon päälle."""
            # Varatun Spotifyn vapautus on jo voinut lähettää sen toisen kerran.
            ika = komento.get("ika_s")
            if isinstance(ika, bool) or not isinstance(ika, (int, float)) or not 0 <= ika + time.monotonic() - alku <= soittovuoro.UUSINTA_IKA_S:
                return False
            if len(viime) != 1 or viime[0][0].get("enqueue") != "replace" or viime[0][1] != s.jarjestys or not s.vapaa():
                return False
            await laheta(dict(viime[0][0]))
            return True

        async def aja(soitto):
            valinnat = {"soitto": soitto, "tunnus": komento.get("id"), "ika_s": komento.get("ika_s"),
                        "ilmoita": lambda: self.hass.async_create_background_task(self.laheta_heti([entiteetti]), "klevra_soiton_tulos")}
            try:
                if palvelu == soittovuoro.SIIRTO:
                    t = await s.siirra(entiteetti, tiedot, laheta, self._jaettu, **valinnat)
                else:
                    t = await s.soita(entiteetti, tiedot, laheta, self._jaettu, valittu=valittu, **valinnat)
                if t["tila"] == "virhe":        # este ennen soittoa: syy on jo tuloksessa
                    raise soittosyy.Ohita
            except soittosyy.Ohita:
                raise
            except SuojattuVirhe as e:
                _LOGGER.warning("Klevra: %s hylattiin (laite_suojattu), ohitetaan", palvelu)
                e.klevra_ohita = True           # ei soittimen vika
                raise
            except Exception as e:  # noqa: BLE001 — koodi on jo tuloksessa; Music Assistantin tekstiä ei kirjata
                _LOGGER.warning("Klevra: %s ei onnistunut (%s)", palvelu, soittovuoro.virheen_koodi(e) or type(e).__name__)
                raise

        syyt.soita(kohde, tiedot, aja, lambda _eid: self.hass.async_create_background_task(self.laheta_heti([entiteetti]), "klevra_soiton_tulos"), uusi)
        return True

    async def _aja_hallinta(self, tehtava):
        """Suorita yksi hallintatehtävä ja jätä tulos lähtemään."""
        tid = tehtava.get("id")
        alku = time.monotonic()
        # 🔁 HALLINTA 131: palvelin toistaa palokuittauksen, jos tulos ei tullut perille. Sama tehtävä ajetaan vain kerran; toistolle annetaan
        # ensimmäisen ajon tulos. Turvakaista ajaa tehtävät järjestyksessä, joten sama tehtävä ei ole koskaan kahdesti kesken.
        toistuva = str(tehtava.get("toiminto") or "") == "palo_kuittaa" and tid is not None
        if toistuva:
            self._kuittaukset = {k: v for k, v in self._kuittaukset.items() if alku - v[0] < KUITTAUSMUISTI_S}
            if tid in self._kuittaukset:
                _aika, ok, tulos = self._kuittaukset[tid]
                if not any(t.get("id") == tid for t in self._tulokset.rivit):
                    self._tulokset.lisaa({"id": tid, "ok": ok, "tulos": tulos, "toisto": True})
                return
        jaettu = tehtava.get("_jaettu")
        ok, tulos = await self.hallinta.suorita(
            str(tehtava.get("toiminto") or ""), tehtava.get("tiedot") or {}
        )
        # ⏱ Mittaus (Home 1 21.12.2026): kesto_ms = toiminnon ajo kodissa, jonotus_ms = jaosta ajon alkuun (kaistan jono). Vain luvut;
        # vanha palvelin ohittaa tuntemattomat kentät.
        mitat = {"kesto_ms": int((time.monotonic() - alku) * 1000)}
        if isinstance(jaettu, (int, float)):
            mitat["jonotus_ms"] = max(0, int((alku - jaettu) * 1000))
        self._tulokset.lisaa({"id": tid, "ok": ok, "tulos": tulos, **mitat})
        kotiloki_ha.hallinta(self.hass, str(tehtava.get("toiminto") or ""), ok, mitat["kesto_ms"])      # 🧾 vain toiminnon nimi ja tulos
        if toistuva:
            self._kuittaukset[tid] = (alku, ok, tulos)
        if not self._jako.onluku(tehtava):
            self.pyyda_kuva()

    # ── Pääsilmukka ──────────────────────────────────────────────────────────

    def _mittari(self):
        """📏 Yhteysmittari (yhteysmittari.py): missä kodin yhteys katkeaa. Vain lukuja palvelimelle."""
        if not hasattr(self, "_yhteysmittari"):
            self._yhteysmittari = None
            try:
                from .yhteysmittari import Yhteysmittari

                self._yhteysmittari = self.hass.data["klevra_yhteysmittari"] = Yhteysmittari(ajo=self.hass.async_add_executor_job)
            except Exception as e:  # noqa: BLE001 — silta toimii ilman mittaria
                _LOGGER.warning("Klevra: yhteysmittari ei käynnistynyt (%s)", type(e).__name__)
        return self._yhteysmittari

    def _jaljitys(self):
        """Istunnon jäljitys tai None: virhe mittarissa ei saa estää yhteyttä."""
        try:
            return self._mittari().jaljita() if self._mittari() is not None else None
        except Exception as e:  # noqa: BLE001
            _LOGGER.warning("Klevra: yhteyden jäljitys ei ole käytössä (%s)", type(e).__name__)
            return None

    async def _seuraa_yhteytta(self):
        try:
            if self._mittari() is not None:
                await self._mittari().seuraa()
        except Exception as e:  # noqa: BLE001
            _LOGGER.warning("Klevra: yhteysmittari pysähtyi (%s)", type(e).__name__)

    def _pikaistunto(self):
        """Sillan KAIKKIEN pyyntöjen oma istunto (pikayhteys.py), luodaan ensimmäisellä tarpeella."""
        if getattr(self, "_pika", None) is None:
            from . import pikayhteys

            self._pika = pikayhteys.luo(self._jaljitys())
            if not getattr(self, "_pika_kuuntelee", False):
                self._pika_kuuntelee = True
                self.hass.bus.async_listen_once("homeassistant_close", self.sulje_pikaistunto)
        return self._pika

    async def sulje_pikaistunto(self, *_):
        istunto, self._pika = getattr(self, "_pika", None), None
        if istunto is not None:
            await istunto.close()

    async def _posti(self, runko, aikaraja, saikeessa=False):
        """Havaintokutsu pakattuna. Jos palvelin ei huoli pakattua runkoa, sama lähtee kerran sellaisenaan ja pakkaus jää pois."""
        while True:
            pakkaus = self._pakkaus
            if saikeessa:
                data, otsakkeet = await self.hass.async_add_executor_job(lahetys.pakkaa, runko, pakkaus)
            else:
                data, otsakkeet = lahetys.pakkaa(runko, pakkaus)
            try:
                vastaus = await self._pikaistunto().post(
                    f"{self.palvelin}{POLKU_HAVAINNOT}", data=data, headers={OTSAKE: self.tunnus, **otsakkeet}, timeout=aikaraja)
            except BaseException:
                self._mittarit_unohda()
                raise
            yhteysketju.kello(self.hass, (getattr(vastaus, "headers", None) or {}).get("Date"))      # 🔗 oikea aika katkojen kirjaan
            kotiloki_ha.kello(self.hass, (getattr(vastaus, "headers", None) or {}).get("Date"))      # 🧾 ja kotilokiin
            if vastaus.status != 200:
                self._mittarit_unohda()
            if "Content-Encoding" in otsakkeet and vastaus.status in (400, 415):
                self._pakkaus = False
                continue
            return vastaus

    def _kuorma_hylatty(self):
        """🏠 Palvelin hylkäsi tunnuksen: se vastaa, mutta ei enää hallitse tätä kotia. Kuormanhallinta ei pidä sitä katkona loputtomiin."""
        try:
            kuorma = self.hass.data.get("klevra_kuorma")
            if kuorma is not None and not yksimerkinta.lepaa(self.hass, self):
                kuorma.palvelin_hylkasi()
        except Exception:  # noqa: BLE001
            _LOGGER.exception("kuormanhallinnan hylkäystieto ei päivittynyt")

    async def _laturivahti(self, data):
        """🛟 Katkosuojan lupa jokaisesta vastauksesta; virhe ei saa pysäyttää siltaa."""
        vahti = self.hass.data.get("klevra_laturivahti")
        if vahti is None:
            return
        try:
            await vahti.vastaus(data)
        except Exception:  # noqa: BLE001
            _LOGGER.exception("laturin katkosuojan lupa ei päivittynyt")

    async def _nettinopeus(self, data):
        """🌐 Nopeusmittauksen asetukset ja kuittaukset jokaisesta vastauksesta; virhe ei saa pysäyttää siltaa."""
        n = self.hass.data.get("klevra_nettinopeus")
        if n is None:
            return
        try:
            await n.vastaus(data)
        except Exception as e:  # noqa: BLE001
            _LOGGER.warning("Klevra: nopeusmittauksen asetukset eivät päivittyneet (%s)", type(e).__name__)

    def _mittarit_pois(self, data):
        """Palvelimen etäpysäytys: `mittarit_pois: true` pysäyttää laitteen ja yhteyden mittauksen, puuttuva kenttä käynnistää ne taas."""
        try:
            pois = data.get("mittarit_pois") is True
            for avain in ("klevra_laitemittari", "klevra_yhteysmittari"):
                m = self.hass.data.get(avain)
                if m is not None:
                    m.aseta_pois(pois)
        except Exception:  # noqa: BLE001 — mittaus on lisä
            _LOGGER.debug("Klevra: mittareiden pysäytys ei onnistunut", exc_info=True)

    def _mittarit_unohda(self):
        """Kutsu ei mennyt perille: mittarit lähtevät seuraavan mukana."""
        m = self.hass.data.get("klevra_laitemittari")
        if m is not None:
            m.unohda(id(self.hallinta))

    async def _kasittele(self, data):
        """Vastauksen uusi tunnus, komennot ja tehtävät. Palvelin antaa kunkin vain kerran, joten jokainen vastaus käsitellään."""
        await kierra_tunnus(self, data)
        try:
            kuorma = self.hass.data.get("klevra_kuorma")
            if kuorma is not None:
                kuorma.palvelin_kuultu()   # 🏠 HALLINTA 141: vain hyväksytty vastaus kertoo, että palvelin voi uusia kuormanhallinnan asetukset
        except Exception:  # noqa: BLE001
            _LOGGER.exception("kuormanhallinnan yhteystieto ei päivittynyt")
        await self._laturivahti(data)
        await self._nettinopeus(data)
        await kotiloki_ha.vastaus(self.hass, data, getattr(getattr(self, "entry", None), "entry_id", None))   # 🧾 omistajan valinta: true = kerää, false = pois ja puskuri pois, puuttuva = ei tiedetä
        self._mittarit_pois(data)
        try:
            from .spotify import aseta_kytkin
            aseta_kytkin(self.hass, data.get("spotify_liitos"))
        except Exception as e:  # noqa: BLE001 — liitos on lisä
            _LOGGER.warning("Klevra-spotify: kytkin ei vaihtunut (%s)", type(e).__name__)
        try:
            from . import radio
            radio.aseta_kytkin(self.hass, data.get("radio"))
        except Exception as e:  # noqa: BLE001 — radio on lisä
            _LOGGER.warning("Klevra-radio: kytkin ei vaihtunut (%s)", type(e).__name__)
        try:
            from .suihkuaani_ha import hae as suihkuaani
            if (o := suihkuaani(self.hass)) is not None:
                o.aseta_lupa(data.get("suihkuaani") is True)
        except Exception as e:  # noqa: BLE001 — suihkuääni on lisä
            _LOGGER.warning("Klevra-suihkuääni: kytkin ei vaihtunut (%s)", type(e).__name__)
        for komento in data.get("komennot") or []:
            await self._aja_komento(komento)
        if data.get("komennot"):
            self.pyyda_kuva()
        await self._jako.jaa(data.get("hallinta"))

    async def laheta_heti(self, eidit):
        """1.50.0: lähiverkko-ohjauksen jälkeen muuttunut tila Klevraan heti (ei odoteta seuraavaa kierrosta).
        Osittainen lista on turvallinen: palvelin poistaa vain rivit, joita ei ole kuultu 15 minuuttiin."""
        if self.tunnus_kelpaa is False or yksimerkinta.lepaa(self.hass, self):
            return      # 401 tai toinen merkintä ohjaa: silta lepää
        try:
            vastaus = await self._posti(
                {"havainnot": self._kerää(vain=list(eidit)[:20]), "odota_s": 0,
                 "lisaosa": _lisaosa_tiedot(self.hass, self.hallinta), "hallinta_tulokset": [],
                 # 1.51.1: ei koko kuva → palvelin ei siivoa sen perusteella rivejä, joita siinä ei ole.
                 "osittainen": True}, 15)
            if vastaus.status == 200:
                await self._kasittele(await vastaus.json())
        except Exception as e:  # noqa: BLE001 — koko kuva lähettää tilan joka tapauksessa
            _LOGGER.debug("Klevra: heti-päivitys ei onnistunut: %s", e)

    # ── 📦 Koko kodin kuva omalla yhteydellään ───────────────────────────────

    def pyyda_kuva(self):
        """Koko kuva pian (komennon tai muuttavan tehtävän jälkeen). Pyynnöt kootaan: enintään kerran KUVA_MIN_S sekunnissa."""
        self._kuvapyynto.set()

    async def _kuvasilmukka(self):
        """Ei koskaan pitkän kyselyn tiellä: hidas lähetyskaista viivästää kuvaa, ei komentoa eikä tulosta."""
        virheita = 0
        while True:
            self._kuvapyynto.clear()
            ok = False
            if self.tunnus_kelpaa is not False and not yksimerkinta.lepaa(self.hass, self):
                try:
                    ok = await self._laheta_kuva()
                except Exception as e:  # noqa: BLE001 — seuraava kierros yrittää uudelleen
                    _LOGGER.debug("Klevra: kodin kuva ei lähtenyt: %s", str(e) or type(e).__name__)
                virheita = 0 if ok else virheita + 1
            else:
                virheita = 0
            if virheita:
                await asyncio.sleep(max(lahetys.KUVA_MIN_S, virhe_vali(virheita)))
                continue
            await asyncio.sleep(lahetys.KUVA_MIN_S)
            try:
                await asyncio.wait_for(self._kuvapyynto.wait(), lahetys.KUVA_VALI_S - lahetys.KUVA_MIN_S)
                await asyncio.sleep(lahetys.KUVA_KOOSTE_S)      # komento ehtii näkyä laitteen tilassa
            except asyncio.TimeoutError:
                pass

    async def _laheta_kuva(self):
        alku = time.time()
        vastaus = await self._posti(
            {"havainnot": self._kerää(), "odota_s": 0, "lisaosa": _lisaosa_tiedot(self.hass, self.hallinta), "hallinta_tulokset": []},
            lahetys.KUVA_AIKARAJA_S, saikeessa=True)
        if vastaus.status != 200:
            return False
        await self._kasittele(await vastaus.json())
        # 🔴 Lähetyksen aikana muuttunut laite on voinut jo lähteä omalla kutsullaan, ja vanhempi kuva kirjoitti sen yli: uusin tila vielä kerran.
        muuttui = [s.entity_id for s in self.hass.states.async_all(tilatyonto.DOMAINIT + ("binary_sensor",))
                   if s.last_updated.timestamp() >= alku and (not s.entity_id.startswith("binary_sensor.") or tilatyonto.turva(s))]
        for i in range(0, len(muuttui), 20):
            await self.laheta_heti(muuttui[i:i + 20])
        return True

    # 🚨 Ilmoitusjonot: hälytin (1.24.0) ja paloturva (1.57.0). Rivi poistetaan lähteestä vasta, kun palvelin vastasi;
    # matkalla oleva rivi ei lähde toista kertaa rinnakkaisessa kutsussa.
    def _ilmoitukset_ulos(self):
        if not hasattr(self, "_matkalla"):
            self._matkalla = set()
        ulos = []
        for avain in ("klevra_paloturva", "klevra_halytin", "klevra_paivitysvahti", "klevra_autopaivitys", "klevra_paivita_palatessa", "klevra_musiikkiajastus", "klevra_koneajastus"):
            lahde = self.hass.data.get(avain)
            for i in list(getattr(lahde, "ilmoitukset", None) or []):
                if id(i) not in self._matkalla and len(ulos) < 5:
                    ulos.append(i)
        self._matkalla |= {id(i) for i in ulos}
        return ulos

    def _ilmoitukset_valmis(self, lahteneet, ok):
        self._matkalla = getattr(self, "_matkalla", set()) - {id(i) for i in lahteneet}
        if not ok or not lahteneet:
            return
        for avain in ("klevra_paloturva", "klevra_halytin", "klevra_paivitysvahti", "klevra_autopaivitys", "klevra_paivita_palatessa", "klevra_musiikkiajastus", "klevra_koneajastus"):
            lahde = self.hass.data.get(avain)
            if lahde is not None:
                lahde.ilmoitukset = [i for i in lahde.ilmoitukset if not any(i is l for l in lahteneet)]

    async def laheta_tulokset_heti(self):
        """⚡ #569: tehtävän tulos palvelimelle heti, ei pääsilmukan seuraavalla kierroksella (pitkä kysely voi olla auki 55 s).
        🔴 Epäonnistunut lähetys uusitaan: ennen tulos jäi odottamaan pitkän kyselyn loppua (Nikon koti 24.12.2026, 26–80 s)."""
        for tauko in (*lahetys.TULOS_TAUOT_S, None):
            lahtevat = self._tulokset.ota()
            if not lahtevat:
                return      # jo matkalla toisessa lähetyksessä
            ok, data = False, None
            try:
                vastaus = await self._posti(
                    {"havainnot": [], "odota_s": 0, "osittainen": True, "hallinta_tulokset": lahtevat,
                     "lisaosa": _lisaosa_tiedot(self.hass, self.hallinta)}, lahetys.TULOS_AIKARAJA_S)
                ok = vastaus.status == 200
                if ok:
                    data = await vastaus.json()
                elif vastaus.status == 401:
                    tauko = None      # tunnus vaihtui tai on katkaistu: pääsilmukka hoitaa
            except Exception as e:  # noqa: BLE001
                _LOGGER.debug("Klevra: tulos ei lähtenyt heti: %s", str(e) or type(e).__name__)
            finally:
                self._tulokset.valmis(lahtevat, ok)
            if data is not None:
                await self._kasittele(data)
            if ok:
                return
            if tauko is None:
                return      # pääsilmukka lähettää tuloksen seuraavalla kierroksella
            await asyncio.sleep(tauko)

    async def laheta_ilmoitukset_heti(self):
        """🔥 1.57.0: palohälytys ja vesisulku puhelimiin heti, ei pääsilmukan seuraavalla kierroksella."""
        if yksimerkinta.lepaa(self.hass, self):
            return
        lahtevat = self._ilmoitukset_ulos()
        if not lahtevat:
            return
        ok, data = False, {}
        try:
            vastaus = await self._posti(
                {"havainnot": [], "odota_s": 0, "osittainen": True, "hallinta_tulokset": [],
                 "lisaosa": _lisaosa_tiedot(self.hass, self.hallinta), "ilmoitukset": lahtevat}, 15)
            ok = vastaus.status == 200
            if ok:
                data = await vastaus.json()
        except Exception as e:  # noqa: BLE001 — pääsilmukka yrittää uudelleen
            _LOGGER.debug("Klevra: ilmoitus ei lähtenyt heti: %s", e)
        finally:
            self._ilmoitukset_valmis(lahtevat, ok)
        # 🔴 Palvelin antaa kunkin tehtävän vain kerran, myös tämän kutsun vastauksessa. Vastausta ei ennen luettu, joten juuri silloin jonossa
        # ollut tehtävä (esim. palohälytyksen kuittaus toisen huoneen hälyttäessä) katosi (Home 1 23.12.2026).
        try:
            await self._kasittele(data)
        except Exception as e:  # noqa: BLE001 — ilmoitus lähti jo
            _LOGGER.warning("Klevra: hälytysilmoituksen vastauksen tehtäviä ei saatu ajettua: %s", type(e).__name__)

    async def aja(self):
        """Pitkä kysely (komennot, tehtävät, tulokset, ilmoitukset) ja sen rinnalla koko kodin kuva omalla yhteydellään."""
        kuva = self.hass.async_create_background_task(self._kuvasilmukka(), "klevra-kuva")
        mittari = self.hass.async_create_background_task(self._seuraa_yhteytta(), "klevra-yhteysmittari")
        try:
            await self._kyselysilmukka()
        finally:
            kuva.cancel()
            mittari.cancel()

    async def _kyselysilmukka(self):
        _LOGGER.info("Klevra-silta kaynnistyi, palvelin %s", self.palvelin)
        tyhjia = 0

        while True:
            # 👥 Hyväksytyn tehtävän tulos lähetetään vielä, sitten lepoon.
            if not self._tulokset and yksimerkinta.lepaa(self.hass, self):
                await self._lepaa_kierros()
                self.pyyda_kuva()      # jos vuoro tuli tälle, koko kuva heti (lepäävänä pyyntö ei lähetä mitään)
                continue
            ilmoitukset, lahtevat, perilla = [], [], False
            try:
                lahtevat = self._tulokset.ota()
                # 🚨 1.24.0: hälytysilmoitukset Klevraan (push puhelimiin). Poistetaan vasta, kun palvelin vastasi.
                ilmoitukset = self._ilmoitukset_ulos()
                kaytetty = self.tunnus
                self.kysely_tila = None
                alku = time.monotonic()
                vastaus = await self._posti(
                    {
                        # 📦 Kysely ei kanna kodin tiloja: ne lähtevät omalla yhteydellään (_kuvasilmukka).
                        "havainnot": [],
                        "osittainen": True,
                        # 🔴 Kun tulos odottaa lähtöä, EI pitkää odotusta: käyttäjä
                        # katsoo sovelluksessa pyörivää merkkiä juuri nyt.
                        "odota_s": 0 if lahtevat else ODOTUS_S,
                        "lisaosa": _lisaosa_tiedot(self.hass, self.hallinta),
                        "hallinta_tulokset": lahtevat,
                        **({"ilmoitukset": ilmoitukset} if ilmoitukset else {}),
                    }, ODOTUS_S + 15)
                self.kysely_tila = vastaus.status
                if vastaus.status == 401 and kaytetty != self.tunnus:
                    # 🔁 Tunnus vaihtui tämän kutsun aikana (rinnakkainen kutsu sai uuden): vanha on jo katkaistu.
                    self._ilmoitukset_valmis(ilmoitukset, False)
                    continue
                if vastaus.status == 401:
                    self.merkitse_tunnus(False)
                    self._kuorma_hylatty()
                    await kotiloki_ha.hylatty(self.hass, getattr(getattr(self, "entry", None), "entry_id", None))      # 🧾 tunnus hylätty: keruu loppuu ja puskuri poistetaan
                    self._ilmoitukset_valmis(ilmoitukset, False)
                    await asyncio.sleep(VIRHE_KATTO_S)
                    continue
                if vastaus.status == 200:
                    self.merkitse_tunnus(True)

                data = await (self._mittari().json(vastaus) if self._mittari() is not None else vastaus.json())
                # 🌙 Yön itsepäivityksen tieto (palvelin, vain ≥ 1.88.1): autopaivitys tarkistaa sen ennen käyttöä. Puuttuva = ei tarjolla.
                vanha_itse = self.hass.data.get("klevra_itsepaivitys")
                self.hass.data["klevra_itsepaivitys"] = data.get("itsepaivitys") if isinstance(data.get("itsepaivitys"), dict) else None
                # ⚡ Heti-päivitys: uusi versio palvelimelta (`heti: true`) herättää päivityskierroksen heti, ei 5 min tikissä.
                uusi_itse = self.hass.data["klevra_itsepaivitys"]
                if uusi_itse and uusi_itse.get("heti") is True and uusi_itse != vanha_itse:
                    auto = self.hass.data.get("klevra_autopaivitys")
                    if auto is not None:
                        self.hass.async_create_task(auto.kierros())
                # Lähteneet tulokset pois vasta kun palvelin vastasi.
                perilla = vastaus.status == 200
                self._tulokset.valmis(lahtevat, perilla)
                lahteneita, lahtevat = bool(lahtevat), []
                self._ilmoitukset_valmis(ilmoitukset, perilla)
                ilmoitukset = []
                if not perilla:
                    raise RuntimeError(f"HTTP {vastaus.status}")
                # 🔁 1.81.0: uusi sillan tunnus (kodin luovutus) ennen komentoja; seuraava kutsu käyttää sitä.
                await self._kasittele(data)
                kotiloki_ha.yhteys(self.hass)      # 🧾 yhteys palvelimeen toimii (katkon loppu)
                vahti = self.hass.data.get("klevra_yhteysvahti")
                if vahti is not None:
                    vahti.onnistui()
                tehtavia, kesti = bool(data.get("komennot") or data.get("hallinta")), time.monotonic() - alku
                self.vali = lahetys.tauko(seuraava_vali(data.get("seuraava_s")), tehtavia, kesti, tyhjia)
                tyhjia = 0 if tehtavia or lahteneita or kesti >= lahetys.PITKA_KYSELY_S else tyhjia + 1
                self._virheita = 0

            except Exception as e:  # noqa: BLE001
                self._ilmoitukset_valmis(ilmoitukset, False)
                self._virheita += 1
                kotiloki_ha.yhteys(self.hass, e)      # 🧾 katkon alku: vain poikkeuksen luokka, ei tekstiä
                self.vali = virhe_vali(self._virheita)
                if self._virheita in (1, 5, 20):
                    # 🔴 TYHJÄ POIKKEUS ON TYHJÄ SULKEIDEN VÄLI. [SALMI 21.11.2026]
                    # Nikon lokissa luki «Klevra: yhteysvirhe ().» neljä kertaa.
                    # Syy: `asyncio.TimeoutError()` ja `ServerDisconnectedError()`
                    # ovat poikkeuksia, joiden `str()` on tyhjä merkkijono — vika
                    # oli olemassa, mutta loki ei kertonut mikä. Luokan nimi on
                    # aina olemassa, joten se on varalla.
                    _LOGGER.warning(
                        "Klevra: yhteysvirhe (%s). Yritetaan %s s paasta.",
                        str(e) or type(e).__name__,
                        self.vali,
                    )
            finally:
                self._tulokset.valmis(lahtevat, False)      # kuitatut on jo poistettu; muut vapautuvat seuraavaan lähetykseen

            await asyncio.sleep(self.vali)
