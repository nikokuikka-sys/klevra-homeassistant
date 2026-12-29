"""🧖 Milloin sauna on lämmin (Niko 28.12.2026 klo 16.32: Klevra oppii, miten sauna lämpenee, ja kertoo ajan).

Puhdas laskenta ilman Home Assistantia (tests/test_saunaoppi.py). Suunnitelma: klevra-home docs/suunnitelmat/SAUNA-LAMPENEMINEN-2812.md.
🔴 Vain lukee löylyhuoneen mittaria. Kiuasta ei ohjata.
🔴 «Sauna on lämmin» vain mitatusta lämmöstä. Aika sanotaan vasta, kun opittuja kertoja on vähintään OPITTAVA_VAH ja virhe on siedettävä.

Käyrä on lista [[aste, sekuntia alusta]]: milloin kukin täysi aste ylittyi ensimmäisen kerran. Oven avaus ei siksi näy siinä laskuna, ja saman
käyrän voi lukea mille tahansa tavoitteelle. Aika on sekunteja (epoch)."""
from statistics import median

OLETUS = {"paalla": False, "anturi": None, "tavoite": 70, "puhuja": None,
          "kuulutukset": {"alku": True, "yleensa": True, "viisi": True, "yksi": True, "lammin": True}}
TAVOITE = (50, 90)
KERTOJA_MAX = 30
OPITTAVA_VAH = 3
ALKU_NOUSU_C = 5.0            # nousu pohjasta, jolla lämpeneminen varmistuu
UUSI_NOUSU_C, UUSI_AIKA_S = 10.0, 3 * 3600    # pian saunan jälkeen oven sulkeminen nostaa lämpöä: vaaditaan isompi nousu
ALKU_LUKEMIA = 3
ALKU_IKKUNA_S = 40 * 60
ALKU_LASKU_C = 1.0            # nousun aikana enintään näin iso lasku
HYPPY_C, HYPPY_C_MIN = 15.0, 4.0     # yhden lukeman hyppy (°C tai °C/min harvalla mittarilla): odotetaan seuraavaa
LEPO_LASKU_C = 10.0           # uusi kerta vasta, kun lämpö on laskenut näin paljon edellisestä huipusta
TASANNE_S = 10 * 60
LASKU_C, LASKU_S = 3.0, 5 * 60
OVI_C = 1.0                   # näin paljon alle huipun: arvio odottaa
LAMMIN_ALKU_C = 35.0          # lämpimästä aloitettu kerta ei muuta «yleensä»-aikaa
VIRHE_MAX_S = 10 * 60
YKSI_VALI_S, VIISI_VALI_S = 90, 330
JUMI_VAH_S = 5 * 60
VANHA_S = 120                 # tätä vanhempaa tapahtumaa ei kuuluteta jälkikäteen
ULKO_VAH = 8
KATKO_S = 30 * 60
NOPEUS = (0.7, 1.4)


def _luku(x):
    try:
        x = float(x)
    except (TypeError, ValueError):
        return None
    return x if x == x and -60 < x < 200 else None


def kelpo_asetukset(x):
    """Kelvolliset kentät. Kelvoton arvo jää pois."""
    x, ulos = x if isinstance(x, dict) else {}, {}
    if isinstance(x.get("paalla"), bool):
        ulos["paalla"] = x["paalla"]
    a = x.get("anturi")
    if isinstance(a, str) and a.startswith("sensor.") and len(a) <= 200:
        ulos["anturi"] = a
    t = x.get("tavoite")
    if isinstance(t, int) and not isinstance(t, bool) and TAVOITE[0] <= t <= TAVOITE[1]:
        ulos["tavoite"] = t
    if x.get("puhuja") in ("klevra", "koti"):
        ulos["puhuja"] = x["puhuja"]
    k = x.get("kuulutukset")
    if isinstance(k, dict) and k and all(n in OLETUS["kuulutukset"] and isinstance(v, bool) for n, v in k.items()):
        ulos["kuulutukset"] = dict(k)
    return ulos


# ── Käyrä ──

def aika_tasolla(kayra, c):
    """Sekunnit alusta siihen, kun `c` ylittyi. Alkulämmön alapuolella 0, huipun yläpuolella None."""
    if not kayra:
        return None
    if c <= kayra[0][0]:
        return float(kayra[0][1])
    for (a, s), (b, u) in zip(kayra, kayra[1:]):
        if c <= b:
            return s + (u - s) * (c - a) / (b - a)
    return None


def kesto(kerta, tavoite):
    return aika_tasolla(kerta["kayra"], tavoite)


def opitut(kerrat, tavoite):
    """Ehjät kerrat, jotka yltävät tavoitteeseen."""
    return [k for k in kerrat if k.get("ehja") and kesto(k, tavoite) is not None and k["kayra"][0][0] < tavoite - 5]


def yleensa(kerrat, tavoite):
    """Tavallinen lämpenemisaika sekunteina tai None. Lämpimästä saunasta aloitetut kerrat eivät ole mukana."""
    a = [kesto(k, tavoite) for k in opitut(kerrat, tavoite) if k["kayra"][0][0] <= LAMMIN_ALKU_C]
    return median(a) if len(a) >= OPITTAVA_VAH else None


def _jaljella_yhdesta(kayra, c, tavoite):
    loppu = aika_tasolla(kayra, tavoite)
    if loppu is None:
        return None
    alku = kayra[0][0]
    if c < alku:                     # nyt kylmempi kuin silloin alussa: jatketaan samaa keskinopeutta
        return loppu + (alku - c) * loppu / max(1.0, tavoite - alku)
    return loppu - aika_tasolla(kayra, c)


def _nopeus(kerrat, kayra, c):
    """Kuinka paljon hitaammin (yli 1) tai nopeammin (alle 1) lämpö nousee nyt kuin ennen. None = liian lyhyt näyttö."""
    nyt = aika_tasolla(kayra, c)
    if nyt is None:
        return None
    ennen = [x for x in kayra if x[1] <= nyt - 8 * 60 and c - x[0] >= 4]
    if not ennen:
        return None
    a, s = ennen[-1]
    muut = [aika_tasolla(k["kayra"], c) - aika_tasolla(k["kayra"], a) for k in kerrat if k["kayra"][0][0] <= a and aika_tasolla(k["kayra"], c) is not None]
    if not muut or median(muut) <= 0:
        return None
    return min(NOPEUS[1], max(NOPEUS[0], (nyt - s) / median(muut)))


def _ulkokerroin(kerrat, tavoite, ulko):
    """Ulkolämmön vaikutus: kerroin tai 1.0. Mukana vasta ULKO_VAH kerran jälkeen ja vain, jos se pienentää kodin omien kertojen virhettä."""
    if ulko is None:
        return 1.0
    p = [(k["ulko"], kesto(k, tavoite)) for k in kerrat if k.get("ulko") is not None]
    if len(p) < ULKO_VAH:
        return 1.0

    def sovita(q):
        m, ku = median([y for _, y in q]), sum(x for x, _ in q) / len(q)
        kk = sum(y for _, y in q) / len(q)
        d = sum((x - ku) ** 2 for x, _ in q)
        return m, (lambda u: kk + (sum((x - ku) * (y - kk) for x, y in q) / d if d else 0.0) * (u - ku))

    ilman = kanssa = 0.0
    for i, (u, y) in enumerate(p):
        m, f = sovita(p[:i] + p[i + 1:])
        ilman += abs(m - y)
        kanssa += abs(f(u) - y)
    if kanssa >= 0.9 * ilman:
        return 1.0
    m, f = sovita(p)
    return min(1.25, max(0.8, f(ulko) / m))


def jaljella(kerrat, kayra, c, tavoite, ulko=None):
    """Arvio sekunteina nykylämmöstä tavoitteeseen, tai None."""
    a = [x for x in (_jaljella_yhdesta(k["kayra"], c, tavoite) for k in kerrat) if x is not None]
    if not a:
        return None
    n = _nopeus(kerrat, kayra, c)
    return max(0.0, median(a) * (n if n is not None else _ulkokerroin(kerrat, tavoite, ulko)))


def virhe(kerrat, c, tavoite):
    """Kuinka paljon arvio on heittänyt tästä lämmöstä: neljä viidestä kodin omasta kerrasta osui tähän (s). None = liian vähän kertoja."""
    v = []
    for i, k in enumerate(kerrat):
        tosi = _jaljella_yhdesta(k["kayra"], c, tavoite)
        arvio = jaljella(kerrat[:i] + kerrat[i + 1:], k["kayra"], c, tavoite)
        if tosi is not None and arvio is not None:
            v.append(abs(arvio - tosi))
    if len(v) < OPITTAVA_VAH:
        return None
    v.sort()
    return v[-(-len(v) * 4 // 5) - 1]


def pyorista5(s):
    """Sekunnit → minuutit 5 minuutin välein: 10–60, None = alle 7,5 min, 61 = yli tunti."""
    m = s / 60.0
    if m < 7.5:
        return None
    return 61 if m >= 62.5 else max(10, int((m + 2.5) // 5) * 5)


# ── Yksi lämmitys kerrallaan ──

class Sauna:
    """`havainto(t, °C)` ja `tikki(t)` palauttavat kuulutettavat vaiheet: alku, viisi, yksi, lammin. Jokainen enintään kerran lämmitystä kohden."""

    def __init__(self, asetukset=None, kerrat=None, kesken=None):
        self.a = {**OLETUS, **(asetukset or {})}
        self.kerrat = list(kerrat or [])
        self.ulko = None
        self.muuttui = False                 # uusi kerta tai vaihe: tallenna
        k = kesken if isinstance(kesken, dict) else {}
        self.tila = k.get("tila") if k.get("tila") in ("lampenee", "pysahtyi", "lammin") else "lepo"
        self.alku = k.get("alku")
        self.kayra = [list(x) for x in k.get("kayra") or []]
        self.huippu, self.huippu_t = k.get("huippu"), k.get("huippu_t")
        self.ehja = k.get("ehja", True)
        self.ulko_alussa = k.get("ulko")
        self.sanottu = set(k.get("sanottu") or [])
        self.edellinen_huippu = k.get("edellinen_huippu")
        self.edellinen_t = k.get("edellinen_t")
        self.pohja = k.get("pohja")
        self.viime = tuple(k["viime"]) if k.get("viime") else None
        self.valit = list(k.get("valit") or [])
        self.naytteet, self._epailty, self._alle, self._viisi_t = [], None, None, None
        if self.tila != "lepo" and (self.alku is None or not self.kayra or self.huippu is None):
            self.tila = "lepo"

    def kesken(self):
        return {"tila": self.tila, "alku": self.alku, "kayra": self.kayra, "huippu": self.huippu, "huippu_t": self.huippu_t, "ehja": self.ehja,
                "ulko": self.ulko_alussa, "sanottu": sorted(self.sanottu), "edellinen_huippu": self.edellinen_huippu, "edellinen_t": self.edellinen_t, "pohja": self.pohja,
                "viime": list(self.viime) if self.viime else None, "valit": self.valit[-20:]}

    # ── mittari ──

    @property
    def vali(self):
        """Mittarin tavallinen lähetysväli lämpenemisen aikana (s) tai None."""
        return median(self.valit) if len(self.valit) >= ALKU_LUKEMIA else None

    def jumissa(self, nyt):
        return self.viime is None or nyt - self.viime[0] > max(JUMI_VAH_S, 3 * (self.vali or 0))

    def elossa(self, t):
        """Mittari lähetti saman lukeman uudelleen: arvo ei muutu, mutta mittari toimii."""
        if self.viime and t > self.viime[0]:
            self.viime = (t, self.viime[1])

    # ── lukema ──

    def havainto(self, t, c):
        c = _luku(c)
        if c is None or (self.viime and t < self.viime[0]):
            return []
        if self.viime and abs(c - self.viime[1]) > max(HYPPY_C, HYPPY_C_MIN * (t - self.viime[0]) / 60):
            if self._epailty is None or abs(c - self._epailty) > HYPPY_C:
                self._epailty = c           # yksittäinen virhelukema: vasta seuraava samanlainen kelpaa
                return []
        self._epailty = None
        if self.viime and t - self.viime[0] > KATKO_S and self.tila in ("lampenee", "pysahtyi"):
            self.ehja = False               # käyrässä on aukko: kerrasta ei opita
        if self.viime and self.tila == "lampenee" and t > self.viime[0]:
            self.valit = (self.valit + [t - self.viime[0]])[-20:]
        self.viime = (t, c)
        if self.tila == "lepo":
            return self._etsi_alku(t, c)
        return self._jatka(t, c)

    def _etsi_alku(self, t, c):
        if self.edellinen_huippu is not None:
            self.pohja = c if self.pohja is None else min(self.pohja, c)
            if self.edellinen_huippu - self.pohja < LEPO_LASKU_C:
                self.naytteet = []
                return []
        self.naytteet = [x for x in self.naytteet if x[0] >= t - ALKU_IKKUNA_S] + [(t, c)]
        i = min(range(len(self.naytteet)), key=lambda n: (self.naytteet[n][1], -n))
        nousu = self.naytteet[i:]
        raja = UUSI_NOUSU_C if self.edellinen_t is not None and t - self.edellinen_t < UUSI_AIKA_S else ALKU_NOUSU_C
        if c - nousu[0][1] < raja or len(nousu) <= ALKU_LUKEMIA:
            return []
        korkein = nousu[0][1]
        for _, x in nousu:
            if korkein - x > ALKU_LASKU_C:
                return []
            korkein = max(korkein, x)
        self.tila, self.alku, self.ehja, self.sanottu = "lampenee", nousu[0][0], True, set()
        self.ulko_alussa, self.kayra = self.ulko, [[nousu[0][1], 0.0]]
        self.valit = [b[0] - a[0] for a, b in zip(nousu, nousu[1:])]
        self.huippu, self.huippu_t = nousu[0][1], nousu[0][0]
        for x in nousu[1:]:
            self._kayraan(*x)
        self.naytteet, self._alle, self._viisi_t, self.muuttui = [], None, None, True
        ulos = ["alku"] if c < self.a["tavoite"] else []
        self.sanottu.add("alku")
        return ulos + self._lammin(c)

    def _kayraan(self, t, c):
        """Uudet täydet asteet käyrälle, aika suoralla edellisestä huipusta."""
        if c <= self.huippu:
            return
        h, ht = self.huippu, self.huippu_t
        if self.tila == "lammin" and t - ht > TASANNE_S:
            self.huippu, self.huippu_t = c, t       # kiuas on jo pitänyt lämpöä yllä: myöhempi nousu ei kerro lämpenemisestä
            return
        for aste in range(int(h) + 1, int(c) + 1):
            if aste > self.kayra[-1][0]:
                self.kayra.append([aste, round(ht + (t - ht) * (aste - h) / (c - h) - self.alku, 1)])
        self.huippu, self.huippu_t = c, t

    def _lammin(self, c):
        if self.tila != "lammin" and c >= self.a["tavoite"]:
            self.tila, self.muuttui = "lammin", True
            if "lammin" not in self.sanottu:
                self.sanottu |= {"lammin", "viisi", "yksi"}
                return ["lammin"]
        return []

    def _jatka(self, t, c):
        if self.tila == "pysahtyi" and c > self.huippu + 0.5:
            self.tila, self.muuttui = "lampenee", True      # lämpeneminen jatkui: arvio palaa, mutta kerrasta ei opita
        nousi = c > self.huippu
        self._kayraan(t, c)
        if nousi:
            self._alle = None
        elif self.huippu - c > LASKU_C:
            self._alle = self._alle or t
        else:
            self._alle = None
        if self.huippu - c >= LEPO_LASKU_C:
            self._paata()
            return []
        return self._lammin(c) or self.tikki(t)

    def _pysahtyiko(self, t):
        if self.tila == "lampenee" and (t - self.huippu_t >= max(TASANNE_S, 3 * (self.vali or 0)) or (self._alle is not None and t - self._alle >= LASKU_S)):
            self.tila, self.ehja, self.muuttui = "pysahtyi", False, True

    def _paata(self):
        """Lämmitys on ohi. Käyrä talteen. Tavoitteeseen yltänyt ehjä kerta opettaa."""
        k = self.kerta()
        self.kerrat = ([x for x in self.kerrat if abs(x["alku"] - k["alku"]) > 30 * 60] + [k])[-KERTOJA_MAX:]     # sama lämmitys voi tulla myös historiasta
        self.edellinen_huippu, self.edellinen_t, self.pohja = self.huippu, self.viime[0], self.viime[1]
        self.tila, self.kayra, self.alku, self.naytteet, self.muuttui = "lepo", [], None, [], True

    def kerta(self):
        return {"alku": round(self.alku), "kayra": [list(x) for x in self.kayra], "huippu": round(self.huippu, 1), "ulko": self.ulko_alussa, "ehja": bool(self.ehja)}

    def aseta_tavoite(self, tavoite):
        self.a["tavoite"] = tavoite
        if self.tila == "lammin" and self.huippu < tavoite:
            self.tila, self.muuttui = "lampenee", True
            self.sanottu -= {"lammin", "viisi", "yksi"}

    # ── arvio ──

    def arvio(self, nyt):
        """{jaljella_s, virhe_s} tai None. Ovi auki, pysähtynyt tai vaiti oleva mittari → None."""
        if self.tila != "lampenee" or self.jumissa(nyt) or self.huippu - self.viime[1] > OVI_C:
            return None
        o = opitut(self.kerrat, self.a["tavoite"])
        if len(o) < OPITTAVA_VAH:
            return None
        j, v = jaljella(o, self.kayra + [[self.huippu, self.huippu_t - self.alku]], self.huippu, self.a["tavoite"], self.ulko_alussa), virhe(o, self.huippu, self.a["tavoite"])
        if j is None or v is None or v > VIRHE_MAX_S:
            return None
        kulunut = min(nyt - self.huippu_t, 1.5 * max(60, self.vali or 60))     # lukemien välissä aika juoksee, mutta ei, jos lämpö ei enää nouse
        return {"jaljella_s": max(0.0, j - kulunut), "virhe_s": max(60.0, v, (self.vali or 0) / 2)}

    def sallittu(self, vaihe):
        """Riittääkö mittarin lähetysväli tähän kuulutukseen. None = ei vielä tiedossa."""
        raja = {"yksi": YKSI_VALI_S, "viisi": VIISI_VALI_S}.get(vaihe)
        return True if raja is None else None if self.vali is None else self.vali <= raja

    def tikki(self, nyt):
        """Ajan mukaan tulevat kuulutukset."""
        self._pysahtyiko(nyt)
        a = self.arvio(nyt)
        if a is None:
            return []
        j = a["jaljella_s"]
        if j <= 60 and "yksi" not in self.sanottu:
            if self.sallittu("yksi") and a["virhe_s"] <= 120 and (self._viisi_t is None or nyt - self._viisi_t >= 120):
                self.sanottu |= {"yksi", "viisi"}
                self.muuttui = True
                return ["yksi"]
        elif 150 < j <= 300 and "viisi" not in self.sanottu and self.sallittu("viisi") and a["virhe_s"] <= 300:
            self.sanottu.add("viisi")
            self._viisi_t, self.muuttui = nyt, True
            return ["viisi"]
        return []


# ── Lauseet ──

KIELET = ("fi", "sv", "da", "nb", "en")
_KYMMENET = ("kaksi", "kolme", "neljä", "viisi")
_GEN = {"kaksi": "kahden", "kolme": "kolmen", "neljä": "neljän", "viisi": "viiden"}
_INE = {"kaksi": "kahdessa", "kolme": "kolmessa", "neljä": "neljässä", "viisi": "viidessä"}
# 🔴 Suomessa luku taipuu, ja puhe voi lukea numeron väärin: minuutit sanoina. Muissa kielissä luku ei taivu.
SANAT_GEN = {10: "kymmenen", 15: "viidentoista", **{(i + 2) * 10 + v: _GEN[k] + "kymmenen" + ("viiden" if v else "") for i, k in enumerate(_KYMMENET) for v in (0, 5)}}
SANAT_INE = {10: "kymmenessä", 15: "viidessätoista", **{(i + 2) * 10 + v: _INE[k] + "kymmenessä" + ("viidessä" if v else "") for i, k in enumerate(_KYMMENET) for v in (0, 5)}}
# 🔴 Samat lauseet kuin äänitteissä (klevra_kaiuttimet/aanet/kuulutukset.json ja palvelimen kuulutusaanet.json): muuta kaikki yhtä aikaa.
LAUSEET = {
    "sauna_lampenee": {"fi": "Sauna lämpenee.", "sv": "Bastun värms upp.", "da": "Saunaen varmer op.", "nb": "Badstua varmes opp.", "en": "The sauna is heating up."},
    "sauna_lammin": {"fi": "Sauna on lämmin.", "sv": "Bastun är varm.", "da": "Saunaen er varm.", "nb": "Badstua er varm.", "en": "The sauna is hot."},
    "sauna_viisi": {"fi": "Sauna on lämmin noin viiden minuutin kuluttua.", "sv": "Bastun är varm om cirka fem minuter.", "da": "Saunaen er varm om cirka fem minutter.",
                    "nb": "Badstua er varm om cirka fem minutter.", "en": "The sauna will be hot in about five minutes."},
    "sauna_yksi": {"fi": "Sauna on lämmin noin minuutin kuluttua.", "sv": "Bastun är varm om cirka en minut.", "da": "Saunaen er varm om cirka et minut.",
                   "nb": "Badstua er varm om cirka ett minutt.", "en": "The sauna will be hot in about a minute."},
    "sauna_arvio_yli": {"fi": "Se on lämmin yli tunnin kuluttua.", "sv": "Den är varm om över en timme.", "da": "Den er varm om over en time.",
                        "nb": "Den er varm om over en time.", "en": "It'll be hot in over an hour."},
    "sauna_arvio_60": {"fi": "Se on lämmin noin tunnin kuluttua.", "sv": "Den är varm om cirka en timme.", "da": "Den er varm om cirka en time.",
                       "nb": "Den er varm om cirka en time.", "en": "It'll be hot in about an hour."},
    "sauna_yleensa_60": {"fi": "Sauna lämpenee yleensä noin tunnissa.", "sv": "Bastun är oftast varm på cirka en timme.", "da": "Saunaen er normalt varm på cirka en time.",
                         "nb": "Badstua er normalt varm på cirka en time.", "en": "The sauna usually heats up in about an hour."},
    **{f"sauna_arvio_{m}": {"fi": f"Se on lämmin noin {SANAT_GEN[m]} minuutin kuluttua.", "sv": f"Den är varm om cirka {m} minuter.", "da": f"Den er varm om cirka {m} minutter.",
                            "nb": f"Den er varm om cirka {m} minutter.", "en": f"It'll be hot in about {m} minutes."} for m in SANAT_GEN},
    **{f"sauna_yleensa_{m}": {"fi": f"Sauna lämpenee yleensä noin {SANAT_INE[m]} minuutissa.", "sv": f"Bastun är oftast varm på cirka {m} minuter.",
                              "da": f"Saunaen er normalt varm på cirka {m} minutter.", "nb": f"Badstua er normalt varm på cirka {m} minutter.",
                              "en": f"The sauna usually heats up in about {m} minutes."} for m in SANAT_INE},
}


def lauseet(avaimet, kieli="fi"):
    """Leikkeiden teksti kodin kuulutuskielellä. Tuntematon kieli → suomi."""
    return " ".join(LAUSEET[a][kieli if kieli in KIELET else "fi"] for a in avaimet)


def lause(vaihe, sauna, nyt, koti_sanoo=False, kieli="fi"):
    """(teksti, leikkeiden avaimet) tai None. `koti_sanoo`: kodin oma automaatio kertoo itse, että sauna lämpenee ja on lämmin."""
    k, osat = {**OLETUS["kuulutukset"], **(sauna.a.get("kuulutukset") or {})}, []
    if vaihe == "lammin":
        osat = ["sauna_lammin"] if k["lammin"] and not koti_sanoo else []
    elif vaihe in ("viisi", "yksi"):
        osat = [f"sauna_{vaihe}"] if k[vaihe] else []
    else:
        if k["alku"]:
            a = sauna.arvio(nyt)
            m = pyorista5(a["jaljella_s"]) if a else None
            if not koti_sanoo:
                osat.append("sauna_lampenee")
            if m:
                osat.append("sauna_arvio_yli" if m == 61 else f"sauna_arvio_{m}")
        y = yleensa(sauna.kerrat, sauna.a["tavoite"])
        m = pyorista5(y) if y is not None and k["yleensa"] else None
        if m and m != 61:
            osat.append(f"sauna_yleensa_{m}")
    return (lauseet(osat, kieli), osat) if osat else None


def kerrat_historiasta(rivit, asetukset, ulko=None):
    """Takautuva oppi: tarkka historia [(aika, °C)] saman tilakoneen läpi. Kesken jäänyt lämmitys ei ole mukana."""
    s = Sauna(asetukset)
    for t, c in sorted((t, _luku(c)) for t, c in rivit if _luku(c) is not None):
        if s.viime and t - s.viime[0] > KATKO_S and s.tila == "lammin":
            s._paata()
        s.ulko = ulko(t) if ulko else None
        s.havainto(t, c)
    return s.kerrat


def yhdista(omat, haetut):
    """Haetut kerrat omien joukkoon: sama lämmitys (alku alle 30 min päässä) vain kerran, oma kirjaus voittaa."""
    uudet = [h for h in haetut if all(abs(h["alku"] - o["alku"]) > 30 * 60 for o in omat)]
    return sorted(omat + uudet, key=lambda k: k["alku"])[-KERTOJA_MAX:]


def rivi(kerta, tavoite):
    """Lämmityskerta listaan."""
    s = kesto(kerta, tavoite) if kerta.get("ehja") else None
    syy = None if s is not None else "keskeytyi" if not kerta.get("ehja") else "ei_yltanyt"
    return {"alku": kerta["alku"], "alkulampo": round(kerta["kayra"][0][0], 1), "ulko": kerta.get("ulko"), "huippu": kerta["huippu"],
            "min": round(s / 60) if s is not None else None, "syy": syy}


def ehdota_tavoitetta(kerrat, tavoite):
    """Alempi tavoite, kun kaksi viimeisintä kertaa eivät yltäneet siihen, tai None."""
    v = kerrat[-2:]
    if len(v) < 2 or any(k["huippu"] >= tavoite for k in v):
        return None
    e = int(min(k["huippu"] for k in v) // 5) * 5
    return e if e >= TAVOITE[0] else None


def kaistale(kerrat, tavoite, pisteita=12):
    """Aiempien kertojen nopein ja hitain aika lämpötiloittain: [[°C, nopein s, hitain s]]."""
    o = opitut(kerrat, tavoite)
    if len(o) < OPITTAVA_VAH:
        return []
    alku, ulos = max(k["kayra"][0][0] for k in o), []
    for i in range(pisteita + 1):
        c = alku + (tavoite - alku) * i / pisteita
        a = [aika_tasolla(k["kayra"], c) for k in o]
        ulos.append([round(c, 1), round(min(a)), round(max(a))])
    return ulos
