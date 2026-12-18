"""🧵 Matter-laitteen verkko (HALLINTA 80, Niko 18.12.2026, Aqara W500: HA:n laitesivulla «Thread, Homey Pro»).

Lukee Matter-solmun omat attribuutit (python-matter-server: `node.node_data.attributes`, avain «endpoint/klusteri/attribuutti»):
- Thread Network Diagnostics (klusteri 53): NetworkName (2), RoutingRole (1)
- General Diagnostics (51) NetworkInterfaces (0): liitännän tyyppi (1 Wi-Fi, 2 Ethernet, 4 Thread)
- Wi-Fi (54) / Ethernet (55) -klusterien olemassaolo varalla

Vain luku. Mitään ei arvata: kenttä puuttuu vastauksesta, jos solmu ei kertonut sitä. Puhtaat funktiot, jotta ne voi testata ilman HA:ta.
"""
from __future__ import annotations

import re
from typing import Any

_SOLMU_TUNNISTE = re.compile(r"-([0-9A-Fa-f]{16})-")

_LIITANTA_TYYPIT = {1: "wifi", 2: "ethernet", 4: "thread"}
_REITITYS = {
    0: "tuntematon", 1: "unspecified", 2: "sleepy_end_device", 3: "end_device", 4: "reed", 5: "router", 6: "leader",
}


def solmu_id_tunnisteesta(tunnisteet) -> int | None:
    """HA:n Matter-laitteen identifier (`deviceid_<fabric>-<solmu 16 heksaa>-MatterNodeDevice`) → solmun numero."""
    for ident in tunnisteet or ():
        try:
            domain, arvo = ident
        except (TypeError, ValueError):
            continue
        if domain != "matter":
            continue
        m = _SOLMU_TUNNISTE.search(str(arvo))
        if m:
            return int(m.group(1), 16)
    return None


def _teksti(arvo: Any, enint: int = 64) -> str | None:
    if isinstance(arvo, str) and arvo.strip():
        return arvo.strip()[:enint]
    return None


def verkko_tiedot(attribuutit: dict | None) -> dict:
    """Solmun attribuuteista {tyyppi, verkko_nimi, rooli}; tyhjä dict, jos solmu ei kertonut mitään tunnistettavaa."""
    a = attribuutit or {}
    ulos: dict = {}
    nimi = _teksti(a.get("0/53/2"))
    tyyppi = None
    for liitanta in (a.get("0/51/0") or []):
        if isinstance(liitanta, dict):
            t = liitanta.get("7")
            if liitanta.get("1") in (True, 1) and t in _LIITANTA_TYYPIT:
                tyyppi = _LIITANTA_TYYPIT[t]
                break
    if tyyppi is None:
        if nimi is not None:
            tyyppi = "thread"
        elif "0/54/0" in a or "0/54/4" in a:
            tyyppi = "wifi"
        elif "0/55/0" in a:
            tyyppi = "ethernet"
    if tyyppi:
        ulos["tyyppi"] = tyyppi
    if nimi:
        ulos["verkko_nimi"] = nimi
    rooli = a.get("0/53/1")
    if isinstance(rooli, int) and rooli in _REITITYS and rooli > 1:
        ulos["rooli"] = _REITITYS[rooli]
    return ulos
