"""🔊 KUULUTUKSET MUIHIN SOITTIMIIN: televisio, ohjauspaneeli ja muut Music Assistantin soittimet (Niko 28.12.2026).

Tavallinen ilmoitus (sauna, kodinkoneet, sähkö) omistajan valitsemiin soittimiin Music Assistantin play_announcement-komennolla, joka palauttaa
voimakkuuden ja jatkaa musiikkia. Oletus on pois. Palohälytys ja vesivuoto kulkevat omaa reittiään (paloturva.py), eivät tämän kautta.

🔴 Klevran omat kaiuttimet ja hälytys eivät odota näitä: jokainen laite on omassa työssään ja sillä on aikaraja.
🔴 Tavallinen ilmoitus ei käynnistä televisiota eikä katkaise katselua. Kokeiltu MA 2.11.2:lla: Google Cast sulkee auki olevan sovelluksen
   eikä avaa sitä uudelleen, joten ilmoitus jää väliin, ellei omistaja ole valinnut «Ilmoitukset myös katselun aikana».
🔴 MA varaa soittimen kuulutuksen ajaksi (kesto + vähintään 2 s) eikä sitä voi katkaista. Hälytys samaan soittimeen odottaisi sen, joten ilmoitus on lyhyt.
"""
from __future__ import annotations

import asyncio
import io
import logging
import re
import secrets
import time
import wave

from . import yhdessa

_LOGGER = logging.getLogger(__name__)

AVAIN = "klevra_kuulutusaanet"
POLKU = "/api/klevra/kuulutus/{tunniste}.wav"
AANI_IKA_S = 120
KESTO_MAX_S = 8                # pisin ilmoitus: näin kauan hälytys voi enintään odottaa samaa soitinta, plus MA:n oma vara
VARA_S = 25                    # MA:n raja sovelluksen avaamiselle ja merkkiäänelle
VASTAUS_S = 2.5                # kutsuja saa tuloksen näin pian: null = lähetetty, laite ei ole vielä vahvistanut
LAITE_RAJA_S = 1.5
TASO_MIN, TASO_MAX = 15, 75    # MA:n oletusrajat (announce_volume_min ja _max). Nosto on Nikon erillinen päätös
# Kotinäyttö, näytönsäästäjä ja Castin vastaanotin: mikään sovellus ei ole käytössä. Muu sovellus = joku katsoo.
_KOTINAYTTO = re.compile(r"(?i)launcher|leanback(?!.*youtube)|mediashell|backdrop|dreamx?$|screensaver|^com\.android\.systemui$|^com\.google\.android\.katniss$")
CAST_VAPAA = {None, "", "C35B0678", "938CBF87", "E8C28D3C"}      # ei sovellusta, Music Assistant, Sendspin ja Castin taustakuva
_KAIUTIN = re.compile(r"(?i)\b(?:nest (?:mini|audio|wifi)|home (?:mini|max)|google home|speaker|kaiutin|soundbar|chromecast audio)\b")

SELITE = {
    "ei_vastaa": "Laite ei vastaa.",
    "kiinni": "Televisio on kiinni. Tavallinen ilmoitus ei käynnistä sitä.",
    "katselu": "Televisiossa on sovellus auki. Ilmoitus katkaisisi katselun.",
    "ei_tiedeta": "Ei tiedetä, katsotaanko televisiota. Lisää se Home Assistantiin Android TV -liitoksella.",
    "halytys": "Hälytys on käynnissä.",
    "pitka": "Ilmoitus on liian pitkä tälle laitteelle.",
    "aani_puuttuu": "Tälle ilmoitukselle ei ole ääntä.",
    "varattu": "Laitteessa on jo ilmoitus.",
    "odottaa": "Lähetetty. Laite ei ole vielä vahvistanut.",
}


def kesto_s(wav):
    try:
        with wave.open(io.BytesIO(wav)) as w:
            return w.getnframes() / w.getframerate()
    except (wave.Error, EOFError, ZeroDivisionError):
        return None


def este(laite, katselun_aikana):
    """Miksi tavallinen ilmoitus ei soi tässä laitteessa, tai None. `laite` = _laite."""
    if laite["tila"] in ("ei_vastaa", "kiinni"):
        return laite["tila"]
    if katselun_aikana or laite["katselu"] is False:
        return None
    return "katselu" if laite["katselu"] else "ei_tiedeta"


def rekisteroi(hass):
    """Ääni soittimelle. Osoitteessa on satunnainen, lyhytikäinen tunniste, koska soitin ei voi kirjautua."""
    from aiohttp import web
    from homeassistant.components.http import HomeAssistantView

    class KuulutusNakyma(HomeAssistantView):
        url = POLKU
        name = "api:klevra:kuulutus"
        requires_auth = False

        async def get(self, _pyynto, tunniste):
            loppu, wav = hass.data.get(AVAIN, {}).get(tunniste, (0, None))
            if wav is None or time.monotonic() >= loppu:
                return web.Response(status=404)
            return web.Response(body=wav, content_type="audio/wav", headers={"Cache-Control": "no-store"})

    if AVAIN not in hass.data:
        hass.data[AVAIN] = {}
        hass.http.register_view(KuulutusNakyma())


class Kuulutussoittimet:
    def __init__(self, hass, kaiuttimet):
        self.hass, self.k = hass, kaiuttimet
        self._laitteet = {}            # media_player → {tv, cast, ryhma, malli}: saman laitteen muut rivit Home Assistantissa
        self._luettu = None
        self._kesken = {}              # media_player → työ
        self.tulokset = {}             # media_player → {aika, kuuluu, syy, selite}

    # ── Laitteet ──

    async def lue_laitteet(self):
        """Saman laitteen Android TV- ja Cast-rivit. Virhe → vanha tieto jää."""
        try:
            async with asyncio.timeout(LAITE_RAJA_S):
                y = yhdessa.hae(self.hass)
                rek, uudet = y._rekisteri(), {}
                for p in await y.soittimet():
                    if not (eid := y.entiteetti(p["player_id"])):
                        continue
                    i, sama = p.get("device_info") or {}, y.sama_laite(p)
                    alusta = {e: rek.async_get(e).platform for e in sama}
                    uudet[eid] = {"tv": next((e for e, a in alusta.items() if a in ("androidtv_remote", "androidtv")), None),
                                  "cast": next((e for e, a in alusta.items() if a == "cast"), None), "on_cast": yhdessa.cast_laite(p),
                                  "ryhma": p.get("type") not in (None, "player"), "malli": f"{i.get('manufacturer') or ''} {i.get('model') or ''}"}
                self._laitteet, self._luettu = uudet, time.monotonic()
        except Exception as e:  # noqa: BLE001 — Music Assistant ei vastaa
            _LOGGER.debug("Klevra-kuulutukset: laitteita ei luettu (%s)", type(e).__name__)

    def tv(self, eid):
        """Television Android TV -rivi: sillä sen voi käynnistää ja sammuttaa. None = ei ole."""
        return self._laitteet.get(eid, {}).get("tv")

    def _tila(self, eid):
        s = self.hass.states.get(eid) if eid else None
        return None if s is None or s.state in ("unavailable", "unknown") else s

    def _laite(self, eid):
        """{tila: paalla|kiinni|ei_vastaa, katselu: True|False|None}. None = ei tiedetä."""
        x, tv = self._laitteet.get(eid, {}), self._tila(self.tv(eid))
        if tv is not None and tv.state == "off":
            return {"tila": "kiinni", "katselu": False}
        if self._tila(eid) is None:
            return {"tila": "ei_vastaa", "katselu": None}
        cast = self._tila(x.get("cast"))
        if cast is not None and cast.attributes.get("app_id") not in CAST_VAPAA:
            katselu = True
        elif tv is not None:
            app = tv.attributes.get("app_id")
            katselu = None if not app else not _KOTINAYTTO.search(str(app))
        elif not x and self._luettu is None:
            katselu = None                     # laitteita ei ole saatu luettua: voi olla televisio
        elif not x.get("on_cast"):
            katselu = False                    # paneeli tai muu soitin, jossa ei ole katseltavaa
        elif cast is not None and cast.attributes.get("device_class") == "speaker" or _KAIUTIN.search(x.get("malli") or ""):
            katselu = False
        else:
            katselu = None
        return {"tila": "paalla", "katselu": katselu}

    def _soittimet(self):
        """Music Assistantin soittimet, jotka eivät ole Klevran omia kaiuttimia eivätkä ryhmiä."""
        omat = self.k.omat()
        return [e for e in self.k._ma_soittimet() if e.entity_id not in omat and not self._laitteet.get(e.entity_id, {}).get("ryhma")]

    def valitut(self):
        a = self.k.asetukset["soittimet"]
        return [e.entity_id for e in self._soittimet() if a.get(e.entity_id, {}).get("kuulutukset") is True]

    def rivit(self):
        """Laitteet sovellukselle. None = ei tiedetä."""
        try:
            pt, a = self.hass.data.get("klevra_paloturva"), self.k.asetukset["soittimet"]
            paneelit = {p["media_player"] for p in self.k.paneelit() or []}
            halytys = pt.halytyslaitteet() if pt is not None else None
            ulos = []
            for e in self._soittimet():
                eid, s = e.entity_id, self.hass.states.get(e.entity_id)
                laite, oma = self._laite(eid), a.get(eid, {})
                syy = este(laite, self.k.asetukset["katselun_aikana"])
                ulos.append({"media_player": eid, "nimi": (s.attributes.get("friendly_name") if s is not None else None) or e.name or e.original_name or "Soitin",
                             "paneeli": eid in paneelit, "tila": laite["tila"], "kuulutukset": oma.get("kuulutukset") is True, "ero": oma.get("ero", 0),
                             "este": syy, "este_selite": SELITE.get(syy), "halytys": None if halytys is None else eid in halytys,
                             "heratys": pt is not None and eid in pt.p.asetukset["televisiot"], "voi_herattaa": self.tv(eid) is not None,
                             "viimeksi": self.tulokset.get(eid)})
            return sorted(ulos, key=lambda x: (x["nimi"].lower(), x["media_player"]))
        except Exception as e:  # noqa: BLE001 — lisätieto ei saa kaataa sivua
            _LOGGER.warning("Klevra-kuulutukset: soittimia ei voitu lukea (%s)", type(e).__name__)
            return None

    # ── Soitto ──

    def _osoite(self, wav):
        from homeassistant.helpers.network import get_url

        rekisteroi(self.hass)
        aanet, nyt = self.hass.data[AVAIN], time.monotonic()
        for t in [t for t, (loppu, _w) in aanet.items() if loppu <= nyt]:
            del aanet[t]
        tunniste = secrets.token_urlsafe(24)
        aanet[tunniste] = (nyt + AANI_IKA_S, wav)
        return get_url(self.hass, allow_cloud=False, prefer_external=False) + POLKU.format(tunniste=tunniste)

    def _halytys(self):
        pt = self.hass.data.get("klevra_paloturva")
        return pt is not None and bool(pt.p.aktiivinen or pt.p.vuodot)

    def _kirjaa(self, eid, kuuluu, syy=None):
        t = {"kuuluu": kuuluu, "syy": syy, "selite": SELITE.get(syy)}
        self.tulokset[eid] = {"aika": int(time.time()), **t}
        return t

    def _taso(self, eid, taso):
        """Ilmoitus ei ole hiljaisempi kuin laitteessa soiva musiikki."""
        s = self._tila(eid)
        nyt = s.attributes.get("volume_level") if s is not None and s.state == "playing" else None
        musiikki = round(nyt * 100) if isinstance(nyt, (int, float)) else 0
        return max(TASO_MIN, min(TASO_MAX, max(taso + self.k.asetukset["soittimet"].get(eid, {}).get("ero", 0), musiikki)))

    async def _soita(self, eid, osoite, kesto, taso):
        try:
            async with asyncio.timeout(kesto + VARA_S):
                await self.hass.services.async_call("music_assistant", "play_announcement", {
                    "entity_id": eid, "url": osoite, "use_pre_announce": True, "announce_volume": self._taso(eid, taso)}, blocking=True)
            self._kirjaa(eid, True)
        except Exception as e:  # noqa: BLE001 — yksi laite ei saa vaikuttaa muihin
            _LOGGER.info("Klevra-kuulutukset: soitin ei toistanut ilmoitusta (%s)", type(e).__name__)
            self._kirjaa(eid, False, "ei_vastaa")
        finally:
            self._kesken.pop(eid, None)

    async def soita(self, hae_aani, taso, kohteet=None, pois=()):
        """Ilmoitus valittuihin soittimiin rinnakkain → [{media_player, nimi, kuuluu: true|null|false, syy, selite}]. Ei nosta virhettä.

        `hae_aani`: async → WAV | None; tehdään vain, jos jokin soitin voi soittaa. `kohteet`: vain nämä, None = omistajan valitsemat."""
        tulos = {}
        try:
            kohteet = [e for e in (self.valitut() if kohteet is None else kohteet) if e not in pois]
            if not kohteet:
                return []
            await self.lue_laitteet()
            vapaat = []
            for eid in kohteet:
                syy = "halytys" if self._halytys() else "varattu" if eid in self._kesken else este(self._laite(eid), self.k.asetukset["katselun_aikana"])
                if syy:
                    tulos[eid] = self._kirjaa(eid, False, syy)
                else:
                    vapaat.append(eid)
            wav = await hae_aani() if vapaat else None
            kesto = kesto_s(wav) if wav else None
            syy = "aani_puuttuu" if kesto is None else "pitka" if kesto > KESTO_MAX_S else "halytys" if self._halytys() else None
            if vapaat and syy is None:
                osoite, tyot = self._osoite(wav), {}
                for eid in vapaat:
                    self._kirjaa(eid, None, "odottaa")
                    self._kesken[eid] = tyot[eid] = self.k._tausta(self._soita(eid, osoite, kesto, taso), "klevra_kuulutus_soitin")
                await asyncio.wait(tyot.values(), timeout=VASTAUS_S)
                for eid in vapaat:
                    tulos[eid] = {n: self.tulokset[eid][n] for n in ("kuuluu", "syy", "selite")}
            else:
                for eid in vapaat:
                    tulos[eid] = self._kirjaa(eid, False, syy)
        except Exception as e:  # noqa: BLE001 — muut soittimet ovat lisä
            _LOGGER.warning("Klevra-kuulutukset: ilmoitus muihin soittimiin ei onnistunut (%s)", type(e).__name__)
        nimet = {e: s.attributes.get("friendly_name") if (s := self.hass.states.get(e)) else None for e in tulos}
        return [{"media_player": e, "nimi": nimet[e] or "Soitin", **t} for e, t in tulos.items()]
