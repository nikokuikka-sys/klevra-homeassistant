"""Lämpöpiiri, Home Assistant -kerros (HALLINTA 117). Säännöt: lampopiiri.py.

Asetukset tallennetaan `.storage/klevra.lampopiiri`-varastoon, joten piiri jatkaa HA:n uudelleenkäynnistyksen jälkeen ilman palvelinta ja nettiä.
Kierros 30 s välein ja heti anturin tilan muuttuessa. Rele ohjataan vain, kun sen tila eroaa halutusta (myös käynnistyksen jälkeen: tilaa ei oleteta).
Anturivika → «Klevra Home»-ilmoitus (persistent_notification), poistuu kun lukema palaa. Lokiin vain entiteetti ja tila, ei arvoja muuta kuin °C.
"""
from datetime import timedelta
import logging
import time

from homeassistant.helpers.event import async_track_state_change_event, async_track_time_interval
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .lampopiiri import LampopiiriJoukko, LampopiiriVirhe, lampo_paalla_releesta, paata, rele_tila

_LOGGER = logging.getLogger(__name__)


class LampopiiriHallinta:
    def __init__(self, hass):
        self.hass = hass
        self._varasto = Store(hass, 1, "klevra.lampopiiri")
        self.j = LampopiiriJoukko()
        self._ajo = {}      # id → {"vaihto": monotonic | None, "vika_alku": monotonic | None, "viimeisin": paatos}
        self._purut = []
        self._seuratut = ()

    async def lataa(self):
        self.j = LampopiiriJoukko(await self._varasto.async_load())
        self._purut.append(async_track_time_interval(self.hass, self._tick, timedelta(seconds=30)))
        await self._seuraa()
        await self._aja()   # uudelleenkäynnistyksen jälkeen: rele tarkistetaan heti

    async def tallenna(self):
        await self._varasto.async_save(self.j.talteen())

    def lopeta(self):
        for p in self._purut:
            p()
        self._purut = []

    async def _seuraa(self):
        anturit = tuple(sorted({p["anturi"] for p in self.j.piirit.values()}))
        if anturit == self._seuratut:
            return
        self._seuratut = anturit
        for p in [x for x in self._purut if getattr(x, "_klevra_anturit", False)]:
            p()
            self._purut.remove(p)
        if anturit:
            pura = async_track_state_change_event(self.hass, list(anturit), self._anturi_muuttui)
            try:
                pura._klevra_anturit = True
            except AttributeError:   # funktio, jossa ei voi asettaa attribuuttia
                pura = _Merkitty(pura)
            self._purut.append(pura)

    async def _anturi_muuttui(self, _tapahtuma):
        await self._aja()

    # ── Pyynnöt (hallinta.py) ──────────────────────────────────────────

    async def aseta(self, tiedot):
        tulos = self.j.aseta(tiedot)
        if isinstance(tiedot, dict) and tiedot.get("poista") is True:
            await self._poista_ilmoitus(tiedot.get("id"))
            self._ajo.pop(tiedot.get("id"), None)
        await self.tallenna()
        await self._seuraa()
        await self._aja()
        _LOGGER.info("lämpöpiiri %s asetettu", tiedot.get("id") if isinstance(tiedot, dict) else "?")
        return {**tulos, **self.kuvaus()}

    def kuvaus(self):
        ulos = []
        for pid, p in self.j.piirit.items():
            a = self._ajo.get(pid, {})
            v = a.get("viimeisin") or {}
            ulos.append({"id": pid, "kaytossa": p["kaytossa"], "syy": v.get("syy"), "vika": bool(v.get("vika")), "lampo_paalla": v.get("lampo_paalla")})
        return {"piirit": ulos}

    # ── Ajo ───────────────────────────────────────────────────

    async def _tick(self, _nyt):
        await self._aja()

    def _lukema(self, entity_id):
        """(°C | None, ikä sekunteina | None). unknown/unavailable/ei-luku → None."""
        s = self.hass.states.get(entity_id)
        if s is None or s.state in ("unknown", "unavailable", ""):
            return None, None
        try:
            c = float(s.state)
        except (TypeError, ValueError):
            return None, None
        if str(s.attributes.get("unit_of_measurement", "")).strip() == "°F":
            c = (c - 32) * 5 / 9
        ika = (dt_util.utcnow() - s.last_updated).total_seconds() if getattr(s, "last_updated", None) else None
        return c, ika

    async def _aja(self):
        for pid, p in list(self.j.piirit.items()):
            try:
                await self._yksi(pid, p)
            except Exception as e:  # noqa: BLE001  yksi piiri ei kaada muita
                _LOGGER.warning("lämpöpiiri %s epäonnistui: %s", pid, type(e).__name__)

    async def _yksi(self, pid, p):
        ajo = self._ajo.setdefault(pid, {"vaihto": None, "vika_alku": None, "viimeisin": None})
        nyt = time.monotonic()
        rs = self.hass.states.get(p["rele"])
        rele_paalla = None if rs is None or rs.state not in ("on", "off") else rs.state == "on"
        lampo_nyt = None if rele_paalla is None or p["toimilaji"] is None else lampo_paalla_releesta(rele_paalla, p["toimilaji"])
        lampo, ika = self._lukema(p["anturi"])
        vika = lampo is None or ika is None or ika > p["vika"]["anturi_vanhenee_s"]
        if vika and ajo["vika_alku"] is None:
            ajo["vika_alku"] = nyt
        if not vika:
            ajo["vika_alku"] = None
        kulunut = None if ajo["vaihto"] is None else nyt - ajo["vaihto"]
        vika_s = None if ajo["vika_alku"] is None else nyt - ajo["vika_alku"]
        paatos = paata(p, lampo, ika, lampo_nyt, kulunut, vika_s)
        ajo["viimeisin"] = paatos
        await self._ilmoitus(pid, p, paatos["vika"])
        halutaan = paatos["lampo_paalla"]
        if halutaan is None or rele_paalla is None:
            return   # ei käytössä tai rele ei vastaa: ei kosketa (ei arvata)
        if halutaan != lampo_nyt:
            try:
                tavoite_rele = rele_tila(halutaan, p["toimilaji"])
                await self.hass.services.async_call("switch", "turn_on" if tavoite_rele else "turn_off", {"entity_id": p["rele"]}, blocking=True)
                ajo["vaihto"] = nyt
                _LOGGER.info("lämpöpiiri %s lämmitys %s (%s)", pid, "päälle" if halutaan else "pois", paatos["syy"])
            except Exception as e:  # noqa: BLE001
                _LOGGER.warning("lämpöpiiri %s releen ohjaus epäonnistui: %s", pid, type(e).__name__)

    async def _ilmoitus(self, pid, p, vika):
        """Routasuoja-ilmoitus: anturivika kertoo käyttäjälle, ettei lämpötilaa tiedetä."""
        if not vika:
            return await self._poista_ilmoitus(pid)
        tunnus = f"klevra_lampopiiri_{pid}"
        if self._ajo.get(pid, {}).get("ilmoitettu"):
            return
        self._ajo[pid]["ilmoitettu"] = True
        teksti = ("Lämpöanturi ei anna lukemaa, joten lämmitys on pysäytetty valintasi mukaan. Tarkista anturi, ettei tila pääse jäätymään."
                  if p["vika"]["tila"] == "pois" else
                  "Lämpöanturi ei ole vastannut yli 30 minuuttiin, joten lämmitystä ajetaan ylläpitosyklillä (15 min päällä, 45 min pois). Tarkista anturi pian.")
        try:
            await self.hass.services.async_call("persistent_notification", "create",
                                                {"title": "Lämpöpiiri: anturi ei vastaa", "message": teksti, "notification_id": tunnus}, blocking=False)
        except Exception as e:  # noqa: BLE001
            _LOGGER.warning("lämpöpiiri ilmoitus epäonnistui: %s", type(e).__name__)

    async def _poista_ilmoitus(self, pid):
        a = self._ajo.get(pid)
        if a is not None and not a.get("ilmoitettu"):
            return
        if a is not None:
            a["ilmoitettu"] = False
        try:
            await self.hass.services.async_call("persistent_notification", "dismiss", {"notification_id": f"klevra_lampopiiri_{pid}"}, blocking=False)
        except Exception:  # noqa: BLE001
            pass


class _Merkitty:
    """Kääre purkufunktiolle, jolle ei voi asettaa attribuuttia."""
    _klevra_anturit = True

    def __init__(self, f):
        self._f = f

    def __call__(self):
        return self._f()


__all__ = ["LampopiiriHallinta", "LampopiiriVirhe"]
