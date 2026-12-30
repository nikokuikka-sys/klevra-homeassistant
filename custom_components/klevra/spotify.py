"""🎧 SPOTIFYN LIITTÄMINEN SOVELLUKSESTA (Niko 27.12.2026 klo 11.44). Sopimus: docs/SPOTIFY-LIITOS.md.

Kaksi tehtävää: Music Assistantin ensikäyttöönotto ja Spotify-lähteen lisäys Music Assistantin omalla ohjatulla toiminnolla.
Kumpikin vaatii hallinnoijan oikeudet, joita Home Assistantin music_assistant-integraation tunnuksella ei ole. Siksi avataan Supervisorin
ingress-istunto Home Assistantin omistajalle, kuten Home Assistantin oma valikko tekee.

🔴 Rajat:
  · Kytkimen takana (palvelin: `spotify_liitos: true`), oletus pois.
  · Istunto vain omistajan juuri vahvistamasta pyynnöstä (poikkeus: soittolistojen haku avattaessa, jonka omistaja voi ottaa pois: soittolistahaku.py), vain Music Assistantiin, ja yhteys suljetaan heti työn jälkeen.
  · Vain `_sallittu`-komennot. Olemassa olevia asetuksia ei poisteta. Muutoksia on kaksi: `spotify_uudelleen` (Music Assistant tallentaa vasta
    onnistuneen lopun ja palauttaa muuten vanhan) ja Klevran kaiuttimien lisäys Spotify Connectin soittimiin. Valitut soittimet säilyvät.
  · Istunnon tunnus, osoitteet ja Spotifyn avain eivät mene lokiin, virheisiin eivätkä levylle.
"""
from __future__ import annotations

import asyncio
import logging
import math
import os
import re
import time
import uuid

from . import kauppa, musiikki
from . import pilvivarmuus as salaus
from .soittolistahaku import Soittolistahaku

_LOGGER = logging.getLogger(__name__)

AVAIN = "klevra_spotify"
KYTKIN = "klevra_spotify_sallittu"
LAITE = "Music Assistant Pairing"
KIRJAUTUMISOSOITE = "https://accounts.spotify.com/authorize?"
INFO = b"klevra-spotify-avain-v1|"

VAHVISTUS_S = 120           # omistajan vahvistus on voimassa tämän ajan
KELLOERO_S = 30             # palvelimen ja kodin kellojen sallittu ero tulevaisuuteen
MUISTI_S = 3600             # käytetyn vahvistuksen tunniste muistetaan levyllä näin kauan (selvästi yli VAHVISTUS_S, myös kellon siirtyessä)
VARASTO = "klevra.spotify_vahvistukset"
YHTEYS_S = 20
SULKU_S = 3                 # peruutuksen ja sulkemisen aikaraja: integraation purku ei saa jäädä odottamaan
KOMENTO_S = 30              # Music Assistant odottaa Home Assistant -yhteyttään enintään 10 s ennen ensimmäistä vastausta
JATKO_S = 10
HILJAA_S = 15               # tapahtumaa ei kuulu: vaihe kysytään
KOKO_S = 30 * 60
VERSIO_MIN = (2, 11)

_INGRESS = re.compile(r"^/api/hassio_ingress/([A-Za-z0-9_-]{16,128})/")
_LIITOS = re.compile(r"[0-9a-f]{32}")
_AVAIN = re.compile(r"[\x21-\x7e]{16,512}")
_LAHDE = re.compile(r"spotify(--[A-Za-z0-9]{1,40})?")
_HAKU = re.compile(r"music_sync_spotify(--[A-Za-z0-9]{1,40})?_playlist")     # soittolistahaku.py

# Kaiuttimet Spotify-sovelluksen laitelistaan: Music Assistantin lisäosa, yksi asennusta kohden.
CONNECT = "spotify_connect"
SOITTIMET = "connected_players"
NIMIMALLI, PITKA_NIMI, LYHYT_NIMI = "publish_name_template", "player_mass", "player"      # «Sauna | Music Assistant» → «Sauna»
CONNECT_S = 180             # lisäys kokonaan: Music Assistant tarkistaa Spotifyn moottorin tallennuksessa
_CONNECT = re.compile(r"spotify_connect(--[A-Za-z0-9]{1,40})?")
_VAHVISTUS = re.compile(r"(\w{1,40}):[0-9a-f]{32}", re.ASCII)
_KOODIT = {12: "ma_versio_ei_tuettu", 20: "ma_kirjautuminen_estetty", 22: "ei_oikeutta"}

#: Music Assistant antaa virheet englanninkielisinä lauseina. Lause ei lähde eteenpäin, vain siitä tunnistettu syy.
_LOPUT = (("premium", "premium_vaaditaan"), ("different account", "vaara_tili"), ("provider_account_changed", "vaara_tili"), ("already set up", "tili_jo_liitetty"), ("account_already_configured", "tili_jo_liitetty"),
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
    if komento == "diagnostics/get":           # vain luku, ilman lokia
        return not tiedot
    if komento == "music/sync":                # vain Spotifyn soittolistat Music Assistantiin (soittolistahaku.py)
        return set(tiedot) == {"media_types", "providers"} and tiedot["media_types"] == ["playlist"] and isinstance(tiedot["providers"], list) \
            and 0 < len(tiedot["providers"]) <= 10 and all(isinstance(x, str) and _LAHDE.fullmatch(x) for x in tiedot["providers"])
    if komento == "tasks/get":
        return set(tiedot) == {"task_id"} and isinstance(tiedot["task_id"], str) and _HAKU.fullmatch(tiedot["task_id"]) is not None
    if komento in ("config/providers/setup", "config/providers"):
        return tiedot in ({"provider_domain": "spotify"}, {"provider_domain": CONNECT}, {"provider_domain": "radiobrowser"})     # radio.py
    if komento == "config/providers/get_value":
        return set(tiedot) == {"instance_id", "key"} and tiedot["key"] in (SOITTIMET, NIMIMALLI) and _connectin(tiedot["instance_id"])
    if komento == "config/providers/save":
        return set(tiedot) == {"provider_domain", "instance_id", "values"} and tiedot["provider_domain"] == CONNECT and _connectin(tiedot["instance_id"]) \
            and isinstance(tiedot["values"], dict) and bool(tiedot["values"]) and all(_soittimet_kelpaa(a) if k == SOITTIMET else k == NIMIMALLI and a == LYHYT_NIMI for k, a in tiedot["values"].items())
    if komento == "config/providers/reconfigure":
        return set(tiedot) == {"instance_id"} and isinstance(tiedot["instance_id"], str) and _LAHDE.fullmatch(tiedot["instance_id"]) is not None
    if not isinstance(tiedot.get("flow_id"), str) or not _LIITOS.fullmatch(tiedot["flow_id"]):
        return False
    if komento in ("config/flows/get", "config/flows/abort"):
        return set(tiedot) == {"flow_id"}
    return komento == "config/flows/submit" and set(tiedot) == {"flow_id", "values"} and _arvot_sallittu(tiedot["values"])


def _connectin(tunnus) -> bool:
    return isinstance(tunnus, str) and _CONNECT.fullmatch(tunnus) is not None


def _soittimet_kelpaa(arvo) -> bool:
    return isinstance(arvo, list) and 0 < len(arvo) <= 200 and all(isinstance(x, str) and 0 < len(x) <= 200 for x in arvo)


def _arvot_sallittu(arvot) -> bool:
    """Lomakkeelle lähtee täsmälleen yksi tunnettu kenttä, ja muilla kuin avaimella on kiinteä arvo."""
    if not isinstance(arvot, dict) or len(arvot) != 1:
        return False
    (kentta, arvo), = arvot.items()
    if kentta == "soloist_api_key":
        return isinstance(arvo, str) and _AVAIN.fullmatch(arvo) is not None
    if kentta == SOITTIMET:
        return _soittimet_kelpaa(arvo)
    return (kentta, arvo) in (("playback_backend", "soloist"), ("backend", "soloist")) or (kentta in ("soloist_download_consent", "soloist_repair") and arvo is True) or (kentta == "use_developer_key" and arvo is False)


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

    def __init__(self, ws, palvelin, lupa=lambda: None):
        self._ws = ws
        self._lupa = lupa
        self.palvelin = palvelin
        self.tapahtumat = asyncio.Queue()
        self._odottavat, self._nro = {}, 0
        self._lukija = asyncio.ensure_future(self._lue())

    @classmethod
    async def avaa(cls, hass, c, lupa):
        """`lupa()` heittää, jos kytkin on mennyt pois. Se kysytään jokaisen odotuksen jälkeen ennen seuraavaa pyyntöä."""
        omistaja = await _omistaja(hass)
        ws = None
        try:
            async with asyncio.timeout(YHTEYS_S):
                m = _INGRESS.match(str(musiikki._a(await c.addons.addon_info(musiikki.MA_SLUG), "ingress_url") or ""))
                if not m:
                    raise SpotifyVirhe("ma_ei_vastaa")
                istunto, osoite, otsakkeet = _supervisor(hass)
                lupa()
                async with istunto.post(f"{osoite}/ingress/session", json={"user_id": omistaja.id}, headers=otsakkeet) as r:
                    tunnus = ((await r.json()).get("data") or {}).get("session") if r.status == 200 else None
                if not isinstance(tunnus, str) or not re.fullmatch(r"[0-9a-f]{32,256}", tunnus):
                    raise SpotifyVirhe("ma_ei_vastaa")
                lupa()
                ws = await istunto.ws_connect(f"{osoite}/ingress/{m[1]}/ws", headers={"Cookie": f"ingress_session={tunnus}"},
                                              heartbeat=30, max_msg_size=16 * 1024 * 1024)
                palvelin = await ws.receive_json()
                if not isinstance(palvelin, dict) or "server_version" not in palvelin:
                    raise SpotifyVirhe("ma_ei_vastaa")
                if _versio(palvelin["server_version"]) < VERSIO_MIN:
                    raise SpotifyVirhe("ma_versio_ei_tuettu")
                lupa()
        except BaseException as e:
            if ws is not None:
                await ws.close()
            if isinstance(e, SpotifyVirhe) or not isinstance(e, Exception):
                raise
            # Alkuperäisessä virheessä voi olla ingress-osoite: vain laji lokiin.
            _LOGGER.warning("Klevra-spotify: yhteys Music Assistantiin ei auennut (%s)", type(e).__name__)
            raise SpotifyVirhe("ma_ei_vastaa") from None
        return cls(ws, palvelin, lupa)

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
        if komento != "config/flows/abort":      # peruutus on siivous: se lähtee myös kytkimen ollessa pois
            self._lupa()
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
            async with asyncio.timeout(SULKU_S):
                await self._ws.close()
        except Exception:  # noqa: BLE001 — yhteys on jo poikki
            pass


class Spotify:
    """Enintään yksi liitos kerrallaan. Tila vain muistissa."""

    def __init__(self, hass):
        self.hass = hass
        self._vahvistukset = self._varasto = None
        self._tyo = self._yhteys = self._sulku = None
        self.connect = None                # kaiuttimet Spotify-sovellukseen: {tila, kaiuttimia, syy} viimeisestä lisäyksestä
        self.haku = Soittolistahaku(self)
        self._raportti = None              # diagnostiikan oma yhteys: liitos voi olla samaan aikaan kesken
        self._vuoro = 0                    # kasvaa, kun kytkin menee pois: sitä ennen alkanut työ ei jatku, vaikka kytkin palaisi
        self._purettu = False
        self._lukko = asyncio.Lock()
        self._vahvistuslukko = asyncio.Lock()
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
                            **{k: self.kentat.get(k) for k in ("paattyy", "osoite", "avain_julkinen", "laite", "huomautus")}, "syy": self.syy,
                            "connect": self.connect}}

    # ── Ehdot ────────────────────────────────────────────────────────────────

    def _sallittu(self):
        if self._purettu or self.hass.data.get(KYTKIN) is not True:
            raise SpotifyVirhe("ei_kaytossa")

    def _lupa(self):
        """Tarkistus, joka pitää vain tämän päälläolon ajan."""
        self._sallittu()
        vuoro = self._vuoro

        def tarkista():
            self._sallittu()
            if self._vuoro != vuoro:
                raise SpotifyVirhe("ei_kaytossa")
        return tarkista

    async def _vahvistus(self, toiminto, tiedot):
        """Yksi painallus = yksi käyttö. Tunniste on levyllä ennen kuin mitään tehdään, joten uudelleenkäynnistys ei vapauta sitä."""
        aika, tunniste = tiedot.get("vahvistettu_aika"), tiedot.get("vahvistus_id")
        m = _VAHVISTUS.fullmatch(tunniste) if isinstance(tunniste, str) else None
        if tiedot.get("vahvistettu") is not True or isinstance(aika, bool) or not isinstance(aika, (int, float)) or not 0 < aika < 1e11 \
                or m is None or m[1] != toiminto:
            raise SpotifyVirhe("vahvistus_tarvitaan")
        nyt = time.time()
        if not -KELLOERO_S <= nyt - aika <= VAHVISTUS_S:
            raise SpotifyVirhe("vahvistus_vanhentunut")
        async with self._vahvistuslukko:      # kaksi eri vahvistusta yhtä aikaa: kumpikin luetaan takaisin omasta kirjauksestaan
            try:
                from .tallennus import varma

                if self._vahvistukset is None:
                    from homeassistant.helpers.storage import Store

                    varasto = Store(self.hass, 1, VARASTO)
                    luettu = await varasto.async_load() or {}
                    if self._vahvistukset is None:        # toinen pyyntö ehti lukea sen odotuksen aikana
                        self._varasto, self._vahvistukset = varasto, {k: v for k, v in luettu.items() if isinstance(v, (int, float))}
                if tunniste in self._vahvistukset:
                    raise SpotifyVirhe("vahvistus_vanhentunut")
                self._vahvistukset = {k: v for k, v in self._vahvistukset.items() if abs(nyt - v) < MUISTI_S} | {tunniste: nyt}
                await varma(self._varasto, dict(self._vahvistukset))
            except SpotifyVirhe:
                raise
            except Exception as e:  # noqa: BLE001 — jos käyttöä ei saada kirjattua, työtä ei aloiteta
                _LOGGER.warning("Klevra-spotify: vahvistusta ei voitu kirjata (%s)", type(e).__name__)
                raise SpotifyVirhe("vahvistus_tarvitaan") from None

    def _oma(self, tiedot, vaihe=None):
        if not self.kesken or tiedot.get("liitos") != self.liitos:
            raise SpotifyVirhe("liitosta_ei_ole")
        if vaihe is not None and self.vaihe != vaihe:
            raise SpotifyVirhe("vaara_vaihe")

    # ── Toiminnot ────────────────────────────────────────────────────────────

    async def kayttoonotto(self, tiedot, c=None):
        lupa = self._lupa()
        await self._vahvistus("musiikki_kayttoonotto", tiedot)
        async with self._lukko:
            lupa()
            c = c or kauppa.asiakas(self.hass)
            if (await musiikki._sovellus(c)) != (True, "started"):
                raise SpotifyVirhe("musiikki_ei_valmis")
            y = self._yhteys = await MaYhteys.avaa(self.hass, c, lupa)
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
                self._yhteys = None
                await y.sulje()
        lupa()
        try:
            await musiikki.liita(self.hass, c=c)          # Home Assistantin integraatio perään
        except Exception as e:  # noqa: BLE001 — käyttöönotto onnistui, liitoksen voi jatkaa sovelluksesta
            _LOGGER.warning("Klevra-spotify: Music Assistantin liitos ei jatkunut (%s)", type(e).__name__)
        return {"kayttoonotto": tulos}

    async def diagnostiikka(self, tiedot, c=None):
        """Music Assistantin oma raportti (soittosyy.py). Kutsuja ottaa siitä vain nimetyt kentät."""
        lupa = self._lupa()
        await self._vahvistus("musiikki_kunto", tiedot)
        async with self._lukko:
            lupa()
            c = c or kauppa.asiakas(self.hass)
            if (await musiikki._sovellus(c)) != (True, "started"):
                raise SpotifyVirhe("musiikki_ei_valmis")
            y = await MaYhteys.avaa(self.hass, c, lupa)
            self._raportti = y
            try:
                return await y.komento("diagnostics/get")
            finally:
                self._raportti = None
                await y.sulje()

    @staticmethod
    async def _lahteet(y):
        """Music Assistantiin määritetyt Spotify-lähteet: [(tunnus, tila)]. Myös ne, jotka eivät ole käynnissä."""
        from .soittosyy import lahteen_tila

        rivit = await y.komento("config/providers", {"provider_domain": "spotify"})
        return [(r["instance_id"], lahteen_tila([r])["tila"]) for r in rivit if isinstance(r, dict) and isinstance(r.get("instance_id"), str)
                and r.get("domain") == "spotify"] if isinstance(rivit, list) else []

    async def _uusi(self, y):
        if await self._lahteet(y):               # rikkinäinen lähde ei näy integraatiolle, mutta toista ei lisätä sen rinnalle
            raise SpotifyVirhe("spotify_uudelleen_tarvitaan")
        return await y.komento("config/providers/setup", {"provider_domain": "spotify"})

    async def _olemassa(self, y):
        lahteet = [x for x in await self._lahteet(y) if x[1] != "pois"]
        if not lahteet:
            raise SpotifyVirhe("spotify_puuttuu")
        rikki = [x for x in lahteet if x[1] in ("kirjautuminen", "virhe")]
        if len(rikki or lahteet) != 1:           # ei arvata, kumpaa tiliä tarkoitetaan
            raise SpotifyVirhe("spotify_useita")
        return await y.komento("config/providers/reconfigure", {"instance_id": (rikki or lahteet)[0][0]})

    async def aloita(self, tiedot, c=None):
        return await self._kaynnista("spotify_aloita", tiedot, c, self._uusi)

    async def uudelleen(self, tiedot, c=None):
        """Olemassa oleva lähde uudelleen Soloistilla: samat vaiheet kuin uudessa liitoksessa."""
        return await self._kaynnista("spotify_uudelleen", tiedot, c, self._olemassa)

    async def _kaynnista(self, toiminto, tiedot, c, avaa):
        self._sallittu()
        if self.kesken:
            return self._kuvaus()
        lupa = self._lupa()
        await self._vahvistus(toiminto, tiedot)
        async with self._lukko:
            lupa()
            if self.kesken:
                return self._kuvaus()
            ladattu, valmis, spotify = musiikki._ma_tiedot(musiikki._merkinta(self.hass))
            if spotify and toiminto == "spotify_aloita":
                raise SpotifyVirhe("spotify_jo_liitetty")
            if not ladattu or valmis is False or spotify is None:
                raise SpotifyVirhe("musiikki_ei_valmis")
            y = self._yhteys = await MaYhteys.avaa(self.hass, c or kauppa.asiakas(self.hass), lupa)
            flow = None
            try:
                askel = await avaa(y)
                saatu = askel.get("flow_id") if isinstance(askel, dict) else None
                if not isinstance(saatu, str) or not _LIITOS.fullmatch(saatu):
                    raise SpotifyVirhe("ma_virhe")
                flow = saatu
                lupa()
            except BaseException:
                self._yhteys = None
                await self._paata(y, flow)
                raise
            self._nollaa("kaynnissa")
            self.connect = None
            self.liitos = self._flow = flow
            self._vaihda("tyostaa")
            self._tyo = self._taustalle(self._aja(y, flow, askel), "klevra_spotify_liitos")
            await asyncio.sleep(0)             # ensimmäinen vaihe mukaan vastaukseen
            return self._kuvaus()

    async def synkkaa(self, tiedot):
        """`musiikki_synkkaa`: Spotifyn soittolistat Music Assistantiin heti."""
        return {"soittolistahaku": await self.haku.synkkaa(tiedot)}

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

    def kytkin(self, paalla):
        """Palvelimen kytkin jokaisesta havaintovastauksesta. Pois vaikuttaa heti, siivous kulkee taustalla: komennot ja palotehtävät eivät odota."""
        self.hass.data[KYTKIN] = paalla is True
        if paalla is True:
            return
        self._vuoro += 1
        if self.kesken and (self._sulku is None or self._sulku.done()):
            self._sulku = self._taustalle(self._lopeta("peruttu"), "klevra_spotify_sulku")

    async def pysayta(self):
        """Integraation purku: mikään ei jatku eikä ala tämän jälkeen."""
        self._purettu = True
        self._vuoro += 1
        await self._lopeta("peruttu")
        y, self._yhteys = self._yhteys, None
        for yhteys in (y, self._raportti):      # aloitus, käyttöönotto tai raportti oli kesken: sen odottama vastaus katkeaa
            if yhteys is not None:
                await yhteys.sulje()
        await self.haku.pysayta()

    def _taustalle(self, tyo, nimi):
        luo = getattr(self.hass, "async_create_background_task", None)
        return luo(tyo, nimi) if luo else asyncio.ensure_future(tyo)

    # ── Music Assistantin vaiheet ────────────────────────────────────────────

    def _avaa_avain(self, syote):
        if not isinstance(syote, dict) or self._pari is None:
            raise SpotifyVirhe("avain_ei_kelpaa")
        try:
            avain = salaus.avaa(self._pari, syote.get("julkinen"), syote.get("sinetti"), INFO + self.liitos.encode())
        except Exception:  # noqa: BLE001 — syy ei saa kertoa sisällöstä
            raise SpotifyVirhe("avain_ei_kelpaa") from None
        if not _AVAIN.fullmatch(avain):
            raise SpotifyVirhe("avain_ei_kelpaa")
        return avain

    async def _laheta(self, arvot, aikaraja=KOMENTO_S):
        await self._yhteys.komento("config/flows/submit", {"flow_id": self._flow, "values": arvot}, aikaraja)

    async def _lopeta(self, syy):
        tyo, liitos = self._tyo, self.liitos
        if tyo is not None and not tyo.done():
            if self.kesken and not tyo.cancelling():
                self.syy = syy
                tyo.cancel()                    # vain kerran: toinen peruutus katkaisisi siivouksen
            await asyncio.wait([tyo])
        if self.liitos != liitos:               # odotuksen aikana alkoi uusi liitos
            return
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
            # 🔴 Kaiuttimia ei lisätä Spotify-sovellukseen tässä: se vaatii oman vahvistuksen (`spotify_connect`).
        except TimeoutError:
            syy = "aikaraja"
        except asyncio.CancelledError:
            syy = self.syy or "peruttu"
            raise
        except SpotifyVirhe as e:
            syy = "peruttu" if str(e) == "ei_kaytossa" else str(e)
        except Exception as e:  # noqa: BLE001 — viestissä voisi olla syötettä: vain laji
            _LOGGER.warning("Klevra-spotify: liitos keskeytyi (%s)", type(e).__name__)
        finally:
            self._nollaa("virhe" if syy else "valmis", syy)
            if self._yhteys is y:
                self._yhteys = None
            await self._paata(y, None if paattynyt else flow)

    @staticmethod
    async def _paata(y, flow):
        """Peru kesken jäänyt liitos Music Assistantissa ja sulje yhteys. Yhteensä enintään 2 × SULKU_S."""
        try:
            if flow is not None:
                await y.komento("config/flows/abort", {"flow_id": flow}, SULKU_S)
        except Exception:  # noqa: BLE001 — Music Assistant siivoaa itse 15 minuutissa
            pass
        finally:
            await y.sulje()

    # ── Kaiuttimet Spotify-sovelluksen laitelistaan (Spotify Connect) ─────────

    async def connect_lisaa(self, tiedot, c=None):
        """`spotify_connect`: omistajan painallus, kun Spotify on jo liitetty. Ei kysy mitään, eteneminen `spotify_tila`ssa."""
        self._sallittu()
        if self.kesken:
            return self._kuvaus()
        lupa = self._lupa()
        await self._vahvistus("spotify_connect", tiedot)
        async with self._lukko:
            lupa()
            if self.kesken:
                return self._kuvaus()
            y = await self._avaa_connect(lupa, c)
            self._yhteys = y
            self._nollaa("kaynnissa")
            self.connect, self.liitos = None, uuid.uuid4().hex
            self._vaihda("tyostaa")
            self._tyo = self._taustalle(self._aja_connect(y), "klevra_spotify_connect")
            await asyncio.sleep(0)
            return self._kuvaus()

    async def _avaa_connect(self, lupa, c=None):
        ladattu, valmis, _ = musiikki._ma_tiedot(musiikki._merkinta(self.hass))
        if not ladattu or valmis is False:
            raise SpotifyVirhe("musiikki_ei_valmis")
        from . import soittosyy

        if (await soittosyy.spotify_lahde(self.hass))["tila"] != "kunnossa":
            raise SpotifyVirhe("spotify_puuttuu")
        lupa()
        return await MaYhteys.avaa(self.hass, c or kauppa.asiakas(self.hass), lupa)

    async def _aja_connect(self, y):
        syy = "ma_virhe"
        try:
            syy = await self._connect(y)
        except asyncio.CancelledError:
            syy = self.syy or "peruttu"
            raise
        finally:
            self._nollaa("virhe" if syy else "valmis", syy)
            if self._yhteys is y:
                self._yhteys = None
            await y.sulje()

    async def _connect(self, y):
        """Lisää Klevran kaiuttimet Spotify Connectiin. Palauttaa syyn tai None, tulos `connect`-kenttään."""
        self.connect = {"tila": "kaynnissa", "kaiuttimia": 0, "syy": None}
        try:
            async with asyncio.timeout(CONNECT_S):
                n = await self._lisaa_kaiuttimet(y)
            self.connect = {"tila": "valmis", "kaiuttimia": n, "syy": None}
        except asyncio.CancelledError:
            self.connect = {"tila": "virhe", "kaiuttimia": 0, "syy": "peruttu"}
            raise
        except SpotifyVirhe as e:
            self.connect = {"tila": "virhe", "kaiuttimia": 0, "syy": "peruttu" if str(e) == "ei_kaytossa" else str(e)}
        except TimeoutError:
            self.connect = {"tila": "virhe", "kaiuttimia": 0, "syy": "aikaraja"}
        except Exception as e:  # noqa: BLE001 — viestissä voisi olla Music Assistantin arvoja: vain laji
            _LOGGER.warning("Klevra-spotify: kaiuttimien lisäys keskeytyi (%s)", type(e).__name__)
            self.connect = {"tila": "virhe", "kaiuttimia": 0, "syy": "ma_virhe"}
        return self.connect["syy"]

    async def _lisaa_kaiuttimet(self, y):
        omat = klevran_soittimet(self.hass)
        if not omat:
            raise SpotifyVirhe("ei_kaiuttimia")
        rivit = await y.komento("config/providers", {"provider_domain": CONNECT})
        rivi = next((r for r in rivit if isinstance(r, dict) and _connectin(r.get("instance_id"))), None) if isinstance(rivit, list) else None
        if rivi is None:
            n = await self._uusi_connect(y, omat)
            try:                                               # kaiuttimet ovat jo listassa: pitkä nimi ei ole virhe
                rivit = await y.komento("config/providers", {"provider_domain": CONNECT})
                rivi = next(r for r in rivit if isinstance(r, dict) and _connectin(r.get("instance_id")))
                if arvot := await self._lyhyt_nimi(y, rivi["instance_id"]):
                    await y.komento("config/providers/save", {"provider_domain": CONNECT, "instance_id": rivi["instance_id"], "values": arvot})
            except Exception as e:  # noqa: BLE001 — viestissä voisi olla Music Assistantin arvoja: vain laji
                _LOGGER.info("Klevra-spotify: kaiuttimien nimiä ei lyhennetty (%s)", type(e).__name__)
            return n
        if rivi.get("enabled") is False:                       # omistaja on poistanut sen käytöstä: ei kytketä takaisin
            raise SpotifyVirhe("connect_pois")
        nyt = await y.komento("config/providers/get_value", {"instance_id": rivi["instance_id"], "key": SOITTIMET})
        nyt = [x for x in nyt if isinstance(x, str)] if isinstance(nyt, list) else []
        uudet = [x for x in omat if x not in nyt]
        arvot = {**({SOITTIMET: nyt + uudet} if uudet else {}), **await self._lyhyt_nimi(y, rivi["instance_id"])}
        if arvot:                                              # tallennus katkaisee Connect-soiton, joten vain tarpeeseen
            await y.komento("config/providers/save", {"provider_domain": CONNECT, "instance_id": rivi["instance_id"], "values": arvot})
        return len(omat)

    @staticmethod
    async def _lyhyt_nimi(y, tunnus):
        """Spotifyn laitelistassa näkyy pelkkä kaiuttimen nimi. Vain oletusmalli vaihdetaan: omistajan muu valinta jää."""
        try:
            nyt = await y.komento("config/providers/get_value", {"instance_id": tunnus, "key": NIMIMALLI})
        except SpotifyVirhe:                                   # vanhempi Music Assistant ei tunne asetusta
            return {}
        return {NIMIMALLI: LYHYT_NIMI} if nyt == PITKA_NIMI else {}

    async def _uusi_connect(self, y, omat):
        askel = await y.komento("config/providers/setup", {"provider_domain": CONNECT})
        flow = askel.get("flow_id") if isinstance(askel, dict) else None
        if not isinstance(flow, str) or not _LIITOS.fullmatch(flow):
            raise SpotifyVirhe("ma_virhe")
        kesken, tehty, valitut = True, set(), []
        try:
            while True:
                laji, vaihe = askel.get("type"), askel.get("step_id")
                if laji == "finish":
                    kesken = False
                    return len(valitut)
                if laji == "abort":
                    kesken = False
                    raise SpotifyVirhe("connect_ei_onnistu")
                if laji == "form":
                    if askel.get("errors"):
                        raise SpotifyVirhe("soloist_ei_tueta" if vaihe == "backend" and "soloist_unsupported" in str(askel["errors"]) else "connect_ei_onnistu")
                    if vaihe in ("soloist_terms", "soloist_api_key"):      # Spotify-lähteellä ei ole avainta, jota voisi käyttää
                        raise SpotifyVirhe("connect_avain_puuttuu")
                    if vaihe not in ("backend", "players"):
                        raise SpotifyVirhe("tuntematon_vaihe")
                    if vaihe not in tehty:                                 # sama vaihe voi tulla kahdesti
                        tehty.add(vaihe)
                        arvot = {"backend": "soloist"}
                        if vaihe == "players":
                            tarjolla = {o.get("value") for e in askel.get("entries") or [] if isinstance(e, dict) and e.get("key") == SOITTIMET
                                        for o in e.get("options") or [] if isinstance(o, dict)}
                            valitut = [x for x in omat if x in tarjolla]
                            if not valitut:
                                raise SpotifyVirhe("ei_kaiuttimia")
                            arvot = {SOITTIMET: valitut}
                        try:
                            await y.komento("config/flows/submit", {"flow_id": flow, "values": arvot})
                        except SpotifyVirhe as e:
                            if str(e) != "ma_ei_vastaa":                   # hidas tallennus: tulos tulee tapahtumana
                                raise
                askel = await self._seuraava(y, flow)
        finally:
            if kesken:
                try:
                    await y.komento("config/flows/abort", {"flow_id": flow}, SULKU_S)
                except Exception:  # noqa: BLE001 — Music Assistant siivoaa itse 15 minuutissa
                    pass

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
        elif laji == "form" and askel in ("playback_backend", "soloist_repair", "developer_optin"):
            if askel == "developer_optin" and any(isinstance(e, dict) and e.get("key") == "use_developer_key" and e.get("value") is True for e in a.get("entries") or []):
                return False, "oma_kehittajaavain"       # «pois» poistaisi omistajan oman avaimen
            if virheet:
                return False, "soloist_ei_tueta" if askel == "playback_backend" else "ma_virhe"
            if askel not in self._automaattiset:
                self._automaattiset.add(askel)
                self._vaihda("tyostaa", paattyy)
                arvot = {"playback_backend": {"playback_backend": "soloist"}, "soloist_repair": {"soloist_repair": True}}.get(askel, {"use_developer_key": False})
                # Tallennus lataa Spotifyn Music Assistantiin, joten vastaus voi kestää. Tulos tulee joka tapauksessa tapahtumana.
                try:
                    await self._laheta(arvot)
                except SpotifyVirhe as e:
                    if str(e) != "ma_ei_vastaa":
                        raise
        else:
            return False, "tuntematon_vaihe"
        return False, None


def klevran_soittimet(hass) -> list:
    """Klevran kaiuttimet: Klevraan jaetut Music Assistantin soittimet, tunnukset Music Assistantissa. Klevran omat Bluetooth-kaiuttimet aina.

    Ei televisioita eikä Music Assistantin selainnäyttöjä (malli «Dashboard display»): ne eivät ole kaiuttimia Klevrassakaan."""
    from homeassistant.helpers import device_registry, entity_registry

    from . import kaiuttimet
    from .laitetunnus import laitekentta

    k, jaettu = hass.data.get(kaiuttimet.AVAIN), hass.data.get("klevra_jaettu")
    omat = k.omat() if k is not None else {}
    laitteet = device_registry.async_get(hass)

    def kaiutin(e):
        laite = laitteet.async_get(e.device_id) if e.device_id else None
        malli = str(laitekentta(laite, "model") or "") if laite is not None else ""
        return "tv" not in (e.device_class, e.original_device_class) and malli.strip().lower() != "dashboard display" and (jaettu is None or jaettu(e.entity_id))

    return sorted({str(e.unique_id) for e in entity_registry.async_get(hass).entities.values()
                   if e.platform == "music_assistant" and e.entity_id.startswith("media_player.") and not e.disabled_by and (e.entity_id in omat or kaiutin(e))})


async def connect_tila(hass) -> dict:
    """Spotify Connectin tila integraation omalla yhteydellä, vain luku. `puuttuu`: Klevran kaiuttimet, jotka eivät ole valittuina."""
    from .soittosyy import _kysy, lahteen_tila

    m = musiikki._merkinta(hass)
    mass = getattr(getattr(m, "runtime_data", None), "mass", None) if musiikki._ma_tiedot(m)[0] else None
    omat = klevran_soittimet(hass) if mass is not None else []
    rivit = await _kysy(mass, "config/providers", provider_domain=CONNECT) if mass is not None else None
    if not isinstance(rivit, list):
        return {"tila": "ei_tiedossa", "kaiuttimia": 0, "puuttuu": 0}
    rivi = next((r for r in rivit if isinstance(r, dict) and _connectin(r.get("instance_id"))), None)
    if rivi is None:
        return {"tila": "puuttuu", "kaiuttimia": 0, "puuttuu": len(omat)}
    tila = lahteen_tila([{**rivi, "domain": "spotify"}])["tila"]
    valitut = await _kysy(mass, "config/providers/get_value", instance_id=rivi["instance_id"], key=SOITTIMET)
    if not isinstance(valitut, list):
        return {"tila": tila, "kaiuttimia": 0, "puuttuu": 0}
    n = sum(x in valitut for x in omat)
    return {"tila": tila, "kaiuttimia": n, "puuttuu": len(omat) - n}


def hae(hass) -> Spotify:
    s = hass.data.get(AVAIN)
    if s is None:
        s = hass.data[AVAIN] = Spotify(hass)
    return s


def aseta_kytkin(hass, paalla):
    if paalla is True or AVAIN in hass.data:
        hae(hass).kytkin(paalla)


async def pysayta(hass):
    """Integraation purku (yksimerkinta.pura_hallinnat). Uusi merkintä saa kytkimen vasta palvelimen seuraavasta vastauksesta."""
    hass.data.pop(KYTKIN, None)
    s = hass.data.pop(AVAIN, None)
    if s is not None:
        await s.pysayta()
