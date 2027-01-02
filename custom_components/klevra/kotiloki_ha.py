"""🧾 Kotiloki, Home Assistant -kerros. Säännöt ja suljettu muoto: kotiloki.py.

🔴 OLETUS POIS: mitään ei kerätä, kuunnella eikä kirjoiteta ennen kuin palvelin välittää omistajan valinnan (`kotiloki: true` sillan vastauksessa).
   Jos puskuri on levyllä (valinta oli päällä ennen käynnistystä), keruu jatkuu heti: sähkö- tai nettikatkon jälkeinen aika on juuri se, mitä halutaan nähdä.
🐢 Ei kuormita tapahtumasilmukkaa: kuuntelija tekee vain sanakirjan lisäyksen, ja lokin luku, tallentimen kysely ja levylle kirjoitus ajetaan säikeessä.
   Näyte minuutin välein, loki 10 minuutin ja käynnistykset 30 minuutin välein, levylle enintään puolen tunnin välein ja vain muuttuneena.
Kutsujat (kuormanhallinta, silta, aikataulu) käyttävät moduulin funktioita, jotka eivät koskaan heitä ja ovat tyhjiä, kun keruu on pois.
"""
from __future__ import annotations

import logging
import time
from datetime import timedelta

from . import kotiloki as K

_LOGGER = logging.getLogger(__name__)
AVAIN = "klevra_kotiloki"
TIEDOSTO = ".storage/klevra_kotiloki.json"
LOKI_S, AJOT_S, LAITTEET_S, ALKU_S = 600, 1800, 3600, 300


class KotilokiHa:
    def __init__(self, hass):
        self.hass = hass
        self.polku = hass.config.path(TIEDOSTO)
        self.lupa = K.Lupa()
        self.r = None                    # Rengas, kun keruu on päällä
        self.netti, self.palvelin = K.Netti(), K.Palvelinyhteys()
        self._purut, self._kuuntelu, self._edustajat = [], None, {}
        self._kuorma, self._ohjatut = {}, None
        self._kirjoitettu, self._levy_ok, self._loki_tila = 0.0, True, None
        self._loki_viime = self._ajot_viime = self._laitteet_viime = -1e9
        self._muisti, self._tyossa, self._alku = {}, False, time.monotonic()

    # ── käynnistys ja lupa ──
    async def lataa(self):
        """Käynnistyksessä: jos puskuri on levyllä, valinta oli päällä → keruu jatkuu."""
        d = await self.hass.async_add_executor_job(K.lue, self.polku)
        if d is not None:
            self.lupa.paalla = True
            await self._kaynnista(d)

    async def vastaus(self, data):
        """Sillan jokaisesta hyväksytystä vastauksesta. Puuttuva kenttä ei ole kielto (kotiloki.Lupa)."""
        arvo = data.get("kotiloki") if isinstance(data, dict) else None
        teko = self.lupa.vastaus(arvo if isinstance(arvo, bool) else None, time.monotonic())
        if teko == "kaynnista" and self.r is None:
            await self._kaynnista(await self.hass.async_add_executor_job(K.lue, self.polku))
        elif teko == "pysayta":
            await self._pysayta(kirjoita=True)
        elif teko == "poista":
            await self._pysayta(kirjoita=False)
            await self.hass.async_add_executor_job(K.poista, self.polku)

    async def _kaynnista(self, levylta):
        from homeassistant.const import EVENT_HOMEASSISTANT_STOP
        from homeassistant.helpers.event import async_track_time_interval

        r = K.Rengas()
        r.palauta(levylta if levylta is not None else None, time.time())
        self.r, self._alku = r, time.monotonic()
        self._lisaa({"l": "keruu", "mika": "alkoi"})
        self._purut.append(async_track_time_interval(self.hass, self._minuutti, timedelta(seconds=60)))
        self._purut.append(self.hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, self._sammuu))
        await self._kirjoita()           # tiedosto on merkki siitä, että valinta on päällä
        self.hass.async_create_background_task(self._minuutti(), "klevra-kotiloki")

    async def _pysayta(self, kirjoita):
        for p in self._purut:
            try:
                p()
            except Exception:  # noqa: BLE001 — kertakuuntelija on voinut jo laueta
                pass
        self._purut = []
        if self._kuuntelu:
            self._kuuntelu()
            self._kuuntelu = None
        if kirjoita and self.r is not None:
            await self._kirjoita()
        self.r, self._edustajat, self._kuorma, self._ohjatut = None, {}, {}, None

    async def lopeta(self):
        await self._pysayta(kirjoita=True)

    async def _sammuu(self, _tapahtuma=None):
        await self._kirjoita()

    # ── lisäys (ei koskaan heitä) ──
    def _lisaa(self, e, toista=None):
        if self.r is None:
            return None
        try:
            if toista is not None:
                return self.r.toista(toista, e, time.time(), time.monotonic())
            return self.r.lisaa(e, time.time(), time.monotonic())
        except Exception as x:  # noqa: BLE001 — loki on lisätieto
            _LOGGER.debug("Klevra-kotiloki: tapahtuma jäi pois (%s)", type(x).__name__)
            return None

    def laite_id(self, entity_id):
        """Entiteetin laitteen rekisteritunniste tai None. Nimeä ei lueta."""
        try:
            from homeassistant.helpers import entity_registry

            e = entity_registry.async_get(self.hass).async_get(entity_id)
            return e.device_id if e is not None and e.device_id and K.LAITEID.match(e.device_id) else None
        except Exception:  # noqa: BLE001
            return None

    # ── kierrokset ──
    async def _minuutti(self, _aika=None):
        if self.r is None or self._tyossa:
            return
        self._tyossa = True
        try:
            nyt = time.monotonic()
            self._nayte(nyt)
            if nyt - self._laitteet_viime >= LAITTEET_S:
                self._laitteet_viime = nyt
                self._valitse_laitteet()
            if nyt - self._loki_viime >= LOKI_S:
                self._loki_viime = nyt
                await self._lokikierros()
            if nyt - self._ajot_viime >= AJOT_S:
                self._ajot_viime = nyt
                await self._ajot()
            if self.r is not None and self.r.muuttunut and nyt - self._kirjoitettu >= K.KIRJOITUS_S:
                await self._kirjoita()
        except Exception as x:  # noqa: BLE001
            _LOGGER.debug("Klevra-kotiloki: kierros jäi kesken (%s)", type(x).__name__)
        finally:
            self._tyossa = False

    async def _kirjoita(self):
        r = self.r
        if r is None:
            return
        self._kirjoitettu = time.monotonic()
        r.muuttunut = False
        ok = await self.hass.async_add_executor_job(K.kirjoita, self.polku, r)
        if not ok:
            r.muuttunut = True
        if ok != self._levy_ok:
            self._levy_ok = ok
            self._lisaa({"l": "keruu", "mika": "levy_toimii" if ok else "levy_taynna"})

    def _nayte(self, nyt):
        """Antennin ja reitittimen yhteys sekä antennin tila. Tunnistus integraatiosta ja tunnisteen lopusta, ei nimestä. Sijaintia ei lueta."""
        try:
            from homeassistant.helpers import entity_registry

            from . import yhteysketju

            lahteet = {k: v.get("yhteys") for k, v in yhteysketju.lahteet(self.hass).items()}
            antenni = None
            for e in entity_registry.async_get(self.hass).entities.values():
                if getattr(e, "platform", None) != "starlink" or e.disabled_by:
                    continue
                s, loppu, dom = self.hass.states.get(e.entity_id), str(e.unique_id), e.entity_id.partition(".")[0]
                if s is None or s.state in ("unavailable", "unknown"):
                    continue
                antenni = antenni or {"liput": []}
                if dom == "sensor" and loppu.endswith("_ping_drop_rate"):
                    antenni["havikki_pros"] = _luku(s.state)
                elif dom == "sensor" and loppu.endswith("_ping"):
                    antenni["viive_ms"] = _luku(s.state)
                elif dom == "sensor" and loppu.endswith("_last_boot_time"):
                    antenni["kaynnistetty"] = _aika(s.state)
                elif dom == "binary_sensor" and s.state == "on":
                    for avain, lippu in K.ANTENNI_BINAARIT.items():
                        if loppu.endswith("_" + avain):
                            antenni["liput"].append(lippu)
            for e in self.netti.nayte(nyt, lahteet, antenni):
                self._lisaa(e)
        except Exception as x:  # noqa: BLE001
            _LOGGER.debug("Klevra-kotiloki: nettinäyte jäi pois (%s)", type(x).__name__)

    def _valitse_laitteet(self):
        """Seurattavat laitteet sallivalla luettelolla (kotiloki.valitse). Kuunnellaan vain edustavaa entiteettiä."""
        from homeassistant.helpers import device_registry, entity_registry
        from homeassistant.helpers.event import async_track_state_change_event

        from .laitetunnus import emo_id, laitekentta

        dr, lista, iot = device_registry.async_get(self.hass), [], {}
        for e in entity_registry.async_get(self.hass).entities.values():
            if not e.device_id or e.disabled_by:
                continue
            rek = dr.async_get(e.device_id)
            alilaite = rek is not None and getattr(rek, "parent_device_id", None)      # monikanavaisen laitteen kanava: lasketaan emolaitteeseen
            paa = (dr.async_get(emo_id(rek)) or rek) if alilaite else rek
            s = self.hass.states.get(e.entity_id)
            if e.platform not in iot:
                iot[e.platform] = _iot(self.hass, e.platform)
            lista.append({"e": e.entity_id, "laite_id": e.device_id, "isanta": paa.id if alilaite and paa is not rek else None, "integraatio": e.platform,
                          "laji": e.device_class or e.original_device_class or (s.attributes.get("device_class") if s is not None else None) or "",
                          "iot_class": iot[e.platform],
                          "nimi": (getattr(paa, "name_by_user", None) or getattr(paa, "name", None) or "") if paa is not None else "",
                          "malli": f"{laitekentta(paa, 'manufacturer') or ''} {laitekentta(paa, 'model') or ''}"})
        uudet = K.valitse(lista)
        if set(uudet) == set(self._edustajat):
            self._edustajat = uudet
            return
        if self._kuuntelu:
            self._kuuntelu()
            self._kuuntelu = None
        self._edustajat = uudet
        if uudet:
            self._kuuntelu = async_track_state_change_event(self.hass, list(uudet), self._tila)

    def _tila(self, tapahtuma):
        """Vain siirtymä poissa ↔ paikalla. Tilan arvoa ei tallenneta."""
        try:
            vanha, uusi = tapahtuma.data.get("old_state"), tapahtuma.data.get("new_state")
            x = self._edustajat.get(tapahtuma.data.get("entity_id"))
            if x is None or vanha is None or uusi is None:
                return
            oli, on = vanha.state == "unavailable", uusi.state == "unavailable"
            if oli == on:
                return
            alussa = time.monotonic() - self._alku < ALKU_S
            self._lisaa({"l": "laite", "laite": x["laite"], "mika": "katosi" if on else "palasi", "lk": x["lk"], **({"verkko": True} if x["verkko"] else {}),
                         **({"alussa": True} if alussa else {})})
        except Exception:  # noqa: BLE001
            return

    async def _lokikierros(self):
        """Järjestelmäloki luokiteltuna. Tiedosto, jos sellainen on; muuten system_log-integraation muisti. Rivejä ei säilytetä."""
        import zoneinfo

        r = self.r
        tunnetut = frozenset(c for c in self.hass.config.components if "." not in c)
        try:
            tz = zoneinfo.ZoneInfo(self.hass.config.time_zone)
        except Exception:  # noqa: BLE001
            tz = None
        lukija = K.LokiLukija(r.lukija.get("tiedosto"))

        def _lue():
            rivit = lukija.lue(self.hass.config.path("home-assistant.log"))
            return None if rivit is None else K.luokittele_rivit(rivit, tunnetut, tz)

        osumat = await self.hass.async_add_executor_job(_lue)
        tila = "loki_tiedostosta"
        if osumat is None:
            tila = "loki_muistista"
            try:
                kasittelija = self.hass.data.get("system_log")
                osumat = K.luokittele_muisti(kasittelija.records.to_list(), tunnetut, self._muisti)
            except Exception:  # noqa: BLE001 — ei lokia kummastakaan: sanotaan se, ei väitetä «ei virheitä»
                osumat, tila = [], "loki_ei_luettavissa"
        if self.r is not r:
            return
        r.lukija["tiedosto"] = lukija.talteen()
        if lukija.ohitettu:
            self._lisaa({"l": "keruu", "mika": "rajattu", "tavua": lukija.ohitettu})
        if tila != self._loki_tila:
            self._loki_tila = tila
            self._lisaa({"l": "keruu", "mika": tila})
        r.loki(osumat, time.time(), time.monotonic())

    async def _ajot(self):
        """Home Assistantin käynnistykset ja pysähdykset tallentimesta. Sama ajo lisätään kerran."""
        try:
            from homeassistant.components.recorder import get_instance
            from homeassistant.components.recorder.db_schema import RecorderRuns
            from homeassistant.components.recorder.util import session_scope

            rec = get_instance(self.hass)

            def _lue():
                with session_scope(session=rec.get_session(), read_only=True) as s:
                    return [(x.start, x.end, x.closed_incorrectly) for x in s.query(RecorderRuns).order_by(RecorderRuns.start.desc()).limit(40)]

            rivit = await rec.async_add_executor_job(_lue)
        except Exception as x:  # noqa: BLE001 — tallennin puuttuu tai sen rajapinta on muuttunut
            _LOGGER.debug("Klevra-kotiloki: käynnistyksiä ei saatu (%s)", type(x).__name__)
            return
        r = self.r
        if r is None:
            return
        on = {(x["mika"], x["t"]) for x in r.rivit if x["l"] == "ha"}
        raja = time.time() - K.SAILYY_S
        for e in K.ajot(rivit):
            if (e["mika"], e["t"]) not in on and e["t"] >= raja:
                self._lisaa(e)

    # ── Klevran omat päätökset ──
    def kuorma(self, kuorma_ha, syy=None):
        """Kuormanhallinnan kierroksen jälkeen: ohjaajan vaihdot ja jokaisen laturin päätös muutoskohdissa."""
        if self.r is None:
            return
        try:
            k, nyt = kuorma_ha.k, set(kuorma_ha.k.a)
            if self._ohjatut is None:
                self._ohjatut = set()
                syy = syy or "kaynnistys"
            for eid in nyt - self._ohjatut:
                self._lisaa({"l": "ohjaaja", "laturi": self.laite_id(eid), "kuka": "koti", "mika": "alkoi", "syy": syy or "asetukset", "versio": k.a[eid].get("versio")})
            for eid in self._ohjatut - nyt:
                self._lisaa({"l": "ohjaaja", "laturi": self.laite_id(eid), "kuka": "koti", "mika": "loppui", "syy": syy or "vanheni"})
                self._kuorma.pop(eid, None)
            self._ohjatut = nyt
            for eid, r in k.a.items():
                virta, kytkin = kuorma_ha.laite(eid), kuorma_ha.laite(r["kytkin"])
                katto = (kuorma_ha.katto(eid) or {}).get("ampeerit")
                e = K.kuormajalki(r, k._lukemat(r, kuorma_ha.lukema), (virta or {}).get("arvo"), (kytkin or {}).get("tila") == "on" if kytkin else None, katto)
                avain = K.kuorma_avain(e)
                if self._kuorma.get(eid) != avain:
                    self._kuorma[eid] = avain
                    self._lisaa({"l": "kuorma", "laturi": self.laite_id(eid), **e})
        except Exception as x:  # noqa: BLE001 — jälki ei saa koskaan häiritä säätöä
            _LOGGER.debug("Klevra-kotiloki: kuorman jälki jäi pois (%s)", type(x).__name__)

    def komento(self, lahde, laji, arvo, tulos, entity_id=None):
        if self.r is None:
            return
        laji = laji if laji in K.KOMENTOLAJIT else "muu"
        lid = self.laite_id(entity_id) if entity_id else None
        arvo = arvo if arvo in ("on", "off") or (isinstance(arvo, (int, float)) and not isinstance(arvo, bool)) else None
        self._lisaa({"l": "komento", "lahde": lahde, "laji": laji, "arvo": arvo, "tulos": tulos, "laite": lid}, toista=("komento", lahde, laji, arvo, tulos, lid))

    def hallinta(self, toiminto, ok, ms=None):
        if self.r is None:
            return
        from .const import HALLINTA_TOIMINNOT

        nimi = toiminto if toiminto in HALLINTA_TOIMINNOT and toiminto != "kotiloki" else None
        if nimi is not None:
            self._lisaa({"l": "hallinta", "toiminto": nimi, "ok": bool(ok), "ms": ms}, toista=("hallinta", nimi, bool(ok)))

    def yhteys(self, virhe=None, syy=None):
        """Sillan kierros: `virhe` = poikkeus tai None (onnistui)."""
        if self.r is None:
            return
        try:
            e = self.palvelin.onnistui(time.monotonic()) if virhe is None and syy is None else self.palvelin.virhe(time.monotonic(), syy or K.yhteyssyy(virhe))
            if e:
                self._lisaa(e)
        except Exception:  # noqa: BLE001
            return

    def kello(self, otsake):
        """Palvelimen vastauksen Date-otsake: oikea aika tämän käynnistyskerran tapahtumille."""
        if self.r is None or not otsake:
            return
        try:
            from email.utils import parsedate_to_datetime

            self.r.palvelimen_aika(parsedate_to_datetime(otsake).timestamp(), time.monotonic())
        except Exception:  # noqa: BLE001 — kelvoton otsake
            return

    def raportti(self, tiedot):
        """Hallintatoiminto `kotiloki` {alku?, loppu?} (epoch-sekunteja). Keruu pois → {paalla: false} ilman tapahtumia."""
        if self.r is None:
            return {"versio": K.VERSIO, "paalla": False, "tapahtumat": []}
        t = tiedot if isinstance(tiedot, dict) else {}
        return {"paalla": True, "loki": self._loki_tila, "levy": self._levy_ok, **self.r.raportti(time.time(), t.get("alku"), t.get("loppu"))}


def _luku(x):
    try:
        v = float(x)
        return v if v == v else None
    except (TypeError, ValueError):
        return None


def _aika(x):
    try:
        from datetime import datetime

        return datetime.fromisoformat(str(x)).timestamp()
    except (TypeError, ValueError):
        return None


def _iot(hass, domain):
    try:
        from homeassistant.loader import async_get_loaded_integration

        return async_get_loaded_integration(hass, domain).iot_class or ""
    except Exception:  # noqa: BLE001 — integraatio ei ole ladattu tai rajapinta puuttuu: luokka jää «muu»
        return ""


# ── Kutsujille: eivät koskaan heitä, tyhjiä kun keruu on pois tai ei käynnistynyt ──
def hae(hass):
    return hass.data.get(AVAIN)


def _kutsu(hass, nimi, *a, **kw):
    try:
        o = hass.data.get(AVAIN)
        if o is not None and o.r is not None:
            getattr(o, nimi)(*a, **kw)
    except Exception:  # noqa: BLE001 — loki on lisätieto, ei koskaan este
        return


def kuorma(hass, kuorma_ha, syy=None):
    _kutsu(hass, "kuorma", kuorma_ha, syy)


def komento(hass, lahde, laji, arvo, tulos, entity_id=None):
    _kutsu(hass, "komento", lahde, laji, arvo, tulos, entity_id)


def hallinta(hass, toiminto, ok, ms=None):
    _kutsu(hass, "hallinta", toiminto, ok, ms)


def yhteys(hass, virhe=None, syy=None):
    _kutsu(hass, "yhteys", virhe, syy)


def kello(hass, otsake):
    _kutsu(hass, "kello", otsake)


def merkitse(hass, e):
    _kutsu(hass, "_lisaa", e)


async def vastaus(hass, data):
    try:
        o = hass.data.get(AVAIN)
        if o is not None:
            await o.vastaus(data)
    except Exception as x:  # noqa: BLE001
        _LOGGER.warning("Klevra-kotiloki: valinta ei päivittynyt (%s)", type(x).__name__)


async def kaynnista(hass):
    """Sillan käynnistyksessä. Virhe ei estä siltaa."""
    try:
        if hass.data.get(AVAIN) is None:
            o = hass.data[AVAIN] = KotilokiHa(hass)
            await o.lataa()
    except Exception as x:  # noqa: BLE001
        _LOGGER.warning("Klevra-kotiloki: ei käynnistynyt (%s)", type(x).__name__)
