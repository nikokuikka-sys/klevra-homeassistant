"""📊 Seurannan tuntitilasto: monta anturia yhdellä haulla tasatunteina (Niko 30.12.2026: lämpöpumpun ja ilmanvaihdon seuranta).

Palvelin täydentää tällä omat tuntirivinsä jälkikäteen Home Assistantin omasta tallentimesta: pitkäaikaistilasto säilyy Home Assistantissa
pysyvästi, joten myös kytkentäpäivän tunnit saadaan myöhemmin. VAIN LUKU.

  · Aika on UTC-epoch, askel tunti. Listan alkio i on tunti `alku + i × 3600`.
  · `mittaus` (state_class measurement): tunnin keskiarvo `ka`.
  · `kertyva` (total, total_increasing): tunnin `muutos` ja laskurin lukema tunnin lopussa `tila`.
  · `tila` (ei state_classia: kennon tila, jälkilämmitys päällä/pois): kunkin tilan osuus tunnista 0–1 tallentimen tilahistoriasta
    (Home Assistantin oletussäilytys 10 vrk). `tunnettu` = kuinka suuri osa tunnista tiedetään.
  · 🔴 Puuttuva ei ole nolla: tunti ilman tilastoa on None. Negatiivinen muutos (laskurin nollaus) on None.
  · Vain valmiit tunnit: kuluvaa tuntia ei palauteta (`valmis_asti`).
Tämä tiedosto on puhdas: ei Home Assistantia. Haku on tiedostossa seurantatilasto_ha.py.
"""
from __future__ import annotations

import re

TUNTI = 3600
TUNTEJA_MAX = 8 * 24
ENTITEETTEJA_MAX = 30
TILOJA_MAX = 8
#: Tuntitilasto syntyy vähän tasatunnin jälkeen: tätä tuoreempaa tuntia ei vielä ole.
VALMIS_VIIVE_S = 600
KERTYVAT = ("total", "total_increasing")
_ID = re.compile(r"(sensor|binary_sensor)\.[a-z0-9_]{1,214}")
_TILA = re.compile(r"[a-z0-9_]{1,30}")
EI_TILAA = ("unavailable", "unknown", "")


class TilastoVirhe(Exception):
    """Kelvoton pyyntö; viesti = syykoodi."""


def _kokonais(x):
    if isinstance(x, bool):
        return None
    if isinstance(x, int):
        return x
    if isinstance(x, float) and x == x and x == int(x):
        return int(x)
    return None


def jakso(alku, loppu, nyt):
    """(alku, loppu) tasatunteina. Loppu rajataan viimeiseen valmiiseen tuntiin. Liian pitkä, nurinpäin tai tuleva → TilastoVirhe."""
    a, b = _kokonais(alku), _kokonais(loppu)
    if a is None or b is None or a < 0 or b > 10**11:
        raise TilastoVirhe("jakso_ei_kelpaa")
    a = a // TUNTI * TUNTI
    b = -(-b // TUNTI) * TUNTI
    if b <= a or b - a > TUNTEJA_MAX * TUNTI:
        raise TilastoVirhe("jakso_ei_kelpaa")
    b = min(b, int(nyt - VALMIS_VIIVE_S) // TUNTI * TUNTI)
    if b <= a:
        raise TilastoVirhe("ei_valmiita_tunteja")
    return a, b


def entiteetit(raaka):
    """Lista ilman toistoja. Vain sensor ja binary_sensor: muiden tila ei ole mittaus."""
    if not isinstance(raaka, list) or not raaka or len(raaka) > ENTITEETTEJA_MAX or any(not isinstance(x, str) or not _ID.fullmatch(x) for x in raaka):
        raise TilastoVirhe("entiteetit_eivat_kelpaa")
    return list(dict.fromkeys(raaka))


def laji(state_class):
    """state_class → 'kertyva' | 'mittaus' | 'tila'."""
    if state_class in KERTYVAT:
        return "kertyva"
    return "mittaus" if state_class else "tila"


def _ts(t):
    try:
        return int(t.timestamp()) if hasattr(t, "timestamp") else int(float(t))
    except (TypeError, ValueError, OverflowError):
        return None


def _luku(x):
    if isinstance(x, bool):
        return None
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if v == v and abs(v) < 1e12 else None


def _paikka(r, alku, n):
    ts = _ts(r.get("start")) if isinstance(r, dict) else None
    if ts is None or ts < alku or (ts - alku) % TUNTI:
        return None
    i = (ts - alku) // TUNTI
    return i if i < n else None


def mittaus(rivit, alku, n):
    """Tilastorivit → {"ka": [keskiarvo | None] × n}."""
    ka = [None] * n
    for r in rivit or []:
        i = _paikka(r, alku, n)
        v = _luku(r.get("mean")) if i is not None else None
        if v is not None:
            ka[i] = round(v, 3)
    return {"ka": ka}


def kertyva(rivit, alku, n):
    """Tilastorivit → {"muutos": [...], "tila": [...]}. Negatiivinen muutos on nollaus: None, ei nolla."""
    muutos, tila = [None] * n, [None] * n
    for r in rivit or []:
        i = _paikka(r, alku, n)
        if i is None:
            continue
        m, s = _luku(r.get("change")), _luku(r.get("state"))
        if m is not None and m >= 0:
            muutos[i] = round(m, 4)
        if s is not None:
            tila[i] = round(s, 4)
    return {"muutos": muutos, "tila": tila}


def osuudet(muutokset, alku, n):
    """Tilamuutokset [(epoch s, tila)] aikajärjestyksessä → {"tilat": {tila: [osuus | None] × n}, "tunnettu": [osuus | None] × n}.
    Ensimmäinen muutos saa olla ennen jakson alkua (tila jakson alussa). Tuntematon tila (unavailable, unknown, muu kuin tunnisteen
    näköinen) ei ole mikään tila: se pienentää `tunnettu`-osuutta. Tunti, josta ei tiedetä mitään, on None."""
    loppu = alku + n * TUNTI
    pisteet = sorted((t, s) for t, s in ((_ts(t), s) for t, s in muutokset or []) if t is not None and t < loppu)
    summat, tunnettu = {}, [0.0] * n
    for k, (t, s) in enumerate(pisteet):
        asti = pisteet[k + 1][0] if k + 1 < len(pisteet) else loppu
        a, b = max(t, alku), min(asti, loppu)
        if b <= a or not isinstance(s, str) or s in EI_TILAA or not _TILA.fullmatch(s):
            continue
        if s not in summat:
            if len(summat) >= TILOJA_MAX:
                continue
            summat[s] = [0.0] * n
        i = (a - alku) // TUNTI
        while a < b:
            raja = min(b, alku + (i + 1) * TUNTI)
            summat[s][i] += raja - a
            tunnettu[i] += raja - a
            a, i = raja, i + 1
    on = [x > 0 for x in tunnettu]
    return {"tilat": {s: [round(v / TUNTI, 4) if on[i] else None for i, v in enumerate(l)] for s, l in summat.items()},
            "tunnettu": [round(min(v / TUNTI, 1.0), 4) if on[i] else None for i, v in enumerate(tunnettu)]}


def koosta(alku, loppu, nyt, kysytyt, tunnit, tilat):
    """Vastaus. kysytyt {eid: laji}, tunnit {eid: tilastorivit}, tilat {eid: [(t, tila)]}."""
    n = (loppu - alku) // TUNTI
    sarjat = {}
    for eid, l in kysytyt.items():
        if l == "tila":
            sarjat[eid] = {"laji": l, **osuudet(tilat.get(eid), alku, n)}
        elif l == "kertyva":
            sarjat[eid] = {"laji": l, **kertyva(tunnit.get(eid), alku, n)}
        else:
            sarjat[eid] = {"laji": l, **mittaus(tunnit.get(eid), alku, n)}
    return {"muoto": 1, "alku": alku, "loppu": loppu, "askel_s": TUNTI, "valmis_asti": int(nyt - VALMIS_VIIVE_S) // TUNTI * TUNTI, "sarjat": sarjat}
