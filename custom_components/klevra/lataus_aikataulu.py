"""Laturin älylataus kotona, säännöt ilman Home Assistantia (HALLINTA_VERSIO 82, Niko 18.12.2026, Shelly EVE01).

Klevra Home -palvelin laskee Aulan hinnoista latausjaksot (virta ampeereina) ja lähettää ne tänne (`lataus_aikataulu`). Lisäosa ajaa
jaksot paikallisesti, joten lataus jatkuu myös silloin, kun palvelin tai verkko on poissa — mutta VAIN `voimassa_asti`-hetkeen asti.
Sen jälkeen (tai kun aikataulu poistetaan) laturi palautetaan tilaan, jossa se oli ennen ensimmäistä komentoa.
Sopimus: klevra-home `docs/suunnitelmat/lataus-home-1217.md` §12 (erä E4c). Malli: lammitysaikataulu.py.

Periaatteet:
  · 🔴 `voimassa_asti` enintään 6 h (palvelin leikkaa; tämä leikkaa uudelleen).
  · 🔴 Vain `number.*` (laturin virtaraja, yksikkö A) ja `switch.*` (latauskytkin). Kytkimen pitää kuulua SAMALLE laitteelle kuin
    virtanumero: mitään muuta kytkintä ei koskaan ohjata.
  · 🔴 Virta ei koskaan yli laitteen oman rajan: ampeerit tarkistetaan [min, max] sekä pyynnössä että ajettaessa (raja voi muuttua).
  · 🔴 Uusi aikataulu pienemmällä versiolla hylätään (`vanhentunut_versio`); sama tai suurempi korvaa.
  · Jaksojen väli ja aikataulun loppu → kytkin pois (tauko). Komennon järjestys: ensin virta, sitten kytkin päälle (ei koskaan
    käynnistystä väärällä virralla).
  · 🔴 Palautus talteen otettuun tilaan (virtaraja, kytkimen tila) vanhenemisessa ja poistossa. Talteen otto vain kerran.
  · 🔴 Käsin-ohitus kuten lämmityksessä: jos laite noudatti komentoa ja poikkeaa siitä myöhemmin (virta yli ±0,5 A tai kytkin eri
    tilassa) ARMAHDUS_S sekunnin jälkeen, aikataulu TAUOLLE 2 h, eikä käsin asetettua tilaa palauteta. Näin esim. laturin oma
    «lataus valmis» -sammutus tai käyttäjän oma muutos ei jää taistelemaan aikataulua vastaan.
  · Lokiin vain entiteetti, tila ja ampeerit. Tunnisteita ei koskaan.
  · 🔌 KYTKINLATURI (HALLINTA 107, Niko 20.12.2026, Home 1): `virta_entity` puuttuu → vain on/off-kytkin (esim. 16 A:n Shelly-rele), avain on
    kytkimen entity_id. Ei ampeerejä, ei virta-actionia. 🔴 Releen ei saa räpsyä: jakso ≥ MIN_VAIHTO_S ja jaksojen väli joko 0 tai ≥ MIN_VAIHTO_S
    (muuten `jakso_liian_lyhyt` / `tauko_liian_lyhyt`), ja ajossa kytkintä ei vaihdeta alle MIN_VAIHTO_S edellisestä vaihdosta (vahti kestää
    uudelleenkäynnistyksen). 🔴 Fail-closed: kytkimen tila tuntematon (unknown/unavailable) → ei komentoja. Sama kytkin ei voi olla kahdessa aikataulussa.
Säännöt palauttavat toimet; HA-kerros (lataus_aikataulu_ha.py) tekee ne:
  ("virta", number_entity, ampeerit) · ("kytkin", switch_entity, "on" | "off")
"""
from datetime import datetime, timezone
import re

MAX_JAKSOJA = 24
MAX_KESTO_S = 6 * 3600
TAUKO_S = 2 * 3600
ARMAHDUS_S = 120
TOLERANSSI_A = 0.5
MIN_VAIHTO_S = 15 * 60          # 🔌 kytkinlaturi: vähimmäisajo ja -tauko (releen suoja)
MAX_VAIHTO_S = 2 * 3600
KH = re.compile(r"^[A-Za-z0-9_-]{1,80}$")
NUMERO = re.compile(r"^number\.[a-z0-9_]{1,80}$")
KYTKIN = re.compile(r"^switch\.[a-z0-9_]{1,80}$")


class LatausVirhe(Exception):
    """Hylätty pyyntö. Viesti on syy-koodi (entiteetti_ei_kelpaa, vanhentunut_versio, …)."""


def iso(ts):
    return None if ts is None else datetime.fromtimestamp(float(ts), tz=timezone.utc).isoformat()


def lue_aika(x):
    if not isinstance(x, str) or not x or len(x) > 40:
        raise LatausVirhe("aika_ei_kelpaa")
    try:
        d = datetime.fromisoformat(x.replace("Z", "+00:00"))
    except ValueError:
        raise LatausVirhe("aika_ei_kelpaa") from None
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return d.timestamp()


def _luku(x, virhe):
    if isinstance(x, bool) or not isinstance(x, (int, float)) or x != x or abs(x) > 1000:
        raise LatausVirhe(virhe)
    return float(x)


def _numero(laite):
    """Laitteen virtaraja numerona tai None."""
    v = (laite or {}).get("arvo")
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and v == v else None


class LatausAikataulut:
    """Aikataulut virtanumeron entity_id:n mukaan + talteen otetut tilat. `data` on aiemmin `talteen()`-metodilla tallennettu sanakirja."""

    def __init__(self, data=None):
        self.a = {}
        for eid, r in ((data or {}).get("aikataulut") or {}).items():
            try:
                self.a[eid] = {
                    "kh": str(r["kh"]), "versio": int(r["versio"]), "voimassa_asti": float(r["voimassa_asti"]), "kytkin": str(r["kytkin"]),
                    "jaksot": [{"alku": float(j["alku"]), "loppu": float(j["loppu"]), "ampeerit": float(j.get("ampeerit") or 0)} for j in r["jaksot"]],
                    "kytkinlaturi": bool(r.get("kytkinlaturi")), "min_vaihto_s": float(r.get("min_vaihto_s") or MIN_VAIHTO_S), "vaihto": r.get("vaihto"),
                    "talteen": r.get("talteen"), "ajettu": r.get("ajettu"), "virhe": r.get("virhe"),
                    "odotettu": r.get("odotettu"), "tauko_asti": r.get("tauko_asti"), "tauko_syy": r.get("tauko_syy"),
                }
            except (KeyError, TypeError, ValueError):
                continue

    def talteen(self):
        return {"aikataulut": self.a}

    # ── Pyynnöt ────────────────────────────────────────────────────────

    def aseta(self, virta_eid, kytkin_eid, kh, versio, voimassa_asti, jaksot, virta, kytkin, nyt, min_vaihto_s=None, kytkinlaturi=False):
        """Tallenna aikataulu. `virta` = {tila, arvo, min, max, yksikko, laite_id} (number), `kytkin` = {tila, laite_id} (switch);
        None = ei löydy. Palauttaa {"voimassa_asti": epoch (leikattu)}."""
        kl = virta_eid is None and kytkinlaturi is True   # 🔌 kytkinlaturi vain nimenomaisella pyynnöllä (tyyppi 'kytkin'); puuttuva virta_entity ei riitä
        if not kl and (not isinstance(virta_eid, str) or not NUMERO.match(virta_eid)):
            raise LatausVirhe("entiteetti_ei_kelpaa")
        if not isinstance(kytkin_eid, str) or not KYTKIN.match(kytkin_eid):
            raise LatausVirhe("kytkin_ei_kelpaa")
        avain = kytkin_eid if kl else virta_eid
        if kl:
            if kytkin is None:
                raise LatausVirhe("entiteettia_ei_loydy")
            mn = mx = None
        else:
            if virta is None or kytkin is None:
                raise LatausVirhe("entiteettia_ei_loydy")
            if virta.get("yksikko") != "A":
                raise LatausVirhe("ei_virtaraja")
            mn, mx = virta.get("min"), virta.get("max")
            if not all(isinstance(x, (int, float)) and not isinstance(x, bool) and x == x for x in (mn, mx)) or not mx >= mn or mx <= 0:
                raise LatausVirhe("virtarajat_puuttuvat")
            if not virta.get("laite_id") or virta.get("laite_id") != kytkin.get("laite_id"):
                raise LatausVirhe("kytkin_eri_laitteelta")   # 🔴 vain saman laitteen kytkin
        # 🔴 sama kytkin ei koskaan kahdessa aikataulussa (kaksoisohjaus)
        if any(k != avain and r["kytkin"] == kytkin_eid for k, r in self.a.items()) or (not kl and kytkin_eid in self.a):
            raise LatausVirhe("kytkin_jo_ohjattu")
        vali = MIN_VAIHTO_S
        if kl and min_vaihto_s is not None:
            if isinstance(min_vaihto_s, bool) or not isinstance(min_vaihto_s, (int, float)) or min_vaihto_s != min_vaihto_s:
                raise LatausVirhe("min_vaihto_ei_kelpaa")
            vali = min(MAX_VAIHTO_S, max(MIN_VAIHTO_S, float(min_vaihto_s)))   # 🔴 ei alle 15 min
        if not isinstance(kh, str) or not KH.match(kh):
            raise LatausVirhe("kh_ei_kelpaa")
        if isinstance(versio, bool) or not isinstance(versio, int) or versio < 0:
            raise LatausVirhe("versio_ei_kelpaa")
        vanha = self.a.get(avain)
        if vanha is not None and versio < vanha["versio"]:
            raise LatausVirhe("vanhentunut_versio")
        asti = min(lue_aika(voimassa_asti), nyt + MAX_KESTO_S)
        if asti <= nyt:
            raise LatausVirhe("voimassa_asti_mennyt")
        if not isinstance(jaksot, list) or not jaksot or len(jaksot) > MAX_JAKSOJA:
            raise LatausVirhe("jaksot_ei_kelpaa")
        puhdas, edellinen_loppu = [], None
        for j in jaksot:
            if not isinstance(j, dict):
                raise LatausVirhe("jaksot_ei_kelpaa")
            alku, loppu = lue_aika(j.get("alku")), lue_aika(j.get("loppu"))
            if loppu <= alku or (edellinen_loppu is not None and alku < edellinen_loppu):
                raise LatausVirhe("jaksot_ei_kelpaa")   # nousevassa järjestyksessä, ei päällekkäin
            edellinen_loppu = loppu
            if kl:
                a = 0.0
                if loppu - alku < vali:
                    raise LatausVirhe("jakso_liian_lyhyt")          # 🔴 rele ei räpsy: vähimmäisajo
            else:
                a = _luku(j.get("ampeerit"), "ampeerit_ei_kelpaa")
                if a < mn or a > mx:
                    raise LatausVirhe("ampeerit_rajan_ulkopuolella")   # 🔴 ei yli laitteen rajan
            if kl and puhdas and 0 < alku - puhdas[-1]["loppu"] < vali:
                raise LatausVirhe("tauko_liian_lyhyt")              # 🔴 vähimmäistauko (väli 0 = yhtäjaksoinen)
            puhdas.append({"alku": alku, "loppu": loppu, "ampeerit": a})
        self.a[avain] = {
            "kh": kh, "versio": versio, "voimassa_asti": asti, "kytkin": kytkin_eid, "jaksot": puhdas,
            "kytkinlaturi": kl, "min_vaihto_s": vali, "vaihto": vanha.get("vaihto") if vanha else None,
            "talteen": vanha["talteen"] if vanha else None,
            "ajettu": None, "virhe": None, "odotettu": None,
            **({"tauko_asti": vanha["tauko_asti"], "tauko_syy": vanha.get("tauko_syy")} if vanha and vanha.get("tauko_asti") else {}),
        }
        return {"voimassa_asti": asti}

    def poista(self, virta_eid=None):
        """Poista aikataulu (ilman entiteettiä kaikki). Palauttaa palautustoimet talteen otetuille laitteille."""
        if virta_eid is not None and (not isinstance(virta_eid, str) or not (NUMERO.match(virta_eid) or KYTKIN.match(virta_eid))):
            raise LatausVirhe("entiteetti_ei_kelpaa")
        toimet = []
        for eid in ([virta_eid] if virta_eid else list(self.a)):
            r = self.a.pop(eid, None)
            if r is not None and r.get("talteen"):
                toimet += self._palauta(eid, r["kytkin"], r["talteen"])
        return toimet

    # ── Ajo ────────────────────────────────────────────────────────────

    @staticmethod
    def _jakso(r, nyt):
        for i, j in enumerate(r["jaksot"]):
            if j["alku"] <= nyt < j["loppu"]:
                return i
        return None

    @staticmethod
    def _palauta(eid, kytkin, t):
        toimet = []
        if isinstance(t.get("virta"), (int, float)):
            toimet.append(("virta", eid, float(t["virta"])))
        if t.get("kytkin") in ("on", "off"):
            toimet.append(("kytkin", kytkin, t["kytkin"]))
        return toimet

    @staticmethod
    def _rajaa(a, virta):
        """Ajonaikainen raja: virta ei koskaan yli laitteen nykyisen max:n eikä alle min:n."""
        mn, mx = virta.get("min"), virta.get("max")
        if isinstance(mx, (int, float)):
            a = min(a, mx)
        if isinstance(mn, (int, float)):
            a = max(a, mn)
        return a

    @staticmethod
    def _poikkeaa(odotettu, virta, kytkin):
        """True = poikkeaa, False = täsmää, None = tila tuntematon (ei päätöstä)."""
        kt = (kytkin or {}).get("tila")
        if kt not in ("on", "off"):
            return None
        if odotettu.get("kytkin") and kt != odotettu["kytkin"]:
            return True
        v = _numero(virta)
        if odotettu.get("virta") is not None and v is not None and abs(v - odotettu["virta"]) > TOLERANSSI_A:
            return True
        return False

    def tick(self, nyt, laite_fn):
        """Aja aikataulut. `laite_fn(entity_id)` → laitekuvaus tai None. Palauttaa toimet."""
        toimet = []
        for eid in list(self.a):
            r = self.a[eid]
            if nyt >= r["voimassa_asti"]:        # 🔴 vanheni → palautus, aikataulu pois (käsin-muutoksen jälkeen ei talteen otettua tilaa)
                toimet += self._palauta(eid, r["kytkin"], r["talteen"]) if r.get("talteen") else []
                del self.a[eid]
                continue
            kl = bool(r.get("kytkinlaturi"))
            virta, kytkin = ({} if kl else laite_fn(eid)), laite_fn(r["kytkin"])
            if r.get("tauko_asti"):
                if nyt < r["tauko_asti"]:
                    continue
                r["tauko_asti"], r["tauko_syy"], r["ajettu"] = None, None, None
            elif r.get("odotettu") and virta is not None and kytkin is not None:
                p = self._poikkeaa(r["odotettu"], virta, kytkin)
                if p is False:
                    r["odotettu"]["vahvistettu"] = True
                elif p is True and r["odotettu"].get("vahvistettu") and nyt - r["odotettu"]["aika"] >= ARMAHDUS_S:
                    r["tauko_asti"], r["tauko_syy"] = nyt + TAUKO_S, "kasin_muutos"
                    r["talteen"], r["odotettu"], r["ajettu"] = None, None, None   # käsin asetettua tilaa ei palauteta
                    continue
            i = self._jakso(r, nyt)
            avain = "tauko" if i is None else i
            if r.get("ajettu") == avain:
                continue
            if virta is None or kytkin is None:
                r["virhe"] = "entiteettia_ei_loydy"
                continue
            if kl and kytkin.get("tila") not in ("on", "off"):
                r["virhe"] = "kytkin_tila_tuntematon"      # 🔴 fail-closed: tuntematon tila → ei komentoja (ei yritetä uudelleen ennen kuin tila tiedetään)
                continue
            if kl:
                haluttu = "off" if i is None else "on"
                if kytkin.get("tila") != haluttu and r.get("vaihto") is not None and nyt - r["vaihto"] < r.get("min_vaihto_s", MIN_VAIHTO_S):
                    r["virhe"] = None
                    continue                                 # 🔴 vähimmäisaika edellisestä vaihdosta: odotetaan, yritetään seuraavalla kierroksella
            if r.get("talteen") is None:          # alkuperäinen tila talteen ennen ensimmäistä komentoa
                v = _numero(virta)
                r["talteen"] = {"virta": v, "kytkin": kytkin.get("tila") if kytkin.get("tila") in ("on", "off") else None}
            uudet = []
            odotettu = {"aika": nyt}
            if i is None:
                if kytkin.get("tila") != "off":
                    uudet.append(("kytkin", r["kytkin"], "off"))
                odotettu["kytkin"] = "off"
            elif kl:
                if kytkin.get("tila") != "on":
                    uudet.append(("kytkin", r["kytkin"], "on"))
                odotettu["kytkin"] = "on"
            else:
                a = self._rajaa(r["jaksot"][i]["ampeerit"], virta)
                v = _numero(virta)
                if v is None or abs(v - a) > 1e-6:
                    uudet.append(("virta", eid, a))     # 🔴 ensin virta, sitten kytkin päälle
                if kytkin.get("tila") != "on":
                    uudet.append(("kytkin", r["kytkin"], "on"))
                odotettu["virta"], odotettu["kytkin"] = a, "on"
            r["ajettu"], r["virhe"], r["odotettu"] = avain, None, odotettu
            if kl and uudet:
                r["vaihto"] = nyt
            toimet += uudet
        return toimet

    def kuvaus(self, nyt):
        """`lataus_aikataulu_tila`: aikataulut ja kullakin menossa oleva jakso. Ei tunnisteita."""
        ulos = []
        for eid, r in self.a.items():
            i = self._jakso(r, nyt)
            ulos.append({
                "virta_entity": None if r.get("kytkinlaturi") else eid, "tyyppi": "kytkin" if r.get("kytkinlaturi") else "saato",
                "kytkin_entity": r["kytkin"], "kh": r["kh"], "versio": r["versio"], "voimassa_asti": iso(r["voimassa_asti"]),
                "nyt": {"tila": "tauko"} if i is None else ({"tila": "lataa", "loppu": iso(r["jaksot"][i]["loppu"])} if r.get("kytkinlaturi") else {"tila": "lataa", "ampeerit": r["jaksot"][i]["ampeerit"], "loppu": iso(r["jaksot"][i]["loppu"])}),
                **({"viimeisin_virhe": r["virhe"]} if r.get("virhe") else {}),
                **({"tauko_asti": iso(r["tauko_asti"]), "tauko_syy": r.get("tauko_syy") or "kasin_muutos"} if r.get("tauko_asti") and nyt < r["tauko_asti"] else {}),
            })
        return {"aikataulut": ulos}
