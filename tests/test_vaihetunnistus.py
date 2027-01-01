"""🔌 Vaiheen tunnistus (versio 2). Puhdas algoritmi; HA:n luku on vaiheanalyysi_ha.py.

Yhteinen aineisto `tests/aineisto/vaihetunnistus.json` on sama tiedosto kuin palvelimen repossa: palvelimen JavaScript-malli ja tämä toteutus
laskevat siitä samat luvut. Aineisto on keksitty (simuloitu koti). Jos algoritmia muutetaan, aineisto tehdään uudelleen palvelimen repossa."""
import importlib.util
import json
import pathlib

JUURI = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra"
spec = importlib.util.spec_from_file_location("vaihetunnistus", JUURI / "vaihetunnistus.py")
V = importlib.util.module_from_spec(spec)
spec.loader.exec_module(V)
A = json.loads((pathlib.Path(__file__).parent / "aineisto" / "vaihetunnistus.json").read_text(encoding="utf-8"))
T0 = 1_797_984_000.0   # vuorokauden alku (UTC)


def lahella(a, b, tarkkuus=1e-6):
    return a == b if a is None or b is None else abs(a - b) <= tarkkuus * max(1.0, abs(b))


# ── Yhteinen aineisto: samat luvut kuin palvelimen mallilla ──

def test_rajat_ja_selitykset_ovat_samat_kuin_palvelimen_mallissa():
    assert {k: float(v) for k, v in A["rajat"].items()} == {k: float(v) for k, v in V.RAJAT.items()}
    assert list(A["selitykset"]) == list(V.SELITYKSET)
    assert all(lahella(a, b) for n in V.SELITYKSET for a, b in zip(A["selitykset"][n], V.SELITYKSET[n]))


def test_porras_uskottavuus_ja_tila_jokaisen_kytkennan_jalkeen():
    portaita = 0
    for ajo in A["ajot"]:
        lista = []
        for i, k in enumerate(ajo["kytkennat"]):
            missa = f"{ajo['koti']}/{ajo['laite']}#{i}"
            p, o = V.porras(k["naytteet"], k["tapa"], k["suunta"]), k["odotus"]
            if not p["ok"]:
                assert o["porras"].get("syy") == p["syy"], missa
            else:
                portaita += 1
                assert all(lahella(p["d"][j], o["porras"]["d"][j]) and lahella(p["s"][j], o["porras"]["s"][j]) for j in range(3)), missa
                ll = V.uskottavuus(p, k["suunta"], k["teho_w"], k["suure"], k["akku"])
                assert all(lahella(ll[s], o["ll"][s]) for s in V.SELITYKSET), missa
                lista.append({"ll": ll, "paiva": k["paiva"]})
            tila = V.paata(lista)
            assert (tila["tila"], tila["selitys"], tila["tukea"], bool(tila.get("muuttui"))) == (o["tila"], o["selitys"], o["tukea"], o["muuttui"]), missa
    assert len(A["ajot"]) == 9 and portaita > 90


def test_portaaton_kuorma_samat_kertoimet():
    for x in A["portaattomat"]:
        k, o = V.korrelaatio(x["laite"], x["vaiheet"]), x["odotus"]
        assert k["ok"] == o["ok"] and k.get("tila") == o["tila"] and k.get("selitys") == o["selitys"], x["koti"]
        assert all(lahella(a, b) for a, b in zip(k["kertoimet"], o["kertoimet"])), x["koti"]


def test_aineiston_varma_ei_ole_koskaan_vaara():
    for i, ajo in enumerate(A["ajot"]):
        for n, k in enumerate(ajo["kytkennat"]):
            if k["odotus"]["tila"] == "varma":
                assert k["odotus"]["selitys"] == ajo["totuus"] and (i != 0 or n < 10)


# ── Sarjoista kytkentöihin (analysoi) ──

def sarjat(portaat, kesto=4 * 86400, perus=(2.0, 3.0, 4.0), askel=2):
    """Kolme vaihevirtasarjaa (A), lukema `askel` s välein portaiden ympärillä: portaat = [(t, [dL1, dL2, dL3], kesto_s)]."""
    ulos = [[(T0, perus[i])] for i in range(3)]
    for t, d, k in portaat:
        for i in range(3):
            for s in range(-70, k + 70, askel):
                ulos[i].append((T0 + t + s, perus[i] + (d[i] if 0 <= s < k else 0.0)))
    for i in range(3):
        ulos[i].sort()
        ulos[i].append((T0 + kesto, perus[i]))
    return ulos


def kytkennat(ajat, kesto=300, teho=None):
    ulos = []
    for t in ajat:
        ulos.append({"t": T0 + t, "suunta": 1, **({"teho_w": teho} if teho else {})})
        ulos.append({"t": T0 + t + kesto, "suunta": -1, **({"teho_w": teho} if teho else {})})
    return ulos


AJAT = [3600, 9000, 90000, 97000, 180000]   # kolmelta eri päivältä


def test_yksivaiheinen_laite_tunnistuu_varmaksi_kahdelta_paivalta():
    s = sarjat([(t, [0, 8.7, 0], 300) for t in AJAT])
    r = V.analysoi([{"id": "sensor.a", "nimi": "Lämmitin", "tapahtumat": kytkennat(AJAT, teho=2000)}], s)
    l = r["laitteet"][0]
    assert (l["ryhma"], l["varmuus"], l["vaiheet"]) == ("L2", "varma", [2]) and l["kytkentoja"] == 10 and l["tyypillinen_a"] == 8.7
    assert (l["vaihe"], l["kolmivaiheinen"], l["luottamus"]) == (2, False, "varma")   # vanhat kentät vanhalle palvelimelle
    assert r["versio"] == 2 and l["tuettu"] == T0 + 180000 + 300


def test_sama_paiva_ei_riita_varmaan():
    ajat = [3600, 5000, 7000, 9000]
    r = V.analysoi([{"id": "sensor.a", "tapahtumat": kytkennat(ajat, teho=2000)}], sarjat([(t, [0, 8.7, 0], 300) for t in ajat]))
    assert (r["laitteet"][0]["ryhma"], r["laitteet"][0]["varmuus"]) == ("L2", "todennakoinen")


def test_kolmivaiheinen_ja_kaksivaiheinen_ovat_omat_ryhmansa():
    s3 = sarjat([(t, [16, 16, 16], 300) for t in AJAT])
    s2 = sarjat([(t, [6.5, 0, 6.5], 300) for t in AJAT])
    k3 = V.analysoi([{"id": "sensor.laturi", "tapahtumat": kytkennat(AJAT, teho=11000)}], s3)["laitteet"][0]
    k2 = V.analysoi([{"id": "switch.liesi", "tapahtumat": kytkennat(AJAT)}], s2)["laitteet"][0]
    assert (k3["ryhma"], k3["vaiheet"], k3["varmuus"], k3["kolmivaiheinen"], k3["tyypillinen_a"]) == ("kolmi", [1, 2, 3], "varma", True, 16.0)
    assert (k2["ryhma"], k2["vaiheet"], k2["varmuus"], k2["luottamus"]) == ("L1+L3", [1, 3], "varma", "ei_tietoa")


def test_ilman_porrasta_ei_arvausta_ja_syy_kerrotaan():
    r = V.analysoi([{"id": "light.a", "tapahtumat": kytkennat(AJAT)}, {"id": "light.b", "tapahtumat": []}], sarjat([]))
    a, b = (next(x for x in r["laitteet"] if x["id"] == i) for i in ("light.a", "light.b"))
    assert (a["ryhma"], a["varmuus"], a["syy"]) == ("ei_tiedeta", None, "liian_pieni") and (b["syy"], b["kytkentoja"]) == ("ei_kytkentoja", 0)


def test_aina_yhdessa_kytkeytyvat_laitteet_jaavat_tuntemattomiksi():
    s = sarjat([(t, [0, 8.7, 4.0], 300) for t in AJAT])
    r = V.analysoi([{"id": "switch.a", "tapahtumat": kytkennat(AJAT)}, {"id": "switch.b", "tapahtumat": kytkennat([t + 3 for t in AJAT])}], s)
    assert all((l["ryhma"], l["syy"]) == ("ei_tiedeta", "kytkeytyy_yhdessa") for l in r["laitteet"])


def test_saman_laitteen_anturit_eivat_ole_toinen_laite():
    s = sarjat([(t, [0, 8.7, 0], 300) for t in AJAT])
    r = V.analysoi([{"id": "sensor.a_teho", "ryhma": "laite1", "tapahtumat": kytkennat(AJAT, teho=2000)},
                    {"id": "switch.a", "ryhma": "laite1", "tapahtumat": kytkennat([t + 1 for t in AJAT])}], s)
    assert [l["ryhma"] for l in r["laitteet"]] == ["L2", "L2"]


def test_pelkat_virrat_ja_tuotanto_ei_tunnisteta():
    s = sarjat([(t, [0, 8.7, 0], 300) for t in AJAT])
    r = V.analysoi([{"id": "sensor.a", "tapahtumat": kytkennat(AJAT, teho=2000)}], s, suure="virta", tuotanto=True)
    assert (r["laitteet"][0]["ryhma"], r["laitteet"][0]["syy"], r["syy_laitteille"]) == ("ei_tiedeta", "virta_ja_tuotanto", "virta_ja_tuotanto")
    t = V.analysoi([{"id": "sensor.a", "tapahtumat": kytkennat(AJAT, teho=2000)}], [[(x, a * 230) for x, a in v] for v in s], suure="teho", akku="tuntematon")
    assert (t["laitteet"][0]["ryhma"], t["laitteet"][0]["syy"]) == ("ei_tiedeta", "akku_peittaa")


def test_tehomittari_ja_kotiakku_tunnistuu_kun_invertteri_tiedetaan():
    # Kolmivaiheinen akku tasaa summan: 2 kW vaiheella 1 näkyy harvalla mittarilla (lukema 10 s välein) asettuneena +2/3, −1/3, −1/3.
    s = [[(x, a * 230) for x, a in v] for v in sarjat([(t, [5.8, -2.9, -2.9], 300) for t in AJAT], askel=10)]
    r = V.analysoi([{"id": "sensor.a", "tapahtumat": kytkennat(AJAT, teho=2000)}], s, suure="teho", akku="sym")
    assert (r["laitteet"][0]["ryhma"], r["laitteet"][0]["varmuus"]) == ("L1", "varma")


def test_kuormitus_ja_paivat():
    s = sarjat([(t, [0, 8.7, 0], 300) for t in AJAT])
    r = V.analysoi([], s)
    k = r["kuormitus"][1]
    assert (k["vaihe"], k["huippu_a"], k["jatkuva_a"], k["p10_a"]) == (2, 11.7, 3.0, 3.0) and T0 <= k["huippu_t"] <= T0 + 4 * 86400
    assert {p["vaihe"] for p in r["paivat"]} == {1, 2, 3} and len({p["paiva"] for p in r["paivat"]}) >= 3
    assert V.kuormitus([]) is None and V.kuormitus([(0, -460.0), (10, 230.0)], 1 / 230)["huippu_a"] == 2.0   # tuotanto itseisarvona


def test_ehdotus_vain_varmasta_laitteesta_ja_aina_ammattilaiselle():
    s = sarjat([(t, [0, 0, 8.7], 300) for t in AJAT], perus=(2.0, 2.0, 9.0))
    r = V.analysoi([{"id": "sensor.a", "nimi": "Lattialämmitys", "tapahtumat": kytkennat(AJAT, teho=2000)}], s)
    e = r["ehdotukset"][0]
    assert (e["mista"], e["laite_id"], e["virta_a"], e["huippu_jalkeen_a"]) == (3, "sensor.a", 8.7, 9.0) and e["mihin"] in (1, 2)
    assert "vain sähköalan ammattilainen" in e["teksti"]
    assert V.ehdotukset([V.kuormitus(x) for x in s], [{**r["laitteet"][0], "varmuus": "todennakoinen"}]) == []


def test_tapahtumat_tehosta_ja_tilasta():
    assert V.tapahtumat_tehosta([{"t": 1, "arvo": 0}, {"t": 2, "arvo": 30}, {"t": 3, "arvo": 2000}, {"t": 4, "arvo": 5}]) == [
        {"t": 3.0, "suunta": 1, "teho_w": 1970.0}, {"t": 4.0, "suunta": -1, "teho_w": 1995.0}]
    assert V.tapahtumat_tilasta([{"t": 1, "tila": "off"}, {"t": 2, "tila": "on"}, {"t": 3, "tila": "unavailable"}, {"t": 4, "tila": "on"}, {"t": 5, "tila": "off"}]) == [
        {"t": 2.0, "suunta": 1}, {"t": 5.0, "suunta": -1}]


def test_roskasyote_ei_kaada():
    assert V.analysoi(None, None)["laitteet"] == [] and V.analysoi([{"id": "x", "tapahtumat": [None, {"t": "a"}]}], [[("x", 1)], None, []])["laitteet"][0]["ryhma"] == "ei_tiedeta"
    assert V.porras([])["ok"] is False and V.paata([])["tila"] == "ei_tiedeta"
