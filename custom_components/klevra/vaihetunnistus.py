"""🔌 VAIHEEN TUNNISTUS kytkentöjen portaista (versio 2, 1.1.2027).

Kun laite kytkeytyy, päämittarin kolmen vaiheen lukemiin tulee porras. Yksi porras ei todista mitään (toinen laite voi kytkeytyä samalla hetkellä),
joten jokainen kytkentä antaa kullekin selitykselle uskottavuuden, ja uskottavuudet yhdistetään (logaritmit summataan):

  · selitykset: L1, L2, L3, kaksi vaihetta (L1+L2, L1+L3, L2+L3), kolmivaiheinen ja «ei näy mittarissa»;
  · porras = vaiheiden mediaani ennen ja jälkeen kytkennän; kohina mitataan samasta ikkunasta kohdasta, jossa mitään ei kytketty;
  · jokaisessa kytkennässä on varaus sille, että muu kuorma vaihtui samaan aikaan: yksi sotkuinen kytkentä ei kaada tulosta eikä yksi osuma tee varmaa;
  · kotiakku tasaa verkkotehon, joten sen vastaliike vähennetään selityksestä (invertterin vaiheet annetaan asetuksena);
  · «varma» = todennäköisyys ≥ 99,9 %, vähintään kolme yksinäänkin tukevaa kytkentää ja tukea kahdelta eri päivältä;
    «todennakoinen» = ≥ 95 % ja kaksi tukevaa; muuten «ei_tiedeta»;
  · jos viimeisten kytkentöjen oma tulos on vahvasti eri kuin koko historian (pistoke siirretty), vanha historia hylätään.

🔴 Ei arvausta: ilman riittävää näyttöä tulos on «ei_tiedeta». Tunnistus ei ohjaa mitään: kuormanhallinta nojaa mitattuihin vaihevirtoihin.
Tasapainotus on havainto sähköalan ammattilaiselle; mitään ei muuteta automaattisesti.

Kaikki tässä tiedostossa on puhdasta ja testattua (`tests/test_vaihetunnistus.py`, yhteinen aineisto `tests/aineisto/vaihetunnistus.json`: samat luvut
kuin palvelimen JavaScript-toteutuksella). HA:n tallentimen luku on `vaiheanalyysi_ha.py`:ssä.
"""
from __future__ import annotations

import math
from bisect import bisect_right
from statistics import median

SAHKO_V = 230.0
SELITYKSET = {
    "L1": (1.0, 0.0, 0.0), "L2": (0.0, 1.0, 0.0), "L3": (0.0, 0.0, 1.0),
    "L1+L2": (0.5, 0.5, 0.0), "L1+L3": (0.5, 0.0, 0.5), "L2+L3": (0.0, 0.5, 0.5),
    "kolmi": (1 / 3, 1 / 3, 1 / 3), "ei_nay": (0.0, 0.0, 0.0),
}
RAJAT = {
    "varma_p": 0.999, "varma_tukea": 3,
    "todennakoinen_p": 0.95, "todennakoinen_tukea": 2,
    "tuki_nat": 2.0,
    "sotku_osuus": 0.15, "sotku_w": 900.0,
    "lattia_w": 6.0,
    "tehon_toleranssi": 0.12,
    "sovitus_sakko": 1.5,
    "muutos_ikkuna": 6, "muutos_p": 0.995,
    "tuki_paivia": 2,
}
MIN_TEHO_W = 40.0        # laitteen oman tehon muutos, joka lasketaan kytkennäksi
SAMANAIKAINEN_S = 10.0   # toinen tunnettu laite kytkeytyi näin lähellä: ei tiedetä, kumman porras se oli
IKKUNA_S = 60            # näytteet kytkennän ympäriltä (ennen ja jälkeen)
KUORMA_ERO_A = 4.0       # epätasapaino: vaiheiden huippujen ero vähintään tämä …
KUORMA_ERO_SUHDE = 1.3   # … ja suurin vähintään 1,3 × pienin
KATKO_S = 60.0           # aikapainotuksessa yksi lukema edustaa enintään tämän verran
KYTKENTOJA_MAX = 60      # laitteen uusimmat kytkennät; vanhemmat eivät vaikuta


def _luku(x):
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if v == v and v not in (float("inf"), float("-inf")) else None


def _med(a):
    return median(a) if a else float("nan")


def _gauss(r2, s2):
    return -0.5 * r2 / s2 - 0.5 * math.log(2 * math.pi * s2)


def _logsum(a, b):
    return a + math.log1p(math.exp(b - a)) if a > b else b + math.log1p(math.exp(a - b))


def siisti(sarja) -> list:
    """[(t, arvo)] → aikajärjestyksessä, vain kelvolliset luvut."""
    ulos = []
    for r in sarja or []:
        try:
            t, a = r
        except (TypeError, ValueError):
            continue
        t, a = _luku(t), _luku(a)
        if t is not None and a is not None:
            ulos.append((t, a))
    ulos.sort(key=lambda x: x[0])
    return ulos


def arvo_ennen(sarja, t):
    """Viimeisin lukema ajalla ≤ t, tai None."""
    ajat = [x[0] for x in sarja]
    i = bisect_right(ajat, t)
    return sarja[i - 1][1] if i else None


def porras(naytteet, tapa: str = "asettunut", suunta: int = 1) -> dict:
    """Porras mittarin näytteistä. `naytteet` = [{t (s kytkentähetkestä), p: [L1, L2, L3]}], ikkuna −60…+60 s.
    'asettunut' = mediaani ennen [−20, −4] ja jälkeen [+6, +20]; harvalla mittarilla kolme lukemaa ennen ja jälkeen.
    'nopea' = jyrkin kahden sekunnin muutos välillä [−3, +10] (kotiakku tasaa portaan pois sekunneissa).
    Palauttaa {ok, d: [3], s: [3]} tai {ok: False, syy}."""
    def v(a, b):
        return [x for x in naytteet if a <= x["t"] <= b]

    def m(lista, k):
        return _med([x["p"][k] for x in lista])

    lattia = RAJAT["lattia_w"]
    if tapa == "nopea":
        l = sorted(naytteet, key=lambda x: x["t"])
        paras = None
        for i in range(2, len(l) - 1):
            if l[i]["t"] < -3 or l[i]["t"] > 10 or l[i + 1]["t"] - l[i - 2]["t"] > 6:
                continue
            d = [(l[i]["p"][k] + l[i + 1]["p"][k]) / 2 - (l[i - 1]["p"][k] + l[i - 2]["p"][k]) / 2 for k in range(3)]
            koko = suunta * (d[0] + d[1] + d[2])
            if paras is None or koko > paras[1]:
                paras = (d, koko)
        if paras is None:
            return {"ok": False, "syy": "naytevali_liian_pitka"}
        tyhjat = []
        for i in range(2, len(l) - 1):
            if l[i + 1]["t"] < -6:
                tyhjat.append([abs((l[i]["p"][k] + l[i + 1]["p"][k]) / 2 - (l[i - 1]["p"][k] + l[i - 2]["p"][k]) / 2) for k in range(3)])
        if len(tyhjat) < 8:
            return {"ok": False, "syy": "liian_vahan_naytteita"}
        return {"ok": True, "d": paras[0], "s": [max(lattia, max(x[k] for x in tyhjat)) for k in range(3)]}
    l0 = sorted(naytteet, key=lambda x: x["t"])
    vali = _med([l0[i + 1]["t"] - l0[i]["t"] for i in range(len(l0) - 1)]) if len(l0) > 2 else 1
    if vali > 3:
        en = [x for x in l0 if x["t"] <= -2]
        ja = [x for x in l0 if x["t"] >= 4]
        if len(en) < 6 or len(ja) < 6:
            return {"ok": False, "syy": "liian_vahan_naytteita"}
        e1, e0, j0, j1 = en[-3:], en[-6:-3], ja[:3], ja[3:6]
        return {"ok": True, "d": [m(j0, k) - m(e1, k) for k in range(3)],
                "s": [max(lattia, 1.3 * max(abs(m(e1, k) - m(e0, k)), abs(m(j1, k) - m(j0, k)))) for k in range(3)]}
    e, j = v(-20, -4), v(6, 20)
    if len(e) < 2 or len(j) < 2:
        return {"ok": False, "syy": "liian_vahan_naytteita"}
    d = [m(j, k) - m(e, k) for k in range(3)]

    def tyhja(a1, a2, b1, b2):
        x, y = v(a1, a2), v(b1, b2)
        return [abs(m(y, k) - m(x, k)) for k in range(3)] if len(x) >= 2 and len(y) >= 2 else None

    t = [x for x in (tyhja(-60, -46, -36, -22), tyhja(-46, -34, -30, -21), tyhja(22, 36, 46, 60)) if x]
    if not t:
        return {"ok": False, "syy": "liian_vahan_naytteita"}
    return {"ok": True, "d": d, "s": [max(lattia, 1.3 * max(x[k] for x in t)) for k in range(3)]}


def uskottavuus(p: dict, suunta: int = 1, teho_w=None, suure: str = "teho", akku=None) -> dict:
    """Yhden kytkennän log-uskottavuus jokaiselle selitykselle. `teho_w` = laitteen oma mitattu porras (itseisarvo) tai None.
    `suure` 'teho' (vaiheen pätöteho) tai 'virta' (virta × 230 V: suuruus sovitetaan väljemmin). `akku` None | 'sym' | 'L1' | 'L2' | 'L3'."""
    if teho_w is None:
        vali = (8.0, 12000.0)
    elif suure == "virta":
        vali = (0.55 * teho_w, 1.9 * teho_w)
    else:
        vali = ((1 - RAJAT["tehon_toleranssi"]) * teho_w, (1 + RAJAT["tehon_toleranssi"]) * teho_w)
    akku_e = (1 / 3, 1 / 3, 1 / 3) if akku == "sym" else SELITYKSET.get(akku) if akku else None
    osuudet = [i / 20 for i in range(21)] if akku_e else [0.0]
    d, s = p["d"], p["s"]
    ulos = {}
    for nimi, e in SELITYKSET.items():
        paras = -math.inf
        for c in ([0.0] if nimi == "ei_nay" else osuudet):
            mm = [e[k] - c * akku_e[k] for k in range(3)] if akku_e else e
            a, sakko = 0.0, 0.0
            if nimi != "ei_nay":
                yla = sum(suunta * d[k] * mm[k] / (s[k] ** 2) for k in range(3))
                ala = sum(mm[k] * mm[k] / (s[k] ** 2) for k in range(3))
                a = min(vali[1], max(vali[0], yla / ala if ala > 0 else vali[0]))
                sakko = (RAJAT["sovitus_sakko"] if teho_w is None or suure == "virta" else 0.0) + (0.7 if akku_e else 0.0)
            puhdas = sotku = 0.0
            for k in range(3):
                r = d[k] - suunta * a * mm[k]
                puhdas += _gauss(r * r, s[k] ** 2 + (0.0 if nimi == "ei_nay" else (0.05 * a * abs(mm[k])) ** 2))
                sotku += _gauss(r * r, s[k] ** 2 + RAJAT["sotku_w"] ** 2)
            paras = max(paras, _logsum(math.log(1 - RAJAT["sotku_osuus"]) + puhdas, math.log(RAJAT["sotku_osuus"]) + sotku) - sakko)
        ulos[nimi] = paras
    return ulos


def _jarjesta(ll: dict) -> list:
    """Selitykset parhaasta alkaen; tasatilanteessa SELITYKSET-järjestys (sama kuin palvelimen toteutuksessa)."""
    return sorted(ll.items(), key=lambda x: -x[1])


def _tulkitse(lista) -> dict:
    if not lista:
        return {"tila": "ei_tiedeta", "selitys": None, "ehdokas": None, "p": 0.0, "tukea": 0, "paivia": 0, "kytkentoja": 0, "tuettu": None}
    s = {k: sum(l["ll"][k] for l in lista) for k in SELITYKSET}
    j = _jarjesta(s)
    norm = -math.inf
    for _, arvo in j:
        norm = _logsum(norm, arvo) if norm != -math.inf else arvo
    p, paras = math.exp(j[0][1] - norm), j[0][0]
    tukevat = []
    for l in lista:
        o = _jarjesta(l["ll"])
        if o[0][0] == paras and o[0][1] - o[1][1] >= RAJAT["tuki_nat"]:
            tukevat.append(l)
    paivia, tukea = len({l.get("paiva") for l in tukevat}), len(tukevat)
    tila = "ei_tiedeta"
    if paras != "ei_nay":
        if p >= RAJAT["varma_p"] and tukea >= RAJAT["varma_tukea"] and paivia >= RAJAT["tuki_paivia"]:
            tila = "varma"
        elif p >= RAJAT["todennakoinen_p"] and tukea >= RAJAT["todennakoinen_tukea"]:
            tila = "todennakoinen"
    ajat = [l["t"] for l in tukevat if l.get("t") is not None]
    return {"tila": tila, "selitys": None if tila == "ei_tiedeta" else paras, "ehdokas": paras, "p": p, "tukea": tukea, "paivia": paivia,
            "kytkentoja": len(lista), "tuettu": max(ajat) if ajat else None}


def paata(kytkennat) -> dict:
    """Laitteen tila kytkennöistä [{ll, paiva, t?}] aikajärjestyksessä. Kytkennän muutos (pistoke siirretty): jos viimeisten kytkentöjen oma tulos
    on vahvasti eri kuin aiempien, vanha historia hylätään ja tila lasketaan vain uusista (`muuttui`)."""
    kaikki = _tulkitse(kytkennat)
    n = RAJAT["muutos_ikkuna"]
    if len(kytkennat) > n:
        for alku in range(len(kytkennat) - n, max(1, len(kytkennat) - 4 * n) - 1, -1):
            u, vanhat = _tulkitse(kytkennat[alku:]), _tulkitse(kytkennat[:alku])
            if u["ehdokas"] != vanhat["ehdokas"] and u["ehdokas"] != "ei_nay" and vanhat["tila"] != "ei_tiedeta" and u["p"] >= RAJAT["muutos_p"] and u["tukea"] >= 3:
                return {**u, "muuttui": True, "ennen": vanhat["selitys"]}
    return kaikki


def korrelaatio(laite, vaiheet, askel: int = 6, kynnys_w: float = 60.0) -> dict:
    """Portaaton kuorma (invertterikompressori): laitteen oman tehon muutoksia verrataan vaiheiden muutoksiin. `laite` = [W], `vaiheet` = [[L1, L2, L3]]
    samalla tahdilla. Kulmakerroin vaiheittain ≈ selityksen osuus. Vaatii laitteen oman tehomittauksen."""
    x, y = [], ([], [], [])
    for i in range(askel, len(laite), askel):
        d = laite[i] - laite[i - askel]
        if abs(d) < kynnys_w:
            continue
        x.append(d)
        for k in range(3):
            y[k].append(vaiheet[i][k] - vaiheet[i - askel][k])
    if len(x) < 12:
        return {"ok": False, "syy": "liian_vahan_muutoksia", "n": len(x)}
    b, se = [], []
    for k in range(3):
        suhteet = [y[k][i] / d for i, d in enumerate(x)]
        bk = _med(suhteet)
        mad = _med([abs(q - bk) for q in suhteet])
        b.append(bk)
        se.append(max(0.03, 1.48 * mad / math.sqrt(len(x)) * 1.6))
    ll = {nimi: sum(_gauss((b[k] - e[k]) ** 2, se[k] ** 2 + 0.08 ** 2) for k in range(3)) for nimi, e in SELITYKSET.items()}
    j = _jarjesta(ll)
    norm = j[0][1]
    for _, arvo in j[1:]:
        norm = _logsum(norm, arvo)
    p = math.exp(j[0][1] - norm)
    e = SELITYKSET[j[0][0]]
    osuu = all(abs(b[k] - e[k]) < 0.2 for k in range(3))
    if j[0][0] == "ei_nay" or not osuu:
        tila = "ei_tiedeta"
    elif p >= RAJAT["varma_p"] and len(x) >= 40:
        tila = "varma"
    elif p >= RAJAT["todennakoinen_p"]:
        tila = "todennakoinen"
    else:
        tila = "ei_tiedeta"
    return {"ok": True, "tila": tila, "selitys": None if tila == "ei_tiedeta" else j[0][0], "ehdokas": j[0][0], "p": p, "kertoimet": b, "n": len(x)}


# ── Sarjoista kytkentöihin ────────────────────────────────────────────────────────────────────────────────────────────

def naytteet_ikkunasta(sarjat, t, kerroin: float = 1.0) -> list:
    """Kolmesta muutossarjasta [(t, arvo)] sekunnin välein näytteet kytkentähetken `t` ympäriltä (anturi raportoi vain muutokset: arvo pysyy,
    kunnes uusi tulee). `kerroin` muuntaa lukeman wateiksi (virta × 230). Puuttuva alku → tyhjä lista."""
    ajat = [[x[0] for x in s] for s in sarjat]
    ulos = []
    for d in range(-IKKUNA_S, IKKUNA_S + 1):
        p = []
        for k in range(3):
            i = bisect_right(ajat[k], t + d)
            if not i:
                break
            p.append(sarjat[k][i - 1][1] * kerroin)
        if len(p) == 3:
            ulos.append({"t": d, "p": p})
    return ulos if len(ulos) > IKKUNA_S else []


def naytevali(sarjat, t) -> float:
    """Mittarin todellinen lukemien väli kytkennän ympärillä (s): harvin vaihe ratkaisee."""
    valit = []
    for s in sarjat:
        a = [x[0] for x in s if t - IKKUNA_S <= x[0] <= t + IKKUNA_S]
        valit.append(_med([a[i + 1] - a[i] for i in range(len(a) - 1)]) if len(a) > 2 else float(IKKUNA_S))
    return max(valit)


def tapahtumat_tehosta(pisteet, min_w: float = MIN_TEHO_W) -> list:
    """Laitteen tehosarja [{t, arvo}] (W) → kytkennät [{t, suunta, teho_w}]: peräkkäisten lukemien ero ≥ min_w. Nousu = päälle (+1), lasku = pois (−1)."""
    ulos, edel = [], None
    for p in sorted((x for x in (pisteet or []) if isinstance(x, dict)), key=lambda x: _luku(x.get("t")) or 0):
        t, a = _luku(p.get("t")), _luku(p.get("arvo"))
        if t is None or a is None:
            continue
        if edel is not None and abs(a - edel) >= min_w:
            ulos.append({"t": t, "suunta": 1 if a > edel else -1, "teho_w": round(abs(a - edel), 1)})
        edel = a
    return ulos


def tapahtumat_tilasta(pisteet) -> list:
    """Laitteen tila [{t, tila: 'on' | 'off'}] → kytkennät [{t, suunta}] ilman tehoa (valo tai rele ilman omaa mittausta)."""
    ulos, edel = [], None
    for p in sorted((x for x in (pisteet or []) if isinstance(x, dict)), key=lambda x: _luku(x.get("t")) or 0):
        t, tila = _luku(p.get("t")), p.get("tila")
        if t is None or tila not in ("on", "off"):
            continue
        if edel is not None and tila != edel:
            ulos.append({"t": t, "suunta": 1 if tila == "on" else -1})
        edel = tila
    return ulos


def _prosentti(paloja, yht, osuus):
    kertyma = 0.0
    for a, k in paloja:
        kertyma += k
        if kertyma >= osuus * yht:
            return a
    return paloja[-1][0]


def kuormitus(sarja, kerroin: float = 1.0) -> dict | None:
    """Vaiheen kuormitus aikapainotettuna ampeereina: {huippu_a, huippu_t, p95_a, p90_a, p10_a, jatkuva_a, ka_a}. `kerroin` muuntaa lukeman
    ampeereiksi (teho / 230). Tuotanto (negatiivinen teho) lasketaan itseisarvona: sulake ei erota suuntaa. Tyhjä sarja → None."""
    if not sarja:
        return None
    paloja = []
    for i, (t, a) in enumerate(sarja):
        kesto = (sarja[i + 1][0] - t) if i + 1 < len(sarja) else KATKO_S
        paloja.append((abs(a) * kerroin, max(0.0, min(kesto, KATKO_S))))
    yht = sum(k for _, k in paloja) or 1.0
    ka = sum(a * k for a, k in paloja) / yht
    jarj = sorted(paloja, key=lambda x: x[0])
    huippu = max(sarja, key=lambda x: abs(x[1]))
    return {"huippu_a": round(abs(huippu[1]) * kerroin, 1), "huippu_t": huippu[0], "p95_a": round(_prosentti(jarj, yht, 0.95), 1),
            "p90_a": round(_prosentti(jarj, yht, 0.90), 1), "p10_a": round(_prosentti(jarj, yht, 0.10), 1),
            "jatkuva_a": round(_prosentti(jarj, yht, 0.05), 1), "ka_a": round(ka, 1)}


def kuormitus_paivittain(sarja, kerroin: float = 1.0) -> list:
    """Sama vuorokausittain (UTC): [{paiva (epoch-vuorokausi), …kuormitus}]."""
    paivat = {}
    for t, a in sarja or []:
        paivat.setdefault(int(t // 86400), []).append((t, a))
    return [{"paiva": p, **kuormitus(s, kerroin)} for p, s in sorted(paivat.items())]


def ehdotukset(kuormat, laitteet) -> list:
    """Havainto sähköalan ammattilaiselle (ei muuta mitään). Vain «varma»-vaiheessa olevat yksivaiheiset laitteet ovat ehdokkaita.
    Palauttaa [{mista, mihin, laite_id, nimi, virta_a, huippu_jalkeen_a, teksti}]."""
    if any(k is None for k in kuormat):
        return []
    huiput = [k["huippu_a"] for k in kuormat]
    ylin, alin = huiput.index(max(huiput)), huiput.index(min(huiput))
    ero = huiput[ylin] - huiput[alin]
    if ylin == alin or ero < KUORMA_ERO_A or huiput[ylin] < KUORMA_ERO_SUHDE * max(huiput[alin], 0.1):
        return []
    ehdokkaat = [x for x in laitteet if x.get("varmuus") == "varma" and x.get("ryhma") == f"L{ylin + 1}" and x.get("tyypillinen_a")]
    if not ehdokkaat:
        return []
    paras = min(ehdokkaat, key=lambda x: abs(x["tyypillinen_a"] - ero / 2))
    jalkeen = round(max(0.0, huiput[ylin] - paras["tyypillinen_a"]), 1)
    teksti = (f"Jos {paras['nimi']} (noin {paras['tyypillinen_a']:.0f} A) olisi vaiheella L{alin + 1} eikä vaiheella L{ylin + 1}, vaiheen L{ylin + 1} huippu "
              f"olisi noin {jalkeen:.0f} A. Tämä on mittauksista tehty havainto. Kytkennän saa muuttaa vain sähköalan ammattilainen.")
    return [{"mista": ylin + 1, "mihin": alin + 1, "laite_id": paras["id"], "nimi": paras["nimi"], "virta_a": paras["tyypillinen_a"],
             "huippu_jalkeen_a": jalkeen, "teksti": teksti}]


def _ulos(lid, nimi, tila: dict, portaat, teho_w, syy=None) -> dict:
    """Laitteen rivi: uudet kentät (ryhma, varmuus, syy) ja vanhat (vaihe, kolmivaiheinen, luottamus, tapahtumia) vanhalle palvelimelle."""
    sel = tila.get("selitys")
    ryhma = sel if sel else "ei_tiedeta"
    vaiheet = [i + 1 for i, e in enumerate(SELITYKSET[sel]) if e > 0] if sel else []
    tyyp = round(median(portaat) / SAHKO_V / max(1, len(vaiheet)), 1) if portaat and vaiheet else None
    if not sel and syy is None:
        syy = "ei_kytkentoja" if not tila.get("kytkentoja") else "liian_pieni" if tila.get("ehdokas") == "ei_nay" and tila.get("kytkentoja", 0) >= 8 else "tarvitaan_lisaa"
    if tila.get("muuttui") and not sel:
        syy = "kytkenta_muuttui"
    return {"id": lid, "nimi": nimi or lid, "ryhma": ryhma, "vaiheet": vaiheet, "varmuus": tila["tila"] if sel else None,
            "kytkentoja": tila.get("kytkentoja", 0), "tukea": tila.get("tukea", 0), "tuettu": tila.get("tuettu"), "tyypillinen_a": tyyp,
            "teho_w": round(teho_w) if teho_w else None, "syy": None if sel else syy, "muuttui": bool(tila.get("muuttui")),
            "vaihe": vaiheet[0] if len(vaiheet) == 1 else None, "kolmivaiheinen": len(vaiheet) == 3,
            "luottamus": tila["tila"] if sel and len(vaiheet) in (1, 3) else "ei_tietoa", "tapahtumia": tila.get("tukea", 0)}


def analysoi(laitteet, vaiheet, suure: str = "virta", akku=None, tuotanto: bool = False) -> dict:
    """Koko analyysi. `laitteet` = [{id, nimi, ryhma?, tapahtumat: [{t, suunta, teho_w?}]}], `vaiheet` = kolme muutossarjaa [(t, arvo)] (L1, L2, L3),
    `suure` 'virta' (A) tai 'teho' (W). `akku` = kotiakun invertteri (None | 'sym' | 'L1' | 'L2' | 'L3' | 'tuntematon'), `tuotanto` = kodissa on tuotantoa.
    Palauttaa {versio: 2, laitteet, kuormitus, paivat, ehdotukset, tapahtumia, syy?}."""
    sarjat = [siisti(s) for s in (list(vaiheet or []) + [[], [], []])[:3]]
    watteina = SAHKO_V if suure == "virta" else 1.0
    ampeereina = 1.0 if suure == "virta" else 1 / SAHKO_V
    kuormat = [kuormitus(s, ampeereina) for s in sarjat]
    pohja = {"versio": 2, "suure": suure,
             "kuormitus": [{"vaihe": i + 1, **k} if k else {"vaihe": i + 1} for i, k in enumerate(kuormat)],
             "paivat": [{"vaihe": i + 1, **p} for i, s in enumerate(sarjat) for p in kuormitus_paivittain(s, ampeereina)]}
    laitteet = [l for l in (laitteet or []) if isinstance(l, dict)]
    # Virran itseisarvo voi pienentyä kuorman kasvaessa, kun vaihe syöttää verkkoon: pelkillä virroilla ei tunnisteta tuotantokodissa.
    este = "virta_ja_tuotanto" if suure == "virta" and (tuotanto or akku) else "akku_peittaa" if akku == "tuntematon" else None
    kaikki = []
    for l in laitteet:
        for e in l.get("tapahtumat") or []:
            if not isinstance(e, dict):
                continue
            t, s = _luku(e.get("t")), _luku(e.get("suunta"))
            if t is not None and s in (1.0, -1.0):
                kaikki.append((t, str(l.get("id")), int(s), _luku(e.get("teho_w")), str(l.get("ryhma") or l.get("id"))))
    kaikki.sort()
    ajat = [x[0] for x in kaikki]
    kytkennat, yhdessa, portaat, tehot = {}, {}, {}, {}
    for t, lid, s, w, ryhma in kaikki:
        a, b = bisect_right(ajat, t - SAMANAIKAINEN_S - 1e-9), bisect_right(ajat, t + SAMANAIKAINEN_S)
        lahella = [x for x in kaikki[a:b] if x[4] != ryhma]
        laskuri = yhdessa.setdefault(lid, [0, 0])
        laskuri[1] += 1
        if w:
            tehot.setdefault(lid, []).append(w)
        if lahella:
            laskuri[0] += 1   # toinen tunnettu laite kytkeytyi samalla hetkellä: ei tiedetä, kumman porras se oli
            continue
        if este:
            continue
        n = naytteet_ikkunasta(sarjat, t, watteina)
        if not n:
            continue
        tapa = "nopea" if akku and naytevali(sarjat, t) <= 2 else "asettunut"
        p = porras(n, tapa, s)
        if not p["ok"]:
            continue
        ll = uskottavuus(p, s, w, suure, akku)
        kytkennat.setdefault(lid, []).append({"ll": ll, "paiva": int(t // 86400), "t": t})
        paras = _jarjesta(ll)[0][0]
        if paras != "ei_nay":
            portaat.setdefault(lid, []).append(abs(sum(p["d"])))
    ulos = []
    for l in laitteet:
        lid = str(l.get("id"))
        lista = kytkennat.get(lid, [])[-KYTKENTOJA_MAX:]
        tila = paata(lista)
        yhd = yhdessa.get(lid, [0, 0])
        syy = este
        if syy is None and yhd[1] >= 4 and yhd[0] / yhd[1] > 0.5:
            syy = "kytkeytyy_yhdessa"
        if syy:
            tila = {**tila, "tila": "ei_tiedeta", "selitys": None}
        w = median(tehot[lid]) if tehot.get(lid) else None
        ulos.append(_ulos(lid, l.get("nimi"), {**tila, "kytkentoja": yhd[1]}, portaat.get(lid), w, syy))
    jarjestys = {"L1": 0, "L2": 1, "L3": 2, "L1+L2": 3, "L1+L3": 3, "L2+L3": 3, "kolmi": 3, "ei_tiedeta": 4}
    ulos.sort(key=lambda x: (jarjestys[x["ryhma"]], -(x["tyypillinen_a"] or 0), str(x["nimi"])))
    return {**pohja, "laitteet": ulos, "ehdotukset": ehdotukset(kuormat, ulos), "tapahtumia": len(kaikki), **({"syy_laitteille": este} if este else {})}
