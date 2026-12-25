"""🛟 Laturin katkosuoja (vahtikoira), vain testikoti (Niko 25.12.2026: «Hyväksyn katkosuojan testikotiin»; ei julkaisua koteihin ilman uutta lupaa).

Palvelimen ohjaamassa kuormanhallinnassa jokainen palvelimen vastaus uusii laturin luvan (`laturivahti`-kenttä, enintään 3 min).
Jos palvelimesta ei kuulu siihen mennessä, laturin virta lasketaan KERRAN minimiin. 🔴 Vahti ei koskaan nosta virtaa eikä kytke päälle.
🔴 Lasku varmistetaan: ellei virta ole käynyt minimissä `VARMISTUS_S` kuluttua, komento uusitaan, enintään `YRITYKSET` kertaa (poikkeukseen päättynyt kutsu ei kuluta yritystä, vaan sitä yritetään niin kauan kuin
katko jatkuu). Kun virta on
käynyt minimissä, myöhempi nosto on käyttäjän oma eikä siihen kosketa.
⚠️ Vahti ei takaa, että pääsulake kestää: lasku tulee vasta luvan vanhennuttua (enintään 3 min), ja talon muu kulutus voi yhä ylikuormittaa.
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
VARMISTUS_S = 30.0
YRITYKSET = 3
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
                               "yritykset": int(_luku(r.get("yritykset")) or 0), "vahvistettu": bool(r.get("vahvistettu")), "lahetetty": None,
                               "armo": True}   # 🔴 armoaika lykkää vain laskua: katto pätee heti, kunnes palvelin vastaa (Home 10)

    def talteen(self) -> dict:
        return {eid: {"kytkin": r["kytkin"], "min_a": r["min_a"], "lauennut": r["lauennut"], "yritykset": r["yritykset"], "vahvistettu": r["vahvistettu"]}
                for eid, r in self.a.items()}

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
            uusi[v] = {"kytkin": k, "min_a": _luku(x.get("min_a")) or MIN_OLETUS_A, "asti": nyt + min(s, LUPA_MAX_S), "lauennut": False,
                       "yritykset": 0, "vahvistettu": False, "lahetetty": None}
        self.a = uusi
        return self.talteen() != ennen

    def katto(self, virta_eid, nyt: float):
        """Ylin virta, kun lupa on vanhentunut (aikataulu ei saa nostaa), muuten None."""
        r = self.a.get(virta_eid)
        return r["min_a"] if r is not None and (r.get("armo") or nyt >= r["asti"]) else None

    def tick(self, nyt: float, laite_fn, ohita=None) -> list:
        """[("virta", entity_id, ampeerit)]: vanhentunut lupa, laturi päällä ja virta yli minimin. `ohita(entity_id)` = toinen ohjaaja hoitaa
        (paikallinen kuormanhallinta): silloin mitään ei lähetetä eikä mitään merkitä."""
        toimet = []
        for eid, r in self.a.items():
            if r["vahvistettu"] or nyt < r["asti"] or (ohita is not None and ohita(eid)):
                continue
            virta, kytkin = laite_fn(eid), laite_fn(r["kytkin"])
            v = _luku((virta or {}).get("arvo"))
            if v is None:
                continue          # tuntematon: katsotaan uudelleen
            mn = _luku((virta or {}).get("min"))
            kohde = max(r["min_a"], mn) if mn is not None else r["min_a"]
            if v <= kohde + VARA_A:
                r["vahvistettu"] = r["yritykset"] > 0          # oma lasku meni perille; jo valmiiksi minimissä ei merkitse mitään
                continue
            if (kytkin or {}).get("tila") != "on" or r["yritykset"] >= YRITYKSET:
                continue          # pois päältä: ei komentoa (kytkin voi mennä päälle katkon aikana)
            if r["lahetetty"] is not None and nyt - r["lahetetty"] < VARMISTUS_S:
                continue
            r["lauennut"], r["yritykset"], r["lahetetty"] = True, r["yritykset"] + 1, nyt
            toimet.append(("virta", eid, kohde))
        return toimet

    def epaonnistui(self, virta_eid) -> None:
        """🔴 Kutsu päättyi poikkeukseen: komento ei mennyt perille, joten se ei kuluta yritystä (pääkoodari 2). Uusi yritys `VARMISTUS_S`
        kuluttua (`lahetetty` jää). Yritysten katto koskee vain onnistuneita kutsuja, joita laturi ei tottele."""
        r = self.a.get(virta_eid)
        if r is not None and r["yritykset"] > 0:
            r["yritykset"] -= 1
