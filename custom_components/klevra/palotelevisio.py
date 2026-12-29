"""📺 PALOHÄLYTYS TELEVISIOSTA (Niko 28.12.2026 klo 16.25: «Saa käynnistää television hälytyksen ajaksi»).

Palohälytys ja vesivuoto käynnistävät omistajan valitsemat televisiot (`televisiot`, oletus tyhjä). Muut ilmoitukset eivät käynnistä.
Hälytyksen jälkeen voimakkuus ja tulolähde palautetaan, ja televisio sammutetaan vain, jos hälytys käynnisti sen eikä kukaan ole käyttänyt sitä.

🔴 Muut kaiuttimet eivät odota televisiota: jokaisella on oma työnsä ja aikaraja. Jos televisio ei käynnisty ajoissa, kuulutus lähtee sille silti.
🔴 Merkintä menee levylle ENNEN käynnistystä: uudelleenkäynnistys kesken hälytyksen ei jätä televisiota päälle.
🔴 Epäselvässä tilanteessa televisio jätetään päälle: katselua ei saa katkaista.
"""
import asyncio
import logging
import time

_LOGGER = logging.getLogger(__name__)

KAYNNISTYS_S = 12          # Android TV herää valmiustilasta 3–10 sekunnissa
VALMIS_S = 2               # sovellus ja ääniulostulo ehtivät mukaan
LEPO_S = 120               # viimeinen kuulutus («hälytys on ohi») saa loppua ennen palautusta
VANHA_S = 6 * 3600         # tätä vanhempi merkintä ei sammuta mitään
VALI_S = 1


def oma_taso(hass, eid, nyt):
    """Voimakkuus, joka palautetaan hälytyksen jälkeen: kaiuttimien mittauksen aikana mittausta edeltävä taso (tahdistus.py)
    ja suihkun aikana tavallinen taso (suihkuaani_ha.py). `nyt` = tason tila nyt.

    🔴 Ei tuo mittauksen koodia paloturvaan, ei odota eikä nosta virhettä."""
    try:
        t = hass.data.get("klevra_tahdistus")
        if nyt is None:
            return nyt
        ennen = nyt if t is None else t.taso_ennen(eid, nyt)
        s = hass.data.get("klevra_suihkuaani")
        return ennen if s is None else s.taso_ennen(eid, ennen)
    except Exception as e:  # noqa: BLE001
        _LOGGER.warning("Klevra-paloturva: mittausta edeltävää voimakkuutta ei saatu (%s)", type(e).__name__)
        return nyt


class Palotelevisio:
    def __init__(self, hass, paloturva, nuku=asyncio.sleep):
        self.hass, self.pt, self._nuku = hass, paloturva, nuku
        self.parit = {}            # media_player (Music Assistant) → saman laitteen Android TV -rivi
        self.merkinnat = {}        # media_player → {tv, kaynnisti, aika, sovellus, taso, lahde}
        self._tyot, self._palautus = {}, None

    def lataa(self, d):
        d = d if isinstance(d, dict) else {}
        self.parit = {str(k): str(v) for k, v in (d.get("parit") or {}).items()}
        self.merkinnat = {str(k): v for k, v in (d.get("merkinnat") or {}).items() if isinstance(v, dict) and v.get("tv")}

    def talteen(self):
        return {"parit": self.parit, "merkinnat": self.merkinnat}

    async def aseta(self, televisiot):
        """Etsii Android TV -rivit, kun omistaja valitsee televisiot. Palauttaa ne, joita ei voi käynnistää."""
        k = self.hass.data.get("klevra_kaiuttimet")
        if k is not None:
            await k.soittimet.lue_laitteet()
        self.parit = {e: tv for e in televisiot if (tv := (k.soittimet.tv(e) if k is not None else None) or self.parit.get(e))}
        return [e for e in televisiot if e not in self.parit]

    def _tila(self, eid):
        s = self.hass.states.get(eid) if eid else None
        return None if s is None or s.state in ("unavailable", "unknown") else s

    def _halytys(self):
        return bool(self.pt.p.aktiivinen or self.pt.p.vuodot)

    def valitut(self):
        return [e for e in self.pt.p.asetukset["televisiot"] if e in self.parit]

    def nukkuvat(self):
        """Valitut televisiot, jotka ovat nyt kiinni: niiden kuulutus lähtee vasta käynnistyksen jälkeen. Tuntematon tila ei ole kiinni."""
        return [e for e in self.valitut() if (s := self._tila(self.parit[e])) is not None and s.state == "off"]

    def kuuluta(self, soita):
        """Valitut televisiot hälytykseen. `soita(media_player)` lähettää kuulutuksen, kun televisio on päällä. → soittimet, jotka tämä hoitaa itse.

        Ei odota eikä nosta virhettä."""
        omat = []
        try:
            if self._palautus is not None and not self._palautus.done():
                self._palautus.cancel()                    # uusi hälytys ennen palautusta: merkintä jää
            nukkuvat = self.nukkuvat()
            for e in self.valitut():
                tyo = self._tyot.get(e)
                if tyo is not None and not tyo.done():
                    omat.append(e)                         # käynnistyy jo, ja kuulutus lähtee sen perään
                elif e in nukkuvat:
                    self._tyot[e] = self.hass.async_create_task(self._heraa(e, soita))
                    omat.append(e)
                elif e not in self.merkinnat:
                    self._merkitse(e, False)
                    self.hass.async_create_task(self.pt.tallenna())
        except Exception as x:  # noqa: BLE001 — televisio ei saa estää hälytystä
            _LOGGER.warning("Klevra-paloturva: televisiota ei voitu käynnistää (%s)", type(x).__name__)
        return omat

    def _merkitse(self, e, kaynnisti):
        s, tv = self._tila(e), self._tila(self.parit[e])
        self.merkinnat[e] = {"tv": self.parit[e], "kaynnisti": kaynnisti, "aika": int(time.time()), "sovellus": None,
                             "taso": oma_taso(self.hass, e, s.attributes.get("volume_level")) if s is not None else None,
                             "lahde": tv.attributes.get("source") if tv is not None else None}

    async def _heraa(self, e, soita):
        tv = self.parit[e]
        if e not in self.merkinnat:                        # 🔴 toinen herätys samassa hälytyksessä: joku sammutti television, joten vanha merkintä jää
            self._merkitse(e, True)
        try:
            await self.pt.tallenna()
            async with asyncio.timeout(KAYNNISTYS_S):
                await self.hass.services.async_call("media_player", "turn_on", {"entity_id": tv}, blocking=True)
                while (s := self._tila(tv)) is None or s.state == "off" or self._tila(e) is None:
                    await self._nuku(VALI_S)
                await self._nuku(VALMIS_S)
        except Exception as x:  # noqa: BLE001 — kuulutus lähtee silti
            _LOGGER.warning("Klevra-paloturva: televisio ei käynnistynyt ajoissa (%s)", type(x).__name__)
        s, m = self._tila(tv), self.merkinnat.get(e)
        if m is not None:
            m["sovellus"] = m["sovellus"] or (s.attributes.get("app_id") if s is not None else None)
            if m["taso"] is None and (ma := self._tila(e)) is not None:
                m["taso"] = oma_taso(self.hass, e, ma.attributes.get("volume_level"))
        if self._halytys():
            soita(e)
        await self.pt.tallenna()

    # ── Palautus ──

    def ohi(self):
        """Hälytys kuitattu tai ohi: palautus viimeisen kuulutuksen jälkeen. Myös Home Assistantin käynnistyksessä."""
        if self.merkinnat and not self._halytys() and (self._palautus is None or self._palautus.done()):
            self._palautus = self.hass.async_create_background_task(self._palauta(), "klevra_palotelevisio")

    async def _palauta(self):
        await self._nuku(VALI_S * 5)
        for e, m in list(self.merkinnat.items()):
            try:
                await self._palauta_yksi(e, m)
            except Exception as x:  # noqa: BLE001 — seuraava televisio silti
                _LOGGER.warning("Klevra-paloturva: televisiota ei palautettu (%s)", type(x).__name__)
            if self._halytys():
                return
            self.merkinnat.pop(e, None)
            await self.pt.tallenna()

    def _soi(self, e):
        return (s := self._tila(e)) is not None and s.state in ("playing", "buffering")

    async def _palauta_yksi(self, e, m):
        if (tyo := self._tyot.get(e)) is not None and not tyo.done():
            await asyncio.wait({tyo}, timeout=KAYNNISTYS_S + VALMIS_S + 5)     # 🔴 kuitattiin ennen kuin televisio heräsi: muuten se jäisi päälle
        if m.get("kaynnisti") is True and ((s := self._tila(m["tv"])) is None or s.state == "off"):
            for _ in range(int(KAYNNISTYS_S / VALI_S)):    # käynnistyskomento lähti, mutta televisio herää vielä hitaammin
                if self._halytys():
                    return
                if (s := self._tila(m["tv"])) is not None and s.state != "off":
                    await self._nuku(VALMIS_S)             # sovelluksen nimi tulee hetken päästä: ilman sitä televisiota ei sammuteta
                    break
                await self._nuku(VALI_S)
        for _ in range(int(LEPO_S / VALI_S)):
            if self._halytys():
                return
            if not self._soi(e):
                break
            await self._nuku(VALI_S)
        else:
            m = {**m, "kaynnisti": False}                  # soi yhä: joku kuuntelee
        tv = self._tila(m["tv"])
        if tv is None or tv.state == "off":
            return
        if isinstance(m.get("taso"), (int, float)) and self._tila(e) is not None:
            await self.hass.services.async_call("media_player", "volume_set", {"entity_id": e, "volume_level": m["taso"]}, blocking=True)
        if m.get("kaynnisti") is not True:
            if m.get("lahde") and tv.attributes.get("source") not in (None, m["lahde"]):
                await self.hass.services.async_call("media_player", "select_source", {"entity_id": m["tv"], "source": m["lahde"]}, blocking=True)
            return
        if self._koskematon(m, tv) and not self._halytys():
            await self.hass.services.async_call("media_player", "turn_off", {"entity_id": m["tv"]}, blocking=True)

    @staticmethod
    def _koskematon(m, tv):
        """Onko varmaa, ettei kukaan ole käyttänyt televisiota. Ei tiedetä → False."""
        from .kuulutussoittimet import _KOTINAYTTO

        app = tv.attributes.get("app_id")
        if not app or not 0 <= time.time() - (m.get("aika") or 0) < VANHA_S or tv.state == "playing":
            return False
        return bool(_KOTINAYTTO.search(str(app))) or app == m.get("sovellus")
