"""⏰ AJASTETTU MUSIIKKI JA HERÄTYS (Niko 29.12.2026: «Rakenna Media mallikuvien mukaan»). Puhdas logiikka ilman Home Assistantia; ajo: musiikkiajastus_ha.py.

Ajastukset ovat kodissa, ja koti soittaa ne itse: ne toimivat myös nettikatkossa. Palvelin vain välittää pyynnöt.

🔴 Kello on kodin paikallinen aika. Kesäajan alkaessa puuttuva tunti soi tuntia myöhemmin, talviajan alkaessa kaksi kertaa tuleva tunti soi vain ensimmäisellä.
🔴 Sama herätys soi kerran päivässä (avain id:päivä:kello, levyllä ennen soittoa). Yli MYOHASSA_S myöhässä ei soiteta, vaan se kerrotaan.
"""
from __future__ import annotations

import copy
import re
import time
from datetime import date, datetime, timedelta

from .const import MEDIA_URI

MYOHASSA_S = 600
AJASTUKSIA_MAX, KOHTEITA_MAX, AJETUT_MAX = 20, 20, 100
LOPETA_MIN = (30, 60, 120)
TORKKU_S = 9 * 60
VOIMISTUU_S = 300
ILMOITUS_S = 3600                     # vanhempaa ei lähetetä puhelimeen
KELLO = re.compile(r"([01]\d|2[0-3]):([0-5]\d)")
TUNNUS = re.compile(r"[A-Za-z0-9_-]{1,40}")
SOITIN = re.compile(r"media_player\.[a-z0-9_]{1,200}")


class AjastusVirhe(Exception):
    pass


def _totuus(t, nimi, oletus):
    v = t.get(nimi, oletus)
    if not isinstance(v, bool):
        raise AjastusVirhe("ajastus_ei_kelpaa")
    return v


def kohteet(lista):
    if not isinstance(lista, list) or not 1 <= len(lista) <= KOHTEITA_MAX:
        raise AjastusVirhe("kaiuttimet_puuttuvat")
    ulos = {}
    for x in lista:
        eid, taso = (x.get("id"), x.get("taso")) if isinstance(x, dict) else (None, None)
        if not isinstance(eid, str) or not SOITIN.fullmatch(eid) or isinstance(taso, bool) or not isinstance(taso, int) or not 1 <= taso <= 100 or eid in ulos:
            raise AjastusVirhe("ajastus_ei_kelpaa")
        ulos[eid] = taso
    return [{"id": e, "taso": v} for e, v in ulos.items()]


def puhdista(t):
    """Sovelluksen ajastus → tallennettava muoto, tai AjastusVirhe. Mitään ei arvata eikä pudoteta hiljaa."""
    if not isinstance(t, dict) or not isinstance(t.get("id"), str) or not TUNNUS.fullmatch(t["id"]):
        raise AjastusVirhe("ajastus_ei_kelpaa")
    if not isinstance(t.get("kello"), str) or not KELLO.fullmatch(t["kello"]):
        raise AjastusVirhe("kello_ei_kelpaa")
    p = t.get("paivat", [])
    if not isinstance(p, list) or any(isinstance(d, bool) or not isinstance(d, int) or not 0 <= d <= 6 for d in p):
        raise AjastusVirhe("paivat_ei_kelpaa")
    m = t.get("lista") if isinstance(t.get("lista"), dict) else {}
    if not isinstance(m.get("uri"), str) or not re.fullmatch(MEDIA_URI, m["uri"]):
        raise AjastusVirhe("lista_ei_kelpaa")
    loppu = t.get("lopeta_min")
    if loppu is not None and (isinstance(loppu, bool) or loppu not in LOPETA_MIN):
        raise AjastusVirhe("ajastus_ei_kelpaa")
    return {"id": t["id"], "kello": t["kello"], "paivat": sorted(set(p)), "lista": {"uri": m["uri"], "nimi": str(m.get("nimi") or "")[:120]},
            "sekoita": _totuus(t, "sekoita", True), "kohteet": kohteet(t.get("kohteet")), "voimistuu": _totuus(t, "voimistuu", True), "lopeta_min": loppu,
            "vara": _totuus(t, "vara", True), "paalla": _totuus(t, "paalla", True)}


def hetki(kello, paiva, vyohyke):
    """Paikallinen kellonaika sinä päivänä. fold=0: talviajan alun kaksoistunti on ensimmäinen, kesäajan alun puuttuva tunti siirtyy eteenpäin."""
    h, m = KELLO.fullmatch(kello).groups()
    return datetime(paiva.year, paiva.month, paiva.day, int(h), int(m), tzinfo=vyohyke)


def yhteisia(a, b):
    return bool({x["id"] for x in a["kohteet"]} & {x["id"] for x in b["kohteet"]})


def yhdista(uusi, vanha):
    """Samassa kaiuttimessa soi yksi herätys kerrallaan: myöhempi jatkaa myös edellisen muissa huoneissa, jotta mikään huone ei hiljene."""
    omat = {x["id"] for x in uusi["kohteet"]}
    return {**uusi, "kohteet": [*uusi["kohteet"], *(x for x in vanha["kohteet"] if x["id"] not in omat)][:KOHTEITA_MAX]}


def taso_nyt(taso, kulunut_s, kesto_s=VOIMISTUU_S):
    """Hitaasti voimistuva taso: viidesosasta täyteen."""
    if kulunut_s >= kesto_s:
        return taso
    alku = max(1, round(taso / 5))
    return alku + int((taso - alku) * max(0, kulunut_s) / kesto_s)


class Musiikkiajastus:
    """Ajastukset, ajetut hetket, torkut, kesken olevat soitot ja kerrottavat viat. `torkut` ja `kesken`: {id: {aika, ajastus, …}}."""

    def __init__(self, data=None):
        d = data if isinstance(data, dict) else {}
        self.ajastukset = {}
        for x in d.get("ajastukset") if isinstance(d.get("ajastukset"), list) else []:
            try:
                a = puhdista(x)
            except AjastusVirhe:
                continue
            self.ajastukset[a["id"]] = {**a, "pvm": x.get("pvm") if self._pvm(x.get("pvm")) else None, "muutettu": self._luku(x.get("muutettu"))}
        self.ajetut = [k for k in d.get("ajetut") or [] if isinstance(k, str)][-AJETUT_MAX:]
        self.viimeksi = self._luku(d.get("viimeksi")) or None
        self.torkut, self.kesken = self._soitot(d.get("torkut")), self._soitot(d.get("kesken"))
        self.ilmoitukset = [x for x in d.get("ilmoitukset") or [] if isinstance(x, dict) and self._luku(x.get("aika"))][-5:]
        self.tulos = d.get("tulos") if isinstance(d.get("tulos"), dict) else None
        from .tulomusiikki import lue_tulo                   # tuo tästä tiedostosta tarkistukset

        self.tulo, self.lahto_pysayta = lue_tulo(d.get("tulo")), d.get("lahto_pysayta") is True
        self.tulo_tulos = d.get("tulo_tulos") if isinstance(d.get("tulo_tulos"), dict) else None
        from .tilannemusiikki import lue_muisti

        self.tilanteet = lue_muisti(d.get("tilanteet"))       # tilanteiden aloittama musiikki (tilannemusiikki.py)

    @staticmethod
    def _luku(x):
        return float(x) if isinstance(x, (int, float)) and not isinstance(x, bool) else 0

    @staticmethod
    def _pvm(x):
        try:
            return date.fromisoformat(x)
        except (TypeError, ValueError):
            return None

    @classmethod
    def _soitot(cls, d):
        return {k: x for k, x in d.items() if cls._soitto_ok(x)} if isinstance(d, dict) else {}

    @classmethod
    def _soitto_ok(cls, x):
        if not isinstance(x, dict) or not cls._luku(x.get("aika")):
            return False
        try:
            puhdista(x.get("ajastus"))
        except AjastusVirhe:
            return False
        return True

    def talteen(self):
        """Levylle. Kopio: tallennus kestää hetken, ja tila voi muuttua sen aikana."""
        return copy.deepcopy({"ajastukset": list(self.ajastukset.values()), "ajetut": self.ajetut[-AJETUT_MAX:], "viimeksi": self.viimeksi, "torkut": self.torkut,
                              "kesken": self.kesken, "ilmoitukset": self.ilmoitukset[-5:], "tulos": self.tulos,
                              "tulo": self.tulo, "lahto_pysayta": self.lahto_pysayta, "tulo_tulos": self.tulo_tulos, "tilanteet": self.tilanteet})

    # ── Muutokset ──

    def aseta(self, tiedot, nyt):
        a = puhdista(tiedot)
        if a["id"] not in self.ajastukset and len(self.ajastukset) >= AJASTUKSIA_MAX:
            raise AjastusVirhe("ajastuksia_liikaa")
        self.ajastukset[a["id"]] = {**a, "pvm": None, "muutettu": nyt.timestamp()}
        self._paivaa(self.ajastukset[a["id"]], nyt)

    def paalle(self, tunnus, paalla, nyt):
        a = self.ajastukset.get(tunnus) if isinstance(tunnus, str) else None
        if a is None or not isinstance(paalla, bool):
            raise AjastusVirhe("ajastusta_ei_loydy")
        a["paalla"], a["muutettu"] = paalla, nyt.timestamp()
        if not paalla:
            self.torkut.pop(tunnus, None)
        self._paivaa(a, nyt)

    def poista(self, tunnus):
        if not isinstance(tunnus, str) or self.ajastukset.pop(tunnus, None) is None:
            raise AjastusVirhe("ajastusta_ei_loydy")
        self.torkut.pop(tunnus, None)

    @staticmethod
    def _paivaa(a, nyt):
        """Kerran soivan päivä: seuraava kerta, kun kello on sen verran."""
        a["pvm"] = None
        if not a["paivat"]:
            tanaan = nyt.date()
            a["pvm"] = (tanaan if hetki(a["kello"], tanaan, nyt.tzinfo).timestamp() > nyt.timestamp() else tanaan + timedelta(days=1)).isoformat()

    # ── Aika ──

    def _paivat(self, a, alku, loppu):
        if a["paivat"]:
            d = alku
            while d <= loppu:
                if d.isoweekday() % 7 in a["paivat"]:
                    yield d
                d += timedelta(days=1)
        elif (d := self._pvm(a.get("pvm"))) is not None and d <= loppu:
            yield d

    @staticmethod
    def _avain(a, d):
        """Kellonaika kuuluu avaimeen: samana päivänä myöhemmäksi siirretty herätys soi."""
        return f"{a['id']}:{d.isoformat()}:{a['kello']}"

    def seuraava(self, a, nyt):
        """Seuraava soitto (datetime) tai None."""
        if not a["paalla"]:
            return None
        for d in self._paivat(a, nyt.date(), nyt.date() + timedelta(days=8)):
            h = hetki(a["kello"], d, nyt.tzinfo)
            if h.timestamp() > nyt.timestamp() and self._avain(a, d) not in self.ajetut:
                return h
        return None

    def herate(self, nyt):
        """Seuraava hetki, jolloin jotain on tehtävä (Unix-sekunnit), tai None."""
        ajat = [h.timestamp() for a in self.ajastukset.values() if (h := self.seuraava(a, nyt))]
        ajat += [t["aika"] for t in self.torkut.values()]
        return min(ajat) if ajat else None

    def erat(self, nyt):
        """Nyt soitettavat ajastukset. Merkitsee ne ajetuiksi: kutsuja tallentaa ennen soittoa. Myöhästynyt kerrotaan, ei soiteta."""
        ts, ulos = nyt.timestamp(), []
        alku = min(self.viimeksi if self.viimeksi is not None else ts, ts)
        for a in self.ajastukset.values():
            if not a["paalla"]:
                continue
            for d in self._paivat(a, nyt.date() - timedelta(days=2), nyt.date()):
                h, avain = hetki(a["kello"], d, nyt.tzinfo).timestamp(), self._avain(a, d)
                if not max(alku, a["muutettu"]) < h <= ts or avain in self.ajetut:
                    continue
                self.ajetut = [*self.ajetut, avain][-AJETUT_MAX:]
                if not a["paivat"]:
                    a["paalla"] = False
                if ts - h > MYOHASSA_S:
                    self.ilmoita(a, "myohassa", h, ts)
                else:
                    ulos.append((h, dict(a)))
        self.viimeksi = ts
        for tunnus in [k for k, t in self.torkut.items() if t["aika"] <= ts]:
            t = self.torkut.pop(tunnus)
            if ts - t["aika"] > MYOHASSA_S:
                self.ilmoita(t["ajastus"], "myohassa", t["aika"], ts)
            else:
                ulos.append((t["aika"], t["ajastus"]))
        return [a for _h, a in sorted(ulos, key=lambda x: x[0])]

    # ── Tulokset ──

    def ilmoita(self, a, syy, aika=None, nyt=None):
        """Herätys ei soinut: puhelimeen ilmoitus ja sivulle syy."""
        nyt = nyt or time.time()
        self.tulos = {"id": a["id"], "aika": int(nyt), "laji": None, "syy": syy}
        self.ilmoitukset = [*self.ilmoitukset, {"laji": "heratys", "id": a["id"], "aika": int(aika or nyt), "luotu": int(nyt), "kello": a["kello"], "syy": syy}][-5:]

    def ilmoita_kadonneet(self, nyt=None):
        """Kodin tiedosto vioittui, ja herätykset ovat poissa."""
        nyt = int(nyt or time.time())
        self.tulos = {"id": None, "aika": nyt, "laji": None, "syy": "kadonnut"}
        self.ilmoitukset = [*self.ilmoitukset, {"laji": "heratys", "id": None, "aika": nyt, "luotu": nyt, "kello": None, "syy": "kadonnut"}][-5:]

    def ilmoitettavat(self, nyt):
        return [x for x in self.ilmoitukset if 0 <= nyt - self._luku(x.get("luotu")) < ILMOITUS_S]
