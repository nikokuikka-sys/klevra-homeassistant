"""🎵 Musiikki tilanteessa, Home Assistant -kerros: MusiikkiajastusHa:n osa. Säännöt: tilannemusiikki.py. Sopimus: docs/MUSIIKKIAJASTUS.md.

Tilanteen ajaa painike (kytkinkohteet_ha.py), kodin ajastus (skeneajastus_ha.py) tai sovellus (hallinta.py `tilannemusiikki`).
🔴 Hälytys menee edelle, televisiota ei käynnistetä, ja kaiutin, joka ei vastaa, ei estä muita eikä valoja.
"""
from __future__ import annotations

import asyncio
import logging
import time

from homeassistant.core import Context

from . import musiikkisoitin as MS, suojatut, tilannemusiikki as TM
from .musiikkiajastus import AjastusVirhe

_LOGGER = logging.getLogger(__name__)
MP = "media_player"
JONO_S = 3                            # toinen painallus ei jää odottamaan Music Assistantia
LOPPU_S = 8
JONON_RIVIT = 500
JONO_LUKUJA = 2


class TilanneMusiikki:
    async def tilanne_aja(self, tunnus, m):
        """Tilanteen musiikki. Palaa heti, kun soitto on käynnistymässä: valot eivät odota sitä."""
        if m["teko"] == "pysayta":
            await self.musiikki_pois(m["kohteet"])
        else:
            await self.tilanne_soita(tunnus, m)

    async def tilanne_soita(self, tunnus, m):
        tunnus = str(tunnus)
        kohteet = m["kohteet"]                                     # televisio jää pois soiton alussa (_soittimet)
        async with self._lukko:
            if not self._valmis or not self._luettu:
                raise AjastusVirhe("musiikki_ei_kaytossa")
            if self._halytys() or self._murto():
                raise AjastusVirhe("musiikki_halytys")
            a = TM.ajastukseksi(tunnus, {**m, "kohteet": kohteet})
            self.m.kesken[TM.avain(tunnus)] = {"aika": time.time(), "ajastus": a, "laji": None}
            self.m.tilanteet.pop(tunnus, None)
            self.m.tilanteet = dict([*self.m.tilanteet.items(), (tunnus, {"aika": time.time(), "kohteet": [x["id"] for x in kohteet], "jono": [], "laji": None, "syy": None, "ei_vastaa": []})][-TM.MUISTISSA:])
            await self._tallenna()
            self._aloita(a)

    async def tilanne_alkoi(self, s):
        """Musiikki soi: jonon rivit muistiin, jotta toinen painallus tunnistaa sen."""
        r = self.m.tilanteet.get(s["a"]["tilanne"])
        if r is None or self._soitot.get(s["avain"]) is not s:
            return
        jatkaa = [x["id"] for x in s["a"]["kohteet"] if x["id"] not in s["pois"] and self._soi(x["id"])] if s["pois"] else [s["johtaja"]]
        lahteet = [j for j in dict.fromkeys([*(self._ryhma(e)[0] for e in jatkaa), *jatkaa]) if j not in s["pois"]]     # hiljennetyn johtajan jono on tyhjä
        rivit = []
        for _ in range(JONO_LUKUJA):
            for j in lahteet:
                rivit = rivit or await self._jonon_rivit(j)
            if rivit:
                break
        r.update(laji=s["laji"], syy=None, ei_vastaa=sorted(set(s["ei_vastaa"])), jono=rivit[:TM.JONOSTA])        # laji vasta nyt: siihen asti toinen painallus pysäyttää varmasti oman

    def tilanne_ei_alkanut(self, s, syy):
        r = self.m.tilanteet.get(s["a"]["tilanne"])
        if r is not None and self._soitot.get(s["avain"]) in (s, None):
            r.update(syy=syy, ei_vastaa=sorted(set(s["ei_vastaa"])))

    async def _jonon_rivit(self, johtaja):
        pid = self._pid(johtaja)
        if pid is None:
            return []
        try:
            rivit = await self._ma("player_queues/items", raja=JONO_S, queue_id=pid, limit=JONON_RIVIT, offset=0)
            return [str(x["queue_item_id"]) for x in rivit or [] if isinstance(x, dict) and x.get("queue_item_id")]
        except Exception as e:  # noqa: BLE001
            _LOGGER.info("Klevra: tilanteen jonoa ei saatu luettua (%s)", type(e).__name__)
            return []

    async def tilanne_pysayta(self, tunnus):
        """True, jos tämän tilanteen aloittama musiikki soi tai oli alkamassa ja se pysäytettiin. 🔴 Muuhun soittoon ei kosketa: epävarma ei ole oma."""
        tunnus = str(tunnus)
        r, s = self.m.tilanteet.get(tunnus), self._soitot.get(TM.avain(tunnus))
        if s is not None and self._lopetettu(s):
            s = None
        if s is not None and (s["laji"] is None or r is None or r["laji"] is None):
            s["seis"].set()                                        # vasta alkamassa: soitto lopettaa itse sen, minkä ehti aloittaa
            await asyncio.wait([s["tyo"]], timeout=LOPPU_S)
            return True
        if r is None or not r["jono"]:
            return False
        omat = [j for j in dict.fromkeys(self._ryhma(e)[0] for e in r["kohteet"] if MS.omaa_musiikkia(self._tila(e))) if set(await self._jonon_rivit(j)) & set(r["jono"])]
        if not omat:
            return False
        if s is not None:
            s["kayttaja"] = True                                   # seuranta loppuu, eikä voimakkuutta enää nosteta
        r["jono"] = []
        ok = await asyncio.gather(*(self._kutsu(None, "media_stop", {"entity_id": j}) for j in omat))
        await self._tallenna()
        if not all(ok):
            raise AjastusVirhe("musiikki_ei_pysahtynyt")
        return True

    async def tilanne_vaihda(self, tunnus, m):
        """Sovelluksen nappi: sama painallus uudelleen pysäyttää. → «pysaytetty» tai «soi»."""
        if m["teko"] == "soita" and m["uudelleen"] and await self.tilanne_pysayta(tunnus):
            return "pysaytetty"
        await self.tilanne_aja(tunnus, m)
        return "soi" if m["teko"] == "soita" else "pysaytetty"

    # ── Pysäytys valituista kaiuttimista tai huoneista ──

    def _soivat(self):
        """Kaiuttimet, joissa soi Music Assistantin oma musiikki ja joita Klevra saa ohjata. 🔴 Elokuva tai muu sovellus ei kuulu tähän."""
        o, jaot = suojatut.olio(self.hass), [j for x in (self.hass.data.get("klevra") or {}).values() if (j := getattr(getattr(x, "hallinta", None), "jaettu", None)) is not None]
        return [s.entity_id for s in self.hass.states.async_all(MP) if self._pid(s.entity_id) and MS.omaa_musiikkia(s) and (not jaot or any(j(s.entity_id) for j in jaot))
                and not (o is not None and o.laitteet and o.estetty(s.entity_id, "media_stop"))]

    async def musiikki_pois(self, eidt=None):
        """Musiikki pois annetuista kaiuttimista (None = kaikki). Muissa huoneissa sama ryhmä soi edelleen."""
        if self._halytys() or self._murto():
            raise AjastusVirhe("musiikki_halytys")
        for s in list(self._soitot.values()):                      # alkamassa oleva ei saa alkaa pysäytyksen jälkeen
            omat = {x["id"] for x in s["a"]["kohteet"]}
            if s["laji"] is not None or not (s["a"].get("tilanne") or s["a"].get("tulo")):
                continue
            if eidt is None or omat <= set(eidt):
                s["seis"].set()
            else:
                s["pois"] |= omat & set(eidt)                      # muut huoneet alkavat, nämä hiljenevät heti alussa (_aja)
        pois = {e for e in self._soivat() if eidt is None or e in eidt}
        ryhmat = {r[0]: r for r in (self._ryhma(e) for e in pois)}
        ctx, ok = {"ctx": Context()}, True
        for s in self._soitot.values():                            # osa soiton huoneista jatkaa: tämä ei ole käyttäjän pysäytys, ja muiden voimistuminen jatkuu
            omat = {x["id"] for x in s["a"]["kohteet"]}
            if omat & pois and omat - pois:
                s["sallitut"].add(ctx["ctx"].id)
                s["ohi"] |= omat & pois
                if (k := self.m.kesken.get(s["avain"])) is not None:
                    k["ohi"] = sorted(s["ohi"])
        for r in ryhmat.values():
            tapa, hiljenee, jatkaa = TM.jaa_ryhma(r, pois)
            if tapa == "siirra":                                   # johtaja hiljenee: jono siirtyy huoneeseen, joka jatkaa
                if not await self._kutsu(ctx, "transfer_queue", {"entity_id": jatkaa[0], "source_player": r[0], "auto_play": True}, "music_assistant"):
                    ok = False                                     # ei tiedetä, kumpi soi: muuta ei tehdä
                    continue
                if jatkaa[1:]:                                     # 🔴 aina: Home Assistant voi vielä näyttää vanhan ryhmän
                    ok = await self._kutsu(ctx, "join", {"entity_id": jatkaa[0], "group_members": jatkaa[1:]}) and ok
            if tapa in ("siirra", "irrota"):
                irti = [e for e in hiljenee if jatkaa[0] in self._ryhma(e)]
                ok = all(await asyncio.gather(*(self._kutsu(ctx, "unjoin", {"entity_id": e}) for e in irti))) and ok
            johtajat = {self._ryhma(e)[0] for e in hiljenee if self._soi(e) and not set(self._ryhma(e)) & set(jatkaa)}
            ok = all(await asyncio.gather(*(self._kutsu(ctx, "media_stop", {"entity_id": e}) for e in johtajat))) and ok
        if not ok:
            raise AjastusVirhe("musiikki_ei_pysahtynyt")
