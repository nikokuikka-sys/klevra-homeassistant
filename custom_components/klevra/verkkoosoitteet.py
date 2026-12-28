"""🌐 VERKKO-OSOITTEET (Niko 28.12.2026): missä osoitteissa kodin Shellyt ja muut verkkolaitteet ovat ja onko niissä ristiriitoja.

🔴 VAIN LUKU ja vain omistajan pyynnöstä: ei asetusten muutosta, ei taustakierrosta. Shellyltä luetaan `GET /shelly` (kuka osoitteessa vastaa) sekä
`WiFi.GetStatus`/`WiFi.GetConfig` (verkko, signaali, kiinteä vai automaattinen); langalliselta lisäksi `Eth.GetConfig`. Nukkuvaa laitetta ei herätetä.
Osoitteita haetaan muualta vain, kun hereillä oleva Shelly ei vastaa omassa osoitteessaan (sama rajattu haku kuin «Yhdistä uudelleen»).
🔴 MAC ei mene tulokseen eikä mikään osoite lokiin. 🔴 Epävarmaa ei väitetä: puuttuva tieto on None.

Havainnot (`ongelmat`):
  · sama_osoite        kahdella laitteella on Home Assistantissa sama osoite (laitteet varmasti eri: eri MAC)
  · toinen_laite       osoitteessa vastasi toinen Shelly
  · toinen_laite_ehka  laite ei vastaa, ja verkon mukaan osoite on toisella laitteella (toistin voi näyttää samalta, siksi «ehkä»)
  · osoite_muuttunut   laite löytyi toisesta osoitteesta (`uusi_ip`), jota Home Assistant ei tiedä
  · ei_vastaa          laite ei vastannut eikä sitä löytynyt
Eri osoitealue (`ha_alue` False) ei ole vika, vaan tieto. Reitittimen jakoaluetta ei saada mistään: kiinteän osoitteen riskiä ei voi laskea.
"""
from __future__ import annotations

import asyncio
import ipaddress
import re

from .shellyip import yksityinen_ipv4

MAKS_LAITTEITA = 250
RINNAKKAIN = 6
RPC_AIKARAJA = 8
HAKU_AIKARAJA = 45
SAMA_OSOITE, TOINEN_LAITE, TOINEN_LAITE_EHKA, OSOITE_MUUTTUNUT, EI_VASTAA = "sama_osoite", "toinen_laite", "toinen_laite_ehka", "osoite_muuttunut", "ei_vastaa"
_IP = re.compile(r"^(?:[a-z][a-z0-9+.-]*://)?(?:[^/@\s]*@)?(\d{1,3}(?:\.\d{1,3}){3})(?::\d{1,5})?(?:/.*)?$", re.I)


def osoite(arvo) -> str | None:
    """Entryn kentästä (osoite, osoite:portti tai URL) yksityinen IPv4 tai None. Nimeä ei selvitetä: osoite ei ole silloin tiedossa."""
    from .laitehaku import SISAISET

    m = _IP.match(str(arvo or "").strip())
    if not m or not yksityinen_ipv4(m.group(1)):
        return None
    ip = ipaddress.IPv4Address(m.group(1))
    return None if any(ip in n for n in SISAISET) else str(ip)


def entryn_osoite(data) -> str | None:
    for k in ("host", "ip_address", "ip", "address", "url"):
        ip = osoite((data or {}).get(k))
        if ip:
            return ip
    return None


def heksa(x) -> str | None:
    h = "".join(c for c in str(x or "").lower() if c in "0123456789abcdef")
    return h if len(h) == 12 else None


def sama_mac(a, b) -> bool:
    """Sama laite: ESP32:n langallinen ja langaton MAC eroavat enintään kolmella."""
    a, b = heksa(a), heksa(b)
    return bool(a and b) and abs(int(a, 16) - int(b, 16)) <= 3


def ha_alueella(ip, verkot) -> bool | None:
    """Onko osoite jossakin Home Assistantin omista aliverkoista. Ei tietoa verkoista → None."""
    nimet = [v for v in verkot if v]
    if not ip or not nimet:
        return None
    return any(ipaddress.IPv4Address(ip) in ipaddress.IPv4Network(v) for v in nimet)


def verkot(osoitteet) -> list[str]:
    from .laitehaku import SISAISET

    ulos = []
    for ip, p in osoitteet or []:
        try:
            n = ipaddress.IPv4Network(f"{ip}/{int(p)}", strict=False)
        except (ValueError, TypeError):
            continue
        if yksityinen_ipv4(ip) and not any(n.overlaps(s) for s in SISAISET) and str(n) not in ulos:
            ulos.append(str(n))
    return ulos


def _kiintea(x) -> bool | None:
    return {"static": True, "dhcp": False}.get(x if isinstance(x, str) else None)


def _rssi(x) -> int | None:
    return int(x) if isinstance(x, (int, float)) and not isinstance(x, bool) and -120 < x < 0 else None


def _nimi(x) -> str | None:
    return x.strip()[:64] if isinstance(x, str) and x.strip() else None


def _osa(x, k) -> dict:
    y = x.get(k) if isinstance(x, dict) else None
    return y if isinstance(y, dict) else {}


def rpc_tiedot(tila, konf, eth_tila=None, eth_konf=None, ip=None) -> dict:
    """Gen2+: WiFi.GetStatus + WiFi.GetConfig (ja Eth) → {liitanta, wifi, rssi, kiintea, kiinnitettavissa}. Puuttuva = None."""
    tila = tila if isinstance(tila, dict) else {}
    eth_ip = (eth_tila or {}).get("ip") if isinstance(eth_tila, dict) else None
    if eth_ip and (eth_ip == ip or not tila.get("sta_ip")):
        return {"liitanta": "lan", "wifi": None, "rssi": None, "kiintea": _kiintea((eth_konf or {}).get("ipv4mode")), "kiinnitettavissa": False}
    if not tila.get("sta_ip"):
        return {}
    ssid, sta, sta1 = _nimi(tila.get("ssid")), _osa(konf, "sta"), _osa(konf, "sta1")
    # Laitteella voi olla varaverkko (sta1): kiinteän osoitteen toiminto muuttaa vain ensimmäistä. Jos käytössä olevaa ei tunneta, ei väitetä.
    kaytossa = [x for x in (sta, sta1) if ssid and _nimi(x.get("ssid")) == ssid]
    if not kaytossa and sta and not sta1.get("enable") and (not ssid or not sta.get("ssid")):
        kaytossa = [sta]
    kiintea = {_kiintea(x.get("ipv4mode")) for x in kaytossa}
    kiintea = kiintea.pop() if len(kiintea) == 1 else None
    return {"liitanta": "wifi", "wifi": ssid, "rssi": _rssi(tila.get("rssi")), "kiintea": kiintea, "kiinnitettavissa": kiintea is False and kaytossa[0] is sta}


def block_tiedot(tila, asetukset) -> dict:
    """Gen1: Home Assistantin jo lukemat /status ja /settings. Kiinteän osoitteen toimintoa ei ole Gen1:lle."""
    t, a = _osa(tila, "wifi_sta"), _osa(asetukset, "wifi_sta")
    if not t.get("ip"):
        return {}
    return {"liitanta": "wifi", "wifi": _nimi(t.get("ssid")), "rssi": _rssi(t.get("rssi")), "kiintea": _kiintea(a.get("ipv4_method")), "kiinnitettavissa": False}


def arvioi(r, *, vastaajat=(), arp_mac=None, uusi=None) -> list[str]:
    """Yhden hereillä olevan Shellyn havainnot. `vastaajat` = osoitteessa vastanneiden Shellyjen MACit, `arp_mac` = verkon MAC osoitteelle,
    `uusi` = osoite, josta sama laite löytyi. `r["vastaa"]` asetetaan tässä."""
    oma = r["mac"]
    toinen = any(not sama_mac(m, oma) for m in vastaajat if m)
    if any(sama_mac(m, oma) for m in vastaajat if m):
        r["vastaa"] = True
    ulos = [TOINEN_LAITE] if toinen else []
    if r["vastaa"] is True:
        return ulos
    r["vastaa"] = False
    if uusi and uusi != r["ip"]:
        r["uusi_ip"] = uusi
        return ulos + [OSOITE_MUUTTUNUT]
    if not toinen and heksa(arp_mac) and not sama_mac(arp_mac, oma):
        return [TOINEN_LAITE_EHKA]
    return ulos or [EI_VASTAA]


def samat_osoitteet(rivit) -> set[int]:
    """Rivit, joilla on sama osoite kuin toisella, varmasti eri laitteella. Kaksi integraatiota samasta laitteesta ei ole ristiriita."""
    ulos = set()
    for i, a in enumerate(rivit):
        for j in range(i + 1, len(rivit)):
            b = rivit[j]
            if a["ip"] == b["ip"] and a["mac"] and b["mac"] and not sama_mac(a["mac"], b["mac"]):
                ulos |= {i, j}
    return ulos


def yhdista_samat(rivit) -> list[dict]:
    """Saman osoitteen rivit yhdeksi, kun niitä ei voi osoittaa eri laitteiksi. Shelly-rivi voittaa muut."""
    ulos = []
    for r in sorted(rivit, key=lambda x: x["laji"] != "shelly"):
        pari = next((x for x in ulos if x["ip"] == r["ip"] and r["laji"] != "shelly" and (not x["mac"] or not r["mac"] or sama_mac(x["mac"], r["mac"]))), None)
        if pari is None:
            ulos.append(r)
        elif pari["laji"] != "shelly":
            pari["mac"], pari["huone"] = pari["mac"] or r["mac"], pari["huone"] or r["huone"]
            pari["vastaa"] = True if r["vastaa"] else pari["vastaa"]
    return ulos


def _laite(hass, entry):
    """(laite_id, nimi, huone, mac) rekisteristä. Keskittimen (monta laitetta) nimi on integraation nimi, eikä sen MAC ole tiedossa."""
    from homeassistant.helpers import area_registry, device_registry

    from .laitetunnus import emo_id, laitekentta

    dr = device_registry.async_get(hass)
    kaikki = device_registry.async_entries_for_config_entry(dr, entry.entry_id)
    emot = [d for d in kaikki if not emo_id(d)]
    d = emot[0] if emot and (len(emot) == 1 or entry.domain == "shelly") else None
    if d is None:
        return None, str(entry.title)[:80], None, None
    alue = area_registry.async_get(hass).async_get_area(d.area_id) if d.area_id else None
    macit = [a for k, a in laitekentta(d, "connections") or () if k == device_registry.CONNECTION_NETWORK_MAC]
    return d.id, str(d.name_by_user or d.name or entry.title)[:80], alue.name if alue else None, heksa(macit[0]) if len(macit) == 1 else None


async def _rpc(laite, ip) -> dict:
    async def kutsu(m):
        return await asyncio.wait_for(laite.call_rpc(m), RPC_AIKARAJA)

    tila, konf = await kutsu("WiFi.GetStatus"), await kutsu("WiFi.GetConfig")
    eth = _osa(getattr(laite, "status", None), "eth")
    return rpc_tiedot(tila, konf, eth, await kutsu("Eth.GetConfig") if eth.get("ip") else None, ip)


async def lue(hass, arp_teksti) -> dict:
    """Koko kodin osoitteet. `arp_teksti()` = /proc/net/arp. Ei koskaan muuta mitään."""
    from . import ipvahti, laitehaku

    ha_verkot = verkot(await ipvahti.aliverkot(hass))
    rivit, luettavat = [], []
    for e in hass.config_entries.async_entries():
        ip = entryn_osoite(e.data)
        if not ip or getattr(e, "disabled_by", None) or e.domain == "klevra":
            continue
        shelly, ladattu = e.domain == "shelly", str(getattr(e.state, "value", e.state)) == "loaded"
        laite_id, nimi, huone, mac = _laite(hass, e)
        n, saatavilla = ipvahti.entry_mykka(hass, e.entry_id)
        r = {"laite_id": laite_id, "nimi": nimi, "huone": huone, "laji": "shelly" if shelly else "muu", "integraatio": e.domain, "ip": ip, "uusi_ip": None,
             "kiintea": None, "kiinnitettavissa": False, "wifi": None, "rssi": None, "liitanta": None, "nukkuu": False,
             "vastaa": None if shelly else (ladattu and (n == 0 or saatavilla > 0)), "ongelmat": [], "mac": ipvahti.shelly_mac_entrysta(e.unique_id) if shelly else mac}
        if shelly:
            r["nukkuu"] = bool((e.data or {}).get("sleep_period"))
            if not r["nukkuu"] and r["mac"]:
                luettavat.append((r, e))
        rivit.append(r)
        if len(rivit) >= MAKS_LAITTEITA:
            break

    raja, vastaajat = asyncio.Semaphore(RINNAKKAIN), {}

    async def yksi(r, e):
        async with raja:
            loyto = [await laitehaku.shelly_info(r["ip"])]
            if loyto[0] is None or not sama_mac(loyto[0], r["mac"]):
                loyto.append(await laitehaku.shelly_info(r["ip"]))   # yksi uusinta: hetkellinen katko ei ole vika
            vastaajat[id(r)] = loyto
            data = getattr(e, "runtime_data", None)
            rpc, block = (getattr(getattr(data, k, None), "device", None) for k in ("rpc", "block"))
            try:
                if rpc is not None and getattr(rpc, "initialized", False):
                    r.update(await _rpc(rpc, r["ip"]))
                    r["vastaa"] = True
                elif block is not None and getattr(block, "initialized", False):
                    r.update(block_tiedot(getattr(block, "status", None), getattr(block, "settings", None)))
            except Exception:  # noqa: BLE001  laite ei vastannut lukuun: tieto jää puuttumaan
                pass

    await asyncio.gather(*(yksi(r, e) for r, e in luettavat))
    kadonneet = [r for r, _e in luettavat if r["vastaa"] is not True and not any(sama_mac(m, r["mac"]) for m in vastaajat[id(r)] if m)]
    haku, muualla = "ei_tarvittu", {}
    if kadonneet:
        haku = "ei_mahdollinen"
        alueet = await ipvahti.shelly_aliverkot(hass)
        if alueet:
            try:
                muualla = await asyncio.wait_for(laitehaku.hae_shelly_macit(alueet), HAKU_AIKARAJA)
                haku = "tehty"
            except asyncio.TimeoutError:
                haku = "kesken"
    arp = ipvahti.lue_arp(await hass.async_add_executor_job(arp_teksti))
    for r, _e in luettavat:
        uusi = ipvahti.valitse_shelly_osoite({"mac": r["mac"], "host": r["ip"]}, muualla) if r in kadonneet else None
        r["ongelmat"] = arvioi(r, vastaajat=vastaajat[id(r)], arp_mac=arp.get(r["ip"]), uusi=uusi)
    rivit = yhdista_samat(rivit)
    for i in samat_osoitteet(rivit):
        rivit[i]["ongelmat"].insert(0, SAMA_OSOITE)
    for r in rivit:
        r["ha_alue"] = ha_alueella(r["ip"], ha_verkot)
        del r["mac"]
    return {"alueet": ha_verkot, "haku": haku, "laitteet": rivit}
