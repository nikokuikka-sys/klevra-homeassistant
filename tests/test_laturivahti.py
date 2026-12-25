"""🛟 Laturin katkosuoja: laskee kerran minimiin, ei koskaan nosta eikä kytke päälle."""
import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location("laturivahti", Path(__file__).parents[1] / "custom_components" / "klevra" / "laturivahti.py")
M = importlib.util.module_from_spec(spec)
spec.loader.exec_module(M)

V, K = "number.laturi_virta", "switch.laturi"
LUPA = [{"virta_entity": V, "kytkin_entity": K, "min_a": 6, "voimassa_s": 180}]


def koti(virta=16.0, kytkin="on", mn=6):
    return lambda e: {"arvo": virta, "min": mn, "max": 32} if e == V else {"tila": kytkin}


def vahti(nyt=1000.0):
    v = M.Laturivahti()
    v.paivita(LUPA, nyt)
    return v


def test_lupa_voimassa_ei_komentoja():
    v = vahti()
    assert v.tick(1179.0, koti()) == [] and v.katto(V, 1179.0) is None


def test_vanhentunut_laskee_kerran_minimiin():
    v = vahti()
    assert v.tick(1180.0, koti()) == [("virta", V, 6)]
    assert v.tick(1215.0, koti(virta=6.0)) == []           # lasku meni perille
    assert v.tick(1500.0, koti(virta=16.0)) == []          # käyttäjä nosti: ei toista kertaa
    assert v.katto(V, 1500.0) == 6


def test_ei_koskaan_nosta_eika_kytke():
    for virta, kytkin in ((6.0, "on"), (4.0, "on"), (16.0, "off"), (None, "on"), (16.0, "unavailable")):
        assert vahti().tick(2000.0, koti(virta, kytkin)) == []


def test_kytkin_paalle_katkon_aikana_laskee_silloin():
    v = vahti()
    assert v.tick(2000.0, koti(kytkin="off")) == []
    assert v.tick(2010.0, koti(kytkin="on")) == [("virta", V, 6)]


def test_uusi_lupa_virittaa_uudelleen():
    v = vahti()
    v.tick(2000.0, koti())
    v.paivita(LUPA, 2100.0)
    assert v.katto(V, 2100.0) is None and v.tick(2300.0, koti()) == [("virta", V, 6)]


def test_puuttuva_kentta_ei_pura_eika_uusi():
    v = vahti()
    assert v.paivita(None, 1100.0) is False and v.tick(1180.0, koti()) == [("virta", V, 6)]


def test_tyhja_lista_purkaa():
    for tyhja in ([], "x"):
        v = vahti()
        v.paivita(tyhja, 1001.0)
        assert v.a == {} and v.tick(5000.0, koti()) == []


def test_lupa_enintaan_3_min_ja_kelvoton_ohitetaan():
    v = M.Laturivahti()
    v.paivita([{**LUPA[0], "voimassa_s": 9999}], 0.0)
    assert v.tick(179.0, koti()) == [] and v.tick(180.0, koti()) != []
    v.paivita([{**LUPA[0], "virta_entity": "light.x"}, {**LUPA[0], "voimassa_s": 0}], 0.0)
    assert v.a == {}


def test_uudelleenkaynnistys_lupa_vanhentunut_armoajan_jalkeen():
    talteen = vahti().talteen()
    v = M.Laturivahti(talteen, 50.0)
    assert v.tick(50.0 + M.KAYNNISTYS_ARMO_S - 1, koti()) == []
    assert v.tick(50.0 + M.KAYNNISTYS_ARMO_S, koti()) == [("virta", V, 6)]
    v.tick(50.0 + M.KAYNNISTYS_ARMO_S + 40, koti(virta=6.0))
    jalkeen = M.Laturivahti(v.talteen(), 0.0)
    assert jalkeen.katto(V, 0.0) == 6                  # 🔴 jo lauennut: aikataulu ei saa nostaa edes armoaikana
    assert jalkeen.tick(1000.0, koti()) == []          # eikä uutta komentoa


def test_aikataulun_katto_ei_turhaa_komentoa_ja_jakso_arvioidaan_uudelleen():
    """HA-kerroksen suodatin ilman Home Assistantia: funktio poimitaan lähteestä."""
    lahde = (Path(__file__).parents[1] / "custom_components" / "klevra" / "lataus_aikataulu_ha.py").read_text(encoding="utf-8")
    koodi = lahde[lahde.index("    def _vahdin_katto"):lahde.index("    async def _tee")]
    nimet = {}
    exec("class H:\n" + koodi, nimet)

    def aja(virta, katto):
        h = nimet["H"]()
        h.a = type("A", (), {"a": {V: {"odotettu": {"virta": 20}, "ajettu": 0}}})()
        h.hass = type("S", (), {"data": {"klevra_laturivahti": type("W", (), {"katto": lambda self, e: katto})()}})()
        h.laite = lambda e: {"arvo": virta}
        return h._vahdin_katto([("virta", V, 20), ("kytkin", K, "on")]), h.a.a[V]

    assert aja(16.0, 6) == ([("virta", V, 6), ("kytkin", K, "on")], {"odotettu": {"virta": 6}, "ajettu": None})
    assert aja(6.0, 6)[0] == [("kytkin", K, "on")]                    # jo katossa: ei komentoa
    assert aja(6.0, None) == ([("virta", V, 20), ("kytkin", K, "on")], {"odotettu": {"virta": 20}, "ajettu": 0})


def test_armoaikana_katto_patee_heti_mutta_laskua_ei_tehda():
    v = M.Laturivahti(vahti().talteen(), 50.0)            # ei lauennut
    assert v.katto(V, 51.0) == 6 and v.tick(51.0, koti()) == []
    v.paivita(LUPA, 60.0)
    assert v.katto(V, 60.0) is None and v.tick(61.0, koti()) == []


def test_tottelematon_laturi_uusitaan_enintaan_kolme_kertaa():
    v = vahti()
    komennot = [t for t in range(1180, 1780, 10) if v.tick(float(t), koti(virta=16.0))]
    assert komennot == [1180, 1210, 1240]


def test_paikallisen_ohjaajan_aikana_ei_merkita_lauenneeksi():
    v = vahti()
    assert v.tick(1200.0, koti(), lambda e: True) == [] and v.a[V]["lauennut"] is False
    assert v.tick(1400.0, koti(), lambda e: False) == [("virta", V, 6)]   # paikallinen päättyi saman katkon aikana


def test_vahvistus_sailyy_uudelleenkaynnistyksen_yli():
    v = vahti(); v.tick(1180.0, koti()); v.tick(1215.0, koti(virta=6.0))
    assert M.Laturivahti(v.talteen(), 0.0).tick(100.0, koti(virta=16.0)) == []
    w = vahti(); w.tick(1180.0, koti())                        # komento lähti, perille menoa ei nähty
    assert M.Laturivahti(w.talteen(), 0.0).tick(100.0, koti(virta=16.0)) == [("virta", V, 6)]


def test_poikkeukseen_paattyva_kutsu_ei_kuluta_yritysta():
    """HA-kerros ilman Home Assistantia: `_tick` poimitaan lähteestä. Laturin integraatio on virhetilassa ensimmäisen minuutin."""
    import asyncio
    import logging

    lahde = (Path(__file__).parents[1] / "custom_components" / "klevra" / "laturivahti_ha.py").read_text(encoding="utf-8")
    kello = type("T", (), {"t": 0.0, "monotonic": lambda self: self.t, "time": lambda self: self.t})()
    nimet = {"time": kello, "LATAUS_AVAIN": "lataus", "KUORMA_AVAIN": "kuorma", "_LOGGER": logging.getLogger("t")}
    exec("class H:\n" + lahde[lahde.index("    async def _tick"):], nimet)

    kutsut = []

    async def kutsu(*a, **k):
        kutsut.append(kello.t)
        if kello.t < 1245.0:
            raise RuntimeError("ei vielä valmis")

    async def tallenna(_data):
        pass

    h = nimet["H"]()
    h.v = vahti()
    h._varasto = type("S", (), {"async_save": staticmethod(tallenna)})()
    lataus = type("L", (), {"laite": staticmethod(koti(virta=16.0)), "a": type("A", (), {"a": {}})()})()
    h.hass = type("S", (), {"data": {"lataus": lataus}, "services": type("P", (), {"async_call": staticmethod(kutsu)})()})()
    for t in range(1180, 1780, 10):
        kello.t = float(t)
        asyncio.run(h._tick(None))
    # 30 s välein epäonnistuneet (1180, 1210, 1240), sitten kolme onnistunutta, joita laturi ei tottele
    assert kutsut == [1180, 1210, 1240, 1270, 1300, 1330]
    assert h.v.a[V]["yritykset"] == M.YRITYKSET


def test_tyhja_lista_laukeamisen_jalkeen_poistaa_katon():
    """Koti pois luettelosta (palvelin vastaa `[]`): jo lauennut vahti purkautuu, eikä katto jää voimaan."""
    v = vahti()
    v.tick(1180.0, koti())
    assert v.katto(V, 1500.0) == 6
    assert v.paivita([], 1500.0) is True
    assert v.katto(V, 1500.0) is None and v.talteen() == {} and M.Laturivahti(v.talteen(), 0.0).katto(V, 0.0) is None
