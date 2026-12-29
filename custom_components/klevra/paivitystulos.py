"""⬆️ PÄIVITYKSEN ASENNUKSEN LOPPUTULOS (Home 5, Niko build 1183: «Päivitä» ei vienyt laitetta uuteen versioon, ja sovellus näytti silti «onnistui»).

Juurisyy (luettu koodista): `update.install` ajettiin `blocking=False`. Komento palautti heti «aloitettu», ja HA:n virhe (laite unessa
tai offline, OTA epäonnistui, entiteetti ei tue asennusta) nielaistiin taustalla. Nyt asennus ajetaan taustatehtävässä `blocking=True`,
ja lopputulos luetaan: onnistui vasta kun asennettu versio on tavoiteversio.

Tämä moduuli on puhdas (ei Home Assistantia): syykoodit, tulosmuisti, «varattu»-sääntö ja erän tila.
🔴 Lokiin ja tuloksiin ei mene poikkeuksen tekstiä (voi sisältää osoitteen tai tunnuksen), vain syykoodi ja poikkeuksen luokan nimi.
"""
from __future__ import annotations

import itertools
import re

#: Yhden asennuksen aikaraja (Shellyn OTA kestää minuutteja; HA:n palvelukutsu odottaa asennuksen loppuun).
AIKARAJA_S = 1800
#: Palvelukutsun jälkeen odotetaan, että laite ilmoittaa uuden version (laite käynnistyy OTA:n jälkeen uudelleen).
VARMISTUS_ODOTUS_S = 180
VARMISTUS_VALI_S = 5
#: Home Assistant tekee yhden varmuuskopion kerrallaan ja hylkää muut heti. Kopion ottava päivitys odottaa vuoroaan näin kauan.
KOPIO_ODOTUS_S = 1800
KOPIO_VALI_S = 10
#: Erässä enintään näin monta laitetta (peräkkäin, yksi kerrallaan).
ERA_MAX = 30
ENTITEETTEJA_MAX = 200

SYYT = ("aikaraja", "laite_ei_vastaa", "laite_nukkuu", "tunnistautuminen", "asennus_epaonnistui", "versio_ei_vaihtunut",
        "ei_asennettavissa", "peruttu", "varmuuskopio_kesken", "versio_estetty")

#: Klevran oma itsepäivitys tulosmuistissa: vain muistissa, ei levyllä eikä rivinä.
ITSE = "klevra.itsepaivitys"

_juokseva = itertools.count(1)


def kopio_varattu(poikkeus) -> bool:
    """Hylkäsikö Home Assistant päivityksen siksi, että toinen varmuuskopio on kesken? Virhe voi olla kääritty toisen sisään."""
    for _ in range(5):
        if poikkeus is None:
            return False
        if "backup manager busy" in str(poikkeus).lower():
            return True
        poikkeus = poikkeus.__cause__ or poikkeus.__context__
    return False


def syykoodi(poikkeus) -> str:
    """Poikkeus → syykoodi. Vain luokan nimi ja tekstin avainsanat, ei tekstiä sellaisenaan."""
    if poikkeus is None:
        return "asennus_epaonnistui"
    nimi = type(poikkeus).__name__.lower()
    teksti = str(poikkeus).lower()
    h = nimi + " " + teksti
    if kopio_varattu(poikkeus):
        return "varmuuskopio_kesken"
    if "timeout" in h or "timed out" in h or "aikaraja" in h:
        return "aikaraja"
    if any(k in h for k in ("sleep", "battery", "nukku", "paristo")):
        return "laite_nukkuu"
    if any(k in h for k in ("auth", "password", "unauthorized", "401", "403", "credentials")):
        return "tunnistautuminen"
    if any(k in h for k in ("unavailable", "offline", "not connected", "disconnected", "unreachable", "connection", "connect", "refused", "no route")):
        return "laite_ei_vastaa"
    return "asennus_epaonnistui"


class Tulokset:
    """Entiteettikohtainen asennuksen tila. `muuttui` kutsutaan muutoksesta (paivitysjono.py tallentaa keskeneräiset levylle)."""

    def __init__(self):
        self._t: dict[str, dict] = {}
        self.muuttui = lambda: None

    def kaikki(self) -> dict:
        return {k: dict(v) for k, v in self._t.items()}

    def levylle(self) -> dict:
        """Keskeneräiset ja epäonnistuneet. 🔴 «peruttu» tallentuu keskeneräisenä: Home Assistant sammuu, ja asennus voi jatkua Supervisorissa."""
        ulos = {}
        for eid, t in self._t.items():
            if eid == ITSE:
                continue
            if t["tila"] == "kaynnissa" or (t["syy"] == "peruttu" and not t.get("palautettu")):
                ulos[eid] = {**t, "tila": "kaynnissa", "syy": None, "paattyi": None}
            elif t["tila"] == "epaonnistui":
                ulos[eid] = dict(t)
        return ulos

    def palauta(self, d, nyt: float, muisti_s: float) -> list:
        """Levyltä luettu tila muistiin. Palauttaa keskeneräiset. Tässä ajossa jo alkanut asennus voittaa levyn tiedon."""
        kesken = []
        for eid, t in (d.items() if isinstance(d, dict) else ()):
            if eid in self._t or len(self._t) >= ENTITEETTEJA_MAX or not isinstance(t, dict) or t.get("tila") not in ("kaynnissa", "epaonnistui"):
                continue
            if t["tila"] == "epaonnistui" and nyt - (t.get("paattyi") or 0) > muisti_s:
                continue
            self._t[eid] = {**{k: t.get(k) for k in ("tila", "syy", "alkoi", "paattyi", "ennen", "tavoite", "jalkeen")}, "palautettu": True}
            if t["tila"] == "kaynnissa":
                kesken.append(eid)
        return kesken

    def kaynnissa(self, eid: str) -> bool:
        t = self._t.get(eid)
        return bool(t and t["tila"] == "kaynnissa")

    def alku(self, eid: str, ennen, tavoite, nyt: float) -> bool:
        """Merkitsee asennuksen alkaneeksi. False, jos sama entiteetti on jo käynnissä."""
        if self.kaynnissa(eid):
            return False
        if len(self._t) >= ENTITEETTEJA_MAX and eid not in self._t:
            self._t.pop(next(iter(self._t)))
        self._t[eid] = {"tila": "kaynnissa", "syy": None, "alkoi": int(nyt), "paattyi": None,
                        "ennen": None if ennen is None else str(ennen), "tavoite": None if tavoite is None else str(tavoite), "jalkeen": None}
        self.muuttui()
        return True

    def odottaa(self, eid: str, arvo: bool, nyt: float) -> None:
        """Päivitys odottaa edellisen päivityksen tai varmuuskopion valmistumista. Kun vuoro tulee, asennuksen alkuaika on silloin."""
        t = self._t.get(eid)
        if t is None or t["tila"] != "kaynnissa" or bool(t.get("odottaa")) == arvo:
            return
        if arvo:
            t["odottaa"] = True
        else:
            t.pop("odottaa", None)
            t["alkoi"] = int(nyt)

    def loppu(self, eid: str, onnistui: bool, syy, nyt: float, jalkeen=None) -> None:
        t = self._t.get(eid)
        if t is None:
            return
        t.pop("odottaa", None)
        t.update(tila="onnistui" if onnistui else "epaonnistui", syy=None if onnistui else (syy if syy in SYYT else "asennus_epaonnistui"),
                 paattyi=int(nyt), jalkeen=None if jalkeen is None else str(jalkeen))
        self.muuttui()

    def unohda(self, eid: str) -> None:
        """Lopputulosta ei tiedetä tai sitä ei näytetä: rivi kertoo vain entiteetin oman tilan."""
        if self._t.pop(eid, None) is not None:
            self.muuttui()

    def hae(self, eid: str):
        t = self._t.get(eid)
        return dict(t) if t else None


# ── «Varattu»-sääntö ─────────────────────────────────────────────────────────

#: Ohjattavat entiteetit: tila, jossa laite on käytössä. Muu tila = ei käytössä.
_KAYTOSSA = {
    "switch": {"on"}, "light": {"on"}, "fan": {"on"}, "humidifier": {"on"}, "siren": {"on"},
    "cover": {"opening", "closing"}, "valve": {"opening", "closing"},
    "vacuum": {"cleaning", "returning"}, "lawn_mower": {"mowing", "returning"},
}
_POIS = {"off", "idle", "standby"}
TEHO_RAJA_W = 5.0


def _teho_w(tila, attr):
    if str(attr.get("device_class") or "") != "power":
        return None
    try:
        n = float(tila)
    except (TypeError, ValueError):
        return None
    return n * 1000 if str(attr.get("unit_of_measurement") or "").lower() == "kw" else n


def varattu(tilat) -> str | None:
    """Onko laite käytössä? `tilat`: [(entity_id, tila, attribuutit)] laitteen entiteeteistä.
    None = vapaa; muuten syykoodi («kaytossa», «kuormaa», «ei_tavoitettavissa», «tila_ei_tiedossa»).

    🔴 FAIL-CLOSED. Tyhjä lista = laitteen entiteettejä ei tiedetä → «tila_ei_tiedossa» (ei päivitetä erässä). Ohjattavan entiteetin
    `unknown` tai `unavailable` ei myöskään ole «vapaa». Laitteen voi silti päivittää rivin omalla napilla (käyttäjän oma päätös)."""
    tilat = list(tilat or [])
    if not tilat:
        return "tila_ei_tiedossa"
    syy = None
    for eid, tila, attr in tilat:
        domain = str(eid).split(".", 1)[0]
        attr = attr or {}
        if domain in _KAYTOSSA or domain in ("climate", "water_heater"):
            if tila == "unavailable":
                syy = syy or "ei_tavoitettavissa"
            elif tila in ("unknown", None):
                syy = syy or "tila_ei_tiedossa"
            elif domain in ("climate", "water_heater"):
                if tila not in _POIS:
                    return "kaytossa"
            elif tila in _KAYTOSSA[domain]:
                return "kaytossa"
        elif domain == "sensor":
            w = _teho_w(tila, attr)
            if w is not None and w > TEHO_RAJA_W:
                return "kuormaa"
    return syy


VARATUT_MAX = 500
_SYYKOODI = re.compile(r"[a-z_]{1,40}")


def varatut_kelpaa(v) -> bool:
    """Palvelimen `varatut`: {entiteetti: syykoodi}."""
    return (isinstance(v, dict) and len(v) <= VARATUT_MAX
            and all(isinstance(e, str) and isinstance(s, str) and _SYYKOODI.fullmatch(s) for e, s in v.items()))


# ── Erä ──────────────────────────────────────────────────────────────────────

class Era:
    """Yksi «Päivitä kaikki» -erä: kohteet ajetaan peräkkäin, ohitetuilla on syy."""

    def __init__(self, kohteet, ohitetut, nyt: float):
        self.id = next(_juokseva)
        self.kohteet = list(kohteet)[:ERA_MAX]
        self.ohitetut = [{"entiteetti": e, "syy": s} for e, s in ohitetut]
        self.tehty: list[dict] = []
        self.nyt = None
        self.tila = "kaynnissa" if self.kohteet else "valmis"
        self.alkoi = int(nyt)

    def kuvaus(self) -> dict:
        return {"era": self.id, "tila": self.tila, "kohteita": len(self.kohteet), "valmiita": len(self.tehty), "nyt": self.nyt,
                "tulokset": list(self.tehty), "ohitetut": list(self.ohitetut), "alkoi": self.alkoi}
