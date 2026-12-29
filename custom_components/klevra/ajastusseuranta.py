"""🕘 Syttyivätkö valot ajallaan (Niko hyväksyi mallin 29.12.2026 klo 16.40). Säännöt ilman Home Assistantia, HA-kerros: ajastusseuranta_ha.py.

Jokaisesta Klevran ajastuksesta (laukaisu vain kellosta tai auringosta), joka ohjaa valoja, kirjataan jokaisen valon todellinen tulos.
🔴 Tieto puuttuu ≠ onnistui: `ei_tiedossa` on oma tuloksensa, eikä sitä lasketa kumpaankaan suuntaan.
🔴 Ihmisen oma muutos ei ole vika (`muutettu`), eikä sen jälkeen yritetä uudelleen.
🔴 Ajastuksesta, jolla on muu ehto kuin viikonpäivä tai kertapäivä, ei sanota «ei käynnistynyt»: ajo voi jäädä pois oikein."""
from __future__ import annotations

import re
from datetime import date, timedelta

KYKY = 1                        # vastauksen `tuki`: palvelin ja sovellus tunnistavat ominaisuuden tästä, ei versiosta
ETULIITE = "klevra_"
# Näillä on oma toteutuksensa ja oma historiansa.
MUUT = ("klevra_tilanne_", "klevra_vahti_")
VALMIS_S = 300                  # näin pian ajastuksen jälkeen tulos on lopullinen
AJALLAAN_S = 60
YRITYKSET_S = (20, 80, 200)     # uudet yritykset ajastuksen jälkeen: enintään kolme, kaikki viiden minuutin sisällä
KAYNNISTYS_S = 90               # näin kauan ajastuksen hetkestä odotetaan automaation käynnistymistä
PAIVIA, RIVEJA = 8, 1500
SULJETTU = ("unavailable", "unknown")
PALVELUT = {"turn_on": "on", "turn_off": "off"}
VALO = re.compile(r"(light|switch)\.[a-z0-9_]{1,200}")
VIIKONPAIVAT = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
TULOKSET = ("ajallaan", "myohassa", "uudella", "tekematta", "muutettu", "ei_tiedossa")
SYYT = ("poissa_verkosta", "ei_vastannut", "laite_puuttuu", "ei_kaynnistynyt", "ajo_keskeytyi", "ha_poissa", "ha_kaynnistyi")
_KERTA = re.compile(r"\{\{ now\(\)\.strftime\('%Y-%m-%d'\) == '(20\d\d-\d\d-\d\d)' \}\}")
_KELLO = re.compile(r"([01]?\d|2[0-3]):([0-5]\d)(?::([0-5]\d))?")
_SIIRTO = re.compile(r"([+-]?)(\d{1,2}):(\d{2})(?::(\d{2}))?")


def _lista(x):
    return x if isinstance(x, list) else [] if x is None else [x]


def _sekunnit(x):
    """HA:n siirto («-00:15:00», sekunnit tai sanakirja) sekunteina. None = ei ymmärretä."""
    if x is None:
        return 0
    if isinstance(x, bool):
        return None
    if isinstance(x, (int, float)):
        return int(x)
    m = _SIIRTO.fullmatch(str(x).strip())
    return (-1 if m[1] == "-" else 1) * (int(m[2]) * 3600 + int(m[3]) * 60 + int(m[4] or 0)) if m else None


def _laukaisin(t):
    if not isinstance(t, dict) or t.get("enabled") is False:
        return None
    laji = t.get("platform") or t.get("trigger")
    if laji == "time":
        ulos = [_KELLO.fullmatch(str(a)) for a in _lista(t.get("at"))]
        return [{"kello": int(m[1]) * 3600 + int(m[2]) * 60 + int(m[3] or 0)} for m in ulos] if ulos and all(ulos) else None
    if laji == "sun" and t.get("event") in ("sunrise", "sunset"):
        s = _sekunnit(t.get("offset"))
        return None if s is None else [{"aurinko": t["event"], "siirto": s}]
    return None


def _kohteet(askeleet):
    """(kohteet, selva): heti ajettavat valot järjestyksessä. selva = askeleissa ei ole ehtoa eikä mallia, joten jokainen valo pitää ohjata."""
    ulos, selva = {}, True
    for a in _lista(askeleet):
        palvelu = str((a or {}).get("service") or (a or {}).get("action") or "") if isinstance(a, dict) else ""
        if isinstance(a, dict) and "delay" in a:
            break                                   # viiveen jälkeiset seurataan kutsuista
        if not palvelu:
            return {}, False
        dom, _, p = palvelu.partition(".")
        if dom not in ("light", "switch", "homeassistant") or p not in PALVELUT:
            continue
        kohde = a.get("target") if isinstance(a.get("target"), dict) else {}
        data = a.get("data") if isinstance(a.get("data"), dict) else {}
        idt = _lista(kohde.get("entity_id") or data.get("entity_id") or a.get("entity_id"))
        if not idt or not all(isinstance(e, str) and re.fullmatch(r"[a-z_]+\.[a-z0-9_]+", e) for e in idt):
            selva = False                           # alue, kerros tai malli: kohteet nähdään vasta kutsusta
            continue
        for e in idt:
            if VALO.fullmatch(e):
                ulos.pop(e, None)
                ulos[e] = {"suunta": PALVELUT[p], "data": {k: v for k, v in data.items() if k != "entity_id"}}
    return ulos, selva


def lue(rivi):
    """automations.yaml:n rivi → ajastus tai None. Vain Klevran omat, joiden jokainen laukaisin on kello tai aurinko. Puhdas."""
    if not isinstance(rivi, dict):
        return None
    tid = str(rivi.get("id") or "")
    if not tid.startswith(ETULIITE) or tid.startswith(MUUT):
        return None
    raaka = _lista(rivi.get("trigger") or rivi.get("triggers"))
    laukaisimet = [_laukaisin(t) for t in raaka]
    if not laukaisimet or not all(laukaisimet):
        return None
    paivat, kerta, ehdollinen = None, None, False
    for e in _lista(rivi.get("condition") or rivi.get("conditions")):
        if isinstance(e, dict) and e.get("condition") == "time" and not set(e) - {"condition", "weekday"}:
            pv = {VIIKONPAIVAT.index(p) for p in _lista(e.get("weekday")) if p in VIIKONPAIVAT}
            paivat = pv if paivat is None else paivat & pv
        elif isinstance(e, dict) and e.get("condition") == "template" and (m := _KERTA.fullmatch(str(e.get("value_template")).strip())):
            kerta = m[1]
        else:
            ehdollinen = True
    kohteet, selva = _kohteet(rivi.get("action") or rivi.get("actions"))
    return {"tunnus": tid[len(ETULIITE):], "nimi": str(rivi.get("alias") or "")[:80], "laukaisimet": [x for l in laukaisimet for x in l],
            "paivat": paivat, "kerta": kerta, "ehdollinen": ehdollinen, "kohteet": kohteet, "selva": selva}


def paiva_kelpaa(a, pv: date):
    return (a["paivat"] is None or pv.weekday() in a["paivat"]) and (a["kerta"] is None or a["kerta"] == pv.isoformat())


def hetket(a, alku, loppu, kello):
    """Ajastuksen hetket (aikaleimat) välillä ]alku, loppu]. `kello`: paiva(ts), kello(pv, s) ja aurinko(pv, laji) → aikaleima tai None. Puhdas."""
    ulos, pv = set(), kello.paiva(alku) - timedelta(days=1)
    while pv <= kello.paiva(loppu) + timedelta(days=1):
        for l in a["laukaisimet"]:
            t = kello.kello(pv, l["kello"]) if "kello" in l else kello.aurinko(pv, l["aurinko"])
            if t is None:
                continue
            t += l.get("siirto", 0)
            # Ehto tarkistetaan ajohetken päivästä: siirto voi viedä keskiyön yli.
            if alku < t <= loppu and paiva_kelpaa(a, kello.paiva(t)):
                ulos.add(t)
        pv += timedelta(days=1)
    return sorted(ulos)


def tulos(x, tila, nyt):
    """Valon tulos: (tulos, syy) tai None, kun seuranta on vielä kesken. x = seurattava valo, tila = laitteen tila nyt. Puhdas."""
    if x["saavutti"] is not None:
        if x.get("muun"):
            return "muutettu", None
        # Klevran uusi yritys vain, kun muutos tuli varmasti sen komennosta.
        if x["yrityksia"] and x["oma"]:
            return "uudella", None
        return ("ajallaan" if x["saavutti"] - x["aika"] <= AJALLAAN_S else "myohassa"), None
    if x["koskettu"]:
        return "muutettu", None
    if nyt - x["aika"] < VALMIS_S:
        return None
    if tila is None:
        return "tekematta", "laite_puuttuu"
    return "tekematta", x.get("syy") or ("poissa_verkosta" if tila in SULJETTU else "ei_vastannut")


def yritetaanko(x, tila, nyt):
    """Onko uuden yrityksen aika? Luvan ja laitteen kiellot tarkistaa kutsuja. Puhdas."""
    n = x["yrityksia"]
    return x["saavutti"] is None and not x["koskettu"] and tila is not None and tila not in SULJETTU and n < len(YRITYKSET_S) \
        and YRITYKSET_S[n] <= nyt - x["aika"] < VALMIS_S and nyt - x.get("yritetty", 0) >= AJALLAAN_S / 2


def rajaa(rivit, nyt):
    """Kahdeksan päivää, enintään RIVEJA riviä, vanhin ensin pois."""
    return [r for r in rivit if nyt - r["aika"] < PAIVIA * 86400][-RIVEJA:]


def siisti(rivit):
    """Levyltä luetut rivit: vain ehjät. Vioittunut rivi ei estä muita."""
    ulos = []
    for r in rivit if isinstance(rivit, list) else []:
        if isinstance(r, dict) and isinstance(r.get("aika"), (int, float)) and not isinstance(r.get("aika"), bool) and r.get("tulos") in TULOKSET \
                and isinstance(r.get("laite"), str) and isinstance(r.get("tunnus"), str) and r.get("suunta") in ("on", "off"):
            ulos.append(r)
    return ulos
