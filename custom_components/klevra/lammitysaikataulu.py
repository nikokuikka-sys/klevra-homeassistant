"""Lämmityksen aikataulu kotona, säännöt ilman Home Assistantia (1.55.0, HALLINTA_VERSIO 33, Niko 16.12.2026).

Klevra Home -palvelin hakee Aulasta (Varttivahti) suunnitelman ja lähettää sen tänne (`lammitys_aikataulu`). Lisäosa ajaa
aikataulua paikallisesti, joten lämmitys jatkuu myös, kun palvelin tai verkko on poissa — mutta VAIN `voimassa_asti`-hetkeen asti.
Sen jälkeen (tai kun aikataulu poistetaan) laite palautetaan tilaan, jossa se oli ennen ensimmäistä komentoa.
Sopimus: klevra-home `docs/suunnitelmat/LAMMITYS-OHJAUS.md` (erä B).

Periaatteet:
  · 🔴 `voimassa_asti` enintään 6 h (palvelin leikkaa; tämä leikkaa uudelleen, ettei vanha tai virheellinen aikataulu jää ajoon).
  · 🔴 Vain `climate.*` ja `water_heater.*`; entiteetin pitää olla olemassa. Tavoite laitteen min/max-rajojen sisällä.
  · 🔴 Uusi aikataulu pienemmällä versiolla hylätään (`vanhentunut_versio`); sama tai suurempi korvaa.
  · 🔴 Palautus talteen otettuun tilaan (hvac_mode, temperature, preset_mode) vanhenemisessa ja poistossa. Talteen otto vain kerran
    (ensimmäisen komennon alla), jotta uusi aikataulu ei ylikirjoita alkuperäistä tilaa oman komentonsa tilalla.
  · Lokiin vain entiteetti, tila ja tavoite. Tunnisteita ei koskaan.
  · Tilat: lammitys | valmius | pois (piiri, `climate`) ja kayttovesi | pois (käyttövesi, `water_heater`; Aulan `vicare_kv`).
    `kayttovesi` water_heaterille = aseta käyttöveden tavoite; `climate`-entiteetille se ohitetaan (virhe kayttovesi_ei_climatelle).
Käsin-ohitus (1.80.0, HALLINTA_VERSIO 59, Niko 17.12.2026: «käsin tehty muutos keskeyttää pörssiohjauksen 2 tunniksi, minkä jälkeen ohjaus jatkuu»):
  · 🔴 Jos laite on ensin noudattanut komentoa ja sen jälkeen poikkeaa siitä (tavoite yli ±0,3 °C tai lämmitystila pois/muu), kun komennosta on
    kulunut `ARMAHDUS_S` sekuntia, muutos tulkitaan käsin tehdyksi (laite, joka ei noudata komentoa lainkaan, ei laukaise taukoa). Aikataulu TAUOLLE `TAUKO_S` (2 h): ei komentoja, ja käsin asetettu tila jää voimaan.
  · 🔴 Käsin asetettua tilaa EI palauteta (talteen otettu tila hylätään): käyttäjän valinta on uusi lähtötila. Tauon päätyttyä aikataulu jatkuu
    (nykyisen jakson komento), ja alkuperäiseksi tilaksi otetaan silloinen tila.
  · Uusi aikataulu (versio) ei lopeta taukoa. Tauko näkyy `lammitys_aikataulu_tila`-vastauksessa (`tauko_asti`, `tauko_syy`).
  · Tuntematon tai poissa oleva tila (unavailable/unknown) ei ole käsin-muutos.
Pito (30.12.2026): Poissa-tila laski lämmön, aikataulu tulkitsi sen käsin-muutokseksi ja nosti lämmön 2 h:n päästä tyhjässä kodissa.
  · 🔴 Kotona/Poissa ottaa termostaatin PITOON (`pida`), kun se laskee lämmön. Pidon aikana aikataulu ei lähetä yhtään komentoa: jakson vaihto, uusi
    versio, tauon päättyminen, vanheneminen ja poisto tallennetaan, mutta ei ajeta eikä palauteta (palautus nostaisi lämmön).
  · Pito on entiteetillä, vaikka aikataulua ei vielä olisi, ja säilyy uudelleenkäynnistyksen yli samassa tallenteessa.
  · 🔴 Käyttäjän oma muutos tunnistetaan yhä: vertailuarvo on pidon tavoite. Laite, joka on ensin noudattanut sitä ja poikkeaa siitä, on käsin
    muutettu: pito päättyy ja aikataulu on tauolla 2 h kuten ennen. Käyttäjän arvoa ei ylikirjoiteta.
  · Vapautus (`vapauta`, koti palasi tai esilämmitys): voimassa oleva aikataulu ajaa nykyisen jakson komennon kerran, ja Kotona/Poissa jättää oman
    palautuksensa tekemättä. Ilman aikataulua palautetaan ennen aikataulua talteen otettu tila, tai Kotona/Poissa palauttaa muistamansa lämmön.
  · 🔴 Vain `climate`: käyttövesi (`water_heater`) ei saa pitoa. Pidon tavoite on vähintään 5 °C ja laitteen omien rajojen sisällä.
  · Suljettu paikka omistaa lämmön (paikkatila.py): `tick(..., suljettu=True)` pitää jokaisen aikataulun samalla tavalla.
Säännöt palauttavat toimet; HA-kerros (lammitysaikataulu_ha.py) tekee ne:
  ("hvac", entity, mode) · ("lampo", entity, °C) · ("preset", entity, nimi) · ("wh_tila", entity, tila) · ("wh_lampo", entity, °C)
"""
from datetime import datetime, timezone
import re

DOMAINIT = ("climate", "water_heater")
TILAT = ("lammitys", "valmius", "pois", "kayttovesi")
MAX_JAKSOJA = 24
MAX_KESTO_S = 6 * 3600
TAUKO_S = 2 * 3600          # käsin-ohitus: ohjaus keskeytyy 2 h (Niko 17.12.2026)
ARMAHDUS_S = 120            # komennon jälkeen laitteelle annetaan tämän verran aikaa päivittyä, ennen kuin poikkeama tulkitaan käsin-muutokseksi
TOLERANSSI_C = 0.3          # tavoitteen poikkeama, jonka alle ei reagoida (laitteen pyöristys)
LAMMIN_TILAT = ("heat", "auto", "heat_cool")
PITO_ALARAJA_C = 5.0        # jäätymissuoja: pidon tavoite ei koskaan alle tämän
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
        for eid, r in ((data or {}).get("aikataulut") or {}).items():
            try:
                self.a[eid] = {
                    "kh": str(r["kh"]), "versio": int(r["versio"]), "voimassa_asti": float(r["voimassa_asti"]),
                    "jaksot": [{"alku": float(j["alku"]), "tila": j["tila"], "tavoite": j.get("tavoite")} for j in r["jaksot"]],
                    "talteen": r.get("talteen"), "ajettu": r.get("ajettu"), "virhe": r.get("virhe"),
                    "odotettu": r.get("odotettu"), "tauko_asti": r.get("tauko_asti"), "tauko_syy": r.get("tauko_syy"),
                    **({"vapautettu": True} if r.get("vapautettu") is True else {}),
                }
            except (KeyError, TypeError, ValueError):
                continue   # korruptoitunutta riviä ei ajeta
        # Pidot: entiteetti → {syy, tavoite, alkaen, aika, vahvistettu, talteen}. Rikkinäinen rivi jää pois (aikataulu jatkaa kuten ennen pitoa).
        self.pidot = {}
        pidot = (data or {}).get("pidot")
        for eid, p in (pidot if isinstance(pidot, dict) else {}).items():
            try:
                if ENTITY.match(eid) and eid.startswith("climate."):
                    self.pidot[eid] = {"syy": str(p["syy"]), "tavoite": _luku(p["tavoite"]), "alkaen": float(p["alkaen"]), "aika": float(p["aika"]),
                                       "vahvistettu": p.get("vahvistettu") is True, "talteen": p["talteen"] if isinstance(p.get("talteen"), dict) else None}
            except (KeyError, TypeError, ValueError, LammitysVirhe):
                continue

    def talteen(self):
        return {"aikataulut": self.a, "pidot": self.pidot}

    # ── Pito (Kotona/Poissa) ───────────────────────────────────────────

    def pida(self, entity_id, syy, tavoite, laite, nyt):
        """Termostaatti pitoon: aikataulu ei ohjaa sitä, kunnes `vapauta`. → pidettävä lämpö (rajattu) tai None, jos laite ei saa pitoa."""
        if not isinstance(entity_id, str) or not ENTITY.match(entity_id) or not entity_id.startswith("climate.") or laite is None:
            return None
        t = max(_luku(tavoite), PITO_ALARAJA_C)
        ala, yla = laite.get("min_temp"), laite.get("max_temp")
        if isinstance(yla, (int, float)) and not isinstance(yla, bool):
            t = min(t, float(yla))
        if isinstance(ala, (int, float)) and not isinstance(ala, bool):
            t = max(t, float(ala))
        vanha = self.pidot.get(entity_id) or {}
        self.pidot[entity_id] = {"syy": syy, "tavoite": t, "alkaen": vanha.get("alkaen", nyt), "aika": nyt, "vahvistettu": False, "talteen": vanha.get("talteen")}
        if entity_id in self.a:
            self.a[entity_id]["odotettu"] = None     # poikkeama aikataulun komennosta ei ole enää käsin-muutos
        return t

    def vapauta(self, entity_id, muistettu, laite, nyt):
        """Pito päättyy. → (toimet, hoidettu). `hoidettu` = aikataulu tai talteen otettu tila palauttaa lämmön: Kotona/Poissa ei lähetä omaa komentoaan.
        `muistettu` = lämpö ennen Poissa-tilaa (tai None). Voimassa oleva aikataulu ajaa nykyisen jaksonsa seuraavalla kierroksella."""
        p = self.pidot.pop(entity_id, None)
        r = self.a.get(entity_id)
        if r is not None and nyt < r["voimassa_asti"] and not (r.get("tauko_asti") and nyt < r["tauko_asti"]):
            if p is not None:
                r["ajettu"], r["odotettu"], r["vapautettu"] = None, None, True
                # 🔴 Alkuperäinen tila ei saa olla Poissa-lämpö: muuten aikataulun vanheneminen laskisi lämmön kotona olevalta.
                if r.get("talteen") is None:
                    r["talteen"] = p.get("talteen") or ({"hvac_mode": (laite or {}).get("tila"), "temperature": muistettu, "preset_mode": (laite or {}).get("preset_mode")}
                                                        if muistettu is not None else None)
            return [], True
        if r is None and p is not None and p.get("talteen"):      # aikataulu päättyi pidon aikana: tila ennen aikataulua takaisin
            return [x for x in self._palauta(entity_id, p["talteen"]) if laite is None or self._tarpeen(x, laite)], True
        return [], False

    def vapauta_syy(self, syy, laite_fn, nyt):
        """Kaikki tämän syyn pidot päättyvät (koti on Kotona, mutta pito jäi: termostaatilla ei ollut muistettavaa lämpöä). → toimet."""
        toimet = []
        for eid in [e for e, p in self.pidot.items() if p["syy"] == syy]:
            toimet += self.vapauta(eid, None, laite_fn(eid), nyt)[0]
        return toimet

    def _pitojen_kasin_muutokset(self, nyt, laite_fn):
        """Käyttäjän oma muutos pidon aikana: pito päättyy, aikataulu tauolle 2 h. Laite, joka ei koskaan noudattanut pitoa, ei laukaise tätä."""
        for eid in list(self.pidot):
            p, laite = self.pidot[eid], laite_fn(eid)
            t = (laite or {}).get("temperature")
            if laite is None or laite.get("tila") in (None, "unavailable", "unknown") or isinstance(t, bool) or not isinstance(t, (int, float)):
                continue
            if abs(float(t) - p["tavoite"]) <= TOLERANSSI_C:
                p["vahvistettu"] = True
            elif p["vahvistettu"] and nyt - p["aika"] >= ARMAHDUS_S:
                del self.pidot[eid]
                r = self.a.get(eid)
                if r is not None:
                    r["tauko_asti"], r["tauko_syy"] = nyt + TAUKO_S, "kasin_muutos"
                    r["talteen"], r["odotettu"], r["ajettu"] = None, None, None

    # ── Pyynnöt ────────────────────────────────────────────────────────

    def aseta(self, entity_id, kh, versio, voimassa_asti, jaksot, laite, nyt):
        """Tallenna aikataulu. `laite` = {domain, tila, temperature, min_temp, max_temp, hvac_modes, preset_modes} tai None (ei löydy).
        Palauttaa {"voimassa_asti": epoch (leikattu)}."""
        if not isinstance(entity_id, str) or not ENTITY.match(entity_id):
            raise LammitysVirhe("entiteetti_ei_kelpaa")
        if laite is None:
            raise LammitysVirhe("entiteettia_ei_loydy")
        if not isinstance(kh, str) or not KH.match(kh):
            raise LammitysVirhe("kh_ei_kelpaa")
        if isinstance(versio, bool) or not isinstance(versio, int) or versio < 0:
            raise LammitysVirhe("versio_ei_kelpaa")
        vanha = self.a.get(entity_id)
        if vanha is not None and versio < vanha["versio"]:
            raise LammitysVirhe("vanhentunut_versio")
        asti = min(lue_aika(voimassa_asti), nyt + MAX_KESTO_S)   # 🔴 6 h katto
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
            puhdas.append({"alku": alku, "tila": j["tila"], "tavoite": tavoite})
        tauko = {"tauko_asti": vanha["tauko_asti"], "tauko_syy": vanha.get("tauko_syy")} if vanha and vanha.get("tauko_asti") else {}   # tauko säilyy uuden version yli
        talteen = vanha["talteen"] if vanha else None   # alkuperäinen tila säilyy aikataulun vaihdossa
        # 🔴 Käsin tehty muutos edellisen kierroksen JÄLKEEN: uusi versio nollaa odotetun tilan ja komentaisi heti muutoksen päälle.
        #    Tarkistetaan siksi vanhaa komentoa vasten ennen korvaamista (sama sääntö kuin kierroksella).
        o = vanha.get("odotettu") if vanha else None
        if not tauko and o and o.get("vahvistettu") and nyt - o["aika"] >= ARMAHDUS_S and self._poikkeaa(entity_id, o, laite) is True:
            tauko, talteen = {"tauko_asti": nyt + TAUKO_S, "tauko_syy": "kasin_muutos"}, None
        self.a[entity_id] = {
            "kh": kh, "versio": versio, "voimassa_asti": asti, "jaksot": puhdas,
            "talteen": talteen,
            "ajettu": None, "virhe": None, "odotettu": None,
            **tauko,
        }
        return {"voimassa_asti": asti}

    def poista(self, entity_id=None, suljettu=False):
        """Poista aikataulu (ilman entiteettiä kaikki). Palauttaa palautustoimet talteen otetuille laitteille.
        🔴 Pidossa olevaa laitetta ei palauteta (se nostaisi lämmön tyhjässä kodissa): talteen otettu tila siirtyy pidolle."""
        if entity_id is not None and (not isinstance(entity_id, str) or not ENTITY.match(entity_id)):
            raise LammitysVirhe("entiteetti_ei_kelpaa")
        kohteet = [entity_id] if entity_id else list(self.a)
        toimet = []
        for eid in kohteet:
            r = self.a.pop(eid, None)
            if r is not None and r.get("talteen"):
                toimet += self._pois_pidossa(eid, r, suljettu)
        return toimet

    def _pois_pidossa(self, eid, r, suljettu):
        """Päättyvän aikataulun palautustoimet. Pidossa: ei toimia, ja alkuperäinen tila jää pidolle vapautusta varten."""
        p = self.pidot.get(eid)
        if p is not None and r.get("talteen") and not p.get("talteen"):
            p["talteen"] = r["talteen"]
        return [] if p is not None or suljettu or not r.get("talteen") else self._palauta(eid, r["talteen"])

    @staticmethod
    def _tarpeen(toimi, laite):
        """Onko komento tarpeen, vai onko laite jo siinä tilassa? (Vapautuksen jälkeen: ei turhia komentoja.)"""
        laji, _eid, arvo = toimi
        if laji == "lampo":
            t = laite.get("temperature")
            return not (isinstance(t, (int, float)) and not isinstance(t, bool) and abs(float(t) - float(arvo)) <= TOLERANSSI_C)
        if laji == "hvac":
            return laite.get("tila") != arvo and not (arvo != "off" and laite.get("tila") in LAMMIN_TILAT)
        if laji == "preset":
            return laite.get("preset_mode") != arvo
        return True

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

    def tick(self, nyt, laite_fn, suljettu=False):
        """Aja aikataulut. `laite_fn(entity_id)` → laitekuvaus tai None. Palauttaa toimet (ja päivittää talteen/ajettu/virhe/tauko).
        `suljettu` = suljettu paikka omistaa lämmön: jokainen aikataulu on pidossa."""
        toimet = []
        self._pitojen_kasin_muutokset(nyt, laite_fn)
        for eid in list(self.a):
            r = self.a[eid]
            pidossa = suljettu or eid in self.pidot
            if nyt >= r["voimassa_asti"]:        # 🔴 vanheni → palautus talteen otettuun tilaan, aikataulu pois (käsin-muutoksen jälkeen ei talteen otettua tilaa)
                toimet += self._pois_pidossa(eid, r, suljettu)
                del self.a[eid]
                continue
            if pidossa:                          # 🔴 Poissa tai suljettu paikka: ei komentoja eikä käsin-muutoksen tulkintaa aikataulun arvosta
                if r.get("tauko_asti") and nyt >= r["tauko_asti"]:
                    r["tauko_asti"], r["tauko_syy"] = None, None
                r["ajettu"], r["odotettu"] = None, None
                if suljettu:
                    r["vapautettu"] = True       # avattaessa: ei komentoa, jos laite on jo jakson tilassa
                continue
            # 🔴 Käsin-ohitus: tauko jatkuu tai päättyy; muuten tarkista, onko käyttäjä muuttanut laitetta komennon jälkeen
            if r.get("tauko_asti"):
                if nyt < r["tauko_asti"]:
                    continue
                r["tauko_asti"], r["tauko_syy"], r["ajettu"] = None, None, None   # tauko päättyi: nykyisen jakson komento ajetaan taas
            elif r.get("odotettu"):
                # 🔴 Käsin-muutos tunnistetaan vain, kun laite on ENSIN noudattanut komentoa (täsmäsi odotettuun) ja poikkeaa siitä vasta sen jälkeen.
                #    Laite, joka ei noudata komentoa lainkaan (komento epäonnistui, laite ei tottele), ei saa pysäyttää aikataulua «käsin-muutoksena».
                laite0 = laite_fn(eid)
                p = self._poikkeaa(eid, r["odotettu"], laite0) if laite0 is not None else None
                if p is False:
                    r["odotettu"]["vahvistettu"] = True
                elif p is True and r["odotettu"].get("vahvistettu") and nyt - r["odotettu"]["aika"] >= ARMAHDUS_S:
                    r["tauko_asti"], r["tauko_syy"] = nyt + TAUKO_S, "kasin_muutos"
                    r["talteen"], r["odotettu"], r["ajettu"] = None, None, None   # käsin asetettua tilaa ei palauteta
                    continue
            i = self._jakso(r, nyt)
            if i is None or r.get("ajettu") == i:
                continue
            laite = laite_fn(eid)
            if laite is None:
                r["virhe"] = "entiteettia_ei_loydy"
                continue
            if r.get("talteen") is None:          # alkuperäinen tila talteen ennen ensimmäistä komentoa
                r["talteen"] = {"hvac_mode": laite.get("tila"), "temperature": laite.get("temperature"), "preset_mode": laite.get("preset_mode")}
            uudet, syy = self._komento(eid, r["jaksot"][i], laite)
            r["ajettu"] = i
            r["virhe"] = syy
            r["odotettu"] = self._odotettu(eid, r["jaksot"][i], uudet, nyt)
            if r.pop("vapautettu", False):       # pito päättyi juuri: vain ne komennot, jotka muuttavat jotain
                uudet = [x for x in uudet if self._tarpeen(x, laite)]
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

    def kuvaus(self, nyt, laite_fn=None, suljettu=False):
        """`lammitys_aikataulu_tila`: aikataulut ja kullakin menossa oleva jakso. Ei tunnisteita.
        `laite_fn` annettuna mukaan tulevat laitteen mitattu lämpö (`laite_c`) ja laitteen tavoite (`laite_tavoite_c`): Klevra Home tallentaa ne tarkastukseen."""
        ulos = []
        for eid, r in self.a.items():
            i = self._jakso(r, nyt)
            j = r["jaksot"][i] if i is not None else None
            ulos.append({
                "entity_id": eid, "kh": r["kh"], "versio": r["versio"], "voimassa_asti": iso(r["voimassa_asti"]),
                "nyt": None if j is None else {"alku": iso(j["alku"]), "tila": j["tila"], "tavoite": j["tavoite"]},
                **({"viimeisin_virhe": r["virhe"]} if r.get("virhe") else {}),
                **({"tauko_asti": iso(r["tauko_asti"]), "tauko_syy": r.get("tauko_syy") or "kasin_muutos"} if r.get("tauko_asti") and nyt < r["tauko_asti"] else {}),
                # Pito: aikataulu odottaa, koska koti on Poissa tai paikka on suljettu. Ei ole käsin-ohitus.
                **({"pito": {"syy": self.pidot[eid]["syy"], "alkaen": iso(self.pidot[eid]["alkaen"])}} if eid in self.pidot else {"pito": {"syy": "suljettu", "alkaen": None}} if suljettu else {}),
                **(self._mitattu(laite_fn(eid)) if laite_fn is not None else {}),
            })
        return {"aikataulut": ulos}
