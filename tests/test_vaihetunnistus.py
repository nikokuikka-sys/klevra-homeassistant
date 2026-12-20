"""🔌 Vaiheen tunnistus kytkentähypyistä (Home 1 20.12.2026). Puhdas algoritmi; HA:n luku on vaiheanalyysi_ha.py."""
import importlib.util
import pathlib

JUURI = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra"
spec = importlib.util.spec_from_file_location("vaihetunnistus", JUURI / "vaihetunnistus.py")
V = importlib.util.module_from_spec(spec)
spec.loader.exec_module(V)
T0 = 1_797_976_800.0


def sarjat(hypyt, kesto=3600, perus=(2.0, 3.0, 4.0)):
    """Rakentaa kolme vaihevirtasarjaa: hypyt = [(t_offset, [dL1, dL2, dL3])], jokainen hyppy pysyy 120 s ja palaa."""
    ulos = [[(T0, perus[i])] for i in range(3)]
    for t, d in hypyt:
        for i in range(3):
            if d[i]:
                ulos[i].append((T0 + t + 0.5, perus[i] + d[i]))
                ulos[i].append((T0 + t + 120, perus[i]))
    for i in range(3):
        ulos[i].append((T0 + kesto, perus[i]))
    return ulos


def tapahtumat(*aikoja, teho=None):
    """[(t_offset, +1/-1)] → tapahtumat."""
    return [{"t": T0 + t, "suunta": s, **({"teho_w": teho} if teho else {})} for t, s in aikoja]


def test_arvioi_yksi_vaihe_ja_muut_vakaat():
    r = V.arvioi_tapahtuma([2, 3, 4], [2.1, 3 + 9.0, 4.2], +1, 2000)
    assert r["tulos"] == "vaihe" and r["vaihe"] == 2


def test_pois_kytkenta_on_alas_ja_suunta_huomioidaan():
    assert V.arvioi_tapahtuma([2, 12, 4], [2, 3, 4], -1, 2000)["vaihe"] == 2
    # päälle-tapahtuma, mutta virta laski: ei hyppyä oikeaan suuntaan
    assert V.arvioi_tapahtuma([2, 12, 4], [2, 3, 4], +1, 2000)["tulos"] == "ei_hyppya"


def test_pieni_hyppy_ei_aanesta():
    assert V.arvioi_tapahtuma([2, 3, 4], [2, 3.6, 4], +1)["tulos"] == "ei_hyppya"


def test_kolmivaiheinen_laite_ei_ole_yksi_vaihe():
    r = V.arvioi_tapahtuma([2, 3, 4], [2 + 8.7, 3 + 8.6, 4 + 8.8], +1, 6000)
    assert r["tulos"] == "kolmi" and "vaihe" not in r


def test_muu_vaihe_liikkuu_mukana_on_epaselva():
    assert V.arvioi_tapahtuma([2, 3, 4], [2 + 9, 3 + 4, 4], +1)["tulos"] == "epaselva"


def test_hyppy_paljon_odotettua_suurempi_hylataan():
    # 2 kW:n laite ≈ 8,7 A; 25 A hyppy on jokin muu
    assert V.arvioi_tapahtuma([2, 3, 4], [2, 3 + 25, 4], +1, 2000)["tulos"] == "ei_sopiva"
    # liian pieni odotettuun nähden (3 kW ≈ 13 A, hyppy 3 A)
    assert V.arvioi_tapahtuma([2, 3, 4], [2, 3 + 3, 4], +1, 3000)["tulos"] == "ei_sopiva"


def test_paata_varma_todennakoinen_ja_ei_tietoa():
    assert V.paata([0, 3, 0])["luottamus"] == "varma" and V.paata([0, 3, 0])["vaihe"] == 2
    assert V.paata([0, 2, 0])["luottamus"] == "todennakoinen"
    assert V.paata([0, 1, 0])["luottamus"] == "ei_tietoa" and V.paata([0, 1, 0])["vaihe"] is None
    assert V.paata([0, 0, 0])["luottamus"] == "ei_tietoa"


def test_paata_ristiriitaiset_aanet_eivat_ole_varmoja():
    assert V.paata([1, 3, 0])["luottamus"] == "todennakoinen"   # 3/4 = 75 % < 80 % mutta ≥ 2/3
    assert V.paata([2, 3, 0])["luottamus"] == "ei_tietoa"       # 60 % < 2/3
    assert V.paata([2, 2, 0])["vaihe"] is None                  # tasapeli
    assert V.paata([1, 4, 0])["luottamus"] == "varma"           # 80 %


def test_paata_kolmivaiheinen():
    p = V.paata([0, 0, 0], kolmi=3)
    assert p["kolmivaiheinen"] and p["luottamus"] == "varma" and p["vaihe"] is None
    assert V.paata([0, 2, 0], kolmi=2)["vaihe"] is None      # tasapeli kolmivaiheisen ja yksivaiheisen välillä ei ole varma
    assert V.paata([0, 1, 0], kolmi=3)["kolmivaiheinen"] and V.paata([0, 1, 0], kolmi=3)["luottamus"] == "todennakoinen"


def test_analyysi_varaaja_loytyy_varmasti_vaiheelta_2():
    hypyt, ev = [], []
    for k in range(4):                                    # neljä kytkentäjaksoa, eri aikoina
        a = 1000 + k * 1000
        hypyt += [(a, [0, 9, 0]), ]
        ev += [(a, +1), (a + 120, -1)]
    s = sarjat(hypyt)
    # pois-kytkennät: virta laskee, kun 120 s jälkeen palataan perustasolle (sarjat() lisää paluun)
    r = V.analysoi([{"id": "switch.varaaja", "nimi": "Lämminvesivaraaja", "tapahtumat": tapahtumat(*ev, teho=2000)}], s)
    v = r["laitteet"][0]
    assert v["vaihe"] == 2 and v["luottamus"] == "varma" and v["tapahtumia"] == 8 and v["aanet"] == [0, 8, 0]
    assert 8.0 <= v["tyypillinen_a"] <= 10.0


def test_analyysi_samanaikaiset_tapahtumat_hylataan():
    s = sarjat([(1000, [0, 9, 0]), (1004, [0, 0, 7])])
    r = V.analysoi([{"id": "a", "nimi": "A", "tapahtumat": tapahtumat((1000, +1))},
                    {"id": "b", "nimi": "B", "tapahtumat": tapahtumat((1004, +1))}], s)
    assert all(x["luottamus"] == "ei_tietoa" and x["tapahtumia"] == 0 for x in r["laitteet"])


def test_analyysi_ei_dataa_ennen_ensimmaista_lukemaa():
    s = sarjat([])
    r = V.analysoi([{"id": "a", "nimi": "A", "tapahtumat": tapahtumat((-500, +1))}], s)
    assert r["laitteet"][0]["tapahtumia"] == 0


def test_analyysi_ei_arvaa_yhdesta_tapahtumasta():
    s = sarjat([(1000, [0, 9, 0])])
    r = V.analysoi([{"id": "a", "nimi": "A", "tapahtumat": tapahtumat((1000, +1))}], s)
    assert r["laitteet"][0]["vaihe"] is None and r["laitteet"][0]["luottamus"] == "ei_tietoa" and r["laitteet"][0]["aanet"] == [0, 1, 0]


def test_analyysi_roskadata_ei_kaada():
    r = V.analysoi([{"id": "a", "tapahtumat": [{"t": "x", "suunta": 1}, {"t": T0, "suunta": 0}, None]}, None],
                   [[("x", 1)], [(T0, "y")], None])
    assert r["laitteet"][0]["tapahtumia"] == 0 and len(r["kuormitus"]) == 3


def test_kuormitus_huippu_p95_ja_keskiarvo():
    s = [(T0, 2.0), (T0 + 60, 10.0), (T0 + 120, 2.0), (T0 + 180, 2.0)]
    k = V.kuormitus(s)
    assert k["huippu_a"] == 10.0 and k["huippu_t"] == T0 + 60 and k["p95_a"] == 10.0 and 3.5 < k["ka_a"] < 4.5
    assert V.kuormitus([]) is None


def test_ehdotus_vain_selvasta_epatasapainosta_ja_varmalta_laitteelta():
    kuormat = [{"p95_a": 8.0}, {"p95_a": 24.0}, {"p95_a": 10.0}]
    laitteet = [{"nimi": "Lämminvesivaraaja", "luottamus": "varma", "vaihe": 2, "tyypillinen_a": 9.0},
                {"nimi": "Arvaus", "luottamus": "todennakoinen", "vaihe": 2, "tyypillinen_a": 8.0}]
    e = V.ehdotukset(kuormat, laitteet)
    assert len(e) == 1 and "L2" in e[0] and "Lämminvesivaraaja" in e[0] and "Arvaus" not in e[0] and "automaattisesti" in e[0]
    assert V.ehdotukset([{"p95_a": 8.0}, {"p95_a": 9.0}, {"p95_a": 10.0}], laitteet) == []
    assert V.ehdotukset([None, {"p95_a": 9.0}, {"p95_a": 10.0}], laitteet) == []
    # epätasapaino ilman varmaa laitetta: kerrotaan, mutta ei nimetä laitetta
    e2 = V.ehdotukset(kuormat, [{"nimi": "Arvaus", "luottamus": "todennakoinen", "vaihe": 2, "tyypillinen_a": 8.0}])
    assert len(e2) == 1 and "Arvaus" not in e2[0] and "siirtää" not in e2[0]


def test_tapahtumat_tehosta_nousu_ja_lasku_ja_pieni_kohina_pois():
    p = [{"t": T0, "arvo": 2}, {"t": T0 + 10, "arvo": 1990}, {"t": T0 + 20, "arvo": 2030}, {"t": T0 + 600, "arvo": 5}, {"t": "x", "arvo": 1}, None]
    e = V.tapahtumat_tehosta(p)
    assert e == [{"t": T0 + 10, "suunta": 1, "teho_w": 1988.0}, {"t": T0 + 600, "suunta": -1, "teho_w": 2025.0}]
    assert V.tapahtumat_tehosta([]) == [] and V.tapahtumat_tehosta(None) == []


def test_saman_laitteen_anturit_eivat_estä_toisiaan():
    s = sarjat([(1000 + k * 1000, [0, 9, 0]) for k in range(3)])
    ev = [(1000 + k * 1000, +1) for k in range(3)]
    # kaksi anturia (esim. pistorasia ja laite) kirjaa saman kytkennän: sama ryhma → ei samanaikaisuutta
    r = V.analysoi([{"id": "sensor.a_teho", "nimi": "Varaaja", "ryhma": "laite1", "tapahtumat": tapahtumat(*ev, teho=2000)},
                    {"id": "sensor.a_toinen", "nimi": "Varaaja 2", "ryhma": "laite1", "tapahtumat": tapahtumat(*ev, teho=2000)}], s)
    assert [x["luottamus"] for x in r["laitteet"]] == ["varma", "varma"]
    # eri ryhmät samalla hetkellä: molemmat hylätään
    r2 = V.analysoi([{"id": "a", "ryhma": "g1", "nimi": "A", "tapahtumat": tapahtumat(*ev)}, {"id": "b", "ryhma": "g2", "nimi": "B", "tapahtumat": tapahtumat(*ev)}], s)
    assert all(x["tapahtumia"] == 0 for x in r2["laitteet"])
