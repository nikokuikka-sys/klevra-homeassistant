"""🔊 «Soi yhdessä muiden kanssa» (Niko 27.12.2026 klo 17.07): Google Cast -laite samaan tahdistettuun ryhmään Klevran kaiuttimien kanssa.

Klevran kaiuttimet ovat Music Assistantin Sendspin-soittimia ja esimerkiksi tv-boksi Google Cast -soitin. Eri tekniikoiden soittimia ei voi
ryhmitellä, joten sama kappale ei soi molemmissa. Music Assistant 2.11 osaa ajaa Sendspiniä myös Cast-laitteessa, mutta se on kokeellinen ja
oletuksena pois. Laitteen kelpaavuus selviää vain kokeilemalla.

Koe on Music Assistantin oma kalibrointi-istunto yhdellä soittimella: se mykistää laitteen, käynnistää siinä Sendspin-sovelluksen, eikä koske
kenenkään jonoon. Kun laite ottaa vastaan viiveen säädön, sovellus on oikeasti yhteydessä. Istunto palauttaa mykistyksen ja äänenvoimakkuuden.

🔴 Vain käyttäjän napista ja vahvistuksella: laitteen kuva vaihtuu kokeen ajaksi, joten television katselu voi keskeytyä.
🔴 Epäonnistunut koe palauttaa entisen asetuksen. Kesken jäänyt koe (Home Assistant käynnistyi uudelleen) palautetaan seuraavalla luvulla.
🔴 Jos laite kieltäytyy, Music Assistant poistaa vaihtoehdon pysyvästi. Uusi yritys vaatisi soittimen poistamisen Music Assistantista, jolloin
   sen entiteetti vaihtuisi ja automaatiot rikkoutuisivat. Klevra ei tee sitä.
🔴 Palohälytys keskeyttää kokeen heti, koska koe mykistää laitteen.
"""
from __future__ import annotations

import asyncio
import logging
import re
import time

from .kaiuttimet import teksti

_LOGGER = logging.getLogger(__name__)

AVAIN = "klevra_yhdessa"
MA = "music_assistant"
CAST, SENDSPIN = "chromecast", "sendspin"
SENDSPIN_SOVELLUS = "938CBF87"     # MA providers/chromecast/constants.py: SENDSPIN_CAST_APP_ID
KOKEELLINEN, VIIVE = "sendspin_cast_experimental", "sendspin_static_delay"
VIIVE_MAX_MS = 5000                # MA providers/sendspin/constants.py: MAX_SENDSPIN_STATIC_DELAY
LUKU_RAJA_S = 6                    # palvelin odottaa koko vastausta 8 s
KOMENTO_RAJA_S = 10
MA_KAYNNISTYS_S = 30               # MA providers/chromecast/constants.py: APP_LAUNCH_TIMEOUT
#: 🔴 Alle MA:n rajan tarkoituksella. Sen täyttyessä MA poistaa vaihtoehdon pysyvästi, vaikka laite vain nukkui: pidempi odotus veisi uuden yrityksen.
#: Väli jää istunnon lopetukselle ja asetuksen palautukselle, jotka peruvat MA:n odotuksen (kokeiltu MA 2.11.2:lla).
KOE_RAJA_S = 20
KAYNNISTYS_VALI_S = 60             # Home Assistant käynnistyi kesken kokeen: Music Assistant voi vielä olla käynnistymässä
KAYNNISTYS_YRITYKSIA = 10
ISTUNTO_RAJA_S = 45                # start_session palaa vasta, kun laite on vastannut tai MA:n oma raja täyttyi
LOPETUS_RAJA_S = 4
VALI_S = 0.5

VIRHEET = {
    "vaara_pyynto": ("Pyyntöä ei voitu käyttää.", None),
    "vahvista": ("Vahvista ensin kokeilu.", None),
    "ma_puuttuu": ("Music Assistant ei ole käytössä.", "Liitä Music Assistant ensin."),
    "ma_ei_vastaa": ("Music Assistant ei vastaa.", "Odota hetki ja yritä uudelleen."),
    "ma_vanha": ("Music Assistant pitää päivittää.", "Yhteissoitto tarvitsee Music Assistantin version 2.11 tai uudemman."),
    "ei_loydy": ("Soitinta ei löydy Music Assistantista.", "Päivitä näkymä."),
    "ei_tue": ("Laite ei pysty soittamaan yhdessä muiden kanssa.", "Laite soi edelleen yksin kuten ennenkin."),
    "ei_vastannut": ("Laite ei vastannut ajoissa.", "Tarkista, että laitteessa on virta ja verkkoyhteys, ja yritä uudelleen."),
    "soi": ("Laite soi juuri nyt.", "Lopeta toisto ja yritä uudelleen."),
    "mykistetty": ("Laite on mykistetty tai sen äänenvoimakkuus on 0.", "Nosta äänenvoimakkuutta ja yritä uudelleen."),
    "kaynnissa": ("Kokeilu on jo käynnissä.", "Odota, että se valmistuu."),
    "palohalytys": ("Palohälytys on käynnissä.", "Yritä uudelleen, kun hälytys on ohi."),
    "ei_saadettavissa": ("Viivettä voi säätää vain, kun laite soi yhdessä muiden kanssa.", "Aloita yhteissoitto ja säädä sitten."),
    "epaonnistui": ("Kokeilu ei onnistunut.", "Yritä hetken päästä uudelleen."),
    "palautus_kesken": ("Entistä asetusta ei saatu vielä palautettua.", "Klevra yrittää uudelleen, kun avaat tämän sivun."),
}


class YhdessaVirhe(Exception):
    """Syykoodi hallinnalle. `tiedot`: valmis viesti ja ohje."""

    def __init__(self, koodi):
        super().__init__(koodi)
        viesti, ohje = VIRHEET[koodi]
        self.tiedot = {"viesti": viesti, "ohje": ohje}


# ── Puhtaat funktiot ─────────────────────────────────────────────────────

def ulostulot(p):
    """(cast, sendspin) soittimen ulostulot tai None. Vain laitteen oma Sendspin, joka kulkee Castin päällä."""
    u = [o for o in p.get("output_protocols") or [] if isinstance(o, dict)]
    c = next((o for o in u if o.get("protocol_domain") == CAST), None)
    s = next((o for o in u if c and o.get("protocol_domain") == SENDSPIN and o.get("derived_from") == c.get("output_protocol_id")), None)
    return c, s


def on_cast(p):
    return p.get("type") == "player" and p.get("available") is not False and ulostulot(p)[0] is not None


def _uuid(x):
    x = re.sub(r"[^0-9a-f]", "", str(x or "").lower())
    return x if len(x) == 32 else None


def _mac(x):
    x = re.sub(r"[^0-9a-f]", "", str(x or "").lower())
    return x if len(x) == 12 and x not in ("0" * 12, "f" * 12) else None


def tunnisteet(p):
    """Laitteen varmat tunnisteet: {("uuid", …), ("mac", …)}. Nimestä ei päätellä."""
    i = (p.get("device_info") or {}).get("identifiers") or {}
    c, _ = ulostulot(p)
    return {(laji, arvo) for laji, arvo in (("uuid", _uuid(i.get("cast_uuid"))), ("uuid", _uuid((c or {}).get("output_protocol_id"))),
                                            ("mac", _mac(i.get("mac_address")))) if arvo}


def asetukset(arvot, sendspin_id):
    """Sendspin-ulostulon asetukset komennon config/players/get arvoista (get_entries ei kerro tallennettua viivettä): {paalla, kokeellinen, viive_ms}. `viive_ms` on None, kun viivettä ei voi säätää nyt."""
    alku, ulos = f"{sendspin_id}||protocol||", {"paalla": None, "kokeellinen": False, "viive_ms": None}
    for avain, r in (arvot or {}).items():
        if not isinstance(r, dict) or not avain.startswith(alku):
            continue
        nimi, arvo = avain[len(alku):], r.get("value")
        arvo = r.get("default_value") if arvo is None else arvo
        if nimi == "enabled":
            ulos["paalla"] = arvo is True
        elif nimi == KOKEELLINEN:
            ulos["kokeellinen"] = True
        elif nimi == VIIVE and isinstance(arvo, (int, float)) and not isinstance(arvo, bool):
            ulos["viive_ms"] = int(arvo)
    return ulos


class Yhdessa:
    def __init__(self, hass, varasto=None, kello=time.monotonic):
        self.hass, self._kello, self._varasto = hass, kello, varasto
        self._muisti = None                # {"kesken": {soitin: asetuksen avain}, "ei_tue": [soitin]}
        self._aloitus = None
        self.tyo, self._ajo = None, None   # {media_player, paalla, tila: kaynnissa|valmis|virhe, virhe}

    # ── Muisti ──

    async def _lue(self):
        if self._muisti is None:
            if self._varasto is None:
                from homeassistant.helpers.storage import Store

                self._varasto = Store(self.hass, 1, "klevra.yhdessa")
            d = await self._varasto.async_load()
            d = d if isinstance(d, dict) else {}
            self._muisti = {"kesken": {str(k): str(v) for k, v in (d.get("kesken") or {}).items()}, "ei_tue": [str(x) for x in d.get("ei_tue") or []]}
        return self._muisti

    async def _kirjaa(self, **m):
        self._muisti.update(m)
        await self._varasto.async_save(self._muisti)

    # ── Music Assistant ──

    def _mass(self):
        for e in self.hass.config_entries.async_entries(MA):
            m = getattr(getattr(e, "runtime_data", None), "mass", None)
            if m is not None:
                return m
        raise YhdessaVirhe("ma_puuttuu")

    async def _ma(self, komento, raja=KOMENTO_RAJA_S, **tiedot):
        """🔴 Virheen tekstiä ei kirjata: siinä on soittimen nimi."""
        mass = self._mass()
        try:
            async with asyncio.timeout(raja):
                return await mass.send_command(komento, **tiedot)
        except Exception as e:  # noqa: BLE001 — yhteys, aikaraja tai MA:n oma virhe
            koodi = getattr(e, "error_code", None)
            _LOGGER.info("Klevra: Music Assistant hylkäsi komennon %s (%s, %s)", komento, type(e).__name__, koodi)
            raise YhdessaVirhe("ma_vanha" if type(e).__name__ == "InvalidCommand" and komento.startswith("sendspin/") else "ma_ei_vastaa" if koodi is None or koodi == 0 else "epaonnistui") from None

    async def _soittimet(self):
        return [p for p in await self._ma("players/all") or [] if isinstance(p, dict) and p.get("player_id")]

    async def _soitin(self, pid):
        return next((p for p in await self._soittimet() if p["player_id"] == pid), None)

    async def _asetukset(self, p):
        s = ulostulot(p)[1]
        return asetukset((await self._ma("config/players/get", player_id=p["player_id"]) or {}).get("values"), s["output_protocol_id"]) if s else None

    # ── Home Assistant ──

    def _rekisteri(self):
        from homeassistant.helpers import entity_registry

        return entity_registry.async_get(self.hass)

    def _entiteetti(self, pid):
        return self._rekisteri().async_get_entity_id("media_player", MA, pid)

    def _pid(self, tiedot):
        e = self._rekisteri().async_get(str(tiedot.get("media_player") or ""))
        if e is None or e.platform != MA or e.domain != "media_player":
            raise YhdessaVirhe("ei_loydy")
        return e.unique_id

    def sama_laite(self, p):
        """Saman laitteen muut soitinrivit Home Assistantissa (esimerkiksi Google Cast -integraation oma). Vain laitteen tunnisteesta."""
        from homeassistant.helpers import device_registry

        from .laitetunnus import laitekentta

        haettu, dr, ulos = tunnisteet(p), device_registry.async_get(self.hass), []
        for e in self._rekisteri().entities.values():
            if e.domain != "media_player" or e.platform == MA or e.disabled_by:
                continue
            omat = {("uuid", _uuid(e.unique_id))} if e.platform == "cast" else set()
            d = dr.async_get(e.device_id) if e.device_id else None
            omat |= {("mac", _mac(arvo)) for laji, arvo in laitekentta(d, "connections") or () if laji == "mac"}
            if omat & haettu:
                ulos.append(e.entity_id)
        return sorted(ulos)

    def _kaytossa(self, eidt):
        """Onko laite päällä tai toistamassa muualla. Music Assistant ei näe laitteen muita sovelluksia. None = ei tiedetä."""
        tilat = [st.state for eid in eidt if (st := self.hass.states.get(eid)) is not None and st.state not in ("unavailable", "unknown")]
        return any(t in ("on", "playing", "paused", "buffering") for t in tilat) if tilat else None

    def _palo(self):
        try:
            pt = self.hass.data.get("klevra_paloturva")
            return pt is not None and bool(pt.p.aktiivinen)
        except Exception:  # noqa: BLE001 — tila epäselvä: laitetta ei mykistetä
            return True

    async def _sulje_sovellus(self, p):
        """Kokeen jälkeen laitteen ruudulle jäänyt Sendspin-sovellus kiinni. MA ei sulje sitä itse, ja ilman Cast-integraatiota sen sulkee laite.
        🔴 Ei palohälytyksen aikana: laitteessa voi soida jo hälytyksen kuulutus."""
        if self._palo():
            return
        for eid in self.sama_laite(p):
            st, e = self.hass.states.get(eid), self._rekisteri().async_get(eid)
            if e.platform != "cast" or st is None or st.attributes.get("app_id") != SENDSPIN_SOVELLUS:
                continue
            try:
                await self.hass.services.async_call("media_player", "turn_off", {"entity_id": eid}, blocking=True)
            except Exception as x:  # noqa: BLE001 — laite sulkee sovelluksen itse
                _LOGGER.info("Klevra: Sendspin-sovellusta ei saatu kiinni (%s)", type(x).__name__)

    # ── Toiminnot ──

    def _kesken(self):
        return self._ajo is not None and not self._ajo.done()

    async def tila(self, _tiedot=None):
        try:
            async with asyncio.timeout(LUKU_RAJA_S):
                return await self._tila()
        except TimeoutError:
            raise YhdessaVirhe("ma_ei_vastaa") from None

    async def _tila(self):
        muisti = await self._lue()
        if muisti["kesken"] and not self._kesken():
            await self._palauta_vanhat()
        kaikki = await self._soittimet()
        cast = [(p, eid) for p in kaikki if on_cast(p) and (eid := self._entiteetti(p["player_id"]))]
        a = await asyncio.gather(*(self._asetukset(p) for p, _ in cast))
        return {"soittimet": sorted((self._ulos(p, eid, x) for (p, eid), x in zip(cast, a)), key=lambda r: (r["nimi"].lower(), r["media_player"])),
                "tyo": dict(self.tyo) if self.tyo else None}

    def _ulos(self, p, eid, a):
        if a is None or a["paalla"] is None:
            tila = "ei_tue" if p["player_id"] in self._muisti["ei_tue"] else "ei_tarjolla"
        else:
            tila = "paalla" if a["paalla"] else "pois"
        muut = self.sama_laite(p)
        return {"media_player": eid, "nimi": teksti(p.get("name"), 60) or "Soitin", "tila": tila, "soi": p.get("playback_state") in ("playing", "paused"),
                "ryhmassa": bool(p.get("synced_to") or p.get("group_members")), "viive_ms": a["viive_ms"] if a and a["paalla"] else None, "kaytossa": self._kaytossa(muut), "sama_laite": muut}

    async def aseta(self, tiedot):
        """{media_player, paalla, vahvistettu} → {aloitettu}. Eteneminen: `tila().tyo`."""
        paalla = tiedot.get("paalla")
        if not isinstance(paalla, bool):
            raise YhdessaVirhe("vaara_pyynto")
        if paalla and tiedot.get("vahvistettu") is not True:
            raise YhdessaVirhe("vahvista")
        if self._kesken():
            raise YhdessaVirhe("kaynnissa")
        pid = self._pid(tiedot)
        self.tyo = {"media_player": tiedot["media_player"], "paalla": paalla, "tila": "kaynnissa", "virhe": None}
        self._ajo = self.hass.async_create_background_task(self._aja(pid, paalla), "klevra_yhdessa")
        return {"aloitettu": True}

    async def viive(self, tiedot):
        """{media_player, viive_ms} → {viive_ms} takaisin luettuna. Suurempi viive aikaistaa laitteen ääntä."""
        ms = tiedot.get("viive_ms")
        if not isinstance(ms, int) or isinstance(ms, bool) or not 0 <= ms <= VIIVE_MAX_MS:
            raise YhdessaVirhe("vaara_pyynto")
        p = await self._soitin(self._pid(tiedot))
        if p is None:
            raise YhdessaVirhe("ei_loydy")
        a = await self._asetukset(p)
        if a is None or not a["paalla"] or a["viive_ms"] is None:
            raise YhdessaVirhe("ei_saadettavissa")
        await self._ma("config/players/save", player_id=p["player_id"], values={f"{ulostulot(p)[1]['output_protocol_id']}||protocol||{VIIVE}": ms})
        return {"viive_ms": (await self._asetukset(p))["viive_ms"]}

    async def _aja(self, pid, paalla):
        koodi = None
        try:
            await self._lue()
            await (self._kytke(pid) if paalla else self._pois(pid))
        except YhdessaVirhe as e:
            koodi = str(e)
        except Exception as e:  # noqa: BLE001 — sovellus saa aina vastauksen
            _LOGGER.warning("Klevra: yhteissoiton kokeilu ei onnistunut (%s)", type(e).__name__)
            koodi = "epaonnistui"
        self.tyo = {**self.tyo, "tila": "virhe" if koodi else "valmis", "virhe": {"koodi": koodi, **YhdessaVirhe(koodi).tiedot} if koodi else None}

    async def _tallenna(self, pid, avain, paalla):
        await self._ma("config/players/save", player_id=pid, values={avain: paalla})

    async def _pois(self, pid):
        if self._palo():                          # asetuksen muutos voi katkaista laitteessa soivan kuulutuksen
            raise YhdessaVirhe("palohalytys")
        p = await self._soitin(pid)
        s = ulostulot(p)[1] if p else None
        if s is None:
            raise YhdessaVirhe("ei_loydy")
        await self._tallenna(pid, f"{s['output_protocol_id']}||protocol||enabled", False)

    async def _kytke(self, pid):
        if self._palo():
            raise YhdessaVirhe("palohalytys")
        from . import soittovuoro

        if soittovuoro.hae(self.hass).este():     # kuulutus on kesken: koe mykistäisi sen
            raise YhdessaVirhe("soi")
        if self._muisti["kesken"]:
            await self._palauta_vanhat()
        await self._ma("sendspin/calibration/eligible_players")     # vanha Music Assistant selviää ennen muutosta
        p = await self._soitin(pid)
        if p is None or not on_cast(p):
            raise YhdessaVirhe("ei_loydy")
        a = await self._asetukset(p)
        if a is None or a["paalla"] is None:
            raise YhdessaVirhe("ei_tue")
        if p.get("playback_state") in ("playing", "paused"):
            raise YhdessaVirhe("soi")
        if p.get("volume_muted") or p.get("volume_level") == 0:
            raise YhdessaVirhe("mykistetty")
        if a["paalla"]:
            return                                # jo päällä: koe ei peruuntuisi asetuksen palautuksella, ja MA voisi merkitä laitteen pysyvästi
        avain = f"{ulostulot(p)[1]['output_protocol_id']}||protocol||enabled"
        await self._kirjaa(kesken={**self._muisti["kesken"], pid: avain})
        await self._tallenna_varmasti(pid, avain)
        koodi = "epaonnistui"
        try:
            koodi = await self._koe(pid)
        except YhdessaVirhe as e:
            koodi = str(e)
        finally:
            # myös peruttu työ (Home Assistant sammuu): jos palautus ei ehdi, `kesken` jää levylle
            if koodi is None:
                await self._kirjaa(kesken={k: v for k, v in self._muisti["kesken"].items() if k != pid}, ei_tue=[x for x in self._muisti["ei_tue"] if x != pid])
            elif koodi == "ei_tue":
                await self._kirjaa(ei_tue=[*self._muisti["ei_tue"], pid])
            if koodi is not None:
                # 🔴 Vasta asetuksen palautus peruu MA:n oman 30 s odotuksen, joten se tehdään ennen istunnon siivousta
                if not await self._palauta(pid, avain):
                    koodi = "palautus_kesken"
                elif pid in self._muisti["ei_tue"]:
                    koodi = "ei_tue"
            await self._istunto_loppuun()
        await self._sulje_sovellus(p)
        if koodi:
            raise YhdessaVirhe(koodi)

    async def _tallenna_varmasti(self, pid, avain):
        try:
            await self._tallenna(pid, avain, True)
        except YhdessaVirhe:
            await self._palauta(pid, avain)       # vastaus voi hävitä, vaikka asetus ehti muuttua
            raise

    async def _koe(self, pid):
        """None = laite soittaa Sendspiniä. Muuten syykoodi."""
        loppu = self._kello() + KOE_RAJA_S
        while not await self._valmiina(pid, vain_tarjolla=True):
            if self._kello() >= loppu:
                return "ei_vastannut"
            await asyncio.sleep(VALI_S)
        if self._palo():
            return "palohalytys"
        aloitus = self._aloitus = asyncio.ensure_future(self._ma("sendspin/calibration/start_session", ISTUNTO_RAJA_S, player_ids=[pid]))
        try:
            while True:
                if self._palo():
                    # istunnon lopetus jonottaa aloituksen perässä jopa 10 s: ääni takaisin heti
                    await self._ma("players/cmd/volume_mute", player_id=pid, muted=False)
                    return "palohalytys"
                if aloitus.done() and aloitus.exception():
                    return str(aloitus.exception()) if isinstance(aloitus.exception(), YhdessaVirhe) else "epaonnistui"
                p = await self._soitin(pid)
                if p is not None and ulostulot(p)[1] is None:
                    return "ei_tue"               # MA poisti ulostulon: laite kieltäytyi tai ei osaa toistaa ääntä
                if await self._valmiina(pid):
                    return None
                if self._kello() >= loppu:
                    return "ei_vastannut"
                await asyncio.sleep(VALI_S)
        finally:
            await self._lopeta_istunto()

    async def _valmiina(self, pid, vain_tarjolla=False):
        r = next((x for x in await self._ma("sendspin/calibration/eligible_players") or [] if x.get("player_id") == pid), None)
        return r is not None and (vain_tarjolla or r.get("adjustable") is True)

    async def _lopeta_istunto(self):
        """Istunto palauttaa mykistyksen ja äänenvoimakkuuden."""
        try:
            await self._ma("sendspin/calibration/stop_session", LOPETUS_RAJA_S)
        except YhdessaVirhe:
            pass                                  # MA lopettaa istunnon itse 3 minuutissa

    async def _istunto_loppuun(self):
        """Aloitus oli vielä kesken, kun istunto lopetettiin: se voi avautua vasta nyt, joten lopetetaan uudelleen."""
        aloitus, self._aloitus = self._aloitus, None
        if aloitus is not None and not aloitus.done():
            await asyncio.wait({aloitus}, timeout=ISTUNTO_RAJA_S)
            if aloitus.done() and not aloitus.cancelled():
                aloitus.exception()      # luettu: muuten HA:n lokiin tulee turha virhe
            await self._lopeta_istunto()

    async def _palauta(self, pid, avain):
        """Asetus takaisin pois päältä. True, kun se on luettu takaisin tai MA on poistanut ulostulon."""
        try:
            p = await self._soitin(pid)
            if p is None:
                return False      # MA ei ole vielä löytänyt laitetta (esim. sähkökatkon jälkeen): merkintä jää, ja palautus yritetään uudelleen
            if ulostulot(p)[1] is not None:
                await self._tallenna(pid, avain, False)
                p = await self._soitin(pid)
                a = await self._asetukset(p) if p else None
                if a and a["paalla"]:
                    return False
            elif pid not in self._muisti["ei_tue"]:
                await self._kirjaa(ei_tue=[*self._muisti["ei_tue"], pid])      # MA ehti poistaa vaihtoehdon pysyvästi
            await self._kirjaa(kesken={k: v for k, v in self._muisti["kesken"].items() if k != pid})
            return True
        except YhdessaVirhe:
            return False

    async def kaynnistys(self):
        """Home Assistant käynnistyi: kesken jäänyt koe palautetaan, vaikka kukaan ei avaisi sivua. Ilman keskeneräistä ei yhtään kutsua."""
        await self._lue()
        for kierros in range(KAYNNISTYS_YRITYKSIA):
            if not self._muisti["kesken"]:
                return
            if kierros:
                await asyncio.sleep(KAYNNISTYS_VALI_S)
            if not self._kesken() and not self._palo():
                await self._palauta_vanhat()

    async def _palauta_vanhat(self):
        for pid, avain in list(self._muisti["kesken"].items()):
            await self._palauta(pid, avain)


def hae(hass):
    if hass.data.get(AVAIN) is None:
        hass.data[AVAIN] = Yhdessa(hass)
    return hass.data[AVAIN]
