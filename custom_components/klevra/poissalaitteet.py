"""💡 Kotona/Poissa: mitä sammuu, jää päälle ja syttyy (Niko 28.12.2026 klo 23.34, lisäosa 1.172.0). Säännöt ilman Home Assistantia.

Sopimus: klevra-home `docs/suunnitelmat/KOTONA-POISSA-LAITTEET-2912.md`. HA-kerros: poissalaitteet_ha.py.
🔴 VANHAT ASETUKSET ENNALLAAN: kun `sammutus` on None eikä `paalla`- ja `ei_muutu`-listoissa ole mitään, tätä koodia ei ajeta lähdössä, ja saapuminen on pois.
🔴 EI KOSKAAN lukkoja, ovia, hälyttimiä, venttiileitä, kiuasta, lämmitystä, laturia eikä kylmälaitteita. Palvelimella on sama sääntö (poissaLaitteet.js).
"""
import copy
import re

KYKY = 1                      # kuvauksen `laitteet_tuki`: palvelin ja sovellus tunnistavat ominaisuuden tästä, ei versiosta
KOKEILU_S = 60
SEURANTA_S = 10
PALAUTUS_YRITYS_S = 600       # laite, joka ei vastaa palautuksessa (HA käynnistyy): näin kauan yritetään
TUORE_S = 600                 # vanhempi «kotona»-tieto ei sytytä valoja: se on voinut odottaa kodin paluuta
UUDET = {"sammutus": None, "paalla": [], "ei_muutu": [], "paalla_pimealla": False,
         "tulo": {"paalla": False, "valot": [], "pimealla": True, "kuka": "ensimmainen", "sammuu_min": None}}
DOMAINIT = ("light", "switch")
ID = re.compile(r"(light|switch)\.[a-z0-9_]{1,200}")

# Nimestä tai tunnuksesta. Sama lista palvelimella (poissaLaitteet.js KIELLETTY): muuta molempiin.
# Ovet ja portit koskevat vain kytkimiä: valo nimeltä «Ulko-ovi» on oven valo. Kiuas, lämmitys, laturi ja kylmälaite kielletään myös valona näkyvästä releestä.
OVI = re.compile(r"\b((?!\w*(?:kaap|laatik))\w*ov(?:i|en|et)|\w*port(?:ti|in)|gate|garage|door)\b")
KIELLETTY = re.compile(
    r"\b(\w*lukko|\w*lukon|\w*lukitus|lock|locks|doorlock|deadbolt|\w*häly\w*|\w*haly(?:t|tin|ttimen)\w*|alarm|siren|sireen\w*|sireeni\w*"
    r"|\w*venttiil\w*|valve|\w*sulku\w*|kiuas|kiuka\w*|sauna heater|\w*lämm(?:ity|in|ön|it)\w*|\w*lamm(?:ity|in|on|it)\w*|heat\w*|heater|\w*patteri\w*|radiator|\w*termosta\w*|thermostat|\w*varaaja\w*|boiler|\w*pumppu|\w*pumpun|pump"
    r"|\w*laturi\w*|charger|charging|wallbox|\w*lataus\w*|\w*latauks\w*|evse|\w*jääkaap\w*|\w*jaakaap\w*|\w*pakast\w*|\w*kylmiö|fridge|freezer|refrigerator|kylmäkaap\w*)\b")
VALO = re.compile(r"\b(\w*valo|\w*valot|\w*valon|\w*lamppu|\w*lampun|light|lights|lamp|led|\w*valaisin|\w*valaistus)\b")


def sanat(*osat):
    return re.sub(r"[^a-z0-9åäö]+", " ", " ".join(str(x or "") for x in osat).lower()).strip()


def nimi_kieltaa(eid, nimi=""):
    """Viittaako nimi tai tunnus kiellettyyn laitteeseen? «Ulko-oven valo» on valo. Puhdas."""
    s = sanat(eid.split(".", 1)[-1], nimi)
    return bool(KIELLETTY.search(s) or (eid.startswith("switch.") and OVI.search(s))) and not VALO.search(s)


class LaiteVirhe(Exception):
    """Hylätty asetus. Viesti on syy-koodi, `kohde` laitteen tunnus."""

    def __init__(self, syy, kohde=None):
        super().__init__(syy)
        self.kohde = kohde


def _ei():
    return LaiteVirhe("asetus_ei_kelpaa")


def _idt(x, katto):
    if not isinstance(x, list) or len(x) > katto or not all(isinstance(e, str) and ID.fullmatch(e) for e in x):
        raise _ei()
    return list(dict.fromkeys(x))


def _kirkkaudet(x):
    if not isinstance(x, list) or len(x) > 50:
        raise _ei()
    ulos = []
    for r in x:
        if not isinstance(r, dict) or set(r) - {"id", "kirkkaus"} or not isinstance(r.get("id"), str) or not ID.fullmatch(r["id"]):
            raise _ei()
        k = r.get("kirkkaus")
        if k is not None and (isinstance(k, bool) or not isinstance(k, (int, float)) or k != int(k) or not 1 <= k <= 100):
            raise LaiteVirhe("kirkkaus_ei_kelpaa", r["id"])
        if any(y["id"] == r["id"] for y in ulos):
            raise LaiteVirhe("laite_kahdesti", r["id"])
        ulos.append({"id": r["id"], "kirkkaus": None if k is None else int(k)})
    return ulos


def _totuus(x):
    if not isinstance(x, bool):
        raise _ei()
    return x


def tarkista(k, v):
    """Yhden uuden kentän arvo tarkistettuna."""
    if k == "sammutus":
        if v not in (None, "kaikki", "valitut"):
            raise _ei()
        return v
    if k == "paalla":
        return _kirkkaudet(v)
    if k == "ei_muutu":
        return _idt(v, 100)
    if k == "paalla_pimealla":
        return _totuus(v)
    if k == "tulo":
        if not isinstance(v, dict) or set(v) != set(UUDET["tulo"]) or v["kuka"] not in ("ensimmainen", "jokainen"):
            raise _ei()
        m = v["sammuu_min"]
        if m is not None and (isinstance(m, bool) or not isinstance(m, (int, float)) or m != int(m) or not 1 <= m <= 240):
            raise _ei()
        return {"paalla": _totuus(v["paalla"]), "valot": _kirkkaudet(v["valot"]), "pimealla": _totuus(v["pimealla"]), "kuka": v["kuka"], "sammuu_min": None if m is None else int(m)}
    raise _ei()


def ristiriita(a):
    """Sama laite kahdessa lähdön listassa → virhe."""
    nahty = set()
    for e in [*(a["valot"] if a["sammutus"] == "valitut" else []), *(x["id"] for x in a["paalla"]), *a["ei_muutu"]]:
        if e in nahty:
            raise LaiteVirhe("laite_kahdesti", e)
        nahty.add(e)


def kaytossa(a):
    """Onko lähdössä yhtään uutta asetusta? False = täsmälleen vanha toiminta."""
    return a["sammutus"] is not None or bool(a["paalla"]) or bool(a["ei_muutu"])


def valitut(a):
    """Laitteet, joille laitesääntö tarkistetaan: [(id, kirkkaus)]. Vanhan toiminnan `valot`-lista ei kuulu tähän."""
    return [*((e, None) for e in (a["valot"] if a["sammutus"] == "valitut" else [])), *((x["id"], x["kirkkaus"]) for x in a["paalla"]), *((e, None) for e in a["ei_muutu"]),
            *((x["id"], x["kirkkaus"]) for x in a["tulo"]["valot"])]


def oletukset():
    return copy.deepcopy(UUDET)


# ── Laitteen tila ──────────────────────────────────────────────────────────

def lukema(state, attributes):
    """[tila, kirkkaus 0–255 | None]. Tuntematon tai puuttuva → None."""
    if state not in ("on", "off"):
        return None
    b = (attributes or {}).get("brightness")
    return [state, int(b) if state == "on" and isinstance(b, (int, float)) and not isinstance(b, bool) else None]


def sama(a, b):
    """Sama tila ja lähes sama kirkkaus: lamppu pyöristää oman askeleensa mukaan."""
    if not a or not b or a[0] != b[0]:
        return False
    return a[1] is None or b[1] is None or abs(a[1] - b[1]) <= 6


def lue_tila(d):
    """Levyltä luettu muisti. Rikkinäinen osa jää pois, eikä se estä Klevran käynnistymistä."""
    d = d if isinstance(d, dict) else {}
    luku = lambda x: isinstance(x, (int, float)) and not isinstance(x, bool)
    tila = lambda x: x is None or (isinstance(x, list) and len(x) == 2 and x[0] in ("on", "off"))
    rivi = lambda r: isinstance(r, dict) and isinstance(r.get("id"), str) and r.get("teko") in ("pois", "paalle") and isinstance(r.get("tulos"), str) and "kirkkaus" in r and tila(r.get("ennen")) and tila(r.get("jatti"))
    oma = lambda x, ajat: isinstance(x, dict) and isinstance(x.get("id"), str) and x.get("suunta") in ("lahto", "tulo") and all(luku(x.get(a)) for a in ajat) and isinstance(x.get("laitteet"), list) and all(rivi(r) for r in x["laitteet"])
    kartta = lambda x, ehto: {k: y for k, y in (x if isinstance(x, dict) else {}).items() if isinstance(y, dict) and tila(y.get("jatti", 0)) and ehto(y)}
    s, k = d.get("siirtyma"), d.get("kokeilu")
    return {"siirtyma": s if oma(s, ("aika",)) else None,
            "kokeilu": k if oma(k, ("alkoi", "palautuu")) and k.get("tila") in ("kaynnissa", "palautettu", "keskeytetty", "halytys") else None,
            "poissa": kartta(d.get("poissa"), lambda y: isinstance(y.get("pimea"), bool) and "uusittu" in y),
            "ajastetut": kartta(d.get("ajastetut"), lambda y: luku(y.get("asti")) and "kirkkaus" in y)}


def perilla(teko, kirkkaus, nyt):
    """Onko laite siinä tilassa, johon se pyydettiin?"""
    if not nyt or nyt[0] != ("on" if teko == "paalle" else "off"):
        return False
    return teko == "pois" or kirkkaus is None or nyt[1] is None or abs(nyt[1] * 100 / 255 - kirkkaus) <= 3


def rivit_ulos(rivit, kesken_ohi=False):
    """Kuvaukseen vain sovitut kentät. `kesken_ohi`: seuranta on katkennut (HA käynnistyi), joten laite ei vastannut."""
    ulos = []
    for r in rivit or []:
        t = {"id": r["id"], "teko": r["teko"], "tulos": "ei_vastaa" if kesken_ohi and r["tulos"] == "kesken" else r["tulos"]}
        if r.get("palautus"):
            t["palautus"] = r["palautus"]
        ulos.append(t)
    return ulos
