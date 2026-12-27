"""🎵 SPOTIFY SOI VAIN YHDESSÄ HUONEESSA KERRALLAAN (Niko 27.12.2026: «En saa soimaan kuin yhden biisin vaikka valitsen listalta»).

Music Assistant 2.11 soittaa Spotifyn yhtenä reaaliaikaisena virtana. Kun se on toisen soittimen jonolla, uusi soitto hylätään heti
(ProviderStreamHeldError, koodi 29) ja vanha musiikki jatkaa. Ennen palvelu lähti odottamatta, joten virhe jäi Home Assistantin lokiin.

Kaksi korjausta (todettu Home Assistant 2026.12.3:n ja Music Assistant 2.11.2:n läpi):
  1. Ryhmän jäsenelle tullut soitto menee ryhmän johtajalle.
  2. Virhe 29: virtaa pitävä jono pysäytetään ja soitto yritetään kerran uudelleen. Tulos kertoo, mistä musiikki siirtyi.
🔴 Pysäytetään JONO (player_queues/stop), ei soitinta: soittimen pysäytys ei vapauttanut virtaa, kun soitin oli liitetty toisen ryhmään.
🔴 Pysäytys vain, kun kaikki pitävät: koodi on 29, pyyntö on käyttäjältä ja enintään JUURI_S vanha, mikään uudempi soitinkomento ei ole ehtinyt väliin,
   ei palohälytystä eikä kuulutusta, ja pitäjä tunnistetaan yksiselitteisesti jaetuksi soittimeksi, joka soittaa samaa lähdettä.
`siirra` vie soivan musiikin huoneesta toiseen (Niko 27.12.2026 klo 14.24, music_assistant.transfer_queue).
Home Assistantin asiakas ei välitä virheen tietokenttiä, joten pitäjä luetaan virheen lauseesta. Music Assistantin tekstejä ei lähetetä eikä kirjata.
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
from collections import deque

_LOGGER = logging.getLogger(__name__)

AVAIN = "klevra_soittovuoro"
MA = "music_assistant"
SIIRTO = "music_assistant.transfer_queue"
VARATTU = 29                 # ProviderStreamHeldError
ODOTUS_S = 10                # näin kauan vastausta odotetaan ennen kuin palvelimelle kerrotaan «kesken»
KATTO_S = 60                 # vanha asiakas ei tunne koodia 29 eikä vastaa koskaan
JUURI_S = 15                 # vanhempi pyyntö ei pysäytä toista huonetta
KUULUTUS_S = 60              # kuulutuksen palvelukutsusta
MUISTI_S = 120
TULOKSIA = 5
_LAUSE = re.compile(r"^(.{1,100}?) is already playing on (.{1,200}?)(?:\. Stop playback there first\.?)?$", re.S)


def virheen_koodi(e):
    """Music Assistantin virhekoodi Home Assistantin virheestä, tai None."""
    for x in (e, getattr(e, "__cause__", None)):
        k = getattr(x, "error_code", None)
        if isinstance(k, int) and not isinstance(k, bool):
            return k
    return None


def pitavan_jono(mass, teksti, kohde):
    """Jonon tunnus, joka pitää kohteen tarvitsemaa Spotify-virtaa, tai None. `kohde` = oman soittimen jono.

    Sama nimi kahdella jonolla, muu lähde tai toinen tili → None: väärää huonetta ei pysäytetä."""
    m = _LAUSE.match(str(teksti or "").strip())
    if not m:
        return None
    lahde, nimi = m[1], m[2]
    jonot = [q for q in mass.player_queues if q.display_name == nimi]
    if len(jonot) != 1 or jonot[0].queue_id == kohde:
        return None
    q = jonot[0]
    tiedot = getattr(q.current_item, "streamdetails", None)
    palvelu = next((p for p in mass.providers if tiedot is not None and p.instance_id == tiedot.provider), None)
    if palvelu is None or palvelu.domain != "spotify" or palvelu.name != lahde:
        return None
    s = next((p for p in mass.players if p.player_id == q.queue_id), None)
    if s is None or s.name != nimi:      # jonon tunnus ei ole varmasti tämän soittimen
        return None
    # Soitin soi muusta lähteestä (televisio, puhelimen Spotify): jono on vain jäänne.
    vieras = s.active_source not in (None, q.queue_id) and not s.synced_to and not s.active_group
    return None if vieras and str(getattr(s.playback_state, "value", s.playback_state)) == "playing" else q.queue_id


def on_kuulutus(domain, palvelu, data):
    """Onko palvelukutsu kuulutus? Music Assistant ei kerro käynnissä olevaa kuulutusta soittimen tilassa (kokeiltu 2.11.2:lla), joten
    kuulutus tunnistetaan Home Assistantin kutsusta. Music Assistantin omasta näkymästä aloitettua kuulutusta ei huomata."""
    d = data if isinstance(data, dict) else {}
    if (domain, palvelu) == ("media_player", "play_media"):
        media = d.get("media") if isinstance(d.get("media"), dict) else d
        return bool(d.get("announce")) or str(media.get("media_content_id") or "").startswith("media-source://tts")
    return (domain == "tts" and palvelu != "clear_cache") or (domain, palvelu) in ((MA, "play_announcement"), ("assist_satellite", "announce"))


class Soittovuoro:
    def __init__(self, hass):
        from homeassistant.core import callback

        self.hass = hass
        self.tulokset = deque(maxlen=TULOKSIA)
        self._n = 0                  # kasvaa jokaisesta soittimen komennosta
        self._oma = None             # oma soitto ei ole itseään uudempi
        self._kuulutus = -1e9

        @callback
        def kuuntele(tapahtuma):
            d = tapahtuma.data
            domain, palvelu, tiedot = d.get("domain"), d.get("service"), d.get("service_data") or {}
            if on_kuulutus(domain, palvelu, tiedot):
                self._kuulutus = time.monotonic()
            elif domain in ("media_player", MA) and not str(palvelu).startswith(("volume_", "get_", "search", "browse")):
                if (tiedot.get("entity_id"), tiedot.get("media_content_id")) != self._oma:
                    self._n += 1

        self._lopeta = hass.bus.async_listen("call_service", kuuntele)

    def lopeta(self):
        self._lopeta()

    # ── Soittimet ──
    def _rekisteri(self):
        from homeassistant.helpers import entity_registry

        return entity_registry.async_get(self.hass).entities

    def merkinta(self, eid):
        """Music Assistantin soittimen rekisteririvi, tai None."""
        e = self._rekisteri().get(eid)
        return e if e is not None and e.platform == MA and e.domain == "media_player" else None

    def mass(self, eid):
        e = self.merkinta(eid)
        m = self.hass.config_entries.async_get_entry(e.config_entry_id) if e is not None else None
        return getattr(getattr(m, "runtime_data", None), "mass", None)

    def _ryhma(self, eid):
        st = self.hass.states.get(eid)
        ryhma = st.attributes.get("group_members") if st is not None else None
        return list(ryhma) if isinstance(ryhma, (list, tuple)) else []

    def johtaja(self, eid, jaettu):
        """Ryhmän jäsenen johtaja (ryhmän ensimmäinen). Muuten soitin itse."""
        ryhma = self._ryhma(eid)
        eka = ryhma[0] if len(ryhma) > 1 and eid in ryhma else None
        return eka if eka and eka != eid and self.merkinta(eka) is not None and jaettu(eka) else eid

    # ── Esteet ──
    def _palo(self):
        try:
            pt = self.hass.data.get("klevra_paloturva")
            return pt is not None and bool(pt.p.aktiivinen)
        except Exception:  # noqa: BLE001 — tila epäselvä: mitään ei pysäytetä
            return True

    def _kuuluttaa(self):
        return time.monotonic() - self._kuulutus < KUULUTUS_S

    def _este(self, jono, jaettu):
        """Pitäjän soitin (entity_id), jos sen saa pysäyttää, muuten None."""
        if self._palo() or self._kuuluttaa():
            return None
        eid = next((e.entity_id for e in self._rekisteri().values() if e.platform == MA and e.domain == "media_player" and e.unique_id == jono), None)
        return eid if eid is not None and jaettu(eid) and self._suojattu(eid) is None else None

    # ── Soitto ja siirto ──
    def _alku(self, eid, kohde, tunnus, media=None):
        """Uusi tulos ja sen järjestysnumero."""
        t = {"komento": tunnus, "entiteetti": eid, "kohde": kohde, "tila": "kesken", "koodi": None, "syy": None, "siirretty_pois": None, "_aika": time.monotonic()}
        self.tulokset.append(t)
        self._oma = (kohde, media)
        self._n += 1
        return t, self._n

    async def _odota(self, t, n, tyo, ilmoita):
        """Vastausta odotetaan rajallisesti: ODOTUS_S:n jälkeen palvelin saa väliaikatiedon, KATTO_S:n jälkeen lopetetaan."""
        tyo = asyncio.ensure_future(tyo)
        try:
            if not (await asyncio.wait({tyo}, timeout=ODOTUS_S))[0]:
                ilmoita()
            await asyncio.wait_for(tyo, KATTO_S - ODOTUS_S)
            t["tila"] = "ok"
        except BaseException as e:
            tyo.cancel()
            t["tila"], t["koodi"] = "virhe", virheen_koodi(e)
            raise
        finally:
            if self._n == n:
                self._oma = None
            ilmoita()
        return t

    async def soita(self, eid, tiedot, laheta, jaettu, ika_s=None, tunnus=None, ilmoita=lambda: None):
        """Soita ja odota vastausta. `laheta(tiedot)` ajaa palvelun loppuun. Palauttaa tuloksen; soiton oma virhe heitetään.

        `ika_s` = kuinka vanha käyttäjän pyyntö on palvelimen mukaan. Puuttuu → toista huonetta ei pysäytetä."""
        kohde = self.johtaja(eid, jaettu)
        tiedot = {**tiedot, "entity_id": kohde}
        t, n = self._alku(eid, kohde, tunnus, tiedot.get("media_content_id"))

        def tuore():
            return isinstance(ika_s, (int, float)) and not isinstance(ika_s, bool) and 0 <= ika_s + time.monotonic() - t["_aika"] <= JUURI_S and self._n == n

        async def aja():
            try:
                await laheta(tiedot)
            except Exception as e:
                eka = await self._vapauta(kohde, e, jaettu) if virheen_koodi(e) == VARATTU and tiedot.get("enqueue") not in ("next", "add") and tuore() else None
                if eka is None:
                    raise
                # Pitäjä voi olla jo samassa ryhmässä: se soi yhä, joten mistään ei siirrytty pois
                t["siirretty_pois"] = eka if eka not in self._ryhma(kohde) else None
                if self._n != n or self._palo() or self._kuuluttaa():     # pysäytyksen aikana tuli uudempi komento, hälytys tai kuulutus
                    raise
                await laheta(tiedot)         # 🔴 vain kerran

        return await self._odota(t, n, aja(), ilmoita)

    async def siirra(self, eid, tiedot, laheta, jaettu, ika_s=None, tunnus=None, ilmoita=lambda: None):
        """Soiva musiikki toiseen huoneeseen: koko jono siirtyy soittimelta `source_player` soittimelle `eid`. Palauttaa tuloksen.

        Vanhentunut pyyntö (yhteyskatkon jälkeen) ei siirrä musiikkia, eikä siirto katkaise kuulutusta."""
        lahde = str(tiedot.get("source_player") or "")
        kelpaa = set(tiedot) - {"entity_id"} == {"source_player", "auto_play"} and tiedot["auto_play"] is True
        kelpaa = kelpaa and all(self.merkinta(x) is not None and jaettu(x) for x in (eid, lahde))
        a, b = self.merkinta(eid), self.merkinta(lahde)
        kohde = self.johtaja(eid, jaettu) if kelpaa else eid
        lahde = self.johtaja(lahde, jaettu) if kelpaa else lahde
        syy = ("siirto_ei_kelpaa" if not kelpaa or a.config_entry_id != b.config_entry_id else "sama_ryhma" if kohde == lahde
               else "palohalytys" if self._palo() else "kuulutus_kesken" if self._kuuluttaa()
               else "pyynto_vanhentunut" if isinstance(ika_s, (int, float)) and ika_s > JUURI_S else self._suojattu(lahde))
        t, n = self._alku(eid, kohde, tunnus)
        if syy:
            t["tila"], t["syy"] = "virhe", syy
            ilmoita()
            return t

        async def aja():
            await laheta({"entity_id": kohde, "source_player": lahde, "auto_play": True})
            t["siirretty_pois"] = lahde

        return await self._odota(t, n, aja(), ilmoita)

    def _suojattu(self, eid):
        from .suojatut import olio

        o = olio(self.hass)
        return "laite_suojattu" if o is not None and o.estetty(eid, "media_stop") else None

    async def _vapauta(self, kohde, virhe, jaettu):
        """Pysäytä virtaa pitävä jono. Palauttaa sen soittimen, tai None = mitään ei pysäytetty."""
        try:
            mass, kohde_id = self.mass(kohde), self.merkinta(kohde).unique_id
            jono = pitavan_jono(mass, virhe, kohde_id)
            eid = self._este(jono, jaettu) if jono else None
            if eid is None:
                return None
            async with asyncio.timeout(ODOTUS_S):
                await mass.send_command("player_queues/stop", queue_id=jono)
            _LOGGER.info("Klevra: Spotify siirtyi soittimesta %s soittimeen %s", eid, kohde)
            return eid
        except Exception as e:  # noqa: BLE001 — alkuperäinen virhe kerrotaan
            _LOGGER.warning("Klevra: Spotifyn siirto toiseen soittimeen ei onnistunut (%s)", type(e).__name__)
            return None

    def kuvaus(self):
        """Viimeisimmät tulokset palvelimelle, uusin ensin. Ikä sekunteina: kodin kello voi olla väärässä."""
        nyt = time.monotonic()
        return [{**{k: v for k, v in t.items() if k != "_aika"}, "ika_s": int(nyt - t["_aika"])} for t in reversed(self.tulokset) if nyt - t["_aika"] < MUISTI_S]


def hae(hass) -> Soittovuoro:
    if AVAIN not in hass.data:
        hass.data[AVAIN] = Soittovuoro(hass)
    return hass.data[AVAIN]
