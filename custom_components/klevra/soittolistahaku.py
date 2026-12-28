"""🎵 «HAE UUDET SPOTIFYSTA» (Niko 28.12.2026 klo 12.33). Sopimus: docs/SPOTIFY-LIITOS.md, luku 11.

Music Assistant hakee soittolistat Spotifysta itse 12 tunnin välein. `musiikki_synkkaa` käynnistää saman haun heti (`music/sync`), vain Spotify-lähteille
ja vain soittolistoille. Komento vaatii hallinnoijan oikeudet (LIBRARY_MANAGE), joita Home Assistantin integraatiolla ei ole: siksi samat rajat kuin
Spotifyn liitoksella (spotify.py): kytkin, omistajan juuri antama vahvistus ja yhteys kiinni heti, kun haku on valmis.

🔴 Enintään kerran VALI_S:ssa, myös uudelleenkäynnistyksen yli. Spotifyyn ei kirjoiteta mitään.
🔴 `viimeksi` on viimeisin tällä toiminnolla onnistunut haku. Music Assistantin omien hakujen aikaa integraation tunnus ei näe.
"""
from __future__ import annotations

import asyncio
import logging
import time

from . import kauppa, musiikki

_LOGGER = logging.getLogger(__name__)

VALI_S = 300                # hakujen väli: Spotify rajoittaa pyyntöjä
KESTO_S = 180               # näin kauan tulosta seurataan. Haku jatkuu Music Assistantissa, vaikka seuranta loppuu.
KYSELY_S = 2
VARASTO = "klevra.soittolistahaku"
_KESKEN = ("pending", "running")
_VALMIS = ("success", "partial_success")


def tehtava(lahde: str) -> str:
    """Music Assistantin tehtävän tunnus: controllers/music/controller.py `_get_sync_task_id`."""
    return f"music_sync_{lahde}_playlist"


class Soittolistahaku:
    """Yksi haku kerrallaan. `s` on spotify.Spotify, jonka kytkin, vahvistus ja lukko ovat käytössä."""

    def __init__(self, s):
        self._s = s
        self.tila, self.syy = "ei_tiedossa", None
        self._muisti = self._varasto = self._tyo = self._yhteys = None

    @property
    def kesken(self):
        return self._tyo is not None and not self._tyo.done()

    async def _lataa(self):
        if self._muisti is not None:
            return
        from homeassistant.helpers.storage import Store

        varasto = Store(self._s.hass, 1, VARASTO)
        try:
            luettu = await varasto.async_load()
        except Exception as e:  # noqa: BLE001 — rikkinäinen tiedosto ei estä hakua
            _LOGGER.warning("Klevra-soittolistat: edellistä hakua ei voitu lukea (%s)", type(e).__name__)
            luettu = None
        if self._muisti is None:           # toinen pyyntö ehti lukea sen odotuksen aikana
            self._varasto = varasto
            self._muisti = {k: v for k, v in (luettu if isinstance(luettu, dict) else {}).items()
                            if k in ("alku", "viimeksi") and isinstance(v, (int, float)) and not isinstance(v, bool)}

    async def _kirjaa(self, **arvot):
        self._muisti.update(arvot)
        try:
            await self._varasto.async_save(dict(self._muisti))
        except Exception as e:  # noqa: BLE001 — tieto pysyy muistissa
            _LOGGER.warning("Klevra-soittolistat: hakua ei voitu kirjata (%s)", type(e).__name__)

    def _odota(self) -> int:
        """Sekunteja seuraavaan hakuun. Tulevaisuudessa oleva alku (kello siirtyi) ei estä."""
        kulunut = time.time() - self._muisti.get("alku", 0)
        return max(1, int(VALI_S - kulunut)) if 0 <= kulunut < VALI_S else 0

    async def kuvaus(self) -> dict:
        await self._lataa()
        viimeksi = self._muisti.get("viimeksi")
        return {"tila": self.tila, "viimeksi": int(viimeksi) if viimeksi else None, "uudelleen_s": self._odota(), "syy": self.syy}

    async def synkkaa(self, tiedot, c=None) -> dict:
        s = self._s
        lupa = s._lupa()
        await self._lataa()
        await s._vahvistus("musiikki_synkkaa", tiedot)
        async with s._lukko:
            lupa()
            if self.kesken or self._odota():
                return {"aloitettu": False, "haku": await self.kuvaus()}
            from .spotify import MaYhteys, SpotifyVirhe

            ladattu, valmis, _ = musiikki._ma_tiedot(musiikki._merkinta(s.hass))
            if not ladattu or valmis is False:
                raise SpotifyVirhe("musiikki_ei_valmis")
            y = self._yhteys = await MaYhteys.avaa(s.hass, c or kauppa.asiakas(s.hass), lupa)
            try:
                lahteet = [tunnus for tunnus, tila in await s._lahteet(y) if tila == "kunnossa"]
                if not lahteet:
                    raise SpotifyVirhe("spotify_puuttuu")
                await self._kirjaa(alku=time.time())      # ennen komentoa: epäselvä vastaus ei anna lupaa uuteen heti
                rivit = await y.komento("music/sync", {"media_types": ["playlist"], "providers": lahteet})
                alkoi = {r.get("id") for r in rivit if isinstance(r, dict)} if isinstance(rivit, list) else set()
                seurattavat = [tehtava(x) for x in lahteet if tehtava(x) in alkoi]
                if not seurattavat:                       # omistaja on ottanut soittolistojen haun pois Music Assistantissa
                    raise SpotifyVirhe("soittolistahaku_pois")
            except BaseException:
                self._yhteys = None
                await y.sulje()
                raise
            self.tila, self.syy = "kaynnissa", None
            self._tyo = s._taustalle(self._seuraa(y, seurattavat), "klevra_soittolistahaku")
        return {"aloitettu": True, "haku": await self.kuvaus()}

    async def _seuraa(self, y, tehtavat):
        from .spotify import SpotifyVirhe

        syy = "ma_virhe"
        try:
            async with asyncio.timeout(KESTO_S):
                while True:
                    rivit = [await y.komento("tasks/get", {"task_id": t}) for t in tehtavat]
                    tilat = [r.get("status") if isinstance(r, dict) else None for r in rivit]
                    if not any(t in _KESKEN for t in tilat):
                        break
                    await asyncio.sleep(KYSELY_S)
            syy = None if all(t in _VALMIS for t in tilat) else "ma_virhe"
            if syy is None:
                await self._kirjaa(viimeksi=time.time())
        except TimeoutError:
            syy = "aikaraja"
        except asyncio.CancelledError:
            syy = "peruttu"
            raise
        except SpotifyVirhe as e:
            syy = "peruttu" if str(e) == "ei_kaytossa" else str(e)
        except Exception as e:  # noqa: BLE001 — viestissä voisi olla Music Assistantin arvoja: vain laji
            _LOGGER.warning("Klevra-soittolistat: haun seuranta keskeytyi (%s)", type(e).__name__)
        finally:
            self.tila, self.syy = ("virhe", syy) if syy else ("valmis", None)
            if self._yhteys is y:
                self._yhteys = None
            await y.sulje()

    async def pysayta(self):
        """Integraation purku: yhteys kiinni. Alkanut haku jatkuu Music Assistantissa."""
        if self.kesken:
            self._tyo.cancel()
            await asyncio.wait([self._tyo])
        y, self._yhteys = self._yhteys, None
        if y is not None:
            await y.sulje()


async def kuvaus(hass) -> dict | None:
    """`musiikki_soittolistat.haku`: None = hakua ei voi käynnistää tässä kodissa (kytkin pois)."""
    from . import spotify

    if hass.data.get(spotify.KYTKIN) is not True:
        return None
    return await spotify.hae(hass).haku.kuvaus()
