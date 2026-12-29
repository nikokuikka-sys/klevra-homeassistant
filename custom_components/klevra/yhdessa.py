"""🔊 «Soi yhdessä muiden kanssa» (Niko 27.12.2026 klo 17.07): Google Cast -laite samaan tahdistettuun ryhmään Klevran kaiuttimien kanssa.

Klevran kaiuttimet ovat Music Assistantin Sendspin-soittimia ja esimerkiksi tv-boksi Google Cast -soitin. Eri tekniikoiden soittimia ei voi
ryhmitellä, joten sama kappale ei soi molemmissa. Music Assistant 2.11 osaa ajaa Sendspiniä myös Cast-laitteessa, mutta se on kokeellinen ja
oletuksena pois. Laitteen kelpaavuus selviää vain kokeilemalla.

Koe on Music Assistantin oma kalibrointi-istunto yhdellä soittimella: se mykistää laitteen, käynnistää siinä Sendspin-sovelluksen, eikä koske
kenenkään jonoon. Kun laite ottaa vastaan viiveen säädön, sovellus on oikeasti yhteydessä. Istunto palauttaa mykistyksen ja äänenvoimakkuuden.

🔴 Vain käyttäjän napista ja vahvistuksella: laitteen kuva vaihtuu kokeen ajaksi, joten television katselu voi keskeytyä.
🔴 Epäonnistunut koe palauttaa entisen asetuksen. Kesken jäänyt koe (Home Assistant käynnistyi uudelleen) palautetaan taustalla.
🔴 Sivun avaaminen (`tila`) ei kirjoita mitään.
🔴 Jos laite kieltäytyy tai ei vastaa 30 sekunnissa, Music Assistant poistaa vaihtoehdon pysyvästi (`sendspin_unsupported`). Boksin tai Music
   Assistantin käynnistys ei palauta sitä. Kytkin uudelleen päälle palauttaa (`_poista_esto`): Cast-yhteys hetkeksi pois, merkintä tyhjäksi ja takaisin.
   Soittimen poistaminen auttaisi myös, mutta sen entiteetti vaihtuisi. Todettu Music Assistant 2.11.2:lla 28.12.2026.
🔴 Tavallinenkin liitos ryhmään voi aiheuttaa eston, jos boksi nukkuu. `vahdi` keskeyttää vastaamattoman käynnistyksen ennen 30 s:n rajaa.
🔴 Palohälytys keskeyttää kokeen heti, koska koe mykistää laitteen.
"""
from __future__ import annotations

import asyncio
import logging
import math
import re
import time

from . import soittimensointi as S
from .kaiuttimet import teksti
from .peruutus import vastaus

_LOGGER = logging.getLogger(__name__)

AVAIN = "klevra_yhdessa"
MA = "music_assistant"
CAST, SENDSPIN = "chromecast", "sendspin"
SENDSPIN_SOVELLUS = "938CBF87"     # MA providers/chromecast/constants.py: SENDSPIN_CAST_APP_ID
KOKEELLINEN, VIIVE = "sendspin_cast_experimental", "sendspin_static_delay"
VIIVE_MAX_MS = 5000                # MA providers/sendspin/constants.py: MAX_SENDSPIN_STATIC_DELAY
LUKU_RAJA_S = 6                    # palvelin odottaa koko vastausta 8 s
KOMENTO_RAJA_S = 10
VAIMENNUS_MAX_DB = -60.0           # Music Assistantin raja
AANENVOIMAKKUUS = 4                # Home Assistantin MediaPlayerEntityFeature.VOLUME_SET
MA_KAYNNISTYS_S = 30               # MA providers/chromecast/constants.py: APP_LAUNCH_TIMEOUT
#: 🔴 Alle MA:n rajan tarkoituksella. Sen täyttyessä MA poistaa vaihtoehdon pysyvästi, vaikka laite vain nukkui: pidempi odotus veisi uuden yrityksen.
#: Väli jää istunnon lopetukselle ja asetuksen palautukselle, jotka peruvat MA:n odotuksen (kokeiltu MA 2.11.2:lla).
KOE_RAJA_S = 20
KAYNNISTYS_VALI_S = 60             # Home Assistant käynnistyi kesken kokeen: Music Assistant voi vielä olla käynnistymässä
KAYNNISTYS_VALI_MAX_S = 300        # Cast-yhteys tai kokeen asetus ei saa jäädä odottamaan tuntia
#: Eston poisto käyttää Music Assistantin sisäistä avainta. Muussa versiossa siihen ei kosketa.
YHDISTA_VERSIO = re.compile(r"2\.11\.\d+")
ESTO = "sendspin_unsupported"        # MA providers/chromecast/constants.py: CONF_SENDSPIN_UNSUPPORTED
ULOSTULO_RAJA_S = 20               # Cast-yhteys ja Sendspin-ulostulo palaavat muutamassa sekunnissa
VAHTI_S = 24                       # liitoskomennosta; alle MA_KAYNNISTYS_S, ja muutokselle jää aikaa
TAKAISIN_VALI_S = 2
VARMISTUS_S = 10                   # MA kirjoittaa asetuksen levylle vasta 5 s:n kuluttua (DEFAULT_SAVE_DELAY): sitä ennen kaatunut MA muistaisi katkaisun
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
    "palohalytys": ("Hälytys on käynnissä.", "Yritä uudelleen, kun hälytys on ohi."),
    "ei_saadettavissa": ("Viivettä voi säätää vain, kun laite soi yhdessä muiden kanssa.", "Aloita yhteissoitto ja säädä sitten."),
    "ei_paalla": ("Klevran äänenvoimakkuus ei ole käytössä tässä laitteessa.", "Ota se käyttöön ja säädä sitten."),
    "epaonnistui": ("Kokeilu ei onnistunut.", "Yritä hetken päästä uudelleen."),
    "ei_sointia": ("Tämän laitteen sointia ei voi säätää tästä.", None),
    "palautus_kesken": ("Entistä asetusta ei saatu vielä palautettua.", "Klevra yrittää itse uudelleen."),
    "tv_kiinni": ("Televisio on kiinni.", "Avaa se ensin tai soita muualla."),
    "ei_vastaa": ("Laite ei vastaa nyt.", "Avaa televisio ja yritä hetken päästä uudelleen."),
    "ma_versio": ("Klevra ei osaa yhdistää laitetta uudelleen tässä Music Assistantin versiossa.", "Mitään ei muutettu."),
}


SOINTI_HALYTYS = "Hälytys on käynnissä, joten sointi on tauolla."


KESKEN_MAX = 5                 # tallennuksia, joiden vastaus katosi peräkkäin


class YhdessaVirhe(Exception):
    """Syykoodi hallinnalle. `tiedot`: valmis viesti ja ohje.

    `tekninen`: Music Assistantin hylkäys ilman nimiä {komento, tyyppi, error_code, tunnus}. 🔴 `ma_teksti` on sen oma virheteksti: siinä voi
    olla soittimen nimi, joten sitä ei kirjata eikä lähetetä."""

    tekninen, ma_teksti, ma_soitin = None, "", None

    def __init__(self, koodi, viesti=None, ohje=None):
        super().__init__(koodi)
        viesti, ohje = (viesti, ohje) if viesti else VIRHEET[koodi]
        self.tiedot = {"viesti": viesti, "ohje": ohje}


# ── Puhtaat funktiot ─────────────────────────────────────────────────────

# Music Assistantin asiakaskirjasto ei tuo virheen translation_keytä perille, joten syy luetaan sen englanninkielisestä tekstistä (2.11.2:
# helpers/shared_playback.py ja providers/sendspin/{calibration_session,provider}.py). Lokiin ja palvelimelle menee vain tunnus.
MA_TUNNUKSET = (("can not listen in on this session", "ryhman_johtaja"), ("could not be silenced", "ei_vaimennu"), ("turned all the way down", "mykistetty"),
                ("can not take part in a calibration", "ei_kelpaa"), ("does not accept a sendspin static delay", "ei_viivetta"),
                ("did not reach the config", "viive_ei_tallennu"), ("being handed over", "yhteys_vaihtuu"), ("is not available", "ei_yhteytta"),
                ("currently playing", "varattu"), ("session is running", "istunto"), ("session is already", "istunto"))


def ma_tunnus(teksti):
    pienet = str(teksti or "").lower()
    return next((t for osa, t in MA_TUNNUKSET if osa in pienet), "muu" if pienet else None)


def soi_yksin_sendspinilla(p):
    s = ulostulot(p)[1]
    return s is not None and p.get("active_output_protocol") == s["output_protocol_id"] and not p.get("synced_to") and len(p.get("group_members") or []) <= 1


def ulostulot(p):
    """(cast, sendspin) soittimen ulostulot tai None. Vain laitteen oma Sendspin, joka kulkee Castin päällä."""
    u = [o for o in p.get("output_protocols") or [] if isinstance(o, dict)]
    c = next((o for o in u if o.get("protocol_domain") == CAST), None)
    s = next((o for o in u if c and o.get("protocol_domain") == SENDSPIN and o.get("derived_from") == c.get("output_protocol_id")), None)
    return c, s


def cast_laite(p):
    return p.get("type") == "player" and ulostulot(p)[0] is not None


def on_cast(p):
    """Cast-laite, johon Music Assistantilla on yhteys. Verkosta poissa oleva laite ei ole estetty laite: sille ei tehdä mitään."""
    return cast_laite(p) and p.get("available") is not False and ulostulot(p)[0].get("available") is not False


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


def vaimennus(taso, alku=0.0):
    """Klevran taso 0–100 ja käyttäjän oma lähtötaso → vahvistus desibeleinä. 100 = ennallaan, 50 = −12 dB (puolet kuultavasta)."""
    return VAIMENNUS_MAX_DB if taso <= 0 else round(max(VAIMENNUS_MAX_DB, min(60.0, alku + 40 * math.log10(taso / 100))), 1)


def _ehdokkaat(r):
    """Merkinnät, joista jokin on laitteessa: varmin ensin, viimeksi yritetty viimeisenä (_voimassa)."""
    return [] if r is None else [{k: v for k, v in r.items() if k not in ("kesken", "uusi")}, *r.get("kesken", [])]


def _sama_db(a, b):
    return isinstance(a, (int, float)) and abs(a - b) < 0.05


class Yhdessa:
    def __init__(self, hass, varasto=None, kello=time.monotonic):
        self.hass, self._kello, self._varasto = hass, kello, varasto
        self._muisti = None                # {"kesken": {soitin: avain, joka palautetaan pois}, "takaisin": {soitin: [avain, joka palautetaan päälle]},
                                           #  "ei_tue": [soitin], "viive": {soitin: ms}, "aani": {soitin: {taso, db, alku, palo, suodin}},
                                           #  "sointi": {soitin: {basso, keski, diskantti, valinta, suotimet, alku, palo}}}
                                           # Kummassakin myös `kesken` ja `uusi`, ks. _voimassa()
        self._aloitus = None
        self._lukko = asyncio.Lock()
        self._palauttaja, self._sendspin = None, False
        self._varmistukset = {}            # soitin → työ, joka poistaa takaisin-merkinnän levyltä
        self.tyo, self._ajo = None, None   # {media_player, paalla, tila: kaynnissa|valmis|virhe, virhe}

    # ── Muisti ──

    async def _lue(self):
        if self._muisti is None:
            if self._varasto is None:
                from homeassistant.helpers.storage import Store

                self._varasto = Store(self.hass, 1, "klevra.yhdessa")
            d = await self._varasto.async_load()
            d = d if isinstance(d, dict) else {}
            self._muisti = {"kesken": {str(k): str(v) for k, v in (d.get("kesken") or {}).items()}, "ei_tue": [str(x) for x in d.get("ei_tue") or []],
                            "takaisin": {str(k): [str(x) for x in v] for k, v in (d.get("takaisin") or {}).items() if isinstance(v, list)},
                            "viive": {str(k): v for k, v in (d.get("viive") or {}).items() if isinstance(v, int) and not isinstance(v, bool)},
                            "aani": {str(k): v for k, v in (d.get("aani") or {}).items() if isinstance(v, dict) and isinstance(v.get("alku"), dict)},
                            "sointi": {str(k): v for k, v in (d.get("sointi") or {}).items()
                                       if isinstance(v, dict) and isinstance(v.get("alku"), dict) and isinstance(v.get("suotimet"), list)}}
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
                return await vastaus(mass.send_command(komento, **tiedot))
        except Exception as e:  # noqa: BLE001 — yhteys, aikaraja tai MA:n oma virhe
            koodi = getattr(e, "error_code", None)
            v = YhdessaVirhe("ma_vanha" if type(e).__name__ == "InvalidCommand" and komento.startswith(("sendspin/", "config/players/dsp/")) else "ma_ei_vastaa" if koodi is None or koodi == 0 else "epaonnistui")
            v.ma_teksti, v.ma_soitin = str(e)[:500], tiedot.get("player_id")
            v.tekninen = {"komento": komento, "tyyppi": type(e).__name__, "error_code": koodi if isinstance(koodi, int) else None, "tunnus": ma_tunnus(v.ma_teksti)}
            _LOGGER.info("Klevra: Music Assistant hylkäsi komennon %s (%s, %s, %s)", komento, type(e).__name__, koodi, v.tekninen["tunnus"])
            raise v from None

    async def _soittimet(self):
        return [p for p in await self._ma("players/all") or [] if isinstance(p, dict) and p.get("player_id")]

    # Ryhmävahdille (ryhmavahti.py)
    async def soittimet(self):
        return await self._soittimet()

    async def poista_soitin(self, pid):
        """Soitin pois Music Assistantista (kaiutinsiivous.py). 🔴 Kutsuja on varmistanut, että se on Klevran oma ja poissa."""
        await self._ma("config/players/remove", player_id=pid)

    async def jono(self, pid):
        return await self._ma("player_queues/get", queue_id=pid)

    async def ryhmaan(self):
        """{entity_id: [entity_id]}: kenen kanssa soitin voi Music Assistantin mukaan soida ryhmässä. Home Assistantin ryhmäkyky ei kerro sitä.
        🔴 Vain varma tieto: poissa olevan ja toista seuraavan soittimen lista on Music Assistantissa tyhjä, joten niitä ei kerrota. Virhe → {}."""
        try:
            kaikki = [p for p in await self._soittimet() if p.get("available") is not False and isinstance(p.get("can_group_with"), (list, tuple, set))]
        except YhdessaVirhe:
            return {}
        ulos = {}
        for p in kaikki:
            eid = self._entiteetti(p["player_id"])
            if eid and not p.get("synced_to") and not p.get("active_group"):
                ulos[eid] = sorted({x for q in p["can_group_with"] if (x := self._entiteetti(q)) and x != eid})[:50]
        return ulos

    def entiteetti(self, pid):
        return self._entiteetti(pid)

    def kesken(self):
        return self._kesken()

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

    def _tv_kiinni(self, eidt):
        """True vain, kun boksin oma Android TV -yhteys kertoo sen olevan kiinni. Google Castin «off» tarkoittaa vain, ettei mikään sovellus ole auki."""
        for eid in eidt:
            st, e = self.hass.states.get(eid), self._rekisteri().async_get(eid)
            if e is not None and e.platform in ("androidtv_remote", "androidtv") and st is not None and st.state == "off":
                return True
        return False

    def sammui(self, p, aika_s):
        """Sammuiko laite juuri: sen oma Android TV -yhteys vaihtui kiinni enintään `aika_s` sitten. Ei tiedetä → False."""
        from homeassistant.util import dt as dt_util

        return any(self._tv_kiinni([e]) and (dt_util.utcnow() - self.hass.states.get(e).last_changed).total_seconds() <= aika_s for e in self.sama_laite(p))

    async def nukkuvat(self, eidt):
        """{entity_id}: näistä soittimista ne, joiden televisio on kiinni. Ei tiedetä tai virhe → tyhjä."""
        if not any(e.domain == "media_player" and e.platform in ("androidtv_remote", "androidtv") and self._tv_kiinni([e.entity_id]) for e in self._rekisteri().entities.values()):
            return set()                              # tavallisin tapaus: ei yhtään kyselyä
        try:
            kaikki = await self._ma("players/all", LOPETUS_RAJA_S) or []
        except YhdessaVirhe:
            return set()
        return {eid for p in kaikki if isinstance(p, dict) and p.get("player_id") and ulostulot(p)[0] is not None
                and (eid := self._entiteetti(p["player_id"])) in eidt and self._tv_kiinni(self.sama_laite(p))}

    def _versio_ok(self):
        try:
            return YHDISTA_VERSIO.fullmatch(str(getattr(self._mass().server_info, "server_version", ""))) is not None
        except (YhdessaVirhe, AttributeError):
            return False

    def halytys(self):
        """Soiko palohälytys tai odottaako vesivuoto kuittausta? Silloin musiikki ei ala itsestään."""
        return self._palo()

    def _palo(self):
        """Palohälytys tai kuittaamaton vesivuoto: kummankin kuulutus toistuu, kunnes se kuitataan."""
        try:
            pt = self.hass.data.get("klevra_paloturva")
            return pt is not None and bool(pt.p.aktiivinen or getattr(pt.p, "vuodot", None))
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
        await self._lue()
        kaikki = await self._soittimet()
        self._sendspin = any(o.get("protocol_domain") == SENDSPIN for p in kaikki for o in p.get("output_protocols") or [] if isinstance(o, dict))
        cast = [(p, eid) for p in kaikki if cast_laite(p) and (eid := self._entiteetti(p["player_id"]))]
        a = await asyncio.gather(*(self._asetukset(p) for p, _ in cast))
        d = await asyncio.gather(*(self._saatotila(p["player_id"]) for p, _ in cast))
        return {"soittimet": sorted((self._ulos(p, eid, x, y) for (p, eid), x, y in zip(cast, a, d)), key=lambda r: (r["nimi"].lower(), r["media_player"])),
                "tyo": dict(self.tyo) if self.tyo else None}

    def _ulos(self, p, eid, a, saadot):
        from . import ryhmavahti

        if not on_cast(p):
            tila = "ei_vastaa"
        elif a is None or a["paalla"] is None:
            # Estetty laite on «pois»: kytkin päälle poistaa eston. Nykyinen sovellus näyttää kytkimen juuri tästä tilasta.
            tila = "ei_tue" if p["player_id"] in self._muisti["ei_tue"] else "pois" if self._sendspin and self._versio_ok() else "ei_tarjolla"
        else:
            tila = "paalla" if a["paalla"] else "pois"
        muut = self.sama_laite(p)
        return {"media_player": eid, "nimi": teksti(p.get("name"), 60) or "Soitin", "tila": tila, "soi": p.get("playback_state") in ("playing", "paused"),
                "ryhmassa": bool(p.get("synced_to") or p.get("group_members")), "viive_ms": a["viive_ms"] if a and a["paalla"] else None, "kaytossa": self._kaytossa(muut), "sama_laite": muut,
                "aani": saadot[0], **({"sointi": saadot[1]} if on_cast(p) else {}), "aani_lukittu": self._lukittu(muut), "tv_kiinni": self._tv_kiinni(muut),
                "katkennut": a is None and tila == "pois",
                "uudelleen": tila == "ei_tue" and self._versio_ok(), "pudonnut": eid in ryhmavahti.hae(self.hass).pudonneet}

    async def aseta(self, tiedot):
        """{media_player, paalla, vahvistettu} → {aloitettu}. Eteneminen: `tila().tyo`."""
        paalla = tiedot.get("paalla")
        if not isinstance(paalla, bool):
            raise YhdessaVirhe("vaara_pyynto")
        if paalla and tiedot.get("vahvistettu") is not True:
            raise YhdessaVirhe("vahvista")
        from . import tahdistus

        if self._kesken() or tahdistus.hae(self.hass).kesken():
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
        if not cast_laite(p):
            return await self._aseta_paneelin_viive(tiedot["media_player"], p["player_id"], ms)
        a = await self._asetukset(p)
        if a is None or not a["paalla"] or a["viive_ms"] is None:
            raise YhdessaVirhe("ei_saadettavissa")
        await self._ma("config/players/save", player_id=p["player_id"], values={f"{ulostulot(p)[1]['output_protocol_id']}||protocol||{VIIVE}": ms})
        uusi = (await self._asetukset(p))["viive_ms"]
        await self._lue()
        await self._muista_viive(p["player_id"], uusi)
        return {"viive_ms": uusi}

    # Ohjauspaneeli on Music Assistantin oma Sendspin-soitin, joten sen viive on samassa asetuksessa. Paneeli pitää viiveen itse, kaiutinkohtaisesti.
    def _kaiuttimet(self):
        return self.hass.data.get("klevra_kaiuttimet")

    async def paneelin_viive(self, media_player):
        from . import tahdistus

        r = await tahdistus.hae(self.hass)._viive(self._pid({"media_player": media_player}))
        return r[1] if r else None

    async def _aseta_paneelin_viive(self, media_player, pid, ms):
        from . import tahdistus

        kl = self._kaiuttimet()
        if kl is None or not kl.on_paneeli(media_player):
            raise YhdessaVirhe("ei_loydy")          # Klevran kaiuttimen viive on kaiutinlisäosassa
        t = tahdistus.hae(self.hass)
        if t.kesken():
            raise YhdessaVirhe("kaynnissa")
        r = await t._viive(pid)
        if r is None:
            raise YhdessaVirhe("ei_saadettavissa", "Paneelin viivettä ei voi säätää nyt.", "Tarkista, että paneeli on päällä ja yhteydessä Music Assistantiin.")
        await self._ma("config/players/save", player_id=pid, values={r[0]: ms})
        r = await t._viive(pid)
        return {"viive_ms": r[1] if r else ms}

    async def _muista_viive(self, pid, ms):
        """Music Assistant hävittää viiveen eston mukana, joten viimeksi todettu arvo pidetään tallessa."""
        if ms is not None and self._muisti["viive"].get(pid) != ms:
            await self._kirjaa(viive={**self._muisti["viive"], pid: ms})

    # ── Klevran oma äänenvoimakkuus ──
    # Boksi, jonka ääni menee televisioon täydellä tasolla, ei vaimenna itse: se kertoo uuden tason, mutta ääni ei muutu (Niko 28.12.2026).
    # Music Assistant vaimentaa äänen jo ennen lähetystä. Koskee vain sen soittamaa musiikkia, ei television omia ohjelmia.
    # 🔴 Vain omistajan valinnalla. 🔴 Palohälytyksen ja vesivuodon ajaksi vaimennus pois, koska se vaimentaisi myös kuulutuksen.
    # Vaimennus on oma suotimensa (S.vaimennin). Ennen 1.173.0:aa se oli lähtötaso `output_gain`, jonka vaikutus lakkaa Music Assistantin versiossa 2.12
    # (todettu lähdekoodista: 2.12.0b1 vielä käyttää, 2.12.0b2 ei). Silloin MA siirtää arvon itse suotimeksi, ja Klevran on tunnistettava sekin omakseen.

    def _lukittu(self, muut):
        """True = laite itse kertoo, ettei sen ääntä voi säätää (Home Assistantin Google Cast). None = ei tiedetä."""
        for eid in muut:
            st, e = self.hass.states.get(eid), self._rekisteri().async_get(eid)
            if e is not None and e.platform == "cast" and st is not None and st.state not in ("unavailable", "unknown"):
                return not int(st.attributes.get("supported_features") or 0) & AANENVOIMAKKUUS
        return None

    async def _dsp(self, pid):
        d = await self._ma("config/players/dsp/get", player_id=pid)
        if not isinstance(d, dict):
            raise YhdessaVirhe("epaonnistui")
        return d

    async def _aseta_dsp(self, pid, asetus, palossa=False):
        """🔴 Ei kuulutuksen aikana. MA 2.11.2 aloittaa jonon alusta, kun säätö muuttuu soivassa laitteessa: kuulutuksen aikana tallennettu säätö käynnisti
        sen jälkeen musiikin, jonka käyttäjä oli pysäyttänyt, ja pudotti laitteen ryhmästä (kokeiltu). `palossa`: ks. palo()."""
        if not palossa:
            self._ei_kuulutusta()
        await self._ma("config/players/dsp/save", player_id=pid, config=asetus)

    def _ei_kuulutusta(self):
        from . import soittovuoro

        if self._palo():
            raise YhdessaVirhe("palohalytys")
        if soittovuoro.hae(self.hass).este():
            raise YhdessaVirhe("soi", "Kuulutus on kesken.", "Yritä minuutin päästä uudelleen.")

    @staticmethod
    def _taso_pois(d, db):
        """Asetus ilman lähtötasoa `db`, tai None = taso on jokin muu. Music Assistant 2.12 on siirtänyt lähtötason suotimeksi."""
        ulos = d.get("output_gain") or 0.0
        if _sama_db(ulos, db):
            return {**d, "output_gain": 0.0} if ulos else d
        muut = list(d.get("filters") or [])
        i = next((i for i in reversed(range(len(muut))) if muut[i].get("type") == "gain" and muut[i].get("enabled") and _sama_db(muut[i].get("gain"), db)), None)
        return None if ulos or i is None else {**d, "filters": muut[:i] + muut[i + 1:]}

    def _taso_takaisin(self, d, db):
        """Käyttäjän oma lähtötaso takaisin. Uudemmassa Music Assistantissa se on suodin. Käyttäjän sillä välin antama taso jää."""
        if _sama_db(0.0, db) or d.get("output_gain"):
            return d
        return {**d, "output_gain": db} if self._versio_ok() else {**d, "filters": [*(d.get("filters") or []), {"type": "gain", "enabled": True, "gain": db}]}

    def _aani_pois(self, r, d):
        """Asetus ilman Klevran vaimennusta (käyttäjän oma taso puuttuu siitä), tai None = vaimennus ei ole päällä."""
        if r is None or not d.get("enabled"):
            return None
        if not r.get("suodin"):
            return self._taso_pois(d, r["db"])
        muut, omia = S.ilman(d.get("filters"), [r["suodin"]])
        return {**d, "filters": muut} if omia else None

    @staticmethod
    def _aani_paalle(r, d):
        return {**d, "enabled": True, "filters": [*(d.get("filters") or []), S.vaimennin(r["db"])]}

    def _aani_on(self, r, d):
        return self._aani_pois(r, d) is not None

    def _voimassa(self, laji, pid, d):
        """Merkintä, jonka säätö laitteessa on nyt. `d` = luettu asetus tai None (ei saatu).

        🔴 Music Assistant voi tallentaa säädön, vaikka vastaus katoaa tai Home Assistant sammuu ennen kirjausta. Siksi muistissa ovat ennen tallennusta
        sekä entinen merkintä että uusi (`kesken`), ja luettu asetus ratkaisee. Muuten Klevra ei tunnistaisi omaa vaimennustaan, ja hälytys jäisi vaimeaksi.
        `uusi` = ennen tätä ei ollut merkintää."""
        r = self._muisti[laji].get(pid)
        if r is None:
            return None
        paikallaan = self._aani_on if laji == "aani" else self._sointi_on
        for x in reversed(_ehdokkaat(r)) if d is not None else ():
            if paikallaan(x, d):
                return x
        return None if r.get("uusi") else _ehdokkaat(r)[0]

    async def _kirjaa_kesken(self, laji, pid, entinen, uusi):
        """Ennen tallennusta: entinen, uusi ja aiemmat, joiden tallennuksesta ei tiedetä."""
        muut = [x for x in _ehdokkaat(self._muisti[laji].get(pid)) if x != entinen and x != uusi][-KESKEN_MAX:]
        r = {**entinen, "kesken": [*muut, uusi]} if entinen is not None else {**uusi, "uusi": True, "kesken": muut}
        await self._kirjaa(**{laji: {**self._muisti[laji], pid: r}})

    async def _kirjaa_varmat(self, pid, **m):
        """Tallennus on varma: yksi merkintä kumpaakin lajia kohden. None = ei säätöä."""
        await self._kirjaa(**{laji: {**{k: v for k, v in self._muisti[laji].items() if k != pid}, **({pid: r} if r is not None else {})} for laji, r in m.items()})

    @staticmethod
    def _suotimeksi(a):
        """Merkintä sen jälkeen, kun vaimennus on suotimena (_siirra)."""
        return a if a is None or a.get("suodin") else {**a, "suodin": S.vaimennin(a["db"])}

    def _vahditaan(self):
        """Yhteysvahti voi vielä palauttaa edellisen Klevran, joka ei tunnista suodinta: hälytys jäisi vaimeaksi.

        Jos koti ei saa yhteyttä palvelimeen, hälytyksen poistama säätö palaa vasta yhteyden palattua. Siihen asti musiikki soi täydellä tasolla."""
        return self.hass.data.get("klevra_yhteysvahti") is not None

    async def _siirra(self):
        """Kerran: ennen 1.173.0:aa asetettu vaimennus lähtötasosta suotimeksi. Taso ei muutu.

        🔴 Yksi tallennus, joten ääni ei ole hetkeäkään täydellä. Soivaan laitteeseen ei kosketa, koska tallennus aloittaisi toiston uudelleen."""
        async with self._lukko:
            vanhat = self._siirrettavat()
            if not vanhat or self._palo() or self._vahditaan():
                return
            try:
                soi = {p["player_id"] for p in await self._soittimet() if p.get("playback_state") == "playing"}
                for pid in [x for x in vanhat if x not in soi]:
                    nyt = await self._dsp(pid)
                    r = self._voimassa("aani", pid, nyt)
                    ilman = self._aani_pois(r, nyt)
                    if ilman is not None:
                        await self._aseta_dsp(pid, self._aani_paalle(r, ilman))
                    # Vasta tallennuksen jälkeen: jos tämä jää kesken, vanha merkintä tunnistaa myös uuden suotimen. Käyttäjän muuttama taso jää hänen.
                    await self._kirjaa_varmat(pid, aani=self._suotimeksi(r))
            except YhdessaVirhe:
                pass                          # yritetään uudelleen (kaynnistys)

    def _siirrettavat(self):
        return [pid for pid, r in self._muisti["aani"].items() if not r.get("suodin") and r.get("palo") is not True]

    @staticmethod
    def _sointi_on(r, d):
        return r is not None and bool(d.get("enabled")) and S.ilman(d.get("filters"), r["suotimet"])[1] == len(r["suotimet"])

    async def _saatotila(self, pid):
        """(aani, sointi). Music Assistantissa muutettu arvo on käyttäjän oma: silloin Klevran säätö ei ole päällä."""
        d = None
        if pid in self._muisti["aani"] or pid in self._muisti["sointi"]:
            try:
                d = await self._dsp(pid)
            except YhdessaVirhe:          # muu sivu näkyy silti
                pass
        a, s = self._voimassa("aani", pid, d), self._voimassa("sointi", pid, d)
        aani = a is not None and (d is None or a.get("palo") is True or self._aani_on(a, d))
        tila = "pois" if s is None else "halytys" if s.get("palo") is True else "paalla" if d is None or self._sointi_on(s, d) else "pois"
        return ({"paalla": aani, "taso": a["taso"] if aani else None},
                {**{n: 0 if tila == "pois" else s[n] for n in S.SOINTI}, "valinta": None if tila == "pois" else s.get("valinta"), "tila": tila,
                 "selite": SOINTI_HALYTYS if tila == "halytys" else None, "raja": S.SOINTI_RAJA})

    async def aani(self, tiedot):
        """{media_player, paalla?, taso?} → {aani: {paalla, taso}}. Päälle tasolla 100, joten kuuluva ääni ei muutu ennen säätöä."""
        paalla, taso = tiedot.get("paalla"), tiedot.get("taso")
        if (paalla is None) == (taso is None) or not isinstance(paalla, (bool, type(None))):
            raise YhdessaVirhe("vaara_pyynto")
        if taso is not None and (not isinstance(taso, int) or isinstance(taso, bool) or not 0 <= taso <= 100):
            raise YhdessaVirhe("vaara_pyynto")
        pid = self._pid(tiedot)
        async with self._lukko:
            self._ei_kuulutusta()
            await self._lue()
            p = await self._soitin(pid)
            if p is None or not on_cast(p):
                raise YhdessaVirhe("ei_loydy")
            nyt = await self._dsp(pid)
            r, sointi = self._voimassa("aani", pid, nyt), self._voimassa("sointi", pid, nyt)
            ilman, sointi_on = self._aani_pois(r, nyt), self._sointi_on(sointi, nyt)
            if ilman is None and r is not None and r.get("palo") is True and nyt.get("enabled"):
                ilman = self._taso_pois(nyt, max(0.0, self._alku_db(r["alku"])))       # hälytys on ohi, mutta vaimennusta ei ole vielä palautettu
            oma = ilman is not None
            if paalla is False:
                if oma:                    # Ennen Klevraa päällä ollut säätö tai sointi jää voimaan: vain taso takaisin. Muuten koko entinen asetus.
                    await self._aseta_dsp(pid, self._taso_takaisin(ilman, self._alku_db(r["alku"])) if sointi_on or r["alku"].get("enabled") else r["alku"])
                await self._kirjaa(aani={k: v for k, v in self._muisti["aani"].items() if k != pid})
            elif paalla and oma:
                pass
            elif taso is not None and not oma:
                raise YhdessaVirhe("ei_paalla")
            else:
                alku = r["alku"] if oma else sointi["alku"] if (sointi_on or sointi is not None and sointi.get("palo") is True) and not sointi["alku"].get("enabled") else nyt
                taso = 100 if taso is None else taso
                db = vaimennus(taso, self._alku_db(alku))
                # Käytöstä poistetun säädön suotimet eivät saa tulla päälle Klevran vaimennuksen mukana.
                pohja = ilman if oma else {**nyt, "output_gain": 0.0} if nyt.get("enabled") else {**nyt, "filters": [], "input_gain": 0.0, "output_gain": 0.0}
                uusi = {"taso": taso, "db": db, "alku": alku, "suodin": S.vaimennin(db)}
                await self._kirjaa_kesken("aani", pid, r, uusi)
                await self._aseta_dsp(pid, self._aani_paalle(uusi, pohja))
                await self._kirjaa_varmat(pid, aani=uusi, sointi=sointi)
            return {"aani": (await self._saatotila(pid))[0]}

    # ── Sointi (soittimensointi.py) ──
    # Samat säännöt kuin äänenvoimakkuudella: käyttäjän omat suotimet säilyvät, muutettu suodin on käyttäjän, ja «Tasainen» palauttaa entisen.

    async def sointi(self, tiedot):
        """{media_player, basso, keski, diskantti, valinta?} → {sointi}. Tasainen poistaa säädön."""
        arvot, valinta = tuple(tiedot.get(n) for n in S.SOINTI), tiedot.get("valinta")
        if not S.kelpaa(arvot) or tiedot.get("vertaa") is not None or valinta is not None and (not isinstance(valinta, str) or not S.VALINTA.match(valinta)):
            raise YhdessaVirhe("vaara_pyynto")
        pid = self._pid(tiedot)
        async with self._lukko:
            self._ei_kuulutusta()
            await self._lue()
            p = await self._soitin(pid)
            if p is None:
                raise YhdessaVirhe("ei_loydy")
            if not cast_laite(p):
                raise YhdessaVirhe("ei_sointia")      # Klevran kaiuttimella ja ohjauspaneelilla on oma sointinsa: kaksi säätöä laskettaisiin päällekkäin
            if not on_cast(p):
                raise YhdessaVirhe("ei_vastaa")
            nyt = await self._dsp(pid)
            r, a = self._voimassa("sointi", pid, nyt), self._voimassa("aani", pid, nyt)
            muut, omia = S.ilman(nyt.get("filters"), r["suotimet"] if r else [])
            puhdas, taso_on = {**nyt, "filters": muut}, self._aani_on(a, nyt)
            if taso_on and not a.get("suodin"):
                puhdas = self._aani_paalle(a, self._aani_pois(a, puhdas))       # samassa tallennuksessa, ks. _siirra
            omia = omia or r is not None and r.get("palo") is True        # hälytys on ohi, mutta sointia ei ole vielä palautettu
            alku = r["alku"] if omia else a["alku"] if taso_on and not a["alku"].get("enabled") else puhdas
            if not any(arvot):
                if omia:
                    await self._aseta_dsp(pid, puhdas if taso_on or alku.get("enabled") else alku)
                    await self._kirjaa_varmat(pid, aani=self._suotimeksi(a))
                await self._kirjaa(sointi={k: v for k, v in self._muisti["sointi"].items() if k != pid})
            else:
                uusi = {**dict(zip(S.SOINTI, arvot)), "valinta": valinta, "suotimet": S.suotimet(arvot), "alku": alku}
                samat = self._sointi_on(r, nyt) and all(r[n] == uusi[n] for n in S.SOINTI)
                # Käytöstä poistetun säädön suotimet ja tasot eivät saa tulla päälle Klevran soinnin mukana.
                pohja = puhdas if nyt.get("enabled") else {**nyt, "filters": [], "input_gain": 0.0, "output_gain": 0.0}
                if samat:                  # turha tallennus aloittaisi toiston uudelleen
                    await self._kirjaa_varmat(pid, sointi=uusi)
                else:
                    await self._kirjaa_kesken("sointi", pid, r, uusi)
                    await self._aseta_dsp(pid, {**pohja, "enabled": True, "filters": [*uusi["suotimet"], *pohja["filters"]]})
                    await self._kirjaa_varmat(pid, sointi=uusi, aani=self._suotimeksi(a))
            return {"sointi": (await self._saatotila(pid))[1]}

    @staticmethod
    def _alku_db(alku):
        g = alku.get("output_gain")
        return float(g) if alku.get("enabled") and isinstance(g, (int, float)) else 0.0

    async def palo(self, alkoi):
        """Palohälytys tai vesivuoto alkoi: vaimennus ja sointi pois. Ohi tai kuitattu ja kuulutukset loppu: takaisin, jos kukaan ei ole muuttanut sitä sillä välin.

        Kokeiltu MA 2.11.2:lla: vaimennus koskee kuulutusta vain, kun laite soi yksin Sendspinillä (kuulutus sekoitetaan musiikkiin). Silloin säätö pois heti,
        eikä musiikki ala kuulutuksen päälle. Muuten MA soittaa kuulutuksen Castilla ilman säätöä, eikä säätöön kosketa."""
        async with self._lukko:
            await self._lue()
            muutettavat = sorted({pid for laji in ("aani", "sointi") for pid, r in self._muisti[laji].items()
                                  if any((x.get("palo") is True) is not alkoi for x in (_ehdokkaat(r) if alkoi else [r]))})
            if not muutettavat:
                return
            if alkoi:
                try:
                    yksin = {p["player_id"] for p in await self._soittimet() if soi_yksin_sendspinilla(p)}
                except YhdessaVirhe:
                    yksin = set(muutettavat)                      # ei tiedetä: hälytyksen on kuuluttava
                muutettavat = [pid for pid in muutettavat if pid in yksin]
            for pid in muutettavat:
                try:
                    if not alkoi:
                        self._ei_kuulutusta()                     # «hälytys on ohi» soi vielä
                        if self._vahditaan():                     # edellinenkin versio osaa palauttaa merkinnästä `palo`
                            raise YhdessaVirhe("epaonnistui")
                    nyt = await self._dsp(pid)
                    uusi = self._palo_saadot(pid, nyt, alkoi)
                    if uusi != nyt:                               # yksi tallennus: jokainen aloittaa toiston uudelleen
                        await self._aseta_dsp(pid, uusi, palossa=alkoi)
                    a, s = self._voimassa("aani", pid, nyt), self._voimassa("sointi", pid, nyt)
                    if alkoi:                                     # vain se, mikä otettiin pois, palautetaan
                        varmat = {n: {**r, "palo": True} for n, r, on in (("aani", a, self._aani_on(a, nyt)), ("sointi", s, self._sointi_on(s, nyt))) if on}
                    else:
                        varmat = {n: r and {**(self._suotimeksi(r) if n == "aani" and r.get("palo") is True else r), "palo": False} for n, r in (("aani", a), ("sointi", s))}
                    await self._kirjaa_varmat(pid, **varmat)
                except YhdessaVirhe:
                    if not alkoi:
                        self._jatka_palautusta()

    def _palo_saadot(self, pid, nyt, alkoi):
        """Säätö ilman Klevran vaimennusta ja sointia, tai niiden kanssa. Käyttäjän muuttamaan osaan ei kosketa."""
        a, s = self._voimassa("aani", pid, nyt), self._voimassa("sointi", pid, nyt)
        if not nyt.get("enabled"):
            return nyt
        uusi = dict(nyt)
        if a is not None and (a.get("palo") is True) is not alkoi:
            oma_db = max(0.0, self._alku_db(a["alku"]))           # käyttäjän korostus jää, vaimennus ei
            if alkoi:
                ilman = self._aani_pois(a, uusi)
                uusi = uusi if ilman is None else self._taso_takaisin(ilman, oma_db)
            elif not (a.get("suodin") and self._aani_on(a, uusi)):
                ilman = self._taso_pois(uusi, oma_db)
                uusi = uusi if ilman is None else self._aani_paalle(a, ilman)
        if s is not None and (s.get("palo") is True) is not alkoi:
            muut, omia = S.ilman(uusi.get("filters"), s["suotimet"])
            if alkoi:
                uusi["filters"] = muut
            elif not omia:
                uusi["filters"] = [*s["suotimet"], *muut]
        return uusi

    def _palossa(self):
        return any(r.get("palo") for laji in ("aani", "sointi") for r in self._muisti[laji].values())

    def kuuntele(self):
        """Palohälytyksen ja vesivuodon tapahtumat (paloturva.py). Palauttaa lopetuksen."""
        from homeassistant.core import callback

        def kuuntelija(alkoi):
            @callback
            def f(_t):
                self.hass.async_create_background_task(self.palo(alkoi), "klevra_yhdessa_palo")
            return f

        pois = [self.hass.bus.async_listen(n, kuuntelija(a)) for n, a in
                (("klevra_palohalytys", True), ("klevra_palohalytys_kuitattu", False), ("klevra_palohalytys_ohi", False),
                 ("klevra_vuotokuulutus", True), ("klevra_vuotokuulutus_ohi", False))]

        def lopeta():                     # ei paluuarvoa: Home Assistant luulisi sitä purkutehtäväksi, ja merkinnän purku kaatuisi
            for f in pois:
                f()
        return lopeta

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
        avain = f"{s['output_protocol_id']}||protocol||enabled"
        await self._unohda_katkaisu(pid, avain)             # odottava varmistus kytkisi sen takaisin
        await self._tallenna(pid, avain, False)

    def _esteet(self, p=None):
        from . import soittovuoro

        if self._palo():
            raise YhdessaVirhe("palohalytys")
        if soittovuoro.hae(self.hass).este():     # kuulutus on kesken: koe mykistäisi sen
            raise YhdessaVirhe("soi")
        if p is not None and p.get("playback_state") in ("playing", "paused"):
            raise YhdessaVirhe("soi")
        if p is not None and (p.get("volume_muted") or p.get("volume_level") == 0):
            raise YhdessaVirhe("mykistetty")
        if p is not None and self._tv_kiinni(self.sama_laite(p)):
            raise YhdessaVirhe("tv_kiinni")       # nukkuva boksi ei vastaa, ja Music Assistant voisi estää sen pysyvästi

    async def _poista_esto(self, p):
        """Pysyvä esto pois. → soitin, jolla on taas Sendspin-ulostulo. 🔴 Cast-yhteys ei saa jäädä pois päältä: avain on muistissa ennen katkaisua, ja se
        palautetaan aina."""
        pid, alku = p["player_id"], f"{ulostulot(p)[0]['output_protocol_id']}||protocol||"
        if not self._versio_ok():
            raise YhdessaVirhe("ma_versio")
        avain = alku + "enabled"
        r = ((await self._ma("config/players/get", player_id=pid) or {}).get("values") or {}).get(avain)
        if not isinstance(r, dict) or (r.get("default_value") if r.get("value") is None else r.get("value")) is not True:
            raise YhdessaVirhe("ma_versio")
        self._esteet(p)
        await self._merkitse_katkaisu(pid, avain)
        try:
            await self._tallenna(pid, avain, False)
            await self._ma("config/players/save", player_id=pid, values={alku + ESTO: None})      # Cast-yhteyden ollessa päällä MA ohittaisi tämän
        finally:
            palasi = await self._takaisin(pid)
        if not palasi:
            raise YhdessaVirhe("palautus_kesken")
        loppu = self._kello() + ULOSTULO_RAJA_S
        while (p := await self._soitin(pid)) is None or not on_cast(p) or ulostulot(p)[1] is None:
            if self._kello() >= loppu:
                if p is None or not on_cast(p):
                    raise YhdessaVirhe("ei_vastaa")
                await self._kirjaa(ei_tue=[*(x for x in self._muisti["ei_tue"] if x != pid), pid])     # MA ei tarjoa yhteissoittoa ilman estoakaan
                raise YhdessaVirhe("ei_tue")
            await asyncio.sleep(VALI_S)
        return p

    async def _merkitse_katkaisu(self, pid, avain):
        """🔴 Levylle ennen katkaisua. Edellisen katkaisun varmistus ei saa poistaa uutta merkintää."""
        self._peru_varmistus(pid)
        await self._kirjaa(takaisin={**self._muisti["takaisin"], pid: sorted({*(self._muisti["takaisin"].get(pid) or []), avain})})

    async def _unohda_katkaisu(self, pid, avain):
        loput = [a for a in self._muisti["takaisin"].get(pid) or [] if a != avain]
        if loput != (self._muisti["takaisin"].get(pid) or []):
            await self._kirjaa(takaisin={k: v for k, v in {**self._muisti["takaisin"], pid: loput}.items() if v})

    def _peru_varmistus(self, pid):
        if (t := self._varmistukset.pop(pid, None)) is not None:
            t.cancel()

    def _varmistus_kesken(self, pid):
        t = self._varmistukset.get(pid)
        return t is not None and not t.done()

    def _varmista_myohemmin(self, pid):
        if not self._varmistus_kesken(pid):
            self._varmistukset[pid] = self.hass.async_create_background_task(self._varmista(pid), "klevra_yhdessa_varmistus")

    async def _varmista(self, pid):
        """Merkintä pois levyltä vasta, kun yhteys on yhä päällä VARMISTUS_S:n kuluttua: silloin myös MA on tallentanut sen."""
        while self._muisti["takaisin"].get(pid):
            await asyncio.sleep(VARMISTUS_S)
            try:
                if await self._yhteydet_paalla(pid):
                    await self._kirjaa(takaisin={k: v for k, v in self._muisti["takaisin"].items() if k != pid})
                    return
            except YhdessaVirhe:
                pass
            if not await self._takaisin(pid, 1):
                self._jatka_palautusta()
                return

    async def _yhteydet_paalla(self, pid):
        r = (await self._ma("config/players/get", player_id=pid) or {}).get("values") or {}
        return all((r.get(a) or {}).get("value") is True for a in self._muisti["takaisin"].get(pid) or [])

    async def _takaisin(self, pid, yrityksia=3):
        """Katkaistut yhteydet takaisin päälle ja luettu. Merkintä jää levylle, kunnes _varmista poistaa sen. Ei onnistu → taustatyö jatkaa."""
        for n in range(yrityksia):
            if n:
                await asyncio.sleep(TAKAISIN_VALI_S)
            try:
                for avain in self._muisti["takaisin"].get(pid) or []:
                    await self._tallenna(pid, avain, True)
                if await self._yhteydet_paalla(pid):
                    self._varmista_myohemmin(pid)
                    return True
            except YhdessaVirhe:
                continue
        if yrityksia > 1:
            self._jatka_palautusta()
        return False

    # ── Vastaamaton käynnistys ──

    async def sendspin_tila(self):
        """({entiteetit, joiden toisto kulkee Sendspinillä}, {entiteetit, joiden Sendspin on yhteydessä})."""
        valmiit = {r.get("player_id") for r in await self._ma("sendspin/calibration/eligible_players") or [] if r.get("adjustable") is True}
        pid = [p["player_id"] for p in await self._soittimet() if on_cast(p) and (s := ulostulot(p)[1]) is not None and p.get("active_output_protocol") == s["output_protocol_id"]]
        return {e for p in pid if (e := self._entiteetti(p))}, {e for p in valmiit if (e := self._entiteetti(p))}

    async def vahdi(self, saa, kesken=lambda _e: False):
        """Liitos tai soitto lähti VAHTI_S sitten. `saa(entiteetti)`: onko juuri tämän laitteen oma käynnistys niin vanha (ryhmavahti.py). `kesken(entiteetti)`: pysäytetty laite, jonka
        käynnistys jatkuu Music Assistantissa: raja estäisi senkin. Boksi, jonka Sendspin-sovellus ei ole vieläkään yhteydessä: käynnistys peruutetaan ennen kuin Music Assistant
        estää laitteen pysyvästi. Asetus käy pois ja takaisin päälle; mikään muu ei muutu, ja muut soittimet soivat."""
        from . import tahdistus

        if self._kesken():
            return []                                 # kokeella on oma rajansa
        try:
            await self._lue()
            valmiit = {r.get("player_id") for r in await self._ma("sendspin/calibration/eligible_players") or [] if r.get("adjustable") is True}
            kaikki = [p for p in await self._soittimet() if on_cast(p)]
        except YhdessaVirhe:
            return []
        pois = []
        for p in kaikki:
            pid, s, eid = p["player_id"], ulostulot(p)[1], self._entiteetti(p["player_id"])
            pysaytetty = p.get("playback_state") not in ("playing", "paused") and kesken(eid)
            if s is None or not (p.get("active_output_protocol") == s["output_protocol_id"] or pysaytetty) or not saa(eid):
                continue
            try:
                if pid in valmiit:
                    if tahdistus.hae(self.hass).kesken():
                        continue                      # viive on mittauksen ajan nollassa: sitä ei opita
                    await self._muista_viive(pid, (await self._asetukset(p))["viive_ms"])
                    continue
                avain = f"{s['output_protocol_id']}||protocol||enabled"
                if not saa(eid):
                    continue                          # käynnistettiin juuri uudelleen
                await self._merkitse_katkaisu(pid, avain)
                try:
                    await self._tallenna(pid, avain, False)
                finally:
                    await self._takaisin(pid)
                pois.append(eid)
                _LOGGER.warning("Klevra: laite ei vastannut yhteissoiton käynnistykseen, joten liittäminen peruttiin")
            except YhdessaVirhe:
                continue
        return pois

    async def _kytke(self, pid):
        self._esteet()
        if self._muisti["kesken"] or self._muisti["takaisin"]:
            await self._palauta_vanhat()
        await self._ma("sendspin/calibration/eligible_players")     # vanha Music Assistant selviää ennen muutosta
        p = await self._soitin(pid)
        if p is None or not cast_laite(p):
            raise YhdessaVirhe("ei_loydy")
        if not on_cast(p):
            raise YhdessaVirhe("ei_vastaa")
        self._esteet(p)
        if ulostulot(p)[1] is None:
            p = await self._poista_esto(p)
        a = await self._asetukset(p)
        if a is None or a["paalla"] is None:
            raise YhdessaVirhe("ei_tue")
        self._esteet(p)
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
                    self._jatka_palautusta()
                elif pid in self._muisti["ei_tue"]:
                    koodi = "ei_tue"
            await self._istunto_loppuun()
        if koodi is None:
            await self._viive_takaisin(pid)
        await self._sulje_sovellus(p)
        if koodi:
            raise YhdessaVirhe(koodi)

    async def _viive_takaisin(self, pid):
        ms = self._muisti["viive"].get(pid)
        try:
            p = await self._soitin(pid)
            a = await self._asetukset(p) if p else None
            if ms is not None and a and a["viive_ms"] not in (None, ms):
                await self._ma("config/players/save", player_id=pid, values={f"{ulostulot(p)[1]['output_protocol_id']}||protocol||{VIIVE}": ms})
        except YhdessaVirhe:
            pass                                  # yhteissoitto toimii; viive jää laitteen oletukseen

    async def _tallenna_varmasti(self, pid, avain):
        try:
            await self._tallenna(pid, avain, True)
        except YhdessaVirhe:
            if not await self._palauta(pid, avain):       # vastaus voi hävitä, vaikka asetus ehti muuttua
                self._jatka_palautusta()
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

    def _palautettavaa(self):
        return bool(self._muisti["kesken"] or self._muisti["takaisin"] or self._siirrettavat()) or self._palossa()

    async def kaynnistys(self):
        """Home Assistant käynnistyi: kesken jäänyt muutos palautetaan, vaikka kukaan ei avaisi sivua. Ilman keskeneräistä ei yhtään kutsua.
        Samalla vanha vaimennus siirretään suotimeksi, kun laite ei soi (_siirra)."""
        await self._lue()
        vali = KAYNNISTYS_VALI_S
        while self._palautettavaa():
            if self._palossa() and not self._palo():
                await self.palo(False)        # Home Assistant käynnistyi kesken palohälytyksen
            await self._siirra()
            if not self._kesken() and (not self._palo() or self._muisti["takaisin"]):
                await self._palauta_vanhat()
            if not self._palautettavaa():
                return
            await asyncio.sleep(vali)
            vali = min(vali * 2, KAYNNISTYS_VALI_MAX_S)

    def _jatka_palautusta(self):
        if self._palauttaja is None or self._palauttaja.done():
            self._palauttaja = self.hass.async_create_background_task(self._viive_ja_palautus(), "klevra_yhdessa_palautus")

    async def _viive_ja_palautus(self):
        await asyncio.sleep(KAYNNISTYS_VALI_S)
        await self.kaynnistys()

    async def _palauta_vanhat(self):
        for pid in list(self._muisti["takaisin"]):
            if not self._varmistus_kesken(pid):
                await self._takaisin(pid, 1)
        if self._palo():                      # Cast-yhteys takaisin myös hälytyksessä; koe perutaan vasta sen jälkeen
            return
        for pid, avain in list(self._muisti["kesken"].items()):
            await self._palauta(pid, avain)


def hae(hass):
    if hass.data.get(AVAIN) is None:
        hass.data[AVAIN] = Yhdessa(hass)
    return hass.data[AVAIN]
