"""Pörssiohjaus kotona (porssiohjaus.py, ominaisuus `porssi_kotona`). Ilman Home Assistantia: säännöt, moottori (lammitysaikataulu.py) ja valelaite.

Katetut tilanteet (Niko 1.1.2027): palvelin poissa 30 h, Home Assistantin uudelleenkäynnistys, kesä- ja talviaika, väärä kello, negatiiviset hinnat,
hinnat tulevat myöhässä, Varttivahti ottaa laitteen. Jokaisella vartijalla on sabotaasi: sääntö rikotaan ja testin pitää huomata se."""
import copy
import json
import pathlib
import sys
from datetime import date

import pytest

KANSIO = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra"
sys.path.insert(0, str(KANSIO))
import lammitysaikataulu as L  # noqa: E402
import porssiohjaus as P  # noqa: E402

sys.path.remove(str(KANSIO))
MALLIT = json.loads((pathlib.Path(__file__).parent / "porssi-mallit.json").read_text())["mallit"]
H = 3600
EID, VESI = "climate.olohuone", "water_heater.varaaja"
T0 = P.paivan_alku(date(2026, 12, 15))           # ti 15.12.2026 klo 00 Suomen aikaa


def saanto(eid=EID, **x):
    kv = eid.startswith("water_heater.")
    return {"entity_id": eid, "kh": "home_abc", "tiiviste": "t1234567", "perus_c": 55 if kv else 21, "min_c": 50 if kv else 18, "max_c": 60 if kv else 24, **x}


def vartit(alku, tunteja, hinta=lambda i: [3, 3, 3, 3, 3, 3, 9, 9, 9, 9, 9, 9, 6, 6, 6, 6, 6, 6, 14, 14, 14, 14, 14, 14][i % 24]):
    return [(alku + i * H + k * 900, float(hinta(i))) for i in range(tunteja) for k in range(4)]


class Koti:
    """Valekoti: hinnat, yksi laite per entiteetti, moottori ja säännöt. `kierros` tekee saman kuin porssiohjaus_ha.aja + moottorin tick."""

    def __init__(self, hinnat, saannot, alku_lampo=21.0):
        self.hinnat = dict(hinnat)
        self.laitteet = {s["entity_id"]: self._laite(s["entity_id"], alku_lampo) for s in saannot}
        self.m, self.p, self.haettu, self.loki = L.LammitysAikataulut(), P.Porssiohjaus(), None, []
        self.p.aseta(1, saannot)

    @staticmethod
    def _laite(eid, lampo):
        if eid.startswith("water_heater."):
            return {"domain": "water_heater", "tila": "eco", "temperature": 55.0, "min_temp": 40, "max_temp": 65, "hvac_modes": ["eco", "off"], "preset_modes": [], "preset_mode": None}
        return {"domain": "climate", "tila": "heat", "temperature": lampo, "min_temp": 5, "max_temp": 35, "hvac_modes": ["off", "heat"], "preset_modes": [], "preset_mode": None}

    def th(self, nyt):
        return P.tuntihinnat([(t, s) for t, s in self.hinnat.items() if t < nyt + 40 * H])

    def tee(self, toimet, nyt):
        for laji, eid, arvo in toimet:
            if laji in ("lampo", "wh_lampo"):
                self.laitteet[eid]["temperature"] = float(arvo)
            elif laji in ("hvac", "wh_tila"):
                self.laitteet[eid]["tila"] = arvo
            self.loki.append((nyt, laji, eid, arvo))

    def kierros(self, nyt):
        self.tee(P.aja(self.p, self.m, self.th(nyt), nyt, self.laitteet.get, self.haettu), nyt)
        self.tee(self.m.tick(nyt, self.laitteet.get), nyt)

    def kaynnista_uudelleen(self):
        self.m = L.LammitysAikataulut(json.loads(json.dumps(self.m.talteen())))
        self.p = P.Porssiohjaus(json.loads(json.dumps(self.p.talteen())))


def odotettu(tunti, perus=21):
    """Sama sääntö käsin: klo 0–6 halvin neljännes +1, klo 18–24 kallein −1: kolme tuntia laskua, tunnin tauko, sitten lasku jatkuu."""
    h = tunti % 24
    return perus + 1 if h < 6 else perus if h < 18 or h == 21 else perus - 1


# ── Sama laskenta kuin palvelimella ───────────────────────────────────────

def _vertaa(mod=P):
    erot = 0
    for m in MALLIT:
        p = mod.suunnitelma(m["saanto"], mod.tuntihinnat(m["vartit"]), m["nyt"])
        if m["tulos"] is None:
            erot += p is not None
            continue
        if p is None:
            erot += 1
            continue
        v = [[x["alku"], x["hintaluokka"], x["tavoite"], x["syy"]] for x in p["vuorokaudet"]]
        j = [[x["alku"], x["tila"], x["tavoite"]] for x in p["jaksot"][:6]]
        erot += v != m["tulos"]["vuorokaudet"] or j != m["tulos"]["jaksot"]
    return erot


def test_suunnitelma_on_sama_kuin_palvelimen_60_mallissa():
    assert len(MALLIT) == 60 and sum(1 for m in MALLIT if m["tulos"]) >= 35
    assert _vertaa() == 0


@pytest.mark.parametrize("nimi,arvo", [
    ("_pyorista", lambda x: int(x)),                                 # katkaisu pyöristyksen tilalla
    ("paivan_tunnit", lambda pv: list(range(P.paivan_alku(pv), P.paivan_alku(pv) + 24 * H, H))),   # kellonsiirtopäivä 24-tuntisena
    ("tunnin_tavoite", lambda a, luokka, n: P_TT(a, luokka, 0)),     # laskun enimmäiskesto unohtuu
    ("KV_SIIRTO", 0.0),                                              # käyttövesi ilman palvelimen siirtoa suunnittelijan välille
])
def test_sabotaasi_laskennan_ero_huomataan(monkeypatch, nimi, arvo):
    monkeypatch.setattr(P, nimi, arvo)
    assert _vertaa() > 0


P_TT = P.tunnin_tavoite


def test_puuttuva_vartti_ei_ole_nolla_ja_katkaisee_suunnitelman():
    v = [x for x in vartit(T0, 48) if x[0] != T0 + 15 * H + 900]       # klo 15 yksi vartti puuttuu
    th = P.tuntihinnat(v)
    assert T0 + 15 * H not in th
    assert P.suunnitelma(saanto(), th, T0 + 10 * H + 60) is None          # vajaa päivä ilman omia rajoja: ei luokkia, ei ohjausta (kuten palvelimella)
    p = P.suunnitelma(saanto(kallis_raja_snt=12, halpa_raja_snt=11.9), th, T0 + 10 * H + 60)
    assert p["voimassa_asti"] == T0 + 15 * H                            # ohjataan vain aukkoon asti
    th0 = P.tuntihinnat(v + [(T0 + 15 * H + 900, None)])
    assert T0 + 15 * H not in th0


# ── Palvelin poissa 30 h ──────────────────────────────────────────────────

def test_palvelin_poissa_30_h_koti_ajaa_koko_julkaistun_jakson_ja_palauttaa_laitteen():
    k = Koti(vartit(T0, 48), [saanto()], alku_lampo=20.5)               # hinnat tälle ja huomiselle; käyttäjän oma asetus 20,5
    nyt = T0 + 14 * H + 120                                             # klo 14.02, tämän jälkeen palvelimesta ei kuulu mitään
    for i in range(0, 40 * 12):
        t = nyt + i * 300
        k.kierros(t)
        tunti = (t - T0) // H
        if t < T0 + 48 * H:
            assert k.laitteet[EID]["temperature"] == odotettu(tunti), tunti
        elif t >= T0 + 48 * H + 300:
            assert k.laitteet[EID]["temperature"] == 20.5               # hinnat loppuivat: laite takaisin omaan asetukseensa
    assert EID not in k.m.a and k.p.tilat[EID]["syy"] == "ei_hintoja"
    assert k.m.a.get(EID) is None


def test_sabotaasi_kuuden_tunnin_katto_ei_riita_katkoon(monkeypatch):
    monkeypatch.setattr(P, "KATTO_S", 6 * H)
    k = Koti(vartit(T0, 48), [saanto()], alku_lampo=20.5)
    k.kierros(T0 + 14 * H + 120)
    assert k.m.a[EID]["voimassa_asti"] == T0 + 20 * H + 120             # vanha käytös: 6 h, ei 34 h
    monkeypatch.undo()
    k = Koti(vartit(T0, 48), [saanto()], alku_lampo=20.5)
    k.kierros(T0 + 14 * H + 120)
    assert k.m.a[EID]["voimassa_asti"] == T0 + 48 * H and len(k.m.a[EID]["jaksot"]) == 34


def test_uudelleenkaynnistys_kesken_jakson_jatkaa_ja_palauttaa_alkuperaisen():
    k = Koti(vartit(T0, 48), [saanto()], alku_lampo=20.5)
    k.kierros(T0 + 14 * H)
    assert k.laitteet[EID]["temperature"] == 21.0
    versio = k.m.a[EID]["versio"]
    k.kaynnista_uudelleen()
    k.kierros(T0 + 18 * H + 30)
    assert k.laitteet[EID]["temperature"] == 20.0 and k.m.a[EID]["versio"] == versio     # sama suunnitelma, ei uutta lähetystä
    k.kaynnista_uudelleen()
    k.kierros(T0 + 48 * H + 60)
    assert k.laitteet[EID]["temperature"] == 20.5 and EID not in k.m.a                    # alkuperäinen tila säilyi levyllä


# ── Kello ─────────────────────────────────────────────────────────────────

def test_vaara_kello_ei_suunnittele_mitaan():
    k = Koti(vartit(T0, 48), [saanto()], alku_lampo=20.5)
    k.haettu = T0 + 14 * H                                              # palvelin toi hinnat klo 14
    k.kierros(T0 + 2 * H)                                               # kodin kello 12 h jäljessä käynnistyksessä
    assert EID not in k.m.a and k.p.tilat[EID]["syy"] == "kello_vaarassa" and k.laitteet[EID]["temperature"] == 20.5
    k.kierros(T0 + 14 * H - 300)                                        # pieni ero sallitaan
    assert EID in k.m.a
    k2 = Koti(vartit(T0, 48), [saanto()], alku_lampo=20.5)
    k2.kierros(T0 + 24 * H * 400)                                       # kello vuoden edellä: hintoja ei ole sille hetkelle
    assert EID not in k2.m.a and k2.p.tilat[EID]["syy"] == "ei_hintoja"


def test_sabotaasi_kellotarkistus_pois(monkeypatch):
    monkeypatch.setattr(P, "KELLO_VARA_S", 10**9)
    k = Koti(vartit(T0, 48), [saanto()], alku_lampo=20.5)
    k.haettu = T0 + 14 * H
    k.kierros(T0 + 2 * H)
    assert EID in k.m.a                                                 # ilman tarkistusta väärä kello ohjaisi


@pytest.mark.parametrize("pv,tunteja", [(date(2027, 3, 28), 23), (date(2026, 10, 25), 25)])
def test_kesa_ja_talviajan_vaihto(pv, tunteja):
    alku = P.paivan_alku(pv)
    assert len(P.paivan_tunnit(pv)) == tunteja
    k = Koti(vartit(alku - 24 * H, 24 + tunteja + 24, hinta=lambda i: (i * 7) % 23), [saanto()])
    k.kierros(alku - 3 * H)
    r = k.m.a[EID]
    assert r["voimassa_asti"] == alku + tunteja * H                     # yhtenäinen suunnitelma siirtopäivän loppuun (huomisen jälkeistä päivää ei ole julkaistu kerralla)
    assert [j["alku"] for j in r["jaksot"]] == list(range(alku - 3 * H, alku - 3 * H + len(r["jaksot"]) * H, H))
    luokat = P.hintaluokat(k.th(alku), [pv])
    assert sum(1 for v in luokat.values() if v == "halpa") == sum(1 for v in luokat.values() if v == "kallis") == round(tunteja / 4)


# ── Hinnat ────────────────────────────────────────────────────────────────

def test_negatiivinen_hinta_on_oikea_hinta():
    k = Koti(vartit(T0, 24, hinta=lambda i: -5 + i * 0.3), [saanto()])  # koko päivä alle 2 snt, aamu negatiivinen
    k.kierros(T0 + 60)
    tavoitteet = [j["tavoite"] for j in k.m.a[EID]["jaksot"]]
    assert tavoitteet[:6] == [22.0] * 6 and tavoitteet[-6:-3] == [20.0] * 3 and len(tavoitteet) == 24
    assert P.tuntihinnat(vartit(T0, 1, hinta=lambda i: -5))[T0] == -5.0


def test_hinnat_tulevat_myohassa_suunnitelma_pitenee_eika_mennyt_muutu():
    k = Koti(vartit(T0, 24), [saanto()], alku_lampo=20.5)               # vain tämän päivän hinnat
    k.kierros(T0 + 13 * H)
    assert k.m.a[EID]["voimassa_asti"] == T0 + 24 * H
    ennen = copy.deepcopy(k.m.a[EID]["jaksot"])
    k.kierros(T0 + 16 * H)                                              # huomisen hinnat eivät vieläkään tulleet
    assert k.m.a[EID]["voimassa_asti"] == T0 + 24 * H
    k.hinnat.update(vartit(T0 + 24 * H, 24))                            # tulevat klo 16.30
    k.kierros(T0 + 16 * H + 1800)
    uudet = k.m.a[EID]["jaksot"]
    assert k.m.a[EID]["voimassa_asti"] == T0 + 48 * H
    assert [j for j in ennen if j["alku"] >= T0 + 16 * H] == uudet[:8]  # jo tiedossa olleet tunnit eivät muuttuneet
    k.kierros(T0 + 23 * H + 3000)
    assert k.laitteet[EID]["temperature"] == 20.0 and k.p.tilat[EID]["tila"] == "ajossa"
    k2 = Koti(vartit(T0, 24), [saanto()], alku_lampo=20.5)              # hinnat eivät tule ollenkaan: keskiyöllä laite omaan asetukseensa
    for t in range(T0 + 13 * H, T0 + 25 * H, 300):
        k2.kierros(t)
    assert k2.laitteet[EID]["temperature"] == 20.5 and EID not in k2.m.a


# ── Yksi ohjaaja ──────────────────────────────────────────────────────────

def _varttivahti(k, nyt):
    k.m.aseta(EID, "vv_toinen", int(nyt), L.iso(nyt + 3 * H), [{"alku": L.iso(nyt), "tila": "lammitys", "tavoite": 19.0}], k.laitteet[EID], nyt)


def test_varttivahti_ottaa_laitteen_koti_vaistyy():
    k = Koti(vartit(T0, 48), [saanto()], alku_lampo=20.5)
    k.kierros(T0 + 14 * H)
    _varttivahti(k, T0 + 15 * H)                                        # toinen ohjaaja kirjoittaa saman laitteen aikataulun
    k.kierros(T0 + 15 * H + 60)
    assert k.m.a[EID]["kh"] == "vv_toinen" and k.laitteet[EID]["temperature"] == 19.0
    assert k.p.tilat[EID] == {"tila": "odottaa", "syy": "vieras_ohjaaja", "asti": None, "aika": T0 + 15 * H + 60}
    assert [s for s in k.p.kuvaus(0)["saannot"] if s["tila"] == "ajossa"] == []           # kuittaus ei väitä kodin ohjaavan
    k.kierros(T0 + 18 * H + 60)                                         # vieras aikataulu vanheni: koti jatkaa
    k.kierros(T0 + 18 * H + 360)
    assert k.m.a[EID]["kh"] == "home_abc" and k.laitteet[EID]["temperature"] == 20.0


def test_sabotaasi_koti_kirjoittaisi_toisen_ohjaajan_paalle(monkeypatch):
    oikea = P.Porssiohjaus.paata
    monkeypatch.setattr(P.Porssiohjaus, "paata", lambda self, eid, th, nyt, a, haettu=None: oikea(self, eid, th, nyt, None, haettu))
    k = Koti(vartit(T0, 48), [saanto()], alku_lampo=20.5)
    _varttivahti(k, T0 + 15 * H)
    k.kierros(T0 + 15 * H + 60)
    assert k.m.a[EID]["kh"] == "home_abc"                               # rikottuna koti vie laitteen: oikea koodi ei saa


def test_ohitus_purkaa_aikataulun_ja_jatkuu_sen_jalkeen():
    k = Koti(vartit(T0, 48), [saanto()], alku_lampo=20.5)
    k.kierros(T0 + 14 * H)
    k.p.aseta(2, [saanto(ohita_asti=T0 + 16 * H, tiiviste="t7654321")])
    k.kierros(T0 + 14 * H + 300)
    assert EID not in k.m.a and k.laitteet[EID]["temperature"] == 20.5 and k.p.tilat[EID]["syy"] == "ohitettu"
    k.kierros(T0 + 16 * H + 60)
    assert k.laitteet[EID]["temperature"] == 21.0 and k.p.tilat[EID]["tila"] == "ajossa"


def test_palautus_palvelimelle_lyhentaa_kuuteen_tuntiin_ilman_katkoa():
    k = Koti(vartit(T0, 48), [saanto()], alku_lampo=20.5)
    k.kierros(T0 + 14 * H)
    pois = k.p.aseta(2, [])
    assert P.luovuta(k.p, k.m, pois, T0 + 14 * H + 60, {EID}) == []
    k.kierros(T0 + 14 * H + 60)
    assert k.m.a[EID]["voimassa_asti"] == T0 + 20 * H + 60 and k.laitteet[EID]["temperature"] == 21.0   # ei palautusta väliin
    k.m.aseta(EID, "home_abc", int(T0 + 14 * H + 90), L.iso(T0 + 20 * H), [{"alku": L.iso(T0 + 14 * H), "tila": "lammitys", "tavoite": 21.0}], k.laitteet[EID], T0 + 14 * H + 90)
    assert k.m.a[EID]["voimassa_asti"] == T0 + 20 * H                   # palvelimen oma aikataulu korvaa kodin aikataulun
    _varttivahti(k, T0 + 15 * H)
    assert P.luovuta(k.p, k.m, [(EID, "home_abc")], T0 + 15 * H) == []               # toisen ohjaajan aikatauluun ei kosketa
    assert k.m.a[EID]["voimassa_asti"] == T0 + 18 * H


# ── Rajat ─────────────────────────────────────────────────────────────────

def test_kayttovesi_ei_koskaan_alle_55():
    k = Koti(vartit(T0, 48), [saanto(VESI, perus_c=52, lasku_c=5, nosto_c=10)])
    for t in range(T0 + 60, T0 + 47 * H, 1800):
        k.kierros(t)
        assert 55.0 <= k.laitteet[VESI]["temperature"] <= 60.0
    tavoitteet = {j["tavoite"] for j in k.m.a[VESI]["jaksot"]}
    assert tavoitteet <= {55.0, 60.0} and all(j["tila"] == "kayttovesi" for j in k.m.a[VESI]["jaksot"])
    p50 = P.suunnitelma(saanto(VESI, perus_c=52, lasku_c=5), k.th(T0), T0 + 60, kv_min=50.0)
    assert min(j["tavoite"] for j in p50["jaksot"]) == 50.0             # sabotaasi: palvelimen 50 °C raja päästäisi alle 55


def test_vain_lammitin_ja_varaaja_ja_kelvoton_toimitus_hylataan_kokonaan():
    p = P.Porssiohjaus()
    p.aseta(3, [saanto()])
    for huono in ([saanto(), saanto("switch.kiuas")], [saanto(perus_c=40)], [saanto(nosto_c=9)], [saanto(), saanto()], [saanto(VESI, perus_c=70)],
                  [saanto(tiiviste="x")], [saanto(lasku_max_h=0)], "ei lista", [saanto(min_c=23, max_c=20)], [saanto()] * 41):
        with pytest.raises(P.PorssiVirhe):
            p.aseta(4, huono)
    assert list(p.saannot) == [EID] and p.versio == 3                   # vanhat säännöt jäivät voimaan
    with pytest.raises(P.PorssiVirhe, match="vanhentunut_versio"):
        p.aseta(2, [])
    for eid in ("fan.iv", "switch.vastus", "number.lammityskayra", "select.kompressori"):
        assert not P.ENTITY.match(eid)


def test_tavoite_laitteen_rajojen_ulkopuolella_ei_ohjaa_ja_syy_nakyy():
    k = Koti(vartit(T0, 48), [saanto()], alku_lampo=20.5)
    k.laitteet[EID]["max_temp"] = 21.5                                  # laite ei ota 22 astetta
    k.kierros(T0 + 14 * H)
    assert EID not in k.m.a and k.p.tilat[EID]["tila"] == "virhe" and k.p.tilat[EID]["syy"] == "tavoite_rajan_ulkopuolella"
    assert k.laitteet[EID]["temperature"] == 20.5 and k.loki == []


def test_muuttumaton_suunnitelma_ei_laheta_uutta_ja_kuittaus_kertoo_tilan():
    k = Koti(vartit(T0, 48), [saanto()], alku_lampo=20.5)
    k.kierros(T0 + 14 * H)
    v = k.m.a[EID]["versio"]
    k.kierros(T0 + 14 * H + 300)
    assert k.m.a[EID]["versio"] == v
    q = k.p.kuvaus(T0 + 14 * H + 300)["saannot"][0]
    assert q["tila"] == "ajossa" and q["tiiviste"] == "t1234567" and q["asti"] == T0 + 48 * H


def test_alustava_nakyma_ennusteesta_ei_ohjaa_ja_julkaistu_voittaa():
    th = P.tuntihinnat(vartit(T0, 24))
    ennuste = {T0 + i * H: float((i * 5) % 17) for i in range(20, 24 * 8)}
    a = P.alustava(saanto(), th, ennuste, T0 + 14 * H)
    assert a and a[0]["alku"] == T0 + 24 * H and all(x["ennuste"] for x in a) and a[-1]["alku"] < T0 + 48 * H   # enintään vuorokausi julkaistun yli
    assert P.suunnitelma(saanto(), th, T0 + 14 * H)["voimassa_asti"] == T0 + 24 * H                            # sitova suunnitelma ei pitene ennusteella
    assert P.alustava(saanto(VESI), th, {t: -3.0 for t in ennuste}, T0 + 14 * H) == [] or all(x["tavoite"] >= 55 for x in P.alustava(saanto(VESI), th, ennuste, T0 + 14 * H))


def test_kayttajan_sammutus_poistaa_aikataulun_heti_eika_koti_tee_sita_uudestaan():
    """Katselmus 1.1.2027 (Ö1, Ö2): ilman `palvelin_jatkaa`-merkintää aikataulu ei jää 6 tunniksi."""
    k = Koti(vartit(T0, 48), [saanto()], alku_lampo=20.5)
    k.kierros(T0 + 14 * H)
    assert k.laitteet[EID]["temperature"] == 21.0
    k.m.poista(EID)
    k.kierros(T0 + 14 * H + 300)
    assert EID in k.m.a                                                 # pelkkä aikataulun poisto ei riitä, kun sääntö on yhä kodissa
    toimet = P.luovuta(k.p, k.m, k.p.aseta(2, []), T0 + 14 * H + 360)
    assert EID not in k.m.a and any(x[0] == "lampo" and x[1] == EID for x in toimet)
    k.kierros(T0 + 14 * H + 660)
    assert EID not in k.m.a


def test_edella_oleva_kello_ei_esta_palvelimen_aikataulua():
    """Kodin kello on 3 h edellä: kodin aikataulun versio on palvelimen versiota suurempi. Palautuksen jälkeen palvelimen aikataulu kelpaa."""
    k = Koti(vartit(T0, 48), [saanto()], alku_lampo=20.5)
    edella = T0 + 17 * H
    k.kierros(edella)
    palvelin = int(T0 + 14 * H)
    P.luovuta(k.p, k.m, k.p.aseta(palvelin, []), edella, {EID})
    k.m.aseta(EID, "home_abc", palvelin + 60, L.iso(edella + 2 * H), [{"alku": L.iso(edella - H), "tila": "lammitys", "tavoite": 21.0}], k.laitteet[EID], edella)
    assert k.m.a[EID]["versio"] == palvelin + 60


def test_kayttovesi_ei_alle_55_kenenkaan_aikataulusta():
    def ajo(eid, tila, tavoite, max_t, min_t=5):
        m = L.LammitysAikataulut()
        m.aseta(eid, "vv_1", 1, L.iso(T0 + H), [{"alku": L.iso(T0), "tila": tila, "tavoite": tavoite}], {"min_temp": min_t, "max_temp": max_t, "hvac_modes": ["heat"]}, T0)
        return m.a[eid]["jaksot"][0]["tavoite"]

    assert ajo("water_heater.varaaja", "kayttovesi", 45, 65) == 55.0 and ajo("water_heater.varaaja", "kayttovesi", 58, 65) == 58
    assert ajo("water_heater.varaaja", "kayttovesi", 60, 55) == 55.0     # halvan tunnin nosto rajataan laitteen maksimiin, ennen koko aikataulu hylättiin
    with pytest.raises(L.LammitysVirhe, match="laitteen_max_alle_55"):
        ajo("water_heater.varaaja", "kayttovesi", 55, 53)                # alle 55 °C:seen ei ohjata
    assert ajo("climate.olohuone", "lammitys", 21, 30) == 21             # huonelämpöön ei kosketa


def test_varaajan_oma_maksimi_rajaa_suunnitelman_ja_alle_55_ei_ohjata():
    """Katselmus 1.1.2027 (V1). Suunnitelma ja moottori ovat samaa mieltä, joten aikataulua ei kirjoiteta uudelleen joka kierroksella."""
    def koti(m):
        k = Koti(vartit(T0, 48), [saanto(VESI, nosto_c=5)])
        k.laitteet[VESI]["max_temp"] = m
        return k
    k = koti(55)
    k.kierros(T0 + 60)
    assert k.p.tilat[VESI]["tila"] == "ajossa" and {j["tavoite"] for j in k.m.a[VESI]["jaksot"]} == {55.0}
    versio = k.m.a[VESI]["versio"]
    k.kierros(T0 + 360)
    assert k.m.a[VESI]["versio"] == versio and {x["tavoite"] for x in k.p.sitova(VESI, k.th(T0 + 360), T0 + 360)} == {55.0}
    k = koti(58)
    k.kierros(T0 + 60)
    assert max(j["tavoite"] for j in k.m.a[VESI]["jaksot"]) == 58.0
    k.laitteet[VESI]["max_temp"] = 50                                    # maksimi laski: aikataulu pois, syy palvelimelle
    k.kierros(T0 + 360)
    assert VESI not in k.m.a and k.p.tilat[VESI]["syy"] == "laitteen_max_alle_55" and k.p.sitova(VESI, k.th(T0 + 360), T0 + 360) == []
