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

    def virta(self):
        return self.d[V]["arvo"]

    def kp(self):
        return self.d[S]["tila"] == "on"

    def lukema(self, e):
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
    w.lukema = lambda e: (w.virta() if w.kp() else 0.0, w.ika) if e == "sensor.eve_l1" else w.lukema_alku(e)
    assert w.aja() == 16


def test_raskas_kuorma_rajoittaa_ja_laskee_heti():
    k, d = uusi()
    w = Maailma(k, d, muu=(3, 3, 3))
    w.aja(5)
    w.muu = [3, 3, 12]
    w.kierros()
    assert w.virta() == 11            # 25 − 2 − 12; heti, ei viivettä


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
    assert arvot[0] == 13 and arvot[-1] == 16 and arvot == sorted(arvot)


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


def test_palautus_vanhenemisessa_ja_poistossa():
    k, d = uusi()
    w = Maailma(k, d)
    d[V]["arvo"] = 12.0
    w.aja(3)
    assert k.a[V]["talteen"]["virta"] == 12.0
    toimet = k.poista(V)
    assert ("virta", V, 12.0) in toimet and V not in k.a
    k2, d2 = uusi()
    Maailma(k2, d2).aja(2)
    k2.a[V]["voimassa_asti"] = T + 1
    assert any(t[0] == "virta" for t in k2.tick(T + 100, lambda e: d2.get(e), lambda e: (1, 1), lambda e: {}))
    assert V not in k2.a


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
