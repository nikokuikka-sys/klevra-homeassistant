"""💡 Shellyn oma sammutusaika (auto_off): valo sammuu laitteen omalla ajastimella, vaikka verkko tai Home Assistant olisi poikki.

Säännöt:
  · vain Gen2+ (Switch/Light.GetConfig ja SetConfig, avaimet auto_off ja auto_off_delay)
  · irrotetulla tulolla (in_mode=detached) aikaa ei aseteta: painikkeen toiminto ohjaa silloin lähtöä eri reittiä
  · muutos luetaan takaisin; mitään muuta asetusta ei kirjoiteta
  · vertaa ja kirjoita: jos palvelin kertoo lukemansa arvon (`odotettu`) ja laitteessa on jo muuta, ei ylikirjoiteta
Puhdas moduuli: ei Home Assistant -tuontia. `rpc` = olio, jolla on `call_rpc(metodi, runko)` ja `config`."""
from __future__ import annotations

import asyncio
import re

AIKARAJA = 15
MIN_S, MAX_S = 30, 86400
_MAC = re.compile(r"^[0-9a-f]{12}$")


class Virhe(Exception):
    """Hylkäys; viesti = syykoodi."""


def pyynto(tiedot) -> dict:
    """{mac, kanava, sekunnit?, odotettu?}: ilman `sekunnit` vain luku, 0 = pois, muuten MIN_S..MAX_S."""
    t = tiedot if isinstance(tiedot, dict) else {}
    mac, kanava, s = str(t.get("mac") or ""), t.get("kanava"), t.get("sekunnit")
    if not _MAC.match(mac) or type(kanava) is not int or not 0 <= kanava <= 15:
        raise Virhe("sammutusaika_ei_kelpaa")
    if s is not None and (type(s) is not int or not (s == 0 or MIN_S <= s <= MAX_S)):
        raise Virhe("sammutusaika_ei_kelpaa")
    o = t.get("odotettu")
    if o is not None and not (isinstance(o, dict) and type(o.get("paalla")) is bool and (o.get("sekunnit") is None or type(o.get("sekunnit")) is int)):
        raise Virhe("sammutusaika_ei_kelpaa")
    return {"mac": mac, "kanava": kanava, "sekunnit": s, "odotettu": o}


async def _rpc(rpc, metodi, runko):
    return await asyncio.wait_for(rpc.call_rpc(metodi, runko), AIKARAJA)


def muuttunut(c, odotettu, s) -> bool:
    """Onko laitteen arvo muuttunut Klevran lukemasta? Jo halutussa arvossa oleva ei ole ristiriita."""
    if odotettu is None:
        return False
    paalla, nyt = c.get("auto_off") is True, c.get("auto_off_delay")
    if paalla is bool(s) and (not s or nyt == s):
        return False
    return paalla is not odotettu["paalla"] or (paalla and nyt != odotettu.get("sekunnit"))


def _tulos(tulos, c) -> dict:
    s = c.get("auto_off_delay")
    return {"tulos": tulos, "paalla": c.get("auto_off") is True,
            "sekunnit": int(s) if isinstance(s, (int, float)) else None, "in_mode": c.get("in_mode")}


async def aja(rpc, p) -> dict:
    """Lue tai aseta. Komponentti on laitteen oman configin mukaan `light:N` tai `switch:N`."""
    config = getattr(rpc, "config", None) or {}
    n = p["kanava"]
    nimi = next((x for x in ("Light", "Switch") if f"{x.lower()}:{n}" in config), None)
    if nimi is None:
        raise Virhe("kanava_ei_loydy")
    ennen = await _rpc(rpc, f"{nimi}.GetConfig", {"id": n}) or {}
    s = p["sekunnit"]
    if s is None:
        return _tulos("luettu", ennen)
    if s and ennen.get("in_mode") == "detached":
        raise Virhe("irrotettu_tulo")
    if muuttunut(ennen, p.get("odotettu"), s):
        raise Virhe("sammutusaika_muuttunut")
    muutos = {"auto_off": True, "auto_off_delay": s} if s else {"auto_off": False}
    await _rpc(rpc, f"{nimi}.SetConfig", {"id": n, "config": muutos})
    jalkeen = await _rpc(rpc, f"{nimi}.GetConfig", {"id": n}) or {}
    if jalkeen.get("auto_off") is not bool(s) or (s and jalkeen.get("auto_off_delay") != s):
        raise Virhe("ei_vahvistunut")
    return _tulos("asetettu", jalkeen)
