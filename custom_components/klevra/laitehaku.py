"""🔎 LAITTEEN HAKU LÄHIVERKOSTA («Palvelin»-kenttä ilman IP-osoitetta) [Niko 18.12.2026 klo 8.47: «Vallox löytyy lähiverkosta
automaattisesti ja IP-osoitetta ei tarvitse syöttää»; Home 1].

Tausta (HA core, luettu lähteestä): Valloxin `manifest.json` ei sisällä zeroconf-, dhcp- eikä ssdp-kohtaa, joten Home Assistant
ei löydä Valloxia itse; config flow vaatii `host`-kentän IP-osoitteena ja validoi sen WebSocket-kutsulla ws://<ip>/ (portti 80).
Siksi haku tehdään tässä: käyttäjän painaessa «Etsi lähiverkosta» kokeillaan VAIN kodin oman aliverkon osoitteet.
Valloxilla aliverkko on enintään /22 (Niko 31.12.2026: reititin antoi koneelle osoitteen kodin /22-verkon toisesta /24-osasta).

🔴 RAJAT (verkon skannaus on käyttäjän pyytämä, kapea ja kertaluonteinen):
  · vain RFC1918-aliverkko, jossa HA itse on (HA:n oma verkkoadapteri), enintään 254 osoitetta (Vallox 1022), ei Supervisorin/Dockerin sisäverkkoa
  · vain yksi portti kohdetta kohti (Vallox: 80), lyhyt aikaraja ja rajattu rinnakkaisuus; koko haulle yläraja
  · ei tallenna mitään, ei taustaskannausta, ei muita portteja eikä muita pyyntöjä kuin WebSocket-kättely polkuun `/`
  · kohde tunnistetaan WebSocket-kättelyllä (HTTP 101) ja, jos integraation kirjasto on asennettu, kirjaston omalla lukukutsulla.
    Pelkkä avoin portti 80 ei riitä: reitittimet ja tulostimet eivät hyväksy WebSocket-kättelyä polkuun `/`.
Yleiskäyttöinen: `KOHTEET`-taulukkoon lisätään yksi rivi per integraatio, jonka config flow kysyy IP-osoitetta.

Puhtaat funktiot (`aliverkon_osoitteet`, `kattelypyynto`, `kattely_onnistui`) ovat testattavissa ilman Home Assistantia.
"""
import asyncio
import base64
import ipaddress
import json
import os

# domain → { portti, polku, kirjasto: (moduuli, luokka, lukukutsu) | None }
KOHTEET = {
    "vallox": {"portti": 80, "polku": "/", "min_prefix": 22, "kirjasto": ("vallox_websocket_api", "Vallox", "fetch_metric_data")},
}

ALIVERKKO_MAX = 254
MIN_PREFIX = 24             # KOHTEET-rivin `min_prefix` voi laajentaa kodin oman verkon kokoon
YHTEYS_AIKARAJA = 0.8      # s / osoite (paikallinen verkko vastaa millisekunneissa)
RINNAKKAIN = 48
HAKU_AIKARAJA = 25.0       # s koko haulle
VARMISTUS_AIKARAJA = 8.0   # s kirjaston lukukutsulle

# Supervisorin ja Dockerin sisäverkot eivät ole kodin lähiverkko.
SISAISET = (ipaddress.ip_network("172.30.32.0/23"), ipaddress.ip_network("172.17.0.0/16"), ipaddress.ip_network("172.18.0.0/16"))


def aliverkon_osoitteet(osoite, prefix=24, min_prefix=MIN_PREFIX):
    """HA:n oma IPv4-osoite → saman /24-aliverkon muut osoitteet (ei verkko-, yleislähetys- eikä omaa osoitetta).

    Palauttaa [] (ei skannata), jos osoite ei ole yksityinen RFC1918-osoite, on loopback/link-local, kuuluu Dockerin/Supervisorin
    sisäverkkoon tai osoite on virheellinen. Aliverkko on enintään /`min_prefix` (pienempi prefix ei laajenna hakua). HA:n oma /24 ensin."""
    try:
        ip = ipaddress.ip_address(str(osoite))
    except ValueError:
        return []
    if ip.version != 4 or not ip.is_private or ip.is_loopback or ip.is_link_local:
        return []
    if any(ip in n for n in SISAISET):
        return []
    try:
        p = int(prefix)
    except (TypeError, ValueError):
        p = 24
    # prefix pienempi kuin min_prefix (esim. /16) ei laajenna hakua; suurempi (esim. /28) kutistaa sen.
    p = max(min_prefix, min(p, 30))
    verkko = ipaddress.ip_network(f"{ip}/{p}", strict=False)
    oma = ipaddress.ip_network(f"{ip}/24", strict=False)
    ulos = [str(h) for h in sorted(verkko.hosts(), key=lambda h: h not in oma) if h != ip]
    return ulos[:max(ALIVERKKO_MAX, 2 ** (32 - p) - 2)]


def kattelypyynto(host, polku="/", avain=None):
    """HTTP-pyyntö WebSocket-kättelyyn (RFC 6455). Avain annetaan testille; muuten satunnainen."""
    avain = avain or base64.b64encode(os.urandom(16)).decode()
    return (
        f"GET {polku} HTTP/1.1\r\nHost: {host}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
        f"Sec-WebSocket-Key: {avain}\r\nSec-WebSocket-Version: 13\r\n\r\n"
    ).encode()


def kattely_onnistui(vastaus):
    """Palvelin hyväksyi WebSocket-kättelyn: tilarivi «HTTP/1.1 101»."""
    rivi = bytes(vastaus or b"").split(b"\r\n", 1)[0].decode("latin-1", "replace").strip()
    osat = rivi.split(" ", 2)
    return len(osat) >= 2 and osat[0].startswith("HTTP/1.") and osat[1] == "101"


async def _kokeile(host, portti, polku, aikaraja=YHTEYS_AIKARAJA):
    """True, jos osoite hyväksyy WebSocket-kättelyn polkuun. Mikä tahansa virhe tai aikaraja = False."""
    kirjoittaja = None
    try:
        lukija, kirjoittaja = await asyncio.wait_for(asyncio.open_connection(host, portti), aikaraja)
        kirjoittaja.write(kattelypyynto(host, polku))
        await asyncio.wait_for(kirjoittaja.drain(), aikaraja)
        vastaus = await asyncio.wait_for(lukija.read(200), aikaraja)
        return kattely_onnistui(vastaus)
    except Exception:  # noqa: BLE001  verkko-, aikaraja- ja protokollavirheet = ei löytynyt
        return False
    finally:
        if kirjoittaja is not None:
            try:
                kirjoittaja.close()
            except Exception:  # noqa: BLE001
                pass


async def skannaa(osoitteet, portti, polku="/", kokeile=None, rinnakkain=RINNAKKAIN, aikaraja=HAKU_AIKARAJA):
    """Osoitteet, jotka hyväksyvät kättelyn. Rinnakkaisuus rajattu, koko haulla yläraja; keskeytynyt haku palauttaa löydetyt."""
    kokeile = kokeile or _kokeile
    portti_rajoitin = asyncio.Semaphore(max(1, int(rinnakkain)))
    loydetyt = []

    async def yksi(host):
        async with portti_rajoitin:
            if await kokeile(host, portti, polku):
                loydetyt.append(host)

    tehtavat = [asyncio.ensure_future(yksi(h)) for h in osoitteet]
    try:
        await asyncio.wait_for(asyncio.gather(*tehtavat, return_exceptions=True), aikaraja)
    except asyncio.TimeoutError:
        for t in tehtavat:
            t.cancel()
    return sorted(loydetyt, key=lambda h: tuple(int(x) for x in h.split(".")))


async def varmista(domain, host, tuonti=None, aikaraja=VARMISTUS_AIKARAJA):
    """Integraation oma kirjasto vahvistaa laitteen: True/False, tai None, jos kirjastoa ei ole asennettu (ei voida varmistaa)."""
    kohde = KOHTEET.get(domain) or {}
    kirjasto = kohde.get("kirjasto")
    if not kirjasto:
        return None
    moduuli, luokka, kutsu = kirjasto
    try:
        m = (tuonti or __import__)(moduuli)
        asiakas = getattr(m, luokka)(host)
    except Exception:  # noqa: BLE001  kirjastoa ei ole (integraatiota ei ole vielä ladattu) tai se ei alustu
        return None
    try:
        tulos = await asyncio.wait_for(getattr(asiakas, kutsu)(), aikaraja)
        return bool(tulos)
    except Exception:  # noqa: BLE001  laite ei vastaa kirjastolle → ei sama laite
        return False


async def vallox_uuid(host, tuonti=None, aikaraja=VARMISTUS_AIKARAJA):
    """Koneen oma pysyvä tunniste (uuid), jolla HA:n Vallox-integraatio tunnistaa laitteen. None, jos kone ei vastaa tai kirjastoa ei ole."""
    moduuli, luokka, kutsu = KOHTEET["vallox"]["kirjasto"]
    try:
        asiakas = getattr((tuonti or __import__)(moduuli), luokka)(host)
        u = getattr(await asyncio.wait_for(getattr(asiakas, kutsu)(), aikaraja), "uuid", None)
        return str(u).lower() if u else None
    except Exception:  # noqa: BLE001  ei vastaa = ei tunnistetta
        return None


async def hae(domain, osoitteet_ja_prefixit, skanneri=None, varmistaja=None):
    """Koko haku: alivertkon osoitteet → kättely → varmistus. Palauttaa {osoitteet, skannattu, aliverkot}; osoitteet = [{host, varmistettu}] (ei avainta `laitteet`: sovelluksen tuloksessa se on laiterekisteri).

    `osoitteet_ja_prefixit`: [(ip, prefix)] HA:n omista adaptereista. Vain tuetut domainit; muuten ValueError."""
    kohde = KOHTEET.get(domain)
    if not kohde:
        raise ValueError("laitehaku_ei_tuettu")
    skanneri = skanneri or skannaa
    varmistaja = varmistaja or varmista
    osoitteet, aliverkot, omat, pienin = [], [], set(), kohde.get("min_prefix", MIN_PREFIX)
    for ip, prefix in osoitteet_ja_prefixit:
        os_ = aliverkon_osoitteet(ip, prefix, pienin)
        if not os_:
            continue
        omat.add(str(ip))
        verkko = str(ipaddress.ip_network(f"{ip}/{max(pienin, min(int(prefix or 24), 30))}", strict=False))
        if verkko not in aliverkot:
            aliverkot.append(verkko)
            osoitteet.extend(h for h in os_ if h not in omat and h not in osoitteet)
    osoitteet = osoitteet[:max(ALIVERKKO_MAX * 2, 2 ** (32 - pienin) - 2 + ALIVERKKO_MAX)]   # toinenkin adapteri mahtuu mukaan
    loydetyt = await skanneri(osoitteet, kohde["portti"], kohde["polku"]) if osoitteet else []
    osoitteet_ulos = []
    for host in loydetyt:
        v = await varmistaja(domain, host)
        if v is False:
            continue          # kirjasto kieltäytyi: ei kyseinen laite
        osoitteet_ulos.append({"host": host, "varmistettu": v})
    return {"osoitteet": osoitteet_ulos, "skannattu": len(osoitteet), "aliverkot": aliverkot}


# ── 📡 SMLIGHT SLZB -radiot (HALLINTA 78, Niko 18.12.2026 «En löydä slb anturia kytkettynä verkosta») ─────────────────────────
# Tausta (pysmlight-kirjaston lähde, luettu): laite tunnistetaan HTTP-pyynnöllä `GET http://<ip>/ha_info` → JSON {"Info": {"model":
# "SLZB-MR2", "MAC": …, "sw_version": …}}. Vanhin laiteohjelmisto vastaa «URL NOT FOUND» (ei tunnistettavissa → ei ehdokas).
# Samat rajat kuin yllä: vain kodin oma /24, vain käyttäjän painalluksesta tai kun muita ehdokkaita ei ole, kertaluonteinen.
# Ehdokas = portti 6638 (Zigbee) tai 7638 (MR-sarjan toinen radio) auki JA /ha_info kertoo mallin «SLZB…». Pelkkä avoin portti ei riitä.
SLZB_PORTIT = (6638, 7638)
SLZB_TUNNISTUS_AIKARAJA = 3.0
SLZB_VASTAUS_MAX = 16384


def slzb_tunnista(runko):
    """/ha_info-vastauksen runko → {malli, mac, versio} tai None, jos se ei ole SMLIGHT SLZB. Puhdas funktio."""
    try:
        data = json.loads(bytes(runko or b"").decode("utf-8", "replace"))
        info = data["Info"]
        malli = str(info.get("model") or "").strip()
    except Exception:  # noqa: BLE001  ei JSONia / ei Info-kenttää = ei SMLIGHT
        return None
    if not malli.upper().startswith("SLZB"):
        return None
    # Radioiden piirit (pysmlight Radio: chip_index, zb_hw, esim. «CC2652P7» / «EFR32MG21»); vain jos laite kertoo ne tunnuksitta.
    piirit, roolit = {}, {}
    for r in info.get("radios") or []:
        try:
            if r.get("zb_type") is not None and r.get("chip_index") is not None:
                roolit[int(r["chip_index"])] = int(r["zb_type"])
        except Exception:  # noqa: BLE001  virheellinen radiorivi ohitetaan
            pass
        try:
            if r.get("zb_hw") and r.get("chip_index") is not None:
                piirit[int(r["chip_index"])] = str(r["zb_hw"])[:30]
        except Exception:  # noqa: BLE001  virheellinen radiorivi ohitetaan
            continue
    if not piirit and info.get("zb_hw"):
        piirit[0] = str(info["zb_hw"])[:30]
    return {"malli": malli[:40], "mac": str(info.get("MAC") or "")[:20] or None, "versio": str(info.get("sw_version") or "")[:20] or None,
            "piirit": piirit, "roolit": roolit, "nimi": str(info.get("hostname") or "").strip()[:63] or None}


def thread_rooli(tiedot, portti):
    """Laitteen oma tieto radion roolista (pysmlight ZB_TYPES: 2 = Thread, 8 = laitteen oma border router). True / False, tai None = ei varmaa.
    Portti vastaa radiota (6638 = 0, 7638 = 1) varmasti vain, kun laite luettelee molemmat radiot."""
    roolit = (tiedot or {}).get("roolit") or {}
    if len(roolit) < 2 or (portti - 6638) // 1000 not in roolit:
        return None
    return roolit[(portti - 6638) // 1000] in (2, OMA_OTBR)


OMA_OTBR = 8


def oma_otbr(tiedot, portti):
    """Onko radio laitteen omassa border router -tilassa? Silloin sen porttiin ei oteta yhteyttä: Thread-verkko on laitteen sisällä."""
    return bool(thread_rooli(tiedot, portti)) and tiedot["roolit"][(portti - 6638) // 1000] == OMA_OTBR


def http_runko(vastaus):
    """HTTP-vastaus (bytes) → runko, jos tilarivi on 200; muuten None."""
    teksti = bytes(vastaus or b"")
    alku, _, runko = teksti.partition(b"\r\n\r\n")
    rivi = alku.split(b"\r\n", 1)[0].decode("latin-1", "replace").split(" ", 2)
    if len(rivi) < 2 or not rivi[0].startswith("HTTP/1.") or rivi[1] != "200":
        return None
    return runko


async def _portti_auki(host, portti, polku=None, aikaraja=YHTEYS_AIKARAJA):
    """True, jos TCP-yhteys aukeaa (ei lähetä mitään). Sama kutsumuoto kuin `_kokeile`, jotta `skannaa` kelpaa."""
    kirjoittaja = None
    try:
        _lukija, kirjoittaja = await asyncio.wait_for(asyncio.open_connection(host, portti), aikaraja)
        return True
    except Exception:  # noqa: BLE001
        return False
    finally:
        if kirjoittaja is not None:
            try:
                kirjoittaja.close()
            except Exception:  # noqa: BLE001
                pass


async def _lue_loppuun(lukija):
    """Koko vastaus: laite voi lähettää sen useassa osassa, ja yhteys suljetaan lopuksi (Connection: close)."""
    osat, koko = [], 0
    while koko < SLZB_VASTAUS_MAX:
        osa = await lukija.read(SLZB_VASTAUS_MAX - koko)
        if not osa:
            break
        osat.append(osa)
        koko += len(osa)
    return b"".join(osat)


async def _slzb_hae(host, polku, aikaraja, portti):
    """Yksi GET (portti 80) → vastauksen runko tai None. Radion sokettiin ei kosketa. Mikä tahansa virhe = None."""
    kirjoittaja = None
    try:
        lukija, kirjoittaja = await asyncio.wait_for(asyncio.open_connection(host, portti), aikaraja)
        kirjoittaja.write(f"GET {polku} HTTP/1.1\r\nHost: {host}\r\nConnection: close\r\n\r\n".encode())
        await asyncio.wait_for(kirjoittaja.drain(), aikaraja)
        return http_runko(await asyncio.wait_for(_lue_loppuun(lukija), aikaraja))
    except Exception:  # noqa: BLE001
        return None
    finally:
        if kirjoittaja is not None:
            try:
                kirjoittaja.close()
            except Exception:  # noqa: BLE001
                pass


async def slzb_ha_info(host, aikaraja=SLZB_TUNNISTUS_AIKARAJA, portti=80):
    """GET /ha_info → {malli, mac, versio, …} tai None."""
    runko = await _slzb_hae(host, "/ha_info", aikaraja, portti)
    return slzb_tunnista(runko) if runko is not None else None


async def slzb_ha_sensors(host, aikaraja=SLZB_TUNNISTUS_AIKARAJA, portti=80):
    """GET /ha_sensors → `Sensors`-sanakirja (pysmlight web.py `sensor_url`) tai None."""
    try:
        t = json.loads(bytes(await _slzb_hae(host, "/ha_sensors", aikaraja, portti) or b"").decode("utf-8", "replace"))["Sensors"]
        return t if isinstance(t, dict) else None
    except Exception:  # noqa: BLE001
        return None


async def hae_slzb(osoitteet_ja_prefixit, skanneri=None, tunnistaja=None, ohita=()):
    """SLZB-haku kodin /24-aliverkosta: portit 6638/7638 auki → /ha_info vahvistaa SMLIGHTin.
    Palauttaa {laitteet: [{host, malli, mac, versio}], skannattu, aliverkot}. `ohita`: osoitteet, joita ei tarvitse etsiä (jo tunnetut)."""
    skanneri = skanneri or skannaa
    tunnistaja = tunnistaja or slzb_ha_info
    osoitteet, aliverkot, omat = [], [], set()
    for ip, prefix in osoitteet_ja_prefixit:
        os_ = aliverkon_osoitteet(ip, prefix)
        if not os_:
            continue
        omat.add(str(ip))
        verkko = str(ipaddress.ip_network(f"{ip}/{max(24, min(int(prefix or 24), 30))}", strict=False))
        if verkko not in aliverkot:
            aliverkot.append(verkko)
            osoitteet.extend(h for h in os_ if h not in omat and h not in osoitteet and h not in ohita)
    osoitteet = osoitteet[:ALIVERKKO_MAX * 2]
    ehdokkaat = set()
    if osoitteet:
        for portti in SLZB_PORTIT:
            ehdokkaat.update(await skanneri(osoitteet, portti, None, kokeile=_portti_auki))
    laitteet = []
    for host in sorted(ehdokkaat, key=lambda h: tuple(int(x) for x in h.split("."))):
        t = await tunnistaja(host)
        if t:
            laitteet.append({"host": host, **t})
    return {"laitteet": laitteet, "skannattu": len(osoitteet), "aliverkot": aliverkot}


# ── 🔌 Shelly (Shelly Cloud -apuri, erä 3, Niko 19.12.2026 «HA:n laitteen osoite seurataan ja korjataan automaattisesti») ─────────────
# Laite tunnistetaan HTTP-pyynnöllä `GET http://<ip>/shelly` (portti 80, ei tunnistautumista): Gen1 ja Gen2+ vastaavat JSONilla, jossa on `mac`.
# Samat rajat kuin yllä: vain kodin oma /24, vain kun vahdin entry on ollut pitkään ei-ladattuna, rajattu rinnakkaisuus. MAC ei lähde kodista.
SHELLY_TUNNISTUS_AIKARAJA = 3.0
SHELLY_VASTAUS_MAX = 4096


def shelly_mac(runko):
    """`/shelly`-vastauksen runko → MAC 12 pienellä heksalla tai None, jos vastaus ei ole Shellyn. Puhdas funktio.

    Vaaditaan JSON-olio, jossa `mac` (12 heksaa, kaksoispisteet sallittu) JA vähintään yksi Shellyn kenttä (`gen`, `type`, `model`, `app`, `id`),
    ettei mikä tahansa laite, joka palauttaa `mac`-kentän, kelpaa."""
    try:
        data = json.loads(bytes(runko or b"").decode("utf-8", "replace"))
    except Exception:  # noqa: BLE001
        return None
    if not isinstance(data, dict) or not any(k in data for k in ("gen", "type", "model", "app", "id")):
        return None
    mac = "".join(c for c in str(data.get("mac") or "").lower() if c in "0123456789abcdef")
    return mac if len(mac) == 12 and len(str(data.get("mac") or "").replace(":", "").replace("-", "")) == 12 else None


async def shelly_info(host, aikaraja=SHELLY_TUNNISTUS_AIKARAJA, portti=80):
    """Yksi GET /shelly → MAC (12 pientä heksaa) tai None. Mikä tahansa virhe = ei Shelly."""
    tiedot = await shelly_tiedot(host, aikaraja, portti)
    return tiedot["mac"] if tiedot else None


def shelly_kuvaus(runko):
    """`/shelly`-runko → {mac, gen, salasana} tai None. Gen1: ei `gen`-kenttää, salasana = `auth`; Gen2+: `auth_en`."""
    mac = shelly_mac(runko)
    if not mac:
        return None
    data = json.loads(bytes(runko).decode("utf-8", "replace"))
    gen = data.get("gen")
    return {"mac": mac, "gen": gen if isinstance(gen, int) else 1, "salasana": bool(data.get("auth_en") or data.get("auth"))}


async def shelly_tiedot(host, aikaraja=SHELLY_TUNNISTUS_AIKARAJA, portti=80):
    """Yksi GET /shelly → shelly_kuvaus tai None."""
    kirjoittaja = None
    try:
        lukija, kirjoittaja = await asyncio.wait_for(asyncio.open_connection(host, portti), aikaraja)
        kirjoittaja.write(f"GET /shelly HTTP/1.1\r\nHost: {host}\r\nConnection: close\r\n\r\n".encode())
        await asyncio.wait_for(kirjoittaja.drain(), aikaraja)
        vastaus = await asyncio.wait_for(lukija.read(SHELLY_VASTAUS_MAX), aikaraja)
        runko = http_runko(vastaus)
        return shelly_kuvaus(runko) if runko is not None else None
    except Exception:  # noqa: BLE001
        return None
    finally:
        if kirjoittaja is not None:
            try:
                kirjoittaja.close()
            except Exception:  # noqa: BLE001
                pass


async def hae_shelly_macit(osoitteet_ja_prefixit, skanneri=None, tunnistaja=None):
    """Shelly-haku annetuista /24-aliverkoista, yksi kerrallaan: portti 80 auki → /shelly kertoo MAC:n. Palauttaa {osoite: mac} (vain sisäiseen vertailuun,
    ei sillan vastaukseen eikä lokiin)."""
    skanneri = skanneri or skannaa
    tunnistaja = tunnistaja or shelly_info
    haettavat, nahdyt = [], set()
    for ip, prefix in osoitteet_ja_prefixit:
        os_ = [h for h in aliverkon_osoitteet(ip, prefix) if h not in nahdyt]
        nahdyt.update(os_)
        if os_:
            haettavat.append(os_)
    ulos, auki = {}, []
    for os_ in haettavat[:4]:
        auki.extend(await skanneri(os_, 80, None, kokeile=_portti_auki))
    for host in auki:
        mac = await tunnistaja(host)
        if mac:
            ulos[host] = mac
    return ulos
