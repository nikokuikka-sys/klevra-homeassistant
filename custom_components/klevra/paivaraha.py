"""💶 Päivärahaehdotus ajokirjan ajoista. Puhdas: ei Home Assistantia, ei levyä. Niko 1.1.2027 klo 12.13 ja 12.16.

Suunnitelma ja lähteet: klevra-home `docs/suunnitelmat/ajopaivakirja-0101/paivarahat.md`.

🔴 TÄMÄ EHDOTTAA, EI PÄÄTÄ. Käyttäjä vahvistaa aina, oliko matka työmatka, kohteen, tarkoituksen ja ilmaiset ateriat. Ei veroneuvontaa.
🔴 MÄÄRÄT MATKAPÄIVÄN VUODEN MUKAAN, ja vain vuosille, joiden Verohallinnon päätös on luettu:
   2026: VH/6575/00.01.00/2025, 12 § (osapäiväraha 25 €, kokopäiväraha 54 €). 2027: VH/5639/00.01.00/2026, 12 § (25 € ja 55 €).
   Muulle vuodelle lajia ehdotetaan, mutta euroja ei: määrää ei arvata edellisestä vuodesta.
🔴 RAJAN LÄHELLÄ OLEVA MATKA EI OLE EHDOTUS. Ajat ovat auton havaintohetkiä (virhe kummassakin päässä enintään lukuväli). Jos 6 tai 10 tunnin
   raja (tai yli vuorokauden matkalla 2 ja 6 tunnin raja) osuu virheen sisään, tulos on «tarkista_aika» ilman euroja.
🔴 ETÄISYYS ON ARVIO. Sijaintia ei tallenneta. Kotoa kotiin ajetun lenkin pituuden puolikas on yläraja kauimmaisen kohteen etäisyydelle:
   enintään 15 km → ei päivärahaa; 15–30 km → «tarkista_etaisyys»; yli 30 km → raja täyttyy (ajettu reitti on vähintään lyhin reitti,
   ja päätös vaatii yli 15 km lyhintä reittiä pitkin).

Säännöt (päätöksen 6, 11 ja 12 §): osapäiväraha yli 6 tunnin ja kokopäiväraha yli 10 tunnin matkasta; matkavuorokausi on 24 tuntia lähdöstä; kun
matka ylittää viimeisen täyden matkavuorokauden vähintään 2 tunnilla, osapäiväraha, ja yli 6 tunnilla, kokopäiväraha; ilmainen ruoka puolittaa
(kokopäiväraha kahdesta, osapäiväraha yhdestä ateriasta). Ensimmäinen versio: vain kotimaan osa- ja kokopäiväraha.
"""
from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

HELSINKI = ZoneInfo("Europe/Helsinki")
#: Verovapaat enimmäismäärät euroina vuosittain. Vain luetut päätökset.
MAARAT = {2026: {"osa": 25.0, "koko": 54.0}, 2027: {"osa": 25.0, "koko": 55.0}}
TUNTI = 3600
VRK_S = 24 * TUNTI
OSA_S = 6 * TUNTI
KOKO_S = 10 * TUNTI
YLI_OSA_S = 2 * TUNTI
YLI_KOKO_S = 6 * TUNTI
#: Päivärahan etäisyysraja (km, lyhin reitti) ja raja, jonka yli matkamittarin arvio riittää ilman kysymystä.
ETAISYYS_KM = 15.0
ETAISYYS_VARMA_KM = 30.0


def lajit(kesto_s):
    """Matkan kesto → päivärahat matkavuorokausittain, esim. ["koko", "koko", "osa"]. Tyhjä lista = ei päivärahaa."""
    if kesto_s <= 0:
        return []
    taydet, yli = divmod(int(kesto_s), VRK_S)
    if taydet == 0:
        return ["koko"] if yli > KOKO_S else ["osa"] if yli > OSA_S else []
    ulos = ["koko"] * taydet
    if yli > YLI_KOKO_S:
        ulos.append("koko")
    elif yli >= YLI_OSA_S:
        ulos.append("osa")
    return ulos


def etaisyys(ylaraja_km):
    """Kauimmaisen kohteen etäisyyden yläraja (matkat: `ylaraja_km`) → "ei" (enintään 15 km), "tarkista" (15–30 km) tai "ok" (yli 30 km)."""
    if ylaraja_km <= ETAISYYS_KM:
        return "ei"
    return "ok" if ylaraja_km > ETAISYYS_VARMA_KM else "tarkista"


def puolitetaan(laji, ateriat):
    """Ilmaiset ateriat: kokopäiväraha puolittuu kahdesta, osapäiväraha yhdestä."""
    return ateriat >= (2 if laji == "koko" else 1)


def ehdotus(t0, t1, ylaraja_km, virhe_s=600, ateriat=0, etaisyys_vahvistettu=None):
    """Yksi työmatka (lähtö t0, paluu t1, epoch s) → ehdotus.

    `virhe_s` = havaintojen väli: lähtö ja paluu voivat kumpikin heittää sen verran. `ateriat` = ilmaisten aterioiden määrä (luku koko matkalle
    yhden päivän matkalla, tai lista matkavuorokausittain). `etaisyys_vahvistettu`: käyttäjän vastaus, kun arvio on 15–30 km (True = yli 15 km).
    Palauttaa {"tila": "ehdotus"|"ei"|"tarkista_aika"|"tarkista_etaisyys", "syy"?, "paivat": [{alku, laji, eur, puolitettu}], "eur", "kesto_s"}.
    `eur` on None, jos jonkin päivän vuodelle ei ole luettua määrää."""
    kesto = int(t1 - t0)
    ulos = {"kesto_s": kesto, "paivat": [], "eur": 0.0}
    e = etaisyys(ylaraja_km)
    if e == "tarkista" and etaisyys_vahvistettu is not None:
        e = "ok" if etaisyys_vahvistettu else "ei"
    if e == "ei":
        return {**ulos, "tila": "ei", "syy": "alle_15_km"}
    lyhin, pisin = lajit(kesto - 2 * virhe_s), lajit(kesto + 2 * virhe_s)
    if lyhin != pisin:
        return {**ulos, "tila": "tarkista_aika", "syy": "raja_lahella", "eur": None}
    if not lyhin:
        return {**ulos, "tila": "ei", "syy": "alle_6_h"}
    if e == "tarkista":
        return {**ulos, "tila": "tarkista_etaisyys", "syy": "15_30_km", "eur": None}
    lista = ateriat if isinstance(ateriat, (list, tuple)) else [ateriat] + [0] * (len(lyhin) - 1)
    summa, puuttuu = 0.0, False
    for i, laji in enumerate(lyhin):
        alku = t0 + i * VRK_S
        maarat = MAARAT.get(datetime.fromtimestamp(alku, HELSINKI).year)
        puoli = puolitetaan(laji, int(lista[i]) if i < len(lista) else 0)
        eur = None if maarat is None else (maarat[laji] / 2 if puoli else maarat[laji])
        puuttuu = puuttuu or eur is None
        summa += eur or 0.0
        ulos["paivat"].append({"alku": int(alku), "laji": laji, "eur": eur, "puolitettu": puoli})
    ulos["eur"] = None if puuttuu else round(summa, 2)
    return {**ulos, "tila": "ehdotus"}


def matkat(ajot, koti, tyopaikka=None):
    """Ajokirjan ajot (aikajärjestys; kentät t0, t1, km, lahto, maaranpaa, tyyppi) → työmatkaehdokkaat [{t0, t1, km, ylaraja_km, ajot: [id], lahto, paluu}].

    Matka alkaa ajosta, joka lähtee kotoa tai varsinaiselta työpaikalta, ja päättyy ensimmäiseen ajoon, joka saapuu jompaankumpaan.
    Ei ehdokasta: kodin ja varsinaisen työpaikan välinen ajo (ei ole työmatka), matka, jossa on omaksi merkitty ajo (sen paikkoja ei ole),
    eikä matka, joka ei ole vielä palannut. `tyopaikka` on käyttäjän itse merkitsemä tallennettu paikka tai None.
    `ylaraja_km`: samaan paikkaan palaavalla lenkillä puolet ajetusta (kauimmainen kohde ei voi olla kauempana), muuten koko ajettu matka."""
    kannat = {p for p in (koti, tyopaikka) if p}
    ulos, nyk = [], None
    for a in ajot:
        if a.get("tyyppi") == "oma":
            nyk = None          # oman ajon paikkoja ei ole: ketju katkeaa, ja uusi alkaa vasta seuraavasta lähdöstä kotoa tai työpaikalta
            continue
        if a.get("lahto") in kannat:
            nyk = {"t0": a["t0"], "km": 0.0, "ajot": [], "lahto": a["lahto"]}   # myös kesken jääneen ketjun tilalle: auto oli taas lähtöpaikassa
        if nyk is None:
            continue
        nyk["km"] = round(nyk["km"] + a["km"], 1)
        nyk["ajot"].append(a["id"])
        if a.get("maaranpaa") in kannat:
            suora = len(nyk["ajot"]) == 1 and tyopaikka and {nyk["lahto"], a["maaranpaa"]} == {koti, tyopaikka}
            if not suora:
                lenkki = a["maaranpaa"] == nyk["lahto"]
                ulos.append({**nyk, "t1": a["t1"], "paluu": a["maaranpaa"], "ylaraja_km": round(nyk["km"] / 2, 1) if lenkki else nyk["km"]})
            nyk = None
    return ulos


KOHDE_MAX = 80
PAIVIA_MAX = 31


def vastaus_tietue(matka, nyt, tyomatka, kohde=None, ateriat=0, etaisyys=None):
    """Käyttäjän vastaus yhteen matkaan. ValueError, jos muoto ei kelpaa.
    🔴 «Ei ollut työmatka» -vastaukseen ei tallenneta kohdetta, aterioita eikä etäisyyttä."""
    if not isinstance(tyomatka, bool):
        raise ValueError("vastaus_ei_kelpaa")
    r = {"laji": "paivaraha", "matka": str(matka), "tyomatka": tyomatka, "aika": int(nyt)}
    if not tyomatka:
        return r
    lista = ateriat if isinstance(ateriat, (list, tuple)) else [ateriat]
    if len(lista) > PAIVIA_MAX or any(isinstance(x, bool) or not isinstance(x, int) or not 0 <= x <= 2 for x in lista):
        raise ValueError("vastaus_ei_kelpaa")
    if etaisyys is not None and not isinstance(etaisyys, bool):
        raise ValueError("vastaus_ei_kelpaa")
    r.update(kohde=" ".join(str(kohde or "").split())[:KOHDE_MAX] or None, ateriat=list(lista), etaisyys=etaisyys)
    return r


def kuun_paivarahat(ajot, vastaukset, koti, tyopaikka=None):
    """Kuukauden ajot (ajokirja.kuun_vastaus → "ajot") ja käyttäjän vastaukset {matkan tunnus: vastaus_tietue} → työmatkaehdokkaat ehdotuksineen.
    Matkan tunnus on sen ensimmäisen ajon tunnus. `yhteensa_eur` laskee vain matkat, jotka käyttäjä on itse vahvistanut työmatkoiksi ja joilla on euromäärä.
    `paikat`: kuukauden ajojen tallennetut paikat, joista käyttäjä voi valita varsinaisen työpaikan (ei omien ajojen paikkoja: niitä ei ole)."""
    ulos, summa = [], 0.0
    for m in matkat(ajot, koti, tyopaikka):
        tunnus = m["ajot"][0]
        v = vastaukset.get(tunnus)
        if v and v["tyomatka"] is False:
            e = {"tila": "ei", "syy": "ei_tyomatka", "paivat": [], "eur": 0.0, "kesto_s": int(m["t1"] - m["t0"])}
        else:
            e = ehdotus(m["t0"], m["t1"], m["ylaraja_km"], ateriat=(v or {}).get("ateriat") or 0, etaisyys_vahvistettu=(v or {}).get("etaisyys"))
        if v and v["tyomatka"] and e["tila"] == "ehdotus" and e["eur"] is not None:
            summa += e["eur"]
        ulos.append({"id": tunnus, "t0": m["t0"], "t1": m["t1"], "km": m["km"], "ylaraja_km": m["ylaraja_km"], "lahto": m["lahto"], "paluu": m["paluu"], "ajoja": len(m["ajot"]),
                     "ehdotus": e, "vastaus": {k: v.get(k) for k in ("tyomatka", "kohde", "ateriat", "etaisyys", "aika")} if v else None})
    paikat = sorted({p for a in ajot for p in (a.get("lahto"), a.get("maaranpaa")) if p and p != koti})
    return {"matkat": ulos, "yhteensa_eur": round(summa, 2), "koti": koti, "tyopaikka": tyopaikka, "paikat": paikat}
