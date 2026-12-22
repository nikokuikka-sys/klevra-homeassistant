"""Lisälasku kulutuksen mukaan (klevra-home docs/suunnitelmat/kulutuksen-huomiointi-1222.md): vain kalliilla jaksolla, mitatulla teholla ja rajojen sisällä."""
import importlib.util
import pathlib

import pytest

KANSIO = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra"
spec = importlib.util.spec_from_file_location("lammitysaikataulu", KANSIO / "lammitysaikataulu.py")
L = importlib.util.module_from_spec(spec)
spec.loader.exec_module(L)

T, H, M = 1_765_000_000, 3600, 60
EID, KV, W = "climate.olohuone", "water_heater.vesi", "sensor.pumppu_teho"
LISA = {"kynnys_w": 200, "max_c": 1.5, "alaraja_c": 18}


class Koti:
    """Laite, joka tottelee komentoja, ja tehomittari."""

    def __init__(self, eid=EID, lisa=LISA, jaksot=None, tavoite=21.0, teho=800.0, **laite):
        self.eid, self.teho, self.komennot = eid, teho, []
        kv = eid == KV
        self.laite = {"domain": eid.split(".")[0], "tila": "heat", "temperature": 23.0, "min_temp": 5, "max_temp": 65,
                      "hvac_modes": ["off", "heat"], "preset_modes": [], "preset_mode": None, **laite}
        self.jaksot = jaksot or [{"alku": L.iso(T), "tila": "kayttovesi" if kv else "lammitys", "tavoite": tavoite, "kallis": True}]
        self.a, self.lisa = L.LammitysAikataulut(), lisa
        self.laheta(T)

    def laheta(self, nyt, versio=1, jaksot=None):
        self.a.aseta(self.eid, "kh", versio, L.iso(T + 30 * H), jaksot or self.jaksot, self.laite, nyt, None, W if self.lisa else None, self.lisa)

    def aja(self, alku, loppu):
        """30 s välein; palauttaa jakson aikana asetetut lämmöt."""
        n = len(self.komennot)
        for t in range(int(alku), int(loppu), 30):
            for laji, _e, arvo in self.a.tick(T + t, lambda e: self.laite, lambda e: self.teho if e == W else None):
                if laji in ("lampo", "wh_lampo"):
                    self.komennot.append(arvo)
                    self.laite = {**self.laite, "temperature": arvo}
        return self.komennot[n:]


def test_portaat_10_min_sitten_30_min_valein_enintaan_1_5():
    k = Koti()
    assert k.aja(0, 10 * M) == [21.0]
    assert k.aja(10 * M, 11 * M) == [20.5]
    assert k.aja(11 * M, 40 * M) == []
    assert k.aja(40 * M, 41 * M) == [20.0]
    assert k.aja(41 * M, 5 * H) == [19.5]
    assert k.a.kuvaus(T + 5 * H)["aikataulut"][0]["lisalasku_c"] == 1.5 and not k.a.a[EID].get("tauko_asti")   # oma lasku ei ole käsin-muutos


@pytest.mark.parametrize("teho", [None, 0.0, 200.0])
def test_ei_kulutusta_tai_ei_lukemaa_ei_porrasta(teho):
    assert Koti(teho=teho).aja(0, 3 * H) == [21.0]


def test_katkonainen_lukema_aloittaa_viiveen_alusta():
    k = Koti()
    k.aja(0, 9 * M)
    k.teho = None
    k.aja(9 * M, 10 * M)
    k.teho = 800.0
    assert k.aja(10 * M, 19 * M) == [] and k.aja(19 * M, 21 * M) == [20.5]


def test_ei_ilman_asetusta_eika_muulla_kuin_kalliilla():
    assert Koti(lisa=None).aja(0, 3 * H) == [21.0]
    assert Koti(jaksot=[{"alku": L.iso(T), "tila": "lammitys", "tavoite": 21.0}]).aja(0, 3 * H) == [21.0]


def test_palautus_kun_kallis_paattyy_ja_uusi_kallis_alkaa_alusta():
    j = [{"alku": L.iso(T), "tila": "lammitys", "tavoite": 21.0, "kallis": True}, {"alku": L.iso(T + H), "tila": "lammitys", "tavoite": 22.0},
         {"alku": L.iso(T + 2 * H), "tila": "lammitys", "tavoite": 21.0, "kallis": True}]
    k = Koti(jaksot=j)
    assert k.aja(0, H) == [21.0, 20.5, 20.0]
    assert k.aja(H, 2 * H) == [22.0]
    assert k.aja(2 * H, 2 * H + 5 * M) == [21.0]


def test_perakkainen_kallis_ja_uusi_suunnitelma_sailyttavat_portaat():
    j = [{"alku": L.iso(T + i * H), "tila": "lammitys", "tavoite": 21.0, "kallis": True} for i in range(3)]
    k = Koti(jaksot=j)
    k.aja(0, H)
    assert k.aja(H, H + 5 * M) == [20.0]
    k.laheta(T + H + 5 * M, 2, j[1:])
    assert k.aja(H + 5 * M, H + 6 * M) == [20.0]


def test_ei_alle_kayttajan_alarajan_eika_laitteen_minimin():
    assert min(Koti(tavoite=18.5).aja(0, 5 * H)) == 18.0
    assert min(Koti(min_temp=20.5).aja(0, 5 * H)) == 20.5


def test_kayttovesi_ei_koskaan_alle_50():
    k = Koti(eid=KV, tavoite=50.5, lisa={**LISA, "alaraja_c": 40}, tila="performance")
    assert min(k.aja(0, 5 * H)) == 50.0


def test_uusi_matalampi_tavoite_ei_alita_alarajaa():
    j = [{"alku": L.iso(T), "tila": "lammitys", "tavoite": 21.0, "kallis": True}, {"alku": L.iso(T + 2 * H), "tila": "lammitys", "tavoite": 18.5, "kallis": True}]
    k = Koti(jaksot=j)
    k.aja(0, 2 * H)
    assert k.aja(2 * H, 5 * H) == [18.0]


def test_kasin_muutos_keskeyttaa_portaat():
    k = Koti()
    k.aja(0, 15 * M)
    k.laite = {**k.laite, "temperature": 24.0}
    assert k.aja(15 * M, 2 * H) == [] and k.a.a[EID]["tauko_syy"] == "kasin_muutos"
    assert k.aja(2 * H, 2 * H + 16 * M) == [21.0]          # tauon jälkeen suunnitelman tavoite ilman vanhoja portaita


def test_poissa_oleva_laite_ei_saa_portaita():
    k = Koti()
    k.aja(0, 5 * M)
    k.laite = {**k.laite, "tila": "unavailable"}
    assert k.aja(5 * M, 2 * H) == []


def test_portaat_sailyvat_uudelleenkaynnistyksen_yli():
    k = Koti()
    k.aja(0, 11 * M)
    k.a = L.LammitysAikataulut(k.a.talteen())
    assert k.aja(11 * M, 40 * M) == [] and k.aja(40 * M, 41 * M) == [20.0]


@pytest.mark.parametrize("muutos", [{"kynnys_w": 5}, {"kynnys_w": 20000}, {"kynnys_w": "200"}, {"kynnys_w": float("nan")}, {"max_c": 2}, {"max_c": 0}, {"alaraja_c": None}])
def test_rajat(muutos):
    with pytest.raises(L.LammitysVirhe):
        Koti(lisa={**LISA, **muutos})


@pytest.mark.parametrize("teho", [None, "switch.x", "sensor.X y"])
def test_tehoanturi_pakollinen(teho):
    with pytest.raises(L.LammitysVirhe, match="lisalasku_ei_kelpaa"):
        L.LammitysAikataulut().aseta(EID, "kh", 1, L.iso(T + H), [{"alku": L.iso(T), "tila": "lammitys", "tavoite": 21}], Koti().laite, T, None, teho, LISA)


@pytest.mark.parametrize("edella_min", [1, 15])                # 1: viive kesken, 15: porras ehtinyt tulla väärällä kellolla
def test_edella_ollut_kello_ei_jumita_portaita(edella_min):
    k, mono = Koti(), 0
    for virhe, minuutit in ((5 * H, edella_min), (0, 30), (0, 45)):
        k.komennot = []
        for _ in range(minuutit * 2):
            for laji, _e, arvo in k.a.tick(T + mono + virhe, lambda e: k.laite, lambda e: 800.0, mono=mono):
                if laji == "lampo":
                    k.komennot.append(arvo)
                    k.laite = {**k.laite, "temperature": arvo}
            mono += 30
    assert k.komennot == ([20.5, 20.0] if edella_min == 1 else [20.0])
