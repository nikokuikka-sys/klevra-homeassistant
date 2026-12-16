"""🧖 Kiukaan kulutus takautuvasti löylyhuoneen lämpöhistoriasta (Niko 16.12.2026: «Voisitko laskea takautuvasti myös
saunan lämpömittarista energiankulutuksen sen julkaisusta»).

Lähteet:
  · raakahistoria (recorder pitää ~10 vrk): tilat minuutin välein saman `Kiuas`-tilakoneen läpi kuin anturi itse,
    jaksot taannehtivina ja ilman viivettä (kaikki on jo tapahtunut);
  · sitä vanhemmalle ajalle tuntitilastot (min/max/keskiarvo): karkea sääntö, tulos merkitään `lahde = "tunti"`.

Tunnit tuodaan energia-anturin pitkäaikaisiin tilastoihin (`async_import_statistics`) vain ajalle ENNEN anturin
omaa ensimmäistä tilastotuntia (`raja`). Anturi on total_increasing ja sen omat summat alkavat nollasta, joten
tuotujen tuntien summat PÄÄTTYVÄT nollaan rajalla (alkavat miinuksesta): tuntikulutus = summien erotus on oikein,
eikä rajalla näy hyppyä. Sama laskenta samalla rajalla antaa samat rivit → uusintaajo kirjoittaa samat tunnit päälle.

Puhdas moduuli ilman Home Assistantia (`tests/test_kiuas_takautuva.py`). Aika on sekunteja (epoch).
"""
from .laskenta import KIUAS_OLETUS, Kiuas, kelpo_teho

TUNTI = 3600
ASKEL_S = 60                     # raakahistoria tasataan minuutin välein (anturi lukee lämmön myös ajastimella)
TAKAUTUVA_MAX_PV = 400           # «julkaisusta», mutta enintään näin kauas
TUNTI_NOUSU_C = 10.0             # tuntitilastot: tunnin huippu ≥ edellistä pohjaa + tämä → saunavuoro alkoi
TUNTI_LASKU_C = 5.0              # tuntitilastot: keskiarvo yli tämän huipun alle → kiuas oli jo sammunut


def tunnin_alku(t):
    return int(t // TUNTI) * TUNTI


def tasaa(muutokset, alku, loppu, askel=ASKEL_S):
    """[(aika, arvo)] (vain muutokset) → [(aika, °C)] askelin. Ennen ensimmäistä lukemaa ei näytteitä."""
    rivit = []
    for t, v in muutokset:
        try:
            rivit.append((float(t), float(v)))
        except (TypeError, ValueError):
            continue
    rivit.sort()
    ulos, i, arvo = [], 0, None
    t = float(alku)
    while t < loppu:
        while i < len(rivit) and rivit[i][0] <= t:
            arvo = rivit[i][1]
            i += 1
        if arvo is not None:
            ulos.append((t, arvo))
        t += askel
    return ulos


def jaksot_tunneiksi(jaksot, alku, loppu):
    """Tehojaksot [[alkaen, W]] → {tunnin alku: kWh} väliltä [alku, loppu)."""
    tunnit = {}
    js = sorted(j for j in jaksot if j[0] < loppu)
    for n, (a, w) in enumerate(js):
        if not w:
            continue
        l = js[n + 1][0] if n + 1 < len(js) else loppu
        t, l = max(a, alku), min(l, loppu)
        while t < l:
            h = tunnin_alku(t)
            pala = min(l, h + TUNTI) - t
            tunnit[h] = tunnit.get(h, 0.0) + w * pala / 3_600_000.0
            t += pala
    return tunnit


def laske_raaka(muutokset, teho_w, aset, alku, loppu):
    """Raakahistoria → ({tunti: kWh}, [vuorojen alkuhetket]). Sama tilakone kuin anturilla, ilman viivettä."""
    k = Kiuas(teho_w, aset, nyt=alku)
    for t, c in tasaa(muutokset, alku, loppu):
        k.havainto(t, c)
    return jaksot_tunneiksi(k.jaksot, alku, loppu), _vuorojen_alut(k.jaksot, alku, loppu, k.w)


def _vuorojen_alut(jaksot, alku, loppu, w):
    """Hetket, joina teho nousi nollasta täyteen (pois → lämpenee)."""
    alut, edellinen = [], 0.0
    for a, teho in sorted(jaksot):
        if a >= loppu:
            break
        if teho and teho >= w and not edellinen and a >= alku:
            alut.append(a)
        edellinen = teho
    return alut


def laske_tunneista(rivit, teho_w, aset=None, loppu=None):
    """Tuntitilastot [(tunnin alku, min, max, keskiarvo)] → ({tunti: kWh}, [vuorojen alkuhetket]). Karkea sääntö:
    huippu nousi ≥ TUNTI_NOUSU_C edellisestä pohjasta → lämpenee (täysi teho tunnin); seuraavat lämpimät tunnit
    (keskiarvo huipun tuntumassa) → ylläpito (osateho), enintään yllapito_max_h; muuten pois."""
    w = kelpo_teho(teho_w) or 0.0
    a = dict(KIUAS_OLETUS, **(aset or {}))
    yp_w = w * a["yllapito_pros"] / 100.0
    tunnit, alut = {}, []
    pohja = huippu = edellinen_ka = None
    yllapito_h = 0
    paalla = False
    for h, mi, ma, ka in sorted(rivit):
        if loppu is not None and h >= loppu:
            break
        try:
            mi = float(mi if mi is not None else ka)
            ma = float(ma if ma is not None else ka)
            ka = float(ka if ka is not None else (mi + ma) / 2)
        except (TypeError, ValueError):
            pohja, edellinen_ka, paalla = None, None, False
            continue
        h = tunnin_alku(h)
        if not paalla:
            alin = mi if pohja is None else min(mi, pohja)
            if ma - alin >= TUNTI_NOUSU_C and (edellinen_ka is None or ka > edellinen_ka):   # nousu, ei jäähtyminen
                paalla, huippu, yllapito_h = True, ma, 0
                tunnit[h] = w / 1000.0
                alut.append(h)
            pohja, edellinen_ka = mi, ka
            continue
        if ka >= huippu - TUNTI_LASKU_C and yllapito_h < a["yllapito_max_h"]:
            huippu = max(huippu, ma)
            tunnit[h] = yp_w / 1000.0
            yllapito_h += 1
        else:
            paalla, huippu = False, None
        pohja, edellinen_ka = mi, ka
    return tunnit, alut


def tilastorivit(tunnit, alku, raja):
    """{tunti: kWh} → [{start, state, sum}] jokaiselle tunnille [alku, raja). Summa päättyy nollaan viimeisellä
    tunnilla (anturin omat summat alkavat rajalta nollasta); state = kertymä takautuvan laskennan alusta."""
    h0, h1 = tunnin_alku(alku), tunnin_alku(raja)
    yhteensa = sum(v for h, v in tunnit.items() if h0 <= h < h1)
    rivit, kertyma = [], 0.0
    h = h0
    while h < h1:
        kertyma += tunnit.get(h, 0.0)
        rivit.append({"start": h, "state": round(kertyma, 4), "sum": round(kertyma - yhteensa, 4)})
        h += TUNTI
    return rivit


def yhdista(vanhat, uudet, vanha_alku, vanha_raja):
    """Uusintaajo: jo kerran laskettu väli [vanha_alku, vanha_raja) pysyy ennallaan (raakahistoria on sittemmin voinut
    vanhentua karkeammiksi tuntitilastoiksi); uudesta laskennasta otetaan vain sen ulkopuoliset tunnit (aiempi alku).
    Avaimet tunnin alkuja (int tai merkkijono tallennuksesta)."""
    ulos = {int(k): float(v) for k, v in (vanhat or {}).items()}
    for k, v in (uudet or {}).items():
        if not (vanha_alku <= int(k) < vanha_raja):
            ulos[int(k)] = float(v)
    return ulos


def yhdista_vuorot(vanhat, uudet, vanha_alku, vanha_raja):
    return sorted(set(int(v) for v in (vanhat or [])) | {int(v) for v in (uudet or []) if not (vanha_alku <= v < vanha_raja)})


def laske(raaka, tunnit_tilasto, teho_w, aset, alku, raja, raaka_alku=None):
    """Koko laskenta. `raaka` = [(aika, °C)] muutokset, `tunnit_tilasto` = [(tunti, min, max, ka)].
    Raakahistorian alku (ensimmäinen lukema tai `raaka_alku`) jakaa: sitä ennen tuntitilastot, siitä alkaen raaka."""
    raaka = [(t, v) for t, v in raaka if t < raja]
    if raaka_alku is None:
        raaka_alku = min((t for t, _ in raaka), default=raja)
    raaka_alku = max(alku, raaka_alku)
    raja_tunti = tunnin_alku(raaka_alku)
    t1, a1 = laske_tunneista([r for r in tunnit_tilasto if alku <= r[0] < raja_tunti], teho_w, aset, loppu=raja_tunti)
    t2, a2 = laske_raaka(raaka, teho_w, aset, raaka_alku, raja) if raaka_alku < raja else ({}, [])
    tunnit = dict(t1)
    for h, v in t2.items():
        tunnit[h] = tunnit.get(h, 0.0) + v
    tunnit = {h: v for h, v in tunnit.items() if v > 0}
    return {"tunnit": tunnit, "vuorot": sorted(a1 + a2), "lahde": "tunti" if t1 and t2 else ("tunti" if t1 else "raaka"),
            "raaka_alku": raaka_alku}


def yhteenveto(tunnit, vuorot, alku, raja, lahde):
    """Sovellukselle: «Laskettu 3 saunavuoroa 1.12.–16.12. · 22,4 kWh»."""
    return {"saunavuoroja": len(vuorot), "kwh": round(sum(tunnit.values()), 2),
            "ensimmainen": min(vuorot) if vuorot else None, "viimeinen": max(vuorot) if vuorot else None,
            "alku": alku, "raja": raja, "lahde": lahde, "tunteja": len(tunnit)}
