"""🔁 IP-OSOITTEEN VAIHTUMISEN SEURANTA [Niko 18.12.2026 «Laitteen, jonka IP vaihtuu, pitää löytyä uudelleen itsestään (Vallox)»; HALLINTA 73].

Kun laite (`SEURATTAVAT`: Vallox ja Shelly) saa reitittimeltä uuden IP-osoitteen, integraation entry jää tilaan setup_retry tai
cannot_connect. Vahti toimii näin:
  1. Kun entry on ladattuna ja laite vastaa, vahti kirjaa laitteen tunnisteen (MAC /proc/net/arp:sta) ja osoitteen muistiin.
  2. Jos entry on ollut kauemmin kuin `EI_KAYNNISSA_MIN` minuuttia ei-ladattuna, tehdään YKSI haku kodin aliverkkoon (laitehaku.hae; Vallox enintään /22).
     Shelly haetaan myös niistä /24-alueista, joilla kodin muut Shellyt ovat käynnissä.
  3. Vain löytö, jonka tunniste on SAMA kuin kirjattu, kelpaa (Valloxilla ensin koneen oma uuid laiterekisteristä, sitten MAC): silloin entryn `host` vaihdetaan, entry ladataan uudelleen ja muutos kirjataan lokiin.
     Ei tunnistetta tai ei täsmäävää löytöä → ei tehdä mitään (ei arvata laitetta).
🔴 Haku enintään kerran per entry `HAUN_VALI_MIN` minuutissa; ei taustaskannausta muuten. MAC ei lähde kodista (ei lokiin, ei sillan vastaukseen).
Puhtaat funktiot (`lue_arp`, `tunniste_osoitteesta`, `valitse_uusi_osoite`, `tarvitaanko_haku`) ovat testattavissa ilman Home Assistantia.
"""
from __future__ import annotations

import logging
import re
import time

_LOGGER = logging.getLogger(__name__)

# Seurattavat integraatiot: Vallox (WebSocket-kättely + ARP-MAC) ja Shelly (`GET /shelly` kertoo MAC:n; entryn unique_id on sama MAC).
SEURATTAVAT = ("vallox", "shelly")
EI_KAYNNISSA_MIN = 10
HAUN_VALI_MIN = 30
HAUN_VALI_POISSA_MIN = 120   # yli vuorokauden poissa ollut laite: harvemmin, jotta pysyvästi poistettu ei kuormita verkkoa
LOKI_MAX = 20
ODOTUS_MAX_S = 7 * 86400   # suorien toimintojen osoitepäivitystä yritetään enintään viikon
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
    if not kirjaus or not (kirjaus.get("mac") or kirjaus.get("uuid")):
        return False
    if tila == "loaded" or ei_kaynnissa_s is None or ei_kaynnissa_s < EI_KAYNNISSA_MIN * 60:
        return False
    return viime_haku_s is None or nyt_s - viime_haku_s >= (HAUN_VALI_POISSA_MIN if ei_kaynnissa_s > 86400 else HAUN_VALI_MIN) * 60


def valitse_uusi_osoite(kirjaus, loydetyt, arp):
    """Löydetyistä osoitteista se, jonka MAC on sama kuin kirjattu ja joka eroaa vanhasta osoitteesta. Täsmälleen yksi, muuten None."""
    mac = (kirjaus or {}).get("mac")
    if not mac:
        return None
    osumat = [h for h in loydetyt if (arp or {}).get(h) == mac and h != kirjaus.get("host")]
    return osumat[0] if len(osumat) == 1 else None


def valitse_vallox_osoite(uuid, loydetyt, vanha):
    """`loydetyt` = {osoite: uuid}. Se osoite, jossa on sama kone ja joka eroaa vanhasta; täsmälleen yksi, muuten None (ei arvata)."""
    osumat = [h for h, u in (loydetyt or {}).items() if uuid and u == uuid and h != vanha]
    return osumat[0] if len(osumat) == 1 else None


def vallox_uuid_rekisterista(hass, entry_id):
    """Entryn Vallox-laitteen uuid laiterekisteristä tai None (ei laitetta tai useampi). Ei koskaan heitä."""
    try:
        from homeassistant.helpers import device_registry

        u = {str(i[1]).lower() for d in device_registry.async_entries_for_config_entry(device_registry.async_get(hass), entry_id)
             for i in d.identifiers if i[0] == "vallox"}
        return u.pop() if len(u) == 1 else None
    except Exception:  # noqa: BLE001
        return None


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


async def aliverkot(hass):
    """HA:n käytössä olevien verkkoadapterien (osoite, prefix) -parit tai []. Ei verkkoadapteria → ei arvata aliverkkoa."""
    osoitteet = []
    try:
        from homeassistant.components.network import async_get_adapters

        for a in [a for a in await async_get_adapters(hass) if a.get("enabled")]:
            for v4 in a.get("ipv4") or []:
                if v4.get("address"):
                    osoitteet.append((str(v4["address"]), v4.get("network_prefix") or 24))
    except Exception:  # noqa: BLE001
        return []
    return osoitteet


#: Osoitealueita yhdessä Shelly-haussa enintään (HA:n oma ja kodin muiden Shellyjen).
VERKKOJA_MAX = 4


async def shelly_aliverkot(hass):
    """Kuten `aliverkot`, ja lisäksi alueet, joilla kodin muut Shellyt ovat juuri nyt käynnissä (Niko 28.12.2026, koti B: osa Shellyistä
    sai reitittimeltä osoitteen viereisestä /24:stä, eikä haku HA:n omasta /24:stä löytänyt siirtynyttä kytkintä)."""
    from . import laitehaku

    ulos = list(await aliverkot(hass))
    nahdyt = set()
    for ip, _p in ulos:
        nahdyt.add(str(ip).rpartition(".")[0])
    for e in hass.config_entries.async_entries("shelly"):
        if str(getattr(e.state, "value", e.state)) != "loaded":
            continue
        host = str((e.data or {}).get("host") or "")
        alue = host.rpartition(".")[0]
        if alue in nahdyt or not laitehaku.aliverkon_osoitteet(host, 24):
            continue   # sama alue, nimi osoitteen sijaan, julkinen tai Dockerin osoite
        if len(nahdyt) >= VERKKOJA_MAX:
            break
        nahdyt.add(alue)
        ulos.append((f"{alue}.0", 24))   # koko alue: siirtynyt laite voi olla saanut juuri tämän Shellyn vanhan osoitteen
    return ulos


def entry_mykka(hass, entry_id):
    """(entiteetteja, saatavilla) entryn entiteeteistä (vain käytössä olevat). Ei koskaan heitä."""
    try:
        from homeassistant.helpers import entity_registry

        er = entity_registry.async_get(hass)
        tilat = []
        for ent in entity_registry.async_entries_for_config_entry(er, entry_id):
            if getattr(ent, "disabled_by", None):
                continue
            t = hass.states.get(ent.entity_id)
            tilat.append(getattr(t, "state", None))
        from .shellyyhdista import entiteettiyhteenveto

        return entiteettiyhteenveto(tilat)
    except Exception:  # noqa: BLE001
        return 0, 0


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
        self._mykka = {}
        self.odottaa = {}   # {kohteen mac: alkoi}: osoite vaihtui, Klevran suorat toiminnot (shellysuora.py) päivittämättä

    async def lataa(self):
        d = await self._varasto.async_load() or {}
        self.kirjaukset = {k: v for k, v in (d.get("kirjaukset") or {}).items() if isinstance(v, dict)}
        self.loki = list(d.get("loki") or [])[-LOKI_MAX:]
        self.odottaa = dict(d.get("odottaa") or {})

    async def tallenna(self):
        await self._varasto.async_save({"kirjaukset": self.kirjaukset, "loki": self.loki[-LOKI_MAX:], "odottaa": self.odottaa})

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
            if e.domain == "vallox" and getattr(e, "disabled_by", None):
                continue
            if e.domain == "vallox" and tila == "loaded":
                n, saatavilla = entry_mykka(self.hass, e.entry_id)
                if n and not saatavilla:
                    tila = "ei_vastaa"   # integraatio jää ladatuksi, vaikka kone vaihtoi osoitetta: haetaan kuten käynnistymätöntä
            if tila == "loaded":
                if e.domain == "shelly" and await self._mykka_kasittely(e, nyt):
                    muuttui = True
                self._ei_kaynnissa.pop(e.entry_id, None)
                mac = shelly_mac_entrysta(e.unique_id) if e.domain == "shelly" else tunniste_osoitteesta(arp, host)
                vanha = self.kirjaukset.get(e.entry_id) or {}
                if e.domain == "shelly" and mac and vanha.get("mac") == mac and vanha.get("host") and vanha.get("host") != host:
                    self.__dict__.setdefault("odottaa", {})[mac] = nyt   # osoite vaihtui (HA:n oma haku, käyttäjän vahvistus tai kiinteä IP)
                if mac and (vanha.get("mac") != mac or vanha.get("host") != host):
                    self.kirjaukset[e.entry_id] = {"host": host, "mac": mac}
                    muuttui = True
                continue
            alkoi = self._ei_kaynnissa.setdefault(e.entry_id, nyt)
            kirjaus = self.kirjaukset.get(e.entry_id)
            if kirjaus is None and e.domain == "shelly":
                # 📌 H2 (docs/suunnitelmat/shelly-yhdista-1220.md): lisäosa käynnistyi, kun laite oli jo poissa → kirjaus unique_id:stä
                mac = shelly_mac_entrysta(e.unique_id)
                if mac and host:
                    kirjaus = self.kirjaukset[e.entry_id] = {"host": host, "mac": mac}
                    muuttui = True
            if e.domain == "vallox" and (u := vallox_uuid_rekisterista(self.hass, e.entry_id)):
                kirjaus = {**(kirjaus or {"host": host}), "uuid": u}   # ei talteen: laiterekisteri on aina ajan tasalla
            if not tarvitaanko_haku(kirjaus, tila, nyt - alkoi, self._haku.get(e.entry_id), nyt):
                continue
            self._haku[e.entry_id] = nyt
            try:
                if await self._vaihda(e, kirjaus):
                    muuttui = True
            except Exception as virhe:  # noqa: BLE001  esim. entry poistettiin haun aikana: muut entryt ja tallennus jatkuvat
                _LOGGER.debug("osoitteen haku epäonnistui (%s)", type(virhe).__name__)
        if getattr(self, "odottaa", None) and await self._paivita_suorat(nyt):
            muuttui = True
        if muuttui:
            await self.tallenna()

    async def hae_heti(self, entry):
        """Käyttäjä painoi «Käynnistä uudelleen», eikä kone vastannut: haku heti, ei 10 minuutin odotusta. Vain Vallox. Ei koskaan heitä."""
        try:
            nyt = time.time()
            u = vallox_uuid_rekisterista(self.hass, entry.entry_id) if entry.domain == "vallox" else None
            if not u or nyt - self._haku.get(entry.entry_id, 0) < 60:
                return False
            self._haku[entry.entry_id] = nyt
            if await self._vaihda(entry, {**(self.kirjaukset.get(entry.entry_id) or {}), "uuid": u}):
                await self.tallenna()
                return True
        except Exception as virhe:  # noqa: BLE001  vahti ei kaada HA:ta
            _LOGGER.debug("Valloxin haku epäonnistui (%s)", type(virhe).__name__)
        return False

    async def _paivita_suorat(self, nyt):
        """Kytkimissä olevien Klevran toimintojen URL:t kohteen uuteen osoitteeseen. Jää odottamaan, kunnes jokainen Gen2+ Shelly on
        ehditty käydä läpi (enintään ODOTUS_MAX_S). Palauttaa True, jos odottavien lista muuttui. Ei koskaan heitä eikä lokita osoitteita."""
        import asyncio

        from . import laitehaku
        from . import shellysuora as SS
        from .shellyip import entry_macilla

        ennen = len(self.odottaa)
        for mac, alkoi in list(self.odottaa.items()):
            try:
                shellyt = self.hass.config_entries.async_entries("shelly")
                kohde = entry_macilla(shellyt, mac)
                if kohde is None or nyt - alkoi > ODOTUS_MAX_S:
                    del self.odottaa[mac]
                    continue
                host = SS.osoite((kohde.data or {}).get("host"), (kohde.data or {}).get("port"))
                if await laitehaku.shelly_info(host) != mac:
                    continue
                kaikki = True
                for e in shellyt:
                    data = getattr(e, "runtime_data", None)
                    if (getattr(e, "disabled_by", None) or (e.data or {}).get("gen") == 1 or (e.data or {}).get("sleep_period")
                            or getattr(getattr(data, "block", None), "device", None) is not None):
                        continue   # Gen1 ja nukkuvat: niissä ei ole Klevran toimintoja
                    rpc = getattr(getattr(data, "rpc", None), "device", None)
                    if rpc is None or not getattr(rpc, "initialized", False):
                        kaikki = False
                        continue
                    try:
                        async with self.hass.data.setdefault("klevra_shellysuora_lukko", asyncio.Lock()):
                            await SS.paivita_osoite(rpc, mac, host)
                    except Exception as virhe:  # noqa: BLE001
                        _LOGGER.debug("suoran toiminnon osoitepäivitys epäonnistui (%s)", type(virhe).__name__)
                        kaikki = False
                if kaikki:
                    del self.odottaa[mac]
            except Exception:  # noqa: BLE001  vahti ei kaada HA:ta
                continue
        return len(self.odottaa) != ennen

    async def _mykka_kasittely(self, entry, nyt):
        """📌 H1: entry on `loaded`, mutta kaikki sen entiteetit ovat `unavailable` ≥ MYKKA_MIN min. Laite vastaa entryn osoitteessa → ladataan
        entry uudelleen (ei osoitteen muutosta). Ei vastaa → haetaan sama MAC aliverkosta, ja löytö vain merkitään lokiin (ei osoitteita):
        osoitteen vaihto tehdään vain käyttäjän vahvistuksella (`shelly_paivita_osoite`). Haku enintään kerran HAUN_VALI_MIN. Palauttaa True,
        jos tila muuttui (tallennus). Ei koskaan heitä."""
        from . import laitehaku
        from .shellyyhdista import MYKKA_MIN, mykka

        try:
            n, saatavilla = entry_mykka(self.hass, entry.entry_id)
            if not mykka(n, saatavilla):
                self._mykka.pop(entry.entry_id, None)   # laite palasi: ajastin alkaa alusta
                return False
            alkoi = self._mykka.setdefault(entry.entry_id, nyt)
            if nyt - alkoi < MYKKA_MIN * 60:
                return False
            viime = self._haku.get(entry.entry_id)
            if viime is not None and nyt - viime < HAUN_VALI_MIN * 60:
                return False
            self._haku[entry.entry_id] = nyt
            mac = shelly_mac_entrysta(entry.unique_id)
            host = (entry.data or {}).get("host")
            if not mac or not host:
                return False
            kirjaus = self.kirjaukset.get(entry.entry_id) or {"host": host, "mac": mac}
            tapahtuma = None
            if await laitehaku.shelly_info(host) == mac:
                self.hass.async_create_task(self.hass.config_entries.async_reload(entry.entry_id))
                tapahtuma = "ladattu_uudelleen"
            else:
                osoitteet = await shelly_aliverkot(self.hass)
                if osoitteet and valitse_shelly_osoite(kirjaus, await laitehaku.hae_shelly_macit(osoitteet)):
                    tapahtuma = "osoite_muuttunut"
            if tapahtuma:
                self.loki = (self.loki + [{"aika": int(time.time()), "domain": "shelly", "otsikko": str(entry.title)[:60], "tapahtuma": tapahtuma}])[-LOKI_MAX:]
                self.hass.bus.async_fire("klevra_shelly_mykka", {"domain": "shelly", "entry_id": entry.entry_id, "tapahtuma": tapahtuma})
                return True
        except Exception:  # noqa: BLE001  vahti ei kaada HA:ta
            return False
        return False

    async def _vaihda(self, entry, kirjaus):
        from . import laitehaku

        osoitteet = await (shelly_aliverkot if entry.domain == "shelly" else aliverkot)(self.hass)
        if not osoitteet:
            return False
        if entry.domain == "shelly":
            uusi = valitse_shelly_osoite(kirjaus, await laitehaku.hae_shelly_macit(osoitteet))
        else:
            tulos = await laitehaku.hae(entry.domain, osoitteet)
            hostit = [o["host"] for o in tulos["osoitteet"]]
            if kirjaus.get("uuid"):
                uusi = valitse_vallox_osoite(kirjaus["uuid"], {h: await laitehaku.vallox_uuid(h) for h in hostit}, (entry.data or {}).get("host"))
            else:
                uusi = valitse_uusi_osoite(kirjaus, hostit, await self.hass.async_add_executor_job(_arp_nyt))
            if uusi and any((x.data or {}).get("host") == uusi for x in self.hass.config_entries.async_entries(entry.domain) if x.entry_id != entry.entry_id):
                uusi = None   # käyttäjä lisäsi koneen jo uudella osoitteella: kahta liitosta ei ohjata samaan koneeseen
        if not uusi:
            return False
        vanha_host = (entry.data or {}).get("host")
        self.hass.config_entries.async_update_entry(entry, data={**entry.data, "host": uusi})
        self.kirjaukset[entry.entry_id] = {"host": uusi, "mac": kirjaus.get("mac")}
        if entry.domain == "shelly":
            self.__dict__.setdefault("odottaa", {})[kirjaus["mac"]] = time.time()
        self.loki = (self.loki + [{"aika": int(time.time()), "domain": entry.domain, "otsikko": str(entry.title)[:60],
                                   "vanha": vanha_host, "uusi": uusi}])[-LOKI_MAX:]
        self._ei_kaynnissa.pop(entry.entry_id, None)
        self.hass.bus.async_fire("klevra_ip_vaihtui", {"domain": entry.domain, "entry_id": entry.entry_id, "uusi": uusi})
        self.hass.async_create_task(self.hass.config_entries.async_reload(entry.entry_id))
        return True
