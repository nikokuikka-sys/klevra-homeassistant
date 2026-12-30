"""🔁 «PÄIVITÄ, KUN LAITE PALAA» (Niko 29.12.2026 klo 9.58: Shelly putoaa verkosta toistuvasti ja palaa vain hetkeksi, joten päivitystä ei ehdi aloittaa).

Omistajan kertatilaus yhdelle Shellylle. Kun laite on ollut taas yhteydessä VAKAA_S, päivitys alkaa heti.
  · Säilyy Home Assistantin käynnistyksen yli, vanhenee VOIMASSA_S:ssa, enintään YRITYKSIA yritystä, peruttavissa ennen asennusta.
  · Yksi asennus kerrallaan koko kodissa: samat esteet kuin yöpäivityksellä (autopaivitys.esteet) ja keskeneräiset asennukset (paivitysjono.kesken).
  · Yritys kirjataan levylle ENNEN asennusta: käynnistys kesken asennuksen ei anna lisää yrityksiä.
  · Laite voi pudota heti asennuksen jälkeen. Tulos ratkeaa vasta, kun laite on palannut ja kertoo versionsa («varmistaa»).

🔴 Ei koskaan laitteelle, jonka nimi on kiellettyjen listalla (poissalaitteet-sanat.json) tai joka ohjaa kiuasta, lämmitystä, laturia, lukkoa, venttiiliä tai
   kylmälaitetta: rele voi vaihtaa tilaa, kun laite käynnistyy päivityksen jälkeen. Käyttö luetaan nimistä, huoneesta, mallista, termostaattien kohteista ja
   Klevran omista ohjauksista. 🔴 Epäselvä rele on kielletty: nimen (esim. «Eteisen valo») tai käyttäjän merkinnän on kerrottava, että se ohjaa valoa.
🔴 Mitä rele tekee päivityksen käynnistyksessä: Shellyn dokumentaatio kertoo asetuksen `initial_state` tilaksi, joka asetetaan virran kytkeytyessä, ja
   muutosluettelo (1.2.0) kertoo Mini-mallien säilyttävän tilan ohjelmallisessa käynnistyksessä. Gen4-mallille lupausta ei löytynyt, joten Klevra ei lupaa sitä.
🔴 Laiteohjelmistoa 2.2.0 ei asenneta malleihin 1PM Mini Gen3 ja Gen4 (myös Päivitykset-sivu ja yöpäivitys, `estetty_paivitys`; niissä versio
   luetaan Home Assistantista, jonka tieto voi olla vanha, ja vain tilaus kysyy sen laitteelta): se vaihtoi laitteen tunnuksen (Shellyn muutosluettelo, korjattu 2.2.1:ssä).

Home Assistantin päivitysentiteetti käyttää samaa avointa yhteyttä ja samaa komentoa (Shelly.Update) kuin suora kutsu, joten suora kutsu ei ole nopeampi.
Laite ei kuitenkaan aina muista käynnistyksen jälkeen, että uusi versio on olemassa. Silloin sitä pyydetään tarkistamaan (Shelly.CheckForUpdate).
"""
from __future__ import annotations

import asyncio
import itertools
import logging
import re
import time

_LOGGER = logging.getLogger(__name__)

AVAIN = "klevra_paivita_palatessa"
VAKAA_S = 30
VOIMASSA_S = 14 * 86400
YRITYKSIA = 2
TILAUKSIA_MAX = 20
SAILYTYS_S = 30 * 86400           # päättynyt tilaus näkyy sovelluksessa näin kauan
UUSINTA_S = 300                   # uusi versio voi asentua kahdessa vaiheessa: vanha versio on epäonnistuminen vasta tämän jälkeen
RYTMI_S = 5
TARKISTUS_S = 60                  # sama laite, uusi versio puuttuu: kysytään enintään näin usein
RPC_RAJA_S = 15
AVOIMET = ("odottaa", "asentaa", "varmistaa")
EI_YHTEYTTA = ("unavailable", "unknown")
#: Näitä ohjaava laite ei saa käynnistyä itsestään uudelleen.
KIELLETYT_LAJIT = {"climate", "water_heater", "lock", "valve", "alarm_control_panel", "siren", "humidifier", "fan"}
KIELLETYT_VERHOT = {"garage", "gate", "door"}
_juokseva = itertools.count(1)
_nyt = time.time
_mono = time.monotonic

_MINI = re.compile(r"1\s*pm\s*mini", re.I)
#: Laitemalli tai tehdasnimi, joka kertoo käytön: laturi, venttiili, termostaatti, lämmitin. «shellyevse-1234» kirjoitetaan yhteen.
_MALLIKIELTO = re.compile(r"\bev\b|evse|charg|valve|thermostat|\btrv|heat|boiler|sprinkler|irrigation|\block\b|flood", re.I)
_TERMOSTAATTI = re.compile(r"thermostat|hygrostat|climate|heating|evse|charger", re.I)


class TilausVirhe(Exception):
    """Viesti on syykoodi."""


def estetty_versio(malli, versio) -> bool:
    """Versio, jota ei koskaan asenneta tähän malliin. Tuntematon malli → varmuuden vuoksi estetty. Puhdas."""
    v = re.sub(r"^v", "", str(versio or "").strip().lower())
    return re.fullmatch(r"2\.2\.0(?:[-+.].*)?", v) is not None and (not malli or _MINI.search(str(malli)) is not None)


def estetty_paivitys(hass, eid, versio) -> bool:
    """Sama esto jokaiselle asennustielle: Päivitykset-sivu, «Päivitä kaikki», yöpäivitys ja tilaus. Vain Shellyn päivitysentiteetit."""
    if not re.match(r"v?2\.2\.0", str(versio or "").strip(), re.I):
        return False
    try:
        from homeassistant.helpers import device_registry as dr, entity_registry as er
    except ImportError:                                       # vain testien riisuttu Home Assistant: rekisteriä ei ole
        return False
    from .laitetunnus import laitekentta

    rivi = er.async_get(hass).async_get(eid)
    if rivi is None or rivi.platform != "shelly":
        return False
    laite = dr.async_get(hass).async_get(rivi.device_id) if rivi.device_id else None
    return estetty_versio(laitekentta(laite, "model") if laite is not None else None, versio)


def onnistui(t: dict, versio, uusin) -> bool:
    """Tavoiteversio, tai muu uusi versio, jota uudempaa laite ei enää tarjoa. Puhdas."""
    return bool(versio) and (str(versio) == t["tavoite"] or (not uusin and bool(t.get("ennen")) and str(versio) != t["ennen"]))


def ratkaise(t: dict, versio, uusin, nyt: float) -> dict:
    """Asennuksen tulos laitteen kertomasta versiosta. Puhdas. Vanha versio = yritys epäonnistui."""
    if onnistui(t, versio, uusin):
        return {**t, "tila": "valmis", "syy": None, "versio": str(versio), "paattyi": int(nyt)}
    if t["yrityksia"] >= YRITYKSIA:
        return {**t, "tila": "epaonnistui", "syy": t.get("syy") or "versio_ei_vaihtunut", "paattyi": int(nyt)}
    return {**t, "tila": "odottaa"}


def lue(d, nyt: float) -> dict:
    """Levyltä luetut tilaukset. Rikkinäinen rivi jää pois. Kesken jäänyt asennus varmistetaan laitteelta."""
    ulos = {}
    for eid, t in (d if isinstance(d, dict) else {}).items():
        if (not isinstance(t, dict) or not str(eid).startswith("update.") or t.get("tila") not in (*AVOIMET, "valmis", "epaonnistui", "vanhentunut", "peruttu")
                or any(not isinstance(t.get(k), int) or isinstance(t.get(k), bool) for k in ("tilattu", "vanhenee", "yrityksia"))):
            continue
        if t["tila"] in ("asentaa", "varmistaa") and not t.get("tavoite"):
            continue
        if t["tila"] not in AVOIMET and nyt - (t.get("paattyi") or 0) > SAILYTYS_S:
            continue
        ulos[eid] = {**t, "tila": "varmistaa" if t["tila"] == "asentaa" else t["tila"]}
    return ulos


def ilmoitus(t: dict, nyt: float) -> dict:
    """Yksi ilmoitus tilauksen päättyessä. Syy lähtee koodina, ei poikkeuksen tekstinä."""
    ok, nimi = t["tila"] == "valmis", t["nimi"]
    if ok and t.get("syy") == "jo_ajan_tasalla":
        otsikko, teksti = f"Ei päivitettävää: {nimi}", f"Laite palasi verkkoon, ja sen ohjelmisto {t['versio']} on jo uusin. Jos laite putoaa yhä, syy on muualla."
    elif ok:
        otsikko, teksti = f"Päivitetty: {nimi}", f"Laite palasi verkkoon, ja sen ohjelmisto päivittyi: {t.get('ennen') or '?'} → {t['versio']}. Klevra vertaa katkoja ennen ja jälkeen."
    elif t["tila"] == "vanhentunut":
        otsikko, teksti = f"Päivitys jäi tekemättä: {nimi}", "Laite ei ollut 14 päivän aikana yhteydessä tarpeeksi kauan. Tilaa päivitys uudelleen laitteen sivulta."
    else:
        otsikko, teksti = f"Päivitys epäonnistui: {nimi}", f"Klevra yritti {t['yrityksia']} kertaa. Katkaise laitteesta virta hetkeksi ja yritä uudelleen laitteen sivulta."
    return {"laji": "paivitys", "aihe": "paivitys_tehty" if ok else "paivitys_virhe", "id": next(_juokseva), "otsikko": otsikko[:120], "teksti": teksti[:300],
            "aika": int(nyt), "paivitykset": [], **({"syy": t["syy"]} if t.get("syy") else {})}


class PaivitaPalatessa:
    def __init__(self, hass, varasto=None):
        self.hass, self._varasto = hass, varasto
        self.tilaukset = {}                # update-entiteetti → tilaus
        self.ilmoitukset = []              # silta hakee (Silta._ilmoitukset_ulos)
        self._yhteys = {}                  # entiteetti → monotoninen hetki, josta laite on ollut yhteydessä yhtäjaksoisesti
        self._kysytty = {}
        self._vastaus = {}                 # entiteetti → laitteen itse kertoma uusin versio (viimeisin kysely)
        self._purut, self._ajossa = [], None

    # ── Elinkaari ──

    async def lataa(self):
        if self._varasto is None:
            from homeassistant.helpers.storage import Store

            self._varasto = Store(self.hass, 1, "klevra.paivita_palatessa")
        d = await self._varasto.async_load()
        self.tilaukset = lue((d or {}).get("tilaukset") if isinstance(d, dict) else None, _nyt())
        self.ilmoitukset = [i for i in ((d or {}).get("ilmoitukset") if isinstance(d, dict) else None) or [] if isinstance(i, dict)][-10:]

    async def tallenna(self):
        await self._varasto.async_save({"tilaukset": self.tilaukset, "ilmoitukset": self.ilmoitukset})

    def kaynnista(self):
        from datetime import timedelta

        from homeassistant.core import callback
        from homeassistant.helpers.event import async_track_time_interval

        @callback
        def muuttui(tapahtuma):
            """Lyhytkin katko aloittaa vakauden laskennan alusta, vaikka se osuisi kahden tarkistuksen väliin."""
            uusi = tapahtuma.data.get("new_state")
            if tapahtuma.data.get("entity_id") in self.tilaukset and (uusi is None or uusi.state in EI_YHTEYTTA):
                self._yhteys.pop(tapahtuma.data["entity_id"], None)

        self._purut = [self.hass.bus.async_listen("state_changed", muuttui), async_track_time_interval(self.hass, self.kierros, timedelta(seconds=RYTMI_S))]

    def lopeta(self):
        for p in self._purut:
            p()
        self._purut = []
        if self._ajossa is not None:
            self._ajossa.cancel()          # levyllä «asentaa»: tulos varmistetaan laitteelta seuraavassa käynnistyksessä

    # ── Laite ──

    def _rekisterit(self):
        from homeassistant.helpers import device_registry as dr, entity_registry as er

        return er.async_get(self.hass), dr.async_get(self.hass)

    def _laite(self, eid, vain_shelly=True):
        """(laite, laitteen ja sen osien entiteettirivit). Shellyn kanavat ovat omia laitteitaan päälaitteen alla.
        🔴 HA 2026.12: kanava on alilaite, eikä se ole laiterekisterin päälaitteiden joukossa (laiterekisteri.osalaitteet)."""
        from homeassistant.helpers import entity_registry as er

        from .laiterekisteri import osalaitteet

        r, d = self._rekisterit()
        rivi = r.async_get(eid)
        if rivi is None or rivi.domain != "update" or not rivi.device_id or (vain_shelly and (rivi.platform != "shelly" or "beta" in str(rivi.unique_id).lower())):
            return None, []
        idt = dict.fromkeys([rivi.device_id, *(x.id for x in osalaitteet(self.hass, d, rivi.device_id, rivi.config_entry_id))])
        # Pois käytöstä otettukin rele on kiinni laitteessa.
        return d.async_get(rivi.device_id), [x for i in idt for x in er.async_entries_for_device(r, i, include_disabled_entities=True)]

    def _termostaatin_kohteet(self, saannot) -> set:
        """Releet, joita jokin Home Assistantin termostaatti, kosteudensäädin tai laturi ohjaa: asetuksista (käyttöliittymä) ja entiteeteistä (YAML)."""
        r, idt = self._rekisterit()[0], set()

        def kay(x, syvyys=0):
            if isinstance(x, dict) and syvyys < 6:
                for v in x.values():
                    kay(v, syvyys + 1)
            elif isinstance(x, (list, tuple, set)) and syvyys < 6:
                for v in x:
                    kay(v, syvyys + 1)
            elif isinstance(x, str) and (e := r.async_get(x) or r.entities.get_entry(x)) is not None:
                idt.add(e.entity_id)
            elif isinstance(x, str) and re.fullmatch(r"[a-z_]+\.[a-z0-9_]+", x):
                idt.add(x)

        for m in self.hass.config_entries.async_entries():
            if m.domain != "shelly" and _TERMOSTAATTI.search(m.domain):
                kay(dict(m.data))
                kay(dict(m.options))
        for laji in ("climate", "humidifier", "water_heater"):
            osa = (self.hass.data.get("entity_components") or {}).get(laji)
            for e in getattr(osa, "entities", None) or ():
                kay([getattr(e, k, None) for k in ("heater_entity_id", "cooler_entity_id", "_heater_entity_id", "_switch_entity_id")])
        puu = {y for e in idt for y in saannot._puu(e)}
        return puu | {k for e in puu for k in saannot._kopion_kytkimet(e)}

    def _valona(self, saannot, rivi, nimet, valoksi) -> bool:
        """Kertooko nimi, laji, käyttäjän merkintä tai valokopio, että rele ohjaa valoa? 🔴 Tunnus ei kelpaa: se jää vanhaksi, kun laite nimetään uudelleen."""
        from . import poissalaitteet as P

        if rivi.domain == "light" or rivi.entity_id in valoksi:
            return True
        if P.valosana(f"{saannot._nimi(rivi.entity_id)} {nimet.get(rivi.device_id, '')}"):
            return True
        return any(e.startswith("light.") for e in saannot._samat([rivi.entity_id]))

    def kielto(self, eid) -> str | None:
        """Miksi laitetta ei saa päivittää itsestään. None = saa. 🔴 Epäselvä = kielletty («kaytto_epaselva»)."""
        laite, rivit = self._laite(eid)
        if laite is None:
            return "ei_shelly"
        saannot = getattr(self.hass.data.get("klevra_kotipoissa"), "laitteet", None)
        if saannot is None:
            return "ei_tiedossa"
        r = self._rekisterit()[0]
        merkinta = self.hass.config_entries.async_get_entry(r.async_get(eid).config_entry_id)
        if merkinta is None or merkinta.data.get("sleep_period"):
            return "paristolaite"                             # herää vain hetkeksi: vakaata yhteyttä ei tule
        return self._kayton_kielto(laite, rivit, saannot)

    def yokielto(self, eid) -> str | None:
        """🌙 Yöpäivitys: sama käyttösääntö mille tahansa laitteelle, ei vain Shellylle. Yöllä kukaan ei paina nappia, joten epäselvä rele jää väliin.
        Laite, jolla ei ole yhtään ohjaavaa entiteettiä (anturi), saa päivittyä, ellei malli tai tehdasnimi kerro laturista, venttiilistä tai lämmittimestä."""
        from .paivitysvaraus import ohjaava

        laite, rivit = self._laite(eid, vain_shelly=False)
        if laite is None:
            return "ei_tiedossa"
        if not any(ohjaava(e) for e in rivit):
            return "suojattu" if self._malli_kieltaa(laite, rivit) else None
        saannot = getattr(self.hass.data.get("klevra_kotipoissa"), "laitteet", None)
        return "ei_tiedossa" if saannot is None else self._kayton_kielto(laite, rivit, saannot)

    def _nimet(self, laite, rivit) -> dict:
        d = self._rekisterit()[1]
        return {i: x.name_by_user or x.name or "" for i in {laite.id, *(e.device_id for e in rivit)} if (x := d.async_get(i)) is not None}

    def _malli_kieltaa(self, laite, rivit) -> bool:
        """Käyttö ei näy nimestä vaan mallista tai tehdasnimestä (laturi, venttiili, termostaatti, lämmitin)."""
        from . import poissalaitteet as P
        from .laitetunnus import laitekentta

        d, nimet = self._rekisterit()[1], self._nimet(laite, rivit)
        mallit = [laitekentta(x, k) for i in nimet if (x := d.async_get(i)) is not None for k in ("model", "model_id")]
        return any(_MALLIKIELTO.search(str(x or "")) for x in (*mallit, *nimet.values())) or any(P.nimen_kielto("switch.x", str(x or "")) for x in mallit)

    def _kayton_kielto(self, laite, rivit, saannot) -> str | None:
        """Mitä laite ohjaa: nimet, huone, malli, termostaattien kohteet ja Klevran omat ohjaukset. None = selvästi valo tai ei relettä."""
        from homeassistant.helpers import area_registry as ar

        from . import poissalaitteet as P
        from . import suojatut

        d = self._rekisterit()[1]
        nimet = self._nimet(laite, rivit)
        releet = [e for e in rivit if e.domain in P.DOMAINIT and e.entity_category is None]
        valoksi = saannot._k().asetukset["valoksi"]
        # Laitteen oma nimi kertoo, mitä se ohjaa, vaikka releen nimi olisi vain «Rele 0».
        if any(P.nimen_kielto("light.x" if releet and all(e.domain == "light" for e in releet) else "switch.x", n) == "a" for n in nimet.values()):
            return "suojattu"
        alueet = ar.async_get(self.hass)
        huone = {e.entity_id: a.name for e in rivit if (d_ := d.async_get(e.device_id)) is not None
                 and (a := alueet.async_get_area(e.area_id or d_.area_id or laite.area_id or "")) is not None}
        if any(P.nimen_kielto(e.entity_id if e.domain == "light" else "switch.x", f"{saannot._nimi(e.entity_id)} {huone.get(e.entity_id, '')}", e.entity_id in valoksi) for e in releet):
            return "suojattu"
        if self._malli_kieltaa(laite, rivit):
            return "suojattu"
        if self._termostaatin_kohteet(saannot) & {e.entity_id for e in rivit}:
            return "suojattu"
        for e in rivit:
            if e.domain in ("cover", *P.DOMAINIT) and any(suojatut.estaa(self.hass, e.entity_id, p) for p in ("turn_on", "turn_off", "open_cover", "close_cover")):
                return "suojattu"
            s = self.hass.states.get(e.entity_id)
            luokka = e.device_class or e.original_device_class or (s.attributes.get("device_class") if s is not None else None)
            if e.domain in KIELLETYT_LAJIT or (e.domain == "cover" and (str(luokka) in KIELLETYT_VERHOT or P.nimen_kielto("switch.x", f"{saannot._nimi(e.entity_id)} {nimet.get(e.device_id, '')}"))):
                return "suojattu"
        if any(saannot.kielletty(e.entity_id) or P.nimen_kielto(e.entity_id, nimet.get(e.device_id, ""), e.entity_id in valoksi) for e in releet):
            return "suojattu"
        if not all(self._valona(saannot, e, nimet, valoksi) for e in releet):
            return "kaytto_epaselva"
        return None

    def _malli(self, eid):
        from .laitetunnus import laitekentta

        malli = laitekentta(self._laite(eid)[0], "model")
        return str(malli)[:60] if malli else None

    def _tila(self, eid):
        """(yhteydessä, asennettu versio, tarjottu versio)."""
        s = self.hass.states.get(eid)
        if s is None or s.state in EI_YHTEYTTA:
            return False, None, None
        a = s.attributes
        return True, a.get("installed_version"), a.get("latest_version") if s.state == "on" else None

    def _kesken(self, eid):
        s = self.hass.states.get(eid)
        return s is not None and s.attributes.get("in_progress") not in (None, False)

    # ── Tilaus ──

    def kuvaus(self):
        """Sovellukselle: vain tilauksen kentät, avoimet ensin."""
        kentat = ("nimi", "malli", "laite_id", "tila", "syy", "esteet", "ennen", "versio", "tavoite", "tilattu", "vanhenee", "yrityksia", "paattyi")
        ulos = [{"entiteetti": e, **{k: t.get(k) for k in kentat}, "yrityksia_max": YRITYKSIA} for e, t in self.tilaukset.items()]
        return sorted(ulos, key=lambda x: (x["tila"] not in AVOIMET, -x["tilattu"]))

    async def tilaa(self, tiedot):
        """{entiteetti, vahvistettu} → {tilaukset}."""
        from .laitetunnus import laitekentta

        eid = str(tiedot.get("entiteetti") or "")
        if tiedot.get("vahvistettu") is not True:
            raise TilausVirhe("vahvista")
        laite, _ = self._laite(eid)
        if laite is None:
            raise TilausVirhe("paivitysta_ei_loydy")
        kielto = self.kielto(eid)
        if kielto:
            raise TilausVirhe("kaytto_epaselva" if kielto == "kaytto_epaselva" else "laite_ei_sallittu")
        vanha = self.tilaukset.get(eid)
        if vanha is None or vanha["tila"] not in AVOIMET:
            if sum(t["tila"] in AVOIMET for t in self.tilaukset.values()) >= TILAUKSIA_MAX:
                raise TilausVirhe("tilauksia_liikaa")
            paalla, versio, uusin = self._tila(eid)
            if paalla and versio and uusin and estetty_versio(self._malli(eid), uusin):
                raise TilausVirhe("versio_estetty")
            nyt = int(_nyt())
            self.tilaukset[eid] = {"laite_id": laite.id, "nimi": str(laite.name_by_user or laite.name or "Shelly")[:60], "malli": self._malli(eid),
                                   "tila": "odottaa", "syy": None, "esteet": [], "ennen": str(versio) if versio else laitekentta(laite, "sw_version"), "versio": None, "tavoite": None,
                                   "tilattu": nyt, "vanhenee": nyt + VOIMASSA_S, "yrityksia": 0, "paattyi": None}
            self._yhteys.pop(eid, None)
            await self.tallenna()
        return {"tilaukset": self.kuvaus()}

    async def peru(self, tiedot):
        """{entiteetti} → {tilaukset}. 🔴 Alkanutta asennusta ei voi perua: laite tekee sen itse."""
        t = self.tilaukset.get(str(tiedot.get("entiteetti") or ""))
        if t is None or t["tila"] not in AVOIMET:
            raise TilausVirhe("tilausta_ei_loydy")
        if t["tila"] == "asentaa":
            raise TilausVirhe("asennus_kaynnissa")
        t.update(tila="peruttu", paattyi=int(_nyt()), esteet=[])
        await self.tallenna()
        return {"tilaukset": self.kuvaus()}

    # ── Kierros ──

    async def kierros(self, _hetki=None):
        if self._ajossa is not None and not self._ajossa.done():
            return
        if not any(t["tila"] in AVOIMET for t in self.tilaukset.values()):
            return
        self._ajossa = self.hass.async_create_background_task(self._kierros(), "klevra_paivita_palatessa")

    async def _paata(self, eid, t):
        self.tilaukset[eid] = {**t, "esteet": []}
        if t["tila"] in ("valmis", "epaonnistui", "vanhentunut"):
            self.ilmoitukset = [*self.ilmoitukset, ilmoitus(t, _nyt())][-10:]
        await self.tallenna()

    async def _kierros(self):
        for eid in [e for e, t in sorted(self.tilaukset.items(), key=lambda x: x[1]["tilattu"]) if t["tila"] in AVOIMET]:
            t, nyt = self.tilaukset[eid], _nyt()
            if t["tila"] not in AVOIMET:
                continue                                      # peruttiin edellisen asennuksen aikana
            paalla, versio, uusin = self._tila(eid)
            if not paalla:
                self._yhteys.pop(eid, None)
                if nyt >= t["vanhenee"]:
                    await self._paata(eid, {**t, "tila": "vanhentunut", "syy": "vanhentunut", "paattyi": int(nyt)})
                continue
            alku = self._yhteys.setdefault(eid, _mono())
            if t["tila"] == "varmistaa":
                # Laite palasi asennuksen jälkeen. Uusi versio ratkaisee heti, vanha vasta vakaan yhteyden jälkeen.
                if t.get("palasi") is None:
                    t["palasi"] = int(nyt)
                    await self.tallenna()
                if onnistui(t, versio, uusin) or (_mono() - alku >= VAKAA_S and nyt - t["palasi"] >= UUSINTA_S and not self._kesken(eid)):
                    self._yhteys.pop(eid, None)
                    await self._paata(eid, ratkaise(t, versio, uusin, nyt))
                continue
            if nyt >= t["vanhenee"]:
                await self._paata(eid, {**t, "tila": "vanhentunut", "syy": "vanhentunut", "paattyi": int(nyt)})
                continue
            if _mono() - alku >= VAKAA_S and await self._yrita(eid, t, versio, uusin):
                return                                        # yksi asennus kierrosta kohden

    async def _esteet(self):
        """Yöpäivityksen esteet ja muut keskeneräiset asennukset. 🔴 Tarkistuksen virhe estää."""
        from . import paivitysjono as J
        from .autopaivitys import esteet

        try:
            muut = set(await J.kesken(self.hass, J.jono(self.hass).tulokset))
            syyt = set(esteet(self.hass)) - {"paivitys_kesken"}                     # viimeisenä: tilat ovat tuoreita, kun asennus alkaa
        except Exception as e:  # noqa: BLE001
            _LOGGER.warning("Klevra: päivityksen esteitä ei voitu tarkistaa (%s)", type(e).__name__)
            return ["ei_tiedossa"]
        kopiot = muut & {"varmuuskopio", "supervisor:kopio"}
        return sorted(syyt | ({"varmuuskopiointi"} if kopiot else set()) | ({"paivitys_kesken"} if muut - kopiot or J.kaynnistyy(self.hass) else set()))

    def _merkinta(self, eid):
        rivi = self._rekisterit()[0].async_get(eid)
        return self.hass.config_entries.async_get_entry(rivi.config_entry_id) if rivi is not None and rivi.config_entry_id else None

    def _gen(self, eid):
        m = self._merkinta(eid)
        return (m.data.get("gen") or 1) if m is not None else None

    def _rpc(self, eid):
        merkinta = self._merkinta(eid)
        laite = getattr(getattr(getattr(merkinta, "runtime_data", None), "rpc", None), "device", None)
        return laite if laite is not None and getattr(laite, "initialized", False) else None

    async def _kysy_versio(self, eid):
        """Laite tarkistaa uuden version itse. Home Assistant saa vastauksen laitteen tilassa. → versio tai None."""
        rpc = self._rpc(eid)
        if rpc is None or _mono() - self._kysytty.get(eid, -1e9) < TARKISTUS_S:
            return None
        self._kysytty[eid] = _mono()
        self._vastaus.pop(eid, None)
        try:
            v = await asyncio.wait_for(rpc.call_rpc("Shelly.CheckForUpdate"), RPC_RAJA_S)
        except Exception as e:  # noqa: BLE001 — laite putosi taas tai ei pääse nettiin
            _LOGGER.info("Klevra: laite ei kertonut uutta versiota (%s)", type(e).__name__)
            return None
        vakaa = v.get("stable") if isinstance(v, dict) else None
        self._vastaus[eid] = str(vakaa["version"]) if isinstance(vakaa, dict) and vakaa.get("version") else ""
        return self._vastaus[eid]

    def _yha(self, eid, t):
        """Onko tilaus yhä odottamassa? Omistaja voi perua sen, kun laitetta tai esteitä tarkistetaan."""
        return self.tilaukset.get(eid) is t and t["tila"] == "odottaa"

    def _syy_odottaa(self, eid, t):
        """Viimeinen tarkistus juuri ennen komentoa, myös jonossa odottamisen jälkeen. Synkroninen: mitään ei ehdi väliin. None = saa asentaa."""
        from .autopaivitys import esteet

        try:
            if not self._tila(eid)[0]:
                return ["laite_ei_vastaa"]
            if estetty_paivitys(self.hass, eid, self._tila(eid)[2]):
                return ["versio_estetty"]
            if self.kielto(eid):
                return ["laite_ei_sallittu"]
            return sorted(set(esteet(self.hass)) - {"paivitys_kesken"}) or None
        except Exception as e:  # noqa: BLE001
            _LOGGER.warning("Klevra: päivityksen viimeinen tarkistus ei onnistunut (%s)", type(e).__name__)
            return ["ei_tiedossa"]

    async def _yrita(self, eid, t, versio, uusin) -> bool:
        """Asennus, jos se on nyt sallittu. True = asennus tehtiin."""
        kielto = self.kielto(eid)                             # nimi tai käyttö on voinut muuttua tilauksen jälkeen
        if kielto:
            if kielto != "ei_tiedossa":
                await self._paata(eid, {**t, "tila": "epaonnistui", "syy": "kaytto_epaselva" if kielto == "kaytto_epaselva" else "laite_ei_sallittu", "paattyi": int(_nyt())})
            return False
        if not uusin and versio and self._gen(eid) == 1:       # vanha malli kertoo uuden version aina tilassaan
            await self._paata(eid, {**t, "tila": "valmis", "syy": "jo_ajan_tasalla", "versio": str(versio), "paattyi": int(_nyt())})
            return False
        if not uusin:
            kysytty = await self._kysy_versio(eid)
            if not self._yha(eid, t):
                return False                                  # peruttiin kyselyn aikana
            if kysytty == "" and versio:                      # laite vastasi: uudempaa ei ole
                await self._paata(eid, {**t, "tila": "valmis", "syy": "jo_ajan_tasalla", "versio": str(versio), "paattyi": int(_nyt())})
                return False
            paalla, versio, uusin = self._tila(eid)           # Home Assistant päivittää entiteetin laitteen ilmoituksesta
            if not paalla or not uusin:
                return False
        malli = self._malli(eid)
        if (not malli or _MINI.search(malli)) and self._gen(eid) != 1 and not estetty_versio(malli, uusin):
            # Laite hakee sen version, jonka se itse tietää uusimmaksi. Home Assistantin tieto voi olla vanha, joten 2.2.0 varmistetaan laitteelta.
            await self._kysy_versio(eid)
            if not self._yha(eid, t) or not self._vastaus.get(eid):
                return False                                  # ei vastausta: uusi yritys, kun kyselystä on kulunut TARKISTUS_S
            uusin = self._vastaus[eid]
        if estetty_versio(malli, uusin):
            await self._esta(eid, t, ["versio_estetty"])      # odotetaan seuraavaa versiota
            return False
        syyt = await self._esteet()
        if syyt:
            await self._esta(eid, t, syyt)
            return False
        if not self._yha(eid, t) or not self._tila(eid)[0]:
            return False                                      # peruttiin tai laite putosi tarkistuksen aikana
        return await self._asenna(eid, t, str(versio) if versio else None, str(uusin))

    async def _esta(self, eid, t, syyt):
        if self._yha(eid, t) and t.get("esteet") != syyt:
            t["esteet"] = syyt
            await self.tallenna()

    async def _asenna(self, eid, t, versio, uusin) -> bool:
        """Sama asennus kuin sovelluksen «Päivitä»-napista: tulos näkyy myös Päivitykset-sivulla."""
        from .hallinta import Hallinta

        h = Hallinta(self.hass)
        tulokset = h._paivitystulokset()
        if not tulokset.alku(eid, versio, uusin, _nyt()):     # heti esteiden tarkistuksen jälkeen: muu asennus ei ehdi väliin
            return False
        t.update(tila="asentaa", tavoite=uusin, ennen=versio or t.get("ennen"), yrityksia=t["yrityksia"] + 1, syy=None, esteet=[], palasi=None)
        try:
            await self.tallenna()                             # 🔴 ennen komentoa
        except Exception:
            tulokset.loppu(eid, False, "asennus_epaonnistui", _nyt())
            t.update(tila="odottaa")
            raise
        esti = []

        def ennen_komentoa():
            esti[:] = self._syy_odottaa(eid, t) or []
            return None if not esti else "versio_estetty" if "versio_estetty" in esti else "peruttu"

        await h._asenna(eid, {"entity_id": eid}, ennen_komentoa)
        if esti:                                              # komento ei lähtenyt: yritystä ei kulu
            t.update(tila="odottaa", tavoite=None, yrityksia=t["yrityksia"] - 1, esteet=[e for e in esti if e not in ("laite_ei_vastaa", "laite_ei_sallittu")])
            await self.tallenna()
            return True
        self._yhteys.pop(eid, None)
        t = {**t, "syy": (tulokset.hae(eid) or {}).get("syy"), "tila": "varmistaa"}
        paalla, versio, seuraava = self._tila(eid)
        # Yhteydessä oleva laite, joka kertoo uuden version, on valmis. Muuten odotetaan, että laite on palannut ja vakaa.
        await self._paata(eid, ratkaise(t, versio, seuraava, _nyt()) if paalla and onnistui(t, versio, seuraava) else t)
        return True


def hae(hass):
    return hass.data.get(AVAIN)
