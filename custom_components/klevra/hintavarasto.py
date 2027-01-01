"""💶 KODIN HINTAVARASTO: pörssisähkön varttihinnat kotona (HALLINTA 142, varattu). Yksi varasto, jota käyttävät latauskirja, pörssiohjaus ja älylataus.

[Niko 1.1.2027: ohjaus ja data kotona; hinnat haetaan kotiin talteen etukäteen, jotta ohjaus ja kirjaus toimivat ilman palvelinta.]
  · Hinta on snt/kWh SIS. ALV, avain vartin alku epoch-sekunteina (UTC, jaollinen 900:lla). Vain pörssihinta: ei marginaalia, siirtoa eikä veroa.
  · PUUTTUVA HINTA ON None. Ei edellisen vartin hintaa, ei keskiarvoa, ei arvausta. Negatiivinen hinta on oikea hinta.
  · JÄÄDYTYS: vartille kerran tallennettu hinta ei muutu toisella toimituksella. Eroava arvo lasketaan `ristiriitoja`-lukuun.
  · Luku toimii myös menneelle ajalle (raportti, simulaatio) niin kauan kuin hinta on tallessa (SAILYTYS_S).
  · Koti ei hae hintoja itse: palvelin toimittaa ne (`hinnat_aseta`). Puhdas: ei Home Assistantia, ei levyä, ei kelloa.
"""
from __future__ import annotations

VARTTI_S = 900
SAILYTYS_S = 100 * 86400
KERRALLA_MAX = 4 * 24 * 100
HINTA_MIN, HINTA_MAX = -500.0, 5000.0


class HintaVirhe(Exception):
    """Toimitus ei kelpaa; viesti = syykoodi."""


def vartin_alku(t: float) -> int:
    return int(t // VARTTI_S) * VARTTI_S


class Hintavarasto:
    def __init__(self, tila=None):
        tila = tila or {}
        self.hinnat = {int(k): float(v) for k, v in (tila.get("hinnat") or {}).items()}
        self.haettu = tila.get("haettu")
        self.lahde = tila.get("lahde")
        self.ristiriitoja = int(tila.get("ristiriitoja") or 0)

    # ── luku ──
    def hinta(self, t: float):
        """Sen vartin hinta, johon hetki kuuluu, tai None."""
        return self.hinnat.get(vartin_alku(t))

    def vali(self, alku: float, loppu: float):
        """[(vartin alku, snt | None)] jokaiselle vartille, joka osuu välille [alku, loppu)."""
        return [(v, self.hinnat.get(v)) for v in range(vartin_alku(alku), int(loppu), VARTTI_S)] if loppu > alku else []

    def kattaa(self, alku: float, loppu: float) -> bool:
        v = self.vali(alku, loppu)
        return bool(v) and all(h is not None for _, h in v)

    def tunti(self, t: float):
        """Tunnin keskihinta neljästä vartista tai None, jos yksikin puuttuu."""
        a = int(t) - int(t) % 3600
        osat = [self.hinnat.get(a + i * VARTTI_S) for i in range(4)]
        return None if any(x is None for x in osat) else sum(osat) / 4

    def asti(self, nyt: float):
        """Viimeisen yhtenäisesti katetun vartin loppu hetkestä `nyt` eteenpäin, tai None, jos kuluvalla vartilla ei ole hintaa."""
        v = vartin_alku(nyt)
        if v not in self.hinnat:
            return None
        while v + VARTTI_S in self.hinnat:
            v += VARTTI_S
        return v + VARTTI_S

    def tila(self, nyt: float):
        return {"hintoja": len(self.hinnat), "ensimmainen": min(self.hinnat) if self.hinnat else None, "viimeinen": max(self.hinnat) if self.hinnat else None,
                "asti": self.asti(nyt), "haettu": self.haettu, "lahde": self.lahde, "ristiriitoja": self.ristiriitoja}

    # ── kirjoitus ──
    def aseta(self, lista, nyt: float, haettu=None, lahde=None):
        """[[vartin alku, snt], …] talteen. → {uusia, ristiriitoja}. Koko toimitus hylätään, jos yksikin rivi ei kelpaa (ei puolikasta tilaa)."""
        if not isinstance(lista, list) or len(lista) > KERRALLA_MAX:
            raise HintaVirhe("hinnat_ei_kelpaa")
        uudet = []
        for pari in lista:
            try:
                t, h = pari[0], float(pari[1])
            except (TypeError, ValueError, IndexError):
                raise HintaVirhe("hinnat_ei_kelpaa") from None
            if isinstance(t, bool) or not isinstance(t, int) or t % VARTTI_S or h != h or not (HINTA_MIN <= h <= HINTA_MAX):
                raise HintaVirhe("hinnat_ei_kelpaa")
            uudet.append((t, h))
        uusia = riita = 0
        for t, h in uudet:
            if t not in self.hinnat:
                self.hinnat[t] = h
                uusia += 1
            elif abs(self.hinnat[t] - h) > 1e-6:
                riita += 1
        self.ristiriitoja += riita
        raja = nyt - SAILYTYS_S
        self.hinnat = {t: h for t, h in self.hinnat.items() if t >= raja}
        if uudet:
            self.haettu = int(haettu) if isinstance(haettu, (int, float)) and not isinstance(haettu, bool) else int(nyt)
            self.lahde = str(lahde or "aula")[:20]
        return {"uusia": uusia, "ristiriitoja": riita}

    def tallennettava(self):
        return {"hinnat": {str(k): v for k, v in self.hinnat.items()}, "haettu": self.haettu, "lahde": self.lahde, "ristiriitoja": self.ristiriitoja}
