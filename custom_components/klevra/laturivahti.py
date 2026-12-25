"""🛟 Laturin katkosuoja (vahtikoira), vain testikoti (Niko 25.12.2026: «Hyväksyn katkosuojan testikotiin»; ei julkaisua koteihin ilman uutta lupaa).

Palvelimen ohjaamassa kuormanhallinnassa jokainen palvelimen vastaus uusii laturin luvan (`laturivahti`-kenttä, enintään 3 min).
Jos palvelimesta ei kuulu siihen mennessä, laturin virta lasketaan KERRAN minimiin. 🔴 Vahti ei koskaan nosta virtaa eikä kytke päälle.
🔴 Palvelimen lista ilman laturin riviä (paikallinen ohjaus, Varttivahti, kytkin pois) purkaa vahdin. Puuttuva kenttä (vanha tai
peruttu palvelin) ei pura eikä uusi: lupa vanhenee ja virta lasketaan (turvallinen suunta).
🔴 Uudelleenkäynnistyksen jälkeen lupa on vanhentunut (vain lyhyt armoaika ensimmäiselle vastaukselle). Lupa mitataan kodin monotonisella
kellolla vastaanotosta, ei palvelimen aikaleimasta."""
from __future__ import annotations

import re

LUPA_MAX_S = 180.0
KAYNNISTYS_ARMO_S = 60.0
MIN_OLETUS_A = 6.0
VARA_A = 0.5
_VIRTA = re.compile(r"(number|input_number)\.[a-z0-9_]+")
_KYTKIN = re.compile(r"(switch|input_boolean)\.[a-z0-9_]+")


def _luku(x):
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if v == v and abs(v) != float("inf") else None


class Laturivahti:
    def __init__(self, talteen=None, nyt: float = 0.0):
        """`talteen` = `talteen()`-tulos ennen uudelleenkäynnistystä; `nyt` = monotoninen kello."""
        self.a = {}
        for eid, r in (talteen or {}).items():
            if _VIRTA.fullmatch(str(eid)) and isinstance(r, dict) and _KYTKIN.fullmatch(str(r.get("kytkin") or "")):
                lauennut = bool(r.get("lauennut"))
                # 🔴 Jo lauennut on vanhentunut heti: muuten armoajan aikana aikataulu saisi nostaa virran, eikä vahti enää laskisi sitä (Home 10).
                self.a[eid] = {"kytkin": r["kytkin"], "min_a": _luku(r.get("min_a")) or MIN_OLETUS_A,
                               "asti": nyt if lauennut else nyt + KAYNNISTYS_ARMO_S, "lauennut": lauennut,
                               "armo": True}   # 🔴 armoaika lykkää vain laskua: katto pätee heti, kunnes palvelin vastaa (Home 10)

    def talteen(self) -> dict:
        return {eid: {"kytkin": r["kytkin"], "min_a": r["min_a"], "lauennut": r["lauennut"]} for eid, r in self.a.items()}

    def paivita(self, lupa, nyt: float) -> bool:
        """Palvelimen vastauksen `laturivahti`. Puuttuva (None) → ei muutosta. Palauttaa True, jos tallennettava tila muuttui."""
        if lupa is None:
            return False
        ennen = self.talteen()
        uusi = {}
        for x in lupa if isinstance(lupa, list) else []:
            if not isinstance(x, dict):
                continue
            v, k, s = str(x.get("virta_entity") or ""), str(x.get("kytkin_entity") or ""), _luku(x.get("voimassa_s"))
            if not _VIRTA.fullmatch(v) or not _KYTKIN.fullmatch(k) or s is None or s <= 0:
                continue
            uusi[v] = {"kytkin": k, "min_a": _luku(x.get("min_a")) or MIN_OLETUS_A, "asti": nyt + min(s, LUPA_MAX_S), "lauennut": False}
        self.a = uusi
        return self.talteen() != ennen

    def katto(self, virta_eid, nyt: float):
        """Ylin virta, kun lupa on vanhentunut (aikataulu ei saa nostaa), muuten None."""
        r = self.a.get(virta_eid)
        return r["min_a"] if r is not None and (r.get("armo") or nyt >= r["asti"]) else None

    def tick(self, nyt: float, laite_fn) -> list:
        """[("virta", entity_id, ampeerit)]: vanhentunut lupa, laturi päällä ja virta yli minimin. Kerran per lupa."""
        toimet = []
        for eid, r in self.a.items():
            if r["lauennut"] or nyt < r["asti"]:
                continue
            virta, kytkin = laite_fn(eid), laite_fn(r["kytkin"])
            v = _luku((virta or {}).get("arvo"))
            if v is None or (kytkin or {}).get("tila") != "on":
                continue          # tuntematon tai pois päältä: ei komentoa; katsotaan uudelleen (kytkin voi mennä päälle katkon aikana)
            mn = _luku((virta or {}).get("min"))
            kohde = max(r["min_a"], mn) if mn is not None else r["min_a"]
            if v <= kohde + VARA_A:
                continue
            r["lauennut"] = True
            toimet.append(("virta", eid, kohde))
        return toimet
