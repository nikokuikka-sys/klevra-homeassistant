"""🛟 Shellyjen verkkokartta (Niko 26.12.2026, klevra-home docs/suunnitelmat/SHELLY-VARAVERKKO-AUTOMAATTI-1226.md §0 ja §8 erä 1, mittauksen osa 1).

🔴 VAIN LUKU: `WiFi.GetStatus` ja `WiFi.Scan`. Laitteen asetuksiin ei kosketa. Paristolaitetta ei herätetä eikä siltä kysytä.
🔴 LAITE KERRALLAAN. Shellyn WiFi-ohje (luettu 26.12.2026) ei kerro, katkaiseeko haku laitteen oman yhteyden, kauanko haku kestää tai saako sen toistaa.
   Siksi yhteys tarkistetaan haun jälkeen (`yhteys`), ja jos laite ei vastaa haun jälkeen, erän muita laitteita ei enää haeta.
🔴 Tuloksessa ei ole MAC-, BSSID- eikä IP-osoitteita eikä verkkojen nimiä. Varaverkon nimi tulee vain suolattuna tiivisteenä, joten se ei kulje
   tehtäväjonossa. Naapuri-Shelly on Home Assistantin laitetunnus.
Naapuri tunnistetaan sen oman verkon nimestä, joka on Home Assistantin muistissa olevissa asetuksissa (`wifi.ap.ssid`), tai oletusnimestä «malli-MAC»
(muoto on päätelty ohjeen yhdestä esimerkistä). Poissa päältä oleva verkko ei näy: siksi `oma_verkko` kertoo, olisiko laite voinut näkyä.
Puhdas moduuli: ei Home Assistant -tuontia."""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import re
import time
import unicodedata

MAKS_LAITTEITA = 5
TILA_AIKARAJA_S = 8
HAKU_AIKARAJA_S = 20
#: Viimeisen haun saa aloittaa tähän asti: koko erän on valmistuttava ennen palvelimen 5 minuutin odotusta.
ALOITUSRAJA_S = 180

VALMIS = "valmis"
EI_LOYDY = "ei_loydy"
EI_TUETTU = "ei_tuettu"                   # ei Gen2+ tai laiteohjelma ei tunne hakua
EI_VASTAA = "ei_vastaa"
NUKKUU = "nukkuu"
EI_KYSYTTY = "ei_kysytty"                 # erä keskeytettiin tai aika loppui ennen tätä laitetta
SYY_EI_SELVINNYT = "syy_ei_selvinnyt"

SAILYI, KATKESI = "sailyi", "katkesi"     # yhteys haun aikana; None = ei tiedetä

_OMA_VERKKO = re.compile(r"^[A-Za-z0-9]+-([0-9A-Fa-f]{12})$")


def heksa(x) -> str:
    return "".join(c for c in str(x or "").lower() if c in "0123456789abcdef")


def rssi(x) -> int | None:
    return x if isinstance(x, int) and not isinstance(x, bool) and -127 <= x < 0 else None


def tiiviste(suola: str, nimi: str) -> str:
    """Sama lasku kuin palvelimella (src/services/shellyVaraverkko.js): HMAC-SHA256, avain = suolan tavut, viesti = nimi NFC-muodossa."""
    return hmac.new(bytes.fromhex(suola), unicodedata.normalize("NFC", nimi).encode(), hashlib.sha256).hexdigest()


def haettava(tiedot) -> tuple[str, str] | None:
    """{verkko: {suola: 32 heksaa, tiiviste: 64 heksaa}} → (suola, tiiviste) tai None (varaverkkoa ei annettu). Epäkelpo → ValueError."""
    v = tiedot.get("verkko") if isinstance(tiedot, dict) else None
    if v is None:
        return None
    s, t = (v.get("suola"), v.get("tiiviste")) if isinstance(v, dict) else (None, None)
    if not (isinstance(s, str) and re.fullmatch(r"[0-9a-f]{32}", s) and isinstance(t, str) and re.fullmatch(r"[0-9a-f]{64}", t)):
        raise ValueError("verkko_ei_kelpaa")
    return s, t


def on_haettu(nimi, haku) -> bool:
    return bool(haku) and isinstance(nimi, str) and nimi != "" and hmac.compare_digest(tiiviste(haku[0], nimi), haku[1])


def _rpc(entry):
    return getattr(getattr(getattr(entry, "runtime_data", None), "rpc", None), "device", None)


def wifi_asetukset(rpc) -> dict:
    """Muistissa olevat Wi-Fi-asetukset ilman kutsua laitteelle → {} jos ei tiedetä. Shelly ei palauta salasanoja."""
    try:
        w = (getattr(rpc, "config", None) or {}).get("wifi")
    except Exception:  # noqa: BLE001 — aioshelly heittää, kun laitetta ei ole vielä luettu
        return {}
    return w if isinstance(w, dict) else {}


def _osa(wifi, avain) -> dict:
    x = wifi.get(avain)
    return x if isinstance(x, dict) else {}


def kytkimet(wifi) -> dict:
    """{oma_verkko: onko laitteen oma verkko päällä, wifi2: onko «Wi-Fi 2» jo käytössä}. None = ei tiedetä."""
    ap, sta1 = wifi.get("ap"), wifi.get("sta1")
    return {
        "oma_verkko": ap["enable"] if isinstance(ap, dict) and isinstance(ap.get("enable"), bool) else None,
        "wifi2": (bool(sta1.get("ssid")) or sta1.get("enable") is True) if isinstance(sta1, dict) else None,
    }


def omat_nimet(entryt, omat) -> dict:
    """{laitteen oman verkon nimi: laitetunnus}. Nimi kelpaa vain, jos se on yhdellä laitteella eikä yksikään laite käytä sitä verkkonaan. Vain muistissa, ei tulokseen."""
    ulos, epavarmat = {}, set()
    for e in entryt:
        w = wifi_asetukset(_rpc(e))
        epavarmat |= {_osa(w, k).get("ssid") for k in ("sta", "sta1")}
        nimi, laite = _osa(w, "ap").get("ssid"), omat.get(heksa(getattr(e, "unique_id", None)))
        if isinstance(nimi, str) and nimi and laite:
            if ulos.get(nimi, laite) != laite:
                epavarmat.add(nimi)
            ulos[nimi] = laite
    return {k: v for k, v in ulos.items() if k not in epavarmat}


def tiivista(tila, haku_tulos, haku, omat, oma_mac, nimet=None) -> dict:
    """GetStatus + Scan → {rssi, on_varaverkossa, vara: {nakyy, rssi} | None, verkkoja, naapurit: [{laite_id, rssi}]}. `omat` = {mac: laitetunnus}, `nimet` = omat_nimet()."""
    tila = tila if isinstance(tila, dict) else {}
    rivit = haku_tulos.get("results") if isinstance(haku_tulos, dict) else None
    rivit = [r for r in rivit if isinstance(r, dict)] if isinstance(rivit, list) else None
    if rivit is None:
        raise ValueError("haku_ei_kelpaa")
    vara, naapurit = [], {}
    for r in rivit:
        nimi, s = r.get("ssid"), rssi(r.get("rssi"))
        if s is None or not isinstance(nimi, str):
            continue   # piilotettu verkko tai puuttuva signaali
        if on_haettu(nimi, haku):
            vara.append(s)
        osuma = _OMA_VERKKO.match(nimi)
        laite = (nimet or {}).get(nimi) or (omat.get(osuma.group(1).lower()) if osuma else None)
        if laite and laite != omat.get(oma_mac):
            naapurit[laite] = max(s, naapurit.get(laite, -999))
    return {
        "rssi": rssi(tila.get("rssi")),
        "on_varaverkossa": on_haettu(tila.get("ssid"), haku) if haku and tila.get("ssid") else None,
        "vara": {"nakyy": bool(vara), "rssi": max(vara) if vara else None} if haku else None,
        "verkkoja": len(rivit),
        "naapurit": [{"laite_id": k, "rssi": v} for k, v in sorted(naapurit.items(), key=lambda x: (-x[1], x[0]))],
    }


def _aikakatko(virhe) -> bool:
    return isinstance(virhe, TimeoutError) or "Timeout" in type(virhe).__name__


def _yhteysvirhe(virhe) -> bool:
    # TimeoutError on Pythonissa OSErrorin alaluokka: hidas vastaus ei ole katkennut yhteys.
    return not _aikakatko(virhe) and (isinstance(virhe, OSError) or type(virhe).__name__ in ("DeviceConnectionError", "ConnectionClosed"))


async def _kutsu(rpc, metodi, aikaraja):
    # Kirjaston oma aikaraja on 10 s: haulle annetaan sama raja molempiin.
    return await asyncio.wait_for(rpc.call_rpc(metodi, None, aikaraja), aikaraja + 1)


async def lue_yksi(entry, haku, omat, nimet=None, tila_s=TILA_AIKARAJA_S, haku_s=HAKU_AIKARAJA_S) -> dict:
    """Yksi laite. Ei heitä. `yhteys` kertoo, vastasiko laite haun jälkeen samalla yhteydellä."""
    if entry is None:
        return {"tulos": EI_LOYDY}
    if (getattr(entry, "data", None) or {}).get("sleep_period"):
        return {"tulos": NUKKUU}
    rpc = _rpc(entry)
    if rpc is None:
        return {"tulos": EI_TUETTU if getattr(getattr(entry, "runtime_data", None), "block", None) is not None else EI_VASTAA}
    if not getattr(rpc, "initialized", False) or getattr(rpc, "connected", True) is False:
        return {"tulos": EI_VASTAA}
    haettu, alku = False, 0.0
    ulos: dict = {}
    try:
        tila = await _kutsu(rpc, "WiFi.GetStatus", tila_s)
        haettu, alku = True, time.monotonic()
        tulos = await _kutsu(rpc, "WiFi.Scan", haku_s)
        ulos = {"tulos": VALMIS, "haku_ms": round((time.monotonic() - alku) * 1000), **tiivista(tila, tulos, haku, omat, heksa(getattr(entry, "unique_id", None)), nimet)}
    except Exception as virhe:  # noqa: BLE001 — yksi laite ei kaada muita; virheen teksti voi sisältää osoitteen, joten vain sen tyyppi kerrotaan
        if _aikakatko(virhe) or _yhteysvirhe(virhe):
            ulos = {"tulos": EI_VASTAA}
        elif type(virhe).__name__ == "RpcCallError" and getattr(virhe, "code", None) == 404:
            ulos = {"tulos": EI_TUETTU}
        else:
            ulos = {"tulos": SYY_EI_SELVINNYT, "syy": type(virhe).__name__}
        katkesi = haettu and _yhteysvirhe(virhe)
    else:
        katkesi = False
    if haettu:
        katkesi = katkesi or getattr(rpc, "connected", True) is False
        try:
            await _kutsu(rpc, "WiFi.GetStatus", tila_s)
            vastasi = True
        except Exception:  # noqa: BLE001 — tieto on se, ettei laite vastannut
            vastasi = False
        ulos["yhteys"] = KATKESI if katkesi or (not vastasi and getattr(rpc, "connected", True) is False) else SAILYI if vastasi else None
        ulos["vastasi_jalkeen"] = vastasi
    ulos.update(kytkimet(wifi_asetukset(rpc)))
    return ulos


async def lue_era(pyynnot, entry_macilla, haku, omat, nimet=None, kello=time.monotonic, **rajat) -> list[dict]:
    """Laitteet YKSI KERRALLAAN. Jos laite ei vastaa haun jälkeen tai aika loppuu, loput jätetään kysymättä."""
    alku, seis, ulos = kello(), False, []
    for p in pyynnot:
        if seis or kello() - alku > ALOITUSRAJA_S:
            ulos.append({"id": p["id"], "tulos": EI_KYSYTTY})
            continue
        r = await lue_yksi(entry_macilla(p["mac"]), haku, omat, nimet, **rajat)
        seis = r.get("vastasi_jalkeen") is False
        ulos.append({"id": p["id"], **r})
    return ulos
