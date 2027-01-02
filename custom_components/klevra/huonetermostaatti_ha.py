"""🌡️ Huonetermostaatti, Home Assistant -kerros (huonelämmityksen vaihe 2, Niko 2.1.2027). Säännöt: `huonetermostaatti.py`.

Kytkennät, talon asetus ja ajon tila tallennetaan kodin omaan talteen (`klevra.huonetermostaatti`): ohjaus jatkuu uudelleenkäynnistyksen jälkeen ilman
palvelinta ja nettiä. Kierros minuutin välein. Huoneen tavoite, lattia ja käyttö luetaan vaiheen 1 tallesta (`huonelammitys_ha.py`): tavoite on yksi käsite.

🔴 Ainoat laitekomennot ovat `switch.turn_on` ja `switch.turn_off` käyttäjän kytkemälle releelle.
🔴 Releen omia asetuksia luetaan. Niitä KIRJOITETAAN vain toiminnossa `turva` (käyttäjän painallus): viisi turvakenttää, entiset talteen ennen kirjoitusta,
   takaisinluku jälkeen, ja entiset palautetaan, kun yhdistäminen puretaan. Mikään kierros ei kirjoita releen asetuksia, paitsi keskeneräinen palautus.
🔴 Rele ohjataan vain, kun sen luettu tila eroaa halutusta. Tuntemattomaan tilaan ei anneta komentoa.
🔴 Avaus yritetään aina; sulku vain, kun jokainen ehto on juuri tarkistettu (esteet, talon suoja, releen vikaturva luettu samalla kierroksella).
🔴 Palohälytyksen aikana kierros ei tee mitään.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import logging
import re
import time

from homeassistant.helpers.event import async_call_later, async_track_time_interval
from homeassistant.helpers.storage import Store

from . import huonetermostaatti as T
from . import suojatut

_LOGGER = logging.getLogger(__name__)
KIERROS_S = 60
RPC_AIKARAJA_S = 10
PALAUTUS_VALI_S = 600
AJASTUSTEN_LUKU_S = 3600      # releen omat ajastukset luetaan laitteelta enintään näin usein (asetukset ovat integraation muistissa joka kierroksella)
OMA_KOMENTO_S = 120           # näin tuore oma komento selittää releen tilan, vaikka takaisinluku ei ehtinyt
TILAN_ODOTUS_S, TILAN_ODOTUS_KERTOJA = 0.5, 6
RELEEN_AJASTIN_VARA_S = 90    # releen oma ajastin saa avata piirin tämän verran ennen omaa jaksoamme ilman, että se tulkitaan käyttäjän kytkennäksi
LOPETUS_ODOTUS_S = 24 * 3600
TAVOITE_OLETUS_C = 21.0


def _iso(t):
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if isinstance(t, (int, float)) and not isinstance(t, bool) else None


class HuonetermostaattiHallinta:
    def __init__(self, hass):
        self.hass = hass
        self._varasto = Store(hass, 1, "klevra.huonetermostaatti")
        self.d = {"huoneet": {}, "talo": {"piireja": None, "kaytossa": False}, "ajo": {}, "loki": [], "varatut": [], "lopetukset": {}, "palautukset": {}, "koe": None}
        self._lukko = asyncio.Lock()
        self._purut = []
        self._ajastukset = {}     # rele → (luettu epoch, määrä | None)
        self._viime = {}          # huone → {tila, syy, esteet, vikaturva}
        self._talo = {"tila": "pois", "syy": None, "pumppu": None, "ulko_c": None}
        self._koe_ajastin = None

    # ── talle ──
    async def lataa(self):
        d = await self._varasto.async_load()
        if isinstance(d, dict):
            for k, oletus in (("huoneet", {}), ("ajo", {}), ("loki", []), ("varatut", []), ("lopetukset", {}), ("palautukset", {})):
                self.d[k] = d.get(k) if isinstance(d.get(k), type(oletus)) else oletus
            self.d["talo"] = T.puhdista_talo(d.get("talo"))["talo"] if T.puhdista_talo(d.get("talo"))["ok"] else self.d["talo"]
            self.d["koe"] = d.get("koe") if isinstance(d.get("koe"), dict) else None
        self._purut.append(async_track_time_interval(self.hass, self._tick, timedelta(seconds=KIERROS_S)))
        if self.d["koe"] and self.d["koe"].get("tila") == "kaynnissa":     # Home Assistant käynnistyi kesken kokeen: rele takaisin, koe keskeytyy
            await self._koe_lopeta(keskeytys=True)
        await self.aja()

    async def _talleta(self):
        await self._varasto.async_save(self.d)

    def lopeta(self):
        for p in self._purut:
            p()
        self._purut = []
        if self._koe_ajastin is not None:
            self._koe_ajastin()
            self._koe_ajastin = None

    # ── luku kodista ──
    def _asetus(self, huone):
        from .huonelammitys_ha import HUONELAMMITYS_AVAIN

        o = self.hass.data.get(HUONELAMMITYS_AVAIN)
        a = ((getattr(o, "d", None) or {}).get("asetukset") or {}).get(huone)
        return a if isinstance(a, dict) else {}

    def _tavoite(self, huone):
        t = self._asetus(huone).get("tavoite_c")
        return float(t) if isinstance(t, (int, float)) and not isinstance(t, bool) else TAVOITE_OLETUS_C

    def _lukema(self, eid):
        """(°C | None, ikä s | None). Ikä viimeisestä raportista (`last_reported`), jotta tasainen lämpö ei näytä vanhalta."""
        s = self.hass.states.get(eid) if isinstance(eid, str) and eid else None
        if s is None or s.state in ("unknown", "unavailable", ""):
            return None, None
        try:
            c = float(s.state)
        except (TypeError, ValueError):
            return None, None
        if c != c or not -40 <= c <= 90:
            return None, None
        if str((s.attributes or {}).get("unit_of_measurement", "")).strip() == "°F":
            c = (c - 32) * 5 / 9
        aika = getattr(s, "last_reported", None) or getattr(s, "last_updated", None)
        try:
            ika = time.time() - aika.timestamp()
        except (AttributeError, TypeError, ValueError):
            return c, None
        return c, ika

    def _rele_tila(self, eid):
        s = self.hass.states.get(eid) if isinstance(eid, str) and eid else None
        return s.state if s is not None and s.state in ("on", "off") else None

    def _palo(self):
        d = self.hass.data
        return bool(getattr(getattr(d.get("klevra_paloturva"), "p", None), "aktiivinen", False) or getattr(d.get("klevra_puhaltimet"), "palotauko", False))

    def _pumppu(self):
        """(kunnossa | vika | sulatus | ei_tietoa | ei_pumppua, ulkolämpö | None). Luetaan lämpöpumppuintegraation muistista: ei pilvikutsua."""
        try:
            from . import lampopumpputiedot as L
            from . import lampopumpputiedot_ha

            r = lampopumpputiedot_ha.hae(self.hass)
        except Exception:  # noqa: BLE001  toisen integraation rakenne muuttui: tilaa ei tiedetä
            return "ei_tietoa", None
        pumput = r.get("pumput") or []
        if not pumput:
            return ("ei_tietoa" if r.get("syy") == "ei_tuoretta_tietoa" else "ei_pumppua"), None
        ulko = next((p.get("mittarit", {}).get("ulko_c") for p in pumput if isinstance(p.get("mittarit", {}).get("ulko_c"), (int, float))), None)
        if any(p.get("vanha") or p.get("ika_s") is None for p in pumput):
            return "ei_tietoa", None
        try:
            if any(p.get("tilat", {}).get("lukko_hairio") is True or L.vika(p).get("tila") for p in pumput):
                return "vika", ulko
        except Exception:  # noqa: BLE001
            return "ei_tietoa", ulko
        if any(p.get("tilat", {}).get("sulatus") is True for p in pumput):
            return "sulatus", ulko
        return "kunnossa", ulko

    def _lampopiirin_releet(self):
        from .lampopiiri import LAMPOPIIRI_AVAIN

        j = getattr(self.hass.data.get(LAMPOPIIRI_AVAIN), "j", None)
        piirit = getattr(j, "piirit", None) or {}
        return {p.get("rele") for p in piirit.values() if isinstance(p, dict) and p.get("kaytossa")} | set(getattr(j, "lopetukset", None) or {})

    def varaa(self, rele):
        """Lämpöpiirille: onko rele tämän ohjauksen käytössä? Kaksi ohjausta ei koskaan aja samaa relettä."""
        return any(k.get("rele") == rele and k.get("kaytossa") for k in self.d["huoneet"].values())

    async def _rele_asetus(self, eid, tuore=False):
        """Releen omat asetukset `huonelammitys.releen_vikaturva`-muodossa. Vain luku. Kaikki virheet → {"luettu": False} (tuntematon ei ole «kunnossa»)."""
        from homeassistant.helpers import entity_registry

        from . import huonelammitys as HL
        from . import shellyajastukset as SA

        try:
            r = entity_registry.async_get(self.hass).async_get(str(eid or ""))
            e = self.hass.config_entries.async_get_entry(r.config_entry_id) if r is not None and r.config_entry_id else None
            if r is None or r.domain != "switch" or e is None or e.domain != "shelly":
                return {"luettu": False}
            rpc = getattr(getattr(getattr(e, "runtime_data", None), "rpc", None), "device", None)
            m = re.search(r"-switch:(\d+)$", str(r.unique_id))
            if rpc is None or not getattr(rpc, "initialized", False) or not m:
                return {"luettu": False}
            asetus = (getattr(rpc, "config", None) or {}).get("switch:" + m[1])
            vanha = self._ajastukset.get(eid)
            if tuore or vanha is None or time.time() - vanha[0] > AJASTUSTEN_LUKU_S or vanha[1] is None:
                try:
                    rivit = await SA.lue(rpc=rpc)
                    n = sum(1 for x in rivit if x.get("paalla") is True and x.get("kanava") in (None, int(m[1])))
                except SA.Virhe:
                    n = None
                self._ajastukset[eid] = (time.time(), n)
            return HL.releen_vikaturva(asetus if isinstance(asetus, dict) else None, self._ajastukset[eid][1])
        except Exception as x:  # noqa: BLE001
            _LOGGER.debug("releen asetusten luku ei onnistunut: %s", type(x).__name__)
            return {"luettu": False}

    def _rpc(self, eid):
        """(Shellyn RPC-laite, kanavan numero) tai (None, None): muu kuin paikallinen Shelly Gen2+ tai laite ei ole yhteydessä."""
        from homeassistant.helpers import entity_registry

        try:
            r = entity_registry.async_get(self.hass).async_get(str(eid or ""))
            e = self.hass.config_entries.async_get_entry(r.config_entry_id) if r is not None and r.config_entry_id else None
            if r is None or r.domain != "switch" or e is None or e.domain != "shelly":
                return None, None
            rpc = getattr(getattr(getattr(e, "runtime_data", None), "rpc", None), "device", None)
            m = re.search(r"-switch:(\d+)$", str(r.unique_id))
            return (rpc, int(m[1])) if rpc is not None and getattr(rpc, "initialized", False) and m else (None, None)
        except Exception:  # noqa: BLE001
            return None, None

    async def _turva_lue(self, rpc, n):
        """Releen asetukset suoraan laitteelta (ei integraation muistista). None = ei vastausta."""
        try:
            r = await asyncio.wait_for(rpc.call_rpc("Switch.GetConfig", {"id": n}), RPC_AIKARAJA_S)
            return r if isinstance(r, dict) else None
        except Exception as x:  # noqa: BLE001
            _LOGGER.debug("releen asetusten luku laitteelta ei onnistunut: %s", type(x).__name__)
            return None

    async def _turva_kirjoita(self, rpc, n, kentat):
        """Kirjoittaa vain annetut turvakentät ja lukee ne takaisin. → vahvistuiko. Integraation muisti päivitetään luetulla, jotta seuraava kierros näkee saman."""
        kentat = {k: v for k, v in kentat.items() if k in T.TURVA_KENTAT}
        try:
            await asyncio.wait_for(rpc.call_rpc("Switch.SetConfig", {"id": n, "config": kentat}), RPC_AIKARAJA_S)
        except Exception as x:  # noqa: BLE001
            _LOGGER.warning("releen turva-asetuksen kirjoitus ei onnistunut: %s", type(x).__name__)
            return False
        luettu = await self._turva_lue(rpc, n)
        if not T.turva_sama(luettu, kentat):
            return False
        try:
            muisti = (getattr(rpc, "config", None) or {}).get(f"switch:{n}")
            if isinstance(muisti, dict):
                muisti.update({k: luettu[k] for k in T.TURVA_KENTAT if k in luettu})
        except Exception:  # noqa: BLE001  muisti päivittyy integraation omasta ilmoituksesta
            pass
        return True

    async def turva(self, tiedot):
        """Releen turva-asetus käyttäjän painalluksesta. `aseta`: lue, talleta entiset, kirjoita, lue takaisin. `palauta`: entiset takaisin.
        → {ok, huone} tai {ok: False, syy}. Jos rele ei tue kirjoitusta tai kirjoitus ei vahvistu, ohjausta ei sallita (esteet pysyvät) ja käsiohje jää varatieksi."""
        t = tiedot if isinstance(tiedot, dict) else {}
        huone = t.get("huone").strip()[:80] if isinstance(t.get("huone"), str) else ""
        async with self._lukko:
            k = self.d["huoneet"].get(huone)
            if not k or not k.get("rele"):
                return {"ok": False, "syy": "huone_puuttuu"}
            if t.get("toiminto") not in ("aseta", "palauta"):
                return {"ok": False, "syy": "toiminto_virheellinen"}
            if self._palo():
                return {"ok": False, "syy": "palohalytys"}
            if self.d["koe"] and self.d["koe"].get("tila") == "kaynnissa":
                return {"ok": False, "syy": "koe_kaynnissa"}
            if k["rele"] in self._lampopiirin_releet():
                return {"ok": False, "syy": "lampopiiri_ohjaa"}
            if k["rele"] in self.d["varatut"] or self._suojattu(k["rele"]):
                return {"ok": False, "syy": "toinen_ohjaaja"}
            rpc, n = self._rpc(k["rele"])
            if rpc is None:
                return {"ok": False, "syy": "ei_tuettu"}
            nyky = await self._turva_lue(rpc, n)
            if nyky is None:
                return {"ok": False, "syy": "rele_ei_vastaa"}
            if t["toiminto"] == "palauta":
                if k.get("kaytossa"):
                    return {"ok": False, "syy": "huone_kaytossa"}
                if not isinstance(k.get("turva_ennen"), dict):
                    return {"ok": False, "syy": "ei_palautettavaa"}
                if not await self._turva_kirjoita(rpc, n, k["turva_ennen"]):
                    return {"ok": False, "syy": "turva_ei_vahvistunut"}
                k.pop("turva_ennen", None)
                k.pop("turva", None)
                self.d["loki"] = T.lokiin(self.d["loki"], {"huone": huone, "tapahtuma": "turva_palautettu"}, time.time())
                await self._talleta()
                return {"ok": True, "huone": await self._rivi(huone, time.time())}
            laji = T.turva_laji(k.get("toimilaji"), self._rele_tila(k["rele"]))
            if laji is None:
                return {"ok": False, "syy": "rele_ei_vastaa"}
            haluttu = T.turva_asetus(laji)
            if not T.turva_sama(nyky, haluttu):
                if not isinstance(k.get("turva_ennen"), dict):            # ensimmäinen kirjoitus: releen alkuperäiset arvot talteen, eikä niitä korvata myöhemmin
                    ennen = T.turva_ennen(nyky)
                    if ennen is None:
                        return {"ok": False, "syy": "ei_tuettu"}          # ilman täyttä varmuuskopiota ei kirjoiteta
                    k["turva_ennen"] = ennen
                    await self._talleta()                                 # 🔴 levylle ennen kirjoitusta
                if not await self._turva_kirjoita(rpc, n, haluttu):
                    return {"ok": False, "syy": "turva_ei_vahvistunut"}
                k["turva"] = {"laji": laji, "aika": _iso(time.time())}
                self.d["loki"] = T.lokiin(self.d["loki"], {"huone": huone, "tapahtuma": "turva_asetettu", "syy": laji}, time.time())
                await self._talleta()
            self._ajastukset.pop(k["rele"], None)
            return {"ok": True, "huone": await self._rivi(huone, time.time())}

    async def _palautukset(self, nyt):
        """Puretun yhdistämisen releet: Klevran kirjoittama turva pois ja releen entiset arvot takaisin. Vasta kun piiri on avattu. Yritys 10 min välein, enintään 24 h."""
        muuttui = False
        for rele, e in list(self.d["palautukset"].items()):
            if rele in self.d["lopetukset"] or nyt - (e.get("yritys") or 0) < PALAUTUS_VALI_S:
                continue
            if any(x.get("rele") == rele for x in self.d["huoneet"].values()):      # rele yhdistettiin uudelleen: entiset arvot siirtyvät sen kytkennälle
                for x in self.d["huoneet"].values():
                    if x.get("rele") == rele and not isinstance(x.get("turva_ennen"), dict):
                        x["turva_ennen"] = e.get("ennen")
                del self.d["palautukset"][rele]
                muuttui = True
                continue
            rpc, n = self._rpc(rele)
            ok = rpc is not None and isinstance(e.get("ennen"), dict) and await self._turva_kirjoita(rpc, n, e["ennen"])
            e["yritys"] = nyt
            muuttui = True
            if ok:
                del self.d["palautukset"][rele]
            elif not 0 <= nyt - (e.get("alku") or 0) < LOPETUS_ODOTUS_S:
                del self.d["palautukset"][rele]
                await self._ilmoita(rele, f"Releen {rele} entisiä asetuksia ei saatu palautettua. Rele kytkeytyy yhä itse 40 minuutin kuluttua. "
                                          "Muuta asetus Shelly-sovelluksesta, jos et halua sitä.")
        return muuttui

    def _pura_turva(self, k):
        if k.get("rele") and isinstance(k.get("turva_ennen"), dict):
            self.d["palautukset"][k["rele"]] = {"ennen": k["turva_ennen"], "alku": time.time(), "yritys": 0}

    def _suojattu(self, eid):
        return bool(suojatut.estaa(self.hass, eid, "turn_on") or suojatut.estaa(self.hass, eid, "turn_off"))

    async def _esteet(self, k, tuore=False):
        rele = await self._rele_asetus(k.get("rele"), tuore) if k.get("rele") else None
        e = T.esteet(k, self._asetus(k["huone"]), self.d["talo"], rele, self._lampopiirin_releet(), self.d["varatut"],
                     T.vieraita_vrk(self.d["loki"], k["huone"], time.time()), self._suojattu(k.get("rele")) if k.get("rele") else False)
        return e, T.vikaturva(rele, k.get("toimilaji"))

    # ── releen komento ──
    async def _kytke(self, huone, k, kiinni, syy, lampo=None):
        """Piiri kiinni tai auki. → onnistuiko (tila luettu takaisin). Avaus menee aina läpi; sulku vain suojaamattomalle releelle."""
        paalle = T.rele_kiinni(k["toimilaji"]) == kiinni
        ajo = self.d["ajo"].setdefault(huone, {})
        ajo["komento"] = {"kiinni": bool(kiinni), "aika": time.time()}      # jos tila päivittyy myöhässä, seuraava kierros tunnistaa oman komennon
        try:
            await (suojatut.kutsu if kiinni else suojatut.katkaise)(self.hass, "switch", "turn_on" if paalle else "turn_off", {"entity_id": k["rele"]}, blocking=True)
        except Exception as x:  # noqa: BLE001
            _LOGGER.warning("huonetermostaatti: releen ohjaus ei onnistunut: %s", type(x).__name__)
            return False
        tila = self._rele_tila(k["rele"])
        for _ in range(TILAN_ODOTUS_KERTOJA):                                # integraatio voi päivittää tilan hetken komennon jälkeen
            if tila is not None and (tila == "on") == paalle:
                break
            await asyncio.sleep(TILAN_ODOTUS_S)
            tila = self._rele_tila(k["rele"])
        if tila is None or (tila == "on") != paalle:
            return False
        nyt = time.time()
        if kiinni:
            ajo.update(kiinni_alku=nyt)
        else:
            ajo.update(kiinni_alku=None, auki_alku=nyt)
        self.d["loki"] = T.lokiin(self.d["loki"], {"huone": huone, "tapahtuma": "suljettu" if kiinni else "avattu", "syy": syy,
                                                   "lampo_c": round(lampo, 1) if isinstance(lampo, (int, float)) else None}, nyt)
        _LOGGER.info("huonetermostaatti: piiri %s (%s)", "kiinni" if kiinni else "auki", syy)
        return True

    async def _ilmoita(self, huone, teksti):
        try:
            await self.hass.services.async_call("persistent_notification", "create", {
                "title": "Huonetermostaatti: ohjaus lopetettu", "message": teksti,
                "notification_id": "klevra_huonetermostaatti_" + re.sub(r"[^a-z0-9]+", "_", huone.lower())[:40]}, blocking=False)
        except Exception as x:  # noqa: BLE001
            _LOGGER.warning("huonetermostaatin ilmoitus ei onnistunut: %s", type(x).__name__)

    # ── kierros ──
    async def _tick(self, _nyt=None):
        try:
            await self.aja()
        except Exception as x:  # noqa: BLE001  kierros ei saa kaataa integraatiota; releen oma ajastin avaa piirin joka tapauksessa
            _LOGGER.warning("huonetermostaatin kierros ei onnistunut: %s", type(x).__name__)

    async def aja(self):
        async with self._lukko:
            await self._aja()

    async def _aja(self):
        nyt = time.time()
        palo = self._palo()
        pumppu, ulko = self._pumppu()
        suoja = T.talon_suoja(self.d["talo"], pumppu, ulko, palo)
        self._talo = {"tila": "pois" if suoja == "pois" else ("suoja" if suoja else "ohjaa"), "syy": None if suoja == "pois" else suoja, "pumppu": pumppu, "ulko_c": ulko}
        if palo:
            return                                   # 🔴 palohälytys: ei sulkua, ei avausta, ei lopetuksia
        muuttui = await self._lopetukset(nyt)
        muuttui = await self._palautukset(nyt) or muuttui
        koe = self.d["koe"] if self.d["koe"] and self.d["koe"].get("tila") == "kaynnissa" else None
        if koe and nyt >= koe.get("paattyy", 0):
            await self._koe_lopeta()
            koe, muuttui = None, True
        toiveet, nykytila, lammot = {}, {}, {}
        for huone, k in list(self.d["huoneet"].items()):
            ajo = self.d["ajo"].setdefault(huone, {})
            if koe and koe.get("huone") == huone:
                self._viime[huone] = {"tila": "koe", "syy": None}
                continue
            if not k.get("kaytossa"):
                continue
            rs = self._rele_tila(k["rele"])
            if rs is None:
                self._viime[huone] = {"tila": "auki" if ajo.get("kiinni_alku") is None else "rajoitettu", "syy": "rele_ei_vastaa"}
                continue
            kiinni = (rs == "on") == T.rele_kiinni(k["toimilaji"])
            est, vt = await self._esteet(k)
            sulku_max = min(T.SULKU_MAX_S, vt["viive_s"]) if vt.get("viive_s") else T.SULKU_MAX_S
            komento = ajo.get("komento") if isinstance(ajo.get("komento"), dict) else {}
            if kiinni and ajo.get("kiinni_alku") is None and komento.get("kiinni") is True and 0 <= nyt - (komento.get("aika") or 0) <= OMA_KOMENTO_S:
                ajo["kiinni_alku"] = komento["aika"]                          # oma sulku, jonka tila päivittyi myöhässä
                muuttui = True
            oma = ajo.get("kiinni_alku") is not None
            tauolla = isinstance(ajo.get("tauko_asti"), (int, float)) and ajo["tauko_asti"] > nyt
            if kiinni and not oma and not tauolla:
                # Rele on kiinni-tilassa ilman Klevran komentoa: käyttäjä tai toinen ohjaus. Ei taistella vastaan: tauko, ja toistuessaan este.
                ajo["tauko_asti"] = nyt + T.TAUKO_S
                self.d["loki"] = T.lokiin(self.d["loki"], {"huone": huone, "tapahtuma": "tauko", "syy": "kasin"}, nyt)
                muuttui, tauolla = True, True
                est, vt = await self._esteet(k)
            elif not kiinni and oma:
                kulunut = nyt - ajo["kiinni_alku"]
                ajo.update(kiinni_alku=None, auki_alku=nyt)
                muuttui = True
                if kulunut < sulku_max - RELEEN_AJASTIN_VARA_S:     # avattu kesken jakson: käyttäjä kytki itse
                    ajo["tauko_asti"] = nyt + T.TAUKO_S
                    tauolla = True
                    self.d["loki"] = T.lokiin(self.d["loki"], {"huone": huone, "tapahtuma": "tauko", "syy": "kasin"}, nyt)
                else:                                                # releen oma ajastin ehti ensin: jakso päättyi, kuten pitikin
                    self.d["loki"] = T.lokiin(self.d["loki"], {"huone": huone, "tapahtuma": "avattu", "syy": "releen_ajastin"}, nyt)
                oma = False
            if est:
                if oma and kiinni:
                    muuttui = await self._kytke(huone, k, False, est[0]) or muuttui
                if "toinen_ohjaaja" in est:                           # toinen ohjaaja kesken käytön: lopetetaan ja kerrotaan
                    k["kaytossa"] = False
                    self.d["loki"] = T.lokiin(self.d["loki"], {"huone": huone, "tapahtuma": "este", "syy": "toinen_ohjaaja"}, nyt)
                    await self._ilmoita(huone, f"Huoneen {huone} relettä ohjaa jokin muu kuin Klevra, joten Klevra lopetti huoneen rajoituksen. "
                                               "Poista releen oma ajastus tai toinen ohjaus ja ota rajoitus uudelleen käyttöön sovelluksesta.")
                    muuttui = True
                self._viime[huone] = {"tila": "este", "syy": est[0]}
                continue
            lampo, ika = self._lukema(k["anturi"])
            t = T.toive(lampo, ika, self._tavoite(huone), ajo, nyt, sulku_max)
            t["jatkuu"] = bool(oma and kiinni)
            toiveet[huone], nykytila[huone], lammot[huone] = t, (kiinni, tauolla), lampo
        for huone, p in T.sovita(toiveet, self.d["talo"].get("piireja"), suoja).items():
            kiinni, tauolla = nykytila[huone]
            self._viime[huone] = {"tila": p["tila"], "syy": p["syy"]}
            if tauolla:
                self._viime[huone] = {"tila": "tauko", "syy": "kasin"}
                continue                              # käyttäjä kytki itse: ei komentoja tauon aikana
            if p["kiinni"] != kiinni:
                ok = await self._kytke(huone, self.d["huoneet"][huone], p["kiinni"], p["syy"], lammot[huone])
                muuttui = muuttui or ok
                if not ok:
                    self._viime[huone] = {"tila": "rajoitettu" if kiinni else "auki", "syy": "rele_ei_vastaa"}
        if muuttui:
            await self._talleta()

    async def _lopetukset(self, nyt):
        """Pois käytöstä otetut huoneet: Klevran sulkema piiri avataan ja tila luetaan takaisin. Tuntemattomaan tilaan ei anneta komentoa, vaan odotetaan."""
        muuttui = False
        for rele, e in list(self.d["lopetukset"].items()):
            if not 0 <= nyt - (e.get("alku") or 0) < LOPETUS_ODOTUS_S or e.get("toimilaji") not in T.TOIMILAJIT or self.varaa(rele):
                del self.d["lopetukset"][rele]
                muuttui = True
                continue
            rs = self._rele_tila(rele)
            if rs is None:
                continue
            if (rs == "on") == T.rele_kiinni(e["toimilaji"]):
                try:
                    await suojatut.katkaise(self.hass, "switch", "turn_off" if T.rele_kiinni(e["toimilaji"]) else "turn_on", {"entity_id": rele}, blocking=True)
                except Exception as x:  # noqa: BLE001
                    _LOGGER.warning("huonetermostaatin lopetus: releen avaus ei onnistunut: %s", type(x).__name__)
                rs = self._rele_tila(rele)
            if rs is not None and (rs == "on") != T.rele_kiinni(e["toimilaji"]):
                del self.d["lopetukset"][rele]
                muuttui = True
        return muuttui

    def _lopeta_huone(self, huone, k):
        """Huone pois käytöstä tai poistettu: jos Klevra sulki piirin, se jää avattavaksi."""
        ajo = self.d["ajo"].get(huone) or {}
        if ajo.get("kiinni_alku") is not None and k.get("rele") and k.get("toimilaji") in T.TOIMILAJIT:
            self.d["lopetukset"][k["rele"]] = {"toimilaji": k["toimilaji"], "alku": time.time()}
        self.d["ajo"][huone] = {}

    # ── pyynnöt (hallinta.py) ──
    async def aseta(self, tiedot):
        """Huoneen kytkentä tai talon asetus. → {ok, huone | talo} tai {ok: False, syy, esteet?}."""
        t = tiedot if isinstance(tiedot, dict) else {}
        async with self._lukko:
            if isinstance(t.get("talo"), dict):
                p = T.puhdista_talo(t["talo"], self.d["talo"])
                if not p["ok"]:
                    return p
                self.d["talo"] = p["talo"]
                await self._talleta()
                await self._aja()                     # talo pois tai piirien määrä pieneni: avataan heti
                return {"ok": True, "talo": self._talo_kuvaus()}
            huone = t.get("huone").strip()[:80] if isinstance(t.get("huone"), str) else ""
            vanha = self.d["huoneet"].get(huone)
            if t.get("poista") is True:
                if vanha:
                    self._lopeta_huone(huone, vanha)
                    self._pura_turva(vanha)                               # yhdistäminen puretaan: releen entiset asetukset takaisin
                    del self.d["huoneet"][huone]
                    self.d["ajo"].pop(huone, None)
                    self._viime.pop(huone, None)
                    self.d["loki"] = T.lokiin(self.d["loki"], {"huone": huone, "tapahtuma": "irrotettu"}, time.time())
                    await self._talleta()
                    await self._aja()
                return {"ok": True, "huone": None}
            p = T.puhdista_kytkenta(t, vanha)
            if not p["ok"]:
                return p
            k = p["arvot"]
            if k.get("rele") and any(h != huone and x.get("rele") == k["rele"] for h, x in self.d["huoneet"].items()):
                return {"ok": False, "syy": "rele_varattu"}
            kayttoon = k["kaytossa"] and not (vanha and vanha.get("kaytossa") and vanha.get("hyvaksytty") and k.get("hyvaksytty"))
            if kayttoon:
                if not p["hyvaksyn"]:
                    return {"ok": False, "syy": "hyvaksynta_puuttuu"}
                est, _ = await self._esteet({**k, "kaytossa": True}, tuore=True)
                if est:
                    return {"ok": False, "syy": "esteita", "esteet": est}
                k["hyvaksytty"] = _iso(time.time())
            if vanha and vanha.get("kaytossa") and (not k["kaytossa"] or vanha.get("rele") != k.get("rele")):
                self._lopeta_huone(huone, vanha)
            if vanha and vanha.get("rele") != k.get("rele"):              # rele vaihtui: vanhan releen entiset asetukset takaisin, uusi alkaa puhtaalta
                self._pura_turva(vanha)
                k.pop("turva", None)
                k.pop("turva_ennen", None)
            self.d["huoneet"][huone] = k
            if kayttoon or vanha is None:
                self.d["ajo"][huone] = {}
                self.d["loki"] = T.lokiin(self.d["loki"], {"huone": huone, "tapahtuma": "kytketty", "syy": "kaytossa" if kayttoon else None}, time.time())
                if kayttoon and self._rele_tila(k["rele"]) is not None and (self._rele_tila(k["rele"]) == "on") == T.rele_kiinni(k["toimilaji"]) and not self._palo():
                    await self._kytke(huone, k, False, "kayttoonotto")      # käyttöönotossa piiri on auki: rajoitus alkaa vasta säännöistä
            await self._talleta()
            await self._aja()
            return {"ok": True, "huone": await self._rivi(huone, time.time())}

    def _talo_kuvaus(self):
        n = self.d["talo"].get("piireja")
        kiinni = sum(1 for a in self.d["ajo"].values() if isinstance(a, dict) and a.get("kiinni_alku") is not None)
        return {"kaytossa": self.d["talo"].get("kaytossa") is True, "piireja": n, "kiinni_enintaan": T.kiinni_enintaan(n), "kiinni_nyt": kiinni,
                "auki_nyt": n - kiinni if isinstance(n, int) else None, **self._talo}

    async def _rivi(self, huone, nyt, anturi=None):
        k = self.d["huoneet"].get(huone)
        a = self._asetus(huone)
        pohja = {"huone": huone, "kaytto": a.get("kaytto"), "lattia": a.get("lattia"), "tavoite_c": self._tavoite(huone), "kynnys_c": self._tavoite(huone) + T.KYNNYS_C}
        if not k:
            lampo, ika = self._lukema(anturi)
            koodi = T.aina_auki(huone, a)
            return {**pohja, "kytketty": False, "kaytossa": False, "hyvaksytty": None, "rele": None, "anturi": anturi, "toimilaji": None,
                    "lampo_c": round(lampo, 1) if lampo is not None and ika is not None and ika <= T.ANTURI_VANHENEE_S else None,
                    "tila": "aina_auki" if koodi else "ei_kytketty", "syy": None, "esteet": [koodi] if koodi else [], "vikaturva": None,
                    "kiinni_min": None, "sulku_max_min": None, "auki_min": None, "tauko_asti": None, "kytkentoja_vrk": 0}
        est, vt = await self._esteet(k)
        ajo = self.d["ajo"].get(huone) or {}
        lampo, ika = self._lukema(k.get("anturi"))
        viime = self._viime.get(huone) or {}
        koodi = T.aina_auki(huone, a)
        tila = "aina_auki" if koodi else "este" if est else "pois" if not k.get("kaytossa") else viime.get("tila") or "auki"
        if self.d["koe"] and self.d["koe"].get("tila") == "kaynnissa" and self.d["koe"].get("huone") == huone:
            tila = "koe"
        sulku = min(T.SULKU_MAX_S, vt["viive_s"]) if vt.get("viive_s") else T.SULKU_MAX_S
        return {**pohja, "kytketty": True, "kaytossa": k.get("kaytossa") is True, "hyvaksytty": k.get("hyvaksytty"), "rele": k.get("rele"), "anturi": k.get("anturi"),
                "lattia_anturi": k.get("lattia_anturi"), "toimilaji": k.get("toimilaji"), "pilvitermostaatti_poistettu": k.get("pilvitermostaatti_poistettu") is True,
                "lampo_c": round(lampo, 1) if lampo is not None and ika is not None and ika <= T.ANTURI_VANHENEE_S else None,
                "tila": tila, "syy": est[0] if est and not koodi else viime.get("syy") if tila not in ("aina_auki", "pois") else None, "esteet": est,
                "vikaturva": {"luettu": vt["luettu"], "kunnossa": vt["kunnossa"], "laji": vt["laji"], "viive_min": round(vt["viive_s"] / 60) if vt.get("viive_s") else None, "ohje": vt["ohje"],
                              "voi_asettaa": self._rpc(k.get("rele"))[0] is not None, "asetti": "klevra" if isinstance(k.get("turva"), dict) else None,
                              "palautettavissa": isinstance(k.get("turva_ennen"), dict)},
                "kiinni_min": int((nyt - ajo["kiinni_alku"]) // 60) if ajo.get("kiinni_alku") is not None else None, "sulku_max_min": round(sulku / 60),
                "auki_min": int((nyt - ajo["auki_alku"]) // 60) if ajo.get("auki_alku") is not None and ajo.get("kiinni_alku") is None and nyt - ajo["auki_alku"] < 86400 else None,
                "tauko_asti": _iso(ajo.get("tauko_asti")) if isinstance(ajo.get("tauko_asti"), (int, float)) and ajo["tauko_asti"] > nyt else None,
                "kytkentoja_vrk": T.kytkentoja_vrk(self.d["loki"], huone, nyt)}

    async def tila(self, tiedot):
        """Näkymä. `tiedot.huoneet`: vaiheen 1 huonejako [{huone, anturi}] (kytkemättömät huoneet näkyvät linkkiä varten); `tiedot.varatut`: releet, joita
        palvelimen tietämä toinen ohjaus käyttää. Vain luku, paitsi että `varatut` muistetaan."""
        t = tiedot if isinstance(tiedot, dict) else {}
        varatut = sorted({x for x in (t.get("varatut") if isinstance(t.get("varatut"), list) else []) if isinstance(x, str) and T.RELE_RE.match(x)})[:200]
        async with self._lukko:
            if isinstance(t.get("varatut"), list) and varatut != self.d["varatut"]:
                self.d["varatut"] = varatut
                await self._talleta()
            nyt = time.time()
            rivit, nahty = [], set()
            for h in (t.get("huoneet") if isinstance(t.get("huoneet"), list) else [])[:60]:
                nimi = h.get("huone").strip()[:80] if isinstance(h, dict) and isinstance(h.get("huone"), str) else ""
                if nimi and nimi not in nahty:
                    nahty.add(nimi)
                    rivit.append(await self._rivi(nimi, nyt, h.get("anturi") if isinstance(h.get("anturi"), str) and T.ANTURI_RE.match(h["anturi"]) else None))
            for nimi in self.d["huoneet"]:
                if nimi not in nahty:
                    rivit.append(await self._rivi(nimi, nyt))
            return {"ok": True, "talo": self._talo_kuvaus(),
                    "rajat": {"sulku_max_min": T.SULKU_MAX_S // 60, "auki_min_min": T.AUKI_MIN_S // 60, "kynnys_c": T.KYNNYS_C, "paluu_c": T.PALUU_C,
                              "anturi_vanhenee_min": T.ANTURI_VANHENEE_S // 60, "ulko_min_c": T.ULKO_MIN_C, "piireja_min": next(n for n in range(1, 41) if T.kiinni_enintaan(n) > 0),
                              "koe_min": T.KOE_S // 60},
                    "kaytot": list(T.KAYTOT), "huoneet": rivit, "koe": self._koe_kuvaus(),
                    "loki": [{"aika": _iso(x.get("t")), **{k: v for k, v in x.items() if k != "t"}} for x in self.d["loki"][-50:]]}

    # ── «Kokeile suunta»: vain käyttäjän pyynnöstä ──
    def _koe_kuvaus(self):
        k = self.d["koe"]
        if not isinstance(k, dict):
            return None
        return {"huone": k.get("huone"), "tila": k.get("tila"), "alkoi": _iso(k.get("alkoi")), "paattyy": _iso(k.get("paattyy")), "rele_ennen": k.get("rele_ennen"),
                "ehdotus": k.get("ehdotus"), "peruste": k.get("peruste"), "syy": k.get("syy")}

    async def koe(self, tiedot):
        t = tiedot if isinstance(tiedot, dict) else {}
        toiminto = t.get("toiminto")
        async with self._lukko:
            kaynnissa = bool(self.d["koe"] and self.d["koe"].get("tila") == "kaynnissa")
            if toiminto == "tila":
                return {"ok": True, "koe": self._koe_kuvaus()}
            if toiminto == "keskeyta":
                if kaynnissa:
                    await self._koe_lopeta(keskeytys=True)
                return {"ok": True, "koe": self._koe_kuvaus()}
            if toiminto != "aloita":
                return {"ok": False, "syy": "toiminto_virheellinen"}
            huone = t.get("huone").strip()[:80] if isinstance(t.get("huone"), str) else ""
            k = self.d["huoneet"].get(huone)
            if not k or not k.get("rele"):
                return {"ok": False, "syy": "huone_puuttuu"}
            if kaynnissa:
                return {"ok": False, "syy": "koe_kaynnissa"}
            if self._palo():
                return {"ok": False, "syy": "palohalytys"}
            if k.get("kaytossa"):
                return {"ok": False, "syy": "huone_kaytossa"}
            if k["rele"] in self._lampopiirin_releet():
                return {"ok": False, "syy": "lampopiiri_ohjaa"}
            if k["rele"] in self.d["varatut"] or self._suojattu(k["rele"]):
                return {"ok": False, "syy": "toinen_ohjaaja"}
            lattia, ika = self._lukema(k.get("lattia_anturi"))
            if not k.get("lattia_anturi") or lattia is None or ika is None or ika > T.ANTURI_VANHENEE_S:
                return {"ok": False, "syy": "ei_mittaria"}          # ilman lattian tai paluuputken anturia relettä ei käännetä lainkaan
            rele_nyt = self._rele_tila(k["rele"])
            rele = await self._rele_asetus(k["rele"], tuore=True)
            if isinstance(rele, dict) and (rele.get("ajastuksia") or 0) > 0:
                return {"ok": False, "syy": "toinen_ohjaaja"}
            este = T.koe_sallittu(rele_nyt, rele)
            if este:
                return {"ok": False, "syy": este}
            try:
                await suojatut.kutsu(self.hass, "switch", "turn_off" if rele_nyt == "on" else "turn_on", {"entity_id": k["rele"]}, blocking=True)
            except Exception as x:  # noqa: BLE001
                _LOGGER.warning("suuntakoe: releen ohjaus ei onnistunut: %s", type(x).__name__)
                return {"ok": False, "syy": "rele_ei_vastaa"}
            nyt = time.time()
            self.d["koe"] = {"huone": huone, "rele": k["rele"], "lattia_anturi": k["lattia_anturi"], "rele_ennen": rele_nyt, "alkoi": nyt, "paattyy": nyt + T.KOE_S,
                             "lattia_ennen_c": lattia, "tila": "kaynnissa", "ehdotus": None, "peruste": None, "syy": None}
            self.d["loki"] = T.lokiin(self.d["loki"], {"huone": huone, "tapahtuma": "koe_alkoi"}, nyt)
            await self._talleta()
            if self._koe_ajastin is not None:
                self._koe_ajastin()
            self._koe_ajastin = async_call_later(self.hass, T.KOE_S, self._koe_aika)
            return {"ok": True, "koe": self._koe_kuvaus()}

    async def _koe_aika(self, _nyt=None):
        async with self._lukko:
            if self.d["koe"] and self.d["koe"].get("tila") == "kaynnissa":
                await self._koe_lopeta()

    async def _koe_lopeta(self, keskeytys=False):
        """Rele takaisin alkutilaansa ja tulos. Palohälytyksen aikana relettä ei palauteta täältä: releen oma ajastin palauttaa sen."""
        k = self.d["koe"]
        if self._koe_ajastin is not None:
            self._koe_ajastin()
            self._koe_ajastin = None
        if not self._palo() and self._rele_tila(k.get("rele")) not in (None, k.get("rele_ennen")):
            try:
                await suojatut.katkaise(self.hass, "switch", "turn_on" if k.get("rele_ennen") == "on" else "turn_off", {"entity_id": k["rele"]}, blocking=True)
            except Exception as x:  # noqa: BLE001
                _LOGGER.warning("suuntakoe: releen palautus ei onnistunut: %s", type(x).__name__)
        if keskeytys:
            k.update(tila="keskeytetty", ehdotus=None, peruste=None, syy=None)
        else:
            lattia, ika = self._lukema(k.get("lattia_anturi"))
            k.update(tila="valmis", **T.koe_tulos(k.get("rele_ennen"), k.get("lattia_ennen_c"), lattia if ika is not None and ika <= T.ANTURI_VANHENEE_S else None))
        self.d["loki"] = T.lokiin(self.d["loki"], {"huone": k.get("huone"), "tapahtuma": "koe_paattyi", "syy": k.get("syy") or k.get("ehdotus") or k.get("tila")}, time.time())
        await self._talleta()


__all__ = ["HuonetermostaattiHallinta"]
