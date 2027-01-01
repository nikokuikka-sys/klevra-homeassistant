"""📒 LATAUSKIRJA: laturin mittarin varttikirja kotona (HALLINTA 142, varattu; numeroa ei nosteta tässä).

[Niko 1.1.2027 klo 11.20: «kotiin kerätään kaikki tieto sähköauton latauksista … tuntikohtainen pörssisähkön hinta ja siirto eriteltynä»]
Suunnitelma: klevra-home docs/suunnitelmat/sahkoauto-0101/raportti-suunnitelma.md, verottaja: verottaja.md samassa kansiossa.

Periaatteet (jokaiselle on testi, tests/test_latauskirja.py):
  · ENERGIA ON MITTARIN LUKEMIEN EROTUS. Ei tehosta integroitua, ei auton arviota.
  · VARTTI ON PERUSYKSIKKÖ. Vartti kuuluu sille kuulle, jona se alkoi Suomen ajassa: kuun vaihteen yli jatkuva lataus jakautuu itsestään.
  · LISÄÄVÄ KIRJA. Tietueita vain lisätään (rivi kuukauden tiedostoon). Korjaus, hinnan täydennys ja lukitus ovat uusia tietueita.
  · HINTA JÄÄDYTETÄÄN. Ensimmäinen vartille kirjattu hinta jää voimaan; sopimuksen muutos ei muuta vanhoja vartteja.
  · PUUTTUVA EI OLE NOLLA. Pitkän lukemavälin energia tiedetään, mutta jakoa vartteihin ei: tietue «aukko», ei hintaa, ei arvausta.
    Mittarin nollaus tai hyppy ei ole energiaa: tietue «nollaus».
Tämä tiedosto on puhdas: ei Home Assistantia, ei levyä, ei kelloa. HA-kerros on latauskirja_ha.py.

Tietueet (JSON-rivi, `laji`):
  vartti  {t, m, kwh, la, ll, tark: mitattu|jaettu|tunti, h: hinta|None}      t = vartin alku (epoch s), m = mittarin tunnus
  aukko   {t, t2, m, kwh, la, ll}                                             energia välillä t..t2 ilman varttijakoa
  nollaus {t, m, la, ll}                                                      mittari pieneni tai hyppäsi
  hinta   {t, m, h, korvaa?, syy?, aika?}                                     hinta vartille, jolla sitä ei vielä ollut; `korvaa` = sopimuksen osat korjattu, pörssi ennallaan
  hintaero {t, m, kirjattu, korjattu, aika}                                   hintalähde korjasi pörssihintaa kirjauksen jälkeen: näkyy raportissa, ei muuta hintaa
  palautus {t, m, a, b, asti, aika}                                           HA:n tuntitilastot luettu: mittaus kattaa välin a..b
  tuonti  {t, m, valit: [[alku, tunteja]], lahde, aika}                       tunnit Shellyn omasta tilastosta (myös nollatunnit ovat mitattuja)
  korjaus {t, m, kentta, ennen, jalkeen, syy, aika}                           esim. ajoneuvo vartille tai lataukselle
  lukko   {kuukausi, versio, tarkiste, aika, puuttuu_tunteja}
hinta = {porssi, marg, siirto, vero, alv, vyohyke: paiva|yo|yleis, lahde, kirjattu}   snt/kWh sis. alv
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

HELSINKI = ZoneInfo("Europe/Helsinki")
VARTTI_S = 900
#: Pisin lukemaväli, jonka energia jaetaan vartteihin ajan suhteessa. Pidempi väli on aukko (HA tai mittari oli poissa).
VALI_MAX_S = 2 * VARTTI_S
#: Pienin energia, joka kirjataan (mittarin kohina ja valmiuskulutus eivät tee rivejä).
KWH_MIN = 0.001
#: Suurin teho, jonka laturi voi antaa (kW). Sen ylittävä lukeman muutos on mittarin hyppy, ei latausta.
TEHO_MAX_KW = 50.0
#: Mittarin pieni lasku (pyöristys, uudelleenlähetys) on heilahdus, ei nollaus: ei energiaa, ja muistiin jää suurempi lukema.
HEILAHDUS_KWH = 0.05
DESIMAALIT = 4
#: Näin pieni ero kirjatun ja hintalähteen nykyisen hinnan välillä on pyöristystä (snt/kWh).
HINTAERO_SNT = 0.005


def _p(x, d=DESIMAALIT):
    return round(float(x), d)


def vartin_alku(t: float) -> int:
    return int(t // VARTTI_S) * VARTTI_S


def kuukausi(t: float) -> str:
    """Hetken kuukausi Suomen ajassa: '2027-01'. Kesä- ja talviaika huomioidaan."""
    d = datetime.fromtimestamp(t, HELSINKI)
    return f"{d.year:04d}-{d.month:02d}"


def kuun_rajat(kk: str):
    """Kuukauden alku ja loppu (epoch s) Suomen ajassa. ValueError, jos muoto ei kelpaa."""
    v, k = (int(x) for x in kk.split("-"))
    if not (2000 <= v <= 2100 and 1 <= k <= 12) or len(kk) != 7:
        raise ValueError("kuukausi_ei_kelpaa")
    alku = datetime(v, k, 1, tzinfo=HELSINKI)
    loppu = datetime(v + (k == 12), 1 if k == 12 else k + 1, 1, tzinfo=HELSINKI)
    return int(alku.timestamp()), int(loppu.timestamp())


def kwh_yksikosta(arvo, yksikko):
    """Mittarin lukema kWh:na tai None (tuntematon yksikkö tai ei luku). Puuttuva ei ole nolla."""
    k = {"kwh": 1.0, "wh": 0.001, "mwh": 1000.0}.get(str(yksikko or "").strip().lower())
    try:
        v = float(arvo)
    except (TypeError, ValueError):
        return None
    if k is None or v != v or v in (float("inf"), float("-inf")) or v < 0:
        return None
    return v * k


# ── Hinta ──────────────────────────────────────────────────────────────────────────────────────────────────────────

def siirto_vyohyke(t: float, sopimus: dict) -> str:
    """'yleis', jos sopimuksessa ei ole yösiirtoa; muuten 'paiva' tai 'yo' Suomen kellonajan mukaan (oletus yö 22–7)."""
    if not sopimus or sopimus.get("siirto_yo") is None:
        return "yleis"
    h = datetime.fromtimestamp(t, HELSINKI).hour
    a, b = int(sopimus.get("yo_alku", 22)), int(sopimus.get("yo_loppu", 7))
    yo = (h >= a or h < b) if a > b else (a <= h < b)
    return "yo" if yo else "paiva"


def voimassa(t: float, sopimus: dict):
    """Hetkellä t voimassa ollut sopimus tai None. `alkaen` = nykyisen sopimuksen alku: sitä vanhempi aika tarvitsee käyttäjän vahvistaman jakson
    (`jaksot`: [{alku, loppu, …}]). Nykyistä marginaalia, siirtoa tai veroa ei käytetä vanhaan kuuhun."""
    if not sopimus or sopimus.get("alkaen") is None or t >= sopimus["alkaen"]:
        return sopimus
    return next((j for j in sopimus.get("jaksot") or [] if j["alku"] <= t < j["loppu"]), None)


def hinta_vartille(t: float, hinnat: dict, sopimus: dict, kirjattu: float, tunti: bool = False):
    """Vartin hinnan osat tai None. `hinnat` = {vartin alku (epoch s): pörssi snt/kWh sis. alv}. `tunti` = rivi on tunnin tarkkuudella
    (tilastoista palautettu) tai sopimus laskutetaan tunneittain: silloin hinta on tunnin varttien keskiarvo.
    Kiinteä sopimus ei tarvitse pörssihintaa. Jos marginaali, siirto tai vero puuttuu sopimuksesta, hintaa ei kirjata: puuttuva ei ole nolla."""
    s = voimassa(t, sopimus) or {}
    tarpeen = ("marg", "siirto", "vero")
    if any(s.get(k) is None for k in tarpeen):
        return None
    if s.get("moodi") == "kiintea":
        porssi, lahde = s.get("kiintea"), "kiintea"
        if porssi is None:
            return None
    else:
        v = vartin_alku(t)
        if tunti or s.get("laskutus") == "tunti":   # tunnin hinta = tunnin neljän vartin keskiarvo; jos yksikin puuttuu, hintaa ei ole
            osat = [(hinnat or {}).get(v - v % 3600 + i * VARTTI_S) for i in range(4)]
            porssi = None if any(x is None for x in osat) else sum(osat) / 4
        else:
            porssi = (hinnat or {}).get(v)
        if porssi is None:
            return None
        lahde = s.get("hintalahde") or "aula"
    vy = siirto_vyohyke(t, s)
    siirto = s.get("siirto_yo") if vy == "yo" else s.get("siirto")
    return {"porssi": _p(porssi), "marg": _p(0 if s.get("moodi") == "kiintea" and s.get("marg_sisaltyy") else s["marg"]), "siirto": _p(siirto), "vero": _p(s["vero"]),
            "alv": s.get("alv", 25.5), "vyohyke": vy, "lahde": lahde, "kirjattu": int(kirjattu)}


# ── Lukemasta tietueiksi ───────────────────────────────────────────────────────────────────────────────────────────

def lukemasta(viime, t: float, lukema: float, tunnus: str):
    """Yksi mittarin lukema → (uusi muisti, tietueet). `viime` = {"t", "lukema"} tai None (ensimmäinen lukema: vain muistiin).
    Tietueet ovat varttiosia {laji: 'osa', t, m, kwh, la, ll} tai aukko/nollaus. Osat summataan vartiksi `Kertyma`ssa."""
    # `t` = hetki, johon asti mittari on luettu (myös lepolukema); `tm` = hetki, jona lukema viimeksi muuttui.
    uusi = {"t": float(t), "tm": float(t), "lukema": float(lukema)}
    if not viime or viime.get("lukema") is None or t <= viime["t"]:
        return (uusi if not viime or t > viime.get("t", 0) else viime), []
    d, a, b = lukema - viime["lukema"], viime["t"], float(t)
    tm = viime.get("tm", viime["t"])
    if -HEILAHDUS_KWH <= d < -KWH_MIN:
        return {"t": float(t), "tm": tm, "lukema": viime["lukema"]}, []
    if d < -KWH_MIN:
        return uusi, [{"laji": "nollaus", "t": int(a), "m": tunnus, "la": _p(viime["lukema"]), "ll": _p(lukema)}]
    if d < KWH_MIN:
        return {**uusi, "tm": tm}, []
    # Hyppy verrataan aikaan, jona lukema viimeksi muuttui: mittari raportoi portaittain, ja lepolukema on voinut siirtää `t`:n juuri ennen porrasta.
    if d > TEHO_MAX_KW * (b - tm) / 3600 + 0.5:
        return uusi, [{"laji": "nollaus", "t": int(a), "m": tunnus, "la": _p(viime["lukema"]), "ll": _p(lukema), "hyppy": True}]
    if b - a > VALI_MAX_S:
        return uusi, [{"laji": "aukko", "t": int(a), "t2": int(b), "m": tunnus, "kwh": _p(d), "la": _p(viime["lukema"]), "ll": _p(lukema)}]
    osat, x, la, summa = [], a, viime["lukema"], 0.0
    while x < b:
        raja = min(vartin_alku(x) + VARTTI_S, b)
        kwh = d * (raja - x) / (b - a)
        osat.append({"laji": "osa", "t": vartin_alku(x), "m": tunnus, "kwh": kwh, "la": la, "ll": la + kwh, "jaettu": raja < b or x > a})
        la, summa, x = la + kwh, summa + kwh, raja
    osat[-1]["kwh"] += d - summa   # pyöristysero viimeiseen: osien summa = lukemien erotus
    osat[-1]["ll"] = lukema
    return uusi, osat


class Kertyma:
    """Keskeneräiset vartit mittaria kohden. `lisaa(osa)` palauttaa valmistuneet vartti-tietueet (kun osa kuuluu jo myöhempään varttiin);
    `valmiit(nyt)` palauttaa vartit, jotka ovat päättyneet. Tila on tavallinen dict (tallennettavissa)."""

    def __init__(self, tila=None):
        self.tila = dict(tila or {})   # m → {t, kwh, la, ll, jaettu}

    def lisaa(self, osa):
        m, ulos = osa["m"], []
        k = self.tila.get(m)
        if k and k["t"] != osa["t"]:
            ulos.append(self._vartti(m, k))
            k = None
        if not k:
            k = {"t": osa["t"], "kwh": 0.0, "la": osa["la"], "ll": osa["ll"], "jaettu": False}
        k["kwh"] += osa["kwh"]
        k["ll"] = osa["ll"]
        k["jaettu"] = k["jaettu"] or bool(osa.get("jaettu"))
        self.tila[m] = k
        return ulos

    def valmiit(self, luettu):
        """Sulje vartit, joiden loppuun asti mittari on jo luettu. `luettu` = {mittari: viimeisen lukeman aika}.
        🔴 Ei kellon mukaan: vartin rajan ylittävän lukemavälin energia jaetaan vasta, kun seuraava lukema tulee. Jos vartti suljettaisiin
        kellosta, sen loppuosa kirjautuisi toiseksi tietueeksi samalle vartille ja putoaisi pois (katselmus 1.1.2027: 3,5–27 % energiasta)."""
        ulos = []
        for m in list(self.tila):
            if self.tila[m]["t"] + VARTTI_S <= (luettu or {}).get(m, 0):
                ulos.append(self._vartti(m, self.tila.pop(m)))
        return ulos

    @staticmethod
    def _vartti(m, k):
        return {"laji": "vartti", "t": int(k["t"]), "m": m, "kwh": _p(k["kwh"]), "la": _p(k["la"]), "ll": _p(k["ll"]),
                "tark": "jaettu" if k["jaettu"] else "mitattu", "h": None}


# ── Kuukauden kokoaminen tietueista ────────────────────────────────────────────────────────────────────────────────

def kokoa(tietueet):
    """Kuukauden tietueet (kirjausjärjestyksessä) → {vartit: [...], aukot: [...], nollaukset: [...], korjaukset: [...], lukot: [...]}.
    Hinta: vartin oma tai ensimmäinen hinta-tietue (jäädytetty; myöhemmät eivät muuta). Sama vartti kahdesti: ensimmäinen jää (ei kaksoislaskentaa);
    kirjaus ei tuota samaa varttia kahdesti, koska vartti suljetaan vasta, kun mittari on luettu sen loppuun asti (Kertyma.valmiit).
    Korjaus lisää vartille kentän (esim. ajoneuvo) ja jää näkyviin listaan; alkuperäistä tietuetta ei muuteta."""
    vartit, aukot, nollaukset, korjaukset, lukot = {}, [], [], [], []
    erot, luettu, hintakorjaukset = {}, [], {}
    for r in tietueet or []:
        laji = r.get("laji")
        if laji == "vartti":
            avain = (r["m"], r["t"])
            if avain not in vartit:
                vartit[avain] = dict(r)
        elif laji == "hinta":
            v = vartit.get((r["m"], r["t"]))
            if v is not None and r.get("h") and (v.get("h") is None or r.get("korvaa")):
                v["h"] = r["h"]
                if r.get("korvaa"):
                    hintakorjaukset[(r["m"], r.get("aika"))] = {"laji": "korjaus", "t": r["t"], "m": r["m"], "kentta": "hinta", "syy": r.get("syy"), "aika": r.get("aika")}
        elif laji == "hintaero":
            erot[(r["m"], r["t"])] = dict(r)
        elif laji in ("palautus", "tuonti"):
            luettu.append(dict(r))
        elif laji == "aukko":
            if not any(a["m"] == r["m"] and a["t"] == r["t"] for a in aukot):
                aukot.append(dict(r))
        elif laji == "nollaus":
            nollaukset.append(dict(r))
        elif laji == "korjaus":
            korjaukset.append(dict(r))
            v = vartit.get((r.get("m"), r.get("t")))
            if v is not None and r.get("kentta") in ("ajoneuvo", "maksaja"):
                v[r["kentta"]] = r.get("jalkeen")
        elif laji == "lukko":
            lukot.append(dict(r))
    return {"vartit": sorted(vartit.values(), key=lambda v: (v["t"], v["m"])), "aukot": sorted(aukot, key=lambda a: a["t"]),
            "nollaukset": nollaukset, "korjaukset": korjaukset + list(hintakorjaukset.values()), "lukot": lukot, "luettu": luettu,
            "hintaerot": [e for (m, t), e in sorted(erot.items(), key=lambda x: (x[0][1], x[0][0]))
                          if (m, t) in vartit and vartit[(m, t)].get("h") and abs(e["korjattu"] - vartit[(m, t)]["h"]["porssi"]) > HINTAERO_SNT]}


def eurot(v):
    """Vartin eurot osittain (4 desimaalia) tai None, jos hintaa ei ole."""
    h = v.get("h")
    if not h:
        return None
    o = {k: _p(v["kwh"] * h[k] / 100) for k in ("porssi", "marg", "siirto", "vero")}
    o["yht"] = _p(sum(o.values()))
    return o


def tarkiste(koottu, mittarit=None) -> str:
    """Kuukauden tarkiste: muuttuu, jos yksikin vartin energia, hinta, ajoneuvo tai aukko muuttuu. `mittarit` rajaa (esim. raporttiin valitut)."""
    ok = (lambda m: mittarit is None or m in mittarit)
    runko = [[v["m"], v["t"], v["kwh"], v.get("h") and [v["h"][k] for k in ("porssi", "marg", "siirto", "vero")], v.get("ajoneuvo"), v.get("tark")]
             for v in koottu["vartit"] if ok(v["m"])]
    runko += [["ero", e["m"], e["t"], e["korjattu"]] for e in koottu.get("hintaerot") or [] if ok(e["m"])]
    runko += [["aukko", a["m"], a["t"], a["t2"], a["kwh"]] for a in koottu["aukot"] if ok(a["m"])]
    return hashlib.sha256(json.dumps(runko, sort_keys=True, separators=(",", ":")).encode()).hexdigest()[:16]


def puuttuvat_tunnit(koottu, mittarit=None) -> int:
    """Montako tuntia on ilman varttijakoa (aukot) tai hintaa. Kuukausi on «alustava», kunnes tämä on nolla."""
    ok = (lambda m: mittarit is None or m in mittarit)
    tunnit = set()
    for a in koottu["aukot"]:
        if ok(a["m"]):
            x = a["t"] - a["t"] % 3600
            while x < a["t2"]:
                tunnit.add((a["m"], x))
                x += 3600
    for v in koottu["vartit"]:
        if ok(v["m"]) and not v.get("h"):
            tunnit.add((v["m"], v["t"] - v["t"] % 3600))
    return len(tunnit)


def lukitse(koottu, kk: str, nyt: float, kuu_paattynyt: bool):
    """Uusi lukko-tietue tai None. Lukitaan, kun kuukausi on päättynyt eikä tunteja puutu, ja tarkiste eroaa viimeisestä lukosta
    (muutos lukituksen jälkeen = uusi versio). Alustavaa kuukautta ei lukita: se täydentyy ja lukitaan, kun tiedot ovat tulleet."""
    if not kuu_paattynyt or puuttuvat_tunnit(koottu):
        return None
    t = tarkiste(koottu)
    viime = koottu["lukot"][-1] if koottu["lukot"] else None
    if viime and viime.get("tarkiste") == t:
        return None
    return {"laji": "lukko", "kuukausi": kk, "versio": (viime["versio"] + 1) if viime else 1, "tarkiste": t, "aika": int(nyt), "puuttuu_tunteja": 0}


def kattavuus(koottu, kk: str, nyt: float, tunnukset, liitetty=None, historia=()):
    """Montako kuukauden tuntia laturin mittari on ollut luettavissa. `liitetty` = {mittari: hetki, josta kirja on seurannut sitä}.
    Mittarin lukema kertyy, joten katko kahden lukeman välissä ei hävitä energiaa: se näkyy aukkona, jos mittari on edennyt. Siksi mitattu on
    yhtenäinen väli ensimmäisestä lukemasta eteenpäin. Ennen sitä ei tiedetä mitään, eikä sitä arvioida.
    Usean mittarin kodissa ratkaisee huonoin. `historia` = saman laturin aiempi mittari, jota ei ole Home Assistantissa (Shellyn pilvi): sen tunnit
    täydentävät nykyistä mittaria. → {tila: mitattu|osittain|ei_mittausta, tunteja, mitattu_tunteja, alkaa} tai None, jos mittareita ei ole."""
    alku, loppu = kuun_rajat(kk)
    asti = min(loppu, int(nyt) - int(nyt) % 3600)
    tunnit = range(alku, asti, 3600)
    if not tunnukset or not len(tunnit):
        return None
    def katettu(m):
        ok = set()
        if (liitetty or {}).get(m) is not None:
            a = int(liitetty[m]) - int(liitetty[m]) % 3600
            ok |= {t for t in tunnit if t >= a}
        for r in koottu.get("luettu") or []:
            if r["m"] != m:
                continue
            if r["laji"] == "palautus" and r.get("a") is not None:
                ok |= {t for t in tunnit if r["a"] <= t < r["b"]}
            for a, n in r.get("valit") or []:
                ok |= {t for t in range(a, a + n * 3600, 3600) if alku <= t < asti}
        return ok | {v["t"] - v["t"] % 3600 for v in koottu["vartit"] if v["m"] == m and alku <= v["t"] < asti}

    aiemmat = set().union(*(katettu(m) for m in tunnukset if m in historia))
    joukot = [katettu(m) | aiemmat for m in tunnukset if m not in historia] or [aiemmat]
    huonoin = None
    for ok in joukot:
        k = {"tila": "ei_mittausta" if not ok else "mitattu" if len(ok) >= len(tunnit) else "osittain", "tunteja": len(tunnit), "mitattu_tunteja": len(ok),
             "alkaa": min(ok) if ok else None}
        if huonoin is None or k["mitattu_tunteja"] < huonoin["mitattu_tunteja"]:
            huonoin = k
    return huonoin


def valeiksi(tunnit):
    """[tunnin alku, …] → [[alku, lukumäärä], …]."""
    ulos = []
    for t in sorted(set(tunnit)):
        if ulos and t == ulos[-1][0] + ulos[-1][1] * 3600:
            ulos[-1][1] += 1
        else:
            ulos.append([t, 1])
    return ulos


def tuontitietueet(koottu, kk: str, nyt: float, tunnus: str, tunnit, lahde: str, liitetty=None, muut=()):
    """Shellyn omat tunnit [[tunnin alku, kWh]] → (tietueet, {tuotu, ohitettu}). Vain tunnit, joilta ei ole mitään: ei riviä, ei aukkoa eikä kirjan
    tai HA:n tilaston kattamaa aikaa. Samaa energiaa ei voi tulla kahdesti. Nollatunti on mitattu tunti ilman riviä.
    `muut` = saman paikan muut mittarit: niiden jo mittaamaa tuntia ei tuoda toisesta mittarista."""
    omat = {tunnus, *muut}
    alku, loppu = kuun_rajat(kk)
    varattu = {v["t"] - v["t"] % 3600 for v in koottu["vartit"] if v["m"] in omat}
    for a in koottu["aukot"]:
        if a["m"] in omat:
            varattu |= set(range(a["t"] - a["t"] % 3600, int(a["t2"]), 3600))
    for r in koottu.get("luettu") or []:
        if r["m"] in omat:
            if r["laji"] == "palautus" and r.get("a") is not None:
                varattu |= set(range(r["a"], r["b"], 3600))
            for a, n in r.get("valit") or []:
                varattu |= set(range(a, a + n * 3600, 3600))
    raja = min((liitetty[m] for m in omat if (liitetty or {}).get(m) is not None), default=None)
    uudet = {t: kwh for t, kwh in tunnit if alku <= t < loppu and t + 3600 <= nyt and t not in varattu and (raja is None or t + 3600 <= raja)}
    if not uudet:
        return [], {"tuotu": 0, "ohitettu": len(tunnit), "kwh": 0}
    ulos = [{"laji": "vartti", "t": t, "m": tunnus, "kwh": _p(k), "la": None, "ll": None, "tark": "tunti", "h": None, "lahde": "tuotu", "tuonti": lahde}
            for t, k in sorted(uudet.items()) if k >= KWH_MIN]
    ulos.append({"laji": "tuonti", "t": alku, "m": tunnus, "kuukausi": kk, "valit": valeiksi(uudet), "lahde": lahde, "aika": int(nyt)})
    return ulos, {"tuotu": len(uudet), "ohitettu": len(tunnit) - len(uudet), "kwh": _p(sum(uudet.values()))}


def hintaerot(koottu, toimitus: dict, nyt: float):
    """Hintalähteen korjaukset: kirjattu pörssihinta eroaa nyt toimitetusta. `toimitus` = {vartin alku: snt}. Kirjattu hinta ei muutu; uusi ero on tietue."""
    ennen = {(e["m"], e["t"]): e["korjattu"] for e in koottu.get("hintaerot") or []}
    ulos = []
    for v in koottu["vartit"]:
        h = v.get("h")
        if not h or h.get("lahde") != "aula":
            continue
        osat = [toimitus.get(v["t"] + i * VARTTI_S) for i in range(4 if v.get("tark") == "tunti" else 1)]
        if any(x is None for x in osat):
            continue
        uusi = _p(sum(osat) / len(osat))
        if abs(uusi - ennen.get((v["m"], v["t"]), h["porssi"])) > HINTAERO_SNT:
            ulos.append({"laji": "hintaero", "t": v["t"], "m": v["m"], "kirjattu": h["porssi"], "korjattu": uusi, "aika": int(nyt)})
    return ulos


def hinnoittele_uudelleen(koottu, sopimus, nyt: float, syy: str):
    """Käyttäjä korjasi sopimuksen: marginaali, siirto ja vero uudelleen, pörssihinta ennallaan (jäädytetty). Vain muuttuneet rivit; korjaus jää näkyviin.
    `sopimus` = funktio mittarin tunnuksesta sopimukseen."""
    ulos = []
    for v in koottu["vartit"]:
        h = v.get("h")
        if not h:
            continue
        oma = sopimus(v["m"])
        s = voimassa(v["t"], oma)
        if s is None or (s.get("moodi") == "kiintea") != (h.get("lahde") == "kiintea"):
            continue
        # kirjattu pörssihinta on jo vartin tai tunnin hinta: annetaan se jokaiselle tunnin vartille, jotta laskentatapa ei muuta sitä
        t0 = v["t"] - v["t"] % 3600
        uusi = hinta_vartille(v["t"], {t0 + i * VARTTI_S: h["porssi"] for i in range(4)}, oma, nyt, tunti=v.get("tark") == "tunti")
        if uusi and any(uusi[k] != h[k] for k in ("porssi", "marg", "siirto", "vero", "alv")):
            ulos.append({"laji": "hinta", "t": v["t"], "m": v["m"], "h": uusi, "korvaa": True, "syy": syy, "aika": int(nyt)})
    return ulos


def kuun_vastaus(tietueet, kk: str, nyt: float, mittarit=None, nimet=None, liitetty=None, historia=()):
    """Hallinnan vastaus `latauskirja_kuu`: kuukauden vartit, aukot ja tila. `mittarit` (lista tunnuksia) rajaa: pois jätetystä mittarista
    ei palauteta mitään (ei vartteja, aukkoja, korjauksia eikä nimeä). None = kaikki."""
    alku, loppu = kuun_rajat(kk)
    k = kokoa(tietueet)
    sallitut = None if mittarit is None else set(mittarit)
    ok = (lambda m: sallitut is None or m in sallitut)
    vartit = [{**v, "eur": eurot(v)} for v in k["vartit"] if ok(v["m"]) and alku <= v["t"] < loppu]
    aukot = [a for a in k["aukot"] if ok(a["m"])]
    rajattu = {**k, "vartit": [v for v in k["vartit"] if ok(v["m"])], "aukot": aukot}
    lukko = k["lukot"][-1] if k["lukot"] else None
    puuttuu = puuttuvat_tunnit(rajattu)
    paattynyt = nyt >= loppu
    return {
        "kuukausi": kk, "alku": alku, "loppu": loppu, "lahde": "kirja",
        "mittarit": sorted({v["m"] for v in vartit} | {a["m"] for a in aukot}),
        "nimet": {m: n for m, n in (nimet or {}).items() if ok(m)},
        "vartit": vartit, "aukot": aukot, "hintaerot": [{"t": e["t"], "m": e["m"], "kirjattu": e["kirjattu"], "korjattu": e["korjattu"]} for e in k["hintaerot"] if ok(e["m"])],
        "kattavuus": kattavuus(k, kk, nyt, [m for m in (nimet or {}) if ok(m)], liitetty, historia),
        "nollaukset": [n for n in k["nollaukset"] if ok(n["m"])],
        "korjaukset": [c for c in k["korjaukset"] if ok(c.get("m"))],
        "kwh": _p(sum(v["kwh"] for v in vartit)), "puuttuu_kwh": _p(sum(a["kwh"] for a in aukot)), "puuttuu_tunteja": puuttuu,
        "tila": "kesken" if not paattynyt else ("alustava" if puuttuu else "valmis"),
        "lukittu": bool(lukko) and sallitut is None and lukko["tarkiste"] == tarkiste(k),
        "versio": lukko["versio"] if lukko else None,
        "tarkiste": tarkiste(rajattu),
    }


def tilaston_vali(pisteet, kk: str, ennen=None):
    """Tuntitilaston kattama väli kuukaudesta (a, b) tai (None, None): ensimmäisestä luetusta tunnista viimeisen loppuun."""
    alku, loppu = kuun_rajat(kk)
    ajat = [int(p["t"]) - int(p["t"]) % 3600 for p in pisteet or [] if p.get("t") is not None and p.get("muutos") is not None]
    ajat = [t for t in ajat if alku <= t < (loppu if ennen is None else min(loppu, int(ennen)))]
    return (min(ajat), max(ajat) + 3600) if ajat else (None, None)


def tunneista(pisteet, tunnus: str, kk: str, ennen=None):
    """Palautus HA:n tuntitilastoista (mikä tahansa kuukausi siitä alkaen, kun mittari liitettiin): [{t (epoch s, tunnin alku), muutos (kWh) | None}]
    → vartti-tietueet tunnin tarkkuudella (`tark: 'tunti'`, t = tunnin alku). Nolla-tunnit jäävät pois.
    🔴 Jos tunteja puuttuu välistä ja mittari on edennyt, seuraavan tunnin muutos sisältää koko katkon energian: se on aukko, ei yhden tunnin lataus.
    Negatiivinen tai mahdoton muutos on nollaus, ei energiaa. Tunti kuuluu kuulle Suomen ajan mukaan."""
    alku, loppu = kuun_rajat(kk)
    if ennen is not None:   # kirjassa on jo rivejä: palautetaan vain tunnit, jotka päättyvät ennen kirjan ensimmäistä riviä (ei päällekkäin, ei tuplia)
        loppu = min(loppu, int(ennen) - int(ennen) % 3600)
    ulos, edellinen = [], None
    for p in sorted(pisteet or [], key=lambda x: x.get("t") or 0):
        t, d = p.get("t"), p.get("muutos")
        if t is None or t >= loppu:
            continue
        t = int(t) - int(t) % 3600
        katko, vanha = edellinen is not None and t > edellinen + 3600, edellinen
        edellinen = t
        if t < alku:
            continue
        if d is None or d < -KWH_MIN or d > (TEHO_MAX_KW + 0.5) * (1 if not katko else (t - vanha) / 3600):
            ulos.append({"laji": "nollaus", "t": t, "m": tunnus, "la": None, "ll": None, "tilasto": True})
        elif d >= KWH_MIN and katko:
            ulos.append({"laji": "aukko", "t": max(alku, vanha + 3600), "t2": t + 3600, "m": tunnus, "kwh": _p(d), "la": None, "ll": None, "tilasto": True})
        elif d >= KWH_MIN:
            ulos.append({"laji": "vartti", "t": t, "m": tunnus, "kwh": _p(d), "la": None, "ll": None, "tark": "tunti", "h": None})
    return ulos
