"""📶 Bluetoothin kunto Klevran selvityksiin (Niko 27.12.2026 «Saatko analysoitua nämä bluetooth signaalit»). Vain luku.

Kaiuttimien mittaukset lisäosasta sekä Home Assistantin Bluetooth-kuuntelijat ja se, miten hyvin kukin anturi kuuluu niihin.
🔴 Bluetooth-osoite, kuuntelijan nimi ja laitteen nimi eivät lähde. Huoneen nimi lähtee palvelimelle, joka vaihtaa sen linkin tunnukseksi. Kuuntelija on järjestysnumero, anturi on laiterekisterin tunnus.
🔴 Vain nimetyt kentät ja arvolajit. Puuttuva tai väärän lajinen arvo on None: ei tiedossa, ei nolla.
"""
from __future__ import annotations

import asyncio
import logging
import re

_LOGGER = logging.getLogger(__name__)

KUNTO_RAJA_S = 4
ANTUREITA = 60
KUUNTELIJOITA = 20
#: Lisäosan `luvut` (klevra_kaiuttimet/docs/RAJAPINTA.md: kentät voivat muuttua). «bitpool_alaraja» ja sitä seuraavat tulevat lisäosasta 0.2.1.
LUVUT = ("bitpool", "rssi", "yhdistetty", "voimakkuus", "viiveen_vaihtelu_ms", "nopeus_ppm", "taajuus", "nielun_taajuus", "soitto_s", "hairioita_s", "hyppy",
         "tyhjeni", "loppui", "radio", "myohassa", "puskuri_min_ms", "ennakko_min_ms", "tauko_max_ms", "suoritin_ka", "suoritin_max",
         "bitpool_alaraja", "bitpool_nyt_enintaan", "bitpool_alin_enintaan", "laadun_pudotuksia", "laatu_alhaalla_s", "laatu_mitattu_s", "signaali_db", "linkin_laatu",
         "lahetys_kbit", "katkoja_min")
VUOROKAUSI = ("katkoja", "soitto_s", "hairioita_s", "seurattu_h")
_KOODI = re.compile(r"^[a-z0-9_.+-]{1,30}$")
_MERKKI = re.compile(r"(?i)^(slzb|shelly|esp)")


def _luku(x):
    return x if isinstance(x, (int, float)) and not isinstance(x, bool) else None


def _koodi(x):
    x = str(x).lower() if isinstance(x, str) else ""
    return x if _KOODI.match(x) and not re.search(r"(?:[0-9a-f]{2}[_-]){3}|[0-9a-f]{12}", x) else None


def _tosi(x):
    return x if isinstance(x, bool) else None


def kaiutin(k, kunto, havainnot, sovittimet):
    """Yhden kaiuttimen rivi. `kunto` = lisäosan `luvut` tai None, `havainnot` jo siivottuina."""
    def olio(x):
        return x if isinstance(x, dict) else {}
    # Lisäosa 0.2.1: kaiuttimen omat kentät `bluetooth` ja `yhteys` mitataan myös, kun musiikki ei soi, joten ne ovat tuoreempia kuin kunnon luvut.
    yhteys, oma = olio(k.get("yhteys")), olio(k.get("bluetooth"))
    y = dict(olio(kunto))
    for uusi in (oma, {n: yhteys.get(n) for n in ("katkoja_min", "signaali_db", "linkin_laatu")}):
        y |= {n: x for n, x in uusi.items() if x is not None}
    vrk = y.get("vuorokausi") if isinstance(y.get("vuorokausi"), dict) else {}
    profiili = _koodi(y.get("profiili"))
    return {"tunnus": str(k["tunnus"]), "huone": str(k.get("huone") or "")[:60] or None, "yhteys": _koodi(yhteys.get("taso")), "neuvo": _koodi(yhteys.get("neuvo")),
            "yhdistetty": k.get("tila") == "yhdistetty", "soi": k.get("soi") is True, "akku": _luku(k.get("akku")),
            "sovitin": sovittimet.get(k.get("sovitin")), "tila": "puhelu" if y.get("puhelutila") is True else "musiikki" if profiili else None,
            "koodekki": _koodi(y.get("koodekki")), "vayla": _koodi(y.get("vayla")), "wifi": _tosi(y.get("wifi")),
            "luvut": {n: _luku(y.get(n)) for n in LUVUT}, "vuorokausi": {n: _luku(vrk.get(n)) for n in VUOROKAUSI}, "havainnot": havainnot}


def kuuntelijat(hass, omat):
    """Home Assistantin kuuntelijat ja anturien kuuluvuus. `omat` = {osoite: numero}, sovittimet joilla kaiuttimet ovat. Ei tiedossa → None."""
    try:
        from homeassistant.components import bluetooth
        from homeassistant.helpers import device_registry

        from .laitetunnus import laitekentta

        numerot, ulos = {}, []
        for s in sorted(bluetooth.async_current_scanners(hass), key=lambda s: (not str(s.adapter).startswith("hci"), str(s.source)))[:KUUNTELIJOITA]:
            oma, merkki = re.match(r"^hci\d$", str(s.adapter)), _MERKKI.match(str(s.name))
            numerot[s.source] = len(numerot) + 1
            haku = getattr(s, "current_mode", None) or getattr(s, "requested_mode", None)
            ulos.append({"nro": numerot[s.source], "laji": "oma" if oma else "verkossa", "sovitin": oma.group(0) if oma else None,
                         "merkki": merkki.group(1).lower() if merkki and not oma else None, "haku": _koodi(getattr(haku, "value", None)),
                         "kuuntelee": _tosi(getattr(s, "scanning", None)), "kaiuttimien_sovitin": omat.get(str(s.source).upper()),
                         "laitteita": len(s.discovered_devices)})
        anturit = []
        for d in device_registry.async_get(hass).devices.values():
            for osoite in [a for laji, a in (c[:2] for c in laitekentta(d, "connections") or ()) if laji == "bluetooth"][:1]:
                rssi = {str(numerot[x.scanner.source]): _luku(x.advertisement.rssi)
                        for x in bluetooth.async_scanner_devices_by_address(hass, osoite.upper(), False) if x.scanner.source in numerot}
                if rssi and len(anturit) < ANTUREITA:
                    anturit.append({"laite_id": d.id, "rssi": rssi})
        return {"kuuntelijat": ulos, "anturit": anturit}
    except Exception as e:  # noqa: BLE001 — Bluetooth-integraatio ei ole käytössä tai sen malli on toinen
        _LOGGER.debug("Klevra-Bluetooth: kuuntelijoita ei saatu (%s)", type(e).__name__)
        return {"kuuntelijat": None, "anturit": None}


#: Pelkistä näistä sanoista koostuva nimi ei kerro kodista mitään, eikä se saa hylätä jokaista havaintoa.
YLEISET = {"kaiutin", "kaiuttimet", "bluetooth", "bt", "klevra", "ääni", "musiikki", "koti", "speaker"}


def nimeton(teksti, nimet):
    """Onko lause ilman kodin omaa nimeä. Lisäosa lupaa sen, mutta tämä lause päätyy kodin ulkopuolelle."""
    t = str(teksti).casefold()
    return not any(len(n) > 2 and n in t and not set(n.split()) <= YLEISET for n in (str(x or "").strip().casefold() for x in nimet))


async def kokoa(hass, http, kunto_ulos):
    """`http(polku)` → vastaus tai None. Lisäosa puuttuu tai ei vastaa → `kaiuttimet` on None, kuuntelijat silti."""
    tila = await http("/tila") or {}
    rivit = [k for k in tila.get("kaiuttimet") or [] if isinstance(k, dict) and k.get("tunnus")] if tila else None
    sov = [s for s in tila.get("sovittimet") or [] if isinstance(s, dict)]
    numerot = {s.get("tunnus"): i for i, s in enumerate(sov, 1)}
    nimet = [x for k in rivit or [] for x in (k.get("nimi"), k.get("huone"))]

    async def yksi(k):
        d = await http(f"/kaiuttimet/{k['tunnus']}/kunto")
        try:
            havainnot = [h for h in kunto_ulos(d)["havainnot"] if nimeton(h["teksti"], nimet)] if d else None
        except Exception:  # noqa: BLE001 — vastauksen malli on toinen
            havainnot = None
        return kaiutin(k, (d or {}).get("luvut"), havainnot, numerot)
    ulos = None if rivit is None else sorted(await asyncio.gather(*(yksi(k) for k in rivit)), key=lambda k: k["tunnus"])
    return {"kaiuttimet": ulos,
            "sovittimet": [{"nro": i, "vayla": _koodi(s.get("vayla")), "paalla": _tosi(s.get("paalla")), "yhdistetty": _luku(s.get("yhdistetty")),
                            "lisatty": _luku(s.get("lisatty")), "suositus": _luku(s.get("suositus"))} for i, s in enumerate(sov, 1)] if tila else None,
            **kuuntelijat(hass, {str(s.get("osoite")).upper(): numerot[s.get("tunnus")] for s in sov})}
