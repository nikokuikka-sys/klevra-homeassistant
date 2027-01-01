"""Auton latauksen suunnitelman asetukset kotona, säännöt ilman Home Assistantia (Niko 1.1.2027 klo 12.56). EI KYTKETTY LATURIIN.

  · Oletus on «yo»: halvat tunnit seuraavaan määräaikaan, ja auto on aamulla tavoitteessa (80 %).
  · «viikko» on käyttäjän oma valinta: täydennys saa odottaa halvempaa yötä enintään 7 vrk. Käyttäjä valitsee pienimmän aamuvarauksen
    (ehdotus 50 %). 🔴 ALARAJA: päivän ajo + 10 kWh. Pienempi valinta nostetaan alarajaan, ja se kerrotaan (`aamuraja_nostettu`).
  · 🔴 Ilman tietoa päivän ajosta viikon näkymää ei käytetä: alarajaa ei voi laskea, joten suunnitelma tehdään kuten «yo».
  · 🔴 Ilman auton varausta ei suunnitella: varausta ei arvata.
  · 🔴 Tämä EI ohjaa laturia. Tulos on näkymä, ja siinä on aina `kytketty_laturiin: False`. Kytkentä vaatii Nikon luvan, ensin yhdessä kodissa.
Puhdas: ei Home Assistantia, ei levyä, ei kelloa. Laskenta: alylataus_koti.suunnittele().
"""
from datetime import datetime, timedelta
import re
from zoneinfo import ZoneInfo

try:
    from . import alylataus_koti as AK
except ImportError:   # testit tuovat moduulit ilman pakettia
    import alylataus_koti as AK

HKI = ZoneInfo("Europe/Helsinki")
MAX_AUTOJA = 8
NAKYMAT = ("yo", "viikko")
VARA_KWH = 10.0                       # 🔴 alaraja = päivän ajo + tämä
LISA_S = 7 * 24 * 3600
VARAUS_VANHA_S = 24 * 3600            # palvelimen tuoma varaus: tätä vanhemmalla ei suunnitella
OLETUS = {"nakyma": "yo", "tavoite_pros": 80.0, "pienin_aamu_pros": 50.0, "valmis_klo": "07:00", "teho_kw": 11.0, "katto_kw": None, "ajo_kwh_pv": None,
          "soc_anturi": None, "nimi": ""}
RAJAT = {"tavoite_pros": (20, 100), "pienin_aamu_pros": (0, 100), "akku_kwh": (5, 300), "ajo_kwh_pv": (0, 200), "teho_kw": (0.5, 50), "katto_kw": (0, 50)}
TUNNUS = re.compile(r"^[a-z0-9_]{1,40}$")
ANTURI = re.compile(r"^sensor\.[a-z0-9_]{1,200}$")
KELLO = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


class AsetusVirhe(Exception):
    """Hylätty asetus. Viesti on syy-koodi."""


def _luku(x, avain, tyhja=False):
    if x is None and tyhja:
        return None
    ala, yla = RAJAT[avain]
    if isinstance(x, bool) or not isinstance(x, (int, float)) or x != x or not ala <= x <= yla:
        raise AsetusVirhe(avain + "_ei_kelpaa")
    return float(x)


def puhdista(x, vanha=None):
    """Asetus talteen: annettu kenttä voittaa, puuttuva säilyy ennallaan tai on oletus. Kelvoton arvo hylkää koko asetuksen."""
    if not isinstance(x, dict) or not isinstance(x.get("tunnus"), str) or not TUNNUS.match(x["tunnus"]):
        raise AsetusVirhe("tunnus_ei_kelpaa")
    a = {**OLETUS, **(vanha or {}), **{k: v for k, v in x.items() if k in OLETUS or k == "akku_kwh"}}
    if a["nakyma"] not in NAKYMAT:
        raise AsetusVirhe("nakyma_ei_kelpaa")
    if not isinstance(a["valmis_klo"], str) or not KELLO.match(a["valmis_klo"]):
        raise AsetusVirhe("valmis_klo_ei_kelpaa")
    if a["soc_anturi"] is not None and (not isinstance(a["soc_anturi"], str) or not ANTURI.match(a["soc_anturi"])):
        raise AsetusVirhe("soc_anturi_ei_kelpaa")
    return {"tunnus": x["tunnus"], "nimi": str(a["nimi"] or "")[:60], "nakyma": a["nakyma"], "valmis_klo": a["valmis_klo"], "soc_anturi": a["soc_anturi"],
            "tavoite_pros": _luku(a["tavoite_pros"], "tavoite_pros"), "pienin_aamu_pros": _luku(a["pienin_aamu_pros"], "pienin_aamu_pros"),
            "akku_kwh": _luku(a.get("akku_kwh"), "akku_kwh"), "ajo_kwh_pv": _luku(a["ajo_kwh_pv"], "ajo_kwh_pv", True),
            "teho_kw": _luku(a["teho_kw"], "teho_kw"), "katto_kw": _luku(a["katto_kw"], "katto_kw", True)}


def maaraaika(valmis_klo, nyt):
    """Seuraava «valmis klo» Suomen ajassa (kellonsiirto mukana), epoch s."""
    t, m = (int(x) for x in valmis_klo.split(":"))
    pv = datetime.fromtimestamp(nyt, HKI).date()
    for i in range(3):
        d = pv + timedelta(days=i)
        a = datetime(d.year, d.month, d.day, t, m, tzinfo=HKI).timestamp()
        if a > nyt:
            return a
    raise AsetusVirhe("valmis_klo_ei_kelpaa")


def aamuraja(a):
    """Pienin sallittu aamuvaraus viikon näkymässä. → (kWh, nostettu: bool) tai (None, False), kun päivän ajoa ei tiedetä. Ei koskaan yli tavoitteen."""
    if a["ajo_kwh_pv"] is None:
        return None, False
    tavoite = a["akku_kwh"] * a["tavoite_pros"] / 100
    oma, ala = a["akku_kwh"] * a["pienin_aamu_pros"] / 100, a["ajo_kwh_pv"] + VARA_KWH
    return min(tavoite, max(oma, ala)), ala > oma + 1e-9


def suunnitelma(a, varaus_pros, hinnat, ennuste, nyt):
    """Yhden auton suunnitelma näkymälle. `hinnat` {vartti: snt} julkaistut, `ennuste` {tunti: snt}. Ei ohjaa mitään."""
    perus = {"tunnus": a["tunnus"], "nimi": a["nimi"], "nakyma": a["nakyma"], "kytketty_laturiin": False, "valmis_klo": a["valmis_klo"], "tavoite_pros": a["tavoite_pros"],
             "pienin_aamu_pros": a["pienin_aamu_pros"], "ajo_kwh_pv": a["ajo_kwh_pv"], "akku_kwh": a["akku_kwh"], "varaus_pros": varaus_pros}
    asti = maaraaika(a["valmis_klo"], nyt)
    raja, nostettu = aamuraja(a)
    kaytetty = "viikko" if a["nakyma"] == "viikko" and raja is not None else "yo"
    perus.update({"valmis": int(asti), "kaytetty_nakyma": kaytetty, "huomio": "ajo_tuntematon" if a["nakyma"] == "viikko" and raja is None else None,
                  "aamuraja_pros": round(raja / a["akku_kwh"] * 100, 1) if raja is not None else None, "aamuraja_nostettu": nostettu})
    if isinstance(varaus_pros, bool) or not isinstance(varaus_pros, (int, float)) or not 0 <= varaus_pros <= 100:
        return {**perus, "varaus_pros": None, "suunnitelma": None, "syy": "varaus_tuntematon"}
    akussa, tavoite = a["akku_kwh"] * varaus_pros / 100, a["akku_kwh"] * a["tavoite_pros"] / 100
    pakko = max(0.0, (raja if kaytetty == "viikko" else tavoite) - akussa)
    lisa = max(0.0, tavoite - akussa - pakko) if kaytetty == "viikko" else 0.0
    s = AK.suunnittele(nyt, hinnat, ennuste, pakko, asti, lisa, nyt + LISA_S, a["teho_kw"], a["katto_kw"])
    s.pop("lataa_nyt")   # 🔴 päätöstä «lataa nyt» ei anneta eteenpäin: mikään ei saa käyttää tätä komentona ennen Nikon lupaa
    return {**perus, "pakko_kwh": round(pakko, 2), "lisa_kwh": round(lisa, 2), "suunnitelma": s, "syy": s["syy"]}


class Asetukset:
    def __init__(self, data=None):
        self.a, self.varaus = {}, {}
        d = data if isinstance(data, dict) else {}
        for x in d.get("autot") if isinstance(d.get("autot"), list) else []:
            try:
                p = puhdista(x)
            except AsetusVirhe:
                continue
            self.a[p["tunnus"]] = p
        for k, v in (d.get("varaus") if isinstance(d.get("varaus"), dict) else {}).items():
            if k in self.a and isinstance(v, dict):
                self.varaus[k] = {"pros": v.get("pros"), "aika": v.get("aika")}

    def talteen(self):
        return {"autot": list(self.a.values()), "varaus": self.varaus}

    def aseta(self, x, nyt):
        t = x.get("tunnus") if isinstance(x, dict) else None
        if isinstance(x, dict) and x.get("poista") is True:
            if t not in self.a:
                raise AsetusVirhe("autoa_ei_loydy")
            del self.a[t]
            self.varaus.pop(t, None)
            return
        p = puhdista(x, self.a.get(t) if isinstance(t, str) else None)
        if p["tunnus"] not in self.a and len(self.a) >= MAX_AUTOJA:
            raise AsetusVirhe("liikaa_autoja")
        v, aika = x.get("varaus_pros"), x.get("varaus_aika")
        if v is not None:   # palvelimen tuntema varaus (auton pilvi), kun kodissa ei ole anturia
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 <= v <= 100 or isinstance(aika, bool) or not isinstance(aika, (int, float)) or aika > nyt + 600:
                raise AsetusVirhe("varaus_ei_kelpaa")
            self.varaus[p["tunnus"]] = {"pros": float(v), "aika": float(aika)}
        self.a[p["tunnus"]] = p

    def varaus_nyt(self, tunnus, anturi_pros, nyt):
        """Kodin anturi ensin, sitten palvelimen tuoma enintään vuorokauden vanha varaus. None = ei tiedetä."""
        if self.a[tunnus]["soc_anturi"] is not None:
            return anturi_pros
        v = self.varaus.get(tunnus)
        return v["pros"] if v and isinstance(v.get("aika"), (int, float)) and 0 <= nyt - v["aika"] + 600 <= VARAUS_VANHA_S + 600 else None
