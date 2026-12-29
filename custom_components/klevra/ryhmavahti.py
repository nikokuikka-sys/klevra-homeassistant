"""🔊 YHTEISSOITTO EI KATKEA MUILTA, KUN YKSI LAITE LÄHTEE (Niko 28.12.2026 klo 13.40: «kun musiikki katkesi olohuoneessa, se katkesi myös makuuhuoneessa»).

Tahdistetussa ryhmässä yksi soitin on johtaja, ja jono on sen. Kun tv-boksin käyttäjä vaihtaa kanavaa, boksi sulkee Sendspin-sovelluksen. Music
Assistant 2.11 purkaa silloin johtajan ryhmän ja pysäyttää kaikki muutkin. Johtajan jono säilyy, joten se voidaan siirtää jäsenelle
(music_assistant.transfer_queue): musiikki jatkuu samasta kohdasta (todettu Music Assistant 2.11:llä ja kahdella koelaitteella).

🔴 Lähteneeseen laitteeseen ei lähetetä mitään: sen käyttäjä katsoo jo muuta. Se jää pois ryhmästä, eikä sitä käynnistetä uudelleen.
🔴 Vain kun kukaan ei ole pyytänyt pysäytystä: tauko ja pysäytys säilyttävät ryhmän, ja soittimen komento KOMENTO_S:n sisällä estää siirron.
🔴 Tavallinen kaiutin johtajana (Niko 29.12.2026: «jos jostain kaiuttimesta häviää virta, musiikki sammuu kaikista»): Music Assistant 2.11 pysäyttää koko
   ryhmän myös silloin, kun johtajakaiutin sammutetaan tai sen yhteys katkeaa. Musiikki jatkuu muissa samasta kohdasta, kun johtaja on todella poissa
   verkosta. Pysähtynyt mutta tavoitettava kaiutin ei riitä: sen on voinut pysäyttää käyttäjä Music Assistantissa.
🔴 Boksi sammutetaan kaukosäätimestä (Niko 29.12.2026: «kun sammutin Elisa Viihteen, kaikki musiikki loppui»). Oikealla Music Assistant 2.11.2:lla mitattu järjestys:
   boksin sovellus sulkeutuu → johtaja lähtee ryhmästä ja kaikki hiljenevät alle 0,2 s:ssa, ja loput jäävät ryhmäksi, jolla on uusi johtaja. Boksi voi ennen sitä
   lähettää pysäytyksen tai tauon: silloin koko ryhmä pysähtyy ensin ehjänä. Se erotetaan käyttäjän tauosta siitä, että boksi lähtee LAHTO_S:n sisällä (sovellus kiinni,
   poissa verkosta tai boksin oma Android TV -yhteys kertoo sen sammuneen; `_sammui`) eikä kukaan ole pyytänyt pysäytystä Home Assistantissa. Muuten musiikki pysyy tauolla.
🔴 Boksi ei johda, jos ryhmässä on kaiutin, jota kukaan ei sammuta kaukosäätimestä (`johtajaksi`): silloin sen lähtö ei hiljennä muita hetkeksikään.
🔴 Tavallinen kaiutin (vain Sendspin, ei tv-boksi) palaa itsestään ryhmään, jos se katosi verkosta kesken yhteissoiton, palaa PALUU_S:n sisällä, muut
   soivat yhä eikä kukaan ole ohjannut sitä välissä. Tv-boksi ei palaa koskaan itsestään: sen käyttäjä katsoo muuta.
🔴 Ei palohälytyksen eikä kuulutuksen aikana. Yksi yritys kerrallaan, ei uusintaa.
"""
from __future__ import annotations

import asyncio
import logging
import time

_LOGGER = logging.getLogger(__name__)

AVAIN = "klevra_ryhmavahti"
MA = "music_assistant"
KOMENTO_S = 8            # soittimen komento näin tuoreena: muutos on käyttäjän oma
PURKU_S = 4              # toisto loppuu ja ryhmä tyhjenee eri tapahtumissa
LAHTO_S = 10             # tv-boksi: pysäytyksestä sammumiseen. Pidempi väli voi olla käyttäjän oma tauko ja television sammutus sen jälkeen
VAHTAA_S, KIERROKSIA = 0.5, 20
ODOTUS_S = 1.5           # Music Assistant ehtii päivittää kaikki soittimet
RAJA_S = 20
SEURANTA_S = 2           # Sendspinin tila luetaan näin usein käynnistyksen ajan: VAHTI_S + tämä jää alle Music Assistantin rajan
SELVA_S = 6              # näin kauan käynnistyksestä ennen kuin «ei käytä Sendspiniä» uskotaan
UUSI_S = 2               # pysäytetty käynnistys jatkuu: Music Assistant ehtii ottaa laitteen taas käyttöön
PALUU_S = 1800           # näin pitkän katkon jälkeen huoneessa voi olla jo muu tilanne
KATKO_S = 30             # ryhmästä poistuminen ja yhteyden katkeaminen näkyvät eri tapahtumissa
MUUT_ULOSTULOT = ("chromecast", "airplay", "airplay_receiver", "dlna")
POISSA = ("unavailable", "unknown")
#: Nämä voivat käynnistää boksissa Sendspin-sovelluksen. Vastaamaton käynnistys perutaan (yhdessa.vahdi).
KAYNNISTAA = ("join", "play_media", "play_index", "transfer_queue", "media_play", "media_play_pause", "play_announcement")
#: Näiden jälkeen seuraava komento käynnistää laitteen uudelleen.
LOPETTAA = ("unjoin", "media_stop", "media_pause", "turn_off", "clear_playlist")
#: Kappaleen vaihto ei ole pysäytys: jos boksi sammuu heti sen jälkeen, muut jatkavat.
EI_PYSAYTA = ("media_next_track", "media_previous_track", "media_seek", "media_play")
SAMALLA_S = 3            # boksin oma sammutustieto voi tulla näin paljon ennen pysähtymistä. Aiemmin sammutettu televisio ei selitä taukoa
#: Nämä eivät muuta sitä, mikä soi ja missä.
#: Kappaleen vaihto ei ole pysäytys: jos boksi sammuu heti sen jälkeen, muut jatkavat.
EI_PYSAYTA = ("media_next_track", "media_previous_track", "media_seek", "media_play")
SAMALLA_S = 3            # boksin oma sammutustieto voi tulla näin paljon ennen pysähtymistä. Aiemmin sammutettu televisio ei selitä taukoa
SIVUUTA = ("volume_", "shuffle_", "repeat_", "get_", "search", "browse")


def _ryhma(st):
    r = st.attributes.get("group_members") if st is not None else None
    return [x for x in r if isinstance(x, str)] if isinstance(r, (list, tuple)) else []


def _soi(st):
    return st is not None and st.state in ("playing", "buffering")


def oma_jono(st):
    """Soiko Music Assistantin oma jono? Muun lähteen (puhelimen Spotify, television ääni) aikana jono on vain jäänne."""
    return st.attributes.get("app_id") == MA and not str(st.attributes.get("media_content_id") or "").startswith("spotify_connect")


def oma_kaiutin(p):
    """Onko soitin tavallinen Sendspin-kaiutin (Klevran kaiutin, ohjauspaneeli)? Vain varma tieto kelpaa: muu ulostulo tarkoittaa televisiota tai boksia. Puhdas."""
    laajat = {str(o.get("protocol_domain") or "") for o in p.get("output_protocols") or [] if isinstance(o, dict)}
    return p.get("type") == "player" and p.get("available") is not False and not any(x.startswith(MUUT_ULOSTULOT) for x in laajat) \
        and ("sendspin" in laajat or str(p.get("provider") or "").startswith("sendspin"))


def lahteneet(ennen, nyt):
    """Jäsenet, jotka puuttuvat yhä soivasta ryhmästä. Puhdas."""
    return [x for x in ennen if x not in nyt] if len(nyt) >= 1 else []


class Ryhmavahti:
    def __init__(self, hass, kello=time.monotonic):
        self.hass, self._kello = hass, kello
        self._ryhmat = {}        # johtaja → {"jasenet": [eid], "loppui": aika | None, "jono": bool}
        self._komennot = {}      # eid | "*" → aika
        self._pysaytykset = {}   # samat ilman kappaleen vaihtoa ja jatkamista
        self._kaynnistys = {}    # eid → aika, jolloin laitteen oma käynnistys alkoi
        self._uusiksi = set()    # pysäytetty tai lähtenyt käynnistyksen jälkeen: seuraava komento on uusi käynnistys, jos Sendspin ehti yhdistyä
        self._muualla = {}       # eid → aika, jolloin soivan laitteen nähtiin viimeksi EI käyttävän Sendspiniä
        self._sendspin, self._yhdistyi = {}, {}     # eid → aika, jolloin Sendspin nähtiin viimeksi käytössä / yhdistyneenä
        self._seuranta, self._seuraa_asti = False, 0.0
        self._soineet = set()
        self.pudonneet = {}      # laite, joka lähti itse → aika
        self._poissa = {}        # eid → aika, jolloin yhteys katkesi (poissa yhä)
        self._paluu = {}         # eid → aika, jolloin yhteys palasi viimeksi
        self._katko = {}         # eid → {"aika", "ryhma"}: katosi kesken yhteissoiton, saa palata kerran
        self._cast = set()       # kerran nähty tv-boksi on aina tv-boksi, vaikka sen Cast-tieto puuttuisi hetken
        self._tyot, self._lopetus = set(), []

    # ── Kuuntelu ──
    def kaynnista(self):
        from homeassistant.core import callback

        @callback
        def tila(t):
            if str(t.data.get("entity_id") or "").startswith("media_player."):
                self._tila(t.data["entity_id"], t.data.get("new_state"))

        @callback
        def komento(t):
            self._komento(t.data.get("domain"), str(t.data.get("service") or ""), t.data.get("service_data") or {})

        self._lopetus = [self.hass.bus.async_listen("state_changed", tila), self.hass.bus.async_listen("call_service", komento)]
        for st in self.hass.states.async_all("media_player"):
            self._tila(st.entity_id, st)

    def lopeta(self):
        for f in self._lopetus:
            f()
        for t in list(self._tyot):
            t.cancel()
        self._lopetus, self._ryhmat = [], {}

    def _komento(self, domain, palvelu, d):
        if domain not in ("media_player", MA) or palvelu.startswith(SIVUUTA):
            return
        kohteet = set()
        for avain in ("entity_id", "group_members", "source_player"):
            x = d.get(avain)
            kohteet |= {str(y) for y in (x if isinstance(x, (list, tuple, set)) else [x] if x else [])}
        nyt = self._kello()
        self._kirjaa_kaynnistys(palvelu, kohteet or {"*"}, nyt)
        for e in kohteet or {"*"}:          # huone tai laite kohteena: koskee varmuuden vuoksi kaikkia
            self._komennot[e] = nyt
            if palvelu not in EI_PYSAYTA:
                self._pysaytykset[e] = nyt
            self.pudonneet.pop(e, None)     # käyttäjä otti laitteen taas käyttöön
            self._katko.pop(e, None)        # 🔴 käyttäjä päätti itse: ei paluuta itsestään
        if "*" in self._komennot or "all" in kohteet:
            self._katko.clear()
        self._komennot = {k: v for k, v in self._komennot.items() if nyt - v < KOMENTO_S}
        self._pysaytykset = {k: v for k, v in self._pysaytykset.items() if k in self._komennot and nyt - v < KOMENTO_S}

    def _kirjaa_kaynnistys(self, palvelu, kohteet, nyt):
        """Sendspinin käynnistyksen aika laitekohtaisesti.

        Music Assistant 2.11 ei peru käynnistystä pysäytyksessä eikä kappaleen vaihdossa: raja MA_KAYNNISTYS_S lasketaan ensimmäisestä käynnistyksestä. Aika
        alkaa siksi alusta vain, kun raja on ohi, laitteen nähtiin soivan muulla kuin Sendspinillä tai Sendspin ehti yhdistyä ennen pysäytystä tai putoamista."""
        from . import yhdessa

        kaikki = {e for e in kohteet if e not in ("*", "all")}
        if len(kaikki) < len(kohteet):       # huone tai laite kohteena: koskee varmuuden vuoksi kaikkia
            kaikki |= {st.entity_id for st in self.hass.states.async_all("media_player") if self._merkinta(st.entity_id) is not None}
        if palvelu in LOPETTAA:
            self._uusiksi |= kaikki
        if palvelu not in KAYNNISTAA:
            return
        for e in list(kaikki):
            kaikki |= set(_ryhma(self.hass.states.get(e)))      # soitto johtajalle käynnistää koko ryhmän
        self._kaynnistys = {e: a for e, a in self._kaynnistys.items() if nyt - a < 2 * yhdessa.MA_KAYNNISTYS_S}
        for e in kaikki:
            vanha = self._kaynnistys.get(e)
            yhdistyi = vanha is not None and self._yhdistyi.get(e, -1e9) >= vanha
            if vanha is None or nyt - vanha >= yhdessa.MA_KAYNNISTYS_S or self._muualla.get(e, -1e9) >= vanha + SELVA_S and self._sendspin.get(e, -1e9) < vanha \
                    or yhdistyi and (e in self._uusiksi or e in self.pudonneet):
                self._kaynnistys[e] = nyt
            self._uusiksi.discard(e)
        for odotus in {max(yhdessa.VAHTI_S - (nyt - self._kaynnistys[e]), min(yhdessa.VAHTI_S, UUSI_S)) for e in kaikki}:
            self._aja(self._vahdi_kaynnistys(odotus))
        self._seuraa_asti = nyt + yhdessa.VAHTI_S
        if not self._seuranta:
            self._seuranta = True
            self._aja(self._seuraa())

    async def _seuraa(self):
        """Mitkä laitteet käynnistyvät Sendspinillä ja mitkä ehtivät yhdistyä. Vain VAHTI_S käynnistyksestä."""
        from . import yhdessa

        try:
            while self._kello() < self._seuraa_asti:
                await asyncio.sleep(SEURANTA_S)
                try:
                    kaynnissa, yhdistyneet = await yhdessa.hae(self.hass).sendspin_tila()
                    tiedetaan = True
                except yhdessa.YhdessaVirhe:
                    kaynnissa, yhdistyneet, tiedetaan = set(self._kaynnistys), set(), False       # ei tiedetä: ensimmäinen aika pysyy
                nyt = self._kello()
                self._sendspin.update(dict.fromkeys(kaynnissa, nyt))
                if tiedetaan:       # pysäytetty laite ei kerro, käynnistyikö se Sendspinillä
                    self._muualla.update({e: nyt for e in self._kaynnistys if e not in kaynnissa | self._uusiksi and e not in self.pudonneet})
                self._yhdistyi.update(dict.fromkeys(yhdistyneet, nyt))
        finally:
            self._seuranta = False

    def _kesken(self, eid):
        """Sendspin on nähty käynnistymässä, eikä se ole yhdistynyt sen jälkeen."""
        a = self._kaynnistys.get(eid)
        return a is not None and self._sendspin.get(eid, -1e9) >= a > self._yhdistyi.get(eid, -1e9)

    def _kaynnistys_vanha(self, eid):
        """Alkoiko laitteen oma käynnistys VAHTI_S sitten? Ei tiedetä tai lähti itse → ei peruta."""
        from . import yhdessa

        a = self._kaynnistys.get(eid)
        return a is not None and eid not in self.pudonneet and self._kello() - a >= yhdessa.VAHTI_S - 0.5

    async def _vahdi_kaynnistys(self, odotus):
        from . import yhdessa

        await asyncio.sleep(odotus)
        for eid in await yhdessa.hae(self.hass).vahdi(self._kaynnistys_vanha, self._kesken):
            if eid:
                self.pudonneet[eid] = self._kello()     # musiikki ei etsi sitä uudelleen
                self._kaynnistys.pop(eid, None)         # Music Assistantin odotus peruttiin: seuraava on uusi käynnistys

    def _pyydetty(self, eidt, lahto=False):
        """Ohjasiko joku näitä juuri? `lahto`: kun boksi lähtee, vain pysäyttävä komento estää jatkamisen."""
        from . import tahdistus

        if tahdistus.hae(self.hass).kesken():
            return True                     # mittaus ryhmittää ja pysäyttää kaiuttimet tarkoituksella, ja palauttaa ne itse
        nyt = self._kello()
        komennot = self._pysaytykset if lahto else self._komennot
        return any(nyt - komennot.get(e, -1e9) < KOMENTO_S for e in (*eidt, "*", "all"))

    def _merkinta(self, eid):
        from . import soittovuoro

        return soittovuoro.hae(self.hass).merkinta(eid)

    def _tila(self, eid, st):
        ryhma, nyt = _ryhma(st), self._kello()
        if _soi(st):
            self._soineet.add(eid)
        elif eid in self._soineet:
            self._soineet.discard(eid)
            self._uusiksi.add(eid)
        if st is not None and st.state in POISSA:
            self._poissa.setdefault(eid, nyt)
        elif eid in self._poissa:
            self._poissa.pop(eid)
            self._paluu[eid] = nyt
            if eid in self._katko:
                self._aja(self._palauta(eid))
        if len(ryhma) > 1 and eid in ryhma:
            self.pudonneet.pop(eid, None)
            self._katko.pop(eid, None)
        oma = self._ryhmat.get(eid)
        if _soi(st) and len(ryhma) > 1 and ryhma[0] == eid:
            if self._merkinta(eid) is None:
                return
            if oma:
                pois = lahteneet(oma["jasenet"], ryhma)
                if pois and not self._pyydetty([eid, *pois]):
                    self._merkitse(pois, ryhma)
            self._ryhmat[eid] = {"jasenet": ryhma[1:], "loppui": None, "jono": oma_jono(st)}
            return
        if oma is None:
            return
        if _soi(st):                        # johtaja soi yksin: viimeinen jäsen lähti
            self._ryhmat.pop(eid)
            if not self._pyydetty([eid, *oma["jasenet"]]) and len(ryhma) <= 1:
                self._merkitse(oma["jasenet"], [eid])
            return
        if len(ryhma) > 1:                  # tauko, pysäytys tai listan loppu: ryhmä on tallella
            if oma["loppui"] is None:
                oma["loppui"], oma["pyydetty"] = nyt, self._pyydetty([eid, *oma["jasenet"]], lahto=True)
                if oma["jono"]:
                    self._aja(self._vahdi_lahto(eid, oma))
            return
        self._ryhmat.pop(eid)
        vali = 0 if oma["loppui"] is None else nyt - oma["loppui"]
        if vali > LAHTO_S or oma.get("pyydetty") or self._pyydetty([eid, *oma["jasenet"]], lahto=True):
            return
        self._aja(self._jatka(eid, oma["jasenet"], oma["jono"], tauko=oma if vali > PURKU_S else None))

    def _aja(self, tyo):
        t = self.hass.async_create_background_task(tyo, "klevra_ryhmavahti")
        self._tyot.add(t)
        t.add_done_callback(self._tyot.discard)

    def _merkitse(self, eidt, ryhma):
        """Tv-boksi, joka on yhä olemassa ja vaiti, on lähtenyt. Verkosta kadonnut kaiutin saa palata."""
        async def tarkista():
            await asyncio.sleep(ODOTUS_S)
            cast = await self._cast_soittimet()
            for e in eidt:
                st = self.hass.states.get(e)
                if e in cast and not _soi(st) and len(_ryhma(st)) <= 1 and not self._pyydetty([e]):
                    self.pudonneet[e] = self._kello()
                elif e not in cast and not self._pyydetty([e]) and len(_ryhma(st)) <= 1 and (e in self._poissa or self._kello() - self._paluu.get(e, -1e9) < KATKO_S):
                    self._katko[e] = {"aika": self._kello(), "ryhma": list(ryhma)}
                    if st is not None and st.state not in POISSA:
                        await self._palauta(e)          # palasi jo
        self._aja(tarkista())

    async def _cast_soittimet(self):
        """{entity_id} soittimista, joilla on Google Cast -ulostulo. Virhe → tyhjä: silloin mitään ei tehdä."""
        from . import yhdessa

        y = yhdessa.hae(self.hass)
        try:
            self._cast |= {eid for p in await y.soittimet() if yhdessa.ulostulot(p)[0] is not None and (eid := y.entiteetti(p["player_id"]))}
        except yhdessa.YhdessaVirhe:
            return set()
        return set(self._cast)

    # ── Paluu katkon jälkeen ──
    async def _palauta(self, eid):
        """Katkenneen kaiuttimen yksi paluuyritys siihen ryhmään, josta se katosi."""
        from . import suojatut, yhdessa

        k = self._katko.get(eid)
        await asyncio.sleep(ODOTUS_S)
        if k is None or self._katko.get(eid) is not k:
            return
        if not self._vapaa(eid) and (st := self.hass.states.get(eid)) is not None and st.state in POISSA:
            return                          # katkesi heti uudelleen: odotetaan seuraavaa paluuta
        self._katko.pop(eid, None)
        johtaja = next((e for e in self._ryhmat if e in k["ryhma"] and _soi(self.hass.states.get(e))), None) \
            or next((e for e in k["ryhma"] if _soi(self.hass.states.get(e)) and _ryhma(self.hass.states.get(e))[:1] in ([], [e])), None)
        if johtaja is None or not self._vapaa(eid) or self._kello() - k["aika"] > PALUU_S or not oma_jono(self.hass.states.get(johtaja)):
            return
        y = yhdessa.hae(self.hass)
        try:
            p = next((x for x in await y.soittimet() if y.entiteetti(x["player_id"]) == eid), None)
        except yhdessa.YhdessaVirhe:
            return
        if p is None or eid in self._cast or not oma_kaiutin(p) or self._este([eid]) or suojatut.estaa(self.hass, eid, "media_play"):
            return
        try:
            async with asyncio.timeout(RAJA_S):
                await suojatut.kutsu(self.hass, "media_player", "join", {"entity_id": johtaja, "group_members": [eid]}, blocking=True)
            self._oma([johtaja, eid])
            _LOGGER.info("Klevra: kaiutin palasi yhteissoittoon katkon jälkeen")
        except Exception as e:  # noqa: BLE001 — virheen tekstissä voi olla soittimen nimi
            _LOGGER.warning("Klevra: kaiutin ei palannut yhteissoittoon (%s)", type(e).__name__)

    # ── Siirto ──
    def _vapaa(self, eid):
        st = self.hass.states.get(eid)
        return st is not None and st.state not in POISSA and not _soi(st) and len(_ryhma(st)) <= 1

    def _jatkaja(self, eid, jasenet):
        """Voiko musiikki jatkua tästä? Music Assistant jättää loput joskus valmiiksi ryhmäksi, jolla on uusi johtaja: silloin siirretään sille."""
        st = self.hass.states.get(eid)
        ryhma = _ryhma(st)
        return self._vapaa(eid) or st is not None and st.state not in POISSA and not _soi(st) and ryhma[:1] == [eid] and set(ryhma) <= set(jasenet)

    def _poissa_verkosta(self, eid):
        st = self.hass.states.get(eid)
        return st is None or st.state in POISSA or self._kello() - self._paluu.get(eid, -1e9) < KATKO_S

    def _este(self, eidt, lahto=False):
        from . import soittovuoro, yhdessa

        y = yhdessa.hae(self.hass)
        return soittovuoro.hae(self.hass).este() is not None or y.halytys() or y.kesken() or self._pyydetty(eidt, lahto)

    async def _sammui(self, johtaja, oma):
        """🔴 Todiste siitä, että tauolla ollut boksi sammui: poissa verkosta, oma Android TV -yhteys kiinni pysähtymisen aikaan tai Sendspin-sovellus sulkeutui tauon aikana.
        Pelkkä poistuminen ryhmästä ei riitä: käyttäjä voi poistaa boksin ryhmästä Music Assistantissa."""
        from . import yhdessa

        st = self.hass.states.get(johtaja)
        if st is None or st.state in POISSA:
            return True
        y = yhdessa.hae(self.hass)
        try:
            p = next((x for x in await y.soittimet() if y.entiteetti(x["player_id"]) == johtaja), None)
            return p is not None and (y.sammui(p, self._kello() - oma["loppui"] + SAMALLA_S) or oma.get("yhteydessa") is True and johtaja not in (await y.sendspin_tila())[1])
        except yhdessa.YhdessaVirhe:
            return False

    async def _vahdi_lahto(self, johtaja, oma):
        """Koko ryhmä pysähtyi ehjänä, eikä kukaan pyytänyt sitä. Jos boksi sammui samalla, se irrotetaan ryhmästä, ja muut jatkavat (`_jatka`)."""
        from . import suojatut, yhdessa

        y, p = yhdessa.hae(self.hass), None
        for _ in range(KIERROKSIA):
            await asyncio.sleep(VAHTAA_S)
            if self._ryhmat.get(johtaja) is not oma or oma["loppui"] is None or self._este([johtaja, *oma["jasenet"]], lahto=True):
                return                      # ryhmä purkautui itse, musiikki soi taas, joku ohjasi sitä tai hälytys alkoi
            if p is None:
                try:
                    p = next((x for x in await y.soittimet() if y.entiteetti(x["player_id"]) == johtaja), {})
                except yhdessa.YhdessaVirhe:
                    continue
            if not p or yhdessa.ulostulot(p)[0] is None:
                return                      # vain tv-boksi
            if "yhteydessa" not in oma:
                try:
                    oma["yhteydessa"] = johtaja in (await y.sendspin_tila())[1]
                except yhdessa.YhdessaVirhe:
                    pass
            if self._ryhmat.get(johtaja) is not oma:
                return
            if not y.sammui(p, self._kello() - oma["loppui"] + SAMALLA_S):
                continue
            self._ryhmat.pop(johtaja)      # oma irrotus ei ole käyttäjän pysäytys
            try:
                async with asyncio.timeout(RAJA_S):
                    await suojatut.kutsu(self.hass, "media_player", "unjoin", {"entity_id": johtaja}, blocking=True)
            except Exception as e:  # noqa: BLE001 — virheen tekstissä voi olla soittimen nimi
                _LOGGER.warning("Klevra: sammunut boksi ei irronnut ryhmästä (%s)", type(e).__name__)
                return
            self._oma([johtaja])
            await self._jatka(johtaja, oma["jasenet"], oma["jono"])
            return

    async def johtajaksi(self, johtaja, jasenet):
        """(johtaja, jäsenet) uudelle ryhmälle. Tv-boksi vaihtuu jäseneksi, jos mukana on tavallinen kaiutin eikä kumpikaan soi: boksin sammutus ei silloin hiljennä muita."""
        from . import yhdessa

        st = self.hass.states.get(johtaja)
        if st is None or _soi(st) or st.state == "paused" or len(_ryhma(st)) > 1 or len(jasenet) < 1:
            return johtaja, jasenet         # soiva tai tauolla oleva jono on johtajan oma
        y = yhdessa.hae(self.hass)
        try:
            p = {e: x for x in await y.soittimet() if (e := y.entiteetti(x["player_id"]))}
        except yhdessa.YhdessaVirhe:
            return johtaja, jasenet
        if johtaja not in p or yhdessa.ulostulot(p[johtaja])[0] is None:
            return johtaja, jasenet
        uusi = next((e for e in jasenet if e in p and oma_kaiutin(p[e]) and self._vapaa(e) and self.hass.states.get(e).state != "paused"), None)
        return (uusi, [johtaja, *(e for e in jasenet if e != uusi)]) if uusi else (johtaja, jasenet)

    async def _jatka(self, johtaja, jasenet, jono, tauko=None):
        from . import soittovuoro, suojatut

        await asyncio.sleep(ODOTUS_S)
        kaikki = [johtaja, *jasenet]
        cast = await self._cast_soittimet()
        st = self.hass.states.get(johtaja)
        boksi = johtaja in cast or johtaja in self._cast
        if not boksi and (tauko or not self._poissa_verkosta(johtaja)) or _soi(st) or len(_ryhma(st)) > 1 or self._este(kaikki, lahto=True):
            return
        if tauko and not await self._sammui(johtaja, tauko):
            return
        if boksi:
            self.pudonneet[johtaja] = self._kello()
        if not jono:
            return                          # puhelimen Spotify tai muu lähde: jonossa on vanhaa musiikkia
        # Klevran oma kaiutin johtajaksi ennen toista tv-boksia: sitä ei kukaan vaihda kanavalta toiselle.
        vapaat = sorted((e for e in jasenet if self._jatkaja(e, jasenet)), key=lambda e: e in cast)
        if any(_soi(self.hass.states.get(e)) for e in jasenet):
            return                          # Music Assistant siirsi johtajuuden itse
        vapaat = [e for e in vapaat if not suojatut.estaa(self.hass, e, "media_play")]
        if not vapaat or not await self._jono_tallella(johtaja) or self._este(kaikki, lahto=True):
            return
        try:
            async with asyncio.timeout(RAJA_S):
                await suojatut.kutsu(self.hass, MA, "transfer_queue", {"entity_id": vapaat[0], "source_player": johtaja, "auto_play": True}, blocking=True)
                self._oma([johtaja, *vapaat])
                muut = [e for e in vapaat[1:] if e not in _ryhma(self.hass.states.get(vapaat[0]))]
                if muut and soittovuoro.hae(self.hass).este() is None:
                    await suojatut.kutsu(self.hass, "media_player", "join", {"entity_id": vapaat[0], "group_members": muut}, blocking=True)
                    self._oma(vapaat)
            if boksi:
                self.pudonneet[johtaja] = self._kello()
            else:                           # virta tai yhteys palaa: kaiutin saa liittyä takaisin kerran, kuten jäsenkin
                self._katko[johtaja] = {"aika": self._kello(), "ryhma": list(jasenet)}
                if (st := self.hass.states.get(johtaja)) is not None and st.state not in POISSA:
                    self._aja(self._palauta(johtaja))
            _LOGGER.info("Klevra: yhteissoitto jatkuu muissa kaiuttimissa, yksi laite lähti")
        except Exception as e:  # noqa: BLE001 — virheen tekstissä voi olla soittimen nimi
            _LOGGER.warning("Klevra: yhteissoitto ei jatkunut muissa kaiuttimissa (%s)", type(e).__name__)

    def _oma(self, eidt):
        """Oma komento ei ole käyttäjän pysäytys."""
        for e in eidt:
            self._komennot.pop(e, None)
            self._pysaytykset.pop(e, None)

    async def _jono_tallella(self, eid):
        """Johtajan jono: pysähtynyt ja siinä on kappaleita. Tyhjän jonon siirto tyhjentäisi vain kohteen jonon."""
        from . import yhdessa

        m = self._merkinta(eid)
        if m is None:
            return False
        try:
            q = await yhdessa.hae(self.hass).jono(m.unique_id)
        except yhdessa.YhdessaVirhe:
            return False
        return isinstance(q, dict) and q.get("state") != "playing" and int(q.get("items") or 0) > 0 and q.get("current_item") is not None


def hae(hass):
    if hass.data.get(AVAIN) is None:
        hass.data[AVAIN] = Ryhmavahti(hass)
    return hass.data[AVAIN]
