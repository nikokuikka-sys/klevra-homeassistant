"""🌡 Talon laitteiden asetus napista tai ehdotuksesta (`talo_asetus`, Niko 31.12.2026): puhtaat säännöt, ei Home Assistantia. HA-kerros: taloasetus_ha.py.

Kohteet: ilmanvaihdon tuloilman tavoite kolmelle profiilille, suodattimen vaihtopäivä ja lämpöpumpun käyttöveden tavoite. Muuta ei voi asettaa.
🔴 Käyttövesi 55–60 °C, ei koskaan alle 55 (legionella), ei myöskään palautuksessa.
🔴 Tuloilma 15–20 °C; palautus käyttäjän aiempaan arvoon 10–25 °C.
🔴 `nyt` = arvo, jonka käyttäjä näki. Jos kodin arvo on eri, mitään ei kirjoiteta (`arvo_muuttunut`).
Enintään 4 kirjoitusta kohdetta kohden 24 tunnissa; palautus ja suodattimen kuittaus eivät kuluta kiintiötä eivätkä esty.
"""
from __future__ import annotations

import math
import re
from collections import namedtuple
from datetime import date, timedelta

VALLOX, VICARE = "vallox", "vicare"
SUODATIN, KAYTTOVESI = "iv_suodatin_vaihdettu", "lp_kayttovesi"

#: alusta = integraatio, avain = rekisterin translation_key (None = domain riittää), rajat °C, palautus = rajat palautuksessa.
Kohde = namedtuple("Kohde", "alusta domain avain rajat palautus")
KOHTEET = {
    "iv_tuloilma_koti": Kohde(VALLOX, "number", "supply_air_target_home", (15, 20), (10, 25)),
    "iv_tuloilma_poissa": Kohde(VALLOX, "number", "supply_air_target_away", (15, 20), (10, 25)),
    "iv_tuloilma_tehostus": Kohde(VALLOX, "number", "supply_air_target_boost", (15, 20), (10, 25)),
    SUODATIN: Kohde(VALLOX, "date", "filter_change_date", None, None),
    KAYTTOVESI: Kohde(VICARE, "water_heater", None, (55, 60), (55, 60)),
}

KIRJOITUKSIA_MAX = 4
JAKSO_S = 24 * 3600
SUODATIN_TAAKSE_PV = 30
SUODATIN_TARKISTUS_S = 10 * 60      # kone voi palauttaa vanhan päivän sähkökatkon jälkeen
SUODATIN_YRITYKSIA = 6              # kone irti tai hälytys kesken: tarkistus siirtyy 10 min kerrallaan, enintään näin monta kertaa

Pyynto = namedtuple("Pyynto", "kohde arvo nyt palautus")


class TaloAsetusVirhe(Exception):
    """Syykoodi palvelimelle, `tiedot` kulkee vastaukseen."""

    def __init__(self, syy, tiedot=None):
        super().__init__(syy)
        self.tiedot = tiedot or {}


def luku(x):
    """Äärellinen luku tai None. Kokonaisluku ilman desimaaleja (18.0 → 18), muuten yksi desimaali."""
    if isinstance(x, bool) or x is None:
        return None
    try:
        f = float(x)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(f):
        return None
    f = round(f, 1)
    return int(f) if f == int(f) else f


def paiva(x):
    """`VVVV-KK-PP` samana tekstinä tai None."""
    if not isinstance(x, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", x):
        return None
    try:
        return date.fromisoformat(x).isoformat()
    except ValueError:
        return None


def tarkista(tiedot, tanaan):
    """Palvelimen pyyntö → Pyynto tai TaloAsetusVirhe. `tanaan` = kodin tämä päivä (date)."""
    t = tiedot if isinstance(tiedot, dict) else {}
    nimi = t.get("kohde")
    k = KOHTEET.get(nimi) if isinstance(nimi, str) else None
    if k is None:
        raise TaloAsetusVirhe("kohde_ei_kelpaa")
    palautus = t.get("palautus")
    if palautus is not None and not isinstance(palautus, bool):
        raise TaloAsetusVirhe("arvo_ei_kelpaa")
    palautus = palautus is True
    arvo, nyt = t.get("arvo"), t.get("nyt")
    if nimi == SUODATIN:
        arvo = paiva(arvo)
        if arvo is None or not tanaan - timedelta(days=SUODATIN_TAAKSE_PV) <= date.fromisoformat(arvo) <= tanaan:
            raise TaloAsetusVirhe("arvo_ei_kelpaa")
        if nyt is not None and paiva(nyt) is None:
            raise TaloAsetusVirhe("arvo_ei_kelpaa")
        return Pyynto(nimi, arvo, nyt, palautus)
    ala, yla = k.palautus if palautus else k.rajat
    if isinstance(arvo, bool) or not isinstance(arvo, int) or not ala <= arvo <= yla:
        raise TaloAsetusVirhe("arvo_ei_kelpaa")
    if not isinstance(nyt, (int, float)) or luku(nyt) is None:
        raise TaloAsetusVirhe("arvo_ei_kelpaa")
    return Pyynto(nimi, arvo, luku(nyt), palautus)


def muutetaanko(p, kodin_arvo):
    """True = kirjoitetaan, False = kodissa on jo sama arvo. Käyttäjän näkemä arvo on vanhentunut → `arvo_muuttunut`."""
    if p.nyt is not None and p.nyt != kodin_arvo:
        raise TaloAsetusVirhe("arvo_muuttunut", {"nyt": kodin_arvo})
    return p.arvo != kodin_arvo


def kuluttaa(p):
    """Kuluuko kirjoituksesta kiintiötä."""
    return not p.palautus and p.kohde != SUODATIN


class Kiintio:
    """Kirjoitusten ajat kohteittain (epoch s) viimeisen vuorokauden ajalta."""

    def __init__(self, talteen=None):
        self.ajat = {}
        for k, v in (talteen if isinstance(talteen, dict) else {}).items():
            if k in KOHTEET and isinstance(v, list):
                self.ajat[k] = [int(a) for a in v if isinstance(a, (int, float)) and not isinstance(a, bool)]

    def _voimassa(self, kohde, nyt):
        # Tulevaisuuden aika = kello oli väärässä: se ei saa estää muutoksia pysyvästi.
        return [a for a in self.ajat.get(kohde, []) if nyt - JAKSO_S < a <= nyt + 60]

    def varaa(self, p, nyt):
        """Kirjaa kirjoitus ennen sen lähettämistä. Täynnä → `raja_taynna`."""
        if not kuluttaa(p):
            return
        ajat = self._voimassa(p.kohde, nyt)
        if len(ajat) >= KIRJOITUKSIA_MAX:
            raise TaloAsetusVirhe("raja_taynna")
        self.ajat[p.kohde] = [*ajat, int(nyt)]


def odottava(raaka):
    """Levyltä luettu suodattimen tarkistus tai None: {arvo, vanha, klo, yritys}."""
    r = raaka if isinstance(raaka, dict) else {}
    klo, yritys = r.get("klo"), r.get("yritys")
    if paiva(r.get("arvo")) is None or luku(klo) is None:
        return None
    return {"arvo": r["arvo"], "vanha": paiva(r.get("vanha")), "klo": int(klo), "yritys": yritys if isinstance(yritys, int) else 0}


def siirra(o, nyt):
    """Kone ei vastaa tai hälytys on kesken: tarkistus uudelleen 10 min kuluttua. None = yritykset on käytetty."""
    if o["yritys"] + 1 >= SUODATIN_YRITYKSIA:
        return None
    return {**o, "klo": int(nyt) + SUODATIN_TARKISTUS_S, "yritys": o["yritys"] + 1}


def palautuiko_vanha(o, kodin_arvo):
    """Palauttiko kone juuri sen päivän, joka siinä oli ennen kuittausta? Muu päivä on jonkun oma muutos: siihen ei kosketa."""
    return kodin_arvo != o["arvo"] and kodin_arvo == o["vanha"]
