"""📌 Shelly BLU automaattisesti HA:han (HALLINTA 95, Niko 19.12.2026 «Miksi Bluetooth-laitteet eivät tule automaattisesti»).

Kaksi vaihetta, molemmat vain Nikon napista:
  1. `shelly_ble`: Gen2+ Shellyn Shelly-entryn optio `ble_scanner_mode` (HA:n oma Bluetooth-skanneri) pois päältä → `auto`. HA asentaa laitteelle
     skriptin ja laite välittää Bluetooth-mainokset HA:lle, jolloin `bthome`-löydöt syntyvät.
  2. `bthome_hyvaksy`: hyväksytään VAIN ne `bthome`-löydöt, joiden MAC on annetussa listassa (kodin Shelly Cloud -laitelista). Naapurin tai muun
     BLE-laitteen löytöä ei koskaan hyväksytä. Salatut laitteet (`get_encryption_key`) jätetään käyttäjälle: avainta ei haeta eikä kirjata.
🔴 MAC:t eivät mene tulokseen eikä lokiin: tulos on laitekohtainen (`shelly_ble`, tunnisteella) tai pelkät määrät (`bthome_hyvaksy`).
Puhtaat funktiot ovat testattavissa ilman Home Assistantia.
"""
from __future__ import annotations

import re

MAKS_LAITTEITA = 10
MAKS_MACIT = 300
TILAT = ("auto", "passive")
SKANNERI_AVAIN = "ble_scanner_mode"
SKANNERI_POIS = "disabled"

ASETETTU = "asetettu"
JO_ASETETTU = "jo_asetettu"               # skanneri on jo päällä (käyttäjän valintaa ei ylikirjoiteta)
EI_LOYDY = "ei_loydy"                     # HA:ssa ei ole Shelly-entryä tällä tunnisteella
EI_TUETTU = "ei_tuettu"                   # Gen1, ei skriptitukea tai Zigbee-firmware
EI_VARMISTUNUT = "ei_varmistunut"         # optio asetettu, mutta entry ei käynnistynyt 40 s:ssa (laite voi käynnistyä uudelleen)
SYY_EI_SELVINNYT = "syy_ei_selvinnyt"
LAITE_ODOTUS_S = 3   # sekuntia: uusi bthome-laite ehtii laiterekisteriin ennen alueen asetusta

_HEKSA12 = re.compile(r"^[0-9a-f]{12}$")


def siisti_mac(arvo) -> str:
    h = re.sub(r"[:\-\s]", "", str(arvo or "")).lower()
    return h if _HEKSA12.match(h) else ""


def siisti_tila(arvo) -> str:
    return arvo if arvo in TILAT else "auto"


def siisti_laite(x) -> dict | None:
    """{id, mac} tai None. Tunniste on peitetunniste; MAC kelpaa vain 12 heksana."""
    if not isinstance(x, dict):
        return None
    id_ = str(x.get("id") or "").strip()[:40]
    mac = siisti_mac(x.get("mac"))
    return {"id": id_, "mac": mac} if id_ and mac else None


MAKS_HUONENIMI = 60


def siisti_huoneet(x) -> dict[str, str]:
    """{mac12: huoneen nimi} (≤ 300). Epäkelpo MAC tai nimi (tyhjä, liian pitkä, ohjausmerkki) pudotetaan: ei arvausta, ei aluetta."""
    if not isinstance(x, dict):
        return {}
    ulos = {}
    for k, v in list(x.items())[:MAKS_MACIT]:
        mac = siisti_mac(k)
        nimi = v.strip() if isinstance(v, str) else ""
        if mac and nimi and len(nimi) <= MAKS_HUONENIMI and not re.search(r"[\x00-\x1f\x7f]", nimi):
            ulos[mac] = nimi
    return ulos


def siisti_macit(lista) -> set[str]:
    if not isinstance(lista, (list, tuple, set)):
        return set()
    ulos = set()
    for m in list(lista)[:MAKS_MACIT]:
        h = siisti_mac(m)
        if h:
            ulos.add(h)
    return ulos


def flow_mac(f) -> str:
    """bthome-löydön MAC (flow'n unique_id on osoite «AA:BB:…») tai tyhjä."""
    konteksti = (f or {}).get("context") or {}
    return siisti_mac(konteksti.get("unique_id"))


def flow_laji(f) -> str | None:
    """'valmis' (vahvistus riittää), 'salattu' (tarvitsee avaimen) tai None (muu vaihe: ei kosketa)."""
    vaihe = (f or {}).get("step_id")
    if vaihe == "bluetooth_confirm":
        return "valmis"
    if vaihe == "get_encryption_key":
        return "salattu"
    return None
