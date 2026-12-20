"""Paikan Suljettu/Käytössä -tila (HALLINTA 104): versio, jäätymisraja, levylle tallennus ja Kotona/Poissa väistää."""
import importlib.util
from pathlib import Path

import pytest

KOTI = Path(__file__).resolve().parents[1] / "custom_components" / "klevra"
spec = importlib.util.spec_from_file_location("paikkatila_t", KOTI / "paikkatila.py")
P = importlib.util.module_from_spec(spec)
spec.loader.exec_module(P)


def test_oletus_kaytossa_ei_alustettu():
    p = P.PaikkaTila()
    assert p.tila == "kaytossa" and not p.alustettu and not p.lampo_varattu()


def test_sulje_ja_avaa():
    p = P.PaikkaTila()
    assert p.aseta("suljettu", 12, 1) == {"hyvaksytty": True}
    assert p.suljettu() and p.lampo_varattu() and p.ylla_c == 12.0 and p.alustettu
    assert p.aseta("kaytossa", 12, 2)["hyvaksytty"]
    assert not p.lampo_varattu() and p.ylla_c is None   # avattuna ei ylläpitolämpöä


def test_pienempi_versio_hylataan_sama_hyvaksytaan():
    p = P.PaikkaTila()
    p.aseta("suljettu", 10, 5)
    assert p.aseta("kaytossa", None, 4) == {"hyvaksytty": False, "syy": "vanha_versio"}
    assert p.suljettu() and p.versio == 5
    assert p.aseta("suljettu", 10, 5)["hyvaksytty"]       # uudelleenlähetys idempotentti


def test_jaatymisraja_ei_koskaan_alle_5():
    p = P.PaikkaTila()
    p.aseta("suljettu", 0, 1)
    assert p.ylla_c == 5.0
    p.aseta("suljettu", -20, 2)
    assert p.ylla_c == 5.0
    p.aseta("suljettu", 99, 3)
    assert p.ylla_c == 30.0


@pytest.mark.parametrize("tila,ylla,versio", [("auki", 10, 1), (None, 10, 1), ("suljettu", "10", 1), ("suljettu", True, 1),
                                               ("suljettu", float("nan"), 1), ("suljettu", 10, 0), ("suljettu", 10, True),
                                               ("suljettu", 10, "2"), ("suljettu", 10, None)])
def test_epakelpo_hylataan_eika_muuta_tilaa(tila, ylla, versio):
    p = P.PaikkaTila()
    with pytest.raises(P.PaikkaTilaVirhe):
        p.aseta(tila, ylla, versio)
    assert p.tila == "kaytossa" and p.versio == 0


def test_levylta_palautus_ja_viallinen_data():
    p = P.PaikkaTila()
    p.aseta("suljettu", 8, 7)
    q = P.PaikkaTila(p.talteen())
    assert q.suljettu() and q.ylla_c == 8.0 and q.versio == 7 and q.alustettu
    for huono in (None, "x", [], {"tila": "outo"}, {"tila": "suljettu", "ylla_c": -50, "versio": 3}, {"versio": -1}):
        r = P.PaikkaTila(huono)
        assert r.tila in P.TILAT and (r.ylla_c is None or r.ylla_c >= 5.0)
    assert P.PaikkaTila({"tila": "suljettu", "ylla_c": -50, "versio": 3}).ylla_c == 5.0


def test_lahdetarkistus_kotipoissa_vaistaa_ja_toiminto_rekisteroity():
    kp = (KOTI / "kotipoissa.py").read_text()
    assert 'self._paikka_omistaa_lammon()' in kp and '"klevra_paikka_tila"' in kp
    alas = kp.index('if laji == "lampo_alas"')
    assert kp.index("_paikka_omistaa_lammon()") < alas                      # väistö ennen termostaattien muutosta
    assert 'laji in ("lampo_alas", "lampo_palauta")' in kp
    c = (KOTI / "const.py").read_text()
    assert '"paikka_tila_aseta"' in c
    assert '"paikka_tila"' in (KOTI / "rinnakkain.py").read_text()
    assert '"paikka_tila_aseta"' not in (KOTI / "rinnakkain.py").read_text()   # muuttaa tilaa → ei rinnakkaiskaistalle
    assert "PAIKKA_AVAIN" in (KOTI / "__init__.py").read_text()
