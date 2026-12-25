"""🎬 TILANTEIDEN (SKENEJEN) AJASTUS PAIKALLISESTI (HALLINTA 118, Niko 20.12.2026 klo 22.1x; sopimus klevra-home
docs/suunnitelmat/tilanne-ajastus-ha-1221.md, Home 11). Puhdas logiikka ilman Home Assistantia; HA-kääre: skeneajastus_ha.py.

Palvelin on totuuden lähde ja lähettää ajastetut tilanteet (`skene_ajastus_aseta`, koko joukko kerralla). Lisäosa ajaa ne paikallisesti,
myös nettikatkon aikana: alku (kello tai aurinko + siirto), viikonpäivät (0 = su … 6 = la, ALKUpäivän), loppu, yön yli (loppu ≤ alku →
loppu seuraavana päivänä). Joukko ja kuittaukset säilyvät levyllä.

🔴 KIINTEÄT RAJAT, riippumatta siitä mitä palvelin lähettää:
  · lukkoa ei avata, hälytintä ei pureta, ovea/porttia ei avata ajastetusti (`ajastus_ei_avaa`); lukitseminen sallitaan;
  · lämpöpiirit ja lämmityslaitteet (climate, water_heater, kyvyt tavoite/hvac) eivät kulje tästä (`lampopiiri`);
  · palvelimen `ohita`-lista poistetaan toiminnoista (Varttivahti-ohjatut, suojatut vesilaitteet);
  · tuntematon kyky tai arvo → ei ajeta (`kyky_ei_tuettu`), ei arvata; `vaihda` (toggle) ei kelpaa ajastukseen.
🔴 MYÖHÄSTYNYT HETKI: enintään 10 min myöhässä ajetaan (syy `myohassa_ajettu`, jos yli 2 min), muuten EI ajeta vaan kirjataan
`myohassa` (ei aamulla ajettua iltavalojen sytytystä). Sama hetki ajetaan vain kerran (avain id:paiva:hetki).
🔴 Aurinko ilman kodin sijaintia → `ohitettu`, `ei_sijaintia`; kaamos/yötön yö → `ohitettu`, `aurinko_ei_nouse`. Ei arvausta."""
from __future__ import annotations

import re
import time
from datetime import date, datetime, time as _time, timedelta

from . import lahi

MYOHASSA_AJETAAN_S = 600
MYOHASSA_MERKITAAN_S = 120
# 🔴 Katkon jälkeen yli 10 min myöhässä ajaminen (Home 1 25.12.2026). Uusi laiteohjaus: POIS, kunnes omistaja hyväksyy.
MYOHASSA_PIDENNETTY = False
MYOHASSA_LOPPU_S = 6 * 3600          # lopetus: vain sammutukset
MYOHASSA_ALKU_S = 30 * 60            # alku: vain kun lopetus on yhä edessä
MYOHASSA_ALKU_ILMAN_LOPPUA_S = 3600  # alku ilman lopetusta: vain sammutukset
# Pistorasia, jonka takana voi olla kylmälaite, pumppu tai lämmitin, jätetään rauhaan (nimi tai tunnus).
RISKINIMI = re.compile(r"kylm|jaakaap|jääkaap|pakast|pakkas|fridge|freez|pump|kiuas|sauna|lammit|lämmit|heater|boiler|varaaja|lataus|laturi|charger", re.I)


def myohassa_toiminnot(toiminnot, hetki, loppu, nyt, myohassa_s):
    """Mitä yli 10 min myöhässä saa ajaa → (ajettavat, [(entity_id, syy)]). Puhdas. Vain valo, puhallin ja pistorasia: ei koskaan lukkoa,
    ovea, verhoa, venttiiliä, hälytintä, sireeniä, lämmitystä eikä ilmoitusta."""
    loppu_edessa = loppu is not None and loppu > nyt
    if hetki == "loppu":
        raja, vain_pois = MYOHASSA_LOPPU_S, True
    elif loppu_edessa:
        raja, vain_pois = MYOHASSA_ALKU_S, False
    else:
        raja, vain_pois = (MYOHASSA_ALKU_ILMAN_LOPPUA_S if loppu is None else 0), True
    ajettavat, ohitetut = [], []
    for a in toiminnot:
        dom, kyky, arvo = a["entity_id"].split(".", 1)[0], a["kyky"], a["arvo"]
        pois = kyky == "onoff" and arvo in (False, "pois", "off")
        if myohassa_s > raja or dom not in ("light", "fan", "switch") or kyky not in ("onoff", "kirkkaus", "varilampo", "vari"):
            ohitetut.append((a["entity_id"], "myohassa"))
        elif (vain_pois and not pois) or (dom == "switch" and not (kyky == "onoff")):
            ohitetut.append((a["entity_id"], "myohassa"))
        else:
            ajettavat.append(a)
    return ajettavat, ohitetut
SIIRTO_MAX = 180
TILANTEITA_MAX = 100
TOIMINTOJA_MAX = 40
OHITA_MAX = 100
KUITTAUKSIA_MAX = 50
ALKOI = "alkoi"                  # ajo on kesken: palvelin ei aja samaa hetkeä, vaikka laitekäsky kestäisi
TAKAISIN_PAIVAA = 2
AJETUT_MAX = 400
TUPLA_S = 300                    # sama tilanne ja hetki ei aja kahdesti 5 minuutin sisällä (oma ajastin ja automaatio siirtymässä)
LOPPU_OSUMA_S = 900             # automaation loppu vastaa alkupäivää, kun laskettu loppu on enintään 15 min päässä
ENTITEETTI = re.compile(r"[a-z0-9_]{1,40}\.[a-z0-9_]{1,214}")
KELLO = re.compile(r"([01]\d|2[0-3]):([0-5]\d)")
LAMPO_DOMAINIT = ("climate", "water_heater")
AVAAMATTOMAT = ("lock", "alarm_control_panel")


class SkeneVirhe(Exception):
    pass


def _toiminnot(lista, nimi):
    if lista is None:
        return []
    if not isinstance(lista, list) or len(lista) > TOIMINTOJA_MAX:
        raise SkeneVirhe(nimi + "_ei_kelpaa")
    ulos = []
    for x in lista:
        if not isinstance(x, dict):
            raise SkeneVirhe(nimi + "_ei_kelpaa")
        eid, kyky, arvo = x.get("entity_id"), x.get("kyky"), x.get("arvo")
        if not isinstance(eid, str) or not ENTITEETTI.fullmatch(eid) or not isinstance(kyky, str) or not 0 < len(kyky) <= 20:
            raise SkeneVirhe(nimi + "_ei_kelpaa")
        if not (isinstance(arvo, (bool, int, float)) or (isinstance(arvo, str) and len(arvo) <= 20)) or arvo != arvo:
            raise SkeneVirhe(nimi + "_ei_kelpaa")
        ulos.append({"entity_id": eid, "kyky": kyky, "arvo": arvo})
    return ulos


def _hetki(h, pakollinen):
    if h is None and not pakollinen:
        return None
    if not isinstance(h, dict):
        raise SkeneVirhe("ajankohta_ei_kelpaa")
    if h.get("laji") == "kello":
        k = h.get("kello")
        if not isinstance(k, str) or not KELLO.fullmatch(k):
            raise SkeneVirhe("ajankohta_ei_kelpaa")
        return {"laji": "kello", "kello": k}
    if h.get("laji") == "aurinko":
        s = h.get("siirto_min", 0)
        if h.get("aurinko") not in ("nousu", "lasku") or isinstance(s, bool) or not isinstance(s, (int, float)) or s != s or abs(s) > SIIRTO_MAX:
            raise SkeneVirhe("ajankohta_ei_kelpaa")
        return {"laji": "aurinko", "aurinko": h["aurinko"], "siirto_min": int(round(s))}
    raise SkeneVirhe("ajankohta_ei_kelpaa")


def puhdista(tilanteet):
    """Palvelimen joukko → sisäinen muoto tai SkeneVirhe. Yksikin kelvoton hylkää koko joukon: hiljaa pudotettu loppu jättäisi valot palamaan."""
    if not isinstance(tilanteet, list) or len(tilanteet) > TILANTEITA_MAX:
        raise SkeneVirhe("tilanteet_ei_kelpaa")
    ulos, nahty = [], set()
    for t in tilanteet:
        if not isinstance(t, dict):
            raise SkeneVirhe("tilanteet_ei_kelpaa")
        i = t.get("id")
        if isinstance(i, bool) or not isinstance(i, (int, str)) or not str(i) or len(str(i)) > 40 or str(i) in nahty:
            raise SkeneVirhe("tilanteet_ei_kelpaa")
        nahty.add(str(i))
        p = t.get("paivat")
        if not isinstance(p, list) or not p or any(isinstance(d, bool) or not isinstance(d, int) or not 0 <= d <= 6 for d in p):
            raise SkeneVirhe("paivat_ei_kelpaa")
        toim = _toiminnot(t.get("toiminnot"), "toiminnot")
        loppu_t = _toiminnot(t.get("lopeta_toiminnot"), "toiminnot")
        ohita = t.get("ohita") or []
        if not isinstance(ohita, list) or len(ohita) > OHITA_MAX or any(not isinstance(e, str) or not ENTITEETTI.fullmatch(e) for e in ohita):
            raise SkeneVirhe("ohita_ei_kelpaa")
        ulos.append({"id": i, "nimi": str(t.get("nimi") or "")[:60], "paivat": sorted(set(p)), "alku": _hetki(t.get("alku"), True),
                     "loppu": _hetki(t.get("loppu"), False), "toiminnot": toim, "lopeta_toiminnot": loppu_t, "ohita": sorted(set(ohita))})
    return ulos


def kutsu(a):
    """Yksi toiminto → ('kutsu', domain, palvelu, data) tai ('ohita', syy). Puhdas; kaikki kiinteät rajat ovat täällä."""
    eid, kyky, arvo = a["entity_id"], a["kyky"], a["arvo"]
    dom = eid.split(".", 1)[0]
    if dom in LAMPO_DOMAINIT or kyky in ("tavoite", "hvac"):
        return ("ohita", "lampopiiri")
    if kyky == "lukko":
        if dom == "lock" and arvo == "lukitse":
            return ("kutsu", "lock", "lock", {"entity_id": eid})
        return ("ohita", "ajastus_ei_avaa")
    if kyky in ("halytin", "kansi"):
        return ("ohita", "ajastus_ei_avaa" if arvo in ("purettu", "pura", "avaa") else "kyky_ei_tuettu")
    if dom in AVAAMATTOMAT:
        return ("ohita", "ajastus_ei_avaa")
    if kyky in ("onoff", "kirkkaus", "varilampo"):
        if kyky == "onoff" and arvo == "vaihda":
            return ("ohita", "kyky_ei_tuettu")
        try:
            d, p, data = lahi.palvelu(eid, kyky, arvo)
        except lahi.LahiVirhe:
            return ("ohita", "laite_ei_kelpaa")
        return ("kutsu", d, p, data)
    if kyky == "vari" and dom == "light":
        m = re.fullmatch(r"#([0-9a-fA-F]{2})([0-9a-fA-F]{2})([0-9a-fA-F]{2})", str(arvo))
        if m:
            return ("kutsu", "light", "turn_on", {"entity_id": eid, "rgb_color": [int(g, 16) for g in m.groups()]})
    return ("ohita", "kyky_ei_tuettu")


def suunnittele(toiminnot, ohita):
    """([kutsut], [(entity_id, syy)]) – palvelimen ohita-lista ja kiinteät rajat sovellettuna."""
    kutsut, ohitetut = [], []
    for a in toiminnot:
        if a["entity_id"] in ohita:
            ohitetut.append((a["entity_id"], "ohita_lista"))
            continue
        r = kutsu(a)
        if r[0] == "ohita":
            ohitetut.append((a["entity_id"], r[1]))
        else:
            kutsut.append(r[1:])
    return kutsut, ohitetut


def tulos(ajettu, ohitetut, virheita, myohassa_s):
    """(tulos, syy): ajettu (≥ 1 kutsu onnistui) tai ohitettu (mikään ei mennyt läpi)."""
    if ajettu > 0:
        syy = "laite_ei_vastaa" if virheita else ("myohassa_ajettu" if myohassa_s > MYOHASSA_MERKITAAN_S else None)
        return "ajettu", syy
    if virheita:
        return "ohitettu", "laite_ei_vastaa"
    syyt = [s for _e, s in ohitetut]
    return "ohitettu", max(set(syyt), key=syyt.count) if syyt else "ei_toimintoja"


class SkeneAjastus:
    """Tila: joukko, versio, kuitattu historia ja `viimeksi` (hetki, johon asti on tarkistettu: katkon yli menneet hetket löytyvät siitä)."""

    def __init__(self, data=None):
        d = data if isinstance(data, dict) else {}
        self.versio = d.get("versio") if isinstance(d.get("versio"), int) and not isinstance(d.get("versio"), bool) else 0
        try:
            self.tilanteet = puhdista(d.get("tilanteet") or [])
        except SkeneVirhe:
            self.tilanteet = []
        # 🎬 HALLINTA 125: automaatioon siirrettyjen tilanteiden laitteet ({id: {nimi, toiminnot, lopeta_toiminnot, ohita}}). Aika on automaatiossa.
        self.sisallot = {}
        for x in d.get("sisallot") or [] if isinstance(d.get("sisallot"), list) else []:
            try:
                self.aseta_sisalto(x)
            except SkeneVirhe:
                continue
        self.kuittaukset = [k for k in (d.get("kuittaukset") or []) if isinstance(k, dict) and k.get("tulos") != ALKOI][-KUITTAUKSIA_MAX:]
        self.ajetut = [k for k in (d.get("ajetut") or []) if isinstance(k, str)][-AJETUT_MAX:]
        self.viime_ajo = {k: float(v) for k, v in (d.get("viime_ajo") or {}).items() if isinstance(v, (int, float))} if isinstance(d.get("viime_ajo"), dict) else {}
        v = d.get("viimeksi")
        self.viimeksi = float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None

    def talteen(self):
        return {"versio": self.versio, "tilanteet": self.tilanteet, "kuittaukset": self.kuittaukset[-KUITTAUKSIA_MAX:],
                "ajetut": self.ajetut[-AJETUT_MAX:], "viimeksi": self.viimeksi, "sisallot": list(self.sisallot.values()),
                "viime_ajo": dict(list(self.viime_ajo.items())[-AJETUT_MAX:])}

    def aseta_sisalto(self, x):
        """Automaatioon siirretyn tilanteen laitteet. Sama tarkistus kuin joukolla; aika ei kuulu tähän."""
        t = puhdista([{**(x if isinstance(x, dict) else {}), "paivat": [0], "alku": {"laji": "kello", "kello": "00:00"}, "loppu": None}])[0]
        s = {k: t[k] for k in ("id", "nimi", "toiminnot", "lopeta_toiminnot", "ohita")}
        self.sisallot[str(s["id"])] = s
        return s

    def irrota(self, tunnus):
        """Tilanne pois omasta ajastimesta (automaatio ajaa sen). Ajetut hetket jäävät muistiin, joten saman päivän ajo ei toistu."""
        ennen = len(self.tilanteet)
        self.tilanteet = [t for t in self.tilanteet if str(t["id"]) != str(tunnus)]
        return len(self.tilanteet) < ennen

    def aseta(self, versio, tilanteet, nyt_ts):
        if isinstance(versio, bool) or not isinstance(versio, int) or versio < 0:
            raise SkeneVirhe("versio_ei_kelpaa")
        if versio < self.versio:
            raise SkeneVirhe("versio_vanha")
        uudet = puhdista(tilanteet)
        self._sama_versio(versio, uudet)
        uudet = [t for t in uudet if str(t["id"]) not in self.sisallot]      # 🔴 automaatioon siirretty ei palaa omaan ajastimeen
        self.versio, self.tilanteet = versio, uudet
        if self.viimeksi is None:
            self.viimeksi = nyt_ts          # ensimmäinen asetus: vain tulevat hetket
        return self.tila(None)

    def _sama_versio(self, versio, uudet):
        """🔴 Sama versio eri sisällöllä = rinnakkainen lähetys, jonka järjestystä ei tiedetä: hylätään, ja palvelin lähettää uuden version.
        Sama sisältö uudelleen on sallittu (toistettu tehtävä)."""
        if versio == self.versio and versio > 0 and uudet != self.tilanteet:
            raise SkeneVirhe("versio_vanha")

    def poista(self, versio):
        if isinstance(versio, bool) or not isinstance(versio, int) or versio < 0:
            raise SkeneVirhe("versio_ei_kelpaa")
        if versio < self.versio:
            raise SkeneVirhe("versio_vanha")
        self._sama_versio(versio, [])
        self.versio, self.tilanteet = versio, []
        return self.tila(None)

    def tila(self, sijainti_asetettu):
        return {"versio": self.versio, "voimassa": [t["id"] for t in self.tilanteet], "sijainti_asetettu": sijainti_asetettu,
                "kuittaukset": self.kuittaukset[-KUITTAUKSIA_MAX:]}

    def kirjaa(self, tapahtuma, tulos_, syy, ajettu=0, ohitettu=0):
        k = {"id": tapahtuma["id"], "hetki": tapahtuma["hetki"], "paiva": tapahtuma["paiva"], "tulos": tulos_, "syy": syy,
             "ajettu": ajettu, "ohitettu": ohitettu}
        if tapahtuma.get("aika"):
            k["aika"] = tapahtuma["aika"]
        self.kuittaukset = [x for x in self.kuittaukset if not (x.get("tulos") == ALKOI and all(x.get(a) == k[a] for a in ("id", "hetki", "paiva")))]
        self.kuittaukset.append(k)
        self.kuittaukset = self.kuittaukset[-KUITTAUKSIA_MAX:]
        return k

    def alkoi(self, erat):
        """🔴 Heti ajettavien valinnan jälkeen, ennen yhtäkään laitekäskyä. Tulos korvaa merkinnän. Ei säily levyltä: kesken jäänyt ajo ei ole ajettu."""
        for e in erat:
            self.kirjaa(e, ALKOI, None)

    def _avain(self, t, paiva, hetki):
        return f"{t['id']}:{paiva.isoformat()}:{hetki}"

    def erat(self, nyt, aurinko, sijainti_asetettu, tilanteet=None, katko=False):
        """Hetket, jotka ovat tulleet kohdalle välillä (viimeksi, nyt]. `nyt`: aikavyöhykkeellinen datetime; `aurinko(tapahtuma, päivä)` →
        datetime | None. Palauttaa ajettavat [{id, hetki, paiva, aika, myohassa_s, toiminnot, ohita}] ja kirjaa itse ohitetut/myöhästyneet.
        🔴 Kutsuja päivittää `viimeksi` vasta tämän jälkeen."""
        ts = nyt.timestamp()
        alku_ts = self.viimeksi if self.viimeksi is not None else ts
        ajettavat = []
        for d in (nyt.date() - timedelta(days=n) for n in range(TAKAISIN_PAIVAA, -1, -1)):
            for t in self.tilanteet if tilanteet is None else tilanteet:
                if (d.isoweekday() % 7) not in t["paivat"]:
                    continue
                s, e, ongelma = self._hetket(t, d, nyt.tzinfo, aurinko, sijainti_asetettu)
                for hetki, aika in (("alku", s), ("loppu", e)):
                    if ongelma and hetki in ongelma:
                        avain = self._avain(t, d, hetki)
                        if d == nyt.date() and avain not in self.ajetut:
                            self.ajetut.append(avain)
                            self.kirjaa({"id": t["id"], "hetki": hetki, "paiva": d.isoformat()}, "ohitettu", ongelma[hetki])
                        continue
                    if aika is None or not alku_ts < aika.timestamp() <= ts:
                        continue
                    avain = self._avain(t, d, hetki)
                    # 🔴 Katkon jälkeenkään sama hetki ei aja kahdesti: `viime_ajo` ei säily uudelleenkäynnistystä, `ajetut` säilyy.
                    if (tilanteet is None or katko) and avain in self.ajetut:
                        continue
                    if tilanteet is None and ts - self.viime_ajo.get(f"{t['id']}:{hetki}", 0) < TUPLA_S:
                        continue                             # automaatio ehti ajaa saman hetken
                    if tilanteet is not None and self.viime_ajo.get(f"{t['id']}:{hetki}", 0) >= aika.timestamp() - 60:
                        continue
                    self.ajetut.append(avain)
                    self.viime_ajo[f"{t['id']}:{hetki}"] = ts
                    myohassa = ts - aika.timestamp()
                    ev = {"id": t["id"], "hetki": hetki, "paiva": d.isoformat(), "aika": aika.isoformat(timespec="seconds"), "myohassa_s": myohassa}
                    toiminnot = t["toiminnot"] if hetki == "alku" else t["lopeta_toiminnot"]
                    if myohassa > MYOHASSA_AJETAAN_S:
                        sallitut = myohassa_toiminnot(toiminnot, hetki, e, nyt, myohassa)[0] if MYOHASSA_PIDENNETTY else []
                        if not sallitut:
                            self.kirjaa(ev, "myohassa", "myohassa")
                            continue
                        toiminnot, ev["rajattu"] = sallitut, True
                    ajettavat.append({**ev, "toiminnot": toiminnot, "ohita": t["ohita"], "_aika": aika})
        ajettavat.sort(key=lambda x: x["_aika"])
        for x in ajettavat:
            del x["_aika"]
        self.ajetut = self.ajetut[-AJETUT_MAX:]
        return ajettavat

    def seuraava(self, tunnus, nyt, aurinko, sijainti_asetettu):
        """(seuraava alku, seuraava loppu) datetime | None: samat säännöt kuin `erat`, vain luku. Jo ajettu hetki ei ole tulossa."""
        t = tunnus if isinstance(tunnus, dict) else next((x for x in self.tilanteet if str(x["id"]) == str(tunnus)), None)
        if t is None:
            return None, None
        ulos = {"alku": None, "loppu": None}
        for n in range(-1, 8):                               # eilinen mukaan: yön yli menevä loppu on vielä edessä
            d = nyt.date() + timedelta(days=n)
            if (d.isoweekday() % 7) not in t["paivat"]:
                continue
            s, e, _ongelma = self._hetket(t, d, nyt.tzinfo, aurinko, sijainti_asetettu)
            for hetki, aika in (("alku", s), ("loppu", e)):
                if ulos[hetki] is None and aika is not None and aika > nyt and (t.get("automaatio") or self._avain(t, d, hetki) not in self.ajetut):
                    ulos[hetki] = aika
        return ulos["alku"], ulos["loppu"]

    def automaatiosta(self, t, hetki, nyt, aurinko, sijainti_asetettu):
        """Automaatio laukesi: ajettava erä tai None (jo ajettu tänään, väärä päivä, laitteita ei ole). `t` = aikataulu automaatiosta."""
        s = self.sisallot.get(str(t["id"]))
        if s is None:
            return None
        paiva = None
        if hetki == "alku":
            paiva = nyt.date()                            # päivän ehto on automaatiossa
        else:
            ehdokkaat = []
            for n in (0, 1):                             # yön yli menevä loppu kuuluu eiliselle
                d = nyt.date() - timedelta(days=n)
                e = self._hetket(t, d, nyt.tzinfo, aurinko, sijainti_asetettu)[1] if (d.isoweekday() % 7) in t["paivat"] else None
                if e is not None and abs((e - nyt).total_seconds()) <= LOPPU_OSUMA_S:
                    ehdokkaat.append((abs((e - nyt).total_seconds()), d))
            if ehdokkaat:
                paiva = min(ehdokkaat)[1]
            # Alku kytketty pois Home Assistantissa: loppu ajetaan vain, jos alku ehti ajaa.
            if paiva is not None and t.get("paalla") is False and self._avain(t, paiva, "alku") not in self.ajetut:
                return None
        ts = nyt.timestamp()
        if paiva is None or ts - self.viime_ajo.get(f"{s['id']}:{hetki}", 0) < TUPLA_S:      # siirtymä: oma ajastin ehti jo ajaa saman hetken
            return None
        self.viime_ajo[f"{s['id']}:{hetki}"] = ts
        self.ajetut.append(self._avain(t, paiva, hetki))
        self.ajetut = self.ajetut[-AJETUT_MAX:]
        return self._era(s, hetki, paiva, nyt)

    @staticmethod
    def _era(s, hetki, paiva, nyt):
        return {"id": s["id"], "hetki": hetki, "paiva": paiva.isoformat(), "aika": nyt.isoformat(timespec="seconds"), "myohassa_s": 0,
                "toiminnot": s["toiminnot"] if hetki == "alku" else s["lopeta_toiminnot"], "ohita": s["ohita"]}

    def kasin(self, tunnus, hetki, nyt):
        """Käyttäjä painoi automaation «Suorita»: ajetaan aina, eikä se kuluta päivän ajoa."""
        s = self.sisallot.get(str(tunnus))
        return self._era(s, hetki, nyt.date(), nyt) if s else None

    def viimeisin(self, tunnus, kesken=False):
        """Tilanteen viimeisin kuittaus (ajettu, ohitettu tai myöhässä) tai None. `kesken`: myös juuri alkanut ajo."""
        return next((k for k in reversed(self.kuittaukset) if str(k.get("id")) == str(tunnus) and (kesken or k.get("tulos") != ALKOI)), None)

    def ajot(self, tunnus):
        """{alku, loppu}: kummankin hetken viimeisin alkanut tai päättynyt ajo. `viimeisin` kertoo vain toisen, kun lyhyen ajastuksen loppu tulee heti perään."""
        ulos = {}
        for k in reversed(self.kuittaukset):
            if str(k.get("id")) == str(tunnus) and k.get("tulos") != "myohassa" and k.get("aika"):
                ulos.setdefault(k.get("hetki"), {"aika": k["aika"], "tulos": k.get("tulos")})
        return ulos

    def _hetket(self, t, d, tz, aurinko, sijainti_asetettu):
        """(alku, loppu, ongelmat) päivälle d. Ongelma {hetki: syy}, kun hetkeä ei voi laskea (ei sijaintia, kaamos)."""
        ongelma = {}

        def laske(h, paiva, nimi):
            if h["laji"] == "kello":
                hh, mm = int(h["kello"][:2]), int(h["kello"][3:])
                return datetime.combine(paiva, _time(hh, mm), tzinfo=tz)
            if not sijainti_asetettu:
                ongelma[nimi] = "ei_sijaintia"
                return None
            a = aurinko("sunrise" if h["aurinko"] == "nousu" else "sunset", paiva)
            if a is None:
                ongelma[nimi] = "aurinko_ei_nouse"
                return None
            return a + timedelta(minutes=h["siirto_min"])

        s = laske(t["alku"], d, "alku")
        e = None
        if t["loppu"] is not None:
            e = laske(t["loppu"], d, "loppu")
            if e is not None and s is not None and e <= s:       # yön yli: loppu alkupäivää seuraavana päivänä
                e = laske(t["loppu"], d + timedelta(days=1), "loppu")
                if e is not None and e <= s:
                    e = None
        return s, e, ongelma


def hetki_teksti(h):
    """«klo 6.45», «auringonlasku −30 min»."""
    if h is None:
        return None
    if h["laji"] == "kello":
        return f"klo {int(h['kello'][:2])}.{h['kello'][3:]}"
    s = h["siirto_min"]
    return ("auringonnousu" if h["aurinko"] == "nousu" else "auringonlasku") + (f" {'+' if s > 0 else '−'}{abs(s)} min" if s else "")


def sijainti_ok(lat, lon):
    """HA:n sijainti on asetettu, kun ei puutu eikä ole 0/0."""
    try:
        la, lo = float(lat), float(lon)
    except (TypeError, ValueError):
        return False
    return not (la == 0 and lo == 0) and la == la and lo == lo


__all__ = ["SkeneAjastus", "SkeneVirhe", "hetki_teksti", "kutsu", "puhdista", "sijainti_ok", "suunnittele", "tulos"]
