"""Klevran oma hälytin (1.24.0, Niko 14.12.2026). Puhdas moduuli ilman Home Assistantia (`tests/test_halytin.py`).

«oma hälytinjärjestelmä antureilla liiketunnistimilla ja pystyä lisäämään käyttäjiä ja määritellä käyttäjillä koodi
ja etusivulla voisi olla osio kotona poissa ja kuorisuoja ja voisin pystyä liittämään sireenin» — Niko hyväksyi
suunnitelman: tilat Kotona / Kuorisuoja / Poissa, käyttäjäkohtaiset koodit tiivisteenä, viiveet, sireeni ja ilmoitus.

🔴 Ei sertifioitu murtohälytin. Säännöt on kirjoitettu niin, että virhe johtaa varovaisuuteen:
  · koodi tallennetaan vain tiivisteenä (PBKDF2-SHA256, oma suola), ja vertailu on vakioaikainen
  · väärä koodi viidesti → purku ja muutokset lukossa 5 min (arvaus ei onnistu)
  · virittäminen vaatii vähintään yhden käyttäjän: muuten hälytintä ei voisi purkaa
  · käyttäjien ja asetusten muutos vaatii olemassa olevan koodin, kun käyttäjiä on
"""
import hashlib
import hmac
import os
import re

TILAT = ("kotona", "kuorisuoja", "poissa")
LAJIT = ("ovi", "ikkuna", "liike")
KUORI = ("ovi", "ikkuna")
OLETUKSET = {"poistumisviive_s": 30, "sisaantuloviive_s": 30, "sireeni_max_s": 180}
RAJAT = {"poistumisviive_s": (0, 300), "sisaantuloviive_s": (0, 300), "sireeni_max_s": (10, 900)}
KAYTTAJIA = 20
ANTUREITA = 60
LOKI = 200
YRITYKSET = 5
LUKKO_S = 300
KIERROKSET = 120_000
KOODI = re.compile(r"^\d{4,8}$")


class HalytinVirhe(ValueError):
    """Syykoodi sovellukselle. `tiedot` kertoo esim. auki olevat anturit."""

    def __init__(self, syy, tiedot=None):
        super().__init__(syy)
        self.tiedot = tiedot or {}


def tiiviste(koodi, suola_hex):
    return hashlib.pbkdf2_hmac("sha256", str(koodi).encode(), bytes.fromhex(suola_hex), KIERROKSET).hex()


def _id(nimi):
    t = str(nimi or "").strip().lower().replace("ä", "a").replace("ö", "o").replace("å", "a")
    return re.sub(r"[^a-z0-9]+", "_", t).strip("_")[:24]


class Halytin:
    def __init__(self, data=None):
        d = data if isinstance(data, dict) else {}
        self.asetukset = {**OLETUKSET, **{k: v for k, v in (d.get("asetukset") or {}).items() if k in OLETUKSET}}
        self.anturit = [a for a in (d.get("anturit") or []) if isinstance(a, dict) and a.get("entity") and a.get("laji") in LAJIT]
        self.sireeni = d.get("sireeni") or None
        self.kayttajat = {k: v for k, v in (d.get("kayttajat") or {}).items() if isinstance(v, dict) and v.get("tiiviste")}
        self.tila = d.get("tila") if d.get("tila") in TILAT else "kotona"
        self.vaihe = d.get("vaihe") if d.get("vaihe") in ("poistuminen", "sisaantulo", "halytys") else None
        self.vaihe_asti = d.get("vaihe_asti")
        self.laukaisija = d.get("laukaisija")
        self.ohitetut = list(d.get("ohitetut") or [])
        self.loki = list(d.get("loki") or [])[-LOKI:]
        self.yrityksia = int(d.get("yrityksia") or 0)
        self.lukittu_asti = d.get("lukittu_asti")

    def talteen(self):
        return {"asetukset": self.asetukset, "anturit": self.anturit, "sireeni": self.sireeni, "kayttajat": self.kayttajat,
                "tila": self.tila, "vaihe": self.vaihe, "vaihe_asti": self.vaihe_asti, "laukaisija": self.laukaisija,
                "ohitetut": self.ohitetut, "loki": self.loki, "yrityksia": self.yrityksia, "lukittu_asti": self.lukittu_asti}

    def _kirjaa(self, nyt, teko, kuka=None, tieto=None):
        self.loki.append({"aika": nyt, "teko": teko, **({"kuka": kuka} if kuka else {}), **({"tieto": tieto} if tieto else {})})
        self.loki = self.loki[-LOKI:]

    # ── Koodit ───────────────────────────────────────────────────────────────

    def tunnista(self, koodi, nyt):
        """Käyttäjän nimi koodista. Väärä koodi lasketaan; viidennen jälkeen lukko."""
        if self.lukittu_asti and nyt < self.lukittu_asti:
            raise HalytinVirhe("halytin_lukittu", {"lukittu_asti": self.lukittu_asti})
        k = str(koodi or "")
        if KOODI.match(k):
            for kid, u in self.kayttajat.items():
                if hmac.compare_digest(tiiviste(k, u["suola"]), u["tiiviste"]):
                    self.yrityksia, self.lukittu_asti = 0, None
                    return kid, u["nimi"]
        self.yrityksia += 1
        if self.yrityksia >= YRITYKSET:
            self.yrityksia, self.lukittu_asti = 0, nyt + LUKKO_S
            self._kirjaa(nyt, "lukittu", tieto="väärä koodi viidesti")
            raise HalytinVirhe("halytin_lukittu", {"lukittu_asti": self.lukittu_asti})
        raise HalytinVirhe("koodi_vaara")

    def _vaadi_hallinta(self, koodi, nyt):
        """Käyttäjien ja asetusten muutos: ensimmäinen käyttäjä ilman koodia, sen jälkeen olemassa olevalla koodilla."""
        if not self.kayttajat:
            return None
        return self.tunnista(koodi, nyt)[1]

    def lisaa_kayttaja(self, nimi, uusi_koodi, nyt, koodi=None, kid=None):
        kuka = self._vaadi_hallinta(koodi, nyt)
        n = str(nimi or "").strip()[:40]
        kid = _id(kid or n)
        if not n or not kid:
            raise HalytinVirhe("kayttajan_nimi_puuttuu")
        if not KOODI.match(str(uusi_koodi or "")):
            raise HalytinVirhe("koodi_ei_kelpaa")
        for toinen, u in self.kayttajat.items():
            if toinen != kid and hmac.compare_digest(tiiviste(str(uusi_koodi), u["suola"]), u["tiiviste"]):
                raise HalytinVirhe("koodi_varattu")
        if kid not in self.kayttajat and len(self.kayttajat) >= KAYTTAJIA:
            raise HalytinVirhe("liikaa_kayttajia")
        suola = os.urandom(16).hex()
        self.kayttajat[kid] = {"nimi": n, "suola": suola, "tiiviste": tiiviste(str(uusi_koodi), suola), "luotu": nyt}
        self._kirjaa(nyt, "kayttaja_tallennettu", kuka, n)
        return kid

    def poista_kayttaja(self, kid, nyt, koodi=None):
        kuka = self._vaadi_hallinta(koodi, nyt)
        if kid not in self.kayttajat:
            raise HalytinVirhe("kayttajaa_ei_loydy")
        if len(self.kayttajat) == 1 and self.tila != "kotona":
            raise HalytinVirhe("viimeinen_kayttaja_viritettyna")
        nimi = self.kayttajat.pop(kid)["nimi"]
        self._kirjaa(nyt, "kayttaja_poistettu", kuka, nimi)

    def aseta(self, nyt, koodi=None, anturit=None, sireeni=None, asetukset=None):
        kuka = self._vaadi_hallinta(koodi, nyt)
        if anturit is not None:
            uudet = []
            for a in anturit[:ANTUREITA]:
                e, laji = str((a or {}).get("entity") or ""), (a or {}).get("laji")
                if not e.startswith("binary_sensor.") or laji not in LAJIT:
                    raise HalytinVirhe("anturi_ei_kelpaa")
                # 🚶 1.29.0 [Niko 15.12.2026 «Hyväksyn»]: liiketunnistimelle saa sisääntuloviiveen (esim. eteinen), jotta
                # koodin ehtii syöttää paneeliin. Oletus edelleen: liike hälyttää heti, ovi viiveellä.
                uudet.append({"entity": e, "laji": laji, "viive": bool(a.get("viive", laji == "ovi"))})
            self.anturit = uudet
        if sireeni is not None:
            self.sireeni = str(sireeni) or None
        for k, v in (asetukset or {}).items():
            if k in RAJAT:
                try:
                    x = int(v)
                except (TypeError, ValueError):
                    raise HalytinVirhe("halytin_asetus_ei_kelpaa") from None
                if not RAJAT[k][0] <= x <= RAJAT[k][1]:
                    raise HalytinVirhe("halytin_asetus_ei_kelpaa")
                self.asetukset[k] = x
        self._kirjaa(nyt, "asetukset", kuka)

    # ── Viritys ja purku ─────────────────────────────────────────────────────

    def _valvotut(self, tila):
        if tila == "poissa":
            return [a for a in self.anturit if a["entity"] not in self.ohitetut]
        if tila == "kuorisuoja":
            return [a for a in self.anturit if a["laji"] in KUORI and a["entity"] not in self.ohitetut]
        return []

    def virita(self, tila, nyt, auki=(), koodi=None, ohita=False, kuka=None):
        """Kuorisuoja tai Poissa. Auki oleva anturi estää virityksen, ellei sitä ohiteta (ohitus purkuun asti)."""
        if tila not in ("kuorisuoja", "poissa"):
            raise HalytinVirhe("tila_ei_kelpaa")
        if not self.kayttajat:
            raise HalytinVirhe("ei_kayttajia")
        if not self.anturit:
            raise HalytinVirhe("ei_antureita")
        # 1.25.0: Kotona/Poissa-tila virittää ilman koodia omalla nimellään («Poissa-tila»).
        kuka = self.tunnista(koodi, nyt)[1] if koodi else (kuka or "sovellus")
        relevantit = {a["entity"] for a in self.anturit if tila == "poissa" or a["laji"] in KUORI}
        auki_nyt = sorted(set(auki) & relevantit)
        if auki_nyt and not ohita:
            raise HalytinVirhe("anturi_auki", {"auki": auki_nyt})
        self.ohitetut = auki_nyt
        self.tila, self.laukaisija = tila, None
        viive = self.asetukset["poistumisviive_s"]
        self.vaihe, self.vaihe_asti = ("poistuminen", nyt + viive) if viive > 0 else (None, None)
        self._kirjaa(nyt, "viritys_" + tila, kuka, ("ohitettu: " + ", ".join(auki_nyt)) if auki_nyt else None)
        return []

    def pura(self, koodi, nyt):
        kuka = self.tunnista(koodi, nyt)[1]
        oli_halytys = self.vaihe == "halytys"
        self.tila, self.vaihe, self.vaihe_asti, self.laukaisija, self.ohitetut = "kotona", None, None, None, []
        self._kirjaa(nyt, "purku", kuka)
        return [("sireeni", False)] if oli_halytys else []

    # ── Anturit ja aika ──────────────────────────────────────────────────────

    def _halytys(self, nyt, entity):
        self.vaihe, self.vaihe_asti, self.laukaisija = "halytys", nyt + self.asetukset["sireeni_max_s"], entity
        self._kirjaa(nyt, "halytys", tieto=entity)
        return [("sireeni", True), ("ilmoitus", entity)]

    def anturi(self, entity, laukesi, nyt):
        """Anturi laukesi (ovi auki / liike). Palauttaa toimet [('sireeni', bool), ('ilmoitus', entity)]."""
        if not laukesi or self.tila == "kotona" or self.vaihe in ("poistuminen", "halytys"):
            return []
        a = next((x for x in self._valvotut(self.tila) if x["entity"] == entity), None)
        if a is None:
            return []
        if self.vaihe == "sisaantulo":
            return []
        if a.get("viive") and self.asetukset["sisaantuloviive_s"] > 0:
            self.vaihe, self.vaihe_asti, self.laukaisija = "sisaantulo", nyt + self.asetukset["sisaantuloviive_s"], entity
            self._kirjaa(nyt, "sisaantulo", tieto=entity)
            return []
        return self._halytys(nyt, entity)

    def aika(self, nyt):
        """Viiveiden päättyminen. Kutsutaan sekunnin välein."""
        if not self.vaihe or not self.vaihe_asti or nyt < self.vaihe_asti:
            return []
        if self.vaihe == "poistuminen":
            self.vaihe, self.vaihe_asti = None, None
            self._kirjaa(nyt, "viritetty_" + self.tila)
            return []
        if self.vaihe == "sisaantulo":
            return self._halytys(nyt, self.laukaisija)
        if self.vaihe == "halytys":
            # Sireeni hiljenee enimmäisajan jälkeen; hälytin pysyy viritettynä ja voi laueta uudelleen.
            self.vaihe, self.vaihe_asti = None, None
            self._kirjaa(nyt, "sireeni_hiljeni")
            return [("sireeni", False)]
        return []

    def ha_tila(self):
        if self.vaihe == "halytys":
            return "triggered"
        if self.vaihe == "sisaantulo":
            return "pending"
        if self.vaihe == "poistuminen":
            return "arming"
        return {"kotona": "disarmed", "kuorisuoja": "armed_home", "poissa": "armed_away"}[self.tila]

    def kuvaus(self, nyt):
        """Sovellukselle. 🔴 Ei tiivisteitä eikä suoloja."""
        return {"tila": self.tila, "vaihe": self.vaihe, "vaihe_asti": self.vaihe_asti, "laukaisija": self.laukaisija,
                "ha_tila": self.ha_tila(), "ohitetut": self.ohitetut, "anturit": self.anturit, "sireeni": self.sireeni,
                "asetukset": self.asetukset, "kayttajat": [{"id": k, "nimi": v["nimi"]} for k, v in sorted(self.kayttajat.items())],
                "lukittu_asti": self.lukittu_asti if self.lukittu_asti and self.lukittu_asti > nyt else None,
                "loki": self.loki[-30:]}
