"""🧾 KOTILOKI: kodin vianhakutieto talteen kotona (omistajan lupa 2.1.2027: «haluaisin että saat Home Assistant lokeista ja aktiviteeteista mahdollisimman
paljon tietoa että voit analysoida ja korjata näiden toimivuutta»). Suunnitelma: laskuhelposti docs/suunnitelmat/kotiloki-0201.md.

Puhdas moduuli (ei Home Assistant -tuontia). Home Assistant -kerros on kotiloki_ha.py.

Mitä kerätään (jokainen laji on suljettu luettelo kenttiä, ks. KENTAT):
  · `loki`     Home Assistantin järjestelmäloki LUOKITELTUNA: integraatio (vain Home Assistantin tuntema domain), luokka, taso, tunti, määrä, ensimmäinen ja
               viimeinen kellonaika.
  · `ha`       Home Assistantin käynnistykset ja pysähdykset tallentimen recorder_runs-taulusta.
  · `laite`    sallitun laitteen yhteyden katoaminen ja paluu. Laite on rekisterin tunniste, ei nimi.
  · `kuorma`   kuormanhallinnan päätös muutoskohdissa: raja, asetettu virta, laturin oma lukema, päämittari, muu koti, rajaava vaihe, syy.
  · `ohjaaja`  kuormanhallinnan asetusten tulo ja lähtö kotona syineen (koti ohjaa / ei ohjaa).
  · `komento`  Klevran lähettämän komennon laji ja tulos. `hallinta` = hallintatehtävän nimi ja tulos. `lataus`, `porssi` = aikataulun ja pörssiohjauksen päätös.
  · `yhteys`   yhteys Klevran palvelimeen: katkon alku, loppu ja kesto. `netti` = antennin ja reitittimen yhteys samoin.
  · `antenni`  Starlinkin viive, pakettihävikki ja tilaliput luokkina sekä uudelleenkäynnistys.
  · `keruu`    keruun omat merkinnät (alkoi, loki ei luettavissa, levy täynnä, puskuri vioittunut).

🔴 MITÄ EI KOSKAAN: raaka lokirivi, viesti tai poikkeusteksti. Ei nimiä, huoneita, entiteettien tunnuksia, osoitteita (sähköposti, MAC, IP), Wi-Fi-verkon
   nimeä, tunnuksia, sijaintia. Ei liikettä, läsnäoloa, ovia, lukkoja, hälytintä, kameroita, puhelimia eikä mediaa: niiden laitteita ei seurata lainkaan
   (sama salliva luettelo kuin palvelimen katkoSelvitys.js `valitse`).
🔴 KAKSI LUKKOA: tapahtuma tehdään suljetuista arvoista, ja `puhdas()` päästää puskuriin ja tulokseen vain luettelon kentät luettelon muodossa. Kenttä, jota
   luettelo ei tunne, putoaa pois; kelvoton pakollinen kenttä pudottaa koko tapahtuman.
🔴 OLETUS POIS. Keruu käynnistyy vain, kun palvelin välittää omistajan valinnan (`kotiloki: true` sillan vastauksessa). Nimenomainen `false` poistaa
   puskurin heti. Puuttuva kenttä (vanha palvelin, häiriö) pysäyttää keruun ja poistaa puskurin, kun se on puuttunut POISTO_S.
💾 Rengaspuskuri levyllä: enintään SAILYY_S ja MAX_TAVUA, vanhin pois, ja jokaisella lajilla oma kiintiö (KIINTIOT), jottei vilkas kuormanhallinta syrjäytä katkoja.
   Levylle KIRJOITUS_S välein (katkon jälkeen TARKEA_S), vain muuttuneena ja enintään LEVY_VRK_TAVUA vuorokaudessa (SD-kortti).
📄 Palvelin hakee sivuittain vain muuttuneet rivit (`raportti`: sarja, kohta, jatkuu). Yksi vastaus on aina alle palvelimen tuloskaton.
🕰 Kodin kello voi olla väärässä (sähkökatkon jälkeen, ennen kuin aika on haettu netistä). Tapahtumassa on seinäkello, laitteen tasainen laskuri ja
   käynnistyskerran numero. Oikea aika lasketaan palvelimen kellosta, kun se on kuultu saman käynnistyskerran aikana; muuten aika on merkitty
   varmistamattomaksi (`kello: "laite"`).
"""
from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone

VERSIO = 2
SAILYY_S = 7 * 86400
MAX_TAVUA = 450_000
MAX_RIVEJA = 6000
KIRJOITUS_S = 3 * 3600      # levylle tavallisesti enintään kolmen tunnin välein
TARKEA_S = 1800             # katkon tai käynnistyksen jälkeen jo puolen tunnin päästä
LEVY_VRK_TAVUA = 5_000_000  # levylle yhteensä enintään näin paljon vuorokaudessa (SD-kortti)
SUMMIA_KERRALLA = 2000      # lokin tuntisummia yhdellä kierroksella tapahtumasilmukassa
POISTO_S = 24 * 3600        # lupa puuttunut näin kauan (vanha palvelin) → puskuri pois
PUUTTUU_PYSAYTYS_S = 600    # lupa puuttunut näin kauan → keruu seis, puskuri säilyy vielä
LOKI_LUKU_TAVUA = 2_000_000  # yhdellä kerralla luettava enimmäismäärä lokia
VASTAUS_RIVEJA = 2500
VASTAUS_TAVUA = 200_000     # yhden sivun tapahtumat; koko vastaus jää alle 250 kt (palvelimen tuloskatto on 300 kt)
VASTAUS_VAHINTAAN = 20_000
AIKA_VAHINTAAN = 1_767_225_600   # 1.1.2026: tätä vanhempi seinäkello on varmasti väärä
ISTUNTOJA = 60
TUNTI = 3600

# ── Järjestelmälokin luokat (englanninkielinen Home Assistantin teksti pienillä kirjaimilla). Ensimmäinen osuma voittaa. Raakaa riviä ei palauteta. ──
LUOKAT = (
    ("kirjautuminen_epaonnistui", re.compile(r"unauthori[sz]ed|forbidden|invalid (auth|credentials|password|token|api key)|authentication (failed|error)|login (failed|attempt)|reauth|\b40[13]\b")),
    ("aikakatkaisu", re.compile(r"timed? ?out|timeout")),
    ("yhteys_katkesi", re.compile(r"connection (reset|refused|lost|closed|error|aborted)|disconnected|unreachable|no route|cannot connect|can't connect|failed to connect|"
                                  r"clientconnector|client error|server disconnected|broken pipe|network is down|name resolution|dns|socket")),
    ("laite_ei_vastaa", re.compile(r"not responding|no response|did not respond|unavailable|is offline|not reachable|device .* not found|failed to (update|fetch|poll|get)|error (fetching|updating|requesting)")),
    ("paivitys_hidas", re.compile(r"is taking (over|longer)|took longer|updating .* took|slow|event loop|blocking call")),
    ("asetus_virhe", re.compile(r"invalid config|configuration|setup failed|error setting up|unable to set up|failed to set ?up|not ready|platform .* does not|deprecated|unknown (service|entity)|template")),
    ("tallennin", re.compile(r"recorder|database|sqlite|sqlalchemy|purge|statistics")),
    ("muisti_tai_levy", re.compile(r"memory|no space|disk (full|usage|space)|oserror|errno 28|out of")),
)
LUOKKANIMET = tuple(n for n, _ in LUOKAT) + ("muu_virhe",)
TASOT = ("warning", "error", "critical")
LAHDE_MUU, LAHDE_YDIN = "muu", "ydin"
DOMAIN = re.compile(r"^[a-z][a-z0-9_]{1,40}$")
LOKIRIVI = re.compile(r"^(\d{4}-\d\d-\d\d[ T]\d\d:\d\d:\d\d)(?:[.,]\d+)? +(WARNING|ERROR|CRITICAL) +\([^)]*\) +\[([^\]]{0,200})\] ?(.*)$")
LAITEID = re.compile(r"^[0-9a-f]{32}$")


def luokka(teksti) -> str:
    """Viestin luokka suljetusta luettelosta. Tuntematon on `muu_virhe`. Tekstiä ei palauteta."""
    t = str(teksti or "").lower()[:2000]
    for nimi, malli in LUOKAT:
        if malli.search(t):
            return nimi
    return "muu_virhe"


def lahde(nimi, tunnetut) -> str:
    """Lokin nimi → integraation domain, VAIN jos Home Assistant tuntee sen. Muu nimi (esim. sähköpostiosoite integraation nimenä) on «muu»."""
    osat = str(nimi or "").split(".")
    dom = None
    if len(osat) >= 3 and osat[0] == "homeassistant" and osat[1] == "components":
        dom = osat[2]
    elif len(osat) >= 2 and osat[0] == "custom_components":
        dom = osat[1]
    elif osat[0] == "homeassistant":
        return LAHDE_YDIN
    if dom and DOMAIN.match(dom) and dom in tunnetut:
        return dom
    return LAHDE_MUU


def _aika_lokista(s, tz):
    try:
        d = datetime.strptime(s.replace("T", " "), "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None
    try:
        return d.replace(tzinfo=tz or timezone.utc).timestamp()
    except Exception:  # noqa: BLE001 — kelvoton aikavyöhyke
        return d.replace(tzinfo=timezone.utc).timestamp()


def luokittele_rivit(rivit, tunnetut, tz=None) -> list:
    """Lokitiedoston rivit → [(aika, lahde, luokka, taso)]. Jatkorivit (poikkeuksen jäljitys) ja alemmat tasot ohitetaan."""
    ulos = []
    for r in rivit or ():
        m = LOKIRIVI.match(r if isinstance(r, str) else "")
        if not m:
            continue
        t = _aika_lokista(m.group(1), tz)
        if t is None:
            continue
        ulos.append((t, lahde(m.group(3), tunnetut), luokka(m.group(4)), m.group(2).lower()))
    return ulos


def luokittele_muisti(merkinnat, tunnetut, nahdyt: dict) -> list:
    """system_log-integraation muistin merkinnät [{name, message, level, timestamp, count, exception}] → [(aika, lahde, luokka, taso, maara)].
    `nahdyt` (vain muistissa, ei levylle) muistaa jo lasketun määrän merkinnän järjestysavaimella, jotta sama merkintä ei kertaudu."""
    ulos, nyt_avaimet = [], set()
    for m in merkinnat or ():
        if not isinstance(m, dict):
            continue
        taso = str(m.get("level") or "").lower()
        t = m.get("timestamp")
        if taso not in TASOT or not isinstance(t, (int, float)) or isinstance(t, bool):
            continue
        viesti = m.get("message")
        teksti = " ".join(str(x) for x in viesti) if isinstance(viesti, (list, tuple)) else str(viesti or "")
        avain = hash((str(m.get("name")), teksti[:500], str(m.get("source"))))
        nyt_avaimet.add(avain)
        n = m.get("count")
        n = int(n) if isinstance(n, int) and not isinstance(n, bool) and n > 0 else 1
        uusia = n - nahdyt.get(avain, 0)
        nahdyt[avain] = n
        if uusia > 0:
            ulos.append((float(t), lahde(m.get("name"), tunnetut), luokka(teksti + " " + str(m.get("exception") or "")[:500]), taso, min(uusia, 100_000)))
    for a in [a for a in nahdyt if a not in nyt_avaimet]:
        del nahdyt[a]
    return ulos


class LokiLukija:
    """Lokitiedoston luku jatkokohdasta. Kerralla enintään LOKI_LUKU_TAVUA: sata megatavua lokia ei lueta koskaan kokonaan.
    Kiertänyt loki (tiedosto lyheni tai vaihtui): edellisen tiedoston (`.1`) loppu luetaan ensin, sitten uusi alusta."""

    def __init__(self, tila=None):
        t = tila if isinstance(tila, dict) else {}
        self.kohta = t.get("kohta") if isinstance(t.get("kohta"), int) else None
        self.tunniste = t.get("tunniste") if isinstance(t.get("tunniste"), int) else None
        self.ohitettu = 0

    def talteen(self):
        return {"kohta": self.kohta, "tunniste": self.tunniste}

    @staticmethod
    def _osa(polku, alku, loppu):
        kohta = max(alku, loppu - LOKI_LUKU_TAVUA)
        with open(polku, "rb") as f:
            f.seek(kohta)
            data = f.read(loppu - kohta)
        rivit = data.decode("utf-8", "replace").splitlines()
        return rivit[1:] if kohta > alku and rivit else rivit     # keskeltä aloitettu: ensimmäinen rivi on katkennut

    def lue(self, polku):
        """→ rivit tai None, jos lokia ei voi lukea. Ensimmäisellä kerralla luetaan vain loppu (enintään LOKI_LUKU_TAVUA)."""
        try:
            st = os.stat(polku)
        except OSError:
            return None
        koko, tunniste = st.st_size, getattr(st, "st_ino", 0)
        rivit = []
        try:
            if self.kohta is None:
                rivit = self._osa(polku, 0, koko)
            elif tunniste != self.tunniste or koko < self.kohta:
                vanha = polku + ".1"
                try:
                    vk = os.stat(vanha).st_size
                    if vk >= self.kohta:
                        if vk - self.kohta > LOKI_LUKU_TAVUA:
                            self.ohitettu += vk - self.kohta - LOKI_LUKU_TAVUA
                        rivit += self._osa(vanha, self.kohta, vk)
                except OSError:
                    pass
                if koko > LOKI_LUKU_TAVUA:
                    self.ohitettu += koko - LOKI_LUKU_TAVUA
                rivit += self._osa(polku, 0, koko)
            elif koko > self.kohta:
                if koko - self.kohta > LOKI_LUKU_TAVUA:
                    self.ohitettu += koko - self.kohta - LOKI_LUKU_TAVUA
                rivit = self._osa(polku, self.kohta, koko)
        except OSError:
            return None
        self.kohta, self.tunniste = koko, tunniste
        return rivit


# ── Sallittu laiteluettelo: sama sääntö kuin palvelimen katkoSelvitys.js `valitse` (2.1.2027). Epäselvä jää pois. ──
OHJATTAVAT = ("switch", "light", "climate", "water_heater", "fan", "valve", "humidifier")
SALLITUT_BINAARIT = frozenset({"plug", "power", "running", "problem", "connectivity"})
HITAAT_ANTURIT = ("temperature", "humidity", "pressure", "carbon_dioxide")
NOPEAT_ANTURIT = ("power", "energy", "current", "voltage")
NEUTRAALIT_ALUEET = frozenset({"update", "button", "number", "select", "text", "time", "datetime", "date", "event", "scene"})
NEUTRAALIT_BINAARIT = frozenset({"battery", "battery_charging", "update", "cold", "heat", "moisture", "smoke", "gas", "carbon_monoxide"})
NEUTRAALIT_ANTURIT = frozenset({*HITAAT_ANTURIT, *NOPEAT_ANTURIT, "battery", "frequency", "power_factor", "apparent_power", "reactive_power", "signal_strength",
                                "timestamp", "duration", "water", "gas", "enum", ""})
KIELLETYT_ALUEET = frozenset({"lock", "alarm_control_panel", "camera", "device_tracker", "person", "image", "media_player", "cover", "siren", "remote", "notify",
                              "tts", "stt", "assist_satellite", "calendar", "todo"})
LASNAOLO_LAJIT = frozenset({"motion", "occupancy", "presence", "door", "window", "garage_door", "opening", "lock", "tamper", "sound", "vibration", "moving",
                            "safety", "doorbell"})
KIELLETYT_INTEGRAATIOT = frozenset({
    "mobile_app", "ibeacon", "icloud", "life360", "owntracks", "private_ble_device", "ping", "nmap_tracker", "bluetooth_tracker", "bluetooth_le_tracker",
    "iphonedetect", "mqtt_room", "snmp", "arp", "cast", "sonos", "apple_tv", "spotify", "androidtv", "androidtv_remote", "webostv", "lg_netcast", "samsungtv",
    "braviatv", "roku", "kodi", "plex", "dlna_dmr", "dlna_dms", "music_assistant", "homekit", "heos", "denonavr", "yamaha_musiccast", "philips_js", "ring",
    "reolink", "unifiprotect", "doorbird", "nuki", "verisure", "yale", "august", "frigate", "onvif", "amcrest", "blink", "arlo", "nest"})
KIELLETTY_NIMI = re.compile(
    r"liike|motion|\bpir\b|presence|läsnä|lasna|occupancy|\bovi\b|ovikello|door|ikkuna|window|lukko|lock|kamera|camera|\bcam\b|\btv\b|televisio|kaiutin|speaker|"
    r"puhelin|phone|ipad|galaxy|pixel|android|tablet|\bwatch\b|macbook|laptop|tietokone|hälyt|halyt|alarm|sireeni|siren", re.I)
RADIOT = frozenset({"bthome", "zha", "zwave_js", "matter", "thread", "xiaomi_ble", "switchbot", "ruuvitag_ble", "ruuvi_gateway", "govee_ble", "inkbird", "bluetooth",
                    "homekit_controller", "mqtt", "deconz"})
VERKKO_YKSIN = frozenset({"starlink", "smlight"})
VERKKOLAITTEET = frozenset({"starlink", "smlight", "tplink_deco", "tplink_omada", "unifi", "fritz", "fritzbox", "asuswrt", "netgear", "mikrotik", "huawei_lte", "upnp",
                            "openwrt", "ubus", "keenetic_ndms2", "linksys_velop", "tplink_router", "omada"})
YHDYSLAITE_MALLI = re.compile(r"\b(deco|omada|eap\d|unifi|uap|usw|udm|ucg|u6|u7|fritz!?box|router|reititin|gateway|access point|mesh|orbi|archer|rt-[a-z]|velop|hap|rb\d)", re.I)
LAITTEITA_MAX = 100
LAITELUOKAT = ("paikallinen", "pilvi", "radio", "muu")


def valitse(entiteetit) -> dict:
    """[{e, laite_id, isanta?, integraatio, iot_class?, laji?, nimi?, malli?}] → {edustava entiteetti: {"laite": id, "lk": luokka, "verkko": bool}}.
    Yksi edustava entiteetti laitetta kohden. Nimeä ja mallia käytetään vain hylkäämiseen: ne eivät ole tuloksessa."""
    laitteet = {}
    for x in entiteetit or ():
        e = x.get("e") if isinstance(x, dict) else None
        if not isinstance(e, str) or "." not in e or not x.get("laite_id"):
            continue
        avain = str(x.get("isanta") or x["laite_id"])
        l = laitteet.setdefault(avain, {"id": avain, "nimi": "", "malli": "", "integraatio": str(x.get("integraatio") or ""), "iot": str(x.get("iot_class") or ""),
                                        "paristo": False, "kielletty": False, "epaselva": False, "ohjattavat": [], "tilat": [], "hitaat": [], "nopeat": []})
        a, laji = e.split(".", 1)[0], str(x.get("laji") or "")
        if not x.get("isanta") or not l["nimi"]:
            l["nimi"], l["malli"] = str(x.get("nimi") or l["nimi"]), str(x.get("malli") or l["malli"])
        if a in KIELLETYT_ALUEET or str(x.get("integraatio") or "") in KIELLETYT_INTEGRAATIOT:
            l["kielletty"] = True
        if a in ("binary_sensor", "event") and laji in LASNAOLO_LAJIT:
            l["kielletty"] = True
        if a == "sensor" and laji == "battery":
            l["paristo"] = True
        if a in OHJATTAVAT:
            l["ohjattavat"].append(e)
        elif a == "binary_sensor":
            if laji in SALLITUT_BINAARIT:
                l["tilat"].append(e)
            elif laji not in NEUTRAALIT_BINAARIT:
                l["epaselva"] = True
        elif a == "sensor":
            if laji in HITAAT_ANTURIT:
                l["hitaat"].append((HITAAT_ANTURIT.index(laji), e))
            elif laji in NOPEAT_ANTURIT:
                l["nopeat"].append((NOPEAT_ANTURIT.index(laji), e))
            elif laji not in NEUTRAALIT_ANTURIT:
                l["epaselva"] = True
        elif a not in NEUTRAALIT_ALUEET:
            l["kielletty"] = True
    kelpo = []
    for l in laitteet.values():
        if l["kielletty"] or not LAITEID.match(l["id"]):
            continue
        i, verkko = l["integraatio"], l["integraatio"] in VERKKOLAITTEET
        if verkko:
            if i not in VERKKO_YKSIN and not YHDYSLAITE_MALLI.search(l["malli"]):
                continue
        elif KIELLETTY_NIMI.search(f"{l['nimi']} {l['malli']}"):
            continue
        if l["ohjattavat"]:
            e = sorted(l["ohjattavat"], key=lambda y: (OHJATTAVAT.index(y.split(".", 1)[0]), y))[0]
        elif l["epaselva"]:
            continue
        elif l["tilat"]:
            e = sorted(l["tilat"])[0]
        elif l["hitaat"]:
            e = sorted(l["hitaat"])[0][1]
        elif l["nopeat"]:
            e = sorted(l["nopeat"])[0][1]
        else:
            continue
        lk = "radio" if i in RADIOT or l["paristo"] else "paikallinen" if i == "shelly" or l["iot"].startswith("local") else "pilvi" if l["iot"].startswith("cloud") else "muu"
        kelpo.append((LAITELUOKAT.index(lk), l["id"], e, lk, verkko))
    kelpo.sort()
    return {e: {"laite": lid, "lk": lk, "verkko": verkko} for _, lid, e, lk, verkko in kelpo[:LAITTEITA_MAX]}


# ── Tapahtumien suljettu muoto ──
def _luku(lo, hi, des=1):
    def f(x):
        if isinstance(x, bool) or not isinstance(x, (int, float)) or x != x or not lo <= x <= hi:
            raise ValueError
        return round(float(x), des) if des else int(round(x))
    return f


def _joukosta(*arvot):
    def f(x):
        if x not in arvot:
            raise ValueError
        return x
    return f


def _lista(f, n):
    def g(x):
        if not isinstance(x, (list, tuple)) or len(x) > n:
            raise ValueError
        return [None if y is None else f(y) for y in x]
    return g


def _laite(x):
    if not isinstance(x, str) or not LAITEID.match(x):
        raise ValueError
    return x


def _tosi(x):
    if not isinstance(x, bool):
        raise ValueError
    return x


KUORMASYYT = ("mittari_ei_vastaa", "ei_laturin_tehoa", "tauko_kuorma", "pois_paalta", "paluu_tauolla", "palaamassa", "jatkuu", "virta_tuntematon", "tasapaino",
              "ei_vaihevirtoja_vienti", "lasku", "nousu_odottaa", "nosto", "kasin_tauko", "aikataulu_hoitaa", "ei_laturia", "muu")
OHJAAJASYYT = ("asetukset", "uusittu", "poistettu", "vanheni", "kaynnistys", "muu")
YHTEYSSYYT = ("aikakatkaisu", "yhteysvirhe", "palvelinvirhe", "hylatty", "muu")
#: 🔴 Komennoista kirjataan ajalla vain latauksen ja kuormanhallinnan tekniset: laturin virta ja laturin kytkin. «kayttaja» = kaikki muu sillan kautta tullut
#: (valo, kytkin, lämpö, media, lukko, kamera): niistä vain epäonnistuneiden tuntisumma ilman laitetta ja lajia, koska onnistunut komento kertoo, milloin kotona ollaan.
KOMENTOLAJIT = ("virta", "kytkin", "muu")
KOMENTOLAHTEET = ("kuorma", "aikataulu", "palvelin", "kayttaja")
TULOKSET = ("ok", "virhe", "suojattu")
#: 🔴 Hallintatehtävistä kirjataan VAIN nämä tekniset (kuorma, lataus, pörssi, lisäosan päivitys). Jokainen muu nimi (hälytin, läsnäolo, kamera, musiikki, kaiutin,
#: käyttäjät, …) kertoisi, mitä kotona tehdään ja milloin, joten sitä ei kirjata lainkaan. Uusi hallintatoiminto on oletuksena pois: se pitää lisätä tähän ja
#: palvelimen kotiloki.js:ään erikseen (tests/test_kotiloki.py käy koko HALLINTA_TOIMINNOT-luettelon läpi).
HALLINTA_KIRJATAAN = ("kuorma_hallinta", "kuorma_hallinta_poista", "kuorma_hallinta_tila", "lataus_aikataulu", "lataus_aikataulu_poista", "lataus_aikataulu_tila",
                      "alylataus_aseta", "porssi_saannot", "porssi_tila", "itsepaivita", "itsepaivita_palauta")
#: Lukutehtävät: sovellus pyytää ne, kun näkymä avataan, joten onnistunut kertoisi sovelluksen käyttöhetken. Vain epäonnistunut kirjataan.
HALLINTA_VAIN_VIRHE = ("kuorma_hallinta_tila", "lataus_aikataulu_tila", "porssi_tila")
VIIVELUOKAT = ("alle_50", "50_100", "100_200", "yli_200")
HAVIKKILUOKAT = ("0", "alle_1", "1_5", "5_20", "yli_20")
ANTENNILIPUT = ("este", "kuumuus", "paivitys", "moottori", "masto", "hidas_kaapeli", "pysakoity", "lammitys", "verkkovierailu", "lepotila")
KERUUT = ("alkoi", "loki_ei_luettavissa", "loki_tiedostosta", "loki_muistista", "levy_taynna", "levy_toimii", "puskuri_vioittunut", "rajattu")
A, W = _luku(0, 1000), _luku(-200_000, 200_000, 0)
AIKA = _luku(0, 4_102_444_800, 0)
#: laji → {kenttä: (tarkistin, pakollinen)}. 🔴 Uusi kenttä tai laji = uusi kysymys omistajalle (palvelimen linkkiRyhmat.js tunniste muuttuu).
KENTAT = {
    "loki": {"lahde": (lambda x: x if isinstance(x, str) and (x in (LAHDE_MUU, LAHDE_YDIN) or DOMAIN.match(x)) else _joukosta()(x), True), "luokka": (_joukosta(*LUOKKANIMET), True),
             "taso": (_joukosta(*TASOT), True), "n": (_luku(1, 10_000_000, 0), True), "eka": (AIKA, True), "vika": (AIKA, True)},
    "ha": {"mika": (_joukosta("kaynnistys", "pysahdys"), True), "siisti": (_tosi, False)},
    "laite": {"laite": (_laite, True), "mika": (_joukosta("katosi", "palasi"), True), "lk": (_joukosta(*LAITELUOKAT), True), "verkko": (_tosi, False), "alussa": (_tosi, False)},
    # Tiivis: asetus vain kun se eroaa rajasta, kytkin vain kun se on pois, palvelin vain kun se ei kuulu. n, ala_a ja yla_a = samaan riviin yhdistetyt muutokset.
    "kuorma": {"laturi": (_laite, False), "syy": (_joukosta(*KUORMASYYT), True), "raja_a": (A, False), "asetus_a": (A, False), "kytkin": (_tosi, False),
               "laturi_a": (_lista(A, 3), False), "laturi_w": (W, False), "mittari_a": (_lista(_luku(-1000, 1000), 3), False), "mittari_w": (W, False),
               "muu_a": (A, False), "vaihe": (_luku(1, 3, 0), False), "ika_s": (_luku(0, 10_000_000, 0), False), "palvelin": (_joukosta("kuuluu", "poissa", "palasi"), False),
               "n": (_luku(1, 100_000, 0), False), "ala_a": (A, False), "yla_a": (A, False)},
    "ohjaaja": {"laturi": (_laite, False), "kuka": (_joukosta("koti"), True), "mika": (_joukosta("alkoi", "loppui"), True), "syy": (_joukosta(*OHJAAJASYYT), True),
                "versio": (_luku(0, 10**12, 0), False), "sulake_a": (A, False), "vara_a": (A, False), "katto_a": (A, False)},
    "komento": {"lahde": (_joukosta(*KOMENTOLAHTEET), True), "laji": (_joukosta(*KOMENTOLAJIT), True), "arvo": (lambda x: x if x in ("on", "off") else A(x), False),
                "tulos": (_joukosta(*TULOKSET), True), "laite": (_laite, False), "n": (_luku(1, 100_000, 0), False)},
    "hallinta": {"toiminto": (_joukosta(*HALLINTA_KIRJATAAN), True), "ok": (_tosi, True), "ms": (_luku(0, 3_600_000, 0), False), "n": (_luku(1, 100_000, 0), False)},
    "lataus": {"mika": (_joukosta("asetettu", "poistettu"), True), "jaksoja": (_luku(0, 500, 0), False), "versio": (_luku(0, 10**12, 0), False)},
    "porssi": {"mika": (_joukosta("saannot", "ohjaus"), True), "saantoja": (_luku(0, 500, 0), False), "toimia": (_luku(0, 500, 0), False), "versio": (_luku(0, 10**12, 0), False)},
    "yhteys": {"mika": (_joukosta("poikki", "palasi"), True), "syy": (_joukosta(*YHTEYSSYYT), False), "kesto_s": (_luku(0, 10**8, 0), False)},
    "netti": {"lahde": (_joukosta("antenni", "reititin"), True), "mika": (_joukosta("poikki", "palasi"), True), "kesto_s": (_luku(0, 10**8, 0), False)},
    "antenni": {"mika": (_joukosta("tila", "uudelleenkaynnistys"), True), "viive": (_joukosta(*VIIVELUOKAT), False), "havikki": (_joukosta(*HAVIKKILUOKAT), False),
                "liput": (lambda x: sorted({_joukosta(*ANTENNILIPUT)(y) for y in (x if isinstance(x, (list, tuple)) else [None])}), False)},
    "keruu": {"mika": (_joukosta(*KERUUT), True), "tavua": (_luku(0, 10**12, 0), False)},
}
YHTEISET = ("l", "t", "k", "i", "n_", "m_")
#: Lajikohtainen kiintiö tavuina: vilkas laji (kuorma, loki) pudottaa vain OMIA vanhimpia rivejään, ei katkoja. Summa on alle MAX_TAVUA.
KIINTIOT = {"kuorma": 180_000, "loki": 70_000, "laite": 45_000, "komento": 30_000, "netti": 25_000, "antenni": 25_000, "yhteys": 20_000, "ha": 10_000, "ohjaaja": 10_000,
            "hallinta": 10_000, "porssi": 10_000, "lataus": 5_000, "keruu": 5_000}
#: Nämä lajit ovat syy kirjoittaa levylle aiemmin (TARKEA_S): katkot ja käynnistykset ovat juuri se, mitä sähkökatkon jälkeen halutaan nähdä.
TARKEAT = frozenset({"netti", "yhteys", "ha", "laite", "ohjaaja"})
SARJA = re.compile(r"^[0-9a-f]{8}$")


def puhdas(e):
    """Tapahtuma suljettuun muotoon tai None. 🔴 Toinen lukko: vain luettelon kentät luettelon arvoilla. Tuntematon kenttä putoaa, kelvoton pakollinen hylkää."""
    if not isinstance(e, dict) or e.get("l") not in KENTAT:
        return None
    ulos = {"l": e["l"]}
    try:
        ulos["t"] = AIKA(e.get("t"))
        for a in ("k", "i", "n_", "m_"):
            if e.get(a) is not None:
                ulos[a] = _luku(0, 10**12, 1 if a == "k" else 0)(e[a])
    except (ValueError, TypeError):
        return None
    for nimi, (f, pakko) in KENTAT[e["l"]].items():
        if e.get(nimi) is None:
            if pakko:
                return None
            continue
        try:
            ulos[nimi] = f(e[nimi])
        except (ValueError, TypeError):
            if pakko:
                return None
    if ulos["l"] == "komento" and ulos["lahde"] == "kayttaja":
        # 🔴 Käyttäjän komennosta ei jää laitetta, lajia, arvoa, onnistumista eikä tarkkaa aikaa: vain epäonnistuneiden määrä tasatunnille.
        if ulos["tulos"] == "ok" or ulos["t"] % TUNTI or ulos.get("k") is not None:
            return None
        ulos["laji"] = "muu"
        ulos.pop("laite", None)
        ulos.pop("arvo", None)
    if ulos["l"] == "hallinta" and ulos["ok"] and ulos["toiminto"] in HALLINTA_VAIN_VIRHE:
        return None      # 🔴 onnistunut lukutehtävä kertoisi, milloin sovellus avattiin
    return ulos


def uusi_sarja():
    """Puskurin satunnainen sarjatunnus. Tapahtuman tunniste alkaa sillä: tyhjästä alkava puskuri (vioittunut tiedosto, uusi valinta) ei koskaan käytä
    uudelleen tunnisteita, joilla palvelimella on jo rivejä."""
    return os.urandom(4).hex()


def summaa(osumat):
    """Luokitellut lokirivit [(aika, lahde, luokka, taso[, maara])] → tuntisummat [(tunti, lahde, luokka, taso, maara, eka, vika)]. Puhdas ja ajetaan säikeessä:
    tapahtumasilmukkaan jää vain yksi päivitys avainta kohti."""
    s = {}
    for o in osumat or ():
        t, la, lu, ta = o[:4]
        maara = o[4] if len(o) > 4 else 1
        if not isinstance(t, (int, float)) or isinstance(t, bool) or t != t:
            continue
        avain = (int(t // TUNTI) * TUNTI, la, lu, ta)
        v = s.get(avain)
        if v is None:
            s[avain] = [maara, int(t), int(t)]
        else:
            v[0] += maara
            v[1], v[2] = min(v[1], int(t)), max(v[2], int(t))
    return [(*a, *v) for a, v in sorted(s.items(), key=lambda x: x[0][0])]


class Rengas:
    """Rengaspuskuri: tapahtumat lisäysjärjestyksessä, kova katto (ikä, tavut, rivit, lajin kiintiö). Puhdas: kello annetaan. Levy on `tiedosto`-funktioissa.
    🐢 Jokainen lisäys ja päivitys on vakioaikainen: summarivit löytyvät hakemistosta avaimella, eikä yhtään riviä etsitä käymällä puskuria läpi."""

    def __init__(self):
        self.rivit = []
        self.tavua = 0
        self.lajit = {}              # laji → tavua
        self.sarja = uusi_sarja()
        self.nro = 0                 # kasvava järjestysnumero: tapahtuman pysyvä tunniste yhdessä sarjan ja istunnon kanssa
        self.muutos = 0              # kasvava muutosnumero: palvelin pyytää vain rivit, joiden `m_` on sen viimeksi näkemää suurempi
        self.istunto = 0             # käynnistyskerta
        self.istunnot = {}           # istunto → {"E": oikea aika − laskuri | None, "W": seinäkello − laskuri viimeksi}
        self.muuttunut = False
        self.tarkea = False          # viime kirjoituksen jälkeen on tullut katko tai käynnistys
        self.pudotettu = 0
        self.merkinta = None         # Home Assistantin merkintä, jonka vastaus kytki keruun (kotiloki_ha.py)
        self.ladattu = 0             # muutosnumero, joka oli levyllä tämän käynnistyskerran alkaessa: sitä suuremmat ovat tämän kerran rivejä
        self.levylla = True          # onko tämä käynnistyskerta levyllä. Levyltä ladattu puskuri ei lähetä mitään ennen ensimmäistä kirjoitusta (raportti)
        self._summat = {}            # avain → summarivi (lokin tuntisumma, käyttäjän epäonnistuneet komennot)
        self._viime = {}             # yhdistettävien tapahtumien viimeisin (komento, hallinta)
        self._elossa = set()         # puskurissa olevien rivien n_
        self.lukija = {}

    # ── levy ──
    def talteen(self):
        return {"versio": VERSIO, "sarja": self.sarja, "nro": self.nro, "muutos": self.muutos, "istunto": self.istunto,
                "istunnot": {str(k): v for k, v in self.istunnot.items()}, "lukija": self.lukija, "merkinta": self.merkinta, "rivit": self.rivit}

    def palauta(self, d, nyt):
        """Levyltä. Kelvoton sisältö → tyhjä puskuri UUDELLA sarjalla ja merkintä. Uusi käynnistyskerta alkaa aina."""
        ehja = isinstance(d, dict) and d.get("versio") == VERSIO and isinstance(d.get("rivit"), list) and isinstance(d.get("sarja"), str) and bool(SARJA.match(d["sarja"]))
        if ehja:
            self.sarja = d["sarja"]
            self.nro = d["nro"] if isinstance(d.get("nro"), int) else 0
            self.muutos = d["muutos"] if isinstance(d.get("muutos"), int) else 0
            self.istunto = d["istunto"] if isinstance(d.get("istunto"), int) else 0
            self.merkinta = d["merkinta"] if isinstance(d.get("merkinta"), str) and len(d["merkinta"]) <= 64 else None
            for k, v in (d.get("istunnot") or {}).items() if isinstance(d.get("istunnot"), dict) else ():
                if str(k).isdigit() and isinstance(v, dict):
                    self.istunnot[int(k)] = {"E": v.get("E") if isinstance(v.get("E"), (int, float)) else None, "W": v.get("W") if isinstance(v.get("W"), (int, float)) else None}
            self.lukija = d.get("lukija") if isinstance(d.get("lukija"), dict) else {}
            for r in d["rivit"]:
                p = puhdas(r)
                if p is None or "n_" not in p or p["n_"] in self._elossa:
                    continue
                p.setdefault("m_", 0)
                self._sisaan(p)
            self.nro = max([self.nro] + [r["n_"] for r in self.rivit])
            self.muutos = max([self.muutos] + [r["m_"] for r in self.rivit])
            self.ladattu = self.muutos
            self.levylla = False     # käynnistyskerran numero on vasta muistissa: sähkökatko nyt antaisi saman numeron uudestaan
        self.istunto += 1
        self.istunnot[self.istunto] = {"E": None, "W": None}
        if d is not None and not ehja:
            self.lisaa({"l": "keruu", "mika": "puskuri_vioittunut"}, nyt, 0.0)
        self._karsi(nyt)

    @staticmethod
    def _summa_avain(p):
        if p["l"] == "loki":
            return ("loki", p["t"], p["lahde"], p["luokka"], p["taso"])
        if p["l"] == "komento" and p["lahde"] == "kayttaja":
            return ("kayttaja", p["t"], p["tulos"])
        return None

    def _sisaan(self, p):
        koko = _koko(p)
        self.rivit.append(p)
        self.tavua += koko
        self.lajit[p["l"]] = self.lajit.get(p["l"], 0) + koko
        self._elossa.add(p["n_"])
        a = self._summa_avain(p)
        if a is not None:
            self._summat[a] = p

    def _ulos(self, p):
        """Kirjanpito riville, joka on juuri poistettu listasta."""
        koko = _koko(p)
        self.tavua -= koko
        self.lajit[p["l"]] = self.lajit.get(p["l"], 0) - koko
        self._elossa.discard(p["n_"])
        a = self._summa_avain(p)
        if a is not None and self._summat.get(a) is p:
            del self._summat[a]
        self.pudotettu += 1
        self.muuttunut = True

    # ── kello ──
    def palvelimen_aika(self, oikea, laskuri):
        """Palvelimen kello kuultiin: tämän käynnistyskerran oikea aika = laskuri + E."""
        if isinstance(oikea, (int, float)) and oikea > AIKA_VAHINTAAN:
            s = self.istunnot.setdefault(self.istunto, {"E": None, "W": None})
            eka = s["E"] is None
            if eka or abs(s["E"] - (oikea - laskuri)) > 2:
                s["E"] = oikea - laskuri
                self.muuttunut = True
            if eka:
                # Tämän käynnistyskerran jo lähetetyt rivit olivat varmistamattomalla ajalla: ne lähtevät uudestaan oikealla.
                for r in self.rivit:
                    if r.get("i") == self.istunto and r.get("k") is not None:
                        self.muutos += 1
                        r["m_"] = self.muutos

    def oikea_aika(self, e):
        """→ (aika, lähde): «palvelin» = laskettu palvelimen kellosta, «laite» = kodin oma kello (varmistamaton)."""
        s = self.istunnot.get(e.get("i")) or {}
        k = e.get("k")
        if k is not None and s.get("E") is not None:
            return k + s["E"], "palvelin"
        if k is not None and s.get("W") is not None and abs((e["t"] - k) - s["W"]) > 60:
            return k + s["W"], "laite"       # kello siirtyi kesken käynnistyskerran: viimeisin ero on todennäköisimmin haettu netistä
        return e["t"], "laite"

    # ── lisäys ──
    def lisaa(self, e, nyt, laskuri):
        """Uusi tapahtuma (aika `nyt`, ellei `t` ole annettu). Palauttaa tallennetun tapahtuman tai None (hylätty)."""
        p = puhdas({**e, "t": e.get("t", nyt), "k": laskuri if "t" not in e else None, "i": self.istunto, "n_": self.nro + 1, "m_": self.muutos + 1})
        if p is None:
            return None
        self.nro += 1
        self.muutos += 1
        s = self.istunnot.setdefault(self.istunto, {"E": None, "W": None})
        if "t" not in e:
            s["W"] = nyt - laskuri
        self._sisaan(p)
        self.muuttunut = True
        if p["l"] in TARKEAT:
            self.tarkea = True
        # Lajin kiintiö: laji pudottaa omia vanhimpiaan. Vanhin on lähellä alkua, joten haku on lyhyt.
        katto = KIINTIOT.get(p["l"], 5_000)
        while self.lajit.get(p["l"], 0) > katto:
            i = next((j for j, r in enumerate(self.rivit) if r["l"] == p["l"]), None)
            if i is None or self.rivit[i] is p:
                break
            self._ulos(self.rivit.pop(i))
        self._karsi(nyt)
        return p

    def paivita(self, r, muutokset):
        """Puskurissa olevan rivin kentät paikallaan (määrä kasvaa, vaihteluväli levenee). Rivi lähtee palvelimelle uudestaan. False = rivi on jo pudonnut."""
        if r is None or r.get("n_") not in self._elossa:
            return False
        uusi = puhdas({**r, **muutokset})
        if uusi is None:
            return False
        vanha = _koko(r)
        self.muutos += 1
        r.update(uusi)
        r["m_"] = self.muutos
        ero = _koko(r) - vanha
        self.tavua += ero
        self.lajit[r["l"]] = self.lajit.get(r["l"], 0) + ero
        self.muuttunut = True
        return True

    def toista(self, avain, e, nyt, laskuri, vali_s=300):
        """Sama tapahtuma uudestaan `vali_s` sisällä kasvattaa määrää `n` eikä tee uutta riviä (komennot, hallintatehtävät)."""
        v = self._viime.get(avain)
        if v is not None and 0 <= nyt - v[1] <= vali_s and self.paivita(v[0], {"n": int(v[0].get("n", 1)) + 1}):
            return v[0]
        p = self.lisaa(e, nyt, laskuri)
        if p is not None:
            self._viime[avain] = (p, nyt)
            if len(self._viime) > 200:
                self._viime.pop(next(iter(self._viime)))
        return p

    def _summaan(self, avain, pohja, maara, eka, vika, nyt, laskuri):
        r = self._summat.get(avain)
        if r is None:
            return self.lisaa({**pohja, "n": maara, **({"eka": eka, "vika": vika} if eka is not None else {})}, nyt, laskuri)
        m = {"n": min(int(r.get("n", 1)) + maara, 10_000_000 if r["l"] == "loki" else 100_000)}
        if eka is not None:
            m["eka"], m["vika"] = min(r["eka"], eka), max(r["vika"], vika)
        self.paivita(r, m)
        return r

    def loki(self, summat, nyt, laskuri):
        """Tuntisummat (`summaa`) puskuriin: sama tunti, lähde, luokka ja taso päivittyy samalle riville. Yksi hakemistohaku summaa kohti."""
        if summat and len(summat[0]) < 7:
            summat = summaa(summat)
        for tunti, la, lu, ta, maara, eka, vika in (summat or ())[-SUMMIA_KERRALLA:]:
            self._summaan(("loki", tunti, la, lu, ta), {"l": "loki", "t": tunti, "lahde": la, "luokka": lu, "taso": ta}, maara, eka, vika, nyt, laskuri)

    def kayttajakomento(self, tulos, nyt, laskuri):
        """Sillan kautta tullut muu kuin latauksen komento epäonnistui: tuntisumma ilman laitetta, lajia ja tarkkaa aikaa. Onnistunutta ei kirjata."""
        if tulos not in ("virhe", "suojattu") or not isinstance(nyt, (int, float)):
            return None
        tunti = int(nyt // TUNTI) * TUNTI
        return self._summaan(("kayttaja", tunti, tulos), {"l": "komento", "t": tunti, "lahde": "kayttaja", "laji": "muu", "tulos": tulos}, 1, None, None, nyt, laskuri)

    def _karsi(self, nyt):
        k = 0
        if isinstance(nyt, (int, float)) and nyt > AIKA_VAHINTAAN:
            # Ikä lasketaan vain, kun oma kello on uskottava: väärä kello ei saa tyhjentää puskuria. Rivit ovat lisäysjärjestyksessä, joten vanhat ovat alussa.
            raja = nyt - SAILYY_S
            while k < len(self.rivit) and self.oikea_aika(self.rivit[k])[0] < raja:
                k += 1
        tavua = self.tavua - sum(_koko(r) for r in self.rivit[:k])
        while k < len(self.rivit) and (tavua > MAX_TAVUA or len(self.rivit) - k > MAX_RIVEJA):
            tavua -= _koko(self.rivit[k])
            k += 1
        if k:
            pois = self.rivit[:k]
            del self.rivit[:k]
            for r in pois:
                self._ulos(r)
            elossa = {r.get("i") for r in self.rivit} | {self.istunto}
            for i in [i for i in self.istunnot if i not in elossa]:
                del self.istunnot[i]

    # ── tulos ──
    def raportti(self, nyt, tiedot=None):
        """Palvelimelle yksi sivu: rivit, jotka ovat muuttuneet palvelimen viimeksi näkemän kohdan jälkeen, vanhin muutos ensin, enintään VASTAUS_TAVUA.
        `tiedot` = {sarja, kohta, kerta?, tavua?}. Eri sarja (puskuri on alkanut alusta) tai puuttuva kohta → alusta. `jatkuu` = lisää on, pyydä uudestaan `kohta`sta.
        ⚡ SÄHKÖKATKO: muutosnumerot, joita ei ehditty kirjoittaa levylle, annetaan seuraavalla käynnistyskerralla uusille riveille. Palvelimen `kohta` toiselta
        käynnistyskerralta (`kerta` ≠ tämä, tai puuttuu) rajataan siksi levyltä ladattuun arvoon: tämän kerran jokainen rivi lähtee, eikä katkon jälkeistä jää väliin.
        🔴 Mitään ei lähetetä ennen kuin tämä käynnistyskerta on levyllä (`levylla`): muuten katko antaisi saman käynnistyskerran numeron uusille riveille ja
        palvelimen vanhat rivit ylikirjoittuisivat."""
        if not self.levylla:
            return {"versio": VERSIO, "sarja": None, "kerta": None, "kohta": 0, "jatkuu": False, "tapahtumat": [], "riveja": len(self.rivit), "tavua": self.tavua,
                    "pudotettu": self.pudotettu, "vanhin": None, "kello_varmistettu": False, "sailyy_s": SAILYY_S, "odottaa_levya": True}
        self._karsi(nyt)
        t = tiedot if isinstance(tiedot, dict) else {}
        kohta = t["kohta"] if t.get("sarja") == self.sarja and isinstance(t.get("kohta"), int) and not isinstance(t.get("kohta"), bool) and t["kohta"] >= 0 else 0
        if t.get("kerta") != self.istunto or isinstance(t.get("kerta"), bool):
            kohta = min(kohta, self.ladattu)
        if kohta > self.muutos:
            kohta = 0
        katto = t.get("tavua")
        katto = max(VASTAUS_VAHINTAAN, min(VASTAUS_TAVUA, int(katto))) if isinstance(katto, (int, float)) and not isinstance(katto, bool) and katto == katto else VASTAUS_TAVUA
        uudet = sorted((r for r in self.rivit if r["m_"] > kohta), key=lambda r: r["m_"])
        ulos, tavua, jatkuu = [], 0, False
        for r in uudet:
            aika, kello = self.oikea_aika(r)
            e = {a: v for a, v in r.items() if a not in ("k", "i", "n_", "m_")}
            if r["l"] != "loki" and r.get("lahde") != "kayttaja":       # summarivin aika on tasatunti
                e["t"] = int(round(aika))
                if kello != "palvelin":
                    e["kello"] = "laite"
            e["id"] = f"{self.sarja}-{r.get('i', 0)}-{r['n_']}"
            koko = _koko(e) + 1
            if ulos and (tavua + koko > katto or len(ulos) >= VASTAUS_RIVEJA):
                jatkuu = True
                break
            ulos.append(e)
            tavua += koko
            kohta = r["m_"]
        s = self.istunnot.get(self.istunto) or {}
        return {"versio": VERSIO, "sarja": self.sarja, "kerta": self.istunto, "kohta": kohta if jatkuu or ulos else self.muutos, "jatkuu": jatkuu, "tapahtumat": ulos, "riveja": len(self.rivit),
                "tavua": self.tavua, "pudotettu": self.pudotettu, "vanhin": int(self.oikea_aika(self.rivit[0])[0]) if self.rivit else None,
                "kello_varmistettu": s.get("E") is not None, "sailyy_s": SAILYY_S}


def _koko(e):
    return len(json.dumps(e, separators=(",", ":"), ensure_ascii=False))


def kirjoita(polku, rengas):
    """Puskuri levylle kerralla (väliaikainen tiedosto ja vaihto). Levy täynnä tai muu virhe → 0, puskuri jää muistiin. Ei heitä. → kirjoitetut tavut."""
    tmp = polku + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(rengas.talteen(), f, separators=(",", ":"), ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
            koko = f.tell()
        os.replace(tmp, polku)
        rengas.levylla = True
        return max(koko, 1)
    except (OSError, ValueError, TypeError, RuntimeError):
        try:
            os.remove(tmp)
        except OSError:
            pass
        return 0


def lue(polku):
    """Levyltä: sanakirja, None (ei tiedostoa) tai False (vioittunut)."""
    try:
        with open(polku, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        return False


def avaa(polku, nyt):
    """Levyn puskuri valmiiksi Renkaaksi (ajetaan säikeessä: megatavun jäsennys ei kuulu tapahtumasilmukkaan). None = tiedostoa ei ole = valintaa ei ole tehty."""
    d = lue(polku)
    if d is None:
        return None
    r = Rengas()
    r.palauta(d if isinstance(d, dict) else {}, nyt)
    kirjoita(polku, r)      # ⚡ uusi käynnistyskerta levylle HETI, ennen kuin mitään lähetetään. Epäonnistui → `levylla` jää epätodeksi, eikä raportti lähetä mitään.
    return r


def tiedoston_merkinta(polku):
    """Levyllä olevan puskurin kytkenyt Home Assistantin merkintä tai None. Ei heitä."""
    d = lue(polku)
    return d.get("merkinta") if isinstance(d, dict) and isinstance(d.get("merkinta"), str) else None


def poista(polku):
    for p in (polku, polku + ".tmp"):
        try:
            os.remove(p)
        except OSError:
            pass


class Levy:
    """💾 Levykirjoitusten vuorokausibudjetti (SD-kortti). Tavallisesti KIRJOITUS_S välein, katkon tai käynnistyksen jälkeen jo TARKEA_S päästä,
    mutta yhteensä enintään LEVY_VRK_TAVUA vuorokaudessa. Puhdas: laskuri annetaan."""

    def __init__(self):
        self.kirjoitukset = []       # [(laskuri, tavua)]
        self.viime = -1e12

    def vrk(self, laskuri):
        self.kirjoitukset = [x for x in self.kirjoitukset if laskuri - x[0] < 86400]
        return sum(x[1] for x in self.kirjoitukset)

    def saako(self, laskuri, arvio, tarkea):
        if self.vrk(laskuri) + arvio > LEVY_VRK_TAVUA:
            return False
        return laskuri - self.viime >= (TARKEA_S if tarkea else KIRJOITUS_S)

    def kirjattu(self, laskuri, tavua):
        self.viime = laskuri
        self.kirjoitukset.append((laskuri, tavua))


# ── Lupa (sillan vastauksen `kotiloki`) ──
class Lupa:
    """True = kerää. False (nimenomainen) = pois ja puskuri pois heti. Puuttuu = ei tiedetä: keruu seis PUUTTUU_PYSAYTYS_S jälkeen, puskuri pois POISTO_S jälkeen."""

    def __init__(self):
        self.paalla = False
        self.puuttunut = None       # tasainen laskuri, jolloin kenttä alkoi puuttua
        self.kielletty = False      # nimenomainen kielto on jo käsitelty (puskuri poistettu)

    def vastaus(self, arvo, laskuri):
        """→ "kaynnista" | "pysayta" | "poista" | None."""
        if arvo is True:
            self.puuttunut, self.kielletty = None, False
            if not self.paalla:
                self.paalla = True
                return "kaynnista"
            return None
        if arvo is False:
            self.puuttunut = None
            uusi, self.paalla, self.kielletty = not self.kielletty, False, True
            return "poista" if uusi else None
        if self.puuttunut is None:
            self.puuttunut = laskuri
        ika = laskuri - self.puuttunut
        if ika >= POISTO_S:
            self.paalla = False
            self.puuttunut = laskuri
            return "poista"
        if self.paalla and ika >= PUUTTUU_PYSAYTYS_S:
            self.paalla = False
            return "pysayta"
        return None


# ── Kuormanhallinnan jälki ──
KATKOLUOKKA = frozenset({"mittari_ei_vastaa", "virta_tuntematon", "ei_laturin_tehoa"})
TAUKOLUOKKA = frozenset({"tauko_kuorma", "pois_paalta", "paluu_tauolla", "kasin_tauko", "aikataulu_hoitaa", "ei_laturia"})
KUORMA_PURSKE, KUORMA_TAYTTO_S, LASKU_A = 12, 2700, 3


def kuormajalki(r, lukemat, asetus_a, kytkin_paalla):
    """Kuormanhallinnan yhden laturin tila → tapahtuman kentät TIIVIINÄ. `r` = KuormaHallinta.a[eid], `lukemat` = {"mittari": [(arvo, ika)], "laturi": [(arvo, ika)]}.
    Laturin OMA lukema on mukana sellaisenaan: jos se on selvästi pienempi kuin asetettu virta, laturin mittaukseksi on valittu väärä anturi (2.1.2027).
    Pois jätetään se, minkä voi päätellä: asetus, joka on sama kuin raja; kytkin, joka on päällä; palvelin, joka kuuluu; tuore mittarin ikä. Sulake ja vara ovat ohjaajan rivillä."""
    v = r.get("viimeisin") or {}
    syy = r.get("tila")
    raja = v.get("tavoite_a")
    e = {"syy": syy if syy in KUORMASYYT else "muu", "raja_a": raja, "muu_a": v.get("muu_a"), "vaihe": v.get("rajaava_vaihe")}
    luku = lambda x: isinstance(x, (int, float)) and not isinstance(x, bool)  # noqa: E731
    if luku(asetus_a) and not (luku(raja) and abs(asetus_a - raja) < 0.5):
        e["asetus_a"] = asetus_a
    if kytkin_paalla is False:
        e["kytkin"] = False
    ika = v.get("mittari_ika_s")
    if luku(ika) and ika >= 30:
        e["ika_s"] = ika
    arvot = lambda l: [x[0] if isinstance(x, (list, tuple)) and x else None for x in (l or [])]  # noqa: E731
    m, la = arvot(lukemat.get("mittari")), arvot(lukemat.get("laturi"))
    if r.get("mittari_laji") == "vaiheet":
        e["mittari_a"] = m
    elif m:
        e["mittari_w"] = m[0]
    if r.get("laturi_laji") == "vaiheet":
        e["laturi_a"] = la
    elif la:
        e["laturi_w"] = la[0]
    k = r.get("katko")
    if k:
        e["palvelin"] = "poissa" if k.get("paluu") is None else "palasi"
    return e


def kuorma_avain(e):
    """Muutoskohta: syy, raja, kytkin tai palvelimen tila vaihtui. Muun kuorman heilunta ja rajaavan vaiheen vaihtuminen eivät ole muutoksia."""
    f = lambda x: None if x is None else int(round(x))  # noqa: E731
    return (e.get("syy"), f(e.get("raja_a")), e.get("kytkin", True), e.get("palvelin", "kuuluu"))


def _syyluokka(syy):
    return "katko" if syy in KATKOLUOKKA else "tauko" if syy in TAUKOLUOKKA else "saato"


class Kuormatiivis:
    """Kuormarivit harvaksi: rivi syntyy vain muutoskohdassa, ja rivejä saa syntyä laturia kohti KUORMA_PURSKE peräkkäin ja sen jälkeen yksi KUORMA_TAYTTO_S välein.
    Kun vara on käytetty, muutos yhdistetään edelliseen riviin (`n` kasvaa, `ala_a`–`yla_a` kertoo rajan vaihteluvälin). Varoja on kolme, jottei yksi vie toisen tilaa:
    «tila» (katko alkaa tai loppuu, tauko, palvelin katoaa tai palaa, kytkin), «lasku» (raja laskee vähintään LASKU_A) ja «saato» (kaikki muu).
    Näin vilkkainkin laturi tekee viikossa enintään 3 × (KUORMA_PURSKE + 7 vrk / KUORMA_TAYTTO_S) = 708 riviä. Puhdas: laskuri annetaan."""

    def __init__(self):
        self.tila = {}

    def unohda(self, avain):
        self.tila.pop(avain, None)

    def kirjaa(self, rengas, avain, laturi, e, nyt, laskuri):
        """→ uusi rivi, yhdistetty rivi tai None (ei muutosta)."""
        s = self.tila.get(avain)
        k = kuorma_avain(e)
        if s is not None and s["k"] == k:
            return None
        raja = k[1]
        if s is None:
            s = self.tila[avain] = {"k": None, "rivi": None, "vara": {x: [float(KUORMA_PURSKE), laskuri] for x in ("tila", "lasku", "saato")}, "odottaa": 0}
            laji = "tila"
        else:
            ek = s["k"]
            laji = ("tila" if _syyluokka(k[0]) != _syyluokka(ek[0]) or k[2] != ek[2] or k[3] != ek[3]
                    else "lasku" if raja is not None and ek[1] is not None and raja <= ek[1] - LASKU_A else "saato")
        s["k"] = k
        vara = s["vara"][laji]
        vara[0], vara[1] = min(float(KUORMA_PURSKE), vara[0] + max(0.0, laskuri - vara[1]) / KUORMA_TAYTTO_S), laskuri
        if vara[0] >= 1:
            vara[0] -= 1
            lisa = {"n": s["odottaa"] + 1} if s["odottaa"] else {}
            p = rengas.lisaa({"l": "kuorma", "laturi": laturi, **e, **lisa}, nyt, laskuri)
            if p is not None:
                s["rivi"], s["odottaa"] = p, 0
            return p
        r = s["rivi"]
        rajat = [x for x in (r.get("ala_a"), r.get("yla_a"), r.get("raja_a"), raja) if isinstance(x, (int, float))] if r else []
        m = {"n": int(r.get("n", 1)) + 1, **({"ala_a": min(rajat), "yla_a": max(rajat)} if rajat else {})} if r else {}
        if r is not None and rengas.paivita(r, m):
            return r
        s["odottaa"] += 1           # rivi on jo pudonnut puskurista: muutos lasketaan seuraavaan
        return None


# ── Antenni (Starlink) ──
def viiveluokka(ms):
    if not isinstance(ms, (int, float)) or isinstance(ms, bool) or ms != ms or ms < 0:
        return None
    return "alle_50" if ms < 50 else "50_100" if ms < 100 else "100_200" if ms < 200 else "yli_200"


def havikkiluokka(pros):
    if not isinstance(pros, (int, float)) or isinstance(pros, bool) or pros != pros or pros < 0:
        return None
    return "0" if pros < 0.05 else "alle_1" if pros < 1 else "1_5" if pros < 5 else "5_20" if pros < 20 else "yli_20"


#: Starlink-integraation tunnisteen loppu → lippu. Tunniste on «<antennin id>_<key>» (homeassistant/components/starlink/entity.py); avaimet on tarkistettu
#: Home Assistant 2026.2.3:n lähteestä (binary_sensor.py, switch.py). Sijaintia kertovia arvoja (azimuth, elevation, device_location, unexpected_location) ei lueta.
ANTENNI_BINAARIT = {"currently_obstructed": "este", "thermal_throttle": "kuumuus", "update": "paivitys", "motors_stuck": "moottori", "mast_near_vertical": "masto",
                    "slow_ethernet": "hidas_kaapeli", "heating": "lammitys", "roaming": "verkkovierailu", "power_save_idle": "lepotila"}
#: Sama kytkimille (switch.py): antenni on pysäköity.
ANTENNI_KYTKIMET = {"stowed": "pysakoity"}
#: Mittarit (sensor.py): viive ms, hävikki prosentteina, viimeisin käynnistys aikaleimana.
ANTENNI_MITTARIT = {"ping": "viive_ms", "ping_drop_rate": "havikki_pros", "last_boot_time": "kaynnistetty"}
KAYNNISTYS_HYPPY_S = 120


class Netti:
    """Antennin ja reitittimen yhteys ja antennin tila muutoskohtina. Puhdas: näyte annetaan, tapahtumat palautetaan."""

    def __init__(self):
        self.yhteys = {}        # lahde → (tila, laskuri katkon alkaessa)
        self.tila = None
        self.kaynnistys = None

    def nayte(self, laskuri, lahteet, antenni=None):
        """`lahteet` = {"antenni"|"reititin": True|False|None}; `antenni` = {"viive_ms", "havikki_pros", "liput": [..], "kaynnistetty": epoch|None} tai None."""
        ulos = []
        for la in ("antenni", "reititin"):
            y = (lahteet or {}).get(la)
            if y is None:
                continue        # puuttuva tieto ei aloita eikä päätä katkoa
            vanha = self.yhteys.get(la)
            if vanha is None:
                self.yhteys[la] = (y, laskuri)
                if y is False:
                    ulos.append({"l": "netti", "lahde": la, "mika": "poikki"})
            elif vanha[0] != y:
                self.yhteys[la] = (y, laskuri)
                ulos.append({"l": "netti", "lahde": la, "mika": "palasi", "kesto_s": max(0, laskuri - vanha[1])} if y else {"l": "netti", "lahde": la, "mika": "poikki"})
        if isinstance(antenni, dict):
            tila = (viiveluokka(antenni.get("viive_ms")), havikkiluokka(antenni.get("havikki_pros")), tuple(sorted({x for x in antenni.get("liput") or () if x in ANTENNILIPUT})))
            if tila != self.tila:
                tyhja, self.tila = self.tila is None and tila == (None, None, ()), tila
                if not tyhja:
                    ulos.append({"l": "antenni", "mika": "tila", "viive": tila[0], "havikki": tila[1], "liput": list(tila[2])})
            k = antenni.get("kaynnistetty")
            if isinstance(k, (int, float)) and not isinstance(k, bool):
                if self.kaynnistys is not None and k - self.kaynnistys > KAYNNISTYS_HYPPY_S:
                    ulos.append({"l": "antenni", "mika": "uudelleenkaynnistys"})
                self.kaynnistys = k if self.kaynnistys is None else max(self.kaynnistys, k)
        return ulos


class Palvelinyhteys:
    """Yhteys Klevran palvelimeen muutoskohtina."""

    def __init__(self):
        self.poikki = None      # (laskuri, syy)

    def virhe(self, laskuri, syy):
        if self.poikki is None:
            self.poikki = (laskuri, syy)
            return {"l": "yhteys", "mika": "poikki", "syy": syy if syy in YHTEYSSYYT else "muu"}
        return None

    def onnistui(self, laskuri):
        if self.poikki is not None:
            alku, self.poikki = self.poikki[0], None
            return {"l": "yhteys", "mika": "palasi", "kesto_s": max(0, laskuri - alku)}
        return None


def yhteyssyy(poikkeus) -> str:
    """Poikkeuksen LUOKKA suljettuun luetteloon. Poikkeuksen tekstiä ei lueta."""
    n = type(poikkeus).__name__.lower()
    if "timeout" in n:
        return "aikakatkaisu"
    if isinstance(poikkeus, RuntimeError) and str(poikkeus)[:6] == "HTTP 5":
        return "palvelinvirhe"
    if any(x in n for x in ("connect", "disconnect", "client", "oserror", "dns", "ssl", "payload")):
        return "yhteysvirhe"
    return "muu"


def ajot(rivit) -> list:
    """Tallentimen recorder_runs [(alku, loppu, suljettu_vaarin)] → käynnistykset ja pysähdykset. Ajat ovat UTC:tä (aikavyöhykkeetön = UTC). Sarake on `closed_incorrect` (tarkistettu Home Assistant 2026.2.3:a vasten, tests_ha/test_kotiloki_ha.py).
    Väärin suljetun ajon loppu on hetki, jolloin Home Assistant seuraavan kerran käynnistyi ja huomasi asian: oikea pysähdys oli sitä ennen (`siisti: false`)."""
    def aika(x):
        if isinstance(x, datetime):
            return (x if x.tzinfo else x.replace(tzinfo=timezone.utc)).timestamp()
        return float(x) if isinstance(x, (int, float)) and not isinstance(x, bool) else None

    ulos = []
    for r in rivit or ():
        try:
            alku, loppu, vaarin = aika(r[0]), aika(r[1]), r[2] is True
        except (IndexError, TypeError):
            continue
        if alku is not None:
            ulos.append({"l": "ha", "t": int(alku), "mika": "kaynnistys"})
        if loppu is not None:
            ulos.append({"l": "ha", "t": int(loppu), "mika": "pysahdys", "siisti": not vaarin})
    return ulos
