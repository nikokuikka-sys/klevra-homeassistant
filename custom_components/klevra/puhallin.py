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
from homeassistant.helpers.event import async_call_later, async_track_state_change_event, async_track_time_interval
from homeassistant.helpers.storage import Store

from .oppiva import ANTURIKATKO_S, AsetusVirhe, Oppiva, asetukset, profiili_nimesta, profiilit_sovellukselle
from . import anturituoreus, komentokonteksti, kytkinkohteet, puhallinhistoria, suojatut

PUHALLIN_AVAIN = "klevra_puhaltimet"
PUHALLIN_DOMAINIT = ("switch", "fan", "light", "input_boolean")
PUHALLIN_KATTO = 10
TALLENNUS_S = 300
LOKI_MAX = 60
TARKISTUS_S = 120   # 1.42.0: näin kauan käynnistyksestä tarkistetaan, että laite oikeasti käy
EI_SAMMU_JARRU_S = 3600   # sammutus epäonnistui kahdesti: puhallinta ei oteta uudelleen «käsin käynnistettynä» tämän ajan
VAHVISTUS_S = TARKISTUS_S + 30   # oma komento odottaa laitteen tilailmoitusta: pidempi kuin sammutuksen tarkistus, jotta uusinta ehtii ennen hoitoonottoa
PYSAYTYS_YRITYKSIA = 2   # Home 1 / Niko 16.12.2026: sammutus tarkistetaan; yksi uusintayritys, sitten ilmoitus


class PuhallinVirhe(ValueError):
    """Syykoodi sovellukselle."""


def puhallin_id(nimi):
    t = str(nimi or "").strip().lower().replace("ä", "a").replace("ö", "o").replace("å", "a")
    return re.sub(r"[^a-z0-9]+", "_", t).strip("_")[:30]


def alkupera(tila, hass=None):
    """Kuka käynnisti puhaltimen: Home Assistantin tilamuutoksen konteksti [Home 1 / Niko 16.12.2026: Varttivahti tai muu ohjaus voi kumota
    Klevran sammutuksen]. Kontekstissa `user_id` (käyttäjä sovelluksesta tai käyttöliittymästä), `parent_id` (automaatio tai skripti); ei
    kumpaakaan → muutos tuli HA:n ulkopuolelta (laite itse, Shellyn pilvi, Varttivahti)."""
    c = getattr(tila, "context", None)
    if c is None:
        return "tuntematon lähde"
    if hass is not None and komentokonteksti.klevran(hass, c):
        return "Klevra-sovellus"
    if getattr(c, "user_id", None):
        return "Home Assistantin käyttäjä (sovellus tai käyttöliittymä)"
    if getattr(c, "parent_id", None):
        return "Home Assistantin automaatio tai skripti"
    return "HA:n ulkopuolelta (laite itse tai pilvi, esim. Shelly tai Varttivahti)"


def ohitetun_selite(x):
    """Ohjauslokin rivi: äkillinen nousu havaittiin, mutta puhallin ei käynnistynyt (Niko 29.12.2026)."""
    def luku(a):
        return f"{a:.1f}".rstrip("0").rstrip(".").replace(".", ",")
    raja = f", suihkuun vaaditaan {luku(x['raja'])}" if x.get("raja") else ""
    miksi = {"pieni": f"nousu oli liian pieni tai lyhyt{raja}", "pomppaus": f"edellinen käynti päättyi alle 2 h sitten{raja}",
             "virhelukema": "yksi poikkeava lukema, odotettiin vahvistusta", "tauko": "puhallin oli tauolla", "sauna": "sauna oli käynnissä",
             "hiljainen_aika": "hiljainen aika", "jaatymisraja": "lämpötila oli alle jäätymisrajan",
             "kasin_pois": "puhallin sammutettiin käsin samasta kosteudesta"}.get(x["syy"], "ehto ei täyttynyt")
    return f"Kosteus nousi äkillisesti {luku(x['nousu'])} %-yks. ({luku(x['kosteus'])} %), mutta puhallinta ei käynnistetty: {miksi}."


def _vyohyke():
    """Home Assistantin asetettu aikavyöhyke; None (= prosessin vyöhyke), jos sitä ei saada."""
    try:
        from homeassistant.util import dt as dt_util
        return dt_util.now().tzinfo
    except Exception:  # noqa: BLE001 — ohjaus ei saa pysähtyä aikavyöhykkeeseen
        return None


def _luku(tila):
    try:
        return float(tila.state) if tila is not None else None
    except (TypeError, ValueError):
        return None


#: Kuuma lukema, jota anturi ei ole ilmoittanut uudelleen näin pitkään aikaan, on jäänyt jumiin (sama enimmäisaika kuin saunatilalla).
KUUMA_VANHENEE_S = 6 * 3600


def _lampo(tila, raja):
    """Lämpötila. Jumiin jäänyt kuuma lukema on sama kuin puuttuva anturi; viileä ja vakaa lukema kelpaa vanhanakin."""
    c, aika = _luku(tila), getattr(tila, "last_reported", None)
    if c is not None and c >= raja - 10 and aika is not None and time.time() - aika.timestamp() > KUUMA_VANHENEE_S:
        return None
    return c


class OppivatPuhaltimet:
    def __init__(self, hass):
        self.hass = hass
        self._varasto = Store(hass, 1, "klevra.puhaltimet")
        self.data = {}            # id → {nimi, puhallin, kosteus, lampo, asetukset}
        self.oppivat = {}         # id → Oppiva
        self.omat = {}            # id → Klevra käynnisti (True) vai ei
        self._purut = []
        self._tarkistukset = set()   # odottavat käynnin ja sammutuksen tarkistukset (peruutukset)
        self._tallennettu = 0.0
        self._yritetty = {}       # id → viimeisin päällekytkentäyritys (1.41.0)
        self.ohjausvirheet = {}   # id → {aika, viesti}
        self._kaynnisti = {}      # id → {aika, teksti}: kuka käynnisti puhaltimen viimeksi (alkupera)
        self._ei_sammu = {}       # id → hetki, jolloin sammutus epäonnistui kahdesti (retake-jarru)
        self.loki = {}            # id → ohjausloki [{aika, teko, syy, tulos, viesti}] (1.42.0)
        # Muu kuin ohjaus (odotus, käsin sammutus, jo päällä) omana listanaan: vanha sovellus näyttäisi ne ohjauslokissa virheinä.
        self.huomiot = {}         # id → [{aika, laji, syy, viesti}]
        self._odottaa = {}        # id → [[tavoite, asti]]: omat komennot, joiden tilailmoitus ei ole vielä tullut (vanhin ensin)
        self._vaiti = {}          # id → hetki, jolloin kosteusanturi viimeksi kuului (sovelluksessa «Anturi ei kuulu»)
        self._odotti = {}         # id → mitä odotettiin viimeksi (kirjataan vain muutos)

    # ── Varasto ──────────────────────────────────────────────────────────────

    async def lataa(self):
        d = await self._varasto.async_load()
        for pid, r in ((d or {}).get("puhaltimet") or {}).items():
            radon = ((r.get("asetukset") or {}) if isinstance(r, dict) else {}).get("profiili") == "radon"
            if not isinstance(r, dict) or not r.get("puhallin") or not (r.get("kosteus") or radon):
                continue
            self.data[pid] = {k: r.get(k) for k in ("nimi", "puhallin", "kosteus", "lampo", "sauna_lampo", "asetukset")}
            try:
                self.oppivat[pid] = Oppiva(r.get("asetukset"), r.get("tila"))
            except AsetusVirhe:
                self.oppivat[pid] = Oppiva(None, r.get("tila"))
            self.omat[pid] = bool(r.get("oma"))
            self.loki[pid] = [x for x in (r.get("loki") or []) if isinstance(x, dict)][-LOKI_MAX:]
            self.huomiot[pid] = [x for x in (r.get("huomiot") or []) if isinstance(x, dict)][-LOKI_MAX:]
            o = self.oppivat[pid]
            if isinstance(r.get("vaiti"), (int, float)):      # uudelleenkäynnistys ei kirjaa samaa katkoa uudelleen
                self._vaiti[pid] = r["vaiti"]
            self._odotti[pid] = o.tila if o.tila in ("sauna", "tauko") else None   # uudelleenkäynnistys ei kirjaa samaa uudelleen
            nyt = time.time()
            self._odottaa[pid] = [[x[0], nyt + VAHVISTUS_S] for x in (r.get("odottaa_vahvistusta") or [])
                                  if isinstance(x, (list, tuple)) and len(x) == 2 and x[0] in ("on", "off") and x[1] > nyt]
            if self._odotettu(pid) == "off":      # sammutuksen tarkistus hävisi uudelleenkäynnistyksessä
                self._tarkista_myohemmin(lambda pid=pid: self._tarkista_pysahtyi(pid, 1))
        self._kuuntele()

    async def tallenna(self, pakota=True):
        nyt = time.time()
        if not pakota and nyt - self._tallennettu < TALLENNUS_S:
            return
        self._tallennettu = nyt
        await self._varasto.async_save({"puhaltimet": {
            pid: {**r, "tila": self.oppivat[pid].talteen(), "oma": self.omat.get(pid, False), "loki": self.loki.get(pid, []),
                  "huomiot": self.huomiot.get(pid, []), "odottaa_vahvistusta": self._odottaa.get(pid, []),
                  "vaiti": self._vaiti.get(pid)}
            for pid, r in self.data.items()}})

    # ── Hallinta ─────────────────────────────────────────────────────────────

    def kuvaus(self, pid):
        r = self.data[pid]
        nyt = time.time()
        t = self.hass.states.get(r["puhallin"])
        self.oppivat[pid].vyohyke = _vyohyke()
        k = self.oppivat[pid].kuvaus(nyt)
        # 🧠 1.38.0 profiiliehdotus: nimestä (puhallin, laite, huone) kuten Varttivahdissa, muuten opitusta käytöstä.
        laite = (t.attributes.get("friendly_name") if t is not None else None) or ""
        ehdotus = profiili_nimesta(r["nimi"], laite, r["puhallin"]) or k.get("opittu_ehdotus")
        return {"id": pid, "nimi": r["nimi"], "puhallin": r["puhallin"], "kosteus_anturi": r["kosteus"],
                "lampo_anturi": r.get("lampo"), "sauna_anturi": r.get("sauna_lampo"), "puhallin_paalla": (t.state == "on") if t is not None else None,
                "puhallin_tila": t.state if t is not None else "puuttuu", "ohjausvirhe": self.ohjausvirheet.get(pid),
                "klevra_kaynnisti": bool(self.omat.get(pid)), "anturi": self._anturi(pid),
                "kaynnisti": (self._kaynnisti.get(pid) or {}).get("teksti") if k.get("syy") == "kasin_paalle" and k.get("tila") in ("kay", "kuivaus") else None, "loki": list(reversed(self.loki.get(pid, [])[-30:])),
                "huomiot": list(reversed(self.huomiot.get(pid, [])[-30:])),
                **k, "profiili_ehdotus": ehdotus if ehdotus != k.get("profiili") else None}

    def _anturi(self, pid):
        """Kosteusanturin kuuluvuus sovellukselle: {tila: kuuluu | odotetaan | ei_kuulu, viimeksi}. None = anturia ei ole valittu."""
        if not self.data[pid].get("kosteus"):
            return None
        if pid in self._vaiti:
            return {"tila": "ei_kuulu", "viimeksi": int(self._vaiti[pid])}
        return {"tila": "odotetaan" if self.oppivat[pid].anturi_vanha else "kuuluu", "viimeksi": None}

    def _lue_kosteus(self, pid, kos):
        """Kosteus, jolla saa ohjata, tai None. Kirjaa samalla, kuuluuko anturi (`o.anturi_vanha`, huomiot).
        🔴 Hetken poissa ollut anturi (`unavailable`) ei ole vanha: suihkun alku tunnistetaan silloinkin (a1260:n koe 30.12.2026)."""
        o, nyt, t = self.oppivat[pid], time.time(), anturituoreus.lue(self.hass, kos)
        luku = _luku(self.hass.states.get(kos)) if t is not None and not t["vanha"] else None
        if luku is not None:
            o.anturi_vanha = False
            if self._vaiti.pop(pid, None) is not None:
                self._huomio(pid, "anturi_palasi", None, "Kosteusanturi kuuluu taas. Puhallin seuraa kosteutta.")
            return luku, nyt - t["ika_s"] if t["ble"] else nyt
        o.anturi_vanha = bool(t and t["vanha"]) or o.luettu is not None and nyt - o.luettu > ANTURIKATKO_S
        # Käynnistyksen jälkeen anturille annetaan aika ilmoittautua, ennen kuin asukkaalle kerrotaan.
        if o.anturi_vanha and pid not in self._vaiti and (anturituoreus.ei_kuulu(t) or anturituoreus.seurattu(self.hass) > ANTURIKATKO_S):
            self._vaiti[pid] = o.luettu or nyt - (t["ika_s"] if t is not None else 0)
            syy = ("Tarkista anturin paristo ja laite, joka välittää sen Bluetooth-viestit." if t is not None and t["ble"]
                   else "Tarkista anturin paristo ja yhteys.")
            self._huomio(pid, "anturi_ei_kuulu", None, f"Kosteusanturi ei kuulu, joten puhallin ei käynnisty itsestään kosteudesta. {syy}")
        return None, None

    def _lampotila(self, eid, raja):
        return _lampo(self.hass.states.get(eid), raja) if anturituoreus.tuore(self.hass, eid) else None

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
            if o is None or o.lokerot or o.anturi_vanha:      # poistettu, anturi ei kuulu tai ehti jo oppia omista lukemista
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
        puh, kos, lam, sau = (str(tiedot.get(k) or "").strip() for k in ("puhallin", "kosteus", "lampo", "sauna_lampo"))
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
        # 🧖 #412: löylyhuoneen anturi omana kenttänään (valinnainen).
        if sau and (not sau.startswith("sensor.") or self.hass.states.get(sau) is None):
            raise PuhallinVirhe("saunaanturi_ei_kelpaa")
        for e in (puh, kos, lam, sau):
            if e and jaettu is not None and not jaettu(e):
                raise PuhallinVirhe("laite_ei_jaettu")
        try:
            aset = asetukset(tiedot.get("asetukset") or {})
        except AsetusVirhe as e:
            raise PuhallinVirhe(str(e)) from None
        vanha = self.oppivat.get(pid)
        # 🔴 Opittu historia säilyy, kun asetuksia muutetaan samalle anturille: perustaso ei ala alusta.
        sama_anturi = pid in self.data and (self.data[pid].get("kosteus") or "") == kos
        self.data[pid] = {"nimi": nimi, "puhallin": puh, "kosteus": kos or None, "lampo": lam or None, "sauna_lampo": sau or None,
                          "asetukset": aset}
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
        self._vaiti.pop(pid, None); self.huomiot.pop(pid, None); self._odotti.pop(pid, None); self._odottaa.pop(pid, None)
        for loppu in ("perustaso", "tila"):
            self.hass.states.async_remove(f"sensor.klevra_puhallin_{pid}_{loppu}")
        self._kuuntele()
        await self.tallenna()

    # ── Seuranta ─────────────────────────────────────────────────────────────

    def lopeta(self):
        """Purku: kuuntelijat ja odottavat tarkistukset pois."""
        self._irrota()
        for p in self._tarkistukset:
            p()
        self._tarkistukset = set()

    def _irrota(self):
        """Vain kuuntelijat: asetusten muutos ei peru jo odottavaa tarkistusta."""
        for p in self._purut:
            p()
        self._purut = []

    def _tarkista_myohemmin(self, tyo):
        """`tyo` ajetaan TARKISTUS_S kuluttua HA:n silmukassa. 🔴 Pelkkä lambda menisi säikeeseen, jossa `async_create_task` kaatuu."""
        peruutus = None

        @callback
        def aja(_nyt):
            self._tarkistukset.discard(peruutus)
            tyo()

        peruutus = async_call_later(self.hass, TARKISTUS_S, aja)
        if peruutus:
            self._tarkistukset.add(peruutus)

    def _kuuntele(self):
        self._irrota()
        anturit = {}
        for pid, r in self.data.items():
            for e in (r.get("kosteus"), r.get("lampo"), r.get("sauna_lampo"), r["puhallin"]):
                if e:
                    anturit.setdefault(e, []).append(pid)
        if anturit:
            self._purut.append(async_track_state_change_event(self.hass, list(anturit), self._muuttui))
        self._purut.append(async_track_time_interval(self.hass, self._minuutti, timedelta(seconds=60)))
        self._purut.append(self.hass.bus.async_listen("automation_triggered", self._saunatila_ajettu))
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

    # ── Oman komennon vahvistus ──────────────────────────────────────────────
    # 🔴 Niko 29.12.2026: laite (Shelly) ilmoittaa uuden tilan vasta sekunteja palvelukutsun jälkeen. Kutsun ajan tosi, kaikille puhaltimille
    # yhteinen lippu ei kattanut tätä: oma sammutus kirjautui «käsin», ja vielä päällä näkyvä puhallin otettiin hoitoon ja käynnistettiin uudelleen.

    def _odotettu(self, pid):
        """Tila, johon viimeisin vahvistamaton oma komento vie puhaltimen; None = mitään ei odoteta."""
        jono = [x for x in self._odottaa.get(pid, []) if x[1] > time.time()]
        self._odottaa[pid] = jono
        return jono[-1][0] if jono else None

    def _tuleva_tila(self, pid):
        t = self.hass.states.get(self.data[pid]["puhallin"])
        return self._odotettu(pid) or (t.state if t is not None else None)

    def _odota_vahvistusta(self, pid, paalle):
        """Merkitse oma komento odottamaan tilailmoitusta. Palauttaa jonon rivin tai None, kun tila on jo oikea (ilmoitusta ei tule)."""
        tavoite, asti = "on" if paalle else "off", time.time() + VAHVISTUS_S
        if self._odotettu(pid) == tavoite:
            rivi = self._odottaa[pid][-1]
            rivi[1] = asti
            return rivi
        if self._tuleva_tila(pid) == tavoite:
            return None
        rivi = [tavoite, asti]
        self._odottaa[pid].append(rivi)
        return rivi

    def _oma_muutos(self, pid, vanha, uusi):
        """Onko tilamuutos odotettu vahvistus omalle komennolle. Vastakkainen aito muutos (asukas painoi) päättää odotuksen."""
        self._odotettu(pid)      # vanhentuneet pois
        jono = self._odottaa[pid]
        if not jono:
            return False
        for i, (tavoite, _asti) in enumerate(jono):
            if tavoite == uusi.state:
                del jono[:i + 1]
                return True
        if vanha.state in ("on", "off") and uusi.state in ("on", "off"):
            jono.clear()
            return False
        return True      # yhteys katkesi tai palasi kesken komennon: laitteen vanha tila ei ole asukkaan painallus

    def _komenna(self, pid, paalle):
        """Ohjaus taustalle. Odotus merkitään heti, jottei samalla hetkellä tuleva toinen anturilukema tulkitse vanhaa tilaa."""
        self._odota_vahvistusta(pid, paalle)
        self.hass.async_create_task(self._ohjaa(pid, paalle))

    @callback
    def _kasin(self, pid, vanha, uusi):
        """Asukas sammutti Klevran käynnistämän puhaltimen → tauko, ei heti uudelleen.
        1.43.0: asukas (tai toinen ohjaus) käynnisti puhaltimen → Klevra ottaa käynnin hoitoon ja sammuttaa kuivana."""
        if vanha is None or uusi is None or vanha.state == uusi.state:
            return
        if kytkinkohteet.kokeilussa(self.hass, self.data[pid]["puhallin"]):
            return      # 🔘 painikkeen kokeilu palauttaa tilan itse: se ei ole asukkaan käynnistys eikä sammutus
        if self._oma_muutos(pid, vanha, uusi):
            return
        o = self.oppivat[pid]
        if uusi.state == "off" and vanha.state == "on":
            self._huomio(pid, "kasin_pois", None, f"Puhallin sammutettiin: {alkupera(uusi, self.hass)}.")
        if uusi.state == "on" and not self.omat.get(pid):
            if not self._jarru(pid) and o.kasin_kaynnissa(time.time()):
                self.omat[pid] = True
                a = alkupera(uusi, self.hass)
                self._kaynnisti[pid] = {"aika": int(time.time()), "teksti": a}
                self._kirjaa(pid, True, "kasin_paalle", "havaittu", f"Puhallin käynnistettiin: {a}. Klevra sammuttaa sen, kun tila on kuiva.")
                self._paivita_anturit(pid)
            return
        if uusi.state == "off" and self.omat.get(pid) and o.tila in ("kay", "kuivaus"):
            o.sammutettu_kasin(time.time())
            self.omat[pid] = False
            self._paivita_anturit(pid)

    def ajastus_ohi(self, pid, jatkaa):
        """🔘 Painikkeen sammutusaika täyttyi (kytkinkohteet_ha.py). True = kosteusohjaus tarvitsee puhallinta yhä: se jää päälle, ja Klevra sammuttaa sen kuivana.
        Muuten käynti päättyy: kuivana tavalliseen odotukseen, kosteana kuten asukkaan sammutus, jottei puhallin käynnisty heti uudelleen."""
        o, nyt = self.oppivat[pid], time.time()
        perus, _ = o.perustaso(nyt)
        kostea = perus is not None and not o.anturi_vanha and o.viimeisin is not None and o.viimeisin > perus + o.aset["pois_marginaali"]
        oma = o.tila in ("kay", "kuivaus", "sauna") and o.syy != "kasin_paalle"
        if jatkaa and (oma or kostea):
            if o.tila not in ("kay", "kuivaus", "sauna"):
                o._aloita(nyt, "kay", "kasin_paalle", o.viimeisin)
            self.omat[pid] = True
            self._paivita_anturit(pid)
            return True
        if o.tila in ("kay", "kuivaus", "sauna"):
            o.sammutettu_kasin(nyt) if kostea or oma else o._lopeta(nyt, "ajastin")
        self.omat[pid] = False
        self._paivita_anturit(pid)
        return False

    async def aseta_palotauko(self, paalla):
        """🔥 1.57.0: palohälytys → kaikki oppivat puhaltimet pois ja ohjaus tauolle (savu ei saa levitä).
        Kun savu on poistunut, ohjaus jatkuu tavalliseen tapaan (paloturva.py)."""
        self.palotauko = bool(paalla)
        if not paalla:
            return
        for pid in list(self.data):
            p = self.hass.states.get(self.data[pid]["puhallin"])
            # Oma käynnistys voi olla matkalla, vaikka laite näyttää vielä «off»: sammutus lähtee silloinkin.
            if p is not None and (p.state == "on" or self._odotettu(pid) == "on"):
                self.omat[pid] = False
                await self._ohjaa(pid, False)

    @callback
    def _saunatila_ajettu(self, tapahtuma):
        """🧖 «Lopeta saunatila» ajaa automaation `klevra_psaunatila…_pois` ilman laukaisinta (automation.trigger), jolloin tapahtumassa ei ole
        `source`-kenttää. Silloin myös puhaltimen saunatila päättyy heti. Jäähtymisestä tai kiukaasta päättynyt odottaa kuten ennen."""
        t = self.hass.states.get(tapahtuma.data.get("entity_id") or "")
        tunnus = str(t.attributes.get("id") or "") if t is not None else ""
        if not tunnus.startswith("klevra_psaunatila") or tunnus.endswith("_liike"):
            return
        for pid in list(self.data):
            if not tunnus.endswith("_pois"):
                self.oppivat[pid].sauna_alkaa()
            elif tapahtuma.data.get("source") is None:
                self.lopeta_sauna(pid)

    @callback
    def lopeta_sauna(self, pid):
        o = self.oppivat.get(pid)
        if o is None:
            raise PuhallinVirhe("puhallinta_ei_loydy")
        toimi = o.lopeta_sauna(time.time())
        self._kirjaa_odotus(pid)
        if toimi == "paalle" and not getattr(self, "palotauko", False):
            self.omat[pid] = True
            if self._tuleva_tila(pid) != "on":
                self._komenna(pid, True)
        self._paivita_anturit(pid)
        self.hass.async_create_task(self.tallenna())
        return {"id": pid, "tila": o.tila, "syy": o.syy}

    @callback
    def _arvioi(self, pid, ajastettu=False):
        if getattr(self, "palotauko", False):
            return      # 🔥 1.57.0: palohälytyksen aikana puhaltimia ei käynnistetä
        r = self.data[pid]
        if kytkinkohteet.kokeilussa(self.hass, r["puhallin"]):
            return
        o = self.oppivat[pid]
        kos = r.get("kosteus")
        luku, kuultu = self._lue_kosteus(pid, kos) if kos else (None, None)
        kosteus = luku if not ajastettu or o.viimeisin is None else None
        lampo = self._lampotila(r["lampo"], o.aset["sauna_raja"]) if r.get("lampo") else None
        o.vyohyke = _vyohyke()
        o.sauna_anturi = bool(r.get("sauna_lampo"))
        sauna = self._lampotila(r["sauna_lampo"], o.aset["sauna_raja"]) if r.get("sauna_lampo") else None
        if luku is not None and o.anturi_luettu(time.time(), kuultu):
            kosteus = luku      # myös minuuttiajossa: harvan anturin seuraava lukema tarvitsee vertailukohdan
        toimi = o.havainto(time.time(), kosteus, lampo, sauna)
        self._kirjaa_odotus(pid)
        if o.ohitettu:
            self._huomio(pid, "nousu_ohitettu", o.ohitettu["syy"], ohitetun_selite(o.ohitettu))
            o.ohitettu = None
        if toimi == "paalle":
            p = self.hass.states.get(r["puhallin"])
            if p is not None and self._tuleva_tila(pid) != "on":
                self.omat[pid] = True
                self._komenna(pid, True)
            elif p is not None and o.aset.get("kasin_sammutus"):
                self._huomio(pid, "jo_paalla", o.syy)
                # 🔴 1.43.0 [Niko 15.12.2026 «se käy aika pitkään»]: puhallin oli jo päällä (edellinen ohjaus tai käsin),
                # kun Klevran sääntö käynnisti käynnin. Ennen omistus jäi muualle, eikä Klevra koskaan sammuttanut sitä.
                self.omat[pid] = True
        elif toimi == "pois" and self.omat.get(pid):
            self.omat[pid] = False
            if not kytkinkohteet.ajastettu(self.hass, r["puhallin"]):      # 🔘 painikkeen «Sammuta itsestään» sammuttaa vasta ajallaan
                self._komenna(pid, False)
        elif toimi is None and o.tila == "odottaa" and not self.omat.get(pid):
            # 1.43.0: puhallin käy jo (esim. edellinen ohjaus jätti sen päälle) → hoitoon kuten käsin käynnistetty.
            p = self.hass.states.get(r["puhallin"])
            # Oma, vielä vahvistamaton sammutus: päällä näkyvä tila on vanha, ei asukkaan käynnistys.
            if p is not None and p.state == "on" and self._odotettu(pid) != "off" and not self._jarru(pid) and o.kasin_kaynnissa(time.time()):
                o.kasin_yo_asti = None   # valmiiksi päällä ollut (ajastus, edellinen ohjaus): ei hiljaisen ajan lupaa
                self.omat[pid] = True
                a = alkupera(p, self.hass)
                self._kaynnisti[pid] = {"aika": int(time.time()), "teksti": a}
                self._kirjaa(pid, True, "kasin_paalle", "havaittu", f"Puhallin kävi jo (käynnisti: {a}); Klevra sammuttaa sen, kun tila on kuiva.")
        elif toimi is None and o.tila in ("kay", "kuivaus") and self.omat.get(pid):
            # 🔴 1.41.0 [Niko 15.12.2026 «ei tunnu menevän päälle kun kosteus nousee»]: jos päällekytkentä epäonnistui
            # (laite ei vastannut tai oli tavoittamattomissa), Klevra jäi tilaan «käy» eikä yrittänyt uudelleen.
            # Nyt yritetään minuutin välein niin kauan kuin käynnin pitäisi jatkua.
            p = self.hass.states.get(r["puhallin"])
            if p is not None and p.state != "on" and time.time() - self._yritetty.get(pid, 0) >= 60:
                self._komenna(pid, True)
        self._paivita_anturit(pid)
        if toimi:
            self.hass.async_create_task(self.tallenna())

    async def _ohjaa(self, pid, paalle, pysaytys_yritys=1):
        r = self.data.get(pid)
        if not r:
            return
        if paalle and getattr(self, "palotauko", False):
            return      # 🔥 jonossa ollut käynnistys ei lähde palohälytyksen alettua
        domain = r["puhallin"].split(".", 1)[0]
        odotus = self._odota_vahvistusta(pid, paalle)
        if paalle:
            self._yritetty[pid] = time.time()
        o = self.oppivat.get(pid)
        syy = o.syy if o else None
        try:
            await suojatut.kutsu(self.hass, domain, "turn_on" if paalle else "turn_off", {"entity_id": r["puhallin"]}, blocking=True)
            if odotus:
                odotus[1] = time.time() + VAHVISTUS_S      # kutsu voi kestää: aika alkaa sen lopusta
            self.ohjausvirheet.pop(pid, None)
            self._kirjaa(pid, paalle, syy, "ok")
            if paalle:
                # 🔔 1.42.0 (kuten Varttivahdin hälytys «ei käy, vaikka käynnisti sen»): tarkistus kahden minuutin päästä.
                self._tarkista_myohemmin(lambda pid=pid: self._tarkista_kay(pid))
            else:
                # 🔔 Sammutuskin tarkistetaan: lokin «ok» kertoo vain, ettei palvelukutsu heittänyt poikkeusta. Jos laite pysyy päällä
                # (assumed_state, väärä entiteetti, toinen kytkin), se kirjataan, yritetään kerran uudelleen ja sitten ilmoitetaan.
                self._tarkista_myohemmin(lambda pid=pid, y=pysaytys_yritys: self._tarkista_pysahtyi(pid, y))
        except Exception as e:  # noqa: BLE001 — näytetään sovelluksessa, uusitaan _arvioi:ssa
            viesti = str(e)[:160] or type(e).__name__
            self.ohjausvirheet[pid] = {"aika": int(time.time()), "viesti": viesti}
            self._kirjaa(pid, paalle, syy, "virhe", viesti)

    def _huomio(self, pid, laji, syy, viesti=None):
        rivi = {"aika": int(time.time()), "laji": laji, "syy": syy}
        if viesti:
            rivi["viesti"] = viesti
        self.huomiot[pid] = [*self.huomiot.get(pid, []), rivi][-LOKI_MAX:]

    def _kirjaa_odotus(self, pid):
        """Odotus kirjataan alkaessaan: sauna, tauko, sekä hiljainen aika ja jäätymisraja, kun kosteus muuten käynnistäisi."""
        o = self.oppivat[pid]
        mita = o.tila if o.tila in ("sauna", "tauko") else None
        if o.tila == "odottaa" and o.syy in ("hiljainen_aika", "jaatymisraja") and o.viimeisin is not None and not o.anturi_vanha:
            perus, _ = o.perustaso(time.time())
            if perus is not None and o.viimeisin >= perus + o.aset["nousu"]:
                mita = o.syy
        if mita and mita != self._odotti.get(pid):
            self._huomio(pid, "odotti", mita)
        self._odotti[pid] = mita

    def _kirjaa(self, pid, paalle, syy, tulos, viesti=None):
        rivi = {"aika": int(time.time()), "teko": "paalle" if paalle else "pois", "syy": syy, "tulos": tulos}
        if viesti:
            rivi["viesti"] = viesti
        loki = self.loki.setdefault(pid, [])
        # Toistuva sama virhe (uusinta minuutin välein) kirjataan kerran: viimeisin rivi päivittyy.
        if loki and tulos != "ok" and loki[-1].get("tulos") == tulos and loki[-1].get("viesti") == viesti \
                and loki[-1].get("teko") == rivi["teko"]:
            loki[-1]["aika"], loki[-1]["toistoja"] = rivi["aika"], loki[-1].get("toistoja", 1) + 1
        else:
            loki.append(rivi)
        self.loki[pid] = loki[-LOKI_MAX:]

    @callback
    def _tarkista_kay(self, pid):
        o, r = self.oppivat.get(pid), self.data.get(pid)
        if not o or not r or o.tila not in ("kay", "kuivaus"):
            return
        t = self.hass.states.get(r["puhallin"])
        if t is None or t.state != "on":
            self._kirjaa(pid, True, o.syy, "ei_kay",
                         f"Puhallin ei käy, vaikka Klevra käynnisti sen (tila {t.state if t else 'puuttuu'}). Tarkista laite ja sulake.")

    def _jarru(self, pid):
        """True, kun sammutus epäonnistui äskettäin kahdesti: laite ei tottele, joten silmukkaa (ota hoitoon → sammuta → ota hoitoon)
        ei jatketa; ohjausvirhe pysyy näkyvissä ja puhallin jää asukkaan käsiin."""
        return time.time() - self._ei_sammu.get(pid, 0) < EI_SAMMU_JARRU_S

    @callback
    def _tarkista_pysahtyi(self, pid, yritys):
        o, r = self.oppivat.get(pid), self.data.get(pid)
        if not o or not r:
            return
        if self._odotettu(pid) != "off":
            return   # laite sammui jo: jos se on taas päällä, joku muu käynnisti sen
        if o.tila in ("kay", "kuivaus") and not getattr(self, "palotauko", False):
            return   # Klevra haluaa puhaltimen nyt käyntiin (uusi käynti alkoi): ei ristiriitaa
        t = self.hass.states.get(r["puhallin"])
        if t is None or t.state != "on":
            self._ei_sammu.pop(pid, None)
            return   # pysähtyi (tai ei tavoitettavissa): ei jatkotoimia
        if yritys < PYSAYTYS_YRITYKSIA:
            self._kirjaa(pid, False, o.syy, "ei_pysahtynyt",
                         f"Puhallin on yhä päällä {TARKISTUS_S // 60} min sammutuksen jälkeen (tila {t.state}). Yritetään sammuttaa uudelleen.")
            self.hass.async_create_task(self._ohjaa(pid, False, yritys + 1))
            return
        viesti = (f"Puhallin ei sammu, vaikka Klevra yritti {PYSAYTYS_YRITYKSIA} kertaa (tila {t.state}). "
                  "Tarkista laite: ohjattava entiteetti, assumed_state tai toinen kytkin.")
        self._kirjaa(pid, False, o.syy, "ei_pysahtynyt", viesti)
        self.ohjausvirheet[pid] = {"aika": int(time.time()), "viesti": viesti}
        self._ei_sammu[pid] = time.time()

    # ── 1.42.0: historia ja tapahtumien korjaus ─────────────────────────────

    async def historia(self, pid, jakso, teho_w=None, kuukausi=None, vuosi=None, jalkeen=None):
        if pid not in self.data:
            raise PuhallinVirhe("puhallinta_ei_loydy")
        r, o = self.data[pid], self.oppivat[pid]
        nyt = time.time()
        try:
            alku, loppu = puhallinhistoria.jakson_rajat(jakso, nyt, kuukausi, vuosi)
        except ValueError:
            raise PuhallinVirhe("jakso_ei_kelpaa") from None
        try:
            from homeassistant.components.recorder import get_instance, history
            from homeassistant.util import dt as dt_util
        except ImportError:
            raise PuhallinVirhe("historia_ei_kaytossa") from None
        rec = get_instance(self.hass)
        alku_dt, loppu_dt = dt_util.utc_from_timestamp(alku), dt_util.utc_from_timestamp(loppu)
        lyhyt = loppu - alku <= puhallinhistoria.LYHYT_HISTORIA_S and nyt - alku <= puhallinhistoria.LYHYT_HISTORIA_S

        async def muutokset(eid):
            if not eid:
                return []
            if lyhyt:
                # 🔴 Argumentit HA:n järjestyksessä: no_attributes, descending, limit, include_start_time_state. Aiempi (eid, False, None, True)
                # meni descending=None, limit=True (= LIMIT 1): historia palautti yhden tilan, joten käyrät olivat suoria ja käynti sulkematon.
                d = await rec.async_add_executor_job(history.state_changes_during_period, self.hass, alku_dt, loppu_dt, eid,
                                                     True, False, None, True)
                return [(st.last_changed.timestamp(), st.state) for st in (d or {}).get(eid, [])]
            from homeassistant.components.recorder.statistics import statistics_during_period
            jakso_ha = "day" if jakso == "vuosi" else "hour"
            d = await rec.async_add_executor_job(statistics_during_period, self.hass, alku_dt, loppu_dt, {eid}, jakso_ha,
                                                 None, {"mean"})
            ulos = []
            for rivi in (d or {}).get(eid, []):
                t = rivi.get("start")
                t = t.timestamp() if hasattr(t, "timestamp") else float(t or 0)
                ulos.append((t, rivi.get("mean")))
            return ulos

        def luvut(rivit):
            ulos = []
            for t, v in rivit:
                try:
                    ulos.append((t, float(v)))
                except (TypeError, ValueError):
                    continue
            return ulos

        try:
            kos = luvut(await muutokset(r.get("kosteus")))
            lam = luvut(await muutokset(r.get("lampo")))
            tilat = await muutokset(r["puhallin"]) if lyhyt else None
        except Exception:  # noqa: BLE001
            raise PuhallinVirhe("historia_ei_kaytossa") from None
        k = puhallinhistoria.koosta(jakso, nyt, kos, lam, tilat, teho_w, o.tapahtumat, rajat=(alku, loppu))
        # 🧖 #412: löylyhuoneen lämpö omana sarjanaan [aika, °C] (pisteet pysyvät kolmen arvon muodossa).
        if r.get("sauna_lampo"):
            try:
                sau = luvut(await muutokset(r.get("sauna_lampo")))
            except Exception:  # noqa: BLE001
                sau = []
            k["sauna_pisteet"] = [[t, v] for t, v in puhallinhistoria.lokeroi(sau, k["alku"], k["loppu"], k["lokero_s"])] if sau else []
        k = puhallinhistoria.rajaa_jalkeen(k, jalkeen) if jalkeen is not None else k   # klevra-home #416
        kuv = o.kuvaus(nyt)
        return {**k, "perustaso": kuv["perustaso"], "kaynnistysraja": kuv["kaynnistysraja"],
                "yla": o.aset.get("yla"), "pois_marginaali": o.aset.get("pois_marginaali")}

    async def korjaa(self, pid, alku, laji):
        if pid not in self.data:
            raise PuhallinVirhe("puhallinta_ei_loydy")
        try:
            e = self.oppivat[pid].korjaa(float(alku), str(laji))
        except (AsetusVirhe, TypeError, ValueError) as v:
            raise PuhallinVirhe(str(v) if isinstance(v, AsetusVirhe) else "laji_ei_kelpaa") from None
        if e is None:
            raise PuhallinVirhe("tapahtumaa_ei_loydy")
        await self.tallenna()
        return e

    @callback
    def _paivita_anturit(self, pid):
        k = self.oppivat[pid].kuvaus(time.time())
        nimi = self.data[pid]["nimi"]
        self.hass.states.async_set(f"sensor.klevra_puhallin_{pid}_perustaso", k["perustaso"] if k["perustaso"] is not None else "unknown",
                                   {"unit_of_measurement": "%", "friendly_name": f"{nimi} perustaso", "alustava": k["perustaso_alustava"],
                                    "kaynnistysraja": k["kaynnistysraja"], "icon": "mdi:water-percent"})
        self.hass.states.async_set(f"sensor.klevra_puhallin_{pid}_tila", k["tila"],
                                   {"friendly_name": f"{nimi} oppiva tila", "syy": k["syy"], "kosteus": k["kosteus"],
                                    "anturi": (self._anturi(pid) or {}).get("tila"),
                                    "icon": "mdi:fan-auto", "klevra_puhallin": True})
