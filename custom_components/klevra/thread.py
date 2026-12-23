"""🧵 THREAD-RADION OHJATTU ASENNUS (E1b, Niko 18.12.2026: «tunnistaa myös tuon toisen»).

Käyttötapaus: SLZB-MR2:n EFR32 on OpenThread RCP (kartoitus `radio_kartoita` merkitsee rivin `thread: true`, E1a).
`thread_asenna {host, portti, nopeus, vahvistettu}` asentaa tarvittaessa OpenThread Border Router- ja Matter Server -sovellukset,
kirjoittaa OTBR:lle VAIN radion asetukset, käynnistää sen ja odottaa `otbr`-integraation. Tila: `thread_tila`.

Lähde asetuksille (Home 1 luki OTBR-sovelluksen lähteen 18.12.2026):
  · `network_device` = pelkkä `host:port` (EI socket://, EI tcp://): sovelluksen socat avaa sen `/tmp/ttyOTBR`-ptyksi.
  · `device` on skeemassa pakollinen → lumearvo, kirjoitetaan vain jos kenttä on tyhjä. OTBR:n ohje ehdottaa `/dev/ttyS3`:a, mutta
    Supervisor hylkää portin, jota ei ole tässä laitteistossa (apps/options.py `get_by_path`; Nikon koti 23.12.2026). Siksi
    lumearvo valitaan laitteiston omasta luettelosta ja OTBR:n valikosta. Joissain koneissa ei ole yhtään sarjaporttia (home-assistant/addons
    #3620, #4299): silloin sovellusta ei voi käyttää, ja SMLIGHTin U-malli voi toimia itse Thread-reitittimenä. `network_device` ohittaa sen (otbr-agent/run).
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
OMA_PORTTI = 8080                                                 # SLZB:n oman border routerin REST-rajapinta (SLZB-OS, U-mallit)
SOVELLUS_URL = "http://core-openthread-border-router:8081"         # Supervisorin sisäverkon osoite: sama, jonka sovellus ilmoittaa HA:lle
SOVELLUS_MATTER = "core_matter_server"
LUMELAITE = "/dev/ttyS3"
LUME = re.compile(r"/dev/tty(S|AMA)\d{1,3}")                       # tavallisimmat piirilevyn portit: ensisijaiset
USB = re.compile(r"ttyUSB|ttyACM|/serial/|usb", re.I)              # USB-portti vasta viimeisenä, ja vain jos sitä ei käytä mikään
LUME_VARALLA = (LUMELAITE, "/dev/ttyS0", "/dev/ttyS1", "/dev/ttyS2", "/dev/ttyAMA0", "/dev/ttyAMA10")
ASENNUS_AIKA_S = 900                                              # OTBR:n kuva latautuu hitaalla verkolla minuutteja
BAUDRATET = (57600, 115200, 230400, 460800, 921600, 1000000)   # OTBR config.yaml: baudrate-lista
PORTIT = (6638, 7638)
INTEGRAATIO_AIKA_S = 180
ENSISIJAINEN_AIKA_S = 40                                          # HA etsii itse muita Thread-reitittimiä 30 s
MUUT_AIKA_S = 10
ODOTUS_S = 2
NRO = {"aloitetaan": 1, "tarkistetaan": 2, "matter": 3, "otbr": 4, "asetukset": 5, "kaynnistys": 6, "odotus": 7, "valmis": 8,
       "laite_ohjelmisto": 4, "laite_radio": 4, "laite_tila": 4, "laite_reititin": 4}   # laitteen oma reititin (threadputki.py) korvaa vaiheet 4–6


class ThreadVirhe(Exception):
    """Syykoodi (str) sovellukselle."""


def _a(x, nimi, oletus=None):
    return x.get(nimi, oletus) if isinstance(x, dict) else getattr(x, nimi, oletus)


def _portin_nimet(l):
    """Kaikki tunnukset, joilla sama portti voi olla jonkun käytössä: polku, by-id ja udevin linkit."""
    linkit = str((l.get("attributes") or {}).get("DEVLINKS") or "").split()
    return {str(x) for x in (l.get("dev_path"), l.get("by_id"), *linkit) if x}


def lumeportit(laitteet, varatut=(), valikko=()):
    """Kelpaavat lumearvot paras ensin. Puhdas funktio. Mikä tahansa Supervisorin tty-laite kelpaa (piirilevyn portin nimi riippuu koneesta:
    ttyS, ttyAMA, ttyAML, ttyFIQ, ttymxc, hvc…), kunhan mikään integraatio tai sovellus ei käytä sitä. Piirilevyn portit ensin, USB viimeisenä.
    `valikko` = OTBR:n oman Device-valikon vaihtoehdot (Supervisorin skeema), jos laitteistoluetteloa ei saatu tai se on vajaa."""
    varatut = {str(v) for v in varatut if v}
    tty = [l for l in laitteet or [] if isinstance(l, dict) and l.get("subsystem") == "tty" and str(l.get("dev_path") or "").startswith("/dev/")]
    estetyt = varatut | {n for l in tty if _portin_nimet(l) & varatut for n in _portin_nimet(l)}
    tunnetut = {n for l in tty for n in _portin_nimet(l)}
    portit = {str(l["dev_path"]) for l in tty} | {str(v) for v in valikko or () if str(v).startswith("/dev/") and str(v) not in tunnetut}
    return sorted(portit - estetyt, key=lambda p: (bool(USB.search(p)), p != LUMELAITE, not LUME.fullmatch(p), "AMA" in p, len(p), p))


def _virheteksti(e):
    """Supervisorin oma selitys ilman osoitteita."""
    t = re.sub(r"\b\d{1,3}(\.\d{1,3}){3}\b", "‹osoite›", " ".join(str(e).split()))
    return t[:200] or type(e).__name__


def _aikakatkaisu(e):
    return isinstance(e, (TimeoutError, asyncio.TimeoutError, ConnectionError))


def otbr_asetukset(vanhat, host, portti, nopeus, lume=LUMELAITE, varatut=(), kaynnissa=True):
    """Puhdas: nykyiset asetukset + vain radion kentät. Heittää ThreadVirhe, jos OTBR käyttää jo toista radiota."""
    vanhat = dict(vanhat or {})
    uusi_nd = "%s:%d" % (host, int(portti))
    nyk_nd = str(vanhat.get("network_device") or "")
    nyk_dev = str(vanhat.get("device") or "")
    # 🔴 Zigbeen tai Z-Waven radioon jäänyt osoite on väärä (`varatut`): se vaihdetaan. Muuta radiota ei ylikirjoiteta.
    if nyk_nd and nyk_nd != uusi_nd and nyk_nd not in {"%s:%d" % (h, int(p)) for h, p in varatut}:
        raise ThreadVirhe("thread_otbr_toisella_radiolla")
    # Käyttäjä valitsi valikosta piirilevyn portin, mutta sovellus ei ole käynnissä: se on lumearvo, ei toinen radio (Nikon koti 23.12.2026).
    if not nyk_nd and nyk_dev and nyk_dev != LUMELAITE and (kaynnissa or USB.search(nyk_dev)):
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


async def asenna(hass, host, portti, nopeus, vahvistettu, kaytossa_portit=(), tarkista=None, asiakas=None, putki=None):
    """Käynnistää asennuksen taustalle. `tarkista(host, portti)` → (Spinel-)koe; `kaytossa_portit` = [(host, portti)] ZHA/Z-Wave.
    `putki` = threadputki.Putki: myös laitteen omat vaiheet (ohjelmisto, radio, tila)."""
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
    zt._tehtava = hass.async_create_task(_aja(hass, zt, ip, int(portti), int(nopeus), asiakas, tuple(kaytossa_portit), putki))
    return {"tila": "aloitettu", "radio": zt.asennus["radio"]}


def peru(hass):
    """Integraatio poistetaan käytöstä tai ladataan uudelleen: kesken oleva käyttöönotto ei jää kirjoittamaan laitteeseen taustalle.
    Uusi painallus jatkaa siitä, mihin se jäi."""
    zt = hass.data.get("klevra_thread")
    if zt is not None and zt._tehtava is not None and not zt._tehtava.done():
        zt._tehtava.cancel()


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
    """Supervisorin laitteet. Kirjastossa ei ole tälle kutsua, joten pyyntö menee sen yhteisen asiakkaan kautta; ei saada → None."""
    try:
        return list(((await c._client.get("hardware/info")).data or {}).get("devices") or [])
    except Exception:  # noqa: BLE001  varalla OTBR:n valikko ja LUME_VARALLA
        return None


def _valikko(info):
    """OTBR:n Device-valikon vaihtoehdot: Supervisorin oma vastaus siihen, mitkä portit kelpaavat."""
    return next((list(x.get("options") or []) for x in _a(info, "schema") or [] if isinstance(x, dict) and x.get("name") == "device"), None)


def _dev_polut(x):
    """Kaikki /dev/-polut sisäkkäisestä asetuksesta."""
    if isinstance(x, str):
        return {x} if x.startswith("/dev/") else set()
    if isinstance(x, dict) or hasattr(x, "items"):
        return {p for v in x.values() for p in _dev_polut(v)}
    return {p for v in x for p in _dev_polut(v)} if isinstance(x, (list, tuple, set)) else set()


async def _varatut_portit(hass, c):
    """Portit, joita jokin integraatio (ZHA, Z-Wave, …) tai toinen sovellus (Zigbee2MQTT, …) käyttää. None = sovelluksia ei saatu luettua."""
    ulos, kaikki = set(), True
    for e in hass.config_entries.async_entries():
        ulos |= _dev_polut(dict(getattr(e, "data", None) or {})) | _dev_polut(dict(getattr(e, "options", None) or {}))
    try:
        for x in await c.addons.list():
            slug = _a(x, "slug")
            if slug != SOVELLUS_OTBR:
                ulos |= _dev_polut(dict(_a(await c.addons.addon_info(slug), "options") or {}))
    except Exception:  # noqa: BLE001
        kaikki = False
    return ulos, kaikki


async def _kirjoita_asetukset(hass, c, info, host, portti, nopeus, varatut_radiot=()):
    """Radion asetukset. Jos Supervisor hylkää lumeportin, kokeillaan seuraavaa; muu hylkäys on virhe heti."""
    from aiohasupervisor.models import AddonBoot, AddonsOptions

    vanhat = dict(_a(info, "options") or {})
    varatut, kaikki_luettu = await _varatut_portit(hass, c)
    laitteet, valikko = await _laitteisto(c), _valikko(info)
    ehdokkaat = lumeportit(laitteet, varatut, valikko)
    if not kaikki_luettu:
        ehdokkaat = [p for p in ehdokkaat if not USB.search(p)]          # ei tiedetä, käyttääkö jokin sovellus tikkua: ei kosketa
    if laitteet is None and valikko is None:
        ehdokkaat = [p for p in LUME_VARALLA if p not in varatut]        # luetteloa ei saatu: kokeillaan tavallisimmat
    if vanhat.get("device"):
        ehdokkaat = [vanhat["device"]]         # oma arvo säilyy: lumeportilla ei ole merkitystä
    virhe = None
    for lume in ehdokkaat:
        opts = otbr_asetukset(vanhat, host, portti, nopeus, lume, varatut_radiot, _kaynnissa(info))
        try:
            await c.addons.set_addon_options(SOVELLUS_OTBR, AddonsOptions(config=opts, boot=AddonBoot.AUTO))
            return
        except Exception as e:  # noqa: BLE001
            if vanhat.get("device") or lume not in str(e):
                raise
            virhe = e
    # Määrät ja porttien nimet ilman tunnuksia: tästä näkee, puuttuuko koneelta sarjaportti vai onko jokainen varattu.
    tty = [str(l.get("name") or "") for l in laitteet or [] if isinstance(l, dict) and l.get("subsystem") == "tty"]
    selite = ("Laitteistoluetteloa ei saatu." if laitteet is None else "Laitteita %d, sarjaportteja %d%s." % (len(laitteet), len(tty), " (%s)" % ", ".join(sorted(tty)[:8]) if tty else ""))
    selite += "" if valikko is None else " OTBR:n valikossa %d porttia." % len(valikko)
    # Koneessa ei ole yhtään sarjaporttia: OTBR-sovellus ei toimi siinä lainkaan, joten ohjataan laitteen omaan border routeriin.
    ei_yhtaan = (laitteet is not None or valikko is not None) and not tty and not valikko
    raise ThreadVirhe("thread_kone_ilman_sarjaporttia" if ei_yhtaan else "thread_ei_sarjaporttia") from RuntimeError(selite + (" " + str(virhe) if virhe else ""))


async def _sovellus_valmis(hass, c, host, portti):
    """OTBR-sovellus on jo käynnissä tällä radiolla: ei kirjoiteta eikä käynnistetä uudelleen, vaikka liitos Home Assistantiin puuttuisi."""
    if not _a(await c.store.addon_info(SOVELLUS_OTBR), "installed"):
        return False
    info = await c.addons.addon_info(SOVELLUS_OTBR)
    return _kaynnissa(info) and str(dict(_a(info, "options") or {}).get("network_device") or "") == "%s:%d" % (host, int(portti))


async def _otbr_sovellus(hass, c, a, host, portti, nopeus, varatut):
    """OpenThread Border Router -sovellus tälle radiolle: asennus, asetukset ja käynnistys."""
    await _asenna_sovellus(c, SOVELLUS_OTBR)
    _merkitse(a, "asetukset")
    info = await c.addons.addon_info(SOVELLUS_OTBR)
    await _kirjoita_asetukset(hass, c, info, host, portti, nopeus, varatut)
    _merkitse(a, "kaynnistys")
    try:
        await (c.addons.restart_addon if _kaynnissa(info) else c.addons.start_addon)(SOVELLUS_OTBR)
    except Exception as e:  # noqa: BLE001
        if not _aikakatkaisu(e):
            raise                              # aikakatkaisu: käynnistys jatkuu taustalla, integraatiota odotetaan


VIRHEET = {"matter": "thread_matter_epaonnistui", "otbr": "thread_asennus_epaonnistui", "asetukset": "thread_asetukset_hylattiin",
           "kaynnistys": "thread_kaynnistys_epaonnistui"}


async def _aja(hass, zt, host, portti, nopeus, asiakas=None, varatut=(), putki=None):
    """Jokainen vaihe tarkistaa ensin, onko se jo tehty: uusi yritys jatkaa siitä, mihin edellinen jäi."""
    from . import kauppa
    from .threadputki import PutkiVirhe

    a = zt.asennus
    try:
        c = asiakas or kauppa.asiakas(hass)
        _merkitse(a, "matter")
        await _matter(hass, c)
        _merkitse(a, "otbr")
        # 🔴 Toimivaa asennusta ei pureta (Home 1 23.12.2026): jos border router on jo, sovellusta ei asenneta eikä radion tilaan kosketa.
        if muu_otbr(hass):
            a["otbr"] = "valmis"
        elif await _sovellus_valmis(hass, c, host, portti):
            a["otbr"] = "sovellus"
            await _liita_sovellus(hass)
        elif (url := await oma_otbr(hass, host)) is not None:
            a["otbr"] = "laite"
            await _liita_oma(hass, url)
        elif putki is not None and (url := await putki.aja(a, _merkitse)) is not None:
            a["otbr"] = "laite"
            a["radio"] = "%s:%d" % (putki.ip, int(portti))
            await _liita_oma(hass, url)
            if putki.muista is not None:
                await putki.muista()
        else:
            if putki is not None:
                host, nopeus = putki.ip, putki.nopeus or nopeus
                _merkitse(a, "otbr")
            await _otbr_sovellus(hass, c, a, host, portti, nopeus, varatut)
        _merkitse(a, "odotus")
        if not await _odota_integraatiot(hass, a):
            a["huomio"] = "thread_ei_valmis"
        else:
            a["ensisijainen"] = await _ensisijainen(hass)
        _merkitse(a, "valmis")
    except (ThreadVirhe, PutkiVirhe, kauppa.KauppaVirhe) as e:
        a["virhe"] = str(e)
        if e.__cause__ is not None:
            a["virhe_teksti"] = _virheteksti(e.__cause__)
    except Exception as e:  # noqa: BLE001  syy jää näkyviin, ei hiljaista pysähtymistä
        a["virhe"] = VIRHEET.get(a["vaihe"], "thread_virhe")
        a["virhe_teksti"] = _virheteksti(e)
    except asyncio.CancelledError:
        a["virhe"] = "thread_virhe"            # peruttu: ei jää näyttämään käynnissä olevalta
        raise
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


async def _otbr_lue(hass, url, polku):
    """Border routerin REST-luku. Ei vastausta → None."""
    try:
        from homeassistant.helpers.aiohttp_client import async_get_clientsession

        async with asyncio.timeout(4):
            async with async_get_clientsession(hass).get(url + polku, allow_redirects=False) as r:
                return str(await r.json(content_type=None)) if r.status == 200 else None
    except Exception:  # noqa: BLE001  ei vastausta = laitteella ei ole omaa border routeria käynnissä
        return None


async def oma_otbr_tunnus(hass, ip):
    """Laitteen oman border routerin pysyvä tunnus (REST `/node/ba-id`) tai None. Vain luku ja vain kotiverkon osoite."""
    t = await _otbr_lue(hass, "http://%s:%d" % (ip, OMA_PORTTI), "/node/ba-id") if _ip(ip) else None
    return t.lower() if t and re.fullmatch(r"[0-9A-Fa-f]{32}", t) else None


async def oma_otbr(hass, ip):
    """Vastaako laitteen oma border router? Palauttaa osoitteen tai None."""
    return "http://%s:%d" % (ip, OMA_PORTTI) if await oma_otbr_tunnus(hass, ip) else None


async def otbr_rooli(hass, url):
    """Border routerin rooli Thread-verkossa: «leader», «router», «child», «detached», «disabled» tai None."""
    return (await _otbr_lue(hass, url, "/node/state") or "").lower() or None


def muu_otbr(hass):
    """Onko Home Assistantissa jo border router, joka ei ole Klevran asentama sovellus (laitteen oma tai käyttäjän lisäämä)? Siihen ei kosketa."""
    from urllib.parse import urlsplit

    for e in hass.config_entries.async_entries(DOMAIN_OTBR):
        host = urlsplit(str((getattr(e, "data", None) or {}).get("url") or "")).hostname
        if host and "openthread-border-router" not in host and host not in ("127.0.0.1", "localhost"):
            return True
    return False


async def _liita_oma(hass, url):
    """Laitteen oma border router Home Assistantiin (sama kuin Lisää integraatio → OpenThread Border Router). HA asettaa sille verkon."""
    t = await hass.config_entries.flow.async_init(DOMAIN_OTBR, context={"source": "user"}, data={"url": url})
    virheet = dict(t.get("errors") or {})
    if str(getattr(t.get("type"), "value", t.get("type"))) != "create_entry" and virheet.get("base") != "already_configured":
        if t.get("flow_id"):
            hass.config_entries.flow.async_abort(t["flow_id"])
        raise ThreadVirhe("thread_oma_otbr_ei_liity") from RuntimeError(str(virheet.get("base") or t.get("reason") or "tuntematon"))


async def _liita_sovellus(hass):
    """Käynnissä oleva OTBR-sovellus Home Assistantiin, jos liitos puuttuu: ensin HA:n oma löytö, sitten sovelluksen osoite.
    Epäonnistuminen ei kaada: `huomio` kertoo sen, eikä toimivaa Thread-verkkoa käynnistetä uudelleen."""
    if hass.config_entries.async_entries(DOMAIN_OTBR):
        return
    await _vahvista_loydot(hass, DOMAIN_OTBR)
    if hass.config_entries.async_entries(DOMAIN_OTBR):
        return
    try:
        await _liita_oma(hass, SOVELLUS_URL)
    except Exception as e:  # noqa: BLE001  näkyy huomiona «thread_ei_valmis»
        _LOGGER.warning("Klevra: OTBR-sovellusta ei saatu liitettyä: %s", type(e).__name__)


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
