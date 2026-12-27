"""🎧 SPOTIFYN LIITTÄMINEN SOVELLUKSESTA (Niko 27.12.2026 klo 11.44). Sopimus: docs/SPOTIFY-LIITOS.md.

Kaksi tehtävää: Music Assistantin ensikäyttöönotto ja Spotify-lähteen lisäys Music Assistantin omalla ohjatulla toiminnolla.
Kumpikin vaatii hallinnoijan oikeudet, joita Home Assistantin music_assistant-integraation tunnuksella ei ole. Siksi avataan Supervisorin
ingress-istunto Home Assistantin omistajalle, kuten Home Assistantin oma valikko tekee.

🔴 Rajat:
  · Kytkimen takana (palvelin: `spotify_liitos: true`), oletus pois.
  · Istunto vain omistajan juuri vahvistamasta pyynnöstä, vain Music Assistantiin, ja yhteys suljetaan heti työn jälkeen.
  · Vain `_sallittu`-komennot. Olemassa olevia asetuksia ei muuteta eikä poisteta.
  · Istunnon tunnus, osoitteet ja Spotifyn avain eivät mene lokiin, virheisiin eivätkä levylle.
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import time

from . import kauppa, musiikki
from . import pilvivarmuus as salaus

_LOGGER = logging.getLogger(__name__)

AVAIN = "klevra_spotify"
KYTKIN = "klevra_spotify_sallittu"
LAITE = "Music Assistant Pairing"
KIRJAUTUMISOSOITE = "https://accounts.spotify.com/authorize?"
INFO = b"klevra-spotify-avain-v1|"

VAHVISTUS_S = 120           # omistajan vahvistus on voimassa tämän ajan
KELLOERO_S = 30             # palvelimen ja kodin kellojen sallittu ero tulevaisuuteen
YHTEYS_S = 20
KOMENTO_S = 30              # Music Assistant odottaa Home Assistant -yhteyttään enintään 10 s ennen ensimmäistä vastausta
JATKO_S = 10
HILJAA_S = 15               # tapahtumaa ei kuulu: vaihe kysytään
KOKO_S = 30 * 60
VERSIO_MIN = (2, 11)

_INGRESS = re.compile(r"^/api/hassio_ingress/([A-Za-z0-9_-]{16,128})/")
_LIITOS = re.compile(r"^[0-9a-f]{32}$")
_AVAIN = re.compile(r"^[\x21-\x7e]{16,512}$")
_KOODIT = {12: "ma_versio_ei_tuettu", 20: "ma_kirjautuminen_estetty", 22: "ei_oikeutta"}

#: Music Assistant antaa virheet englanninkielisinä lauseina. Lause ei lähde eteenpäin, vain siitä tunnistettu syy.
_LOPUT = (("premium", "premium_vaaditaan"), ("already set up", "tili_jo_liitetty"), ("account_already_configured", "tili_jo_liitetty"),
          ("timed_out", "aikaraja"), ("aborted", "peruttu"), ("replaced", "peruttu"))
_HUOMAUTUKSET = (("does not look like a complete", "avain_lyhyt"), ("selected in the spotify app in time", "paritus_ei_valmis"),
                 ("different account", "eri_tili"), ("could not be downloaded", "lataus_epaonnistui"), ("could not be used", "lataus_epaonnistui"),
                 ("has expired", "lataus_epaonnistui"), ("pairing with spotify didn", "paritus_epaonnistui"))


class SpotifyVirhe(Exception):
    def __init__(self, syy, tiedot=None):
        super().__init__(syy)
        self.tiedot = tiedot or {}


def _tunnista(teksti, taulu, muu):
    t = str(teksti or "").lower()
    return next((koodi for osa, koodi in taulu if osa in t), muu)


def _sallittu(komento, tiedot) -> bool:
    """Ainoat Music Assistantille lähtevät komennot."""
    if komento == "config/onboard_complete":
        return not tiedot
    if komento == "config/providers/setup":
        return tiedot == {"provider_domain": "spotify"}
    if komento in ("config/flows/get", "config/flows/abort"):
        return set(tiedot) == {"flow_id"}
    return komento == "config/flows/submit" and set(tiedot) == {"flow_id", "values"}


def _versio(teksti):
    m = re.match(r"^(\d+)\.(\d+)", str(teksti or ""))
    return (int(m[1]), int(m[2])) if m else (0, 0)


async def _omistaja(hass):
    """Home Assistantin omistaja, jolla on käyttäjätunnus. Music Assistant hylkää käyttäjän ilman tunnusta."""
    o = await hass.auth.async_get_owner()
    if o is None or not getattr(o, "is_active", False) or getattr(o, "system_generated", False):
        raise SpotifyVirhe("omistaja_puuttuu")
    if not any(c.auth_provider_type == "homeassistant" and (c.data or {}).get("username") for c in getattr(o, "credentials", None) or []):
        raise SpotifyVirhe("omistajalla_ei_tunnusta")
    return o


def _supervisor(hass):
    """(istunto, osoite, otsakkeet) Supervisoriin samalla tavalla kuin Home Assistantin oma hassio-integraatio."""
    try:
        from homeassistant.components.hassio.handler import get_supervisor_connection
    except ImportError:          # vanhempi Home Assistant
        h = hass.data["hassio"]
        return h.websession, str(h.base_url).rstrip("/"), {"Authorization": f"Bearer {os.environ.get('SUPERVISOR_TOKEN', '')}"}
    y = get_supervisor_connection(hass)
    return y.session, str(y.base_url).rstrip("/"), dict(y.auth_headers)


class MaYhteys:
    """Yksi WebSocket-yhteys Music Assistantiin Home Assistantin omistajana."""

    def __init__(self, ws, palvelin):
        self._ws = ws
        self.palvelin = palvelin
        self.tapahtumat = asyncio.Queue()
        self._odottavat, self._nro = {}, 0
        self._lukija = asyncio.ensure_future(self._lue())

    @classmethod
    async def avaa(cls, hass, c):
        omistaja = await _omistaja(hass)
        ws = None
        try:
            async with asyncio.timeout(YHTEYS_S):
                m = _INGRESS.match(str(musiikki._a(await c.addons.addon_info(musiikki.MA_SLUG), "ingress_url") or ""))
                if not m:
                    raise SpotifyVirhe("ma_ei_vastaa")
                istunto, osoite, otsakkeet = _supervisor(hass)
                async with istunto.post(f"{osoite}/ingress/session", json={"user_id": omistaja.id}, headers=otsakkeet) as r:
                    tunnus = ((await r.json()).get("data") or {}).get("session") if r.status == 200 else None
                if not isinstance(tunnus, str) or not re.fullmatch(r"[0-9a-f]{32,256}", tunnus):
                    raise SpotifyVirhe("ma_ei_vastaa")
                ws = await istunto.ws_connect(f"{osoite}/ingress/{m[1]}/ws", headers={"Cookie": f"ingress_session={tunnus}"},
                                              heartbeat=30, max_msg_size=16 * 1024 * 1024)
                palvelin = await ws.receive_json()
                if not isinstance(palvelin, dict) or "server_version" not in palvelin:
                    raise SpotifyVirhe("ma_ei_vastaa")
                if _versio(palvelin["server_version"]) < VERSIO_MIN:
                    raise SpotifyVirhe("ma_versio_ei_tuettu")
        except BaseException as e:
            if ws is not None:
                await ws.close()
            if isinstance(e, SpotifyVirhe) or not isinstance(e, Exception):
                raise
            # Alkuperäisessä virheessä voi olla ingress-osoite: vain laji lokiin.
            _LOGGER.warning("Klevra-spotify: yhteys Music Assistantiin ei auennut (%s)", type(e).__name__)
            raise SpotifyVirhe("ma_ei_vastaa") from None
        return cls(ws, palvelin)

    async def _lue(self):
        try:
            while True:
                d = await self._ws.receive_json()
                if not isinstance(d, dict):
                    continue
                f = self._odottavat.pop(str(d.get("message_id")), None) if "message_id" in d else None
                if f is not None:
                    if not f.done():
                        f.set_result(d)
                elif d.get("event") == "setup_flow_updated":
                    self.tapahtumat.put_nowait(d)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 — sulkeutuminen tulee poikkeuksena
            pass
        finally:
            self.tapahtumat.put_nowait(None)
            for f in self._odottavat.values():
                if not f.done():
                    f.set_exception(SpotifyVirhe("yhteys_katkesi"))
            self._odottavat.clear()

    async def komento(self, komento, tiedot=None, aikaraja=KOMENTO_S):
        tiedot = tiedot or {}
        if not _sallittu(komento, tiedot):
            raise SpotifyVirhe("komento_ei_sallittu")
        if self._lukija.done():
            raise SpotifyVirhe("yhteys_katkesi")
        self._nro += 1
        nro = str(self._nro)
        f = self._odottavat[nro] = asyncio.get_running_loop().create_future()
        try:
            async with asyncio.timeout(aikaraja):
                await self._ws.send_json({"message_id": nro, "command": komento, "args": tiedot})
                d = await f
        except TimeoutError:
            raise SpotifyVirhe("ma_ei_vastaa") from None
        except (OSError, RuntimeError):
            raise SpotifyVirhe("yhteys_katkesi") from None
        finally:
            self._odottavat.pop(nro, None)
        if "error_code" in d:
            raise SpotifyVirhe(_KOODIT.get(d["error_code"], "ma_virhe"), {"koodi": d["error_code"]})
        return d.get("result")

    async def sulje(self):
        self._lukija.cancel()
        await asyncio.gather(self._lukija, return_exceptions=True)
        try:
            async with asyncio.timeout(5):
                await self._ws.close()
        except Exception:  # noqa: BLE001 — yhteys on jo poikki
            pass


class Spotify:
    """Enintään yksi liitos kerrallaan. Tila vain muistissa."""

    def __init__(self, hass):
        self.hass = hass
        self._vahvistukset = {}
        self._tyo = self._yhteys = None
        self._lukko = asyncio.Lock()
        self._nollaa("ei_kaynnissa")

    # ── Tila ─────────────────────────────────────────────────────────────────

    def _nollaa(self, tila, syy=None):
        self.tila_, self.syy = tila, syy
        self._flow = self._pari = None
        if tila == "ei_kaynnissa":
            self.liitos = None
        self._vaihda(None)

    def _vaihda(self, vaihe, paattyy=None, **kentat):
        self.vaihe = vaihe
        self.kentat = {"paattyy": int(paattyy) if isinstance(paattyy, (int, float)) else None, **kentat}

    @property
    def kesken(self):
        return self.tila_ == "kaynnissa"

    def _kuvaus(self):
        return {"spotify": {"tila": self.tila_, "liitos": self.liitos, "vaihe": self.vaihe,
                            **{k: self.kentat.get(k) for k in ("paattyy", "osoite", "avain_julkinen", "laite", "huomautus")}, "syy": self.syy}}

    # ── Ehdot ────────────────────────────────────────────────────────────────

    def _sallittu(self):
        if self.hass.data.get(KYTKIN) is not True:
            raise SpotifyVirhe("ei_kaytossa")

    def _vahvistus(self, toiminto, tiedot):
        aika = tiedot.get("vahvistettu_aika")
        if tiedot.get("vahvistettu") is not True or isinstance(aika, bool) or not isinstance(aika, (int, float)):
            raise SpotifyVirhe("vahvistus_tarvitaan")
        if not -KELLOERO_S <= time.time() - aika <= VAHVISTUS_S or aika <= self._vahvistukset.get(toiminto, 0):
            raise SpotifyVirhe("vahvistus_vanhentunut")
        self._vahvistukset[toiminto] = aika

    def _oma(self, tiedot, vaihe=None):
        if not self.kesken or tiedot.get("liitos") != self.liitos:
            raise SpotifyVirhe("liitosta_ei_ole")
        if vaihe is not None and self.vaihe != vaihe:
            raise SpotifyVirhe("vaara_vaihe")

    # ── Toiminnot ────────────────────────────────────────────────────────────

    async def kayttoonotto(self, tiedot, c=None):
        self._sallittu()
        self._vahvistus("kayttoonotto", tiedot)
        async with self._lukko:
            c = c or kauppa.asiakas(self.hass)
            if (await musiikki._sovellus(c)) != (True, "started"):
                raise SpotifyVirhe("musiikki_ei_valmis")
            y = await MaYhteys.avaa(self.hass, c)
            try:
                tulos = "jo_valmis"
                if y.palvelin.get("onboard_done") is not True:
                    try:
                        await y.komento("config/onboard_complete")
                        tulos = "valmis"
                    except SpotifyVirhe as e:
                        if e.tiedot.get("koodi") not in (3, 12):       # joku ehti kuitata sen: komentoa ei enää ole
                            raise
            finally:
                await y.sulje()
        try:
            await musiikki.liita(self.hass, c=c)          # Home Assistantin integraatio perään
        except Exception as e:  # noqa: BLE001 — käyttöönotto onnistui, liitoksen voi jatkaa sovelluksesta
            _LOGGER.warning("Klevra-spotify: Music Assistantin liitos ei jatkunut (%s)", type(e).__name__)
        return {"kayttoonotto": tulos}

    async def aloita(self, tiedot, c=None):
        self._sallittu()
        if self.kesken:
            return self._kuvaus()
        self._vahvistus("aloita", tiedot)
        async with self._lukko:
            if self.kesken:
                return self._kuvaus()
            ladattu, valmis, spotify = musiikki._ma_tiedot(musiikki._merkinta(self.hass))
            if spotify:
                raise SpotifyVirhe("spotify_jo_liitetty")
            if not ladattu or valmis is False or spotify is None:
                raise SpotifyVirhe("musiikki_ei_valmis")
            y = await MaYhteys.avaa(self.hass, c or kauppa.asiakas(self.hass))
            try:
                askel = await y.komento("config/providers/setup", {"provider_domain": "spotify"})
                flow = askel.get("flow_id") if isinstance(askel, dict) else None
                if not isinstance(flow, str) or not _LIITOS.match(flow):
                    raise SpotifyVirhe("ma_virhe")
            except BaseException:
                await y.sulje()
                raise
            self._nollaa("kaynnissa")
            self.liitos = self._flow = flow
            self._yhteys = y
            self._vaihda("tyostaa")
            luo = getattr(self.hass, "async_create_background_task", None)
            tyo = self._aja(y, flow, askel)
            self._tyo = luo(tyo, "klevra_spotify_liitos") if luo else asyncio.ensure_future(tyo)
            await asyncio.sleep(0)             # ensimmäinen vaihe mukaan vastaukseen
            return self._kuvaus()

    async def tila(self, _tiedot):
        self._sallittu()
        return self._kuvaus()

    async def jatka(self, tiedot):
        self._sallittu()
        if "syote" not in tiedot:
            self._oma(tiedot, "lupa")
            if tiedot.get("lupa") is not True:
                raise SpotifyVirhe("vahvistus_tarvitaan")
            arvot = {"soloist_download_consent": True}
        else:
            self._oma(tiedot, "avain")
            arvot = {"soloist_api_key": self._avaa_avain(tiedot["syote"])}
            self._pari = None
        # Vaihe vaihtuu ennen odotusta: toinen painallus ei lähetä samaa uudelleen.
        self._edellinen = None
        self._vaihda("tyostaa")
        try:
            await self._laheta(arvot, JATKO_S)
        except SpotifyVirhe as e:
            if str(e) != "ma_ei_vastaa":       # hidas vastaus ei haittaa: seuraava vaihe tulee tapahtumana
                raise
        return self._kuvaus()

    async def peru(self, tiedot):
        self._oma(tiedot)
        await self._lopeta("peruttu")
        return self._kuvaus()

    async def kytkin(self, paalla):
        """Palvelimen kytkin jokaisesta havaintovastauksesta."""
        self.hass.data[KYTKIN] = paalla is True
        if paalla is not True and self.kesken:
            await self._lopeta("peruttu")

    # ── Music Assistantin vaiheet ────────────────────────────────────────────

    def _avaa_avain(self, syote):
        if not isinstance(syote, dict) or self._pari is None:
            raise SpotifyVirhe("avain_ei_kelpaa")
        try:
            avain = salaus.avaa(self._pari, syote.get("julkinen"), syote.get("sinetti"), INFO + self.liitos.encode())
        except Exception:  # noqa: BLE001 — syy ei saa kertoa sisällöstä
            raise SpotifyVirhe("avain_ei_kelpaa") from None
        if not _AVAIN.match(avain):
            raise SpotifyVirhe("avain_ei_kelpaa")
        return avain

    async def _laheta(self, arvot, aikaraja=KOMENTO_S):
        await self._yhteys.komento("config/flows/submit", {"flow_id": self._flow, "values": arvot}, aikaraja)

    async def _lopeta(self, syy):
        tyo = self._tyo
        if tyo is not None and not tyo.done():
            self.syy = syy
            tyo.cancel()
            await asyncio.gather(tyo, return_exceptions=True)
        if self.kesken:                         # työ ei ehtinyt alkaa
            if self._yhteys is not None:
                await self._yhteys.sulje()
                self._yhteys = None
            self._nollaa("virhe", syy)

    async def _aja(self, y, flow, askel):
        """Vie liitosta eteenpäin, kunnes se päättyy. Yhteys suljetaan aina."""
        syy, paattynyt = "ma_virhe", False
        self._edellinen, self._automaattiset = None, set()
        try:
            async with asyncio.timeout(KOKO_S):
                while True:
                    paattynyt, syy = await self._kasittele(askel)
                    if paattynyt or syy:
                        break
                    askel = await self._seuraava(y, flow)
        except TimeoutError:
            syy = "aikaraja"
        except asyncio.CancelledError:
            syy = self.syy or "peruttu"
            raise
        except SpotifyVirhe as e:
            syy = str(e)
        except Exception as e:  # noqa: BLE001 — viestissä voisi olla syötettä: vain laji
            _LOGGER.warning("Klevra-spotify: liitos keskeytyi (%s)", type(e).__name__)
        finally:
            self._nollaa("virhe" if syy else "valmis", syy)
            try:
                if not paattynyt:
                    await y.komento("config/flows/abort", {"flow_id": flow}, 5)
            except Exception:  # noqa: BLE001 — Music Assistant siivoaa itse 15 minuutissa
                pass
            finally:
                await y.sulje()
                if self._yhteys is y:
                    self._yhteys = None

    async def _seuraava(self, y, flow):
        while True:
            try:
                async with asyncio.timeout(HILJAA_S):
                    d = await y.tapahtumat.get()
            except TimeoutError:
                return await y.komento("config/flows/get", {"flow_id": flow})
            if d is None:
                raise SpotifyVirhe("yhteys_katkesi")
            if d.get("object_id") == flow and isinstance(d.get("data"), dict):
                return d["data"]

    async def _kasittele(self, a):
        """Yksi vaihe → (päättynyt Music Assistantissa, syy). (True, None) = valmis, (False, None) = jatkuu."""
        if not isinstance(a, dict):
            raise SpotifyVirhe("ma_virhe")
        laji, askel, virheet = a.get("type"), a.get("step_id"), a.get("errors") or {}
        if laji == "finish":
            return True, None
        if laji == "abort":
            return True, _tunnista(a.get("reason"), _LOPUT, "ma_virhe")
        sama = (laji, askel, str(virheet), a.get("expires_at"))
        if sama == self._edellinen:              # sama vaihe tuli sekä tapahtumana että kysyttynä
            return False, None
        self._edellinen = sama
        paattyy = a.get("expires_at")
        if laji == "progress":
            if askel == "soloist_pairing":
                self._vaihda("paritus", paattyy, laite=LAITE)
            else:
                self._vaihda("tyostaa", paattyy)
        elif laji == "external" and askel == "authenticate":
            osoite = a.get("url")
            if not isinstance(osoite, str) or not osoite.startswith(KIRJAUTUMISOSOITE):
                return False, "tuntematon_vaihe"
            self._vaihda("kirjautuminen", paattyy, osoite=osoite)
        elif laji == "form" and askel == "soloist_terms":
            self._vaihda("lupa", paattyy)
        elif laji == "form" and askel == "soloist_api_key":
            self._pari, julkinen = salaus.uusi_avainpari()
            huomautus = _tunnista(" ".join(map(str, virheet.values())), _HUOMAUTUKSET, "muu") if virheet else None
            self._vaihda("avain", paattyy, avain_julkinen=julkinen, huomautus=huomautus)
        elif laji == "form" and askel in ("playback_backend", "developer_optin"):
            if virheet:
                return False, "soloist_ei_tueta" if askel == "playback_backend" else "ma_virhe"
            if askel not in self._automaattiset:
                self._automaattiset.add(askel)
                self._vaihda("tyostaa", paattyy)
                arvot = {"playback_backend": "soloist"} if askel == "playback_backend" else {"use_developer_key": False}
                # Tallennus lataa Spotifyn Music Assistantiin, joten vastaus voi kestää. Tulos tulee joka tapauksessa tapahtumana.
                try:
                    await self._laheta(arvot)
                except SpotifyVirhe as e:
                    if str(e) != "ma_ei_vastaa":
                        raise
        else:
            return False, "tuntematon_vaihe"
        return False, None


def hae(hass) -> Spotify:
    s = hass.data.get(AVAIN)
    if s is None:
        s = hass.data[AVAIN] = Spotify(hass)
    return s


async def aseta_kytkin(hass, paalla):
    if paalla is True or AVAIN in hass.data:
        await hae(hass).kytkin(paalla)
