"""📡 RADION OSOITE PYSYY, VAIKKA IP VAIHTUU. [Niko 16.12.2026: «voisiko asetukset tehdä niin että se löytää jatkossa
ilman IP-osoitetta jos laitteen IP-osoite muuttuu»]

ZHA käyttää verkkoradiota polulla `socket://192.168.32.148:7638` ja Z-Wave JS polulla `tcp://192.168.32.148:6638`.
Kun reititin antaa laitteelle uuden IP:n, verkko katkeaa. Tämä moduuli:
  1. vaihtaa polun laitteen mDNS-nimeen (esim. `slzb-mrw10u.local`), kun nimi on varmistettu samaksi laitteeksi
     (nimi ratkeaa samaan IP:hen kuin SMLIGHT-merkinnän laite) — ennaltaehkäisevästi käyttäjän pyynnöstä
  2. korjaa katkenneen polun automaattisesti (kerran tunnissa ja käynnistyksessä): saman laitteen uusi osoite
     SMLIGHT-merkinnästä (HA päivittää sen zeroconf-löydöstä), mieluiten mDNS-nimenä, varalla IP:nä.

🔴 EI KOSKAAN TOISEEN LAITTEESEEN. Polku yhdistetään laitteeseen SMLIGHT-merkinnän yksilöllisellä tunnuksella (MAC),
   ja yhdistys muistetaan (`.storage/klevra.radioosoite`), kun IP vielä toimii. Tuntematonta laitetta ei arvata.
🔴 KÄYTÖSSÄ OLEVAA SOKETTIA EI KOETA: SLZB palvelee yhtä asiakasta, ja koe katkaisisi ZHA:n. Toimiiko polku, nähdään
   ZHA- tai Z-Wave JS -merkinnän tilasta. Vain katkenneen polun uusi kohde koetaan.

Suunnittelu (`suunnittele`) on puhdas ja testattava ilman Home Assistantia; HA-kerros (`RadioOsoite`) kerää syötteet
ja toteuttaa muutokset.
"""
import ipaddress
import re

MDNS = re.compile(r"[A-Za-z0-9-]{1,63}(\.[A-Za-z0-9-]{1,63})*\.local")
POLKU = re.compile(r"(socket|tcp)://([A-Za-z0-9.-]{1,80}):(\d{1,5})")


def jasenna(polku):
    """`socket://host:6638` → (kaava, host, portti) tai None (USB-tikku ym.)."""
    m = POLKU.fullmatch(str(polku or "").strip())
    if not m:
        return None
    portti = int(m.group(3))
    return (m.group(1), m.group(2), portti) if 1 <= portti <= 65535 else None


def on_ip(host):
    try:
        ipaddress.ip_address(str(host))
        return True
    except ValueError:
        return False


def on_mdns(host):
    return bool(MDNS.fullmatch(str(host or "")))


def nimi_ehdokkaat(*lahteet):
    """mDNS-nimiehdokkaat (pienillä, .local-päätteellä) laitteen tiedoista: hostname, configuration_url, malli, nimi."""
    ulos = []
    for x in lahteet:
        s = str(x or "").strip().lower().rstrip(".")
        if not s:
            continue
        s = re.sub(r"^[a-z]+://", "", s).split("/")[0].split(":")[0]
        if on_ip(s):
            continue
        if not s.endswith(".local"):
            s = re.sub(r"[^a-z0-9-]+", "-", s).strip("-")
            if not s:
                continue
            s += ".local"
        if on_mdns(s) and s not in ulos:
            ulos.append(s)
    return ulos


def varmistettu_nimi(laite, ratkaistut):
    """Laitteen mDNS-nimi, joka ratkeaa samaan IP:hen kuin laitteen nykyinen osoite. None = ei varmistettua nimeä."""
    host = laite.get("host")
    if not host:
        return None
    if on_mdns(host):
        return host
    for n in laite.get("mdns") or []:
        if ratkaistut.get(n) == host:
            return n
    return None


def _tunnista(host, laitteet, ratkaistut):
    ip = ratkaistut.get(host) if on_mdns(host) else host
    for l in laitteet:
        if l.get("host") and (l["host"] == host or (ip and (l["host"] == ip or ratkaistut.get(l["host"]) == ip))):
            return l
        if on_mdns(host) and host in (l.get("mdns") or []):
            return l
    return None


def suunnittele(polut, laitteet, muisti, ratkaistut, toimii, vastaavat, ennaltaehkaisy=False):
    """Mitä polkuja muutetaan. Puhdas funktio.

    polut       [{lahde: zha|zwave, polku}]
    laitteet    [{unique_id, nimi, host, mdns: [ehdokkaat]}]  (SMLIGHT-merkinnät; host = HA:n nykyinen tieto)
    muisti      {lahde: unique_id}  aiemmin varmistettu yhdistys
    ratkaistut  {nimi: ip}          mDNS-nimien ratkaisu
    toimii      {lahde: bool}       merkinnän tila (ladattu = toimii)
    vastaavat   {(host, portti)}    uudet kohteet, jotka vastasivat
    Palauttaa (muutokset, uusi_muisti, rivit).
    """
    uusi_muisti = dict(muisti or {})
    muutokset, rivit = [], []
    for p in polut:
        lahde, polku = p["lahde"], p["polku"]
        osat = jasenna(polku)
        if not osat:
            continue
        kaava, host, portti = osat
        laite = _tunnista(host, laitteet, ratkaistut)
        if laite is not None:
            uusi_muisti[lahde] = laite["unique_id"]
        elif uusi_muisti.get(lahde):
            laite = next((l for l in laitteet if l.get("unique_id") == uusi_muisti[lahde]), None)
        nimi = varmistettu_nimi(laite, ratkaistut) if laite else None
        ok = bool(toimii.get(lahde))
        rivi = {"lahde": lahde, "polku": polku, "host": host, "portti": portti, "ip": on_ip(host), "toimii": ok,
                "laite": (laite or {}).get("nimi"), "unique_id": (laite or {}).get("unique_id"), "nimi": nimi}
        uusi = None
        if on_mdns(host):
            rivi["tila"] = "nimi"
        elif not ok:
            if laite is None:
                rivi["tila"] = "tunnistamaton"
            else:
                kohde = nimi or laite.get("host")
                kohde_ip = ratkaistut.get(kohde) if on_mdns(kohde or "") else kohde
                if kohde and kohde != host and (kohde_ip, portti) in vastaavat:
                    uusi, rivi["tila"] = "%s://%s:%d" % (kaava, kohde, portti), "korjattu"
                    muutokset.append({"lahde": lahde, "vanha": polku, "uusi": uusi, "syy": "ip_vaihtui",
                                      "laite": laite.get("nimi"), "unique_id": laite.get("unique_id")})
                else:
                    rivi["tila"] = "ei_vastaa"
        elif nimi and ennaltaehkaisy:
            uusi, rivi["tila"] = "%s://%s:%d" % (kaava, nimi, portti), "nimeen"
            muutokset.append({"lahde": lahde, "vanha": polku, "uusi": uusi, "syy": "nimeen",
                              "laite": laite.get("nimi"), "unique_id": laite.get("unique_id")})
        else:
            rivi["tila"] = "ip_toimii"
        rivi["uusi"] = uusi
        rivit.append(rivi)
    return muutokset, uusi_muisti, rivit


def kohteet_koettavaksi(polut, laitteet, muisti, ratkaistut, toimii):
    """Mitkä (ip, portti) koetaan: vain katkenneiden polkujen saman laitteen uudet osoitteet."""
    ulos = set()
    for p in polut:
        osat = jasenna(p["polku"])
        if not osat or toimii.get(p["lahde"]) or on_mdns(osat[1]):
            continue
        laite = _tunnista(osat[1], laitteet, ratkaistut) or next(
            (l for l in laitteet if l.get("unique_id") == (muisti or {}).get(p["lahde"])), None)
        if laite and laite.get("host"):
            nimi = varmistettu_nimi(laite, ratkaistut)
            ip = ratkaistut.get(nimi) if nimi and on_mdns(nimi) else laite["host"]
            if ip and ip != osat[1]:
                ulos.add((ip, osat[2]))
    return ulos


def parempi_host(host, laitteet, ratkaistut):
    """Uusille asennuksille: IP → saman laitteen varmistettu mDNS-nimi, jos sellainen on; muuten sama host."""
    if not on_ip(host):
        return host
    for l in laitteet:
        if l.get("host") == host:
            return varmistettu_nimi(l, ratkaistut) or host
    return host


# ── Home Assistant -kerros ───────────────────────────────────────────────────

class RadioOsoite:
    """Kerää syötteet Home Assistantista, suunnittelee ja toteuttaa. Muisti `.storage/klevra.radioosoite`."""

    def __init__(self, hass):
        from homeassistant.helpers.storage import Store

        self.hass = hass
        self._varasto = Store(hass, 1, "klevra.radioosoite")
        self.muisti = {}
        self.viimeisin = None          # viimeisimmän tarkistuksen tulos sovellukselle
        self._purut = []

    async def lataa(self):
        d = await self._varasto.async_load() or {}
        self.muisti = {k: v for k, v in (d.get("muisti") or {}).items() if isinstance(v, str)}

    async def tallenna(self):
        await self._varasto.async_save({"muisti": self.muisti})

    def kaynnista(self):
        from datetime import timedelta

        from homeassistant.helpers.event import async_track_time_interval

        self._purut.append(async_track_time_interval(self.hass, self._tunneittain, timedelta(hours=1)))

    def lopeta(self):
        for p in self._purut:
            p()
        self._purut = []

    async def _tunneittain(self, _nyt=None):
        try:
            await self.tarkista(korjaa=True)
        except Exception:  # noqa: BLE001 — tausta-ajo ei saa kaataa mitään; tulos näkyy seuraavassa tarkistuksessa
            pass

    # Syötteet

    def _polut(self):
        polut = []
        for e in self.hass.config_entries.async_entries("zha"):
            p = dict(dict(getattr(e, "data", None) or {}).get("device") or {}).get("path")
            if p:
                polut.append({"lahde": "zha", "polku": str(p), "entry": e})
        for e in self.hass.config_entries.async_entries("zwave_js"):
            p = dict(getattr(e, "data", None) or {}).get("socket_path")
            if p:
                polut.append({"lahde": "zwave", "polku": str(p), "entry": e})
        return polut

    def _laitteet(self):
        try:
            from homeassistant.helpers import device_registry

            dr = device_registry.async_get(self.hass)
        except Exception:  # noqa: BLE001
            dr = None
        ulos = []
        for e in self.hass.config_entries.async_entries("smlight"):
            data = dict(getattr(e, "data", None) or {})
            host = next((str(data.get(k)).strip() for k in ("host", "ip_address", "address") if data.get(k)), None)
            lisat = [data.get("hostname")]
            nimi = e.title
            try:
                for d in (dr.devices.values() if dr is not None else []):
                    if e.entry_id in (d.config_entries or ()):
                        lisat += [d.configuration_url, d.model, d.name]
                        nimi = d.name_by_user or d.name or nimi
            except Exception:  # noqa: BLE001
                pass
            ulos.append({"unique_id": str(e.unique_id or e.entry_id), "nimi": str(nimi or "SMLIGHT")[:80], "host": host,
                         "mdns": nimi_ehdokkaat(*lisat)})
        return ulos

    @staticmethod
    def _toimii(entry):
        tila = getattr(getattr(entry, "state", None), "value", getattr(entry, "state", None))
        return str(tila) == "loaded"

    async def _ratkaise(self, nimet):
        import asyncio
        import socket

        loop = asyncio.get_running_loop()
        ulos = {}
        for n in nimet:
            try:
                tulos = await asyncio.wait_for(loop.getaddrinfo(n, None, family=socket.AF_INET), 3)
                ulos[n] = tulos[0][4][0] if tulos else None
            except Exception:  # noqa: BLE001 — ei ratkea = ei käytetä
                ulos[n] = None
        return {k: v for k, v in ulos.items() if v}

    @staticmethod
    async def _vastaa(host, portti, aika=2.5):
        import asyncio

        try:
            _l, k = await asyncio.wait_for(asyncio.open_connection(host, portti), aika)
        except Exception:  # noqa: BLE001
            return False
        k.close()
        try:
            await k.wait_closed()
        except Exception:  # noqa: BLE001
            pass
        return True

    async def syotteet(self):
        polut = self._polut()
        laitteet = self._laitteet()
        nimet = {n for l in laitteet for n in l["mdns"]} | {jasenna(p["polku"])[1] for p in polut
                                                           if jasenna(p["polku"]) and on_mdns(jasenna(p["polku"])[1])}
        ratkaistut = await self._ratkaise(sorted(nimet))
        toimii = {p["lahde"]: self._toimii(p["entry"]) for p in polut}
        return polut, laitteet, ratkaistut, toimii

    async def parempi(self, host):
        """Uusille asennuksille (radio_kartoita, zha_asenna, zwave_asenna): IP → varmistettu mDNS-nimi."""
        if not on_ip(host):
            return host
        laitteet = self._laitteet()
        ratkaistut = await self._ratkaise(sorted({n for l in laitteet for n in l["mdns"]}))
        return parempi_host(host, laitteet, ratkaistut)

    # Tarkistus ja korjaus

    async def tarkista(self, korjaa=False, ennaltaehkaisy=False):
        polut, laitteet, ratkaistut, toimii = await self.syotteet()
        koeta = kohteet_koettavaksi(polut, laitteet, self.muisti, ratkaistut, toimii) if korjaa else set()
        vastaavat = {k for k in koeta if await self._vastaa(*k)}
        muutokset, muisti, rivit = suunnittele(polut, laitteet, self.muisti, ratkaistut, toimii, vastaavat,
                                               ennaltaehkaisy=ennaltaehkaisy)
        if not korjaa:
            muutokset = []
        if muisti != self.muisti:
            self.muisti = muisti
            await self.tallenna()
        tehdyt = []
        for m in muutokset:
            p = next(x for x in polut if x["lahde"] == m["lahde"])
            try:
                await (self._paivita_zha if m["lahde"] == "zha" else self._paivita_zwave)(p["entry"], m["vanha"], m["uusi"])
                tehdyt.append({**m, "ok": True})
            except Exception as e:  # noqa: BLE001 — syy käyttäjälle
                tehdyt.append({**m, "ok": False, "viesti": str(e)[:160]})
        self.viimeisin = {"rivit": rivit, "muutokset": tehdyt}
        if tehdyt:
            self.hass.bus.async_fire("klevra_radio_osoite", {"muutokset": tehdyt})
        return self.viimeisin

    async def _paivita_zha(self, entry, vanha, uusi):
        data = dict(entry.data)
        laite = dict(data.get("device") or {})
        if laite.get("path") != vanha:
            raise RuntimeError("polku muuttui kesken")
        laite["path"] = uusi
        data["device"] = laite
        self.hass.config_entries.async_update_entry(entry, data=data)
        await self.hass.config_entries.async_reload(entry.entry_id)

    async def _paivita_zwave(self, entry, vanha, uusi):
        data = dict(entry.data)
        if data.get("socket_path") != vanha:
            raise RuntimeError("polku muuttui kesken")
        if data.get("use_addon"):
            from . import zwave

            am = zwave._sovellushallinta(self.hass)
            tiedot = await am.async_get_addon_info()
            asetukset = dict(getattr(tiedot, "options", None) or {})
            if asetukset.get("socket") == vanha:
                asetukset["socket"] = uusi
                await am.async_set_addon_options(asetukset)
                await am.async_restart_addon()
        data["socket_path"] = uusi
        self.hass.config_entries.async_update_entry(entry, data=data)
        await self.hass.config_entries.async_reload(entry.entry_id)
