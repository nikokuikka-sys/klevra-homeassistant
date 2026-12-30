"""⏰ Ajastettu musiikki ja herätys, Home Assistant -kerros. Aika ja tallennusmuoto: musiikkiajastus.py. Sopimus: docs/MUSIIKKIAJASTUS.md.

Soitto: kaiuttimet ryhmään ja voimakkuudet → Music Assistant soittaa listan. Jos musiikki ei soi SOITTO_S:n kuluessa, soi Klevran oma herätysääni:
ensin Music Assistantin kautta ja siitä kaiuttimesta, joka ei silloinkaan vastaa, suoraan (Klevra Kaiuttimet tai Google Cast).

🔴 Palohälytys ja vesivuoto: herätys ei ala, ja soiva herätys loppuu heti.
🔴 Käyttäjän oma pysäytys, tauko tai uusi musiikki lopettaa herätyksen. Hänen säätämäänsä voimakkuuteen ei enää kosketa.
🔴 Kaiuttimien tunnuksia ja listan nimeä ei kirjata lokiin: niissä on huoneiden nimiä.
"""
from __future__ import annotations

import asyncio
import logging
import pathlib
import secrets
import time
import wave
from datetime import timedelta

from homeassistant.core import Context, callback
from homeassistant.util import dt as dt_util

from . import peruutus, suojatut
from .musiikkiajastus import MYOHASSA_S, TORKKU_S, VOIMISTUU_S, AjastusVirhe, Musiikkiajastus, puhdista, taso_nyt, yhdista, yhteisia
from .palotelevisio import oma_taso
from .tallennus import lue, varma

_LOGGER = logging.getLogger(__name__)
AVAIN = "klevra_musiikkiajastus"
MA, MP = "music_assistant", "media_player"
AANI = pathlib.Path(__file__).with_name("heratysaani.wav")
AANET = "klevra_heratysaanet"
POLKU = "/api/klevra/heratys/{tunniste}.wav"

SOITTO_S = 20                # näin pian musiikin pitää soida
SOI_LUKUA = 3                # näin monta lukua peräkkäin: yksi «soi» voi olla vasta yritys
VARA_S = 10                  # Klevran äänen odotus Music Assistantin kautta
KOE_S = 20
KOE_VOIMISTUU_S = 8
VALI_S = 1
KUTSU_S = 8                  # yksi ryhmä- tai voimakkuuskomento
ODOTA_S = 45                 # Home Assistantin käynnistyksen jälkeen kaiuttimet palaavat vähitellen
PYSYY_S = 300                # jos musiikki sammuu itsestään näin pian, soi Klevran ääni
VARA_LOPPU_S = 1800          # Klevran ääni ei soi loputtomiin
KIERROS_S = 30
HALYTYS_VALI_S = 5
ILMAN_VARAA_S = 60           # Klevran ääni on pois: musiikkia odotetaan pidempään
PALAUTUS_RIVIT = 500
VANHA_S = 30                 # korvattu soitto ehtii lopettaa
KOE = "*koe"                 # kokeilun avain: ei kelpaa ajastuksen tunnukseksi
SOI = ("playing", "buffering")
_KAYTTAJA = {"media_stop", "media_pause", "media_play_pause", "play_media", "turn_off", "toggle", "transfer_queue", "select_source", "clear_playlist", "media_play"}


def rekisteroi(hass):
    """Klevran herätysääni soittimelle. Osoitteessa on satunnainen tunniste, joka lakkaa toimimasta, kun herätys loppuu."""
    from aiohttp import web
    from homeassistant.components.http import HomeAssistantView

    class HeratysNakyma(HomeAssistantView):
        url = POLKU
        name = "api:klevra:heratys"
        requires_auth = False

        async def get(self, pyynto, tunniste):
            r = hass.data.get(AANET, {}).get(tunniste)
            if r is None or time.monotonic() >= r["loppuu"]:
                return web.Response(status=404)
            kierroksia = int(VARA_LOPPU_S) * r["rate"] * 2 // len(r["pcm"]) + 1
            vastaus = web.StreamResponse(headers={"Content-Type": "audio/wav", "Cache-Control": "no-store", "Content-Length": str(44 + kierroksia * len(r["pcm"]))})
            await vastaus.prepare(pyynto)
            await vastaus.write(otsake(r["rate"], kierroksia * len(r["pcm"])))
            for _ in range(kierroksia):
                if tunniste not in hass.data[AANET]:
                    break
                await vastaus.write(r["pcm"])
            return vastaus

    if AANET not in hass.data:
        hass.data[AANET] = {}
        hass.http.register_view(HeratysNakyma())


def otsake(rate, tavuja):
    n = lambda x, k: int(x).to_bytes(k, "little")  # noqa: E731
    return b"RIFF" + n(36 + tavuja, 4) + b"WAVEfmt " + n(16, 4) + n(1, 2) + n(1, 2) + n(rate, 4) + n(rate * 2, 4) + n(2, 2) + n(16, 2) + b"data" + n(tavuja, 4)


class MusiikkiajastusHa:
    def __init__(self, hass, nuku=asyncio.sleep):
        from homeassistant.helpers.storage import Store

        self.hass, self._nuku = hass, nuku
        self._varasto = Store(hass, 1, "klevra.musiikkiajastus")
        self.m = Musiikkiajastus()
        self._purut, self._ajastin, self._valmis, self._luettu = [], None, False, False
        self._soitot = {}                     # {ajastuksen id tai KOE: soitto}. Samassa kaiuttimessa on enintään yksi.
        self.koe = None                       # viimeisin kokeilu: {tila, laji, syy, palautus}
        self._lukko, self._levy = asyncio.Lock(), asyncio.Lock()

    # ── Elinkaari ──

    async def lataa(self):
        from homeassistant.helpers.event import async_track_time_interval
        from homeassistant.helpers.start import async_at_started

        await self._lue()
        rekisteroi(self.hass)
        self._purut += [async_track_time_interval(self.hass, self._kierros, timedelta(seconds=KIERROS_S)), async_at_started(self.hass, self._kaynnistyi)]

    async def _lue(self):
        """🔴 Lukuvirheen jälkeen ei tallenneta: tyhjä tila kirjoittaisi herätysten päälle. Vioittunut tiedosto kerrotaan puhelimeen."""
        try:
            data, vioittunut = await lue(self._varasto)
        except Exception as e:  # noqa: BLE001 — rikkinäinen tiedosto ei estä käynnistystä
            _LOGGER.warning("Klevra-herätys: ajastuksia ei voitu lukea (%s)", type(e).__name__)
            return
        self.m, self._luettu = Musiikkiajastus(data), True
        if vioittunut:
            _LOGGER.warning("Klevra-herätys: ajastusten tiedosto oli vioittunut")
            self.m.ilmoita_kadonneet()
            await self._tallenna()

    async def _kaynnistyi(self, _hass=None):
        self._valmis = True
        async with self._lukko:
            await self._jatka_kaikki()
        await self._kierros()

    async def _jatka_kaikki(self):
        for avain, k in list(self.m.kesken.items()):
            await self._jatka(avain, k)

    async def _jatka(self, avain, k):
        """Home Assistant käynnistyi uudelleen kesken herätyksen. Musiikki jatkuu Music Assistantissa: vain loppu on hoidettava."""
        a, kulunut = k["ajastus"], time.time() - k["aika"]
        if k.get("koe"):
            await self._pysayta([x["id"] for x in a["kohteet"]])
        elif k.get("laji") != "musiikki" and 0 <= kulunut <= MYOHASSA_S:
            self._aloita(a, odota=ODOTA_S)                       # ei ehtinyt alkaa, tai Klevran ääni katkesi
            return
        elif k.get("laji") == "musiikki" and (a["lopeta_min"] or a["voimistuu"] and kulunut < VOIMISTUU_S):
            s = self._soitot[avain] = self._uusi(a, avain, laji="musiikki", alku=k["aika"])
            s["ohi"] = {e for e in k.get("ohi") or () if isinstance(e, str)}
            s["tyo"] = self._taustalle(self._loppu(s))
            return
        self.m.kesken.pop(avain, None)
        if k.get("laji") is None and not k.get("koe"):
            self.m.ilmoita(a, "myohassa", k["aika"])
            self._laheta()
        await self._tallenna()

    async def _loppu(self, s):
        """Uudelleenkäynnistyksen yli jatkunut musiikki: voimistuu ja loppuu ajallaan tai käyttäjän pyynnöstä. Käyttäjän sillä välin aloittamaan musiikkiin ei kosketa."""
        a, irti = s["a"], self._kuuntele(s)
        kesken = a["voimistuu"] and time.time() - s["alku"] < VOIMISTUU_S
        try:
            while (kulunut := time.time() - s["alku"]) < (a["lopeta_min"] * 60 if a["lopeta_min"] else VOIMISTUU_S + ODOTA_S) and not self._lopetettu(s) and not self._halytys():
                if kesken:
                    await self._saada(s, [x["id"] for x in a["kohteet"] if self._soi(x["id"])], kulunut)
                await self._nuku(VALI_S)
        finally:
            irti()
            if s["korvattu"]:
                self._pois(s)
        if self._halytys():
            await self._vaisty(s)
        elif not s["kayttaja"] and (a["lopeta_min"] or s["seis"].is_set()):
            await self._pysayta([x["id"] for x in s["a"]["kohteet"]], s)
        self._pois(s)
        await self._tallenna()

    def _pois(self, s):
        if self._soitot.get(s["avain"]) is s:
            del self._soitot[s["avain"]]
            self.m.kesken.pop(s["avain"], None)

    def lopeta(self):
        for p in self._purut:
            p()
        self._purut = []
        if self._ajastin is not None:
            self._ajastin()
            self._ajastin = None
        for s in list(self._soitot.values()):
            s["tyo"].cancel()                 # kesken oleva jää levylle, ja seuraava käynnistys jatkaa sitä

    def _taustalle(self, tyo):
        return self.hass.async_create_background_task(tyo, "klevra_heratys")

    async def _tallenna(self):
        if not self._luettu:
            return
        try:
            async with self._levy:
                await self._varasto.async_save(self.m.talteen())
        except Exception as e:  # noqa: BLE001 — herätys soi muistista
            _LOGGER.warning("Klevra-herätys: tilaa ei voitu tallentaa (%s)", type(e).__name__)

    @property
    def ilmoitukset(self):
        """Puhelimeen lähtevät (__init__._ilmoitukset_ulos)."""
        return self.m.ilmoitettavat(time.time())

    @ilmoitukset.setter
    def ilmoitukset(self, x):
        self.m.ilmoitukset = x
        self.hass.async_create_task(self._tallenna())

    async def _ilmoita(self, a, syy):
        self.m.ilmoita(a, syy)
        await self._tallenna()
        self._laheta()

    def _laheta(self):
        for silta in list((self.hass.data.get("klevra") or {}).values()):
            if hasattr(silta, "laheta_ilmoitukset_heti"):
                self.hass.async_create_task(silta.laheta_ilmoitukset_heti())

    # ── Aika ──

    async def _kierros(self, _nyt=None):
        """🔴 Hetki merkitään ajetuksi levylle ennen soittoa: sama herätys ei soi kahdesti, vaikka Home Assistant kaatuisi."""
        if not self._valmis:
            return
        async with self._lukko:
            if not self._luettu:
                await self._lue()
                if self._luettu:
                    await self._jatka_kaikki()
            ennen, uudet, omat = self.m.ilmoitukset, {}, {}
            for a in map(puhdista, self.m.erat(dt_util.now())):
                omat[a["id"]] = {x["id"] for x in a["kohteet"]} | omat.get(a["id"], set())
                for avain, b in [*uudet.items(), *((k, s["a"]) for k, s in self._soitot.items() if not s["koe"])]:
                    if avain == a["id"] or yhteisia(a, b):
                        a = yhdista(a, b)
                        if uudet.pop(avain, None) is not None:
                            omat[a["id"]] |= omat[avain]
                        self.m.kesken.pop(avain, None)
                uudet[a["id"]] = a
                self.m.kesken[a["id"]] = {"aika": time.time(), "ajastus": a, "laji": None}
            if uudet or self.m.ilmoitukset is not ennen:
                await self._tallenna()
            if self.m.ilmoitukset is not ennen:
                self._laheta()
            for a in uudet.values():
                self._aloita(a, omat=omat[a["id"]])
            self._ajasta()

    def _ajasta(self):
        from homeassistant.helpers.event import async_track_point_in_utc_time

        if self._ajastin is not None:
            self._ajastin()
            self._ajastin = None
        ts = self.m.herate(dt_util.now())
        if ts is not None and self._purut:
            @callback
            def nyt(_t):
                self._ajastin = None
                self.hass.async_create_task(self._kierros())
            self._ajastin = async_track_point_in_utc_time(self.hass, nyt, dt_util.utc_from_timestamp(ts))

    # ── Pyynnöt (hallinta.py) ──

    def kuvaus(self):
        nyt = dt_util.now()
        return {"ajastukset": [{**{k: v for k, v in a.items() if k != "muutettu"}, "seuraava": int(h.timestamp()) if (h := self.m.seuraava(a, nyt)) else None}
                               for a in sorted(self.m.ajastukset.values(), key=lambda a: (a["kello"], a["id"]))],
                "soi": [{"id": s["a"]["id"], "kello": s["a"]["kello"], "laji": s["laji"], "alku": int(s["alku"]), "loppuu": int(s["alku"] + s["a"]["lopeta_min"] * 60) if s["a"]["lopeta_min"] else None,
                         "ei_vastaa": s["ei_vastaa"]} for s in self._soitot.values() if not s["koe"]],
                "torkut": [{"id": k, "aika": int(t["aika"])} for k, t in self.m.torkut.items()], "tulos": self.m.tulos, "koe": self.koe}

    async def tee(self, t):
        teko, nyt = t.get("teko"), dt_util.now()
        async with self._lukko:
            ennen = self.m.talteen()
            if teko == "tallenna":
                self.m.aseta(t.get("ajastus"), nyt)
            elif teko == "paalle":
                self.m.paalle(t.get("id"), t.get("paalla"), nyt)
            elif teko == "poista":
                self.m.poista(t.get("id"))
            elif teko == "kokeile":
                a = puhdista(t.get("ajastus"))
                if any(s["koe"] or yhteisia(a, s["a"]) for s in self._soitot.values()):
                    raise AjastusVirhe("heratys_soi")
                if self._halytys():
                    raise AjastusVirhe("halytys")
                self.koe = {"tila": "kaynnissa", "laji": None, "syy": None, "palautus": None}
                self.m.kesken[KOE] = {"aika": time.time(), "ajastus": a, "laji": None, "koe": True}
                self._aloita(a, koe=True)
            elif teko in ("lopeta", "torkku"):
                await self._keskeyta(t.get("id"), torkku=teko == "torkku")
            else:
                raise AjastusVirhe("teko_ei_kelpaa")
            if teko in ("tallenna", "paalle", "poista"):
                try:
                    if not self._luettu:
                        raise OSError
                    async with self._levy:
                        await varma(self._varasto, self.m.talteen())
                except Exception as e:  # noqa: BLE001 — 🔴 herätystä ei luvata, jos se katoaisi uudelleenkäynnistyksessä
                    _LOGGER.warning("Klevra-herätys: ajastusta ei voitu tallentaa (%s)", type(e).__name__)
                    vanha = Musiikkiajastus(ennen)               # vain tämä muutos perutaan: soitto on voinut edetä sillä välin
                    self.m.ajastukset, self.m.torkut = vanha.ajastukset, vanha.torkut
                    raise AjastusVirhe("tallennus_ei_onnistunut") from None
            else:
                await self._tallenna()
            self._ajasta()
        return self.kuvaus()

    async def _keskeyta(self, tunnus, torkku):
        """Yksi herätys tai, ilman tunnusta, kaikki. Torkku ei koske kokeilua."""
        osuvat = [s for s in self._soitot.values() if tunnus in (None, s["a"]["id"]) and not (torkku and s["koe"])]
        torkut = [] if torkku else [k for k in self.m.torkut if tunnus in (None, k)]
        if not osuvat and not torkut:
            raise AjastusVirhe("heratys_ei_soi")
        for k in torkut:
            del self.m.torkut[k]
        for s in osuvat:
            if torkku:
                self.m.torkut[s["a"]["id"]] = {"aika": time.time() + TORKKU_S, "ajastus": s["a"]}
            s["seis"].set()
        if osuvat:
            await asyncio.wait([s["tyo"] for s in osuvat], timeout=KUTSU_S)

    # ── Soitto ──

    def _uusi(self, a, avain, koe=False, laji=None, alku=None):
        return {"a": a, "avain": avain, "koe": koe, "laji": laji, "alku": alku or time.time(), "ei_vastaa": [], "seis": asyncio.Event(), "kayttaja": False, "tasot": {}, "omat": set(), "ctx": Context(), "ohi": set(),
                "aani": None, "suorat": set(), "korvattu": False, "tyo": None, "palautus": None, "vanhat": []}

    def _aloita(self, a, koe=False, odota=0, omat=()):
        """Uusi soitto korvaa samoissa kaiuttimissa soivan. Muissa kaiuttimissa soiva jatkuu.
        `omat` = uuden herätyksen omat kaiuttimet: ne saavat aina oman voimakkuutensa, vaikka käyttäjä olisi hiljentänyt edellisen herätyksen."""
        s = self._uusi(a, KOE if koe else a["id"], koe)
        vanhat = [v for k, v in self._soitot.items() if k == s["avain"] or yhteisia(a, v["a"])]
        for v in vanhat:
            v["korvattu"] = True
            v["tyo"].cancel()
            if not v["koe"]:
                s["ohi"] |= v["ohi"] - set(omat)
        self._soitot[s["avain"]] = s
        s["vanhat"] = [x for v in vanhat for x in (*v["vanhat"], v)]
        s["tyo"] = self._taustalle(self._aja(s, odota))

    def _kuuntele(self, s):
        @callback                                                  # ilman tätä Home Assistant ajaisi kuuntelijan säikeessä myöhässä
        def komento(t):
            self._komento(s, t)
        return self.hass.bus.async_listen("call_service", komento)

    async def _vanhat_loppuun(self, s):
        """Korvatut soitot lopettavat ensin, ja keskeytetty kokeilu palauttaa entisen musiikin."""
        try:
            for v in s["vanhat"]:
                await asyncio.wait([v["tyo"]], timeout=VANHA_S)
                if v["palautus"] is not None:
                    await asyncio.wait([v["palautus"]], timeout=VANHA_S)
        except asyncio.CancelledError:
            if s["korvattu"]:
                self._pois(s)
            raise
        s["vanhat"] = []

    async def _aja(self, s, odota):
        await self._vanhat_loppuun(s)
        irti = self._kuuntele(s)
        kuva, valmis, peruttu = None, False, False
        try:
            if self._halytys():
                if not s["koe"]:
                    await self._ilmoita(s["a"], "halytys")
                return
            if s["koe"]:
                kuva = await self._ota_kuva(s["a"])
            kohteet = await self._soittimet(s, odota)
            alkoi = await self._musiikki(s, kohteet) if kohteet else False
            if not alkoi and not self._lopetettu(s) and s["a"]["vara"]:
                alkoi = await self._klevran_aani(s, kohteet)
            valmis = True
            if self._halytys():
                await self._vaisty(s)
                if not s["koe"]:
                    await self._ilmoita(s["a"], "halytys")
                return
            if self._lopetettu(s):
                if not s["kayttaja"]:                              # soitto ehti ehkä alkaa
                    await self._pysayta(kohteet, s)
                return
            if not alkoi:
                if s["koe"]:
                    self.koe.update(syy="ei_vastaa")
                else:
                    await self._ilmoita(s["a"], "ei_vastaa")
                return
            if s["koe"]:
                self.koe["laji"] = s["laji"]
            else:
                await self._alkoi(s)
            await self._seuraa(s, kohteet)
        except asyncio.CancelledError:
            peruttu = True
            raise
        except Exception as e:  # noqa: BLE001 — herätys ei saa jäädä hiljaa väliin
            _LOGGER.warning("Klevra-herätys: soitto keskeytyi (%s)", type(e).__name__)
            if s["koe"]:
                self.koe.update(syy="ei_onnistunut")
            elif not valmis:
                await self._ilmoita(s["a"], "ei_vastaa")
        finally:
            irti()
            self._aani_pois(s)
            if not peruttu or s["korvattu"]:       # 🔴 Home Assistant sammuu: kesken oleva jää levylle, ja käynnistys jatkaa sitä (_jatka)
                try:
                    if s["koe"]:
                        s["palautus"] = self._taustalle(self._palauta(s, kuva))
                        await asyncio.shield(s["palautus"])
                finally:
                    self._pois(s)
                await self._tallenna()

    async def _alkoi(self, s):
        self.m.tulos = {"id": s["a"]["id"], "aika": int(time.time()), "laji": s["laji"], "syy": None if s["laji"] == "musiikki" else "musiikki_ei_alkanut"}
        if self._soitot.get(s["avain"]) is s:
            self.m.kesken[s["avain"]] = {"aika": s["alku"], "ajastus": s["a"], "laji": s["laji"], "ohi": sorted(s["ohi"])}
        await self._tallenna()

    def _halytys(self):
        from . import yhdessa

        return yhdessa.hae(self.hass).halytys()

    def _lopetettu(self, s):
        return s["seis"].is_set() or s["kayttaja"]

    def _komento(self, s, t):
        """Käyttäjän komento samaan kaiuttimeen. Omat komennot tunnistetaan kontekstista."""
        d = t.data
        if d.get("domain") not in (MP, MA) or t.context.id == s["ctx"].id:
            return
        osuu = self._osuvat(d.get("service_data") or {}, {x["id"] for x in s["a"]["kohteet"]})
        if osuu and d.get("service") in _KAYTTAJA:
            s["kayttaja"] = True
        elif osuu and d.get("service") in ("volume_set", "volume_up", "volume_down", "volume_mute"):
            s["ohi"] |= osuu
            if (k := self.m.kesken.get(s["avain"])) is not None and self._soitot.get(s["avain"]) is s:
                k["ohi"] = sorted(s["ohi"])                       # voimakkuus jää käyttäjälle myös uudelleenkäynnistyksen yli
                self.hass.async_create_task(self._tallenna())

    def saataa(self, eid):
        """Asettaako herätys juuri nyt tämän kaiuttimen voimakkuutta (voimistuu tai kokeilu)? Suihkuääni odottaa (suihkuaani_ha.py)."""
        return any(eid in {x["id"] for x in s["a"]["kohteet"]} and (s["koe"] or time.time() - s["alku"] < (VOIMISTUU_S if s["a"]["voimistuu"] else SOITTO_S)) for s in self._soitot.values())

    def _osuvat(self, d, eidt):
        """Mitä kaiuttimia komento koskee: laite, huone, kerros ja tunniste (label) mukaan lukien."""
        from homeassistant.helpers import area_registry, device_registry, entity_registry

        def arvot(nimi):
            x = d.get(nimi)
            return set(x) if isinstance(x, (list, tuple, set)) else {x} - {None}
        suoraan = arvot("entity_id")
        osuu = set(eidt) if "all" in suoraan else suoraan & eidt
        laitteet, alueet, kerrokset, tunnisteet = arvot("device_id"), arvot("area_id"), arvot("floor_id"), arvot("label_id")
        if laitteet or alueet or kerrokset or tunnisteet:
            for e in eidt - osuu:
                if (r := entity_registry.async_get(self.hass).async_get(e)) is None:
                    continue
                laite = device_registry.async_get(self.hass).async_get(r.device_id) if r.device_id else None
                alue = area_registry.async_get(self.hass).async_get_area(r.area_id or (laite.area_id if laite else None) or "")
                omat = set(r.labels) | set(laite.labels if laite else ()) | set(alue.labels if alue else ())
                if r.device_id in laitteet or alue and (alue.id in alueet or alue.floor_id in kerrokset) or omat & tunnisteet:
                    osuu.add(e)
        return osuu

    async def _pysaytettiin(self, kohteet):
        """Hiljeni ihmisen komennosta eikä itsestään. Music Assistant jättää jonoon jatkokohdan vain komennosta, ja laitteen oma sammutus näkyy tilana off.
        Kaiuttimen oma pysäytysnappi ei aina näy Music Assistantille: silloin herätys jatkuu Klevran äänellä."""
        for e in kohteet:
            if (st := self._tila(e)) is not None and st.state == "off":
                return True
            pid = self._pid(self._ryhma(e)[0])
            try:
                if pid and int((await self._ma("player_queues/get", queue_id=pid) or {}).get("resume_pos") or 0) > 0:
                    return True
            except Exception as x:  # noqa: BLE001 — ei tietoa: herätys soi varmuuden vuoksi
                _LOGGER.info("Klevra-herätys: jonoa ei saatu luettua (%s)", type(x).__name__)
        return False

    async def _kutsu(self, s, palvelu, data, domain=MP, raja=KUTSU_S):
        """Komento, tai False. Yksi kaiutin ei saa pysäyttää herätystä. 🔴 Palohälytyksen tai vesivuodon aikana kaiuttimiin ei kosketa."""
        if self._halytys():
            return False
        try:
            async with asyncio.timeout(raja):
                await peruutus.vastaus(suojatut.kutsu(self.hass, domain, palvelu, data, blocking=True, context=s["ctx"] if s else None))
            return True
        except Exception as e:  # noqa: BLE001 — tekstissä voi olla kaiuttimen nimi
            _LOGGER.info("Klevra-herätys: %s ei onnistunut (%s)", palvelu, type(e).__name__)
            return False

    def _tila(self, eid):
        st = self.hass.states.get(eid)
        return None if st is None or st.state in ("unavailable", "unknown") else st

    def _soi(self, eid):
        st = self._tila(eid)
        return st is not None and st.state in SOI

    def _ryhma(self, eid):
        st = self._tila(eid)
        r = st.attributes.get("group_members") if st is not None else None
        return list(r) if isinstance(r, (list, tuple)) and len(r) > 1 and eid in r else [eid]

    async def _soittimet(self, s, odota):
        """Kaiuttimet, jotka vastaavat ja joihin saa soittaa."""
        kaikki = [x["id"] for x in s["a"]["kohteet"]]
        loppu = time.monotonic() + odota
        while not all(self._tila(e) for e in kaikki) and time.monotonic() < loppu and not self._lopetettu(s):
            await self._nuku(VALI_S)
        o = suojatut.olio(self.hass)
        saa = [e for e in kaikki if self._tila(e) and not (o is not None and o.laitteet and o.estetty(e, "play_media"))]
        s["ei_vastaa"] = [e for e in kaikki if e not in saa]
        return saa

    def _tasot(self, s, kulunut):
        kesto = (KOE_VOIMISTUU_S if s["koe"] else VOIMISTUU_S) if s["a"]["voimistuu"] else 0
        return {x["id"]: taso_nyt(x["taso"], kulunut, kesto) if kesto else x["taso"] for x in s["a"]["kohteet"]}

    async def _saada(self, s, kohteet, kulunut):
        uudet = {e: v for e, v in self._tasot(s, kulunut).items() if e in kohteet and e not in s["ohi"] and s["tasot"].get(e) != v}
        s["tasot"].update(uudet)

        async def yksi(e, v):
            if e not in s["ohi"]:                                   # käyttäjä ehti väliin
                await self._kutsu(s, "volume_set", {"entity_id": e, "volume_level": v / 100})
        await asyncio.gather(*(yksi(e, v) for e, v in uudet.items()))

    async def _ryhmaan(self, s, kohteet):
        """Kaikki valitut samaan ryhmään, muut siitä pois. Palauttaa johtajat: tavallisesti yksi, ja erikseen ne, jotka eivät liittyneet."""
        if set(self._ryhma(kohteet[0])) == set(kohteet):
            return [self._ryhma(kohteet[0])[0]]
        irti = [e for e in kohteet if len(self._ryhma(e)) > 1]
        await asyncio.gather(*(self._kutsu(s, "unjoin", {"entity_id": e}) for e in irti))
        johtaja, muut = kohteet[0], kohteet[1:]
        if muut and not await self._kutsu(s, "join", {"entity_id": johtaja, "group_members": muut}):
            for e in muut:                                         # yksi, joka ei voi liittyä, ei saa jättää muita pois
                await self._kutsu(s, "join", {"entity_id": johtaja, "group_members": [*[x for x in self._ryhma(johtaja) if x != johtaja], e]})
        return [johtaja]

    async def _odota_soi(self, s, eidt, loppu, tyo=None):
        """Soiko musiikki? {soivat}. Vanha musiikki ei kelpaa: palvelun pitää ensin valmistua."""
        lukuja = {e: 0 for e in eidt}
        while time.monotonic() < loppu and not self._lopetettu(s) and not self._halytys():
            if tyo is None or tyo.done():
                if tyo is not None and tyo.result() is not True:
                    return set()
                for e in eidt:
                    st = self._tila(e)
                    lukuja[e] = lukuja[e] + 1 if st is not None and st.state == "playing" else 0
                if all(n >= SOI_LUKUA for n in lukuja.values()):
                    break
            await self._nuku(VALI_S)
        return {e for e, n in lukuja.items() if n >= SOI_LUKUA}

    async def _musiikki(self, s, kohteet):
        a = s["a"]
        raja = SOITTO_S if a["vara"] else ILMAN_VARAA_S
        loppu = time.monotonic() + raja
        await self._saada(s, kohteet, 0)
        johtaja = (await self._ryhmaan(s, kohteet))[0]
        from . import soittovuoro

        laji = a["lista"]["uri"].split("://")[-1].split("/")[0] if "://" in a["lista"]["uri"] else a["lista"]["uri"].split(":")[1]
        d = {"entity_id": johtaja, "media_id": a["lista"]["uri"], "media_type": laji, "enqueue": "replace", "shuffle": a["sekoita"]}
        v = soittovuoro.hae(self.hass)
        if v.sovita(d) != (d, False):                              # vanha Home Assistant: sekoitus omana komentonaan
            d.pop("shuffle")
            await self._kutsu(s, "shuffle_set", {"entity_id": johtaja, "shuffle": a["sekoita"]})
        if self._lopetettu(s) or self._halytys():
            return False
        tyo = self._taustalle(self._kutsu(s, "play_media", d, MA, raja))
        try:
            soi = await self._odota_soi(s, [johtaja], loppu, tyo)
        finally:
            if not tyo.done():
                tyo.cancel()
        if not soi:
            return False
        s["laji"] = "musiikki"
        s["ei_vastaa"] += [e for e in kohteet if e not in self._ryhma(johtaja) and not self._soi(e)]
        return True

    # ── Klevran oma ääni ──

    def _aani_osoite(self, s):
        from homeassistant.helpers.network import get_url

        with wave.open(str(AANI)) as w:
            rate, pcm = w.getframerate(), w.readframes(w.getnframes())
        s["aani"] = secrets.token_urlsafe(24)
        self.hass.data[AANET][s["aani"]] = {"pcm": pcm, "rate": rate, "loppuu": time.monotonic() + VARA_LOPPU_S}
        return get_url(self.hass, allow_cloud=False, prefer_external=False) + POLKU.format(tunniste=s["aani"])

    def _aani_pois(self, s):
        self.hass.data.get(AANET, {}).pop(s["aani"], None)

    async def _klevran_aani(self, s, kohteet):
        """Musiikki ei alkanut. Ääni jokaiseen kaiuttimeen erikseen: vika voi olla ryhmässä. Vastaamattomiin suoraan."""
        osoite = await self.hass.async_add_executor_job(self._aani_osoite, s)
        soi = set()
        if kohteet:
            await asyncio.gather(*(self._kutsu(s, "unjoin", {"entity_id": e}) for e in kohteet if len(self._ryhma(e)) > 1))
            await asyncio.gather(*(self._kutsu(s, "play_media", {"entity_id": e, "media_id": osoite, "media_type": "track", "enqueue": "replace"}, MA) for e in kohteet))
            soi = await self._odota_soi(s, kohteet, time.monotonic() + VARA_S)
        for x in s["a"]["kohteet"]:
            if x["id"] not in soi and not self._lopetettu(s) and not self._halytys() and await self._suoraan(s, x, osoite):
                soi.add(x["id"])
                s["suorat"].add(x["id"])
        s["ei_vastaa"] = [x["id"] for x in s["a"]["kohteet"] if x["id"] not in soi]
        if soi:
            s["laji"] = "klevra"
        return bool(soi)

    def _omat(self):
        k = self.hass.data.get("klevra_kaiuttimet")
        try:
            return (k, k.omat()) if k is not None and k.kaytossa else (None, {})
        except Exception:  # noqa: BLE001 — kaiutinlisäosa ei ole valmis
            return None, {}

    async def _suoraan(self, s, x, osoite):
        """Ohi Music Assistantin: Klevra Kaiuttimet -lisäosa tai saman laitteen Google Cast -rivi."""
        o = suojatut.olio(self.hass)
        if o is not None and o.laitteet and o.estetty(x["id"], "play_media"):
            return False
        k, omat = self._omat()
        if omat.get(x["id"]):
            return await self._omaan(s, x, k, omat[x["id"]])
        cast = self._cast(x["id"])
        if cast is None:
            return False
        await self._kutsu(s, "volume_set", {"entity_id": cast, "volume_level": x["taso"] / 100})
        return await self._kutsu(s, "play_media", {"entity_id": cast, "media_content_id": osoite, "media_content_type": "audio/wav"})

    async def _omaan(self, s, x, k, tunnus):
        if self._halytys():
            return False
        try:
            aani = await self.hass.async_add_executor_job(AANI.read_bytes)
            tulos = await k.laheta("muu", aani, voimakkuus=x["taso"], vain=[tunnus])
            return tunnus in tulos and tulos[tunnus] is None
        except Exception as e:  # noqa: BLE001
            _LOGGER.info("Klevra-herätys: kaiutin ei vastannut suoraan (%s)", type(e).__name__)
            return False

    def _cast(self, eid):
        """Saman laitteen Google Cast -rivi, kun laite on Home Assistantissa sama."""
        from homeassistant.helpers import entity_registry

        r = entity_registry.async_get(self.hass)
        e = r.async_get(eid)
        if e is None:
            return None
        return next((c.entity_id for c in r.entities.values() if c.platform == "cast" and c.domain == MP and not c.disabled_by and self._tila(c.entity_id)
                     and (c.device_id and c.device_id == e.device_id or c.unique_id.replace("-", "").lower() == str(e.unique_id).replace("-", "").lower())), None)

    async def _toista_suoraan(self, s):
        """Lisäosan kuulutus soi kerran: toistetaan, kunnes herätys lopetetaan."""
        k, omat = self._omat()
        await asyncio.gather(*(self._omaan(s, x, k, omat[x["id"]]) for x in s["a"]["kohteet"] if x["id"] in s["suorat"] and omat.get(x["id"])))

    # ── Soiton aikana ──

    async def _seuraa(self, s, kohteet):
        a, alku = s["a"], time.monotonic()
        loppu = KOE_S if s["koe"] else (a["lopeta_min"] or 0) * 60 or (VARA_LOPPU_S if s["laji"] == "klevra" else VOIMISTUU_S if a["voimistuu"] else PYSYY_S)
        hiljaa, toisto, katkos = 0, 0, False
        while (kulunut := time.monotonic() - alku) < loppu:
            if self._halytys():
                return await self._vaisty(s)
            if s["kayttaja"]:                                      # käyttäjä otti kaiuttimen: mitään ei pysäytetä
                return
            if s["seis"].is_set():
                break
            await self._saada(s, kohteet, kulunut)
            if s["suorat"] and kulunut >= toisto:
                toisto = kulunut + 12
                await self._toista_suoraan(s)
            soivat = [e for e in kohteet if self._soi(e)]
            if any((st := self._tila(e)) is not None and st.state == "paused" for e in kohteet) and not soivat:
                return                                              # tauko kaiuttimen omasta napista
            hiljaa = 0 if soivat or s["suorat"] else hiljaa + 1
            katkos = hiljaa > 0 and (katkos or any(self._tila(e) is None for e in kohteet))
            if hiljaa >= SOI_LUKUA * 2:
                if s["laji"] != "musiikki" or kulunut > PYSYY_S or not a["vara"] or s["koe"]:
                    return
                if not katkos and await self._pysaytettiin(kohteet):         # katkos: Music Assistant pysäyttää jonot myös sammuessaan
                    return
                if not await self._klevran_aani(s, kohteet):       # musiikki sammui itsestään heti alussa
                    if not self._lopetettu(s):
                        await self._ilmoita(a, "ei_vastaa")
                    return
                await self._alkoi(s)
                if a["lopeta_min"] is None:
                    loppu = kulunut + VARA_LOPPU_S
                hiljaa = 0
            try:
                await asyncio.wait_for(s["seis"].wait(), VALI_S)
            except TimeoutError:
                pass
        else:
            if a["lopeta_min"] is None and s["laji"] == "musiikki" and not s["koe"]:
                return                                              # ei lopeteta: musiikki jatkuu käyttäjän omana
        await self._pysayta(kohteet, s)

    async def _vaisty(self, s):
        """Palohälytys tai vesivuoto. 🔴 Soitinta ei pysäytetä: siinä voi soida jo hälytyksen kuulutus. Jonot tyhjennetään, jotta musiikki ei palaa kuulutuksen jälkeen.
        Klevran ääni loppuu, kun sen osoite lakkaa toimimasta (_aani_pois)."""
        if s["koe"]:
            self.koe["syy"] = "halytys"
        for pid in {self._pid(self._ryhma(x["id"])[0]) for x in s["a"]["kohteet"] if self._tila(x["id"])} - {None}:
            try:
                await self._ma("player_queues/clear", queue_id=pid, skip_stop=True)
            except Exception as e:  # noqa: BLE001
                _LOGGER.info("Klevra-herätys: jono jäi hälytyksessä tyhjentämättä (%s)", type(e).__name__)

    async def _pysayta(self, eidt, s=None):
        johtajat = {self._ryhma(e)[0] for e in eidt if self._soi(e)}
        await asyncio.gather(*(self._kutsu(s, "media_stop", {"entity_id": e}) for e in johtajat))
        for e in s["suorat"] if s else ():
            if (c := self._cast(e)) is not None:
                await self._kutsu(s, "media_stop", {"entity_id": c})

    # ── Kokeilu: entinen musiikki ja voimakkuudet takaisin ──

    def _pid(self, eid):
        from homeassistant.helpers import entity_registry

        e = entity_registry.async_get(self.hass).async_get(eid)
        return e.unique_id if e is not None and e.platform == MA else None

    async def _ma(self, komento, **tiedot):
        from . import yhdessa

        return await yhdessa.hae(self.hass)._ma(komento, **tiedot)

    async def _ota_kuva(self, a):
        """Voimakkuudet, ryhmät ja jonot ennen kokeilua. Jonoa, jota ei voi lukea, ei luvata palauttaa."""
        eidt, tasot, ryhmat, jonot = [x["id"] for x in a["kohteet"]], {}, {}, {}
        for e in eidt:
            st = self._tila(e)
            if st is None:
                continue
            if isinstance(st.attributes.get("volume_level"), (int, float)):
                tasot[e] = oma_taso(self.hass, e, st.attributes["volume_level"])
            r = self._ryhma(e)
            ryhmat[r[0]] = r
        for e in {*ryhmat, *(e for e in eidt if self._tila(e))}:
            soi = self._soi(e)
            try:
                pid = self._pid(e)
                q = await self._ma("player_queues/get", queue_id=pid) or {}
                rivit = await self._ma("player_queues/items", queue_id=pid, limit=PALAUTUS_RIVIT, offset=0) or [] if q.get("items") else []
                i = q.get("current_index") or 0
                uris = [(r.get("media_item") or {}).get("uri") for r in rivit]
                jonot[e] = {"pid": pid, "soi": soi and q.get("state") == "playing", "muu": soi and q.get("state") != "playing", "i": i, "uris": uris,
                            "kohta": int(q.get("elapsed_time") or 0), "repeat": q.get("repeat_mode"), "ok": all(uris) and i < max(1, len(uris)) and len(uris) == (q.get("items") or 0)}
            except Exception as x:  # noqa: BLE001
                _LOGGER.info("Klevra-herätys: jonoa ei saatu talteen (%s)", type(x).__name__)
                jonot[e] = {"pid": None, "soi": soi, "muu": soi, "ok": False, "uris": []}
        return {"tasot": tasot, "ryhmat": ryhmat, "jonot": jonot}

    async def _palauta(self, s, kuva):
        """🔴 Käyttäjän kokeilun aikana aloittama musiikki jää soimaan."""
        ok, halytys = kuva is not None, self._halytys()
        while self._halytys():                                      # hälytys asettaa voimakkuudet itse: entiset takaisin vasta sen jälkeen
            await self._nuku(HALYTYS_VALI_S)
        if ok and not s["kayttaja"]:
            eidt = [x["id"] for x in s["a"]["kohteet"]]
            if set(self._ryhma(eidt[0])) != set(kuva["ryhmat"].get(self._ryhma(eidt[0])[0], ())):
                await asyncio.gather(*(self._kutsu(s, "unjoin", {"entity_id": e}) for e in eidt if len(self._ryhma(e)) > 1))
                for johtaja, r in kuva["ryhmat"].items():
                    if len(r) > 1:
                        ok = await self._kutsu(s, "join", {"entity_id": johtaja, "group_members": r[1:]}) and ok
            for e, v in kuva["tasot"].items():
                if e not in s["ohi"]:
                    ok = await self._kutsu(s, "volume_set", {"entity_id": e, "volume_level": v}) and ok
            for j in kuva["jonot"].values():
                ok = await self._jono_takaisin(j, halytys) and ok
        self.koe = {**(self.koe or {}), "tila": "valmis", "palautus": "ohitettu" if s["kayttaja"] else "ok" if ok else "osittain"}

    async def _jono_takaisin(self, j, hiljaa=False):
        if j["pid"] is None or not j["ok"]:
            return not j["soi"] and not j["muu"] and not j["uris"]
        try:
            await self._ma("player_queues/clear", queue_id=j["pid"], skip_stop=True)
            if j["uris"]:
                uris = j["uris"] if j["soi"] else j["uris"][j["i"]:]      # tauolla ollut jatkuu nykyisestä kappaleesta, mutta ei ala itse
                await self._ma("player_queues/play_media", raja=KUTSU_S * 2, queue_id=j["pid"], media=uris, option="add", shuffle=False)
                if j["repeat"] in ("one", "all"):
                    await self._ma("player_queues/set_repeat", queue_id=j["pid"], repeat_mode=j["repeat"])
                if j["soi"] and not hiljaa and not self._halytys():
                    await self._ma("player_queues/play_index", raja=KUTSU_S * 2, queue_id=j["pid"], index=j["i"], seek_position=j["kohta"])
            return not j["muu"]                                             # toisen sovelluksen musiikkia Klevra ei voi jatkaa
        except Exception as e:  # noqa: BLE001
            _LOGGER.info("Klevra-herätys: jonoa ei saatu takaisin (%s)", type(e).__name__)
            return False


def hae(hass) -> MusiikkiajastusHa | None:
    return hass.data.get(AVAIN)
