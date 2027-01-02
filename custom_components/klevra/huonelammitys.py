"""🌡️ HUONELÄMMITYS, VAIHE 1: näyttö, palaute ja ehdotukset. EI OHJAA MITÄÄN (Niko 1.1.2027).

[Niko 1.1.2027 klo 11.05: ohjaus ja laskenta aina Home Assistantissa paikallisesti, ei pilven eikä palvelimen varassa; data ensisijaisesti kotiin.]
Suunnitelma: klevra-home `docs/suunnitelmat/huonelammitys-0101/suunnitelma.md`. Rajapinta: laskuhelposti `docs/suunnitelmat/huonelammitys-rajapinta.md`.

Tämä tiedosto on puhdasta laskentaa ilman HA-riippuvuutta: huoneen kuumat ja kylmät tunnit tilaston tuntipisteistä, palautteesta oppiva tavoite,
lämmitystavan tunnistus, ehdotukset kiinteässä järjestyksessä ja koko näkymän kokoaminen. HA-kääre (tilaston luku, tallennus, HALLINTA) on erillinen.

🔴 Säännöt:
  · `ohjaus_kaytossa` on aina False. Tässä tiedostossa ei ole yhtään komentoa releelle, termostaatille, pumpulle eikä ilmanvaihdolle.
    Ehdotettu tavoite on LUKU NÄYTÖLLE: sitä ei kirjoiteta laitteelle ennen vaihetta 2 ja omistajan lupaa.
  · Puuttuva ei ole nolla: tunti ilman pistettä ei ole mukana yhdessäkään luvussa. Lattiapintaa ja lämmitystapaa ei arvata nimestä.
  · Laatta ja kivi: piiriä ei rajoiteta koskaan. Tuntematon pinta kohdellaan kuin laatta.
  · Palaute: askel 0,5 °C, puolittuu suunnan vaihtuessa (vähintään 0,25), enintään 0,5 °C vuorokaudessa, sama huone enintään kerran 6 tunnissa
    (hidas lattia: toistuva painaminen ei kiihdytä), «sopiva» puolittaa askeleen, yli 30 vrk vanha palaute ei vaikuta, rajat 18–25 °C.
  · Palaute verrataan lämpöön PAINALLUSHETKELLÄ: «kuuma» 22,6 asteessa siirtää tavoitteen enintään arvoon 22,6 − askel.
"""
from __future__ import annotations

OHJAUS_KAYTOSSA = False
LATTIAT = ("laatta", "vinyylikorkki", "puu", "muu")
EI_RAJOITUSTA = ("laatta", None)          # laatta ja tuntematon pinta: piiri aina auki
LAMMITYSTAVAT = ("vesikierto", "vesipatteri", "sahkolattia", "sahkopatteri")
PALAUTTEET = ("kylma", "sopiva", "kuuma", "lattia_kylma")
#: Huoneen käyttö (vaihe 2, huonetermostaatti.py): käyttäjän valinta. Rajoitus on mahdollinen vain kolmella ensimmäisellä; valitsematon = ei koskaan.
KAYTOT = ("makuuhuone", "tyohuone", "muu", "olohuone", "keittio", "kaytava", "eteinen", "markatila")
TAVOITE_MIN_C, TAVOITE_MAX_C, TAVOITE_OLETUS_C = 16.0, 26.0, 21.0
OPPIVA_MIN_C, OPPIVA_MAX_C = 18.0, 25.0
KUUMA_C, KYLMA_C = 1.5, 1.0               # tunti on kuuma, kun keskiarvo > tavoite + 1,5; kylmä, kun < tavoite − 1,0
JAKSO_VRK = 7
ASKEL_C, ASKEL_MIN_C, VRK_RAJA_C = 0.5, 0.25, 0.5
ODOTUS_S = 6 * 3600
VANHENEE_S = 30 * 86400
PALAUTE_VALI_S = 10 * 60                  # sama huone, laji ja antaja enintään kerran
PALAUTE_SAILYTYS_S = 400 * 86400
PALAUTTEITA_ENINTAAN = 2000
EHDOTUS = {"ilma_ero_c": 1.0, "ilma_tulo_c": 21.0, "osuus": 0.5, "ero_c": 1.5, "lattia_palautteita": 2}


def _luku(x):
    if isinstance(x, bool) or not isinstance(x, (int, float)) or x != x or x in (float("inf"), float("-inf")):
        return None
    return float(x)


def _pyor(x, n=1):
    return round(x + 0.0, n)


# ── huoneen asetus ──
def puhdista_huone(raaka) -> dict:
    """Käyttäjän syöte → {ok, arvot} tai {ok: False, syy}. Avain puuttuu = ei muuteta, None = poistetaan. Ei arvaa mitään."""
    r = raaka if isinstance(raaka, dict) else {}
    huone = r.get("huone")
    huone = huone.strip()[:80] if isinstance(huone, str) else ""
    if not huone:
        return {"ok": False, "syy": "huone_puuttuu"}
    a = {"huone": huone}
    if "lattia" in r:
        if r["lattia"] in (None, ""):
            a["lattia"] = None
        elif r["lattia"] in LATTIAT:
            a["lattia"] = r["lattia"]
        else:
            return {"ok": False, "syy": "lattia_virheellinen"}
    if "lammitystapa" in r:
        if r["lammitystapa"] in (None, ""):
            a["lammitystapa"] = None
        elif r["lammitystapa"] in LAMMITYSTAVAT:
            a["lammitystapa"] = r["lammitystapa"]
        else:
            return {"ok": False, "syy": "lammitystapa_virheellinen"}
    if "kaytto" in r:
        if r["kaytto"] in (None, ""):
            a["kaytto"] = None
        elif r["kaytto"] in KAYTOT:
            a["kaytto"] = r["kaytto"]
        else:
            return {"ok": False, "syy": "kaytto_virheellinen"}
    if "tavoite_c" in r:
        if r["tavoite_c"] in (None, ""):
            a["tavoite_c"] = None
        else:
            n = _luku(r["tavoite_c"])
            if n is None or n < TAVOITE_MIN_C or n > TAVOITE_MAX_C or (n * 2) != int(n * 2):
                return {"ok": False, "syy": "tavoite_rajan_ulkopuolella"}
            a["tavoite_c"] = n
    return {"ok": True, "arvot": a}


def saa_rajoittaa(lattia) -> bool:
    """Saako huoneen piiriä rajoittaa myöhemmässä vaiheessa. Laatta ja tuntematon pinta: ei koskaan."""
    return lattia in LATTIAT and lattia not in EI_RAJOITUSTA


# ── lämmitystavan tunnistus ──
def tunnista_lammitystapa(laitteet) -> dict:
    """Huoneen laitteista lämmitystapa tai None. `laitteet`: [{domain, avautuma, paristo, lattia_anturi, teho_w, lampopiiri}] (tosiasiat attribuuteista).
    Vain yksiselitteinen tapaus tunnistetaan: kaksi eri tapaa samassa huoneessa → None ja `ehdokkaat`, käyttäjä valitsee. Nimestä ei päätellä."""
    tavat = []
    for laite in laitteet or []:
        if not isinstance(laite, dict):
            continue
        if laite.get("lampopiiri") is True:
            tavat.append("vesikierto")
        elif laite.get("domain") == "climate":
            if laite.get("lattia_anturi") is True:
                tavat.append("sahkolattia")
            elif laite.get("avautuma") is True:
                tavat.append("vesipatteri")
            elif _luku(laite.get("teho_w")) is not None:
                tavat.append("sahkopatteri")
    eri = sorted(set(tavat))
    return {"lammitystapa": eri[0] if len(eri) == 1 else None, "ehdokkaat": eri}


# ── kuumat ja kylmät tunnit ──
def kestot(pisteet, tavoite) -> dict:
    """Tilaston tuntipisteet [{t, ka}] → {mitattu_h, kuuma_h, kylma_h}. Piste ilman keskiarvoa ei ole mukana missään luvussa."""
    mitattu = kuuma = kylma = 0
    for p in pisteet or []:
        ka = _luku(p.get("ka")) if isinstance(p, dict) else None
        if ka is None:
            continue
        mitattu += 1
        if ka > tavoite + KUUMA_C:
            kuuma += 1
        elif ka < tavoite - KYLMA_C:
            kylma += 1
    return {"mitattu_h": mitattu, "kuuma_h": kuuma, "kylma_h": kylma}


# ── palaute ──
def lisaa_palaute(lista, raaka, lampo_c, nyt, antaja="") -> dict:
    """Uusi palaute listaan (puhdas: palauttaa uuden listan). Sama huone, laji ja antaja enintään kerran 10 minuutissa.
    `lampo_c` = huoneen lämpö painallushetkellä tai None. Vanhat (> 400 vrk) putoavat pois. Ei ohjaa mitään."""
    r = raaka if isinstance(raaka, dict) else {}
    huone = r.get("huone")
    huone = huone.strip()[:80] if isinstance(huone, str) else ""
    if not huone:
        return {"ok": False, "syy": "huone_puuttuu"}
    laji = r.get("laji")
    if laji not in PALAUTTEET:
        return {"ok": False, "syy": "laji_virheellinen"}
    antaja = str(antaja or "")[:64]
    vanhat = [p for p in (lista or []) if isinstance(p, dict) and _luku(p.get("hetki")) is not None and nyt - p["hetki"] < PALAUTE_SAILYTYS_S]
    for p in vanhat:
        if p.get("huone") == huone and p.get("laji") == laji and p.get("antaja", "") == antaja and 0 <= nyt - p["hetki"] < PALAUTE_VALI_S:
            return {"ok": True, "jo": True, "lista": vanhat}
    uusi = {"huone": huone, "laji": laji, "lampo_c": _luku(lampo_c), "hetki": float(nyt), "antaja": antaja}
    return {"ok": True, "lista": (vanhat + [uusi])[-PALAUTTEITA_ENINTAAN:]}


def oppiva_tavoite(palautteet, alku_c, nyt) -> dict:
    """Huoneen palautteet aikajärjestyksessä → ehdotettu tavoite. Puhdas ja toistettava: sama lista antaa aina saman tuloksen.
    `lattia_kylma` ei muuta huoneen tavoitetta (se on näyttöä menoveden ehdotukselle). Palaute ilman lämpöä käyttää senhetkistä tavoitetta."""
    tavoite = min(OPPIVA_MAX_C, max(OPPIVA_MIN_C, float(alku_c)))
    askel, suunta, viimeksi, paiva, paivan_muutos = ASKEL_C, 0, None, None, 0.0
    kaytetty = ohitettu = 0
    toiveet = {}
    for p in sorted((x for x in (palautteet or []) if isinstance(x, dict) and _luku(x.get("hetki")) is not None), key=lambda x: x["hetki"]):
        laji = p.get("laji")
        if laji not in ("kylma", "sopiva", "kuuma") or nyt - p["hetki"] > VANHENEE_S or p["hetki"] > nyt:
            continue
        lampo = _luku(p.get("lampo_c"))
        if lampo is not None:
            # Asukkaan toive arviona: kuuma → alle mitatun, kylmä → yli, sopiva → mitattu. Vain ristiriidan näyttämiseen.
            toiveet[p.get("antaja", "")] = lampo + (-0.75 if laji == "kuuma" else 0.75 if laji == "kylma" else 0.0)
        if viimeksi is not None and p["hetki"] - viimeksi < ODOTUS_S:
            ohitettu += 1
            continue
        viimeksi = p["hetki"]
        kaytetty += 1
        if laji == "sopiva":
            askel = max(ASKEL_MIN_C, askel / 2)
            continue
        s = -1 if laji == "kuuma" else 1
        if suunta and s != suunta:
            askel = max(ASKEL_MIN_C, askel / 2)
        suunta = s
        pv = int(p["hetki"] // 86400)
        if pv != paiva:
            paiva, paivan_muutos = pv, 0.0
        sallittu = max(0.0, VRK_RAJA_C - abs(paivan_muutos))
        d = min(askel, sallittu)
        pohja = lampo if lampo is not None else tavoite
        uusi = (min(tavoite, pohja) - d) if s < 0 else (max(tavoite, pohja) + d)
        uusi = max(tavoite - sallittu, min(tavoite + sallittu, uusi))
        uusi = min(OPPIVA_MAX_C, max(OPPIVA_MIN_C, uusi))
        paivan_muutos += uusi - tavoite
        tavoite = uusi
    arvot = sorted(toiveet.values())
    ristiriita = _pyor(arvot[-1] - arvot[0], 1) if len(arvot) >= 2 and arvot[-1] - arvot[0] >= 1.0 else None
    return {"ehdotettu_c": _pyor(round(tavoite * 4) / 4, 2), "palautteita": kaytetty, "ohitettu": ohitettu, "askel_c": askel, "ristiriita_c": ristiriita}


# ── ehdotukset ──
def ehdotukset(huoneet, ilma=None) -> list:
    """Ehdotukset kiinteässä järjestyksessä: ilmanvaihto → lämpökäyrä → menovesi → perussäätö → rajoitus myöhemmin. Vain ne, joiden ehto täyttyy.
    `huoneet`: koosta()-rivit. Rajoitus on aina `ei_kaytossa`, eikä sitä ehdoteta laattahuoneelle."""
    m = [h for h in (huoneet or []) if _luku(h.get("lampo_c")) is not None and _luku(h.get("tavoite_c")) is not None]
    ulos = []
    if not m:
        return ulos
    erot = [(h["huone"], h["lampo_c"] - h["tavoite_c"], h) for h in m]
    koti = sum(h["lampo_c"] for h in m) / len(m)
    keski = sum(e[1] for e in erot) / len(erot)
    if isinstance(ilma, dict) and _luku(ilma.get("tulo_c")) is not None:
        lammittaa = ilma.get("jalkilammitys") is True and ilma["tulo_c"] >= koti + EHDOTUS["ilma_ero_c"]
        lammin_yli = ilma["tulo_c"] > EHDOTUS["ilma_tulo_c"] and keski > 0.5
        if lammittaa or lammin_yli:
            ulos.append({"koodi": "ilmanvaihto", "tekija": "omistaja", "peruste": {"tulo_c": _pyor(ilma["tulo_c"]), "koti_c": _pyor(koti), "jalkilammitys": ilma.get("jalkilammitys") is True}})
    kuumia = sum(1 for e in erot if e[1] > KUUMA_C)
    kylmia = sum(1 for e in erot if e[1] < -KYLMA_C)
    alas = kuumia / len(m) >= EHDOTUS["osuus"]
    ylos = (not alas) and kylmia / len(m) >= EHDOTUS["osuus"]
    if alas or ylos:
        ulos.append({"koodi": "lampokayra", "tekija": "omistaja", "suunta": "alas" if alas else "ylos", "peruste": {"kuumia": kuumia, "kylmia": kylmia, "mitattuja": len(m), "ero_c": _pyor(keski)}})
    laatat = [h["huone"] for h in m if h.get("lattia") == "laatta" and (h.get("palaute") or {}).get("lattia_kylma", 0) >= EHDOTUS["lattia_palautteita"] and h["lampo_c"] >= h["tavoite_c"] - KYLMA_C]
    if laatat and not alas:
        ulos.append({"koodi": "menovesi", "tekija": "omistaja", "peruste": {"huoneet": laatat}})
    jarj = sorted(erot, key=lambda e: e[1])
    if len(m) >= 2 and jarj[-1][1] - jarj[0][1] >= EHDOTUS["ero_c"]:
        ulos.append({"koodi": "perussaato", "tekija": "asentaja", "peruste": {"ero_c": _pyor(jarj[-1][1] - jarj[0][1]), "lampimin": jarj[-1][0], "viilein": jarj[0][0]}})
        kuumat = [e[0] for e in erot if e[1] > KUUMA_C and saa_rajoittaa(e[2].get("lattia"))]
        ulos.append({"koodi": "rajoitus_myohemmin", "tekija": "klevra", "tila": "ei_kaytossa", "peruste": {"huoneet": kuumat}})
    for i, e in enumerate(ulos):
        e["jarjestys"] = i + 1
    return ulos


def kuittaus(laji, huone_rivi) -> dict:
    """Palautteen kuittaus koodina. 🔴 Vaihe 1 ei lupaa vaikutusta eikä aikaa: mitään ei ohjata."""
    lattia = (huone_rivi or {}).get("lattia")
    if laji == "lattia_kylma":
        return {"koodi": "tallennettu_lattia", "ohjaa": False}
    if laji == "kuuma" and not saa_rajoittaa(lattia):
        return {"koodi": "tallennettu_ei_rajoiteta", "ohjaa": False, "syy": "laatta" if lattia == "laatta" else "pinta_ei_tiedossa"}
    return {"koodi": "tallennettu", "ohjaa": False}


# ── näkymä ──
def koosta(huoneet, asetukset=None, historiat=None, palautteet=None, piirit=None, ilma=None, nyt=0.0) -> dict:
    """Koko näkymä valmiista osista. `huoneet`: [{huone, tila, lampo_c, aikaleima, anturi, laitteet}], `historiat`: {huone: tuntipisteet},
    `piirit`: lämpöpiirit [{id, nimi, anturi, toimilaji, kaytossa}] vain tiedoksi. Puhdas: ei kelloa, ei tallennusta."""
    asetukset, historiat, palautteet = asetukset or {}, historiat or {}, palautteet or []
    rivit = []
    for h in huoneet or []:
        nimi = h.get("huone")
        if not isinstance(nimi, str) or not nimi:
            continue
        a = asetukset.get(nimi) or {}
        oma = _luku(a.get("tavoite_c"))
        tavoite = oma if oma is not None else TAVOITE_OLETUS_C
        lampo = _luku(h.get("lampo_c")) if h.get("tila") == "mitattu" else None
        tunnistus = tunnista_lammitystapa((h.get("laitteet") or []) + ([{"lampopiiri": True}] if any(p.get("anturi") == h.get("anturi") and h.get("anturi") for p in (piirit or [])) else []))
        tapa = a.get("lammitystapa") if a.get("lammitystapa") in LAMMITYSTAVAT else tunnistus["lammitystapa"]
        lattia = a.get("lattia") if a.get("lattia") in LATTIAT else None
        omat = [p for p in palautteet if isinstance(p, dict) and p.get("huone") == nimi]
        tuoreet = [p for p in omat if _luku(p.get("hetki")) is not None and 0 <= nyt - p["hetki"] <= JAKSO_VRK * 86400]
        piiri = next((p for p in (piirit or []) if h.get("anturi") and p.get("anturi") == h.get("anturi")), None)
        opittu = oppiva_tavoite(omat, tavoite, nyt)
        rivi = {
            "huone": nimi, "tila": h.get("tila") or "ei_mittausta", "lampo_c": lampo, "lampo_aikaleima": h.get("aikaleima") if lampo is not None else None,
            "tavoite_c": tavoite, "tavoite_oletus": oma is None,
            "ehdotettu_tavoite_c": opittu["ehdotettu_c"] if opittu["palautteita"] else None, "ristiriita_c": opittu["ristiriita_c"],
            "lammitystapa": tapa, "lammitystapa_tunnistettu": tapa is not None and a.get("lammitystapa") not in LAMMITYSTAVAT, "lammitystapa_ehdokkaat": tunnistus["ehdokkaat"],
            "lattia": lattia, "saa_rajoittaa": saa_rajoittaa(lattia), "kaytto": a.get("kaytto") if a.get("kaytto") in KAYTOT else None,
            "kysy": [k for k, puuttuu in (("lammitystapa", tapa is None), ("lattia", lattia is None and tapa in ("vesikierto", "sahkolattia", None))) if puuttuu],
            "anturi": {"id": h["anturi"]} if h.get("anturi") else None,
            "toimilaite": {"piiri_id": piiri.get("id"), "nimi": piiri.get("nimi"), "toimilaji": piiri.get("toimilaji") or None, "kaytossa": piiri.get("kaytossa") is True} if piiri else None,
            **kestot(historiat.get(nimi), tavoite),
            "palaute": {**{laji: sum(1 for p in tuoreet if p.get("laji") == laji) for laji in PALAUTTEET}, "viimeisin": max((p["hetki"] for p in tuoreet), default=None)},
        }
        rivit.append(rivi)
    return {"ok": True, "ohjaus_kaytossa": OHJAUS_KAYTOSSA, "jakso_vrk": JAKSO_VRK,
            "rajat": {"tavoite_min_c": TAVOITE_MIN_C, "tavoite_max_c": TAVOITE_MAX_C, "tavoite_oletus_c": TAVOITE_OLETUS_C, "kuuma_c": KUUMA_C, "kylma_c": KYLMA_C},
            "lattiat": list(LATTIAT), "kaytot": list(KAYTOT), "lammitystavat": list(LAMMITYSTAVAT), "palautteet": list(PALAUTTEET),
            "huoneet": rivit, "ilmanvaihto": ilma if isinstance(ilma, dict) else None, "ehdotukset": ehdotukset(rivit, ilma)}


# ── releen asetukset (vain luku) ──
VIKATURVA_VIIVE_S = (600, 3600)   # auto_on-viive, jolla rele avaa NC-piirin itse: 10–60 min


def releen_vikaturva(asetus, ajastuksia=None) -> dict:
    """Releen omat asetukset (Switch.GetConfig) → mitä rele tekee sähkökatkon ja ohjauksen vian jälkeen. Vain luku: mitään ei kirjoiteta.
    `vikaturva_nc`: kunnossa = `initial_state` on ja `auto_on` 10–60 min viiveellä, eli NC-piiri aukeaa itse ilman Home Assistantia.
    `toinen_ohjaaja`: releessä on oma ajastus päällä, tai `auto_off` sammuttaa releen itse (sulkisi NC-piirin). Tuntematon on None, ei False."""
    a = asetus if isinstance(asetus, dict) else None
    if a is None:
        return {"luettu": False, "vikaturva_nc": None, "toinen_ohjaaja": None}
    alku = a.get("initial_state") if a.get("initial_state") in ("on", "off", "restore_last", "match_input") else None
    auto_on = a.get("auto_on") if isinstance(a.get("auto_on"), bool) else None
    auto_off = a.get("auto_off") if isinstance(a.get("auto_off"), bool) else None
    on_viive, off_viive = _luku(a.get("auto_on_delay")), _luku(a.get("auto_off_delay"))
    kunnossa = None if alku is None or auto_on is None else (alku == "on" and auto_on is True and on_viive is not None and VIKATURVA_VIIVE_S[0] <= on_viive <= VIKATURVA_VIIVE_S[1])
    n = ajastuksia if isinstance(ajastuksia, int) and not isinstance(ajastuksia, bool) and ajastuksia >= 0 else None
    toinen = None if n is None or auto_off is None else (n > 0 or auto_off is True)
    return {"luettu": True, "initial_state": alku, "auto_on": auto_on, "auto_on_delay_s": on_viive, "auto_off": auto_off, "auto_off_delay_s": off_viive,
            "in_mode": a.get("in_mode") if isinstance(a.get("in_mode"), str) else None, "ajastuksia": n, "vikaturva_nc": kunnossa, "toinen_ohjaaja": toinen}
