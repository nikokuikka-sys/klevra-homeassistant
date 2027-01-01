"""Älylatauksen laskenta kotona (alylataus_koti.py, ei kytketty). Määräaika pitää aina: myös ilman hintoja, väärällä ennusteella ja pienellä katolla."""
import importlib.util
import pathlib

KANSIO = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra"
spec = importlib.util.spec_from_file_location("alylataus_koti", KANSIO / "alylataus_koti.py")
A = importlib.util.module_from_spec(spec)
spec.loader.exec_module(A)

H, V = 3600, 900
T0 = 1_797_285_600                     # tasatunti
KWH_V = 11 * 0.9 / 4                   # 11 kW laturi: 2,475 kWh akkuun vartissa


def hinnat(tunteja, f, alku=T0):
    return {alku + i * H + k * V: float(f(i)) for i in range(tunteja) for k in range(4)}


def aja(nyt0, maaraaika, pakko, hintafn, ennuste=None, lisa=0.0, lisa_asti=None, katto=None, askel=V):
    """Ajaa suunnitelmaa vartti kerrallaan kuten laturi: lataa, kun `lataa_nyt`. `hintafn(nyt)` antaa sillä hetkellä julkaistut hinnat. → (ladattu kWh, hinnat snt, vartit)."""
    ladattu, maksu, vartit, t = 0.0, 0.0, [], nyt0
    while t < maaraaika:
        julk = hintafn(t)
        s = A.suunnittele(t, julk, ennuste, max(0.0, pakko - ladattu), maaraaika, lisa, lisa_asti, katto_kw=katto)
        if s["lataa_nyt"]:
            e = min(s["teho_kw"] * 0.9 / 4, max(pakko - ladattu, 0) or KWH_V)
            ladattu += e
            vartit.append(t)
        t += askel
    return ladattu, vartit


def test_pakollinen_halvimpiin_julkaistuihin_vartteihin_ja_valmis_ajoissa():
    h = hinnat(14, lambda i: [9, 8, 7, 1, 2, 3, 12, 11, 10, 9, 8, 7, 6, 5][i])
    s = A.suunnittele(T0, h, None, 20.0, T0 + 14 * H)
    assert s["syy"] == "pakollinen" and s["puuttuu_kwh"] == 0 and not s["lataa_nyt"]
    tunnit = sorted({(t - T0) // H for t in s["sitova"]})
    assert tunnit == [3, 4, 5]                                               # 20 kWh = 8,1 varttia: kolme halvinta tuntia
    assert abs(sum(kw * 0.9 / 4 for kw in s["sitova"].values()) - 20.0) < 0.05
    ladattu, vartit = aja(T0, T0 + 14 * H, 20.0, lambda t: h)
    assert ladattu >= 20.0 - 1e-6 and {(t - T0) // H for t in vartit} == {3, 4, 5}


def test_ilman_hintoja_lataus_alkaa_viimeisella_aloitushetkella_ja_ehtii():
    s = A.suunnittele(T0, {}, None, 20.0, T0 + 14 * H)
    assert not s["lataa_nyt"] and s["syy"] == "ei_hintoja_odottaa_viimeista_aloitushetkea"
    ladattu, vartit = aja(T0, T0 + 14 * H, 20.0, lambda t: {})
    assert ladattu >= 20.0 - 1e-6                                            # netti poikki koko yön: auto on silti valmis
    assert vartit[0] >= T0 + 14 * H - 20.0 / 9.9 * H * 1.25 - V and vartit[-1] < T0 + 14 * H
    assert A.suunnittele(T0 + 12 * H, {}, None, 20.0, T0 + 14 * H)["syy"] == "viimeinen_aloitushetki"


def test_sabotaasi_ilman_viimeista_aloitushetkea_auto_jaisi_tyhjaksi(monkeypatch):
    monkeypatch.setattr(A, "viimeinen_aloitus", lambda *a: None)
    ladattu, _ = aja(T0, T0 + 14 * H, 20.0, lambda t: {})
    assert ladattu == 0.0


def test_hinnat_loppuvat_ennen_maaraaikaa_eika_uusia_tule():
    h = hinnat(6, lambda i: 20 - i)                                           # hinnat vain 6 h, määräaika 14 h päässä, loppu tuntematon
    ladattu, vartit = aja(T0, T0 + 14 * H, 30.0, lambda t: h)
    assert ladattu >= 30.0 - 1e-6 and vartit[-1] < T0 + 14 * H
    myohassa = hinnat(14, lambda i: 20 - i if i < 6 else 1)                    # sama, mutta halvat hinnat julkaistaan 4 h päästä
    arvio = {T0 + i * H: 2.0 for i in range(6, 14)}                            # arvio lupaa halpaa yötä: pakollinen saa odottaa julkaisua
    ladattu2, vartit2 = aja(T0, T0 + 14 * H, 30.0, lambda t: h if t < T0 + 4 * H else myohassa, ennuste=arvio)
    assert ladattu2 >= 30.0 - 1e-6 and min(vartit2) >= T0 + 6 * H             # oikea hinta korvasi arvion: ladattiin halvalla
    ladattu3, vartit3 = aja(T0, T0 + 14 * H, 30.0, lambda t: h, ennuste=arvio)   # arvio petti: hintoja ei koskaan tullut
    assert ladattu3 >= 30.0 - 1e-6 and vartit3[-1] < T0 + 14 * H              # viimeinen aloitushetki hoiti: auto on valmis


def test_ennuste_pettaa_pakollinen_on_silti_ladattu():
    h = hinnat(8, lambda i: 10)                                               # julkaistu 8 h tasahintaa
    ennuste = {T0 + i * H: -5.0 for i in range(8, 40)}                         # arvio lupaa negatiivista hintaa myöhemmin
    s = A.suunnittele(T0, h, ennuste, 20.0, T0 + 8 * H, lisa_kwh=30.0, lisa_asti=T0 + 40 * H)
    assert abs(sum(kw * 0.9 / 4 for t, kw in s["sitova"].items()) - 20.0) < 0.05        # pakollinen kokonaan julkaistuilla hinnoilla
    assert s["alustava"] and all(x["ennuste"] and x["alku"] >= T0 + 8 * H for x in s["alustava"])
    assert abs(sum(x["kw"] * 0.9 / 4 for x in s["alustava"]) * 4 - 30.0) < 0.1 or abs(sum(x["kw"] * 0.9 for x in s["alustava"]) - 30.0) < 0.1   # täydennys odottaa arviota
    ladattu, _ = aja(T0, T0 + 8 * H, 20.0, lambda t: h, ennuste=ennuste)
    assert ladattu >= 20.0 - 1e-6


def test_taydennys_ladataan_nyt_jos_arvio_ei_ole_epavarmuuslisan_verran_halvempi():
    h = hinnat(8, lambda i: 4)
    s = A.suunnittele(T0, h, {T0 + i * H: 3.0 for i in range(8, 40)}, 0.0, T0 + 8 * H, lisa_kwh=10.0, lisa_asti=T0 + 40 * H)
    assert s["alustava"] == [] and abs(sum(kw * 0.9 / 4 for kw in s["sitova"].values()) - 10.0) < 0.05   # 3 + 1,5 > 4: ei lykätä
    s2 = A.suunnittele(T0, h, {T0 + i * H: 1.0 for i in range(8, 40)}, 0.0, T0 + 8 * H, lisa_kwh=10.0, lisa_asti=T0 + 40 * H)
    assert s2["sitova"] == {} and s2["syy"] == "taydennys_odottaa_halvempaa" and not s2["lataa_nyt"]
    s3 = A.suunnittele(T0, h, {T0 + i * H: 1.0 for i in range(8, 40)}, 0.0, T0 + 8 * H, lisa_kwh=10.0, lisa_asti=T0 + 40 * H, epavarmuus_snt=(0,) + (5.0,) * 7)
    assert s3["alustava"] == []                                               # suuri mitattu ennustevirhe: arvioon ei luoteta


def test_kuormanhallinnan_katto_rajaa_tehon_ja_aikaistaa_aloitusta():
    h = hinnat(14, lambda i: [9, 8, 7, 1, 2, 3, 12, 11, 10, 9, 8, 7, 6, 5][i])
    s = A.suunnittele(T0, h, None, 20.0, T0 + 14 * H, katto_kw=3.7)
    assert s["teho_kw"] == 3.7 and max(s["sitova"].values()) <= 3.7 and len(s["sitova"]) >= 24   # 20 kWh vaatii yli 6 h
    nolla = A.suunnittele(T0, h, None, 20.0, T0 + 14 * H, katto_kw=0)
    assert nolla["sitova"] == {} and nolla["puuttuu_kwh"] == 20.0 and not nolla["lataa_nyt"]   # katto 0: ei ladata, puute kerrotaan
    assert A.viimeinen_aloitus(20.0, 3.7 * 0.9, T0 + 14 * H) < A.viimeinen_aloitus(20.0, 11 * 0.9, T0 + 14 * H)
    s0 = A.suunnittele(T0 + 13 * H, h, None, 20.0, T0 + 14 * H)
    assert s0["puuttuu_kwh"] > 9 and s0["lataa_nyt"]                          # määräaika liian lähellä: kerrotaan, paljonko jää puuttumaan


def test_negatiivinen_hinta_on_halvin_ja_puuttuva_vartti_ei_ole_ehdokas():
    h = hinnat(10, lambda i: -3 if i == 7 else 5)
    del h[T0 + 2 * H]                                                         # yksi vartti ilman hintaa
    s = A.suunnittele(T0, h, None, 5.0, T0 + 10 * H)
    assert {(t - T0) // H for t in s["sitova"]} == {7} and T0 + 2 * H not in s["sitova"]
    assert A.suunnittele(T0, {T0: None, T0 + V: float("nan")}, None, 0.0, T0 + H)["sitova"] == {}
