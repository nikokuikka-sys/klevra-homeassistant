"""📡 Z-WAVE (1.31.0, HALLINTA_VERSIO 20). [Niko 15.12.2026: «Haluan laajentaa myös zwave lisätään tuki myös sille»]

Sama kulku kuin Home Assistantin omassa Z-Wave JS -näkymässä, mutta Klevran sovelluksesta:

  1. `zwave_tila`     tikku, Z-Wave JS -sovellus, ohjain ja meneillään oleva liitos yhdellä luvulla.
  2. `zwave_asenna`   valittu USB-tikku → HA:n oma Z-Wave JS -lisäys «suositeltu» (sovellus asennetaan,
                      uusi verkko, alue Eurooppa). Ajetaan taustalla, koska asennus kestää minuutteja;
                      eteneminen näkyy `zwave_tila`:ssa.
  3. `zwave_liitos`   tapa «lisaa» (inclusion) tai «poista» (exclusion). Lisäyksessä valinnainen QR-koodi
                      (S2 ilman PIN-koodia). Ilman QR:ää S2-laite kysyy PIN-koodin → `zwave_pin`.
  4. `zwave_pin`      laitteen tarran viisi ensimmäistä numeroa (DSK:n alku).
  5. `zwave_lopeta`   lopettaa lisäyksen tai poiston.

🔴 PIN EI JÄÄ MIHINKÄÄN. Se välitetään ohjaimelle ja unohdetaan: ei tilaan, ei lokiin, ei paluuarvoon.
🔴 POISTO (exclusion) POISTAA LAITTEEN, JOKA PAINETAAN POISTOTILAAN, myös toisen keskuksen (Homey) laitteen.
   Siksi se alkaa vain käyttäjän napista eikä koskaan itsestään, ja pysähtyy ajastimella.
🔴 TIKKU VALITAAN HA:N OMASTA LUETTELOSTA. Vapaata polkua ei hyväksytä, eikä Zigbeen käyttämää porttia tarjota.
"""
from __future__ import annotations

import asyncio
import re
import time

DOMAIN_ZWAVE = "zwave_js"
SOVELLUS = "core_zwave_js"
ALUE = "Europe"                 # Suomi: 868,4 MHz
LIITOS_AIKA_S = 240             # sama kuin Z-Wave-standardin käyttäjän toiminnan aikaraja
ASENNUS_AIKA_S = 900
ODOTUS_S = 2                    # asennuksen etenemisen tarkistusväli
_PIN = re.compile(r"^\d{5}$")
_QR = re.compile(r"^90\d{50,250}$")
# Nimestä päätelty arvaus, vain järjestykseen ja korostukseen; käyttäjä valitsee aina itse.
_TIKKU_SANAT = ("z-wave", "zwave", "z_wave", "zst", "z-stick", "zooz", "aeotec", "zwa-2", "zwa2", "homeseer",
                "0658:0200", "nortek", "800 series", "700 series")


class ZwaveVirhe(Exception):
    """Syykoodi käyttäjälle (HaSyyt-avain)."""


def kelpo_pin(pin):
    p = str(pin or "").strip()
    return p if _PIN.match(p) else None


def kelpo_qr(koodi):
    q = re.sub(r"\s", "", str(koodi or ""))
    return q if _QR.match(q) else None


def verkkoradio(polku):
    """1.32.0: verkkoon kytketty Z-Wave-radio (esim. SMLIGHT SLZB-MRW10U). Vain `tcp://` + kotiverkon osoite tai
    .local-nimi + portti 1–65535. Julkista osoitetta ei hyväksytä: radio on kotona. Palauttaa normalisoidun polun tai None."""
    import ipaddress

    m = re.fullmatch(r"tcp://([A-Za-z0-9.-]{1,80}):(\d{1,5})", str(polku or "").strip())
    if not m:
        return None
    host, portti = m.group(1), int(m.group(2))
    if not 1 <= portti <= 65535:
        return None
    try:
        ip = ipaddress.ip_address(host)
        if not ip.is_private or ip.is_unspecified or ip.is_loopback:
            return None
    except ValueError:
        if not re.fullmatch(r"[A-Za-z0-9-]{1,63}(\.[A-Za-z0-9-]{1,63})*\.local", host):
            return None
    return "tcp://%s:%d" % (host, portti)


async def _portti_auki(host, portti, aika=3.0):
    try:
        _l, k = await asyncio.wait_for(asyncio.open_connection(host, portti), aika)
    except Exception:  # noqa: BLE001  kiinni tai ei vastaa
        return False
    k.close()
    return True


def tikku_todennakoinen(polku, kuvaus):
    s = (str(polku or "") + " " + str(kuvaus or "")).lower()
    return any(x in s for x in _TIKKU_SANAT)


class ZwaveTila:
    """Muistissa oleva tila: asennus ja liitos. Ei tallenneta levylle (uudelleenkäynnistys = alusta)."""

    def __init__(self):
        self.asennus = None   # {"vaihe", "virhe", "alkoi"}
        self.liitos = None    # {"tapa", "vaihe", "solmu", "dsk", "turvallinen", "alkoi", "virhe"}
        self._unsubs = []
        self._ajastin = None
        self._asennustehtava = None

    def julkinen(self):
        l = dict(self.liitos) if self.liitos else None
        if l and l.get("vaihe") != "pin":
            l.pop("dsk", None)
        return {"asennus": dict(self.asennus) if self.asennus else None, "liitos": l}

    def irrota(self):
        for u in self._unsubs:
            try:
                u()
            except Exception:  # noqa: BLE001  kuuntelija voi olla jo poissa
                pass
        self._unsubs = []
        if self._ajastin is not None:
            try:
                self._ajastin.cancel()
            except Exception:  # noqa: BLE001
                pass
            self._ajastin = None


def tila_olio(hass):
    t = hass.data.get("klevra_zwave")
    if t is None:
        t = hass.data["klevra_zwave"] = ZwaveTila()
    return t


# ── Home Assistantin osat (eristetty, jotta testit voivat korvata) ────────────

def _merkinta(hass):
    e = hass.config_entries.async_entries(DOMAIN_ZWAVE)
    return e[0] if e else None


def _ohjain(hass):
    """Ladatun Z-Wave JS -merkinnän ohjain, tai ZwaveVirhe."""
    e = _merkinta(hass)
    if e is None:
        raise ZwaveVirhe("zwave_ei_kaytossa")
    client = None
    rd = getattr(e, "runtime_data", None)
    if rd is not None:
        client = getattr(rd, "client", None)
    if client is None:
        vanha = ((hass.data.get(DOMAIN_ZWAVE) or {}).get(e.entry_id) or {})
        client = vanha.get("client") if isinstance(vanha, dict) else None
    driver = getattr(client, "driver", None)
    if driver is None:
        raise ZwaveVirhe("zwave_ei_valmis")
    return driver.controller


async def _usb_portit(hass):
    from homeassistant.components.zwave_js.config_flow import async_get_usb_ports

    return dict(await async_get_usb_ports(hass))


def _sovellushallinta(hass):
    from homeassistant.components.hassio import AddonManager
    import logging

    return AddonManager(hass, logging.getLogger(__name__), "Z-Wave JS", SOVELLUS)


def _strategia(nimi):
    from zwave_js_server.const import InclusionStrategy

    return getattr(InclusionStrategy, nimi)


def _arvo(x):
    return getattr(x, "value", x)


# ── Tila ─────────────────────────────────────────────────────────────────────

async def tila(hass, zha_polut=()):
    zt = tila_olio(hass)
    e = _merkinta(hass)
    ulos = {"kaytossa": e is not None, "valmis": False, "sovellus": None, "tikut": [], "ohjain": None}
    if e is not None:
        ulos["valmis"] = str(_arvo(getattr(e, "state", ""))).lower() in ("loaded", "configentrystate.loaded")
    if "hassio" in set(getattr(hass.config, "components", set()) or set()):
        try:
            info = await _sovellushallinta(hass).async_get_addon_info()
            ulos["sovellus"] = str(_arvo(info.state))
        except Exception:  # noqa: BLE001  tieto on lisä; tila ei kaadu siihen
            ulos["sovellus"] = "tuntematon"
    try:
        portit = await _usb_portit(hass)
    except Exception:  # noqa: BLE001
        portit = {}
    zha = {str(p) for p in zha_polut}
    tikut = [{"polku": p, "kuvaus": str(k)[:120], "todennakoinen": tikku_todennakoinen(p, k)}
             for p, k in portit.items() if p not in zha]
    tikut.sort(key=lambda t: (not t["todennakoinen"], t["polku"]))
    ulos["tikut"] = tikut[:10]
    try:
        c = _ohjain(hass)
        ulos["ohjain"] = {"solmuja": len(getattr(c, "nodes", {}) or {}),
                          "liitostila": str(_arvo(getattr(c, "inclusion_state", "")))[:30],
                          "home_id": getattr(c, "home_id", None)}
        ulos["valmis"] = True
    except ZwaveVirhe:
        pass
    ulos.update(zt.julkinen())
    if zt.liitos and zt.liitos.get("solmu") and ulos["ohjain"] and ulos["ohjain"].get("home_id"):
        lid = _laite_solmulle(hass, ulos["ohjain"]["home_id"], zt.liitos["solmu"])
        if lid:
            ulos["liitos"]["laite_id"] = lid
    return ulos


def _laite_solmulle(hass, home_id, solmu):
    """HA:n laitetunnus solmulle (sama tunniste kuin zwave_js:n laiterekisterissä), tai None."""
    from homeassistant.helpers import device_registry

    d = device_registry.async_get(hass).async_get_device(identifiers={(DOMAIN_ZWAVE, "%s-%s" % (home_id, solmu))})
    return d.id if d is not None else None


# ── Asennus: HA:n oma Z-Wave JS -lisäys «suositeltu» ──────────────────────────

async def asenna(hass, polku):
    zt = tila_olio(hass)
    if _merkinta(hass) is not None:
        return {"tila": "valmiina"}
    if zt._asennustehtava is not None and not zt._asennustehtava.done():
        return {"tila": "kaynnissa"}
    if "hassio" not in set(getattr(hass.config, "components", set()) or set()):
        raise ZwaveVirhe("ei_supervisoria")
    verkko = verkkoradio(polku)
    if verkko:
        # 🔴 Radio tarkistetaan ennen asennusta: väärä osoite jättäisi Z-Wave JS -sovelluksen käynnistymättä.
        host, portti = verkko[len("tcp://"):].rsplit(":", 1)
        if not await _portti_auki(host, int(portti)):
            raise ZwaveVirhe("zwave_verkkoradio_ei_vastaa")
        polku = verkko
    elif str(polku or "").startswith("tcp://"):
        raise ZwaveVirhe("zwave_verkkoradio_ei_kelpaa")
    else:
        portit = await _usb_portit(hass)
        polku = str(polku or "")
        if polku not in portit:
            raise ZwaveVirhe("zwave_tikkua_ei_loydy")
    zt.asennus = {"vaihe": "aloitetaan", "virhe": None, "alkoi": int(time.time()), "polku": polku}
    zt._asennustehtava = hass.async_create_task(_aja_asennus(hass, zt, polku))
    return {"tila": "aloitettu", "polku": polku}


def _kentat(tulos):
    skeema = tulos.get("data_schema")
    kentat = []
    for k in list(getattr(skeema, "schema", {}) or {}):
        kentat.append(str(getattr(k, "schema", k)))
    return kentat


async def _aja_asennus(hass, zt, polku):
    hallinta = hass.config_entries.flow
    fid = None
    try:
        tulos = await hallinta.async_init(DOMAIN_ZWAVE, context={"source": "user"})
        loppu = time.monotonic() + ASENNUS_AIKA_S
        while time.monotonic() < loppu:
            laji = str(_arvo(tulos.get("type")))
            vaihe = tulos.get("step_id")
            zt.asennus["vaihe"] = str(vaihe or laji)[:40]
            if laji == "create_entry":
                zt.asennus["vaihe"] = "valmis"
                return
            if laji == "abort":
                raise ZwaveVirhe("zwave_" + str(tulos.get("reason") or "keskeytyi")[:40])
            fid = tulos["flow_id"]
            if laji in ("progress", "show_progress"):
                await asyncio.sleep(ODOTUS_S)
                tulos = await hallinta.async_configure(fid)
            elif laji in ("progress_done", "show_progress_done"):
                tulos = await hallinta.async_configure(fid)
            elif laji == "menu":
                valinnat = list(tulos.get("menu_options") or [])
                if "intent_recommended" not in valinnat:
                    raise ZwaveVirhe("zwave_tuntematon_vaihe")
                tulos = await hallinta.async_configure(fid, {"next_step_id": "intent_recommended"})
            elif laji == "form":
                if tulos.get("errors"):
                    raise ZwaveVirhe("zwave_" + str(next(iter(tulos["errors"].values())))[:40])
                kentat = _kentat(tulos)
                if vaihe in ("configure_addon_user", "choose_serial_port") or "usb_path" in kentat:
                    # Verkkoradio menee HA:n omaan `socket_path`-kenttään (sama kuin HA:n näkymässä «Socket»).
                    syote = {"socket_path": polku} if polku.startswith("tcp://") else {"usb_path": polku}
                    tulos = await hallinta.async_configure(fid, syote)
                elif vaihe == "rf_region" or "rf_region" in kentat:
                    tulos = await hallinta.async_configure(fid, {"rf_region": ALUE})
                elif vaihe == "on_supervisor" or "use_addon" in kentat:
                    tulos = await hallinta.async_configure(fid, {"use_addon": True})
                elif vaihe == "network_type" or "network_type" in kentat:
                    # 🔴 Aina uusi verkko: olemassa olevan verkon avaimia ei ole, eikä niitä kysytä.
                    tulos = await hallinta.async_configure(fid, {"network_type": "new"})
                elif not kentat:
                    tulos = await hallinta.async_configure(fid, {})
                else:
                    raise ZwaveVirhe("zwave_tuntematon_vaihe")
            else:
                raise ZwaveVirhe("zwave_tuntematon_vaihe")
        raise ZwaveVirhe("zwave_asennus_aikakatkaisu")
    except ZwaveVirhe as e:
        zt.asennus.update(vaihe="epaonnistui", virhe=str(e))
    except Exception as e:  # noqa: BLE001  syy käyttäjälle, ei nielaista
        zt.asennus.update(vaihe="epaonnistui", virhe="virhe", viesti=str(e)[:200])
    if fid:
        try:
            hallinta.async_abort(fid)
        except Exception:  # noqa: BLE001  flow voi olla jo päättynyt
            pass


# ── Liitos: lisäys ja poisto ─────────────────────────────────────────────────

def _aseta(zt, **kentat):
    if zt.liitos is not None:
        zt.liitos.update(kentat)


async def liitos(hass, tapa, qr=None):
    zt = tila_olio(hass)
    c = _ohjain(hass)
    if tapa not in ("lisaa", "poista"):
        raise ZwaveVirhe("zwave_tapa_ei_kelpaa")
    # IDLE (0) tai SMART_START (4, kuuntelee esiliitettyjä laitteita) = vapaa. Muut: lisäys/poisto/kiire jo käynnissä.
    if str(_arvo(getattr(c, "inclusion_state", 0))) not in ("0", "4"):
        raise ZwaveVirhe("zwave_kiireinen")
    provisio = None
    if qr is not None and qr != "":
        provisio = kelpo_qr(qr)
        if provisio is None or tapa != "lisaa":
            raise ZwaveVirhe("zwave_qr_ei_kelpaa")
    zt.irrota()
    zt.liitos = {"tapa": tapa, "vaihe": "aloitetaan", "solmu": None, "turvallinen": None,
                 "alkoi": int(time.time()), "virhe": None, "qr": provisio is not None}

    def tapahtuma(nimi):
        def cb(ev):
            _kasittele(hass, zt, c, nimi, ev or {})
        return cb

    nimet = (("inclusion started", "inclusion failed", "inclusion stopped", "node found", "node added",
              "grant security classes", "validate dsk and enter pin") if tapa == "lisaa" else
             ("exclusion started", "exclusion failed", "exclusion stopped", "node removed"))
    for n in nimet:
        zt._unsubs.append(c.on(n, tapahtuma(n)))
    try:
        if tapa == "lisaa":
            if provisio:
                ok = await c.async_begin_inclusion(_strategia("SECURITY_S2"), provisioning=provisio)
            else:
                ok = await c.async_begin_inclusion(_strategia("DEFAULT"))
        else:
            ok = await c.async_begin_exclusion()
    except Exception:
        zt.irrota()
        zt.liitos = None
        raise
    if not ok:
        zt.irrota()
        zt.liitos = None
        raise ZwaveVirhe("zwave_kiireinen")
    if zt.liitos["vaihe"] == "aloitetaan":
        zt.liitos["vaihe"] = "odottaa"
    zt._ajastin = hass.loop.call_later(LIITOS_AIKA_S, lambda: hass.async_create_task(_aikaraja(hass, zt, c)))
    return {"tapa": tapa, "kaynnissa": True, "auki_s": LIITOS_AIKA_S}


async def _aikaraja(hass, zt, c):
    if zt.liitos and zt.liitos.get("vaihe") in ("odottaa", "aloitetaan", "pin"):
        await _pysayta(zt, c)
        _aseta(zt, vaihe="aikaraja")
        zt.irrota()


def _kasittele(hass, zt, c, nimi, ev):
    if zt.liitos is None:
        return
    if nimi in ("inclusion started", "exclusion started"):
        if zt.liitos["vaihe"] in ("aloitetaan",):
            _aseta(zt, vaihe="odottaa")
    elif nimi == "node found":
        n = ev.get("node") or {}
        _aseta(zt, vaihe="loytyi", solmu=n.get("nodeId") if isinstance(n, dict) else getattr(n, "node_id", None))
    elif nimi == "grant security classes":
        # 🔴 Myönnetään laitteen pyytämät luokat sellaisinaan (kuten HA:n näkymän oletus). PIN kysytään erikseen.
        pyynto = ev.get("requested_grant")
        _aseta(zt, vaihe="turvaluokat")
        if pyynto is not None:
            hass.async_create_task(c.async_grant_security_classes(pyynto))
    elif nimi == "validate dsk and enter pin":
        _aseta(zt, vaihe="pin", dsk=str(ev.get("dsk") or "")[:60])
    elif nimi == "node added":
        node = ev.get("node")
        tulos = ev.get("result") or {}
        _aseta(zt, vaihe="haastattelu", solmu=getattr(node, "node_id", zt.liitos.get("solmu")),
               turvallinen=not bool(tulos.get("lowSecurity")), dsk=None)
        if node is not None and hasattr(node, "on"):
            zt._unsubs.append(node.on("interview completed", lambda _e: _aseta(zt, vaihe="valmis")))
            zt._unsubs.append(node.on("interview failed", lambda _e: _aseta(zt, vaihe="valmis_osittain")))
            if getattr(node, "ready", False):
                _aseta(zt, vaihe="valmis")
    elif nimi == "node removed":
        node = ev.get("node")
        _aseta(zt, vaihe="poistettu", solmu=getattr(node, "node_id", None))
    elif nimi in ("inclusion failed", "exclusion failed"):
        _aseta(zt, vaihe="epaonnistui", virhe="zwave_liitos_epaonnistui")
    elif nimi in ("inclusion stopped", "exclusion stopped"):
        if zt.liitos["vaihe"] in ("aloitetaan", "odottaa"):
            _aseta(zt, vaihe="pysaytetty")


async def pin(hass, arvo):
    zt = tila_olio(hass)
    p = kelpo_pin(arvo)
    if p is None:
        raise ZwaveVirhe("zwave_pin_ei_kelpaa")
    if not zt.liitos or zt.liitos.get("vaihe") != "pin":
        raise ZwaveVirhe("zwave_pin_ei_odoteta")
    c = _ohjain(hass)
    await c.async_validate_dsk_and_enter_pin(p)
    _aseta(zt, vaihe="vahvistetaan", dsk=None)
    return {"vastaanotettu": True}


async def _pysayta(zt, c):
    try:
        if zt.liitos and zt.liitos.get("tapa") == "poista":
            await c.async_stop_exclusion()
        else:
            await c.async_stop_inclusion()
    except Exception:  # noqa: BLE001  ohjain voi olla jo pysähtynyt
        pass


async def lopeta(hass):
    zt = tila_olio(hass)
    c = _ohjain(hass)
    if not zt.liitos:
        return {"lopetettu": False}
    await _pysayta(zt, c)
    if zt.liitos.get("vaihe") in ("aloitetaan", "odottaa", "pin", "turvaluokat", "loytyi"):
        _aseta(zt, vaihe="pysaytetty", dsk=None)
    zt.irrota()
    return {"lopetettu": True}
