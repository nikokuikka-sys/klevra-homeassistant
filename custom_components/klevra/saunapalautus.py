"""🧖 Saunatila kestää Home Assistantin uudelleenkäynnistyksen (Niko 25.12.2026: HA oli 5 min virroitta saunan aikana).

Ilman tätä: saunatilan merkki `…_liike` ja `valot lopuksi` alkavat sammutettuina (`initial_state: false`), turva-ajan viive katoaa, ja jos
sauna ehti jäähtyä katkon aikana, lämpöraja ei laukea ja saunan ajaksi tauotetut automaatiot jäävät pois. Lisäosa kirjaa itse, että saunatila on
käynnissä, ja käynnistyksessä palauttaa sen: jäähtyneessä saunassa ajaa lopun (`…_pois`), muuten jatkaa jäljellä olevan turva-ajan.
Kaikki tieto luetaan saunatilan omista automaatioista; omia rajoja ei keksitä."""
import logging
import time

from homeassistant.const import EVENT_HOMEASSISTANT_STARTED
from homeassistant.core import callback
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


class SaunaPalautus:
    def __init__(self, hass):
        self.hass = hass
        self._varasto = Store(hass, 1, "klevra.saunapalautus")
        self.kaynnissa = {}      # alkuautomaation tunnus → alkuhetki (epoch s)
        self._purut = []
        self._ajastimet = []

    async def lataa(self):
        d = await self._varasto.async_load()
        self.kaynnissa = {k: v for k, v in ((d or {}).get("kaynnissa") or {}).items() if isinstance(v, (int, float))}
        self._purut = [self.hass.bus.async_listen("state_changed", self._muuttui)]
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
        elif uusi.state == "off" and vanha is not None and vanha.state == "on" and not self.hass.is_stopping:
            if self.kaynnissa.pop(alku, None) is None:
                return
        else:
            return
        self._varasto.async_delay_save(lambda: {"kaynnissa": self.kaynnissa}, 1)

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

        async def _paata(_hetki=None):
            tila = self.hass.states.get(liike[0])
            if tila is not None and tila.state == "on":
                await self._kutsu("trigger", pois[0], skip_condition=True)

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
