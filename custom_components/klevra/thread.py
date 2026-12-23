"""🧵 THREAD-RADION OHJATTU ASENNUS (E1b, Niko 18.12.2026: «tunnistaa myös tuon toisen»).

Käyttötapaus: SLZB-MR2:n EFR32 on OpenThread RCP (kartoitus `radio_kartoita` merkitsee rivin `thread: true`, E1a).
`thread_asenna {host, portti, nopeus, vahvistettu}` asentaa tarvittaessa OpenThread Border Router- ja Matter Server -sovellukset,
kirjoittaa OTBR:lle VAIN radion asetukset, käynnistää sen ja odottaa `otbr`-integraation. Tila: `thread_tila`.

Lähde asetuksille (Home 1 luki OTBR-sovelluksen lähteen 18.12.2026):
  · `network_device` = pelkkä `host:port` (EI socket://, EI tcp://): sovelluksen socat avaa sen `/tmp/ttyOTBR`-ptyksi.
  · `device` on skeemassa pakollinen → lumearvo, kirjoitetaan vain jos kenttä on tyhjä. OTBR:n ohje ehdottaa `/dev/ttyS3`:a, mutta
    Supervisor hylkää portin, jota ei ole tässä laitteistossa (apps/options.py `get_by_path`; Nikon koti 23.12.2026). Siksi
    lumearvo valitaan laitteiston omasta luettelosta. `network_device` ohittaa sen (otbr-agent/run).
  · `flow_control: false` (pty:llä ei DTR/RTS-lankoja), `baudrate` = Spinel-kokeen löytämä nopeus (lista 57600…1000000).
🔴 Kirjoitetaan vain device (jos tyhjä), network_device, baudrate ja flow_control. Muut asetukset (firewall, nat64, beta,
   backbone_interface…) säilyvät sellaisinaan: luetaan nykyiset asetukset ja kirjoitetaan ne takaisin yhdistettynä.
🔴 Jo asetettua OTBR-radiota (USB-tikku tai toinen verkkoradio) EI ylikirjoiteta: se katkaisisi käyttäjän Thread-verkon.
🔴 ZHA:n tai Z-Wave JS:n käyttämää porttia ei oteta (SLZB palvelee yhtä asiakasta).
🔴 Vahvistus pakollinen (`vahvistettu: true`): sovellus näyttää ensin varoituksen «Thread verkon yli: jos yhteys radioon katkeaa,
   Thread-laitteet voivat olla tavoittamattomia jopa 30 min. Kytke radio langallisesti.» Ei firmiksen flashausta.
"""
from __future__ import annotations

import asyncio
import ipaddress
import logging
import re
import time

_LOGGER = logging.getLogger(__name__)
DOMAIN_OTBR = "otbr"
DOMAIN_MATTER = "matter"
SOVELLUS_OTBR = "core_openthread_border_router"
SOVELLUS_MATTER = "core_matter_server"
LUMELAITE = "/dev/ttyS3"
LUME = re.compile(r"/dev/tty(S|AMA)\d{1,3}")                       # piirilevyn portit; USB-tikkuja (ttyUSB, ttyACM) ei valita
LUME_VARALLA = (LUMELAITE, "/dev/ttyS0", "/dev/ttyS1", "/dev/ttyS2", "/dev/ttyAMA0", "/dev/ttyAMA10")
ASENNUS_AIKA_S = 900                                              # OTBR:n kuva latautuu hitaalla verkolla minuutteja
BAUDRATET = (57600, 115200, 230400, 460800, 921600, 1000000)   # OTBR config.yaml: baudrate-lista
PORTIT = (6638, 7638)
INTEGRAATIO_AIKA_S = 180
ENSISIJAINEN_AIKA_S = 40                                          # HA etsii itse muita Thread-reitittimiä 30 s
MUUT_AIKA_S = 10
ODOTUS_S = 2
NRO = {"aloitetaan": 1, "tarkistetaan": 2, "matter": 3, "otbr": 4, "asetukset": 5, "kaynnistys": 6, "odotus": 7, "valmis": 8}


class ThreadVirhe(Exception):
    """Syykoodi (str) sovellukselle."""


def _a(x, nimi, oletus=None):
    return x.get(nimi, oletus) if isinstance(x, dict) else getattr(x, nimi, oletus)


def lumeportit(laitteet, varatut=()):
    """Supervisorin laitteistoluettelo → kelpaavat lumearvot paras ensin. Puhdas funktio. Zigbeen tai Z-Waven porttia ei valita."""
    varatut = {str(v) for v in varatut if v}
    portit = {str(l.get("dev_path")) for l in laitteet or [] if isinstance(l, dict) and l.get("subsystem") == "tty"
              and LUME.fullmatch(str(l.get("dev_path") or "")) and not {str(l.get("dev_path")), str(l.get("by_id"))} & varatut}
    return sorted(portit, key=lambda p: (p != LUMELAITE, "AMA" in p, len(p), p))


def _virheteksti(e):
    """Supervisorin oma selitys ilman osoitteita."""
    t = re.sub(r"\b\d{1,3}(\.\d{1,3}){3}\b", "‹osoite›", " ".join(str(e).split()))
    return t[:200] or type(e).__name__


def _aikakatkaisu(e):
    return isinstance(e, (TimeoutError, asyncio.TimeoutError, ConnectionError))


def otbr_asetukset(vanhat, host, portti, nopeus, lume=LUMELAITE, varatut=()):
    """Puhdas: nykyiset asetukset + vain radion kentät. Heittää ThreadVirhe, jos OTBR käyttää jo toista radiota."""
    vanhat = dict(vanhat or {})
    uusi_nd = "%s:%d" % (host, int(portti))
    nyk_nd = str(vanhat.get("network_device") or "")
    nyk_dev = str(vanhat.get("device") or "")
    # 🔴 Zigbeen tai Z-Waven radioon jäänyt osoite on väärä (`varatut`): se vaihdetaan. Muuta radiota ei ylikirjoiteta.
    if nyk_nd and nyk_nd != uusi_nd and nyk_nd not in {"%s:%d" % (h, int(p)) for h, p in varatut}:
        raise ThreadVirhe("thread_otbr_toisella_radiolla")
    if not nyk_nd and nyk_dev and nyk_dev != LUMELAITE:
        raise ThreadVirhe("thread_otbr_toisella_radiolla")
    if int(nopeus) not in BAUDRATET:
        raise ThreadVirhe("thread_nopeus_ei_kelpaa")
    uusi = dict(vanhat)
    uusi["network_device"] = uusi_nd
    uusi["baudrate"] = str(int(nopeus))
    uusi["flow_control"] = False
    if not nyk_dev:
        uusi["device"] = lume
    return uusi


def _ip(host):
    try:
        ip = ipaddress.ip_address(str(host))
    except ValueError:
        return None
    return str(ip) if ip.is_private and not ip.is_unspecified else None


async def ratkaise_osoite(host):
    """IP sellaisenaan; .local-nimi ratkaistaan IPv4-osoitteeksi (socat ei välttämättä osaa mDNS:ää). Ei ratkea → ThreadVirhe."""
    ip = _ip(host)
    if ip:
        return ip
    try:
        tulos = await asyncio.get_running_loop().getaddrinfo(str(host), None, family=2)
    except Exception:  # noqa: BLE001
        raise ThreadVirhe("thread_osoite_ei_ratkea") from None
    ipt = {ip for ip in (_ip(r[4][0]) for r in tulos) if ip}
    if len(ipt) == 1:                          # kaksi samannimistä laitetta: ei arvata, kumpaan asennetaan
        return ipt.pop()
    raise ThreadVirhe("thread_osoite_ei_ratkea")


class ThreadTila:
    def __init__(self):
        self.asennus = None
        self._tehtava = None

    def julkinen(self):
        return {"asennus": dict(self.asennus) if self.asennus else None}


def tila_olio(hass):
    t = hass.data.get("klevra_thread")
    if t is None:
        t = hass.data["klevra_thread"] = ThreadTila()
    return t


def _merkitse(a, vaihe):
    a["vaihe"] = vaihe
    a["nro"] = NRO[vaihe]
    a["paivitetty"] = int(time.time())


async def tila(hass):
    zt = tila_olio(hass)
    return {**zt.julkinen(), "otbr": bool(hass.config_entries.async_entries(DOMAIN_OTBR)),
            "matter": bool(hass.config_entries.async_entries(DOMAIN_MATTER))}


async def asenna(hass, host, portti, nopeus, vahvistettu, kaytossa_portit=(), tarkista=None, asiakas=None):
    """Käynnistää asennuksen taustalle. `tarkista(host, portti)` → (Spinel-)koe; `kaytossa_portit` = [(host, portti)] ZHA/Z-Wave."""
    if vahvistettu is not True:
        raise ThreadVirhe("thread_vahvistus_tarvitaan")
    if int(portti or 0) not in PORTIT:
        raise ThreadVirhe("thread_portti_ei_kelpaa")
    if int(nopeus or 0) not in BAUDRATET:
        raise ThreadVirhe("thread_nopeus_ei_kelpaa")
    if "hassio" not in set(getattr(hass.config, "components", set()) or set()):
        raise ThreadVirhe("ei_supervisoria")
    zt = tila_olio(hass)
    if zt._tehtava is not None and not zt._tehtava.done():
        return {"tila": "kaynnissa"}
    ip = await ratkaise_osoite(host)
    if (ip, int(portti)) in set(kaytossa_portit) or (str(host), int(portti)) in set(kaytossa_portit):
        raise ThreadVirhe("thread_portti_kaytossa")
    # 🔴 Radio tarkistetaan ennen asennusta: väärä osoite jättäisi OTBR:n käynnistymättä.
    if tarkista is not None and not await tarkista(ip, int(portti)):
        raise ThreadVirhe("thread_ei_thread_radio")
    nyt = int(time.time())
    zt.asennus = {"vaihe": "aloitetaan", "nro": NRO["aloitetaan"], "virhe": None, "alkoi": nyt, "paivitetty": nyt,
                  "radio": "%s:%d" % (ip, int(portti))}
    zt._tehtava = hass.async_create_task(_aja(hass, zt, ip, int(portti), int(nopeus), asiakas, tuple(kaytossa_portit)))
    return {"tila": "aloitettu", "radio": zt.asennus["radio"]}


async def _asenna_sovellus(c, slug):
    """Asentaa sovelluksen (jos puuttuu) käynnistämättä. Suosittelemattomia ei asenneta: vain nämä kaksi sluggia.
    Yhteyden katketessa Supervisor jatkaa asennusta taustalla: odotetaan sitä kyselemällä, ei aloiteta alusta."""
    if _a(await c.store.addon_info(slug), "installed"):
        return
    try:
        await c.store.install_addon(slug)
    except Exception as e:  # noqa: BLE001
        if not _aikakatkaisu(e):
            raise
        loppu = time.monotonic() + ASENNUS_AIKA_S
        while not _a(await c.store.addon_info(slug), "installed"):
            if time.monotonic() >= loppu:
                raise
            await asyncio.sleep(ODOTUS_S)


def _kaynnissa(info):
    t = _a(info, "state")
    return str(getattr(t, "value", t) or "").endswith("started")


async def _matter(hass, c):
    """Matter Server käyntiin. Jo käynnissä olevaan ei kosketa."""
    from . import kauppa

    if _a(await c.store.addon_info(SOVELLUS_MATTER), "installed") and _kaynnissa(await c.addons.addon_info(SOVELLUS_MATTER)):
        return
    await _asenna_sovellus(c, SOVELLUS_MATTER)
    await kauppa.asenna(hass, {"slug": SOVELLUS_MATTER, "vahvistettu": True}, c)


async def _laitteisto(c):
    """Supervisorin laitteet. Kirjastossa ei ole tälle kutsua, joten pyyntö menee sen yhteisen asiakkaan kautta; ei saada → []."""
    try:
        return list(((await c._client.get("hardware/info")).data or {}).get("devices") or [])
    except Exception:  # noqa: BLE001  varalla LUME_VARALLA
        return []


def _varatut_portit(hass):
    ulos = set()
    for d, avaimet in (("zha", ("path",)), ("zwave_js", ("usb_path",))):
        for e in hass.config_entries.async_entries(d):
            data = dict(getattr(e, "data", None) or {})
            data = {**data, **dict(data.get("device") or {})} if isinstance(data.get("device"), dict) else data
            ulos |= {str(data[k]) for k in avaimet if data.get(k)}
    return ulos


async def _kirjoita_asetukset(hass, c, vanhat, host, portti, nopeus, varatut_radiot=()):
    """Radion asetukset. Jos Supervisor hylkää lumeportin, kokeillaan seuraavaa; muu hylkäys on virhe heti."""
    from aiohasupervisor.models import AddonBoot, AddonsOptions

    varatut = _varatut_portit(hass)
    ehdokkaat = lumeportit(await _laitteisto(c), varatut) or [p for p in LUME_VARALLA if p not in varatut]
    if vanhat.get("device"):
        ehdokkaat = ehdokkaat[:1]              # oma arvo säilyy: lumeportilla ei ole merkitystä
    for lume in ehdokkaat:
        opts = otbr_asetukset(vanhat, host, portti, nopeus, lume, varatut_radiot)
        try:
            await c.addons.set_addon_options(SOVELLUS_OTBR, AddonsOptions(config=opts, boot=AddonBoot.AUTO))
            return
        except Exception as e:  # noqa: BLE001
            if vanhat.get("device") or lume not in str(e):
                raise
            virhe = e
    raise ThreadVirhe("thread_ei_sarjaporttia") from virhe


VIRHEET = {"matter": "thread_matter_epaonnistui", "otbr": "thread_asennus_epaonnistui", "asetukset": "thread_asetukset_hylattiin",
           "kaynnistys": "thread_kaynnistys_epaonnistui"}


async def _aja(hass, zt, host, portti, nopeus, asiakas=None, varatut=()):
    """Jokainen vaihe tarkistaa ensin, onko se jo tehty: uusi yritys jatkaa siitä, mihin edellinen jäi."""
    from . import kauppa

    a = zt.asennus
    try:
        c = asiakas or kauppa.asiakas(hass)
        _merkitse(a, "matter")
        await _matter(hass, c)
        _merkitse(a, "otbr")
        await _asenna_sovellus(c, SOVELLUS_OTBR)
        _merkitse(a, "asetukset")
        info = await c.addons.addon_info(SOVELLUS_OTBR)
        await _kirjoita_asetukset(hass, c, dict(_a(info, "options") or {}), host, portti, nopeus, varatut)
        _merkitse(a, "kaynnistys")
        try:
            await (c.addons.restart_addon if _kaynnissa(info) else c.addons.start_addon)(SOVELLUS_OTBR)
        except Exception as e:  # noqa: BLE001
            if not _aikakatkaisu(e):
                raise                          # aikakatkaisu: käynnistys jatkuu taustalla, integraatiota odotetaan alla
        _merkitse(a, "odotus")
        if not await _odota_integraatiot(hass, a):
            a["huomio"] = "thread_ei_valmis"
        else:
            a["ensisijainen"] = await _ensisijainen(hass)
        _merkitse(a, "valmis")
    except (ThreadVirhe, kauppa.KauppaVirhe) as e:
        a["virhe"] = str(e)
        if e.__cause__ is not None:
            a["virhe_teksti"] = _virheteksti(e.__cause__)
    except Exception as e:  # noqa: BLE001  syy jää näkyviin, ei hiljaista pysähtymistä
        a["virhe"] = VIRHEET.get(a["vaihe"], "thread_virhe")
        a["virhe_teksti"] = _virheteksti(e)
    finally:
        if a.get("virhe"):
            a["virhe_vaihe"] = a["vaihe"]
            _LOGGER.warning("Klevra: Thread-asennus pysähtyi vaiheeseen %s: %s", a["vaihe"], a.get("virhe_teksti") or a["virhe"])
        a["paivitetty"] = int(time.time())


async def _vahvista_loydot(hass, domain):
    """HA:n hassio-löytö (otbr, matter) odottaa vahvistusta: kuitataan kerran tyhjällä syötteellä. Epäonnistuminen ei kaada."""
    try:
        for f in list(hass.config_entries.flow.async_progress_by_handler(domain)):
            await hass.config_entries.flow.async_configure(f["flow_id"], {})
    except Exception:  # noqa: BLE001  jäävä löytö näkyy HA:n omassa listassa; `huomio` kertoo
        pass


async def _muita_verkkoja(hass, ext_pan_id):
    """Näkyykö kotiverkossa toisen Thread-verkon reititin (esim. Apple TV tai Google Nest)? HA:n oma mDNS-haku."""
    from homeassistant.components.thread import discovery

    muut = []

    def loytyi(_avain, data):
        pan = getattr(data, "extended_pan_id", None)
        if pan and str(pan).lower() != str(ext_pan_id).lower():
            muut.append(pan)
    haku = discovery.ThreadRouterDiscovery(hass, loytyi, lambda _avain: None)
    await haku.async_start()
    try:
        await asyncio.sleep(MUUT_AIKA_S)
    finally:
        await haku.async_stop()
    return bool(muut)


async def _ensisijainen(hass):
    """HA:n Thread-verkko ensisijaiseksi, jos muuta ei ole. HA tekee sen yleensä itse, mutta yrittää vain kerran ja vain, jos oma
    reititin löytyy 30 sekunnissa. 🔴 Käyttäjän valintaa ei vaihdeta, eikä valita, jos verkkoja on monta tai toinen verkko näkyy.
    Palauttaa True, jos ensisijainen verkko on valittu. Epäonnistuminen ei kaada asennusta."""
    try:
        from homeassistant.components.thread.dataset_store import async_get_store

        varasto = await async_get_store(hass)
        loppu = time.monotonic() + ENSISIJAINEN_AIKA_S
        while varasto.preferred_dataset is None and time.monotonic() < loppu:
            await asyncio.sleep(ODOTUS_S)
        verkot = list(varasto.datasets.values())
        if varasto.preferred_dataset is None and len(verkot) == 1 and verkot[0].source == DOMAIN_OTBR \
                and not await _muita_verkkoja(hass, verkot[0].extended_pan_id) and varasto.preferred_dataset is None:
            varasto.preferred_dataset = verkot[0].id
        return varasto.preferred_dataset is not None
    except Exception as e:  # noqa: BLE001  valinnan voi tehdä myös HA:n Thread-sivulla
        _LOGGER.warning("Klevra: ensisijaista Thread-verkkoa ei saatu valittua: %s", type(e).__name__)
        return False


async def kaytossa(hass, asiakas=None):
    """{(ip, portti): nopeus}: verkkoradio, johon käynnissä oleva OTBR on kiinni. Koe siihen katkaisisi Thread-verkon.
    🔴 Jos OTBR on otettu käyttöön eikä sen radiota saada selville, ThreadVirhe: epäselvässä ei kosketa mihinkään."""
    from . import kauppa

    if "hassio" not in set(getattr(getattr(hass, "config", None), "components", set()) or set()):
        return {}
    try:
        c = asiakas or kauppa.asiakas(hass)
        if not _a(await c.store.addon_info(SOVELLUS_OTBR), "installed"):
            return {}
        info = await c.addons.addon_info(SOVELLUS_OTBR)
    except Exception as e:  # noqa: BLE001
        if hass.config_entries.async_entries(DOMAIN_OTBR):
            raise ThreadVirhe("thread_tila_ei_selvilla") from e
        return {}
    asetukset = dict(_a(info, "options") or {})
    ip, _, portti = str(asetukset.get("network_device") or "").rpartition(":")
    if not _kaynnissa(info) or not portti.isdigit():
        return {}
    try:
        ip = await ratkaise_osoite(ip)
    except ThreadVirhe:
        raise ThreadVirhe("thread_tila_ei_selvilla") from None
    return {(ip, int(portti)): int(asetukset.get("baudrate") or 460800)}


async def vahti(hass, varatut, asiakas=None):
    """🔴 OTBR ei saa olla Zigbeen tai Z-Waven radiossa (`varatut` = {(ip, portti)}): SLZB palvelee yhtä asiakasta, ja koko verkko katkeaisi
    (Nikon koti 23.12.2026). OTBR:n radio on asetuksissa IP:nä, joten näin voi käydä myös, kun reititin vaihtaa laitteiden osoitteet.
    Silloin OTBR pysäytetään eikä se käynnisty itsestään. Asetuksiin ei kosketa. Palauttaa radion tai None."""
    from . import kauppa

    if not varatut:
        return None
    try:
        osuma = next((k for k in await kaytossa(hass, asiakas) if k in varatut), None)
    except ThreadVirhe:
        return None                            # ei selvillä: ei pysäytetä arvauksella
    if osuma is None:
        return None
    from aiohasupervisor.models import AddonBoot, AddonsOptions

    c = asiakas or kauppa.asiakas(hass)
    await c.addons.stop_addon(SOVELLUS_OTBR)
    try:
        await c.addons.set_addon_options(SOVELLUS_OTBR, AddonsOptions(boot=AddonBoot.MANUAL, watchdog=False))
    except Exception as e:  # noqa: BLE001  pysäytys on tärkein; vahti pysäyttää sen tarvittaessa uudelleen
        _LOGGER.warning("Klevra: OTBR:n automaattista käynnistystä ei saatu pois: %s", type(e).__name__)
    _LOGGER.warning("Klevra: OpenThread Border Router pysäytettiin, koska se käytti Zigbeen tai Z-Waven radiota")
    await hass.services.async_call("persistent_notification", "create", {
        "title": "Thread pysäytettiin", "notification_id": "klevra_thread_vaara_radio",
        "message": "OpenThread Border Router käytti Zigbee- tai Z-Wave-verkon radiota, ja verkko olisi katkennut. Klevra pysäytti sen. "
                   "Tarkista sen Network Device -asetus: siinä pitää olla Thread-radion osoite."})
    return osuma


async def _odota_integraatiot(hass, a):
    loppu = time.monotonic() + INTEGRAATIO_AIKA_S
    while True:
        otbr = bool(hass.config_entries.async_entries(DOMAIN_OTBR))
        matter = bool(hass.config_entries.async_entries(DOMAIN_MATTER))
        if otbr and matter:
            return True
        if not otbr:
            await _vahvista_loydot(hass, DOMAIN_OTBR)
        if not matter:
            await _vahvista_loydot(hass, DOMAIN_MATTER)
        if time.monotonic() >= loppu:
            return False
        a["paivitetty"] = int(time.time())
        await asyncio.sleep(ODOTUS_S)
