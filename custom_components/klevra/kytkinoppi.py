"""🔘 OPETETUT KYTKINMALLIT (1.176.0, Niko 29.12.2026 klo 16.11): painike tunnistetaan omistajan opettamasta laukaisimesta.

Moni kytkin lähettää kaikki painikkeensa samasta Zigbee-kanavasta. Palvelin lähettää kodin opetetut mallit kerran opettamisen jälkeen, ja ne pysyvät
kodin omassa varastossa: tunnistus toimii ilman nettiä. Painike saa oman numeron 201–212 (`ALKU` + paikka) niin kuin viisinappi.py:n painikkeet.
🔴 Vain tulkinta: ei ohjausta eikä viestejä laitteille. 🔴 Tuntematonta tapahtumaa ei arvata painikkeeksi. Puhdas."""
from __future__ import annotations

import re
import unicodedata

ALKU, PAIKKOJA, MALLEJA, LAUKAISIMIA = 200, 12, 60, 12
ELEET = ("lyhyt", "tupla", "tripla", "pitka")
NAPPI = re.compile(r"o([1-9]|1[0-2])")
KOMENTO = re.compile(r"[A-Za-z0-9_ .:-]{1,60}")
#: Laite kertoo näillä itsestään, ei painalluksesta.
MELU = re.compile(r"attribute|check_?in|battery|status|notification|query|get_|report", re.I)


def osa(s) -> str:
    """Sama vertailumuoto kuin palvelimella (kytkinMuodot.js avainOsa)."""
    return re.sub(r"\s+", " ", re.sub(r"[\x00-\x1f\x7f|]+", " ", unicodedata.normalize("NFKC", str(s or ""))).strip()).lower()[:80]


def avaimet(laite_id, valmistaja, malli) -> tuple:
    """Laitteen oma opetus ensin, sitten malli."""
    return (f"laite:{laite_id}", *((f"{osa(valmistaja) or '*'}|{osa(malli)}",) if osa(malli) else ()))


def _arvo(x):
    if x is None or isinstance(x, (bool, float)):
        return x
    if isinstance(x, int):
        return int(x)                    # zigpyn omat lukutyypit tavallisiksi
    return x[:60] if isinstance(x, str) else None


def _arvot(x):
    return {str(k)[:40]: _arvo(v) for k, v in list(x.items())[:12]} if isinstance(x, dict) else {}


def raaka(data) -> dict | None:
    """zha_event sellaisenaan opettamista varten, tai None, jos se ei voi olla painallus."""
    k = data.get("command") if isinstance(data, dict) else None
    if not isinstance(k, str) or not KOMENTO.fullmatch(k) or MELU.search(k):
        return None
    r = {"lahde": "zha", "komento": k}
    for oma, n in (("kanava", "endpoint_id"), ("klusteri", "cluster_id")):
        if isinstance(data.get(n), int) and not isinstance(data.get(n), bool):
            r[oma] = int(data[n])
    p, a = _arvot(data.get("params")), data.get("args")
    if p:
        r["params"] = p
    elif isinstance(a, dict) and a:
        r["args"] = _arvot(a)
    elif isinstance(a, (list, tuple)) and a:
        r["args"] = [_arvo(x) for x in a[:8]]
    return r


def _laukaisin(x) -> dict | None:
    if not isinstance(x, dict) or x.get("ele") not in ELEET:
        return None
    if x.get("lahde") == "z2m":
        t = x.get("toiminto")
        return {"ele": x["ele"], "lahde": "z2m", "toiminto": t} if isinstance(t, str) and KOMENTO.fullmatch(t) else None
    if x.get("lahde") != "zha" or not isinstance(x.get("komento"), str) or not KOMENTO.fullmatch(x["komento"]):
        return None
    r = {"ele": x["ele"], "lahde": "zha", "komento": x["komento"]}
    for n, katto in (("kanava", 240), ("klusteri", 65535)):
        v = x.get(n)
        if v is not None:
            if isinstance(v, bool) or not isinstance(v, int) or not 0 <= v <= katto:
                return None
            r[n] = v
    if isinstance(x.get("params"), dict) and x["params"]:
        r["params"] = _arvot(x["params"])
    elif isinstance(x.get("args"), dict) and x["args"]:
        r["args"] = _arvot(x["args"])
    elif isinstance(x.get("args"), list) and x["args"]:
        r["args"] = [_arvo(y) for y in x["args"][:8]]
    return r


def tarkista(mallit) -> dict | None:
    """Palvelimen lista → {avain: [{paikka, laukaisimet}]} tai None. Yksikin virhe hylkää kaiken: puolikas kartta näyttäisi väärän painikkeen."""
    if not isinstance(mallit, list) or len(mallit) > MALLEJA:
        return None
    ulos = {}
    for m in mallit:
        if not isinstance(m, dict) or not isinstance(m.get("avain"), str) or not 3 <= len(m["avain"]) <= 170 or not isinstance(m.get("painikkeet"), list) or not 1 <= len(m["painikkeet"]) <= PAIKKOJA:
            return None
        l, nahty = [], []
        for p in m["painikkeet"]:
            n = p.get("paikka") if isinstance(p, dict) else None
            la = [_laukaisin(x) for x in p["laukaisimet"]] if isinstance(n, int) and not isinstance(n, bool) and 1 <= n <= PAIKKOJA and isinstance(p.get("laukaisimet"), list) else []
            if not 1 <= len(la) <= LAUKAISIMIA or None in la or any(x["paikka"] == n for x in l):
                return None
            for x in la:
                ilman = {k: v for k, v in x.items() if k != "ele"}
                if ilman in nahty:
                    return None              # sama laukaisin kahdella painikkeella: ei tiedetä, kumpaa painettiin
                nahty.append(ilman)
            l.append({"paikka": n, "laukaisimet": la})
        ulos[m["avain"]] = l
    return ulos


def osuu(x, data) -> bool:
    """Onko tämä zha_event (tai automaation ehto) laukaisin `x`?"""
    if x.get("lahde") == "z2m" or not isinstance(data, dict) or data.get("command") != x["komento"]:
        return False
    if any(data.get(n) is not None and x.get(k) is not None and data[n] != x[k] for k, n in (("kanava", "endpoint_id"), ("klusteri", "cluster_id"))):
        return False
    p = data.get("params") if isinstance(data.get("params"), dict) else {}
    if any(k not in p or p[k] != v for k, v in (x.get("params") or {}).items()):
        return False
    a, oma = data.get("args"), x.get("args")
    if isinstance(oma, dict):
        return isinstance(a, dict) and all(k in a and a[k] == v for k, v in oma.items())
    return not oma or (isinstance(a, (list, tuple)) and list(a) == oma)


def tunnista(kartta, data):
    """zha_event → (paikka, ele) tai None. Tarkin ehto voittaa."""
    l = [(len(x.get("params") or x.get("args") or ()), p["paikka"], x["ele"]) for p in kartta or () for x in p["laukaisimet"] if osuu(x, data)]
    return max(l, key=lambda r: r[0])[1:] if l else None


def tunnista_z2m(kartta, toiminto):
    return next(((p["paikka"], x["ele"]) for p in kartta or () for x in p["laukaisimet"] if x["lahde"] == "z2m" and x["toiminto"] == str(toiminto or "").strip()), None)


def painallus(v):
    return {"kanava": ALKU + v[0], "tapa": v[1]} if v else None


def laukaisin(kartta, painike, tapa) -> dict | None:
    """Automaation laukaisin painikkeelle «o3». 🔴 Listana tulevaa args-arvoa ei voi verrata automaatiossa tarkasti: silloin ei mitään.

    🔴 Automaatio ei tunne tarkinta ehtoa niin kuin `tunnista`: jos jokin muu kartan tapahtuma täyttää tämänkin ehdon, sääntö laukeaisi väärästä painalluksesta. Silloin ei mitään."""
    m = NAPPI.fullmatch(painike) if isinstance(painike, str) else None
    x = next((x for p in kartta or () if m and p["paikka"] == int(m[1]) for x in p["laukaisimet"] if x["ele"] == tapa and x["lahde"] == "zha"), None)
    if x is None or isinstance(x.get("args"), list):
        return None
    if any(y is not x and y["lahde"] == "zha" and osuu(x, tapahtuma("", y)) for p in kartta for y in p["laukaisimet"]):
        return None
    return {k: x[k] for k in ("kanava", "klusteri", "komento", "params", "args") if k in x}


def tapahtuma(ieee, x) -> dict:
    """Automaation event_data."""
    return {"device_ieee": ieee, **{n: x[k] for k, n in (("kanava", "endpoint_id"), ("klusteri", "cluster_id"), ("komento", "command"), ("params", "params"), ("args", "args")) if k in x}}


def siirra(r, kartta_laitteelle):
    """Kodin automaation rivi uuden kartan mukaan → (rivi | None, [{ieee, painike, tapa, muutos}]). Puhdas.

    Sääntö kuuluu painikkeelle (`klevra_painike`), ei vanhalle tapahtumalle: kun painike opetetaan uudelleen, sen tapahtuma vaihtuu. Painike, jota uusi kartta ei
    tunnista tarkasti, menettää laukaisimensa, ja rivi ilman laukaisimia on None. `kartta_laitteelle(ieee)` → kartta, tai False, kun laitetta ei löydy (rivi pysyy)."""
    nimi = "triggers" if "triggers" in r else "trigger"
    uudet, muutokset = [], []
    for t in r.get(nimi) if isinstance(r.get(nimi), list) else []:
        v, d = (t.get("variables"), t.get("event_data")) if isinstance(t, dict) else (None, None)
        p = v.get("klevra_painike") if isinstance(v, dict) else None
        kartta = kartta_laitteelle(d.get("device_ieee")) if isinstance(d, dict) and isinstance(d.get("device_ieee"), str) and isinstance(p, str) and NAPPI.fullmatch(p) else False
        if kartta is False:
            uudet.append(t)
            continue
        x = laukaisin(kartta, p, v.get("klevra_tapa"))
        e = tapahtuma(d["device_ieee"], x) if x else None
        if e != d:
            muutokset.append({"ieee": d["device_ieee"], "painike": p, "tapa": v.get("klevra_tapa"), "muutos": "siirtyy" if e else "poistuu"})
        if e:
            uudet.append({**t, "event_data": e})
    return (r, []) if not muutokset else ({**r, nimi: uudet} if uudet else None, muutokset)


def painikkeet(kartta) -> list:
    """Kytkimen rivin painikkeet palvelimelle. `oikea` ja `sidottava`: kanava, jonka voi yhdistää suoraan valoon."""
    ulos = []
    for p in kartta:
        x = p["laukaisimet"][0]
        ulos.append({"kanava": ALKU + p["paikka"], "nimi": f"o{p['paikka']}", "oikea": x.get("kanava"), "sidottava": x.get("klusteri") in (6, 8),
                     "ohjaa": [t for t in ELEET if laukaisin(kartta, f"o{p['paikka']}", t)]})
    return ulos


def eleet(kartta) -> list:
    return [{"kanava": ALKU + p["paikka"], "tapa": t} for p in kartta for t in ELEET if any(x["ele"] == t for x in p["laukaisimet"])]
