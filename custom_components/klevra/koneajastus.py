"""Kodinkoneen kertakäynnistys halvimpaan hetkeen, laskenta kotona (Niko 1.1.2027). Ominaisuus `kone_kotona`. Säännöt ilman Home Assistantia.

Ennen palvelin valitsi hetken ja kirjoitti kotiin kerta-automaation. Nyt koti valitsee hetken itse JULKAISTUISTA hinnoista ja kirjoittaa saman
automaation (sama tunnus). Kun uusia hintoja tulee ennen käynnistystä, hetki lasketaan uudelleen määräajan sisällä.

🔴 PESUA EI VOI PILKKOA: ikkuna on yhtenäinen (kopio: palvelimen konesajastus.js ikkuna()). Vartija vertaa tulosta palvelimen laskemiin malliriveihin.
🔴 PUUTTUVA HINTA EI OLE NOLLA: yksikin hinnaton tunti hylkää ikkunan. Ennustetta ei käytetä: käynnistys on teko, ei näkymä.
🔴 EI LOPUTONTA LYKKÄYSTÄ: määräaika kiinnitetään sääntöön, kun se luodaan (käyttäjän antama tai 24 h). Uudet hinnat eivät siirrä sitä.
🔴 YKSI OHJAAJA: yksi automaatio tunnusta kohden. Jos palvelin tai käyttäjä kirjoittaa saman tunnuksen ajastuksen tai poistaa sen, kodin sääntö raukeaa.
🔴 KERTA ON KERTA: kun hetkeen on alle 10 min tai se on ohi, sitä ei enää siirretä.
🔴 Vain laitteet, joille käyttäjä on juuri pyytänyt ajastuksen, ja vain `button.press` samaan entiteettiin kuin ennen.
"""
from datetime import datetime
import re
from zoneinfo import ZoneInfo

HKI = ZoneInfo("Europe/Helsinki")
TUNTI = 3600
OLETUS_IKKUNA_S = 24 * TUNTI
LUKITUS_S = 600
MAX_SAANTOJA = 20
PARANNUS_SNT = 0.05
TUNNUS = re.compile(r"^k[A-Za-z0-9]{1,39}$")
NAPPI = re.compile(r"^button\.[a-z0-9_]{1,200}$")


class KoneVirhe(Exception):
    """Hylätty pyyntö. Viesti on syy-koodi."""


def ikkuna(th, kesto_min, alkaa, takaraja):
    """Halvin yhtenäinen ikkuna tunnin alusta. `th` = {tunnin alku: snt} julkaistut. → {"alku", "loppu", "snt"} tai None."""
    paras, kesto = None, kesto_min * 60
    for a in sorted(th):
        if a < alkaa or a + kesto > takaraja:
            continue
        osat, t = [], a
        while t < a + kesto:
            if t not in th:
                osat = None
                break
            osat.append((th[t], min(t + TUNTI, a + kesto) - t))
            t += TUNTI
        if not osat:
            continue
        snt = round(sum(h * s for h, s in osat) / kesto, 3)
        if paras is None or snt < paras["snt"]:
            paras = {"alku": a, "loppu": a + kesto, "snt": snt}
    return paras


def puhdista(x, nyt):
    if not isinstance(x, dict) or not isinstance(x.get("tunnus"), str) or not TUNNUS.match(x["tunnus"]):
        raise KoneVirhe("tunnus_ei_kelpaa")
    if not isinstance(x.get("entiteetti"), str) or not NAPPI.match(x["entiteetti"]):
        raise KoneVirhe("entiteetti_ei_kelpaa")
    k = x.get("kesto_min")
    if isinstance(k, bool) or not isinstance(k, (int, float)) or not 1 <= k <= 24 * 60:
        raise KoneVirhe("kesto_ei_kelpaa")
    m = x.get("maaraaika")
    if m is not None and (isinstance(m, bool) or not isinstance(m, (int, float)) or not nyt < m <= nyt + 7 * 24 * TUNTI):
        raise KoneVirhe("maaraaika_ei_kelpaa")
    # 🔴 Siirto vain käyttäjän nimenomaisella luvalla (katselmus 1.1.2027): enimmäissiirto ensimmäisestä hetkestä (`siirto_max_min`), tai
    # «Saa, kunhan kone on valmis klo X» (`siirto_maaraaikaan: true` ja määräaika). Pelkkä määräaika ei ole lupa: se rajaa vain ensimmäisen hetken.
    sm = x.get("siirto_max_min")
    if sm is not None and (isinstance(sm, bool) or not isinstance(sm, (int, float)) or not 0 <= sm <= 24 * 60):
        raise KoneVirhe("siirto_ei_kelpaa")
    siirto = float(sm) if sm is not None else None if m is not None and x.get("siirto_maaraaikaan") is True else 0.0
    takaraja = float(m) if m is not None else nyt + OLETUS_IKKUNA_S + k * 60
    if takaraja - nyt < k * 60:
        raise KoneVirhe("maaraaika_liian_lahella")
    return {"tunnus": x["tunnus"], "entiteetti": x["entiteetti"], "nimi": str(x.get("nimi") or "Kodinkone, ajastettu käynnistys")[:80], "kesto_min": float(k), "takaraja": takaraja, "siirto_max_min": siirto,
            "maaraaika": float(m) if m is not None else None}


def paketti(s):
    """Sääntö → `automaatio_kirjoita`-paketti (sama muoto kuin palvelimen konesajastus.paketti()).
    🕒 Talviaikaan siirryttäessä klo 3 tulee kahdesti: `kierros: 1` = jälkimmäinen. Muulloin kenttää ei ole."""
    d = datetime.fromtimestamp(s["alku"], HKI)
    return {"tunnus": s["tunnus"], "nimi": s["nimi"], "kello": d.strftime("%H:%M"), "paiva": d.strftime("%Y-%m-%d"),
            "toiminnot": [{"entity_id": s["entiteetti"], "palvelu": "button.press", "data": {}}], **({"kierros": 1} if d.fold else {})}


def _hetki(alku):
    d = datetime.fromtimestamp(alku, HKI)
    return {"kello": d.strftime("%H:%M"), "paiva": d.strftime("%Y-%m-%d")}


def paketin_alku(p):
    """Paketin hetki epoch-sekunteina."""
    return datetime.strptime(f"{p['paiva']} {p['kello']}", "%Y-%m-%d %H:%M").replace(tzinfo=HKI, fold=p.get("kierros") or 0).timestamp()


def siirtotieto(vanha, uusi):
    """Viimeisin siirto sovellukselle ja puhelimeen: luvattu ja uusi kellonaika sekä keskihinnat."""
    return {"vanha": _hetki(vanha["alku"]), "uusi": _hetki(uusi["alku"]), "snt": [vanha["snt"], uusi["snt"]]}


def tila(s):
    """Voimassa oleva ajastus sovellukselle. `maaraaika` on käyttäjän antama (epoch s) tai None, `siirto` viimeisin siirto tai None."""
    return {"tunnus": s["tunnus"], **_hetki(s["alku"]), "voi_siirtya": s["siirto_max_min"] != 0, "siirto_max_min": s["siirto_max_min"],
            "maaraaika": s.get("maaraaika"), "siirto": s.get("siirto")}


def rivista(tunnus, rivi):
    """Automaation rivi → kiinteä ajastus tai None. Vain Klevran kirjoittama muoto: yksi kellonaika, päivä ja painike. Hallinta vertaa tuloksen vielä riviin."""
    try:
        laukaisin, toimi = rivi["trigger"], rivi["action"]
        paiva = re.search(r"== '(20\d{2}-\d{2}-\d{2})'", rivi["condition"][0]["value_template"]).group(1)
        eid = toimi[0]["target"]["entity_id"] if "target" in toimi[0] else toimi[0]["entity_id"]
        eid = eid[0] if isinstance(eid, list) else eid
        kello = re.match(r"([01]\d|2[0-3]):([0-5]\d)", str(laukaisin[0]["at"])).group(0)
        if len(laukaisin) != 1 or len(toimi) != 1 or not NAPPI.match(eid):
            return None
        kierros = 1 if "now().fold == 1" in rivi["condition"][0]["value_template"] else 0
        alku = datetime.strptime(f"{paiva} {kello}", "%Y-%m-%d %H:%M").replace(tzinfo=HKI, fold=kierros).timestamp()
        return {"tunnus": tunnus, "nimi": str(rivi["alias"]), "entiteetti": eid, "alku": alku, "siirto_max_min": 0.0, "maaraaika": None, "siirto": None}
    except (AttributeError, IndexError, KeyError, TypeError, ValueError):
        return None


class Koneajastukset:
    def __init__(self, data=None):
        self.a = self._lue(data, "saannot")
        # 📝 Aikeet: sääntö, jonka automaatiota ollaan juuri kirjoittamassa. Tallessa ennen kirjoitusta, poissa sen jälkeen.
        # Jos jokin jäi (sähkö katkesi välissä), automaatiotiedosto ratkaisee, kumpi on voimassa (koneajastus_ha.KoneajastusKoti.tasmaa).
        self.aikeet = self._lue(data, "aikeet")

    @staticmethod
    def _lue(data, avain):
        ulos = {}
        rivit = data.get(avain) if isinstance(data, dict) else None
        for x in rivit if isinstance(rivit, list) else []:
            if isinstance(x, dict) and TUNNUS.match(str(x.get("tunnus") or "")) and NAPPI.match(str(x.get("entiteetti") or "")) \
                    and all(isinstance(x.get(k), (int, float)) and not isinstance(x.get(k), bool) for k in ("alku", "takaraja", "kesto_min", "snt")):
                ulos[x["tunnus"]] = {"alku0": x["alku"], "siirto_max_min": 0.0, "maaraaika": None, **x, "nimi": str(x.get("nimi") or "Kodinkone")[:80]}
        return ulos

    def talteen(self):
        return {"saannot": list(self.a.values()), "aikeet": list(self.aikeet.values())}

    def uusi(self, x, th, nyt):
        """Uuden pyynnön sääntö hetkineen. Ei tallenna: HA-kerros tallentaa vasta, kun automaatio on kirjoitettu."""
        s = puhdista(x, nyt)
        if s["tunnus"] not in self.a and len(self.a) >= MAX_SAANTOJA:
            raise KoneVirhe("liikaa_ajastuksia")
        i = ikkuna(th, s["kesto_min"], nyt + 60, s["takaraja"])
        if i is None:
            raise KoneVirhe("ei_hintoja")   # palvelin tekee ajastuksen kuten ennen
        return {**s, "alku": i["alku"], "alku0": i["alku"], "snt": i["snt"]}

    def unohda(self, tunnus):
        aie = self.aikeet.pop(tunnus, None)
        return self.a.pop(tunnus, None) is not None or aie is not None

    def siirrot(self, th, nyt):
        """Uudet hinnat: säännöt, joiden hetki siirtyy halvempaan. Ohi menneet poistuvat. → [uusi sääntö]"""
        ulos = []
        for t, s in list(self.a.items()):
            if s["alku"] - nyt < LUKITUS_S:
                if s["alku"] <= nyt:
                    del self.a[t]
                continue
            m = s["siirto_max_min"]
            if m == 0:
                continue   # käyttäjä ei ole antanut lupaa siirtoon: luvattu kellonaika pitää
            alkaa, takaraja = nyt + LUKITUS_S, s["takaraja"]
            if m is not None:
                alkaa, takaraja = max(alkaa, s["alku0"] - m * 60), min(takaraja, s["alku0"] + (m + s["kesto_min"]) * 60)
            i = ikkuna(th, s["kesto_min"], alkaa, takaraja)
            if i is not None and i["alku"] != s["alku"] and i["snt"] < s["snt"] - PARANNUS_SNT:
                ulos.append({**s, "alku": i["alku"], "snt": i["snt"]})
        return ulos
