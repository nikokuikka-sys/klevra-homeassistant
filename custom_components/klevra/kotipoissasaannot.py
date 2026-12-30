"""Kotona/Poissa ja läsnäolo, säännöt ilman Home Assistantia (1.25.0, Niko 15.12.2026).

Malli: Varttivahdin Koti/Poissa ja Läsnäolo (Lasnaolo.swift, KotiPoissaKortti.swift).
  · Puhelin ilmoittaa vain «kotona» tai «poissa» (alueen raja puhelimessa). Tunnisteet: laite_id ja nimi.
    🔴 Ei koordinaatteja eikä sijaintia: niitä ei oteta vastaan eikä tallenneta.
  · Joku kotona → Kotona. Kaikki poissa ja viimeisestä lähdöstä lähtöviive kulunut → Poissa.
  · Käsin asetettu tila pysyy, kunnes jonkun jäsenen tila seuraavan kerran vaihtuu.
  · Puhelin kertoo tapahtuman ajan (`aika`). Käsin tehtyä valintaa vanhempi tai jäsenen aiempaa ilmoitusta vanhempi tapahtuma ei muuta tilaa.
    Vanha sovellus ei kerro aikaa: silloin järjestys on vastaanoton järjestys, kuten ennen.
  · Jäsenen poisto ei aja toimia: tila lasketaan vasta seuraavasta puhelimen ilmoituksesta.
  · Siirtymät palauttavat toimet; HA-kerros (kotipoissa.py) tekee ne:
      ("valot_pois", None) · ("lampo_alas", °C) · ("lampo_palauta", None) · ("halytin_poissa", None)
      1.172.0: ("laitteet_lahto", None) toimen valot_pois tilalla, kun laiteasetuksia on käytössä, ja ("laitteet_tulo", None) (poissalaitteet.py)
  · 🔴 Saapuminen on vain saman puhelimen vaihtuminen poissa → kotona. Uusi puhelin, toisto, vanha tieto, käsin valittu Kotona ja käynnistys eivät ole saapumisia.
"""
from datetime import datetime, timezone
import re

from . import poissalaitteet

SEURA_S = 120                         # 🎵 samassa autossa tulevien puhelimet ilmoittavat peräkkäin (tulomusiikki.kelpaa)

TILAT = ("kotona", "poissa")
LAHTEET = ("kasin", "lasnaolo", "oletus")
LAITE_ID = re.compile(r"^[A-Za-z0-9-]{1,64}$")
MAX_JASENIA = 20
KELLOERO_S = 300                    # «kotona» ohitetaan vanhempana vain tätä pienemmällä erolla: puhelimen kello on voitu korjata taaksepäin (sama kuin palvelimella)
TULEVA_VARA_S = 300                 # puhelimen kello saa edistää näin paljon
VANHIN_TAPAHTUMA_S = 12 * 3600      # tätä vanhempi tapahtuma-aika ei ole luotettava
OLETUKSET = {
    "lahtoviive_min": 10,
    "valot_pois": True,
    "valot": [],
    "lampo_poissa_c": None,
    "termostaatit": [],
    "halytin_poissa": False,
    "esilammitys_min": 0,
}


class KotiPoissaVirhe(Exception):
    """Hylätty pyyntö. Viesti on syy-koodi (asetus_ei_kelpaa, tila_ei_kelpaa, …)."""


def iso(ts):
    return None if ts is None else datetime.fromtimestamp(float(ts), tz=timezone.utc).isoformat()


def lue_aika(x):
    """ISO-merkkijono → epoch-sekunnit, None → None. Aikavyöhykkeetön tulkitaan UTC:ksi."""
    if x is None or x == "":
        return None
    if not isinstance(x, str) or len(x) > 40:
        raise KotiPoissaVirhe("paluu_aika_ei_kelpaa")
    try:
        d = datetime.fromisoformat(x.replace("Z", "+00:00"))
    except ValueError:
        raise KotiPoissaVirhe("paluu_aika_ei_kelpaa") from None
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return d.timestamp()


def tapahtuman_aika(x, nyt):
    """Puhelimen tapahtuma-aika epoch-sekunteina, tai None = puuttuu tai ei luotettava."""
    try:
        t = lue_aika(x)
    except KotiPoissaVirhe:
        return None
    if t is None or not nyt - VANHIN_TAPAHTUMA_S <= t <= nyt + TULEVA_VARA_S:
        return None
    return min(t, nyt)


def _int(x, ala, yla):
    if isinstance(x, bool) or not isinstance(x, (int, float)) or x != int(x) or not ala <= x <= yla:
        raise KotiPoissaVirhe("asetus_ei_kelpaa")
    return int(x)


def _lista(x, domainit):
    if not isinstance(x, list) or len(x) > 50:
        raise KotiPoissaVirhe("asetus_ei_kelpaa")
    ulos = []
    for e in x:
        if not isinstance(e, str) or len(e) > 120 or "." not in e or e.split(".", 1)[0] not in domainit or " " in e:
            raise KotiPoissaVirhe("asetus_ei_kelpaa")
        if e not in ulos:
            ulos.append(e)
    return ulos


def tarkista_asetukset(a, vanhat=None):
    """Validoi osittainen asetus vanhojen päälle. Tuntematon kenttä tai väärä arvo → asetus_ei_kelpaa."""
    if not isinstance(a, dict):
        raise KotiPoissaVirhe("asetus_ei_kelpaa")
    ulos = {**poissalaitteet.oletukset(), **dict(vanhat or OLETUKSET)}
    for k, v in a.items():
        if k in poissalaitteet.UUDET:
            try:
                ulos[k] = poissalaitteet.tarkista(k, v)
            except poissalaitteet.LaiteVirhe as e:
                if e.kohde is None:
                    raise KotiPoissaVirhe(str(e)) from None
                raise
            continue
        if k not in OLETUKSET:
            raise KotiPoissaVirhe("asetus_ei_kelpaa")
        if k == "lahtoviive_min":
            ulos[k] = _int(v, 0, 120)
        elif k == "esilammitys_min":
            ulos[k] = _int(v, 0, 720)
        elif k in ("valot_pois", "halytin_poissa"):
            if not isinstance(v, bool):
                raise KotiPoissaVirhe("asetus_ei_kelpaa")
            ulos[k] = v
        elif k == "valot":
            ulos[k] = _lista(v, ("light", "switch"))
        elif k == "termostaatit":
            ulos[k] = _lista(v, ("climate",))
        elif k == "lampo_poissa_c":
            if v is None:
                ulos[k] = None
            elif isinstance(v, bool) or not isinstance(v, (int, float)) or not 5 <= float(v) <= 25:
                raise KotiPoissaVirhe("asetus_ei_kelpaa")
            else:
                ulos[k] = round(float(v), 1)
    return ulos


class KotiPoissa:
    def __init__(self, d=None):
        d = d if isinstance(d, dict) else {}
        self.tila = d.get("tila") if d.get("tila") in TILAT else "kotona"
        self.lahde = d.get("lahde") if d.get("lahde") in LAHTEET else "oletus"
        self.muutettu = d.get("muutettu")
        self.paluu_aika = d.get("paluu_aika")
        self.jasenet = {k: v for k, v in (d.get("jasenet") or {}).items() if isinstance(v, dict)}
        try:
            self.asetukset = tarkista_asetukset(d.get("asetukset") or {}, OLETUKSET)
        except KotiPoissaVirhe:
            self.asetukset = {**poissalaitteet.oletukset(), **OLETUKSET}
        # 💡 Uudet kentät omassa avaimessaan: jos kotiin palautetaan vanhempi Klevra, se hylkäisi tuntemattomat kentät ja nollaisi kaikki asetukset.
        for avain, arvo in (d.get("laiteasetukset") if isinstance(d.get("laiteasetukset"), dict) else {}).items():
            try:
                self.asetukset[avain] = poissalaitteet.tarkista(avain, arvo)
            except poissalaitteet.LaiteVirhe:
                pass                 # yksi rikkinäinen kenttä oletukseen, muut säilyvät
        self.laitetila = poissalaitteet.lue_tila(d.get("laitetila"))
        self.muistetut = {k: v for k, v in (d.get("muistetut") or {}).items() if isinstance(v, (int, float))}
        self.esilammitetty = bool(d.get("esilammitetty"))
        self.viimeisin = d.get("viimeisin") if isinstance(d.get("viimeisin"), dict) else None
        # 📍 Edellinen tila ja milloin se alkoi: paluun vastaus kertoo palvelimelle, milloin koti siirtyi Poissa-tilaan (lähtöviive kuluu kotona).
        e = d.get("edellinen")
        self.edellinen = e if isinstance(e, dict) and e.get("tila") in TILAT and isinstance(e.get("muutettu"), (int, float)) else None
        # Vanha tallenne: käsin valinnan aika on tilan muutosaika.
        self.kasin_aika = d.get("kasin_aika") or (self.muutettu if self.lahde == "kasin" else None)
        self.odota_ilmoitusta = bool(d.get("odota_ilmoitusta"))
        self.saapuminen = None       # 🎵 viimeisin ilmoitus oli saapuminen: {aika, id, tyhja, poissa_s, ennen} (tulomusiikki.py). Vain muistissa.
        self._tulijat = (0, [])      # tyhjä koti täyttyi: Unix-aika ja sen jälkeen saapuneet puhelimet

    def talteen(self):
        return {"tila": self.tila, "lahde": self.lahde, "muutettu": self.muutettu, "paluu_aika": self.paluu_aika,
                "jasenet": self.jasenet, "asetukset": {k: self.asetukset[k] for k in OLETUKSET}, "muistetut": self.muistetut,
                "esilammitetty": self.esilammitetty, "viimeisin": self.viimeisin, "edellinen": self.edellinen,
                "kasin_aika": self.kasin_aika, "odota_ilmoitusta": self.odota_ilmoitusta,
                "laiteasetukset": {k: self.asetukset[k] for k in poissalaitteet.UUDET}, "laitetila": self.laitetila}

    # ── Siirtymä ─────────────────────────────────────────────────────────────

    def _siirry(self, uusi, lahde, nyt):
        if uusi == self.tila:
            self.lahde = lahde
            return []
        if self.muutettu is not None:
            self.edellinen = {"tila": self.tila, "muutettu": self.muutettu}
        self.tila, self.lahde, self.muutettu = uusi, lahde, nyt
        a = self.asetukset
        toimet = []
        if uusi == "poissa":
            self.esilammitetty = False
            if poissalaitteet.kaytossa(a):
                toimet.append(("laitteet_lahto", None))
            elif a["valot_pois"]:
                toimet.append(("valot_pois", None))
            if a["lampo_poissa_c"] is not None and a["termostaatit"]:
                toimet.append(("lampo_alas", a["lampo_poissa_c"]))
            if a["halytin_poissa"]:
                toimet.append(("halytin_poissa", None))
        else:
            self.paluu_aika, self.esilammitetty = None, False
            if self.muistetut:
                toimet.append(("lampo_palauta", None))
        return toimet

    def automaattinen_tila(self, nyt):
        """Jäsenten mukainen tila, tai None (ei jäseniä / lähtöviive kesken)."""
        if not self.jasenet:
            return None
        if any(j.get("tila") == "kotona" for j in self.jasenet.values()):
            return "kotona"
        viimeisin_lahto = max(float(j.get("muutettu") or 0) for j in self.jasenet.values())
        return "poissa" if nyt - viimeisin_lahto >= self.asetukset["lahtoviive_min"] * 60 else None

    def _laske(self, nyt):
        if self.lahde == "kasin" or self.odota_ilmoitusta:
            return []
        t = self.automaattinen_tila(nyt)
        return self._siirry(t, "lasnaolo", nyt) if t else []

    # ── Pyynnöt ──────────────────────────────────────────────────────────────

    def kasin(self, tila, paluu_aika, nyt):
        if tila not in TILAT:
            raise KotiPoissaVirhe("tila_ei_kelpaa")
        paluu = lue_aika(paluu_aika) if tila == "poissa" else None
        toimet = self._siirry(tila, "kasin", nyt)
        self.kasin_aika, self.odota_ilmoitusta = nyt, False
        if tila == "poissa":
            if paluu != self.paluu_aika:
                self.esilammitetty = False
            self.paluu_aika = paluu
        return toimet

    def jasen(self, laite_id, nimi, tila, nyt, aika=None):
        """Puhelimen ilmoitus. `aika` = tapahtuman aika puhelimessa (ISO). Palauttaa (toimet, uusi_jasen)."""
        if not isinstance(laite_id, str) or not LAITE_ID.match(laite_id):
            raise KotiPoissaVirhe("laite_ei_kelpaa")
        if tila not in TILAT:
            raise KotiPoissaVirhe("tila_ei_kelpaa")
        n = (nimi if isinstance(nimi, str) else "").strip()[:40] or "Puhelin"
        uusi = laite_id not in self.jasenet
        if uusi and len(self.jasenet) >= MAX_JASENIA:
            raise KotiPoissaVirhe("liikaa_jasenia")
        vanha, lahde_ennen, self.saapuminen = self.jasenet.get(laite_id) or {}, self.lahde, None
        t = tapahtuman_aika(aika, nyt)
        if t is not None and vanha.get("tapahtui") is not None and t < vanha["tapahtui"] and (
                tila == "poissa" or vanha["tapahtui"] - t < KELLOERO_S):
            return [], False             # myöhässä perille tullut vanhempi tapahtuma
        muuttui = uusi or vanha.get("tila") != tila
        self.jasenet[laite_id] = {"nimi": n, "tila": tila, "muutettu": nyt if muuttui else vanha.get("muutettu", nyt),
                                  "tapahtui": t if t is not None else vanha.get("tapahtui")}
        ennen_kasin_valintaa = t is not None and self.kasin_aika is not None and t <= float(self.kasin_aika)
        if muuttui and self.lahde == "kasin" and not ennen_kasin_valintaa:
            self.lahde = "lasnaolo"      # käsin asetus väistyy jäsenen seuraavasta muutoksesta
        odotti = self.odota_ilmoitusta and (tila == "kotona" or t is not None)
        if odotti:
            self.odota_ilmoitusta = False
        ennen = self.tila
        toimet = self._laske(nyt) if muuttui or odotti else []
        tulo = self.asetukset["tulo"]
        tuore = aika is None or (t is not None and nyt - t <= poissalaitteet.TUORE_S)
        saapui = muuttui and not uusi and tila == "kotona" and tuore and not ennen_kasin_valintaa
        if saapui:
            muita = any(j.get("tila") == "kotona" for k, j in self.jasenet.items() if k != laite_id)
            tyhja = not muita and not (ennen == "kotona" and lahde_ennen == "kasin")
            if tyhja or not muita:
                self._tulijat = (nyt if tyhja else 0, [])
            alku, ennen_minua = self._tulijat
            self.saapuminen = {"aika": nyt if t is None else t, "id": laite_id, "poissa_s": nyt - float(vanha.get("muutettu") or nyt), "tyhja": tyhja,
                               "ennen": list(ennen_minua) if 0 <= nyt - alku <= SEURA_S else []}
            ennen_minua.append(laite_id)
        if tulo["paalla"] and tulo["valot"] and saapui and (tulo["kuka"] == "jokainen" or (ennen, self.tila) == ("poissa", "kotona")):
            toimet = [*toimet, ("laitteet_tulo", None)]
        return toimet, uusi

    def poista_jasen(self, laite_id):
        """Vanha puhelin pois. 🔴 Ei toimia eikä tilan muutosta poistosta: jos jäljelle jää vain «poissa»-jäseniä kodin ollessa
        Kotona, tila lasketaan vasta seuraavasta puhelimen ilmoituksesta."""
        if not isinstance(laite_id, str) or laite_id not in self.jasenet:
            raise KotiPoissaVirhe("jasenta_ei_ole")
        del self.jasenet[laite_id]
        if self.tila == "kotona" and self.jasenet and all(j.get("tila") == "poissa" for j in self.jasenet.values()):
            self.odota_ilmoitusta = True

    def aika(self, nyt):
        """Tick (30 s): lähtöviiveen umpeutuminen ja esilämmitys."""
        toimet = self._laske(nyt)
        a = self.asetukset
        if (self.tila == "poissa" and self.paluu_aika and a["esilammitys_min"] > 0 and not self.esilammitetty
                and nyt >= self.paluu_aika - a["esilammitys_min"] * 60):
            self.esilammitetty = True
            if self.muistetut:
                toimet.append(("lampo_palauta", None))
        return toimet

    def aseta(self, asetukset):
        self.asetukset = tarkista_asetukset(asetukset, self.asetukset)

    # ── Lämmön muisti (HA-kerros täyttää ja tyhjentää) ───────────────────────

    def muista(self, eid, lampo):
        if eid not in self.muistetut and isinstance(lampo, (int, float)):
            self.muistetut[eid] = float(lampo)

    def unohda(self):
        m, self.muistetut = self.muistetut, {}
        return m

    def kirjaa(self, nyt, teko, tulos):
        self.viimeisin = {"aika": nyt, "teko": teko, "tulos": tulos}

    def kuvaus(self, nyt=None):
        return {
            "tila": self.tila,
            "lahde": self.lahde,
            "muutettu": iso(self.muutettu),
            "edellinen": None if not self.edellinen else {"tila": self.edellinen["tila"], "muutettu": iso(self.edellinen["muutettu"])},
            "paluu_aika": iso(self.paluu_aika),
            "automaattinen": bool(self.jasenet),
            "jasenet": [{"id": k, "nimi": v.get("nimi"), "tila": v.get("tila"), "muutettu": iso(v.get("muutettu"))}
                        for k, v in sorted(self.jasenet.items(), key=lambda x: str(x[1].get("nimi")))],
            "asetukset": dict(self.asetukset),
            "viimeisin": None if not self.viimeisin else {"aika": iso(self.viimeisin.get("aika")),
                                                          "teko": self.viimeisin.get("teko"),
                                                          "tulos": self.viimeisin.get("tulos")},
        }
