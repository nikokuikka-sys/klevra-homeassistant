"""Oppiva kylpyhuoneen puhallin (1.23.0, Niko 14.12.2026).

«kylpyhuoneen puhaltimen ominaisuudet jossa se oppii saunan käytön ja kosteudesta ja osaa päivittää sitä jatkuvasti
Home Assistant ja voisi lisätä myös että äkillinen kosteuden nousu laukaisee myös puhaltimen päälle mutta sammuttaa sen
tasaantuessa ja normaali kosteus arvossa jotta tila saadaan kuivatettua» — ja ohjaus paikallisesti, Shellyn anturia
lukien tiheämmin kuin Varttivahdin pilvikierros.

Varttivahdin puhallinautomaation säännöt (perustaso, käynnistys perustasosta, pois-raja, tasaantuminen, enimmäisaika
ja tauko, saunan aikana odotus ja kuivaus sen jälkeen, opitut piikit) kotona: jokainen anturin muutos arvioidaan heti,
eikä nettikatko pysäytä ohjausta.

Puhdas moduuli ilman Home Assistantia (`tests/test_oppiva.py`). Aika on sekunteja (epoch), kosteus prosentteja.
"""
from datetime import datetime, timezone

OLETUKSET = {
    "nousu": 10.0,            # %-yks. yli perustason → päälle
    "akillinen": 4.0,         # %-yks. nousu 5 minuutissa → päälle (suihku alkaa)
    "pois_marginaali": 3.0,   # pois, kun kosteus ≤ lähtötaso + tämä …
    "tasaantuminen": 1.0,     # … ja muutos 10 minuutissa ≤ tämä (lasku on tasaantunut)
    "min_kaynti_min": 5.0,
    "max_kaynti_min": 120.0,
    "tauko_min": 30.0,        # enimmäisajan jälkeen
    "yla": None,              # ehdoton yläraja (%), None = ei
    "sauna_raja": 70.0,       # °C: sauna käynnissä
    "kuivaus_max_min": 90.0,  # saunan jälkeinen kuivaus enintään
}
RAJAT = {
    "nousu": (3.0, 40.0), "akillinen": (1.0, 20.0), "pois_marginaali": (0.0, 15.0), "tasaantuminen": (0.2, 5.0),
    "min_kaynti_min": (1.0, 60.0), "max_kaynti_min": (10.0, 360.0), "tauko_min": (0.0, 240.0), "yla": (40.0, 100.0),
    "sauna_raja": (40.0, 110.0), "kuivaus_max_min": (10.0, 240.0),
}
LOKERO_S = 300               # perustason lokero 5 min
LOKEROITA = 7 * 24 * 12      # 7 vrk
PERUSTASO_IKKUNA = 72 * 12   # 72 h
LYHYT_S = 20 * 60            # raakanäytteet 20 min
TAPAHTUMIA = 120


class AsetusVirhe(ValueError):
    """Syykoodi sovellukselle."""


def asetukset(syote):
    """Käyttäjän asetukset rajattuina. Tuntematon avain ohitetaan, kelvoton arvo = virhe (ei hiljaa oletukseen)."""
    ulos = dict(OLETUKSET)
    for k, v in (syote or {}).items():
        if k not in OLETUKSET:
            continue
        if v is None or v == "":
            ulos[k] = OLETUKSET[k]
            continue
        try:
            x = float(v)
        except (TypeError, ValueError):
            raise AsetusVirhe("puhallin_asetus_ei_kelpaa") from None
        ala, yla = RAJAT[k]
        if x != x or x < ala or x > yla:
            raise AsetusVirhe("puhallin_asetus_ei_kelpaa")
        ulos[k] = round(x, 1)
    if ulos["max_kaynti_min"] < ulos["min_kaynti_min"]:
        raise AsetusVirhe("puhallin_asetus_ei_kelpaa")
    return ulos


def _kvantiili(arvot, q):
    a = sorted(arvot)
    if not a:
        return None
    i = (len(a) - 1) * q
    alempi = int(i)
    ylempi = min(alempi + 1, len(a) - 1)
    return a[alempi] + (a[ylempi] - a[alempi]) * (i - alempi)


class Oppiva:
    """Yhden puhaltimen oppiva ohjaus. `tila` on JSON-kelpoinen ja säilyy uudelleenkäynnistyksen yli."""

    def __init__(self, aset=None, tila=None):
        self.aset = asetukset(aset)
        t = tila if isinstance(tila, dict) else {}
        self.lokerot = [list(x) for x in (t.get("lokerot") or []) if isinstance(x, (list, tuple)) and len(x) == 2][-LOKEROITA:]
        self.lyhyt = [list(x) for x in (t.get("lyhyt") or []) if isinstance(x, (list, tuple)) and len(x) == 2]
        self.tila = t.get("tila") if t.get("tila") in ("odottaa", "kay", "tauko", "sauna", "kuivaus") else "odottaa"
        self.syy = t.get("syy")
        self.alkoi = t.get("alkoi")
        self.lahto = t.get("lahto")
        self.tauko_asti = t.get("tauko_asti")
        self.sauna_alkoi = t.get("sauna_alkoi")
        self.kuivaus_asti = t.get("kuivaus_asti")
        self.huippu = t.get("huippu")
        self.tapahtumat = [x for x in (t.get("tapahtumat") or []) if isinstance(x, dict)][-TAPAHTUMIA:]
        self.viimeisin = t.get("viimeisin")
        self.lampo = t.get("lampo")

    # ── Tila talteen ──────────────────────────────────────────────────────────

    def talteen(self):
        return {
            "lokerot": self.lokerot, "lyhyt": self.lyhyt, "tila": self.tila, "syy": self.syy, "alkoi": self.alkoi,
            "lahto": self.lahto, "tauko_asti": self.tauko_asti, "sauna_alkoi": self.sauna_alkoi,
            "kuivaus_asti": self.kuivaus_asti, "huippu": self.huippu, "tapahtumat": self.tapahtumat,
            "viimeisin": self.viimeisin, "lampo": self.lampo,
        }

    # ── Oppiminen ─────────────────────────────────────────────────────────────

    def _kirjaa(self, nyt, kosteus):
        """Raakanäyte lyhyeen ikkunaan ja 5 min lokeroon (lokeron viimeisin arvo)."""
        self.lyhyt.append([nyt, kosteus])
        self.lyhyt = [x for x in self.lyhyt if x[0] >= nyt - LYHYT_S]
        lokero = int(nyt // LOKERO_S) * LOKERO_S
        # 🔴 Puhaltimen käydessä mitattu kosteus ei ole «tavallinen taso»: suihkun ja saunan lukemat jäisivät
        # perustasoon ja nostaisivat käynnistysrajaa. Lokero kirjataan vain levossa.
        if self.tila not in ("odottaa",):
            return
        if self.lokerot and self.lokerot[-1][0] == lokero:
            self.lokerot[-1][1] = kosteus
        else:
            self.lokerot.append([lokero, kosteus])
            self.lokerot = self.lokerot[-LOKEROITA:]

    def perustaso(self, nyt=None):
        """(perustaso, alustava). 72 h lokeroiden 35. persentiili: lyhyet piikit eivät nosta sitä.
        Alle 3 h historialla alustava mediaani, alle 15 min ei mitään."""
        raja = (nyt or (self.lokerot[-1][0] if self.lokerot else 0)) - PERUSTASO_IKKUNA * LOKERO_S
        arvot = [x[1] for x in self.lokerot if x[0] >= raja]
        if len(arvot) < 3:
            return None, True
        if len(arvot) < 36:
            return round(_kvantiili(arvot, 0.5), 1), True
        return round(_kvantiili(arvot, 0.35), 1), False

    def _nousu(self, nyt, kosteus, ikkuna_s):
        vanhat = [x[1] for x in self.lyhyt if x[0] >= nyt - ikkuna_s]
        return kosteus - min(vanhat) if vanhat else 0.0

    def _muutos(self, nyt, kosteus, ikkuna_s):
        """Muutos ikkunan alusta (negatiivinen = laskee). None, jos ikkunassa ei ole tarpeeksi vanhaa näytettä."""
        vanhat = [x for x in self.lyhyt if x[0] <= nyt - ikkuna_s * 0.8]
        if not vanhat:
            return None
        return kosteus - vanhat[-1][1]

    def piikit(self, nyt):
        """Opitut toistuvat kosteuspiikit: tunti, jolla tapahtuma on alkanut vähintään 3 eri päivänä 14 vrk aikana."""
        raja = nyt - 14 * 86400
        tunnit = {}
        for e in self.tapahtumat:
            if (e.get("alku") or 0) < raja:
                continue
            d = datetime.fromtimestamp(e["alku"], tz=timezone.utc).astimezone()
            r = tunnit.setdefault(d.hour, {"paivat": set(), "kestot": [], "lajit": {}})
            r["paivat"].add(d.date().isoformat())
            if e.get("kesto_min") is not None:
                r["kestot"].append(e["kesto_min"])
            r["lajit"][e.get("laji") or "muu"] = r["lajit"].get(e.get("laji") or "muu", 0) + 1
        ulos = []
        for h, r in sorted(tunnit.items()):
            if len(r["paivat"]) >= 3:
                laji = max(r["lajit"], key=r["lajit"].get)
                ulos.append({"klo": f"{h:02d}:00", "paivia": len(r["paivat"]), "tyyppi": laji,
                             "kesto_min": round(sum(r["kestot"]) / len(r["kestot"])) if r["kestot"] else None})
        return ulos

    # ── Päätös ────────────────────────────────────────────────────────────────

    def _aloita(self, nyt, tila, syy, kosteus):
        self.tila, self.syy, self.alkoi = tila, syy, nyt
        lahto_ehdokkaat = [x[1] for x in self.lyhyt if x[0] >= nyt - 15 * 60] or [kosteus]
        self.lahto = round(min(lahto_ehdokkaat), 1)
        self.huippu = kosteus
        return "paalle"

    def _lopeta(self, nyt, syy):
        if self.alkoi is not None:
            laji = "sauna" if self.tila == "kuivaus" else ("suihku" if self.syy == "akillinen_nousu" else "muu")
            self.tapahtumat.append({"alku": self.alkoi, "loppu": nyt, "kesto_min": round((nyt - self.alkoi) / 60),
                                    "laji": laji, "syy": self.syy, "huippu": self.huippu, "lopetus": syy})
            self.tapahtumat = self.tapahtumat[-TAPAHTUMIA:]
        self.alkoi = None
        self.syy = syy
        if syy == "maksimiajan_tauko":
            self.tila, self.tauko_asti = "tauko", nyt + self.aset["tauko_min"] * 60
        else:
            self.tila = "odottaa"
        return "pois"

    def havainto(self, nyt, kosteus=None, lampo=None):
        """Uusi lukema tai ajastettu tarkistus (kosteus None). Palauttaa 'paalle', 'pois' tai None."""
        a = self.aset
        if lampo is not None:
            self.lampo = lampo
        if kosteus is None:
            kosteus = self.viimeisin
        else:
            self.viimeisin = kosteus
            self._kirjaa(nyt, kosteus)
        if kosteus is None:
            return None
        perus, _ = self.perustaso(nyt)

        # Sauna: puhallin odottaa saunan ajan ja kuivaa sen jälkeen (kuten Varttivahti).
        lampo = self.lampo
        if lampo is not None and lampo >= a["sauna_raja"]:
            if self.tila != "sauna":
                edellinen = self.tila
                self.tila, self.syy, self.sauna_alkoi = "sauna", "sauna_kaynnissa", nyt
                self.alkoi = None
                return "pois" if edellinen in ("kay", "kuivaus") else None
            return None
        if self.tila == "sauna":
            if lampo is not None and lampo < a["sauna_raja"] - 10:
                self.kuivaus_asti = nyt + a["kuivaus_max_min"] * 60
                r = self._aloita(nyt, "kuivaus", "saunan_jalkeen", kosteus)
                self.lahto = perus if perus is not None else self.lahto
                return r
            return None

        if self.tila == "tauko":
            if self.tauko_asti and nyt < self.tauko_asti:
                return None
            self.tila, self.tauko_asti = "odottaa", None

        if self.tila == "odottaa":
            if a["yla"] is not None and kosteus >= a["yla"]:
                return self._aloita(nyt, "kay", "yli_rajan", kosteus)
            if self._nousu(nyt, kosteus, 5 * 60) >= a["akillinen"]:
                return self._aloita(nyt, "kay", "akillinen_nousu", kosteus)
            if perus is not None and kosteus >= perus + a["nousu"]:
                return self._aloita(nyt, "kay", "yli_perustason", kosteus)
            return None

        # kay / kuivaus
        self.huippu = max(self.huippu or kosteus, kosteus)
        kesto_min = (nyt - (self.alkoi or nyt)) / 60
        if self.tila == "kuivaus" and self.kuivaus_asti and nyt >= self.kuivaus_asti:
            return self._lopeta(nyt, "kuivaus_valmis")
        if kesto_min >= a["max_kaynti_min"]:
            return self._lopeta(nyt, "maksimiajan_tauko")
        if kesto_min < a["min_kaynti_min"]:
            return None
        tavoitteet = [x for x in (self.lahto, perus) if x is not None]
        tavoite = (min(tavoitteet) if tavoitteet else kosteus) + a["pois_marginaali"]
        muutos = self._muutos(nyt, kosteus, 10 * 60)
        tasaantunut = muutos is not None and abs(muutos) <= a["tasaantuminen"]
        if kosteus <= tavoite and tasaantunut:
            return self._lopeta(nyt, "kuiva")
        return None

    def kuvaus(self, nyt):
        """Sovellukselle ja Home Assistantin antureille."""
        perus, alustava = self.perustaso(nyt)
        return {
            "tila": self.tila, "syy": self.syy, "kosteus": self.viimeisin, "lampo": self.lampo,
            "perustaso": perus, "perustaso_alustava": alustava,
            "kaynnistysraja": round(perus + self.aset["nousu"], 1) if perus is not None else None,
            "nousu_5min": round(self._nousu(nyt, self.viimeisin, 5 * 60), 1) if self.viimeisin is not None else None,
            "alkoi": self.alkoi, "lahto": self.lahto, "tauko_asti": self.tauko_asti, "kuivaus_asti": self.kuivaus_asti,
            "historia_h": round(len([x for x in self.lokerot if x[0] >= nyt - PERUSTASO_IKKUNA * LOKERO_S]) * LOKERO_S / 3600, 1),
            "piikit": self.piikit(nyt), "tapahtumat": self.tapahtumat[-10:], "asetukset": self.aset,
        }
