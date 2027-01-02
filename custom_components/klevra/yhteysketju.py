"""🔗 Kodin yhteysketju: internet-antenni (Starlink) → reititin → Home Assistant → Klevra (Niko 2.1.2027).

Kun netti on poikki, koti ei voi kertoa sitä Klevralle. Siksi katkot kirjataan täällä kotona ja kerrotaan, kun yhteys palaa.
Lähteet: antennin yhteys (integraatio starlink) ja reitittimen ulkoyhteys (integraatio upnp). Näyte otetaan minuutin välein ja joka kerta, kun silta
kokoaa pyyntönsä, myös katkon aikana. Sitä lyhyempi katko voi jäädä näkemättä.
⚡ Kodin laitteen virta (lähde «koti», Niko 2.1.2027: «miksi yhteys on poikki»): kirja merkitsee levylle 5 minuutin välein, että laite on käynnissä, ja hallitun
sammutuksen erikseen. Jos merkki puuttuu ja laite itse on juuri käynnistynyt, siltä katkesi virta: alku on viimeinen merkki (tarkkuus 5 min), loppu käynnistys.
Pelkkä Home Assistantin kaatuminen ei ole virtakatko: silloin laite on ollut käynnissä koko ajan.
🔴 Puuttuva tieto ei ole katko: tuntematon tila (unavailable) ei aloita eikä päätä katkoa.
🔴 Vain lajeja ja kestoja: ei osoitteita, ei sijaintia. Ajat ovat ikiä sekunteina, koska kodin kello voi olla väärässä.
Kirja on levyllä (Store `klevra.yhteysketju`), joten se kestää sähkökatkon. Levyllä ajat ovat oikeaa aikaa: palvelimen kello (vastauksen Date-otsake) ja laitteen
tasainen laskuri, joten laitteen kellon siirtyminen ei muuta aikoja. Sähkökatkon jälkeen laitteen kello on väärässä, kunnes se on haettu netistä. Siksi edellisen käynnistyksen rivit kerrotaan vasta,
kun palvelin on vastannut, ja ilman oikeaa aikaa levylle ei kirjoiteta uusia aikoja.
🔴 Kirja luetaan levyltä kerran Home Assistantin käynnistyksessä: integraation uudelleenlataus (asetuksen muutos) ei ole virtakatko.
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
#: Palvelimen päiväys ennen vuotta 2026 ei kelpaa, ja päiväyksen sekunnit voivat heittää verkon viiveen verran.
AIKA_VAHINTAAN = 1_767_225_600
KELLON_VARA_S = 30
#: Laitteen käynnistys on tuore: virtakatko eikä pelkän Home Assistantin kaatuminen.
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
        self.ladattu = False
        self.ero = None         # palvelimen kello - laitteen tasainen laskuri (time.monotonic); None = palvelin ei ole vielä vastannut tässä käynnistyksessä
        self.versio = 0         # kasvaa, kun levylle menevä sisältö muuttuu

    def talteen(self, hetki, seina, hallittu=False):
        """Levylle: kaikki rivit oikealla ajalla ja merkki siitä, että laite on käynnissä nyt. `seina` None = oikeaa aikaa ei tiedetä: vain vanhat rivit."""
        if seina is None:
            return {"elossa": None, "hallittu": bool(hallittu), "rivit": [dict(r) for r in self.vanhat][-ENINTAAN:]}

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
        # «virta» on vain tämän käynnistyksen merkintä: edellisen katkon loppua ei lasketa uudesta käynnistyksestä.
        self.vanhat = [{**{a: r[a] for a in ("tunnus", "lahde", "alku")}, "loppu": r.get("loppu"), "syyt": [s for s in r.get("syyt") or () if s in SYYT]} for r in rivit if _kelpaa(r)][-ENINTAAN:]
        elossa = d.get("elossa")
        if _luku(elossa) and d.get("hallittu") is not True and hetki < TUORE_KAYNNISTYS_S:
            self.vanhat.append({"tunnus": uuid.uuid4().hex[:16], "lahde": KOTI, "alku": elossa, "loppu": None, "syyt": [], "virta": True})
        self.ladattu = True
        self.versio += 1

    def _vanhat_rivit(self, hetki, seina):
        if seina is None:
            return []
        for r in list(self.vanhat):
            # Virta palasi, kun laite käynnistyi. Lasketaan vasta nyt, kun oikea aika tiedetään.
            kaynnistys = round(seina - hetki)
            if r.get("virta") and seina >= r["alku"] and kaynnistys < r["alku"] - KELLON_VARA_S:
                self.versio += 1
                self.vanhat.remove(r)      # laite oli jo käynnissä elossa-merkin aikaan: Home Assistant kaatui, virta ei katkennut
                continue
            if r.get("virta") and kaynnistys >= r["alku"]:
                del r["virta"]
                r["loppu"] = kaynnistys
                self.versio += 1
        ennen = len(self.vanhat)
        self.vanhat = [r for r in self.vanhat if seina - (r["loppu"] or r["alku"]) <= VANHAT_SAILYY_S]
        self.versio += ennen != len(self.vanhat)
        return [{"tunnus": r["tunnus"], "lahde": r["lahde"], "alkoi_s": int(seina - r["alku"]), "kesti_s": None if r["loppu"] is None else int(r["loppu"] - r["alku"]), "syyt": list(r["syyt"]),
                 **({"loppu_tuntematon": True} if r["loppu"] is None else {})} for r in self.vanhat if r["alku"] <= seina]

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
        return k.raportti(hetki, _seina(k))
    except Exception:  # noqa: BLE001
        return None


def _seina(k):
    """Oikea aika tai None, kunnes palvelin on vastannut."""
    return None if k.ero is None else time.monotonic() + k.ero


def kello(hass, otsake):
    """Palvelimen vastauksen Date-otsake: oikea aika."""
    try:
        from email.utils import parsedate_to_datetime

        k = hass.data.get(AVAIN)
        if k is not None and otsake:
            aika = parsedate_to_datetime(otsake).timestamp()
            if aika > AIKA_VAHINTAAN:
                k.ero = aika - time.monotonic()
    except Exception:  # noqa: BLE001 — kelvoton otsake: edellinen ero jää voimaan
        return


async def kaynnista(hass, entry):
    """Virhe ei estä sillan käynnistystä."""
    try:
        await _kaynnista(hass, entry)
    except Exception as e:  # noqa: BLE001 — kirja on lisätieto
        _LOGGER.warning("Klevra-yhteysketju: katkojen kirja ei käynnistynyt (%s)", type(e).__name__)


async def _kaynnista(hass, entry):
    """Kirja levyltä ja näyte minuutin välein. Levylle kirjoitetaan, kun kirja muuttuu, muuten 5 minuutin välein. Virhe ei estä sillan käynnistystä."""
    from homeassistant.const import EVENT_HOMEASSISTANT_STOP
    from homeassistant.helpers.event import async_track_time_interval
    from homeassistant.helpers.storage import Store

    varasto, k = Store(hass, 1, "klevra.yhteysketju"), hass.data.setdefault(AVAIN, Ketju())
    talletettu = {"versio": -1, "hetki": 0.0, "kello": None, "sammui": False}

    async def talleta(hallittu=False):
        try:
            hetki = time.monotonic()
            talletettu.update(versio=k.versio, hetki=hetki, kello=k.ero is None, sammui=hallittu)
            await varasto.async_save(k.talteen(hetki, _seina(k), hallittu))
        except Exception as e:  # noqa: BLE001 — kirja on lisätieto
            _LOGGER.debug("Klevra-yhteysketju: talletus ei onnistunut (%s)", type(e).__name__)

    async def kierros(_aika=None):
        if talletettu["sammui"]:
            return      # hallitun sammutuksen merkki jää viimeiseksi
        raportti(hass)
        if talletettu["kello"] is not (k.ero is None) or k.versio != talletettu["versio"] or time.monotonic() - talletettu["hetki"] >= ELOSSA_S:
            await talleta()

    async def sammuu(_tapahtuma=None):
        await talleta(hallittu=True)

    if not k.ladattu:
        try:
            k.palauta(await varasto.async_load(), time.monotonic())
        except Exception as e:  # noqa: BLE001 — vioittunut tiedosto: aloitetaan tyhjästä
            _LOGGER.debug("Klevra-yhteysketju: kirjaa ei voitu lukea (%s)", type(e).__name__)
        k.ladattu = True
    await talleta()
    entry.async_on_unload(async_track_time_interval(hass, kierros, timedelta(seconds=NAYTE_S)))
    entry.async_on_unload(hass.bus.async_listen(EVENT_HOMEASSISTANT_STOP, sammuu))
