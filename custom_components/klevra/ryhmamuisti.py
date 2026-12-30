"""🔗 Asukkaan kaiutinryhmä muodostuu itsestään uudelleen (lisäosa 1.181.0, 30.12.2026).

Music Assistant 2.11 ei muista ryhmiä: sen tai koko laitteen uudelleenkäynnistyksen jälkeen jokainen kaiutin on yksin, ja kaiutin, jonka yhteys katkesi,
jää ryhmän ulkopuolelle (mitattu Music Assistant 2.11.2:lla). Klevra muistaa ryhmän levyllä ja kokoaa sen, kun kaiuttimet ovat taas yhteydessä.

🔴 Soitto ei ala itsestään: kaiutin liitetään vain, kun koko ryhmä on hiljaa. Kesken soiton palaamisesta päättää ryhmavahti.py.
🔴 Vain katkon jälkeen. Jos ryhmä purkautuu, vaikka kaikki ovat yhteydessä, joku purki sen: ryhmä unohtuu. Erilliseksi jätettyyn kaiuttimeen ei kosketa.
🔴 Irrotettu kaiutin (Klevra tai Home Assistant) jää pois myös silloin, kun jonkun muun jäsenen yhteys on poikki.
🔴 Ei tv-bokseja: liitos avaisi sovelluksen television ruudulle. Ei hälytyksen, kuulutuksen, mittauksen eikä «Soi yhdessä» -kokeen aikana."""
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


def paivita(jasenet, katkolla, yhdessa):
    """Ryhmän uudet jäsenet tai None = ryhmä unohtuu. Puhdas.

    `katkolla` = jäsenet, joiden yhteys on poikki tai palasi juuri, `yhdessa` = ryhmät, joissa on nyt useita."""
    osat = [r for r in yhdessa if set(r) & set(jasenet)]
    if len(osat) > 1:
        osat = [max(osat, key=lambda r: len(set(r) & set(jasenet)))]        # joku jakoi ryhmän: suurin osa jatkaa sitä, muut opitaan omina ryhminään
    ydin = osat[0] if osat else []
    if not katkolla:
        return list(ydin) or None
    muualla = {e for r in yhdessa if r != ydin for e in r}
    # Yhteydessä koko ajan ollut kaiutin on yksin vain, jos johtaja katosi eikä ryhmää jäänyt. Muuten joku irrotti sen.
    jaa = [e for e in jasenet if e not in muualla and (e in ydin or e in katkolla or not ydin)]
    uudet = [*jaa, *(e for e in ydin if e not in jaa)]
    return uudet if len(uudet) > 1 else None


class Ryhmamuisti:
    def __init__(self, hass, kello=time.time):
        self.hass, self._kello = hass, kello
        self._varasto = Store(hass, 1, "klevra.ryhmamuisti")
        self.ryhmat = []           # [[johtaja, jäsen, …]]
        self._katkolla = {}        # eid → aika, jolloin yhteys katkesi. Poistuu, kun kaiutin on taas ryhmässä tai siitä luovutaan
        self._irrotettu = set()      # joku irrotti kaiuttimen: se ei enää kuulu ryhmään, ellei sitä ole liitetty takaisin
        self._ajastin, self._raja, self._tyo, self._yritys = None, None, None, 0
        self._purut = []

    # ── Elinkaari ──
    async def kaynnista(self):
        d = await self._varasto.async_load() or {}
        self.ryhmat = [r for r in d.get("ryhmat") or [] if isinstance(r, list) and len(r) > 1 and all(isinstance(e, str) for e in r)][:RYHMIA]
        # Home Assistant ei nähnyt, mitä sen ollessa alhaalla tapahtui: jokainen jäsen on kuin katkon jälkeen
        self._katkolla = {e: self._kello() for r in self.ryhmat for e in r}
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
        x = (t.data.get("service_data") or {}).get("entity_id")
        self._irrotettu |= {str(e) for e in (x if isinstance(x, (list, tuple, set)) else [x] if x else [])} & {e for r in self.ryhmat for e in r}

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

    async def _tarkista(self):
        try:
            if self._este():
                self._pian(ESTE_S)              # ryhmät ovat hetken muiden käytössä: ei opita eikä liitetä
                return
            ennen, nyt = [list(r) for r in self.ryhmat], self._kello()
            tilat = self._tilat()
            yhdessa = [r for e, s in tilat.items() if len(r := [x for x in _ryhma(s) if self._soitin(x)]) > 1 and r[0] == e]
            # Home Assistantin käynnistyessä jäsenen oma luettelo voi olla vajaa (mitattu): osajoukko ei ole toinen ryhmä
            yhdessa = [r for r in yhdessa if not any(set(r) < set(m) for m in yhdessa)]
            for e, alkoi in list(self._katkolla.items()):
                if e in tilat and any(e in r for r in yhdessa) or e not in tilat and nyt - alkoi > KATKO_ENINTAAN_S:
                    self._katkolla.pop(e)
            irti, self._irrotettu = {e for e in self._irrotettu if not any(e in r for r in yhdessa)}, set()
            uudet = [u for r in ([e for e in r if e not in irti] for r in self.ryhmat) if (u := paivita(r, set(self._katkolla) & set(r), yhdessa))]
            for r in yhdessa:
                if not any(set(r) <= set(u) for u in uudet):
                    uudet = [[e for e in u if e not in r] for u in uudet] + [list(r)]
            self.ryhmat = [u for u in uudet if len(u) > 1][-RYHMIA:]
            self._katkolla = {e: a for e, a in self._katkolla.items() if any(e in r for r in self.ryhmat)}
            if self.ryhmat != ennen:
                await self._varasto.async_save({"ryhmat": self.ryhmat})
            for r in list(self.ryhmat):
                if set(r) & set(self._katkolla):
                    await self._kokoa(r, tilat, yhdessa)
        except Exception as e:  # noqa: BLE001 — virheen tekstissä voi olla soittimen nimi
            _LOGGER.warning("Klevra: kaiutinryhmän tarkistus ei onnistunut (%s)", type(e).__name__)

    async def _kokoa(self, ryhma, tilat, yhdessa):
        """Paikalla olevat hiljaiset kaiuttimet samaan ryhmään. Puuttuva liitetään, kun se palaa."""
        from . import suojatut, yhdessa as Y

        paikalla = [e for e in ryhma if e in tilat]
        if len(paikalla) < 2 or any(_kesken(tilat[e]) for e in paikalla):
            return                              # musiikki soi jossain niistä: liitos alkaisi soittaa uudessa huoneessa
        y = Y.hae(self.hass)
        try:
            tiedot = {e: p for p in await y.soittimet() if (e := y.entiteetti(p["player_id"]))}
        except Y.YhdessaVirhe:
            return self._uudelleen()
        kelpaa = [e for e in paikalla if e in tiedot and oma_kaiutin(tiedot[e]) and not suojatut.estaa(self.hass, e, "join")]
        for e in paikalla:
            if e not in kelpaa and e in tiedot:
                self._katkolla.pop(e, None)     # tv-boksi: sen käyttäjä päättää
        osa = next((r for r in yhdessa if set(r) & set(ryhma)), None)
        johtaja = osa[0] if osa else next(iter(kelpaa), None)
        muut = [e for e in kelpaa if e != johtaja and e not in (osa or []) and len(_ryhma(tilat[e])) <= 1]
        if johtaja is None or not muut or self._este():
            return
        try:
            async with asyncio.timeout(RAJA_S):
                await suojatut.kutsu(self.hass, "media_player", "join", {"entity_id": johtaja, "group_members": muut}, blocking=True)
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
