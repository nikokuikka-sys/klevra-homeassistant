"""🔗 Kodin yhteysketju: internet-antenni (Starlink) → reititin → Home Assistant → Klevra (Niko 2.1.2027).

Kun netti on poikki, koti ei voi kertoa sitä Klevralle. Siksi katkot kirjataan täällä kotona ja kerrotaan, kun yhteys palaa.
Lähteet: antennin yhteys (integraatio starlink) ja reitittimen ulkoyhteys (integraatio upnp). Näyte otetaan joka kerta, kun silta kokoaa pyyntönsä,
myös katkon aikana. Sitä lyhyempi katko voi jäädä näkemättä.
🔴 Puuttuva tieto ei ole katko: tuntematon tila (unavailable) ei aloita eikä päätä katkoa.
🔴 Vain lajeja ja kestoja: ei osoitteita, ei sijaintia. Ajat ovat ikiä sekunteina, koska kodin kello voi olla väärässä.
Muisti on käynnissä olevan Home Assistantin muisti: uudelleenkäynnistys tyhjentää kirjan.
"""
from __future__ import annotations

import time
import uuid
from collections import deque

LAHTEET = ("antenni", "reititin")
ENINTAAN = 20
SAILYY_S = 24 * 3600
#: Antennin hälytykset, jotka voivat selittää katkon: integraation avain (unique_id:n loppu).
SYYT = ("currently_obstructed", "motors_stuck", "mast_near_vertical", "slow_ethernet", "thermal_throttle", "unexpected_location", "stowed")
AVAIN = "klevra_yhteysketju"


class Ketju:
    """Katkojen kirja. Puhdas: kello annetaan."""

    def __init__(self):
        self.auki = {}
        self.valmiit = deque(maxlen=ENINTAAN)
        self.nyt = {}

    def nayte(self, hetki, lahteet):
        """`lahteet` = {lahde: {"yhteys": True | False | None, "syyt": [avain]}}. Lähde, jota ei ole, jää pois."""
        self.nyt = {k: v.get("yhteys") for k, v in lahteet.items() if k in LAHTEET}
        for lahde in LAHTEET:
            x = lahteet.get(lahde)
            if x is None:
                continue
            yhteys, kesken = x.get("yhteys"), self.auki.get(lahde)
            if yhteys is False:
                if kesken is None:
                    kesken = self.auki[lahde] = {"tunnus": uuid.uuid4().hex[:16], "alku": hetki, "syyt": []}
                for s in x.get("syyt") or ():
                    if s in SYYT and s not in kesken["syyt"]:
                        kesken["syyt"].append(s)
            elif yhteys is True and kesken is not None:
                self.valmiit.append({**self.auki.pop(lahde), "lahde": lahde, "loppu": hetki})
        while self.valmiit and hetki - self.valmiit[0]["loppu"] > SAILYY_S:
            self.valmiit.popleft()

    def raportti(self, hetki):
        """Palvelimelle: päättyneet katkot ja kesken olevat. Tyhjä kirja → None."""
        rivit = [{"tunnus": k["tunnus"], "lahde": k["lahde"], "alkoi_s": int(hetki - k["alku"]), "kesti_s": int(k["loppu"] - k["alku"]), "syyt": list(k["syyt"])} for k in self.valmiit]
        rivit += [{"tunnus": k["tunnus"], "lahde": lahde, "alkoi_s": int(hetki - k["alku"]), "kesti_s": None, "syyt": list(k["syyt"])} for lahde, k in self.auki.items()]
        if not rivit and not self.nyt:
            return None
        return {"nyt": dict(self.nyt), "katkot": rivit}


def _tila(hass, eid):
    s = hass.states.get(eid)
    return None if s is None or s.state not in ("on", "off") else s.state == "on"


def lahteet(hass):
    """Antennin ja reitittimen yhteys Home Assistantin rekisteristä. Tunnistus integraatiosta ja tunnisteen lopusta, ei nimestä."""
    try:
        from homeassistant.helpers import entity_registry

        rivit = [r for r in entity_registry.async_get(hass).entities.values() if getattr(r, "platform", None) in ("starlink", "upnp") and not r.disabled_by]
    except Exception:  # noqa: BLE001 — rekisteri puuttuu (testi, käynnistys)
        return {}
    ulos = {}
    for r in rivit:
        dom, loppu = r.entity_id.partition(".")[0], str(r.unique_id)
        if r.platform == "starlink" and dom == "binary_sensor" and loppu.endswith("_connection"):
            ulos.setdefault("antenni", {"syyt": []})["yhteys"] = _tila(hass, r.entity_id)
        elif r.platform == "upnp" and dom == "binary_sensor" and loppu.endswith("_wan_status"):
            ulos.setdefault("reititin", {"syyt": []})["yhteys"] = _tila(hass, r.entity_id)
        elif r.platform == "starlink" and dom in ("binary_sensor", "switch"):
            for s in SYYT:
                if loppu.endswith("_" + s) and _tila(hass, r.entity_id) is True:
                    ulos.setdefault("antenni", {"syyt": []})["syyt"].append(s)
    return {k: v for k, v in ulos.items() if "yhteys" in v}


def raportti(hass):
    """Näyte ja raportti sillan pyyntöön. Virhe ei saa näkyä sillassa: None."""
    try:
        k = hass.data.setdefault(AVAIN, Ketju())
        hetki = time.monotonic()
        k.nayte(hetki, lahteet(hass))
        return k.raportti(hetki)
    except Exception:  # noqa: BLE001
        return None
