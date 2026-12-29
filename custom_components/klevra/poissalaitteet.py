"""💡 Kotona/Poissa: mitä sammuu, jää päälle ja syttyy (Niko 28.12.2026 klo 23.39, lisäosa 1.172.0). Säännöt ilman Home Assistantia.

Sopimus: klevra-home `docs/suunnitelmat/KOTONA-POISSA-LAITTEET-2912.md`. HA-kerros: poissalaitteet_ha.py.
🔴 VANHAT ASETUKSET ENNALLAAN: kun `sammutus` on None eikä `paalla`- ja `ei_muutu`-listoissa ole mitään, tätä koodia ei ajeta lähdössä, ja saapuminen on pois.
🔴 Lisäosa on viimeinen este: se ei luota palvelimen tarkistukseen.
🔴 EI KOSKAAN lukkoja, ovia, hälyttimiä, venttiileitä, kiuasta, lämmitystä, laturia eikä kylmälaitteita. Palvelimella on sama sääntö (poissaLaitteet.js).
"""
import copy
import json
import logging
import pathlib
import re
import unicodedata

_LOGGER = logging.getLogger(__name__)

KYKY = 1                      # kuvauksen `laitteet_tuki`: palvelin ja sovellus tunnistavat ominaisuuden tästä, ei versiosta
KOKEILU_S = 60
SEURANTA_S = 10
PALAUTUS_YRITYS_S = 600       # laite, joka ei vastaa palautuksessa (HA käynnistyy): näin kauan yritetään
TUORE_S = 600                 # vanhempi «kotona»-tieto ei sytytä valoja: se on voinut odottaa kodin paluuta
UUDET = {"sammutus": None, "paalla": [], "ei_muutu": [], "paalla_pimealla": False, "valoksi": [],
         "tulo": {"paalla": False, "valot": [], "pimealla": True, "kuka": "ensimmainen", "sammuu_min": None}}
DOMAINIT = ("light", "switch")
ID = re.compile(r"(light|switch)\.[a-z0-9_]{1,200}")

# ── Kielletyt nimet ──
# Sanat ovat tiedostossa poissalaitteet-sanat.json, joka on tavulleen sama palvelimella (src/data). Kummankin testi vaatii tiivisteen SANAT_SHA256.
# a = aina kielletyt (kiuas, lukko, hälytin, vesi, laturi, liesi, lämmitys, kylmälaite, ovenavaaja), b = paikat (ovi, portti, autotalli, sauna), valo = valosanat.
SANAT_TIEDOSTO = "poissalaitteet-sanat.json"
SANAT_SHA256 = "477fd88e93998ce288ee9acce72e9251308a2b6132c1a8d8966d474e8417c616"


def _lue_sanat():
    """Moduulin omalla lataajalla: tiedosto luetaan tuonnissa kuten koodi. None = lista puuttuu tai on rikki."""
    try:
        d = json.loads(__spec__.loader.get_data(str(pathlib.Path(__file__).with_name(SANAT_TIEDOSTO))))
        return d if all(isinstance(x, str) for r in ("a", "b", "valo") for k in ("sana", "alku", "loppu", "osa", "lauseet") for x in d[r][k]) else None
    except Exception:  # noqa: BLE001 – rikkinäinen lista ei estä Klevraa käynnistymästä, mutta yhtäkään laitetta ei silloin ohjata
        _LOGGER.error("Klevra: tiedostoa %s ei voitu lukea. Kotona/Poissa-laitteita ei ohjata.", SANAT_TIEDOSTO)
        return None


SANAT = _lue_sanat()


def sanat(*osat):
    """Pienet kirjaimet, ä=a, ö=o ja å=a. Muu kuin a–z ja 0–9 erottaa sanat."""
    s = unicodedata.normalize("NFKD", " ".join(str(x or "") for x in osat).lower())
    return re.sub(r"[^a-z0-9]+", " ", re.sub("[\u0300-\u036f]", "", s)).split()


def _osuu(ryhma, idt):
    def yksi(x):
        return not any(e in x for e in ryhma.get("ei_osa", ())) and (
            x in ryhma["sana"] or x.startswith(tuple(ryhma["alku"])) or x.endswith(tuple(ryhma["loppu"])) or any(o in x for o in ryhma["osa"]))

    teksti = f" {' '.join(idt)} "
    return any(yksi(x) for x in idt) or any(f" {l} " in teksti for l in ryhma["lauseet"])


def valosana(nimi):
    """Kertooko nimi, että laite on valo? Puhdas."""
    return SANAT is not None and _osuu(SANAT["valo"], sanat("", nimi))


def nimen_kielto(eid, nimi="", valoksi=False):
    """"a", "b" tai None. Kytkimellä a kieltää aina ja b, ellei käyttäjä ole merkinnyt kytkintä valoksi. 🔴 Kytkimen nimessä oleva valosana ei salli
    mitään: «Kiuas ja valot» sammuttaisi kiukaan. Valolla a kieltää, ellei nimessä ole valosanaa, eikä b kiellä. Puhdas."""
    if SANAT is None:
        return "a"
    s, valo = sanat(eid.split(".", 1)[-1], nimi), eid.startswith("light.")
    if _osuu(SANAT["a"], s) and not (valo and _osuu(SANAT["valo"], s)):
        return "a"
    return "b" if not valo and not valoksi and _osuu(SANAT["b"], s) else None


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
    if k == "valoksi":             # kytkimet, jotka käyttäjä on merkinnyt valoiksi: palvelin laskee listan
        if any(not e.startswith("switch.") for e in _idt(v, 100)):
            raise _ei()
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
