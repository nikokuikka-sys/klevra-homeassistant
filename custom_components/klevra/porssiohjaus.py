"""Pörssiohjaus kotona, säännöt ilman Home Assistantia (vaihe 2, Niko 1.1.2027 klo 11.20 ja 12.14; ominaisuus `porssi_kotona`).

Tähän asti palvelin laski lämmityksen ja käyttöveden pörssisuunnitelman ja lähetti sen kotiin enintään 6 tunniksi (`lammitys_aikataulu`).
Nyt palvelin antaa kotiin vain SÄÄNNÖN (käyttäjän asetukset) ja hinnat (hintavarasto.py); koti laskee suunnitelman itse koko julkaistulle
hintajaksolle ja ajaa sen samalla moottorilla kuin ennen (lammitysaikataulu.py: talteenotto, palautus, käsin-ohitus 2 h, Poissa-pito).
Palvelin tai netti saa olla poissa: ohjaus jatkuu niin pitkälle kuin hintoja on tiedossa.

🔴 SAMA LASKENTA KUIN PALVELIMELLA. `hintaluokat`, `tunnin_tavoite` ja `suunnitelma` ovat palvelimen `lammitysHinnat.js`, `lammitys-homey.js` ja
   `lammitysOhjaus.js suunnitelma()` Pythonilla. Vartija tests/test_porssiohjaus.py vertaa tulosta palvelimen laskemiin malliriveihin
   (tests/porssi-mallit.json, tehty työkalulla laskuhelposti tyokalut/porssi-simu/mallit.mjs). Ainoat erot:
   · katto on julkaistujen hintojen loppu (enintään 36 h), ei 6 h;
   · käyttöveden tavoite on kotona aina vähintään 55 °C (Nikon raja), palvelimella 50 °C.
🔴 PUUTTUVA HINTA EI OLE NOLLA. Tunti, jolta puuttuu yksikin vartti, ei saa tavoitetta, ja suunnitelma loppuu ensimmäiseen aukkoon.
   Kun hinnat loppuvat, aikataulu vanhenee ja moottori palauttaa laitteen omaan asetukseensa.
🔴 ENNUSTE EI OHJAA LÄMMITYSTÄ. Sitova suunnitelma tehdään vain julkaistuista hinnoista. Ennusteesta lasketaan erillinen ALUSTAVA näkymä
   (`alustava`), joka on merkitty arvioksi ja jota ei koskaan anneta moottorille.
🔴 YKSI OHJAAJA. Jos laitteella on toisen ohjaajan aikataulu (eri `kh`: Varttivahti), koti väistyy eikä kirjoita sen päälle.
🔴 VÄÄRÄ KELLO. Jos kodin kello on yli 10 min jäljessä hetkestä, jolloin palvelin toi hinnat, mitään ei suunnitella.
🔴 Ei uusia laitteita eikä uusia komentoja: vain `climate.*` ja `water_heater.*` tavoitelämpö, kuten ennen. Ei kompressoria, vastusta,
   puhallinta eikä lämmityskäyrää.
Puhdas: ei Home Assistantia, ei verkkoa, ei kelloa (nyt annetaan).
"""
from datetime import datetime, timedelta, timezone
import math
import re
from zoneinfo import ZoneInfo

HKI = ZoneInfo("Europe/Helsinki")
TUNTI = 3600
VARTTI = 900
KATTO_S = 36 * TUNTI                 # sitova suunnitelma enintään näin pitkälle (moottorin MAX_KESTO_KOTI_S)
ALUSTAVA_S = 7 * 24 * TUNTI          # ennusteesta laskettu näkymä enintään viikko
TURVA = (5.0, 35.0)
KAYTTOVESI = (55.0, 60.0)            # 🔴 ei koskaan alle 55 °C (legionella, Nikon raja) eikä yli 60 °C (palovamma)
KV_SIIRTO = 30.0                     # palvelimen tapa: käyttövesi lasketaan suunnittelijan 5–35 °C -välissä
OLETUS = {"nosto_c": 1.0, "lasku_c": 1.0, "lasku_max_h": 3}
OLETUS_KV = {"nosto_c": 5.0, "lasku_c": 5.0, "lasku_max_h": 3}
RAJAT = {"nosto_c": (0, 3), "lasku_c": (0, 3), "lasku_max_h": (1, 6)}
RAJAT_KV = {"nosto_c": (0, 10), "lasku_c": (0, 10), "lasku_max_h": (1, 6)}
MAX_SAANTOJA = 40
KELLO_VARA_S = 600
ENTITY = re.compile(r"^(climate|water_heater)\.[a-z0-9_]{1,80}$")
KH = re.compile(r"^[A-Za-z0-9_-]{1,80}$")
TIIVISTE = re.compile(r"^[A-Za-z0-9_-]{8,64}$")


class PorssiVirhe(Exception):
    """Hylätty sääntö. Viesti on syy-koodi."""


def on_kayttovesi(eid):
    return str(eid or "").startswith("water_heater.")


def _pyorista(x):
    """JavaScriptin Math.round: puolikas ylöspäin (Pythonin round pyöristää parilliseen)."""
    return math.floor(x + 0.5)


def paiva(t):
    return datetime.fromtimestamp(t, HKI).date()


def paivan_alku(pv):
    return int(datetime(pv.year, pv.month, pv.day, tzinfo=HKI).timestamp())


def paivan_tunnit(pv):
    """Suomen vuorokauden tunnit (23–25 kellonsiirtopäivinä)."""
    a, b = paivan_alku(pv), paivan_alku(pv + timedelta(days=1))
    return list(range(a, b, TUNTI))


def tuntihinnat(vartit):
    """[(vartin alku, snt | None)] → {tunnin alku: neljän vartin keskiarvo}. Tunti, jolta puuttuu yksikin vartti, jää pois."""
    ryhmat = {}
    for t, snt in vartit or []:
        if snt is None or isinstance(snt, bool) or not isinstance(snt, (int, float)) or snt != snt or t % VARTTI:
            continue
        ryhmat.setdefault(int(t) // TUNTI * TUNTI, {})[int(t)] = float(snt)
    return {t: sum(m.values()) / 4 for t, m in ryhmat.items() if len(m) == 4}


def hintaluokat(th, paivat, halpa_raja=None, kallis_raja=None):
    """Kopio: lammitysHinnat.js hintaluokat(). Täysi päivä: kallein neljännes kallis, halvin halpa; käyttäjän kiinteät rajat päälle."""
    ulos = {}
    for pv in paivat:
        kaikki = paivan_tunnit(pv)
        taysi = all(t in th for t in kaikki)
        if taysi:
            jarj = sorted(kaikki, key=lambda t: (th[t], t))
            n = max(1, _pyorista(len(kaikki) / 4))
            halvat, kalliit = set(jarj[:n]), set(jarj[-n:])
            for t in kaikki:
                ulos[t] = "kallis" if t in kalliit else "halpa" if t in halvat else "keski"
        for t in kaikki:
            if t not in th:
                continue
            h = th[t]
            if kallis_raja is not None and h >= kallis_raja:
                ulos[t] = "kallis"
            elif halpa_raja is not None and h <= halpa_raja:
                ulos[t] = "halpa"
            elif not taysi:
                ulos[t] = None
    return ulos


def rajaa_askel(x, ala, yla, askel):
    """Kopio: lammitys-homey.js rajaaAskel()."""
    if not ala <= yla:
        return None
    v = min(yla, max(ala, x))
    if askel and askel > 0:
        v = _pyorista(v / askel) * askel
        if v < ala - 1e-9:
            v += askel
        if v > yla + 1e-9:
            v -= askel
        if v < ala - 1e-9 or v > yla + 1e-9:
            return None
    return _pyorista(v * 100) / 100


def tunnin_tavoite(a, luokka, laskuja):
    """Kopio: lammitys-homey.js tunninTavoite() ilman Poissa-kaistaa (palvelimen pörssiohjaus ei käytä sitä). → (toimenpide, tavoite, syy)."""
    if a.get("perus_c") is None:
        return ("ei", None, "ei_asetuksia")
    if luokka not in ("halpa", "keski", "kallis"):
        return ("ei", None, "ei_suunnitelmaa")
    ala = max(TURVA[0], a["min_c"] if a.get("min_c") is not None else TURVA[0])
    yla = min(TURVA[1], a["max_c"] if a.get("max_c") is not None else TURVA[1])

    def tulos(x, toimenpide, syy):
        v = rajaa_askel(x, ala, yla, 0.5)
        return ("ei", None, "ei_sallittua") if v is None else (toimenpide, v, syy)

    if luokka == "halpa" and a["nosto_c"] > 0:
        return tulos(a["perus_c"] + a["nosto_c"], "nosta", "halpa_tunti")
    if luokka == "kallis" and a["lasku_c"] > 0:
        if laskuja >= a["lasku_max_h"]:
            return tulos(a["perus_c"], "perus", "lasku_tauko")
        return tulos(a["perus_c"] - a["lasku_c"], "laske", "kallis_tunti")
    return tulos(a["perus_c"], "perus", "perustaso")


def suunnitelma(s, th, nyt, katto_s=KATTO_S, kv_min=KAYTTOVESI[0], laite_max=None):
    """Kopio: lammitysOhjaus.js suunnitelma(). `s` = sääntö, `th` = tuntihinnat(). → {jaksot, tunnit, voimassa_asti} (ajat epoch-sekunteina) tai None.
    `laite_max` = varaajan oma enimmäislämpö: tavoite ei ylitä sitä.
    Laskun enimmäiskesto pätee keskiyön yli, kun eilisen hinnat ovat mukana (kodin varastossa ne ovat aina)."""
    kv = on_kayttovesi(s["entity_id"])
    ol = OLETUS_KV if kv else OLETUS
    siirto = KV_SIIRTO if kv else 0.0
    a = {"perus_c": s["perus_c"] - siirto, "min_c": None if s.get("min_c") is None else s["min_c"] - siirto,
         "max_c": None if s.get("max_c") is None else s["max_c"] - siirto,
         "nosto_c": s["nosto_c"] if s.get("nosto_c") is not None else ol["nosto_c"],
         "lasku_c": s["lasku_c"] if s.get("lasku_c") is not None else ol["lasku_c"],
         "lasku_max_h": s["lasku_max_h"] if s.get("lasku_max_h") is not None else ol["lasku_max_h"]}
    if not th:
        return None
    h0 = int(nyt // TUNTI * TUNTI)
    raja = h0 + katto_s
    tanaan = paiva(nyt)
    alku_pv, eilinen = paivan_alku(tanaan), tanaan - timedelta(days=1)
    eilinen_alku = paivan_alku(eilinen)
    on_eilinen = any(t in th for t in range(eilinen_alku, alku_pv, TUNTI))
    paivat = ([eilinen] if on_eilinen else []) + [tanaan] + ([paiva(nyt + 24 * TUNTI)] if paiva(nyt + 24 * TUNTI) != tanaan else [])
    luokat = hintaluokat(th, paivat, s.get("halpa_raja_snt"), s.get("kallis_raja_snt"))
    kaikki, n = [], 0
    t = eilinen_alku if on_eilinen else alku_pv
    while t < nyt + 36 * TUNTI:
        if t in luokat or t in th:
            toimenpide, tavoite, syy = tunnin_tavoite(a, luokat.get(t), n)
            n = n + 1 if toimenpide == "laske" else 0
            if kv and tavoite is not None:
                tavoite = min(KAYTTOVESI[1], KAYTTOVESI[1] if laite_max is None else laite_max, max(kv_min, _pyorista((tavoite + siirto) * 100) / 100))
            kaikki.append({"alku": t, "hintaluokka": luokat.get(t), "hinta_snt": th.get(t), "tavoite": tavoite, "syy": syy})
        t += TUNTI
    jaksot, tunnit = [], []
    for x in kaikki:
        if x["alku"] < h0 or x["alku"] >= raja or x["tavoite"] is None:
            continue
        odotettu = jaksot[-1]["alku"] + TUNTI if jaksot else h0
        if x["alku"] != odotettu:
            break   # aukko: tunnille, jonka hintaa ei tiedetä, ei ohjata
        jaksot.append({"alku": x["alku"], "tila": "kayttovesi" if kv else "lammitys", "tavoite": x["tavoite"]})
        tunnit.append(x)
    if not jaksot:
        return None
    return {"jaksot": jaksot, "tunnit": tunnit, "voimassa_asti": jaksot[-1]["alku"] + TUNTI,
            "vuorokaudet": [x for x in kaikki if x["tavoite"] is not None and x["alku"] >= alku_pv]}


def alustava(s, th, ennuste, nyt, varasto_h=24, laite_max=None):
    """ALUSTAVA näkymä ennusteesta (Niko 1.1.2027 klo 12.14): sama sääntö tunneille, joilta on vain ennuste. Ei koskaan ohjaa mitään.
    `ennuste` = {tunnin alku: snt}. Julkaistu hinta voittaa aina ennusteen. Lämmitys ja käyttövesi varastoivat enintään noin vuorokauden,
    joten näkymä lasketaan vain `varasto_h` tuntia julkaistun jakson yli: pidemmällä arviolla ei ole niille käyttöä. → [{alku, tavoite, syy, ennuste: True}]."""
    sitova = suunnitelma(s, th, nyt)
    loppu = sitova["voimassa_asti"] if sitova else int(nyt // TUNTI * TUNTI)
    raja = min(loppu + varasto_h * TUNTI, int(nyt) + ALUSTAVA_S)
    yhd = {t: v for t, v in (ennuste or {}).items() if loppu <= t < raja and isinstance(v, (int, float)) and v == v}
    yhd.update(th)   # julkaistu korvaa ennusteen
    paivat = sorted({paiva(t) for t in yhd if t >= loppu})
    if not paivat:
        return []
    luokat = hintaluokat(yhd, paivat, s.get("halpa_raja_snt"), s.get("kallis_raja_snt"))
    kv = on_kayttovesi(s["entity_id"])
    ol, siirto = (OLETUS_KV if kv else OLETUS), (KV_SIIRTO if kv else 0.0)
    a = {"perus_c": s["perus_c"] - siirto, "min_c": None if s.get("min_c") is None else s["min_c"] - siirto,
         "max_c": None if s.get("max_c") is None else s["max_c"] - siirto,
         **{k: s[k] if s.get(k) is not None else ol[k] for k in ("nosto_c", "lasku_c", "lasku_max_h")}}
    ulos, n, t = [], 0, loppu
    while t < raja and t in yhd and luokat.get(t) is not None:
        toimenpide, tavoite, syy = tunnin_tavoite(a, luokat[t], n)
        n = n + 1 if toimenpide == "laske" else 0
        if tavoite is None:
            break
        if kv:
            tavoite = min(KAYTTOVESI[1], KAYTTOVESI[1] if laite_max is None else laite_max, max(KAYTTOVESI[0], tavoite + siirto))
        ulos.append({"alku": t, "tavoite": tavoite, "syy": syy, "ennuste": t not in th})
        t += TUNTI
    return ulos


# ── Säännöt ja päätös ─────────────────────────────────────────────────────

def _num(x, ala, yla, pakko=False):
    if x is None and not pakko:
        return None
    if isinstance(x, bool) or not isinstance(x, (int, float)) or x != x or not ala <= x <= yla:
        raise PorssiVirhe("saanto_ei_kelpaa")
    return float(x)


def puhdista_saanto(x):
    """Palvelimen sääntö kodin muotoon. Kelvoton → PorssiVirhe (koko toimitus hylätään, palvelin jatkaa ohjaamista)."""
    if not isinstance(x, dict) or not isinstance(x.get("entity_id"), str) or not ENTITY.match(x["entity_id"]):
        raise PorssiVirhe("entiteetti_ei_kelpaa")
    if not isinstance(x.get("kh"), str) or not KH.match(x["kh"]) or not isinstance(x.get("tiiviste"), str) or not TIIVISTE.match(x["tiiviste"]):
        raise PorssiVirhe("saanto_ei_kelpaa")
    kv = on_kayttovesi(x["entity_id"])
    r = RAJAT_KV if kv else RAJAT
    ala, yla = (50.0, KAYTTOVESI[1]) if kv else TURVA   # palvelin sallii käyttövedelle 50 °C; koti nostaa tavoitteen silti vähintään 55 °C:seen
    s = {"entity_id": x["entity_id"], "kh": x["kh"], "tiiviste": x["tiiviste"],
         "perus_c": _num(x.get("perus_c"), ala, yla, True), "min_c": _num(x.get("min_c"), ala, yla), "max_c": _num(x.get("max_c"), ala, yla),
         "nosto_c": _num(x.get("nosto_c"), *r["nosto_c"]), "lasku_c": _num(x.get("lasku_c"), *r["lasku_c"]),
         "lasku_max_h": _num(x.get("lasku_max_h"), *r["lasku_max_h"]),
         "halpa_raja_snt": _num(x.get("halpa_raja_snt"), -500, 1000), "kallis_raja_snt": _num(x.get("kallis_raja_snt"), -500, 1000),
         "ohita_asti": _num(x.get("ohita_asti"), 0, 4e9)}
    if s["lasku_max_h"] is not None:
        s["lasku_max_h"] = int(s["lasku_max_h"])
    if s["min_c"] is not None and s["max_c"] is not None and s["min_c"] > s["max_c"]:
        raise PorssiVirhe("saanto_ei_kelpaa")
    return s


class Porssiohjaus:
    """Kodin säännöt ja niiden tila. `data` = aiemmin `talteen()`-metodilla tallennettu sanakirja."""

    def __init__(self, data=None):
        d = data if isinstance(data, dict) else {}
        self.versio = d.get("versio") if isinstance(d.get("versio"), int) and not isinstance(d.get("versio"), bool) else 0
        self.saannot, self.tilat = {}, {}
        self.laite_max = {}   # varaajan oma enimmäislämpö viime kierrokselta (ei levylle)
        for x in d.get("saannot") if isinstance(d.get("saannot"), list) else []:
            try:
                s = puhdista_saanto(x)
            except PorssiVirhe:
                continue   # rikkinäinen rivi ei ohjaa
            self.saannot[s["entity_id"]] = s
        for eid, t in (d.get("tilat") if isinstance(d.get("tilat"), dict) else {}).items():
            if eid in self.saannot and isinstance(t, dict):
                self.tilat[eid] = {k: t.get(k) for k in ("tila", "syy", "asti", "aika")}

    def talteen(self):
        return {"versio": self.versio, "saannot": list(self.saannot.values()), "tilat": self.tilat}

    def aseta(self, versio, saannot):
        """Koko kodin sääntölista kerralla. → poistuneet entiteetit (niiden oma aikataulu puretaan). Tyhjä lista = palvelin ottaa ohjauksen takaisin."""
        if isinstance(versio, bool) or not isinstance(versio, int) or versio < 0:
            raise PorssiVirhe("versio_ei_kelpaa")
        if versio < self.versio:
            raise PorssiVirhe("vanhentunut_versio")
        if not isinstance(saannot, list) or len(saannot) > MAX_SAANTOJA:
            raise PorssiVirhe("saannot_ei_kelpaa")
        uudet = {}
        for x in saannot:
            s = puhdista_saanto(x)
            if s["entity_id"] in uudet:
                raise PorssiVirhe("saannot_ei_kelpaa")
            uudet[s["entity_id"]] = s
        pois = [(eid, s["kh"]) for eid, s in self.saannot.items() if eid not in uudet]
        vanhat = {eid: s["tiiviste"] for eid, s in self.saannot.items()}
        self.versio, self.saannot = versio, uudet
        self.tilat = {eid: t for eid, t in self.tilat.items() if eid in uudet and vanhat.get(eid) == uudet[eid]["tiiviste"]}   # muuttunut sääntö lasketaan uudelleen
        return pois

    def paata(self, eid, th, nyt, aikataulu, haettu=None):
        """Mitä tälle laitteelle tehdään nyt. `aikataulu` = moottorin rivi {kh, voimassa_asti} tai None. → ("aseta", suunnitelma) | ("poista", syy) | ("ei", syy)."""
        s = self.saannot[eid]
        oma = aikataulu is not None and aikataulu.get("kh") == s["kh"]
        if aikataulu is not None and not oma:
            return self._kirjaa(eid, ("ei", "vieras_ohjaaja"), nyt)
        if haettu is not None and nyt < haettu - KELLO_VARA_S:
            return self._kirjaa(eid, ("ei", "kello_vaarassa"), nyt)
        if s.get("ohita_asti") and s["ohita_asti"] > nyt:
            return self._kirjaa(eid, ("poista", "ohitettu") if oma else ("ei", "ohitettu"), nyt)
        m = self.laite_max.get(eid)
        if m is not None and m < KAYTTOVESI[0]:
            return self._kirjaa(eid, ("poista", "laitteen_max_alle_55") if oma else ("ei", "laitteen_max_alle_55"), nyt)   # 🔴 alle 55 °C:seen ei ohjata
        p = suunnitelma(s, th, nyt, laite_max=m)
        if p is None:
            return self._kirjaa(eid, ("ei", "ei_hintoja"), nyt)   # oma aikataulu vanhenee itse, ja moottori palauttaa laitteen
        # Sama suunnitelma on jo moottorilla (tulevat tunnit ja loppu täsmäävät): ei uutta lähetystä. Vain muuttuneet hinnat muuttavat aikataulua.
        h0 = p["jaksot"][0]["alku"]
        if oma and aikataulu.get("voimassa_asti") == p["voimassa_asti"] and \
                [(j["alku"], j["tavoite"]) for j in aikataulu.get("jaksot") or [] if j["alku"] >= h0] == [(j["alku"], j["tavoite"]) for j in p["jaksot"]]:
            return self._kirjaa(eid, ("ei", "ajossa"), nyt, p)
        return ("aseta", p)

    def _kirjaa(self, eid, tulos, nyt, p=None):
        self.tilat[eid] = {"tila": "ajossa" if tulos[1] == "ajossa" else "odottaa", "syy": None if tulos[1] == "ajossa" else tulos[1],
                           "asti": p["voimassa_asti"] if p else None, "aika": nyt}
        return tulos

    def asetettu(self, eid, p, nyt, virhe=None):
        self.tilat[eid] = {"tila": "virhe" if virhe else "ajossa", "syy": virhe, "asti": None if virhe else p["voimassa_asti"], "aika": nyt}

    def sitova(self, eid, th, nyt):
        """Sitova tavoite tunneittain sovelluksen näkymälle: sama suunnitelma, jota moottori ajaa. Tyhjä, kun koti ei ohjaa laitetta nyt."""
        if (self.tilat.get(eid) or {}).get("tila") != "ajossa":
            return []
        p = suunnitelma(self.saannot[eid], th, nyt, laite_max=self.laite_max.get(eid))
        return [{"alku": x["alku"], "tavoite": x["tavoite"], "syy": x["syy"], "hinta_snt": None if x["hinta_snt"] is None else round(x["hinta_snt"], 3)} for x in p["tunnit"]] if p else []

    def kuvaus(self, nyt):
        """Kuittaus palvelimelle: palvelin lopettaa oman ohjauksensa vain laitteelle, jonka `tiiviste` on sama ja `tila` on ajossa."""
        return {"versio": self.versio, "nyt": nyt, "saannot": [
            {"entity_id": eid, "tiiviste": s["tiiviste"], **{k: (self.tilat.get(eid) or {}).get(k) for k in ("tila", "syy", "asti", "aika")}}
            for eid, s in sorted(self.saannot.items())]}


def aja(p, moottori, th, nyt, laite_fn, haettu=None):
    """Yksi kierros kaikille säännöille: suunnitelma moottorille (lammitysaikataulu.LammitysAikataulut) tai väistyminen. Puhdas: HA-kerros ja testit ajavat tämän.
    → palautustoimet (ohitetun säännön aikataulun purku), jotka HA-kerros tekee kuten moottorin muutkin toimet."""
    try:
        from .lammitysaikataulu import LammitysVirhe, iso
    except ImportError:   # testit tuovat moduulit ilman pakettia
        from lammitysaikataulu import LammitysVirhe, iso

    toimet = []
    for eid in list(p.saannot):
        if on_kayttovesi(eid):
            m = (laite_fn(eid) or {}).get("max_temp")
            p.laite_max[eid] = float(m) if isinstance(m, (int, float)) and not isinstance(m, bool) else None
        tulos = p.paata(eid, th, nyt, moottori.a.get(eid), haettu)
        if tulos[0] == "poista":
            toimet += moottori.poista(eid)
        elif tulos[0] == "aseta":
            s = tulos[1]
            try:
                moottori.aseta(eid, p.saannot[eid]["kh"], max(int(nyt), (moottori.a.get(eid) or {}).get("versio", 0)), iso(s["voimassa_asti"]),
                               [{"alku": iso(j["alku"]), "tila": j["tila"], "tavoite": j["tavoite"]} for j in s["jaksot"]],
                               laite_fn(eid), nyt, katto_s=KATTO_S, max_jaksoja=40)
                p.asetettu(eid, s, nyt)
            except LammitysVirhe as e:
                p.asetettu(eid, s, nyt, str(e))   # esim. laite poissa tai tavoite laitteen rajojen ulkopuolella: ei ohjata, palvelin näkee syyn
    return toimet


def luovuta(p, moottori, pois, nyt, jatkaa=(), katto_s=6 * TUNTI):
    """Sääntö poistui kotoa. Syy ratkaisee (katselmus 1.1.2027):
    · Palvelin ottaa ohjauksen takaisin (`jatkaa`): kodin oma aikataulu lyhennetään palvelimen 6 h kattoon, ja palvelimen seuraava aikataulu korvaa sen ilman katkoa.
      Versio lasketaan enintään listan versioon (palvelimen kello), jotta edellä oleva kodin kello ei saa moottoria hylkäämään palvelimen aikataulua.
    · Kaikki muu (käyttäjä sammutti, laite poistettiin tai vaihtoi kotia): aikataulu poistetaan heti ja laite palaa omaan asetukseensa. → palautustoimet."""
    toimet = []
    for eid, kh in pois:
        r = moottori.a.get(eid)
        if r is None or r.get("kh") != kh:
            continue   # toisen ohjaajan aikatauluun ei kosketa
        if eid in jatkaa:
            r["voimassa_asti"] = min(r["voimassa_asti"], nyt + katto_s)
            r["versio"] = min(r["versio"], p.versio)
        else:
            toimet += moottori.poista(eid)
    return toimet
