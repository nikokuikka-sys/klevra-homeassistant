"""Kuormanhallinnan simulaatio (ei testi itse: test_kuorma_simulaatio.py käyttää tätä). Ilman Home Assistantia.

Sekunnin askelin: talon muu kuorma vaiheittain, kolmivaiheinen 6–16 A:n laturi, pääsulake 25 A, varmuusvara 2 A. Mittari näyttää sekunnin
vanhaa arvoa, laturin oma teho päivittyy 5 s välein, auto seuraa virtarajaa 2–3 s viiveellä. Säätö ajetaan 2 s välein (lisäosan tapahtumaväli).
Mitataan: sekunnit yli pääsulakkeen ja suurin vaihevirta, sekä ladattu energia prosentteina parhaasta mahdollisesta (säätäjä, joka tietäisi
kuorman etukäteen ja pitäisi jokaisen vaiheen rajalla 23 A).

Komentoriviltä: `python3 tests/kuorma_simu.py [vanha_kuormanhallinta.py]` tulostaa taulukon; toinen sarake on vertailtava vanha tiedosto.
"""
import importlib.util
import pathlib
import sys
import types

KANSIO = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra"
SULAKE, VARA, MIN, MAX, V = 25.0, 2.0, 6.0, 16.0, 230.0
KESTO = 3600


def lataa(polku=None, nimi="klevra_simu"):
    """Lataa kuormanhallinta.py (tai annettu vanha versio) omaan pakettiinsa."""
    paketti = types.ModuleType(nimi)
    paketti.__path__ = [str(KANSIO)]
    sys.modules[nimi] = paketti
    for osa, tiedosto in (("lataus_aikataulu", None), ("nostohuippu", None), ("kuormanhallinta", polku)):
        spec = importlib.util.spec_from_file_location(f"{nimi}.{osa}", tiedosto or KANSIO / f"{osa}.py")
        mod = importlib.util.module_from_spec(spec)
        sys.modules[f"{nimi}.{osa}"] = mod
        spec.loader.exec_module(mod)
    return sys.modules[f"{nimi}.kuormanhallinta"]


def _jakso(t, jakso, paalla):
    return 1.0 if t % jakso < paalla else 0.0


# Talon muu kuorma (A/vaihe) hetkellä t. `akku` = kotiakun suurin purkuvirta vaihetta kohden (se kattaa talon ja laturin kulutusta, summa nollaan).
SKENAARIOT = {
    "tasainen": {"talo": lambda t: [5 + 0.3 * ((t // 7) % 2), 4.0, 3.0]},
    "rajalla": {"talo": lambda t: [10.0, 9.0, 8.0]},                                        # tasainen kuorma, jossa sulake rajoittaa: 13 A mahtuu
    "rajalla_hidas": {"talo": lambda t: [10.0, 9.0, 8.0], "laturin_viive": 15},             # sama, laturin tehoraportti 15 s välein
    "liesi_30s": {"talo": lambda t: [2 + 13 * _jakso(t + 30, 60, 30), 3.0, 3.0]},          # levy 30 s päällä, 30 s pois
    "kiuas": {"talo": lambda t: [3 + 13 * _jakso(t + 90, 240, 150)] * 3},                  # termostaatti: 150 s päällä, 90 s pois
    "kiuas_harva": {"talo": lambda t: [3 + 13 * _jakso(t + 150, 300, 150)] * 3},           # 150 s päällä, 150 s pois
    "lampopumppu": {"talo": lambda t: [4 + 7 * _jakso(t, 1200, 600)] * 3},
    "piikki": {"talo": lambda t: [4.0, 4 + (9 if 1200 <= t < 1380 else 0), 4.0]},
    "akku_lataa": {"talo": lambda t: [4 + (7.2 + ((t // 10) % 2) if 600 <= t < 2400 else 0)] * 3},
    "akku_purkaa": {"talo": lambda t: [6 + 8 * _jakso(t, 120, 60), 5.0, 4.0], "akku": 7.2},
}


def paras(talo, akku):
    """Suurin latausvirta (0 tai 6–16 A), jolla jokainen vaihe pysyy rajalla. Akku purkaa niin, että verkon summa on nolla, enintään `akku` A/vaihe."""
    def verkko(c):
        b = min(akku, (sum(talo) + 3 * c) / 3) if akku else 0.0
        return max(abs(x + c - b) for x in talo)
    c = MAX
    while c >= MIN - 1e-9:
        if verkko(c) <= SULAKE - VARA + 1e-9:
            return c
        c -= 0.1
    return 0.0


def ylarajat(nimi, kesto=KESTO, eteen=240):
    """Fysikaaliset ylärajat prosentteina vertailuluvusta (ennakoiva ohjaaja rajalla sulake − vara = 100 %):
      · `kausaalinen`: ohjaaja, joka näkee kuorman heti mutta ei tiedä, milloin se kytkeytyy seuraavan `eteen` sekunnin aikana, eikä ylitä rajaa koskaan.
        Sen on pidettävä virta koko ajan tulevan huipun mukaisena (liesi: 23 − 15 = 8 A).
      · `koko_sulake`: sama ennakoiva ohjaaja ilman varmuusvaraa (raja = pääsulake)."""
    sk, akku = SKENAARIOT[nimi], SKENAARIOT[nimi].get("akku", 0.0)
    talot = [sk["talo"](t) for t in range(kesto + eteen)]
    enn = sum(paras(talot[t], akku) for t in range(kesto))
    kaus = sum(paras([max(talot[u][i] for u in range(t, t + eteen)) for i in range(3)], akku) for t in range(0, kesto, 10)) * 10
    global VARA
    vara, VARA = VARA, 0.0
    try:
        koko = sum(paras(talot[t], akku) for t in range(0, kesto, 10)) * 10
    finally:
        VARA = vara
    return {"kausaalinen": round(100 * kaus / enn, 1), "koko_sulake": round(100 * koko / enn, 1)}


def aja(K, nimi, kesto=KESTO, laturin_viive=None, vali=2, mittari=1):
    """`mittari` = päämittarin raportointiväli s (Home Assistantin homewizard-integraatio kysyy 5 s välein; 1 = jatkuva, 10 = hidas P1-mittari),
    `laturin_viive` = laturin tehoraportin väli s (5, 15 tai 30). Laskenta ajetaan kuten lisäosassa: jokaisesta mittarin tai laturin raportista,
    vähintään `vali` s välein (liian pian tullut saa jälkiajon), ja varmistuksena 15 s välein."""
    sk = SKENAARIOT[nimi]
    laturin_viive = laturin_viive or sk.get("laturin_viive", 5)
    akku = sk.get("akku", 0.0)
    r = {"paasulake_a": SULAKE, "marginaali_a": VARA, "jannite_v": V, "min_a": MIN, "max_a": MAX, "nosto_askel_a": 2.0,
         "laturin_vaiheet": [1, 2, 3], "muisti": {}}
    sp, on, c = MIN, True, 0.0                    # virtaraja, kytkin, auton todellinen virta
    muutos = -100                                 # viimeisin komento
    verkko_h, c_h = [], []                        # historia lukemien viiveitä varten
    laturi_lukema, laturi_aika, mitt, mitt_aika, ajettu, odottaa = 0.0, 0, None, 0, -100, False
    yli_s = yli_raja_s = 0
    huippu = ladattu = parasta = 0.0
    komentoja = 0
    for t in range(kesto):
        talo = sk["talo"](t)
        # Auto seuraa virtarajaa: lasku 2 s, nosto 3 s, käynnistys 10 s kytkimen jälkeen.
        tavoite = sp if on else 0.0
        viive = 0 if not on else 10 if c == 0 and tavoite > 0 else 2 if tavoite < c else 3
        if t - muutos >= viive:
            c = tavoite
        b = min(akku, (sum(talo) + 3 * (c_h[-2] if len(c_h) >= 2 else 0.0)) / 3) if akku else 0.0   # akku reagoi 2 s viiveellä
        verkko = [x + c - b for x in talo]
        verkko_h.append(verkko)
        c_h.append(c)
        if t % laturin_viive == 0:
            laturi_lukema, laturi_aika, odottaa = 3 * V * (c_h[-2] if len(c_h) >= 2 else 0.0), t, True
        if t % mittari == 0:
            mitt, mitt_aika, odottaa = (verkko_h[-2] if len(verkko_h) >= 2 else verkko), t, True
        suurin = max(abs(x) for x in verkko)
        if c > 0:
            huippu = max(huippu, suurin)
            yli_s += suurin > SULAKE + 1e-9
            yli_raja_s += suurin > SULAKE - VARA + 1e-9
        ladattu += c
        parasta += paras(talo, akku)
        if not ((odottaa or t % 15 == 0) and t - ajettu >= vali):
            continue
        ajettu, odottaa = t, False
        lk = {"mittari": [(x, float(t - mitt_aika)) for x in mitt], "laturi": [(laturi_lukema, float(t - laturi_aika))], "laturi_laji": "teho"}
        p = K.laske(r, lk, on, sp, None, 1_765_000_000 + t)
        if p["virta"] is not None and abs(p["virta"] - sp) > 1e-6:
            sp, muutos = max(MIN, min(MAX, p["virta"])), t
            komentoja += 1
        if p["kytke"] is not None and p["kytke"] != on:
            on, muutos = p["kytke"], t
            komentoja += 1
    return {"yli_s": yli_s, "yli_raja_s": yli_raja_s, "huippu_a": round(huippu, 1), "energia_pros": round(100 * ladattu / parasta, 1) if parasta else None,
            "komentoja": komentoja}


def taulukko(K, ikkunat=(None,)):
    rivit = {}
    for nimi in SKENAARIOT:
        for ik in ikkunat:
            if ik is not None:
                sys.modules[K.__name__.rsplit(".", 1)[0] + ".nostohuippu"].IKKUNA_S = ik
            rivit[(nimi, ik)] = aja(K, nimi)
    return rivit


if __name__ == "__main__" and "--ruudukko" in sys.argv:
    # Perustapaukset: mittari 1, 5 ja 10 s × laturin raportti 5, 15 ja 30 s. Rivi: sekunnit yli 25 A / huippu A / energia % / komentoja.
    polut = [x for x in sys.argv[1:] if not x.startswith("--")]
    Kx = lataa(polut[0], "klevra_simu_vanha") if polut else lataa()
    for nimi in SKENAARIOT:
        if "laturin_viive" in SKENAARIOT[nimi]:
            continue
        for mi in (1, 5, 10):
            osat = []
            for lv in (5, 15, 30):
                x = aja(Kx, nimi, laturin_viive=lv, mittari=mi)
                osat.append(f"laturi {lv:>2} s: {x['yli_s']:>4} s {x['huippu_a']:>5} A {x['energia_pros']:>5} % {x['komentoja']:>3} kom")
            print(f"{nimi:<13}mittari {mi:>2} s  " + "  |  ".join(osat))
    sys.exit(0)

if __name__ == "__main__":
    uusi = lataa()
    vanha = lataa(sys.argv[1], "klevra_simu_vanha") if len(sys.argv) > 1 else None
    ikkunat = (120, 180, 300)
    print(f"{'skenaario':<13}{'versio':<10}{'yli 25 A s':>11}{'yli 23 A s':>11}{'huippu A':>9}{'energia %':>10}{'komentoja':>10}")
    for nimi in SKENAARIOT:
        if vanha:
            x = aja(vanha, nimi)
            print(f"{nimi:<13}{'ennen':<10}{x['yli_s']:>11}{x['yli_raja_s']:>11}{x['huippu_a']:>9}{x['energia_pros']:>10}{x['komentoja']:>10}")
        for ik in ikkunat:
            sys.modules["klevra_simu.nostohuippu"].IKKUNA_S = ik
            x = aja(uusi, nimi)
            print(f"{nimi:<13}{'uusi ' + str(ik):<10}{x['yli_s']:>11}{x['yli_raja_s']:>11}{x['huippu_a']:>9}{x['energia_pros']:>10}{x['komentoja']:>10}")
