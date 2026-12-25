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
  6. `zwave_vaihda_radio` (Niko 16.12.2026: «Lisäätkö myös Z-Wave-osioon Zigbee-siirrossa opitut asiat»)
                      verkko vanhalta radiolta uudelle HA:n omalla reconfigure-kululla («Migrate controller»):
                      ohjaimen NVM-varmuuskopio vanhalta → vanha irti → uusi radio Z-Wave JS -sovellukseen →
                      varmuuskopion palautus uudelle. Taustalla; eteneminen `zwave_tila` → `vaihto`.

ETENEMINEN (asennus ja vaihto): `vaihe` (HA:n vaihe sellaisenaan), `nro` (sovelluksen vaiheluettelon kohta),
`alkoi` ja `paivitetty` (viimeisin muutos tai tarkistus, unix-sekunteina). Sovellus näyttää kuluneen ajan ja
hiljaisuuden; jokainen epäonnistuminen jättää syykoodin (`virhe`), ei hiljaista pysähtymistä.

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
VERKKO_AIKA_S = 180             # merkinnän luonnin jälkeen: odotetaan, että ohjain vastaa (verkko luotu)
VAIHTO_AIKA_S = 1800            # radion vaihto: varmuuskopio + käynnistys + palautus voi kestää kymmeniä minuutteja

# Sovelluksen vaiheluettelo, asennus: 1 radio vastaa → 2 Z-Wave JS -sovelluksen asennus → 3 sovelluksen käynnistys
# → 4 verkon luonti (EU 868,4 MHz) → 5 valmis. Radio on tarkistettu ennen kuin asennus alkaa, joten alku on kohta 2.
ASENNUS_NRO = {
    "aloitetaan": 2, "installation_type": 2, "intent_recommended": 2, "on_supervisor": 2, "install_addon": 2,
    "configure_addon": 2, "configure_addon_user": 2, "choose_serial_port": 2, "network_type": 2,
    "configure_security_keys": 2, "rf_region": 2,
    "start_addon": 3, "finish_addon_setup": 3, "finish_addon_setup_user": 3,
    "verkko": 4, "valmis": 5,
}
# Vaihto: 1 varmuuskopio vanhalta → 2 vanha irti → 3 uusi radio käyttöön → 4 palautus uudelle → 5 valmis.
VAIHTO_NRO = {
    "aloitetaan": 1, "reconfigure": 1, "intent_migrate": 1, "backup_nvm": 1,
    "instruct_unplug": 2, "choose_serial_port": 3, "rf_region": 3, "start_addon": 3, "finish_addon_setup": 3,
    "finish_addon_setup_migrate": 4, "restore_nvm": 4, "restore_failed": 4, "migration_done": 5, "valmis": 5,
}
# HA:n keskeytyssyyt → Klevran syykoodit. Vanha radio, joka ei vastaa, on yleisin: silloin varmuuskopiota ei saada.
VAIHTO_SYYT = {
    "config_entry_not_loaded": "zwave_vanha_ei_vastaa",
    "backup_failed": "zwave_varmuuskopio_epaonnistui",
    "addon_start_failed": "zwave_uusi_ei_kaynnisty",
    "migration_low_sdk_version": "zwave_vanha_liian_vanha",
    "addon_required": "zwave_sovellus_vaaditaan",
    "already_in_progress": "zwave_kiireinen",
}
# 📻 Z-Wave JS:n RFRegion → nimi (korjausehdotus klevra-home #377: väärä alue = laitteita ei löydy koskaan).
# Suomessa käyvät Eurooppa (0), Eurooppa Long Range (11) ja oletus (255 = EU).
ALUEET = {0: "Europe", 1: "USA", 2: "Australia/New Zealand", 3: "Hong Kong", 5: "India", 6: "Israel", 7: "Russia",
          8: "China", 9: "USA (Long Range)", 10: "USA (Long Range, backup)", 11: "Europe (Long Range)", 32: "Japan",
          33: "Korea", 254: "Unknown", 255: "Default (EU)"}
ALUEET_EU = {0, 11, 255}
# ControllerStatus: 0 valmis, 1 ei vastaa (radio/moduuli ei vastaa), 2 jumissa (radiohäiriö).
OHJAIN_TILAT = {0: "valmis", 1: "ei_vastaa", 2: "jumissa"}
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
        self.asennus = None   # {"vaihe", "nro", "virhe", "alkoi", "paivitetty", "polku"}
        self.vaihto = None    # {"vaihe", "nro", "virhe", "alkoi", "paivitetty", "polku", "vanha", "varmuuskopio"}
        self._vaihtotehtava = None
        self.liitos = None    # {"tapa", "vaihe", "solmu", "dsk", "turvallinen", "alkoi", "virhe"}
        self._unsubs = []
        self._ajastin = None
        self._asennustehtava = None

    def julkinen(self):
        l = dict(self.liitos) if self.liitos else None
        if l and l.get("vaihe") != "pin":
            l.pop("dsk", None)
        return {"asennus": dict(self.asennus) if self.asennus else None, "liitos": l,
                "vaihto": dict(self.vaihto) if self.vaihto else None}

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
    # 🛠 1.106.1: moduulin tuonti on estävä kutsu → tuonti-executoriin (HA:n varoitus tapahtumasilmukasta).
    lataa = getattr(hass, "async_add_import_executor_job", None)
    if lataa is not None:
        import importlib

        await lataa(importlib.import_module, "homeassistant.components.zwave_js.config_flow")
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

#: ⏱ 1.91.2 (Home 1 18.12.2026: zwave_tila suoritus 31–33 s): jokainen lisätietovaihe enintään näin kauan. Vaihe, joka ei
#: ehdi, jää tyhjäksi kuten virheessä, ja sen kesto näkyy kentässä `vaiheet_ms` (vianetsintä ilman laitetta).
VAIHE_AIKARAJA_S = 5.0


async def _vaihe(ajat: dict, nimi: str, aw, oletus):
    alku = time.monotonic()
    try:
        return await asyncio.wait_for(aw, VAIHE_AIKARAJA_S)
    except Exception:  # noqa: BLE001  aikaraja tai virhe: lisätieto puuttuu, tila ei kaadu
        return oletus
    finally:
        ajat[nimi] = int((time.monotonic() - alku) * 1000)


async def tila(hass, zha_polut=()):
    zt = tila_olio(hass)
    e = _merkinta(hass)
    ajat = {}
    ulos = {"kaytossa": e is not None, "valmis": False, "sovellus": None, "tikut": [], "ohjain": None, "vaiheet_ms": ajat}
    if e is not None:
        ulos["valmis"] = str(_arvo(getattr(e, "state", ""))).lower() in ("loaded", "configentrystate.loaded")
        # Käytössä oleva radio: «Käytössä: Z-Wave-verkko tässä radiossa (slzb-mrw10u.local:6638)».
        ulos["polku"] = kaytossa_polku(e)
        # 🔌 Muut saman laitteen käyttäjät (OTBR, Zigbee …): sovellus varoittaa ennen radion vaihtoa (laitekayttajat.py).
        try:
            from . import laitekayttajat

            ulos["vanhan_kayttajat"] = await _vaihe(ajat, "kayttajat",
                                                    laitekayttajat.selvita(hass, ulos["polku"], ohita=("zwave_js",)), [])
        except Exception:  # noqa: BLE001  lisätieto; tila ei kaadu siihen
            ulos["vanhan_kayttajat"] = []
    if "hassio" in set(getattr(hass.config, "components", set()) or set()):
        try:
            info = await _vaihe(ajat, "sovellus", _sovellushallinta(hass).async_get_addon_info(), None)
            ulos["sovellus"] = str(_arvo(info.state)) if info is not None else "tuntematon"
        except Exception:  # noqa: BLE001  tieto on lisä; tila ei kaadu siihen
            ulos["sovellus"] = "tuntematon"
    try:
        portit = await _vaihe(ajat, "usb", _usb_portit(hass), {})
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
        ulos["ohjain"].update(await _vaihe(ajat, "ohjain", ohjaimen_tiedot(c), {}))
        ulos["valmis"] = True
    except ZwaveVirhe:
        pass
    ulos.update(zt.julkinen())
    try:
        ulos["varmuuskopiot"] = (await _vaihe(ajat, "varmuuskopiot", _varmuuskopiot(hass), []))[:3]
    except Exception:  # noqa: BLE001  lisätieto vaihdon ohjeeseen; tila ei kaadu siihen
        ulos["varmuuskopiot"] = []
    if zt.liitos and zt.liitos.get("solmu") and ulos["ohjain"] and ulos["ohjain"].get("home_id"):
        lid = _laite_solmulle(hass, ulos["ohjain"]["home_id"], zt.liitos["solmu"])
        if lid:
            ulos["liitos"]["laite_id"] = lid
    return ulos


def kaytossa_polku(e):
    """Merkinnän radio: verkkoradion `socket_path` (tcp://…) tai tikun `usb_path`, tai None."""
    d = dict(getattr(e, "data", None) or {})
    return str(d.get("socket_path") or d.get("usb_path") or "") or None


async def ohjaimen_tiedot(c):
    """📻 Alue, ohjaimen tila, firmware ja SDK (#377). Puuttuva tieto jää pois; tila ei kaadu siihen."""
    t = {}
    alue = _arvo(getattr(c, "rf_region", None))
    if alue is None and hasattr(c, "async_get_rf_region"):
        try:
            alue = _arvo(await asyncio.wait_for(c.async_get_rf_region(), 5))
        except Exception:  # noqa: BLE001  vanha Z-Wave JS tai ohjain ei vastaa
            alue = None
    try:
        koodi = int(alue) if alue is not None else None
    except (TypeError, ValueError):
        koodi = None
    if koodi is not None:
        t.update(alue_koodi=koodi, alue=ALUEET.get(koodi, str(koodi)), alue_ok=koodi in ALUEET_EU)
    tila = _arvo(getattr(c, "status", None))
    try:
        if tila is not None:
            t["tila"] = OHJAIN_TILAT.get(int(tila), str(tila))
    except (TypeError, ValueError):
        pass
    for avain, nimi in (("firmware", "firmware_version"), ("sdk", "sdk_version")):
        v = getattr(c, nimi, None)
        if v:
            t[avain] = str(v)[:20]
    return t


async def _varmuuskopiot(hass):
    """HA:n tekemät ohjaimen varmuuskopiot config-kansiossa (zwavejs_nvm_backup_*.bin), uusin ensin. Vain nimet."""
    import pathlib

    def lue():
        return sorted((p.name for p in pathlib.Path(hass.config.path()).glob("zwavejs_nvm_backup_*.bin")), reverse=True)

    return await hass.async_add_executor_job(lue)


def _laite_solmulle(hass, home_id, solmu):
    """HA:n laitetunnus solmulle (sama tunniste kuin zwave_js:n laiterekisterissä), tai None."""
    from homeassistant.helpers import device_registry

    from .laiterekisteri import laite_tunnisteella

    d = laite_tunnisteella(device_registry.async_get(hass), DOMAIN_ZWAVE, "%s-%s" % (home_id, solmu))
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
    polku = await _tarkista_polku(hass, polku)
    nyt = int(time.time())
    zt.asennus = {"vaihe": "aloitetaan", "nro": ASENNUS_NRO["aloitetaan"], "virhe": None, "alkoi": nyt,
                  "paivitetty": nyt, "polku": polku}
    zt._asennustehtava = hass.async_create_task(_aja_asennus(hass, zt, polku))
    return {"tila": "aloitettu", "polku": polku}


async def _tarkista_polku(hass, polku):
    """Verkkoradio: kotiverkon osoite ja portti vastaa. Tikku: HA:n omasta luettelosta. Muuten ZwaveVirhe."""
    verkko = verkkoradio(polku)
    if verkko:
        # 🔴 Radio tarkistetaan ensin: väärä osoite jättäisi Z-Wave JS -sovelluksen käynnistymättä.
        host, portti = verkko[len("tcp://"):].rsplit(":", 1)
        if not await _portti_auki(host, int(portti)):
            raise ZwaveVirhe("zwave_verkkoradio_ei_vastaa")
        return verkko
    if str(polku or "").startswith("tcp://"):
        raise ZwaveVirhe("zwave_verkkoradio_ei_kelpaa")
    portit = await _usb_portit(hass)
    polku = str(polku or "")
    if polku not in portit:
        raise ZwaveVirhe("zwave_tikkua_ei_loydy")
    return polku


def _merkitse(tila, vaihe, nrot):
    """Vaihe, vaiheluettelon kohta (pysyy, jos vaihetta ei tunneta) ja viimeksi kuultu."""
    tila["vaihe"] = str(vaihe)[:40]
    tila["nro"] = nrot.get(str(vaihe), tila.get("nro") or 1)
    tila["paivitetty"] = int(time.time())


async def _odota_ohjain(hass, zt):
    """Merkintä on luotu; verkko on valmis, kun ohjain vastaa. Aikakatkaisu ei ole hiljainen: syy jää `huomio`-kenttään."""
    loppu = time.monotonic() + VERKKO_AIKA_S
    while True:
        try:
            _ohjain(hass)
            return True
        except ZwaveVirhe:
            pass
        if time.monotonic() >= loppu:
            return False
        zt.asennus["paivitetty"] = int(time.time())
        await asyncio.sleep(ODOTUS_S)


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
            _merkitse(zt.asennus, vaihe or laji, ASENNUS_NRO)
            if laji == "create_entry":
                fid = None
                _merkitse(zt.asennus, "verkko", ASENNUS_NRO)
                if not await _odota_ohjain(hass, zt):
                    zt.asennus["huomio"] = "zwave_ei_valmis"
                _merkitse(zt.asennus, "valmis", ASENNUS_NRO)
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
        zt.asennus.update(vaihe="epaonnistui", virhe=str(e), paivitetty=int(time.time()))
    except Exception as e:  # noqa: BLE001  syy käyttäjälle, ei nielaista
        zt.asennus.update(vaihe="epaonnistui", virhe="virhe", viesti=str(e)[:200], paivitetty=int(time.time()))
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
    # 🔁 Sama pyyntö toiseen kertaan (tuplanapautus tai jonon uusinta, #377): oma liitos on jo käynnissä → se palautetaan,
    #    ei «jo käynnissä» -virhettä, joka jäi ruudulle vaikka lisäys oikeasti eteni.
    if zt.liitos and zt.liitos.get("tapa") == tapa and zt.liitos.get("vaihe") in ("aloitetaan", "odottaa") and not qr:
        jaljella = max(0, LIITOS_AIKA_S - (int(time.time()) - int(zt.liitos.get("alkoi") or 0)))
        return {"tapa": tapa, "kaynnissa": True, "auki_s": jaljella, "jo_kaynnissa": True}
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
        # 🔴 Vieras tai jumiutunut lisäys/poisto (#377): alkoi HA:sta, toisesta sovelluksesta tai ennen lisäosan
        #    uudelleenkäynnistystä. Pysäytetään ohjaimen liitostilan mukaan: 1 lisäys, 2 poisto, muu kiire → molemmat.
        tila = str(_arvo(getattr(c, "inclusion_state", 0)))
        if tila in ("0", "4"):
            return {"lopetettu": False}
        for nimi, kelpaa in (("async_stop_inclusion", tila != "2"), ("async_stop_exclusion", tila != "1")):
            if kelpaa:
                try:
                    await getattr(c, nimi)()
                except Exception:  # noqa: BLE001  ohjain voi olla jo pysähtynyt
                    pass
        return {"lopetettu": True, "vieras": True}
    await _pysayta(zt, c)
    if zt.liitos.get("vaihe") in ("aloitetaan", "odottaa", "pin", "turvaluokat", "loytyi"):
        _aseta(zt, vaihe="pysaytetty", dsk=None)
    zt.irrota()
    return {"lopetettu": True}


# ── Radion vaihto: HA:n oma «Migrate controller» (reconfigure → intent_migrate) ─────────────────────────────

async def vaihda_radio(hass, polku):
    """Verkko vanhalta radiolta uudelle. 🔴 Vanhan pitää vastata: varmuuskopio luetaan siltä. Jos se ei vastaa,
    kerrotaan heti (`zwave_vanha_ei_vastaa`) ja tilassa näkyvät aiemmat varmuuskopiot ohjetta varten."""
    zt = tila_olio(hass)
    e = _merkinta(hass)
    if e is None:
        raise ZwaveVirhe("zwave_ei_kaytossa")
    if zt._vaihtotehtava is not None and not zt._vaihtotehtava.done():
        return {"tila": "kaynnissa"}
    if zt._asennustehtava is not None and not zt._asennustehtava.done():
        raise ZwaveVirhe("zwave_kiireinen")
    if zt.liitos and zt.liitos.get("vaihe") in ("aloitetaan", "odottaa", "loytyi", "turvaluokat", "pin", "haastattelu"):
        raise ZwaveVirhe("zwave_kiireinen")
    if "hassio" not in set(getattr(hass.config, "components", set()) or set()):
        raise ZwaveVirhe("ei_supervisoria")
    vanha = kaytossa_polku(e)
    polku = await _tarkista_polku(hass, polku)
    if polku == vanha:
        raise ZwaveVirhe("zwave_sama_radio")
    try:
        _ohjain(hass)
    except ZwaveVirhe:
        raise ZwaveVirhe("zwave_vanha_ei_vastaa") from None
    nyt = int(time.time())
    zt.vaihto = {"vaihe": "aloitetaan", "nro": 1, "virhe": None, "alkoi": nyt, "paivitetty": nyt,
                 "polku": polku, "vanha": vanha, "varmuuskopio": None}
    zt._vaihtotehtava = hass.async_create_task(_aja_vaihto(hass, zt, e, polku))
    return {"tila": "aloitettu", "polku": polku, "vanha": vanha}


async def _aja_vaihto(hass, zt, e, polku):
    hallinta = hass.config_entries.flow
    fid = None
    palautus_yritetty = False
    try:
        tulos = await hallinta.async_init(DOMAIN_ZWAVE, context={"source": "reconfigure", "entry_id": e.entry_id})
        loppu = time.monotonic() + VAIHTO_AIKA_S
        while time.monotonic() < loppu:
            laji = str(_arvo(tulos.get("type")))
            vaihe = tulos.get("step_id")
            _merkitse(zt.vaihto, vaihe or laji, VAIHTO_NRO)
            if laji == "abort":
                syy = str(tulos.get("reason") or "keskeytyi")
                if syy == "migration_successful":
                    fid = None
                    _merkitse(zt.vaihto, "valmis", VAIHTO_NRO)
                    return
                fid = None
                raise ZwaveVirhe(VAIHTO_SYYT.get(syy, "zwave_" + syy[:40]))
            if laji == "create_entry":
                raise ZwaveVirhe("zwave_tuntematon_vaihe")
            fid = tulos["flow_id"]
            if laji in ("progress", "show_progress"):
                await asyncio.sleep(ODOTUS_S)
                tulos = await hallinta.async_configure(fid)
            elif laji in ("progress_done", "show_progress_done"):
                tulos = await hallinta.async_configure(fid)
            elif laji == "menu":
                if "intent_migrate" not in list(tulos.get("menu_options") or []):
                    raise ZwaveVirhe("zwave_tuntematon_vaihe")
                tulos = await hallinta.async_configure(fid, {"next_step_id": "intent_migrate"})
            elif laji == "form":
                if tulos.get("errors"):
                    raise ZwaveVirhe("zwave_" + str(next(iter(tulos["errors"].values())))[:40])
                kentat = _kentat(tulos)
                if vaihe == "instruct_unplug":
                    # Varmuuskopio on tehty ja tallennettu HA:n config-kansioon; nimi talteen ohjetta varten.
                    tiedosto = str((tulos.get("description_placeholders") or {}).get("file_path") or "")
                    zt.vaihto["varmuuskopio"] = tiedosto.replace("\\", "/").rsplit("/", 1)[-1][:120] or None
                    tulos = await hallinta.async_configure(fid, {})
                elif vaihe == "choose_serial_port" or "usb_path" in kentat or "socket_path" in kentat:
                    syote = {"socket_path": polku} if polku.startswith("tcp://") else {"usb_path": polku}
                    tulos = await hallinta.async_configure(fid, syote)
                elif vaihe == "rf_region" or "rf_region" in kentat:
                    tulos = await hallinta.async_configure(fid, {"rf_region": ALUE})
                elif vaihe == "restore_failed":
                    # 🔁 Palautus uudelle radiolle kokeillaan kerran uudelleen (HA:n oma «Yritä uudelleen»).
                    if palautus_yritetty:
                        raise ZwaveVirhe("zwave_palautus_epaonnistui")
                    palautus_yritetty = True
                    tulos = await hallinta.async_configure(fid, {})
                else:
                    raise ZwaveVirhe("zwave_tuntematon_vaihe")
            else:
                raise ZwaveVirhe("zwave_tuntematon_vaihe")
        raise ZwaveVirhe("zwave_vaihto_aikakatkaisu")
    except ZwaveVirhe as ex:
        zt.vaihto.update(vaihe="epaonnistui", virhe=str(ex), paivitetty=int(time.time()))
    except Exception as ex:  # noqa: BLE001  syy käyttäjälle, ei nielaista
        zt.vaihto.update(vaihe="epaonnistui", virhe="virhe", viesti=str(ex)[:200], paivitetty=int(time.time()))
    if fid:
        # Kesken jätetty kulku: HA palauttaa itse vanhan sovellusasetuksen (flow'n async_remove).
        try:
            hallinta.async_abort(fid)
        except Exception:  # noqa: BLE001  flow voi olla jo päättynyt
            pass
