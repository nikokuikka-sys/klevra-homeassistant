"""🔥 Lämpöpiiri: paikallinen termostaatti (rele + lämpöanturi) HA:ssa, ilman nettiä (HALLINTA 117, Home 8, Niko 20.12.2026).

Palvelin (klevra-home `lampopiiri.js`) antaa vain asetukset (HALLINTA `lampopiiri_aseta`); säätö pyörii täällä. Puhdas logiikka, ei HA-riippuvuutta;
HA-kääre on `lampopiiri_ha.py`.

🔴 Turvasäännöt:
  · «Lämmitys päällä» ja releen tila ovat eri asioita: NC-toimilaite (normaalisti kiinni) aukeaa jännitteellä (rele päällä = lämmitys päällä),
    NO-toimilaite (normaalisti auki) sulkeutuu jännitteellä (rele päällä = lämmitys POIS). Toimilajia ei arvata: ilman `toimilaji`:a piiri ei ohjaa.
  · Rajat: tavoite 5–35 °C. Jäätymissuoja 5 °C: anturin lukema ≤ 5 °C pakottaa lämmityksen päälle (ohittaa vähimmäisajan); ≥ 35 °C pakottaa pois.
  · Anturivika (ei lukua tai lukema vanhempi kuin `anturi_vanhenee_s`): OLETUS ylläpitosykli 15 min päällä / 45 min pois + ilmoitus käyttäjälle
    (Nikon päätös 20.12.2026 klo 21.4x; rele ei jää päälle jumiin); «lämmitys pois» vain käyttäjän valinnalla (`vika.tila` = pois).
    Tavoite 5 °C (jäätymissuojan taso) ei syklitä: lämmitys pois, jäätymissuoja pätee silti.
  · Hystereesi ja vähimmäisajat (päällä/pois) estävät releen pomppimisen. Käynnistyksen jälkeen vähimmäisajat nollautuvat.
  · Lopetus (Home 7, 22.12.2026): kun KÄYTÖSSÄ ollut piiri otetaan pois käytöstä, poistetaan tai saa toisen releen, vanha rele jää odottamaan
    sammutusta (`lopetukset`). Lämmitys kytketään pois vain, kun palvelin on kertonut `lopetukset: [{rele, vapaa: true}]`, eli Varttivahti ei ohjaa relettä.
    `vapaa: false` → releeseen ei kosketa. Tieto puuttuu tai null → odotetaan (tuntematon = ei komentoja), enintään 24 h.
"""
from __future__ import annotations

LAMPOPIIRI_AVAIN = "klevra_lampopiiri"
ALA_C = 5.0
YLA_C = 35.0
TOIMILAJIT = ("nc", "no")
TILAT = ("eko", "nukkua", "mukavuus", "tehostus")
VIKATILAT = ("pois", "sykli")
ANTURI_VANHENEE_OLETUS_S = 1800
LOPETUS_ODOTUS_S = 24 * 3600
LOPETUKSET = "_lopetukset"    # levyllä piirien rinnalla; vanha lisäosa ohittaa avaimen


class LampopiiriVirhe(ValueError):
    pass


def _luku(x):
    if isinstance(x, bool) or not isinstance(x, (int, float)) or x != x:
        return None
    return float(x)


def puhdista(t):
    """Palvelimelta tullut asetus → puhdistettu dict tai LampopiiriVirhe. Epäkelpo hylätään (ei arvata)."""
    if not isinstance(t, dict):
        raise LampopiiriVirhe("asetus_ei_kelpaa")
    pid = t.get("id")
    if isinstance(pid, bool) or not isinstance(pid, int) or pid < 1:
        raise LampopiiriVirhe("id_ei_kelpaa")
    rele, anturi = t.get("rele"), t.get("anturi")
    if not (isinstance(rele, str) and rele.startswith("switch.")):
        raise LampopiiriVirhe("rele_ei_kelpaa")
    if not (isinstance(anturi, str) and anturi.startswith("sensor.")):
        raise LampopiiriVirhe("anturi_ei_kelpaa")
    laji = t.get("toimilaji")
    if laji is not None and laji not in TOIMILAJIT:
        raise LampopiiriVirhe("toimilaji_ei_kelpaa")
    tavoite = _luku(t.get("tavoite_c"))
    if tavoite is None:
        raise LampopiiriVirhe("tavoite_ei_kelpaa")
    hyst = _luku(t.get("hystereesi_c"))
    if hyst is None or not 0.1 <= hyst <= 5:
        raise LampopiiriVirhe("hystereesi_ei_kelpaa")
    vika = t.get("vika") if isinstance(t.get("vika"), dict) else {}
    vtila = vika.get("tila", "sykli")
    if vtila not in VIKATILAT:
        raise LampopiiriVirhe("vikatila_ei_kelpaa")

    def sek(x, oletus, ala, yla):
        n = _luku(x)
        if n is None:
            return oletus
        return int(min(max(n, ala), yla))

    return {
        "id": pid, "rele": rele, "anturi": anturi, "toimilaji": laji,
        # 🔴 käytössä vain, kun toimilaji on valittu (ei oletusta)
        "kaytossa": t.get("kaytossa") is True and laji in TOIMILAJIT,
        "tila": t.get("tila") if t.get("tila") in TILAT else None,
        "tavoite_c": min(max(tavoite, ALA_C), YLA_C), "hystereesi_c": hyst,
        "min_paalla_s": sek(t.get("min_paalla_s"), 300, 0, 3600), "min_pois_s": sek(t.get("min_pois_s"), 300, 0, 3600),
        "vika": {"anturi_vanhenee_s": sek(vika.get("anturi_vanhenee_s"), ANTURI_VANHENEE_OLETUS_S, 60, 86400), "tila": vtila,
                 "sykli_paalla_s": sek(vika.get("sykli_paalla_s"), 900, 60, 3600), "sykli_pois_s": sek(vika.get("sykli_pois_s"), 2700, 60, 14400)},
    }


def rele_tila(lampo_paalla, toimilaji):
    """Haluttu lämmitystila → releen haluttu tila (True = rele päällä). NC: sama; NO: käänteinen."""
    if toimilaji == "nc":
        return bool(lampo_paalla)
    if toimilaji == "no":
        return not lampo_paalla
    raise LampopiiriVirhe("toimilaji_puuttuu")


def lampo_paalla_releesta(rele_paalla, toimilaji):
    return rele_tila(rele_paalla, toimilaji)   # sama kääntö molempiin suuntiin


def paata(a, lampo, lampo_ika_s, lampo_paalla, kulunut_s, vika_alku_s=None):
    """Yksi säätökierros. `a`: puhdistettu asetus. `lampo`: anturin lukema °C tai None. `lampo_ika_s`: lukeman ikä (None = tuntematon).
    `lampo_paalla`: lämmitys on nyt päällä (releestä luettuna, NC/NO huomioiden) tai None, jos tila ei ole tiedossa.
    `kulunut_s`: aika viime vaihdosta (None = ei vaihtoa tämän käynnin aikana → vähimmäisaikoja ei vaadita).
    `vika_alku_s`: aika anturivian alusta (syklille). Palauttaa {lampo_paalla: bool|None, syy, vika: bool}; None = älä koske."""
    if not a.get("kaytossa"):
        return {"lampo_paalla": None, "syy": "ei_kaytossa", "vika": False}
    v = a["vika"]
    luku = _luku(lampo)
    vanha = lampo_ika_s is None or lampo_ika_s > v["anturi_vanhenee_s"]
    if luku is None or vanha:
        if v["tila"] == "sykli" and a["tavoite_c"] > ALA_C:
            jakso = v["sykli_paalla_s"] + v["sykli_pois_s"]
            paalla = (vika_alku_s or 0) % jakso < v["sykli_paalla_s"]
            return {"lampo_paalla": paalla, "syy": "anturivika_sykli", "vika": True}
        return {"lampo_paalla": False, "syy": "anturivika_pois", "vika": True}
    if luku <= ALA_C:
        return {"lampo_paalla": True, "syy": "jaatymissuoja", "vika": False}
    if luku >= YLA_C:
        return {"lampo_paalla": False, "syy": "ylaraja", "vika": False}
    h = a["hystereesi_c"]
    halutaan = lampo_paalla
    if luku <= a["tavoite_c"] - h:
        halutaan = True
    elif luku >= a["tavoite_c"] + h:
        halutaan = False
    elif lampo_paalla is None:
        halutaan = False   # kaistalla eikä tilaa tiedossa: ei lämmitetä arvauksella
    if halutaan == lampo_paalla:
        return {"lampo_paalla": halutaan, "syy": "ei_muutosta", "vika": False}
    # vähimmäisajat: vain kun tila vaihtuu ja edellisestä vaihdosta tiedetään
    if kulunut_s is not None and lampo_paalla is not None:
        raja = a["min_paalla_s"] if lampo_paalla else a["min_pois_s"]
        if kulunut_s < raja:
            return {"lampo_paalla": lampo_paalla, "syy": "vahimmaisaika", "vika": False}
    return {"lampo_paalla": halutaan, "syy": "tavoite", "vika": False}


def luvat(t):
    """Palvelimen `lopetukset`-lista: [{rele, vapaa}]. Kelvottomat ohitetaan."""
    x = t.get("lopetukset") if isinstance(t, dict) else None
    return [e for e in x if isinstance(e, dict) and isinstance(e.get("rele"), str)] if isinstance(x, list) else []


class LampopiiriJoukko:
    """Piirit levylle talletettavassa muodossa: id → puhdistettu asetus."""

    def __init__(self, data=None):
        self.piirit = {}
        self.lopetukset = {}   # rele → {"id", "toimilaji", "alku" (epoch), "vapaa": True | None, "yritys"}
        for rele, e in ((data.get(LOPETUKSET) if isinstance(data, dict) else None) or {}).items():
            if isinstance(e, dict) and e.get("toimilaji") in TOIMILAJIT and _luku(e.get("alku")) is not None:
                self.lopetukset[rele] = {"id": e.get("id"), "toimilaji": e["toimilaji"], "alku": e["alku"], "vapaa": True if e.get("vapaa") is True else None, "yritys": 0}
        for k, v in (data or {}).items() if isinstance(data, dict) else []:
            try:
                p = puhdista(v)
                self.piirit[p["id"]] = p
            except LampopiiriVirhe:
                continue

    def talteen(self):
        return {**{str(k): v for k, v in self.piirit.items()}, **({LOPETUKSET: self.lopetukset} if self.lopetukset else {})}

    def _lopeta(self, vanha, uusi, t, nyt):
        """Kirjaa vapautuva rele ja palvelimen lupa. `uusi` = None, kun piiri poistettiin."""
        if vanha and vanha["kaytossa"] and (uusi is None or not uusi["kaytossa"] or uusi["rele"] != vanha["rele"]):
            self.lopetukset[vanha["rele"]] = {"id": vanha["id"], "toimilaji": vanha["toimilaji"], "alku": nyt, "vapaa": None, "yritys": 0}
        for lupa in luvat(t):
            if lupa["rele"] not in self.lopetukset:
                continue
            if lupa.get("vapaa") is False:
                del self.lopetukset[lupa["rele"]]      # toinen ohjaaja (Varttivahti): ei kosketa
            elif lupa.get("vapaa") is True:
                self.lopetukset[lupa["rele"]]["vapaa"] = True
        for p in self.piirit.values():                 # rele on taas käytössä olevalla piirillä: se ohjaa
            if p["kaytossa"]:
                self.lopetukset.pop(p["rele"], None)

    def lopetus_tila(self, rele):
        """Palvelimelle: `valmis` (ei odottavaa sammutusta), `kesken` (rele ei ole vielä sammunut) tai `odottaa_lupaa`."""
        e = self.lopetukset.get(rele)
        return "valmis" if e is None else ("kesken" if e["vapaa"] else "odottaa_lupaa")

    def aseta(self, t, nyt=0.0):
        """Palvelimen asetus. `poista: true` poistaa piirin. Palauttaa {hyvaksytty}."""
        if isinstance(t, dict) and t.get("poista") is True:
            pid = t.get("id")
            self._lopeta(self.piirit.pop(pid, None), None, t, nyt)
            return {"hyvaksytty": True, "poistettu": True}
        p = puhdista(t)
        # 🔴 sama rele vain yhdelle piirille (kaksoisohjaus)
        for k, x in self.piirit.items():
            if k != p["id"] and x["rele"] == p["rele"]:
                raise LampopiiriVirhe("rele_varattu")
        vanha = self.piirit.get(p["id"])
        self.piirit[p["id"]] = p
        self._lopeta(vanha, p, t, nyt)
        return {"hyvaksytty": True}


__all__ = ["LAMPOPIIRI_AVAIN", "ALA_C", "YLA_C", "LampopiiriJoukko", "LampopiiriVirhe", "lampo_paalla_releesta", "luvat", "paata", "puhdista", "rele_tila"]
