"""Oppiva kylpyhuoneen puhallin kotona (1.23.0, Niko 14.12.2026). Säännöt: oppiva.py.

Jokainen kosteus- ja lämpöanturin muutos arvioidaan heti (Shelly lähettää muutoksen Home Assistantille itse, joten
lukema on tiheämpi kuin pilven kierros), ja minuutin välein tarkistetaan päättymisehdot. Ohjaus toimii nettikatkossa.

Home Assistantiin päivittyvät jatkuvasti:
  sensor.klevra_puhallin_<id>_perustaso  (%)   opittu tavallinen kosteus
  sensor.klevra_puhallin_<id>_tila              odottaa / kay / sauna / kuivaus / tauko, syy attribuuttina

🔴 Klevra sammuttaa vain puhaltimen, jonka se itse käynnisti. Jos asukas sammuttaa puhaltimen käsin kesken käynnin,
pidetään tauko eikä käynnistetä heti uudelleen. Asukkaan käsin käynnistämää puhallinta ei sammuteta.
Tila tallennetaan Home Assistantin varastoon (`.storage/klevra.puhaltimet`), ei integraation asetuksiin.
"""
from datetime import timedelta
import re
import time

from homeassistant.core import callback
from homeassistant.helpers.event import async_track_state_change_event, async_track_time_interval
from homeassistant.helpers.storage import Store

from .oppiva import AsetusVirhe, Oppiva, asetukset, profiili_nimesta, profiilit_sovellukselle

PUHALLIN_AVAIN = "klevra_puhaltimet"
PUHALLIN_DOMAINIT = ("switch", "fan", "light", "input_boolean")
PUHALLIN_KATTO = 10
TALLENNUS_S = 300


class PuhallinVirhe(ValueError):
    """Syykoodi sovellukselle."""


def puhallin_id(nimi):
    t = str(nimi or "").strip().lower().replace("ä", "a").replace("ö", "o").replace("å", "a")
    return re.sub(r"[^a-z0-9]+", "_", t).strip("_")[:30]


def _luku(tila):
    try:
        return float(tila.state) if tila is not None else None
    except (TypeError, ValueError):
        return None


class OppivatPuhaltimet:
    def __init__(self, hass):
        self.hass = hass
        self._varasto = Store(hass, 1, "klevra.puhaltimet")
        self.data = {}            # id → {nimi, puhallin, kosteus, lampo, asetukset}
        self.oppivat = {}         # id → Oppiva
        self.omat = {}            # id → Klevra käynnisti (True) vai ei
        self._purut = []
        self._tallennettu = 0.0
        self._yritetty = {}       # id → viimeisin päällekytkentäyritys (1.41.0)
        self.ohjausvirheet = {}   # id → {aika, viesti}

    # ── Varasto ──────────────────────────────────────────────────────────────

    async def lataa(self):
        d = await self._varasto.async_load()
        for pid, r in ((d or {}).get("puhaltimet") or {}).items():
            radon = ((r.get("asetukset") or {}) if isinstance(r, dict) else {}).get("profiili") == "radon"
            if not isinstance(r, dict) or not r.get("puhallin") or not (r.get("kosteus") or radon):
                continue
            self.data[pid] = {k: r.get(k) for k in ("nimi", "puhallin", "kosteus", "lampo", "asetukset")}
            try:
                self.oppivat[pid] = Oppiva(r.get("asetukset"), r.get("tila"))
            except AsetusVirhe:
                self.oppivat[pid] = Oppiva(None, r.get("tila"))
            self.omat[pid] = bool(r.get("oma"))
        self._kuuntele()

    async def tallenna(self, pakota=True):
        nyt = time.time()
        if not pakota and nyt - self._tallennettu < TALLENNUS_S:
            return
        self._tallennettu = nyt
        await self._varasto.async_save({"puhaltimet": {
            pid: {**r, "tila": self.oppivat[pid].talteen(), "oma": self.omat.get(pid, False)} for pid, r in self.data.items()}})

    # ── Hallinta ─────────────────────────────────────────────────────────────

    def kuvaus(self, pid):
        r = self.data[pid]
        nyt = time.time()
        t = self.hass.states.get(r["puhallin"])
        k = self.oppivat[pid].kuvaus(nyt)
        # 🧠 1.38.0 profiiliehdotus: nimestä (puhallin, laite, huone) kuten Varttivahdissa, muuten opitusta käytöstä.
        laite = (t.attributes.get("friendly_name") if t is not None else None) or ""
        ehdotus = profiili_nimesta(r["nimi"], laite, r["puhallin"]) or k.get("opittu_ehdotus")
        return {"id": pid, "nimi": r["nimi"], "puhallin": r["puhallin"], "kosteus_anturi": r["kosteus"],
                "lampo_anturi": r.get("lampo"), "puhallin_paalla": (t.state == "on") if t is not None else None,
                "puhallin_tila": t.state if t is not None else "puuttuu", "ohjausvirhe": self.ohjausvirheet.get(pid),
                "klevra_kaynnisti": bool(self.omat.get(pid)),
                **k, "profiili_ehdotus": ehdotus if ehdotus != k.get("profiili") else None}

    async def _alusta_historiasta(self, pid, kos):
        """72 h lukemat recorderista. Ei recorderia tai virhe → opitaan kuten ennen (ei kaadeta tallennusta)."""
        try:
            from homeassistant.components.recorder import get_instance, history
            from homeassistant.util import dt as dt_util
            loppu = dt_util.utcnow()
            alku = loppu - timedelta(hours=72)
            tilat = await get_instance(self.hass).async_add_executor_job(
                history.state_changes_during_period, self.hass, alku, loppu, kos)
            naytteet = []
            for st in (tilat or {}).get(kos, []):
                k = _luku(st)
                if k is not None:
                    naytteet.append((st.last_changed.timestamp(), k))
            o = self.oppivat.get(pid)
            if o is None or o.lokerot:      # poistettu tai ehti jo oppia omista lukemista
                return
            if o.alusta_historiasta(naytteet, time.time()) is not None:
                await self.tallenna()
                self._arvioi(pid)
        except Exception:  # noqa: BLE001 — historia on lisä, ei ehto
            return

    def lista(self):
        return [self.kuvaus(pid) for pid in sorted(self.data, key=lambda x: self.data[x]["nimi"].lower())]

    @staticmethod
    def profiilit():
        return profiilit_sovellukselle()

    async def aseta(self, tiedot, jaettu=None):
        nimi = str(tiedot.get("nimi") or "").strip()[:40]
        pid = puhallin_id(tiedot.get("id") or nimi)
        if not nimi or not pid:
            raise PuhallinVirhe("puhallin_nimi_puuttuu")
        if pid not in self.data and len(self.data) >= PUHALLIN_KATTO:
            raise PuhallinVirhe("liikaa_puhaltimia")
        puh, kos, lam = (str(tiedot.get(k) or "").strip() for k in ("puhallin", "kosteus", "lampo"))
        if puh.split(".", 1)[0] not in PUHALLIN_DOMAINIT or self.hass.states.get(puh) is None:
            raise PuhallinVirhe("puhallin_ei_kelpaa")
        kt = self.hass.states.get(kos) if kos else None
        radon = str((tiedot.get("asetukset") or {}).get("profiili") or "") == "radon"
        # 🌀 1.38.0: radon käy jatkuvasti eikä tarvitse kosteusanturia (Varttivahdin profiili).
        if not (radon and not kos) and (not kos.startswith("sensor.") or kt is None
                                        or (kt.attributes.get("device_class") not in ("humidity", None)
                                            and kt.attributes.get("unit_of_measurement") != "%")):
            raise PuhallinVirhe("kosteusanturi_ei_kelpaa")
        if lam and (not lam.startswith("sensor.") or self.hass.states.get(lam) is None):
            raise PuhallinVirhe("lampoanturi_ei_kelpaa")
        for e in (puh, kos, lam):
            if e and jaettu is not None and not jaettu(e):
                raise PuhallinVirhe("laite_ei_jaettu")
        try:
            aset = asetukset(tiedot.get("asetukset") or {})
        except AsetusVirhe as e:
            raise PuhallinVirhe(str(e)) from None
        vanha = self.oppivat.get(pid)
        # 🔴 Opittu historia säilyy, kun asetuksia muutetaan samalle anturille: perustaso ei ala alusta.
        sama_anturi = pid in self.data and (self.data[pid].get("kosteus") or "") == kos
        self.data[pid] = {"nimi": nimi, "puhallin": puh, "kosteus": kos or None, "lampo": lam or None, "asetukset": aset}
        self.oppivat[pid] = Oppiva(aset, vanha.talteen() if (vanha and sama_anturi) else None)
        self.omat.setdefault(pid, False)
        self._kuuntele()
        await self.tallenna()
        self._arvioi(pid)
        # 🧠 1.40.0: uusi anturi → perustaso ja piikit Home Assistantin historiasta. ⏱ 1.40.1 (Niko 15.12.2026
        # «tallentaa todella hitaasti»): historian luku taustalla, jotta tallennus kuittautuu heti eikä odota recorderia.
        if kos and not self.oppivat[pid].lokerot:
            self.hass.async_create_task(self._alusta_historiasta(pid, kos))
        return self.kuvaus(pid)

    async def poista(self, pid):
        if pid not in self.data:
            raise PuhallinVirhe("puhallinta_ei_loydy")
        if self.omat.get(pid):
            await self._ohjaa(pid, False)
        self.data.pop(pid); self.oppivat.pop(pid, None); self.omat.pop(pid, None)
        for loppu in ("perustaso", "tila"):
            self.hass.states.async_remove(f"sensor.klevra_puhallin_{pid}_{loppu}")
        self._kuuntele()
        await self.tallenna()

    # ── Seuranta ─────────────────────────────────────────────────────────────

    def lopeta(self):
        for p in self._purut:
            p()
        self._purut = []

    def _kuuntele(self):
        self.lopeta()
        anturit = {}
        for pid, r in self.data.items():
            for e in (r.get("kosteus"), r.get("lampo"), r["puhallin"]):
                if e:
                    anturit.setdefault(e, []).append(pid)
        if anturit:
            self._purut.append(async_track_state_change_event(self.hass, list(anturit), self._muuttui))
        self._purut.append(async_track_time_interval(self.hass, self._minuutti, timedelta(seconds=60)))
        self._anturit = anturit

    @callback
    def _muuttui(self, tapahtuma):
        eid = tapahtuma.data.get("entity_id")
        for pid in list(self._anturit.get(eid, [])):
            r = self.data.get(pid)
            if not r:
                continue
            if eid == r["puhallin"]:
                self._kasin(pid, tapahtuma.data.get("old_state"), tapahtuma.data.get("new_state"))
            else:
                self._arvioi(pid)

    @callback
    def _minuutti(self, _nyt):
        for pid in list(self.data):
            self._arvioi(pid, ajastettu=True)
        self.hass.async_create_task(self.tallenna(pakota=False))

    @callback
    def _kasin(self, pid, vanha, uusi):
        """Asukas sammutti Klevran käynnistämän puhaltimen → tauko, ei heti uudelleen."""
        if vanha is None or uusi is None or vanha.state == uusi.state:
            return
        o = self.oppivat[pid]
        if uusi.state == "off" and self.omat.get(pid) and o.tila in ("kay", "kuivaus") and not getattr(self, "_oma_ohjaus", False):
            o._lopeta(time.time(), "kasin_pois")
            o.tila, o.tauko_asti = "tauko", time.time() + o.aset["tauko_min"] * 60
            self.omat[pid] = False
            self._paivita_anturit(pid)

    @callback
    def _arvioi(self, pid, ajastettu=False):
        r = self.data[pid]
        o = self.oppivat[pid]
        kos = r.get("kosteus")
        kosteus = None if (ajastettu or not kos) else _luku(self.hass.states.get(kos))
        lampo = _luku(self.hass.states.get(r["lampo"])) if r.get("lampo") else None
        if ajastettu and o.viimeisin is None and kos:
            kosteus = _luku(self.hass.states.get(kos))
        toimi = o.havainto(time.time(), kosteus, lampo)
        if toimi == "paalle":
            p = self.hass.states.get(r["puhallin"])
            if p is not None and p.state != "on":
                self.omat[pid] = True
                self.hass.async_create_task(self._ohjaa(pid, True))
        elif toimi == "pois" and self.omat.get(pid):
            self.omat[pid] = False
            self.hass.async_create_task(self._ohjaa(pid, False))
        elif toimi is None and o.tila in ("kay", "kuivaus") and self.omat.get(pid):
            # 🔴 1.41.0 [Niko 15.12.2026 «ei tunnu menevän päälle kun kosteus nousee»]: jos päällekytkentä epäonnistui
            # (laite ei vastannut tai oli tavoittamattomissa), Klevra jäi tilaan «käy» eikä yrittänyt uudelleen.
            # Nyt yritetään minuutin välein niin kauan kuin käynnin pitäisi jatkua.
            p = self.hass.states.get(r["puhallin"])
            if p is not None and p.state != "on" and time.time() - self._yritetty.get(pid, 0) >= 60:
                self.hass.async_create_task(self._ohjaa(pid, True))
        self._paivita_anturit(pid)
        if toimi:
            self.hass.async_create_task(self.tallenna())

    async def _ohjaa(self, pid, paalle):
        r = self.data.get(pid)
        if not r:
            return
        domain = r["puhallin"].split(".", 1)[0]
        self._oma_ohjaus = True
        if paalle:
            self._yritetty[pid] = time.time()
        try:
            await self.hass.services.async_call(domain, "turn_on" if paalle else "turn_off", {"entity_id": r["puhallin"]}, blocking=True)
            self.ohjausvirheet.pop(pid, None)
        except Exception as e:  # noqa: BLE001 — näytetään sovelluksessa, uusitaan _arvioi:ssa
            self.ohjausvirheet[pid] = {"aika": int(time.time()), "viesti": str(e)[:160] or type(e).__name__}
        finally:
            self._oma_ohjaus = False

    @callback
    def _paivita_anturit(self, pid):
        k = self.oppivat[pid].kuvaus(time.time())
        nimi = self.data[pid]["nimi"]
        self.hass.states.async_set(f"sensor.klevra_puhallin_{pid}_perustaso", k["perustaso"] if k["perustaso"] is not None else "unknown",
                                   {"unit_of_measurement": "%", "friendly_name": f"{nimi} perustaso", "alustava": k["perustaso_alustava"],
                                    "kaynnistysraja": k["kaynnistysraja"], "icon": "mdi:water-percent"})
        self.hass.states.async_set(f"sensor.klevra_puhallin_{pid}_tila", k["tila"],
                                   {"friendly_name": f"{nimi} oppiva tila", "syy": k["syy"], "kosteus": k["kosteus"],
                                    "icon": "mdi:fan-auto", "klevra_puhallin": True})
