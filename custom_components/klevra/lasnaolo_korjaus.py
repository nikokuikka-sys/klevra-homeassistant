"""👤 Vanha läsnäolon virhe: valot sammuvat heti liikkeen loputtua (Niko 28.12.2026, lisäosa 1.170.0).

Läsnäoloautomaatiossa (`klevra_lp…`) on laukaisin jokaisesta tunnistimesta (tila `off` N ajan) ja valosta (`on` N ajan). Ennen versiota
1.170.0 ehto tarkisti vain, että tunnistin on `off` juuri nyt. Kun toinen laukaisin laukesi heti liikkeen loputtua, valot sammuivat.
Korjaus lisää ehtoon puuttuvan `for`-keston automaation omasta laukaisimesta. Mikään muu ei muutu.

Puhtaat funktiot, ei Home Assistantia eikä kirjoituksia. 🔴 Mitä ei ymmärretä, sitä ei merkitä korjattavaksi."""
from __future__ import annotations

import copy
import hashlib
import json

ETULIITE = "klevra_lp"
#: Sama vara kuin sovelluksessa (LiikeLasnaolo.ehdonKesto): ehdon kesto on laukaisimen kesto − 5 s.
VARA_S = 5


def sekunteina(x):
    """HA:n `for` (HH:MM:SS, HH:MM, sekunnit tai {hours, minutes, seconds}) → sekunnit, tai None."""
    if isinstance(x, bool) or x is None:
        return None
    if isinstance(x, (int, float)):
        return int(x) if x >= 0 else None
    try:
        if isinstance(x, dict):
            if not x or set(x) - {"days", "hours", "minutes", "seconds"}:
                return None
            osat = [int(x.get(k) or 0) for k in ("days", "hours", "minutes", "seconds")]
            return osat[0] * 86400 + osat[1] * 3600 + osat[2] * 60 + osat[3]
        osat = [int(o) for o in str(x).split(":")]
    except (TypeError, ValueError):
        return None
    if any(o < 0 for o in osat) or not 2 <= len(osat) <= 3:
        return None
    return osat[0] * 3600 + osat[1] * 60 + (osat[2] if len(osat) == 3 else 0)


def _lista(rivi, *avaimet):
    """Automaation osa listana vanhalla tai uudella avaimella (`trigger`/`triggers`)."""
    for a in avaimet:
        v = rivi.get(a)
        if v:
            return v if isinstance(v, list) else [v]
    return []


def _entiteetit(x):
    e = x.get("entity_id")
    return [e] if isinstance(e, str) else [i for i in e if isinstance(i, str)] if isinstance(e, list) else []


def _puuttuvat(rivi):
    """[(ehto, laukaisimen kesto)]: ehdot, joista kesto puuttuu ja joiden puute voi sammuttaa valot liian aikaisin."""
    if not isinstance(rivi, dict) or not str(rivi.get("id") or "").startswith(ETULIITE):
        return []
    kestot, muut = {}, set()
    for t in _lista(rivi, "trigger", "triggers"):
        if not isinstance(t, dict) or t.get("enabled") is False or (t.get("platform") or t.get("trigger")) != "state":
            continue
        s = sekunteina(t.get("for"))
        for e in _entiteetit(t):
            muut.add(e)
            if str(t.get("to")) == "off" and s and s > VARA_S:
                kestot[e] = max(s, kestot.get(e, 0))
    ulos = []
    for c in _lista(rivi, "condition", "conditions"):
        if not isinstance(c, dict) or c.get("enabled") is False or c.get("condition") != "state" or str(c.get("state")) != "off" or c.get("for") is not None:
            continue
        ent = _entiteetit(c)
        if not ent or any(e not in kestot for e in ent):
            continue
        # Yhden tunnistimen oma laukaisin takaa jo keston. Virhe syntyy vain, kun jokin muu voi laukaista.
        if muut - set(ent) or len(ent) > 1:
            ulos.append((c, max(kestot[e] for e in ent)))
    return ulos


def puute(rivi):
    """None = kunnossa tai ei läsnäolo. Muuten {kesto_s, tunnistimet}."""
    p = _puuttuvat(rivi)
    if not p:
        return None
    return {"kesto_s": max(s for _c, s in p), "tunnistimet": sorted({e for c, _s in p for e in _entiteetit(c)})}


def korjaa(rivi):
    """Uusi rivi, jossa puuttuvat kestot ovat paikoillaan. Alkuperäinen rivi ei muutu."""
    uusi = copy.deepcopy(rivi)
    for c, s in _puuttuvat(uusi):
        k = s - VARA_S
        c["for"] = "%02d:%02d:%02d" % (k // 3600, k % 3600 // 60, k % 60)
    return uusi


def tunniste(rivi):
    """Rivin sisällön tiiviste: omistaja vahvistaa juuri sen rivin, jonka hän näki, ja peruutus koskee vain muuttumatonta riviä."""
    return hashlib.sha256(json.dumps(rivi, sort_keys=True, default=str, ensure_ascii=False).encode("utf-8")).hexdigest()[:32]
