"""Käsin käynnistetty puhallin sammuu kuivana, eikä sammutuksen epäonnistuminen jää silmukkaan [Home 1 / Niko 16.12.2026].

Havainto: kortissa «Käy: käynnistetty käsin tai muualta, sammuu kuivana» ja lokissa «Pysäytti puhaltimen» monta kertaa päivässä, vaikka
puhallin pysyi fyysisesti päällä. Syy: laite ei totellut turn_off:ia, ja `kasin_kaynnissa()` otti sen joka kerta uudelleen «käsin käynnistettynä»
(alkoi = nyt). Tässä: (1) oppiva.py sammuttaa kuivana (myös tallennetusta tilasta, kuten HA:n uudelleenkäynnistyksen jälkeen), (2) `sammuu`
kertoo, miksi ei vielä sammuteta, (3) puhallin.py:n retake-jarru estää silmukan, kun sammutus epäonnistui kahdesti.
"""
import importlib.util
import pathlib

JUURI = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra"
spec = importlib.util.spec_from_file_location("oppiva_sammuu", JUURI / "oppiva.py")
O = importlib.util.module_from_spec(spec)
spec.loader.exec_module(O)
T0 = 1_800_000_000


def _kasin(aset=None):
    o = O.Oppiva(aset or {"profiili": "kylpyhuone"})
    for m in range(0, 4 * 60, 5):
        o.havainto(T0 + m * 60, 41.0)
    t = T0 + 4 * 3600
    assert o.kasin_kaynnissa(t) is True and o.syy == "kasin_paalle"
    return o, t


def test_kasin_kuiva_sammuu_vasta_vahimmaisajan_jalkeen_ja_selite_kertoo_miksi_ei_aiemmin():
    o, t = _kasin()
    r = o.havainto(t + 60, 39.0)
    assert r is None and o.tila == "kay"
    assert "odottaa vähimmäiskäyntiaikaa" in o.sammuu_selite(t + 60) and "29 min" in o.sammuu_selite(t + 60)
    r = None
    for m in range(2, 40):
        r = o.havainto(t + m * 60, 39.0) or r
    assert r == "pois" and o.tila == "odottaa"
    assert o.sammuu_selite(t + 40 * 60) is None


def test_sammuu_selite_kostea_kertoo_tavoitteen_ja_enimmaisajan():
    o, t = _kasin()
    for m in range(1, 35):
        o.havainto(t + m * 60, 52.0 + (m % 3) * 8.0)       # kostea ja vaihteleva: ei «ei laske» -tasannetta
    s = o.sammuu_selite(t + 35 * 60)
    assert s and "kosteus " in s and "tavoitteen" in s and "enimmäisaika" in s and o.tila == "kay"


def test_sammuu_selite_kuiva_jo_tavoitteessa():
    o, t = _kasin()
    for m in range(1, 31):
        o.havainto(t + m * 60, 39.0)
    if o.tila == "kay":
        assert o.sammuu_selite(t + 30 * 60) == "kuiva: sammuu seuraavalla tarkistuksella"


def test_ha_uudelleenkaynnistys_ei_pysayta_sammutusta():
    o, t = _kasin()
    o.havainto(t + 60, 39.0)
    uusi = O.Oppiva({"profiili": "kylpyhuone"}, o.talteen())      # tila varastosta kuten uudelleenkäynnistyksessä
    assert uusi.tila == "kay" and uusi.syy == "kasin_paalle" and uusi.alkoi == o.alkoi
    r = None
    for m in range(2, 40):
        r = uusi.havainto(t + m * 60, 39.0) or r
    assert r == "pois" and uusi.tila == "odottaa"


def test_kuvaus_sisaltaa_sammuu_kentan():
    o, t = _kasin()
    assert "sammuu" in o.kuvaus(t + 60) and o.kuvaus(t + 60)["sammuu"]
    o2 = O.Oppiva({"profiili": "kylpyhuone"})
    assert o2.kuvaus(T0)["sammuu"] is None


def test_retake_jarru_puhallin_py():
    l = (JUURI / "puhallin.py").read_text()
    assert "EI_SAMMU_JARRU_S = 3600" in l
    assert "self._ei_sammu[pid] = time.time()" in l            # asetetaan kun sammutus epäonnistuu kahdesti
    assert "self._ei_sammu.pop(pid, None)" in l                # puretaan kun laite pysähtyy
    assert l.count("not self._jarru(pid) and o.kasin_kaynnissa(time.time())") == 2   # molemmat retake-polut
    assert "return time.time() - self._ei_sammu.get(pid, 0) < EI_SAMMU_JARRU_S" in l
