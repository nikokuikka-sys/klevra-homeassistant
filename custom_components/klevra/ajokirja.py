"""🚗📒 Ajokirja (HALLINTA 144, varattu): auton matkamittarin lukemat kotona ja niistä tehty ajopäiväkirja. Puhdas: ei Home Assistantia, ei levyä.

Niko 1.1.2027 klo 11.48, 12.08 ja 12.11. Suunnitelma: klevra-home `docs/suunnitelmat/ajopaivakirja-0101/suunnitelma.md`.

🔴 KERRYTYS TALLENTAA VAIN VÄLTTÄMÄTTÖMÄN: matkamittarin lukema, aika ja tallennetun paikan tunnus (Home Assistantin alueen nimi, esim. «home»).
   Ei koordinaatteja, ei osoitteita, ei nopeutta, ei kuljettajaa, ei tarkoitusta. Rivi syntyy vain, kun lukema tai paikka muuttuu.
🔴 MATKAMITTARI ON TOTUUS. Ajot ovat lukemien erotuksia. Kuukauden kilometrit = työajot + omat ajot + merkitsemättömät + aukot.
🔴 PUUTTUVAA EI KEKSITÄ. Jos havaintojen väli on yli tunnin ja mittari kasvoi sinä aikana, kilometrit ovat AUKKO, eivät ajo.
   Negatiivinen tai yli 2 000 km:n muutos on mittarin HYPPY: ei kilometrejä, ja laskenta alkaa uudesta lukemasta.
🔴 KIRJA ON VAPAAEHTOINEN. Ilman käyttöönottoa (`kaytto`-tietue) ajoja ei näytetä kenellekään: on vain lukemia, ja ne vanhenevat 24 kuukaudessa.
🔴 MITÄÄN EI YLIKIRJOITETA. Merkintä (työajo tai oma ajo, tarkoitus) on lisätty tietue; uusin on voimassa ja aiemmat jäävät näkyviin.
   Ainoa poisto on yksityisyyttä varten: omaksi merkityn ajon paikat riisutaan lukemariveiltä, ja käyttäjä voi poistaa kertyneet.
🔴 SOVELLUS EI PÄÄTÄ, ONKO AJO TYÖAJOA. Merkintä tulee aina käyttäjältä. Ei veroneuvontaa.

Ajat ovat havaintohetkiä: ajon alku on viimeinen havainto ennen kuin mittari liikkui ja loppu ensimmäinen havainto, jossa uusi lukema näkyi.
Virhe on kummassakin päässä enintään lukuväli (integraatiolla tyypillisesti 10 min). Alle `PYSAHDYS_S`:n pysähdys ei näy: kaksi ajoa näkyy yhtenä.
"""
from __future__ import annotations

import hashlib
from datetime import datetime
from zoneinfo import ZoneInfo

HELSINKI = ZoneInfo("Europe/Helsinki")
#: Pienin matkamittarin muutos, joka on ajoa (km).
KYNNYS_KM = 0.1
#: Suurempi muutos kahden lukeman välillä on mittarin hyppy (vaihdettu mittari tai virheellinen lukema), ei ajo.
HYPPY_KM = 2000.0
#: Pidempi havaintoväli, jonka aikana mittari kasvoi, on aukko: kilometrit tiedetään, ajoja ei.
AUKKO_S = 3600
#: Seisonta, joka päättää ajon. Suurempi kuin integraation lukuväli (10 min) ja oma kierros (5 min), jottei sama ajo katkea kahdeksi.
PYSAHDYS_S = 20 * 60
#: Merkintä, joka tehdään näin kauan ajon jälkeen, näkyy kirjassa täydennettynä päiväyksineen.
TAYDENNYS_S = 7 * 86400
#: Kertyneiden lukemien säilytys, kun kirjaa ei ole otettu käyttöön (kk), ja kirjan kuukausien säilytys (6 vuotta ja kuluva vuosi).
KERUU_KK = 24
KIRJA_KK = 84
PAIKKA_MAX = 40
_EI_PAIKKAA = frozenset({"", "not_home", "unknown", "unavailable", "none"})
_KM_KERROIN = {"km": 1.0, "mi": 1.609344, "m": 0.001}
TYYPIT = ("tyo", "oma")
TEKSTI_MAX = 120


def km_yksikosta(tila, yksikko):
    """Matkamittarin tila kilometreinä 0,1 km:n tarkkuudella. None, kun tila ei ole luku tai yksikkö ei ole matka: puuttuva ei ole nolla."""
    kerroin = _KM_KERROIN.get(str(yksikko or "").strip().lower())
    if kerroin is None:
        return None
    try:
        v = float(tila)
    except (TypeError, ValueError):
        return None
    if v != v or v < 0 or v * kerroin > 5_000_000:
        return None
    return round(v * kerroin, 1)


def paikka_tilasta(tila):
    """Sijaintiseuraimen TILA on alueen nimi («home», «Mökki») tai «not_home». Vain tila luetaan, ei koskaan attribuutteja (koordinaatit).
    Palauttaa alueen tunnuksen tai None, kun auto ei ole tallennetulla alueella."""
    s = str(tila or "").strip()
    if s.lower() in _EI_PAIKKAA:
        return None
    return s[:PAIKKA_MAX]


def kuukausi(t: float) -> str:
    d = datetime.fromtimestamp(t, HELSINKI)
    return f"{d.year:04d}-{d.month:02d}"


def kuun_rajat(kk: str):
    """Kuukauden alku ja loppu (epoch s) Suomen ajassa. ValueError, jos muoto ei kelpaa."""
    if len(kk) != 7 or kk[4] != "-":
        raise ValueError("kuukausi_ei_kelpaa")
    v, k = int(kk[:4]), int(kk[5:])
    if not (2000 <= v <= 2100 and 1 <= k <= 12):
        raise ValueError("kuukausi_ei_kelpaa")
    alku = datetime(v, k, 1, tzinfo=HELSINKI)
    loppu = datetime(v + (k == 12), 1 if k == 12 else k + 1, 1, tzinfo=HELSINKI)
    return int(alku.timestamp()), int(loppu.timestamp())


def kk_siirto(kk: str, n: int) -> str:
    v, k = int(kk[:4]), int(kk[5:])
    i = v * 12 + (k - 1) + n
    return f"{i // 12:04d}-{i % 12 + 1:02d}"


# ── kerrytys ──

TAUKO_SYY = "keruu_pois"


def havainnosta(ennen, t, km, paikka, paikat=True, tauko=None):
    """Yksi havainto (matkamittarin lukema ja paikka hetkellä t) → (muisti, rivit).

    `ennen` = {"t": viimeisen rivin hetki, "km", "p", "n": viimeisen havainnon hetki} tai None. Muuttumaton havainto ei tee riviä, mutta
    siirtää `n`:ää: siitä tiedetään, että auto seisoi ja lukema oli voimassa siihen asti. Rivin `e` on edellisen havainnon hetki."""
    p = paikka if paikat else None
    if ennen is None:
        # 🔴 Keruu oli pois päältä ja mittari on liikkunut: tauon kilometrit kirjataan yhtenä rivinä (`tauko`), jotta ne näkyvät aukkona eivätkä katoa.
        #    Tauolta ei kerätä mitään muuta kuin lukemien ero: ei paikkoja, ei aikoja. `ennen` on lukema ennen taukoa ja `e` sen hetki (kerätty ennen taukoa).
        d = round(km - tauko["km"], 1) if tauko else 0
        if tauko and (d < 0 or d > HYPPY_KM):
            return {"t": t, "km": km, "p": p, "n": t}, [{"laji": "hyppy", "t": int(t), "km": km, "ennen": tauko["km"], "p": p, "e": int(tauko["t"])}]
        if tauko and d >= KYNNYS_KM:
            return {"t": t, "km": km, "p": p, "n": t}, [{"laji": "lukema", "t": int(t), "km": km, "p": p, "e": int(tauko["t"]), "tauko": True, "ennen": tauko["km"]}]
        return {"t": t, "km": km, "p": p, "n": t}, [{"laji": "lukema", "t": int(t), "km": km, "p": p, "e": None}]
    if t < ennen["n"]:
        return ennen, []   # myöhässä saapunut vanha tila ei siirrä kelloa taaksepäin
    d = round(km - ennen["km"], 1)
    if d < 0 or d > HYPPY_KM:
        return {"t": t, "km": km, "p": p, "n": t}, [{"laji": "hyppy", "t": int(t), "km": km, "ennen": ennen["km"], "p": p, "e": int(ennen["n"])}]
    if d >= KYNNYS_KM or p != ennen.get("p"):
        return {"t": t, "km": km if d >= KYNNYS_KM else ennen["km"], "p": p, "n": t}, [
            {"laji": "lukema", "t": int(t), "km": km if d >= KYNNYS_KM else ennen["km"], "p": p, "e": int(ennen["n"])}]
    return {**ennen, "n": t}, []


def riisu_paikat(rivit, t0, t1):
    """Omaksi merkityn ajon paikat pois lukemariveiltä: rivit, joiden hetki on ajon aikana tai sen lopussa (t0 < t ≤ t1). Lähtöpaikka (rivi ennen
    ajoa) jää, koska se on edellisen ajon määränpää. Palauttaa (uudet rivit, montako muuttui)."""
    ulos, n = [], 0
    for r in rivit:
        if r.get("laji") in ("lukema", "hyppy") and r.get("p") is not None and t0 < r["t"] <= t1:
            r = {**r, "p": None}
            n += 1
        ulos.append(r)
    return ulos, n


def vanhenna_kirja(tietueet, nyt, alkaen, lukitut=()):
    """Kirjan merkinnät (tarkoitukset, paikat), lukot, avaukset ja päivärahavastaukset vanhenevat samalla säännöllä kuin lukemat (`vanhentuneet`).
    Kuukausi on tietueen `kk`, tai sen puuttuessa tietueen ajan kuukausi. Käyttöönotto ja varsinainen työpaikka eivät ole kuukauden tietoa: ne jäävät.
    Palauttaa (uudet tietueet, montako poistui)."""
    def kk(r):
        return r.get("kk") or (kuukausi(r["aika"]) if r.get("aika") else None)
    kuulliset = [r for r in tietueet if r.get("laji") in ("merkinta", "lukko", "avaus", "paivaraha") and kk(r)]
    vanhat = set(vanhentuneet(sorted({kk(r) for r in kuulliset}), nyt, alkaen, lukitut))
    if not vanhat:
        return list(tietueet), 0
    ulos = [r for r in tietueet if not (r.get("laji") in ("merkinta", "lukko", "avaus", "paivaraha") and kk(r) in vanhat)]
    return ulos, len(tietueet) - len(ulos)


def riisu_merkinnat(tietueet, ajo_id, matkat=()):
    """Kun työajo vaihdetaan omaksi: ajon aiemmista merkinnöistä poistetaan tarkoitus, paikat ja reitti, ja ajoa koskevien päivärahavastausten kohde.
    Riville jää vain se, että merkintä on ollut (ajo, kuukausi, aika, `riisuttu`): korjausten määrä ja lukkojen versiot pysyvät oikeina.
    🔴 Lukko ei säilytä sisältöä, vain version ja tarkisteen. Lukitun version sisältö on käyttäjän silloin tekemässä tiedostossa, ei kotona.
    Palauttaa (uudet tietueet, montako muuttui)."""
    ulos, n = [], 0
    for r in tietueet:
        if r.get("laji") == "merkinta" and r.get("ajo") == ajo_id and r.get("tyyppi") == "tyo" and not r.get("riisuttu"):
            r = {"laji": "merkinta", "ajo": r["ajo"], "kk": r.get("kk"), "tyyppi": "tyo", "aika": r.get("aika"), "riisuttu": True}
            n += 1
        elif r.get("laji") == "paivaraha" and r.get("matka") == ajo_id:
            n += 1          # vastaus matkaan, joka alkaa tästä ajosta: pois kokonaan, koska omalla ajolla ei ole matkaa
            continue
        elif r.get("laji") == "paivaraha" and r.get("matka") in matkat and r.get("kohde") is not None:
            r = {**r, "kohde": None}
            n += 1
        ulos.append(r)
    return ulos, n


# ── ajot lukemista ──

def _tunnus(la):
    """Ajon tunnus alkulukemasta (0,1 km): pysyy samana, vaikka ajo jatkuu tai rivejä tulee lisää."""
    return "a" + str(int(round(la * 10)))


def ajot(rivit):
    """Lukemarivit (mikä tahansa järjestys) → {"ajot": [...], "aukot": [...], "hypyt": [...]}, aikajärjestyksessä.

    Ajo = peräkkäiset mittarin kasvut, joiden välissä auto seisoi alle PYSAHDYS_S. Ajon `lahto` on paikka ennen ensimmäistä kasvua ja
    `maaranpaa` paikka viimeisen kasvun jälkeen (myös myöhemmin saapunut paikkatieto, jos mittari ei ole sen jälkeen liikkunut)."""
    lukemat = sorted((r for r in rivit if r.get("laji") in ("lukema", "hyppy")), key=lambda r: r["t"])
    ulos, aukot, hypyt = [], [], []
    ed, nyk = None, None
    tauot = set()
    for r in lukemat:
        if r["laji"] == "hyppy":
            hypyt.append({"t": r["t"], "ennen": r.get("ennen"), "km": r["km"]})
            ed, nyk = r, None
            continue
        if r.get("tauko") and (r.get("e"), r.get("ennen")) in tauot:
            # 🔴 Sama tauko toiseen kertaan: sähkökatko rivin kirjoituksen ja muistin tallennuksen välissä kirjasi tauon uudelleen käynnistyksen
            #    jälkeen. Taukoa ei lasketa kahdesti; vain se, mitä mittari on liikkunut edellisen rivin jälkeen, näkyy tavallisena aukkona.
            d = round(r["km"] - ed["km"], 1) if ed is not None else 0
            if d >= KYNNYS_KM:
                aukot.append({"t0": ed["t"], "t1": r["t"], "km": d, "la": ed["km"], "ll": r["km"]})
            ed, nyk = r, None
            continue
        if r.get("tauko"):
            tauot.add((r.get("e"), r.get("ennen")))
            # Keruu oli pois päältä: rivi kantaa itse lukeman ennen taukoa, joten aukko syntyy, vaikka edellinen lukema olisi kuukausien takana.
            aukot.append({"t0": r["e"], "t1": r["t"], "km": round(r["km"] - r["ennen"], 1), "la": r["ennen"], "ll": r["km"], "syy": TAUKO_SYY})
            ed, nyk = r, None
            continue
        if ed is None or r.get("e") is None:
            ed, nyk = r, None
            continue
        d = round(r["km"] - ed["km"], 1)
        if d < KYNNYS_KM:
            # Paikka muuttui, mittari ei. Tunnettu paikka jää seuraavan ajon lähdöksi; «ei alueella» ei pyyhi sitä, koska seurain
            # ehtii usein ilmoittaa lähdön ennen kuin mittarin uusi lukema tulee. Heti ajon jälkeen tullut paikka tarkentaa määränpään.
            if r.get("p") is not None:
                if nyk is not None and nyk.get("maaranpaa") is None and r["t"] - nyk["t1"] <= PYSAHDYS_S:
                    nyk["maaranpaa"] = r["p"]
                ed = {**ed, "p": r["p"]}
            continue
        t0, t1 = r["e"], r["t"]
        if t1 - t0 > AUKKO_S:
            aukot.append({"t0": t0, "t1": t1, "km": d, "la": ed["km"], "ll": r["km"]})
            nyk = None
        elif nyk is not None and t0 - nyk["t1"] < PYSAHDYS_S:
            nyk.update(t1=t1, ll=r["km"], km=round(r["km"] - nyk["la"], 1), maaranpaa=r.get("p"))
        else:
            nyk = {"id": _tunnus(ed["km"]), "t0": t0, "t1": t1, "la": ed["km"], "ll": r["km"], "km": d, "lahto": ed.get("p"), "maaranpaa": r.get("p")}
            ulos.append(nyk)
        ed = r
    return {"ajot": ulos, "aukot": aukot, "hypyt": hypyt}


# ── kirja: käyttöönotto, merkinnät, lukot ──

def siisti_teksti(s, pituus=TEKSTI_MAX):
    """Käyttäjän teksti yhdelle riville ja rajattuun pituuteen. None, kun tyhjä."""
    t = " ".join(str(s or "").split())[:pituus]
    return t or None


def merkinta_tietue(ajo_id, kk, tyyppi, nyt, tarkoitus=None, lahto=None, maaranpaa=None, reitti=None, muu_kuljettaja=False):
    """Käyttäjän merkintä ajolle. ValueError, jos tyyppi ei kelpaa tai työajolta puuttuu tarkoitus. Oman ajon merkintään ei tallenneta paikkoja eikä tarkoitusta.
    🔴 Kuljettajan nimeä ei tallenneta kotiin (Niko 1.1.2027 klo 11.43: nimi vain puhelimessa): vain tieto, ajoiko joku muu kuin auton pääkäyttäjä."""
    if tyyppi not in TYYPIT:
        raise ValueError("tyyppi_ei_kelpaa")
    r = {"laji": "merkinta", "ajo": ajo_id, "kk": kk, "tyyppi": tyyppi, "aika": int(nyt)}
    if tyyppi == "tyo":
        tarkoitus = siisti_teksti(tarkoitus)
        if tarkoitus is None:
            raise ValueError("tarkoitus_puuttuu")
        r.update(tarkoitus=tarkoitus, lahto=siisti_teksti(lahto, 80), maaranpaa=siisti_teksti(maaranpaa, 80), reitti=siisti_teksti(reitti), muu_kuljettaja=bool(muu_kuljettaja))
    return r


def kokoa_kirja(tietueet):
    """Kirjan tietueet (aikajärjestys = tiedoston järjestys) → {"alkaen", "merkinnat": {ajo: {…uusin, "aiemmat": n}}, "lukot": {kk: {...}}, "paikat_kielto"}."""
    k = {"alkaen": None, "merkinnat": {}, "lukot": {}, "paivarahat": {}, "tyopaikka": None}
    for r in tietueet:
        laji = r.get("laji")
        if laji == "kaytto":
            k["alkaen"] = None if r.get("pois") else r.get("alkaen")
        elif laji == "merkinta":
            ennen = k["merkinnat"].get(r["ajo"])
            k["merkinnat"][r["ajo"]] = {**r, "aiemmat": (ennen["aiemmat"] + 1) if ennen else 0}
        elif laji == "lukko":
            k["lukot"][r["kk"]] = {"versio": r["versio"], "tarkiste": r["tarkiste"], "aika": r["aika"], "auki": False}
        elif laji == "avaus" and r.get("kk") in k["lukot"]:
            k["lukot"][r["kk"]]["auki"] = True
        elif laji == "paivaraha":       # 💶 käyttäjän vastaus päivärahaehdotukseen (paivaraha.py): uusin voittaa
            k["paivarahat"][r["matka"]] = r
        elif laji == "tyopaikka":       # käyttäjän itse merkitsemä varsinainen työpaikka (tallennettu paikka) tai None
            k["tyopaikka"] = r.get("paikka")
    return k


def tarkiste(kk, ajot_, aukot, merkinnat):
    """Lukitun kuukauden tarkiste: muuttuu, jos yksikin ajo, aukko tai merkintä muuttuu."""
    osat = [kk]
    for a in ajot_:
        m = merkinnat.get(a["id"]) or {}
        osat.append("|".join(str(x) for x in (a["id"], a["t0"], a["t1"], a["la"], a["ll"], m.get("tyyppi"), m.get("tarkoitus"), m.get("lahto"), m.get("maaranpaa"), m.get("reitti"), m.get("muu_kuljettaja"), m.get("aika"))))
    for u in aukot:
        osat.append("|".join(str(x) for x in ("aukko", u["t0"], u["t1"], u["la"], u["ll"])))
    return hashlib.sha256("\n".join(osat).encode("utf-8")).hexdigest()[:12]


def kuun_vastaus(rivit, kirja, kk, nyt):
    """Kuukauden kirja sovellukselle. `rivit` = lukemarivit tältä, edelliseltä ja seuraavalta kuulta (ajo kuuluu alkamiskuulleen).

    🔴 Ilman käyttöönottoa tai ennen alkukuukautta palautetaan vain {"kaytossa": False}: kertyneistä lukemista ei näytetä ajoja kenellekään.
    🔴 Oman ajon paikkoja ei palauteta. Merkitsemättömän ajon paikat palautetaan, jotta käyttäjä tunnistaa ajon."""
    alku, loppu = kuun_rajat(kk)
    if not kirja.get("alkaen") or kk < kirja["alkaen"]:
        return {"kaytossa": False, "kuukausi": kk}
    kaikki = ajot(rivit)
    omat = [a for a in kaikki["ajot"] if alku <= a["t0"] < loppu]
    # 🔴 Tauon aukko kuuluu kuukaudelle, jona keruu kytkettiin takaisin (t1): milloin kilometrit ajettiin, ei tiedetä, eikä jo lukitun kuukauden
    #    summa saa muuttua jälkikäteen. Muu aukko kuuluu alkamiskuulleen kuten ajo.
    aukot = [u for u in kaikki["aukot"] if alku <= (u["t1"] if u.get("syy") == TAUKO_SYY else u["t0"]) < loppu]
    summa = {"tyo": 0.0, "oma": 0.0, "merkitsematta": 0.0}
    maara = {"tyo": 0, "oma": 0, "merkitsematta": 0}
    ulos = []
    for a in omat:
        m = kirja["merkinnat"].get(a["id"])
        tyyppi = m["tyyppi"] if m else None
        avain = tyyppi or "merkitsematta"
        summa[avain] = round(summa[avain] + a["km"], 1)
        maara[avain] += 1
        rivi = {"id": a["id"], "t0": a["t0"], "t1": a["t1"], "km": a["km"], "la": a["la"], "ll": a["ll"], "tyyppi": tyyppi}
        if tyyppi != "oma":
            # 🔴 hl ja hm = auton HAVAITSEMAT paikat. Päivärahan matkat lasketaan näistä, ei käyttäjän kirjoittamista teksteistä («Koti» ei ole «home»).
            rivi.update(hl=a.get("lahto"), hm=a.get("maaranpaa"))
            rivi.update(lahto=(m or {}).get("lahto") or a.get("lahto"), maaranpaa=(m or {}).get("maaranpaa") or a.get("maaranpaa"))
        if tyyppi == "tyo":
            rivi.update(tarkoitus=m.get("tarkoitus"), reitti=m.get("reitti"), muu_kuljettaja=bool(m.get("muu_kuljettaja")))
        if m:
            rivi["merkitty"] = m["aika"]
            rivi["korjauksia"] = m["aiemmat"]
            if m["aika"] - a["t1"] > TAYDENNYS_S:
                rivi["taydennetty"] = m["aika"]
        ulos.append(rivi)
    aukko_km = round(sum(u["km"] for u in aukot), 1)
    osat = sorted([(a["t0"], a["la"], a["ll"]) for a in omat] + [(u["t0"], u["la"], u["ll"]) for u in aukot])
    # Kuukausi ilman ajoja: viimeisin tunnettu lukema ennen kuun loppua (auto seisoi), tai ei lukemaa lainkaan.
    ennen_loppua = [r for r in rivit if r.get("laji") in ("lukema", "hyppy") and r["t"] < loppu]
    viimeisin = max(ennen_loppua, key=lambda r: r["t"])["km"] if ennen_loppua else None
    lukko = kirja["lukot"].get(kk)
    nykyinen = tarkiste(kk, omat, aukot, kirja["merkinnat"])
    return {
        "kaytossa": True, "kuukausi": kk, "alkaen": kirja["alkaen"],
        "ajot": ulos, "aukot": aukot, "hypyt": [h for h in kaikki["hypyt"] if alku <= h["t"] < loppu],
        "lukema_alku": osat[0][1] if osat else viimeisin, "lukema_loppu": osat[-1][2] if osat else viimeisin,
        "km": {"tyo": summa["tyo"], "oma": summa["oma"], "merkitsematta": summa["merkitsematta"], "aukko": aukko_km,
               "yhteensa": round(summa["tyo"] + summa["oma"] + summa["merkitsematta"] + aukko_km, 1)},
        "ajoja": maara, "paattynyt": nyt >= loppu,
        "lukittu": bool(lukko) and not lukko["auki"] and lukko["tarkiste"] == nykyinen,
        "versio": lukko["versio"] if lukko else 0, "tarkiste": lukko["tarkiste"] if lukko else None,
        "lukittu_aika": lukko["aika"] if lukko else None,
        "lukko_vanhentunut": bool(lukko) and not lukko["auki"] and lukko["tarkiste"] != nykyinen,
    }


def lukitse(vastaus, kirja, kk, nyt):
    """Lukko-tietue tai ValueError(syy). Kuukauden pitää olla päättynyt ja jokaisen ajon merkitty; aukko saa jäädä, koska se näkyy raportissa."""
    if not vastaus.get("kaytossa"):
        raise ValueError("kirja_ei_kaytossa")
    if not vastaus["paattynyt"]:
        raise ValueError("kuukausi_kesken")
    if vastaus["ajoja"]["merkitsematta"]:
        raise ValueError("merkitsematta")
    if vastaus["lukittu"]:
        raise ValueError("jo_lukittu")
    ennen = kirja["lukot"].get(kk)
    rivit_ajot = [{"id": a["id"], "t0": a["t0"], "t1": a["t1"], "la": a["la"], "ll": a["ll"]} for a in vastaus["ajot"]]
    return {"laji": "lukko", "kk": kk, "versio": (ennen["versio"] if ennen else 0) + 1, "tarkiste": tarkiste(kk, rivit_ajot, vastaus["aukot"], kirja["merkinnat"]), "aika": int(nyt)}


# ── säilytys ──

def vanhentuneet(kuukaudet, nyt, alkaen=None, lukitut=()):
    """Levyllä olevista lukemakuukausista ne, jotka poistetaan: ilman kirjaa yli KERUU_KK vanhat; kirjan kuukaudet (alkaen →) vasta yli KIRJA_KK vanhat."""
    tama = kuukausi(nyt)
    raja_keruu, raja_kirja = kk_siirto(tama, -KERUU_KK), kk_siirto(tama, -KIRJA_KK)
    ulos = []
    for kk in kuukaudet:
        kirjassa = (alkaen is not None and kk >= alkaen) or kk in lukitut   # lukittu kuukausi on kirjan kuukausi myös lopetetussa kirjassa
        if kk < (raja_kirja if kirjassa else raja_keruu):
            ulos.append(kk)
    return sorted(ulos)
