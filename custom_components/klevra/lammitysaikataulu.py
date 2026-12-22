"""Lämmityksen aikataulu kotona, säännöt ilman Home Assistantia (1.55.0, HALLINTA_VERSIO 33, Niko 16.12.2026).

Klevra Home -palvelin hakee Aulasta (Varttivahti) suunnitelman ja lähettää sen tänne (`lammitys_aikataulu`). Lisäosa ajaa
aikataulua paikallisesti, joten lämmitys jatkuu myös, kun palvelin tai verkko on poissa — mutta VAIN `voimassa_asti`-hetkeen asti.
Sen jälkeen (tai kun aikataulu poistetaan) laite palautetaan tilaan, jossa se oli ennen ensimmäistä komentoa.
Sopimus: klevra-home `docs/suunnitelmat/LAMMITYS-OHJAUS.md` (erä B).

Periaatteet:
  · 🔴 `voimassa_asti` enintään 36 h (kaikki julkaistut hintatunnit kerralla, Niko 22.12.2026; tämä leikkaa, ettei vanha tai virheellinen aikataulu jää ajoon).
  · 🔴 Väärä kello: jos kello on siirtynyt yli 5 min taaksepäin viimeksi nähdystä hetkestä (laite ilman RTC:tä ennen NTP:tä), ei komentoja eikä poistoa.
    Jos kello pysyy jäljessä 30 min yhtäjaksoisesti (monotoninen kello), nykyinen aika hyväksytään: muuten hetken EDELLÄ ollut kello
    jättäisi rivin odottamaan tulevaisuutta ja laitteen viimeiseen tavoitteeseen. Väärällä ajalla tallennetut ajastimet rajataan samalla.
  · 🔴 Vanheneminen tai poisto, kun laite ei ole (vielä) saatavilla: palautus yritetään uudelleen, kunnes laite vastaa (enintään 7 vrk).
  · 🔴 Käyttövesi ja puuttuvat hinnat: kun aikataulu vanhenee ja palvelin antoi perustason (`perus_c`, 50–60 °C), vesi asetetaan perustasolle eikä
    laitteen omaan aiempaan asetukseen, joka voi olla alle 50 °C (legionella) tai yli 60 °C (palovamma). Alkuperäinen tila säilyy tallessa ja
    palautetaan vasta poistossa (käyttäjä lopettaa ohjauksen). Käsin-muutos perustasolla: tauko, eikä mitään palauteta.
  · 🔴 Vain `climate.*` ja `water_heater.*`; entiteetin pitää olla olemassa. Tavoite laitteen min/max-rajojen sisällä.
  · 🔴 Uusi aikataulu pienemmällä versiolla hylätään (`vanhentunut_versio`); sama tai suurempi korvaa.
  · 🔴 Palautus talteen otettuun tilaan (hvac_mode, temperature, preset_mode) vanhenemisessa ja poistossa. Talteen otto vain kerran
    (ensimmäisen komennon alla), jotta uusi aikataulu ei ylikirjoita alkuperäistä tilaa oman komentonsa tilalla.
  · Lokiin vain entiteetti, tila ja tavoite. Tunnisteita ei koskaan.
  · Tilat: lammitys | valmius | pois (piiri, `climate`) ja kayttovesi | pois (käyttövesi, `water_heater`; Aulan `vicare_kv`).
    `kayttovesi` water_heaterille = aseta käyttöveden tavoite; `climate`-entiteetille se ohitetaan (virhe kayttovesi_ei_climatelle).
Lisälasku kulutuksen mukaan (klevra-home docs/suunnitelmat/kulutuksen-huomiointi-1222.md, Home 1 22.12.2026), vain kun palvelin antaa `lisalasku`:
  · Jakso on `kallis` ja laitteen teho on yli kynnyksen 10 min → tavoite −0,5 °C, seuraava porras aikaisintaan 30 min päästä, enintään `max_c` (≤ 1,5 °C).
  · 🔴 Ei koskaan alle käyttäjän alarajan (`alaraja_c`), käyttövesi ei alle 50 °C. Puuttuva teholukema ei ole kulutusta eikä nolla: ei uutta porrasta.
  · Palautus suunnitelman tavoitteeseen, kun kallis jakso päättyy. Käsin-muutos keskeyttää tämänkin.
Käsin-ohitus (1.80.0, HALLINTA_VERSIO 59, Niko 17.12.2026: «käsin tehty muutos keskeyttää pörssiohjauksen 2 tunniksi, minkä jälkeen ohjaus jatkuu»):
  · 🔴 Jos laite on ensin noudattanut komentoa ja sen jälkeen poikkeaa siitä (tavoite yli ±0,3 °C tai lämmitystila pois/muu), kun komennosta on
    kulunut `ARMAHDUS_S` sekuntia, muutos tulkitaan käsin tehdyksi (laite, joka ei noudata komentoa lainkaan, ei laukaise taukoa). Aikataulu TAUOLLE `TAUKO_S` (2 h): ei komentoja, ja käsin asetettu tila jää voimaan.
  · 🔴 Käsin asetettua tilaa EI palauteta (talteen otettu tila hylätään): käyttäjän valinta on uusi lähtötila. Tauon päätyttyä aikataulu jatkuu
    (nykyisen jakson komento), ja alkuperäiseksi tilaksi otetaan silloinen tila.
  · Uusi aikataulu (versio) ei lopeta taukoa. Tauko näkyy `lammitys_aikataulu_tila`-vastauksessa (`tauko_asti`, `tauko_syy`).
  · Tuntematon tai poissa oleva tila (unavailable/unknown) ei ole käsin-muutos.
Säännöt palauttavat toimet; HA-kerros (lammitysaikataulu_ha.py) tekee ne:
  ("hvac", entity, mode) · ("lampo", entity, °C) · ("preset", entity, nimi) · ("wh_tila", entity, tila) · ("wh_lampo", entity, °C)
"""
from datetime import datetime, timezone
import re

DOMAINIT = ("climate", "water_heater")
TILAT = ("lammitys", "valmius", "pois", "kayttovesi")
MAX_JAKSOJA = 48
MAX_KESTO_S = 36 * 3600
KELLO_VARA_S = 300          # näin paljon kello saa siirtyä taaksepäin ennen kuin sitä pidetään vääränä
KELLO_TOIPUMINEN_S = 30 * 60
PALAUTUS_ODOTUS_S = 7 * 24 * 3600
TAUKO_S = 2 * 3600          # käsin-ohitus: ohjaus keskeytyy 2 h (Niko 17.12.2026)
ARMAHDUS_S = 120            # komennon jälkeen laitteelle annetaan tämän verran aikaa päivittyä, ennen kuin poikkeama tulkitaan käsin-muutokseksi
KAYTTOVESI_C = (50.0, 60.0)  # Homen käyttöveden rajat (sama kuin klevra-home lammitysOhjaus.js KAYTTOVESI)
LISA_PORRAS_C = 0.5
LISA_MAX_C = 1.5
LISA_VIIVE_S = 600          # tehon pitää ylittää kynnys yhtäjaksoisesti näin kauan
LISA_VALI_S = 1800          # portaiden väli (kompressori ei saa pätkiä)
KYNNYS_W = (10.0, 10000.0)
TOLERANSSI_C = 0.3          # tavoitteen poikkeama, jonka alle ei reagoida (laitteen pyöristys)
LAMMIN_TILAT = ("heat", "auto", "heat_cool")
TEHO = re.compile(r"^sensor\.[a-z0-9_]{1,80}$")
KH = re.compile(r"^[A-Za-z0-9_-]{1,80}$")
ENTITY = re.compile(r"^(climate|water_heater)\.[a-z0-9_]{1,80}$")


class LammitysVirhe(Exception):
    """Hylätty pyyntö. Viesti on syy-koodi (entiteetti_ei_kelpaa, vanhentunut_versio, …)."""


def iso(ts):
    return None if ts is None else datetime.fromtimestamp(float(ts), tz=timezone.utc).isoformat()


def lue_aika(x):
    """ISO-merkkijono → epoch-sekunnit. Aikavyöhykkeetön tulkitaan UTC:ksi."""
    if not isinstance(x, str) or not x or len(x) > 40:
        raise LammitysVirhe("aika_ei_kelpaa")
    try:
        d = datetime.fromisoformat(x.replace("Z", "+00:00"))
    except ValueError:
        raise LammitysVirhe("aika_ei_kelpaa") from None
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return d.timestamp()


def _luku(x):
    if isinstance(x, bool) or not isinstance(x, (int, float)) or x != x or abs(x) > 1000:
        raise LammitysVirhe("tavoite_ei_kelpaa")
    return float(x)


class LammitysAikataulut:
    """Aikataulut entiteeteittäin + talteen otetut tilat. `data` on aiemmin `talteen()`-metodilla tallennettu sanakirja."""

    def __init__(self, data=None):
        self.a = {}
        self._jaljessa = {}   # entiteetti → (monotoninen, kellonaika) jäljessä olon alussa; vain muistissa, joten käynnistys aloittaa odotuksen alusta
        for eid, r in ((data or {}).get("aikataulut") or {}).items():
            try:
                self.a[eid] = {
                    "kh": str(r["kh"]), "versio": int(r["versio"]), "voimassa_asti": float(r["voimassa_asti"]),
                    "jaksot": [{"alku": float(j["alku"]), "tila": j["tila"], "tavoite": j.get("tavoite"), "kallis": j.get("kallis") is True} for j in r["jaksot"]],
                    "talteen": r.get("talteen"), "ajettu": r.get("ajettu"), "virhe": r.get("virhe"),
                    "odotettu": r.get("odotettu"), "tauko_asti": r.get("tauko_asti"), "tauko_syy": r.get("tauko_syy"),
                    "nahty": r.get("nahty"), "poistettu": bool(r.get("poistettu")),
                    "perus_c": r.get("perus_c"), "perustasolla": bool(r.get("perustasolla")),
                    "teho_entity": r.get("teho_entity"), "lisalasku": r.get("lisalasku"), "lisa": r.get("lisa"),
                }
            except (KeyError, TypeError, ValueError):
                continue   # korruptoitunutta riviä ei ajeta

    def talteen(self):
        return {"aikataulut": self.a}

    # ── Pyynnöt ────────────────────────────────────────────────────────

    def aseta(self, entity_id, kh, versio, voimassa_asti, jaksot, laite, nyt, perus_c=None, teho_entity=None, lisalasku=None):
        """Tallenna aikataulu. `laite` = {domain, tila, temperature, min_temp, max_temp, hvac_modes, preset_modes} tai None (ei löydy).
        `perus_c` (vain käyttövesi): taso, jolle vesi jää, kun aikataulu vanhenee. Palauttaa {"voimassa_asti": epoch (leikattu)}."""
        if not isinstance(entity_id, str) or not ENTITY.match(entity_id):
            raise LammitysVirhe("entiteetti_ei_kelpaa")
        if laite is None:
            raise LammitysVirhe("entiteettia_ei_loydy")
        if not isinstance(kh, str) or not KH.match(kh):
            raise LammitysVirhe("kh_ei_kelpaa")
        if isinstance(versio, bool) or not isinstance(versio, int) or versio < 0:
            raise LammitysVirhe("versio_ei_kelpaa")
        vanha = self.a.get(entity_id)
        if vanha is not None and versio < vanha["versio"] and not vanha.get("poistettu") and nyt < vanha["voimassa_asti"]:
            raise LammitysVirhe("vanhentunut_versio")
        asti = min(lue_aika(voimassa_asti), nyt + MAX_KESTO_S)   # 🔴 36 h katto
        if asti <= nyt:
            raise LammitysVirhe("voimassa_asti_mennyt")
        if not isinstance(jaksot, list) or not jaksot or len(jaksot) > MAX_JAKSOJA:
            raise LammitysVirhe("jaksot_ei_kelpaa")
        rajat = (laite.get("min_temp"), laite.get("max_temp"))
        puhdas, edellinen = [], None
        for j in jaksot:
            if not isinstance(j, dict) or j.get("tila") not in TILAT:
                raise LammitysVirhe("tila_ei_kelpaa")
            alku = lue_aika(j.get("alku"))
            if edellinen is not None and alku <= edellinen:
                raise LammitysVirhe("jaksot_ei_kelpaa")
            edellinen = alku
            tavoite = None
            if j.get("tavoite") is not None:
                tavoite = _luku(j["tavoite"])
                if (rajat[0] is not None and tavoite < rajat[0]) or (rajat[1] is not None and tavoite > rajat[1]):
                    raise LammitysVirhe("tavoite_rajan_ulkopuolella")
            puhdas.append({"alku": alku, "tila": j["tila"], "tavoite": tavoite, "kallis": j.get("kallis") is True})
        if perus_c is not None:
            perus_c = _luku(perus_c)
            if not entity_id.startswith("water_heater.") or not KAYTTOVESI_C[0] <= perus_c <= KAYTTOVESI_C[1]:
                raise LammitysVirhe("perus_ei_kelpaa")
            if (rajat[0] is not None and perus_c < rajat[0]) or (rajat[1] is not None and perus_c > rajat[1]):
                raise LammitysVirhe("tavoite_rajan_ulkopuolella")
        lisalasku = self._lisalasku(entity_id, teho_entity, lisalasku)
        self.a[entity_id] = {
            "kh": kh, "versio": versio, "voimassa_asti": asti, "jaksot": puhdas,
            "talteen": vanha["talteen"] if vanha else None,   # alkuperäinen tila säilyy aikataulun vaihdossa
            "ajettu": None, "virhe": None, "odotettu": None, "nahty": nyt, "poistettu": False,
            "perus_c": perus_c, "perustasolla": False,
            "teho_entity": teho_entity if lisalasku else None, "lisalasku": lisalasku,
            "lisa": vanha.get("lisa") if vanha and lisalasku else None,   # palvelin lähettää suunnitelman tunneittain uudelleen: portaat säilyvät
            **({"tauko_asti": vanha["tauko_asti"], "tauko_syy": vanha.get("tauko_syy")} if vanha and vanha.get("tauko_asti") else {}),   # tauko säilyy uuden version yli
        }
        return {"voimassa_asti": asti}

    @staticmethod
    def _lisalasku(entity_id, teho_entity, x):
        """Lisälaskun asetukset puhdistettuna tai None (ei käytössä)."""
        if x is None:
            return None
        if not isinstance(x, dict) or not isinstance(teho_entity, str) or not TEHO.match(teho_entity):
            raise LammitysVirhe("lisalasku_ei_kelpaa")
        kynnys, enint, ala = x.get("kynnys_w"), _luku(x.get("max_c")), _luku(x.get("alaraja_c"))
        if isinstance(kynnys, bool) or not isinstance(kynnys, (int, float)) or not KYNNYS_W[0] <= kynnys <= KYNNYS_W[1] or not 0 < enint <= LISA_MAX_C:
            raise LammitysVirhe("lisalasku_ei_kelpaa")
        return {"kynnys_w": kynnys, "max_c": enint, "alaraja_c": max(ala, KAYTTOVESI_C[0]) if entity_id.startswith("water_heater.") else ala}

    @staticmethod
    def _saatavilla(laite):
        return laite is not None and laite.get("tila") != "unavailable"

    def poista(self, entity_id=None, nyt=None, laite_fn=None):
        """Poista aikataulu (ilman entiteettiä kaikki). Palauttaa palautustoimet talteen otetuille laitteille.
        `laite_fn` annettuna: poissa olevan laitteen rivi jää vanhentuneena, ja `tick` palauttaa sen, kun laite vastaa."""
        if entity_id is not None and (not isinstance(entity_id, str) or not ENTITY.match(entity_id)):
            raise LammitysVirhe("entiteetti_ei_kelpaa")
        kohteet = [entity_id] if entity_id else list(self.a)
        toimet = []
        for eid in kohteet:
            r = self.a.get(eid)
            if r is not None and r.get("talteen") and laite_fn is not None and not self._saatavilla(laite_fn(eid)):
                r["voimassa_asti"], r["poistettu"] = nyt, True
                continue
            r = self.a.pop(eid, None)
            if r is not None and r.get("talteen"):
                toimet += self._palauta(eid, r["talteen"])
        return toimet

    # ── Ajo ────────────────────────────────────────────────────────────

    @staticmethod
    def _jakso(r, nyt):
        nykyinen = None
        for i, j in enumerate(r["jaksot"]):
            if j["alku"] <= nyt:
                nykyinen = i
        return nykyinen

    @staticmethod
    def _palauta(eid, t):
        toimet = []
        dom = eid.split(".")[0]
        if dom == "climate":
            if t.get("hvac_mode") not in (None, "unknown", "unavailable"):
                toimet.append(("hvac", eid, t["hvac_mode"]))
            if t.get("temperature") is not None:
                toimet.append(("lampo", eid, t["temperature"]))
            if t.get("preset_mode") not in (None, "none"):
                toimet.append(("preset", eid, t["preset_mode"]))
        else:
            if t.get("hvac_mode") not in (None, "unknown", "unavailable"):
                toimet.append(("wh_tila", eid, t["hvac_mode"]))
            if t.get("temperature") is not None:
                toimet.append(("wh_lampo", eid, t["temperature"]))
        return toimet

    @staticmethod
    def _komento(eid, j, laite):
        """Jakson toimet laitteelle. Virhe → ([], syy)."""
        dom = eid.split(".")[0]
        tila, tavoite = j["tila"], j["tavoite"]
        min_t = laite.get("min_temp")
        if dom == "climate":
            if tila == "kayttovesi":   # käyttövesi kuuluu water_heater-entiteetille; climatelle ei komentoa
                return [], "kayttovesi_ei_climatelle"
            modes = laite.get("hvac_modes") or []
            if tila == "lammitys":
                toimet = [("hvac", eid, "heat")] if "heat" in modes else ([("hvac", eid, "auto")] if "auto" in modes else [])
                if tavoite is not None:
                    toimet.append(("lampo", eid, tavoite))
                return (toimet, None) if toimet else ([], "lammitystilaa_ei_tueta")
            if tila == "valmius":
                if "eco" in (laite.get("preset_modes") or []):
                    return [("preset", eid, "eco")], None
                return ([("lampo", eid, tavoite if tavoite is not None else min_t)], None) if (tavoite is not None or min_t is not None) \
                    else ([], "valmiutta_ei_tueta")
            return ([("hvac", eid, "off")], None) if "off" in modes else ([], "pois_ei_tueta")
        ops = laite.get("hvac_modes") or []   # water_heater: operation_list
        if tila in ("lammitys", "kayttovesi"):   # kayttovesi: tavoite = käyttöveden lämpö (Aulan vicare_kv-rivi)
            return ([("wh_lampo", eid, tavoite)], None) if tavoite is not None else ([], "tavoite_puuttuu")
        if tila == "valmius":
            return ([("wh_lampo", eid, min_t)], None) if min_t is not None else ([], "valmiutta_ei_tueta")
        # pois: off, jos varaaja tukee sitä; muuten pienin sallittu tavoite
        if "off" in ops:
            return [("wh_tila", eid, "off")], None
        return ([("wh_lampo", eid, min_t)], None) if min_t is not None else ([], "pois_ei_tueta")

    @staticmethod
    def _poikkeaa(eid, odotettu, laite):
        """Poikkeaako laitteen tila siitä, mitä lisäosa itse komensi? True = poikkeaa, False = täsmää, None = tila tuntematon (ei päätöstä)."""
        tila = laite.get("tila")
        if tila in (None, "unavailable", "unknown"):
            return None
        dom = eid.split(".")[0]
        if dom == "climate" and odotettu.get("hvac_ok") and tila not in odotettu["hvac_ok"]:
            return True
        if odotettu.get("preset") and laite.get("preset_mode") != odotettu["preset"]:
            return True
        t, odot = laite.get("temperature"), odotettu.get("temperature")
        if odot is not None and isinstance(t, (int, float)) and not isinstance(t, bool) and abs(float(t) - float(odot)) > TOLERANSSI_C:
            return True
        return False

    @staticmethod
    def _odotettu(eid, j, toimet, nyt):
        """Mitä komennettiin: tarkistusta varten (vain tilat, jotka komento asetti)."""
        o = {"aika": nyt}
        for laji, _e, arvo in toimet:
            if laji == "hvac":
                o["hvac_ok"] = [arvo] if arvo == "off" else list(LAMMIN_TILAT)
            elif laji in ("lampo", "wh_lampo"):
                o["temperature"] = arvo
            elif laji == "preset":
                o["preset"] = arvo
        return o if len(o) > 1 else None

    def _kasin_muutos(self, eid, r, nyt, laite_fn):
        """Tarkista, onko käyttäjä muuttanut laitetta komennon jälkeen. True = tauko alkoi."""
        # 🔴 Käsin-muutos tunnistetaan vain, kun laite on ENSIN noudattanut komentoa (täsmäsi odotettuun) ja poikkeaa siitä vasta sen jälkeen.
        #    Laite, joka ei noudata komentoa lainkaan (komento epäonnistui, laite ei tottele), ei saa pysäyttää aikataulua «käsin-muutoksena».
        laite = laite_fn(eid)
        p = self._poikkeaa(eid, r["odotettu"], laite) if laite is not None and r.get("odotettu") else None
        if p is False:
            r["odotettu"]["vahvistettu"] = True
        elif p is True and r["odotettu"].get("vahvistettu") and nyt - r["odotettu"]["aika"] >= ARMAHDUS_S:
            r["tauko_asti"], r["tauko_syy"] = nyt + TAUKO_S, "kasin_muutos"
            r["talteen"], r["odotettu"], r["ajettu"], r["lisa"] = None, None, None, None   # käsin asetettua tilaa ei palauteta
            return True
        return False

    def _porras(self, eid, r, j, nyt, laite, teho):
        """Lisälaskun seuraava porras: toimet tai []. `teho` W tai None (ei tiedossa)."""
        a = r["lisalasku"]
        lisa = r["lisa"] = r.get("lisa") or {"c": 0.0, "yli_alku": None, "porras": None}
        if teho is None or teho <= a["kynnys_w"]:
            lisa["yli_alku"] = None
            return []
        if lisa["yli_alku"] is None:
            lisa["yli_alku"] = nyt
        if nyt - lisa["yli_alku"] < LISA_VIIVE_S or (lisa["porras"] is not None and nyt - lisa["porras"] < LISA_VALI_S):
            return []
        c = lisa["c"] + LISA_PORRAS_C
        if c > a["max_c"] or j["tavoite"] - c < max(a["alaraja_c"], laite.get("min_temp") if laite.get("min_temp") is not None else a["alaraja_c"]):
            return []
        lisa["c"], lisa["porras"] = c, nyt
        toimet = [("wh_lampo" if eid.startswith("water_heater.") else "lampo", eid, j["tavoite"] - c)]
        r["odotettu"] = {**(r.get("odotettu") or {}), "aika": nyt, "temperature": j["tavoite"] - c, "vahvistettu": False}   # oma lasku ei ole käsin-muutos
        return toimet

    def _kello_jaljessa(self, eid, r, nyt, mono):
        """Onko kello jäljessä viimeksi nähdystä? Toipuu, kun se on kulkenut tasaisesti KELLO_TOIPUMINEN_S."""
        if not r.get("nahty") or nyt >= r["nahty"] - KELLO_VARA_S:
            self._jaljessa.pop(eid, None)
            return False
        if mono is None:
            return True
        alku = self._jaljessa.get(eid)
        if alku is None or abs((nyt - alku[1]) - (mono - alku[0])) > KELLO_VARA_S:   # kello hyppäsi taas: odotus alusta
            alku = self._jaljessa[eid] = (mono, nyt)
        if mono - alku[0] < KELLO_TOIPUMINEN_S:
            return True
        del self._jaljessa[eid]
        # Väärällä (edellä olleella) kellolla tallennetut hetket eivät saa jäädä tulevaisuuteen
        if r.get("tauko_asti"):
            r["tauko_asti"] = min(r["tauko_asti"], nyt + TAUKO_S)
        if r.get("odotettu"):
            r["odotettu"]["aika"] = min(r["odotettu"]["aika"], nyt)
        if r.get("poistettu"):
            r["voimassa_asti"] = min(r["voimassa_asti"], nyt)
        if r.get("lisa"):
            r["lisa"]["yli_alku"] = None
            if r["lisa"]["porras"] is not None:
                r["lisa"]["porras"] = min(r["lisa"]["porras"], nyt)
        return False

    def tick(self, nyt, laite_fn, teho_fn=None, mono=None):
        """Aja aikataulut. `mono` = monotoninen kello (s). `laite_fn(entity_id)` → laitekuvaus tai None. Palauttaa toimet (ja päivittää talteen/ajettu/virhe/tauko)."""
        toimet = []
        for eid in list(self.a):
            r = self.a[eid]
            if self._kello_jaljessa(eid, r, nyt, mono):   # 🔴 kello jäljessä: ei päätöksiä väärällä ajalla
                continue
            r["nahty"] = nyt
            if r.get("perustasolla") and not r.get("poistettu"):   # aikataulu vanheni aiemmin: vain käsin-muutos seurataan, ei uusia komentoja
                if r.get("tauko_asti"):
                    if nyt >= r["tauko_asti"]:
                        del self.a[eid]
                else:
                    self._kasin_muutos(eid, r, nyt, laite_fn)
                continue
            if nyt >= r["voimassa_asti"]:        # 🔴 vanheni → palautus talteen otettuun tilaan, aikataulu pois (käsin-muutoksen jälkeen ei talteen otettua tilaa)
                if r.get("talteen") and not self._saatavilla(laite_fn(eid)) and nyt - r["voimassa_asti"] < PALAUTUS_ODOTUS_S:
                    continue
                if r.get("talteen") and not self._saatavilla(laite_fn(eid)):
                    del self.a[eid]
                    continue
                if r.get("talteen") and r.get("perus_c") is not None and not r.get("poistettu"):   # 🔴 hinnat loppuivat: perustaso, alkuperäinen tila jää talteen
                    uudet = [("wh_lampo", eid, r["perus_c"])]
                    r["perustasolla"], r["odotettu"] = True, self._odotettu(eid, None, uudet, nyt)
                    toimet += uudet
                    continue
                toimet += self._palauta(eid, r["talteen"]) if r.get("talteen") else []
                del self.a[eid]
                continue
            # 🔴 Käsin-ohitus: tauko jatkuu tai päättyy; muuten tarkista, onko käyttäjä muuttanut laitetta komennon jälkeen
            if r.get("tauko_asti"):
                if nyt < r["tauko_asti"]:
                    continue
                r["tauko_asti"], r["tauko_syy"], r["ajettu"] = None, None, None   # tauko päättyi: nykyisen jakson komento ajetaan taas
            elif r.get("odotettu"):
                if self._kasin_muutos(eid, r, nyt, laite_fn):
                    continue
            i = self._jakso(r, nyt)
            if i is None:
                continue
            j = r["jaksot"][i]
            lisattava = bool(r.get("lisalasku")) and j.get("kallis") and j["tavoite"] is not None and j["tila"] in ("lammitys", "kayttovesi")
            if not lisattava:
                r["lisa"] = None                  # kallis jakso päättyi: seuraava komento on suunnitelman oma tavoite
            if r.get("ajettu") == i:
                laite = laite_fn(eid) if lisattava and not r.get("virhe") else None
                if self._saatavilla(laite):
                    toimet += self._porras(eid, r, j, nyt, laite, teho_fn(r["teho_entity"]) if teho_fn else None)
                continue
            laite = laite_fn(eid)
            if laite is None:
                r["virhe"] = "entiteettia_ei_loydy"
                continue
            if r.get("talteen") is None:          # alkuperäinen tila talteen ennen ensimmäistä komentoa
                r["talteen"] = {"hvac_mode": laite.get("tila"), "temperature": laite.get("temperature"), "preset_mode": laite.get("preset_mode")}
            if (r.get("lisa") or {}).get("c"):    # peräkkäinen kallis jakso tai uusi suunnitelma: portaat jatkuvat, rajat pätevät uuteen tavoitteeseen
                j = {**j, "tavoite": min(j["tavoite"], max(j["tavoite"] - r["lisa"]["c"], r["lisalasku"]["alaraja_c"], laite.get("min_temp") or r["lisalasku"]["alaraja_c"]))}
            uudet, syy = self._komento(eid, j, laite)
            r["ajettu"] = i
            r["virhe"] = syy
            r["odotettu"] = self._odotettu(eid, j, uudet, nyt)
            toimet += uudet
        return toimet

    @staticmethod
    def _mitattu(laite):
        """Laitteen mitattu lämpö ja laitteen oma tavoite raportointiin (tarkastus «suunniteltu vs. toteutunut»). Puuttuva tai ei-numero → ei kenttää."""
        ulos = {}
        for avain, kentta in (("laite_c", "current_temperature"), ("laite_tavoite_c", "temperature")):
            v = (laite or {}).get(kentta)
            if isinstance(v, (int, float)) and not isinstance(v, bool) and v == v and -50 < v < 150:
                ulos[avain] = round(float(v), 1)
        return ulos

    def kuvaus(self, nyt, laite_fn=None):
        """`lammitys_aikataulu_tila`: aikataulut ja kullakin menossa oleva jakso. Ei tunnisteita.
        `laite_fn` annettuna mukaan tulevat laitteen mitattu lämpö (`laite_c`) ja laitteen tavoite (`laite_tavoite_c`): Klevra Home tallentaa ne tarkastukseen."""
        ulos = []
        for eid, r in self.a.items():
            if r.get("poistettu") or (r.get("perustasolla") and not r.get("tauko_asti")):   # aikataulu ei ole ajossa
                continue
            i = None if r.get("perustasolla") else self._jakso(r, nyt)
            j = r["jaksot"][i] if i is not None else None
            ulos.append({
                "entity_id": eid, "kh": r["kh"], "versio": r["versio"], "voimassa_asti": iso(r["voimassa_asti"]),
                "nyt": None if j is None else {"alku": iso(j["alku"]), "tila": j["tila"], "tavoite": j["tavoite"]},
                **({"viimeisin_virhe": r["virhe"]} if r.get("virhe") else {}),
                **({"lisalasku_c": r["lisa"]["c"]} if (r.get("lisa") or {}).get("c") else {}),
                **({"tauko_asti": iso(r["tauko_asti"]), "tauko_syy": r.get("tauko_syy") or "kasin_muutos"} if r.get("tauko_asti") and nyt < r["tauko_asti"] else {}),
                **(self._mitattu(laite_fn(eid)) if laite_fn is not None else {}),
            })
        return {"aikataulut": ulos}
