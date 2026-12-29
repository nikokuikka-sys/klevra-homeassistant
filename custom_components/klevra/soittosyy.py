"""🎵 MIKSI SOITTO EI ALA (27.12.2026). Sopimus: docs/SPOTIFY-LIITOS.md, luku «Soiton syy».

Ennen `media_player.play_media` lähti odottamatta (blocking=False), joten Music Assistantin virhe jäi Home Assistantin lokiin eikä
sovellus tiennyt, miksi musiikki ei ala. Nyt palvelu ajetaan omassa taustatehtävässä: silta ei odota sitä, mutta virhe luokitellaan.

Mistä syy luetaan (Music Assistant 2.11.2):
  1. Palvelun virhe. Home Assistantin integraatio säilyttää alkuperäisen virheen koodin (`__cause__.error_code`). Teksti on useimmiten yleinen
     («The requested media item could not be found»), koska Music Assistant korvaa sen rajapinnassaan virhelajin lauseella.
  2. Spotify-lähteen tila (`config/providers`: status, last_error), jonka integraation oma tunnus saa lukea.
  3. Music Assistantin sovelluksen loki Supervisorilta: vain tämän yrityksen aikana kirjatut varoitukset, ja niistä vain tunnistettu koodi.
     Tilin käyttö muualla ja puuttuva oikeus näkyvät hallinnoijan raportin lisäksi vain siellä.
  4. Moottorin omat ajot ovat vain diagnostiikassa, joka vaatii hallinnoijan: vain omistajan vahvistuksella (spotify.py `moottori`).

🔴 Music Assistantin tekstejä ei lähetetä eikä kirjata lokiin: vain koodi.
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
from collections import deque
from datetime import datetime

from . import musiikki
from .peruutus import vastaus

_LOGGER = logging.getLogger(__name__)

AVAIN = "klevra_soittosyy"
SEURANTA_S = 40             # näin kauan soittimen tilaa seurataan
VALI_S = 0.5
HILJAA = 4                  # näin monta lukua peräkkäin: kappaleen vaihto ei ole loppuminen
HAKU_S = 5                  # lähteen tilan ja soitettavan luku
MOOTTORI_S = 15             # Music Assistant odottaa ääntä yhteen kappaleeseen tämän ajan
YRITYKSIA = 5
MUISTI_S = 3600
UUSINTA_S = 18              # soitto hyväksyttiin, mutta mitään ei kuulu: yksi uusi yritys. Yli MOOTTORI_S, jotta hidas alku (n. 9 s) ei ala alusta
UUSINNAN_ALKU_S = 25        # uuden yrityksen odotus. Yhteensä tavallisesti alle seinätaulun 50 s
HERAA_S = 8                 # heräävän kaiuttimen odotus ennen syytä
PALVELU_S = 120             # myöhästyneen palvelun odotus seurannan jälkeen
LOKI_UUSINTA_S = 1.5
SOITTO_S = 12 * 3600        # näin kauan alkanutta soittoa seurataan: puhelin voi ottaa sen haltuunsa
SIIRTYMA_S = 15             # Music Assistantin rivi on enintään näin paljon soittimen pysähtymistä vanhempi

SYYT = ("moottori_ei_kaynnisty", "spotify_kirjautuminen_vanhentunut", "soi_muualla", "ei_oikeutta", "lista_tyhja", "soitin_ei_vastaa", "tuntematon", "moottori_vanhentunut", "spotify_siirtyi", "spotify_tauko",
        "spotify_varattu")
MOOTTORI, KIRJAUTUMINEN, MUUALLA, OIKEUS, TYHJA, SOITIN, TUNTEMATON, VANHENTUNUT, SIIRTYI, TAUKO, VARATTU = SYYT

#: Music Assistantin englanninkieliset lauseet → koodi. Järjestys ratkaisee.
_TEKSTIT = (
    # Spotify ei enää anna tilin soittaa vanhalla moottorilla: lähde pitää määrittää uudelleen Soloistille (spotify_uudelleen)
    ("through librespot", VANHENTUNUT), ("audio keys", VANHENTUNUT), ("librespot_account_refused", VANHENTUNUT),
    ("app took over playback", SIIRTYI), ("paused from the spotify app", TAUKO),
    ("is already playing on ", VARATTU), ("already streaming somewhere else", MUUALLA), ("already playing something else", MUUALLA),
    ("unavailable for this account", OIKEUS), ("premium", OIKEUS),
    ("pairing lost", KIRJAUTUMINEN), ("paired again", KIRJAUTUMINEN), ("not paired with", KIRJAUTUMINEN), ("api key missing", KIRJAUTUMINEN),
    # «could not sign in for this track» tulee myös, kun Spotify on hidas: paritus uudelleen ei auttaisi
    ("could not sign in", MOOTTORI), ("soloist", MOOTTORI), ("spotify stopped", MOOTTORI), ("spotify playback stopped", MOOTTORI),
    ("spotify session is no longer", MOOTTORI), ("spotify did not", MOOTTORI),
    ("no playable items", TYHJA), ("nothing to play here", TYHJA),
)
_KOODIT = {6: KIRJAUTUMINEN, 8: TYHJA, 10: SOITIN, 11: SOITIN, 18: OIKEUS, 22: OIKEUS, 29: VARATTU}
_VARAAJA = re.compile(r"is already playing on (.{1,200}?)(?:\. Stop playback there first\.?)?$", re.I | re.S)
_KIRJAUTUMISVIRHEET = (6, 20, 21, 23)


def tekstista(teksti):
    t = str(teksti or "").lower()
    return next((syy for osa, syy in _TEKSTIT if osa in t), None)


_LOKIRIVI = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)\.(\d{3}) (?:WARNING|ERROR|CRITICAL) \([^)]*\) \[music_assistant[^\]]*\] (.*)$")
_VARIT = re.compile(r"\x1b\[[0-9;]*m")
LOKI_TAVUJA = 512 * 1024


def varaaja(teksti):
    """Soittimen tai laitteen nimi, jossa tili jo soi. Home Assistantin asiakas ei välitä virheen tietokenttiä, joten nimi on vain lauseessa."""
    m = _VARAAJA.search(str(teksti or "").strip())
    nimi = " ".join("".join(c if c.isprintable() else " " for c in m[1]).split())[:60] if m else ""
    return nimi or None


#: Lista ei antanut yhtään kappaletta, tai sitä ei ole (poistettu, tai Spotifyn oma, jonka kappaleita rajapinta ei anna). Asiakas saa vain
#: yleisen virheen 2. Tunnuksen jälkeinen «not found» vaaditaan: hetkellinen verkkovirhe ei ole tyhjä lista.
_LISTA = re.compile(r"^(?:player_queues/play_media: no playable items found|skipping \S+://(?:playlist|album|artist)/\S+: \S+ not found)$")


def lokin_syy(loki, alku, vyohyke):
    loyto = lokin_loyto(loki, alku, vyohyke)
    return loyto and loyto[0]


def lokin_loyto(loki, alku, vyohyke):
    """Viimeisin tunnistettu syy lokin varoituksista ajan `alku` (Unix) jälkeen. Kappaleen nimi on ennen Spotifyn lausetta, joten sitä ei tulkita.
    Palauttaa (syy, lause) tai None. Lauseesta käytetään vain varaajan nimi."""
    loyto = None
    for rivi in str(loki or "").splitlines():
        m = _LOKIRIVI.match(_VARIT.sub("", rivi).strip())
        if not m:
            continue
        aika = datetime.strptime(m[1], "%Y-%m-%d %H:%M:%S").replace(tzinfo=vyohyke).timestamp() + int(m[2]) / 1000
        t = m[3].lower()
        kohta = min((i for i in (t.find("spotify "), t.find("librespot")) if i >= 0), default=-1)
        if aika >= alku - 0.05 and _LISTA.match(t):
            loyto = loyto or (TYHJA, "")                          # Spotifyn oma lause kertoo enemmän
        elif aika >= alku - 0.05 and kohta >= 0:
            syy = tekstista(t[kohta:])
            loyto = (syy, m[3][kohta:]) if syy else loyto
    return loyto


_SIIRTYMA = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)\.(\d{3}) [A-Z]+ \([^)]*\) \[music_assistant[^\]]*\] Spotify (?:(plays elsewhere now)|paused spotify:\S+), stopping queue ")


def lokin_siirtyma(loki, alku, vyohyke):
    """Pysäyttikö Music Assistant jonon, koska Spotify-sovellus otti soiton (SIIRTYI) tai laittoi sen tauolle (TAUKO)? Viimeisin ratkaisee."""
    syy = None
    for rivi in str(loki or "").splitlines():
        m = _SIIRTYMA.match(_VARIT.sub("", rivi).strip())
        if m and datetime.strptime(m[1], "%Y-%m-%d %H:%M:%S").replace(tzinfo=vyohyke).timestamp() + int(m[2]) / 1000 >= alku:
            syy = SIIRTYI if m[3] else TAUKO
    return syy


def virheen_koodi(e):
    """Music Assistantin virhekoodi Home Assistantin virheestä, tai None."""
    for x in (e, getattr(e, "__cause__", None)):
        k = getattr(x, "error_code", None)
        if isinstance(k, int) and not isinstance(k, bool):
            return k
    return None


def lahteen_tila(asetukset) -> dict:
    """Spotify-lähteen tila Music Assistantin `config/providers`-vastauksesta. None = ei saatu luettua."""
    if not isinstance(asetukset, list):
        return {"tila": "ei_tiedossa", "syy": None}
    rivit = [r for r in asetukset if isinstance(r, dict) and r.get("domain", "spotify") == "spotify"]
    if not rivit:
        return {"tila": "puuttuu", "syy": None}

    def yksi(r):
        v, s = r.get("last_error"), str(r.get("status") or "")
        if r.get("enabled") is False or s == "disabled":
            return {"tila": "pois", "syy": None}
        koodi = v.get("error_code") if isinstance(v, dict) else None
        teksti = f"{v.get('message')} {v.get('translation_key')}" if isinstance(v, dict) else v
        if s == "auth_required" or koodi in _KIRJAUTUMISVIRHEET:
            return {"tila": "kirjautuminen", "syy": VANHENTUNUT if tekstista(teksti) == VANHENTUNUT else KIRJAUTUMINEN}
        if v or s in ("error", "incompatible", "unavailable"):
            return {"tila": "virhe", "syy": tekstista(teksti) or TUNTEMATON}
        return {"tila": "latautuu" if s == "loading" else "kunnossa" if s in ("loaded", "") else "ei_tiedossa", "syy": None}

    # Useampi tili: kunnossa oleva ratkaisee.
    tilat = [yksi(r) for r in rivit]
    return next((t for t in tilat if t["tila"] == "kunnossa"), tilat[0])


def luokittele(koodi, teksti, spotifysta, lahde, kesti_s=0.0) -> str:
    """Yksi sovittu syy. `spotifysta`: tuleeko soitettava Spotifysta (None = ei tiedossa), `kesti_s`: kuinka kauan yritys kesti."""
    if koodi in (10, 11):
        return SOITIN
    if koodi == 29:
        return VARATTU
    syy = tekstista(teksti)
    if syy:
        return syy
    # Lähteen syy koskee vain Spotifysta tulevaa soitettavaa.
    if spotifysta and lahde.get("syy") and lahde["syy"] != TUNTEMATON:
        return lahde["syy"]
    if koodi in _KOODIT and (koodi != 6 or spotifysta is not False):
        return _KOODIT[koodi]
    # Lähde on kunnossa, mutta kappaleesta ei tullut ääntä sinä aikana, jonka Music Assistant odottaa.
    if spotifysta and lahde.get("tila") == "kunnossa" and kesti_s >= MOOTTORI_S and koodi in (None, 2, 7):
        return MOOTTORI
    return TUNTEMATON


def korjaus(syy):
    """Mitä voi tehdä: spotify_uudelleen (toiminto) | lahteen_uudelleenlataus (Music Assistantissa) | None."""
    return {KIRJAUTUMINEN: "spotify_uudelleen", VANHENTUNUT: "spotify_uudelleen", MOOTTORI: "lahteen_uudelleenlataus"}.get(syy)


def moottorin_kuvaus(raportti) -> dict:
    """Music Assistantin diagnostiikkaraportista vain nimetyt kentät. Ei kappaleita, tunnuksia eikä moottorin tekstejä."""
    osat = raportti.get("sections") if isinstance(raportti, dict) else None
    t = next((v for k, v in osat.items() if str(k).startswith("provider.spotify.") and isinstance(v, dict)), None) if isinstance(osat, dict) else None
    if t is None:
        return {"tila": "ei_tiedossa"}
    s = t.get("soloist") if isinstance(t.get("soloist"), dict) else {}
    v = str(s.get("version") or "")
    ajot = []
    for a in (t.get("recent_runs") if isinstance(t.get("recent_runs"), list) else [])[-YRITYKSIA:]:
        if not isinstance(a, dict):
            continue
        soi, koodi = a.get("outcome") == "played", a.get("exit_code")
        ajat = a.get("seconds_from_spawn") if isinstance(a.get("seconds_from_spawn"), dict) else {}
        ajot.append({"tulos": {"played": "soi", "failed": "virhe"}.get(a.get("outcome"), "keskeytyi"),
                     "syy": None if a.get("outcome") != "failed" or soi else tekstista(a.get("error")) or MOOTTORI,
                     "kirjautui": ajat.get("signed_in") is not None, "aanta": ajat.get("first_audio") is not None,
                     "paattymiskoodi": koodi if isinstance(koodi, int) and not isinstance(koodi, bool) else None})
    laji = t.get("playback_backend")
    return {"tila": "luettu", "laji": laji if laji in ("soloist", "librespot") else None,
            "asennettu": s.get("installed") if isinstance(s.get("installed"), bool) else None,
            "versio": v if re.fullmatch(r"[0-9A-Za-z.+-]{1,40}", v) else None,
            "paritettu": t.get("paired") if isinstance(t.get("paired"), bool) else None, "ajot": ajot}


async def _kysy(mass, komento, **tiedot):
    try:
        async with asyncio.timeout(HAKU_S):
            return await vastaus(mass.send_command(komento, **tiedot))
    except Exception as e:  # noqa: BLE001 — syy jää tuntemattomaksi
        _LOGGER.debug("Klevra-soitto: Music Assistantin tilaa ei saatu (%s)", type(e).__name__)
        return None


async def _lahde(mass):
    return lahteen_tila(await _kysy(mass, "config/providers", provider_domain="spotify") if mass is not None else None)


class Ohita(Exception):
    """Soittoa ei aloitettu: yritystä ei lasketa. `syy` = este, jos se ei ole vielä tuloksessa."""

    klevra_ohita = True

    def __init__(self, syy=None):
        super().__init__(syy)
        self.syy = syy


#: Komennot, joiden jälkeen sama soitto jatkuu: seuranta pysyy. Muu komento (tauko, lopetus) selittää hiljaisuuden itse.
JATKUU = ("volume_", "media_next_track", "media_previous_track", "media_seek", "shuffle_set", "repeat_set")


def muu_komento(hass, eid, palvelu):
    s = hass.data.get(AVAIN) if isinstance(getattr(hass, "data", None), dict) else None
    if s is not None and not str(palvelu).startswith(JATKUU):
        s.ohita(eid)


def soiton_tila(y):
    """Yrityksen näkyvä osa {tila, syy, soitin, ika_s}, tai None. Ikä sekunteina: kodin kello voi olla väärässä."""
    ika = time.time() - y["aika"] if y is not None and not y.get("poistettu") else MUISTI_S
    return {"tila": y["tila"], "syy": y["syy"], "soitin": y["soitin"], "ika_s": int(max(0, ika))} if ika < MUISTI_S else None


def puhelin_soittaa(hass, eid) -> bool:
    """Soiko soittimessa Spotify Connect, eli musiikki, jota ohjataan puhelimen Spotify-sovelluksesta?"""
    st = hass.states.get(eid)
    return st is not None and st.state in ("playing", "paused", "buffering") and str(st.attributes.get("media_content_id") or "").startswith("spotify_connect")


class Soittosyy:
    """Viimeiset soittoyritykset muistissa. Yksi seuranta soitinta kohden."""

    def __init__(self, hass):
        self.hass = hass
        self.yritykset = deque(maxlen=YRITYKSIA)
        self._seurannat = {}          # soitin → (tehtävä, yritys)
        self._tehtavat = set()        # myös ohitetut, jotka odottavat vielä palvelun loppua

    def _taustalle(self, tyo, nimi):
        luo = getattr(self.hass, "async_create_background_task", None)
        return luo(tyo, nimi) if luo else asyncio.ensure_future(tyo)

    def soita(self, eid, tiedot, aja, valmis, uusi=None):
        """Aloita soitto. `aja(yritys)` ajaa palvelun loppuun ja heittää virheen, `valmis(eid)` kertoo uuden tuloksen palvelimelle.
        `uusi()` lähettää saman soiton kerran uudelleen, jos se on turvallista, ja palauttaa, lähtikö se."""
        self.ohita(eid)
        # Jonoon lisätty ei ala heti: vain virhe otetaan talteen.
        alkaa = tiedot.get("enqueue") not in ("next", "add")
        y = {"entiteetti": eid, "tila": "kesken" if alkaa else "jonossa", "syy": None, "soitin": None, "aika": time.time()}
        self.yritykset.append(y)
        t = self._taustalle(self._aja(y, str(tiedot.get("media_content_id") or tiedot.get("media_id") or ""), aja, valmis, alkaa, uusi), "klevra_soitto")
        if not t.done():
            self._seurannat[eid] = (t, y)
            self._tehtavat.add(t)
            t.add_done_callback(lambda _t: self._valmis(eid, _t))
        return t

    def _valmis(self, eid, t):
        self._tehtavat.discard(t)
        if self._seurannat.get(eid, (None,))[0] is t:
            del self._seurannat[eid]

    def ohita(self, eid):
        """Uusi komento samaan soittimeen: vanhan soiton loppuminen ei ole enää vika. Itse palvelukutsua ei keskeytetä."""
        vanha = self._seurannat.pop(eid, None)
        if vanha is not None:
            vanha[1]["ohitettu"] = True
            if vanha[1].get("heraa") is not None:
                vanha[1]["heraa"].set()
            if vanha[1]["tila"] == "kesken":
                vanha[1]["tila"] = "keskeytyi"

    def _ma(self, eid):
        """Music Assistantin yhteys, jos soitin on sen. Muiden soittimien tilasta ei päätellä vikaa."""
        try:
            from homeassistant.helpers import entity_registry

            e = entity_registry.async_get(self.hass).entities.get(eid)
            if e is None or e.platform != musiikki.DOMAIN:
                return None
            m = self.hass.config_entries.async_get_entry(e.config_entry_id)
            return getattr(getattr(m, "runtime_data", None), "mass", None)
        except Exception:  # noqa: BLE001 — ilman yhteyttä vain palvelun oma virhe luokitellaan
            return None

    async def vapauta(self, eid, tiedot):
        """Ota kaiutin Spotify Connectilta ennen omaa soittoa. Muuten Connect pysäyttää kaiuttimen vasta, kun tili siirtyy uuteen soittoon,
        ja Music Assistant ajaa pysäytyksen uuden soiton alettua (todettu 2.11.2:lla). Jonon valinta lähteeksi ei käynnistä mitään."""
        from .suojatut import olio

        if tiedot.get("enqueue") in ("next", "add") or not puhelin_soittaa(self.hass, eid):
            return
        mass, suojatut = self._ma(eid), olio(self.hass)
        if mass is None or (suojatut is not None and suojatut.estetty(eid, "play_media")):
            return
        from homeassistant.helpers import entity_registry

        tunnus = entity_registry.async_get(self.hass).entities[eid].unique_id
        await _kysy(mass, "players/cmd/select_source", player_id=tunnus, source=tunnus)

    async def _spotifysta(self, mass, uri):
        if uri.startswith("spotify:"):
            return True
        x = await _kysy(mass, "music/item_by_uri", uri=uri) if mass is not None and uri else None
        kohteet = x.get("provider_mappings") if isinstance(x, dict) else None
        return any(isinstance(k, dict) and k.get("provider_domain") == "spotify" for k in kohteet) if isinstance(kohteet, list) and kohteet else None

    async def _syy(self, y, mass, uri, virhe=None):
        koodi, teksti, kesti = virheen_koodi(virhe), str(virhe or ""), time.time() - y["aika"]
        # Music Assistantin ulkopuolinen soitin: tekstistä tai koodista ei päätellä.
        if mass is None:
            return TUNTEMATON
        spotifysta = await self._spotifysta(mass, uri)
        syy = luokittele(koodi, teksti, spotifysta, await _lahde(mass), kesti)
        if syy in (TUNTEMATON, MOOTTORI) and spotifysta is not False:
            syy, teksti = await self._lokista(y["aika"], lokin_loyto) or (syy, "")
        if syy == VARATTU:
            y["soitin"] = varaaja(teksti)
            # Sama lause tulee myös, kun tili soi Music Assistantin ulkopuolella: silloin mitään ei voi pysäyttää sieltä.
            if koodi != 29 and y["soitin"] not in self._soittimien_nimet(mass):
                return MUUALLA
        return syy

    async def _loydetty(self, y, mass):
        """Syy lokista, kun palvelu ei antanut virhettä."""
        syy, teksti = await self._lokista(y["aika"], lokin_loyto) or (None, "")
        if syy == VARATTU:
            y["soitin"] = varaaja(teksti)
            if y["soitin"] not in self._soittimien_nimet(mass):
                return MUUALLA
        return syy

    @staticmethod
    def _soittimien_nimet(mass):
        try:
            return {str(p.name) for p in mass.players}
        except Exception:  # noqa: BLE001 — ilman luetteloa nimeä ei tunnisteta
            return set()

    async def _lokista(self, alku, lue=lokin_syy):
        """Music Assistantin sovelluksen loki Supervisorilta. Sisältöä ei tallenneta eikä välitetä."""
        if "hassio" not in self.hass.data and "hassio" not in self.hass.config.components:
            return None
        try:
            from homeassistant.util import dt as dt_util

            from .spotify import _supervisor

            istunto, osoite, otsakkeet = _supervisor(self.hass)
            for kerta in range(2):                       # rivi voi tulla Supervisorille pienellä viiveellä
                if kerta:
                    await asyncio.sleep(LOKI_UUSINTA_S)
                async with asyncio.timeout(HAKU_S):
                    async with istunto.get(f"{osoite}/addons/{musiikki.MA_SLUG}/logs", headers={**otsakkeet, "Accept": "text/plain"}) as r:
                        loki = (await r.content.read(LOKI_TAVUJA)).decode("utf-8", "replace") if r.status == 200 else ""
                syy = lue(loki, alku, dt_util.DEFAULT_TIME_ZONE)
                if syy:
                    return syy
        except Exception as e:  # noqa: BLE001 — virheessä voi olla osoite: vain laji
            _LOGGER.debug("Klevra-soitto: Music Assistantin lokia ei saatu (%s)", type(e).__name__)
        return None

    async def _siirtyma(self, y, merkitse):
        """Soitto alkoi. Odota sen loppua ja kerro, jos Spotify-sovellus vei sen: Music Assistant pysäyttää silloin jonon ilman virhettä."""
        from homeassistant.core import callback
        from homeassistant.helpers.event import async_track_state_change_event

        eid, heraa = y["entiteetti"], asyncio.Event()
        y["heraa"] = heraa

        def soi():
            # Sama kaiutin voi jatkaa suoraan puhelimen ohjaamana: tila pysyy, mutta lähde vaihtuu.
            return self._tilassa(eid) == "playing" and not puhelin_soittaa(self.hass, eid)

        @callback
        def muuttui(_tapahtuma):
            if not soi():
                heraa.set()

        lopeta = async_track_state_change_event(self.hass, [eid], muuttui)
        try:
            loppu = asyncio.get_running_loop().time() + SOITTO_S
            while not y.get("ohitettu") and (jaljella := loppu - asyncio.get_running_loop().time()) > 0:
                heraa.clear()
                if soi():
                    await asyncio.wait([asyncio.ensure_future(heraa.wait())], timeout=jaljella)
                if y.get("ohitettu"):
                    return
                hetki = time.time()
                syy = await self._lokista(hetki - SIIRTYMA_S, lokin_siirtyma)
                if syy:
                    y["aika"] = hetki
                    return merkitse("siirtyi" if syy == SIIRTYI else "tauolla", syy)
                # Kappaleen vaihto tai tavallinen loppu.
                if not soi():
                    return
        finally:
            lopeta()

    def _tilassa(self, eid):
        st = self.hass.states.get(eid)
        return getattr(st, "state", None)

    def _toinen_soi(self, eid):
        """Soiko Spotify toisessa soittimessa? Joku on voinut aloittaa sen tämän pyynnön jälkeen: sitä ei viedä."""
        return any(st.entity_id != eid and st.state == "playing" and str(st.attributes.get("media_content_id") or "").startswith(("spotify", "library")) for st in self.hass.states.async_all("media_player"))

    async def _yrita_uudelleen(self, y, uusi):
        """Soitto hyväksyttiin, mutta kaiutin on hiljaa: Spotifyn istunto oli vapautumassa tai kaiutin heräämässä. (lähtikö uusi, tila, syy)."""
        eid = y["entiteetti"]
        if syy := await self._lokista(y["aika"], lokin_siirtyma):
            return False, "siirtyi" if syy == SIIRTYI else "tauolla", syy
        syy = await self._lokista(y["aika"])
        if syy in (KIRJAUTUMINEN, VANHENTUNUT, OIKEUS, TYHJA):        # uusi yritys ei auta
            return False, "virhe", syy
        # 🔴 Lokin luku kesti: tila tarkistetaan viimeisenä.
        if y.get("ohitettu") or self._tilassa(eid) in ("playing", "paused", "buffering", "unavailable", None) or y.get("soi_kerran") or puhelin_soittaa(self.hass, eid) or self._toinen_soi(eid):
            return False, None, None
        try:
            lahti = await uusi()
        except Exception as e:  # noqa: BLE001 — ensimmäisen yrityksen syy kerrotaan
            _LOGGER.info("Klevra: uusi soittoyritys ei onnistunut (%s)", type(e).__name__)
            return False, None, None
        if lahti:
            _LOGGER.info("Klevra: soitto ei alkanut, yritettiin kerran uudelleen")
        return lahti, None, None

    async def _aja(self, y, uri, aja, valmis, alkaa, uusi=None):
        eid = y["entiteetti"]

        def merkitse(tila, syy=None):
            if syy not in (VARATTU, MUUALLA):
                y["soitin"] = None
            if y.get("ohitettu") or (y["tila"], y["syy"]) == (tila, syy):
                return
            y["tila"], y["syy"] = tila, syy
            if syy:
                _LOGGER.warning("Klevra: soitto ei onnistunut tai loppui (%s)", syy)
            try:
                valmis(eid)
            except Exception as e:  # noqa: BLE001 — tieto lähtee viimeistään seuraavassa havainnossa
                _LOGGER.debug("Klevra-soitto: tulos ei lähtenyt heti (%s)", type(e).__name__)

        mass = self._ma(eid)
        lopeta = self._kuuntele_alku(y) if uusi is not None else None
        palvelu = self._taustalle(aja(y), "klevra_soittopalvelu")
        try:
            loppu = asyncio.get_running_loop().time() + SEURANTA_S
            jaljella = lambda: loppu - asyncio.get_running_loop().time()  # noqa: E731
            await asyncio.wait([palvelu], timeout=SEURANTA_S)
            if not palvelu.done():
                # Music Assistant yrittää yhä: syy nyt, ja se tarkentuu, jos palvelu vastaa myöhemmin.
                if alkaa and mass is not None:
                    merkitse("virhe", await self._syy(y, mass, uri))
                await asyncio.wait([palvelu], timeout=PALVELU_S)
                if not palvelu.done():                # vanha Home Assistantin asiakas ei vastaa lainkaan tuntemattomaan virhekoodiin
                    return palvelu.cancel()
                loppu = asyncio.get_running_loop().time() + VALI_S * 4
            if palvelu.cancelled():                   # Home Assistant latasi Music Assistantin integraation uudelleen kesken kutsun
                return merkitse("virhe", await self._syy(y, mass, uri) if mass is not None else TUNTEMATON)
            virhe = palvelu.exception()
            if virhe is not None:
                if getattr(virhe, "klevra_ohita", False):
                    if y in self.yritykset:
                        self.yritykset.remove(y)
                    y["poistettu"] = True
                    return
                if self._tilassa(eid) in (None, "unavailable"):
                    return merkitse("virhe", SOITIN)
                return merkitse("virhe", await self._syy(y, mass, uri, virhe))
            uusinta = asyncio.get_running_loop().time() + UUSINTA_S if uusi is not None and alkaa and mass is not None else None
            if self._tilassa(eid) in (None, "unavailable"):      # Home Assistant ohittaa tällaisen soittimen ilman virhettä
                odotus = asyncio.get_running_loop().time() + HERAA_S
                while uusinta and not y.get("ohitettu") and self._tilassa(eid) == "unavailable" and asyncio.get_running_loop().time() < odotus:
                    await asyncio.sleep(VALI_S)
                if not uusinta or self._tilassa(eid) in (None, "unavailable"):
                    return merkitse("virhe", SOITIN)
                uusinta = 0                                      # heräsi: komento ei mennyt sille asti
            if mass is None or not alkaa:
                return merkitse("lahetetty")
            soi, hiljaa = False, 0
            while not y.get("ohitettu"):
                tila = self._tilassa(eid)
                hiljaa = hiljaa + 1 if tila in ("idle", "off") else 0
                if tila == "playing" and not puhelin_soittaa(self.hass, eid):
                    soi = True
                    merkitse("soi")
                elif soi and hiljaa >= HILJAA:
                    # Alkoi mutta loppui heti: esim. Spotify otettiin käyttöön muualla. Se näkyy vain Music Assistantin lokissa.
                    if syy := await self._lokista(y["aika"], lokin_siirtyma):
                        return merkitse("siirtyi" if syy == SIIRTYI else "tauolla", syy)
                    return merkitse("virhe", await self._lokista(y["aika"]) or TUNTEMATON)
                elif not soi and uusinta is not None and asyncio.get_running_loop().time() >= uusinta and tila != "buffering":
                    uusinta = None                               # 🔴 vain kerran
                    lahti, tila_, syy = await self._yrita_uudelleen(y, uusi)
                    if tila_:
                        return merkitse(tila_, syy)
                    if lahti:
                        loppu = asyncio.get_running_loop().time() + UUSINNAN_ALKU_S
                if jaljella() <= 0:
                    break
                await asyncio.sleep(min(VALI_S, max(0.01, jaljella())))
            if not soi:
                if y.get("ohitettu"):
                    return
                if syy := await self._lokista(y["aika"], lokin_siirtyma):
                    return merkitse("siirtyi" if syy == SIIRTYI else "tauolla", syy)
                return merkitse("virhe", await self._loydetty(y, mass) or SOITIN)
            if not y.get("ohitettu") and await self._spotifysta(mass, uri) is not False:
                await self._siirtyma(y, merkitse)
        except asyncio.CancelledError:
            palvelu.cancel()
            raise
        except Exception as e:  # noqa: BLE001 — seuranta ei saa kaataa mitään
            _LOGGER.warning("Klevra-soitto: seuranta päättyi (%s)", type(e).__name__)
            merkitse("virhe", TUNTEMATON)
        finally:
            if lopeta is not None:
                lopeta()

    def _kuuntele_alku(self, y):
        """Alkoiko soitto jo palvelukutsun aikana? Jos se sen jälkeen pysäytettiin kaiuttimesta, sitä ei aloiteta uudelleen."""
        from homeassistant.core import callback
        from homeassistant.helpers.event import async_track_state_change_event

        @callback
        def muuttui(t):
            vanha, nyt = t.data.get("old_state"), t.data.get("new_state")
            if nyt is not None and nyt.state == "playing" and (vanha is None or vanha.state != "playing"):
                y["soi_kerran"] = True
        return async_track_state_change_event(self.hass, [y["entiteetti"]], muuttui)

    def kuvaus(self):
        """Yritykset uusin ensin. Ikä sekunteina: kodin kello voi olla väärässä."""
        rivit = [(y, soiton_tila(y)) for y in reversed(self.yritykset)]
        return [{"entiteetti": y["entiteetti"], **t} for y, t in rivit if t]

    async def pysayta(self):
        tehtavat = list(self._tehtavat)
        for t in tehtavat:
            t.cancel()
        await asyncio.gather(*tehtavat, return_exceptions=True)


def hae(hass) -> Soittosyy:
    if AVAIN not in hass.data:
        hass.data[AVAIN] = Soittosyy(hass)
    return hass.data[AVAIN]


async def pysayta(hass):
    s = hass.data.pop(AVAIN, None)
    if s is not None:
        await s.pysayta()


async def spotify_lahde(hass) -> dict:
    """Spotify-lähteen tila integraation omalla yhteydellä: musiikki.tila."""
    m = musiikki._merkinta(hass)
    mass = getattr(getattr(m, "runtime_data", None), "mass", None) if musiikki._ma_tiedot(m)[0] else None
    return await _lahde(mass)


async def kunto(hass, tiedot, c=None) -> dict:
    """`musiikki_kunto`, vain luku. Moottori luetaan vain, kun omistaja on juuri vahvistanut pyynnön."""
    s = hae(hass)
    m = musiikki._merkinta(hass)
    ladattu = musiikki._ma_tiedot(m)[0]
    mass = getattr(getattr(m, "runtime_data", None), "mass", None) if ladattu else None
    versio = getattr(getattr(mass, "server_info", None), "server_version", None)
    lahde = await _lahde(mass)
    moottori = {"tila": "vahvistus_tarvitaan"}
    if tiedot.get("vahvistettu") is True:
        from . import kauppa, spotify

        try:
            moottori = moottorin_kuvaus(await spotify.hae(hass).diagnostiikka(tiedot, c))
        except (kauppa.KauppaVirhe, spotify.SpotifyVirhe) as e:
            moottori = {"tila": "ei_tiedossa", "syy": str(e)}
    soitot = s.kuvaus()
    viimeisin = next((x["syy"] for x in soitot if x["tila"] in ("soi", "virhe")), None)
    return {"musiikki_kunto": {
        "music_assistant": {"yhdistetty": bool(ladattu), "versio": versio if isinstance(versio, str) and re.fullmatch(r"[0-9A-Za-z.+-]{1,40}", versio) else None},
        "spotify": lahde, "moottori": moottori, "soitot": soitot,
        # Vanha kirjautumisvirhe ei ole enää vika, kun lähde on taas kunnossa.
        "korjaus": korjaus(lahde["syy"]) or korjaus(viimeisin if viimeisin == MOOTTORI or lahde["tila"] != "kunnossa" else None)}}
