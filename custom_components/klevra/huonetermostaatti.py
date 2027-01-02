"""🌡️ HUONETERMOSTAATTI (huonelämmityksen vaihe 2): «vain rajoitus» huoneelle, jossa on huoneen lämpöanturi ja rele (Niko 2.1.2027).

Suunnitelma: klevra-home `docs/suunnitelmat/huonelammitys-0101/suunnitelma.md` (luvut 2, 3, 4, 5, 7b). Rajapinta: laskuhelposti
`docs/suunnitelmat/huonetermostaatti-rajapinta.md`. Tämä tiedosto on puhdasta laskentaa ilman Home Assistantia; kääre on `huonetermostaatti_ha.py`.

🔴 Säännöt:
  · VESI KIERTÄÄ VAPAASTI. Piiri suljetaan vain, kun huone on kynnyksen yli, ja vain jaksoissa: enintään 40 min kiinni, sitten vähintään 20 min auki.
    Tämä ei ole tavallinen termostaatti: piiri ei sulkeudu siksi, että tavoite on saavutettu.
  · LAATTA, MÄRKÄTILA, OLOHUONE, KEITTIÖ, KÄYTÄVÄ JA ETEINEN EIVÄT SULKEUDU KOSKAAN. Tuntematon pinta ja valitsematon käyttö kohdellaan samoin.
    Huoneen nimeä käytetään vain estämään, ei koskaan sallimaan.
  · TALON YHTEINEN PUMPUN SUOJA: yhtä aikaa kiinni enintään 2 piiriä ja auki vähintään 70 % piireistä. Piirien määrä tulee käyttäjältä; ilman sitä ei suljeta.
  · JOKAINEN EPÄVARMUUS AVAA: anturi puuttuu tai on yli 30 min vanha, huone tavoitteessa tai alle, pumpussa vika, pumpun tila ei tiedossa, sulatus, pakkanen.
  · PALOHÄLYTYS: releeseen ei kosketa lainkaan (ei sulkua eikä avausta).
  · VIKATURVA ON RELEESSÄ ITSESSÄÄN: ohjaus sallitaan vain, kun releen omista asetuksista on LUETTU, että rele avaa piirin itse (NC: `initial_state` on ja
    `auto_on`; NO: `initial_state` off ja `auto_off`). Tuntematon ei ole «kunnossa».
  · TURVA-ASETUKSEN KIRJOITUS (Niko 2.1.2027): vain käyttäjän painalluksesta, vain yhdistettävään releeseen ja vain viisi kenttää (`TURVA_KENTAT`).
    Entiset arvot talteen ennen kirjoitusta, takaisinluku kirjoituksen jälkeen, ja entiset palautetaan, kun yhdistäminen puretaan.
    Ennen kuin suunta tiedetään, turva asetetaan releen NYKYISEN tilan mukaan: rele palaa itse siihen tilaan, jossa se oli ennen koetta.
  · TOIMILAJIA EI ARVATA: ilman NC- tai NO-valintaa ei ohjata.
"""
from __future__ import annotations

import math
import re

AVAIN = "klevra_huonetermostaatti"
SULKU_MAX_S = 40 * 60
AUKI_MIN_S = 20 * 60
KYNNYS_C = 1.0                # sulku alkaa, kun huone on yli tavoite + kynnys
PALUU_C = 0.5                 # sulku päättyy, kun huone on tämän verran kynnyksen alla
ANTURI_VANHENEE_S = 30 * 60
KIINNI_ENINTAAN = 2
AUKI_OSUUS = 0.7
ULKO_MIN_C = -15.0
TAUKO_S = 2 * 3600            # käyttäjä kytki releen itse: ei komentoja näin pitkään
VIERAITA_ENINTAAN = 3         # näin monta vierasta kytkentää vuorokaudessa = toinen ohjaaja
VIIVE_S = (600, 3600)         # releen oman ajastimen viive, joka kelpaa vikaturvaksi: 10–60 min
KOE_S = 10 * 60
KOE_MUUTOS_C = 0.3
PIIREJA = (1, 40)
LOKI_ENINTAAN = 400
LOKI_SAILYTYS_S = 14 * 86400
TOIMILAJIT = ("nc", "no")
KAYTOT = ("makuuhuone", "tyohuone", "muu", "olohuone", "keittio", "kaytava", "eteinen", "markatila")
RAJOITETTAVAT = ("makuuhuone", "tyohuone", "muu")
SALLITUT_LATTIAT = ("vinyylikorkki", "puu", "muu")
#: Nimi, joka viittaa huoneeseen, jota ei suljeta koskaan. Vain estää: yksikään nimi ei salli rajoitusta.
AINA_AUKI_NIMI = re.compile(r"olohuone|oleskelu|keitti|tupa|k[äa]yt[äa]v|eteinen|aula|kph|kylpy|pesuh|suihku|sauna|wc|vessa|khh|kodinhoito|living|kitchen|bath|hallway|shower", re.I)
RELE_RE = re.compile(r"^switch\.[a-z0-9_]{1,200}$")
ANTURI_RE = re.compile(r"^sensor\.[a-z0-9_]{1,200}$")
PUMPPU_ESTAA = {"vika": "pumppu_vika", "ei_tietoa": "pumppu_ei_tietoa", "sulatus": "sulatus"}


def _luku(x):
    if isinstance(x, bool) or not isinstance(x, (int, float)) or x != x or x in (float("inf"), float("-inf")):
        return None
    return float(x)


# ── syötteet ──
def puhdista_kytkenta(raaka, vanha=None) -> dict:
    """Huoneen kytkentä käyttäjältä → {ok, arvot} tai {ok: False, syy}. Puuttuva kenttä ei muutu. Mitään ei arvata."""
    r = raaka if isinstance(raaka, dict) else {}
    huone = r.get("huone").strip()[:80] if isinstance(r.get("huone"), str) else ""
    if not huone:
        return {"ok": False, "syy": "huone_puuttuu"}
    a = {k: (vanha or {}).get(k) for k in ("rele", "anturi", "lattia_anturi", "toimilaji")}
    for k in ("turva", "turva_ennen"):                 # Klevran kirjoittama turva ja releen entiset arvot kulkevat kytkennän mukana
        if (vanha or {}).get(k) is not None:
            a[k] = vanha[k]
    a.update(huone=huone, kaytossa=(vanha or {}).get("kaytossa") is True, pilvitermostaatti_poistettu=(vanha or {}).get("pilvitermostaatti_poistettu") is True,
             hyvaksytty=(vanha or {}).get("hyvaksytty"))
    for kentta, kuvio, syy in (("rele", RELE_RE, "rele_virheellinen"), ("anturi", ANTURI_RE, "anturi_virheellinen"), ("lattia_anturi", ANTURI_RE, "anturi_virheellinen")):
        if kentta in r:
            v = r[kentta]
            if v in (None, "") and kentta == "lattia_anturi":
                a[kentta] = None
            elif isinstance(v, str) and kuvio.match(v):
                a[kentta] = v
            else:
                return {"ok": False, "syy": syy}
    if "toimilaji" in r:
        if r["toimilaji"] in (None, ""):
            a["toimilaji"] = None
        elif r["toimilaji"] in TOIMILAJIT:
            a["toimilaji"] = r["toimilaji"]
        else:
            return {"ok": False, "syy": "toimilaji_virheellinen"}
    if "pilvitermostaatti_poistettu" in r:
        a["pilvitermostaatti_poistettu"] = r["pilvitermostaatti_poistettu"] is True
    if "kaytossa" in r:
        a["kaytossa"] = r["kaytossa"] is True
    # Rele, anturi tai suunta vaihtui: aiempi hyväksyntä ei koske uutta kytkentää.
    if vanha and any(a[k] != vanha.get(k) for k in ("rele", "anturi", "toimilaji")):
        a["hyvaksytty"] = None
        if "kaytossa" not in r:
            a["kaytossa"] = False
    if a["toimilaji"] is None:
        a["kaytossa"] = False
    return {"ok": True, "arvot": a, "hyvaksyn": r.get("hyvaksyn") is True}


def puhdista_talo(raaka, vanha=None) -> dict:
    r = raaka if isinstance(raaka, dict) else {}
    t = {"piireja": (vanha or {}).get("piireja"), "kaytossa": (vanha or {}).get("kaytossa") is True}
    if "piireja" in r:
        n = r["piireja"]
        if n is None:
            t["piireja"] = None
        elif isinstance(n, bool) or not isinstance(n, int) or not PIIREJA[0] <= n <= PIIREJA[1]:
            return {"ok": False, "syy": "piireja_virheellinen"}
        else:
            t["piireja"] = n
    if "kaytossa" in r:
        t["kaytossa"] = r["kaytossa"] is True
    return {"ok": True, "talo": t}


# ── mitä ei suljeta koskaan ──
def aina_auki(nimi, asetus) -> str | None:
    """Huone, jonka piiriä ei suljeta koskaan → esteen koodi, muuten None. `asetus`: vaiheen 1 huoneasetus {lattia, kaytto, lammitystapa}."""
    a = asetus if isinstance(asetus, dict) else {}
    if a.get("lattia") not in SALLITUT_LATTIAT:
        return "lattia_ei_sallittu"                    # laatta ja tuntematon pinta
    if a.get("kaytto") not in RAJOITETTAVAT:
        return "huone_aina_auki"                       # märkätila, olohuone, keittiö, käytävä, eteinen ja valitsematon
    if isinstance(nimi, str) and AINA_AUKI_NIMI.search(nimi):
        return "huone_aina_auki"                       # nimi estää, vaikka käyttö olisi valittu toisin
    if a.get("lammitystapa") not in (None, "vesikierto"):
        return "lammitystapa_ei_tuettu"
    return None


# ── releen oma vikaturva (luettu, ei kirjoitettu) ──
def vikaturva(rele, toimilaji=None) -> dict:
    """Releen omat asetukset (`huonelammitys.releen_vikaturva`-muoto) → avaako rele piirin itse ilman Home Assistantia.
    `laji`: kumpaan kytkentään asetukset sopivat (nc | no | None). `kunnossa` on True vain, kun asetukset on luettu ja ne sopivat valittuun toimilajiin
    (tai ilman valintaa jompaankumpaan). Tuntematon on None, ei True."""
    r = rele if isinstance(rele, dict) and rele.get("luettu") is True else None
    ohje = "no_asetukset" if toimilaji == "no" else "nc_asetukset"
    if r is None or r.get("initial_state") is None or not isinstance(r.get("auto_on"), bool) or not isinstance(r.get("auto_off"), bool):
        return {"luettu": False, "kunnossa": None, "laji": None, "viive_s": None, "ohje": None}
    on_v, off_v = _luku(r.get("auto_on_delay_s")), _luku(r.get("auto_off_delay_s"))
    laji, viive = None, None
    if r["initial_state"] == "on" and r["auto_on"] is True and r["auto_off"] is False and on_v is not None and VIIVE_S[0] <= on_v <= VIIVE_S[1]:
        laji, viive = "nc", on_v
    elif r["initial_state"] == "off" and r["auto_off"] is True and r["auto_on"] is False and off_v is not None and VIIVE_S[0] <= off_v <= VIIVE_S[1]:
        laji, viive = "no", off_v
    kunnossa = laji is not None and (toimilaji is None or toimilaji == laji)
    return {"luettu": True, "kunnossa": kunnossa, "laji": laji, "viive_s": viive if kunnossa else None, "ohje": None if kunnossa else ohje}


# ── turva-asetuksen kirjoitus (vain käyttäjän painalluksesta) ──
TURVA_VIIVE_S = 40 * 60
TURVA_KENTAT = ("initial_state", "auto_on", "auto_on_delay", "auto_off", "auto_off_delay")


def turva_laji(toimilaji, rele_nyt) -> str | None:
    """Kumpi turva releelle asetetaan. Valittu toimilaji ratkaisee. Ilman valintaa (ennen «Kokeile suunta» -koetta) releen nykyinen tila:
    päällä oleva rele palaa itse päälle (NC-muoto), pois oleva pois (NO-muoto). Näin koe ei voi jättää relettä käännettyyn tilaan kummallakaan toimilaitteella."""
    if toimilaji in TOIMILAJIT:
        return toimilaji
    return {"on": "nc", "off": "no"}.get(rele_nyt)


def turva_asetus(laji) -> dict:
    """Releelle kirjoitettavat kentät. Ei mitään muuta."""
    if laji == "nc":
        return {"initial_state": "on", "auto_on": True, "auto_on_delay": TURVA_VIIVE_S, "auto_off": False}
    if laji == "no":
        return {"initial_state": "off", "auto_off": True, "auto_off_delay": TURVA_VIIVE_S, "auto_on": False}
    raise ValueError("laji_puuttuu")


def turva_ennen(asetus) -> dict | None:
    """Releen nykyisistä asetuksista talteen vain turvan viisi kenttää. Jos jokin puuttuu tai on outo, None: ilman täyttä varmuuskopiota ei kirjoiteta."""
    a = asetus if isinstance(asetus, dict) else {}
    if a.get("initial_state") not in ("on", "off", "restore_last", "match_input") or not isinstance(a.get("auto_on"), bool) or not isinstance(a.get("auto_off"), bool):
        return None
    if _luku(a.get("auto_on_delay")) is None or _luku(a.get("auto_off_delay")) is None:
        return None
    return {k: a[k] for k in TURVA_KENTAT}


def turva_sama(luettu, haluttu) -> bool:
    """Takaisinluku: jokainen kirjoitettu kenttä on laitteella juuri se arvo."""
    l = luettu if isinstance(luettu, dict) else {}
    return bool(haluttu) and all((l.get(k) is v) if isinstance(v, bool) else (_luku(l.get(k)) == v if isinstance(v, (int, float)) else l.get(k) == v) for k, v in haluttu.items())


def rele_kiinni(toimilaji) -> bool:
    """Releen tila (True = päällä), jossa piiri on KIINNI. NC: rele pois. NO: rele päällä."""
    if toimilaji == "nc":
        return False
    if toimilaji == "no":
        return True
    raise ValueError("toimilaji_puuttuu")


def esteet(k, asetus, talo, rele, lampopiirin_releet=(), varatut=(), vieraita=0, suojattu=False) -> list:
    """Miksi huonetta ei saa ohjata, järjestyksessä. Tyhjä lista = saa. `k`: kytkentä, `asetus`: vaiheen 1 huoneasetus, `rele`: releen luetut asetukset tai None."""
    e = []
    if not k.get("rele"):
        e.append("rele_puuttuu")
    if not k.get("anturi"):
        e.append("anturi_puuttuu")
    a = aina_auki(k.get("huone"), asetus)
    if a:
        e.append(a)
    if k.get("toimilaji") not in TOIMILAJIT:
        e.append("toimilaji_puuttuu")
    v = vikaturva(rele, k.get("toimilaji"))
    if not v["luettu"] or (isinstance(rele, dict) and rele.get("ajastuksia") is None):
        e.append("vikaturva_ei_luettavissa")          # ajastuksia ei saatu luettua: tuntematon ei ole «ei ajastuksia»
    elif not v["kunnossa"]:
        e.append("vikaturva_puuttuu")
    if (isinstance(rele, dict) and (rele.get("ajastuksia") or 0) > 0) or k.get("rele") in (varatut or ()) or vieraita >= VIERAITA_ENINTAAN or suojattu:
        e.append("toinen_ohjaaja")
    if k.get("pilvitermostaatti_poistettu") is not True:
        e.append("pilvitermostaatti")
    if k.get("rele") and k.get("rele") in (lampopiirin_releet or ()):
        e.append("lampopiiri_ohjaa")
    n = (talo or {}).get("piireja")
    if n is None:
        e.append("piirit_tuntematon")
    elif kiinni_enintaan(n) < 1:
        e.append("piireja_liian_vahan")
    return e


# ── talon yhteinen pumpun suoja ──
def kiinni_enintaan(piireja) -> int:
    """Montako piiriä saa olla yhtä aikaa kiinni: enintään 2, ja auki vähintään 70 % piireistä. Ilman piirien määrää 0."""
    if isinstance(piireja, bool) or not isinstance(piireja, int) or piireja < 1:
        return 0
    return max(0, min(KIINNI_ENINTAAN, piireja - math.ceil(AUKI_OSUUS * piireja - 1e-9)))


def talon_suoja(talo, pumppu, ulko_c=None, palo=False) -> str | None:
    """Syy, jonka takia talossa ei suljeta nyt mitään, tai None. `palohalytys` on oma lajinsa: silloin releisiin ei kosketa lainkaan."""
    if palo:
        return "palohalytys"
    if not (talo or {}).get("kaytossa"):
        return "pois"
    if pumppu in PUMPPU_ESTAA:
        return PUMPPU_ESTAA[pumppu]
    u = _luku(ulko_c)
    if u is not None and u < ULKO_MIN_C:
        return "pakkanen"
    return None


def toive(lampo_c, ika_s, tavoite_c, ajo, nyt, sulku_max_s=SULKU_MAX_S) -> dict:
    """Yhden huoneen toive ennen talon suojaa → {kiinni, syy}. `ajo`: {kiinni_alku, auki_alku, tauko_asti} (epoch tai None).
    Sulku on aina jakso: se päättyy viimeistään `sulku_max_s`:n kuluttua, ja uusi alkaa aikaisintaan 20 minuutin päästä."""
    ajo = ajo or {}
    if _luku(ajo.get("tauko_asti")) is not None and ajo["tauko_asti"] > nyt:
        return {"kiinni": False, "syy": "kasin"}
    lampo, ika, tavoite = _luku(lampo_c), _luku(ika_s), _luku(tavoite_c)
    if lampo is None or ika is None or ika > ANTURI_VANHENEE_S or ika < -300 or tavoite is None:
        return {"kiinni": False, "syy": "anturi_vanha"}
    if lampo <= tavoite:
        return {"kiinni": False, "syy": "alle_tavoitteen"}
    kynnys = tavoite + KYNNYS_C
    alku = _luku(ajo.get("kiinni_alku"))
    if alku is not None:
        if not 0 <= nyt - alku < min(SULKU_MAX_S, max(60.0, sulku_max_s)):
            return {"kiinni": False, "syy": "jakso_taynna"}
        if lampo <= kynnys - PALUU_C:
            return {"kiinni": False, "syy": "alle_kynnyksen"}
        return {"kiinni": True, "syy": "yli_kynnyksen"}
    if lampo <= kynnys:
        return {"kiinni": False, "syy": "alle_kynnyksen"}
    auki = _luku(ajo.get("auki_alku"))
    if auki is not None and 0 <= nyt - auki < AUKI_MIN_S:
        return {"kiinni": False, "syy": "lepo"}
    return {"kiinni": True, "syy": "yli_kynnyksen", "yli_c": lampo - kynnys}


def sovita(toiveet, piireja, suoja=None) -> dict:
    """Talon sovittelu: {huone: {kiinni, syy, tila}}. `toiveet`: {huone: {kiinni, syy, jatkuu, yli_c}}; `jatkuu` = piiri on jo kiinni.
    Suoja päällä → kaikki auki. Muuten jatkuvat sulut ensin, sitten uudet kuumimmasta alkaen, enintään `kiinni_enintaan(piireja)` yhtä aikaa."""
    ulos = {}
    if suoja:
        return {h: {"kiinni": False, "syy": "talon_suoja" if t.get("kiinni") else t.get("syy"), "tila": "auki"} for h, t in toiveet.items()}
    tilaa = kiinni_enintaan(piireja)
    halukkaat = sorted((h for h, t in toiveet.items() if t.get("kiinni")), key=lambda h: (not toiveet[h].get("jatkuu"), -(toiveet[h].get("yli_c") or 0), h))
    for h, t in toiveet.items():
        ulos[h] = {"kiinni": False, "syy": t.get("syy"), "tila": "tauko" if t.get("syy") == "kasin" else "auki"}
    for h in halukkaat:
        if tilaa > 0:
            tilaa -= 1
            ulos[h] = {"kiinni": True, "syy": toiveet[h].get("syy"), "tila": "rajoitettu"}
        else:
            ulos[h] = {"kiinni": False, "syy": "talon_suoja", "tila": "odottaa_vuoroa"}
    return ulos


# ── «Kokeile suunta» ──
def koe_sallittu(rele_nyt, rele) -> str | None:
    """Saako kokeen tehdä → None tai esteen koodi. Koe kääntää releen toiseen tilaan 10 minuutiksi: releen oman ajastimen on palautettava juuri se käännös."""
    if rele_nyt not in ("on", "off"):
        return "rele_ei_vastaa"
    v = vikaturva(rele)
    if not v["luettu"] or v["laji"] is None:
        return "vikaturva_puuttuu"
    # NC-asetus (auto_on) palauttaa vain pois-tilasta: releen on oltava nyt päällä. NO-asetus (auto_off) vain päälle-tilasta.
    if (v["laji"] == "nc") != (rele_nyt == "on"):
        return "vikaturva_puuttuu"
    return None


def koe_tulos(rele_ennen, lattia_ennen_c, lattia_jalkeen_c) -> dict:
    """Päättely lattian tai paluuputken anturista. Rele oli `rele_ennen` ja käännettiin 10 minuutiksi.
    Lattia viileni → käännös sulki piirin → `rele_ennen` on «auki»-tila. Lämpeni → käännös avasi. Pieni muutos ei kerro mitään: ehdotus None."""
    a, b = _luku(lattia_ennen_c), _luku(lattia_jalkeen_c)
    if rele_ennen not in ("on", "off") or a is None or b is None:
        return {"ehdotus": None, "peruste": None, "syy": "anturi_hiljaa"}
    muutos = round(b - a, 2)
    peruste = {"lattia_ennen_c": round(a, 1), "lattia_jalkeen_c": round(b, 1), "muutos_c": muutos}
    if abs(muutos) < KOE_MUUTOS_C:
        return {"ehdotus": None, "peruste": peruste, "syy": "ei_selvinnyt"}
    auki_tila = rele_ennen if muutos < 0 else ("off" if rele_ennen == "on" else "on")     # releen tila, jossa piiri on auki
    return {"ehdotus": "nc" if auki_tila == "on" else "no", "peruste": peruste, "syy": None}


# ── loki ──
def lokiin(loki, rivi, nyt) -> list:
    """Uusi tapahtuma lokiin: vanhat (yli 14 vrk) pois ja enintään 400 riviä."""
    l = [x for x in (loki if isinstance(loki, list) else []) if isinstance(x, dict) and _luku(x.get("t")) is not None and 0 <= nyt - x["t"] <= LOKI_SAILYTYS_S]
    l.append({"t": int(nyt), **rivi})
    return l[-LOKI_ENINTAAN:]


def kytkentoja_vrk(loki, huone, nyt) -> int:
    return sum(1 for x in (loki or []) if isinstance(x, dict) and x.get("huone") == huone and x.get("tapahtuma") in ("suljettu", "avattu") and 0 <= nyt - (x.get("t") or 0) <= 86400)


def vieraita_vrk(loki, huone, nyt) -> int:
    return sum(1 for x in (loki or []) if isinstance(x, dict) and x.get("huone") == huone and x.get("tapahtuma") == "tauko" and 0 <= nyt - (x.get("t") or 0) <= 86400)


__all__ = ["AVAIN", "aina_auki", "esteet", "kiinni_enintaan", "koe_sallittu", "koe_tulos", "puhdista_kytkenta", "puhdista_talo", "rele_kiinni", "sovita", "talon_suoja",
           "toive", "vikaturva"]
