"""🔥 PALOTURVA JA VESIVUOTO (1.59.0) — säännöt ilman Home Assistantia. HA-kerros: paloturva.py.

[Niko 16.12.2026: «Miten esimerkiksi palovaroittimen kuittaaminen ainakin Homey ei toiminut ollenkaan kunnolla edes
palovaroitin soi sitä ei saanut nollattua muuta kun resetoilla koko laitteen pystyisitkö miettimään tämän polun
paremmin jos tulee palohälytys voisiko nämä varoittimet saada puhumaan että asunnossa on palohälytys huoneessa se ja
se.»] Oletukset hyväksytty (AskUserQuestion «Hyväksyn»), jokaisen saa pois asetuksista.

PALOHÄLYTYS, kun mikä tahansa palovaroitin (binary_sensor, device_class smoke, gas tai carbon_monoxide) laukeaa:
  1. kaiuttimet kuuluttavat «Palohälytys! <Huone>: savua havaittu. Poistu asunnosta.» 30 s välein, kunnes kuitataan.
     🔴 1.167.0 (Niko 18.12.2026): varoittimen palautuminen ei enää lopeta hälytystä. Vain kuittaus lopettaa.
  2. kaikki valot 100 %
  3. ilmanvaihto ja puhaltimet pois (myös oppivat puhaltimet tauolle)
  4. kriittinen ilmoitus kaikille kodin käyttäjille
  🔴 Etuovea EI avata automaattisesti.

KUITTAUS
  · Klevran oma hälytystila nollautuu heti (kuulutus, sireeni ja Klevran ilmoitukset loppuvat), vaikka varoitin itse
    vielä soisi. Varoittimen oma hiljennys tehdään laitteen omilla entiteeteillä, jos niitä on (`hiljennys()`).
  · Kuitattu varoitin ei laukaise uudelleen saman tapahtuman aikana. Tapahtuma päättyy, kun varoitin palaa tilaan
    «off». Uusi savuhavainto TOISESSA varoittimessa laukaisee hälytyksen uudelleen.
  · Kun hälytys on kuitattu eikä yksikään varoitin enää havaitse savua, tila palautuu itsestään: ilmanvaihto takaisin entiseen tilaan ja
    puhaltimet pois tauolta. Valot jäävät päälle (turvallisempi).

VESIVUOTO: kaiuttimet kuuluttavat vuodon, kunnes jokainen vuotanut anturi on kuitattu, vaikka anturi kuivuisi (1.167.0). Palo ohittaa. Jos kodissa on vesiventtiili (valve.* tai venttiiliksi tunnistettu kytkin), vesi suljetaan vuodosta
automaattisesti. Venttiili pysyy kiinni, kunnes käyttäjä avaa sen (`vesi_avaa`).

Kaikki tämä ajetaan kodissa: toimii myös nettikatkossa. Vain puhelinilmoitukset tarvitsevat internetin.
"""
import re

# Laukaisevat laiteluokat → laji. Laji valitsee kuulutuksen sanat.
PALO_LUOKAT = {"smoke": "savu", "gas": "kaasu", "carbon_monoxide": "haka"}
VUOTO_LUOKAT = ("moisture",)

OTSIKKO = {"savu": "Palohälytys", "kaasu": "Kaasuhälytys", "haka": "Häkähälytys"}
HAVAINTO = {"savu": "savua havaittu", "kaasu": "kaasua havaittu", "haka": "häkää havaittu"}
KUVAKE = {"savu": "🔥", "kaasu": "⚠️", "haka": "⚠️"}

OLETUS = {
    "kaytossa": True,         # koko paloturva
    "kuulutus": True,         # kaiuttimet kuuluttavat
    "valot": True,            # kaikki valot 100 %
    "ilmanvaihto": True,      # ilmanvaihto ja puhaltimet pois
    "ilmoitus": True,         # kriittinen ilmoitus puhelimiin (Klevra)
    "ha_ilmoitus": True,      # lisäksi Home Assistantin Companion-sovelluksen kriittinen ilmoitus (varakanava)
    "sireeni": False,         # hälyttimen sireeni päälle palohälytyksessä (ei hyväksytyissä oletuksissa → pois)
    "vesi_sulku": True,       # vesiventtiili kiinni vuodosta
    "kaiuttimet": [],         # tyhjä = kaikki kaiuttimet
    "kaiuttimet_pois": [],    # näistä hälytys ei kuulu. Tyhjä = ennallaan: hälytystä ei oteta pois laitteista, joihin se on aina lähtenyt
    "televisiot": [],         # nämä hälytys saa käynnistää (Niko 28.12.2026). Vain omistajan valitsemat
    "venttiili": "",          # tyhjä = tunnistetaan automaattisesti
    "ohitetut": [],           # anturit, joita paloturva ei käytä (esim. rikkinäinen)
    "kuulutus_vali_s": 30,
    "aanenvoimakkuus": 100,   # prosenttia
}
RAJAT = {"kuulutus_vali_s": (15, 300), "aanenvoimakkuus": (30, 100)}
KYTKIMET = ("kaytossa", "kuulutus", "valot", "ilmanvaihto", "ilmoitus", "ha_ilmoitus", "sireeni", "vesi_sulku")
LISTA_KATTO = 60
LOKI_MAX = 50
TUNNISTE = re.compile(r"^[a-z_]+\.[a-z0-9_]{1,200}$")


class PaloVirhe(ValueError):
    pass


# ── Varoittimen testi (Niko 16.12.2026: Fibaro FGSD-002 hälytti testinapista, mutta sovelluksessa ei näkynyt mitään) ──
# Z-Wave-varoittimen testi on Notification CC:n Smoke Alarm -tila 0x03 «Smoke alarm test»: Z-Wave JS näyttää sen
# binäärianturina «Smoke alarm test» (diagnostiikka) tai «Alarm status» -sensorin tilana, EI smoke-anturin «on»-tilana.
# Zigbee2MQTT:n varoittimet ilmoittavat testin binäärianturina «<varoitin> test». Testi kirjataan ja siitä tulee
# tavallinen ilmoitus «Testihälytys vastaanotettu», mutta hälytysketju (kuulutus, valot, ilmanvaihto) EI käynnisty.
TESTI_ENTITEETTI = re.compile(r"(^|[\s_.\-])(self[\s_\-]?)?(alarm[\s_\-]?)?test(i)?($|[\s_.\-])", re.I)
TESTI_TILA = re.compile(r"\btest(i)?\b|alarm test|self[\s_\-]?test", re.I)
TESTI_KAKSOIS_S = 60          # sama testi tulee usein kahta reittiä (binääri + sensori + Z-Wave-tapahtuma)
# Z-Wave Notification CC (0x71 = 113): tyyppi → laji. 1 Smoke, 2 CO, 4 Heat (lämpö = savu-laji kuulutuksessa).
ZWAVE_NOTIFICATION = 113
ZWAVE_LAJIT = {1: "savu", 2: "haka", 4: "savu"}


def onko_testi(eid, nimi, tila):
    """Onko tilamuutos varoittimen testi? Binäärianturi «… test» → «on»; sensori, jonka tila on «Smoke alarm test»."""
    dom = str(eid or "").split(".", 1)[0]
    teksti = f"{eid or ''} {nimi or ''}"
    if dom == "binary_sensor":
        return str(tila) == "on" and bool(TESTI_ENTITEETTI.search(teksti))
    if dom == "sensor":
        return bool(TESTI_TILA.search(str(tila or "")))
    return False


def zwave_luokitus(data):
    """zwave_js_notification → ("testi" | "savu" | "ohi", laji) tai None. Vain Notification CC:n palo-, häkä- ja lämpötyypit."""
    d = data if isinstance(data, dict) else {}
    try:
        if int(d.get("command_class")) != ZWAVE_NOTIFICATION:
            return None
        tyyppi, tapahtuma = int(d.get("type")), int(d.get("event") if d.get("event") is not None else -1)
    except (TypeError, ValueError):
        return None
    laji = ZWAVE_LAJIT.get(tyyppi)
    if laji is None:
        return None
    nimi = str(d.get("event_label") or "")
    if tapahtuma == 3 or (tyyppi != 4 and TESTI_TILA.search(nimi)):
        return ("testi", laji)
    if tapahtuma in (1, 2):
        return ("savu", laji)
    if tapahtuma == 0:
        return ("ohi", laji)
    return None


def _lista(arvo, domainit):
    if not isinstance(arvo, list) or len(arvo) > LISTA_KATTO:
        raise PaloVirhe("asetus_ei_kelpaa")
    ulos = []
    for e in arvo:
        e = str(e or "")
        if not TUNNISTE.match(e) or e.split(".", 1)[0] not in domainit:
            raise PaloVirhe("asetus_ei_kelpaa")
        if e not in ulos:
            ulos.append(e)
    return ulos


def tarkista_asetukset(uudet, vanhat=None):
    """Palauttaa yhdistetyt asetukset tai PaloVirhe. Tuntematon avain hylätään (ei ohiteta hiljaa)."""
    a = dict(vanhat or OLETUS)
    if not isinstance(uudet, dict):
        raise PaloVirhe("asetus_ei_kelpaa")
    for k, v in uudet.items():
        if k in KYTKIMET:
            if not isinstance(v, bool):
                raise PaloVirhe("asetus_ei_kelpaa")
            a[k] = v
        elif k in RAJAT:
            try:
                n = round(float(v))
            except (TypeError, ValueError):
                raise PaloVirhe("asetus_ei_kelpaa") from None
            lo, hi = RAJAT[k]
            if not lo <= n <= hi:
                raise PaloVirhe("asetus_ei_kelpaa")
            a[k] = n
        elif k in ("kaiuttimet", "kaiuttimet_pois", "televisiot"):
            a[k] = _lista(v, ("media_player",))
        elif k == "ohitetut":
            a[k] = _lista(v, ("binary_sensor",))
        elif k == "venttiili":
            v = str(v or "")
            if v and (not TUNNISTE.match(v) or v.split(".", 1)[0] not in ("valve", "switch")):
                raise PaloVirhe("asetus_ei_kelpaa")
            a[k] = v
        else:
            raise PaloVirhe("asetus_ei_kelpaa")
    return a


def huoneet_teksti(huoneet):
    h = [x for x in huoneet if x]
    if not h:
        return "Asunnossa"
    if len(h) == 1:
        return h[0]
    return ", ".join(h[:-1]) + " ja " + h[-1]


def kuulutus(laji, huoneet):
    laji = laji if laji in OTSIKKO else "savu"
    return f"{OTSIKKO[laji]}! {huoneet_teksti(huoneet)}: {HAVAINTO[laji]}. Poistu asunnosta."


def vesikuulutus(huoneet):
    """Puhepalvelulle. Lisäosan äänite sanoo saman ja lisää huoneen omana lauseenaan."""
    h = [x for x in huoneet if x]
    return "Huomio! Huomio! Kiinteistössä on havaittu vesivuoto! " + (f"{huoneet_teksti(h)}. " if h else "") + "Tarkistakaa vuotokohta heti!"


def testikuulutus(huone=None):
    return ("Tämä on Klevran palohälytyksen testi. Hälytyksessä kuulutus kuuluu näin: "
            + kuulutus("savu", [huone] if huone else []) + " Testi päättyi.")


class Paloturva:
    """Palohälytyksen ja vesisulun tila. Metodit palauttavat toimet [(laji, arvo)]; HA-kerros toteuttaa ne.

    Toimet:
      ("alku", None)            hälytys alkoi: valot, ilmanvaihto pois, puhaltimet tauolle, sireeni (asetusten mukaan)
      ("kuulutus", teksti)      kuulutus kaiuttimiin
      ("ilmoitus", {...})       ilmoitus puhelimiin (aihe palo / palo_kuitattu / palo_ohi)
      ("hiljenna", [eid])       varoittimien oma hiljennys (vain kuittauksessa)
      ("hiljaisuus", syy)       Klevran hälytys loppui: kuulutus ja sireeni seis, äänenvoimakkuudet takaisin
      ("palauta", None)         savu poistui kaikista: ilmanvaihto takaisin, puhaltimet pois tauolta
      ("vesi_sulje", eid|None)  venttiili kiinni (eid = vuotanut anturi, None = käsin)
      ("vesi_avaa", None)       venttiili auki
      ("vuoto_hiljenna", [eid]) kuitattujen vuotoantureiden oma ääni pois (ei venttiiliä)
      ("vuotokuulutus", None)   vesivuodon kuulutus
      ("vuoto_hiljaisuus", None) vesivuodon kuulutus seis
      ("kerran", avain)         kuittauksen jälkeen kerran: halytys_kuitattu tai halytys_ohi
      ("vuoto", eid)            vuotoanturi kastui (ilmoitus, ellei hälytin jo ilmoita siitä)
    """

    def __init__(self, talteen=None):
        t = talteen if isinstance(talteen, dict) else {}
        try:
            self.asetukset = tarkista_asetukset(t.get("asetukset") or {})
        except PaloVirhe:
            self.asetukset = dict(OLETUS)
        self.aktiivinen = bool(t.get("aktiivinen"))
        self.alkoi = t.get("alkoi")
        self.laukaisijat = {k: v for k, v in (t.get("laukaisijat") or {}).items() if isinstance(v, dict)}
        self.kuitatut = set(t.get("kuitatut") or [])
        self.kuitattu = t.get("kuitattu")
        self.kuittaaja = t.get("kuittaaja")
        self.vaara = bool(t.get("vaara"))
        self.toimet_paalla = bool(t.get("toimet_paalla"))   # ilmanvaihto pois ja puhaltimet tauolla
        self.tapahtuma = bool(t.get("tapahtuma"))           # jokin varoitin on yhä «on» (kuitattu tai ei)
        self.seuraava = 0.0
        self.viimeksi = {k: v for k, v in (t.get("viimeksi") or {}).items() if isinstance(v, (int, float))}
        self.vesi = t.get("vesi") if isinstance(t.get("vesi"), dict) else {}
        self.loki = [x for x in (t.get("loki") or []) if isinstance(x, dict)][-LOKI_MAX:]
        self.testit = {k: v for k, v in (t.get("testit") or {}).items() if isinstance(v, (int, float))}
        # 💧 HALLINTA 131: kuitatut vuotoanturit {eid: {aika, kuka}}. 🔴 Ei talteen: käynnistyksen jälkeen märkä anturi ilmoittaa uudelleen,
        # koska vuoto on voinut kuivua ja alkaa uudestaan sillä välin.
        self.vuoto_kuitatut = {}
        # Kuittaamattomat vuodot {eid: {huone, aika, ohi}}. Talteen: hälytys jatkuu käynnistyksen jälkeen, kunnes se kuitataan. ohi = anturi on jo kuiva.
        self.vuodot = {k: v for k, v in (t.get("vuodot") or {}).items() if isinstance(v, dict)} if isinstance(t.get("vuodot"), dict) else {}
        self.vuoto_seuraava = 0.0

    def talteen(self):
        return {"asetukset": self.asetukset, "aktiivinen": self.aktiivinen, "alkoi": self.alkoi,
                "laukaisijat": self.laukaisijat, "kuitatut": sorted(self.kuitatut), "kuitattu": self.kuitattu,
                "kuittaaja": self.kuittaaja, "vaara": self.vaara, "toimet_paalla": self.toimet_paalla,
                "tapahtuma": self.tapahtuma, "viimeksi": self.viimeksi, "vesi": self.vesi, "loki": self.loki[-LOKI_MAX:],
                "testit": self.testit, "vuodot": self.vuodot}

    def _kirjaa(self, nyt, teko, **tieto):
        self.loki.append({"aika": int(nyt), "teko": teko, **{k: v for k, v in tieto.items() if v is not None}})
        self.loki = self.loki[-LOKI_MAX:]

    def aseta(self, uudet, vahvistettu=False):
        """🔴 Paloturva ei mene pois käytöstä kuittaamattoman hälytyksen aikana ilman vahvistusta. HA-kerros tarkistaa vahvistuksen ja kuittaa hälytyksen."""
        uudet = tarkista_asetukset(uudet, self.asetukset)
        if self.asetukset["kaytossa"] and not uudet["kaytossa"] and (self.aktiivinen or self.vuodot) and not vahvistettu:
            raise PaloVirhe("palo_kuittaamatta")
        self.asetukset = uudet

    # ── Palo ─────────────────────────────────────────────────────────────────

    def _jarjestys(self):
        return sorted(self.laukaisijat.items(), key=lambda kv: kv[1].get("aika") or 0)

    def huoneet(self):
        ulos = []
        for _e, r in self._jarjestys():
            h = r.get("huone")
            if h and h not in ulos:
                ulos.append(h)
        return ulos

    def laji(self):
        j = self._jarjestys()
        return (j[0][1].get("laji") if j else None) or "savu"

    def teksti(self):
        return kuulutus(self.laji(), self.huoneet())

    def _ilmoitus(self, aihe, nyt, huone=None):
        laji = self.laji()
        if aihe == "palo":
            otsikko = f"{KUVAKE.get(laji, '🔥')} {OTSIKKO[laji]}: {huoneet_teksti([huone] if huone else self.huoneet())}"
            teksti = f"{HAVAINTO[laji].capitalize()}. Poistu asunnosta. Avaa Klevra Home kuitataksesi hälytyksen."
        elif aihe == "palo_kuitattu":
            otsikko = "🔕 Palohälytys kuitattu" + (" (väärä hälytys)" if self.vaara else "")
            teksti = (f"Kuittasi: {self.kuittaaja}. " if self.kuittaaja else "") + "Kuulutus ja Klevran hälytys loppuivat." + ("" if self.kuitatut else " Varoittimet eivät enää hälytä.")
        else:
            otsikko = "✅ Palohälytys päättyi"
            teksti = "Varoittimet eivät enää havaitse savua." + (" Ilmanvaihto palautettiin." if self.toimet_paalla else "")
        return ("ilmoitus", {"aihe": aihe, "otsikko": otsikko, "teksti": teksti, "aika": int(nyt),
                             "kriittinen": aihe == "palo", "huoneet": self.huoneet() if aihe == "palo" else [],
                             # 131: hälytyksen tunniste, jotta ilmoituksen «Kuittaa» koskee juuri tätä hälytystä.
                             **({"alkoi": self.alkoi} if aihe == "palo" else {})})

    def savu(self, eid, paalla, nyt, huone=None, laji="savu"):
        """Varoittimen tila muuttui (vain «on»/«off»; tavoittamattomuus ei muuta mitään)."""
        a = self.asetukset
        if paalla:
            self.viimeksi[eid] = int(nyt)
        if paalla and (not a["kaytossa"] or eid in a["ohitetut"]):
            return []      # palautuminen käsitellään aina: muuten ilmanvaihto jäisi pois
        if not paalla:
            self.kuitatut.discard(eid)
            if eid in self.laukaisijat:
                # 🔴 Hälytys jatkuu, kunnes se kuitataan (Niko 18.12.2026). Huone pysyy kuulutuksessa.
                self.laukaisijat[eid]["ohi"] = True
                if self.normaalit():
                    self._kirjaa(nyt, "savu_poistui", anturi=eid)
                return []
            if self.laukaisijat or self.kuitatut or not self.tapahtuma:
                return []
            toimet = self._paata(nyt)
            if a["ilmoitus"]:
                toimet.append(self._ilmoitus("palo_ohi", nyt))
            return toimet + self._kerran("halytys_ohi")
        if eid in self.laukaisijat:
            self.laukaisijat[eid].pop("ohi", None)
        if eid in self.kuitatut or eid in self.laukaisijat:
            return []      # sama tapahtuma: kuitattu ei laukea uudelleen, laukaissut jo hälyttää
        self.laukaisijat[eid] = {"huone": huone, "laji": laji if laji in OTSIKKO else "savu", "aika": int(nyt)}
        toimet = []
        if not self.aktiivinen:
            self.aktiivinen, self.alkoi = True, int(nyt)
            self.kuitattu, self.kuittaaja, self.vaara = None, None, False
            self._kirjaa(nyt, "halytys", anturi=eid, huone=huone)
            self.toimet_paalla = self.toimet_paalla or a["ilmanvaihto"]
            self.tapahtuma = True
            toimet.append(("alku", None))
        else:
            self._kirjaa(nyt, "uusi_huone", anturi=eid, huone=huone)
        if a["kuulutus"]:
            toimet.append(("kuulutus", self.teksti()))
            self.seuraava = nyt + a["kuulutus_vali_s"]
        if a["ilmoitus"]:
            toimet.append(self._ilmoitus("palo", nyt, huone=huone))
        return toimet

    def normaalit(self):
        """Hälytys odottaa kuittausta, mutta yksikään sen varoittimista ei enää hälytä."""
        return bool(self.laukaisijat) and all(r.get("ohi") for r in self.laukaisijat.values())

    def _paata(self, nyt):
        """Kuitattu ja kaikki varoittimet normaalit: ilmanvaihto ja puhaltimet takaisin."""
        self.tapahtuma = False
        self._kirjaa(nyt, "palautettu")
        toimet, self.toimet_paalla = [("palauta", None)] if self.toimet_paalla else [], False
        return toimet

    def unohda(self, eidit, nyt):
        """Kuitatut varoittimet, joiden palautumista ei enää odoteta. 🔴 Ei ilmoitusta «varoittimet eivät havaitse savua»: sitä ei tiedetä."""
        for eid in eidit:
            self.kuitatut.discard(eid)
            self._kirjaa(nyt, "varoitin_poissa", anturi=eid)
        return self._paata(nyt) if eidit and self.tapahtuma and not self.kuitatut and not self.laukaisijat else []

    def _kerran(self, avain):
        return [("kerran", avain)] if self.asetukset["kuulutus"] else []

    def testi(self, eid, nyt, huone=None, nimi=None):
        """Varoittimen testi kuultiin. 🔴 EI hälytysketjua: vain kirjaus, «viimeksi kuultu» ja tavallinen ilmoitus."""
        self.viimeksi[eid] = int(nyt)
        if nyt - self.testit.get(eid, 0) < TESTI_KAKSOIS_S:
            return []
        self.testit[eid] = int(nyt)
        self._kirjaa(nyt, "testi_vastaanotettu", anturi=eid, huone=huone, nimi=(str(nimi)[:60] if nimi else None))
        if not self.asetukset["ilmoitus"] or not self.asetukset["kaytossa"]:
            return []
        kuka = (nimi or "Palovaroitin") + (f" ({huone})" if huone else "")
        return [("ilmoitus", {"aihe": "palo_testi", "otsikko": "✅ Testihälytys vastaanotettu",
                              "teksti": f"{kuka}: Klevra kuuli varoittimen testin. Hälytystä ei käynnistetty.",
                              "aika": int(nyt), "kriittinen": False, "huoneet": []})]

    def viimeisin_testi(self):
        if not self.testit:
            return None
        eid = max(self.testit, key=lambda e: self.testit[e])
        rivi = next((x for x in reversed(self.loki) if x.get("teko") == "testi_vastaanotettu" and x.get("anturi") == eid), {})
        return {"entity": eid, "aika": self.testit[eid], "nimi": rivi.get("nimi"), "huone": rivi.get("huone")}

    def aika(self, nyt):
        if self.aktiivinen and self.asetukset["kuulutus"] and nyt >= self.seuraava:
            self.seuraava = nyt + self.asetukset["kuulutus_vali_s"]
            return [("kuulutus", self.teksti())]
        if self.vuodot and not self.aktiivinen and self.asetukset["kuulutus"] and nyt >= self.vuoto_seuraava:      # palo ohittaa vesivuodon
            self.vuoto_seuraava = nyt + self.asetukset["kuulutus_vali_s"]
            return [("vuotokuulutus", None)]
        return []

    def vuotohuoneet(self):
        return list(dict.fromkeys(r["huone"] for r in sorted(self.vuodot.values(), key=lambda r: r.get("aika") or 0) if r.get("huone")))

    def kuittauksen_este(self, halytys):
        """🔴 HALLINTA 131: kuittaus koskee vain hälytystä, jonka käyttäjä näki. `halytys` = sen `alkoi` (sekunnit, kokonaisluku).

        None = saa kuitata (myös tunnisteeton kuittaus vanhalta sovellukselta). «eri_halytys» = tunniste ei täsmää tai ei kelpaa,
        «jo_kuitattu» = sama hälytys on jo kuitattu (toistettu kuittaus), «halytys_ohi» = se päättyi ennen kuittausta."""
        if halytys is None:
            return None
        if not isinstance(halytys, (int, float)) or self.alkoi is None or int(halytys) != int(self.alkoi):
            return "eri_halytys"
        if self.aktiivinen:
            return None
        return "jo_kuitattu" if self.kuitattu else "halytys_ohi"

    def kuittaa_vuoto(self, nyt, anturit, marat, kuka=None):
        """💧 Vuodon kuittaus: kuulutus, laitteen ääni ja saman vuodon toistuvat ilmoitukset loppuvat. 🔴 Venttiiliin ja vuotolukkoon ei kosketa,
        ja vuoto näkyy, kunnes anturi on kuiva. Vain anturit, jotka käyttäjä näki ja jotka ovat yhä märkiä tai kuivuneet kuittaamatta."""
        kohteet = [e for e in dict.fromkeys([*marat, *self.vuodot]) if e in set(anturit or []) and e not in self.vuoto_kuitatut]
        if not kohteet:
            return []
        kuka, kuulutettiin = str(kuka)[:40] if kuka else None, bool(self.vuodot)
        for e in kohteet:
            self.vuodot.pop(e, None)
            if e in marat:
                self.vuoto_kuitatut[e] = {"aika": int(nyt), "kuka": kuka}
            self._kirjaa(nyt, "vuoto_kuitattu", anturi=e, kuka=kuka)
        toimet = []
        if kuulutettiin and not self.vuodot:
            toimet = [("vuoto_hiljaisuus", None), *self._kerran("halytys_kuitattu" if self.vuoto_kuitatut else "halytys_ohi")]
        return [*toimet, ("vuoto_hiljenna", kohteet)]

    def kuittaa(self, nyt, kuka=None, vaara=False):
        """Klevran hälytys seis heti. Palauttaa toimet; varoittimet, jotka yhä soivat, hiljennetään laitteen omin keinoin."""
        if not self.aktiivinen:
            return []
        soivat = [e for e, r in self._jarjestys() if not r.get("ohi")]
        self.kuitatut |= set(soivat)
        huoneet = self.huoneet()
        self.laukaisijat = {}
        self.aktiivinen = False
        self.kuitattu, self.kuittaaja, self.vaara = int(nyt), (str(kuka)[:40] if kuka else None), bool(vaara)
        self._kirjaa(nyt, "kuitattu", kuka=self.kuittaaja, vaara=True if vaara else None, huoneet=huoneet)
        toimet, ohi = [("hiljaisuus", "kuitattu"), ("hiljenna", soivat)], not self.kuitatut
        if ohi:
            toimet += self._paata(nyt)          # varoittimet ovat jo normaalit: vain «ohi», ei «kuitattu» ja «ohi»
        if self.asetukset["ilmoitus"]:
            toimet.append(self._ilmoitus("palo_kuitattu", nyt))
        self.vuoto_seuraava = 0.0               # vesivuoto odotti palon ajan
        return toimet + self._kerran("halytys_ohi" if ohi else "halytys_kuitattu")

    def kuvaus(self):
        return {"aktiivinen": self.aktiivinen, "alkoi": self.alkoi, "laji": self.laji() if self.aktiivinen else None,
                "normaalit": self.normaalit(), "huoneet": self.huoneet(), "kuulutus": self.teksti() if self.aktiivinen else None,
                "laukaisijat": [{"entity": e, **r} for e, r in self._jarjestys()],
                "kuitatut": sorted(self.kuitatut), "kuitattu": self.kuitattu, "kuittaaja": self.kuittaaja,
                "vaara": self.vaara, "toimet_paalla": self.toimet_paalla, "vesi": dict(self.vesi),
                "asetukset": dict(self.asetukset), "loki": list(reversed(self.loki[-20:])),
                "viimeisin_testi": self.viimeisin_testi()}

    # ── Vesi ─────────────────────────────────────────────────────────────────

    def vuoto(self, eid, paalla, nyt, venttiili=None, huone=None):
        """Vuotoanturi muuttui. Kastuminen → kuulutus, ilmoitus ja (asetuksella, venttiilin ollessa) sulku."""
        if not paalla:
            if eid in self.vuodot:
                self.vuodot[eid]["ohi"] = True      # 🔴 kuulutus jatkuu, kunnes vuoto kuitataan (Niko 18.12.2026)
            oli = self.vuoto_kuitatut.pop(eid, None)      # kuiva: seuraava kastuminen on uusi vuoto ja ilmoittaa taas
            return self._kerran("halytys_ohi") if oli is not None and not self.vuoto_kuitatut and not self.vuodot and not self.aktiivinen else []
        self.viimeksi[eid] = int(nyt)
        a = self.asetukset
        if not a["kaytossa"] or eid in a["ohitetut"]:
            return []
        toimet = []
        if eid not in self.vuoto_kuitatut:
            uusi = eid not in self.vuodot
            self.vuodot[eid] = {"huone": huone, "aika": int(nyt) if uusi else self.vuodot[eid].get("aika")}
            if uusi and a["kuulutus"] and not self.aktiivinen:
                self.vuoto_seuraava = nyt + a["kuulutus_vali_s"]
                toimet.append(("vuotokuulutus", None))
        if venttiili and a["vesi_sulku"] and not self.vesi.get("suljettu"):
            self.vesi = {"suljettu": True, "auto": True, "anturi": eid, "aika": int(nyt), "venttiili": venttiili}
            self._kirjaa(nyt, "vesi_suljettu", anturi=eid, venttiili=venttiili)
            toimet.append(("vesi_sulje", eid))
        else:
            self._kirjaa(nyt, "vuoto", anturi=eid)
            if eid in self.vuoto_kuitatut:
                return toimet                       # sama kuitattu vuoto (anturi oli hetken poissa): ei uutta ilmoitusta
        toimet.append(("vuoto", eid))
        return toimet

    def vesi_sulje(self, nyt, venttiili, kuka=None):
        if not venttiili:
            raise PaloVirhe("ei_venttiilia")
        self.vesi = {"suljettu": True, "auto": False, "aika": int(nyt), "venttiili": venttiili, "kuka": kuka}
        self._kirjaa(nyt, "vesi_suljettu", kuka=kuka, venttiili=venttiili)
        return [("vesi_sulje", None)]

    def vesi_sulku_epaonnistui(self, nyt, venttiili):
        """Venttiili ei ottanut sulkua vastaan (palvelukutsu epäonnistui). Vettä ei merkitä suljetuksi: seuraava vuoto
        yrittää sulkua uudelleen, eikä sovellus näytä vettä kiinni (fail-closed, Home 1 19.12.2026, LK 401)."""
        self.vesi = {}
        self._kirjaa(nyt, "vesi_sulku_epaonnistui", venttiili=venttiili)

    def vesi_avaa(self, nyt, venttiili, kuka=None):
        if not venttiili:
            raise PaloVirhe("ei_venttiilia")
        self.vesi = {}
        self._kirjaa(nyt, "vesi_avattu", kuka=kuka, venttiili=venttiili)
        return [("vesi_avaa", None)]


# ── Laitteiden tunnistus (puhdas: HA-kerros antaa listat, testit samoin) ────

VENTTIILI_SANAT = re.compile(r"venttiil|valve|vesisulku|vesi_sulku|water_shut|shutoff|shut_off|sulkuventtiil", re.I)
HILJENNYS_SANAT = re.compile(r"silence|mute|hush|hiljenn|vaienn|quiet|stop_alarm|alarm_stop|lopeta", re.I)
HALYTYS_SANAT = re.compile(r"alarm|siren|sireen|halyt|hälyt|buzzer|summer", re.I)
TESTI_SANAT = re.compile(r"test", re.I)
VALINTA_POIS = ("stop", "off", "silence", "mute", "none", "quiet", "hiljaa", "pois")


def _teksti(e):
    return f"{e.get('entity_id', '')} {e.get('nimi') or ''}"


def valitse_venttiili(entiteetit, asetus=""):
    """Vesiventtiili. `entiteetit`: [{entity_id, device_class, nimi}]. Kaasuventtiiliä ei koskaan valita."""
    eidit = {e.get("entity_id") for e in entiteetit}
    if asetus and asetus in eidit:
        return asetus
    venttiilit = [e for e in entiteetit if str(e.get("entity_id", "")).startswith("valve.") and e.get("device_class") != "gas"]
    for e in venttiilit:
        if e.get("device_class") == "water":
            return e["entity_id"]
    for e in venttiilit:
        if VENTTIILI_SANAT.search(_teksti(e)) or re.search(r"vesi|water", _teksti(e), re.I):
            return e["entity_id"]
    if venttiilit:
        return venttiilit[0]["entity_id"]
    for e in entiteetit:
        if str(e.get("entity_id", "")).startswith("switch.") and VENTTIILI_SANAT.search(_teksti(e)) \
                and not re.search(r"kaasu|gas", _teksti(e), re.I):
            return e["entity_id"]
    return None


def hiljennys(laitteen_entiteetit, varoitin=None):
    """Varoittimen oma hiljennys samasta laitteesta: [(domain, palvelu, data)].

    `laitteen_entiteetit`: [{entity_id, nimi, options}] saman laitteen entiteetit. 🔴 Testinappia ei koskaan paineta:
    se laukaisisi varoittimen uudelleen. Tyhjä lista = varoitinta ei voi hiljentää etänä → sovellus neuvoo painamaan
    varoittimen omaa nappia (laitetta ei tarvitse nollata).
    """
    ulos = []
    for e in laitteen_entiteetit:
        eid = str(e.get("entity_id") or "")
        if not eid or eid == varoitin or "." not in eid:
            continue
        t = _teksti(e)
        dom = eid.split(".", 1)[0]
        if TESTI_SANAT.search(t):
            continue
        if dom == "button" and HILJENNYS_SANAT.search(t):
            ulos.append(("button", "press", {"entity_id": eid}))
        elif dom == "siren":
            ulos.append(("siren", "turn_off", {"entity_id": eid}))
        elif dom == "switch" and (HALYTYS_SANAT.search(t) or HILJENNYS_SANAT.search(t)):
            # «Mute»-kytkin päälle hiljentää, «alarm/siren»-kytkin pois.
            ulos.append(("switch", "turn_on" if HILJENNYS_SANAT.search(t) else "turn_off", {"entity_id": eid}))
        elif dom == "select" and HALYTYS_SANAT.search(t):
            vaihtoehdot = [str(o) for o in (e.get("options") or [])]
            pois = next((o for o in vaihtoehdot if o.lower() in VALINTA_POIS), None)
            if pois is not None:
                ulos.append(("select", "select_option", {"entity_id": eid, "option": pois}))
    return ulos


def valitse_kaiuttimet(kaiuttimet, asetus, pois=()):
    """`kaiuttimet`: [{entity_id, tila}]. Asetus rajaa; tyhjä = kaikki tavoitettavat. `pois`: omistaja on ottanut hälytyksen pois."""
    tavoitettavat = [k["entity_id"] for k in kaiuttimet if k.get("tila") not in ("unavailable", "unknown", None) and k["entity_id"] not in pois]
    if asetus:
        return [e for e in asetus if e in tavoitettavat]
    return tavoitettavat


def valitse_puhe(tts_entiteetit, palvelut):
    """Puhepalvelu: ("speak", tts.moottori) uusi tapa, tai ("legacy", palvelu) vanha tts.*_say. None = ei puhetta."""
    tts = sorted(tts_entiteetit)
    for suosikki in ("cloud", "google", "piper", "picotts"):
        for e in tts:
            if suosikki in e:
                return ("speak", e)
    if tts:
        return ("speak", tts[0])
    for p in ("cloud_say", "google_translate_say", "google_say"):
        if p in palvelut:
            return ("legacy", p)
    return None
