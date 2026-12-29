"""🎵 Musiikki kotiin tullessa: säännöt ja saapumisen tunnistus (Niko 29.12.2026). Soitto: tests_ha/test_tulomusiikki_ha.py."""
import json

import pytest

from test_silta import _lataa

M, T, K = _lataa("musiikkiajastus"), _lataa("tulomusiikki"), _lataa("kotipoissasaannot")

NYT = 1_798_500_000.0


def tulo(**x):
    return {"paalla": True, "aloitus": "ovi", "tunnistin": "binary_sensor.ulko_ovi", "alku": "07:00", "loppu": "22:00", "kuka": [], "lista": {"uri": "library://playlist/1", "nimi": "Ilta"},
            "sekoita": True, "kohteet": [{"id": "media_player.olohuone", "taso": 25}], "nousu_s": 10, "lopeta_min": None, **x}


def test_muoto():
    t = T.puhdista_tulo(tulo())
    assert t == tulo() and T.puhdista_tulo(tulo(aloitus="heti"))["tunnistin"] is None and T.puhdista_tulo({k: v for k, v in tulo().items() if k != "paalla"})["paalla"] is False
    a = T.ajastukseksi(t)
    assert M.puhdista(a) and a["vara"] is False and a["voimistuu"] is True and T.ajastukseksi({**t, "nousu_s": 0})["voimistuu"] is False


@pytest.mark.parametrize("muutos,syy", [({"aloitus": "x"}, "tulo_ei_kelpaa"), ({"tunnistin": None}, "tunnistin_puuttuu"), ({"tunnistin": "light.x"}, "tunnistin_puuttuu"), ({"alku": "7"}, "kello_ei_kelpaa"), ({"kuka": "joku"}, "tulo_ei_kelpaa"), ({"kuka": ["a b"]}, "tulo_ei_kelpaa"), ({"kuka": [1]}, "tulo_ei_kelpaa"),
                                        ({"lista": {}}, "lista_ei_kelpaa"), ({"kohteet": []}, "kaiuttimet_puuttuvat"), ({"nousu_s": 7}, "tulo_ei_kelpaa"), ({"nousu_s": True}, "tulo_ei_kelpaa"), ({"lopeta_min": 5}, "tulo_ei_kelpaa")])
def test_kelvoton(muutos, syy):
    with pytest.raises(M.AjastusVirhe, match=syy):
        T.puhdista_tulo(tulo(**muutos))


def test_levylla():
    """Oletus on pois. Rikkinäinen osa ei vie herätyksiä."""
    m = M.Musiikkiajastus()
    assert m.tulo is None and m.lahto_pysayta is False
    m.tulo, m.lahto_pysayta = T.puhdista_tulo(tulo()), True
    m = M.Musiikkiajastus(json.loads(json.dumps(m.talteen())))
    assert m.tulo == tulo() and m.lahto_pysayta is True
    assert M.Musiikkiajastus({"tulo": {"x": 1}, "lahto_pysayta": "x"}).tulo is None


def test_kello():
    assert T.kellossa("07:00", "07:00", "22:00") and not T.kellossa("22:00", "07:00", "22:00") and not T.kellossa("06:59", "07:00", "22:00")
    assert T.kellossa("23:30", "16:00", "01:00") and T.kellossa("00:59", "16:00", "01:00") and not T.kellossa("12:00", "16:00", "01:00") and T.kellossa("03:00", "00:00", "00:00")


def koti(poissa_s=3600, kasin=None, muut=()):
    """Kaikki lähtivät, ja lähtöviive on kulunut."""
    k = K.KotiPoissa()
    for p in ("p1", *muut):
        k.jasen(p, "Puhelin", "kotona", NYT)
    for p in ("p1", *muut):
        k.jasen(p, "Puhelin", "poissa", NYT + 10)
    k.aika(NYT + 10 + poissa_s)
    return k


def saapui(k, hetki, laite="p1", **x):
    k.jasen(laite, "Puhelin", "kotona", hetki, x.get("aika", K.iso(hetki)))
    return k.saapuminen


def test_saapuminen():
    s = saapui(koti(), NYT + 3700)
    assert s == {"aika": NYT + 3700, "id": "p1", "poissa_s": 3690.0, "tyhja": True, "ennen": []} and T.kelpaa(tulo(), s) and not T.kelpaa(tulo(paalla=False), s) and not T.kelpaa(None, s)


def test_ei_saapuminen():
    """Uusi puhelin, toisto, vanha tieto ja käsin painettu Kotona eivät aloita musiikkia."""
    k = K.KotiPoissa()
    assert saapui(k, NYT) is None                                       # uusi puhelin
    k = koti()
    saapui(k, NYT + 3700)
    assert saapui(k, NYT + 3760) is None                                # toisto
    assert saapui(koti(), NYT + 9000, aika=K.iso(NYT + 3700)) is None     # vanha tieto
    k = koti()
    k.kasin("kotona", None, NYT + 3650)
    assert k.saapuminen is None
    s = saapui(k, NYT + 3700)
    assert s["tyhja"] is False and not T.kelpaa(tulo(), s)       # joku painoi Kotona: hän on kotona


def test_joku_kotona():
    k = koti(muut=("p2",))
    assert T.kelpaa(tulo(), saapui(k, NYT + 3700))
    s = saapui(k, NYT + 4000, "p2")
    assert s["tyhja"] is False and not T.kelpaa(tulo(), s)


def test_heilahdus():
    """Läsnäolon heilahdus tai käynti pihalla ei aloita. Paluu ennen lähtöviivettä kelpaa, kun koti oli tyhjä."""
    k = koti(poissa_s=0)
    s = saapui(k, NYT + 60)
    assert s["poissa_s"] == 50 and not T.kelpaa(tulo(), s)
    k = K.KotiPoissa()
    k.asetukset["lahtoviive_min"] = 60
    k.jasen("p1", "P", "kotona", NYT)
    k.jasen("p1", "P", "poissa", NYT + 10)
    s = saapui(k, NYT + 1200)
    assert T.kelpaa(tulo(), s) and T.kelpaa(tulo(kuka=["p1", "p2"]), s) and not T.kelpaa(tulo(kuka=["p2"]), s)


def test_samassa_autossa():
    """Valittu asukas ilmoittaa toisena: kelpaa hetken ajan ja vain kerran. Ilman rajausta toinen ei aloita uudelleen."""
    k = koti(muut=("p2", "p3"))
    p2, p1, p3 = (saapui(k, NYT + 3700 + 20 * i, p) for i, p in enumerate(("p2", "p1", "p3")))
    assert (p2["ennen"], p1["ennen"], p3["ennen"]) == ([], ["p2"], ["p2", "p1"]) and not p1["tyhja"]
    vain = tulo(kuka=["p1", "p3"])
    assert [T.kelpaa(vain, s) for s in (p2, p1, p3)] == [False, True, False]
    assert [T.kelpaa(tulo(), s) for s in (p2, p1, p3)] == [True, False, False]
    k = koti(muut=("p2",))
    saapui(k, NYT + 3700, "p2")
    assert not T.kelpaa(vain, saapui(k, NYT + 3700 + K.SEURA_S + 1))
    k = koti(muut=("p2",))
    k.kasin("kotona", None, NYT + 3650)                                  # joku painoi Kotona ennen puhelimia
    saapui(k, NYT + 3700, "p2")
    assert not T.kelpaa(vain, saapui(k, NYT + 3710))
