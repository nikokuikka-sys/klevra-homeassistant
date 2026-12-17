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
"""
from __future__ import annotations

import asyncio

#: Vain lukevat ja mahdollisesti hitaat (HA:n recorder, tilastot, Supervisorin kauppa). Muuttavat EIVÄT kuulu tänne.
LUKUTOIMINNOT = frozenset({
    "puhallin_historia", "laite_historia", "energia_tunnit", "energia_jakso",
    "musiikki_soittolistat", "musiikki_tila", "kauppa", "sovellus_tiedot", "sovellus_kuvake",
})
#: Montako lukua yhtä aikaa (HA:n executor-säikeet ja recorder-tietokanta).
LUKU_RINNAKKAIN = 3
TEHTAVIA_ENINTAAN = 10


class Tehtavajako:
    """Jakaa palvelimen tehtävät: lukutoiminnot taustalle rinnakkain (tulos heti), muut järjestyksessä.

    `aja(tehtava)`: suorittaa ja jättää tuloksen lähtemään (Klevrasilta._aja_hallinta).
    `laheta()`: lähettää odottavat tulokset heti (Klevrasilta.laheta_tulokset_heti).
    `luo(coro)`: luo taustatehtävän (hass.async_create_background_task).
    """

    def __init__(self, aja, laheta, luo, raja: int = LUKU_RINNAKKAIN):
        self._aja = aja
        self._laheta = laheta
        self._luo = luo
        self._raja = asyncio.Semaphore(max(1, int(raja)))
        self.kesken: set = set()

    @staticmethod
    def onluku(tehtava) -> bool:
        return isinstance(tehtava, dict) and str(tehtava.get("toiminto") or "") in LUKUTOIMINNOT

    async def jaa(self, tehtavat) -> None:
        for tehtava in (tehtavat or [])[:TEHTAVIA_ENINTAAN]:
            if self.onluku(tehtava):
                t = self._luo(self._luku(tehtava))
                self.kesken.add(t)
                t.add_done_callback(self.kesken.discard)
            else:
                await self._aja(tehtava)

    async def _luku(self, tehtava) -> None:
        async with self._raja:
            await self._aja(tehtava)
        await self._laheta()
