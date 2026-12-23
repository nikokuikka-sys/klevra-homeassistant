"""🧵 THREAD-RADION OHJATTU ASENNUS (E1b, Niko 18.12.2026: «tunnistaa myös tuon toisen»).

Käyttötapaus: SLZB-MR2:n EFR32 on OpenThread RCP (kartoitus `radio_kartoita` merkitsee rivin `thread: true`, E1a).
`thread_asenna {host, portti, nopeus, vahvistettu}` asentaa tarvittaessa OpenThread Border Router- ja Matter Server -sovellukset,
kirjoittaa OTBR:lle VAIN radion asetukset, käynnistää sen ja odottaa `otbr`-integraation. Tila: `thread_tila`.

Lähde asetuksille (Home 1 luki OTBR-sovelluksen lähteen 18.12.2026):
  · `network_device` = pelkkä `host:port` (EI socket://, EI tcp://): sovelluksen socat avaa sen `/tmp/ttyOTBR`-ptyksi.
  · `device` on skeemassa pakollinen → lumearvo `/dev/ttyS3` (DOCS), kirjoitetaan vain jos kenttä on tyhjä.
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
import time

DOMAIN_OTBR = "otbr"
DOMAIN_MATTER = "matter"
SOVELLUS_OTBR = "core_openthread_border_router"
SOVELLUS_MATTER = "core_matter_server"
LUMELAITE = "/dev/ttyS3"
BAUDRATET = (57600, 115200, 230400, 460800, 921600, 1000000)   # OTBR config.yaml: baudrate-lista
PORTIT = (6638, 7638)
INTEGRAATIO_AIKA_S = 180
ODOTUS_S = 2
NRO = {"aloitetaan": 1, "tarkistetaan": 2, "matter": 3, "otbr": 4, "asetukset": 5, "kaynnistys": 6, "odotus": 7, "valmis": 8}


class ThreadVirhe(Exception):
    """Syykoodi (str) sovellukselle."""


def _a(x, nimi, oletus=None):
    return x.get(nimi, oletus) if isinstance(x, dict) else getattr(x, nimi, oletus)


def otbr_asetukset(vanhat, host, portti, nopeus):
    """Puhdas: nykyiset asetukset + vain radion kentät. Heittää ThreadVirhe, jos OTBR käyttää jo toista radiota."""
    vanhat = dict(vanhat or {})
    uusi_nd = "%s:%d" % (host, int(portti))
    nyk_nd = str(vanhat.get("network_device") or "")
    nyk_dev = str(vanhat.get("device") or "")
    if nyk_nd and nyk_nd != uusi_nd:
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
        uusi["device"] = LUMELAITE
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
    zt._tehtava = hass.async_create_task(_aja(hass, zt, ip, int(portti), int(nopeus), asiakas))
    return {"tila": "aloitettu", "radio": zt.asennus["radio"]}


async def _asenna_sovellus(c, slug):
    """Asentaa sovelluksen (jos puuttuu) käynnistämättä. Suosittelemattomia ei asenneta: vain nämä kaksi sluggia."""
    s = await c.store.addon_info(slug)
    if not _a(s, "installed"):
        await c.store.install_addon(slug)


async def _aja(hass, zt, host, portti, nopeus, asiakas=None):
    from . import kauppa

    a = zt.asennus
    try:
        c = asiakas or kauppa.asiakas(hass)
        _merkitse(a, "matter")
        await kauppa.asenna(hass, {"slug": SOVELLUS_MATTER, "vahvistettu": True}, c)
        _merkitse(a, "otbr")
        await _asenna_sovellus(c, SOVELLUS_OTBR)
        _merkitse(a, "asetukset")
        info = await c.addons.addon_info(SOVELLUS_OTBR)
        opts = otbr_asetukset(_a(info, "options") or {}, host, portti, nopeus)
        from aiohasupervisor.models import AddonBoot, AddonsOptions

        await c.addons.set_addon_options(SOVELLUS_OTBR, AddonsOptions(options=opts, boot=AddonBoot.AUTO))
        _merkitse(a, "kaynnistys")
        if str(_a(info, "state") or "").endswith("started"):
            await c.addons.restart_addon(SOVELLUS_OTBR)
        else:
            await c.addons.start_addon(SOVELLUS_OTBR)
        _merkitse(a, "odotus")
        if not await _odota_integraatiot(hass, a):
            a["huomio"] = "thread_ei_valmis"
        _merkitse(a, "valmis")
    except ThreadVirhe as e:
        a["virhe"] = str(e)
    except Exception as e:  # noqa: BLE001  syy jää näkyviin, ei hiljaista pysähtymistä
        a["virhe"] = "thread_" + (type(e).__name__.lower()[:40] or "virhe")
    finally:
        a["paivitetty"] = int(time.time())


async def _vahvista_loydot(hass, domain):
    """HA:n hassio-löytö (otbr, matter) odottaa vahvistusta: kuitataan kerran tyhjällä syötteellä. Epäonnistuminen ei kaada."""
    try:
        for f in list(hass.config_entries.flow.async_progress_by_handler(domain)):
            await hass.config_entries.flow.async_configure(f["flow_id"], {})
    except Exception:  # noqa: BLE001  jäävä löytö näkyy HA:n omassa listassa; `huomio` kertoo
        pass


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
