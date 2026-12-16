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


def jakson_rajat(jakso, nyt, kuukausi=None, vuosi=None):
    """(alku, loppu) epoch. 1.51.0 (#197, Varttivahdin selaus): kuukausi «YYYY-MM» ja vuosi (kalenterivuosi) selattavina,
    loppu rajataan nykyhetkeen. Ilman niitä kuten ennen (kuluva kuukausi, viimeiset 365 vrk). Tulevaisuus → ValueError."""
    if jakso == "kk" and kuukausi:
        try:
            v, k = (int(x) for x in str(kuukausi).split("-", 1))
            a = datetime(v, k, 1).astimezone()
            s = datetime(v + (k == 12), 1 if k == 12 else k + 1, 1).astimezone()
        except (TypeError, ValueError):
            raise ValueError("jakso_ei_kelpaa") from None
    elif jakso == "vuosi" and vuosi:
        try:
            v = int(vuosi)
            a, s = datetime(v, 1, 1).astimezone(), datetime(v + 1, 1, 1).astimezone()
        except (TypeError, ValueError, OverflowError):
            raise ValueError("jakso_ei_kelpaa") from None
    else:
        return jakson_alku(jakso, nyt), nyt
    if a.timestamp() > nyt:
        raise ValueError("jakso_ei_kelpaa")
    return a.timestamp(), min(s.timestamp(), nyt)


def paivittain(jaksot):
    """Käyntijaksot → [{paiva: YYYY-MM-DD, kayntiaika_h}] paikallisina päivinä (kuukauden ja vuoden pylväät)."""
    from datetime import timedelta

    p = {}
    for a, l in jaksot:
        t = a
        while t < l:
            d = datetime.fromtimestamp(t).astimezone()
            seur = (d.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)).timestamp()
            pala = min(l, seur) - t
            avain = d.strftime("%Y-%m-%d")
            p[avain] = p.get(avain, 0.0) + pala
            t = min(l, seur)
    return [{"paiva": k, "kayntiaika_h": round(v / 3600, 2)} for k, v in sorted(p.items())]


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


def rajaa_jalkeen(tulos, jalkeen):
    """Klevra-home #416: sovellus pitää edellisen tuloksen ja pyytää vain uudet. Yhteenveto (käyntiaika, käynnistykset,
    energia, päivät) pysyy koko jaksolta; pisteet lokeron alusta `jalkeen`-hetkeä ennen, käynnit ja tapahtumat, jotka
    päättyvät tai ovat käynnissä rajan jälkeen (myös löylyhuoneen `sauna_pisteet`, #412). `jalkeen` = raja, jota vanhemmat sovellus säilyttää omistaan.
    Jakson ulkopuolinen tai kelvoton `jalkeen` → tulos sellaisenaan."""
    try:
        j = float(jalkeen)
    except (TypeError, ValueError):
        return tulos
    if j != j or j <= tulos["alku"] or j >= tulos["loppu"]:
        return tulos
    lokero = tulos["lokero_s"]
    raja = int(j // lokero) * lokero
    return {**tulos, "jalkeen": raja,
            "pisteet": [p for p in tulos["pisteet"] if p[0] >= raja],
            "kaynnit": [k for k in tulos["kaynnit"] if k[1] >= raja],
            "tapahtumat": [e for e in tulos["tapahtumat"] if (e.get("alku") or 0) >= raja
                           or e.get("loppu") is None or e["loppu"] >= raja],
            **({"sauna_pisteet": [p for p in tulos["sauna_pisteet"] if p[0] >= raja]} if "sauna_pisteet" in tulos else {})}


def koosta(jakso, nyt, kosteus, lampo, tilat, teho_w=None, tapahtumat=None, rajat=None):
    """Sovellukselle: pisteet [aika, kosteus, lämpö], käynnit [[alku, loppu]], yhteenveto ja jakson tapahtumat.
    `tilat` None → käynnit tapahtumista (pitkät jaksot, joille raakahistoriaa ei ole). `rajat` = (alku, loppu) selatulle
    kuukaudelle tai vuodelle (1.51.0); muuten jakso päättyy nyt."""
    alku, nyt = rajat if rajat else (jakson_alku(jakso, nyt), nyt)
    _, lokero = JAKSOT[jakso]
    k = lokeroi(kosteus, alku, nyt, lokero)
    l = dict(lokeroi(lampo, alku, nyt, lokero)) if lampo else {}
    pisteet = [[t, v, l.get(t)] for t, v in k]
    if tilat is not None:
        jaksot = kaynnit(tilat, alku, nyt)
    else:
        jaksot = [(max(e["alku"], alku), min(e.get("loppu") or nyt, nyt)) for e in (tapahtumat or [])
                  if (e.get("loppu") or nyt) > alku and e.get("alku")]
    jaksot = [(a, b) for a, b in jaksot if b > a]
    tap = [e for e in (tapahtumat or []) if alku <= (e.get("alku") or 0) <= nyt]
    return {"jakso": jakso, "alku": int(alku), "loppu": int(nyt), "lokero_s": lokero, "pisteet": pisteet,
            "kaynnit": [[int(a), int(b)] for a, b in jaksot], **yhteenveto(jaksot, teho_w), "tapahtumat": tap[-100:],
            **({"paivat": paivittain(jaksot)} if jakso in ("kk", "vuosi") else {})}
