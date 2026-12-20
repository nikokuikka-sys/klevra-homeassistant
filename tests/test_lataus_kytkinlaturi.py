"""Kytkinlaturin älylataus (lataus_aikataulu.py, HALLINTA 107): vain on/off-kytkin, vähimmäisajo ja -tauko, fail-closed."""
import importlib.util
import pathlib

import pytest

KANSIO = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra"
spec = importlib.util.spec_from_file_location("lataus_aikataulu", KANSIO / "lataus_aikataulu.py")
L = importlib.util.module_from_spec(spec)
spec.loader.exec_module(L)

T = 1_765_000_000
H = 3600
M = 60
K = "switch.shelly_rele_taulu"
OFF = {"tila": "off", "arvo": None, "laite_id": "d1"}


def aika(s):
    return L.iso(T + s)


def jaksot(*parit):
    return [{"alku": aika(a), "loppu": aika(b)} for a, b in parit]


def uusi(tila="off"):
    return L.LatausAikataulut(), {K: {**OFF, "tila": tila}}


def aseta(a, d, versio=5, asti=4 * H, jakso=None, **kw):
    return a.aseta(None, K, "kh-1", versio, aika(asti), jakso or jaksot((0, H), (2 * H, 3 * H)), None, d.get(K), T, kytkinlaturi=True, **kw)


def laite(d):
    return lambda e: d.get(e)


def test_kytkinaikataulu_tallentuu_kytkimen_avaimella_ilman_ampeereja():
    a, d = uusi()
    aseta(a, d)
    assert list(a.a) == [K] and a.a[K]["kytkinlaturi"] is True
    k = a.kuvaus(T)["aikataulut"][0]
    assert k["virta_entity"] is None and k["tyyppi"] == "kytkin" and k["kytkin_entity"] == K
    assert "ampeerit" not in k["nyt"]


def test_jakso_paalle_ja_tauko_pois_eika_koskaan_virtaa():
    a, d = uusi()
    aseta(a, d)
    assert a.tick(T + 10, laite(d)) == [("kytkin", K, "on")]
    d[K]["tila"] = "on"
    assert a.tick(T + 20, laite(d)) == []
    d[K]["tila"] = "on"
    assert a.tick(T + H + M, laite(d)) == [("kytkin", K, "off")]    # jakson jälkeen tauko
    assert all(t[0] == "kytkin" for t in a.tick(T + 2 * H + 10, laite(d)))


def test_liian_lyhyt_jakso_hylataan():
    a, d = uusi()
    with pytest.raises(L.LatausVirhe, match="jakso_liian_lyhyt"):
        aseta(a, d, jakso=jaksot((0, 14 * M)))
    aseta(a, d, jakso=jaksot((0, 15 * M)))      # täsmälleen 15 min kelpaa


def test_liian_lyhyt_tauko_hylataan_mutta_yhtajaksoinen_kelpaa():
    a, d = uusi()
    with pytest.raises(L.LatausVirhe, match="tauko_liian_lyhyt"):
        aseta(a, d, jakso=jaksot((0, H), (H + 10 * M, 2 * H)))
    aseta(a, d, jakso=jaksot((0, H), (H + 15 * M, 2 * H)))
    aseta(a, d, versio=6, jakso=jaksot((0, H), (H, 2 * H)))   # väli 0 = yhtäjaksoinen


def test_min_vaihto_ei_voi_alittaa_15_min():
    a, d = uusi()
    aseta(a, d, min_vaihto_s=60)
    assert a.a[K]["min_vaihto_s"] == L.MIN_VAIHTO_S
    with pytest.raises(L.LatausVirhe, match="jakso_liian_lyhyt"):
        aseta(a, d, versio=6, min_vaihto_s=2 * H, jakso=jaksot((0, H)))
    with pytest.raises(L.LatausVirhe, match="min_vaihto_ei_kelpaa"):
        aseta(a, d, versio=7, min_vaihto_s="x")


def test_ajossa_ei_vaihdeta_alle_vahimmaisajan_edellisesta_vaihdosta():
    a, d = uusi()
    aseta(a, d, jakso=jaksot((0, 20 * M)))
    assert a.tick(T + 1, laite(d)) == [("kytkin", K, "on")]
    d[K]["tila"] = "on"
    # voimassa_asti ei ole ohi, jakso päättyy 20 min kohdalla; yritys sammuttaa aiemmin ei ole mahdollinen jaksolla
    a.a[K]["jaksot"] = [{"alku": T, "loppu": T + 5 * M, "ampeerit": 0.0}]    # simuloi jakson lyhennystä (esim. vanha tallenne)
    assert a.tick(T + 6 * M, laite(d)) == []         # 5 min vaihdosta: odotetaan
    assert a.a[K]["virhe"] is None
    assert a.tick(T + 17 * M, laite(d)) == [("kytkin", K, "off")]


def test_vahti_kestaa_uudelleenkaynnistyksen():
    a, d = uusi()
    aseta(a, d, jakso=jaksot((0, 20 * M)))
    a.tick(T + 1, laite(d))
    b = L.LatausAikataulut(a.talteen())
    assert b.a[K]["vaihto"] == T + 1 and b.a[K]["kytkinlaturi"] is True


def test_tuntematon_kytkimen_tila_ei_anna_komentoja_fail_closed():
    a, d = uusi("unavailable")
    aseta(a, d)
    assert a.tick(T + 10, laite(d)) == []
    assert a.a[K]["virhe"] == "kytkin_tila_tuntematon" and a.a[K]["talteen"] is None
    d[K]["tila"] = "unknown"
    assert a.tick(T + 20, laite(d)) == []
    d[K]["tila"] = "off"
    assert a.tick(T + 30, laite(d)) == [("kytkin", K, "on")]     # tila selvisi → jatkuu


def test_kytkinta_ei_loydy_virhe_eika_komentoja():
    a, d = uusi()
    aseta(a, d)
    assert a.tick(T + 10, lambda e: None) == []
    assert a.a[K]["virhe"] == "entiteettia_ei_loydy"


def test_vanheneminen_palauttaa_kytkimen_alkutilaan():
    a, d = uusi("on")
    aseta(a, d, asti=2 * H, jakso=jaksot((0, 30 * M), (H, 2 * H)))
    a.tick(T + 40 * M, laite(d))                  # tauko → off
    d[K]["tila"] = "off"
    assert a.tick(T + 2 * H + 1, laite(d)) == [("kytkin", K, "on")]   # palautus alkutilaan (oli päällä)
    assert K not in a.a


def test_poista_kytkimen_avaimella_palauttaa():
    a, d = uusi("on")
    aseta(a, d)
    a.tick(T + 1, laite(d))
    a.a[K]["talteen"] = {"virta": None, "kytkin": "on"}
    assert a.poista(K) == [("kytkin", K, "on")] and a.a == {}
    with pytest.raises(L.LatausVirhe):
        a.poista("light.x")


def test_kasin_muutos_tauolle_kuten_ennen():
    a, d = uusi()
    aseta(a, d)
    a.tick(T + 1, laite(d))
    d[K]["tila"] = "on"
    a.tick(T + 30, laite(d))                       # vahvistettu
    d[K]["tila"] = "off"                           # käyttäjä sammuttaa
    assert a.tick(T + 30 + L.ARMAHDUS_S + 1, laite(d)) == []
    assert a.a[K]["tauko_asti"] and a.a[K]["talteen"] is None


def test_sama_kytkin_ei_kahdessa_aikataulussa():
    a = L.LatausAikataulut()
    VIRTA = {"tila": "16", "arvo": 16.0, "min": 6, "max": 16, "yksikko": "A", "laite_id": "d1"}
    a.aseta("number.l_virta", K, "kh", 1, aika(2 * H), [{"alku": aika(0), "loppu": aika(H), "ampeerit": 10}], VIRTA, OFF, T)
    with pytest.raises(L.LatausVirhe, match="kytkin_jo_ohjattu"):
        a.aseta(None, K, "kh", 1, aika(2 * H), jaksot((0, H)), None, OFF, T, kytkinlaturi=True)
    b, d = uusi()
    aseta(b, d)
    with pytest.raises(L.LatausVirhe, match="kytkin_jo_ohjattu"):
        b.aseta("number.l_virta", K, "kh", 1, aika(2 * H), [{"alku": aika(0), "loppu": aika(H), "ampeerit": 10}], VIRTA, OFF, T)


def test_kytkinlaturi_vaatii_kelvollisen_switchin():
    a, d = uusi()
    with pytest.raises(L.LatausVirhe, match="kytkin_ei_kelpaa"):
        a.aseta(None, "light.x", "kh", 1, aika(H), jaksot((0, H)), None, OFF, T, kytkinlaturi=True)
    with pytest.raises(L.LatausVirhe, match="entiteettia_ei_loydy"):
        a.aseta(None, K, "kh", 1, aika(H), jaksot((0, H)), None, None, T, kytkinlaturi=True)


def test_vanhentunut_versio_hylataan_ja_voimassa_asti_leikataan():
    a, d = uusi()
    r = aseta(a, d, versio=5, asti=10 * H)
    assert r["voimassa_asti"] == T + L.MAX_KESTO_S
    with pytest.raises(L.LatausVirhe, match="vanhentunut_versio"):
        aseta(a, d, versio=4)


def test_puuttuva_virta_entity_ilman_kytkintyyppia_hylataan():
    """🔴 Virheellinen pyyntö (virta_entity unohtui) ei muutu hiljaa kytkinlaturiksi."""
    a, d = uusi()
    with pytest.raises(L.LatausVirhe, match="entiteetti_ei_kelpaa"):
        a.aseta(None, K, "kh", 1, aika(2 * H), jaksot((0, H)), None, d[K], T)
