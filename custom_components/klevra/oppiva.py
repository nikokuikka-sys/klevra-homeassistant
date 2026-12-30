import math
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
    "lampo_min": None,        # °C: jäätymisraja (1.38.0), alle → ei käynnistetä, käynti lopetetaan
    "lampo_nousu": 3.0,       # °C 20 minuutissa (1.41.0): huoneen lämpö nousee äkillisesti → sauna lämpenee
    "kasin_sammutus": 1.0,    # 1.43.0: käsin (tai muun ohjauksen) käynnistämä puhallin sammutetaan, kun tila on kuiva
    "kasin_min_min": 30.0,    # … aikaisintaan näin monen minuutin käynnin jälkeen
    # 🌙 Niko 24.12.2026: käsin käynnistetty saa käydä hiljaisenakin aikana näin kauan (0 = sammutetaan heti kuten ennen).
    "kasin_hiljainen_min": 30.0,
    # 🌙 1.47.0 (korjausehdotus #179 «kellon aika välin kun puhallin ei käy ns yö»): hiljainen aika minuutteina
    # vuorokauden alusta (paikallista aikaa). Molemmat None = ei hiljaista aikaa. Yli keskiyön toimii (22.00–07.00).
    "hiljainen_alku": None,
    "hiljainen_loppu": None,
    # 🎚 1.52.0 [Niko 16.12.2026: «käyttäjä voisi muokata rajaa … nostamaan tätä perusrajaa jotta puhallin ei huutaisi koko
    # ajan … toimenpiteitä ja muutoksia jotka tekoäly huomioi»]: tavallisen kosteuden alaraja (%). Opittu perustaso ei laske
    # tämän alle, joten käynnistys- ja sammutusrajat nousevat sen mukana. None = vain opittu.
    "perus_min": None,
}
RAJAT = {
    "perus_min": (10.0, 95.0), "hiljainen_alku": (0.0, 1439.0), "hiljainen_loppu": (0.0, 1439.0), "lampo_nousu": (1.0, 15.0), "kasin_sammutus": (0.0, 1.0), "kasin_min_min": (5.0, 240.0), "kasin_hiljainen_min": (0.0, 240.0), "nousu": (3.0, 40.0), "akillinen": (1.0, 20.0), "pois_marginaali": (0.0, 15.0), "tasaantuminen": (0.2, 5.0),
    "min_kaynti_min": (1.0, 60.0), "max_kaynti_min": (10.0, 360.0), "tauko_min": (0.0, 240.0), "yla": (40.0, 100.0),
    "sauna_raja": (40.0, 110.0), "kuivaus_max_min": (10.0, 240.0), "lampo_min": (-30.0, 30.0),
}

# 🌀 1.38.0 PROFIILIT (Niko 15.12.2026: «puhaltimen osio jossa tekoäly tekee profiilin kuten Varttivahdissa»).
# Varttivahdin profiilit (Aula `puhallin-suunnitelma.cjs` PROFIILIT ja `sahko-puhallin-automaatio.js` SUOSITUKSET):
# oletusrajat ja käytös profiilin mukaan. Profiili antaa vain oletukset: käyttäjän omat arvot voittavat.
#   sauna      = saunan tunnistus lämpöanturista (odotus ja kuivaus)
#   jatkuva    = radon: käy koko ajan, ei sammuteta (paitsi asukas käsin → tauko)
#   lampo_min  = jäätymisraja: kylmää ilmaa ei puhalleta jäätyvään tilaan (lämpöanturi)
PROFIILIT = {
    "kylpyhuone": {"nimi": "Kylpyhuone", "oletukset": {"yla": 70.0, "nousu": 5.0, "min_kaynti_min": 15.0, "max_kaynti_min": 90.0},
                   "sauna": True, "jatkuva": False,
                   "kuvaus": "Suihku ja sauna: käynnistyy kosteuden noustessa, kuivaa saunan jälkeen."},
    "sauna": {"nimi": "Sauna", "oletukset": {"yla": 60.0, "nousu": 5.0, "min_kaynti_min": 30.0, "max_kaynti_min": 180.0},
              "sauna": True, "jatkuva": False,
              "kuvaus": "Odottaa saunan ajan ja kuivaa löylyhuoneen sen jälkeen."},
    "huippuimuri": {"nimi": "Huippuimuri", "oletukset": {"yla": 70.0, "nousu": 5.0, "min_kaynti_min": 15.0, "max_kaynti_min": 120.0,
                                                         "lampo_min": 5.0},
                    "sauna": False, "jatkuva": False,
                    "kuvaus": "Kosteusraja ja jäätymisraja +5 °C: kylmää ilmaa ei puhalleta jäätyvään tilaan."},
    "autotalli": {"nimi": "Autotalli", "oletukset": {"yla": 75.0, "nousu": 8.0, "min_kaynti_min": 30.0, "max_kaynti_min": 180.0,
                                                     "lampo_min": 5.0},
                  "sauna": False, "jatkuva": False,
                  "kuvaus": "Kosteusraja 75 %, jäätymisraja +5 °C. Märkä auto kuivuu ilman, että talli jäätyy."},
    "radon": {"nimi": "Radon", "oletukset": {"min_kaynti_min": 60.0},
              "sauna": False, "jatkuva": True,
              "kuvaus": "Jatkuva käynti, ei sammuteta. Ei tarvitse kosteusanturia."},
    "muu": {"nimi": "Muu", "oletukset": {}, "sauna": True, "jatkuva": False,
            "kuvaus": "Oletusrajat: opittu perustaso, äkillinen nousu ja saunan tunnistus."},
}
NIMI_PROFIILI = (("radon", "radon"), ("huippuimuri", "huippuimuri"), ("autotalli", "autotalli"), ("talli", "autotalli"),
                 ("sauna", "sauna"), ("kylpy", "kylpyhuone"), ("suihku", "kylpyhuone"), ("pesu", "kylpyhuone"),
                 ("wc", "kylpyhuone"), ("vessa", "kylpyhuone"))


def profiili_nimesta(*tekstit):
    """Varttivahdin `profiiliNimesta`: ensimmäinen osuma puhaltimen nimestä, laitteen nimestä tai huoneesta."""
    t = " ".join(str(x or "") for x in tekstit).lower()
    for sana, p in NIMI_PROFIILI:
        if sana in t:
            return p
    return None


def profiilit_sovellukselle():
    return [{"id": k, "nimi": v["nimi"], "kuvaus": v["kuvaus"], "oletukset": {**v["oletukset"]},
             "sauna": v["sauna"], "jatkuva": v["jatkuva"]} for k, v in PROFIILIT.items()]
LOKERO_S = 300               # perustason lokero 5 min
LOKEROITA = 7 * 24 * 12      # 7 vrk
PERUSTASO_IKKUNA = 7 * 24 * 12   # 1.49.0: 7 vrk (ennen 72 h), kuten Varttivahti oppii pidemmältä ajalta
LYHYT_S = 60 * 60            # raakanäytteet 60 min (1.45.0: hidas nousu vs. suihku)
TASANNE_S = 15 * 60          # 1.49.0: 15 min (ennen 20) — 1.45.0: näin kauan tasaisena käydessä = poistettava kosteus on poistettu
NOUSU_IKKUNA_S = 45 * 60     # 1.45.0: käynnistys perustason yli vaatii näin tuoreen nousun
KAYRA_S = 600                # käyrän piste 10 min
KAYRA_PISTEITA = 48 * 6      # 48 h
TAUKO_NOUSU = 10.0           # %-yks. tauon alimmasta lukemasta: uusi suihku tauon aikana (Niko 22.12.2026)
KASIN_TAUKO_S = 10 * 60      # käsin sammutuksen jälkeen uusi suihku voi käynnistää aikaisintaan näin pitkän ajan päästä
JALKI_S = 2 * 3600           # käynnin jälkeen äkillinen nousu on oltava suurempi (pomppaus, ei suihku)
JALKI_NOUSU = 10.0           # %-yks. pohjasta: käynnin jälkeinen pomppaus jää tämän alle
JALKI_TASO = 12.0            # %-yks. yli tavallisen: sama
SUIHKU_POHJA_S = 15 * 60     # suihkun koko mitataan tämän ajan pohjasta
HYPPAYS_S = 15 * 60          # harva anturi: kahden lukeman välinen muutos on tapahtunut enintään näin pitkässä ajassa ennen uutta lukemaa
VIRHELUKEMA = 25.0           # %-yks. yhdessä lukemassa: odotetaan vahvistus
VIRHELUKEMA_S = 120
ANTURIKATKO_S = 15 * 60      # anturia ei ole luettu näin pitkään: vanhat lukemat eivät kerro, milloin kosteus muuttui
LYHYT_VANHIN_S = 12 * 3600   # ikkunaa vanhempi viimeinen lukema on voimassa enintään näin kauan
TAPAHTUMIA = 500             # 1.42.0: pitkän historian käynnit ja lajikorjaukset


class AsetusVirhe(ValueError):
    """Syykoodi sovellukselle."""


def asetukset(syote):
    """Käyttäjän asetukset rajattuina. Tuntematon avain ohitetaan, kelvoton arvo = virhe (ei hiljaa oletukseen).
    1.38.0: `profiili` antaa oletukset (käyttäjän arvo voittaa); tuntematon profiili = virhe."""
    syote = dict(syote or {})
    profiili = syote.pop("profiili", None) or None
    if profiili is not None and profiili not in PROFIILIT:
        raise AsetusVirhe("puhallin_profiili_ei_kelpaa")
    ulos = dict(OLETUKSET)
    if profiili:
        ulos.update(PROFIILIT[profiili]["oletukset"])
    ulos["profiili"] = profiili
    for k, v in syote.items():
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


def arvo_hetkella(naytteet, t, porras=False):
    """Kosteus hetkellä t. Anturi ilmoittaa vain muuttuneen arvon, joten edellinen on voimassa uuteen lukemaan asti; muutos jaetaan tasan
    enintään HYPPAYS_S:n matkalle, jottei yksi harva lukema näytä nousseen hetkessä. Ennen ensimmäistä lukemaa = ensimmäinen.
    `porras` = vain oikeasti ilmoitettu arvo ilman jakamista."""
    edellinen = None
    for x in naytteet:
        if x[0] > t:
            if edellinen is None:
                return x[1]
            if porras:
                return edellinen[1]
            alku = max(edellinen[0], x[0] - HYPPAYS_S)
            return edellinen[1] if t <= alku else edellinen[1] + (x[1] - edellinen[1]) * (t - alku) / (x[0] - alku)
        edellinen = x
    return edellinen[1] if edellinen else None


def _ikkunan_pohja(naytteet, alku):
    """Alin kosteus hetkestä `alku` eteenpäin. Yksittäinen alaspäin poikkeava lukema (anturivirhe) ohitetaan."""
    arvot = [arvo_hetkella(naytteet, alku, True)]
    for i, x in enumerate(naytteet):
        if x[0] < alku:
            continue
        if 0 < i < len(naytteet) - 1 and min(naytteet[i - 1][1], naytteet[i + 1][1]) - x[1] > VIRHELUKEMA:
            continue
        arvot.append(x[1])
    return min(arvot)


def suihkun_arvio(naytteet, nyt, akillinen, perus=None, loppu=0):
    """None = kosteus ei nouse jyrkästi. Muuten {syy, nousu, raja}; syy None = suihku, muuten miksi jyrkkä nousu ei ole suihku:
    «virhelukema», «pomppaus» (juuri päättynyt käynti), «pieni» (käsien pesu, oven avaus, pyykki)."""
    if not naytteet:
        return None
    k = naytteet[-1][1]
    ennen = arvo_hetkella(naytteet, nyt - 300)
    if k - ennen < akillinen:
        return None
    if len(naytteet) > 1 and k - naytteet[-2][1] > VIRHELUKEMA and nyt - naytteet[-1][0] < VIRHELUKEMA_S:
        return {"syy": "virhelukema", "nousu": round(k - ennen, 1), "raja": None}
    pohja = _ikkunan_pohja(naytteet, nyt - SUIHKU_POHJA_S)
    koko, taso = k - pohja, None if perus is None else k - perus
    suuri = akillinen + min(akillinen, 4.0)               # oletuksella 8 %-yks.
    kestava = akillinen + min(akillinen / 2, 2.0)         # oletuksella 6 %-yks., kun nousu on jatkunut yli 5 min ja jatkuu yhä
    if nyt - (loppu or 0) < JALKI_S:
        if koko >= max(JALKI_NOUSU, suuri) and (taso is None or taso >= max(JALKI_TASO, suuri)):
            return {"syy": None, "nousu": round(koko, 1), "raja": None}
        return {"syy": "pomppaus", "nousu": round(koko, 1), "raja": max(JALKI_NOUSU, suuri)}
    # Nousun jatkuminen todetaan vain ilmoitetuista arvoista: jaettu muutos näyttäisi oven avauksen alkaneen aiemmin.
    jatkuu = (arvo_hetkella(naytteet, nyt - 300, True) >= pohja + akillinen * 0.375
              and k - arvo_hetkella(naytteet, nyt - 120, True) >= akillinen * 0.25)
    if (koko >= suuri or (jatkuu and koko >= kestava)) and (taso is None or taso >= kestava):
        return {"syy": None, "nousu": round(koko, 1), "raja": None}
    return {"syy": "pieni", "nousu": round(koko, 1), "raja": suuri}


def suihku_alkoi(naytteet, nyt, akillinen, perus=None, loppu=0) -> bool:
    """🚿 Äkillinen kosteuden nousu = suihku (Niko 29.12.2026: «äkillinen kosteuden nousu lyhyessä ajassa»). Jyrkkyys JA koko, riippumatta
    puhaltimen Kosteusrajasta. `naytteet` = [[epoch, kosteus], …] vanhin ensin, uusin mukana; `nyt` voi olla uusinta lukemaa myöhemmin, ja
    ikkunaa vanhempi viimeinen lukema kannattaa säilyttää (harva anturi). `perus` = tavallinen taso tai None, `loppu` = edellisen käynnin loppu.
    Yhteinen: oppiva puhallin ja suihkun ajan kaiutin."""
    a = suihkun_arvio(naytteet, nyt, akillinen, perus, loppu)
    return a is not None and a["syy"] is None


SAUNA_NOUSU = 10.0   # °C 20 minuutissa löylyhuoneessa: sauna lämpenee
SAUNA_LASKU = 5.0    # °C huipusta: sauna jäähtyy
SAUNA_KATKO_S = 30 * 60   # saunan anturi poissa näin kauan: viimeisin lukema ei enää kerro lämmöstä (sama raja kuin saunaoppi.KATKO_S)
SAUNA_OHI_S = 8 * 3600   # käsin lopetetun saunan esto enintään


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
        self.alkuanalyysi = t.get("alkuanalyysi") if isinstance(t.get("alkuanalyysi"), dict) else None
        # 📈 1.41.0: käyrä 10 min välein [aika, kosteus, lämpö, käy 0/1] 48 h ja huoneen lämmön lyhyt ikkuna (saunan tunnistus).
        self.kayra = [list(x) for x in (t.get("kayra") or []) if isinstance(x, (list, tuple)) and len(x) == 4][-KAYRA_PISTEITA:]
        self.lyhyt_l = [list(x) for x in (t.get("lyhyt_l") or []) if isinstance(x, (list, tuple)) and len(x) == 2]
        self.sauna_huippu_l = t.get("sauna_huippu_l")
        # 🧖 #412 (Niko 16.12.2026): löylyhuoneen oma anturi. `lampo` = kylpyhuoneen (huoneen) lämpö, `sauna_l` = löylyhuone.
        # `sauna_anturi` asetetaan puhaltimelta joka arviolla (ei talteen): ilman sitä vanha yhden anturin sääntö.
        self.sauna_anturi = False
        self.sauna_l = t.get("sauna_l")
        # Milloin saunan lämpötilan anturi katosi (None = lukee). Ei talteen: uudelleenkäynnistyksen jälkeen anturi saa palata rauhassa.
        self.sauna_puuttuu = None
        # Käyrän saunasarja omana listanaan [aika, °C]: vanha sovellus hylkää 5 arvon käyräpisteet (r.count == 4).
        self.kayra_s = [list(x) for x in (t.get("kayra_s") or []) if isinstance(x, (list, tuple)) and len(x) == 2][-KAYRA_PISTEITA:]
        # Löylyhuoneen lyhyt ikkuna (nousu 20 min) ja saunakerran huippu (jäähtymisen tunnistus).
        self.lyhyt_s = [list(x) for x in (t.get("lyhyt_s") or []) if isinstance(x, (list, tuple)) and len(x) == 2]
        self.sauna_huippu_s = t.get("sauna_huippu_s")
        # 🧠 1.45.0: taso, johon puhallin ei enää saanut kosteutta laskemaan (tilan yleinen kosteus, ei suihkua).
        self.este_taso = t.get("este_taso")
        # ✋ 1.153.5: asukas sammutti puhaltimen käsin → ei uutta käynnistystä samasta kosteudesta (ks. `sammutettu_kasin`).
        self.kasin_pois = bool(t.get("kasin_pois"))
        # 🌙 Käsin käynnistetyn hiljaisen ajan lupa päättyy (None = ei lupaa).
        self.kasin_yo_asti = t.get("kasin_yo_asti")
        # 🚿 22.12.2026: tauon alin lukema ja alku, jotta uusi suihku tunnistetaan tauon aikana.
        self.tauko_pohja = t.get("tauko_pohja")
        self.tauko_alkoi = t.get("tauko_alkoi")
        # 🧖 27.12.2026: asukas lopetti saunan käsin → sama kuuma sauna ei aloita tilaa uudelleen (ks. `lopeta_sauna`).
        self.sauna_ohi = t.get("sauna_ohi")
        self.sauna_ohi_huippu = t.get("sauna_ohi_huippu")
        # 🕚 1.153.5: Home Assistantin aikavyöhyke (puhallin.py asettaa). None = prosessin vyöhyke.
        self.vyohyke = None
        # 🚿 Jyrkkä nousu, joka ei käynnistänyt puhallinta: `_jyrkka` kesken, `ohitettu` valmis ohjauslokiin (puhallin.py ottaa sen). Ei talteen.
        self._jyrkka = None
        self.ohitettu = None
        # Milloin anturi viimeksi antoi luvun (myös muuttumattoman). Talteen, jotta Home Assistantin seisokki on katko.
        self.luettu = t.get("luettu")
        self.anturi_vanha = False    # kosteusanturia ei ole kuultu: viimeisin lukema ei kerro tästä hetkestä (anturituoreus.py)

    # ── Tila talteen ──────────────────────────────────────────────────────────

    def talteen(self):
        return {
            "lokerot": self.lokerot, "lyhyt": self.lyhyt, "tila": self.tila, "syy": self.syy, "alkoi": self.alkoi,
            "lahto": self.lahto, "tauko_asti": self.tauko_asti, "sauna_alkoi": self.sauna_alkoi,
            "kuivaus_asti": self.kuivaus_asti, "huippu": self.huippu, "tapahtumat": self.tapahtumat,
            "viimeisin": self.viimeisin, "lampo": self.lampo, "alkuanalyysi": self.alkuanalyysi,
            "kayra": self.kayra, "lyhyt_l": self.lyhyt_l, "sauna_huippu_l": self.sauna_huippu_l, "este_taso": self.este_taso,
            "kasin_pois": self.kasin_pois, "kasin_yo_asti": self.kasin_yo_asti, "tauko_pohja": self.tauko_pohja, "tauko_alkoi": self.tauko_alkoi,
            "sauna_l": self.sauna_l, "kayra_s": self.kayra_s, "lyhyt_s": self.lyhyt_s, "sauna_huippu_s": self.sauna_huippu_s,
            "sauna_ohi": self.sauna_ohi, "sauna_ohi_huippu": self.sauna_ohi_huippu, "luettu": self.luettu,
        }

    # ── Oppiminen ─────────────────────────────────────────────────────────────

    def _kirjaa(self, nyt, kosteus):
        """Raakanäyte lyhyeen ikkunaan ja 5 min lokeroon (lokeron viimeisin arvo)."""
        self.lyhyt.append([nyt, kosteus])
        # Yksi ikkunaa vanhempi lukema jää: se oli voimassa ikkunan alussa.
        vanhat = [x for x in self.lyhyt if nyt - LYHYT_VANHIN_S <= x[0] < nyt - LYHYT_S]
        self.lyhyt = vanhat[-1:] + [x for x in self.lyhyt if x[0] >= nyt - LYHYT_S]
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
        """(perustaso, alustava). 7 vrk lokeroiden MEDIAANI (1.49.0, korjausehdotus #197: Varttivahdin tapa).
        Ennen 72 h:n 35. persentiili: se painoi tason tavallista kuivemmaksi, ja puhallin yritti kuivata tilan sen alle
        («yrittää liian kuivaksi»). Lyhyet piikit eivät nosta mediaania. Alle 3 h historialla alustava, alle 15 min ei mitään."""
        raja = (nyt or (self.lokerot[-1][0] if self.lokerot else 0)) - PERUSTASO_IKKUNA * LOKERO_S
        arvot = [x[1] for x in self.lokerot if x[0] >= raja]
        if len(arvot) < 3:
            return None, True
        p = _kvantiili(arvot, 0.5)
        ala = self.aset.get("perus_min")
        if ala is not None and p < ala:
            p = ala   # 🎚 1.52.0: käyttäjän asettama alaraja voittaa opitun
        return round(p, 1), len(arvot) < 36

    def _nousu(self, nyt, kosteus, ikkuna_s):
        return kosteus - _ikkunan_pohja(self.lyhyt, nyt - ikkuna_s) if self.lyhyt else 0.0

    def anturi_luettu(self, nyt, kuultu=None):
        """Anturilla on nyt luku. `kuultu` = milloin lukema on kuultu, jos se tiedetään (Bluetooth): katko alkaa siitä. Katkon jälkeen nousu mitataan alusta: muuten poissa ollut anturi näyttäisi äkillistä nousua, kun se palaa.
        True = katko päättyi: anturin nykyinen luku on kirjattava uudeksi lähtötasoksi."""
        kuultu = nyt if kuultu is None else kuultu
        katko = self.luettu is not None and kuultu - self.luettu > ANTURIKATKO_S
        if katko:
            self.lyhyt = []
        self.luettu = max(self.luettu or 0, kuultu)
        return katko

    def _suihku(self, nyt, perus):
        """`suihkun_arvio` tämän puhaltimen lukemista."""
        loppu = (self.tapahtumat[-1].get("loppu") or 0) if self.tapahtumat else 0
        return suihkun_arvio(self.lyhyt, nyt, self.aset["akillinen"], perus, loppu)

    def _seuraa_jyrkkaa(self, nyt, kaynnistyi):
        """Jyrkkä nousu, joka päättyi ilman käynnistystä → yksi rivi ohjauslokiin. Kirjataan vasta nousun päätyttyä, koska suihku ylittää
        ensin pienen nousun rajan."""
        if kaynnistyi or self.tila in ("kay", "kuivaus") or not self.lyhyt or self.profiili["jatkuva"]:
            self._jyrkka = None
            return
        perus, _ = self.perustaso(nyt)
        a = self._suihku(nyt, perus)
        if a is None:
            # Käsien pesu ja muu pieni heilahdus ei tuo riviä: rivi kertoo nousut, joita asukas voisi luulla suihkuksi.
            if self._jyrkka and self._jyrkka["nousu"] >= self.aset["akillinen"] * 1.5:
                self.ohitettu = self._jyrkka
            self._jyrkka = None
            return
        if self.tila in ("sauna", "tauko"):
            syy = self.tila
        elif self.hiljaista(nyt):
            syy = "hiljainen_aika"
        elif self.aset.get("lampo_min") is not None and self.lampo is not None and self.lampo < self.aset["lampo_min"]:
            syy = "jaatymisraja"
        elif self.kasin_pois:
            syy = "kasin_pois"
        else:
            syy = a["syy"] or "pieni"
        if self._jyrkka is None or a["nousu"] >= self._jyrkka["nousu"]:
            self._jyrkka = {"syy": syy, "nousu": a["nousu"], "raja": a["raja"], "kosteus": self.viimeisin}

    def _paikallinen(self, t):
        """🕚 1.153.5 (Niko 21.12.2026 «yö on 23 eteenpäin määritelty ja silti se käy»): kellonaika Home Assistantin
        aikavyöhykkeellä. Kontin oma vyöhyke voi olla UTC, jolloin hiljainen aika alkaisi Suomessa 2–3 h myöhässä."""
        return datetime.fromtimestamp(t, tz=timezone.utc).astimezone(self.vyohyke)

    def sammutettu_kasin(self, nyt):
        """✋ 1.153.5 (Niko 21.12.2026 «sammuttelen sitä»): asukkaan sammutus pitää. Tauon jälkeen puhallin käynnistyy
        itsestään vasta, kun kosteus on käynyt tavallisella tasolla, tai uudesta äkillisestä noususta (suihku)."""
        self._lopeta(nyt, "kasin_pois")
        self._tauolle(nyt)
        self.kasin_pois = True

    def _tauolle(self, nyt):
        self.tila, self.tauko_asti = "tauko", nyt + self.aset["tauko_min"] * 60
        self.tauko_alkoi, self.tauko_pohja = nyt, self.viimeisin

    def _suihku_tauolla(self, nyt, kosteus, perus):
        """🚿 [Niko 22.12.2026 klo 8.47: kosteus 83 %, puhallin tauolla klo 9.06 asti]. Uusi suihku tauon aikana: kosteus nousee
        äkillisesti (`suihkun_arvio`), vähintään TAUKO_NOUSU yli tauon alimman lukeman. Tasaisen kostea tila ei katkaise taukoa."""
        self.tauko_pohja = kosteus if self.tauko_pohja is None else min(self.tauko_pohja, kosteus)
        if self.kasin_pois and nyt - (self.tauko_alkoi or nyt) < KASIN_TAUKO_S:
            return False
        suihku = self._suihku(nyt, perus)
        return kosteus >= self.tauko_pohja + TAUKO_NOUSU and suihku is not None and suihku["syy"] is None

    def hiljaista(self, nyt):
        """🌙 1.47.0: onko nyt hiljainen aika (asukkaan asettama yö)."""
        a, b = self.aset.get("hiljainen_alku"), self.aset.get("hiljainen_loppu")
        if a is None or b is None or a == b:
            return False
        d = self._paikallinen(nyt)
        m = d.hour * 60 + d.minute
        return a <= m < b if a < b else (m >= a or m < b)

    def _vaihtelu(self, nyt, ikkuna_s):
        """1.45.0: suurimman ja pienimmän lukeman ero koko ikkunassa. None, jos lukemia ei ole ikkunan alusta asti."""
        rivit = [x for x in self.lyhyt if x[0] >= nyt - ikkuna_s]
        if not rivit or not any(nyt - LYHYT_S <= x[0] <= nyt - ikkuna_s * 0.8 for x in self.lyhyt):
            return None
        arvot = [x[1] for x in rivit]
        return max(arvot) - min(arvot)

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
            # 1.42.0: asukkaan «Ei tapahtuma» -korjaus jätetään pois opituista piikeistä (kuten Varttivahdissa).
            # 29.12.2026: «käsin käynnistetty» ei ole kosteuden toistuva hetki. Osa niistä syntyi omasta sammutuksesta (puhallin.py `_odottaa`).
            if (e.get("alku") or 0) < raja or e.get("laji") == "ei" or e.get("syy") == "kasin_paalle":
                continue
            d = self._paikallinen(e["alku"])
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
        self.tila, self.syy, self.alkoi, self.kasin_pois = tila, syy, nyt, False
        self.kasin_yo_asti = None
        lahto_ehdokkaat = [x[1] for x in self.lyhyt if x[0] >= nyt - 15 * 60] or [kosteus]
        self.lahto = round(min(lahto_ehdokkaat), 1)
        self.huippu = kosteus
        return "paalle"

    def kasin_yolla(self, nyt):
        """Käyttääkö käsin käynnistetty vielä hiljaisen ajan lupaansa. Jäätymisraja ja palotauko eivät kysy tätä: ne voittavat."""
        return self.tila == "kay" and self.syy == "kasin_paalle" and self.kasin_yo_asti is not None and nyt < self.kasin_yo_asti

    def kasin_kaynnissa(self, nyt):
        """1.43.0 [Niko 15.12.2026: «tunnistaako jos puhallin on laitettu manuaalisesti päälle älykäs ohjaus sen
        sammuttamisen?»]. Puhallin käy, mutta Klevra ei käynnistänyt sitä (käsin, toinen automaatio tai Varttivahti):
        otetaan käynti hoitoon, jolloin se sammutetaan kuten oma käynti, kun tila on kuiva ja lasku tasaantunut
        (aikaisintaan `kasin_min_min`), tai enimmäisajan jälkeen. True, jos otettiin hoitoon."""
        if not self.aset.get("kasin_sammutus") or self.tila not in ("odottaa", "tauko") or self.profiili["jatkuva"]:
            return False
        self.tauko_asti = None   # asukas käynnisti tauon aikana: tauko päättyy
        self._aloita(nyt, "kay", "kasin_paalle", self.viimeisin if self.viimeisin is not None else 0.0)
        # Hiljaisen ajan lupa (puhallin.py peruu sen, jos puhallin vain oli valmiiksi päällä eikä kukaan juuri käynnistänyt).
        if self.aset.get("kasin_hiljainen_min"):
            self.kasin_yo_asti = nyt + self.aset["kasin_hiljainen_min"] * 60
        perus, _ = self.perustaso(nyt)
        if perus is not None:
            self.lahto = min(self.lahto, perus)
        return True

    def _lopeta(self, nyt, syy):
        if self.alkoi is not None:
            laji = "sauna" if self.tila == "kuivaus" else ("suihku" if self.syy == "akillinen_nousu" else "muu")
            self.tapahtumat.append({"alku": self.alkoi, "loppu": nyt, "kesto_min": round((nyt - self.alkoi) / 60),
                                    "laji": laji, "syy": self.syy, "huippu": self.huippu, "lopetus": syy})
            self.tapahtumat = self.tapahtumat[-TAPAHTUMIA:]
        self.alkoi = None
        self.kasin_yo_asti = None
        self.syy = syy
        if syy == "maksimiajan_tauko":
            self._tauolle(nyt)
        else:
            self.tila = "odottaa"
        return "pois"

    @property
    def profiili(self):
        return PROFIILIT.get(self.aset.get("profiili") or "muu", PROFIILIT["muu"])

    def havainto(self, nyt, kosteus=None, lampo=None, sauna_lampo=None):
        """Uusi lukema tai ajastettu tarkistus (kosteus None). Palauttaa 'paalle', 'pois' tai None.
        `sauna_lampo` = löylyhuoneen anturi (#412); huomioidaan vain, kun `sauna_anturi` on asetettu."""
        if (sauna_lampo if self.sauna_anturi else lampo) is not None:
            self.sauna_puuttuu = None
        elif self.sauna_puuttuu is None:
            self.sauna_puuttuu = nyt
        if not self.sauna_anturi or self._sauna_kadonnut(nyt):
            self.sauna_l = None
        elif sauna_lampo is not None:
            self.sauna_l = sauna_lampo
            self.lyhyt_s.append([nyt, sauna_lampo])
            self.lyhyt_s = [x for x in self.lyhyt_s if x[0] >= nyt - 30 * 60]
        r = self._havainto(nyt, kosteus, lampo)
        self._kayraan(nyt)
        self._seuraa_jyrkkaa(nyt, r == "paalle")
        return r

    def _kayraan(self, nyt):
        """📈 1.41.0: käyrän piste (10 min lokeron viimeisin): kosteus, lämpö ja käykö puhallin."""
        if self.viimeisin is None and self.lampo is None:
            return
        lokero = int(nyt // KAYRA_S) * KAYRA_S
        piste = [lokero, None if self.anturi_vanha else self.viimeisin, self.lampo, 1 if self.tila in ("kay", "kuivaus") else 0]
        if self.kayra and self.kayra[-1][0] == lokero:
            piste[3] = max(piste[3], self.kayra[-1][3])
            self.kayra[-1] = piste
        else:
            self.kayra.append(piste)
            self.kayra = self.kayra[-KAYRA_PISTEITA:]
        if self.sauna_l is not None:
            if self.kayra_s and self.kayra_s[-1][0] == lokero:
                self.kayra_s[-1] = [lokero, self.sauna_l]
            else:
                self.kayra_s.append([lokero, self.sauna_l])
                self.kayra_s = self.kayra_s[-KAYRA_PISTEITA:]

    def _sauna_kadonnut(self, nyt):
        """🔴 Kuumana kadonnut anturi (paristo, verkko) piti saunatilan päällä loputtomiin. Lyhyt katko ei muuta mitään."""
        return self.sauna_puuttuu is not None and nyt - self.sauna_puuttuu >= SAUNA_KATKO_S

    def _sauna_jaahtynyt(self, sauna_l):
        """Löylyhuone jäähtynyt: alle raja − 10 JA laskenut huipusta (lämpenevä sauna ei ole «jäähtynyt»)."""
        huippu = self.sauna_huippu_s if self.sauna_huippu_s is not None else sauna_l
        return sauna_l < self.aset["sauna_raja"] - 10 and sauna_l <= huippu - SAUNA_LASKU

    def lopeta_sauna(self, nyt):
        """🧖 [Niko 27.12.2026: «Poisto käsin ei poistanut tilaa vaan se odotti viilennystä»]. Asukas lopetti saunan: tila päättyy heti.
        Kostea huone kuivataan heti, kuivassa palataan tavalliseen kosteusohjaukseen. Kuuma löylyhuone ei aloita tilaa uudelleen ennen kuin se on
        jäähtynyt. «paalle» = puhallin käyntiin kuivaamaan; None = ei ohjausta."""
        kuuma = self.sauna_l if self.sauna_anturi else self.lampo
        if self.tila != "sauna" and (kuuma is None or kuuma < self.aset["sauna_raja"] - 10):
            return None                      # kylmä sauna: esto jättäisi seuraavan saunan tunnistamatta
        self.sauna_ohi, self.sauna_ohi_huippu = nyt, None
        if self.tila != "sauna":
            return None
        self.tila, self.syy, self.alkoi, self.sauna_alkoi, self.sauna_huippu_s, self.sauna_huippu_l = "odottaa", "sauna_lopetettu", None, None, None, None
        perus, _ = self.perustaso(nyt)
        if perus is None or self.viimeisin is None or self.viimeisin <= perus + self.aset["pois_marginaali"]:
            return None
        self.kuivaus_asti = nyt + self.aset["kuivaus_max_min"] * 60
        r = self._aloita(nyt, "kuivaus", "saunan_jalkeen", self.viimeisin)
        self.lahto = perus
        return r

    def sauna_alkaa(self):
        """Saunatila aloitettiin uudelleen: käsin lopetuksen esto päättyy."""
        self.sauna_ohi = self.sauna_ohi_huippu = None

    def _sauna_ohitettu(self, nyt, sauna_l):
        """Onko käsin lopetettu sauna yhä jäähtymässä. Esto päättyy, kun lämpö on laskenut huipusta, tai viimeistään SAUNA_OHI_S kuluttua."""
        if self.sauna_ohi is None:
            return False
        if sauna_l is not None:
            self.sauna_ohi_huippu = max(self.sauna_ohi_huippu or sauna_l, sauna_l)
        lasku = SAUNA_LASKU if self.sauna_anturi else 1.5
        jaahtynyt = sauna_l is not None and sauna_l < self.aset["sauna_raja"] - 10 and sauna_l <= self.sauna_ohi_huippu - lasku
        if jaahtynyt or nyt - self.sauna_ohi >= SAUNA_OHI_S:
            self.sauna_alkaa()
            return False
        return True

    def _lampo_nousu(self, nyt, lampo, ikkuna_s):
        vanhat = [x[1] for x in self.lyhyt_l if x[0] >= nyt - ikkuna_s]
        return lampo - min(vanhat) if vanhat else 0.0

    def _havainto(self, nyt, kosteus=None, lampo=None):
        a = self.aset
        if lampo is not None:
            self.lampo = lampo
            self.lyhyt_l.append([nyt, lampo])
            self.lyhyt_l = [x for x in self.lyhyt_l if x[0] >= nyt - 30 * 60]
        if kosteus is None:
            kosteus = self.viimeisin
        else:
            self.viimeisin = kosteus
            self._kirjaa(nyt, kosteus)
        lampo = self.lampo

        # 🌀 Radon (1.38.0): jatkuva käynti ilman kosteusanturia. Asukkaan käsin sammutus → tauko, sitten taas päälle.
        if self.profiili["jatkuva"]:
            if self.tila == "tauko" and self.tauko_asti and nyt < self.tauko_asti:
                return None
            if self.tila != "kay":
                self.tila, self.syy, self.alkoi, self.tauko_asti = "kay", "radon_jatkuva", nyt, None
                return "paalle"
            return None

        if kosteus is None:
            # 🔴 Käynti ilman yhtään lukemaa (anturi ei ole kuulunut kertaakaan) päättyy silti enimmäisaikaan.
            if self.anturi_vanha and self.tila in ("kay", "kuivaus") and nyt - (self.alkoi or nyt) >= a["max_kaynti_min"] * 60:
                return self._lopeta(nyt, "maksimiajan_tauko")
            return None
        perus, _ = self.perustaso(nyt)

        # 🌙 1.47.0: hiljaisena aikana ei käynnistetä, ja käynti (myös käsin käynnistetty) lopetetaan. Sauna ja sen
        # jälkeinen kuivaus jatkuvat, koska saunominen on asukkaan oma valinta myös yöllä.
        if self.hiljaista(nyt) and self.tila not in ("sauna", "kuivaus") and not self.kasin_yolla(nyt):
            if self.tila == "kay":
                return self._lopeta(nyt, "hiljainen_aika")
            if self.tila == "odottaa":
                self.syy = "hiljainen_aika"
            return None

        # ❄️ Jäätymisraja (1.38.0): kylmää ilmaa ei puhalleta jäätyvään tilaan.
        if a.get("lampo_min") is not None and lampo is not None and lampo < a["lampo_min"]:
            if self.tila in ("kay", "kuivaus"):
                return self._lopeta(nyt, "jaatymisraja")
            if self.tila == "odottaa":
                self.syy = "jaatymisraja"
            return None

        # Sauna: puhallin odottaa saunan ajan ja kuivaa sen jälkeen (kuten Varttivahti). Profiili voi ohittaa (1.38.0).
        if not self.profiili["sauna"]:
            lampo = None
        # 🧖 #412: «Sauna, kun lämpö yli 70 °C» lukee löylyhuoneen anturia, jos se on; muuten vanhaan tapaan ainoaa anturia.
        sauna_l = (self.sauna_l if self.sauna_anturi else lampo) if self.profiili["sauna"] and not self._sauna_kadonnut(nyt) else None
        if self._sauna_ohitettu(nyt, sauna_l):
            lampo = sauna_l = None
        # 🧖 Löylyhuone lämpenee (≥ SAUNA_NOUSU °C 20 minuutissa) → saunatila jo lämmityksen aikana, ennen 70 °C:ta. Muuten
        # kylpyhuoneen kosteusraja voisi käynnistää puhaltimen saunan aikana (Home 1 16.12.2026, «Saunatila»-automaatio #414).
        if self.sauna_anturi and sauna_l is not None:
            if self.tila == "sauna":
                self.sauna_huippu_s = max(self.sauna_huippu_s or sauna_l, sauna_l)
            elif self.tila in ("odottaa", "kay"):
                vanhat = [x[1] for x in self.lyhyt_s if x[0] >= nyt - 20 * 60]
                if vanhat and sauna_l - min(vanhat) >= SAUNA_NOUSU:
                    edellinen = self.tila
                    if edellinen == "kay":
                        self._lopeta(nyt, "sauna_lampenee")
                    self.tila, self.syy, self.sauna_alkoi, self.alkoi = "sauna", "sauna_lampenee", nyt, None
                    self.sauna_huippu_s = sauna_l
                    return "pois" if edellinen == "kay" else None
        if sauna_l is not None and sauna_l >= a["sauna_raja"]:
            if self.tila != "sauna":
                edellinen = self.tila
                self.tila, self.syy, self.sauna_alkoi = "sauna", "sauna_kaynnissa", nyt
                self.alkoi = None
                return "pois" if edellinen in ("kay", "kuivaus") else None
            if lampo is not None:
                self.sauna_huippu_l = max(self.sauna_huippu_l or lampo, lampo)
            return None
        # 🔥 1.41.0 [Niko 15.12.2026 «äkillinen lämmönnousu tilassa»]: kylpyhuoneen anturi mittaa huoneen lämpöä, ei
        # löylyhuoneen. Äkillinen nousu (oletus 3 °C / 20 min) = sauna lämpenee → odotetaan; lämmön kääntyessä laskuun
        # (1,5 °C huipusta) tai 4 h jälkeen kuivataan.
        if lampo is not None and a.get("lampo_nousu"):
            if self.tila in ("odottaa", "kay") and self._lampo_nousu(nyt, lampo, 20 * 60) >= a["lampo_nousu"]:
                edellinen = self.tila
                if edellinen == "kay":
                    self._lopeta(nyt, "sauna_lampenee")
                self.tila, self.syy, self.sauna_alkoi, self.alkoi = "sauna", "sauna_lampo", nyt, None
                self.sauna_huippu_l = lampo
                return "pois" if edellinen == "kay" else None
            if self.tila == "sauna" and self.syy == "sauna_lampo":
                self.sauna_huippu_l = max(self.sauna_huippu_l or lampo, lampo)
                # Löylyhuoneen anturi (≥ sauna_raja − 10) käyttää vanhaa sääntöä: oven avaus ei lopeta saunaa.
                jaahtyy = lampo <= self.sauna_huippu_l - 1.5 and lampo < a["sauna_raja"] - 10
                # 🧖 #412: löylyhuoneen anturi kertoo suoraan, onko sauna jäähtynyt (huoneen viileneminen ei riitä).
                if self.sauna_anturi and sauna_l is not None:
                    jaahtyy = self._sauna_jaahtynyt(sauna_l)
                if jaahtyy or nyt - (self.sauna_alkoi or nyt) >= 4 * 3600:
                    self.kuivaus_asti = nyt + a["kuivaus_max_min"] * 60
                    r = self._aloita(nyt, "kuivaus", "saunan_jalkeen", kosteus)
                    self.lahto = perus if perus is not None else self.lahto
                    return r
                return None
        if self.tila == "sauna":
            if self.sauna_anturi and sauna_l is not None:
                if not self._sauna_jaahtynyt(sauna_l) and nyt - (self.sauna_alkoi or nyt) < 6 * 3600:
                    return None
                self.kuivaus_asti = nyt + a["kuivaus_max_min"] * 60
                r = self._aloita(nyt, "kuivaus", "saunan_jalkeen", kosteus)
                self.lahto = perus if perus is not None else self.lahto
                return r
            if sauna_l is None or sauna_l < a["sauna_raja"] - 10:
                self.kuivaus_asti = nyt + a["kuivaus_max_min"] * 60
                r = self._aloita(nyt, "kuivaus", "saunan_jalkeen", kosteus)
                self.lahto = perus if perus is not None else self.lahto
                return r
            return None

        if self.tila == "tauko":
            if self.tauko_asti and nyt < self.tauko_asti:
                if self.anturi_vanha or not self._suihku_tauolla(nyt, kosteus, perus):
                    return None
                self.tauko_asti = None
                return self._aloita(nyt, "kay", "akillinen_nousu", kosteus)
            self.tila, self.tauko_asti = "odottaa", None

        # 🔴 Anturi ei kuulu (Niko 30.12.2026): vanhalla lukemalla ei käynnistetä eikä päätellä, että tila on kuiva tai ettei kosteus laske.
        if self.anturi_vanha and self.tila == "odottaa":
            self.syy = "anturi_ei_kuulu"
            return None
        if self.syy == "anturi_ei_kuulu":
            self.syy = None

        if self.kasin_pois and perus is not None and kosteus <= perus + a["pois_marginaali"]:
            self.kasin_pois = False   # tila on taas tavallinen: seuraava kosteus on uusi tapahtuma

        if self.tila == "odottaa":
            suihku = self._suihku(nyt, perus)
            suihku = suihku is not None and suihku["syy"] is None
            if self.kasin_pois and not suihku:
                self.syy = "kasin_pois"
                return None
            if a["yla"] is not None and kosteus >= a["yla"]:
                return self._aloita(nyt, "kay", "yli_rajan", kosteus)
            if suihku:
                return self._aloita(nyt, "kay", "akillinen_nousu", kosteus)
            if perus is not None and kosteus >= perus + a["nousu"]:
                # 🧠 1.45.0 [Niko 15.12.2026: «puhallin huutaa kokoajan … ymmärtää paremmin mikä on suihkusta tullutta
                # kosteutta ja mitä ei saada imemällä pois»]. Tilan yleinen kosteus nousee hitaasti (sää, ilmanvaihto,
                # muut huoneet); suihku nostaa sen nopeasti. Käynnistys vaatii, että kosteus on NOUSSUT vähintään
                # `nousu`-rajan puolikkaan viimeisen 45 minuutin aikana, ja jos edellinen käynti ei saanut kosteutta alas,
                # sen tason yli äkillisen nousun verran.
                nousu45 = self._nousu(nyt, kosteus, NOUSU_IKKUNA_S)
                yli_esteen = self.este_taso is None or kosteus >= self.este_taso + a["akillinen"]
                if nousu45 >= a["nousu"] / 2 and yli_esteen:
                    return self._aloita(nyt, "kay", "yli_perustason", kosteus)
            # Este purkautuu, kun kosteus palaa lähelle tavallista (tila on taas tavallinen).
            if self.este_taso is not None and perus is not None and kosteus <= perus + a["pois_marginaali"]:
                self.este_taso = None
            return None

        # kay / kuivaus
        self.huippu = max(self.huippu or kosteus, kosteus)
        kesto_min = (nyt - (self.alkoi or nyt)) / 60
        if self.anturi_vanha and kesto_min < a["max_kaynti_min"] and not (self.tila == "kuivaus" and self.kuivaus_asti and nyt >= self.kuivaus_asti):
            return None      # käynti jatkuu enintään aikarajaansa
        if self.tila == "kuivaus" and self.kuivaus_asti and nyt >= self.kuivaus_asti:
            return self._lopeta(nyt, "kuivaus_valmis")
        if kesto_min >= a["max_kaynti_min"]:
            return self._lopeta(nyt, "maksimiajan_tauko")
        minimi = max(a["min_kaynti_min"], a.get("kasin_min_min") or 0) if self.syy == "kasin_paalle" else a["min_kaynti_min"]
        if kesto_min < minimi:
            return None
        # 🔴 1.49.0 (#197 «huutaa liian pitkään … yrittää liian kuivaksi»): Varttivahdin tapaan pois heti, kun kosteus on
        # perustason + marginaalin alla. Ennen tavoite oli min(lähtötaso, perustaso) + marginaali JA laskun piti vielä
        # tasaantua — eli kuivempi kuin tavallinen ja odotus päälle.
        tavoitteet = [x for x in (perus, self.lahto) if x is not None]
        tavoite = (tavoitteet[0] if tavoitteet else kosteus) + a["pois_marginaali"]
        if kosteus <= tavoite:
            return self._lopeta(nyt, "kuiva")
        # 🧠 1.45.0: kosteus ei enää laske, vaikka puhallin käy → suihkun kosteus on poistettu ja loput on tilan yleistä
        # kosteutta, jota imemällä ei saa pois. Sammutetaan ja muistetaan taso, ettei sama käynnistä uudelleen.
        tasanne = self._vaihtelu(nyt, TASANNE_S)
        # 22.12.2026: ehdottoman ylärajan yli ei sammuteta «ei laske» -syyllä; muuten yläraja käynnisti puhaltimen heti uudelleen.
        yli_ylarajan = a["yla"] is not None and kosteus >= a["yla"]
        if self.tila == "kay" and not yli_ylarajan and tasanne is not None and tasanne <= a["tasaantuminen"] and kesto_min >= max(minimi, 20):
            self.este_taso = round(kosteus, 1)
            return self._lopeta(nyt, "ei_laske")
        return None

    def sammuu_selite(self, nyt):
        """Miksi käynti jatkuu eikä puhallinta sammuteta nyt [Home 1 / Niko 16.12.2026: «näkyviin, miksi puhallinta EI sammuteta»].
        Sivuvaikutukseton kopio `havainto`n päättymisehdoista; None, kun käyntiä ei ole."""
        if self.tila not in ("kay", "kuivaus"):
            return None
        a = self.aset
        kesto = (nyt - (self.alkoi or nyt)) / 60
        if self.hiljaista(nyt) and self.kasin_yolla(nyt):
            return f"hiljainen aika: käsin käynnistetty sammuu viimeistään {max(1, math.ceil((self.kasin_yo_asti - nyt) / 60))} min kuluttua"
        if self.tila == "kuivaus" and self.kuivaus_asti and nyt < self.kuivaus_asti:
            return f"kuivaus päättyy {max(1, round((self.kuivaus_asti - nyt) / 60))} min kuluttua"
        minimi = max(a["min_kaynti_min"], a.get("kasin_min_min") or 0) if self.syy == "kasin_paalle" else a["min_kaynti_min"]
        if kesto < minimi:
            return f"odottaa vähimmäiskäyntiaikaa {max(1, math.ceil(minimi - kesto))} min"
        kosteus = None if self.anturi_vanha else self.viimeisin
        perus, _ = self.perustaso(nyt)
        tavoitteet = [x for x in (perus, self.lahto) if x is not None]
        if kosteus is None or not tavoitteet:
            return "odottaa kosteuslukemaa"
        tavoite = tavoitteet[0] + a["pois_marginaali"]
        if kosteus <= tavoite:
            return "kuiva: sammuu seuraavalla tarkistuksella"
        jaljella = max(1, math.ceil(a["max_kaynti_min"] - kesto))
        return f"kosteus {kosteus:.0f} % on yli tavoitteen {tavoite:.0f} %; enimmäisaika {jaljella} min päästä"

    def kuvaus(self, nyt):
        """Sovellukselle ja Home Assistantin antureille."""
        perus, alustava = self.perustaso(nyt)
        return {
            "sammuu": self.sammuu_selite(nyt),
            "kello": self._paikallinen(nyt).strftime("%H.%M"), "hiljaista": self.hiljaista(nyt),
            "tila": self.tila, "syy": self.syy, "kosteus": None if self.anturi_vanha else self.viimeisin, "lampo": self.lampo,
            "sauna_lampo": self.sauna_l, "kayra_sauna": self.kayra_s[-KAYRA_PISTEITA:] if self.sauna_anturi else [],
            "perustaso": perus, "perustaso_alustava": alustava,
            "kaynnistysraja": round(perus + self.aset["nousu"], 1) if perus is not None else None,
            "nousu_5min": round(self._nousu(nyt, self.viimeisin, 5 * 60), 1) if self.viimeisin is not None and not self.anturi_vanha else None,
            "alkoi": self.alkoi, "lahto": self.lahto, "tauko_asti": self.tauko_asti, "kuivaus_asti": self.kuivaus_asti,
            "historia_h": round(len([x for x in self.lokerot if x[0] >= nyt - PERUSTASO_IKKUNA * LOKERO_S]) * LOKERO_S / 3600, 1),
            # 🔴 Asetuksissa vain luvut: vanha sovellus purkaa ne [String: Double?]-sanakirjaksi, ja teksti kaataisi koko
            # puhallinlistan. Profiili on oma kenttänsä.
            "piikit": self.piikit(nyt), "tapahtumat": self.tapahtumat[-10:],
            "asetukset": {k: v for k, v in self.aset.items() if k != "profiili"},
            "profiili": self.aset.get("profiili"), "opittu_ehdotus": self.opittu_ehdotus(nyt),
            "alkuanalyysi": self.alkuanalyysi,
            "kayra": self.kayra[-144:],   # 24 h sovellukselle
        }

    # ── 1.40.0: alkuanalyysi anturin historiasta ─────────────────────────────
    # [Niko 15.12.2026: «analysoida kosteus anturin datan jotta se pystyisi rakentamaan jo alkuun profiilin että laite ei
    # jää toimimattomaksi»]. Uusi puhallin ei odota kolmea tuntia perustasoa: Home Assistantin tallentamat 72 h lukemat
    # kirjataan lokeroihin heti, ja niistä lasketaan tavallinen taso ja kodin omat suihkupiikit.

    def alusta_historiasta(self, naytteet, nyt):
        """naytteet = [(epoch, kosteus)], vanhin ensin. Täyttää vain tyhjän historian (opittua ei korvata).
        Palauttaa analyysin tai None, jos dataa on alle 3 h."""
        rivit = sorted((float(t), float(k)) for t, k in naytteet
                       if isinstance(k, (int, float)) and 0 <= k <= 100 and nyt - PERUSTASO_IKKUNA * LOKERO_S <= t <= nyt)
        if not rivit or rivit[-1][0] - rivit[0][0] < 3 * 3600:
            return None
        # Lokero = viimeisin arvo; väliin jäävät lokerot täytetään edellisellä (anturi lähettää vain muutokset).
        lokerot = {}
        for t, k in rivit:
            lokerot[int(t // LOKERO_S) * LOKERO_S] = k
        alku, loppu = min(lokerot), int(nyt // LOKERO_S) * LOKERO_S
        tayte, edellinen = [], None
        for l in range(alku, loppu + 1, LOKERO_S):
            edellinen = lokerot.get(l, edellinen)
            if edellinen is not None:
                tayte.append([l, edellinen])
        if not self.lokerot:
            self.lokerot = tayte[-LOKEROITA:]
        perus, _ = self.perustaso(nyt)
        arvot = [x[1] for x in tayte]
        # Piikki = nousu ≥ 3 %-yks. 15 minuutissa; huippu = suurin arvo tunnin sisällä alusta.
        piikit, i = [], 3
        while i < len(tayte):
            nousu = tayte[i][1] - tayte[i - 3][1]
            if nousu >= 3.0:
                huippu = max(x[1] for x in tayte[i:i + 12])
                piikit.append({"alku": tayte[i - 3][0], "nousu_15min": round(nousu, 1), "huippu": round(huippu, 1)})
                i += 12
            else:
                i += 1
        ehdotus = {}
        if perus is not None and piikit:
            yli = sorted(p["huippu"] - perus for p in piikit)
            # Käynnistys puolessa välissä tavallista piikkiä, ei koskaan yli 10 %-yks. perustason yli.
            ehdotus["nousu"] = round(min(10.0, max(RAJAT["nousu"][0], _kvantiili(yli, 0.5) * 0.5)), 1)
            ehdotus["akillinen"] = round(min(4.0, max(RAJAT["akillinen"][0], _kvantiili([p["nousu_15min"] for p in piikit], 0.5) / 3)), 1)
        self.alkuanalyysi = {"tunteja": round((rivit[-1][0] - rivit[0][0]) / 3600, 1), "perustaso": perus,
                             "min": round(min(arvot), 1), "max": round(max(arvot), 1), "piikkeja": len(piikit),
                             "piikit": piikit[-10:], "ehdotus": ehdotus, "aika": int(nyt)}
        return self.alkuanalyysi

    def korjaa(self, alku, laji):
        """1.42.0: asukas korjaa tapahtuman lajin (suihku, sauna, muu, ei). Palauttaa korjatun tai None."""
        if laji not in ("suihku", "sauna", "muu", "ei"):
            raise AsetusVirhe("laji_ei_kelpaa")
        for e in self.tapahtumat:
            if abs((e.get("alku") or 0) - alku) < 1:
                e["laji"], e["korjattu"] = laji, True
                return e
        return None

    def opittu_ehdotus(self, nyt):
        """1.38.0: profiili opitusta käytöstä (14 vrk tapahtumat). Sauna-kerrat → kylpyhuone (sauna mukana),
        toistuvat suihkut → kylpyhuone. None, jos tapahtumia ei ole tarpeeksi (ei arvata)."""
        raja = nyt - 14 * 86400
        lajit = [e.get("laji") for e in self.tapahtumat if (e.get("alku") or 0) >= raja]
        if lajit.count("sauna") >= 2 or lajit.count("suihku") >= 3:
            return "kylpyhuone"
        return None
