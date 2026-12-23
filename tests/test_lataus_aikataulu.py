"""Laturin älylataus kotona (lataus_aikataulu.py, HALLINTA 82). Ilman Home Assistantia."""
import importlib.util
import pathlib
import re

import pytest

KANSIO = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra"
spec = importlib.util.spec_from_file_location("lataus_aikataulu", KANSIO / "lataus_aikataulu.py")
L = importlib.util.module_from_spec(spec)
spec.loader.exec_module(L)

T = 1_765_000_000
H = 3600
V, K = "number.latauslaite_current_limit", "switch.latauslaite_charging"
VIRTA = {"tila": "16", "arvo": 16.0, "min": 6, "max": 16, "yksikko": "A", "laite_id": "d1"}
KYTK = {"tila": "off", "arvo": None, "laite_id": "d1"}


def aika(s):
    return L.iso(T + s)


def jaksot(*kolmikot):
    return [{"alku": aika(a), "loppu": aika(b), "ampeerit": x} for a, b, x in kolmikot]


def uusi():
    return L.LatausAikataulut(), {V: dict(VIRTA), K: dict(KYTK)}


def aseta(a, d, versio=5, asti=3 * H, jakso=None, v=V, k=K):
    return a.aseta(v, k, "kh-1", versio, aika(asti), jakso or jaksot((0, H, 16), (2 * H, 3 * H, 10)), d.get(v), d.get(k), T)


def laite(d):
    return lambda e: d.get(e)


def test_6_tunnin_katto_ja_mennyt_voimassa():
    a, d = uusi()
    assert aseta(a, d, asti=10 * H)["voimassa_asti"] == T + 6 * H
    with pytest.raises(L.LatausVirhe, match="voimassa_asti_mennyt"):
        aseta(a, d, asti=-60)


def test_ampeerit_eivat_koskaan_yli_laitteen_rajan():
    a, d = uusi()
    for x in (17, 5.9, 100):
        with pytest.raises(L.LatausVirhe, match="ampeerit_rajan_ulkopuolella"):
            aseta(a, d, jakso=jaksot((0, H, x)))
    with pytest.raises(L.LatausVirhe, match="ampeerit_ei_kelpaa"):
        aseta(a, d, jakso=[{"alku": aika(0), "loppu": aika(H), "ampeerit": "16"}])
    aseta(a, d, jakso=jaksot((0, H, 6), (H, 2 * H, 16)))   # rajat sallitaan


def test_ajonaikainen_raja_leikkaa_jos_laitteen_max_pieneni():
    a, d = uusi()
    aseta(a, d, jakso=jaksot((0, H, 16)))
    d[V]["max"] = 10   # laite rajasi virran kesken aikataulun
    assert a.tick(T + 5, laite(d)) == [("virta", V, 10), ("kytkin", K, "on")]


def test_vain_numero_ja_saman_laitteen_kytkin():
    a, d = uusi()
    for vaara in ("sensor.x", "number", "switch.x", None, 5):
        with pytest.raises(L.LatausVirhe, match="entiteetti_ei_kelpaa"):
            aseta(a, d, v=vaara)
    for vaara in ("light.x", "number.x", None):
        with pytest.raises(L.LatausVirhe, match="kytkin_ei_kelpaa"):
            aseta(a, d, k=vaara)
    d2 = {V: dict(VIRTA), K: {**KYTK, "laite_id": "toinen"}}
    with pytest.raises(L.LatausVirhe, match="kytkin_eri_laitteelta"):   # 🔴 ei vieraan laitteen kytkintä
        aseta(a, d2)
    d3 = {V: {**VIRTA, "laite_id": None}, K: {**KYTK, "laite_id": None}}
    with pytest.raises(L.LatausVirhe, match="kytkin_eri_laitteelta"):   # laite tuntematon → ei arvata
        aseta(a, d3)
    with pytest.raises(L.LatausVirhe, match="entiteettia_ei_loydy"):
        aseta(a, {V: dict(VIRTA)})
    with pytest.raises(L.LatausVirhe, match="ei_virtaraja"):
        aseta(a, {V: {**VIRTA, "yksikko": "%"}, K: dict(KYTK)})
    with pytest.raises(L.LatausVirhe, match="virtarajat_puuttuvat"):
        aseta(a, {V: {**VIRTA, "min": None}, K: dict(KYTK)})


def test_jaksot_jarjestys_paallekkaisyys_ja_maara():
    a, d = uusi()
    for huono in (jaksot((H, 0, 10)), jaksot((0, 2 * H, 10), (H, 3 * H, 10)), jaksot((H, 2 * H, 10), (0, H, 10)), "x"):
        with pytest.raises(L.LatausVirhe, match="jaksot_ei_kelpaa"):
            aseta(a, d, jakso=huono)
    with pytest.raises(L.LatausVirhe, match="jaksot_ei_kelpaa"):   # tyhjä lista
        a.aseta(V, K, "kh-1", 1, aika(H), [], d[V], d[K], T)
    with pytest.raises(L.LatausVirhe, match="jaksot_ei_kelpaa"):
        aseta(a, d, jakso=jaksot(*[(i * 600, i * 600 + 300, 10) for i in range(25)]))
    aseta(a, d, jakso=jaksot(*[(i * 600, i * 600 + 300, 10) for i in range(24)]))


def test_versiohylkays():
    a, d = uusi()
    aseta(a, d, versio=5)
    with pytest.raises(L.LatausVirhe, match="vanhentunut_versio"):
        aseta(a, d, versio=4)
    aseta(a, d, versio=5)
    aseta(a, d, versio=6)
    assert a.a[V]["versio"] == 6


def test_komentojarjestys_ensin_virta_sitten_kytkin_ja_talteen_kerran():
    a, d = uusi()
    d[V]["arvo"] = 16.0
    aseta(a, d, jakso=jaksot((0, H, 10)))
    t = a.tick(T + 10, laite(d))
    assert t == [("virta", V, 10.0), ("kytkin", K, "on")]   # 🔴 virta ennen käynnistystä
    assert a.a[V]["talteen"] == {"virta": 16.0, "kytkin": "off"}
    assert a.tick(T + 20, laite(d)) == []   # sama jakso ei toistu
    d[V].update(arvo=10.0, tila="10"); d[K]["tila"] = "on"
    a.a[V]["jaksot"].append({"alku": T + H, "loppu": T + 2 * H, "ampeerit": 8.0})
    t2 = a.tick(T + H + 1, laite(d))
    assert t2 == [("virta", V, 8.0)]
    assert a.a[V]["talteen"] == {"virta": 16.0, "kytkin": "off"}   # alkuperäinen ei ylikirjoitu


def test_jaksojen_valissa_ja_lopussa_kytkin_pois():
    a, d = uusi()
    aseta(a, d, jakso=jaksot((H, 2 * H, 12)), asti=4 * H)
    assert a.tick(T + 5, laite(d)) == []   # ennen ensimmäistä jaksoa: kytkin jo pois, ei komentoa
    d[K]["tila"] = "on"
    a2, d2 = uusi()
    d2[K]["tila"] = "on"
    aseta(a2, d2, jakso=jaksot((H, 2 * H, 12)), asti=4 * H)
    assert a2.tick(T + 5, laite(d2)) == [("kytkin", K, "off")]   # tauko = kytkin pois
    d2[K]["tila"] = "off"
    assert a2.tick(T + H + 1, laite(d2)) == [("virta", V, 12.0), ("kytkin", K, "on")]
    d2[V]["arvo"], d2[K]["tila"] = 12.0, "on"
    assert a2.tick(T + 2 * H + 1, laite(d2)) == [("kytkin", K, "off")]   # jakson jälkeen taas tauko


def test_vanheneminen_palauttaa_talteen_otetun_tilan():
    a, d = uusi()
    d[K]["tila"] = "on"
    aseta(a, d, jakso=jaksot((0, 2 * H, 10)), asti=H)
    a.tick(T + 10, laite(d))
    t = a.tick(T + H + 1, laite(d))
    assert t == [("virta", V, 16.0), ("kytkin", K, "on")] and V not in a.a   # 🔴 palautus, aikataulu pois


def test_poisto_palauttaa_ja_ilman_komentoa_ei_toimia():
    a, d = uusi()
    aseta(a, d, jakso=jaksot((H, 2 * H, 10)))
    assert a.poista(V) == [] and V not in a.a   # ei vielä komentoa → ei talteen → ei palautettavaa
    aseta(a, d, jakso=jaksot((0, H, 10)))
    a.tick(T + 1, laite(d))
    assert a.poista() == [("virta", V, 16.0), ("kytkin", K, "off")]
    with pytest.raises(L.LatausVirhe, match="entiteetti_ei_kelpaa"):
        a.poista("light.x")   # switch.* on nyt kelvollinen avain (kytkinlaturi, HALLINTA 107)


def test_kasin_ohitus_tauko_2h_eika_palauteta():
    a, d = uusi()
    aseta(a, d, jakso=jaksot((0, 3 * H, 10)), asti=5 * H)
    a.tick(T + 10, laite(d))
    d[V].update(arvo=10.0, tila="10"); d[K]["tila"] = "on"
    assert a.tick(T + 40, laite(d)) == [] and a.a[V]["odotettu"]["vahvistettu"]   # laite noudatti
    d[K]["tila"] = "off"   # käyttäjä sammutti
    assert a.tick(T + 60, laite(d)) == []                                      # armahdus: liian pian
    assert a.tick(T + 200, laite(d)) == []                                     # tauolle
    r = a.a[V]
    assert r["tauko_asti"] == T + 200 + L.TAUKO_S and r["talteen"] is None     # 🔴 käsin asetettua tilaa ei palauteta
    assert a.tick(T + 3000, laite(d)) == []                                    # tauon aikana ei komentoja
    d[K]["tila"] = "off"
    assert a.tick(T + 200 + L.TAUKO_S + 1, laite(d)) == [("kytkin", K, "on")]   # tauon jälkeen jakso jatkuu (virta jo oikea)
    assert a.a[V]["tauko_asti"] is None and a.a[V]["talteen"] == {"virta": 10.0, "kytkin": "off"}   # alkuperäiseksi tilaksi silloinen tila


def test_laite_joka_ei_noudata_ei_laukaise_taukoa():
    a, d = uusi()
    aseta(a, d, jakso=jaksot((0, 2 * H, 10)))
    a.tick(T + 10, laite(d))
    # laite ei koskaan muutu (kytkin pysyy off, virta 16): ei «noudattanut» → ei käsin-muutosta
    assert a.tick(T + 400, laite(d)) == [] and not a.a[V].get("tauko_asti")


def test_tuntematon_kytkimen_tila_ei_ole_kasin_muutos():
    a, d = uusi()
    aseta(a, d, jakso=jaksot((0, 2 * H, 10)))
    a.tick(T + 10, laite(d))
    d[V].update(arvo=10.0); d[K]["tila"] = "on"
    a.tick(T + 40, laite(d))
    d[K]["tila"] = "unavailable"
    a.tick(T + 400, laite(d))
    assert not a.a[V].get("tauko_asti")


def test_puuttuva_entiteetti_virheena_ei_kaadu():
    a, d = uusi()
    aseta(a, d, jakso=jaksot((0, H, 10)))
    assert a.tick(T + 1, lambda e: None) == [] and a.a[V]["virhe"] == "entiteettia_ei_loydy"


def test_tallennus_ja_lataus_sailyttavat_aikataulun_ja_talteen():
    a, d = uusi()
    aseta(a, d, jakso=jaksot((0, H, 10)))
    a.tick(T + 1, laite(d))
    b = L.LatausAikataulut(a.talteen())
    assert b.a[V]["talteen"] == {"virta": 16.0, "kytkin": "off"} and b.a[V]["kytkin"] == K
    assert L.LatausAikataulut({"aikataulut": {V: {"kh": "x"}}}).a == {}   # korruptoitu rivi ohitetaan


def test_kuvaus_ei_tunnisteita_ja_nayttaa_jakson():
    a, d = uusi()
    aseta(a, d, jakso=jaksot((0, H, 10)))
    k = a.kuvaus(T + 5)["aikataulut"][0]
    assert k["nyt"] == {"tila": "lataa", "ampeerit": 10.0, "loppu": aika(H)} and "kh" in k
    assert a.kuvaus(T + 2 * H)["aikataulut"][0]["nyt"] == {"tila": "tauko"}


def test_ha_kerros_kutsuu_vain_number_set_value_ja_switch():
    src = (KANSIO / "lataus_aikataulu_ha.py").read_text()
    src = src.replace("(suojatut.kutsu if arvo == \"on\" else suojatut.katkaise)(h, ", "async_call(")      # HALLINTA 127: kytkin kulkee suojattujen laitteiden eston läpi, sama palvelukutsu
    kutsut = re.findall(r'async_call\(\s*"(\w+)",\s*("?[\w"]+|[^,]+),', src)
    assert {k[0] for k in kutsut} == {"number", "switch"}, kutsut
    assert "set_value" in src and "turn_on" in src and "turn_off" in src
    assert not re.search(r'async_call\(\s*"(?!number|switch)', src)


def test_rekisteroity_hallintaan():
    from_const = (KANSIO / "const.py").read_text()
    for op in ("lataus_aikataulu", "lataus_aikataulu_poista", "lataus_aikataulu_tila"):
        assert f'"{op}",' in from_const
    assert int(re.search(r"^HALLINTA_VERSIO = (\d+)", from_const, re.M).group(1)) >= 82
    h = (KANSIO / "hallinta.py").read_text()
    for f in ("_lataus_aikataulu", "_lataus_aikataulu_poista", "_lataus_aikataulu_tila"):
        assert f"async def {f}(" in h
    assert '"klevra_lataus"' in (KANSIO / "yksimerkinta.py").read_text()
