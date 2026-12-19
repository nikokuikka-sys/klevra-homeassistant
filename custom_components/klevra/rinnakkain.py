"""⚡ LUKUTOIMINNOT RINNAKKAIN, TULOS HETI (klevra-home #569/#570, Niko 17.12.2026: «Lataa hitaasti, onko mahdollista tehdä
lataukset taustalle? Olen kysynyt monta kertaa»).

Ennen pääsilmukka ajoi palvelimen antamat tehtävät PERÄKKÄIN (`await self._aja_hallinta` yksi kerrallaan), ja tulokset lähtivät
vasta seuraavalla havaintokutsulla, kun koko erä oli valmis. Kun näkymä pyysi samalla kertaa puhaltimen historian, laitehistorian ja
energian tunnit, hitain HA:n recorder-kysely piti kaikkia jonossa, ja sovelluksen 30 s aikaraja ehti täyttyä (kuva 656-1).

Nyt:
  · LUKUTOIMINNOT (historiat, tilastot, kaupan luku) ajetaan taustalla rinnakkain (enintään LUKU_RINNAKKAIN kerrallaan), ja
    jokaisen tulos lähetetään palvelimelle heti omalla kutsullaan (`laheta`), ei koko erän jälkeen.
  · Muuttavat toiminnot ajetaan kuten ennen: järjestyksessä, pääsilmukassa.
Palvelin hyväksyy tulokset mistä tahansa havaintokutsusta ja ohittaa jo valmiin tehtävän toisen tuloksen (tila='lahetetty'-ehto),
joten sama tulos kahdesti ei haittaa.

⏱ 1.91.2 (Home 1 18.12.2026, Nikon kehittäjätila: nouto-p95 30–38 s): muuttavat toiminnot ajettiin pääsilmukassa ja silmukka
ODOTTI ne, joten hidas tehtävä (zwave_tila 31 s, etayhteys_kaynnista 58 s, hacs_tila 29 s) pysäytti koko noudon, ja sillä välin
jonoon tullut palo_tila odotti. Nyt EI MIKÄÄN tehtävä pidä pääsilmukkaa: muut kuin lukutoiminnot menevät kahteen taustakaistaan,
joissa kummassakin yksi kerrallaan ja järjestys säilyy:
  · TURVA: paloturva, hälytin ja Kotona/Poissa (luvut ja kiireelliset muutokset: kuittaus, viritys, purku). Ei koskaan muun
    muuttavan tehtävän takana.
  · YLEINEN: kaikki muut muuttavat (päivitykset, asennukset, etäyhteys, uudelleenkäynnistys …).
Jokaisen tulos lähtee heti (`laheta`), ja pääsilmukka palaa saman tien pitkään kyselyyn.
"""
from __future__ import annotations

import asyncio
import logging
from collections import deque

_LOGGER = logging.getLogger(__name__)

#: Vain lukevat ja mahdollisesti hitaat (HA:n recorder, tilastot, Supervisorin kauppa). Muuttavat EIVÄT kuulu tänne.
LUKUTOIMINNOT = frozenset({
    "puhallin_historia", "laite_historia", "anturi_historia", "energia_tunnit", "energia_jakso",
    "musiikki_soittolistat", "musiikki_tila", "kauppa", "sovellus_tiedot", "sovellus_kuvake",
})
#: Montako lukua yhtä aikaa (HA:n executor-säikeet ja recorder-tietokanta).
LUKU_RINNAKKAIN = 3
TEHTAVIA_ENINTAAN = 10
#: 🚨 Turvallisuuskaista: näillä etuliitteillä alkavat toiminnot (palo_tila, palo_kuittaa, halytin, halytin_viritys, kotipoissa …).
TURVA_ETULIITTEET = ("palo_", "halytin", "kotipoissa")

#: 🧯 KAISTAN IRROTUS (Home 4 19.12.2026, luonnos). Ennen tätä yleisessä ja turvakaistassa ei ollut aikarajaa: yksi jumiin jäänyt
#: tehtävä (odottaa HA:ta, laitetta tai verkkoa ilman omaa aikarajaa) piti kaistan kiinni, kunnes HA käynnistettiin uudelleen, ja
#: kaikki sen jälkeen jonoon tulleet jäivät ajamatta («koti ei vastannut»). Nyt kaista jatkaa seuraavaan, kun tehtävä on ollut
#: kesken IRROTUS_S. Tehtävää EI peruta: muuttava toiminto voi olla puolivälissä, ja peruminen jättäisi kodin epämääräiseen tilaan.
#: Se valmistuu taustalla, ja sen tulos lähtee normaalisti. Palvelin ohittaa jo vanhentuneen tehtävän myöhäisen tuloksen.
IRROTUS_S = 90
#: Tunnetusti pitkät (lataus, asennus, varmuuskopio, radion muodostus): oma, pidempi raja.
IRROTUS_PITKA_S = 600
PITKAT = frozenset({"itsepaivita", "itsepaivita_palauta", "paivita", "varmuuskopio", "asenna_sovellus", "sovellus_asenna",
                    "hacs_lataa", "etayhteys_kaynnista", "pilvivarmuus_nyt", "pilvivarmuus_palauta", "kaynnista_uudelleen"})
PITKAT_ETULIITTEET = ("zha_", "zwave_", "thread_", "matter_")


def irrotus_s(tehtava) -> float:
    t = str(tehtava.get("toiminto") or "") if isinstance(tehtava, dict) else ""
    return IRROTUS_PITKA_S if (t in PITKAT or t.startswith(PITKAT_ETULIITTEET)) else IRROTUS_S


class Tehtavajako:
    """Jakaa palvelimen tehtävät: lukutoiminnot taustalle rinnakkain (tulos heti), muut järjestyksessä.

    `aja(tehtava)`: suorittaa ja jättää tuloksen lähtemään (Klevrasilta._aja_hallinta).
    `laheta()`: lähettää odottavat tulokset heti (Klevrasilta.laheta_tulokset_heti).
    `luo(coro)`: luo taustatehtävän (hass.async_create_background_task).
    """

    def __init__(self, aja, laheta, luo, raja: int = LUKU_RINNAKKAIN, irrotus_s=irrotus_s):
        self._aja = aja
        self._irrotus_s = irrotus_s
        self._irrotetut: dict = {}   # asyncio.Task → tehtävä (kesken taustalla, kaista jo jatkanut)
        self._laheta = laheta
        self._luo = luo
        self._raja = asyncio.Semaphore(max(1, int(raja)))
        self.kesken: set = set()
        self._jonot = {"turva": deque(), "yleinen": deque()}
        self._tyontekijat: dict = {}

    @staticmethod
    def onluku(tehtava) -> bool:
        return isinstance(tehtava, dict) and str(tehtava.get("toiminto") or "") in LUKUTOIMINNOT

    @classmethod
    def kaista(cls, tehtava) -> str:
        """«luku» (rinnakkain), «turva» (paloturva, hälytin, Kotona/Poissa) tai «yleinen» (muut, järjestyksessä)."""
        if cls.onluku(tehtava):
            return "luku"
        t = str(tehtava.get("toiminto") or "") if isinstance(tehtava, dict) else ""
        return "turva" if t.startswith(TURVA_ETULIITTEET) else "yleinen"

    async def jaa(self, tehtavat) -> None:
        """🔴 Ei odota yhtäkään tehtävää: pääsilmukka palaa heti pitkään kyselyyn (⏱ 1.91.2)."""
        for tehtava in (tehtavat or [])[:TEHTAVIA_ENINTAAN]:
            k = self.kaista(tehtava)
            if k == "luku":
                self._seuraa(self._luo(self._luku(tehtava)))
            else:
                self._jonot[k].append(tehtava)
                tyo = self._tyontekijat.get(k)
                # Työntekijä päättyy samalla askeleella, kun sen jono tyhjeni (ei awaitia tarkistuksen ja paluun välissä),
                # joten done() kertoo luotettavasti, tarvitaanko uusi.
                if tyo is None or tyo.done():
                    self._tyontekijat[k] = self._seuraa(self._luo(self._tyontekija(k)))

    def _seuraa(self, t):
        self.kesken.add(t)
        t.add_done_callback(self.kesken.discard)
        return t

    async def _tyontekija(self, kaista: str) -> None:
        jono = self._jonot[kaista]
        while jono:
            tehtava = jono.popleft()
            t = self._seuraa(self._luo(self._aja_ja_laheta(tehtava)))
            # 🧯 asyncio.wait ei peru tehtävää aikarajassa (toisin kuin wait_for): kaista vain jatkaa.
            await asyncio.wait({t}, timeout=max(0.0, float(self._irrotus_s(tehtava))))
            if not t.done():
                self._irrotetut[t] = tehtava
                t.add_done_callback(lambda v: self._irrotetut.pop(v, None))
                _LOGGER.warning("Klevra: %s kesken %s s, %s-kaista jatkaa seuraavaan (tehtävä jatkuu taustalla)",
                                str(tehtava.get("toiminto") if isinstance(tehtava, dict) else "?"), self._irrotus_s(tehtava), kaista)

    async def _aja_ja_laheta(self, tehtava) -> None:
        try:
            await self._aja(tehtava)
        except Exception:  # noqa: BLE001 — yksi tehtävä ei saa pysäyttää kaistaa (aja kirjaa tuloksen itse)
            pass
        await self._laheta()

    def irrotetut(self) -> list:
        """Kaistasta irrotetut, yhä kesken olevat tehtävät (toiminto ja id), diagnoosia varten."""
        return [{"toiminto": str(x.get("toiminto") or ""), "id": x.get("id")} for x in self._irrotetut.values() if isinstance(x, dict)]

    async def _luku(self, tehtava) -> None:
        async with self._raja:
            await self._aja(tehtava)
        await self._laheta()
