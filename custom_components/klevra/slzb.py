"""📻 RADIO-OPAS (HALLINTA 79, Niko 18.12.2026: SLZB-MR2, toinen radio Zigbee ja toinen Thread, ilman SLZB:n web-UI:ta).

Lähteet (luettu 18.12.2026, ei arvattu):
  · pysmlight `models.py`: `GET http://<host>/ha_info` → {"Info": {model, MAC, sw_version, radios: [{chip_index, zb_hw, zb_type,
    zb_version, …}]}}. `zb_type`: 0 koordinaattori, 1 reititin, 2 Thread, 8 otbr (`const.ZB_TYPES`).
  · pysmlight `catalog.py`: firmware-lista `GET https://updates.smlight.tech/services/api/slzb-06x-ota.php?type=ZB&format=slzb&
    device=<id>&idx=<radio>`; jokaisella rivillä `type` (0/1/2), `rev`, `baud`, `prod`, `link`. HA:n oma smlight-integraatio näyttää vain
    nykyisen tyypin firmwaret (`_filter_firmware` suodattaa zb_type:llä), joten roolin vaihto ei löydy HA:n päivitysentiteetistä.
  · pysmlight `web.py` `fw_update`: `POST http://<host>/api2` (x-www-form-urlencoded) action=6 (API_FLASH_ZB), baud, fwUrl, fwType,
    fwVer (= rev), fwCh (= int(not prod)), zbChipIdx.
🔴 Roolit tarjotaan VAIN laitteen oman firmware-listan mukaan; ei listalla = ei nappia. Ei arvausta piiristä.
🔴 Vain yksityinen osoite, vahvistus pakollinen, tuotantofirmware (prod) – dev-versioita ei flashata.
🔴 Käytössä olevaa ZHA-radiota ei flashata ilman erillistä `poista_zha: true` (ZHA-merkinnän poisto poistaa Zigbee-verkon asetukset).
🔴 Onnistumista ei väitetä: «valmis» vain, kun laite itse kertoo radion uuden roolin (`/ha_info` zb_type); muuten «tarkista».
"""
from __future__ import annotations

import asyncio
import json
import time
import urllib.parse

KATALOGI_URL = "https://updates.smlight.tech/services/api/slzb-06x-ota.php"
# pysmlight const.Devices (luettu): malli → katalogin laitenumero. Vain SLZB-mallit, joiden radioita opas käsittelee.
LAITTEET = {
    "SLZB-06": 0, "SLZB-06M": 1, "SLZB-06Mg24": 2, "SLZB-06p7": 3, "SLZB-06p10": 4, "SLZB-06p7V2": 5, "SLZB-MR1": 6, "SLZB-MR2": 10,
    "SLZB-MR3": 11, "SLZB-MRW10": 12, "SLZB-06Mg26": 13, "SLZB-MR4": 14, "SLZB-MR1U": 15, "SLZB-06U": 16, "SLZB-06p7U": 17,
    "SLZB-06p10U": 18, "SLZB-06MU": 19, "SLZB-06Mg24U": 20, "SLZB-06Mg26U": 21, "SLZB-MR2U": 22, "SLZB-MR3U": 23, "SLZB-MR4U": 24,
    "SLZB-MRW10U": 25,
}
ROOLI = {0: "zigbee", 1: "router", 2: "thread", 8: "otbr"}
TYYPPI = {"zigbee": 0, "thread": 2}            # pyydettävä rooli → katalogin type
TARJOLLA = {0: "zigbee", 2: "thread"}          # katalogin type → rooli, jota opas tarjoaa (reititintä ei)
API_FLASH_ZB = 6
PORTTI_ALKU = 6638                             # radio 0 = 6638, radio 1 = 7638 (SLZB-MR, radio_kartoita)
LUKU_AIKARAJA = 5.0
VASTAUS_MAX = 65536
FLASH_AIKARAJA_S = 420
SEURANTA_VALI_S = 5
NRO = {"aloitetaan": 1, "tarkistetaan": 2, "zha": 3, "kirjoitus": 4, "odotus": 5, "valmis": 6}


class SlzbVirhe(Exception):
    """Syykoodi (`slzb_*`), jonka palvelin selittää suomeksi."""


def _int(x, oletus=None):
    try:
        return int(x)
    except (TypeError, ValueError):
        return oletus


def radiot_infosta(info):
    """/ha_info `Info` → [{idx, piiri, rooli, tyyppi, versio}]. Puhdas funktio. Tuntematon tyyppi → rooli «tuntematon», ei arvausta."""
    ulos = []
    rivit = info.get("radios") or []
    if not rivit and (info.get("zb_hw") or info.get("zb_type") is not None):
        rivit = [{"chip_index": 0, "zb_hw": info.get("zb_hw"), "zb_type": info.get("zb_type"), "zb_version": info.get("zb_version")}]
    for n, r in enumerate(rivit):
        if not isinstance(r, dict):
            continue
        idx = _int(r.get("chip_index"), n)
        tyyppi = _int(r.get("zb_type"))
        ulos.append({
            "idx": idx,
            "piiri": (str(r.get("zb_hw") or "")[:30] or None),
            "tyyppi": tyyppi,
            "rooli": ROOLI.get(tyyppi, "tuntematon"),
            "versio": (str(r.get("zb_version") or "")[:20] or None),
            "portti": PORTTI_ALKU + 1000 * idx,
        })
    return ulos


def tarjolla(katalogi):
    """Katalogin rivit → {rooli: {versio (rev), baud, tyyppi}} vain tuotantofirmwareista; uusin rev voittaa. Puhdas funktio."""
    ulos = {}
    for f in katalogi or []:
        if not isinstance(f, dict):
            continue
        t = _int(f.get("type"))
        rooli = TARJOLLA.get(t)
        if rooli is None or f.get("prod") is not True or not f.get("link") or _int(f.get("baud")) is None:
            continue
        rev = _int(f.get("rev"), 0)
        if rooli not in ulos or rev > ulos[rooli]["_rev"]:
            ulos[rooli] = {"versio": str(f.get("rev")), "baud": _int(f.get("baud")), "tyyppi": t, "_rev": rev, "_linkki": str(f["link"])}
    return ulos


def julkinen(t):
    return {k: {a: b for a, b in v.items() if not a.startswith("_")} for k, v in t.items()}


def flash_parametrit(f, idx):
    """pysmlight `fw_update`: tarkalleen samat kentät."""
    return {"action": API_FLASH_ZB, "baud": f["baud"], "fwUrl": f["_linkki"], "fwType": f["tyyppi"], "fwVer": f["versio"],
            "fwCh": 0, "zbChipIdx": idx}   # fwCh: tuotanto (pysmlight: int(not prod)); dev-firmwareja ei flashata


async def lue_info(host, aikaraja=LUKU_AIKARAJA):
    """GET /ha_info → `Info`-sanakirja. Virhe → SlzbVirhe."""
    from .laitehaku import http_runko

    kirjoittaja = None
    try:
        lukija, kirjoittaja = await asyncio.wait_for(asyncio.open_connection(host, 80), aikaraja)
        kirjoittaja.write(f"GET /ha_info HTTP/1.1\r\nHost: {host}\r\nConnection: close\r\n\r\n".encode())
        await asyncio.wait_for(kirjoittaja.drain(), aikaraja)
        vastaus = await asyncio.wait_for(lukija.read(VASTAUS_MAX), aikaraja)
    except Exception as e:  # noqa: BLE001
        raise SlzbVirhe("slzb_ei_vastaa") from e
    finally:
        if kirjoittaja is not None:
            try:
                kirjoittaja.close()
            except Exception:  # noqa: BLE001
                pass
    if vastaus[:12].split(b" ")[1:2] == [b"401"]:
        raise SlzbVirhe("slzb_vaatii_tunnuksen")
    runko = http_runko(vastaus)
    try:
        info = json.loads(bytes(runko or b"").decode("utf-8", "replace"))["Info"]
        malli = str(info.get("model") or "")
    except Exception as e:  # noqa: BLE001
        raise SlzbVirhe("slzb_ei_tunnistettu") from e
    if not malli.upper().startswith("SLZB"):
        raise SlzbVirhe("slzb_ei_tunnistettu")
    return info


def _laite(malli):
    for nimi, nro in LAITTEET.items():
        if nimi.casefold() == str(malli or "").casefold():
            return nro
    return None


async def lue_katalogi(hass, malli, idx):
    from homeassistant.helpers.aiohttp_client import async_get_clientsession

    laite = _laite(malli)
    if laite is None:
        raise SlzbVirhe("slzb_malli_tuntematon")
    try:
        async with async_get_clientsession(hass).get(
            KATALOGI_URL, params={"type": "ZB", "format": "slzb", "device": str(laite), "idx": str(idx)}, timeout=20,
        ) as r:
            if r.status != 200:
                raise SlzbVirhe("slzb_katalogi_ei_saatavilla")
            data = json.loads(await r.text(encoding="utf-8"))
    except SlzbVirhe:
        raise
    except Exception as e:  # noqa: BLE001
        raise SlzbVirhe("slzb_katalogi_ei_saatavilla") from e
    if not isinstance(data, list):
        raise SlzbVirhe("slzb_katalogi_ei_saatavilla")
    return data


async def radiot(hass, host, zha_haku=None, lukija=None, katalogi_lukija=None):
    """Laitteen radiot ja kunkin tarjolla olevat roolit. `zha_haku(host, portti)` → ZHA-merkinnät, jotka käyttävät radiota."""
    info = await (lukija or lue_info)(host)
    malli = str(info.get("model") or "")
    rivit = radiot_infosta(info)
    if not rivit:
        raise SlzbVirhe("slzb_ei_radioita")
    for r in rivit:
        try:
            kat = await (katalogi_lukija or lue_katalogi)(hass, malli, r["idx"])
            r["tarjolla"] = julkinen(tarjolla(kat))
            r["katalogi"] = True
        except SlzbVirhe:
            r["tarjolla"], r["katalogi"] = {}, False
        r["zha"] = bool(await zha_haku(host, r["portti"])) if zha_haku else False
    return {"host": host, "malli": malli[:40], "mac": str(info.get("MAC") or "")[:20] or None,
            "versio": str(info.get("sw_version") or "")[:20] or None, "radiot": rivit}


class SlzbTila:
    def __init__(self):
        self.vaihto = None
        self._tehtava = None

    def julkinen(self):
        return {"vaihto": dict(self.vaihto) if self.vaihto else None}


def tila_olio(hass):
    t = hass.data.get("klevra_slzb")
    if t is None:
        t = hass.data["klevra_slzb"] = SlzbTila()
    return t


def _merkitse(a, vaihe):
    a["vaihe"] = vaihe
    a["nro"] = NRO[vaihe]
    a["paivitetty"] = int(time.time())


async def tila(hass):
    return tila_olio(hass).julkinen()


async def vaihda(hass, host, idx, rooli, vahvistettu, poista_zha=False, zha_haku=None, varatut=(),
                 lukija=None, katalogi_lukija=None, kirjoittaja=None, odotus_s=SEURANTA_VALI_S):
    """Roolin vaihto taustalle. Vahvistus ennen kaikkea; ZHA-radiota ei kosketa ilman `poista_zha`. Palauttaa heti.
    `varatut` = [(ip, portti)] Z-Wave JS:n radiot: niihin ei kirjoiteta koskaan."""
    if vahvistettu is not True:
        raise SlzbVirhe("slzb_vahvistus_tarvitaan")
    if rooli not in TYYPPI:
        raise SlzbVirhe("slzb_rooli_ei_kelpaa")
    idx = _int(idx)
    if idx is None or not 0 <= idx <= 1:
        raise SlzbVirhe("slzb_radio_ei_kelpaa")
    st = tila_olio(hass)
    if st._tehtava is not None and not st._tehtava.done():
        return {"tila": "kaynnissa"}
    nyt = int(time.time())
    st.vaihto = {"vaihe": "aloitetaan", "nro": NRO["aloitetaan"], "virhe": None, "huomio": None, "alkoi": nyt, "paivitetty": nyt,
                 "host": host, "idx": idx, "rooli": rooli}
    # 🔴 Kaikki tarkistukset ennen kuin mitään kirjoitetaan: virhe heitetään kutsujalle, tilaan ei jää «käynnissä».
    try:
        _merkitse(st.vaihto, "tarkistetaan")
        info = await (lukija or lue_info)(host)
        rivit = {r["idx"]: r for r in radiot_infosta(info)}
        if idx not in rivit:
            raise SlzbVirhe("slzb_radio_ei_kelpaa")
        nykyinen = rivit[idx]["rooli"]
        if nykyinen == rooli or (rooli == "thread" and nykyinen == "otbr"):
            st.vaihto = None
            return {"tila": "jo_tehty", "rooli": nykyinen}
        kat = await (katalogi_lukija or lue_katalogi)(hass, str(info.get("model") or ""), idx)
        valittu = tarjolla(kat).get(rooli)
        if valittu is None:
            raise SlzbVirhe("slzb_rooli_ei_tarjolla")
        if (host, rivit[idx]["portti"]) in set(varatut):
            raise SlzbVirhe("thread_portti_kaytossa")   # Z-Wave käyttää: ei kirjoiteta millään vahvistuksella (teksti kattaa Z-Waven)
        zha_merkinnat = list(await zha_haku(host, rivit[idx]["portti"])) if zha_haku else []
        zha_kayttaa = bool(zha_merkinnat)
        if zha_kayttaa and poista_zha is not True:
            raise SlzbVirhe("slzb_zha_kaytossa")
    except SlzbVirhe:
        st.vaihto = None
        raise
    st._tehtava = hass.async_create_task(
        _aja(hass, st, host, idx, rooli, valittu, zha_kayttaa, zha_merkinnat, kirjoittaja, odotus_s, lukija))
    return {"tila": "aloitettu", "versio": valittu["versio"]}


async def kirjoita_firmware(hass, host, parametrit):
    """POST /api2 (pysmlight `fw_update`). True, jos laite hyväksyi komennon (HTTP 200)."""
    from homeassistant.helpers.aiohttp_client import async_get_clientsession

    try:
        async with async_get_clientsession(hass).post(
            "http://%s/api2" % host, data=urllib.parse.urlencode(parametrit),
            headers={"Content-Type": "application/x-www-form-urlencoded"}, timeout=30,
        ) as r:
            if r.status == 401:
                raise SlzbVirhe("slzb_vaatii_tunnuksen")
            await r.text(encoding="utf-8")
            return r.status == 200
    except SlzbVirhe:
        raise
    except Exception as e:  # noqa: BLE001
        raise SlzbVirhe("slzb_ei_vastaa") from e


def v3_flash(f, idx):
    """Dokumentoitu `POST /api/v3/radios/<n>/flash` (SLZB-OS 3.5.0 alkaen). `eraseNvm`: uuteen rooliin vanha verkkotieto ei kuulu."""
    return "radios/%d/flash" % (idx + 1), {"url": f["_linkki"], "version": _int(f["versio"], 0), "mode": {0: "coordinator", 2: "thread_rcp"}[f["tyyppi"]],
                                           "channel": "release", "baud": f["baud"], "eraseNvm": True}


async def kirjoita_radio(hass, host, info, f, idx):
    """Radion ohjelmisto: vakaalla 3.5.0:lla ja uudemmalla API v3, vanhemmilla `/api2`. Valmistaja poistaa `/api2`:n myöhemmin.
    v3 hylkää virheellisen pyynnön muuttamatta mitään, joten silloin käytetään vielä vanhaa kutsua."""
    from . import threadputki as p

    versio, beta = p.versio(info.get("sw_version"))
    if versio >= p.OS_API3 and not beta:
        try:
            tila, _koodi = await p._v3(hass, host, *v3_flash(f, idx))
        except p.PutkiVirhe as e:
            raise SlzbVirhe(str(e)) from None
        if tila == 200:
            return True
        if tila == 401:
            raise SlzbVirhe("slzb_vaatii_tunnuksen")
        if tila not in (400, 404, 405, 422):
            return False
    return await kirjoita_firmware(hass, host, flash_parametrit(f, idx))


async def _aja(hass, st, host, idx, rooli, valittu, zha_kayttaa, zha_merkinnat, kirjoittaja, odotus_s, lukija=None):
    a = st.vaihto
    try:
        if zha_kayttaa:
            _merkitse(a, "zha")
            for entry_id in list(zha_merkinnat):
                await hass.config_entries.async_remove(entry_id)
        _merkitse(a, "kirjoitus")
        if kirjoittaja is not None:
            hyvaksyi = await kirjoittaja(hass, host, flash_parametrit(valittu, idx))
        else:
            hyvaksyi = await kirjoita_radio(hass, host, await (lukija or lue_info)(host), valittu, idx)
        if not hyvaksyi:
            raise SlzbVirhe("slzb_flash_hylatty")
        _merkitse(a, "odotus")
        loppu = time.monotonic() + FLASH_AIKARAJA_S
        while time.monotonic() < loppu:
            await asyncio.sleep(odotus_s)
            try:
                rivit = {r["idx"]: r for r in radiot_infosta(await (lukija or lue_info)(host))}
            except SlzbVirhe:
                continue                      # laite käynnistyy uudelleen flashauksen jälkeen
            if idx in rivit and (rivit[idx]["rooli"] == rooli or (rooli == "thread" and rivit[idx]["rooli"] == "otbr")):
                _merkitse(a, "valmis")
                return
        # 🔴 Ei väitetä onnistuneeksi: laite ei ehtinyt kertoa uutta roolia.
        a["huomio"] = "slzb_rooli_ei_vahvistunut"
        a["vaihe"] = "valmis"
        a["nro"] = NRO["valmis"]
        a["paivitetty"] = int(time.time())
    except SlzbVirhe as e:
        a["virhe"] = str(e)
        a["paivitetty"] = int(time.time())
    except Exception:  # noqa: BLE001
        a["virhe"] = "slzb_odottamaton_virhe"
        a["paivitetty"] = int(time.time())
