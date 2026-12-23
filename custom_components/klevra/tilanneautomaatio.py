"""🎬 AJASTETTU TILANNE HOME ASSISTANTIN AUTOMAATIONA (HALLINTA 125, Niko 23.12.2026 klo 8.15: «Home Assistantiin luodaan ja järjestelmästä
vain muokataan ajastusta ja nähdään se … niin että palvelin ei ohjaisi ajastuksia»; suunnitelma klevra-home
docs/suunnitelmat/ajastukset-ha-automaatioiksi-1223.md). Puhdas logiikka; HA-kerros: tilanneautomaatio_ha.py.

🔴 AUTOMAATIO ON AINOA TOTUUS ajasta, päivistä ja päällä-tilasta. Sen ainoa toiminto on `klevra.aja_tilanne`; laitteet ja turvarajat ovat
lisäosassa (skeneajastus.py), joten Varttivahti ja vesisuojaus tarkistetaan ajon hetkellä.
🔴 Ei arvata: jos automaatiossa on jotain, mitä sovellus ei osaa näyttää (oma ehto, toinen laukaisin, lisätoiminto), se on `muokattu`, eikä
sen päälle kirjoiteta ilman erillistä lupaa."""
from __future__ import annotations

import hashlib
import json
import re

ETULIITE = "klevra_tilanne_"
LOPPU_PAATE = "_loppu"
PALVELU = "klevra.aja_tilanne"
PAIVAT = ("sun", "mon", "tue", "wed", "thu", "fri", "sat")          # sama numerointi kuin skeneajastus.py: 0 = su
KUVAUS = ("Klevran ajastettu tilanne. Ajan, päivät ja päällä-tilan voi muuttaa täällä tai Klevra Home -sovelluksessa. "
          "Laitteet valitaan sovelluksessa.")
LAUKAISIN = "{{ (trigger.platform if trigger is defined and trigger else none) or 'kasin' }}"
_ID = re.compile(re.escape(ETULIITE) + r"([A-Za-z0-9]{1,20})(" + LOPPU_PAATE + r")?")


def tunnus(tilanne_id, hetki="alku"):
    return ETULIITE + str(tilanne_id) + (LOPPU_PAATE if hetki == "loppu" else "")


def pura_tunnus(automaatio_id):
    """(tilanteen id merkkijonona, 'alku' | 'loppu') tai None."""
    m = _ID.fullmatch(str(automaatio_id or ""))
    return (m.group(1), "loppu" if m.group(2) else "alku") if m else None


def _laukaisin(h):
    if h["laji"] == "kello":
        return {"platform": "time", "at": h["kello"] + ":00"}
    s = int(h["siirto_min"])
    return {"platform": "sun", "event": "sunrise" if h["aurinko"] == "nousu" else "sunset",
            "offset": f"{'-' if s < 0 else '+'}{abs(s) // 60:02d}:{abs(s) % 60:02d}:00"}


def rakenna(t):
    """Puhdistettu tilanne (skeneajastus.puhdista) → 1–2 automaatioriviä. Lopetuksella ei ole päiväehtoa: yön yli menevä loppu kuuluu
    alkupäivään, ja sen tarkistaa lisäosa."""
    def rivi(hetki, h, nimi, ehdot):
        return {"id": tunnus(t["id"], hetki), "alias": nimi[:80], "description": KUVAUS, "mode": "single", "trigger": [_laukaisin(h)],
                "condition": ehdot, "action": [{"service": PALVELU, "data": {"tilanne": str(t["id"]), "hetki": hetki, "laukaisin": LAUKAISIN}}]}

    nimi = t["nimi"] or f"Tilanne {t['id']}"
    ehto = [] if len(t["paivat"]) == 7 else [{"condition": "time", "weekday": [PAIVAT[d] for d in t["paivat"]]}]
    ulos = [rivi("alku", t["alku"], nimi, ehto)]
    if t.get("loppu"):
        ulos.append(rivi("loppu", t["loppu"], nimi + " – loppu", []))
    return ulos


def _lista(rivi, *nimet):
    """HA:n editori kirjoittaa monikossa (`triggers`), vanha muoto on yksikössä. Yksi sanakirja kelpaa listana."""
    for n in nimet:
        if n in rivi:
            v = rivi[n]
            return [] if v is None else (v if isinstance(v, list) else [v])
    return []


def _kello(v):
    """HH:MM(:00) tai sekunnit (YAML 1.1 lukee lainaamattoman 17:30:00:n lukuna). Sekunnit ≠ 0 → None (sovellus ei osaa näyttää)."""
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        return f"{v // 3600:02d}:{v % 3600 // 60:02d}" if 0 <= v < 86400 and v % 60 == 0 else None
    m = re.fullmatch(r"([01]?\d|2[0-3]):([0-5]\d)(?::00)?", str(v or "").strip())
    return f"{int(m.group(1)):02d}:{m.group(2)}" if m else None


def _siirto(v):
    if v in (None, "", 0):
        return 0
    if isinstance(v, int) and not isinstance(v, bool):
        return v // 60 if v % 60 == 0 and abs(v) <= 180 * 60 else None
    m = re.fullmatch(r"([+-]?)(\d{1,2}):([0-5]\d)(?::00)?", str(v).strip())
    if not m:
        return None
    s = (int(m.group(2)) * 60 + int(m.group(3))) * (-1 if m.group(1) == "-" else 1)
    return s if abs(s) <= 180 else None


def _paivat(v):
    lista = [v] if isinstance(v, str) else v
    if not isinstance(lista, list) or not lista or any(x not in PAIVAT for x in lista):
        return None
    return sorted({PAIVAT.index(x) for x in lista})


def _hetki(laukaisimet):
    """(hetki | None, viikonpäivät laukaisimesta | None, muokattu)"""
    if len(laukaisimet) != 1 or not isinstance(laukaisimet[0], dict):
        return None, None, True
    l = laukaisimet[0]
    laji = l.get("platform") or l.get("trigger")
    if l.get("enabled") is False:
        return None, None, True
    if laji == "time":
        k = _kello(l.get("at"))
        p = _paivat(l["weekday"]) if "weekday" in l else None
        ylim = set(l) - {"platform", "trigger", "at", "weekday", "id", "enabled"}
        return ({"laji": "kello", "kello": k} if k else None), p, k is None or bool(ylim) or ("weekday" in l and p is None)
    if laji == "sun" and l.get("event") in ("sunrise", "sunset"):
        s = _siirto(l.get("offset"))
        ylim = set(l) - {"platform", "trigger", "event", "offset", "id", "enabled"}
        return ({"laji": "aurinko", "aurinko": "nousu" if l["event"] == "sunrise" else "lasku", "siirto_min": s} if s is not None else None), None, s is None or bool(ylim)
    return None, None, True


def _oma_toiminto(rivi, tilanne_id, hetki):
    """(kutsuuko automaatio tilannetta, onko siinä jotain muuta)"""
    toimet = _lista(rivi, "actions", "action")
    def oma(a):
        if not isinstance(a, dict) or (a.get("action") or a.get("service")) != PALVELU or a.get("enabled") is False:
            return False
        d = a.get("data") or {}
        return str(d.get("tilanne")) == str(tilanne_id) and d.get("hetki") == hetki
    n = sum(1 for a in toimet if oma(a))
    return n > 0, n != 1 or len(toimet) != 1


def lue(rivit):
    """Automaatiorivit → {tilanteen id: {id, nimi, alku, loppu, paivat, muokattu, ohjaa}}. `alku` voi olla None (sovellus ei osaa näyttää)."""
    ulos = {}
    for r in rivit if isinstance(rivit, list) else []:
        p = pura_tunnus(r.get("id")) if isinstance(r, dict) else None
        if p is None:
            continue
        i, hetki = p
        t = ulos.setdefault(i, {"id": i, "nimi": "", "alku": None, "loppu": None, "paivat": [0, 1, 2, 3, 4, 5, 6], "muokattu": False, "ohjaa": False,
                                "_alku": False})
        h, lp, muokattu = _hetki(_lista(r, "triggers", "trigger"))
        ehdot = _lista(r, "conditions", "condition")
        kutsuu, muuta = _oma_toiminto(r, i, hetki)
        muokattu = muokattu or muuta or bool(set(r) & {"use_blueprint", "variables"})
        if hetki == "loppu":
            t["loppu"] = h
            t["muokattu"] = t["muokattu"] or muokattu or bool(ehdot) or lp is not None
            continue
        t.update(_alku=True, nimi=str(r.get("alias") or "")[:80], alku=h, ohjaa=kutsuu)
        if ehdot:
            e = ehdot[0] if len(ehdot) == 1 and isinstance(ehdot[0], dict) else {}
            ep = _paivat(e.get("weekday")) if e.get("condition") == "time" and set(e) <= {"condition", "weekday", "enabled", "alias"} and e.get("enabled") is not False else None
            if ep is None or lp is not None:
                muokattu = True
            else:
                lp = ep
        if lp is not None:
            t["paivat"] = lp
        t["muokattu"] = t["muokattu"] or muokattu
    for t in ulos.values():
        if not t.pop("_alku"):           # pelkkä lopetus: alku on poistettu Home Assistantissa
            t["muokattu"] = True
    return ulos


def tunniste(t):
    """Lyhyt sormenjälki siitä, mitä koti ajaa: muokkaus sovelluksessa tehdään tähän versioon."""
    return hashlib.sha256(json.dumps([t.get("alku"), t.get("loppu"), t.get("paivat"), t.get("paalla"), t.get("muokattu")], sort_keys=True).encode()).hexdigest()[:12]


__all__ = ["ETULIITE", "PALVELU", "lue", "pura_tunnus", "rakenna", "tunniste", "tunnus"]
