"""🧖 Milloin sauna on lämmin, Home Assistant -kerros (Niko 28.12.2026). Laskenta: saunaoppi.py.

Seuraa löylyhuoneen mittaria, kuuluttaa valitut vaiheet kaiuttimista (kaiuttimet.py `ilmoita`) ja näyttää tilanteen anturina, josta sovellus ja
ohjauspaneeli lukevat sen. Opitut käyrät ovat vain kodissa (`.storage/klevra.saunaoppi`).
🔴 Kiuasta ei ohjata koskaan. Ainoa kytkentä on kodin oman puhuvan automaation pois ja takaisin päälle, vain omistajan valinnasta.
🔴 Sama asia ei kuulu Klevran kaiuttimista kahdesti: kodin oma automaatio ja Klevra tietävät, mitä toinen on jo sanonut."""
from datetime import datetime, timedelta, timezone
import logging
import re
import time

from . import saunaoppi as O

_LOGGER = logging.getLogger(__name__)
AVAIN = "klevra_saunaoppi"
TIKKI = timedelta(seconds=15)
RAAKA_PV, TUNNIT_PV = 30, 400      # tarkka historia riittää niin pitkälle kuin koti sitä säilyttää
OMA_S = 30                         # Klevran oma puhe näkyy Home Assistantissa palvelukutsuna: sitä ei luulla kodin automaatioksi
SANOTTU_S = 30 * 60                # kiuas päälle → kodin automaatio puhuu usein ennen kuin mittari ehtii nousta
VIESTI_S = 60 * 60
VUOROJA = 60
PUHETTA = {"tts", "notify", "persistent_notification", "assist_satellite"}
SOITINTA = {"media_player.play_media", "media_player.volume_set", "media_player.volume_mute", "media_player.turn_on", "media_player.media_pause",
            "media_player.media_play", "media_player.media_stop", "music_assistant.play_announcement"}
_VALMIS = re.compile(r"\b(?:lämmin|lämmennyt)\b")
_PIAN = re.compile(r"\b(?:pian|kohta|kuluttua|minuutin)\b")


def lauseen_vaihe(t):
    """Kodin automaation lause → lammin, alku tai None (aika-arvio: ei kummankaan päällekkäinen)."""
    t = " ".join(str(t or "").lower().split())
    return None if _PIAN.search(t) else "lammin" if _VALMIS.search(t) else "alku"


def _tekstit(x):
    if isinstance(x, str):
        yield x
    elif isinstance(x, dict):
        for v in x.values():
            yield from _tekstit(v)
    elif isinstance(x, (list, tuple)):
        for v in x:
            yield from _tekstit(v)


def puhuu_saunasta(asetukset):
    from .kaiuttimet import on_saunakuulutus

    a = asetukset if isinstance(asetukset, dict) else {}
    return any(on_saunakuulutus(t) for k in ("actions", "action", "sequence", "use_blueprint") for t in _tekstit(a.get(k)))


def vain_puhuu(asetukset):
    """Tekeekö automaatio muuta kuin puhuu. Tuntematon askel (blueprint, laite, skripti) → False: sellaista ei kytketä pois."""
    a = asetukset if isinstance(asetukset, dict) else {}
    if a.get("use_blueprint"):
        return False

    def askel(x):
        if isinstance(x, (list, tuple)):
            return all(askel(y) for y in x)
        if not isinstance(x, dict):
            return False
        p = x.get("action") or x.get("service")
        if isinstance(p, str):
            return p.split(".", 1)[0] in PUHETTA or p in SOITINTA
        if "delay" in x or "condition" in x or "wait_template" in x or "wait_for_trigger" in x or "variables" in x:
            return True
        sisalla = [x[k] for k in ("choose", "sequence", "then", "else", "default", "parallel") if k in x]      # ehdot eivät ole toimintoja
        return bool(sisalla) and all(askel(y) for y in sisalla)

    toimet = a.get("actions") or a.get("action") or []
    return bool(toimet) and askel(toimet)


def asteina(tila):
    """Mittarin lukema °C tai None."""
    x = O._luku(getattr(tila, "state", None)) if tila is not None else None
    if x is None:
        return None
    return (x - 32) / 1.8 if (tila.attributes or {}).get("unit_of_measurement") == "°F" else x


def _iso(t):
    return datetime.fromtimestamp(t, timezone.utc).isoformat(timespec="seconds") if t is not None else None


def uutinen(vanha, uusi):
    """Kannattaako tilanne lähettää sovellukselle heti: vaihe, kuulutus tai jäljellä oleva minuutti muuttui."""
    def k(s):
        a = getattr(s, "attributes", None) or {}
        return getattr(s, "state", None), a.get("viesti_aika"), a.get("jaljella_min")
    return vanha is not None and uusi is not None and k(vanha) != k(uusi)


class SaunaVirhe(Exception):
    """Syy sovellukselle (hallinta kääntää Hylatyksi)."""

    def __init__(self, syy, viesti):
        super().__init__(syy)
        self.tiedot = {"viesti": viesti}


class SaunaOppi:
    def __init__(self, hass, kello=time.time):
        from homeassistant.helpers.storage import Store

        self.hass, self._kello = hass, kello
        self._varasto = Store(hass, 1, "klevra.saunaoppi")
        self.asetukset = {**O.OLETUS, "kuulutukset": dict(O.OLETUS["kuulutukset"])}
        self.sauna = O.Sauna(self.asetukset)
        self.vuorot = []             # tuntitilastojen saunavuorot: vain alkuhetki, ei aikaa
        self.haettu = None           # mistä mittarista historia on luettu
        self.kuullut = []            # automaatiot, joiden on kuultu puhuvan saunasta
        self.pois = []               # automaatiot, jotka Klevra kytki pois omistajan valinnasta
        self.klevra_sanoi, self.koti_sanoi = {}, {}      # vaihe → milloin
        self.kerrottu = {}           # vaihe → milloin se kuului kaiuttimista tässä lämmityksessä
        self.viesti = None           # {teksti, aika}
        self._oma = 0
        self.kuuntelijat, self._purut, self._mittari = [], [], None
        self._nahty = None
        self._valmis = False
        self.entiteetti = None       # Klevran oman anturin tunnus

    # ── elinkaari ──

    async def lataa(self):
        d = await self._varasto.async_load() or {}
        self._aseta({**self.asetukset, **O.kelpo_asetukset(d.get("asetukset"))}, d.get("kerrat"), d.get("kesken"))
        self.vuorot = [int(x) for x in d.get("vuorot") or []]
        self.haettu = d.get("haettu")
        self.kuullut, self.pois = list(d.get("kuullut") or []), list(d.get("pois") or [])
        self.klevra_sanoi, self.koti_sanoi = dict(d.get("klevra_sanoi") or {}), dict(d.get("koti_sanoi") or {})
        self.kerrottu = dict(d.get("kerrottu") or {})

    def _aseta(self, asetukset, kerrat=None, kesken=None):
        asetukset["kuulutukset"] = {**O.OLETUS["kuulutukset"], **(asetukset.get("kuulutukset") or {})}
        self.asetukset = asetukset
        self.sauna = O.Sauna(asetukset, kerrat if kerrat is not None else self.sauna.kerrat, kesken)

    async def _tallenna(self):
        self.sauna.muuttui = False
        await self._varasto.async_save({"asetukset": self.asetukset, "kerrat": self.sauna.kerrat, "kesken": self.sauna.kesken(), "vuorot": self.vuorot,
                                        "haettu": self.haettu, "kuullut": self.kuullut, "pois": self.pois,
                                        "klevra_sanoi": self.klevra_sanoi, "koti_sanoi": self.koti_sanoi, "kerrottu": self.kerrottu})

    def kaynnista(self):
        from homeassistant.core import callback
        from homeassistant.helpers.event import async_track_time_interval

        @callback
        def kuuntele(tapahtuma):
            self._palvelukutsu(tapahtuma)

        @callback
        def tikki(_nyt):
            self._tikki()

        self._purut += [self.hass.bus.async_listen("call_service", kuuntele), async_track_time_interval(self.hass, tikki, TIKKI)]
        self._seuraa()
        self._tausta(self._jatka_keskelta(), "klevra_sauna_alku")

    def lopeta(self):
        for p in self._purut:
            p()
        self._purut = []
        if self._mittari:
            self._mittari()
            self._mittari = None

    def _tausta(self, coro, nimi):
        luo = getattr(self.hass, "async_create_background_task", None)
        return luo(coro, nimi) if luo is not None else self.hass.async_create_task(coro)

    def _seuraa(self):
        from homeassistant.core import callback
        from homeassistant.helpers.event import async_track_state_change_event

        if self._mittari:
            self._mittari()
            self._mittari = None
        if not self.asetukset["paalla"] or not self.asetukset["anturi"]:
            return

        @callback
        def muutos(e):
            if self._valmis:
                self._lukema(e.data.get("new_state"))

        self._mittari = async_track_state_change_event(self.hass, [self.asetukset["anturi"]], muutos)

    # ── lukemat ──

    async def _jatka_keskelta(self):
        """Uudelleenkäynnistys kesken lämmityksen: puuttuvat lukemat historiasta. Vanhoja vaiheita ei kuuluteta jälkikäteen."""
        try:
            if self.asetukset["paalla"] and self.asetukset["anturi"]:
                nyt = self._kello()
                alku = max(self.sauna.viime[0] if self.sauna.viime else 0, nyt - 86400) if self.sauna.tila != "lepo" else nyt - 3 * 3600
                for t, c in await self._raaka(alku, nyt):
                    self._kasittele(self.sauna.havainto(t, c), t)
        except Exception as e:  # noqa: BLE001 — ilman historiaa jatketaan nykyisestä lukemasta
            _LOGGER.debug("Klevra-sauna: historiaa ei saatu (%s)", type(e).__name__)
        self._valmis = True
        self._lukema(self.hass.states.get(self.asetukset["anturi"]) if self.asetukset["anturi"] else None)

    def _lukema(self, tila):
        c = asteina(tila)
        if c is None or not self.asetukset["paalla"]:
            return self._ilmoita_kuuntelijoille()
        t = getattr(tila, "last_updated", None)
        t = min(self._kello(), t.timestamp()) if t is not None else self._kello()
        if self.sauna.tila == "lepo":
            self.sauna.ulko = self._ulko()
        self._kasittele(self.sauna.havainto(t, c), t)

    def _tikki(self):
        if not self._valmis or not self.asetukset["paalla"] or not self.asetukset["anturi"]:
            return
        tila = self.hass.states.get(self.asetukset["anturi"])
        aika = getattr(tila, "last_reported", None) if asteina(tila) is not None else None
        if aika is not None and self.sauna.viime and abs(asteina(tila) - self.sauna.viime[1]) < 0.01:
            self.sauna.elossa(min(self._kello(), aika.timestamp()))
        self._kasittele(self.sauna.tikki(self._kello()), self._kello())

    def _kasittele(self, vaiheet, t):
        if "alku" in vaiheet:
            self._uusi_lammitys()
        for v in vaiheet:
            if self._kello() - t <= O.VANHA_S:
                self._kuuluta(v)
        if self.sauna.muuttui:
            self._tausta(self._tallenna(), "klevra_sauna_tallennus")
        self._ilmoita_kuuntelijoille()

    def _uusi_lammitys(self):
        raja = self.sauna.alku - SANOTTU_S
        self.klevra_sanoi, self.kerrottu = {}, {}
        self.koti_sanoi = {k: v for k, v in self.koti_sanoi.items() if v >= raja and k == "alku"}
        self.viesti = None

    def _ulko(self):
        for s in self.hass.states.async_all("weather"):
            x = O._luku(s.attributes.get("temperature"))
            if x is not None:
                return round((x - 32) / 1.8 if s.attributes.get("temperature_unit") == "°F" else x, 1)
        return None

    # ── kuulutus ──

    def koti_puhuu(self):
        """Kodin oma automaatio kertoo itse, että sauna lämpenee ja on lämmin. Ilman omistajan valintaa oletetaan näin, kun sellainen on."""
        p = self.asetukset["puhuja"]
        return p == "koti" or (p is None and bool(self.automaatiot()))

    def _kieli(self):
        """Kodin kuulutuskieli (kaiuttimet.py). Kaiuttimet ilman kielivalintaa → suomi."""
        from .kaiuttimet import AVAIN as KAIUTIN_AVAIN

        k = getattr(self.hass.data.get(KAIUTIN_AVAIN), "kuulutuskieli", "fi")
        return k if k in O.KIELET else "fi"

    def _kuuluta(self, vaihe):
        nyt = self._kello()
        x = O.lause(vaihe, self.sauna, nyt, self.koti_puhuu() or vaihe in self.koti_sanoi, self._kieli())
        if x is None:
            return
        teksti, avaimet = x
        if "sauna_lampenee" in avaimet or "sauna_lammin" in avaimet:
            self.klevra_sanoi[vaihe] = nyt
        self.viesti, self._oma = {"teksti": teksti, "aika": nyt}, nyt
        self._tausta(self._soita_vaihe(vaihe, teksti, avaimet, nyt, self._kieli()), "klevra_sauna_kuulutus")

    async def _soita_vaihe(self, vaihe, teksti, avaimet, nyt, kieli="fi"):
        if await self._soita(teksti, avaimet, kieli):
            self.kerrottu[vaihe] = nyt
            await self._tallenna()
            self._ilmoita_kuuntelijoille()

    async def _soita(self, teksti, avaimet, kieli="fi"):
        """→ True = ainakin yhteen lähetettiin. Hiljaiset tunnit, laitteet ja äänentaso ovat kaikkien kuulutusten yhteiset (kaiuttimet.py)."""
        from .kaiuttimet import AVAIN as KAIUTIN_AVAIN

        self._oma = self._kello()
        try:
            k = self.hass.data.get(KAIUTIN_AVAIN)
            if k is None:
                return False
            if hasattr(k, "ilmoita"):
                return bool(await k.ilmoita("sauna", teksti, avaimet, kieli=kieli))
            if not k.kaytossa or k._hiljaista():
                return False
            pt = self.hass.data.get("klevra_paloturva")
            t = await k.kuuluta("sauna", teksti, puhe=pt.puhe() if pt is not None else None, avain=avaimet[0] if len(avaimet) == 1 else None)
            return any(s is None for s in t.values())
        except Exception as e:  # noqa: BLE001 — kuulutus on lisä
            _LOGGER.warning("Klevra-sauna: kuulutus ei onnistunut (%s)", type(e).__name__)
            return False
        finally:
            self._oma = self._kello()

    def _palvelukutsu(self, tapahtuma):
        try:
            from .kaiuttimet import kuulutuksen_tiedot, on_saunakuulutus

            d = tapahtuma.data
            t, _ = kuulutuksen_tiedot(d.get("domain"), d.get("service"), d.get("service_data"))
            if on_saunakuulutus(t):
                self.koti_sanoo(t, getattr(tapahtuma, "context", None))
        except Exception as e:  # noqa: BLE001 — kuuntelija ei saa häiritä palvelukutsuja
            _LOGGER.debug("Klevra-sauna: palvelukutsu ohitettiin (%s)", type(e).__name__)

    def koti_sanoo(self, teksti, konteksti=None):
        """Kodin automaatio puhuu saunasta. → True = Klevra on jo sanonut saman tästä lämmityksestä, joten sitä ei toisteta Klevran kaiuttimiin."""
        if not self.asetukset["paalla"]:
            return False
        nyt, vaihe = self._kello(), lauseen_vaihe(teksti)
        oma = nyt - self._oma < OMA_S
        tunnukset = {getattr(konteksti, "id", None), getattr(konteksti, "parent_id", None)} - {None}
        for s in self.hass.states.async_all("automation") if tunnukset else ():
            if s.context.id in tunnukset and s.entity_id not in self.kuullut:
                self.kuullut = (self.kuullut + [s.entity_id])[-10:]
                self._tausta(self._tallenna(), "klevra_sauna_tallennus")
        if vaihe is None:
            return False
        sanottu = self.klevra_sanoi.get(vaihe)
        if sanottu is not None and (self.sauna.tila != "lepo" or nyt - sanottu < SANOTTU_S):
            return True
        if not oma:
            self.koti_sanoi[vaihe] = nyt
        return False

    # ── kodin oma automaatio ──

    def _automaatio_oliot(self):
        k = self.hass.data.get("automation")
        return {e.entity_id: e for e in getattr(k, "entities", None) or []}

    def automaatiot(self):
        """Päällä olevat automaatiot, jotka puhuvat saunasta: [{entiteetti, nimi, vain_puhuu}]."""
        ulos, oliot = [], self._automaatio_oliot()
        for eid in dict.fromkeys(list(oliot) + self.kuullut):
            s = self.hass.states.get(eid)
            if s is None or s.state != "on":
                continue
            a = getattr(oliot.get(eid), "raw_config", None)
            if eid in self.kuullut or puhuu_saunasta(a):
                ulos.append({"entiteetti": eid, "nimi": str(s.attributes.get("friendly_name") or eid)[:80], "vain_puhuu": vain_puhuu(a)})
        return ulos

    async def aseta_puhuja(self, tiedot):
        p = tiedot.get("puhuja")
        if p not in ("klevra", "koti"):
            raise SaunaVirhe("vaara_pyynto", "Tarkista tiedot ja yritä uudelleen.")
        if p == "klevra":
            a = self.automaatiot()
            if a and tiedot.get("vahvistettu") is not True:
                raise SaunaVirhe("vahvista", "Vahvista ensin, että kodin oma automaatio kytketään pois päältä.")
            if any(not x["vain_puhuu"] for x in a):
                raise SaunaVirhe("sauna_automaatio_tekee_muuta", "Automaatio tekee muutakin kuin puhuu, joten Klevra ei kytke sitä pois.")
            for x in a:
                await self.hass.services.async_call("automation", "turn_off", {"entity_id": x["entiteetti"], "stop_actions": False}, blocking=True)
                self.pois = list(dict.fromkeys(self.pois + [x["entiteetti"]]))
        else:
            for eid in self.pois:
                if self.hass.states.get(eid) is not None:
                    await self.hass.services.async_call("automation", "turn_on", {"entity_id": eid}, blocking=True)
            self.pois = []
        self.asetukset["puhuja"] = p
        await self._tallenna()
        self._ilmoita_kuuntelijoille()
        return self.sivu()

    # ── asetukset ──

    async def aseta(self, tiedot):
        uudet = O.kelpo_asetukset({k: v for k, v in tiedot.items() if k != "puhuja"})
        if not uudet or set(tiedot) - set(uudet):
            raise SaunaVirhe("vaara_pyynto", "Tarkista tiedot ja yritä uudelleen.")
        seuraava = {**self.asetukset, **uudet, "kuulutukset": {**self.asetukset["kuulutukset"], **uudet.get("kuulutukset", {})}}
        if "anturi" in uudet and uudet["anturi"] not in {x["entiteetti"] for x in self.mittarit()}:
            raise SaunaVirhe("sauna_anturi_ei_kelpaa", "Valitse löylyhuoneen lämpömittari.")
        if seuraava["paalla"] and not seuraava["anturi"]:
            raise SaunaVirhe("sauna_anturi_puuttuu", "Valitse ensin löylyhuoneen lämpömittari.")
        if uudet.get("paalla") and not self.asetukset["paalla"] and seuraava["puhuja"] is None and self.automaatiot():
            raise SaunaVirhe("sauna_valitse_puhuja", "Kodin oma automaatio kertoo jo saunasta. Valitse ensin, kumpi puhuu.")
        vaihtui = seuraava["anturi"] != self.asetukset["anturi"]
        if vaihtui:
            self._aseta(seuraava, [], None)          # toisen mittarin käyrät eivät päde
            self.vuorot, self.haettu = [], None
        else:
            self.sauna.a = self.asetukset = seuraava
            if "tavoite" in uudet:
                self.sauna.aseta_tavoite(uudet["tavoite"])
        if "paalla" in uudet and not uudet["paalla"]:
            self._aseta(seuraava, self.sauna.kerrat, None)
        await self._tallenna()
        if vaihtui or "paalla" in uudet:
            self._seuraa()
            if seuraava["paalla"]:
                self._valmis = False
                self._tausta(self._kayttoon(), "klevra_sauna_kayttoon")
        self._ilmoita_kuuntelijoille()
        return self.sivu()

    async def _kayttoon(self):
        if self.haettu != self.asetukset["anturi"]:
            await self.hae_historia()
        await self._jatka_keskelta()

    async def unohda(self, tiedot):
        if tiedot.get("vahvistettu") is not True:
            raise SaunaVirhe("vahvista", "Vahvista ensin, että opitut lämmityskerrat poistetaan.")
        self.sauna.kerrat, self.vuorot, self.haettu = [], [], self.asetukset["anturi"]
        await self._tallenna()
        self._ilmoita_kuuntelijoille()
        return self.sivu()

    async def kokeile(self, _tiedot=None):
        avaimet, kieli = ["sauna_lampenee", "sauna_arvio_30", "sauna_yleensa_30"], self._kieli()
        ok = await self._soita(O.lauseet(avaimet, kieli), avaimet, kieli)
        return {"kuului": ok}

    # ── historia ──

    async def _raaka(self, alku, loppu):
        from homeassistant.components.recorder import get_instance, history
        from homeassistant.util import dt as dt_util

        eid = self.asetukset["anturi"]
        d = await get_instance(self.hass).async_add_executor_job(
            history.state_changes_during_period, self.hass, dt_util.utc_from_timestamp(alku), dt_util.utc_from_timestamp(loppu), eid, False, False, None, False)
        return [(s.last_updated.timestamp(), asteina(s)) for s in (d or {}).get(eid, []) if s.last_updated.timestamp() > alku and asteina(s) is not None]

    async def hae_historia(self):
        """Aiemmat lämmitykset kerran. Tarkka historia opettaa, tuntitilastoista tulee vain päivä."""
        eid, nyt = self.asetukset["anturi"], self._kello()
        try:
            raaka = await self._raaka(nyt - RAAKA_PV * 86400, nyt)
            kerrat = await self.hass.async_add_executor_job(O.kerrat_historiasta, raaka, {**self.asetukset})
            vuorot = await self._tuntivuorot(eid, min((t for t, _ in raaka), default=nyt), nyt)
        except Exception as e:  # noqa: BLE001 — historia ei ole käytössä: opitaan tästä eteenpäin
            _LOGGER.info("Klevra-sauna: aiempia lämmityksiä ei saatu historiasta (%s)", type(e).__name__)
            return
        if eid != self.asetukset["anturi"]:
            return
        self.sauna.kerrat = O.yhdista(self.sauna.kerrat, kerrat)
        self.vuorot, self.haettu = vuorot, eid
        await self._tallenna()

    async def _tuntivuorot(self, eid, raja, nyt):
        from homeassistant.components.recorder import get_instance
        from homeassistant.components.recorder.statistics import statistics_during_period
        from homeassistant.util import dt as dt_util

        from .kiuastakautuva import laske_tunneista

        d = await get_instance(self.hass).async_add_executor_job(
            statistics_during_period, self.hass, dt_util.utc_from_timestamp(nyt - TUNNIT_PV * 86400), dt_util.utc_from_timestamp(raja), {eid}, "hour",
            {"temperature": "°C"}, {"mean", "min", "max"})
        def aika(x):
            return x.timestamp() if hasattr(x, "timestamp") else float(x or 0)

        rivit = [(aika(r.get("start")), r.get("min"), r.get("max"), r.get("mean")) for r in (d or {}).get(eid, [])]
        _, alut = laske_tunneista(rivit, 1000)
        return [int(a) for a in alut][-VUOROJA:]

    # ── sovellukselle ──

    def mittarit(self):
        """Lämpömittarit. Saunan ja löylyhuoneen mittarit ensin."""
        from homeassistant.helpers import area_registry, device_registry, entity_registry

        er, dr, ar = entity_registry.async_get(self.hass), device_registry.async_get(self.hass), area_registry.async_get(self.hass)
        kiukaat, ulos = set(), []
        for e in self.hass.config_entries.async_entries("klevra"):
            kiukaat |= set(e.options.get("kiukaat") or {})
        jaettu = self.hass.data.get("klevra_jaettu")
        for s in self.hass.states.async_all("sensor"):
            if s.attributes.get("device_class") != "temperature" or "klevra_mittari" in s.attributes or (jaettu is not None and not jaettu(s.entity_id, s)):
                continue
            m = er.async_get(s.entity_id)
            laite = dr.async_get(m.device_id) if m is not None and m.device_id else None
            alue = ar.async_get_area((m.area_id if m is not None else None) or getattr(laite, "area_id", None) or "")
            nimi, huone = str(s.attributes.get("friendly_name") or s.entity_id)[:80], alue.name if alue else None
            sopii = s.entity_id in kiukaat or bool(re.search(r"(?i)saun|löyly|loyly|kiua", f"{nimi} {huone or ''} {s.entity_id}"))
            c = asteina(s)
            ulos.append({"entiteetti": s.entity_id, "nimi": nimi, "huone": huone, "lampo": round(c, 1) if c is not None else None, "sopii": sopii,
                         "_j": (s.entity_id not in kiukaat, not sopii, nimi.lower())})
        ulos.sort(key=lambda x: x.pop("_j"))
        return ulos[:60]

    def nyt(self):
        """Tilanne juuri nyt: anturin ominaisuudet, sovelluksen kortti ja ohjauspaneeli. Listat lyhyinä teksteinä (Klevran siirtomuoto)."""
        s, t, tav = self.sauna, self._kello(), self.asetukset["tavoite"]
        lepo = s.tila == "lepo"
        jumi = not lepo and s.jumissa(t)
        tila = "ei_vastaa" if jumi else s.tila
        a = s.arvio(t)
        o = [k for k in O.opitut(s.kerrat, tav)]
        y = O.yleensa(s.kerrat, tav)
        viimeksi = next((O.kesto(k, tav) for k in reversed(s.kerrat) if k in o), None)
        ulos = {"klevra_sauna": True, "lahde": self.asetukset["anturi"], "tila": tila, "tavoite": tav, "opittu": len(o), "tarvitaan": O.OPITTAVA_VAH,
                "yleensa_min": round(y / 60) if y is not None else None, "viimeksi_min": round(viimeksi / 60) if viimeksi is not None else None,
                "vali_s": round(s.vali) if s.vali else None, "yksi_ok": s.sallittu("yksi"), "viisi_ok": s.sallittu("viisi")}
        v = self.viesti if self.viesti and t - self.viesti["aika"] < VIESTI_S else None
        ulos |= {"viesti": v["teksti"] if v else None, "viesti_aika": _iso(v["aika"]) if v else None}
        if lepo:
            return ulos
        pisteet = s.kayra + ([[s.huippu, s.huippu_t - s.alku]] if s.huippu > s.kayra[-1][0] else [])
        askel = max(1, -(-len(pisteet) // 23))
        pisteet = pisteet[:-1][::askel] + pisteet[-1:]
        return {**ulos, "lampo": round(s.viime[1], 1), "lukema_aika": _iso(s.viime[0]), "alkoi": _iso(s.alku), "kerrottu": [f"{k}:{int(v)}" for k, v in sorted(self.kerrottu.items())],
                "paikallaan_min": int((t - s.huippu_t) // 60),
                "jaljella_min": -(-int(a["jaljella_s"]) // 60) if a else None, "valmis": _iso(round((t + a["jaljella_s"]) / 60) * 60) if a else None,
                "virhe_min": -(-int(a["virhe_s"]) // 60) if a else None,
                "kayra": [f"{x / 60:.1f}:{c:.1f}" for c, x in pisteet], "aiemmat": [f"{c}:{n / 60:.1f}:{h / 60:.1f}" for c, n, h in O.kaistale(s.kerrat, tav)]}

    def sivu(self, _tiedot=None):
        """Asetukset, lämmityskerrat ja mittarit."""
        tav = self.asetukset["tavoite"]
        s = self.hass.states.get(self.asetukset["anturi"]) if self.asetukset["anturi"] else None
        return {"sauna": {"asetukset": self.asetukset, "nyt": self.nyt(), "mittarit": self.mittarit(), "automaatiot": self.automaatiot(), "pois_kytketyt": self.pois,
                          "mittari_vastaa": asteina(s) is not None, "kerrat": [O.rivi(k, tav) for k in reversed(self.sauna.kerrat)],
                          "vuorot": sorted(self.vuorot, reverse=True), "ehdotus": O.ehdota_tavoitetta(self.sauna.kerrat, tav)}}

    def _ilmoita_kuuntelijoille(self):
        for f in list(self.kuuntelijat):
            f()


def luo_anturi(hass, entry, async_add_entities):
    """Anturi syntyy, kun toiminto otetaan käyttöön. Pois otettuna se on «ei käytettävissä»."""
    from homeassistant.components.sensor import SensorEntity
    from homeassistant.core import callback

    o = hass.data.get(AVAIN)
    if o is None:
        return

    class SaunaAnturi(SensorEntity):
        _attr_has_entity_name = False
        _attr_should_poll = False
        _attr_name = "Saunan lämpeneminen"
        _attr_unique_id = "klevra_saunaoppi"
        _attr_icon = "mdi:fire"
        _unrecorded_attributes = frozenset({"kayra", "aiemmat", "kerrottu", "paikallaan_min", "viesti", "viesti_aika", "valmis", "lukema_aika"})

        @property
        def available(self):
            return bool(o.asetukset["paalla"])

        @property
        def native_value(self):
            return o.nyt()["tila"]

        @property
        def extra_state_attributes(self):
            x = o.nyt()
            x.pop("tila")
            return x

    luotu = []

    @callback
    def paivita():
        if luotu:
            if luotu[0].hass is not None:
                o.entiteetti = luotu[0].entity_id
                luotu[0].async_write_ha_state()
        elif o.asetukset["paalla"]:
            luotu.append(SaunaAnturi())
            async_add_entities(luotu)

    paivita()
    o.kuuntelijat.append(paivita)
    entry.async_on_unload(lambda: o.kuuntelijat.remove(paivita) if paivita in o.kuuntelijat else None)
