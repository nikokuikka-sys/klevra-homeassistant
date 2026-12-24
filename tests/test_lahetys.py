"""📦 Kevyt lähetys (Home 10 24.12.2026): pakkaus, tauko ja jono, jossa rivi on enintään yhdessä lähetyksessä."""
import gzip
import json

from test_silta import _lataa

L = _lataa("lahetys")


def test_pakkaus_sama_sisalto_ja_pieni_sellaisenaan():
    runko = {"havainnot": [{"entiteetti": f"sensor.teho_{i}", "nimi": "Keittiön teho", "tila": str(i * 1.5)} for i in range(500)]}
    b, o = L.pakkaa(runko)
    assert o["Content-Encoding"] == "gzip" and json.loads(gzip.decompress(b)) == runko
    raaka, o2 = L.pakkaa(runko, pakkaus=False)
    assert "Content-Encoding" not in o2 and json.loads(raaka) == runko and len(b) * 5 < len(raaka)
    b, o = L.pakkaa({"havainnot": []})
    assert "Content-Encoding" not in o and json.loads(b) == {"havainnot": []}


def test_tauko():
    assert L.tauko(1, True, 0.1) == 0            # tehtävä tuli: kysely heti auki
    assert L.tauko(5, False, 55.0) == 0          # odotusaika täyttyi: ei kuuroa taukoa
    # Nopea tyhjä vastaus: tehtävä lähti toisen kutsun mukana. Toistuva saa palvelimen tauon, ei tiheää silmukkaa.
    assert [L.tauko(5, False, 0.1, n) for n in range(6)] == [0, 0.5, 1, 2, 5, 5]
    assert L.tauko(1, False, 0.1, 3) == 1        # ei koskaan pidempi kuin palvelin pyysi
    assert L.tauko(300, True, 55.0) == 300       # palvelimen pitkä pyyntö pitää
    assert L.tauko(0, False, 0.1) == 0


def test_rivi_vain_yhdessa_lahetyksessa_ja_palaa_virheesta():
    j = L.Matkalla()
    a, b, c = {"id": 1}, {"id": 1}, {"id": 2}
    for r in (a, b):
        j.lisaa(r)
    eka = j.ota()
    assert eka == [a, b] and j.ota() == []       # matkalla: toinen lähetys ei ota samoja
    j.lisaa(c)
    toka = j.ota()
    assert toka == [c]
    j.valmis(toka, True)
    assert j.rivit == [a, b]                     # tunnisteella, ei indeksillä
    j.valmis(eka, False)
    assert j.ota() == [a, b] and bool(j)
    j.valmis([a, b], True)
    assert not j and j.ota(20) == []
    for i in range(25):
        j.lisaa({"id": i})
    assert len(j.ota()) == 20 and len(j.ota()) == 5


def test_kuva_ehtii_ennen_palvelimen_mittarirajaa():
    """🔴 Palvelin hylkää yli 60 s vanhan mittarin sulakesuojassa (kotiKuorma.MITTARI_VANHA_MS). Yksi epäonnistunut kuva mahtuu väliin."""
    assert L.KUVA_VALI_S + L.KUVA_MIN_S + L.KUVA_KOOSTE_S + 10 <= 60
