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
🔴 KAKSI SAMANNIMISTÄ LAITETTA (23.12.2026): kahdella SLZB-MRW10U:lla on sama oletusnimi, joten nimi ei todista laitetta.
   Nimi kelpaa vain, jos se on yhdellä tunnetulla laitteella eikä sen takana ole muu MAC (`/ha_info`, portti 80, ei radion
   sokettia). Muisti oppii vain toimivasta polusta ja koskee vain sitä polkua. Väärään laitteeseen ratkeava nimi tai osoite
   korjataan muistetun laitteen osoitteeseen vain, kun laite itse kertoo oikean MACin.

🔒 LUKITUS IP:HEN (Niko 23.12.2026: sama ristiinmeno kahdesti, myös nimen vaihdon jälkeen). HAOS ratkaisee .local-nimen vain
   mDNS:llä, ja nimi kuuluu sille, joka vastaa. Siksi toimiva nimipolku vaihdetaan IP:hen (`lukitse`): laite tunnistetaan MACista, sillä
   on avoin yhteys tähän porttiin, ja verkko on oikea. Vaihdon jälkeen verkko tarkistetaan uudelleen, ja väärä vaihto perutaan.
   Lukittu polku seuraa MACia uuteen IP:hen eikä palaa nimeen. Vain polku muuttuu: ei siirtovelhoa, ei radion nollausta.

Suunnittelu (`suunnittele`) on puhdas ja testattava ilman Home Assistantia; HA-kerros (`RadioOsoite`) kerää syötteet
ja toteuttaa muutokset.
"""
import ipaddress
import re

from . import laiterekisteri

LUKITUS_AIKA_S = 240           # Z-Wave JS -sovelluksen uudelleenkäynnistys ja verkon luku
LUKITUS_VALI_S = 3
LUKITUS_KUNNOSSA_S = 300
LUKITUS_ALKU_S = 600           # ensimmäinen yritys käynnistyksestä
LUKITUS_UUSINTA_S = 300        # uusinta ensimmäisen tunnin ajan, sitten tunneittain
LUKITUS_YRITYKSIA = 1 + (3600 - LUKITUS_ALKU_S) // LUKITUS_UUSINTA_S
ZWAVE_VIKA_S = 600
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


def mac_avain(x):
    """MAC vertailtavaan muotoon (12 heksaa) tai None."""
    m = re.sub(r"[^0-9a-f]", "", str(x or "").lower())
    return m if len(m) == 12 else None


def nimi_monella(nimi, laitteet):
    """Sama mDNS-nimi useammalla kuin yhdellä laitteella: nimi ei kerro, kumpaan se ratkeaa seuraavalla kerralla."""
    return len({l.get("unique_id") for l in laitteet if nimi in (l.get("mdns") or []) or l.get("host") == nimi}) > 1


def _eri_mac(laite, ip, macit):
    """True, jos osoitteesta vastaa varmasti toinen laite."""
    oma, nahty = mac_avain(laite.get("unique_id")), mac_avain((macit or {}).get(ip))
    return bool(oma and nahty and oma != nahty)


def _sama_mac(laite, ip, macit):
    """True, jos laite itse kertoi osoitteesta oikean MACin."""
    oma, nahty = mac_avain(laite.get("unique_id")), mac_avain((macit or {}).get(ip))
    return bool(oma and oma == nahty)


def varmistettu_nimi(laite, ratkaistut, laitteet=(), macit=None):
    """Laitteen mDNS-nimi, joka on vain sillä ja ratkeaa samaan IP:hen kuin laitteen nykyinen osoite. None = ei varmistettua nimeä."""
    host = laite.get("host")
    if not host:
        return None
    if on_mdns(host):
        return None if nimi_monella(host, laitteet) or _eri_mac(laite, ratkaistut.get(host), macit) else host
    for n in laite.get("mdns") or []:
        if ratkaistut.get(n) == host and not nimi_monella(n, laitteet) and not _eri_mac(laite, host, macit):
            return n
    return None


def _tunnista(host, laitteet, ratkaistut, macit=None):
    """Mikä laite osoitteessa on NYT. Laitteen itse kertoma MAC ratkaisee; sitten osoite, viimeisenä yksilöllinen nimi."""
    ip = ratkaistut.get(host) if on_mdns(host) else host
    nahty = mac_avain((macit or {}).get(ip))
    if nahty:
        for l in laitteet:
            if mac_avain(l.get("unique_id")) == nahty:
                return l
        laitteet = [l for l in laitteet if not mac_avain(l.get("unique_id"))]   # tuntematon laite: ei arvata toista MACia
    for l in laitteet:
        if l.get("host") and (l["host"] == ip or (ip and ratkaistut.get(l["host"]) == ip)):
            return l
    if on_mdns(host) and not nimi_monella(host, laitteet):
        for l in laitteet:
            if l.get("host") == host or host in (l.get("mdns") or []):
                return l
    return None


def _muistettu(p, laitteet, muisti, muistipolut):
    """Polun aiemmin varmistettu laite. Muisti koskee vain polkua, jolla se opittiin: käyttäjän vaihtamaa radiota ei palauteta.
    🔴 Ennen 1.157.2:ta opittu muisti (ilman polkua) voi olla väärä laite, eikä sitä käytetä: koti voi päivittyä rikkinäisenä."""
    uid = (muisti or {}).get(p["lahde"])
    if not uid or (muistipolut is not None and muistipolut.get(p["lahde"]) != p["polku"]):
        return None
    return next((l for l in laitteet if l.get("unique_id") == uid), None)


def _korjauskohde(p, laitteet, muisti, ratkaistut, macit, muistipolut, lukitut=()):
    """(laite, uusi host, sen ip, syy) katkenneelle polulle. host None = ei korjattavaa."""
    _kaava, host, _portti = jasenna(p["polku"])
    nyt = _tunnista(host, laitteet, ratkaistut, macit)
    oma = _muistettu(p, laitteet, muisti, muistipolut)
    ip = ratkaistut.get(host) if on_mdns(host) else host
    vaara = bool(oma and ((nyt is not None and nyt is not oma) or _eri_mac(oma, ip, macit)))
    if vaara:
        # 🔴 Polun osoitteessa on toinen laite: takaisin omaan vain osoitteeseen, josta oma laite itse vastaa.
        kohde = oma.get("host")
        kohde = ratkaistut.get(kohde) if on_mdns(kohde or "") else kohde
        if kohde and kohde != ip and _sama_mac(oma, kohde, macit):
            return oma, kohde, kohde, "vaara_laite"
        return nyt or oma, None, None, "vaara_laite"
    laite = nyt or oma
    if laite is None or on_mdns(host):
        return laite, None, None, None
    kohde = varmistettu_nimi(laite, ratkaistut, laitteet, macit) or laite.get("host")
    kohde_ip = ratkaistut.get(kohde) if on_mdns(kohde or "") else kohde
    if on_mdns(kohde or "") and nimi_monella(kohde, laitteet):
        kohde = kohde_ip                       # merkinnän osoite on itse epäselvä nimi: vain MACilla todistettu IP kelpaa
        if not kohde or not _sama_mac(laite, kohde, macit):
            return laite, None, None, None
    if p["lahde"] in lukitut:
        kohde = kohde_ip                       # 🔒 lukittu polku pysyy IP:nä
    if not kohde or kohde == host or _eri_mac(laite, kohde_ip, macit):
        return laite, None, None, None
    if (p["lahde"] in lukitut or len(laitteet) > 1) and not _sama_mac(laite, kohde_ip, macit):
        return laite, None, None, None         # 🔴 monta laitetta: uusi osoite vain laitteen omalla MACilla
    return laite, kohde, kohde_ip, "ip_vaihtui"


def suunnittele(polut, laitteet, muisti, ratkaistut, toimii, vastaavat, ennaltaehkaisy=False, macit=None, muistipolut=None, lukitut=(), yhteydet=None):
    """Mitä polkuja muutetaan. Puhdas funktio.

    polut       [{lahde: zha|zwave, polku}]
    laitteet    [{unique_id, nimi, host, mdns: [ehdokkaat]}]  (SMLIGHT-merkinnät ja -löydöt; host = HA:n nykyinen tieto)
    muisti      {lahde: unique_id}  aiemmin varmistettu yhdistys
    ratkaistut  {nimi: ip}          mDNS-nimien ratkaisu
    toimii      {lahde: bool}       merkinnän tila (ladattu = toimii)
    vastaavat   {(host, portti)}    uudet kohteet, jotka vastasivat
    macit       {ip: MAC}           laitteen itse kertoma MAC (/ha_info); puuttuu = ei saatu
    muistipolut {lahde: polku}      polku, jolla muisti opittiin (puuttuu = vanha muisti)
    lukitut     {lahde}             IP:hen lukitut polut: eivät palaa nimeen
    yhteydet    {lahde}             laite itse kertoo avoimen yhteyden tähän porttiin (None = ei kysytty, yhden laitteen koti)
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
        ok = bool(toimii.get(lahde))
        laite, kohde, kohde_ip, syy = _korjauskohde(p, laitteet, muisti, ratkaistut, macit, muistipolut, lukitut)
        # Opitaan vain toimivasta polusta, eikä saman polun muistia vaihdeta: avoin yhteys voi olla yhä vanhassa laitteessa.
        # Monen laitteen kodissa nimi voi ratketa juuri nyt toiseen: opitaan vain laite, jossa yhteys on auki.
        varma = ok and laite is not None and syy != "vaara_laite" and (yhteydet is None or lahde in yhteydet)
        if varma:
            uusi_muisti[lahde] = laite["unique_id"]
        nimi = varmistettu_nimi(laite, ratkaistut, laitteet, macit) if laite else None
        rivi = {"lahde": lahde, "polku": polku, "host": host, "portti": portti, "ip": on_ip(host), "toimii": ok,
                "laite": (laite or {}).get("nimi"), "unique_id": (laite or {}).get("unique_id"), "nimi": nimi, "varma": varma}
        if on_mdns(host) and nimi_monella(host, laitteet):
            rivi["nimi_monella"] = True
        uusi = None
        if not ok and kohde and (kohde_ip, portti) in vastaavat:
            uusi, rivi["tila"] = "%s://%s:%d" % (kaava, kohde, portti), "korjattu"
            muutokset.append({"lahde": lahde, "vanha": polku, "uusi": uusi, "syy": syy,
                              "laite": laite.get("nimi"), "unique_id": laite.get("unique_id")})
        elif syy == "vaara_laite":
            rivi["tila"] = "vaara_laite"
        elif on_mdns(host):
            rivi["tila"] = "nimi"
        elif not ok:
            rivi["tila"] = "tunnistamaton" if laite is None else "ei_vastaa"
        elif nimi and ennaltaehkaisy and lahde not in lukitut:
            uusi, rivi["tila"] = "%s://%s:%d" % (kaava, nimi, portti), "nimeen"
            muutokset.append({"lahde": lahde, "vanha": polku, "uusi": uusi, "syy": "nimeen",
                              "laite": laite.get("nimi"), "unique_id": laite.get("unique_id")})
        else:
            rivi["tila"] = "ip_toimii"
        if lahde in lukitut:
            rivi["lukittu"] = True
        rivi["uusi"] = uusi
        rivit.append(rivi)
    return muutokset, uusi_muisti, rivit


def kohteet_koettavaksi(polut, laitteet, muisti, ratkaistut, toimii, macit=None, muistipolut=None, lukitut=()):
    """Mitkä (ip, portti) koetaan: vain katkenneiden polkujen saman laitteen uudet osoitteet."""
    ulos = set()
    for p in polut:
        osat = jasenna(p["polku"])
        if not osat or toimii.get(p["lahde"]):
            continue
        _laite, _kohde, ip, _syy = _korjauskohde(p, laitteet, muisti, ratkaistut, macit, muistipolut, lukitut)
        if ip and ip != osat[1]:
            ulos.add((ip, osat[2]))
    return ulos


def parempi_host(host, laitteet, ratkaistut, macit=None):
    """Uusille asennuksille: IP → saman laitteen varmistettu mDNS-nimi, jos sellainen on; muuten sama host."""
    if not on_ip(host):
        return host
    laite = _tunnista(host, laitteet, ratkaistut, macit)
    if laite is None or laite.get("host") != host:
        return host
    return varmistettu_nimi(laite, ratkaistut, laitteet, macit) or host


# ── Home Assistant -kerros ───────────────────────────────────────────────────

class RadioOsoite:
    """Kerää syötteet Home Assistantista, suunnittelee ja toteuttaa. Muisti `.storage/klevra.radioosoite`."""

    def __init__(self, hass):
        from homeassistant.helpers.storage import Store

        self.hass = hass
        self._varasto = Store(hass, 1, "klevra.radioosoite")
        self.muisti = {}
        self.muistipolut = {}          # polku, jolla muisti opittiin
        self.otbr = {}                 # {polku: "ip:portti", mac, nimi}: Thread-radion varmistettu laite
        self.oma_otbr = {}             # {ip, mac, tunnus}: laitteen oma Thread-reititin, jonka osoitetta HA:n otbr-integraatio käyttää
        self.lukitut = {}              # lahde → {polku, mac, nimi}: IP:hen lukittu polku
        self.lukitus_ei = {}           # lahde → polku, jonka automaattinen lukitus peruttiin: ei yritetä uudelleen itsestään
        self.kesken = {}               # lahde → {vanha, uusi, mac, nimi}: vaihto, jota ei ole vielä todettu toimivaksi
        self.lukitustulos = None       # viimeisin lukitus sovellukselle
        self._lukitus = None
        self._monta = None             # onko kotona useampi SLZB; None = ei vielä tiedetä
        self._yrityksia = 0
        self._uusinta = lambda: None
        self._korjattu = float("-inf")
        self._kunnossa = {}            # lahde → milloin verkko todettiin yhtäjaksoisesti kunnossa olevaksi
        self._zwave_vika = None        # milloin Z-Waven yhteysvika alkoi
        self._vaihtunut = {}           # lahde → (polku, unique_id, milloin): IP-polun laite näyttää vaihtuneen, vaikka verkko toimii
        self.viimeisin = None          # viimeisimmän tarkistuksen tulos sovellukselle
        self._purut = []

    async def lataa(self):
        d = await self._varasto.async_load() or {}
        self.muisti = {k: v for k, v in (d.get("muisti") or {}).items() if isinstance(v, str)}
        self.muistipolut = {k: v for k, v in (d.get("polut") or {}).items() if isinstance(v, str)}
        self.otbr = dict(d.get("otbr") or {})
        self.oma_otbr = dict(d.get("oma_otbr") or {})
        self.lukitut = {k: dict(v) for k, v in (d.get("lukitut") or {}).items() if isinstance(v, dict)}
        self.lukitus_ei = dict(d.get("lukitus_ei") or {})
        self.kesken = {k: dict(v) for k, v in (d.get("kesken") or {}).items() if isinstance(v, dict)}

    async def tallenna(self):
        await self._varasto.async_save({"muisti": self.muisti, "polut": self.muistipolut, "otbr": self.otbr, "oma_otbr": self.oma_otbr, "lukitut": self.lukitut,
                                         "lukitus_ei": self.lukitus_ei, "kesken": self.kesken})

    def kaynnista(self):
        from datetime import timedelta

        from homeassistant.helpers.event import async_call_later, async_track_time_interval

        self._purut.append(async_track_time_interval(self.hass, self._tunneittain, timedelta(hours=1)))
        self._purut.append(async_track_time_interval(self.hass, self._vahdi, timedelta(minutes=2)))
        # Käynnistyksen jälkeen verkot tarvitsevat hetken ennen kuin lukitus voi todeta ne oikeiksi.
        self._yrityksia = 0
        self._uusinta = async_call_later(self.hass, LUKITUS_ALKU_S, self._vahdi_lukitus)
        self._purut.append(lambda: self._uusinta())

    def lopeta(self):
        for p in self._purut:
            p()
        self._purut = []
        if self.lukitus_kesken():
            self._lukitus.cancel()             # levylle jäänyt `kesken` ratkaistaan seuraavassa käynnistyksessä

    async def _tunneittain(self, _nyt=None):
        # OTBR ensin omaan laitteeseensa; jos se jää Zigbeen tai Z-Waven radioon, vahti pysäyttää sen ennen niiden korjausta.
        for ajo in (self.ilmoita_samannimiset, self.korjaa_otbr, self.korjaa_oma_otbr, self.thread_vahti, lambda: self.tarkista(korjaa=True), self.lukitse):
            try:
                await ajo()
            except Exception:  # noqa: BLE001 — tausta-ajo ei saa kaataa mitään; tulos näkyy seuraavassa tarkistuksessa
                pass

    async def samannimiset(self):
        """🔴 Kaksi SLZB:tä samalla mDNS-nimellä: Zigbee ja Z-Wave voivat yhdistyä nimellä väärään laitteeseen (Nikon koti 23.12.2026).
        Vain ne nimet, joita käytössä oleva polku käyttää. Nimen ja MACin kertoo laite itse (/ha_info): HA:n merkinnän otsikko jää
        vanhaksi, kun laite nimetään uudelleen. Lisäksi nimen ratkeaminen: sen takaa vastaava laite on yksi nimen haltijoista."""
        nimet = {jasenna(p["polku"])[1].lower() for p in self._polut() if jasenna(p["polku"]) and on_mdns(jasenna(p["polku"])[1])}
        if not nimet:
            return []
        hostit = [str(dict(getattr(e, "data", None) or {}).get("host") or "") for e in self.hass.config_entries.async_entries("smlight")]
        hostit += [str(getattr(f, "_host", None) or "") for f in list(getattr(getattr(self.hass.config_entries, "flow", None), "_progress", {}).values())
                   if getattr(f, "handler", None) == "smlight"]                # löydetty, ei vielä lisätty laite
        ratkeaa = {n: await self._kaikki_osoitteet(n) for n in sorted(nimet)}
        laitteet = {}                                                          # nimi → {MAC}
        for host in sorted({h for h in hostit if on_ip(h)} | {ip for ipt in ratkeaa.values() for ip in ipt})[:12]:
            t = await self._ha_info(host) or {}
            mac = re.sub(r"[^0-9a-f]", "", str(t.get("mac") or "").lower())
            for n in set(nimi_ehdokkaat(t.get("nimi"))) | {n for n, ipt in ratkeaa.items() if host in ipt}:
                if n in nimet and len(mac) == 12:
                    laitteet.setdefault(n, set()).add(mac)
        return sorted(n for n, macit in laitteet.items() if len(macit) > 1)

    @staticmethod
    async def _ha_info(ip):
        from . import laitehaku

        return await laitehaku.slzb_ha_info(ip)

    @staticmethod
    async def _kaikki_osoitteet(nimi):
        import asyncio
        import socket

        try:
            t = await asyncio.wait_for(asyncio.get_running_loop().getaddrinfo(nimi, None, family=socket.AF_INET), 3)
        except Exception:  # noqa: BLE001 — ei ratkea
            return []
        return list(dict.fromkeys(x[4][0] for x in t))[:4]

    async def ilmoita_samannimiset(self):
        """HA:n ilmoitus, kun tilanne alkaa; poistuu, kun nimet ovat eri. Sama nimi ilmoitetaan kerran."""
        nimet = await self.samannimiset()
        if nimet == getattr(self, "_samat", []):
            return nimet
        self._samat = nimet
        if nimet:
            await self.hass.services.async_call("persistent_notification", "create", {
                "title": "Kahdella radiolaitteella on sama nimi", "notification_id": "klevra_sama_radion_nimi",
                "message": "Kotiverkossa on kaksi SMLIGHT-laitetta nimellä %s. Zigbee ja Z-Wave voivat yhdistyä väärään laitteeseen, ja "
                           "laitteet lakkaavat toimimasta. Irrota uusi laite verkosta ja vaihda sen nimi ennen kuin liität sen takaisin. "
                           "Älä muuta radioiden asetuksia tai palauta varmuuskopioita ennen sitä." % ", ".join(nimet)})
        else:
            await self.hass.services.async_call("persistent_notification", "dismiss", {"notification_id": "klevra_sama_radion_nimi"})
        return nimet

    async def thread_vahti(self, asiakas=None):
        """OTBR pois Zigbeen ja Z-Waven radiosta (thread.vahti)."""
        from . import thread

        osat = [o for o in (jasenna(p["polku"]) for p in self._polut()) if o]
        ratkaistut = await self._ratkaise(sorted({o[1] for o in osat if on_mdns(o[1])}))
        return await thread.vahti(self.hass, {(ratkaistut.get(o[1], o[1]), o[2]) for o in osat}, asiakas)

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
                for d in (laiterekisteri.laitteet_entrylle(dr, e.entry_id) if dr is not None else []):
                    lisat += [d.configuration_url, d.model, d.name]
                    nimi = d.name_by_user or d.name or nimi
            except Exception:  # noqa: BLE001
                pass
            ulos.append({"unique_id": str(e.unique_id or e.entry_id), "nimi": str(nimi or "SMLIGHT")[:80], "host": host,
                         "mdns": nimi_ehdokkaat(*lisat)})
        # HA:n löytämä mutta lisäämätön laite (esim. toinen samanlainen SLZB): sama nimi tekee nimestä epäselvän.
        try:
            for f in list(getattr(self.hass.config_entries.flow, "_progress", {}).values()):
                uid = str(getattr(f, "unique_id", None) or "")
                if getattr(f, "handler", None) == "smlight" and mac_avain(uid) and all(l["unique_id"] != uid for l in ulos):
                    nimi = getattr(f, "_device_name", None)
                    ulos.append({"unique_id": uid, "nimi": str(nimi or "SMLIGHT")[:80], "host": getattr(f, "_host", None),
                                 "mdns": nimi_ehdokkaat(nimi)})
        except Exception:  # noqa: BLE001 — löydöt ovat lisätieto; MAC-tarkistus on silti voimassa
            pass
        return ulos

    @staticmethod
    def _toimii(entry):
        tila = getattr(getattr(entry, "state", None), "value", getattr(entry, "state", None))
        return str(tila) == "loaded"

    async def _osoitteet(self, nimet):
        """{nimi: [ip, …]}: kaikki osoitteet. Kaksi samannimistä laitetta voi vastata samaan kyselyyn."""
        import asyncio
        import socket

        loop = asyncio.get_running_loop()
        ulos = {}
        for n in nimet:
            try:
                tulos = await asyncio.wait_for(loop.getaddrinfo(n, None, family=socket.AF_INET), 3)
                ulos[n] = list(dict.fromkeys(t[4][0] for t in tulos))
            except Exception:  # noqa: BLE001 — ei ratkea = ei käytetä
                ulos[n] = []
        return {k: v for k, v in ulos.items() if v}

    def _zwave_vaara(self, entry):
        """True, kun Z-Wave on varmasti väärässä ohjaimessa: merkintä on ladattu, mutta verkkotunnus on eri (HA:n «unknown adapter»)."""
        try:
            from . import zwave

            return entry.unique_id is not None and str(zwave._ohjain(self.hass).home_id) != str(entry.unique_id)
        except Exception:  # noqa: BLE001 — ajuri ei ole valmis: ei tiedetä
            return False

    @staticmethod
    def _latautuu(entry):
        return str(getattr(getattr(entry, "state", None), "value", "")) in ("setup_in_progress", "not_loaded", "unload_in_progress")

    async def _yhteydet(self, polut, laitteet, ratkaistut):
        """{lahde}, joiden polun laite kertoo avoimen yhteyden; None = kotona on enintään yksi SLZB, eikä sekaannusta voi olla."""
        if len(laitteet) < 2:
            return None
        ulos = set()
        for p in polut:
            o = jasenna(p["polku"])
            ip = o and (ratkaistut.get(o[1]) if on_mdns(o[1]) else o[1])
            if ip and (await self._soketit(ip)).get(o[2]):
                ulos.add(p["lahde"])
        return ulos

    async def _ratkaise(self, nimet):
        """{nimi: ip}. Nimi, joka ratkeaa useaan osoitteeseen, jätetään pois: ei arvata, kumpi on oikea."""
        return {k: v[0] for k, v in (await self._osoitteet(nimet)).items() if len(v) == 1}

    async def _macit(self, osoitteet):
        """{ip: MAC} laitteilta itseltään (/ha_info, portti 80). Radion sokettiin ei kosketa. Ei vastausta = puuttuu."""
        import asyncio

        from . import laitehaku

        ipt = sorted({str(o) for o in osoitteet if o and on_ip(o)})[:12]

        async def yksi(ip):
            try:
                return mac_avain((await laitehaku.slzb_ha_info(ip) or {}).get("mac"))
            except Exception:  # noqa: BLE001 — ei vastausta: MAC jää tuntemattomaksi
                return None
        return {ip: m for ip, m in zip(ipt, await asyncio.gather(*[yksi(ip) for ip in ipt])) if m}

    async def kaytossa(self, polku, kohteet=()):
        """Osoitteet, joissa käytössä oleva polku voi olla kiinni: polun oma, nimen kaikki ratkaisut ja muistetun laitteen osoite.
        Jos oikeaa laitetta ei muisteta, kaikki tunnetut laitteet, joilla on tämä nimi. Näitä ei koeta eikä kirjoiteta.
        `kohteet` = IP:t, joihin ollaan koskemassa: varattu, jos laite itse kertoo muistetun MACin, ja 🔴 myös silloin, kun käytössä
        olevan laitteen osoitetta ei saada selville eikä kohde todista olevansa toinen laite (epäselvässä ei kosketa)."""
        osat = jasenna(polku)
        if not osat:
            return set()
        host = osat[1]
        hostit, laitteet = {host}, self._laitteet()
        lahde = next((k for k, v in self.muistipolut.items() if v == polku and self.muisti.get(k)), None)
        uid = self.muisti[lahde] if lahde else None
        omat = [l for l in laitteet if l["unique_id"] == uid] or [l for l in laitteet if host in l["mdns"]]
        hostit |= {l["host"] for l in omat if l.get("host")}
        for ipt in (await self._osoitteet(sorted(h for h in hostit if on_mdns(h)))).values():
            hostit |= set(ipt)
        kohteet = {str(k) for k in kohteet} - hostit
        if kohteet:
            macit, oma = await self._macit(kohteet), mac_avain(uid)
            tiedossa = any(on_ip(h) for h in hostit)
            hostit |= {k for k in kohteet if (oma and macit.get(k) == oma) or (not tiedossa and not (oma and macit.get(k)))}
        return hostit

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
        toimii = {p["lahde"]: self._toimii(p["entry"]) and not (p["lahde"] == "zwave" and self._zwave_vaara(p["entry"])) for p in polut}
        verkko = [jasenna(p["polku"])[1] for p in polut if jasenna(p["polku"])]
        nimet = {k: v["nimi"] for k, v in self.lukitut.items() if v.get("nimi")}
        if nimet:
            ratkaistut = {**await self._ratkaise(sorted(set(nimet.values()) - set(ratkaistut))), **ratkaistut}
        macit = await self._macit([*verkko, *ratkaistut.values(), *[l["host"] for l in laitteet]]) if verkko else {}
        # 🔒 Lukittu laite löytyy myös ilman ajantasaista SMLIGHT-merkintää: nimen takaa vastaa sama MAC.
        for k, v in self.lukitut.items():
            laite = next((l for l in laitteet if mac_avain(l["unique_id"]) == v["mac"]), None)
            if laite is None:
                laite = {"unique_id": self.muisti.get(k) or v["mac"], "nimi": "SMLIGHT", "host": None, "mdns": []}
                laitteet.append(laite)
            ip = ratkaistut.get(v.get("nimi"))
            if macit.get(laite["host"]) != v["mac"] and ip and macit.get(ip) == v["mac"]:
                laite["host"] = ip
        return polut, laitteet, ratkaistut, toimii, macit

    async def parempi(self, host):
        """Uusille asennuksille (radio_kartoita, zha_asenna, zwave_asenna): IP → varmistettu mDNS-nimi."""
        if not on_ip(host):
            return host
        laitteet = self._laitteet()
        ratkaistut = await self._ratkaise(sorted({n for l in laitteet for n in l["mdns"]}))
        return parempi_host(host, laitteet, ratkaistut, await self._macit([host, *ratkaistut.values()]))

    # Tarkistus ja korjaus

    def _hyvaksy_vaihtunut(self, rivit, muisti):
        """Käyttäjä antoi vanhan IP:n uudelle radiolle: jos verkko toimii samassa IP:ssä toisella laitteella vielä 50 min päästä, se on
        nykyinen laite. Vain IP-polku: nimen takana avoin yhteys voi olla yhä vanhassa laitteessa."""
        import time

        nyt, uudet = time.monotonic(), {}
        for x in rivit:
            if x["lahde"] in self.lukitut or not (x["tila"] == "vaara_laite" and x["toimii"] and x["ip"] and x["unique_id"] != muisti.get(x["lahde"])):
                continue
            vanha = self._vaihtunut.get(x["lahde"])
            if vanha and vanha[:2] == (x["polku"], x["unique_id"]) and nyt - vanha[2] >= 3000:
                muisti[x["lahde"]], x["varma"], x["tila"] = x["unique_id"], True, "ip_toimii"
            else:
                uudet[x["lahde"]] = vanha if vanha and vanha[:2] == (x["polku"], x["unique_id"]) else (x["polku"], x["unique_id"], nyt)
        self._vaihtunut = uudet

    async def tarkista(self, korjaa=False, ennaltaehkaisy=False):
        polut, laitteet, ratkaistut, toimii, macit = await self.syotteet()
        if self.lukitus_kesken():
            korjaa = False                     # lukitus vaihtaa polkua juuri nyt
        # Käyttäjän itse vaihtama polku ei ole enää lukittu.
        self.lukitut = {k: v for k, v in self.lukitut.items() if any(p["lahde"] == k and p["polku"] == v["polku"] for p in polut)}
        lisat = {"macit": macit, "muistipolut": self.muistipolut, "lukitut": set(self.lukitut)}
        if korjaa:                             # latautuvaan verkkoon ei kosketa: tila ratkeaa pian, ja seuraava tarkistus näkee sen
            polut = [p for p in polut if not self._latautuu(p["entry"])]
        koeta = kohteet_koettavaksi(polut, laitteet, self.muisti, ratkaistut, toimii, **lisat) if korjaa else set()
        vastaavat = {k for k in koeta if await self._vastaa(*k)}
        lisat["yhteydet"] = await self._yhteydet(polut, laitteet, ratkaistut)
        muutokset, muisti, rivit = suunnittele(polut, laitteet, self.muisti, ratkaistut, toimii, vastaavat,
                                               ennaltaehkaisy=ennaltaehkaisy, **lisat)
        if not korjaa:
            muutokset = []
        self._hyvaksy_vaihtunut(rivit, muisti)
        muistipolut = {**self.muistipolut, **{x["lahde"]: x["polku"] for x in rivit if x["varma"]}}
        if muisti != self.muisti or muistipolut != self.muistipolut:
            self.muisti, self.muistipolut = muisti, muistipolut
            await self.tallenna()
        tehdyt = []
        for m in muutokset:
            p = next(x for x in polut if x["lahde"] == m["lahde"])
            try:
                await (self._paivita_zha if m["lahde"] == "zha" else self._paivita_zwave)(p["entry"], m["vanha"], m["uusi"])
                tehdyt.append({**m, "ok": True})
                # Klevran oma muutos: muisti seuraa polkua, vaikka verkko ei ehtisi vielä käynnistyä.
                self.muisti, self.muistipolut = {**self.muisti, m["lahde"]: m["unique_id"]}, {**self.muistipolut, m["lahde"]: m["uusi"]}
                if m["lahde"] in self.lukitut:
                    self.lukitut[m["lahde"]]["polku"] = m["uusi"]
                await self.tallenna()
            except Exception as e:  # noqa: BLE001 — syy käyttäjälle
                tehdyt.append({**m, "ok": False, "viesti": str(e)[:160]})
        self.viimeisin = {"rivit": rivit, "muutokset": tehdyt}
        if tehdyt:
            self.hass.bus.async_fire("klevra_radio_osoite", {"muutokset": tehdyt})
        return self.viimeisin

    # 🔒 Lukitus IP:hen

    async def _soketit(self, ip):
        """{portti: yhteyden ikä s} laitteelta itseltään (/ha_sensors, pysmlight Sensors: socket_uptime, socket2_uptime). {} = ei tietoa."""
        from . import laitehaku

        t = await laitehaku.slzb_ha_sensors(ip)
        return {} if t is None else {6638: t.get("socket_uptime") or 0, 7638: t.get("socket2_uptime") or 0}

    def _verkko_oikea(self, lahde, entry):
        """Onko oikea verkko oikeasti toiminnassa? ZHA ei lataudu, jos radion verkko eroaa varmuuskopiosta; lisäksi ainakin yhden
        laitteen on oltava tavoitettavissa. Z-Wave: ohjaimen verkkotunnus on merkinnän tunnus, ja verkossa on muitakin laitteita."""
        if not self._toimii(entry):
            return False
        try:
            if lahde == "zha":
                from homeassistant.components.zha.helpers import get_zha_gateway

                return any(d.available and not d.is_coordinator for d in get_zha_gateway(self.hass).devices.values())
            from . import zwave

            c = zwave._ohjain(self.hass)
            return entry.unique_id is not None and str(c.home_id) == str(entry.unique_id) and len(c.nodes) > 1
        except Exception:  # noqa: BLE001 — ei varmuutta = ei lukita
            return False

    async def _odota_verkko(self, lahde, entry):
        import asyncio
        import time

        loppu = time.monotonic() + LUKITUS_AIKA_S
        while not self._verkko_oikea(lahde, entry):
            if time.monotonic() >= loppu:
                return False
            await asyncio.sleep(LUKITUS_VALI_S)
        return True

    async def _slzb_maara(self, laitteet, macit):
        return len({mac_avain(l["unique_id"]) for l in laitteet if mac_avain(l["unique_id"])} | set(macit.values()))

    async def _vahdi_lukitus(self, _nyt=None):
        """🔁 Yksi yritys 10 min kohdalla ei riitä: Z-Wave tai Zigbee voi valmistua hitaasti, ja seuraava yritys olisi vasta tunnin päästä
        (Nikon koti 23.12.2026). Uusinta 5 min välein ensimmäisen tunnin ajan, kunnes kaikki on lukittu tai este on pysyvä."""
        try:
            await self.lukitse()
        except Exception:  # noqa: BLE001 — uusi yritys alla
            pass
        self._yrityksia += 1
        if self._purut and self._yrityksia < LUKITUS_YRITYKSIA and self._lukittavaa():
            from homeassistant.helpers.event import async_call_later

            self._uusinta = async_call_later(self.hass, LUKITUS_UUSINTA_S, self._vahdi_lukitus)

    def _lukittavaa(self):
        """Kannattaako lukitusta uusia pian? Pysyvä este: ei nimipolkuja, vain yksi SLZB, tai vaihto on jo kerran peruttu
        (silloin verkkoihin ei kosketa tiheästi)."""
        nimella = {p["lahde"]: p["polku"] for p in self._polut() if jasenna(p["polku"]) and on_mdns(jasenna(p["polku"])[1])}
        return bool(nimella) and self._monta is not False and not any(self.lukitus_ei.get(k) == v for k, v in nimella.items())

    async def _vahdi(self, _nyt=None):
        """2 min välein, ilman verkkoliikennettä: Z-Waven yhteysvika ja lukitun polun katkos. Katkennut lukittu polku tarkistetaan
        enintään 10 min välein eikä vasta tunnin päästä: IP:n vaihtuminen katkaisee palovaroittimien yhteyden."""
        import time

        try:
            self._kunnossa = {p["lahde"]: self._kunnossa.get(p["lahde"], time.monotonic()) for p in self._polut()
                              if self._verkko_oikea(p["lahde"], p["entry"])}
            await self._vahdi_zwave()
            poikki = any(p["lahde"] in self.lukitut and (not self._toimii(p["entry"]) or (p["lahde"] == "zwave" and self._zwave_vaara(p["entry"])))
                         for p in self._polut())
            # Vaihto jäi kesken HA:n sammuessa, eikä verkko palaa: ratkaistaan samassa rytmissä eikä vasta tunnin päästä.
            kesken = any(p["lahde"] in self.kesken and not self._toimii(p["entry"]) and not self._latautuu(p["entry"]) for p in self._polut())
            nyt = time.monotonic()
            if kesken and not self.lukitus_kesken() and nyt - self._korjattu >= 600:
                self._korjattu = nyt
                await self.lukitse()
            elif poikki and not self.lukitus_kesken() and nyt - self._korjattu >= 600:
                self._korjattu = nyt
                await self.tarkista(korjaa=True)
        except Exception:  # noqa: BLE001 — tausta-ajo ei saa kaataa mitään
            pass

    def lukitus_kesken(self):
        return self._lukitus is not None and not self._lukitus.done()

    async def lukitse(self, pyydetty=False):
        """Yksi ajo kerrallaan: toinen pyyntö saa saman ajon tuloksen."""
        import asyncio

        if not self.lukitus_kesken():
            self._lukitus = asyncio.ensure_future(self._lukitse(pyydetty))
        self.lukitustulos = await asyncio.shield(self._lukitus)
        return self.lukitustulos

    async def _lukitse(self, pyydetty):
        """Zigbeen ja Z-Waven toimiva nimipolku saman laitteen IP:hen. `pyydetty`: käyttäjän painallus. Itsestään vain, kun kotona on
        useampi SLZB, koska yhden laitteen nimi ei voi osoittaa väärään eikä verkkoa kannata katkaista turhaan.
        🔴 Yksi kerrallaan, ja seuraava vasta, kun edellinen toimii. Jos oikea verkko ei palaa, vanha polku palautetaan."""
        import time

        await self._ratkaise_kesken()
        polut, laitteet, ratkaistut, _toimii, macit = await self.syotteet()
        monta = self._monta = await self._slzb_maara(laitteet, macit) > 1
        samat = await self.samannimiset()
        rivit = []
        for p in sorted(polut, key=lambda x: x["lahde"] != "zwave"):          # palovaroittimet ensin
            osat = jasenna(p["polku"])
            if not osat or not on_mdns(osat[1]) or p["lahde"] in self.kesken:
                continue
            lahde, (kaava, nimi, portti) = p["lahde"], osat
            # 🔴 Lisäosa päivittyy itsestään, myös kesken vian: itsestään vain verkkoon, joka on ollut kunnossa 5 min yhtäjaksoisesti.
            if not pyydetty and (not monta or self.lukitus_ei.get(lahde) == p["polku"]
                                 or time.monotonic() - self._kunnossa.get(lahde, float("inf")) < LUKITUS_KUNNOSSA_S):
                continue
            rivi = {"lahde": lahde, "vanha": p["polku"], "ok": False}
            rivit.append(rivi)
            ip = ratkaistut.get(nimi)
            mac = macit.get(ip)
            if nimi in samat:
                rivi["syy"] = "radio_sama_nimi"
            elif not self._verkko_oikea(lahde, p["entry"]):
                rivi["syy"] = "lukitus_verkko_ei_toimi"
            elif not ip or not mac:
                rivi["syy"] = "lukitus_laite_ei_selvilla"
            elif not (await self._soketit(ip)).get(portti):
                rivi["syy"] = "lukitus_yhteys_ei_selvilla"                    # nimi osoittaa nyt muualle kuin avoin yhteys
            if rivi.get("syy"):
                continue
            uusi = "%s://%s:%d" % (kaava, ip, portti)
            vaihda = self._paivita_zha if lahde == "zha" else self._paivita_zwave
            virhe = None
            # Levylle ennen vaihtoa: jos HA sammuu kesken, seuraava käynnistys tietää vanhan polun.
            self.kesken[lahde] = {"vanha": p["polku"], "uusi": uusi, "mac": mac, "nimi": nimi}
            await self.tallenna()
            try:
                await vaihda(p["entry"], p["polku"], uusi)
            except Exception as e:  # noqa: BLE001 — palautetaan alla
                virhe = type(e).__name__
            if virhe or not await self._odota_verkko(lahde, p["entry"]):
                rivi["syy"] = "lukitus_peruttu"
                self.kesken[lahde]["peru"] = True
                self.lukitus_ei[lahde] = p["polku"]
                await self.tallenna()
                try:
                    await vaihda(p["entry"], uusi, p["polku"])
                    self.kesken.pop(lahde, None)
                    await self.tallenna()
                except Exception as e:  # noqa: BLE001 — syy näkyy; `kesken` jää, ja palautus yritetään uudelleen
                    rivi["palautus"] = type(e).__name__
                break                                                         # toiseen verkkoon ei kosketa, kun ensimmäinen epäonnistui
            await self._merkitse_lukituksi(lahde, uusi, mac, nimi, laitteet)
            rivi.update(ok=True, uusi=uusi, syy="lukittu")
        if any(x["ok"] or x["syy"] == "lukitus_peruttu" for x in rivit):
            self.hass.bus.async_fire("klevra_radio_osoite", {"muutokset": rivit})
        return rivit

    async def _merkitse_lukituksi(self, lahde, uusi, mac, nimi, laitteet):
        uid = next((l["unique_id"] for l in laitteet if mac_avain(l["unique_id"]) == mac), mac)
        # Muisti puhdistuu samalla: tämä MAC on juuri todistettu oikeaksi verkoksi.
        self.muisti, self.muistipolut = {**self.muisti, lahde: uid}, {**self.muistipolut, lahde: uusi}
        self.lukitut[lahde] = {"polku": uusi, "mac": mac, "nimi": nimi}
        self.lukitus_ei.pop(lahde, None)
        self.kesken.pop(lahde, None)
        await self.tallenna()

    async def _ratkaise_kesken(self):
        """HA sammui kesken vaihdon, tai palautus ei onnistunut (`peru`).
          · polku ehti vaihtua, ja osoitteessa vastaa se laite, joka todettiin oikeaksi ennen vaihtoa → lukitus valmis. Nimeen ei palata
            vain siksi, että verkko käynnistyy hitaasti: nimi voi johtaa väärään laitteeseen.
          · polku ei ehtinyt vaihtua, tai vaihto pitää perua → vanha polku myös sovelluksen asetuksiin.
        Latautuvaan verkkoon ei kosketa, ja epäselvä tilanne jää seuraavaan kertaan."""
        for lahde, k in list(self.kesken.items()):
            p = next((x for x in self._polut() if x["lahde"] == lahde), None)
            if p is None or p["polku"] not in (k["vanha"], k["uusi"]):
                self.kesken.pop(lahde)         # käyttäjä on vaihtanut polun itse
                await self.tallenna()
                continue
            if self._latautuu(p["entry"]):
                continue
            if p["polku"] == k["uusi"] and not k.get("peru"):
                ip = jasenna(k["uusi"])[1]
                if (await self._macit([ip])).get(ip) == k["mac"]:
                    await self._merkitse_lukituksi(lahde, k["uusi"], k["mac"], k["nimi"], self._laitteet())
                    continue
                # Reititin antoi samalle laitteelle uuden osoitteen katkon aikana: polku seuraa laitetta (MAC), kun sen radio vastaa siellä.
                kaava, _host, portti = jasenna(k["uusi"])
                siirtynyt = await self.osoite_macilla(k["mac"], ohita=(ip,), nimet=(k["nimi"],)) if not self._toimii(p["entry"]) else None
                if siirtynyt and await self._vastaa(siirtynyt, portti):
                    polku = "%s://%s:%d" % (kaava, siirtynyt, portti)
                    await (self._paivita_zha if lahde == "zha" else self._paivita_zwave)(p["entry"], k["uusi"], polku)
                    await self._merkitse_lukituksi(lahde, polku, k["mac"], k["nimi"], self._laitteet())
                continue
            if p["polku"] == k["uusi"] or lahde == "zwave":
                await (self._paivita_zha if lahde == "zha" else self._paivita_zwave)(p["entry"], k["uusi"], k["vanha"])
            self.kesken.pop(lahde)
            await self.tallenna()

    # 🚨 Z-Waven yhteys: palovaroittimet

    async def _vahdi_zwave(self, _nyt=None):
        """Ilmoitus, kun Z-Wave on väärässä ohjaimessa (heti) tai ei ole yhteydessä 10 minuuttiin. Poistuu, kun yhteys palaa."""
        import time

        entry = next(iter(self.hass.config_entries.async_entries("zwave_js")), None)
        vika = None
        if entry is not None and getattr(entry, "disabled_by", None) is None:
            if not self._toimii(entry):
                vika = "poikki"
            else:
                try:
                    from . import zwave

                    vika = None if entry.unique_id is None or str(zwave._ohjain(self.hass).home_id) == str(entry.unique_id) else "vaara"
                except Exception:  # noqa: BLE001 — ajuri ei ole valmis
                    vika = "poikki"
        nyt = time.monotonic()
        if vika is None:
            if self._zwave_vika and self._zwave_vika[2]:
                await self.hass.services.async_call("persistent_notification", "dismiss", {"notification_id": "klevra_zwave_yhteys"})
            self._zwave_vika = None
            return None
        alkoi, kerrottu = (self._zwave_vika[1], self._zwave_vika[2]) if self._zwave_vika else (nyt, None)
        if kerrottu != vika and (vika == "vaara" or nyt - alkoi >= ZWAVE_VIKA_S):
            teksti = ("Z-Wave on yhdistynyt väärään radiolaitteeseen. " if vika == "vaara" else "Z-Wave ei ole ollut yhteydessä 10 minuuttiin. ")
            await self.hass.services.async_call("persistent_notification", "create", {
                "title": "Z-Wave-laitteet eivät ole yhteydessä", "notification_id": "klevra_zwave_yhteys",
                "message": teksti + "Palovaroittimien ja muiden Z-Wave-laitteiden hälytykset eivät tule Home Assistantiin eivätkä Klevraan. "
                           "Älä hyväksy uutta Z-Wave-ohjainta äläkä poista integraatiota. Tarkista, että oikea radiolaite on verkossa."})
            self.hass.bus.async_fire("klevra_zwave_yhteys", {"vika": vika})
            kerrottu = vika
        self._zwave_vika = (vika, alkoi, kerrottu)
        return vika

    # 🧵 OTBR:n radio (thread.py) on asetuksissa IP:nä, koska sen socat ei välttämättä osaa mDNS:ää.

    async def muista_otbr(self, radio, nimi=None):
        """Asennuksen valitsema laite: MAC laitteelta itseltään ja nimi, jolla se löytyy myös ilman SMLIGHT-merkintää."""
        from . import laitehaku

        ip = radio.rsplit(":", 1)[0]
        mac = (await self._macit([ip])).get(ip)
        if mac and not nimi:
            try:
                nimi = next(iter(nimi_ehdokkaat((await laitehaku.slzb_ha_info(ip) or {}).get("nimi"))), None)
            except Exception:  # noqa: BLE001 — nimi on lisätieto
                nimi = None
        if mac:
            self.otbr = {"polku": radio, "mac": mac, "nimi": nimi if on_mdns(nimi or "") else None}
            await self.tallenna()

    async def korjaa_otbr(self, asiakas=None):
        """Thread-radion IP vaihtui → sama laite (MAC) uudessa osoitteessa. Vain network_device muuttuu.
        🔴 Uusi osoite kelpaa vain, kun laite itse kertoo sieltä saman MACin eikä portti ole Zigbeen tai Z-Waven käytössä."""
        if not self.hass.config_entries.async_entries("otbr") and not self.otbr:
            return None
        from . import kauppa, thread

        c = asiakas or kauppa.asiakas(self.hass)
        info = await c.addons.addon_info(thread.SOVELLUS_OTBR)
        asetukset = dict(thread._a(info, "options") or {})
        nd = str(asetukset.get("network_device") or "")
        ip, _, portti = nd.rpartition(":")
        if not on_ip(ip) or not portti.isdigit():
            return None                        # USB-tikku tai nimi: ei kosketa
        portti = int(portti)
        muisti = self.otbr if self.otbr.get("polku") == nd else {}
        nimi = muisti.get("nimi")
        ehdokkaat = [l["host"] for l in self._laitteet() if muisti and mac_avain(l["unique_id"]) == muisti["mac"] and l.get("host")]
        ehdokkaat += [nimi] if nimi else []
        ratkaistut = await self._ratkaise(sorted({x for x in ehdokkaat if on_mdns(x)}))
        ehdokkaat = [x for x in dict.fromkeys(ratkaistut.get(x, x) for x in ehdokkaat) if on_ip(x) and x != ip]
        macit = await self._macit([ip, *ehdokkaat])
        if muisti and macit.get(ip) == muisti["mac"]:
            return {"tila": "ok"}
        varatut = set()
        for p in self._polut():
            o = jasenna(p["polku"])
            if o and o[2] == portti:
                varatut |= await self.kaytossa(p["polku"], [ip, *ehdokkaat])
        if not muisti:
            if macit.get(ip) and ip not in varatut:
                self.otbr = {"polku": nd, "mac": macit[ip], "nimi": None}
                await self.tallenna()
            return {"tila": "opittu" if self.otbr.get("polku") == nd else "tunnistamaton"}
        uusi = next((x for x in ehdokkaat if macit.get(x) == muisti["mac"] and x not in varatut), None)
        if uusi is None or not await self._vastaa(uusi, portti):
            return {"tila": "ei_loydy"}
        from aiohasupervisor.models import AddonsOptions

        uusi_nd = "%s:%d" % (uusi, portti)
        await c.addons.set_addon_options(thread.SOVELLUS_OTBR, AddonsOptions(config={**asetukset, "network_device": uusi_nd}))
        self.otbr = {**muisti, "polku": uusi_nd}
        await self.tallenna()
        tila = str(getattr(thread._a(info, "state"), "value", thread._a(info, "state")) or "")
        if tila.endswith("started"):
            await c.addons.restart_addon(thread.SOVELLUS_OTBR)
        elif tila.endswith("error"):
            await c.addons.start_addon(thread.SOVELLUS_OTBR)      # käyttäjän pysäyttämää ei käynnistetä
        self.hass.bus.async_fire("klevra_radio_osoite", {"muutokset": [{"lahde": "thread", "vanha": nd, "uusi": uusi_nd, "syy": "ip_vaihtui", "ok": True}]})
        return {"tila": "korjattu", "uusi": uusi_nd}

    async def osoite_macilla(self, mac, ohita=(), nimet=()):
        """Laitteen nykyinen IP: HA:n smlight-merkinnän osoite tai laitteen nimi (`nimet` = muistetut). Kelpaa vain, kun laite kertoo sieltä itse saman MACin."""
        ehdokkaat = [l["host"] for l in self._laitteet() if mac_avain(l["unique_id"]) == mac and l.get("host")]
        ehdokkaat += [n for l in self._laitteet() if mac_avain(l["unique_id"]) == mac for n in l["mdns"]] + [n for n in nimet if n]
        ratkaistut = await self._ratkaise(sorted({x for x in ehdokkaat if on_mdns(x)}))
        ehdokkaat = [x for x in dict.fromkeys(ratkaistut.get(x, x) for x in ehdokkaat) if on_ip(x) and x not in ohita]
        macit = await self._macit(ehdokkaat)
        return next((x for x in ehdokkaat if macit.get(x) == mac), None)

    async def korjaa_oma_otbr(self):
        """Laitteen oman Thread-reitittimen IP vaihtui → HA:n otbr-integraatio samaan laitteeseen uudessa osoitteessa.
        🔴 Uusi osoite kelpaa vain, kun siellä on sama laite (MAC) ja sama border router (sen oma pysyvä tunnus)."""
        from urllib.parse import urlsplit

        from . import thread

        for e in self.hass.config_entries.async_entries("otbr"):
            osat = urlsplit(str(dict(getattr(e, "data", None) or {}).get("url") or ""))
            ip = osat.hostname
            if not on_ip(ip or "") or osat.port != thread.OMA_PORTTI:
                continue                       # OTBR-sovellus tai käyttäjän oma osoite: ei kosketa
            tunnus = await thread.oma_otbr_tunnus(self.hass, ip)
            muisti = self.oma_otbr if self.oma_otbr.get("ip") == ip else {}
            if tunnus and (not muisti or tunnus == muisti["tunnus"]):
                if not muisti and (mac := (await self._macit([ip])).get(ip)):
                    self.oma_otbr = {"ip": ip, "mac": mac, "tunnus": tunnus}
                    await self.tallenna()
                return {"tila": "ok"}
            if not muisti:
                return {"tila": "tunnistamaton"}
            uusi = await self.osoite_macilla(muisti["mac"], ohita=(ip,))
            if uusi is None or await thread.oma_otbr_tunnus(self.hass, uusi) != muisti["tunnus"]:
                return {"tila": "ei_loydy"}
            ladattu = str(getattr(e.state, "value", e.state)) == "loaded"
            self.hass.config_entries.async_update_entry(e, data={**dict(e.data), "url": "http://%s:%d" % (uusi, thread.OMA_PORTTI)})
            if not ladattu:                    # ladattu merkintä lataa itsensä uudelleen (otbr/__init__.py: add_update_listener)
                await self.hass.config_entries.async_reload(e.entry_id)
            self.oma_otbr = {**muisti, "ip": uusi}
            await self.tallenna()
            self.hass.bus.async_fire("klevra_radio_osoite", {"muutokset": [{"lahde": "thread", "vanha": ip, "uusi": uusi, "syy": "ip_vaihtui", "ok": True}]})
            return {"tila": "korjattu", "uusi": uusi}
        return None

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
        # Merkintä voi olla jo palautettu, vaikka sovelluksen asetus ei ole: keskeytynyt vaihto on voitava perua kokonaan.
        data = dict(entry.data)
        if data.get("socket_path") not in (vanha, uusi):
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
