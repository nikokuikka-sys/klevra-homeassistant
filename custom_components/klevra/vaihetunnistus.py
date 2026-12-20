"""🔌 VAIHEEN TUNNISTUS kytkentähypyistä (Home 1 20.12.2026: «sulake palaa», kuormat epätasaisesti vaiheilla).

Kun laite kytkeytyy päälle tai pois, päämittarin vaihevirtojen hyppy kertoo, millä vaiheella laite on. Yksi tapahtuma ei riitä
(muu laite voi kytkeytyä samalla hetkellä), joten luottamus kertyy useasta tapahtumasta:

  · tapahtuma ääntää vaihetta vain, jos YKSI vaihe hyppää vähintään rajan verran, hypyn suunta vastaa kytkentää (päälle → ylös)
    ja muut vaiheet ovat vakaat; jos laitteen teho tiedetään, hypyn täytyy vastata sitä (ΔP / 230 V), ei moninkertaisesti suurempi;
  · kolme yhtä suurta hyppyä = kolmivaiheinen laite (ei vaihetta);
  · toinen laite kytkeytyy ±10 s sisällä → tapahtuma hylätään (ei tiedetä, kumman hyppy se oli);
  · «varma» = vähintään 3 yhtäpitävää ja ≥ 80 % äänistä, «todennäköinen» = vähintään 2 ja ≥ 2/3, muuten «ei_tietoa».

🔴 Ei arvausta: ilman kelvollisia tapahtumia vaihe on None. Vain «varma» saa vaikuttaa kuormanhallintaan (palvelin päättää, ja sekin
vain selitteeseen «jakaa laturin vaiheen»; ohjaus nojaa edelleen mitattuihin vaihevirtoihin). Mitään ei muuteta automaattisesti:
tasapainotus on ehdotus sähköasentajalle.

Kaikki tässä tiedostossa on puhdasta ja testattua (`tests/test_vaihetunnistus.py`). HA:n tallentimen luku on `vaiheanalyysi_ha.py`:ssä.
"""
from __future__ import annotations

from bisect import bisect_right
from statistics import median

SAHKO_V = 230.0
ENNEN_S = 2.0            # vertailuarvo: viimeisin lukema vähintään tämän ennen tapahtumaa
JALKEEN_S = 10.0         # vaste: viimeisin lukema tämän verran tapahtuman jälkeen (asettunut arvo; hyppy voi tulla jo ennen kirjausta)
MIN_HYPPY_A = 1.0        # pienempi hyppy ei erotu kohinasta
MIN_TEHO_W = 250.0       # tehoanturin muutos, joka lasketaan kytkennäksi (kutsuja käyttää)
SUHDE_MIN = 0.5          # hypyn täytyy olla ≥ 0,5 × odotettu (yksivaiheinen: ΔP / 230)
SUHDE_MAX = 1.6          # ja enintään 1,6 × odotettu + 1 A (muuten hyppy on todennäköisesti jonkin muun laitteen)
MUUT_VAKAAT = 0.35       # muiden vaiheiden muutos enintään 35 % hallitsevasta …
MUUT_VAKAAT_A = 0.8      # … tai 0,8 A
KOLMI_SUHDE = 0.65       # kolmivaiheinen: pienin hyppy ≥ 65 % suurimmasta
SAMANAIKAINEN_S = 10.0
VARMA_AANIA, VARMA_OSUUS = 3, 0.8
TODENNAKOINEN_AANIA, TODENNAKOINEN_OSUUS = 2, 2 / 3
KUORMA_ERO_A = 4.0       # ehdotus vain, jos vaiheiden p95-ero on vähintään tämä …
KUORMA_ERO_SUHDE = 1.3   # … ja suuri vaihe on vähintään 1,3 × pienin
KATKO_S = 60.0           # aikapainotuksessa yksi lukema edustaa enintään tämän verran


def _luku(x):
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if v == v and v not in (float("inf"), float("-inf")) else None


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


def arvioi_tapahtuma(ennen, jalkeen, suunta, teho_w=None) -> dict:
    """Yhden kytkennän hyppy → {tulos, vaihe?, delta}. `ennen`/`jalkeen` = vaihevirrat [L1, L2, L3] (A), `suunta` = +1 päälle / −1 pois.
    tulos: vaihe | kolmi | ei_hyppya | ei_sopiva | epaselva."""
    d = [(j - e) * suunta for e, j in zip(ennen, jalkeen)]
    isoin = max(d)
    odotus = abs(teho_w) / SAHKO_V if _luku(teho_w) else None
    min_hyppy = MIN_HYPPY_A if odotus is None else max(MIN_HYPPY_A, SUHDE_MIN * odotus / 3)
    if isoin < min_hyppy:
        return {"tulos": "ei_hyppya", "delta": d}
    if min(d) >= KOLMI_SUHDE * isoin:
        return {"tulos": "kolmi", "delta": d}
    if odotus is not None and isoin > SUHDE_MAX * odotus + 1.0:
        return {"tulos": "ei_sopiva", "delta": d}
    if odotus is not None and isoin < SUHDE_MIN * odotus:
        return {"tulos": "ei_sopiva", "delta": d}
    i = d.index(isoin)
    if all(abs(x) <= max(MUUT_VAKAAT_A, MUUT_VAKAAT * isoin) for k, x in enumerate(d) if k != i):
        return {"tulos": "vaihe", "vaihe": i + 1, "delta": d}
    return {"tulos": "epaselva", "delta": d}


def paata(aanet, kolmi=0) -> dict:
    """Äänistä päätös. `aanet` = [n1, n2, n3] yksivaiheisia, `kolmi` = kolmivaiheisia tapahtumia."""
    yht = sum(aanet) + kolmi
    ulos = {"vaihe": None, "kolmivaiheinen": False, "luottamus": "ei_tietoa", "tapahtumia": yht, "aanet": list(aanet), "kolmi": kolmi}
    if yht == 0:
        return ulos
    if kolmi >= max(aanet):
        osuus = kolmi / yht
        if kolmi >= VARMA_AANIA and osuus >= VARMA_OSUUS:
            return {**ulos, "kolmivaiheinen": True, "luottamus": "varma"}
        if kolmi >= TODENNAKOINEN_AANIA and osuus >= TODENNAKOINEN_OSUUS:
            return {**ulos, "kolmivaiheinen": True, "luottamus": "todennakoinen"}
        return ulos
    ylin = max(aanet)
    osuus = ylin / yht
    vaihe = aanet.index(ylin) + 1
    if ylin >= VARMA_AANIA and osuus >= VARMA_OSUUS:
        return {**ulos, "vaihe": vaihe, "luottamus": "varma"}
    if ylin >= TODENNAKOINEN_AANIA and osuus >= TODENNAKOINEN_OSUUS:
        return {**ulos, "vaihe": vaihe, "luottamus": "todennakoinen"}
    return ulos


def kuormitus(sarja) -> dict | None:
    """Vaiheen kuormitus aikapainotettuna: {huippu_a, huippu_t, p95_a, ka_a}. Tyhjä sarja → None."""
    if not sarja:
        return None
    paloja = []
    for i, (t, a) in enumerate(sarja):
        kesto = (sarja[i + 1][0] - t) if i + 1 < len(sarja) else KATKO_S
        paloja.append((a, max(0.0, min(kesto, KATKO_S))))
    yht = sum(k for _, k in paloja) or 1.0
    ka = sum(a * k for a, k in paloja) / yht
    kertyma, p95 = 0.0, paloja[-1][0]
    for a, k in sorted(paloja, key=lambda x: x[0]):
        kertyma += k
        if kertyma >= 0.95 * yht:
            p95 = a
            break
    huippu = max(sarja, key=lambda x: x[1])
    return {"huippu_a": round(huippu[1], 1), "huippu_t": huippu[0], "p95_a": round(p95, 1), "ka_a": round(ka, 1)}


def _vaihenimi(n) -> str:
    return f"L{n}"


def ehdotukset(kuormat, laitteet) -> list:
    """Tasapainotusehdotus sähköasentajalle (ei muuta mitään). Vain «varma»-vaiheessa olevat yksivaiheiset laitteet ovat ehdokkaita."""
    if any(k is None for k in kuormat):
        return []
    p95 = [k["p95_a"] for k in kuormat]
    ylin, alin = p95.index(max(p95)), p95.index(min(p95))
    ero = p95[ylin] - p95[alin]
    if ylin == alin or ero < KUORMA_ERO_A or p95[ylin] < KUORMA_ERO_SUHDE * max(p95[alin], 0.1):
        return []
    ehdokkaat = [x for x in laitteet if x["luottamus"] == "varma" and x["vaihe"] == ylin + 1 and x.get("tyypillinen_a")]
    teksti = (f"Vaihe {_vaihenimi(ylin + 1)} on kuormitetuin: tavallinen huippu {p95[ylin]:.0f} A, kun {_vaihenimi(alin + 1)}:llä se on "
              f"{p95[alin]:.0f} A.")
    if ehdokkaat:
        paras = min(ehdokkaat, key=lambda x: abs(x["tyypillinen_a"] - ero / 2))
        teksti += (f" Sähköasentaja voisi siirtää esimerkiksi laitteen «{paras['nimi']}» (noin {paras['tyypillinen_a']:.0f} A) "
                   f"vaiheelle {_vaihenimi(alin + 1)}.")
    return [teksti + " Tämä on ehdotus mitatuista hypyistä; mitään ei muuteta automaattisesti."]


def tapahtumat_tehosta(pisteet, min_w: float = MIN_TEHO_W) -> list:
    """Laitteen tehosarja [{t, arvo}] (W) → kytkentätapahtumat [{t, suunta, teho_w}]: peräkkäisten lukemien ero ≥ min_w. Nousu = päälle (+1),
    lasku = pois (−1). Rampit ja portaat tulevat erillisinä tapahtumina; jokainen todennetaan vaihevirran hypystä erikseen."""
    ulos = []
    edel = None
    for p in sorted((x for x in (pisteet or []) if isinstance(x, dict)), key=lambda x: _luku(x.get("t")) or 0):
        t, a = _luku(p.get("t")), _luku(p.get("arvo"))
        if t is None or a is None:
            continue
        if edel is not None and abs(a - edel) >= min_w:
            ulos.append({"t": t, "suunta": 1 if a > edel else -1, "teho_w": round(abs(a - edel), 1)})
        edel = a
    return ulos


def analysoi(laitteet, vaiheet) -> dict:
    """Koko analyysi. `laitteet` = [{id, nimi, ryhma?, tapahtumat: [{t, suunta, teho_w?}]}], `vaiheet` = kolme sarjaa [(t, A)] (L1, L2, L3).
    Palauttaa {laitteet: [...], kuormitus: [...], ehdotukset: [...], tapahtumia}."""
    sarjat = [siisti(s) for s in (list(vaiheet) + [[], [], []])[:3]]
    kaikki = []
    laitteet = [l for l in (laitteet or []) if isinstance(l, dict)]
    for l in laitteet:
        for e in l.get("tapahtumat") or []:
            if not isinstance(e, dict):
                continue
            t, s = _luku(e.get("t")), _luku(e.get("suunta"))
            if t is not None and s in (1.0, -1.0):
                kaikki.append((t, str(l.get("id")), s, _luku(e.get("teho_w")), str(l.get("ryhma") or l.get("id"))))
    kaikki.sort()
    kasitelty = {}
    for t, lid, s, w, ryhma in kaikki:
        # Toinen laite ±10 s sisällä: ei tiedetä, kumman hyppy se oli. Saman fyysisen laitteen anturit (`ryhma`) eivät ole «toinen laite».
        lahella = [x for x in kaikki if x[4] != ryhma and abs(x[0] - t) <= SAMANAIKAINEN_S]
        if lahella:
            kasitelty.setdefault(lid, []).append({"tulos": "samanaikainen"})
            continue
        e0 = [arvo_ennen(sarja, t - ENNEN_S) for sarja in sarjat]
        if any(x is None for x in e0):
            kasitelty.setdefault(lid, []).append({"tulos": "ei_dataa"})
            continue
        j0 = [arvo_ennen(sarja, t + JALKEEN_S) for sarja in sarjat]   # anturi raportoi vain muutokset: ei uutta lukemaa = ei muutosta
        kasitelty.setdefault(lid, []).append(arvioi_tapahtuma(e0, j0, s, w))
    ulos = []
    for l in laitteet:
        lid = str(l.get("id"))
        tul = kasitelty.get(lid, [])
        aanet = [sum(1 for x in tul if x["tulos"] == "vaihe" and x["vaihe"] == n) for n in (1, 2, 3)]
        kolmi = sum(1 for x in tul if x["tulos"] == "kolmi")
        p = paata(aanet, kolmi)
        hypyt = [max(x["delta"]) for x in tul if x["tulos"] in ("vaihe", "kolmi")]
        ulos.append({"id": lid, "nimi": l.get("nimi") or lid, **p, "tarkasteltu": len(tul),
                     "tyypillinen_a": round(median(hypyt), 1) if hypyt else None})
    ulos.sort(key=lambda x: ({"varma": 0, "todennakoinen": 1, "ei_tietoa": 2}[x["luottamus"]], -x["tapahtumia"], str(x["nimi"])))
    kuormat = [kuormitus(s) for s in sarjat]
    return {
        "laitteet": ulos,
        "kuormitus": [{"vaihe": i + 1, **k} if k else {"vaihe": i + 1} for i, k in enumerate(kuormat)],
        "ehdotukset": ehdotukset(kuormat, ulos),
        "tapahtumia": len(kaikki),
    }
