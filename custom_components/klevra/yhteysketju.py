"""🔗 Kodin yhteysketju: internet-antenni (Starlink) → reititin → Home Assistant → Klevra (Niko 2.1.2027).

Kun netti on poikki, koti ei voi kertoa sitä Klevralle. Siksi katkot kirjataan täällä kotona ja kerrotaan, kun yhteys palaa.
Lähteet: antennin yhteys (integraatio starlink) ja reitittimen ulkoyhteys (integraatio upnp). Näyte otetaan minuutin välein ja joka kerta, kun silta
kokoaa pyyntönsä, myös katkon aikana. Sitä lyhyempi katko voi jäädä näkemättä.
⚡ Kodin laitteen virta (lähde «koti», Niko 2.1.2027: «miksi yhteys on poikki»): kirja merkitsee levylle 5 minuutin välein, että laite on käynnissä, ja hallitun
sammutuksen erikseen. Jos merkki puuttuu ja laite itse on juuri käynnistynyt, siltä katkesi virta: alku on viimeinen merkki (tarkkuus 5 min), loppu käynnistys.
Pelkkä Home Assistantin kaatuminen ei ole virtakatko: silloin laite on ollut käynnissä koko ajan.
🔴 Puuttuva tieto ei ole katko: tuntematon tila (unavailable) ei aloita eikä päätä katkoa.
🔴 Vain lajeja ja kestoja: ei osoitteita, ei sijaintia. Ajat ovat ikiä sekunteina, koska kodin kello voi olla väärässä.
Kirja on levyllä (Store `klevra.yhteysketju`), joten se kestää sähkökatkon. Levyllä ajat ovat seinäkellon aikaa, ja edellisen käynnistyksen rivit kerrotaan
vasta, kun laite on ollut käynnissä 10 minuuttia: sähkökatkon jälkeen kello on väärässä, kunnes se on haettu netistä.
Katko, joka oli kesken laitteen sammuessa, merkitään `loppu_tuntematon`: sen loppua ei arvata.
"""
from __future__ import annotations

import logging
import time
import uuid
from collections import deque
from datetime import timedelta

_LOGGER = logging.getLogger(__name__)

LAHTEET = ("antenni", "reititin")
KOTI = "koti"
ENINTAAN = 20
SAILYY_S = 24 * 3600
#: Edellisen käynnistyksen rivit: pitkän katkon jälkeen ne on ehdittävä kertoa.
VANHAT_SAILYY_S = 7 * 24 * 3600
NAYTE_S = 60
ELOSSA_S = 300
#: Laitteen käynnistyksestä: kello on oikeassa, ja käynnistys on tuore (virtakatko eikä pelkän Home Assistantin kaatuminen).
KELLO_VALMIS_S = 600
TUORE_KAYNNISTYS_S = 900
#: Antennin hälytykset, jotka voivat selittää katkon: integraation avain (unique_id:n loppu).
SYYT = ("currently_obstructed", "motors_stuck", "mast_near_vertical", "slow_ethernet", "thermal_throttle", "unexpected_location", "stowed")
AVAIN = "klevra_yhteysketju"


class Ketju:
    """Katkojen kirja. Puhdas: kello annetaan."""

    def __init__(self):
        self.auki = {}
        self.valmiit = deque(maxlen=ENINTAAN)
        self.nyt = {}
        self.vanhat = []        # edellisten käynnistysten rivit, ajat seinäkellon sekunteina
        self.versio = 0         # kasvaa, kun levylle menevä sisältö muuttuu

    def talteen(self, hetki, seina, hallittu=False):
        """Levylle: kaikki rivit seinäkellon ajalla ja merkki siitä, että laite on käynnissä nyt."""
        def e(t):
            return round(seina - (hetki - t))

        rivit = [dict(r) for r in self.vanhat]
        rivit += [{"tunnus": k["tunnus"], "lahde": k["lahde"], "alku": e(k["alku"]), "loppu": e(k["loppu"]), "syyt": list(k["syyt"])} for k in self.valmiit]
        rivit += [{"tunnus": k["tunnus"], "lahde": lahde, "alku": e(k["alku"]), "loppu": None, "syyt": list(k["syyt"])} for lahde, k in self.auki.items()]
        return {"elossa": round(seina), "hallittu": bool(hallittu), "rivit": rivit[-ENINTAAN:]}

    def palauta(self, d, hetki):
        """Levyltä käynnistyksessä. `hetki` on sekunteja laitteen käynnistyksestä. Kelvoton rivi jää pois."""
        d = d if isinstance(d, dict) else {}
        rivit = d.get("rivit") if isinstance(d.get("rivit"), list) else []
        self.vanhat = [{**r, "syyt": [s for s in r.get("syyt") or () if s in SYYT]} for r in rivit if _kelpaa(r)][-ENINTAAN:]
        elossa = d.get("elossa")
        if _luku(elossa) and d.get("hallittu") is not True and hetki < TUORE_KAYNNISTYS_S:
            self.vanhat.append({"tunnus": uuid.uuid4().hex[:16], "lahde": KOTI, "alku": elossa, "loppu": None, "syyt": [], "virta": True})
        self.versio += 1

    def _vanhat_rivit(self, hetki, seina):
        if seina is None or hetki < KELLO_VALMIS_S:
            return []
        for r in self.vanhat:
            # Virta palasi, kun laite käynnistyi. Lasketaan vasta nyt, kun kello on oikeassa.
            if r.pop("virta", None):
                kaynnistys = round(seina - hetki)
                r["loppu"] = kaynnistys if kaynnistys >= r["alku"] else None
                self.versio += 1
        ennen = len(self.vanhat)
        self.vanhat = [r for r in self.vanhat if 0 <= seina - r["alku"] and seina - (r["loppu"] or r["alku"]) <= VANHAT_SAILYY_S]
        self.versio += ennen != len(self.vanhat)
        return [{"tunnus": r["tunnus"], "lahde": r["lahde"], "alkoi_s": int(seina - r["alku"]), "kesti_s": None if r["loppu"] is None else int(r["loppu"] - r["alku"]), "syyt": list(r["syyt"]),
                 **({"loppu_tuntematon": True} if r["loppu"] is None else {})} for r in self.vanhat]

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
                    self.versio += 1
                for s in x.get("syyt") or ():
                    if s in SYYT and s not in kesken["syyt"]:
                        kesken["syyt"].append(s)
                        self.versio += 1
            elif yhteys is True and kesken is not None:
                self.valmiit.append({**self.auki.pop(lahde), "lahde": lahde, "loppu": hetki})
                self.versio += 1
        while self.valmiit and hetki - self.valmiit[0]["loppu"] > SAILYY_S:
            self.valmiit.popleft()
            self.versio += 1

    def raportti(self, hetki, seina=None):
        """Palvelimelle: edellisen käynnistyksen rivit, päättyneet katkot ja kesken olevat. Tyhjä kirja → None."""
        rivit = self._vanhat_rivit(hetki, seina)
        rivit += [{"tunnus": k["tunnus"], "lahde": k["lahde"], "alkoi_s": int(hetki - k["alku"]), "kesti_s": int(k["loppu"] - k["alku"]), "syyt": list(k["syyt"])} for k in self.valmiit]
        rivit += [{"tunnus": k["tunnus"], "lahde": lahde, "alkoi_s": int(hetki - k["alku"]), "kesti_s": None, "syyt": list(k["syyt"])} for lahde, k in self.auki.items()]
        if not rivit and not self.nyt:
            return None
        return {"nyt": dict(self.nyt), "katkot": rivit}


def _luku(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def _kelpaa(r):
    return (isinstance(r, dict) and isinstance(r.get("tunnus"), str) and len(r["tunnus"]) == 16 and r.get("lahde") in (*LAHTEET, KOTI)
            and _luku(r.get("alku")) and (r.get("loppu") is None or (_luku(r.get("loppu")) and r["loppu"] >= r["alku"])) and isinstance(r.get("syyt") or [], list))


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
        return k.raportti(hetki, time.time())
    except Exception:  # noqa: BLE001
        return None


async def kaynnista(hass, entry):
    """Kirja levyltä ja näyte minuutin välein. Levylle kirjoitetaan, kun kirja muuttuu, muuten 5 minuutin välein. Virhe ei estä sillan käynnistystä."""
    from homeassistant.const import EVENT_HOMEASSISTANT_STOP
    from homeassistant.helpers.event import async_track_time_interval
    from homeassistant.helpers.storage import Store

    varasto, k = Store(hass, 1, "klevra.yhteysketju"), Ketju()
    talletettu = {"versio": -1, "hetki": 0.0}

    async def talleta(hallittu=False):
        try:
            hetki = time.monotonic()
            talletettu.update(versio=k.versio, hetki=hetki)
            await varasto.async_save(k.talteen(hetki, time.time(), hallittu))
        except Exception as e:  # noqa: BLE001 — kirja on lisätieto
            _LOGGER.debug("Klevra-yhteysketju: talletus ei onnistunut (%s)", type(e).__name__)

    async def kierros(_aika=None):
        raportti(hass)
        if k.versio != talletettu["versio"] or time.monotonic() - talletettu["hetki"] >= ELOSSA_S:
            await talleta()

    async def sammuu(_tapahtuma=None):
        await talleta(hallittu=True)

    try:
        k.palauta(await varasto.async_load(), time.monotonic())
    except Exception as e:  # noqa: BLE001 — vioittunut tiedosto: aloitetaan tyhjästä
        _LOGGER.debug("Klevra-yhteysketju: kirjaa ei voitu lukea (%s)", type(e).__name__)
    hass.data[AVAIN] = k
    await talleta()
    entry.async_on_unload(async_track_time_interval(hass, kierros, timedelta(seconds=NAYTE_S)))
    entry.async_on_unload(hass.bus.async_listen(EVENT_HOMEASSISTANT_STOP, sammuu))
