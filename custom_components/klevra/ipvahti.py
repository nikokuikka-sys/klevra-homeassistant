"""🔁 IP-OSOITTEEN VAIHTUMISEN SEURANTA [Niko 18.12.2026 «Laitteen, jonka IP vaihtuu, pitää löytyä uudelleen itsestään (Vallox)»; HALLINTA 73].

Kun laite (`SEURATTAVAT`: Vallox ja Shelly) saa reitittimeltä uuden IP-osoitteen, integraation entry jää tilaan setup_retry tai
cannot_connect. Vahti toimii näin:
  1. Kun entry on ladattuna ja laite vastaa, vahti kirjaa laitteen tunnisteen (MAC /proc/net/arp:sta) ja osoitteen muistiin.
  2. Jos entry on ollut kauemmin kuin `EI_KAYNNISSA_MIN` minuuttia ei-ladattuna, tehdään YKSI haku kodin /24-aliverkkoon (laitehaku.hae).
  3. Vain löytö, jonka MAC on SAMA kuin kirjattu, kelpaa: silloin entryn `host` vaihdetaan, entry ladataan uudelleen ja muutos kirjataan lokiin.
     Ei tunnistetta tai ei täsmäävää löytöä → ei tehdä mitään (ei arvata laitetta).
🔴 Haku enintään kerran per entry `HAUN_VALI_MIN` minuutissa; ei taustaskannausta muuten. MAC ei lähde kodista (ei lokiin, ei sillan vastaukseen).
Puhtaat funktiot (`lue_arp`, `tunniste_osoitteesta`, `valitse_uusi_osoite`, `tarvitaanko_haku`) ovat testattavissa ilman Home Assistantia.
"""
from __future__ import annotations

import re
import time

# Seurattavat integraatiot: Vallox (WebSocket-kättely + ARP-MAC) ja Shelly (`GET /shelly` kertoo MAC:n; entryn unique_id on sama MAC).
SEURATTAVAT = ("vallox", "shelly")
EI_KAYNNISSA_MIN = 10
HAUN_VALI_MIN = 30
LOKI_MAX = 20
_MAC = re.compile(r"^[0-9a-f]{2}(:[0-9a-f]{2}){5}$")


def lue_arp(teksti):
    """/proc/net/arp-teksti → {ip: mac}. Vain valmiit (flags 0x2) ja oikeanmuotoiset, ei 00:00:00:00:00:00."""
    ulos = {}
    for rivi in str(teksti or "").splitlines()[1:]:
        osat = rivi.split()
        if len(osat) < 4:
            continue
        ip, flags, mac = osat[0], osat[2], osat[3].lower()
        if flags != "0x2" or not _MAC.match(mac) or mac == "00:00:00:00:00:00":
            continue
        ulos[ip] = mac
    return ulos


def tunniste_osoitteesta(arp, host):
    """MAC annetulle osoitteelle tai None."""
    return (arp or {}).get(str(host or ""))


def tarvitaanko_haku(kirjaus, tila, ei_kaynnissa_s, viime_haku_s, nyt_s):
    """Haetaanko uutta osoitetta nyt? Vain kun tunniste on kirjattu, entry ei ole käynnissä riittävän pitkään ja viime haku on vanha."""
    if not kirjaus or not kirjaus.get("mac"):
        return False
    if tila == "loaded" or ei_kaynnissa_s is None or ei_kaynnissa_s < EI_KAYNNISSA_MIN * 60:
        return False
    return viime_haku_s is None or nyt_s - viime_haku_s >= HAUN_VALI_MIN * 60


def valitse_uusi_osoite(kirjaus, loydetyt, arp):
    """Löydetyistä osoitteista se, jonka MAC on sama kuin kirjattu ja joka eroaa vanhasta osoitteesta. Täsmälleen yksi, muuten None."""
    mac = (kirjaus or {}).get("mac")
    if not mac:
        return None
    osumat = [h for h in loydetyt if (arp or {}).get(h) == mac and h != kirjaus.get("host")]
    return osumat[0] if len(osumat) == 1 else None


def shelly_mac_entrysta(unique_id):
    """Shelly-entryn unique_id (MAC, esim. «E4B3233F8960») → 12 pientä heksaa tai None."""
    h = "".join(c for c in str(unique_id or "").lower() if c in "0123456789abcdef")
    return h if len(h) == 12 and len(str(unique_id)) in (12, 17) else None


def valitse_shelly_osoite(kirjaus, loydetyt):
    """`loydetyt` = {osoite: mac}. Se osoite, jonka MAC on kirjattu ja joka eroaa vanhasta; täsmälleen yksi, muuten None (ei arvata)."""
    mac = (kirjaus or {}).get("mac")
    if not mac:
        return None
    osumat = [h for h, m in (loydetyt or {}).items() if m == mac and h != (kirjaus or {}).get("host")]
    return osumat[0] if len(osumat) == 1 else None


def _arp_nyt():
    try:
        with open("/proc/net/arp", encoding="ascii", errors="replace") as f:
            return lue_arp(f.read())
    except OSError:
        return {}


class IpVahti:
    """Tallessa `.storage/klevra.ipvahti`: {entry_id: {host, mac}} ja lyhyt muutosloki."""

    def __init__(self, hass):
        from homeassistant.helpers.storage import Store

        self.hass = hass
        self._varasto = Store(hass, 1, "klevra.ipvahti")
        self.kirjaukset = {}
        self.loki = []
        self._ei_kaynnissa = {}
        self._haku = {}
        self._purut = []

    async def lataa(self):
        d = await self._varasto.async_load() or {}
        self.kirjaukset = {k: v for k, v in (d.get("kirjaukset") or {}).items() if isinstance(v, dict)}
        self.loki = list(d.get("loki") or [])[-LOKI_MAX:]

    async def tallenna(self):
        await self._varasto.async_save({"kirjaukset": self.kirjaukset, "loki": self.loki[-LOKI_MAX:]})

    def kaynnista(self):
        from datetime import timedelta

        from homeassistant.helpers.event import async_track_time_interval

        self._purut.append(async_track_time_interval(self.hass, self.tarkista, timedelta(minutes=5)))

    def lopeta(self):
        for p in self._purut:
            p()
        self._purut = []

    async def tarkista(self, _nyt=None):
        from . import laitehaku

        arp = await self.hass.async_add_executor_job(_arp_nyt)
        nyt = time.time()
        muuttui = False
        for e in list(self.hass.config_entries.async_entries()):
            if e.domain not in SEURATTAVAT:
                continue
            tila = str(getattr(e.state, "value", e.state))
            host = (e.data or {}).get("host")
            if tila == "loaded":
                self._ei_kaynnissa.pop(e.entry_id, None)
                mac = shelly_mac_entrysta(e.unique_id) if e.domain == "shelly" else tunniste_osoitteesta(arp, host)
                vanha = self.kirjaukset.get(e.entry_id) or {}
                if mac and (vanha.get("mac") != mac or vanha.get("host") != host):
                    self.kirjaukset[e.entry_id] = {"host": host, "mac": mac}
                    muuttui = True
                continue
            alkoi = self._ei_kaynnissa.setdefault(e.entry_id, nyt)
            kirjaus = self.kirjaukset.get(e.entry_id)
            if not tarvitaanko_haku(kirjaus, tila, nyt - alkoi, self._haku.get(e.entry_id), nyt):
                continue
            self._haku[e.entry_id] = nyt
            if await self._vaihda(e, kirjaus):
                muuttui = True
        if muuttui:
            await self.tallenna()

    async def _vaihda(self, entry, kirjaus):
        from . import laitehaku

        osoitteet = []
        try:
            from homeassistant.components.network import async_get_adapters

            for a in [a for a in await async_get_adapters(self.hass) if a.get("enabled")]:
                for v4 in a.get("ipv4") or []:
                    if v4.get("address"):
                        osoitteet.append((str(v4["address"]), v4.get("network_prefix") or 24))
        except Exception:  # noqa: BLE001  ei verkkoadapteria → ei arvata aliverkkoa
            return False
        if not osoitteet:
            return False
        if entry.domain == "shelly":
            uusi = valitse_shelly_osoite(kirjaus, await laitehaku.hae_shelly_macit(osoitteet))
        else:
            tulos = await laitehaku.hae(entry.domain, osoitteet)
            arp = await self.hass.async_add_executor_job(_arp_nyt)
            uusi = valitse_uusi_osoite(kirjaus, [o["host"] for o in tulos["osoitteet"]], arp)
        if not uusi:
            return False
        vanha_host = (entry.data or {}).get("host")
        self.hass.config_entries.async_update_entry(entry, data={**entry.data, "host": uusi})
        self.kirjaukset[entry.entry_id] = {"host": uusi, "mac": kirjaus["mac"]}
        self.loki = (self.loki + [{"aika": int(time.time()), "domain": entry.domain, "otsikko": str(entry.title)[:60],
                                   "vanha": vanha_host, "uusi": uusi}])[-LOKI_MAX:]
        self._ei_kaynnissa.pop(entry.entry_id, None)
        self.hass.bus.async_fire("klevra_ip_vaihtui", {"domain": entry.domain, "entry_id": entry.entry_id, "uusi": uusi})
        self.hass.async_create_task(self.hass.config_entries.async_reload(entry.entry_id))
        return True
