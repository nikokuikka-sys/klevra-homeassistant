"""🚶 LIIKETUNNISTIMEN SIMULAATIO (korjausehdotus #278, 1.54.1).

Niko 16.12.2026: aamulle 6–8 asetettiin «Jätä päälle (ei sammuteta)», laitteet Ylä lippa ja Työtaso (Keittiö), mutta
valot sammuivat silti liiketunnistimen takia. «Voisitko ajaa simulaation liiketunnistimille jotta ne toimivat oikein
halutulla tavalla jokaisessa skenaariossa.»

Ketju on sama kuin kodissa:
  1. `liike_rungot()` = Klevra Homen `KotiLiikeAsetus.rungot()` (ios/LaskuPosti/Natiivi/LiikeAsetus.swift) Pythonina,
     muunnettuna palvelimen `ajastus.js` → `paketti()` -muotoon (laite_id → id, kyky → palvelu).
  2. Lisäosan OIKEA `_automaatio_yaml` tekee paketista HA-automaation, ja `suojaa_pida_paalla` lisää ikkunasuojat
     (sama kuin `_kirjoita_automaatiot` kirjoittaa automations.yaml:iin).
  3. `Koti` simuloi Home Assistantin semantiikkaa sekunnin tarkkuudella:
     - state-laukaisin `to`/`from` ja `for`-kesto (tilan on pysyttävä, muutos peruu)
     - ehdot arvioidaan VAIN laukaisuhetkellä (myös `restart`: hylätty laukaisu ei katkaise käynnissä olevaa ajoa)
     - `delay`, `if`/`not`-askel arvioidaan ajohetkellä
     - `mode: single` hylkää uuden laukaisun ajon aikana, `restart` aloittaa alusta
     - aurinkoehto «laskun jälkeen tai ennen nousua» = pimeä.

🔴 Jos `rungot()` muuttuu Swiftissä, `liike_rungot()` päivitetään samaan muotoon (klevra-homen test/liike-pida-paalla.mjs
   vahtii Swiftin puolen avainkohdat).
"""
import copy

from test_silta import hallinta

A = "binary_sensor.shelly_blu_motion_c3d9"      # kuvan tunnistin (Keittiö)
B = "binary_sensor.keittio_liike_2"             # saman huoneen toinen tunnistin
C = "binary_sensor.eteinen_liike"
YLA = "light.yla_lippa"
TYO = "light.tyotaso"
KATTO = "light.keittio_katto"
ETEINEN = "light.eteinen"
KEITTION_VALOT = [YLA, TYO, KATTO]
HIMMENNETTAVAT = {YLA, KATTO, ETEINEN}


def sek(k):
    """«HH:MM» tai «HH:MM:SS» → sekunnit vuorokauden alusta."""
    o = [int(x) for x in k.split(":")]
    return o[0] * 3600 + o[1] * 60 + (o[2] if len(o) > 2 else 0)


# ══ 1. Klevra Homen rungot() ════════════════════════════════════════════════════════════════════════════════════

def liike_rungot(anturi, valitut=(), odotus_min=3, vain_pimealla=False, yotila=False, yo_tapa="himmea", yo_kirkkaus=20,
                 kirkkaus=100, yo_alku="23:00", yo_loppu="06:00", lasnaolo=False, lasnaolo_min=10, huoneen_valot=(),
                 aamu=False, aamu_alku="06:00", aamu_loppu="08:00", aamu_laitteet=(), aamu_pimea=True, aamu_jata=True):
    """LiikeAsetus.swift `rungot()` rivi riviltä. Palauttaa sovelluksen rungot (laite_id, kyky)."""
    valitut, aamu_laitteet = list(valitut), list(aamu_laitteet)
    pimea = [{"laji": "aurinko", "jalkeen": "lasku", "ennen": "nousu"}] if vain_pimealla else []
    himmea = yotila and yo_tapa == "himmea"

    def paalle(taso):
        return [{"laite_id": i, "kyky": "kirkkaus", "arvo": taso} if taso is not None and i in HIMMENNETTAVAT
                else {"laite_id": i, "kyky": "onoff", "arvo": True} for i in valitut]

    pois = [{"laite_id": i, "kyky": "onoff", "arvo": False} for i in valitut]
    odota = {"laji": "odota", "sekuntia": odotus_min * 60}
    tallenne = {"liike": True, "anturi": anturi}
    normaali_ehdot = list(pimea)
    if yotila:
        normaali_ehdot.append({"laji": "aika", "jalkeen": yo_loppu, "ennen": yo_alku})
    aamu_kaytossa = aamu and bool(aamu_laitteet)
    ulkopuolella = [{"laji": "aika", "jalkeen": aamu_loppu, "ennen": aamu_alku}] if aamu_kaytossa else []
    normaali_ehdot += ulkopuolella
    pid = anturi.split(".", 1)[1][:30]
    tulos = []
    if valitut:
        tulos.append({"tunnus": "lv" + pid, "nimi": "Liike · " + anturi, "laukaisimet": [{"laji": "tila", "laite_id": anturi, "mihin": "on"}],
                      "ehdot": normaali_ehdot, "toiminnot": paalle(kirkkaus if himmea else None) + [odota] + pois,
                      "uudelleen": "alusta", "asetukset": tallenne})
    sammutettavat = sorted(set(list(huoneen_valot) + valitut))
    if lasnaolo and sammutettavat:
        kesto = min(lasnaolo_min, 30) * 60
        tulos.append({"tunnus": "lp" + pid, "nimi": "Läsnäolo · " + anturi,
                      "laukaisimet": [{"laji": "tila", "laite_id": anturi, "mihin": "off", "kesto_s": kesto}]
                      + [{"laji": "tila", "laite_id": i, "mihin": "on", "kesto_s": kesto} for i in sammutettavat[:4]],
                      "ehdot": [{"laji": "tila", "laite_id": anturi, "on": "off"}] + (ulkopuolella if aamu_jata else []),
                      "toiminnot": [{"laite_id": i, "kyky": "onoff", "arvo": False} for i in sammutettavat],
                      "uudelleen": "alusta", "asetukset": tallenne})
    if himmea and valitut:
        tulos.append({"tunnus": "ly" + pid, "nimi": "Liike · " + anturi + " (yö)", "laukaisimet": [{"laji": "tila", "laite_id": anturi, "mihin": "on"}],
                      "ehdot": pimea + [{"laji": "aika", "jalkeen": yo_alku, "ennen": yo_loppu}] + ulkopuolella,
                      "toiminnot": paalle(yo_kirkkaus) + [odota] + pois, "uudelleen": "alusta", "asetukset": tallenne})
    if aamu_kaytossa:
        on = [{"laite_id": i, "kyky": "onoff", "arvo": True} for i in aamu_laitteet]
        off = [{"laite_id": i, "kyky": "onoff", "arvo": False} for i in aamu_laitteet]
        ehdot = ([{"laji": "aurinko", "jalkeen": "lasku", "ennen": "nousu"}] if aamu_pimea else []) \
            + [{"laji": "aika", "jalkeen": aamu_alku, "ennen": aamu_loppu}]
        pituus = (sek(aamu_loppu) - sek(aamu_alku)) % 86400 or 86400
        runko = {"tunnus": "la" + pid, "nimi": "Liike · " + anturi + " (aikaväli)", "laukaisimet": [{"laji": "tila", "laite_id": anturi, "mihin": "on"}],
                 "ehdot": ehdot, "toiminnot": on + [{"laji": "odota", "sekuntia": min(pituus, 360 * 60)}] if aamu_jata else on + [odota] + off,
                 "uudelleen": "ei" if aamu_jata else "alusta", "asetukset": tallenne}
        if aamu_jata:
            runko["pida_paalla"] = True     # 🌅 #278: ikkuna lisäosalle
        tulos.append(runko)
    return tulos


def paketiksi(runko):
    """Palvelimen `ajastus.js` → `paketti()`: laite_id → id, kyky → HA-palvelu. `uudelleen` vain odottavalle."""
    def toiminto(t):
        if t.get("laji") == "odota":
            return {"laji": "odota", "sekuntia": t["sekuntia"]}
        d = t["laite_id"].split(".")[0]
        if t["kyky"] == "kirkkaus":
            return {"entity_id": t["laite_id"], "palvelu": "light.turn_on", "data": {"brightness_pct": t["arvo"]}}
        return {"entity_id": t["laite_id"], "palvelu": f"{d}.turn_{'on' if t['arvo'] else 'off'}", "data": {}}

    def laukaisin(l):
        u = {"laji": "tila", "id": l["laite_id"], "mihin": l["mihin"]}
        if l.get("kesto_s") and 0 < l["kesto_s"] <= 1800:
            u["kesto_s"] = l["kesto_s"]
        return u

    def ehto(e):
        if e["laji"] == "tila":
            return {"laji": "tila", "id": e["laite_id"], "on": e["on"]}
        return dict(e)

    toiminnot = [toiminto(t) for t in runko["toiminnot"]]
    p = {"tunnus": runko["tunnus"], "nimi": runko["nimi"], "laukaisimet": [laukaisin(l) for l in runko["laukaisimet"]],
         "toiminnot": toiminnot, "asetukset": runko.get("asetukset")}
    if runko["ehdot"]:
        p["ehdot"] = [ehto(e) for e in runko["ehdot"]]
    if runko.get("uudelleen") == "alusta" and any(t.get("laji") == "odota" for t in toiminnot):
        p["uudelleen"] = "alusta"
    if runko.get("pida_paalla") is True:
        p["pida_paalla"] = True
    return p


def automaatiot(*rungot, suojaa=True, muut=()):
    """Rungot → lisäosan automations.yaml-rivit (kuten `_automaatio_kirjoita` + `_kirjoita_automaatiot`)."""
    h = hallinta.Hallinta(None)
    rivit = list(muut) + [h._automaatio_yaml(paketiksi(r)) for rr in rungot for r in rr]
    return hallinta.suojaa_pida_paalla(rivit) if suojaa else rivit


# ══ 2. Home Assistantin semantiikka ═════════════════════════════════════════════════════════════════════════════

class Koti:
    def __init__(self, rivit, alku="05:00", nousu="09:00", lasku="15:30"):
        self.t = sek(alku)
        self.nousu, self.lasku = sek(nousu), sek(lasku)
        self.tila = {}
        self.loki = []
        self.autot = [{"rivi": copy.deepcopy(r), "ajo": None, "odottaa": {}} for r in rivit]

    # ── ehdot ──
    def ehto(self, c):
        k = c.get("condition")
        if k == "time":
            n = self.t % 86400
            a = sek(c["after"]) if c.get("after") else None
            b = sek(c["before"]) if c.get("before") else None
            if a is not None and b is not None and a > b:
                return n >= a or n < b
            return (a is None or n >= a) and (b is None or n < b)
        if k == "sun":
            n = self.t % 86400
            if c.get("after") == "sunset" and c.get("before") == "sunrise":
                return n >= self.lasku or n < self.nousu
            raise AssertionError("simulaatio ei tunne aurinkoehtoa %r" % c)
        if k == "state":
            return self.tila.get(c["entity_id"], "off") == c["state"]
        if k == "not":
            return not any(self.ehto(x) for x in c["conditions"])
        raise AssertionError("simulaatio ei tunne ehtoa %r" % c)

    # ── tilat ja laukaisimet ──
    def aseta(self, e, uusi, kuka):
        vanha = self.tila.get(e, "off")
        if vanha == uusi:
            return
        self.tila[e] = uusi
        self.loki.append((self.t, e, uusi, kuka))
        for au in self.autot:
            for i, l in enumerate(au["rivi"]["trigger"]):
                if l.get("platform") != "state" or l.get("entity_id") != e:
                    continue
                osuu = l.get("to", uusi) == uusi and l.get("from", vanha) == vanha
                if not osuu:
                    au["odottaa"].pop(i, None)          # `for`: muutos pois kohdetilasta peruu
                    continue
                if l.get("for"):
                    au["odottaa"][i] = self.t + _kesto(l["for"])
                else:
                    self.laukaise(au)

    def laukaise(self, au):
        r = au["rivi"]
        if not all(self.ehto(c) for c in r.get("condition") or []):
            return                                       # ehdot vain laukaisuhetkellä; hylätty ei koske käynnissä olevaan
        if au["ajo"] is not None:
            if r.get("mode", "single") == "single":
                return
            au["ajo"] = None                             # restart
        au["ajo"] = {"askeleet": list(r["action"]), "herää": self.t}
        self.aja(au)

    def aja(self, au):
        ajo = au["ajo"]
        while ajo is not None and ajo["askeleet"] and ajo["herää"] <= self.t:
            a = ajo["askeleet"].pop(0)
            if "delay" in a:
                ajo["herää"] = self.t + _kesto(a["delay"])
            elif "if" in a:
                if all(self.ehto(c) for c in a["if"]):
                    ajo["askeleet"][0:0] = list(a["then"])
            elif "service" in a:
                d, p = a["service"].split(".")
                e = a["target"]["entity_id"]
                for x in (e if isinstance(e, list) else [e]):
                    self.aseta(x, "on" if p == "turn_on" else "off", au["rivi"]["id"])
            else:
                raise AssertionError("simulaatio ei tunne askelta %r" % a)
            ajo = au["ajo"]
        # 🔴 Viimeisenä askeleena oleva odotus pitää ajon käynnissä (`single` hylkää laukaisut sen loppuun asti).
        if ajo is not None and not ajo["askeleet"] and ajo["herää"] <= self.t:
            au["ajo"] = None

    def kulje(self, kello):
        nyt, k = self.t % 86400, sek(kello)
        if 0 < nyt - k < 3600:
            return                                       # hetki jo ohi (sama minuutti kuin edellinen tapahtuma)
        loppu = self.t - nyt + (k if k >= nyt else k + 86400)
        while self.t < loppu:
            self.t += 1
            for au in self.autot:
                for i, hetki in list(au["odottaa"].items()):
                    if au["odottaa"].get(i) == hetki and hetki <= self.t:
                        del au["odottaa"][i]
                        self.laukaise(au)
                if au["ajo"] is not None:
                    self.aja(au)

    def liike(self, anturi, kello, kesto_s=60):
        """Liike klo `kello`: tunnistin «on» `kesto_s` sekuntia, sitten «off»."""
        self.kulje(kello)
        self.aseta(anturi, "on", "liike")
        self.kulje(_plus(kello, kesto_s))
        self.aseta(anturi, "off", "liike")

    def kasin(self, e, tila, kello):
        self.kulje(kello)
        self.aseta(e, tila, "käsin")

    def sammutukset(self, e, alku="00:00", loppu="23:59"):
        return [(t, k) for t, x, s, k in self.loki if x == e and s == "off" and sek(alku) <= t % 86400 <= sek(loppu)]


def _kesto(x):
    """HA:n kesto: sanakirja, «HH:MM:SS» tai sekunnit."""
    if isinstance(x, dict):
        return x.get("hours", 0) * 3600 + x.get("minutes", 0) * 60 + x.get("seconds", 0)
    if isinstance(x, str):
        return sek(x)
    return int(x)


def _plus(kello, s):
    t = sek(kello) + s
    return "%02d:%02d:%02d" % (t // 3600 % 24, t % 3600 // 60, t % 60)


# Kuvan 603-1 asetukset: ei tavallisia laitteita, aikaväli 6–8, «Vain hämärällä» pois, «Jätä päälle» päällä.
KUVA = dict(aamu=True, aamu_alku="06:00", aamu_loppu="08:00", aamu_laitteet=[YLA, TYO], aamu_pimea=False, aamu_jata=True)


# ══ 3. Skenaariot ═══════════════════════════════════════════════════════════════════════════════════════════════

def test_kuvan_asetukset_yksin_eivat_sammuta_koskaan():
    """Löydös 0: kuvan asetuksilla tunnistin A ei voi itse sammuttaa (ei tavallisia laitteita, ei läsnäoloa)."""
    for suojaa in (False, True):
        k = Koti(automaatiot(liike_rungot(A, **KUVA), suojaa=suojaa))
        k.liike(A, "06:30")
        k.liike(A, "07:10")
        k.kulje("09:30")
        assert k.tila[YLA] == "on" and k.tila[TYO] == "on"
        assert k.sammutukset(YLA) == [] and k.sammutukset(TYO) == []


def test_361_kuvan_614_asetus_ei_sammuta():
    """#361 (kuva 614-1): sytytettäviä 0, sammutus 3 min, 6–8 «Jätä päälle» Ylä lippa + Työtaso, läsnäolo POIS.
    Rungoissa ei ole yhtään sammutusta, eikä liike koko vuorokauden aikana sammuta. Sammuttaja oli muu (Kotona/Poissa
    tai toinen automaatio): historia näyttää sen nyt nimeltä (test_kotipoissa_konteksti.py)."""
    asetus = dict(KUVA, valitut=[], odotus_min=3, lasnaolo=False)
    rungot = liike_rungot(A, **asetus)
    assert not any(t.get("arvo") is False for r in rungot for t in r.get("toiminnot", []) if isinstance(t, dict))
    k = Koti(automaatiot(rungot))
    for kello in ("05:50", "06:01", "06:30", "07:58", "08:05", "12:00", "22:00"):
        k.liike(A, kello)
    k.kulje("23:59")
    assert k.sammutukset(YLA) == [] and k.sammutukset(TYO) == []


def test_ennen_korjausta_toisen_tunnistimen_lasnaolo_sammutti_ikkunan_valot():
    """Löydös 1 (todennäköisin syy): saman huoneen toinen tunnistin B, läsnäolo 10 min → keittiön valot pois klo 6.40 (valo päällä 10 min)."""
    b = liike_rungot(B, lasnaolo=True, lasnaolo_min=10, huoneen_valot=KEITTION_VALOT)
    k = Koti(automaatiot(liike_rungot(A, **KUVA), b, suojaa=False))
    k.liike(A, "06:30")
    k.liike(B, "06:30")
    k.kulje("07:00")
    assert k.tila[YLA] == "off" and k.sammutukset(YLA, "06:00", "08:00") == [(sek("06:40:00"), "klevra_lp" + B.split(".")[1])]


def test_korjattu_toisen_tunnistimen_lasnaolo_ei_sammuta_ikkunan_aikana():
    b = liike_rungot(B, lasnaolo=True, lasnaolo_min=10, huoneen_valot=KEITTION_VALOT)
    k = Koti(automaatiot(liike_rungot(A, **KUVA), b))
    k.kasin(KATTO, "on", "06:20")
    k.liike(A, "06:30")
    k.liike(B, "06:30")
    k.kulje("07:59")
    assert k.tila[YLA] == "on" and k.tila[TYO] == "on"
    assert k.sammutukset(YLA, "06:00", "07:59") == [] and k.sammutukset(TYO, "06:00", "07:59") == []
    assert k.tila[KATTO] == "off"                       # muu keittiön valo sammuu läsnäolosta kuten ennen
    # Ikkunan jälkeen läsnäolo toimii taas: liike ja 10 min hiljaisuus → pois.
    k.liike(B, "08:30")
    k.kulje("08:45")
    assert k.tila[YLA] == "off" and k.tila[TYO] == "off"


def test_korjattu_toisen_tunnistimen_normaali_ohjaus_ei_sammuta_ikkunan_aikana():
    b = liike_rungot(B, valitut=[YLA, KATTO], odotus_min=3)
    for suojaa, odotus in ((False, "off"), (True, "on")):
        k = Koti(automaatiot(liike_rungot(A, **KUVA), b, suojaa=suojaa))
        k.liike(A, "06:30")
        k.liike(B, "06:40")
        k.kulje("06:50")
        assert k.tila[YLA] == odotus, suojaa
        assert k.tila[KATTO] == "off"                   # ikkunaan kuulumaton valo sammuu aina
    k.liike(B, "09:00")
    k.kulje("09:10")
    assert k.tila[YLA] == "off"                         # ikkunan ulkopuolella normaali sammuttaa


def test_odotus_joka_loppuu_ikkunan_sisalla():
    """Löydös 2: oma normaali ohjaus laukeaa 5.58 (ennen ikkunaa), odottaa 3 min ja sammuttaisi 6.01 ikkunan sisällä."""
    a = liike_rungot(A, valitut=[YLA], odotus_min=3, **KUVA)
    vanha = Koti(automaatiot(a, suojaa=False))
    vanha.liike(A, "05:58")
    vanha.liike(A, "06:00:30")                          # aikavälin automaatio laukeaa (single), valo jo päällä
    vanha.kulje("06:30")
    assert vanha.tila[YLA] == "off" and vanha.sammutukset(YLA) == [(sek("06:01:00"), "klevra_lv" + A.split(".")[1])]
    # Ja koska aikavälin automaatio odottaa `single`-tilassa, uusi liike ei sytytä uudelleen ennen klo 8:aa.
    vanha.liike(A, "06:40")
    vanha.kulje("07:00")
    assert vanha.tila[YLA] == "off"

    k = Koti(automaatiot(a))
    k.liike(A, "05:58")
    k.liike(A, "06:00:30")
    k.kulje("07:59")
    assert k.tila[YLA] == "on" and k.sammutukset(YLA) == []
    assert k.tila[TYO] == "on"


def test_liike_ikkunan_ulkopuolella_toimii_kuten_ennen():
    a = liike_rungot(A, valitut=[YLA, KATTO], odotus_min=3, **KUVA)
    k = Koti(automaatiot(a))
    k.liike(A, "09:00")
    k.kulje("09:02")
    assert k.tila[YLA] == "on" and k.tila.get(TYO, "off") == "off"   # ikkunan laite ei syty ikkunan ulkopuolella
    k.liike(A, "09:02:30")                              # restart: uusi liike aloittaa odotuksen alusta
    k.kulje("09:05")
    assert k.tila[YLA] == "on"
    k.kulje("09:07")
    assert k.tila[YLA] == "off" and k.tila[KATTO] == "off"
    # Ennen ikkunaa: valo syttyy ja sammuu, kun odotus loppuu ennen klo 6:ta.
    k2 = Koti(automaatiot(a))
    k2.liike(A, "05:40")
    k2.kulje("05:50")
    assert k2.tila[YLA] == "off"


def test_kasin_sammutus_on_sallittu_eika_liike_sytyta_uudelleen():
    b = liike_rungot(B, lasnaolo=True, lasnaolo_min=10, huoneen_valot=KEITTION_VALOT)
    k = Koti(automaatiot(liike_rungot(A, **KUVA), b))
    k.liike(A, "06:15")
    k.kasin(TYO, "off", "07:00")
    k.liike(A, "07:10")
    k.kulje("07:30")
    assert k.tila[TYO] == "off" and k.tila[YLA] == "on"
    # Käsin uudelleen päälle: läsnäolon «valo päällä 10 min» laukeaa, mutta ikkunan aikana ei sammuteta.
    k.kasin(TYO, "on", "07:35")
    k.kulje("07:59")
    assert k.tila[TYO] == "on"


def test_yotila_himmea_sammuu_yolla_mutta_ei_ikkunan_sisalla():
    a = liike_rungot(A, valitut=[YLA, ETEINEN], odotus_min=3, yotila=True, yo_alku="23:00", yo_loppu="06:00", **KUVA)
    k = Koti(automaatiot(a), alku="05:00")
    k.liike(A, "05:30")
    k.kulje("05:40")
    assert k.tila[YLA] == "off" and k.tila[ETEINEN] == "off"     # yön ohjaus toimii normaalisti
    k.liike(A, "05:58")
    k.kulje("06:10")
    assert k.tila[YLA] == "on"                                   # yön odotus loppui 6.01: ikkunan laite jää päälle
    assert k.tila[ETEINEN] == "off"                              # muu laite sammuu


def test_pimea_ehto_aikavalilla():
    hamara = dict(KUVA, aamu_pimea=True)
    valoisa = Koti(automaatiot(liike_rungot(A, **hamara)), nousu="05:30")
    valoisa.liike(A, "06:30")
    valoisa.kulje("06:40")
    assert valoisa.tila.get(YLA, "off") == "off"                 # aurinko noussut: ei syty
    pimea = Koti(automaatiot(liike_rungot(A, **hamara)), nousu="09:00")
    pimea.liike(A, "06:30")
    pimea.kulje("07:59")
    assert pimea.tila[YLA] == "on"


def test_ilman_jata_paalle_ei_ikkunaa_ja_sammuu_odotuksen_jalkeen():
    a = liike_rungot(A, **dict(KUVA, aamu_jata=False))
    rivit = automaatiot(a)
    assert hallinta.pida_paalla_ikkunat(rivit) == {}
    k = Koti(rivit)
    k.liike(A, "06:30")
    k.kulje("06:40")
    assert k.tila[YLA] == "off"


def test_klevran_muu_ajastus_ja_kayttajan_oma_automaatio_saavat_sammuttaa():
    """Vain liikeautomaatiot suojataan: «Lähden kotoa» -ajastus ja käyttäjän oma HA-automaatio sammuttavat ikkunassakin."""
    h = hallinta.Hallinta(None)
    ajastus = h._automaatio_yaml({"tunnus": "a123", "nimi": "Valot pois 7.00",
                                  "laukaisimet": [{"laji": "kello", "kello": "07:00"}],
                                  "toiminnot": [{"entity_id": YLA, "palvelu": "light.turn_off", "data": {}}]})
    oma = {"id": "1700000000", "alias": "Oma", "mode": "single", "trigger": [{"platform": "time", "at": "07:30:00"}],
           "condition": [], "action": [{"service": "light.turn_off", "target": {"entity_id": TYO}, "data": {}}]}
    rivit = automaatiot(liike_rungot(A, **KUVA), muut=[ajastus, oma])
    assert rivit[0] == ajastus and rivit[1] == oma
    # Ajastuksen kellolaukaisinta simulaatio ei aja; askeleet ovat ennallaan, mikä riittää.
    assert rivit[0]["action"] == ajastus["action"]


def test_suojaus_on_idempotentti_ja_purkautuu_kun_ikkuna_poistuu():
    b = liike_rungot(B, valitut=[YLA, KATTO], lasnaolo=True, huoneen_valot=KEITTION_VALOT)
    rivit = automaatiot(liike_rungot(A, **KUVA), b)
    assert hallinta.suojaa_pida_paalla(rivit) == rivit
    suojatut = [a for r in rivit for a in r["action"] if a.get("alias") == hallinta.PIDA_PAALLA_ALIAS]
    assert {a["then"][0]["target"]["entity_id"] for a in suojatut} == {YLA, TYO}
    ilman = hallinta.suojaa_pida_paalla([r for r in rivit if not r["id"].startswith("klevra_la")])
    assert not [a for r in ilman for a in r["action"] if a.get("alias") == hallinta.PIDA_PAALLA_ALIAS]


def test_ikkuna_ylittaa_keskiyon():
    a = liike_rungot(A, valitut=[YLA], **dict(KUVA, aamu_alku="23:30", aamu_loppu="01:00"))
    k = Koti(automaatiot(a), alku="23:20")
    k.liike(A, "23:28")                                          # normaali laukeaa ennen ikkunaa
    k.kulje("23:59")
    assert k.tila[YLA] == "on"                                   # 23.31 sammutus estetty


def test_pida_paalla_vaatii_aikavalin_eika_saa_sammuttaa_itse():
    h = hallinta.Hallinta(None)
    pohja = {"tunnus": "laX", "nimi": "x", "laukaisimet": [{"laji": "tila", "id": A, "mihin": "on"}],
             "toiminnot": [{"entity_id": YLA, "palvelu": "light.turn_on", "data": {}}], "pida_paalla": True}
    for p, syy in ((pohja, "pida_paalla_ilman_aikavalia"),
                   ({**pohja, "ehdot": [{"laji": "aika", "jalkeen": "06:00", "ennen": "08:00"}],
                     "toiminnot": pohja["toiminnot"] + [{"entity_id": TYO, "palvelu": "light.turn_off", "data": {}}]},
                    "pida_paalla_sammuttaa_itse")):
        try:
            h._automaatio_yaml(p)
            assert False, syy
        except hallinta.Hylatty as e:
            assert str(e) == syy
    ok = h._automaatio_yaml({**pohja, "ehdot": [{"laji": "aika", "jalkeen": "06:00", "ennen": "08:00"}]})
    assert ok["variables"] == {"klevra_pida_paalla": {"alku": "06:00:00", "loppu": "08:00:00", "entiteetit": [YLA]}}


def test_selite_kertoo_suojan():
    from test_automaatioselite import S
    b = liike_rungot(B, lasnaolo=True, huoneen_valot=[YLA])
    rivi = [r for r in automaatiot(liike_rungot(A, **KUVA), b) if r["id"].startswith("klevra_lp")][0]
    assert S.toiminto(rivi["action"][0], {YLA: "Ylä lippa"}.get) == "Sammuta Ylä lippa (ei «Jätä päälle» -aikana 06:00–08:00)"


def test_kirjoitus_tiedostoon_suojaa(tmp_path):
    """`_kirjoita_automaatiot` on ainoa kirjoituspolku (kirjoitus, poisto, roskakorista palautus): suojaus ajetaan siinä."""
    import types

    import yaml
    hass = types.SimpleNamespace(config=types.SimpleNamespace(path=lambda n: str(tmp_path / n)))
    h = hallinta.Hallinta(hass)
    b = liike_rungot(B, lasnaolo=True, huoneen_valot=[YLA])
    h._kirjoita_automaatiot(automaatiot(liike_rungot(A, **KUVA), b, suojaa=False))
    luettu = yaml.safe_load((tmp_path / "automations.yaml").read_text(encoding="utf-8"))
    lp = [r for r in luettu if r["id"].startswith("klevra_lp")][0]
    assert lp["action"][0]["alias"] == hallinta.PIDA_PAALLA_ALIAS
    # Ikkunan poisto (aikavälin rivi pois) purkaa suojan seuraavassa kirjoituksessa.
    h._kirjoita_automaatiot([r for r in luettu if not r["id"].startswith("klevra_la")])
    luettu = yaml.safe_load((tmp_path / "automations.yaml").read_text(encoding="utf-8"))
    assert luettu[0]["action"] == [{"service": "light.turn_off", "target": {"entity_id": YLA}, "data": {}, "continue_on_error": True}]


def test_vanha_liikevalopohja_ilman_asetuksia_suojataan():
    """Automaatiot-listan vanha liikevalopohja (`pliikevalo…`) ei kanna lomakkeen asetuksia: tunnistus etuliitteestä."""
    h = hallinta.Hallinta(None)
    pohja = h._automaatio_yaml({"tunnus": "pliikevalo" + B.split(".")[1], "nimi": "Liikevalo",
                                "laukaisimet": [{"laji": "tila", "id": B, "mihin": "on"}],
                                "toiminnot": [{"entity_id": YLA, "palvelu": "light.turn_on", "data": {}},
                                              {"laji": "odota", "sekuntia": 180},
                                              {"entity_id": YLA, "palvelu": "light.turn_off", "data": {}}],
                                "uudelleen": "alusta"})
    k = Koti(automaatiot(liike_rungot(A, **KUVA), muut=[pohja]))
    k.liike(A, "06:30")
    k.liike(B, "06:40")
    k.kulje("07:00")
    assert k.tila[YLA] == "on"
