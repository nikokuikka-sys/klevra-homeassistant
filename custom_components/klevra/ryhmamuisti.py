"""🔗 Asukkaan kaiutinryhmä muodostuu itsestään uudelleen (lisäosa 1.181.0, 30.12.2026).

Music Assistant 2.11 ei muista ryhmiä: sen tai koko laitteen uudelleenkäynnistyksen jälkeen jokainen kaiutin on yksin, ja kaiutin, jonka yhteys katkesi,
jää ryhmän ulkopuolelle (mitattu Music Assistant 2.11.2:lla). Klevra muistaa ryhmän levyllä ja kokoaa sen, kun kaiuttimet ovat taas yhteydessä.

🔴 Soitto ei ala itsestään: kaiutin liitetään vain, kun koko ryhmä on hiljaa. Kesken soiton palaamisesta päättää ryhmavahti.py.
🔴 Vain katkon jälkeen. Jos ryhmä purkautuu, vaikka kaikki ovat yhteydessä, joku purki sen: ryhmä unohtuu. Erilliseksi jätettyyn kaiuttimeen ei kosketa.
🔴 Irrotettu kaiutin (Klevra tai Home Assistant) jää pois myös silloin, kun jonkun muun jäsenen yhteys on poikki.
🔴 Ei tv-bokseja eikä tv-boksin johtamaa ryhmää: liitos avaisi sovelluksen television ruudulle. Ei hälytyksen, kuulutuksen, mittauksen eikä «Soi yhdessä» -kokeen aikana."""
from __future__ import annotations

import asyncio
import logging
import time

from homeassistant.core import callback
from homeassistant.helpers.storage import Store

from .ryhmavahti import MA, POISSA, RAJA_S, _ryhma, _soi, oma_kaiutin

_LOGGER = logging.getLogger(__name__)
AVAIN = "klevra_ryhmamuisti"
ASETTUU_S = 6                      # kaiuttimet palaavat yksitellen: odotetaan, kunnes muutokset ovat tauonneet
ASETTUU_ENINTAAN_S = 45
ESTE_S = 15                        # hälytys tai mittaus kesken: katsotaan uudelleen
YRITYKSET_S = (30, 120, 600)       # epäonnistunut liitos
KATKO_ENINTAAN_S = 12 * 3600       # näin kauan muista erossa ollut kaiutin ei enää palaa itsestään
RYHMIA = 8


def _kesken(st):
    """Soi tai on tauolla: jono jatkuisi myös liitetyssä kaiuttimessa."""
    return _soi(st) or st is not None and st.state == "paused"


def paivita(jasenet, katkolla, yhdessa, nahty=None, irti=()):
    """Ryhmän uudet jäsenet tai None = ryhmä unohtuu. Puhdas.

    `katkolla` = jäsenet, joiden yhteys on poikki tai palasi juuri, `yhdessa` = ryhmät, joissa on nyt useita,
    `nahty` = {kaiutin: ryhmä, jossa se viimeksi nähtiin}, `irti` = kaiuttimet, jotka joku juuri irrotti."""
    osat = [r for r in yhdessa if set(r) & set(jasenet)]
    if len(osat) > 1:
        osat = [max(osat, key=lambda r: len(set(r) & set(jasenet)))]        # joku jakoi ryhmän: suurin osa jatkaa sitä, muut opitaan omina ryhminään
    ydin = osat[0] if osat else []
    if not katkolla:
        return list(ydin) or None
    muualla = {e for r in yhdessa if r != ydin for e in r}
    # Yhteydessä koko ajan ollut kaiutin on yksin, jos sen viimeisimmästä ryhmästä joku katosi eikä ryhmää jäänyt. Muuten joku irrotti sen.
    jaa = [e for e in jasenet if e not in muualla and (e in ydin or e in katkolla or not ydin and set((nahty or {}).get(e, jasenet)) & {*katkolla, *irti})]
    uudet = [*jaa, *(e for e in ydin if e not in jaa)]
    return uudet if len(uudet) > 1 else None


class Ryhmamuisti:
    def __init__(self, hass, kello=time.time):
        self.hass, self._kello = hass, kello
        self._varasto = Store(hass, 1, "klevra.ryhmamuisti")
        self.ryhmat = []           # [[johtaja, jäsen, …]]
        self._katkolla = {}        # eid → aika, jolloin yhteys katkesi. Poistuu, kun kaiutin on taas ryhmässä tai siitä luovutaan
        self._nahty = {}           # eid → ryhmä, jossa kaiutin viimeksi nähtiin
        self._irrotettu = set()    # joku irrotti kaiuttimen: se ei enää kuulu ryhmään, ellei sitä ole liitetty takaisin
        self._ajastin, self._raja, self._tyo, self._yritys = None, None, None, 0
        self._purut, self._tallessa = [], None

    # ── Elinkaari ──
    async def kaynnista(self):
        d = await self._varasto.async_load() or {}
        self.ryhmat = [r for r in d.get("ryhmat") or [] if isinstance(r, list) and len(r) > 1 and all(isinstance(e, str) for e in r)][:RYHMIA]
        # Home Assistant ei nähnyt, mitä sen ollessa alhaalla tapahtui: jokainen jäsen on kuin katkon jälkeen
        nyt, ajat = self._kello(), d.get("katkolla") if isinstance(d.get("katkolla"), dict) else {}
        self._katkolla = {e: min(nyt, a) if isinstance(a := ajat.get(e), (int, float)) else nyt for r in self.ryhmat for e in r}
        self._purut = [self.hass.bus.async_listen("state_changed", self._tila), self.hass.bus.async_listen("call_service", self._komento)]
        self._pian()

    def lopeta(self):
        for p in self._purut:
            p()
        self._purut = []
        if self._ajastin:
            self._ajastin.cancel()
        if self._tyo:
            self._tyo.cancel()
        self._ajastin = self._tyo = self._raja = None

    def _soitin(self, eid):
        from . import soittovuoro

        return soittovuoro.hae(self.hass).merkinta(eid) is not None

    @callback
    def _tila(self, t):
        eid = str(t.data.get("entity_id") or "")
        if not eid.startswith("media_player."):
            return
        v, u = t.data.get("old_state"), t.data.get("new_state")
        poissa = u is None or u.state in POISSA
        if poissa and any(eid in r for r in self.ryhmat):
            self._katkolla.setdefault(eid, self._kello())
        if (poissa, _kesken(u), _ryhma(u)) != (v is None or v.state in POISSA, _kesken(v), _ryhma(v)) and self._soitin(eid):
            self._yritys = 0
            self._pian()

    @callback
    def _komento(self, t):
        if t.data.get("domain") not in ("media_player", MA) or t.data.get("service") != "unjoin":
            return
        x, kaikki = (t.data.get("service_data") or {}).get("entity_id"), {e for r in self.ryhmat for e in r}
        # Alueelle tai laitteelle annettu irrotus ei kerro kaiutinta: silloin yhtäkään ei liitetä takaisin
        self._irrotettu |= {str(e) for e in (x if isinstance(x, (list, tuple, set)) else [x])} & kaikki if x and x != "all" else kaikki

    def _pian(self, viive=None):
        """Yksi tarkistus, kun muutokset ovat tauonneet, viimeistään ASETTUU_ENINTAAN_S ensimmäisestä."""
        silmukka = self.hass.loop
        if self._raja is None:
            self._raja = silmukka.time() + ASETTUU_ENINTAAN_S
        if self._ajastin:
            self._ajastin.cancel()
        hetki = silmukka.time() + viive if viive is not None else min(silmukka.time() + ASETTUU_S, self._raja)
        self._ajastin = silmukka.call_at(hetki, self._aja)

    @callback
    def _aja(self):
        self._ajastin = self._raja = None
        if self._tyo is not None and not self._tyo.done():
            self._pian()
            return
        self._tyo = self.hass.async_create_background_task(self._tarkista(), "klevra_ryhmamuisti")

    # ── Tarkistus ──
    def _este(self):
        from . import soittovuoro, tahdistus, yhdessa

        y, h = yhdessa.hae(self.hass), getattr(self.hass.data.get("klevra_halytin"), "h", None)
        return soittovuoro.hae(self.hass).este() is not None or y.halytys() or y.kesken() or tahdistus.hae(self.hass).kesken() or getattr(h, "vaihe", None) == "halytys"

    def _tilat(self):
        return {s.entity_id: s for s in self.hass.states.async_all("media_player") if s.state not in POISSA and self._soitin(s.entity_id)}

    def _ryhmat_nyt(self, tilat):
        """Ryhmät, joissa on useita kaiuttimia, johtaja ensin."""
        l = [r for e, s in tilat.items() if len(r := [x for x in _ryhma(s) if self._soitin(x)]) > 1 and r[0] == e]
        # Home Assistantin käynnistyessä jäsenen oma luettelo voi olla vajaa (mitattu): osajoukko ei ole toinen ryhmä
        return [r for r in l if not any(set(r) < set(m) for m in l)]

    def _soitto_alkaa(self, ryhma):
        """Herätys tai ajastettu musiikki on käynnissä jossain näistä: se valitsee huoneensa itse."""
        o = self.hass.data.get("klevra_musiikkiajastus")
        return any({x["id"] for x in s["a"]["kohteet"]} & set(ryhma) for s in getattr(o, "_soitot", {}).values())

    async def _tarkista(self):
        try:
            if self._este():
                self._pian(ESTE_S)              # ryhmät ovat hetken muiden käytössä: ei opita eikä liitetä
                return
            nyt, tilat = self._kello(), self._tilat()
            yhdessa = self._ryhmat_nyt(tilat)
            for e, alkoi in list(self._katkolla.items()):
                if e in tilat and any(e in r for r in yhdessa) or nyt - alkoi > KATKO_ENINTAAN_S:
                    self._katkolla.pop(e)
            irti, self._irrotettu = {e for e in self._irrotettu if not any(e in r for r in yhdessa)}, set()
            uudet = [u for r in ([e for e in r if e not in irti] for r in self.ryhmat) if (u := paivita(r, set(self._katkolla) & set(r), yhdessa, self._nahty, irti))]
            for r in yhdessa:
                if not any(set(r) <= set(u) for u in uudet):
                    uudet = [[e for e in u if e not in r] for u in uudet] + [list(r)]
            uudet = [u for i, u in enumerate(uudet) if len(u) > 1 and not any(set(u) < set(m) or set(u) == set(m) and i > k for k, m in enumerate(uudet))]
            self.ryhmat = uudet[-RYHMIA:]
            koolla = {e for r in yhdessa for e in r}
            self._nahty |= {e: list(r) for r in [*(u for u in self.ryhmat if not set(u) & koolla), *yhdessa] for e in r}
            self._katkolla = {e: a for e, a in self._katkolla.items() if any(e in r for r in self.ryhmat)}
            uusi = {"ryhmat": [list(r) for r in self.ryhmat], "katkolla": dict(self._katkolla)}
            if uusi != self._tallessa:
                await self._varasto.async_save(uusi)
                self._tallessa = uusi
            for r in list(self.ryhmat):
                if set(r) & set(self._katkolla):
                    await self._kokoa(r)
        except Exception as e:  # noqa: BLE001 — virheen tekstissä voi olla soittimen nimi
            _LOGGER.warning("Klevra: kaiutinryhmän tarkistus ei onnistunut (%s)", type(e).__name__)

    async def _kokoa(self, ryhma):
        """Paikalla olevat hiljaiset kaiuttimet samaan ryhmään. Puuttuva liitetään, kun se palaa."""
        from . import ryhmavahti, suojatut, yhdessa as Y

        tilat = self._tilat()
        if sum(e in tilat for e in ryhma) < 2 or any(_kesken(tilat.get(e)) for e in ryhma):
            return
        y = Y.hae(self.hass)
        try:
            tiedot = {e: p for p in await y.soittimet() if (e := y.entiteetti(p["player_id"]))}
        except Y.YhdessaVirhe:
            return self._uudelleen()
        # 🔴 Tilat luetaan vasta tässä, eikä ennen liitosta odoteta mitään: asukas on voinut aloittaa soiton tai irrottaa kaiuttimen haun aikana.
        if ryhma not in self.ryhmat or set(ryhma) & self._irrotettu:
            return self._pian()
        if self._este() or self._soitto_alkaa(ryhma):
            return self._pian(ESTE_S)
        tilat = self._tilat()
        paikalla = [e for e in ryhma if e in tilat]
        if len(paikalla) < 2 or any(_kesken(tilat[e]) for e in paikalla):
            return                              # musiikki soi jossain niistä: liitos alkaisi soittaa uudessa huoneessa
        kelpaa = [e for e in paikalla if e in tiedot and oma_kaiutin(tiedot[e]) and not suojatut.estaa(self.hass, e, "join")]
        for e in paikalla:
            if e not in kelpaa and e in tiedot:
                self._katkolla.pop(e, None)     # tv-boksi: sen käyttäjä päättää
        osat = [r for r in self._ryhmat_nyt(tilat) if set(r) & set(ryhma)]
        if len(osat) > 1 or osat and set(osat[0]) - set(ryhma):
            return self._pian()                 # ryhmät muuttuivat haun aikana: opitaan ensin uudet
        osa = osat[0] if osat else []
        johtaja = osa[0] if osa else next(iter(kelpaa), None)
        muut = [e for e in kelpaa if e != johtaja and e not in osa and e in self._katkolla | dict.fromkeys(ryhma if not osa else ())]
        if johtaja not in kelpaa or not muut:
            return                              # tv-boksin johtamaan ryhmään ei liitetä: liitos avaisi sovelluksen televisiossa
        try:
            async with asyncio.timeout(RAJA_S):
                await suojatut.kutsu(self.hass, "media_player", "join", {"entity_id": johtaja, "group_members": muut}, blocking=True)
            ryhmavahti.hae(self.hass)._oma([johtaja, *muut])        # ei käyttäjän komento
            _LOGGER.info("Klevra: kaiutinryhmä koottiin uudelleen katkon jälkeen (%d kaiutinta)", len(muut) + len(osa or [johtaja]))
        except Exception as e:  # noqa: BLE001
            _LOGGER.warning("Klevra: kaiutinryhmää ei saatu koottua katkon jälkeen (%s)", type(e).__name__)
            self._uudelleen()

    def _uudelleen(self):
        if self._yritys < len(YRITYKSET_S):
            self._pian(YRITYKSET_S[self._yritys])
            self._yritys += 1


def hae(hass):
    if hass.data.get(AVAIN) is None:
        hass.data[AVAIN] = Ryhmamuisti(hass)
    return hass.data[AVAIN]
