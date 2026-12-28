"""Viimeisen 24 tunnin laskurit tunneittain: yhteyden katkot, soitto ja häiriöt. Vain muistissa.

`seurattu_h` kertoo, kuinka pitkältä ajalta luvut ovat: käynnistyksen jälkeen nolla katkoa ei tarkoita ehjää vuorokautta.
"""

from __future__ import annotations

import time

TUNTI_S = 3600
TUNTEJA = 24


class Vuorokausi:
    def __init__(self, kello=time.monotonic):
        self._kello, self._alku, self._tunnit = kello, kello(), {}

    def lisaa(self, laji):
        """Kutsuja huolehtii lukosta."""
        t = int(self._kello() // TUNTI_S)
        if t not in self._tunnit:
            self._tunnit = {k: v for k, v in self._tunnit.items() if t - k < TUNTEJA}
            self._tunnit[t] = {}
        self._tunnit[t][laji] = self._tunnit[t].get(laji, 0) + 1

    def yhteenveto(self):
        nyt = self._kello()
        t = int(nyt // TUNTI_S)
        rivit = [v for k, v in list(self._tunnit.items()) if t - k < TUNTEJA]
        return {**{laji: sum(r.get(laji, 0) for r in rivit) for laji in ("katkoja", "soitto_s", "hairioita_s")},
                "seurattu_h": min(TUNTEJA, round((nyt - self._alku) / TUNTI_S, 1))}
