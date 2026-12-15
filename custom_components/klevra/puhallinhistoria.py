"""Oppivan puhaltimen historia jaksoittain (1.42.0, Niko 15.12.2026).

«Varttivahti näyttää hyvin historia tiedon että pystyy selaamaan pitemmältäkin ajalta miten käyrä kehittyy» — sama
Klevra Homeen paikallisesti: Home Assistantin tallentamista lukemista koostetaan käyrä valitulle jaksolle (24 h, 7 pv,
30 pv, kuluva kuukausi, vuosi), puhaltimen käyntijaksot ja yhteenveto (käyntiaika, käynnistykset, energia).

Puhdas moduuli ilman Home Assistantia (`tests/test_puhallinhistoria.py`). Aika on sekunteja (epoch).
"""
from datetime import datetime

JAKSOT = {
    # jakso: (pituus s, lokero s)   — kuukausi lasketaan kuun alusta
    "24h": (86400, 600),
    "7pv": (7 * 86400, 3600),
    "30pv": (30 * 86400, 6 * 3600),
    "kk": (None, 6 * 3600),
    "vuosi": (365 * 86400, 86400),
}
LYHYT_HISTORIA_S = 8 * 86400     # tätä lyhyemmät jaksot raakahistoriasta, pidemmät tilastoista (recorder pitää 10 vrk)
KAYNTEJA_MAX = 500


def jakson_alku(jakso, nyt):
    """Jakson alku (epoch). Tuntematon jakso → ValueError."""
    if jakso not in JAKSOT:
        raise ValueError("jakso_ei_kelpaa")
    pituus, _ = JAKSOT[jakso]
    if pituus is None:
        d = datetime.fromtimestamp(nyt).astimezone()
        return d.replace(day=1, hour=0, minute=0, second=0, microsecond=0).timestamp()
    return nyt - pituus


def lokeroi(muutokset, alku, loppu, lokero):
    """[(aika, arvo)] → [(lokeron alku, keskiarvo)] tasavälein. Tyhjä lokero saa edellisen arvon (anturi lähettää
    vain muutokset); ennen ensimmäistä lukemaa None."""
    rivit = sorted((t, v) for t, v in muutokset if v is not None)
    ulos, i, edellinen = [], 0, None
    # Jakson alkua edeltävä viimeisin arvo on lähtöarvo.
    while i < len(rivit) and rivit[i][0] < alku:
        edellinen = rivit[i][1]
        i += 1
    l = int(alku // lokero) * lokero
    while l < loppu:
        arvot = []
        while i < len(rivit) and rivit[i][0] < l + lokero:
            arvot.append(rivit[i][1])
            i += 1
        if arvot:
            edellinen = arvot[-1]
            ulos.append((l, round(sum(arvot) / len(arvot), 1)))
        else:
            ulos.append((l, edellinen))
        l += lokero
    return ulos


def kaynnit(tilat, alku, loppu):
    """[(aika, 'on'/'off'/…)] → [(alku, loppu)] päällä-jaksot ikkunan sisällä. Vain 'on' on päällä."""
    rivit = sorted(tilat)
    ulos, auki = [], None
    paalla = False
    for t, tila in rivit:
        if t <= alku:
            paalla = tila == "on"
            continue
        if paalla and auki is None:
            auki = alku
        if tila == "on" and not paalla:
            auki, paalla = t, True
        elif tila != "on" and paalla:
            ulos.append((auki if auki is not None else alku, min(t, loppu)))
            auki, paalla = None, False
    if paalla:
        ulos.append((auki if auki is not None else alku, loppu))
    return [(a, l) for a, l in ulos if l > a][-KAYNTEJA_MAX:]


def yhteenveto(jaksot, teho_w=None):
    h = sum(l - a for a, l in jaksot) / 3600
    return {"kayntiaika_h": round(h, 2), "kaynnistyksia": len(jaksot),
            "energia_kwh": round(h * teho_w / 1000, 2) if teho_w else None}


def koosta(jakso, nyt, kosteus, lampo, tilat, teho_w=None, tapahtumat=None):
    """Sovellukselle: pisteet [aika, kosteus, lämpö], käynnit [[alku, loppu]], yhteenveto ja jakson tapahtumat.
    `tilat` None → käynnit tapahtumista (pitkät jaksot, joille raakahistoriaa ei ole)."""
    alku = jakson_alku(jakso, nyt)
    _, lokero = JAKSOT[jakso]
    k = lokeroi(kosteus, alku, nyt, lokero)
    l = dict(lokeroi(lampo, alku, nyt, lokero)) if lampo else {}
    pisteet = [[t, v, l.get(t)] for t, v in k]
    if tilat is not None:
        jaksot = kaynnit(tilat, alku, nyt)
    else:
        jaksot = [(max(e["alku"], alku), min(e.get("loppu") or nyt, nyt)) for e in (tapahtumat or [])
                  if (e.get("loppu") or nyt) > alku and e.get("alku")]
    tap = [e for e in (tapahtumat or []) if (e.get("alku") or 0) >= alku]
    return {"jakso": jakso, "alku": int(alku), "loppu": int(nyt), "lokero_s": lokero, "pisteet": pisteet,
            "kaynnit": [[int(a), int(b)] for a, b in jaksot], **yhteenveto(jaksot, teho_w), "tapahtumat": tap[-100:]}
