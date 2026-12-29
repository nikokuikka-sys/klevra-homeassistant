"""🚿 KOVEMMALLE SUIHKUN AJAKSI (Niko 29.12.2026 klo 18.29). Säännöt ilman Home Assistantia; soitto ja anturit: suihkuaani_ha.py.

Kaiuttimen ääni nousee portaittain, kun suihku alkaa, ja palaa entiseen, kun suihku loppuu. Suihkun alku: `oppiva.suihku_alkoi`, sama kuin puhaltimella.

🔴 SAUNA (Nikon ehto: «jos on saunassa samaan aikaan, sauna on päällä ja kosteus nousee, musiikki menee kovalle»): ääntä ei nosteta, kun sauna lämpenee, on
päällä tai jäähtyy, eikä silloin, kun saunan tilaa ei saada luettua. Jo nostettu ääni palautetaan.
🔴 Käyttäjän oma säätö voittaa: Klevra ei koske ääneen enää saman suihkun aikana.
🔴 `ennen` on se voimakkuus, johon palataan. Se on levyllä ennen ensimmäistä porrasta.
"""
from __future__ import annotations

LISAA, ENINTAAN = (5, 40), (20, 100)
TUNNISTUKSET = ("kosteus", "liike")          # «liike» = kosteus ja liike: liike vain laskee kynnystä, yksin se ei nosta ääntä
OLETUS = {"paalla": False, "lisaa": 20, "enintaan": 70, "tunnistus": "kosteus", "anturi": None}

PORRAS, PORRAS_S = 5, 3                      # %-yksikköä kerralla
ASETTUU_S = 6                                # näin pian kaiutin kertoo uuden tasonsa
YRITYKSIA = 3
HIDAS_YRITYS_S = 60                          # palautusta yritetään harvemmin, mutta siitä ei luovuta
OMA_S = 8                                    # poikkeava taso on käyttäjän oma vasta, kun se on pysynyt näin kauan (ilmoitus palauttaa tason itse)
RAUHA_S = 12                                 # ilmoituksen jälkeen soitin palauttaa oman tasonsa
KUULUTUS_JALKI_S = 120
VARMISTA_S = 15                              # palautuksen jälkeen: ilmoitus ei saa jättää nostettua ääntä päälle
KATTO_S = 30 * 60
HILJENI_S = 30                               # kappaleiden väli ei ole musiikin loppu
KOE_S = 10

KATKO_S = 15 * 60                             # anturia ei ole luettu näin pitkään: nousu mitataan alusta (sama kuin oppiva.ANTURIKATKO_S)
AKILLINEN, AKILLINEN_LIIKE = 4.0, 2.5        # %-yksikköä
LIIKE_S = 10 * 60
LOPPU_LASKU = 2.0                            # kosteus on laskenut huipustaan näin paljon: suihku on ohi
LOPPU_TASAINEN_S = 12 * 60                   # ei uutta nousua näin pitkään aikaan
NAYTTEET_S = 60 * 60
NAYTTEITA = 720

SAUNA_KUUMA = 35.0                           # löylyhuone on vielä lämmin
SAUNA_TAUKO_S = 20 * 60                      # vain asukkaan valitseman mittarin tuoreella viileällä lukemalla
SAUNA_JAAHTYY_S = 3 * 3600                   # kiukaan tai seurannan katkon jälkeen
SEURANTAKATKO_S = 5 * 60                     # saunaa seurataan minuutin välein
LAMMITYS_TAUKO_S = 3 * 60                    # näin pitkän tauon jälkeen «päällä» on uusi lämmitys
TUORE_S = 15 * 60
AINOA_S = 60 * 60                            # valittu mittari on kodin ainoa saunatieto: mykistynyt mittari ei saa todistaa saunaa kylmäksi
HUONE_NOUSU = 6.0                            # °C: kodissa, jossa ei omistajan mukaan ole saunaa. Lämmin suihku nostaa huonetta vähemmän.
SAUNA_NOUSU, SAUNA_NOUSU_S = 3.0, 20 * 60    # °C: sama raja kuin puhaltimen saunan tunnistuksessa


class SuihkuaaniVirhe(ValueError):
    """Syykoodi sovellukselle."""


def asetukset(syote, vanhat=None):
    """Tarkistetut asetukset. Tuntematon kenttä tai väärä arvo on virhe, ei hiljainen oletus."""
    if not isinstance(syote, dict) or set(syote) - set(OLETUS):
        raise SuihkuaaniVirhe("ei_kelpaa")
    a = {**OLETUS, **(vanhat or {}), **syote}

    def luku(x, rajat):
        return isinstance(x, int) and not isinstance(x, bool) and rajat[0] <= x <= rajat[1]
    if not isinstance(a["paalla"], bool) or not luku(a["lisaa"], LISAA) or not luku(a["enintaan"], ENINTAAN) or a["tunnistus"] not in TUNNISTUKSET \
            or a["anturi"] is not None and not (isinstance(a["anturi"], str) and a["anturi"].startswith("sensor.") and len(a["anturi"]) < 256):
        raise SuihkuaaniVirhe("ei_kelpaa")
    if a["paalla"] and a["anturi"] is None:
        raise SuihkuaaniVirhe("anturi_puuttuu")
    return a


class Suihku:
    """Onko suihku käynnissä, kosteudesta."""

    def __init__(self, alkoi):
        self._alkoi = alkoi                  # oppiva.suihku_alkoi
        self.naytteet, self.kaynnissa, self.huippu, self.huippu_t = [], False, None, None
        self.luettu = None                   # milloin anturilla oli viimeksi luku

    def _katko(self, nyt):
        """Poissa ollut anturi näyttäisi palatessaan äkillistä nousua, vaikka kukaan ei ole suihkussa."""
        katko = self.luettu is not None and nyt - self.luettu > KATKO_S
        self.luettu = nyt
        return katko

    def havainto(self, nyt, kosteus, liike_t=None):
        if not 0 <= kosteus <= 100:
            return self.kaynnissa
        if self._katko(nyt):
            self.naytteet = []
        vanhat = [x for x in self.naytteet if x[0] < nyt]
        ikkuna = [x for x in vanhat if x[0] >= nyt - NAYTTEET_S]
        self.naytteet = [*vanhat[:len(vanhat) - len(ikkuna)][-1:], *ikkuna[-NAYTTEITA:], [nyt, kosteus]]      # yksi ikkunaa vanhempi: harva anturi tarvitsee sen
        if self.kaynnissa:
            if kosteus > self.huippu + .5:
                self.huippu, self.huippu_t = kosteus, nyt
            return self.tarkista(nyt)
        return self.arvioi(nyt, liike_t)

    def arvioi(self, nyt, liike_t=None, kosteus=None):
        """Alkoiko suihku? Myös minuutin välein ilman uutta lukemaa (`kosteus` = anturin nykyinen luku): iso hyppy vahvistuu vasta, kun se on pysynyt."""
        if kosteus is not None and self._katko(nyt):
            self.naytteet = [[nyt, kosteus]]
        if self.kaynnissa or not self.naytteet:
            return self.kaynnissa
        liike = liike_t is not None and nyt - liike_t <= LIIKE_S
        if self._alkoi(self.naytteet, nyt, AKILLINEN_LIIKE if liike else AKILLINEN):
            self.kaynnissa, self.huippu, self.huippu_t = True, self.naytteet[-1][1], nyt
        return self.kaynnissa

    def tarkista(self, nyt):
        """Loppuiko suihku? Myös ilman uutta lukemaa: anturi, joka lakkaa vastaamasta, ei saa jättää ääntä kovalle."""
        if self.kaynnissa and (self.naytteet[-1][1] <= self.huippu - LOPPU_LASKU or nyt - self.huippu_t >= LOPPU_TASAINEN_S):
            self.kaynnissa = False
            self.naytteet = self.naytteet[-1:]           # sama nousu ei aloita uutta suihkua
        return self.kaynnissa


def nousi(naytteet, nyt, asteita=SAUNA_NOUSU, aika=SAUNA_NOUSU_S):
    """Nouseeko lämpö nopeasti: viimeisin lukema verrattuna ajan alimpaan."""
    x = [c for t, c in naytteet if t >= nyt - aika]
    return len(x) > 1 and x[-1] - min(x) >= asteita


class Saunavahti:
    """Estääkö sauna äänen noston? 🔴 Yksinkertainen sääntö (koordinaattori 29.12.2026): esto kestää aina SAUNA_JAAHTYY_S viimeisestä «päällä»-tiedosta ja jokaisesta
    seurannan katkosta. SAUNA_TAUKO_S riittää vain, kun asukkaan itse valitsema mittari on ollut kuuma tämän lämmityksen aikana ja näyttää nyt tuoreesti viileää.

    Lähde: {laji, tila, kuuma?, tuore?}. laji: valittu (asukkaan valitsema saunan lämpömittari) | kiuas | arvattu (nimen mukaan: voi vain estää, ei koskaan sallia).
    tila: paalla | pois | None (ei saada luettua). vanha = valittu mittari ilmoittaa liian harvoin."""

    def __init__(self):
        self.esto_t = self.paalla_t = self.seurattu_t = self.laite = None      # laite = lähde, joka estää juuri nyt
        self.kuumeni, self.luvat = False, set()

    def arvioi(self, nyt, lahteet):
        """→ sauna_paalla | sauna_ei_tietoa | sauna_mittari_harva | sauna_seurataan | sauna_ei_mittaria | None (saa nostaa)."""
        katko = self.seurattu_t is None or nyt - self.seurattu_t > SEURANTAKATKO_S
        self.seurattu_t, self.laite = nyt, None
        valitut = {e for e, x in lahteet.items() if x["laji"] == "valittu"}
        luvat = valitut or {e for e, x in lahteet.items() if x["laji"] == "kiuas"}
        puuttuu = [e for e, x in lahteet.items() if x["tila"] is None and not x.get("vanha") and (not valitut or e in valitut)]
        paalla = [e for e, x in lahteet.items() if x["tila"] == "paalla"]
        if katko or puuttuu or luvat - self.luvat:
            self.esto_t, self.paalla_t, self.kuumeni = nyt, None, False
        self.luvat = luvat
        if paalla:
            if self.paalla_t is None or nyt - self.paalla_t > LAMMITYS_TAUKO_S:
                self.kuumeni = False                                 # uusi lämmitys: mittarin pitää kuumeta uudelleen
            self.esto_t = self.paalla_t = nyt
            self.kuumeni = self.kuumeni or any(lahteet[e].get("kuuma") for e in valitut)
            self.laite = paalla[0]
            return "sauna_paalla"
        if puuttuu:
            self.laite = puuttuu[0]
            return "sauna_ei_tietoa"
        if vanhat := [e for e in valitut if lahteet[e].get("vanha")]:      # estää, mutta ei aloita estoa alusta: muuten esto ei päättyisi koskaan
            self.laite = vanhat[0]
            return "sauna_mittari_harva"
        lyhyt = self.kuumeni and bool(valitut) and all(lahteet[e].get("tuore") for e in valitut)
        if nyt - self.esto_t < (SAUNA_TAUKO_S if lyhyt else SAUNA_JAAHTYY_S):
            if self.paalla_t is not None:
                return "sauna_paalla"
            if luvat:
                return "sauna_seurataan"
        return None if luvat else "sauna_ei_mittaria"


class Ohjain:
    """Yhden kaiuttimen ääni. `askel` saa tilanteen ja palauttaa uuden tason (%) tai None. Tila levylle: `muisti`.

    Tilanne h: taso (% tai None), mykka, soi, suihku, sauna (syy tai None), hiljaista, halytys, kuulutus, varattu (herätys voimistuu tai mittaus)."""

    def __init__(self, muisti=None):
        self.ennen = self.tavoite = self.alku = None
        self.suunta, self.lukko, self.syy, self.koe = 0, False, None, None
        self._nollaa()
        if isinstance(muisti, dict) and all(isinstance(muisti.get(k), int) for k in ("ennen", "tavoite")) and 0 <= muisti["ennen"] < muisti["tavoite"] <= 100:
            self.ennen, self.tavoite, self.suunta, self.jatko = muisti["ennen"], muisti["tavoite"], -1, True      # Home Assistant käynnistyi kesken noston

    def _nollaa(self):
        # asetettu = viimeisin komento, pohja = kaiuttimen oma lukema sen jälkeen (None = ei vielä vastannut), viime = edellinen pohja
        self.asetettu = self.pohja = self.viime = self.poikkeama_t = self.hiljeni_t = self.perilla_t = None
        self.komento_t, self.hairio_t, self.kuulutus_t, self.yritys, self.jatko, self.omat = 0, None, None, 0, False, set()

    @property
    def muisti(self):
        return {"ennen": self.ennen, "tavoite": self.tavoite} if self.ennen is not None else None

    @property
    def nostettu(self):
        return self.ennen is not None

    def vapauta(self, lukko=False):
        """Ääni jää siihen, missä se on."""
        self.ennen = self.tavoite = self.alku = self.koe = None
        self.suunta, self.lukko = 0, self.lukko or lukko
        self._nollaa()

    def kayttaja(self):
        """Käyttäjä sääti ääntä."""
        if self.ennen is not None:
            self.vapauta(lukko=True)
            self.syy = "oma_saato"

    def palauta(self, lukko=True):
        if self.ennen is not None:
            self.suunta, self.koe, self.lukko = -1, None, self.lukko or lukko

    @staticmethod
    def este(h):
        """Miksi ääntä ei nosteta nyt."""
        return ("halytys" if h["halytys"] else h["sauna"] or ("hiljaiset_tunnit" if h["hiljaista"] else "mykistetty" if h["mykka"] else "varattu" if h["varattu"]
                else "musiikki_ei_soi" if not h["soi"] else "kuulutus" if h["kuulutus"] else None))

    def aloita(self, nyt, h, a, koe=False):
        """Nosto alkaa: `ennen` ja `tavoite` muistiin. Ei vielä komentoa: tila tallennetaan ensin."""
        tavoite = min(h["taso"] + a["lisaa"], a["enintaan"])
        if tavoite <= h["taso"]:
            self.syy = "jo_kovalla"
            return False
        self._nollaa()
        self.ennen, self.tavoite, self.alku, self.suunta, self.syy = h["taso"], tavoite, nyt, 1, None
        self.koe = {"asti": None} if koe else None
        self.viime = self.pohja = self.asetettu = h["taso"]
        return True

    def askel(self, nyt, h, a):
        if self.ennen is None:
            if not h["suihku"]:
                self.lukko, self.syy = False, None
            elif h["taso"] is not None and not self.lukko:
                self.syy = self.este(h)
                if self.syy is None and a["paalla"]:
                    self.aloita(nyt, h, a)
            return None
        if h["halytys"]:                                          # hälytys käyttää omaa voimakkuuttaan ja palauttaa sen itse
            self.palauta()
        if h["taso"] is None or h["halytys"] or h["kuulutus"] or h["varattu"]:
            self.kuulutus_t = nyt if h["kuulutus"] else self.kuulutus_t
            self.hairio_t, self.poikkeama_t, self.syy = nyt, None, "halytys" if h["halytys"] else self.syy
            return None
        if self.hairio_t is not None:
            if nyt - self.hairio_t < RAUHA_S:
                return None
            self.hairio_t = None
        if self.suunta > 0:
            self._loppuuko(nyt, h, a)
        if h["mykka"]:                                            # mykistetty kaiutin saa tasonsa takaisin vasta, kun ääni on taas päällä
            return None
        if self.jatko:
            self.jatko = False
            if not self.ennen < h["taso"] <= self.tavoite + 1:    # joku on jo säätänyt
                self.vapauta(lukko=True)
                return None
            self.asetettu = self.pohja = self.viime = h["taso"]
            self.omat = set(range(self.ennen + 1, self.tavoite + 1))
        if self._oma_saato(nyt, h["taso"]):
            return None
        return self._porras(nyt, h["taso"])

    def _loppuuko(self, nyt, h, a):
        self.hiljeni_t = None if h["soi"] else self.hiljeni_t or nyt
        este = self.este({**h, "soi": True})
        if este:
            self.syy = este
            self.palauta(lukko=este == "mykistetty")
        elif self.hiljeni_t is not None and nyt - self.hiljeni_t >= HILJENI_S:
            self.syy = "musiikki_ei_soi"
            self.palauta(lukko=False)
        elif self.koe is not None:
            if self.koe["asti"] is not None and nyt >= self.koe["asti"]:
                self.palauta(lukko=False)
        elif not a["paalla"] or not h["suihku"]:
            self.palauta(lukko=False)
        elif nyt - self.alku >= KATTO_S:
            self.syy = "aika_tayttyi"
            self.palauta()

    def _oma_saato(self, nyt, taso):
        """Taso, jota Klevra ei asettanut. True = odotetaan tai käyttäjän taso jää."""
        if self.pohja is not None:
            outo = abs(taso - self.pohja) > 1
        elif abs(taso - self.asetettu) <= 1:
            self.pohja, outo = taso, False
        elif nyt - self.komento_t < ASETTUU_S:                    # vanha taso saa näkyä hetken: uutta porrasta ei anneta sinä aikana
            outo = False
        else:
            outo = abs(taso - self.viime) > 1
            if outo and abs(taso - self.asetettu) <= 3:           # kaiutin pyöristi
                self.pohja, outo = taso, False
        if not outo:
            self.poikkeama_t = None
            return False
        if self.poikkeama_t is None:
            self.poikkeama_t = nyt
        if nyt - self.poikkeama_t < OMA_S:
            return True
        # Soitin palautti ilmoituksen jälkeen nostetun tason, vaikka Klevra oli jo palauttanut entisen.
        if self.suunta < 0 and taso in self.omat and self.kuulutus_t is not None and nyt - self.kuulutus_t < KUULUTUS_JALKI_S:
            self.asetettu = self.pohja = self.viime = taso
            self.poikkeama_t = self.perilla_t = None
            return False
        self.kayttaja()
        return True

    def _porras(self, nyt, taso):
        if self.pohja is not None:
            loppu, self.yritys = self.tavoite if self.suunta > 0 else self.ennen, 0
            if self.asetettu == loppu:
                return self._perilla(nyt)
            self.perilla_t = None
            if nyt - self.komento_t < PORRAS_S:
                return None
            return self._komento(nyt, min(self.asetettu + PORRAS, loppu) if self.suunta > 0 else max(self.asetettu - PORRAS, loppu))
        if nyt - self.komento_t < (ASETTUU_S if self.yritys < YRITYKSIA else HIDAS_YRITYS_S):
            return None
        self.yritys += 1
        if self.suunta > 0 and self.yritys >= YRITYKSIA:
            self.syy = "ei_vastaa"
            self.palauta()
            self.yritys = 0
            if abs(taso - self.ennen) <= 1:                       # kaiutin ei koskaan noussut
                self.vapauta(lukko=True)
                return None
            return self._komento(nyt, max(taso - PORRAS, self.ennen))
        return self._komento(nyt, self.asetettu)

    def _komento(self, nyt, taso):
        self.viime = self.pohja if self.pohja is not None else self.viime
        self.asetettu, self.pohja, self.komento_t = taso, None, nyt
        if taso != self.ennen:
            self.omat.add(taso)
        return taso

    def _perilla(self, nyt):
        self.perilla_t = self.perilla_t or nyt
        if self.suunta > 0:
            if self.koe is not None and self.koe["asti"] is None:
                self.koe["asti"] = nyt + KOE_S
        elif nyt - self.perilla_t >= VARMISTA_S:
            self.vapauta()
        return None
