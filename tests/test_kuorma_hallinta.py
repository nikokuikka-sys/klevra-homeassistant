"""Paikallinen kuormanhallinta (kuormanhallinta.py, HALLINTA 86). Ilman Home Assistantia."""
import importlib.util
import pathlib
import sys
import types

import pytest

KANSIO = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra"
paketti = types.ModuleType("klevra_t")
paketti.__path__ = [str(KANSIO)]
sys.modules["klevra_t"] = paketti
for nimi in ("lataus_aikataulu", "kuormanhallinta"):
    spec = importlib.util.spec_from_file_location(f"klevra_t.{nimi}", KANSIO / f"{nimi}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[f"klevra_t.{nimi}"] = mod
    spec.loader.exec_module(mod)
K = sys.modules["klevra_t.kuormanhallinta"]

NH = sys.modules["klevra_t.nostohuippu"]


@pytest.fixture
def hetken_lukema(monkeypatch):
    """Nämä testit koskevat muita sääntöjä (askel, viiveet, paluun lykkäys), ja niiden aikajana on kirjoitettu ennen noston huippusääntöä. Ikkuna nollaan:
    huippu on silloin kuluvan 10 s lohkon arvo. Huippusäännön omat testit: test_kuorma_huippu.py."""
    monkeypatch.setattr(NH, "IKKUNA_S", 0)
    monkeypatch.setattr(NH, "KATTAVUUS_S", 0)


T = 1_765_000_000
H = 3600
V, S = "number.eve_current_limit", "switch.eve_charging"
M3 = ["sensor.l1", "sensor.l2", "sensor.l3"]
VIRTA = {"tila": "16", "arvo": 16.0, "min": 6, "max": 16, "yksikko": "A", "laite_id": "d1"}
KYTK = {"tila": "on", "arvo": None, "laite_id": "d1"}


def asetus(**yli):
    a = {"mittari_vaiheet": M3, "laturi_teho": "sensor.eve_power", "laturin_vaiheet": [1, 2, 3], "paasulake_a": 25, "marginaali_a": 2,
         "min_a": 6, "max_a": 16}
    a.update(yli)
    return a


def uusi(**yli):
    k = K.KuormaHallinta()
    d = {V: dict(VIRTA), S: dict(KYTK)}
    k.aseta(V, S, "kh-1", 1, "2099-01-01T00:00:00Z", asetus(**yli), d[V], d[S], T)
    return k, d


class Maailma:
    """Pieni HA-malli: talon muu kuorma `muu` (A/vaihe), laturi `kp`/`virta` vaiheilla `vaiheet`. Lukemat ikä `ika` s."""

    def __init__(self, k, d, muu=(3, 3, 3), vaiheet=(0, 1, 2), ika=1.0, katto=None, oma_vaiheittain=None):
        self.k, self.d, self.muu, self.vaiheet, self.ika, self.katto, self.t = k, d, list(muu), vaiheet, ika, katto or {}, T
        self.lukemat_pois = set()
        self.oma_vaiheittain = oma_vaiheittain
        self.palvelin = False                 # True = silta saa palvelimelta vastauksen joka kierroksella (HALLINTA 141)

    def virta(self):
        return self.d[V]["arvo"]

    def kp(self):
        return self.d[S]["tila"] == "on"

    def lukema(self, e, laji=None):
        if e in self.lukemat_pois:
            return (None, None)
        a = self.virta() if self.kp() else 0.0
        omat = [a if i in self.vaiheet else 0.0 for i in range(3)]
        if e in M3:
            i = M3.index(e)
            return (self.muu[i] + omat[i], self.ika)
        if e == "sensor.eve_power":
            return (230 * a * len(self.vaiheet) if self.kp() else 0.0, self.ika)
        return (None, None)

    def kierros(self, dt=11):
        self.t += dt
        if self.palvelin:
            self.k.palvelin_kuultu(self.t)
        toimet = self.k.tick(self.t, lambda e: self.d.get(e), self.lukema, lambda e: self.katto)
        for laji, e, x in toimet:
            if laji == "virta":
                self.d[e]["arvo"] = x
                self.d[e]["tila"] = str(x)
            else:
                self.d[e]["tila"] = x
        return toimet

    def aja(self, n=60):
        for _ in range(n):
            self.kierros()
        return self.virta()


def test_kevyt_kuorma_ei_rajoita():
    k, d = uusi()
    assert Maailma(k, d).aja() == 16


def test_h2_yksivaiheinen_auto_oikealla_vaihemaaralla_16A():
    """Selvitys: vanha asetus vaiheet=3 antoi 12 A. Laturin vaihemäärä (1) annetaan eksplisiittisesti → 16 A."""
    k, d = uusi(laturin_vaiheet=[1])
    assert Maailma(k, d, vaiheet=(0,)).aja() == 16


def test_h2_laturin_mitattu_vaihevirta_oma_osuus():
    k = K.KuormaHallinta()
    d = {V: dict(VIRTA), S: dict(KYTK)}
    k.aseta(V, S, "kh", 1, "2099-01-01T00:00:00Z",
            {"mittari_vaiheet": M3, "laturi_vaiheet_a": ["sensor.eve_l1"], "laturin_vaiheet": [1], "paasulake_a": 25, "marginaali_a": 2}, d[V], d[S], T)
    w = Maailma(k, d, vaiheet=(0,))
    w.lukema_alku = w.lukema
    w.lukema = lambda e, laji=None: (w.virta() if w.kp() else 0.0, w.ika) if e == "sensor.eve_l1" else w.lukema_alku(e)
    assert w.aja() == 16


def test_raskas_kuorma_rajoittaa_ja_laskee_heti():
    k, d = uusi()
    w = Maailma(k, d, muu=(3, 3, 3))
    w.aja(5)
    w.muu = [3, 3, 12]
    w.kierros()
    assert w.virta() == 11            # 25 − 2 − 12; heti, ei viivettä


@pytest.mark.usefixtures("hetken_lukema")
def test_nousu_askelittain_10s():
    k, d = uusi()
    w = Maailma(k, d, muu=(3, 3, 12))
    w.aja(3)
    assert w.virta() == 11
    w.muu = [3, 3, 3]
    w.kierros(1)
    assert w.virta() == 11            # nousu odottaa
    arvot = []
    for _ in range(6):
        w.kierros(11)
        arvot.append(w.virta())
    assert arvot[0] == 11 and arvot[1] == 13 and arvot[-1] == 16 and arvot == sorted(arvot)   # kuorman lasku ja ensimmäinen nosto eivät osu samaan 10 s lohkoon


def test_vikasuoja_vanha_lukema_minimiin_60s_raja():
    k, d = uusi()
    w = Maailma(k, d)
    w.aja(3)
    w.ika = 59
    w.kierros()
    assert w.virta() == 16
    w.ika = 61
    w.kierros()
    assert w.virta() == 6 and k.a[V]["tila"] == "mittari_ei_vastaa"


def test_vikasuoja_mittari_unavailable_tai_puuttuu_minimiin():
    k, d = uusi()
    w = Maailma(k, d)
    w.aja(3)
    w.lukemat_pois = {"sensor.l2"}
    w.kierros()
    assert w.virta() == 6
    w.lukemat_pois = set()
    w.aja(40)
    assert w.virta() == 16            # palaa portaittain, kun lukema palaa


def test_vikasuoja_laturin_oma_mittaus_puuttuu_minimiin():
    k, d = uusi()
    w = Maailma(k, d)
    w.aja(3)
    w.lukemat_pois = {"sensor.eve_power"}
    w.kierros()
    assert w.virta() == 6 and k.a[V]["tila"] == "ei_laturin_tehoa"


def test_ei_nosta_vanhalla_lukemalla_minimista():
    k, d = uusi()
    w = Maailma(k, d, ika=500)
    for _ in range(10):
        w.kierros()
    assert w.virta() == 6


@pytest.mark.usefixtures("hetken_lukema")
def test_ei_mahdu_minimiakaan_tauko_ja_paluu_30s():
    k, d = uusi()
    w = Maailma(k, d, muu=(3, 3, 20))
    w.kierros()
    assert not w.kp() and k.a[V]["tila"] == "tauko_kuorma"
    w.muu = [3, 3, 3]
    w.kierros(11)
    assert not w.kp()                 # odottaa 30 s
    w.kierros(11); w.kierros(11); w.kierros(11)
    assert w.kp() and w.virta() <= 16


def test_asukkaan_sammuttamaa_ei_kaynnisteta():
    k, d = uusi()
    w = Maailma(k, d)
    w.aja(3)
    d[S]["tila"] = "off"
    for _ in range(10):
        w.kierros()
    assert not w.kp()


def test_virta_ei_koskaan_yli_rajan():
    k, d = uusi(max_a=10)
    w = Maailma(k, d)
    kaikki = []
    for _ in range(30):
        for laji, e, x in w.kierros():
            if laji == "virta":
                kaikki.append(x)
    assert kaikki and max(kaikki) <= 10 and min(kaikki) >= 6


def test_rajaa_ajonaikainen_raja_ei_yli_omien_eika_laitteen_rajan():
    k, d = uusi(max_a=10)
    r = k.a[V]
    assert K.KuormaHallinta._rajaa(20, r, {"min": 6, "max": 16}) == 10
    assert K.KuormaHallinta._rajaa(20, r, {"min": 6, "max": 8}) == 8      # laitteen raja voi laskea
    assert K.KuormaHallinta._rajaa(1, r, {"min": 6, "max": 16}) == 6


def test_aikataulun_virta_on_katto():
    k, d = uusi()
    w = Maailma(k, d, katto={"ampeerit": 10.0})
    assert w.aja() == 10


def test_aikataulun_tauko_ei_kuormanhallintaa():
    k, d = uusi()
    w = Maailma(k, d, muu=(3, 3, 12), katto={"ohita": True})
    assert w.kierros() == [] and k.a[V]["tila"] == "aikataulu_hoitaa"   # kuorma olisi muuten laskenut virtaa
    w.katto = {}
    assert w.kierros() != []


def test_kasin_muutos_tauolle_2h_ja_ei_palauteta():
    k, d = uusi()
    w = Maailma(k, d)
    w.aja(3)
    w.d[V]["arvo"] = 9.0                      # käsin
    w.kierros(60)
    w.kierros(70)
    assert k.a[V].get("tauko_asti") and k.a[V]["talteen"] is None
    assert w.kierros() == []
    assert k.rajoite(V) is None               # aikataulun rajaus pois tauolla


def _poista(k, w):
    toimet = k.poista(V, lambda e: w.d.get(e), w.lukema, w.t)
    for laji, e, x in toimet:
        w.d[e]["arvo" if laji == "virta" else "tila"] = x
    return toimet


def test_poisto_palauttaa_alkuperaisen_kun_mittaus_sallii():
    k, d = uusi()
    w = Maailma(k, d, muu=(16, 3, 3))
    w.aja(3)
    assert k.a[V]["talteen"]["virta"] == 16.0 and w.virta() == 7
    w.muu = [3, 3, 3]
    assert _poista(k, w) == [("virta", V, 16.0)] and V not in k.a


@pytest.mark.parametrize("tapaus,sallittu", [("tuore", 7), ("vanha", 7), ("mittari_pois", 7), ("laturin_teho_pois", 7), ("ilman_lukemia", 6)])
def test_poisto_ei_nosta_virtaa_yli_mitatun(tapaus, sallittu):
    """Home 1 24.12.2026: muu kuorma 16 A, pääsulake 25 A, laturi 7 A. Ennen poisto palautti 16 A → vaihe 32 A."""
    k, d = uusi()
    w = Maailma(k, d, muu=(16, 16, 16))
    w.aja(3)
    assert w.virta() == 7
    if tapaus == "vanha":
        w.ika = 61
    elif tapaus == "mittari_pois":
        w.lukemat_pois = {"sensor.l2"}
    elif tapaus == "laturin_teho_pois":
        w.lukemat_pois = {"sensor.eve_power"}
    if tapaus == "ilman_lukemia":
        for laji, e, x in k.poista(V):
            d[e]["arvo" if laji == "virta" else "tila"] = x
    else:
        _poista(k, w)
    assert w.virta() == sallittu and w.virta() + 16 <= 25 and V not in k.a


def test_poisto_noudattaa_suurinta_virtaa():
    k, d = uusi(max_a=10)
    w = Maailma(k, d)
    w.aja(3)
    assert w.virta() == 10
    _poista(k, w)
    assert w.virta() == 10


def test_vanheneminen_ei_nosta_virtaa():
    k, d = uusi()
    w = Maailma(k, d, muu=(16, 16, 16))
    w.aja(3)
    w.muu = [0, 0, 0]                         # tilaa olisi, mutta kukaan ei enää valvo
    k.a[V]["voimassa_asti"] = w.t + 1
    w.palvelin = True                         # palvelin kuuluu eikä uusi: vanhenee kuten ennen (HALLINTA 141: PALUU_ODOTUS_S jälkeen)
    w.aja(29)
    assert V not in k.a and w.virta() == 7


@pytest.mark.usefixtures("hetken_lukema")
def test_palautus_laskee_aina():
    k, d = uusi()
    d[V]["arvo"] = 8.0
    w = Maailma(k, d)
    w.aja(8)
    assert w.virta() == 16
    k.a[V]["voimassa_asti"] = w.t + 1
    w.palvelin = True
    w.aja(29)
    assert V not in k.a and w.virta() == 8


@pytest.mark.parametrize("muu,ika,raja", [(22, 1, None), (3, 61, None), (3, 1, 16), (14, 1, 9)])
def test_kuorman_pysayttama_laturi_kaynnistyy_vain_mittauksella(muu, ika, raja):
    k, d = uusi()
    w = Maailma(k, d, muu=(22, 22, 22))
    w.aja(3)
    assert not w.kp() and k.a[V]["talteen"]["kytkin"] == "on"
    w.muu, w.ika = [muu] * 3, ika
    toimet = _poista(k, w)
    assert w.kp() is (raja is not None)
    if raja:
        assert w.virta() == raja and toimet[-1] == ("kytkin", S, "on")   # 🔴 ensin virta, sitten kytkin


@pytest.mark.parametrize("kohta,muutos,virhe", [
    ("kytkin", {"laite_id": "d2"}, "kytkin_eri_laitteelta"),
    ("ampeerit", {"max_a": 17}, "ampeerit_rajan_ulkopuolella"),
    ("ampeerit", {"min_a": 5}, "ampeerit_rajan_ulkopuolella"),
    ("a", {"paasulake_a": None}, "paasulake_puuttuu"),
    ("a", {"laturi_teho": None}, "laturin_mittaus_puuttuu"),
    ("a", {"mittari_vaiheet": ["sensor.l1", "sensor.l2"]}, "mittari_ei_kelpaa"),
    ("a", {"mittari_vaiheet": ["switch.x", "sensor.l2", "sensor.l3"]}, "mittari_ei_kelpaa"),
    ("a", {"laturin_vaiheet": [4]}, "laturin_vaiheet_ei_kelpaa"),
])
def test_pyynnon_validointi(kohta, muutos, virhe):
    k = K.KuormaHallinta()
    d = {V: dict(VIRTA), S: dict(KYTK)}
    a = asetus()
    if kohta == "kytkin":
        d[S].update(muutos)
    else:
        a.update(muutos)
    with pytest.raises(K.KuormaVirhe, match=virhe):
        k.aseta(V, S, "kh", 1, "2099-01-01T00:00:00Z", a, d[V], d[S], T)


def test_vanhentunut_versio_ja_24h_katto():
    k, d = uusi()
    with pytest.raises(K.KuormaVirhe, match="vanhentunut_versio"):
        k.aseta(V, S, "kh-1", 0, "2099-01-01T00:00:00Z", asetus(), d[V], d[S], T)
    assert k.a[V]["voimassa_asti"] == T + 24 * H


def test_rajoite_aikataululle_ja_sydan():
    k, d = uusi()
    assert k.rajoite(V)["ampeerit"] == 6.0          # ennen laskentaa minimi
    Maailma(k, d, muu=(3, 3, 12)).aja(3)
    assert k.rajoite(V)["ampeerit"] == 11.0
    s = k.sydan(T)
    assert s["aktiivinen"] and s["laturit"] == 1
    assert s["tilat"][0]["virta_entity"] == V and s["tilat"][0]["tavoite_a"] == 11 and s["tilat"][0]["paasulake_a"] == 25
    assert K.KuormaHallinta().sydan(T)["aktiivinen"] is False
    kv = k.kuvaus(T)["hallinnat"][0]
    assert kv["rajaava_vaihe"] == 3 and kv["paasulake_a"] == 25 and kv["mittari_ika_s"] is not None


def test_talteen_ja_lataus_sailyttaa():
    k, d = uusi()
    Maailma(k, d, muu=(3, 3, 12)).aja(3)
    k2 = K.KuormaHallinta(k.talteen())
    assert k2.a[V]["talteen"] == k.a[V]["talteen"] and k2.a[V]["paasulake_a"] == 25


# ── ± Vienti verkkoon: negatiivinen vaihevirta (1.1.2027) ─────────────

def _laske(mittari, oma_a, virta=16.0, vaiheet=(1, 2, 3)):
    """`mittari` = [L1, L2, L3] tai [W]; `oma_a` = laturin virta vaihetta kohden."""
    r = {"muisti": {}, "jannite_v": 230.0, "min_a": 6.0, "max_a": 16.0, "laturin_vaiheet": list(vaiheet), "paasulake_a": 25.0, "marginaali_a": 2.0,
         "nosto_askel_a": 2.0}
    return K.laske(r, {"mittari": [(a, 1.0) for a in mittari], "laturi": [(230.0 * oma_a * len(vaiheet), 1.0)]}, True, virta, None, T)


@pytest.mark.parametrize("itseisarvo", [False, True], ids=["etumerkillinen", "itseisarvo"])
def test_vienti_ei_koskaan_yliarvioi_vapaata_tilaa(itseisarvo):
    """Samat tapaukset kuin palvelimella (kuormatila-kortti): muu kuorma −30…24 A × laturi 0, 6, 10 ja 16 A. Mittari näyttää summan etumerkillisenä tai itseisarvona."""
    n = 0
    for puolikas in range(-60, 49):
        muu = puolikas / 2
        for laturi in (0, 6, 10, 16):
            summa = muu + laturi
            p = _laske([abs(summa) if itseisarvo else summa, 0, 0], laturi)
            assert p["syy"] != "mittari_ei_vastaa"
            assert p["muu_a"] >= muu - 0.06, (muu, laturi, p)
            if p["tavoite_a"] >= 6:
                assert muu + p["tavoite_a"] <= 23.001, (muu, laturi, p)   # 25 − 2
            n += 1
    assert n == 109 * 4


def test_vienti_ei_pudota_laturia_eika_sahaa():
    """Aurinkokodin vaihe vaihtaa suuntaa: ennen laturi pomppi 6 A:n ja täyden virran väliä."""
    k, d = uusi()
    w = Maailma(k, d, muu=(-16.4, 1, 1))
    w.aja(5)
    komennot = 0
    for i in range(60):
        w.muu = [-16.4 if i % 2 else -15.6, 1, 1]      # laturin 16 A:n kanssa verkosta −0,4 tai 0,4 A
        komennot += len(w.kierros())
    assert w.virta() == 16 and komennot == 0


def test_suuri_vienti_kuormittaa_sulaketta():
    """🔴 Itseisarvo, ei nolla: 20 A vientiä on sulakkeelle 20 A, vaikka laturi on pois päältä."""
    assert _laske([-20, 0, 0], 0)["muu_a"] == 20
    assert _laske([-20, 0, 0], 0)["tavoite_a"] == 3


def test_raskain_vaihe_ratkaisee_viennin_aikana():
    p = _laske([-4, -4, 14.15 + 6], 6, virta=6.0)
    assert p["tavoite_a"] == 8 and p["rajaava_vaihe"] == 3      # 25 − 2 − 14,15


def test_negatiivinen_kokonaisteho_on_yha_minimi():
    """🔴 Kokonaistehon vienti voi peittää yhden vaiheen ylikuorman: ei nostoa."""
    p = _laske([-500.0], 16, vaiheet=(1,))
    assert p["syy"] == "mittari_ei_vastaa" and p["virta"] == 6


def test_negatiivinen_laturin_teho_ei_kelpaa():
    r = _laske([10, 10, 10], -1)
    assert r["syy"] == "ei_laturin_tehoa" and r["virta"] == 6


def test_vanha_vientilukema_on_yha_minimi():
    k, d = uusi()
    w = Maailma(k, d, muu=(-20, 1, 1), ika=61)
    w.kierros()
    assert w.virta() == 6 and k.a[V]["tila"] == "mittari_ei_vastaa"


# ── ☀️ Pelkkä kokonaisteho: yksivaiheinen laturi kodissa, joka voi syöttää verkkoon (1.1.2027) ──

TEHO = "sensor.talo_power"


def _teho_koti(vienti, muu, virta=6.0, muisti=None):
    """Laturi L1:ssä, mittarina vain kokonaisteho (vaiheiden summa). `vienti` = palvelimen tieto, "puuttuu" = vanha palvelin."""
    a = {"mittari_teho": TEHO, "laturi_teho": "sensor.eve_power", "laturin_vaiheet": [1], "paasulake_a": 25, "marginaali_a": 2, "min_a": 6, "max_a": 16}
    if vienti != "puuttuu":
        a["vienti"] = vienti
    k, d = K.KuormaHallinta(), {V: {**VIRTA, "arvo": virta, "tila": str(virta)}, S: dict(KYTK)}
    k.aseta(V, S, "kh-1", 1, "2099-01-01T00:00:00Z", a, d[V], d[S], T)
    if muisti:
        k.a[V]["muisti"].update(muisti)
    return k, d, {"muu": list(muu), "t": T}


def _aja_teho(k, d, tila, kierroksia=40):
    """Palauttaa suurimman L1:n virran ja laturin suurimman virran."""
    l1 = laturi = 0.0
    for _ in range(kierroksia):
        tila["t"] += 5

        def lukema(e, _laji):
            a = d[V]["arvo"] if d[S]["tila"] == "on" else 0.0
            return (230.0 * (a if e == "sensor.eve_power" else sum(tila["muu"]) + a), 1.0)
        for laji, _e, arvo in k.tick(tila["t"], d.get, lukema, lambda e: {}):
            if laji == "virta":
                d[V] = {**d[V], "arvo": arvo, "tila": str(arvo)}
            else:
                d[S] = {**d[S], "tila": arvo}
        a = d[V]["arvo"] if d[S]["tila"] == "on" else 0.0
        l1, laturi = max(l1, abs(tila["muu"][0] + a)), max(laturi, a)
    return l1, laturi


@pytest.mark.parametrize("vienti", [True, None, "false", 0, "puuttuu"])
def test_kokonaisteho_ei_nosta_kun_koti_voi_syottaa(vienti):
    """🔴 L1 +20, L2 −12, L3 −12 A, laturi L1:ssä 6 A: summa 2 A, ennen laturi nousi 16 A:iin ja L1 36 A:iin. Vain `vienti: false` sallii noston."""
    k, d, tila = _teho_koti(vienti, (20, -12, -12))
    l1, laturi = _aja_teho(k, d, tila)
    assert laturi == 6 and l1 == 26
    assert k.a[V]["tila"] == "ei_vaihevirtoja_vienti" and k.rajoite(V) == {"pysaytetty": False, "ampeerit": 6.0}


def test_kokonaisteho_laskee_heti_taydesta_virrasta():
    k, d, tila = _teho_koti(True, (5, -2, -1), virta=16.0)
    _aja_teho(k, d, tila, 1)
    assert d[V]["arvo"] == 6


def test_koti_ilman_syottoa_ennallaan():
    k, d, tila = _teho_koti(False, (3, 1, 1))
    l1, laturi = _aja_teho(k, d, tila)
    assert laturi == 16 and l1 == 19 and k.a[V]["tila"] == "tasapaino"


def test_kaksi_negatiivista_lukemaa_muistetaan():
    """🔴 Palvelin ei tiennyt syötöstä, mutta kokonaisteho kävi miinuksella: pienin virta siitä eteenpäin, myös käynnistyksen yli, ei ikuisesti."""
    k, d, tila = _teho_koti(False, (1, -12, -12))
    _aja_teho(k, d, tila, 2)
    tila["muu"] = [18, -12, -12 + 0.5]
    k2 = K.KuormaHallinta(k.talteen())
    l1, laturi = _aja_teho(k2, d, tila)
    assert laturi == 6 and l1 == 24
    k3, d3, t3 = _teho_koti(False, (3, 1, 1), muisti={"vienti_nahty": T - 500 * 86400})
    assert _aja_teho(k3, d3, t3)[1] == 16


def test_yksi_miinuslukema_pitaa_vuorokauden():
    """🔴 Yksi miinus: pienin virta vuorokauden ajan, sitten taas täysi virta. Ei 400 päivän muistoa."""
    k, d, tila = _teho_koti(False, (3, -12, -12), virta=16.0)
    _aja_teho(k, d, tila, 1)
    assert d[V]["arvo"] == 6 and "vienti_nahty" not in k.a[V]["muisti"]
    tila["muu"] = [3, 1, 1]
    assert _aja_teho(k, d, tila)[1] == 6
    tila["t"] += K.PITO_S
    k.a[V]["voimassa_asti"] = tila["t"] + H
    assert _aja_teho(k, d, tila)[1] == 16


@pytest.mark.parametrize("vali", [None, 30, 120], ids=["yksi_alussa", "30_s_valein", "2_min_valein"])
def test_harva_miinus_ei_ylita_sulaketta(vali):
    """🔴 Katselmus: L1:llä 18 A, L2 ja L3 syöttävät, kokonaisteho käy miinuksella harvoin. Ennen miinus ei koskaan kirjautunut ja L1 oli 34 A. 60 min, 0 s yli 25 A."""
    k, d, tila = _teho_koti(False, (18, -12, -12), virta=16.0)
    yli = 0
    for i in range(720):
        s = 5 * i
        miinus = s == 0 if vali is None else s % vali == 0

        def lukema(e, _laji, miinus=miinus):
            a = d[V]["arvo"] if d[S]["tila"] == "on" else 0.0
            return ((230.0 * a) if e == "sensor.eve_power" else -300.0 if miinus else 230.0 * (-6 + a), 0.0)
        for laji, _e, arvo in k.tick(T + s, d.get, lukema, lambda e: {}):
            if laji == "virta":
                d[V] = {**d[V], "arvo": arvo, "tila": str(arvo)}
            else:
                d[S] = {**d[S], "tila": arvo}
        yli += 5 * (18 + (d[V]["arvo"] if d[S]["tila"] == "on" else 0) > 25)
    assert yli == 0 and ("vienti_nahty" in k.a[V]["muisti"]) is (vali is not None)


@pytest.mark.parametrize("lukemat, nahty", [
    ([(-500, 0), (-500, 5)], True), ([(-500, 0), (300, 5), (-500, 10)], True), ([(-500, 0), (-500, 1)], False), ([(-500, 0), (-500, 1), (-500, 2)], True),
    ([(-500, 0), (-500, 6 * 24 * H)], True), ([(-500, 0), (-500, 8 * 24 * H)], False), ([(-5, 0), (-5, 5)], False), ([(-500, 10), (-500, 5)], False)],
    ids=["kaksi", "plussa_ei_nollaa", "sama_lukema", "kolmas_eri", "viikon_sisalla", "liian_pitka_vali", "kohina", "vanhempi_kuva"])
def test_miinuslukema(lukemat, nahty):
    m = {}
    for w, t in lukemat:
        K.miinuslukema(m, w, T + t)
    assert ("vienti_nahty" in m) is nahty


def test_vanha_miinuslukema_ei_todista():
    k, d, tila = _teho_koti(False, (1, -12, -12))
    for i in range(3):
        k.tick(T + 5 * i, d.get, lambda e, _laji=None: (-500.0 if e == TEHO else 0.0, 61.0), lambda e: {})
    assert not {"vienti_nahty", "miinus"} & set(k.a[V]["muisti"])


@pytest.mark.parametrize("ennen, lisa, laturi", [
    (False, {"vienti": False}, 6), (False, {"vienti": False, "vienti_nollattu": T}, 16), (True, {"vienti": False}, 16), (False, {"vienti": True, "vienti_nollattu": T}, 6),
    (False, {"vienti": False, "vienti_nollattu": True}, 6), (False, {"vienti": False, "vienti_nollattu": "1"}, 6)],
    ids=["uusinta_ei_nollaa", "kayttajan_nollaus", "palvelimen_tieto_vaihtui", "ei_ilman_falsea", "ei_totuusarvo", "ei_merkkijono"])
def test_muistin_nollaus(ennen, lisa, laturi):
    """🧹 Nollaus vain palvelimen uudesta tiedosta tai käyttäjän nollauksesta, ja sama nollaus vain kerran."""
    k, d, tila = _teho_koti(ennen, (1, -12, -12))
    _aja_teho(k, d, tila, 2)
    assert k.a[V]["muisti"]["vienti_nahty"] and k.a[V]["muisti"]["miinus"]
    a = {"mittari_teho": TEHO, "laturi_teho": "sensor.eve_power", "laturin_vaiheet": [1], "paasulake_a": 25, "min_a": 6, "max_a": 16, **lisa}
    k.aseta(V, S, "kh-1", 2, "2099-01-01T00:00:00Z", a, d[V], d[S], tila["t"])
    tila["muu"] = [3, 1, 1]
    assert _aja_teho(k, d, tila)[1] == laturi
    if laturi == 16:
        tila["muu"] = [1, -12, -12]
        _aja_teho(k, d, tila, 2)
        k.aseta(V, S, "kh-1", 3, "2099-01-01T00:00:00Z", a, d[V], d[S], tila["t"])
        assert k.a[V]["muisti"]["vienti_nahty"]


@pytest.mark.usefixtures("hetken_lukema")
def test_oma_tauko_paattyy_pienimpaan_virtaan():
    """Raja ei saa jättää omaa taukoa pysyväksi."""
    k, d, tila = _teho_koti(True, (24, 0, 0))
    _aja_teho(k, d, tila, 3)
    assert d[S]["tila"] == "off"
    tila["muu"] = [2, 0, 0]
    assert _aja_teho(k, d, tila, 20)[1] == 6 and d[S]["tila"] == "on"


def test_vaihemittaus_ei_valita_viennista():
    """Kolme vaihevirtaa kertoo laturin vaiheen kuorman: sääntö ei rajaa."""
    k, d = uusi(vienti=True, laturin_vaiheet=[1])
    d[V] = {**d[V], "arvo": 6.0, "tila": "6"}
    Maailma(k, d, muu=(3, -12, -12), vaiheet=(0,)).aja(30)
    assert d[V]["arvo"] == 16


def test_satunnaiset_kodit():
    """🔴 20 000 kotia: syöttö mahdollinen → ei koskaan yli pienimmän virran; ei syöttöä → laturin vaihe ei ylitä sulaketta."""
    import random
    s = random.Random(20270101)
    for _ in range(20000):
        muu = [s.uniform(-24, 24) for _ in range(3)]
        virta, paalla = s.randint(6, 16), s.random() > 0.15
        oma = virta if paalla else 0
        vienti = s.random() > 0.5
        if not vienti:
            muu = [abs(x) for x in muu]
        m = {"vienti": vienti, **({"ylos_alkaen": T - 60} if s.random() > 0.5 else {}), **({} if paalla else {"pysaytti": "kuorma", "paluu_alkaen": T - 60})}
        r = {"muisti": m, "jannite_v": 230.0, "min_a": 6.0, "max_a": 16.0, "laturin_vaiheet": [1], "paasulake_a": 25.0, "marginaali_a": 2.0, "nosto_askel_a": 2.0}
        p = K.laske(r, {"mittari": [((sum(muu) + oma) * 230, 1.0)], "laturi": [(oma * 230.0, 1.0)]}, paalla, float(virta), None, T)
        uusi_a = p["virta"] if p["virta"] is not None else virta
        if vienti:
            assert p["tavoite_a"] is None or p["tavoite_a"] <= 6
            assert not paalla or p["kytke"] is False or uusi_a == 6
            assert p["kytke"] is not True or p["virta"] == 6
        elif p["tavoite_a"] is not None and p["tavoite_a"] >= 6:
            assert muu[0] + p["tavoite_a"] <= 23.001


def test_vanhan_version_tallenne_on_epaselva():
    """🔴 Päivitys: tallennetuista asetuksista puuttuu tieto syötöstä → pienin virta, kunnes palvelin lähettää uudet."""
    k, d, tila = _teho_koti(False, (3, 1, 1))
    del k.a[V]["muisti"]["vienti"]
    assert _aja_teho(K.KuormaHallinta(k.talteen()), d, tila)[1] == 6


# ── Lepäävä laturi (Niko 1.1.2027): Zigbee raportoi vain muutoksista, joten 0 vanhenee ilman vikaa ──
def _lepo(k, mittari, laturi, virta=6.0, laji="teho", nyt=T, vaiheet=(1, 2, 3)):
    r = {**k.a[V], "laturin_vaiheet": list(vaiheet)}
    return K.laske(r, {"mittari": [(x, 1.0) for x in mittari], "laturi": laturi, "laturi_laji": laji}, True, virta, None, nyt)


def test_lepaava_laturi_ei_ole_vika():
    k, _ = uusi()
    p = _lepo(k, [1.6, 0.8, 0.7], [(0.0, 7200.0)])
    assert p["syy"] == "tasapaino" and p["virta"] is None and p["kytke"] is None and p["muu_a"] == 1.6
    assert _lepo(uusi()[0], [1, 1, 1], [(0.0, 900.0)] * 3, laji="vaiheet")["syy"] == "tasapaino"


def test_lepaava_laturi_menee_pienimpaan_eika_nouse():
    k, _ = uusi()
    assert _lepo(k, [1, 1, 1], [(0.0, 900.0)], virta=16.0)["virta"] == 6
    for i in range(60):
        assert _lepo(k, [1, 1, 1], [(0.0, 1.0 if i % 9 == 0 else 900.0)], nyt=T + i * 5)["virta"] is None
    for i in range(12):                                   # laturi raportoi saman nollan: virta ei käy ylhäällä
        assert _lepo(k, [1, 1, 1], [(0.0, 1.0)], nyt=T + 400 + i * 5)["virta"] is None


def test_lepaavan_laturin_kanssa_ylikuorma_pysayttaa():
    k, _ = uusi()
    assert _lepo(k, [20, 1, 1], [(0.0, 900.0)])["kytke"] is None
    p = _lepo(k, [23.5, 1, 1], [(0.0, 900.0)])
    assert p["kytke"] is False and p["syy"] == "tauko_kuorma"


@pytest.mark.usefixtures("hetken_lukema")
def test_lataus_alkaa_ja_virta_nousee_kun_laturi_raportoi():
    k, _ = uusi()
    _lepo(k, [1, 1, 1], [(0.0, 900.0)])
    W6 = 6 * 230 * 3
    assert _lepo(k, [7, 7, 7], [(W6, 1.0)], nyt=T + 1)["syy"] == "nousu_odottaa"
    assert _lepo(k, [7, 7, 7], [(W6, 1.0)], nyt=T + 20)["virta"] > 6


def test_vanha_lukema_latauksen_aikana_tai_puuttuva_on_yha_vika():
    for lat in ([(4000.0, 900.0)], [(60.0, 900.0)], [(None, 900.0)], [(None, None)], [(-1.0, 900.0)], None, []):
        p = _lepo(uusi()[0], [7, 7, 7], lat, virta=16.0)
        assert p["syy"] == "ei_laturin_tehoa" and p["virta"] == 6, lat


def test_lepaava_laturi_ei_peita_mittarin_vikaa():
    k, _ = uusi()
    r = K.laske(k.a[V], {"mittari": [(1.0, 900.0)] * 3, "laturi": [(0.0, 900.0)], "laturi_laji": "teho"}, True, 16.0, None, T)
    assert r["syy"] == "mittari_ei_vastaa" and r["virta"] == 6


def _aloitus(muu, viive, kesto=900, nolla=900.0):
    """Auto alkaa ladata, kun laturin nolla on vanha. Laturi raportoi vasta `viive` s jälkeen (None = ei koskaan). Palauttaa (kytkennät, latausaika s, suurin vaihevirta)."""
    k, _ = uusi()
    r, kp, virta, kytk, lataa, huippu, alku = k.a[V], True, 6.0, 0, 0, 0.0, 0
    for t in range(0, kesto, 5):
        oma = virta if kp else 0.0
        tuore = viive is not None and t - alku >= viive
        lat = [(oma * 230 * 3, 1.0)] if tuore else [(0.0, nolla + t)]
        p = K.laske(r, {"mittari": [(muu + oma, 1.0)] * 3, "laturi": lat, "laturi_laji": "teho"}, kp, virta, None, T + t)
        huippu, lataa = max(huippu, muu + oma), lataa + (5 if kp else 0)
        virta = p["virta"] if p["virta"] is not None else virta
        if p["kytke"] is not None and p["kytke"] != kp:
            kp, kytk = p["kytke"], kytk + 1
            alku = t if kp else alku
    return kytk, lataa, huippu


def test_talvikuorma_ei_katko_latausta_vanhan_nollan_aikana():
    for muu in (8, 12, 14, 16):
        for viive in (2, 8, 30, None):
            kytk, lataa, huippu = _aloitus(muu, viive)
            assert kytk == 0 and lataa == 900 and huippu <= 23, (muu, viive, kytk, lataa, huippu)


def test_ylikuorma_vanhan_nollan_aikana_menee_tauolle_kerran():
    for muu in (18, 21):
        for viive in (8, None):
            kytk, lataa, _ = _aloitus(muu, viive)
            assert kytk == 1 and lataa <= 10, (muu, viive, kytk, lataa)


def test_aikataulu_ei_nosta_lepaavaa_laturia():
    assert _lepo(uusi()[0], [1, 1, 1], [(0.0, 900.0)])["tavoite_a"] == 6


def _paluu(muu, viive, kesto=900, muutos=None, auton_vaiheet=3):
    """Aikasarja 5 s askelin: talossa `muu` A vaihetta kohden, ja laturin oma tehoraportti tulee `viive` s kytkennän jälkeen (siihen asti se näyttää nollaa).
    Ensin lyhyt ylikuorma vie latauksen tauolle. Palauttaa (kytkennät ensimmäisen tauon jälkeen, latausaika s, syyt, muisti)."""
    k, _ = uusi()
    r, kp, virta, kytk, lataa, syyt, alku = k.a[V], True, 6.0, 0, 0, [], -999
    for t in range(0, kesto + 30, 5):
        talo = muu + 8 if t < 20 else (muutos(t) if muutos else muu)
        oma = virta if kp else 0.0
        teho = oma * 230 * auton_vaiheet if t - alku >= viive else 0.0
        p = K.laske(r, {"mittari": [(talo + (oma if i < auton_vaiheet else 0.0), 1.0) for i in range(3)], "laturi": [(teho, 1.0)], "laturi_laji": "teho"}, kp, virta, None, T + t)
        syyt.append(p["syy"])
        lataa += 5 if kp and t >= 30 else 0
        virta = p["virta"] if p["virta"] is not None else virta
        if p["kytke"] is not None and p["kytke"] != kp:
            kp = p["kytke"]
            kytk += 1 if t >= 30 else 0
            alku = t if kp else alku
    return kytk, lataa, syyt, r["muisti"]


@pytest.mark.usefixtures("hetken_lukema")
def test_myohainen_raportti_ei_pysayta_paluuta():
    """Talon kuorma 16 A ja laturin raportti 15–30 s myöhässä. 16 + 6 A mahtuu 23 A:n rajaan, mutta ennen 2.1.2027 auton alkava virta näytti talon kuormalta ja
    lataus pysähtyi heti uudelleen (23–37 kytkentää 15 minuutissa, lykkäyksen kanssa kuusi). Paluun jälkeen laturi on levossa, kunnes se raportoi itse."""
    for viive in (15, 20, 30):
        kytk, lataa, syyt, m = _paluu(16, viive)
        assert kytk == 1 and lataa >= 800 and "paluu_tauolla" not in syyt and not m.get("paluu_n"), (viive, kytk, lataa)


@pytest.mark.usefixtures("hetken_lukema")
def test_kasvava_paluuviive_yksivaiheinen_auto():
    """Yksivaiheinen auto kolmivaiheiseksi asetetussa laturissa, talossa 14 A: laturin teho jaetaan kolmelle vaiheelle, joten L1:n muu kuorma näyttää 18 A:lta heti,
    kun laturi raportoi, ja lataus pysähtyy. Paluu itse täytti sulakkeen: seuraava paluu 5, 10, 20 ja enintään 30 minuutin päästä."""
    kytk, _, syyt, m = _paluu(14, 5, auton_vaiheet=1)
    assert kytk <= 6 and "paluu_tauolla" in syyt and m["paluu_n"] >= 2, (kytk, m.get("paluu_n"))
    kytk, _, syyt, m = _paluu(14, 5, kesto=3 * 3600, auton_vaiheet=1)
    assert kytk <= 2 * (3 + 3 * 3600 // K.PALUUKIELTO_MAX_S) and m["paluu_n"] == 4    # lykkäys kasvaa 5, 10, 20, 30 min eikä siitä yli


@pytest.mark.usefixtures("hetken_lukema")
def test_nopea_raportti_ei_lykkaa_paluuta():
    kytk, lataa, syyt, m = _paluu(12, 0)
    assert kytk == 1 and lataa >= 800 and "paluu_tauolla" not in syyt and not m.get("paluu_n")


@pytest.mark.usefixtures("hetken_lukema")
def test_talon_oma_kuorma_ei_ole_paluun_syy():
    """Heti paluun jälkeen kiuas päälle (+10 A): tauko on talon kuormaa, ei paluun aiheuttama. Kun kiuas sammuu, lataus jatkuu tavallisella viiveellä."""
    kytk, _, syyt, m = _paluu(12, 0, kesto=600, muutos=lambda t: 22 if 70 <= t < 200 else 12)
    assert "paluu_tauolla" not in syyt and not m.get("paluukielto_asti") and kytk == 3 and syyt[-1] in ("tasapaino", "nosto", "nousu_odottaa")


def test_lykkays_purkautuu_kun_talon_kuorma_laskee():
    kytk, lataa, syyt, m = _paluu(16, 20, kesto=900, muutos=lambda t: 16 if t < 200 else 8)
    assert syyt.count("paluu_tauolla") < 40 and not m.get("paluukielto_asti") and lataa >= 600, (kytk, lataa, syyt.count("paluu_tauolla"))


@pytest.mark.usefixtures("hetken_lukema")
def test_lykkays_vaaralla_kellolla_paattyy_ja_laskuri_nollautuu_pitkan_latauksen_jalkeen():
    k, _ = uusi()
    r = k.a[V]
    r["muisti"].update({"pysaytti": "kuorma", "paluukielto_asti": T + 3 * 365 * 86400, "paluukielto_muu": 3.0, "paluu_n": 3})
    lk = {"mittari": [(3.0, 1.0)] * 3, "laturi": [(0.0, 1.0)], "laturi_laji": "teho"}
    assert K.laske(r, lk, False, 6.0, None, T)["syy"] == "palaamassa" and not r["muisti"]["paluukielto_asti"]
    r["muisti"].update({"pysaytti": None, "palattu": T, "paluu_n": 2})
    lk = {"mittari": [(9.0, 1.0)] * 3, "laturi": [(6 * 690.0, 1.0)], "laturi_laji": "teho"}
    K.laske(r, lk, True, 6.0, None, T + K.PALUUKIELTO_MAX_S + 1)
    assert r["muisti"]["paluu_n"] == 0
