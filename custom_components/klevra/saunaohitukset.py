"""Saunatilan keskeyttämät automaatiot (Home 1 / Niko 24.12.2026: automaation sivulle «Ohitettu: saunatila, klo X–Y»).

Lisäosa kirjaa itse hetken, jona saunatilan automaatio ottaa toisen automaation pois ja se palaa päälle. Historiasta ei päätellä
mitään: vanha lisäosa ei kirjaa, joten sovellus ei näytä riviä. Kirjaus säilyy uudelleenkäynnistyksen yli."""
from collections import deque
import time

from homeassistant.core import callback
from homeassistant.helpers.storage import Store

AVAIN = "klevra_saunaohitukset"
ENINTAAN = 20          # riviä automaatiota kohden
LAHDE = "klevra_psaunatila"   # saunatilan alku (lopetus `…_pois` ei keskeytä mitään, se sulkee saunatilan omat osat)
OMAT = "klevra_psauna"        # saunatilan omat paketit (liikevalo, vahti, valot): niiden kytkentä ei ole ohitus


def _tunnus(tila):
    return str(tila.attributes.get("id") or "") if tila is not None else ""


class SaunaOhitukset:
    def __init__(self, hass):
        self.hass = hass
        self._varasto = Store(hass, 1, "klevra.saunaohitukset")
        self.rivit = {}                  # entity_id → [{alku, loppu}], vanhin ensin
        self._ajot = deque(maxlen=20)    # saunatilan alkuautomaation ajojen kontekstit
        self._purut = []

    async def lataa(self):
        d = await self._varasto.async_load()
        for eid, rivit in ((d or {}).get("rivit") or {}).items():
            self.rivit[eid] = [r for r in rivit if isinstance(r, dict) and r.get("alku")][-ENINTAAN:]
        self.lopeta()
        self._purut = [self.hass.bus.async_listen("automation_triggered", self._ajettu),
                       self.hass.bus.async_listen("state_changed", self._muuttui)]
        for eid in list(self.rivit):      # päälle palannut sillä aikaa, kun lisäosa ei kuunnellut
            t = self.hass.states.get(eid)
            if t is not None and t.state == "on":
                self._sulje(eid)

    def lopeta(self):
        for p in self._purut:
            p()
        self._purut = []

    @callback
    def _ajettu(self, tapahtuma):
        t = self.hass.states.get(tapahtuma.data.get("entity_id") or "")
        tunnus = _tunnus(t)
        if tunnus.startswith(LAHDE) and not tunnus.endswith("_pois"):
            self._ajot.append(tapahtuma.context.id)

    @callback
    def _muuttui(self, tapahtuma):
        eid = tapahtuma.data.get("entity_id") or ""
        uusi, vanha = tapahtuma.data.get("new_state"), tapahtuma.data.get("old_state")
        if not eid.startswith("automation.") or uusi is None:
            return
        if uusi.state == "on":
            self._sulje(eid)
        elif (uusi.state == "off" and vanha is not None and vanha.state == "on"
                and uusi.context.id in self._ajot and not _tunnus(uusi).startswith(OMAT)):
            rivit = self.rivit.setdefault(eid, [])
            if not rivit or rivit[-1].get("loppu") is not None:
                rivit.append({"alku": int(time.time()), "loppu": None})
                self.rivit[eid] = rivit[-ENINTAAN:]
                self._tallenna()

    @callback
    def _sulje(self, eid):
        rivit = self.rivit.get(eid)
        if rivit and rivit[-1].get("loppu") is None:
            rivit[-1]["loppu"] = int(time.time())
            self._tallenna()

    @callback
    def _tallenna(self):
        self._varasto.async_delay_save(lambda: {"rivit": self.rivit}, 2)

    def lue(self, eid):
        """Uusin ensin."""
        return [dict(r) for r in reversed(self.rivit.get(eid) or [])]
