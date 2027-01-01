"""❄️ PAKKAS- JA KOSTEUSVAHTI HOME ASSISTANTIN AUTOMAATIONA (HALLINTA 126, Home 10, 23.12.2026; Nikon päätös klo 8.15: palvelin ei ohjaa).
Puhdas logiikka; HA-kerros: vahtiautomaatio_ha.py.

Yksi sääntö (anturi, rajat, laitteet) = yksi automaatio. Se ohjaa laitteita SUORAAN, ei lisäosan kautta: vahti toimii, vaikka lisäosa ei latautuisi.
🔴 Home Assistantin raja-arvolaukaisin laukeaa vain rajan ylityksestä. Siksi lisäksi tarkistus 30 min välein ja käynnistyksessä, ja raja tarkistetaan
aina toiminnossa. Rajojen välissä ei tehdä mitään (hystereesi), eikä mitään tehdä ilman lukemaa: sama sääntö kuin palvelimen `valvontaPaatos`.
🔴 Ei arvata: jos automaatiossa on muuta kuin tässä kirjoitettu, se on `muokattu`, eikä sen päälle kirjoiteta ilman erillistä lupaa."""
from __future__ import annotations

import hashlib
import json
import re

ETULIITE = "klevra_vahti_"
TARKISTUS_MIN = 30
SAANTOJA_MAX, LAITTEITA_MAX = 6, 10
KUVAUS = ("Klevran vahti. Rajat, laitteet ja päällä-tilan voi muuttaa Klevrassa. Jos muutat rajan täällä, muuta se sekä laukaisimeen "
          "että toiminnon ehtoon.")
_ID = re.compile(re.escape(ETULIITE) + r"([A-Za-z0-9]{1,20})_([0-5])")
_ANTURI = re.compile(r"sensor\.[a-z0-9][a-z0-9_]*")
_LAITE = re.compile(r"(switch|light|fan|input_boolean|climate|water_heater|humidifier)\.[a-z0-9][a-z0-9_]*")


class VahtiVirhe(Exception):
    """Syy (tunniste) käyttäjälle näytettäväksi."""


def tunnus(vahti_id, i):
    return f"{ETULIITE}{vahti_id}_{i}"


def pura_tunnus(automaatio_id):
    m = _ID.fullmatch(str(automaatio_id or ""))
    return (m.group(1), int(m.group(2))) if m else None


def _luku(v):
    if isinstance(v, bool) or v is None:
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    if x != x or x in (float("inf"), float("-inf")):
        return None
    return int(x) if x == int(x) else x


def puhdista(d):
    """Palvelimen pyyntö → tarkistettu vahti tai VahtiVirhe. Yksikin kelvoton sääntö hylkää kaiken: puolikas vahti ei ole vahti."""
    d = d if isinstance(d, dict) else {}
    i = str(d.get("id") or "")
    if not re.fullmatch(r"[A-Za-z0-9]{1,20}", i):
        raise VahtiVirhe("vahti_ei_kelpaa")
    s = d.get("saannot")
    if not isinstance(s, list) or not 1 <= len(s) <= SAANTOJA_MAX:
        raise VahtiVirhe("saannot_ei_kelpaa")
    ulos = []
    for x in s:
        x = x if isinstance(x, dict) else {}
        alle, yli = _luku(x.get("alle")), _luku(x.get("yli"))
        laitteet = x.get("laitteet")
        if not _ANTURI.fullmatch(str(x.get("anturi") or "")):
            raise VahtiVirhe("anturi_ei_kelpaa")
        if alle is None or yli is None or alle >= yli:
            raise VahtiVirhe("rajat_ei_kelpaa")
        if x.get("suunta") not in ("ala", "yla"):
            raise VahtiVirhe("suunta_ei_kelpaa")
        if not isinstance(laitteet, list) or not 1 <= len(laitteet) <= LAITTEITA_MAX or len(set(map(str, laitteet))) != len(laitteet) \
                or any(not _LAITE.fullmatch(str(e)) or str(e).startswith("climate.klevra_piiri_") for e in laitteet):
            raise VahtiVirhe("laitteet_ei_kelpaa")
        ulos.append({"anturi": x["anturi"], "alle": alle, "yli": yli, "suunta": x["suunta"], "laitteet": [str(e) for e in laitteet]})
    return {"id": i, "nimi": str(d.get("nimi") or "Vahti")[:70], "saannot": ulos}


def _rivi(vahti, i, s):
    def ohjaa(paalle):
        # Yksi vikaantunut laite ei saa estää muita.
        return [{"service": e.split(".")[0] + (".turn_on" if paalle else ".turn_off"), "target": {"entity_id": e}, "continue_on_error": True} for e in s["laitteet"]]

    raja = {"platform": "numeric_state", "entity_id": s["anturi"]}
    ehto = {"condition": "numeric_state", "entity_id": s["anturi"]}
    nimi = vahti["nimi"] + (f" {i + 1}" if len(vahti["saannot"]) > 1 else "")
    return {"id": tunnus(vahti["id"], i), "alias": nimi, "description": KUVAUS, "mode": "queued", "max": 5,
            "trigger": [{**raja, "below": s["alle"]}, {**raja, "above": s["yli"]}, {"platform": "time_pattern", "minutes": f"/{TARKISTUS_MIN}"},
                        {"platform": "homeassistant", "event": "start"}],
            "condition": [],
            "action": [{"choose": [{"conditions": [{**ehto, "below": s["alle"]}], "sequence": ohjaa(s["suunta"] == "ala")},
                                   {"conditions": [{**ehto, "above": s["yli"]}], "sequence": ohjaa(s["suunta"] == "yla")}]}]}


def rakenna(vahti):
    return [_rivi(vahti, i, s) for i, s in enumerate(vahti["saannot"])]


# ── Luku: HA:n editori kirjoittaa saman automaation toisin (triggers/trigger, action/service, yksittäinen arvo listana) ──

_LISTAT = {"triggers": "trigger", "conditions": "condition", "actions": "action"}


def _tasoita(x, avain=None):
    """Sama merkitys → sama muoto, jotta editorin tallennus ei näytä muokkaukselta."""
    if isinstance(x, dict):
        return {k: _tasoita(v, k) for k, v in x.items() if k not in ("alias", "enabled", "id", "metadata") and not (k in ("data", "variables") and not v)}
    if isinstance(x, list):
        if avain == "entity_id" and len(x) == 1:
            return x[0]
        return [_tasoita(v) for v in x]
    n = _luku(x) if avain in ("above", "below", "max") else None
    return x if n is None else n


def _askeleet(rivi):
    """(laukaisimet, ehdot, toiminnot) tasoitettuna; platform/service vanhaan muotoon."""
    r = {_LISTAT.get(k, k): v for k, v in rivi.items()}
    lista = lambda v: [] if v is None else (v if isinstance(v, list) else [v])  # noqa: E731

    def nimet(x):
        if isinstance(x, list):
            return [nimet(v) for v in x]
        if not isinstance(x, dict):
            return x
        y = {k: nimet(v) for k, v in x.items()}
        if "trigger" in y and isinstance(y["trigger"], str):
            y["platform"] = y.pop("trigger")
        if "action" in y and isinstance(y["action"], str):
            y["service"] = y.pop("action")
        for k in ("conditions", "sequence", "choose"):
            if k in y:
                y[k] = lista(y[k])
        return y

    return tuple(_tasoita(nimet(lista(r.get(k)))) for k in ("trigger", "condition", "action"))


def _pois_kaytosta(x):
    if isinstance(x, dict):
        return x.get("enabled") is False or any(_pois_kaytosta(v) for v in x.values())
    return isinstance(x, list) and any(_pois_kaytosta(v) for v in x)


def lue_saanto(rivi):
    """Automaatiorivi → {anturi, alle, yli, suunta, laitteet, muokattu}. Rajat luetaan toiminnon ehdoista: ne ratkaisevat, mitä tapahtuu."""
    tyhja = {"anturi": None, "alle": None, "yli": None, "suunta": None, "laitteet": [], "muokattu": True}
    try:
        _, _, toimet = _askeleet(rivi)
        ala, yla = toimet[0]["choose"]
        c, d = ala["conditions"][0], yla["conditions"][0]
        laitteet = [a["target"]["entity_id"] for a in ala["sequence"]]
        s = {"anturi": c["entity_id"], "alle": c["below"], "yli": d["above"], "laitteet": laitteet,
             "suunta": "ala" if ala["sequence"][0]["service"].endswith(".turn_on") else "yla"}
        puhdas = puhdista({"id": "x", "saannot": [s]})["saannot"][0]
        oikea = _askeleet(_rivi({"id": "x", "nimi": "x", "saannot": [puhdas]}, 0, puhdas))
    except (KeyError, IndexError, TypeError, ValueError, AttributeError, VahtiVirhe):
        return tyhja
    return {**puhdas, "muokattu": oikea != _askeleet(rivi) or bool(set(rivi) & {"use_blueprint", "variables"}) or _pois_kaytosta(rivi)}


def lue(rivit):
    """Automaatiorivit → {vahdin id: {id, nimi, saannot: {i: sääntö}, muokattu}}"""
    ulos = {}
    for r in rivit if isinstance(rivit, list) else []:
        p = pura_tunnus(r.get("id")) if isinstance(r, dict) else None
        if p is None:
            continue
        v = ulos.setdefault(p[0], {"id": p[0], "nimi": str(r.get("alias") or "")[:80], "saannot": {}, "muokattu": False})
        s = lue_saanto(r)
        v["saannot"][p[1]] = s
        v["muokattu"] = v["muokattu"] or s["muokattu"]
    return ulos


_KYTKETTAVAT = ("switch", "light", "fan", "input_boolean", "humidifier")


def viat(saannot, tila_fn):
    """Laitteet, jotka eivät juuri nyt ole säännön mukaisessa tilassa tai eivät vastaa (1.1.2027: epäonnistunut laitekutsu näkyviin, myös kun
    laite toimii valmistajan pilven kautta). `tila_fn(entiteetti)` → tilan teksti tai None. Rajojen välissä sääntö ei odota mitään, eikä pois
    päältä olevaa tai muokattua sääntöä arvioida. Hetkellinen ero heti rajan ylityksen jälkeen on tavallista: palvelin kertoo vasta pysyvästä."""
    ulos = []
    for s in saannot:
        if s.get("paalla") is not True or s.get("muokattu") or s.get("anturi") is None:
            continue
        x = _luku(tila_fn(s["anturi"]))
        if x is None:
            continue
        paalle = (s["suunta"] == "ala") if x < s["alle"] else (s["suunta"] == "yla") if x > s["yli"] else None
        if paalle is None:
            continue
        for e in s["laitteet"]:
            t = tila_fn(e)
            if t in (None, "unavailable", "unknown"):
                ulos.append({"laite": e, "syy": "ei_vastaa"})
            elif e.split(".")[0] in _KYTKETTAVAT and t != ("on" if paalle else "off"):
                ulos.append({"laite": e, "syy": "vaara_tila"})
    return ulos[:10]


def tunniste(v):
    """Lyhyt sormenjälki siitä, mitä koti ajaa: muokkaus Klevrassa tehdään tähän versioon."""
    return hashlib.sha256(json.dumps([sorted(v["saannot"].items()), v.get("paalla")], sort_keys=True).encode()).hexdigest()[:12]


__all__ = ["ETULIITE", "VahtiVirhe", "lue", "lue_saanto", "puhdista", "pura_tunnus", "rakenna", "tunniste", "tunnus", "viat"]
