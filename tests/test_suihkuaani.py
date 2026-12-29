"""🚿 Kovemmalle suihkun ajaksi (suihkuaani.py): säännöt ilman Home Assistantia. Kaiutin on tynkä, aika kulkee sekunteina."""
import importlib.util
import pathlib

import pytest

_spec = importlib.util.spec_from_file_location("klevra_suihkuaani", pathlib.Path(__file__).parent.parent / "custom_components/klevra/suihkuaani.py")
S = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(S)

A = S.asetukset({"paalla": True, "anturi": "sensor.kylpy_kosteus"})


class Koti:
    """Yksi kaiutin. `viive` = sekunteja komennosta tilaan."""

    def __init__(self, taso=40, a=A, muisti=None, viive=1):
        self.o, self.a, self.t, self.viive = S.Ohjain(muisti), a, 0, viive
        self.h = {"taso": taso, "mykka": False, "soi": True, "suihku": False, "sauna": None, "hiljaista": False, "halytys": False, "kuulutus": False, "varattu": False}
        self.komennot, self.tulossa, self.vastaa = [], [], True

    def aja(self, s, **h):
        self.h.update(h)
        for _ in range(s):
            self.t += 1
            for x in [x for x in self.tulossa if x[0] <= self.t]:
                self.tulossa.remove(x)
                self.h["taso"] = x[1]
            c = self.o.askel(self.t, self.h, self.a)
            if c is not None:
                self.komennot.append(c)
                if self.vastaa:
                    self.tulossa.append((self.t + self.viive, c))
        return self

    @property
    def taso(self):
        return self.h["taso"]


def test_nousee_portaittain_ja_palaa():
    k = Koti().aja(5)
    assert k.komennot == []
    k.aja(60, suihku=True)
    assert k.komennot == [45, 50, 55, 60] and k.taso == 60 and k.o.muisti == {"ennen": 40, "tavoite": 60}
    k.aja(60, suihku=False)
    assert k.komennot[4:] == [55, 50, 45, 40] and k.taso == 40 and k.o.muisti is None
    k.aja(60, suihku=True)
    assert k.taso == 60                                                    # seuraava suihku


def test_portaiden_vali():
    k = Koti().aja(1, suihku=True)
    ajat = []
    for _ in range(30):
        n = len(k.komennot)
        k.aja(1)
        if len(k.komennot) > n:
            ajat.append(k.t)
    assert len(ajat) == 4 and all(b - a >= S.PORRAS_S for a, b in zip(ajat, ajat[1:]))


@pytest.mark.parametrize("taso,loppu", [(40, 60), (60, 70), (68, 70), (70, 70), (85, 85)])
def test_enintaan(taso, loppu):
    k = Koti(taso).aja(60, suihku=True)
    assert k.taso == loppu and max(k.komennot, default=0) <= 70
    assert k.aja(60, suihku=False).taso == taso


@pytest.mark.parametrize("este,syy", [({"sauna": "sauna_paalla"}, "sauna_paalla"), ({"sauna": "sauna_ei_tietoa"}, "sauna_ei_tietoa"), ({"sauna": "huone_lampenee"}, "huone_lampenee"),
                                      ({"hiljaista": True}, "hiljaiset_tunnit"), ({"halytys": True}, "halytys"), ({"soi": False}, "musiikki_ei_soi"), ({"mykka": True}, "mykistetty"),
                                      ({"kuulutus": True}, "kuulutus"), ({"varattu": True}, "varattu")])
def test_ei_nosteta(este, syy):
    k = Koti().aja(120, suihku=True, **este)
    assert k.komennot == [] and k.o.syy == syy


def test_pois_paalta_ei_nosta():
    assert Koti(a={**A, "paalla": False}).aja(60, suihku=True).komennot == []


@pytest.mark.parametrize("hetki", [6, 60])
@pytest.mark.parametrize("syy", ["sauna_paalla", "sauna_ei_tietoa"])
def test_sauna_alkaa_kesken_noston(hetki, syy):
    k = Koti().aja(hetki, suihku=True)
    huippu = k.taso
    k.aja(60, sauna=syy)
    assert k.taso == 40 and max(k.komennot) <= max(huippu, 50) + 10 and k.o.syy == syy
    n = len(k.komennot)
    k.aja(3600)
    assert len(k.komennot) == n                                            # kosteus pysyy korkealla koko saunan ajan


def test_hiljaiset_tunnit_ja_musiikin_loppu_palauttavat():
    assert Koti().aja(60, suihku=True).aja(60, hiljaista=True).taso == 40
    k = Koti().aja(60, suihku=True).aja(S.HILJENI_S - 5, soi=False)
    assert k.taso == 60                                                    # kappaleiden väli
    assert k.aja(60).taso == 40
    assert k.aja(60, soi=True).taso == 60                                  # musiikki jatkui saman suihkun aikana


def test_enintaan_puoli_tuntia():
    k = Koti().aja(S.KATTO_S - 30, suihku=True)
    assert k.taso == 60
    assert k.aja(120).taso == 40 and k.o.syy == "aika_tayttyi"
    assert k.aja(3600).taso == 40


@pytest.mark.parametrize("oma", [30, 50, 58, 62, 80])
def test_oma_saato_kaiuttimen_napista(oma):
    k = Koti().aja(60, suihku=True)
    n = len(k.komennot)
    k.aja(300, taso=oma)
    assert k.taso == oma and len(k.komennot) == n and k.o.muisti is None
    assert k.aja(300, suihku=False).taso == oma
    k.aja(60, suihku=True)
    assert k.taso == max(oma, min(oma + 20, 70))                           # seuraavassa suihkussa taas


def test_oma_saato_kesken_noston_ei_huku_seuraavaan_portaaseen():
    k = Koti().aja(6, suihku=True)
    k.tulossa.clear()
    n = len(k.komennot)
    k.aja(120, taso=20)
    assert k.taso == 20 and len(k.komennot) == n


def test_oma_komento_lopettaa_heti():
    k = Koti().aja(7, suihku=True)
    k.o.kayttaja()
    n = len(k.komennot)
    assert len(k.aja(600).komennot) == n and k.o.syy == "oma_saato"


def test_ilmoitus_kesken_noston():
    k = Koti().aja(60, suihku=True)
    n = len(k.komennot)
    k.aja(30, kuulutus=True, taso=80)
    k.aja(8, kuulutus=False)
    k.aja(120, taso=60)
    assert len(k.komennot) == n and k.taso == 60 and k.o.nostettu
    assert k.aja(60, suihku=False).taso == 40


def test_ilmoitus_palauttaa_nostetun_tason_myohassa():
    k = Koti().aja(60, suihku=True)
    k.aja(5, kuulutus=True, taso=80)
    k.aja(20, kuulutus=False, taso=60, suihku=False)
    k.aja(40)
    k.tulossa.clear()
    assert k.o.nostettu or k.taso == 40
    k = Koti().aja(60, suihku=True).aja(3, kuulutus=True).aja(26, kuulutus=False, suihku=False)
    assert k.taso == 40 and k.o.nostettu                                   # palautus varmistetaan vielä
    assert k.aja(90, taso=60).taso == 40


def test_halytys_kesken_noston():
    k = Koti().aja(60, suihku=True)
    n = len(k.komennot)
    k.aja(300, halytys=True, taso=100)
    assert len(k.komennot) == n                                            # hälytyksen voimakkuuteen ei kosketa
    k.aja(120, halytys=False, taso=60)                                     # lisäosa palautti nostetun tason
    assert k.taso == 40 and k.aja(600).taso == 40                          # suihku jatkuu, mutta ääntä ei nosteta uudelleen


def test_mykistetty_saa_tasonsa_vasta_kun_aani_palaa():
    k = Koti().aja(60, suihku=True)
    n = len(k.komennot)
    assert len(k.aja(60, mykka=True).komennot) == n
    assert k.aja(60, mykka=False).taso == 40


def test_uudelleenkaynnistys():
    m = {"ennen": 40, "tavoite": 60}
    assert Koti(60, muisti=m).aja(60).taso == 40
    assert Koti(50, muisti=m).aja(20, suihku=True).taso == 40              # suihku yhä käynnissä: ensin entinen
    for oma in (40, 30, 75):
        k = Koti(oma, muisti=m).aja(60)
        assert k.taso == oma and k.komennot == [] and k.o.muisti is None
    k = Koti(None, muisti=m).aja(600)                                      # kaiutin palaa verkkoon myöhemmin
    assert k.o.nostettu and k.aja(60, taso=60).taso == 40
    for huono in ({}, {"ennen": 60, "tavoite": 40}, {"ennen": "a", "tavoite": 3}, [], None):
        assert not S.Ohjain(huono).nostettu


def test_katko_kesken_noston():
    k = Koti().aja(60, suihku=True).aja(300, taso=None, suihku=False)
    assert k.o.nostettu and k.aja(120, taso=60).taso == 40


def test_kaiutin_joka_pyoristaa():
    k = Koti(40)
    alkup, k.aja = k.aja, None

    def aja(s, **h):
        for _ in range(s):
            alkup(1, **h)
            h = {}
            k.tulossa = [(t, x if x % 10 == 0 else x - 2) for t, x in k.tulossa]
        return k
    aja(120, suihku=True)
    assert k.taso == 60 and k.o.nostettu
    aja(120, suihku=False)
    assert k.taso == 40 and not k.o.nostettu


def test_kaiutin_joka_ei_vastaa():
    k = Koti()
    k.vastaa = False
    k.aja(300, suihku=True)
    assert k.o.syy == "ei_vastaa" and not k.o.nostettu and len(k.komennot) <= S.YRITYKSIA
    k = Koti().aja(60, suihku=True)
    k.vastaa = False
    k.aja(600, suihku=False)
    assert k.o.nostettu                                                    # palautuksesta ei luovuta
    k.vastaa = True
    assert k.aja(200).taso == 40


def test_kokeilu():
    k = Koti()
    assert k.o.aloita(0, k.h, A, koe=True)
    k.aja(17)
    assert k.taso == 60
    k.aja(40)
    assert k.taso == 40 and not k.o.nostettu
    assert not Koti(70).o.aloita(0, {"taso": 70}, A, koe=True)


def test_palauta_napista():
    k = Koti().aja(60, suihku=True)
    k.o.palauta()
    assert k.aja(600).taso == 40


# ── Suihku kosteudesta ──

def alkoi(naytteet, nyt, akillinen, perus=None, loppu=0):
    x = [c for t, c in naytteet if t >= nyt - 300]
    return x[-1] - min(x) >= akillinen


def test_suihku_alkaa_ja_loppuu():
    s = S.Suihku(alkoi)
    assert not any(s.havainto(t * 60, 45) for t in range(10))
    assert s.havainto(660, 50)
    for i in range(1, 10):
        assert s.havainto(660 + i * 60, 50 + i * 3)
    assert not s.havainto(1300, 74.9)
    assert not s.havainto(1360, 75)


def test_suihku_loppuu_ilman_uutta_lukemaa():
    s = S.Suihku(alkoi)
    s.havainto(0, 45), s.havainto(60, 60)
    assert s.tarkista(60 + S.LOPPU_TASAINEN_S - 1) and not s.tarkista(60 + S.LOPPU_TASAINEN_S)


def test_vahvistuu_ilman_uutta_lukemaa_ja_vanhin_naytte_sailyy():
    nahty = []

    def hidas(naytteet, nyt, *_a):
        nahty.append([t for t, _c in naytteet])
        return nyt - naytteet[-1][0] >= 120
    s = S.Suihku(hidas)
    for t in (0, 60, 5000, 5060):
        s.havainto(t, 45)
        for m in range(t + 60, 5000 if t == 60 else 0, 60):
            s.luettu = m                                             # anturi on luettavissa, vaikka uutta lukemaa ei tule
    assert nahty[-1] == [60, 5000, 5060]
    assert not s.arvioi(5100) and s.arvioi(5180) and s.huippu_t == 5180


def test_anturikatko_aloittaa_nousun_alusta():
    s = S.Suihku(lambda n, *_a: n[-1][1] - n[0][1] >= 4)
    s.havainto(0, 45)
    assert not s.havainto(S.KATKO_S + 1, 60) and s.naytteet == [[S.KATKO_S + 1, 60]]
    s = S.Suihku(lambda n, *_a: n[-1][1] - n[0][1] >= 4)
    s.havainto(0, 45)
    assert not s.arvioi(S.KATKO_S + 1, None, 60) and s.naytteet == [[S.KATKO_S + 1, 60]]
    s = S.Suihku(lambda n, *_a: n[-1][1] - n[0][1] >= 4)
    s.havainto(0, 45)
    s.arvioi(S.KATKO_S, None, 45)
    assert s.naytteet == [[0, 45]]


def test_liike_vain_laskee_kynnysta():
    def nousu(x, liike):
        s = S.Suihku(alkoi)
        s.havainto(0, 45, liike)
        return s.havainto(60, 45 + x, liike)
    assert not nousu(0, 50) and not nousu(3, None) and nousu(3, 50) and nousu(4, None)
    assert not nousu(3, 60 - S.LIIKE_S - 1)


def test_mahdoton_kosteus_ohitetaan():
    s = S.Suihku(alkoi)
    s.havainto(0, 45)
    assert not s.havainto(60, 655) and len(s.naytteet) == 1


def _l(laji, tila, **a):
    return {"laji": laji, "tila": tila, **a}


def _vahti(kierrokset, askel=60):
    """[(minuutteja, lähteet)] → viimeinen syy."""
    v, nyt, syy = S.Saunavahti(), 0., None
    for minuutit, lahteet in kierrokset:
        for _ in range(minuutit):
            nyt += askel
            syy = v.arvioi(nyt, lahteet)
    return syy


def test_saunavahti():
    kiuas, pois = {"k": _l("kiuas", "paalla")}, {"k": _l("kiuas", "pois")}
    kuuma = {"m": _l("valittu", "paalla", kuuma=True, tuore=True)}
    lammin = {"m": _l("valittu", "paalla", kuuma=False, tuore=True)}               # nousee nopeasti, mutta ei vielä kuuma
    viilea, vanha, kadonnut = ({"m": _l("valittu", t, kuuma=False, tuore=u)} for t, u in (("pois", True), ("pois", False), (None, False)))
    assert _vahti([(300, {})]) == _vahti([(300, {"a": _l("arvattu", "pois")})]) == "sauna_ei_mittaria"
    assert _vahti([(5, kiuas), (179, {})]) == "sauna_paalla" and _vahti([(5, kiuas), (180, {})]) == "sauna_ei_mittaria"      # lähde katosi
    harva = {"m": _l("valittu", None, vanha=True)}
    assert _vahti([(200, viilea), (300, harva)]) == "sauna_mittari_harva" and _vahti([(200, viilea), (300, harva), (1, viilea)]) is None
    assert _vahti([(180, pois)]) == "sauna_seurataan" and _vahti([(181, pois)]) is None
    assert _vahti([(200, pois), (1, kiuas), (179, pois)]) == "sauna_paalla" and _vahti([(200, pois), (1, kiuas), (180, pois)]) is None
    assert _vahti([(5, kiuas | kuuma), (19, pois | viilea)]) == "sauna_paalla" and _vahti([(5, kiuas | kuuma), (20, pois | viilea)]) is None
    assert _vahti([(5, kiuas | kuuma), (30, pois | vanha)]) == _vahti([(5, kiuas | lammin), (30, pois | viilea)]) == _vahti([(5, kiuas | viilea), (30, pois | viilea)]) == "sauna_paalla"
    assert _vahti([(5, kuuma), (9, viilea), (5, kiuas | viilea), (30, viilea)]) == "sauna_paalla"                       # uusi lämmitys
    assert _vahti([(5, kuuma), (2, viilea), (5, kiuas | viilea), (30, viilea)]) is None                                  # termostaatin tauko
    assert _vahti([(5, kuuma), (1, kadonnut)]) == "sauna_ei_tietoa" and _vahti([(5, kuuma), (1, kadonnut), (30, viilea)]) == "sauna_seurataan"
    assert _vahti([(200, viilea | {"a": _l("arvattu", None), "k": _l("kiuas", None)})]) is None                          # valittu mittari riittää
    assert _vahti([(200, pois | {"a": _l("arvattu", None)})]) == "sauna_ei_tietoa"
    assert _vahti([(200, viilea), (1, viilea | {"a": _l("arvattu", "paalla")})]) == "sauna_paalla"
    assert _vahti([(200, pois), (1, pois | viilea)]) == "sauna_seurataan"                                                # uusi mittari


def test_saunavahdin_katko_ja_laite():
    v, pois = S.Saunavahti(), {"k": _l("kiuas", "pois")}
    for i in range(181):
        syy = v.arvioi(i * 60., pois)
    assert syy is None and v.arvioi(180 * 60. + S.SEURANTAKATKO_S, pois) is None
    assert v.arvioi(180 * 60. + 2 * S.SEURANTAKATKO_S + 1, pois) == "sauna_seurataan" and v.laite is None
    v.arvioi(1, pois | {"x": _l("arvattu", None)})
    assert v.laite == "x"
    v.arvioi(2, pois | {"x": _l("arvattu", None), "y": _l("arvattu", "paalla")})
    assert v.laite == "y"


def test_nopea_lampeneminen():
    assert S.nousi([[0, 20], [600, 23]], 600) and not S.nousi([[0, 20], [600, 22.9]], 600)
    assert not S.nousi([[0, 20], [1500, 23]], 1500) and not S.nousi([[0, 25], [600, 20]], 600) and not S.nousi([], 0)


# ── Asetukset ──

def test_asetukset():
    assert S.asetukset({}) == S.OLETUS and S.OLETUS["paalla"] is False
    assert S.asetukset({"lisaa": 10}, A)["paalla"] is True
    for x in ({"paalla": True}, {"lisaa": 41}, {"lisaa": True}, {"lisaa": 10.5}, {"enintaan": 101}, {"tunnistus": "melu"}, {"anturi": "switch.x"}, {"muu": 1}, None, {"paalla": 1}):
        with pytest.raises(S.SuihkuaaniVirhe):
            S.asetukset(x)
