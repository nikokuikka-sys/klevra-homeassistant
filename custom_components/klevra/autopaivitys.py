"""🌙 AUTOMAATTISET PÄIVITYKSET (1.72.0 / HALLINTA 49) [Niko 16.12.2026 klo 22.40: «Olisiko mahdollista sallia automaattiset
päivitykset, jolloin järjestelmä päivittäisi automaattisesti ja käynnistyisi uudelleen»].

Ajetaan KODISSA (toimii ilman sovellusta ja nettikatkossa), tarkistus 5 min välein:
  · Ryhmät omin kytkimin: Klevra-lisäosa ja laitteiden laiteohjelmistot oletuksena päällä; Home Assistantin sovellukset
    (lisäosat) sekä Core/OS/Supervisor oletuksena pois. HACS-integraatioita (muut kuin Klevra) ei päivitetä automaattisesti.
  · Vain ajoikkunassa (oletus 3.00–5.00, voi ylittää keskiyön).
  · Ei, jos hälytin on viritetty, palo- tai vuotohälytys on päällä, sauna tai Saunatila on käynnissä tai jokin päivitys
    on kesken (`esteet()`).
  · Versio odottaa `odota_paivaa` (oletus 7, 0–30) siitä, kun koti näki sen ensimmäisen kerran. HA ei kerro julkaisupäivää,
    joten ensinäkemä on varovainen arvio (myöhäisempi kuin julkaisu).
  · Yksi kerrallaan: seuraava vasta, kun edellinen on valmis ja laite/HA palannut. Järjestys: laitteet, sovellukset,
    Klevra, Home Assistant (uudelleenkäynnistys viimeisenä).
  · Varmuuskopio ennen HA:n ja sovellusten päivitystä, jos kohde tukee sitä.
  · Epäonnistunut versio ei yritä uudelleen automaattisesti (`epaonnistuneet`), ja siitä tulee ilmoitus heti.
  · Yön onnistuneet kootaan yhdeksi ilmoitukseksi ikkunan päätyttyä: «Päivitetty yöllä: Sauna lämpötila 1.8.99 → 2.0.3, …».
  · Ennen HA:n uudelleenkäynnistystä Klevraan lähtee `paivitys_kaynnistys`, jolloin palvelin ilmoittaa, jos koti ei palaa
    15 minuutissa (HA ei voi itse kertoa omasta poissaolostaan).
"""
from __future__ import annotations

import itertools
import time

AUTO_AVAIN = "klevra_autopaivitys"
KLEVRA_ENTITEETTI = "update.klevra_home"
HA_ENTITEETIT = ("update.home_assistant_core_update", "update.home_assistant_operating_system_update",
                 "update.home_assistant_supervisor_update")
RYHMAT = ("klevra", "laite", "sovellus", "ha")
OLETUS = {"ryhmat": {"klevra": True, "laite": True, "sovellus": False, "ha": False},
          "alku": "03:00", "loppu": "05:00", "odota_paivaa": 7}
JARJESTYS = {"laite": 0, "sovellus": 1, "klevra": 2, "ha": 3}
#: Laitteen tai sovelluksen päivitys katsotaan epäonnistuneeksi, jos versio ei vaihdu tässä ajassa.
AIKARAJA_S = 45 * 60
#: Kun asennus ei enää ole käynnissä eikä versio vaihtunut, odotetaan vielä tämän verran (laite käynnistyy uudelleen).
PALUU_S = 10 * 60
LOKI_MAX = 50
_juokseva = itertools.count(1)
#: Kello (testit korvaavat tämän; ei kosketa globaaliin time-moduuliin).
_nyt = time.time


class AsetusVirhe(ValueError):
    pass


def _kello(k):
    try:
        h, m = (int(x) for x in str(k).split(":")[:2])
    except (TypeError, ValueError):
        raise AsetusVirhe("kello_ei_kelpaa") from None
    if not (0 <= h < 24 and 0 <= m < 60):
        raise AsetusVirhe("kello_ei_kelpaa")
    return "%02d:%02d" % (h, m)


def asetukset(d=None, vanha=None) -> dict:
    """Tarkistettu asetus: tuntematon avain pois, puuttuva oletuksesta (tai vanhasta)."""
    pohja = vanha or OLETUS
    d = d if isinstance(d, dict) else {}
    ryhmat = dict(pohja["ryhmat"])
    for r, v in (d.get("ryhmat") or {}).items() if isinstance(d.get("ryhmat"), dict) else ():
        if r in RYHMAT:
            ryhmat[r] = v is True
    odota = d.get("odota_paivaa", pohja["odota_paivaa"])
    if isinstance(odota, bool) or not isinstance(odota, (int, float)) or not 0 <= odota <= 30:
        raise AsetusVirhe("odotus_ei_kelpaa")
    alku, loppu = _kello(d.get("alku", pohja["alku"])), _kello(d.get("loppu", pohja["loppu"]))
    if alku == loppu:
        raise AsetusVirhe("ikkuna_tyhja")
    return {"ryhmat": ryhmat, "alku": alku, "loppu": loppu, "odota_paivaa": int(odota)}


def luokka(rivi: dict):
    """Päivitysrivi (paivitysvahti.rivi) → automaattiryhmä tai None (ei automaattisesti)."""
    eid = rivi.get("entiteetti") or ""
    if eid == KLEVRA_ENTITEETTI:
        return "klevra"
    r = rivi.get("ryhma")
    if r == "ha":
        return "ha" if eid in HA_ENTITEETIT else "sovellus"
    if r == "laite":
        return "laite"
    return None


def minuutit(aika_s: float) -> int:
    t = time.localtime(aika_s)
    return t.tm_hour * 60 + t.tm_min


def ikkunassa(nyt_min: int, alku: str, loppu: str) -> bool:
    a = int(alku[:2]) * 60 + int(alku[3:5])
    b = int(loppu[:2]) * 60 + int(loppu[3:5])
    return a <= nyt_min < b if a < b else (nyt_min >= a or nyt_min < b)


def paivita_nahty(nahty: dict, rivit: list, nyt: float) -> dict:
    """Ensinäkemä per entiteetti ja versio. Uusi versio nollaa ajan; poistuneet karsitaan."""
    ulos = {}
    for r in rivit:
        if not r.get("uusin"):
            continue
        e, v = r["entiteetti"], str(r["uusin"])
        vanha = nahty.get(e)
        ulos[e] = vanha if isinstance(vanha, dict) and vanha.get("versio") == v else {"versio": v, "aika": int(nyt)}
    return ulos


def seuraava(rivit: list, a: dict, tila: dict, nyt: float):
    """Seuraava automaattisesti päivitettävä rivi, tai None. `tila`: nahty, epaonnistuneet."""
    raja = nyt - a["odota_paivaa"] * 86400
    ehdokkaat = []
    for r in rivit:
        lk = luokka(r)
        if lk is None or not a["ryhmat"].get(lk) or not r.get("saatavilla") or r.get("kaynnissa") or not r.get("uusin"):
            continue
        e, v = r["entiteetti"], str(r["uusin"])
        if (tila.get("epaonnistuneet") or {}).get(e) == v:
            continue
        n = (tila.get("nahty") or {}).get(e)
        if not isinstance(n, dict) or n.get("versio") != v or n.get("aika", nyt) > raja:
            continue
        ehdokkaat.append((JARJESTYS[lk], r.get("nimi") or e, r, lk))
    if not ehdokkaat:
        return None
    ehdokkaat.sort(key=lambda x: (x[0], str(x[1]).lower()))
    return ehdokkaat[0][2], ehdokkaat[0][3]


def tulos(kesken: dict, rivi, nyt: float) -> str | None:
    """Kesken olevan päivityksen tila: «ok», «virhe» tai None (odotetaan)."""
    if rivi is None:
        return "virhe" if nyt - kesken["aika"] > AIKARAJA_S else None
    if str(rivi.get("versio") or "") == kesken["uusi"] or (not rivi.get("saatavilla") and rivi.get("uusin") == kesken["uusi"]
                                                           and not rivi.get("ohitettu")):
        return "ok"
    if rivi.get("kaynnissa"):
        return "virhe" if nyt - kesken["aika"] > AIKARAJA_S else None
    return "virhe" if nyt - kesken["aika"] > PALUU_S else None


def yhteenveto(onnistuneet: list, nyt=None) -> dict | None:
    """Yön onnistuneet yhdeksi ilmoitukseksi."""
    if not onnistuneet:
        return None
    osat = ["%s %s → %s" % (x["nimi"], x["vanha"], x["uusi"]) if x.get("vanha") else "%s %s" % (x["nimi"], x["uusi"])
            for x in onnistuneet]
    return {"laji": "paivitys", "aihe": "paivitys_tehty", "id": next(_juokseva), "otsikko": "Päivitetty yöllä",
            "teksti": ", ".join(osat)[:300], "aika": int(nyt if nyt is not None else time.time()), "paivitykset": []}


def virheilmoitus(x: dict, nyt=None) -> dict:
    return {"laji": "paivitys", "aihe": "paivitys_virhe", "id": next(_juokseva),
            "otsikko": ("Automaattinen päivitys epäonnistui: %s" % x["nimi"])[:120],
            "teksti": ("%s → %s ei asentunut. Samaa versiota ei yritetä uudelleen automaattisesti; päivitä käsin "
                       "Päivitykset-sivulta." % (x.get("vanha") or "?", x["uusi"]))[:300],
            "aika": int(nyt if nyt is not None else time.time()), "paivitykset": []}


# ── Home Assistant -kerros ───────────────────────────────────────────────────

def esteet(hass) -> list:
    """Miksi päivitystä ei nyt ajeta. Tyhjä = saa ajaa."""
    syyt = []
    h = hass.data.get("klevra_halytin")
    if h is not None and getattr(getattr(h, "h", None), "tila", "kotona") in ("kuorisuoja", "poissa"):
        syyt.append("halytin_viritetty")
    pt = hass.data.get("klevra_paloturva")
    if pt is not None and getattr(getattr(pt, "p", None), "aktiivinen", False):
        syyt.append("palohalytys")
    for st in hass.states.async_all():
        e, s, a = st.entity_id, st.state, st.attributes
        if e.startswith("alarm_control_panel.") and (s.startswith("armed") or s in ("triggered", "pending", "arming")):
            syyt.append("halytin_viritetty")
        elif e.startswith("binary_sensor.") and s == "on" and a.get("device_class") in ("moisture", "smoke", "gas", "carbon_monoxide"):
            syyt.append("vuoto_tai_palo")
        elif e.startswith("sensor.klevra_puhallin_") and e.endswith("_tila") and s == "sauna":
            syyt.append("saunatila")
        elif ("sauna" in e or "kiuas" in e) and e.split(".", 1)[0] in ("switch", "climate", "water_heater") and s in ("on", "heat"):
            syyt.append("sauna")
        elif e.startswith("update.") and a.get("in_progress"):
            syyt.append("paivitys_kesken")
    return sorted(set(syyt))


class AutoPaivitys:
    def __init__(self, hass):
        from homeassistant.helpers.storage import Store

        self.hass = hass
        self._varasto = Store(hass, 1, "klevra.autopaivitys")
        self.asetukset = asetukset()
        self.tila = {"nahty": {}, "epaonnistuneet": {}, "kesken": None, "yo": [], "loki": []}
        self.ilmoitukset = []
        self.viimeisin_este = []
        self._purut = []

    async def lataa(self):
        d = await self._varasto.async_load() or {}
        try:
            self.asetukset = asetukset(d.get("asetukset"))
        except AsetusVirhe:
            self.asetukset = asetukset()
        for k in ("nahty", "epaonnistuneet"):
            self.tila[k] = d.get(k) if isinstance(d.get(k), dict) else {}
        self.tila["kesken"] = d.get("kesken") if isinstance(d.get("kesken"), dict) else None
        for k in ("yo", "loki"):
            self.tila[k] = d.get(k) if isinstance(d.get(k), list) else []

    async def tallenna(self):
        await self._varasto.async_save({"asetukset": self.asetukset, **self.tila})

    def kaynnista(self):
        from datetime import timedelta

        from homeassistant.helpers.event import async_track_time_interval

        self._purut.append(async_track_time_interval(self.hass, self.kierros, timedelta(minutes=5)))

    def lopeta(self):
        for p in self._purut:
            p()
        self._purut = []

    def kuvaus(self):
        return {"asetukset": self.asetukset, "kesken": self.tila["kesken"], "epaonnistuneet": self.tila["epaonnistuneet"],
                "loki": list(reversed(self.tila["loki"][-20:])), "esteet": self.viimeisin_este}

    async def aseta(self, d):
        self.asetukset = asetukset(d, self.asetukset)
        await self.tallenna()
        return self.kuvaus()

    def _kirjaa(self, x, tulos_):
        self.tila["loki"] = (self.tila["loki"] + [{**x, "tulos": tulos_, "valmis": int(_nyt())}])[-LOKI_MAX:]

    async def kierros(self, _hetki=None):
        from .paivitysvahti import lue_rivit

        nyt = _nyt()
        rivit = lue_rivit(self.hass)
        self.tila["nahty"] = paivita_nahty(self.tila["nahty"], rivit, nyt)
        a = self.asetukset
        sisalla = ikkunassa(minuutit(nyt), a["alku"], a["loppu"])
        k = self.tila["kesken"]
        if k is not None:
            rivi = next((r for r in rivit if r["entiteetti"] == k["entiteetti"]), None)
            t = tulos(k, rivi, nyt)
            if t is None:
                await self.tallenna()
                return
            self.tila["kesken"] = None
            self._kirjaa(k, t)
            if t == "ok":
                self.tila["yo"].append(k)
            else:
                self.tila["epaonnistuneet"][k["entiteetti"]] = k["uusi"]
                self.ilmoitukset = (self.ilmoitukset + [virheilmoitus(k, nyt)])[-10:]
        if not sisalla:
            if self.tila["yo"]:
                i = yhteenveto(self.tila["yo"], nyt)
                self.ilmoitukset = (self.ilmoitukset + [i])[-10:]
                self.tila["yo"] = []
            await self.tallenna()
            return
        self.viimeisin_este = esteet(self.hass)
        if self.viimeisin_este or self.tila["kesken"] is not None:
            await self.tallenna()
            return
        valinta = seuraava(rivit, a, self.tila, nyt)
        if valinta is None:
            await self.tallenna()
            return
        r, lk = valinta
        k = {"entiteetti": r["entiteetti"], "nimi": r.get("laite") or r.get("nimi") or r["entiteetti"], "ryhma": lk,
             "vanha": r.get("versio"), "uusi": str(r["uusin"]), "aika": int(nyt)}
        self.tila["kesken"] = k
        await self.tallenna()
        data = {"entity_id": r["entiteetti"]}
        if lk in ("ha", "sovellus") and r.get("varmuuskopio"):
            data["backup"] = True
        if lk in ("ha", "klevra"):
            self._kaynnistyy(k)
        try:
            await self.hass.services.async_call("update", "install", data, blocking=False)
        except Exception:  # noqa: BLE001 — palvelukutsun virhe = epäonnistunut päivitys
            self.tila["kesken"] = None
            self._kirjaa(k, "virhe")
            self.tila["epaonnistuneet"][k["entiteetti"]] = k["uusi"]
            self.ilmoitukset = (self.ilmoitukset + [virheilmoitus(k, nyt)])[-10:]
            await self.tallenna()
            return
        if lk == "klevra":
            # HACS lataa tiedostot; uusi koodi tulee käyttöön vasta uudelleenkäynnistyksessä (ks. hallinta._paivita).
            self.hass.loop.call_later(90, lambda: self.hass.async_create_task(
                self.hass.services.async_call("homeassistant", "restart", {}, blocking=False)))

    def _kaynnistyy(self, k):
        """Klevraan tieto, että koti käynnistyy: palvelin ilmoittaa, jos koti ei palaa 15 minuutissa."""
        self.ilmoitukset = (self.ilmoitukset + [{"laji": "paivitys_kaynnistys", "id": next(_juokseva), "nimi": k["nimi"],
                                                 "versio": k["uusi"], "aika": int(_nyt()), "odota_min": 15}])[-10:]
        from .const import DOMAIN

        for silta in list((self.hass.data.get(DOMAIN) or {}).values()):
            if hasattr(silta, "laheta_ilmoitukset_heti"):
                self.hass.async_create_task(silta.laheta_ilmoitukset_heti())
                break
