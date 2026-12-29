"""🕘 Shellyn omat ajastukset luettavaksi (Niko 29.12.2026). Vain luku: Klevra ei muuta, kytke pois eikä poista niitä.

Gen2+: Schedule.List. Gen1: /settings → relays[] ja lights[] (schedule, schedule_rules). Yksi laite kerrallaan ja vain, kun omistaja avaa sivun.
🔴 Laite, joka ei vastaa, on virhe (`ei_yhteytta`), ei tyhjä luettelo. Rivi, jota ei ymmärretä, kerrotaan (`aika` None), ei pudoteta.
🔴 Ei osoitteita, skriptien sisältöä eikä muiden kutsujen parametreja. Puhdas moduuli: ei Home Assistant -tuontia."""
from __future__ import annotations

import asyncio
import re

AIKARAJA = 10
RIVEJA = 40
PAIVAT = {n: i for i, n in enumerate(("sun", "mon", "tue", "wed", "thu", "fri", "sat"))}      # 0 = sunnuntai, kuten sovelluksessa
_AURINKO = re.compile(r"@(sunrise|sunset)(?:([+-])((?:\d+(?:\.\d+)?[hms]?)+))?")
_KESTO = re.compile(r"(\d+(?:\.\d+)?)([hms]?)")
_GEN1 = re.compile(r"(\d{2})(\d{2})([ab]s[rs])?-([0-6]{1,7})-(on|off)")


class Virhe(Exception):
    """Syykoodi."""


def _paivat(x):
    """Cronin viikonpäivät → [0–6], None = joka päivä, False = ei ymmärretä."""
    if x == "*":
        return None
    ulos = set()
    for osa in str(x).lower().split(","):
        a, _, b = osa.partition("-")
        rajat = [PAIVAT[y] if y in PAIVAT else int(y) if y.isdigit() and int(y) < 7 else None for y in ([a, b] if b else [a])]
        if None in rajat:
            return False
        p = rajat[0]
        ulos.add(p)
        while p != rajat[-1]:
            p = (p + 1) % 7
            ulos.add(p)
    return None if len(ulos) == 7 else sorted(ulos)


def aika(spec):
    """Schedule.List `timespec` → {kello | aurinko + siirto_min, paivat} tai None."""
    osat = str(spec or "").split()
    m = _AURINKO.fullmatch(osat[0]) if osat else None
    if m and (len(osat) == 1 or len(osat) == 4 and osat[1:3] == ["*", "*"]):
        s = sum(float(n) * {"h": 3600, "m": 60}.get(y, 1) for n, y in _KESTO.findall(m[3] or ""))
        perus = {"aurinko": "nousu" if m[1] == "sunrise" else "lasku", "siirto_min": round(s / 60) * (-1 if m[2] == "-" else 1)}
    elif len(osat) == 6 and osat[3:5] == ["*", "*"] and all(o.isdigit() for o in osat[:3]) and int(osat[1]) < 60 and int(osat[2]) < 24:
        perus = {"kello": f"{int(osat[2]):02d}:{int(osat[1]):02d}"}
    else:
        return None
    pv = _paivat(osat[-1]) if len(osat) > 1 else None
    return None if pv is False else {**perus, "paivat": pv}


def rpc_rivit(vastaus):
    tyot = vastaus.get("jobs") if isinstance(vastaus, dict) else None
    if not isinstance(tyot, list):
        raise Virhe("ei_yhteytta")
    ulos = []
    for t in tyot[:RIVEJA]:
        if not isinstance(t, dict):
            continue
        for c in t.get("calls") if isinstance(t.get("calls"), list) and t["calls"] else [None]:
            metodi, p = str((c or {}).get("method") or "").lower() if isinstance(c, dict) else "", (c or {}).get("params") if isinstance(c, dict) else None
            p = p if isinstance(p, dict) else {}
            laji = metodi.split(".")[0] if metodi in ("switch.set", "light.set") else None
            ulos.append({"id": t.get("id"), "paalla": t.get("enable") is True, "aika": aika(t.get("timespec")), "laji": laji,
                         "kanava": p.get("id") if laji and isinstance(p.get("id"), int) else None, "suunta": ("on" if p["on"] else "off") if laji and isinstance(p.get("on"), bool) else None})
    return ulos


def gen1_rivit(settings):
    if not isinstance(settings, dict) or not any(isinstance(settings.get(k), list) for k in ("relays", "lights")):
        raise Virhe("ei_yhteytta")
    ulos = []
    for avain, laji in (("relays", "switch"), ("lights", "light")):
        for i, r in enumerate(settings.get(avain) or []):
            for s in (r.get("schedule_rules") or [])[:RIVEJA] if isinstance(r, dict) else []:
                m, a = _GEN1.fullmatch(str(s)), None
                if m and (m[3] or int(m[1]) < 24) and int(m[2]) < 60:
                    # 🔴 Shellyn ohje ei kerro, mikä viikonpäivä numero 0 on: päiviä ei arvata, vain sanotaan, ettei ajastus ole joka päivä.
                    joka = len(set(m[4])) == 7
                    a = {**({"aurinko": "nousu" if m[3][2] == "r" else "lasku", "siirto_min": (int(m[1]) * 60 + int(m[2])) * (-1 if m[3][0] == "b" else 1)} if m[3] else {"kello": f"{m[1]}:{m[2]}"}),
                         "paivat": None, **({} if joka else {"osa_paivista": True})}
                ulos.append({"id": None, "paalla": r.get("schedule") is True, "aika": a, "laji": laji, "kanava": i, "suunta": m[5] if m else None})
    return ulos


async def lue(rpc=None, block=None):
    """Laitteen ajastukset. Virhe, jos laite ei vastaa."""
    try:
        if rpc is not None:
            return rpc_rivit(await asyncio.wait_for(rpc.call_rpc("Schedule.List"), AIKARAJA))
        await asyncio.wait_for(block.update_settings(), AIKARAJA)
        return gen1_rivit(block.settings)
    except Virhe:
        raise
    except Exception:  # noqa: BLE001 — laite ei vastannut tai ei tunne kutsua
        raise Virhe("ei_yhteytta") from None
