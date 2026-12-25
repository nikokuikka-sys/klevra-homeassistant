"""🧖 Saunatila kestää Home Assistantin uudelleenkäynnistyksen (Niko 25.12.2026: HA oli 5 min virroitta saunan aikana).

Ilman tätä: saunatilan merkki `…_liike` ja `valot lopuksi` alkavat sammutettuina (`initial_state: false`), turva-ajan viive katoaa, ja jos
sauna ehti jäähtyä katkon aikana, lämpöraja ei laukea ja saunan ajaksi tauotetut automaatiot jäävät pois. Lisäosa kirjaa itse, että saunatila on
käynnissä, ja käynnistyksessä palauttaa sen: jäähtyneessä saunassa ajaa lopun (`…_pois`), muuten jatkaa jäljellä olevan turva-ajan.
Kaikki tieto luetaan saunatilan omista automaatioista; omia rajoja ei keksitä."""
import logging
import time
from collections import deque

from homeassistant.const import EVENT_HOMEASSISTANT_STARTED
from homeassistant.core import Context, callback
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.storage import Store

_LOGGER = logging.getLogger(__name__)
ALKU = "klevra_psaunatila"
VALOT = "klevra_psaunavalot"
ODOTA_ANTURIA_S = 15
ANTURIA_YRITYKSIA = 40          # 10 min: sama kuin pohjan «anturi ei vastaa → saunatila päättyy»
ENINTAAN_S = 12 * 3600


def _lista(x):
    return x if isinstance(x, list) else ([] if x is None else [x])


def sauna_valot(conf):
    """Alkuautomaation sytyttämät valot ja kytkimet."""
    ulos = []
    for a in _lista(conf.get("actions") or conf.get("action")):
        if isinstance(a, dict) and (a.get("service") or a.get("action")) in ("light.turn_on", "switch.turn_on"):
            ulos += [e for e in _lista((a.get("target") or {}).get("entity_id") or (a.get("data") or {}).get("entity_id")) if isinstance(e, str)]
    return ulos


class SaunaPalautus:
    def __init__(self, hass):
        self.hass = hass
        self._varasto = Store(hass, 1, "klevra.saunapalautus")
        self.kaynnissa = {}      # alkuautomaation tunnus → alkuhetki (epoch s)
        self._sarja = {}         # alkuautomaation tunnus → saunakerran juokseva numero: vanhan saunan ajastin ei saa päättää uutta
        self.ennen = {}          # alkuautomaation tunnus → {valo: {"tila", "kirkkaus"}} ennen saunaa
        self._ajot = deque(maxlen=50)   # automaatioiden ajojen kontekstit: niistä käynnistetty ajo ei ole käsin painettu
        self._purut = []
        self._ajastimet = []

    async def lataa(self):
        d = await self._varasto.async_load()
        self.kaynnissa = {k: v for k, v in ((d or {}).get("kaynnissa") or {}).items() if isinstance(v, (int, float))}
        self.ennen = {k: v for k, v in ((d or {}).get("ennen") or {}).items() if isinstance(v, dict)}
        self._purut = [self.hass.bus.async_listen("state_changed", self._muuttui),
                       self.hass.bus.async_listen("automation_triggered", self._ajettu)]
        if self.hass.is_running:
            await self.palauta()
        else:
            async def _alussa(_tapahtuma):
                await self.palauta()

            self._purut.append(self.hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STARTED, _alussa))

    def lopeta(self):
        for p in self._purut + self._ajastimet:
            try:
                p()
            except ValueError:  # kertakuuntelija on jo lauennut
                pass
        self._purut, self._ajastimet = [], []

    # ── kirjaus ──
    @callback
    def _muuttui(self, tapahtuma):
        uusi, vanha = tapahtuma.data.get("new_state"), tapahtuma.data.get("old_state")
        if uusi is None or not uusi.entity_id.startswith("automation."):
            return
        tunnus = str(uusi.attributes.get("id") or "")
        if not (tunnus.startswith(ALKU) and tunnus.endswith("_liike")):
            return
        alku = tunnus[: -len("_liike")]
        # Vain oikeat vaihdot: käynnistyksen ja sammutuksen aikaiset tilat (ei vanhaa, unavailable) eivät muuta kirjausta.
        if uusi.state == "on" and alku not in self.kaynnissa:
            self.kaynnissa[alku] = int(time.time())
            self._sarja[alku] = self._sarja.get(alku, 0) + 1
        elif uusi.state == "off" and vanha is not None and vanha.state == "on" and not self.hass.is_stopping:
            self._sarja[alku] = self._sarja.get(alku, 0) + 1
            if self.kaynnissa.pop(alku, None) is None:
                return
        else:
            return
        self._tallenna()

    @callback
    def _tallenna(self):
        self._varasto.async_delay_save(lambda: {"kaynnissa": self.kaynnissa, "ennen": self.ennen}, 1)

    # ── alku ja käsin lopetus ──
    def valon_tila(self, eid):
        s = self.hass.states.get(eid)
        return None if s is None else {"tila": s.state, "kirkkaus": s.attributes.get("brightness")}

    def muista_ennen(self, alku, eid):
        """Valon tila ennen kuin saunatila koskee siihen (vain ensimmäinen kerta)."""
        t = self.valon_tila(eid)
        if t is not None and t["tila"] in ("on", "off"):
            self.ennen.setdefault(alku, {}).setdefault(eid, t)
            self._tallenna()

    @callback
    def _ajettu(self, tapahtuma):
        tila = self.hass.states.get(tapahtuma.data.get("entity_id") or "")
        tunnus = str(tila.attributes.get("id") or "") if tila is not None else ""
        kasin = tapahtuma.data.get("source") is None and tapahtuma.context.parent_id not in self._ajot
        self._ajot.append(tapahtuma.context.id)
        if not tunnus.startswith(ALKU) or tunnus.endswith("_liike"):
            return
        if tunnus.endswith("_pois"):
            if kasin:
                self._ajastimet.append(async_call_later(self.hass, 2, self._kasin_lopetus(tunnus[: -len("_pois")])))
            return
        autot = self._automaatiot()
        liike = autot.get(tunnus + "_liike")
        if liike is None or self.hass.states.get(liike[0]).state != "on":       # uusi sauna, ei tarkistuksen uusinta
            self.ennen.pop(tunnus, None)
        for eid in sauna_valot(autot.get(tunnus, ("", {}))[1]):
            self.muista_ennen(tunnus, eid)
        puhaltimet = self.hass.data.get("klevra_puhaltimet")
        if kasin and puhaltimet is not None:
            self.hass.async_create_task(puhaltimet.aloita_sauna())

    def _kasin_lopetus(self, alku):
        """«Lopeta saunatila»: puhallin kuivaa heti, ja valot palaavat tavalliseen — liikkeessä liikevalaistus, muuten pois."""
        async def aja(_hetki):
            try:
                puhaltimet = self.hass.data.get("klevra_puhaltimet")
                if puhaltimet is not None:
                    await puhaltimet.paata_sauna()
                await self._valot_tavalliseen(alku)
            except Exception:  # noqa: BLE001
                _LOGGER.exception("saunatilan käsin lopetus: %s", alku)

        return aja

    async def _valot_tavalliseen(self, alku):
        from . import suojatut

        autot = self._automaatiot()
        lopuksi = [(eid, conf) for tunnus, (eid, conf) in autot.items() if tunnus.startswith(VALOT) and tunnus.endswith(alku[len(ALKU):])]
        anturi = next((str(e) for _eid, conf in lopuksi for t in _lista(conf.get("triggers") or conf.get("trigger")) if isinstance(t, dict)
                       for e in _lista(t.get("entity_id")) if str(e).startswith("binary_sensor.")), None)
        liike = self.hass.states.get(anturi) if anturi else None
        if liike is None or liike.state != "off":
            # Liikettä (tai ei tietoa): ketään ei jätetä pimeään. Tavallinen liikevalaistus ajetaan heti.
            for eid, conf in autot.values():
                if liike is not None and liike.state == "on" and any(
                        isinstance(t, dict) and anturi in _lista(t.get("entity_id")) and t.get("to") == "on"
                        for t in _lista(conf.get("triggers") or conf.get("trigger"))):
                    tunnus = str(self.hass.states.get(eid).attributes.get("id") or "")
                    if not tunnus.startswith("klevra_psauna"):
                        await self._kutsu("trigger", eid, skip_condition=False)
            return
        for eid, _conf in lopuksi:
            await self._kutsu("turn_off", eid)
        for valo in sauna_valot(autot.get(alku, ("", {}))[1]):
            await suojatut.kutsu(self.hass, valo.split(".", 1)[0], "turn_off", {"entity_id": valo}, blocking=False)

    # ── palautus ──
    def _automaatiot(self):
        komponentti = self.hass.data.get("automation")
        tulos = {}
        for tila in self.hass.states.async_all("automation"):
            e = komponentti.get_entity(tila.entity_id) if komponentti else None
            tunnus = str(tila.attributes.get("id") or "")
            if tunnus and e is not None:
                tulos[tunnus] = (tila.entity_id, e.raw_config or {})
        return tulos

    async def _kutsu(self, palvelu, entity_id, **lisa):
        await self.hass.services.async_call("automation", palvelu, {"entity_id": entity_id, **lisa}, blocking=True)

    async def palauta(self):
        autot = self._automaatiot()
        for alku, alkoi in list(self.kaynnissa.items()):
            try:
                await self._palauta_yksi(autot, alku, alkoi)
            except Exception:  # noqa: BLE001
                _LOGGER.exception("saunatilan palautus ei onnistunut: %s", alku)

    async def _palauta_yksi(self, autot, alku, alkoi):
        liike, pois, aloitus = autot.get(alku + "_liike"), autot.get(alku + "_pois"), autot.get(alku)
        if not (liike and pois and aloitus):
            self.kaynnissa.pop(alku, None)
            return
        if self.hass.states.get(liike[0]).state == "on":
            return
        await self._kutsu("turn_on", liike[0])
        for tunnus, (eid, conf) in autot.items():
            if tunnus.startswith(VALOT) and liike[0] in str(conf):
                await self._kutsu("turn_on", eid)
        toiminnot = _lista(aloitus[1].get("actions") or aloitus[1].get("action"))
        # Saunan ajaksi tauotetut: HA on voinut palauttaa niiden vanhan päällä-tilan (sähkökatko).
        for a in toiminnot:
            if isinstance(a, dict) and (a.get("service") or a.get("action")) == "automation.turn_off":
                for eid in _lista((a.get("target") or {}).get("entity_id") or (a.get("data") or {}).get("entity_id")):
                    if self.hass.states.get(eid) is not None and eid != liike[0]:
                        await self._kutsu("turn_off", eid)
        turva = next((d for d in (a.get("delay") for a in toiminnot if isinstance(a, dict)) if isinstance(d, dict)), None)
        jaljella = ENINTAAN_S
        if turva:
            jaljella = turva.get("hours", 0) * 3600 + turva.get("minutes", 0) * 60 + turva.get("seconds", 0)
        jaljella -= time.time() - alkoi

        sarja = self._sarja.get(alku, 0)

        async def _paata(_hetki=None):
            if self._sarja.get(alku, 0) != sarja:
                return                                  # tämä sauna on jo päättynyt; päällä oleva merkki on uuden saunan
            tila = self.hass.states.get(liike[0])
            if tila is not None and tila.state == "on":
                konteksti = Context()
                self._ajot.append(konteksti.id)          # turva-aika tai jäähtyminen: ei käsin painettu lopetus
                await self.hass.services.async_call("automation", "trigger", {"entity_id": pois[0], "skip_condition": True},
                                                    blocking=True, context=konteksti)

        if jaljella <= 0:
            await _paata()
            return
        self._ajastimet.append(async_call_later(self.hass, jaljella, _paata))
        await self._tarkista_lampo(pois[1], _paata, 0)

    async def _tarkista_lampo(self, pois, paata, yritys):
        """Jäähtyikö katkon aikana? Numeerinen laukaisin ei näe ylitystä, joka tapahtui HA:n ollessa poissa."""
        liipaisimet = [t for t in _lista(pois.get("triggers") or pois.get("trigger")) if isinstance(t, dict)]
        raja = next((t for t in liipaisimet if t.get("below") is not None), None)
        if raja is None:
            return
        if any(t.get("to") == "pois" and (s := self.hass.states.get(str(_lista(t.get("entity_id"))[0]))) is not None
               and s.state == "pois" for t in liipaisimet):
            await paata()
            return
        tila = self.hass.states.get(str(_lista(raja.get("entity_id"))[0]))
        try:
            lampo = float(tila.state)
        except (AttributeError, TypeError, ValueError):
            if yritys >= ANTURIA_YRITYKSIA:
                await paata()
                return

            async def _uudelleen(_hetki):
                await self._tarkista_lampo(pois, paata, yritys + 1)

            self._ajastimet.append(async_call_later(self.hass, ODOTA_ANTURIA_S, _uudelleen))
            return
        if lampo < float(raja["below"]):
            await paata()
