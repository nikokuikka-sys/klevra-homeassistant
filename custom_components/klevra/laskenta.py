"""Arvioidun tehon ja energian laskenta (1.16.0, Niko 14.12.2026).

«Jokaisella laitteella, jos siinä ei ole energiamittausta, voisi määritellä esimerkiksi valaisimen tehon,
jolloin se pystyisi laskemaan kulutuksen päälläoloajasta.»

Puhtaat funktiot ilman Home Assistantia, jotta ne voi testata (`tests/test_laskenta.py`).
"""

# 1.37.0 (Niko 15.12.2026 «television ja muut laitteet … käyntiajan mukaan»): televisio ja soitin myös tauolla ja puskuroidessa
# (ruutu päällä), imuri siivotessa ja palatessa, varaaja lämmitystiloissa. Valmiustila (standby, idle) ei ole päällä.
PAALLA_TILAT = frozenset({"on", "heat", "cool", "heat_cool", "auto", "dry", "fan_only", "playing", "open", "opening",
                          "paused", "buffering", "cleaning", "returning",
                          "eco", "electric", "performance", "high_demand", "heat_pump", "gas"})
TEHO_MAX_W = 20000.0


def kelpo_teho(arvo):
    """Käyttäjän antama teho wateissa: 0 < W ≤ 20 000, muuten None (rivi poistetaan)."""
    try:
        w = float(arvo)
    except (TypeError, ValueError):
        return None
    if w != w or w <= 0 or w > TEHO_MAX_W:  # NaN, nolla, negatiivinen tai mahdoton
        return None
    return round(w, 1)


# 🔌 1.63.0 (Niko 16.12.2026: «Elisa Viihteen osiossa voisi syöttää erikseen television ja Elisa Viihteen tehon»): laitteen
# päälläoloa seuraavat nimetyt lisäkuormat, esim. media_player.elisa_viihde → «Televisio» 155 W. Kullekin oma arvioanturi.
LIITETYT_MAX = 4
LIITETTY_NIMI_MAX = 40


def kelpo_liitetyt(arvo):
    """[{nimi, teho_w}] ≤ 4: nimi 1–40 merkkiä ilman ohjausmerkkejä, nimet yksilöllisiä, teho kuten `kelpo_teho`.
    Tyhjä lista on kelvollinen (poistaa liitetyt). Kelvoton syöte → None (virhe, ei hiljaista poistoa)."""
    if not isinstance(arvo, (list, tuple)) or len(arvo) > LIITETYT_MAX:
        return None
    ulos, nahty = [], set()
    for r in arvo:
        if not isinstance(r, dict):
            return None
        nimi = str(r.get("nimi") or "").strip()
        w = kelpo_teho(r.get("teho_w"))
        if not nimi or len(nimi) > LIITETTY_NIMI_MAX or any(ord(c) < 32 for c in nimi) or w is None:
            return None
        if nimi.lower() in nahty:
            return None
        nahty.add(nimi.lower())
        ulos.append({"nimi": nimi, "teho_w": w})
    return ulos


def liitetty_tunnus(nimi):
    """Anturin pysyvä tunnisteen osa nimestä: pienet kirjaimet, ä→a, ö→o, muut merkit alaviivaksi."""
    import re

    s = str(nimi).lower().replace("ä", "a").replace("ö", "o").replace("å", "a")
    return re.sub(r"[^a-z0-9]+", "_", s).strip("_")[:40] or "kuorma"


# 📺 Mediasoittimen «idle» = laite päällä, mutta mikään ei toista (Elisa Viihde valikossa, TV auki). Palvelin pitää sitä
# päällä-tilana (alykoti.js: vain off/standby ovat pois), joten arviokin laskee sen [korjausehdotus #406, Niko 16.12.2026:
# «miksi Elisa Viihteen kulutus ei näy»]. Muilla domaineilla idle ei ole päällä (esim. imuri telakassa).
MEDIA_PAALLA = frozenset({"idle"})


# 🧺 Kodinkone (pesukone, kuivausrumpu, astianpesukone) tila-anturin mukaan [korjausehdotus #475, Niko 16.12.2026: «arvioida
# kodinkoneiden kulutuksen keskiarvokulutuksella niiden käynnin pohjalta, jos ne eivät ilmoita energiaa»]. ConnectLifen
# «Daily energy» pysyy 0 kWh:ssa käynnin aikana, joten arvio lasketaan keskiteho × käyntiaika. Vain nämä tilat ovat käynnissä
# (kirjainkoko ei merkitse); valmis, tauko, odotus, ajastettu, pois ja tuntematon ovat 0 W: kulutusta ei keksitä.
KONE_KAYNNISSA = frozenset({"running", "run", "washing", "wash", "drying", "dry", "rinse", "rinsing", "spin", "spinning",
                            "in_progress", "inprogress", "käynnissä"})


def kone_kaynnissa(tila):
    """Onko kodinkoneen tila-anturin arvo käynnissä-tila (esim. ConnectLife «Running»)."""
    return str(tila or "").strip().lower() in KONE_KAYNNISSA


def onko_konetila(tila, attribuutit=None):
    """Kelpaako sensor-entiteetti kodinkoneen tilalähteeksi: tekstimuotoinen tila ilman yksikköä (ei mittaria)."""
    a = attribuutit or {}
    if a.get("unit_of_measurement") or a.get("device_class") in ("power", "energy", "temperature", "duration", "timestamp"):
        return False
    try:
        float(tila)
        return False
    except (TypeError, ValueError):
        return True


def arvioi_teho(tila, nimellis_w, kirkkaus=None, domain=None):
    """Hetkellinen teho: pois/ei tavoitettavissa = 0, päällä = nimellisteho, himmennetty valo kirkkauden suhteessa.

    🔴 Tuntematon tila (unavailable, unknown) on 0 W eikä nimellisteho: kulutusta ei keksitä laitteelle,
    josta ei tiedetä, onko se päällä.
    """
    w = kelpo_teho(nimellis_w)
    if domain == "sensor":
        paalla = kone_kaynnissa(tila)   # 🧺 kodinkoneen tila-anturi: vain käynnissä-tilat
    elif domain == "water_heater":
        paalla = False                  # ♨️ toimintatila (eco/electric) ei kerro, lämmittääkö vastus: varaajan arvio on Varaaja-tilakoneella
    else:
        paalla = str(tila) in PAALLA_TILAT or (domain == "media_player" and str(tila) in MEDIA_PAALLA)
    if w is None or not paalla:
        return 0.0
    if kirkkaus is not None:
        try:
            k = float(kirkkaus)
        except (TypeError, ValueError):
            k = None
        if k is not None and 0 <= k <= 255:
            return round(w * k / 255.0, 2)
    return w


def kertyma_kwh(teho_w, sekunnit):
    """Energia kWh tehosta ja ajasta. Negatiivinen tai yli vuorokauden väli (kello hyppäsi) = 0."""
    try:
        s = float(sekunnit)
        w = float(teho_w)
    except (TypeError, ValueError):
        return 0.0
    if s <= 0 or s > 86400 or w <= 0:
        return 0.0
    return w * s / 3_600_000.0


# ── 🧖 SAUNAN KIUAS LÄMPÖANTURIN MUKAAN (Niko 16.12.2026: «kiukaalle annetaan teho … kun saunan lämpö alkaa nousta, kiuas
# on päällä, kun lämpö kääntyy selvään laskuun, kiuas on sammunut»). Virtuaalinen energiamittari: teho × päälläoloaika.
# Tilat: pois → lämpenee (nousu) → ylläpito (lämpö tasainen, termostaatti naksuttelee) → pois (selvä lasku tai turvaraja).
KIUKAAT_MAX = 2
KIUAS_NIMI_MAX = 40
KIUAS_OLETUS = {
    "nousu_c": 1.0,        # °C …
    "nousu_min": 5.0,      # … minuutissa → lämpenee
    "lasku_c": 2.0,        # °C huipusta (pysyvästi LASKU_PYSYY_S) → sammunut
    "lasku_min": 10.0,     # tai näin monta minuuttia yhtäjaksoista laskua
    "yllapito_pros": 50.0,  # ylläpidossa kiuas päällä osan ajasta
    "yllapito_max_h": 3.0,  # turvaraja: ylläpito enintään
}
KIUAS_RAJAT = {"nousu_c": (0.2, 10.0), "nousu_min": (1.0, 30.0), "lasku_c": (0.5, 20.0), "lasku_min": (2.0, 60.0),
               "yllapito_pros": (0.0, 100.0), "yllapito_max_h": (0.5, 12.0)}
TASANNE_S = 5 * 60         # lämpenee → ylläpito, kun huippu ei ole noussut näin pitkään (≥ 0,5 °C)
LASKU_PYSYY_S = 3 * 60     # oven avaus: lyhyt pudotus palaa, kiuas ei sammu
IKKUNA_S = 30 * 60
KIUAS_ALUSTUS_C = 50.0     # uudelleenkäynnistys: löylyhuone vähintään tämän ja huipun tuntumassa → ylläpito (ei «pois»)
ALUSTUS_HISTORIA_S = 60 * 60


def kelpo_kiuas(arvo):
    """{nimi, teho_w, asetukset} → puhdas tai None (virhe). Asetukset oletuksista, rajoissa."""
    if not isinstance(arvo, dict):
        return None
    nimi = str(arvo.get("nimi") or "Kiuas").strip()
    w = kelpo_teho(arvo.get("teho_w"))
    if not nimi or len(nimi) > KIUAS_NIMI_MAX or any(ord(c) < 32 for c in nimi) or w is None:
        return None
    a = dict(KIUAS_OLETUS)
    for k, v in (arvo.get("asetukset") or {}).items():
        if k not in KIUAS_RAJAT:
            return None
        try:
            x = float(v)
        except (TypeError, ValueError):
            return None
        lo, hi = KIUAS_RAJAT[k]
        if x != x or x < lo or x > hi:
            return None
        a[k] = round(x, 2)
    return {"nimi": nimi, "teho_w": w, "asetukset": a}


class Kiuas:
    """Kiukaan tila lämpökäyrästä. Puhdas: `havainto(nyt, °C)` ja `kertyma(nyt)` (tests/test_kiuas.py).

    🔴 Siirtymä tunnistetaan aina myöhässä (lämpö ehtii nousta, tasaantua tai laskea), mutta kiuas siirtyi jo aiemmin.
    Siksi teho kirjataan taannehtivasti oikeaan hetkeen (`jaksot`) ja energia kertyy VIIVEELLÄ vain varmistuneelta
    ajalta. Energia-anturi on total_increasing eikä saa koskaan laskea, joten väärin laskettua ei voisi perua jälkikäteen."""

    def __init__(self, teho_w, aset=None, tila=None, nyt=None):
        self.w = kelpo_teho(teho_w) or 0.0
        self.a = dict(KIUAS_OLETUS, **(aset or {}))
        t = tila if isinstance(tila, dict) else {}
        self.tila = t.get("tila") if t.get("tila") in ("pois", "lampenee", "yllapito") else "pois"
        self.huippu = t.get("huippu")
        self.korkea_aika = t.get("korkea_aika")        # viimeksi lähellä huippua (sammumisen hetki)
        self.nousu_aika = t.get("nousu_aika")          # huippu nousi viimeksi (ylläpidon alku)
        self.yllapito_alkoi = t.get("yllapito_alkoi")
        self.naytteet = [list(x) for x in (t.get("naytteet") or []) if isinstance(x, (list, tuple)) and len(x) == 2]
        self.jaksot = [list(x) for x in (t.get("jaksot") or []) if isinstance(x, (list, tuple)) and len(x) == 2]
        self.laskettu = t.get("laskettu") if t.get("laskettu") is not None else nyt
        self.lasku_alkoi = None
        self.alle_alkoi = None

    @property
    def viive_s(self):
        return max(self.a["lasku_min"] * 60, TASANNE_S, LASKU_PYSYY_S + 5 * 60) + 120

    def talteen(self):
        return {"tila": self.tila, "huippu": self.huippu, "korkea_aika": self.korkea_aika, "nousu_aika": self.nousu_aika,
                "yllapito_alkoi": self.yllapito_alkoi, "naytteet": self.naytteet[-40:], "jaksot": self.jaksot[-20:],
                "laskettu": self.laskettu}

    def _teho(self, tila):
        if tila == "lampenee":
            return self.w
        if tila == "yllapito":
            return round(self.w * self.a["yllapito_pros"] / 100.0, 1)
        return 0.0

    def teho(self):
        """Arvioitu teho nyt (näyttöön; energia lasketaan jaksoista viiveellä)."""
        return self._teho(self.tila)

    def _siirry(self, tila, alkaen, nyt):
        """Uusi tila hetkestä `alkaen` (ei aiemmin kuin jo laskettu aika eikä myöhemmin kuin nyt)."""
        alkaen = min(nyt, max(alkaen if alkaen is not None else nyt, self.laskettu if self.laskettu is not None else alkaen))
        self.jaksot = [j for j in self.jaksot if j[0] < alkaen] + [[alkaen, self._teho(tila)]]
        self.tila = tila

    def havainto(self, nyt, lampo):
        try:
            lampo = float(lampo)
        except (TypeError, ValueError):
            return self.tila
        if self.laskettu is None:
            self.laskettu = nyt
        edellinen = self.naytteet[-1][1] if self.naytteet else None
        self.naytteet.append([nyt, lampo])
        self.naytteet = [x for x in self.naytteet if x[0] >= nyt - IKKUNA_S]
        a = self.a
        if self.tila == "pois":
            ikkuna = [x for x in self.naytteet if x[0] >= nyt - a["nousu_min"] * 60]
            # samanarvoisista viimeisin: nousu alkoi vasta tasaisen jakson lopussa (ei ikkunan alusta)
            alin = min(ikkuna, key=lambda x: (x[1], -x[0])) if ikkuna else None
            if alin is not None and lampo - alin[1] >= a["nousu_c"]:
                self._siirry("lampenee", alin[0], nyt)      # kiuas lähti päälle nousun alussa
                self.huippu, self.korkea_aika, self.nousu_aika = lampo, nyt, nyt
            return self.tila
        if self.huippu is None or lampo >= self.huippu + 0.5:
            self.huippu, self.nousu_aika = lampo, nyt
        elif lampo > self.huippu:
            self.huippu = lampo
        if lampo >= self.huippu - 0.5:
            self.korkea_aika = nyt
        if edellinen is not None and lampo < edellinen:
            self.lasku_alkoi = self.lasku_alkoi or nyt
        elif edellinen is not None and lampo > edellinen:
            self.lasku_alkoi = None
        self.alle_alkoi = (self.alle_alkoi or nyt) if self.huippu - lampo >= a["lasku_c"] else None
        if (self.alle_alkoi is not None and nyt - self.alle_alkoi >= LASKU_PYSYY_S) or \
                (self.lasku_alkoi is not None and nyt - self.lasku_alkoi >= a["lasku_min"] * 60):
            self._siirry("pois", self.korkea_aika, nyt)     # sammui, kun lämpö viimeksi oli huipussa
            self.huippu = self.korkea_aika = self.nousu_aika = self.yllapito_alkoi = None
            self.lasku_alkoi = self.alle_alkoi = None
            return self.tila
        if self.tila == "lampenee" and self.nousu_aika is not None and nyt - self.nousu_aika >= TASANNE_S:
            self._siirry("yllapito", self.nousu_aika, nyt)  # ylläpito alkoi, kun lämpö lakkasi nousemasta
            self.yllapito_alkoi = self.nousu_aika
        elif self.tila == "yllapito" and self.yllapito_alkoi is not None and nyt - self.yllapito_alkoi >= a["yllapito_max_h"] * 3600:
            self._siirry("pois", self.yllapito_alkoi + a["yllapito_max_h"] * 3600, nyt)
            self.huippu = self.korkea_aika = self.nousu_aika = self.yllapito_alkoi = None
        return self.tila

    def alusta(self, naytteet, nyt, raja_c=None):
        """Home Assistantin uudelleenkäynnistys (Home 1 16.12.2026: saunatila ei saa päättyä kesken saunan): lyhyt historia
        [(aika, °C)] minuutin välein tilakoneen läpi ILMAN energiaa. Jos kiuas jäi silti «pois», mutta löylyhuone on vähintään
        `raja_c` ja lähellä historian huippua, tila on ylläpito. Energia kertyy vasta hetkestä `nyt`."""
        raja_c = KIUAS_ALUSTUS_C if raja_c is None else raja_c
        rivit = []
        for t, c in naytteet or []:
            try:
                rivit.append((float(t), float(c)))
            except (TypeError, ValueError):
                continue
        rivit.sort()
        for t, c in rivit:
            self.havainto(t, c)
        if self.tila == "pois" and rivit:
            viim = rivit[-1][1]
            huippu = max(c for _, c in rivit)
            if viim >= raja_c and viim >= huippu - self.a["lasku_c"]:
                self.tila, self.huippu = "yllapito", max(huippu, viim)
                self.korkea_aika = self.nousu_aika = self.yllapito_alkoi = nyt
        w = self._teho(self.tila)
        self.jaksot = [[nyt, w]] if w else []
        self.laskettu = nyt
        self.alustettu = True
        return self.tila

    def kertyma(self, nyt, viive=True):
        """Energia (kWh) varmistuneelta ajalta edellisestä laskusta hetkeen nyt − viive. `viive=False` = kaikki (testit)."""
        if self.laskettu is None:
            self.laskettu = nyt
            return 0.0
        asti = nyt - (self.viive_s if viive else 0)
        if asti <= self.laskettu:
            return 0.0
        kwh, t = 0.0, self.laskettu
        rajat = sorted(self.jaksot) + [[asti, None]]
        w = 0.0
        for j in sorted(self.jaksot):
            if j[0] <= t:
                w = j[1]
        for alku, uusi_w in rajat:
            if alku <= t:
                continue
            loppu = min(alku, asti)
            kwh += w * (loppu - t) / 3_600_000.0
            t = loppu
            if uusi_w is None or t >= asti:
                break
            w = uusi_w
        self.laskettu = asti
        self.jaksot = [j for j in self.jaksot if j[0] >= asti] or ([[asti, w]] if w else [])
        if self.jaksot and self.jaksot[0][0] > asti:
            self.jaksot.insert(0, [asti, w])
        return kwh


# ── ♨️ LÄMMINVESIVARAAJAN LASKENNALLINEN KULUTUS (Niko 18.12.2026, HALLINTA 84, klevra-home docs/suunnitelmat/lvv-laskennallinen-1218.md).
# Varaaja (esim. midea_ac_lan, water_heater.*) kertoo vain tilan (on/off), nykyisen lämmön `current_temperature` ja tavoitteen
# `temperature`. Vastus on joko kokonaan päällä tai pois (havainto ~1 430 W), joten vastuksen tila päätellään lämpötilasta:
#   1. T tai Tt puuttuu (unavailable) → edellinen tila säilyy
#   2. tila off tai T ≥ Tt → pois
#   3. T ≤ Tt − H → päällä
#   4. muuten edellinen tila (käynnistyksessä ilman edellistä: pois)
# Teho P_nom päällä, muuten 0. Energia vasemmalla Riemannin summalla: edellinen teho × aika edellisestä arviosta (teho on porras,
# trapetsi levittäisi portaan väärin). ±1 °C:n heittely suodattuu hystereesillä, ei viivettä (viive siirtäisi aloitushetkiä).
VARAAJAT_MAX = 2
VARAAJA_NIMI_MAX = 40
VARAAJA_OLETUS = {"teho_w": 1430.0, "h_c": 5.0}
VARAAJA_RAJAT = {"teho_w": (500.0, 3000.0), "h_c": (1.0, 15.0)}
VARAAJA_PUUTTUU = ("unavailable", "unknown", "", None)
VARAAJA_VALI_MAX_S = 6 * 3600   # yksi arvioväli enintään 6 h (kello hyppää tai HA oli pitkään alhaalla: ei keksitä kulutusta)


def kelpo_varaaja(arvo):
    """{nimi, teho_w, h_c} → puhdas tai None (virhe). Puuttuva teho tai H = oletus, rajojen ulkopuolinen = virhe."""
    if not isinstance(arvo, dict):
        return None
    nimi = str(arvo.get("nimi") or "Lämminvesivaraaja").strip()
    if not nimi or len(nimi) > VARAAJA_NIMI_MAX or any(ord(c) < 32 for c in nimi):
        return None
    ulos = {"nimi": nimi}
    for k, oletus in VARAAJA_OLETUS.items():
        v = arvo.get(k)
        if v in (None, ""):
            ulos[k] = oletus
            continue
        if isinstance(v, bool):
            return None
        try:
            x = float(v)
        except (TypeError, ValueError):
            return None
        lo, hi = VARAAJA_RAJAT[k]
        if x != x or x < lo or x > hi:
            return None
        ulos[k] = round(x, 1)
    return ulos


def _luku(v):
    if v in VARAAJA_PUUTTUU or isinstance(v, bool):
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if x == x else None


class Varaaja:
    """Lämminvesivaraajan vastuksen tila lämpötilasta. Puhdas: `arvioi(nyt, tila, T, Tt)` palauttaa tähän asti kertyneen
    energian (kWh) ja päivittää tilan (tests/test_varaaja.py). `talteen()` / Varaaja(tila=…) säilyttää tilan uudelleenkäynnistyksen yli."""

    def __init__(self, teho_w=None, h_c=None, tila=None):
        self.w = float(teho_w if teho_w is not None else VARAAJA_OLETUS["teho_w"])
        self.h = float(h_c if h_c is not None else VARAAJA_OLETUS["h_c"])
        t = tila if isinstance(tila, dict) else {}
        self.paalla = t.get("paalla") if isinstance(t.get("paalla"), bool) else None   # None = ei edellistä (käynnistys)
        self.laskettu = _luku(t.get("laskettu"))

    def talteen(self):
        return {"paalla": self.paalla, "laskettu": self.laskettu}

    def teho(self):
        return self.w if self.paalla else 0.0

    def _paatos(self, tila, lampo, tavoite):
        if tila in VARAAJA_PUUTTUU:
            return self.paalla                      # 1. katko: edellinen tila säilyy
        if lampo is None or tavoite is None:
            return self.paalla                      # 1. lämpö tai tavoite puuttuu
        if str(tila).lower() == "off" or lampo >= tavoite:
            return False                            # 2.
        if lampo <= tavoite - self.h:
            return True                             # 3.
        return bool(self.paalla)                    # 4. välialue: edellinen, käynnistyksessä pois

    def arvioi(self, nyt, tila, lampo, tavoite):
        """Kerää energian edellisestä arviosta hetkeen `nyt` EDELLISELLÄ teholla (vasen summa) ja päivittää tilan."""
        kwh = 0.0
        if self.laskettu is not None and nyt > self.laskettu:
            vali = min(nyt - self.laskettu, VARAAJA_VALI_MAX_S)
            kwh = self.teho() * vali / 3_600_000.0
        if self.laskettu is None or nyt > self.laskettu:
            self.laskettu = nyt
        uusi = self._paatos(tila, _luku(lampo), _luku(tavoite))
        if uusi is not None:
            self.paalla = uusi
        return kwh
