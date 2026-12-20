"""🔌 «Yhdistä uudelleen» Shellylle [Niko 20.12.2026 klo 9.34; Home 5, Home 1 hyväksyi suunnitelman docs/suunnitelmat/shelly-yhdista-1220.md].

Wi-Fi-Shelly kävi offline-tilassa; Shelly Cloud näyttää sen onlinena, mutta HA näyttää «Ei yhteyttä» eikä palaa. Syy: HA:n shelly-integraatio
jättää entryn usein `loaded`-tilaan, vaikka laite on poissa, ja `ipvahti` ei koske `loaded`-entryyn. Tämä moduuli on puhdas (ei HA-tuontia):
  · `mykka`: kaikki entryn entiteetit ovat `unavailable` (laite on käytännössä poissa, vaikka entry on ladattu)
  · `valitse_tulos`: komennon tulos selkokielisenä koodina
  · `Varmistukset`: kertakäyttöinen, entryyn ja löytöön sidottu varmistustunniste «Päivitä osoite» -vahvistukselle (osoitetta ei vaihdeta ilman sitä)
🔴 Osoitteet ja MAC:t eivät mene lokiin eivätkä vastaukseen. Tunniste ei sisällä osoitetta."""
from __future__ import annotations

import secrets

MYKKA_MIN = 10                 # entiteetit yhtäjaksoisesti pois ennen kuin entry katsotaan mykäksi
VARMISTUS_ELINAIKA_S = 600     # «Päivitä osoite» -vahvistus voimassa 10 min
VARMISTUS_MAX = 20

LADATTU_UUDELLEEN = "ladattu_uudelleen"   # laite vastasi entryn osoitteessa ja entry latautui
EI_PALANNUT = "ei_palannut"               # laite vastaa, mutta entry ei latautunut uudelleenlatauksen jälkeen
OSOITE_MUUTTUNUT = "osoite_muuttunut"     # laite ei vastaa entryn osoitteessa, mutta löytyi (sama MAC) toisesta; vahvistus vaaditaan
EI_VASTAA = "ei_vastaa"
EI_SHELLY = "ei_shelly"                   # entryä ei löydy MAC:lla


def mac12(arvo) -> str | None:
    """«E4:B3:23:3F:89:60» tai «e4b3233f8960» → 12 pientä heksaa, muuten None."""
    s = "".join(c for c in str(arvo or "").lower() if c in "0123456789abcdef")
    return s if len(s) == 12 and len(str(arvo)) in (12, 17) else None


def entiteettiyhteenveto(tilat) -> tuple[int, int]:
    """`tilat` = entiteettien tilamerkkijonot (None = ei tilaa). → (entiteetteja, saatavilla). `unavailable` ja tilaton ei ole saatavilla."""
    lista = list(tilat or [])
    saatavilla = sum(1 for t in lista if t not in (None, "unavailable"))
    return len(lista), saatavilla


def mykka(entiteetteja: int, saatavilla: int) -> bool:
    """Laite on mykkä, kun sillä on entiteettejä eikä yksikään ole saatavilla."""
    return entiteetteja > 0 and saatavilla == 0


def valitse_tulos(vastaa: bool, entry_ladattu_jalkeen: bool, loytyi_muualta: bool) -> str:
    """Yhdistä-komennon tulos. `vastaa` = laite vastasi entryn osoitteessa (MAC täsmää)."""
    if vastaa:
        return LADATTU_UUDELLEEN if entry_ladattu_jalkeen else EI_PALANNUT
    return OSOITE_MUUTTUNUT if loytyi_muualta else EI_VASTAA


class Varmistukset:
    """Kertakäyttöiset tunnisteet: (entry_id, uusi osoite) → tunniste. Tunniste ei kerro osoitetta eikä sitä voi arvata."""

    def __init__(self):
        self._t = {}

    def luo(self, entry_id: str, host: str, nyt: float) -> str:
        self._t = {k: v for k, v in self._t.items() if v["asti"] > nyt}
        if len(self._t) >= VARMISTUS_MAX:
            self._t.pop(next(iter(self._t)))
        tunniste = secrets.token_urlsafe(16)
        self._t[tunniste] = {"entry_id": str(entry_id), "host": str(host), "asti": nyt + VARMISTUS_ELINAIKA_S}
        return tunniste

    def kayta(self, tunniste, entry_id: str, nyt: float) -> str | None:
        """Palauttaa sidotun osoitteen ja kuluttaa tunnisteen; väärä entry, vanhentunut tai tuntematon → None (tunniste kuluu vain onnistuessa
        ja vanhentuneena)."""
        v = self._t.get(str(tunniste or ""))
        if v is None:
            return None
        if v["asti"] <= nyt:
            self._t.pop(str(tunniste), None)
            return None
        if v["entry_id"] != str(entry_id):
            return None
        self._t.pop(str(tunniste), None)
        return v["host"]
