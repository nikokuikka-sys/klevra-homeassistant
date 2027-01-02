"""🧾 Kotiloki (kotiloki.py, kotiloki_ha.py; 2.1.2027). Ilman Home Assistantia: puhtaat osat ja HA-kerros keksityllä hassilla.

Kaikki nimet, osoitteet ja tunnukset ovat keksittyjä. 🔴 Yksikään niistä ei saa näkyä tuloksessa eikä levyn puskurissa."""
import asyncio
import builtins
import json
import re
import os
import sys
import types
from datetime import datetime, timezone

import pytest

import test_kuorma_hallinta as P

KANSIO = P.KANSIO
for nimi in ("kotiloki",):
    spec = P.importlib.util.spec_from_file_location(f"klevra_t.{nimi}", KANSIO / f"{nimi}.py")
    mod = P.importlib.util.module_from_spec(spec)
    sys.modules[f"klevra_t.{nimi}"] = mod
    spec.loader.exec_module(mod)
K = sys.modules["klevra_t.kotiloki"]

T0 = 1_798_000_000          # tammikuu 2027
TUNNETUT = frozenset({"shelly", "starlink", "recorder", "zha", "klevra"})
# Keksityt yksityistiedot: sähköposti, MAC (kolme muotoa), IPv4, IPv6, Wi-Fi-verkon nimi, tunnus ja katuosoite.
SALAT = ["maija.esimerkki@example.com", "AA:BB:CC:DD:EE:01", "aabbccddee02", "aa-bb-cc-dd-ee-03", "10.0.0.117", "fe80::1ff:fe23:4567:890a",
         "MokkiVerkko_5G", "eyJhbGciOiJIUzI1NiJ9.salainen", "sk_live_Salainen123", "Esimerkkitie 12 B", "Maijan puhelin", "Esimerkki"]
LAITE = "0123456789abcdef0123456789abcdef"
LAITE2 = "fedcba9876543210fedcba9876543210"


def rivi(aika, taso, nimi, viesti):
    return f"{aika} {taso} (MainThread) [{nimi}] {viesti}"


LOKI = [
    rivi("2027-01-02 13:00:01.123", "ERROR", "homeassistant.components.shelly", "Error fetching shellyplus1pm-aabbccddee02 data: Timeout at 10.0.0.117"),
    rivi("2027-01-02 13:00:05.000", "ERROR", "homeassistant.components.shelly", "Timeout connecting to AA:BB:CC:DD:EE:01"),
    rivi("2027-01-02 13:10:00.000", "WARNING", "maija.esimerkki@example.com", "Login attempt failed for maija.esimerkki@example.com password sk_live_Salainen123"),
    rivi("2027-01-02 13:20:00.000", "ERROR", "custom_components.maijan_oma", "Cannot connect to SSID MokkiVerkko_5G (aa-bb-cc-dd-ee-03), token eyJhbGciOiJIUzI1NiJ9.salainen"),
    rivi("2027-01-02 13:21:00.000", "WARNING", "homeassistant.components.starlink", "Location Esimerkkitie 12 B unreachable via fe80::1ff:fe23:4567:890a"),
    "Traceback (most recent call last):",
    '  File "/config/custom_components/maijan_oma/__init__.py", line 3, in <module> maija.esimerkki@example.com',
    rivi("2027-01-02 13:30:00.000", "ERROR", "homeassistant.core", "Jotain aivan muuta: Maijan puhelin"),
    rivi("2027-01-02 14:02:00.000", "INFO", "homeassistant.components.shelly", "ei kuulu mukaan 10.0.0.117"),
    rivi("2027-01-02 14:03:00.000", "CRITICAL", "homeassistant.components.recorder", "database disk image is malformed"),
]


def ei_salaisuuksia(teksti):
    pieni = teksti.lower()
    for s in SALAT:
        assert s.lower() not in pieni, s


def rengas(nyt=T0):
    r = K.Rengas()
    r.palauta(None, nyt)
    return r


# ── 1. Järjestelmälokin luokittelu ─────────────────────────────────────────────────────────────

def test_luokittelu_lahde_vain_tunnettu_domain_ja_suljettu_luokka():
    o = K.luokittele_rivit(LOKI, TUNNETUT, timezone.utc)
    assert [(x[1], x[2], x[3]) for x in o] == [
        ("shelly", "aikakatkaisu", "error"), ("shelly", "aikakatkaisu", "error"), ("muu", "kirjautuminen_epaonnistui", "warning"),
        ("muu", "yhteys_katkesi", "error"), ("starlink", "yhteys_katkesi", "warning"), ("ydin", "muu_virhe", "error"), ("recorder", "tallennin", "critical")]
    assert all(x[2] in K.LUOKKANIMET for x in o)


def test_sahkoposti_integraation_nimena_on_muu_ja_tuntematon_rivi_muu_virhe():
    assert K.lahde("maija.esimerkki@example.com", TUNNETUT) == "muu"
    assert K.lahde("homeassistant.components.ei_tunnettu", TUNNETUT) == "muu"
    assert K.lahde("homeassistant.components.AA:BB:CC:DD:EE:01", TUNNETUT | {"AA:BB:CC:DD:EE:01"}) == "muu"      # tunnettukin nimi hylätään, jos se ei ole domainin muotoa
    assert K.lahde("custom_components.klevra.hallinta", TUNNETUT) == "klevra"
    assert K.luokka("täysin tuntematon viesti") == "muu_virhe"


def test_tuntisummat_maara_ensimmainen_ja_viimeinen():
    r = rengas()
    r.loki(K.luokittele_rivit(LOKI, TUNNETUT, timezone.utc), T0, 10.0)
    r.loki(K.luokittele_rivit(LOKI[:1], TUNNETUT, timezone.utc), T0, 20.0)       # sama tunti ja luokka uudestaan → sama rivi
    shelly = [x for x in r.rivit if x["l"] == "loki" and x["lahde"] == "shelly"]
    assert len(shelly) == 1 and shelly[0]["n"] == 3
    tunti = datetime(2027, 1, 2, 13, tzinfo=timezone.utc).timestamp()
    assert shelly[0]["t"] == tunti and shelly[0]["eka"] == tunti + 1 and shelly[0]["vika"] == tunti + 5


def test_yksityistiedot_eivat_ole_tuloksessa_eivatka_levylla(tmp_path):
    r = rengas()
    r.loki(K.luokittele_rivit(LOKI, TUNNETUT, timezone.utc), T0, 1.0)
    nahdyt = {}
    muisti = [{"name": "maija.esimerkki@example.com", "message": ["Maijan puhelin 10.0.0.117 timed out"], "level": "ERROR", "timestamp": T0 - 50, "count": 4,
               "exception": "OSError: AA:BB:CC:DD:EE:01", "source": ["/config/Esimerkkitie 12 B.py", 1]}]
    r.loki(K.luokittele_muisti(muisti, TUNNETUT, nahdyt), T0, 2.0)
    # Laitteen nimi ja malli vain valinnassa, eivät tuloksessa. Kutsuja yrittää myös tuoda vapaata tekstiä kenttiin.
    r.lisaa({"l": "laite", "laite": LAITE, "mika": "katosi", "lk": "paikallinen", "nimi": "Maijan puhelin", "ip": "10.0.0.117"}, T0, 3.0)
    assert r.lisaa({"l": "laite", "laite": "aabbccddee02", "mika": "katosi", "lk": "paikallinen"}, T0, 3.0) is None
    assert r.lisaa({"l": "kuorma", "syy": "Esimerkkitie 12 B"}, T0, 3.0) is None
    assert r.lisaa({"l": "hallinta", "toiminto": "maija.esimerkki@example.com", "ok": True}, T0, 3.0) is None
    assert r.lisaa({"l": "vapaa", "teksti": "MokkiVerkko_5G"}, T0, 3.0) is None
    r.lisaa({"l": "komento", "lahde": "palvelin", "laji": "kytkin", "tulos": "ok", "arvo": "MokkiVerkko_5G", "viesti": "sk_live_Salainen123"}, T0, 4.0)
    tulos = json.dumps(r.raportti(T0), ensure_ascii=False)
    ei_salaisuuksia(tulos)
    polku = str(tmp_path / "kotiloki.json")
    assert K.kirjoita(polku, r)
    ei_salaisuuksia(open(polku, encoding="utf-8").read())
    assert '"muu"' in tulos and "kirjautuminen_epaonnistui" in tulos and LAITE in tulos
    assert [x["n"] for x in r.rivit if x["l"] == "loki" and x["taso"] == "error" and x["luokka"] == "aikakatkaisu" and x["lahde"] == "muu"] == [4]


def test_muistin_merkinta_ei_kertaudu():
    nahdyt, m = {}, [{"name": "homeassistant.components.shelly", "message": ["timeout"], "level": "ERROR", "timestamp": T0, "count": 2}]
    assert [x[4] for x in K.luokittele_muisti(m, TUNNETUT, nahdyt)] == [2]
    assert K.luokittele_muisti(m, TUNNETUT, nahdyt) == []
    m[0]["count"] = 5
    assert [x[4] for x in K.luokittele_muisti(m, TUNNETUT, nahdyt)] == [3]


# ── 2. Lokitiedoston luku: kierto ja suuri tiedosto ────────────────────────────────────────────

def test_loki_kiertaa_edellisen_loppu_ja_uusi_alusta(tmp_path):
    p = str(tmp_path / "home-assistant.log")
    open(p, "w").write("a1\na2\n")
    l = K.LokiLukija()
    assert l.lue(p) == ["a1", "a2"]
    open(p, "a").write("a3\n")
    assert l.lue(p) == ["a3"]
    open(p, "a").write("a4\n")
    os.rename(p, p + ".1")                      # Home Assistant käynnistyi: vanha loki siirtyi, uusi alkoi
    open(p, "w").write("b1\n")
    assert l.lue(p) == ["a4", "b1"]
    assert l.lue(p) == []
    l2 = K.LokiLukija(l.talteen())              # jatkokohta säilyy levyn kautta
    open(p, "a").write("b2\n")
    assert l2.lue(p) == ["b2"]
    assert K.LokiLukija().lue(str(tmp_path / "ei-ole.log")) is None


def test_sadan_megatavun_lokia_ei_lueta_kokonaan(tmp_path, monkeypatch):
    p = str(tmp_path / "home-assistant.log")
    with open(p, "wb") as f:
        f.truncate(100 * 1024 * 1024)           # harva tiedosto: ei vie levyä
        f.seek(0, 2)
        f.write(b"\n" + LOKI[0].encode() + b"\n")
    luettu = {"n": 0}
    oikea = builtins.open

    class Kaare:
        def __init__(self, *a, **kw):
            self.f = oikea(*a, **kw)

        def __enter__(self):
            return self

        def __exit__(self, *x):
            self.f.close()

        def seek(self, *a):
            return self.f.seek(*a)

        def read(self, n=-1):
            d = self.f.read(n)
            luettu["n"] += len(d)
            return d

    monkeypatch.setattr(builtins, "open", Kaare)
    l = K.LokiLukija()
    rivit = l.lue(p)
    monkeypatch.setattr(builtins, "open", oikea)
    assert luettu["n"] <= K.LOKI_LUKU_TAVUA and rivit[-1] == LOKI[0]
    # Jatkokohdan jälkeen kasvanut 50 Mt: luetaan vain loppu, ja ohitettu määrä kerrotaan.
    with oikea(p, "ab") as f:
        f.truncate(150 * 1024 * 1024)
    luettu["n"] = 0
    monkeypatch.setattr(builtins, "open", Kaare)
    l.lue(p)
    monkeypatch.setattr(builtins, "open", oikea)
    assert luettu["n"] <= K.LOKI_LUKU_TAVUA and l.ohitettu > 40 * 1024 * 1024


# ── 3. Rengaspuskuri: katto, uudelleenkäynnistys, kello, levy ──────────────────────────────────

def test_kova_katto_tavut_rivit_ja_ika():
    r = rengas()
    for i in range(30_000):
        r.lisaa({"l": "yhteys", "mika": "poikki", "syy": "aikakatkaisu"}, T0 + i, float(i))
    assert r.tavua <= K.MAX_TAVUA and len(r.rivit) <= K.MAX_RIVEJA and r.pudotettu > 0
    assert len(json.dumps(r.talteen(), separators=(",", ":"))) < 1_300_000
    r2 = rengas()
    r2.lisaa({"l": "yhteys", "mika": "poikki"}, T0, 0.0)
    r2.lisaa({"l": "yhteys", "mika": "palasi", "kesto_s": 5}, T0 + 8 * 86400, 8 * 86400.0)
    assert [x["mika"] for x in r2.rivit] == ["palasi"]            # yli 7 vrk vanha putosi


def test_uudelleenkaynnistys_puskuri_sailyy_ja_tunnisteet_pysyvat(tmp_path):
    polku = str(tmp_path / "k.json")
    r = rengas()
    r.palvelimen_aika(T0, 100.0)
    r.lisaa({"l": "yhteys", "mika": "poikki"}, T0 + 10, 110.0)
    idt = [e["id"] for e in r.raportti(T0 + 20)["tapahtumat"]]
    assert K.kirjoita(polku, r)
    r2 = K.avaa(polku, T0 + 500)
    r2.lisaa({"l": "yhteys", "mika": "palasi", "kesto_s": 400}, T0 + 500, 3.0)          # uusi käynnistyskerta: laskuri alkoi alusta
    t = r2.raportti(T0 + 600)["tapahtumat"]
    assert [e["id"] for e in t][:len(idt)] == idt and len({e["id"] for e in t}) == len(t)
    assert t[0]["t"] == T0 + 10 and "kello" not in t[0]                                 # vanhan käynnistyskerran aika säilyi oikeana
    assert t[-1]["kello"] == "laite"                                                    # uusi: palvelinta ei ole vielä kuultu


def test_vioittunut_tiedosto_ei_kaada_vaan_alkaa_tyhjasta(tmp_path):
    polku = str(tmp_path / "k.json")
    open(polku, "w").write('{"versio": 2, "rivit": [{"l": "yhteys"')
    assert K.lue(polku) is False and K.lue(str(tmp_path / "ei.json")) is None
    r = K.Rengas()
    r.palauta(K.lue(polku), T0)
    assert [x["mika"] for x in r.rivit] == ["puskuri_vioittunut"]
    r3 = K.Rengas()
    r3.palauta({"versio": 2, "sarja": "0a1b2c3d", "rivit": [{"l": "yhteys", "t": T0, "n_": 4, "mika": "poikki", "salainen": "Maijan puhelin"}, {"l": "x"}, "roskaa"]}, T0)
    assert r3.rivit == [{"l": "yhteys", "t": T0, "n_": 4, "m_": 0, "mika": "poikki"}] and r3.sarja == "0a1b2c3d"      # levyltäkin vain suljettu muoto


def test_kello_vaarassa_aika_korjataan_palvelimen_kellosta():
    r = rengas(nyt=1000.0)                       # sähkökatkon jälkeen kello on vuodessa 1970
    r.lisaa({"l": "ha", "mika": "kaynnistys", "t": 1000}, 1000.0, 5.0)
    r.lisaa({"l": "yhteys", "mika": "poikki", "syy": "yhteysvirhe"}, 1010.0, 15.0)
    r.lisaa({"l": "kuorma", "syy": "mittari_ei_vastaa", "raja_a": 6}, 1020.0, 25.0)
    assert len(r.rivit) == 3                     # väärä kello ei tyhjennä puskuria
    ennen = r.raportti(1030.0)["tapahtumat"]
    assert all(e.get("kello") == "laite" for e in ennen) and r.raportti(1030.0)["kello_varmistettu"] is False
    r.palvelimen_aika(T0 + 100, 105.0)           # netti palasi: palvelimen Date-otsake
    jalkeen = {e["l"]: e for e in r.raportti(T0 + 100)["tapahtumat"]}
    assert jalkeen["yhteys"]["t"] == T0 + 10 and jalkeen["kuorma"]["t"] == T0 + 20 and "kello" not in jalkeen["kuorma"]
    assert r.raportti(T0 + 100)["kello_varmistettu"] is True


def test_kello_siirtyy_kesken_ilman_palvelinta_ja_taaksepain():
    r = rengas(nyt=1000.0)
    r.lisaa({"l": "yhteys", "mika": "poikki"}, 1010.0, 10.0)
    r.lisaa({"l": "netti", "lahde": "antenni", "mika": "poikki"}, T0 + 60, 60.0)          # kello haettiin netistä: hyppy
    t = r.raportti(T0 + 61)["tapahtumat"]
    assert [e["t"] for e in t] == [T0 + 10, T0 + 60] and all(e["kello"] == "laite" for e in t)
    r.lisaa({"l": "netti", "lahde": "antenni", "mika": "palasi", "kesto_s": 30}, T0 - 3600 + 90, 90.0)      # kello siirtyi tunnin taaksepäin
    assert len(r.rivit) == 3 and [e["l"] for e in r.raportti(T0)["tapahtumat"]][-1] == "netti"


def test_levy_taynna_puskuri_jaa_muistiin_ja_vanha_tiedosto_ehjaksi(tmp_path, monkeypatch):
    polku = str(tmp_path / "k.json")
    r = rengas()
    r.lisaa({"l": "yhteys", "mika": "poikki"}, T0, 1.0)
    assert K.kirjoita(polku, r)
    ennen = open(polku).read()
    r.lisaa({"l": "yhteys", "mika": "palasi", "kesto_s": 3}, T0 + 3, 4.0)
    oikea = builtins.open

    def taynna(p, *a, **kw):
        if str(p).endswith(".tmp"):
            raise OSError(28, "No space left on device")
        return oikea(p, *a, **kw)

    monkeypatch.setattr(builtins, "open", taynna)
    assert K.kirjoita(polku, r) == 0
    monkeypatch.setattr(builtins, "open", oikea)
    assert open(polku).read() == ennen and len(r.rivit) == 2 and not os.path.exists(polku + ".tmp")
    assert K.kirjoita(polku, r) and len(K.lue(polku)["rivit"]) == 2
    K.poista(polku)
    assert not os.path.exists(polku)


def kaikki_sivut(r, nyt, tiedot=None):
    """Kuten palvelin: sivu kerrallaan, kunnes `jatkuu` on epätosi. → (tapahtumat, sivujen koot, viimeinen vastaus)"""
    t, koot, v = [], [], {"sarja": None, "kohta": 0, **(tiedot or {})}
    for _ in range(50):
        v = r.raportti(nyt, {"sarja": v["sarja"], "kohta": v["kohta"], "kerta": v.get("kerta")})
        t += v["tapahtumat"]
        koot.append(len(json.dumps({"kotiloki": {"paalla": True, "loki": "loki_tiedostosta", "levy": True, **v}}, ensure_ascii=False)))
        if not v["jatkuu"]:
            return t, koot, v
    raise AssertionError("sivut eivät lopu")


def test_vastaus_sivuina_vain_uudet_ja_jokainen_sivu_alle_palvelimen_katon():
    """🔴 Palvelimen tuloskatto on 300 kt (haHallinta TULOS_KATTO): yksikin suurempi vastaus hylättäisiin, ja haku lakkaisi pysyvästi."""
    r = rengas()
    r.palvelimen_aika(T0, 0.0)
    kt = K.Kuormatiivis()
    for i in range(3000):
        r.lisaa({"l": "laite", "laite": LAITE, "mika": "katosi" if i % 2 else "palasi", "lk": "paikallinen"}, T0 + i, float(i))
        r.lisaa({"l": "kuorma", "laturi": LAITE, "syy": "lasku", "raja_a": 6 + i % 10, "laturi_a": [9.8, 9.9, 10.1], "mittari_a": [12.1, 8.2, -3.3], "muu_a": 3.3}, T0 + i, float(i))
        r.lisaa({"l": "netti", "lahde": "antenni", "mika": "poikki"}, T0 + i, float(i))
        r.lisaa({"l": "antenni", "mika": "tila", "viive": "alle_50", "havikki": "0", "liput": ["este"]}, T0 + i, float(i))
    assert r.tavua > K.VASTAUS_TAVUA                                            # koko puskuri ei mahdu yhteen vastaukseen
    t, koot, v = kaikki_sivut(r, T0 + 4000)
    assert len(koot) >= 2 and max(koot) <= 250_000 and len(t) == len(r.rivit) and len({e["id"] for e in t}) == len(t)
    assert v["jatkuu"] is False and v["kohta"] == r.muutos and v["sarja"] == r.sarja
    # Seuraava haku: vain sen jälkeen muuttuneet.
    r.lisaa({"l": "yhteys", "mika": "poikki"}, T0 + 5000, 5000.0)
    r.loki([(T0 + 5000, "shelly", "aikakatkaisu", "error")], T0 + 5000, 5000.0)
    uudet = r.raportti(T0 + 5001, {"sarja": v["sarja"], "kohta": v["kohta"], "kerta": v["kerta"]})
    assert [e["l"] for e in uudet["tapahtumat"]] == ["yhteys", "loki"] and uudet["jatkuu"] is False
    r.loki([(T0 + 5001, "shelly", "aikakatkaisu", "error")], T0 + 5001, 5001.0)      # tuntisumma kasvoi: sama rivi lähtee uudestaan
    taas = r.raportti(T0 + 5002, {"sarja": uudet["sarja"], "kohta": uudet["kohta"], "kerta": uudet["kerta"]})
    assert [(e["l"], e["n"], e["id"]) for e in taas["tapahtumat"]] == [("loki", 2, uudet["tapahtumat"][1]["id"])]
    assert r.raportti(T0 + 5003, {"sarja": taas["sarja"], "kohta": taas["kohta"], "kerta": taas["kerta"]})["tapahtumat"] == []
    # Palvelin pyytää pienempää sivua (edellinen oli liian suuri): sivu pienenee, mutta ei tyhjäksi.
    pieni = r.raportti(T0 + 5003, {"tavua": 30_000})
    assert 0 < len(json.dumps(pieni)) < 40_000 and pieni["jatkuu"] is True
    # Väärä sarja tai kelvoton kohta → alusta, ei tyhjää.
    assert len(r.raportti(T0 + 5003, {"sarja": "ffffffff", "kohta": 10**9})["tapahtumat"]) > 0
    assert len(r.raportti(T0 + 5003, {"sarja": r.sarja, "kohta": 10**9})["tapahtumat"]) > 0


class _Palvelin:
    """Kuten palvelimen haku: muistaa sarjan, käynnistyskerran ja kohdan, ja päivittää rivin tunnisteella."""

    def __init__(self):
        self.rivit, self.tila = {}, {}

    def hae(self, r, nyt):
        for _ in range(50):
            v = r.raportti(nyt, dict(self.tila))
            for e in v["tapahtumat"]:
                self.rivit[e["id"]] = e
            if v["sarja"]:
                self.tila = {"sarja": v["sarja"], "kohta": v["kohta"], "kerta": v["kerta"]}
            if not v["jatkuu"]:
                return v
        raise AssertionError("sivut eivät lopu")


def _katkokoe(tmp_path, vaihe):
    """⚡ Sähkökatko kirjoituksen eri vaiheissa. → (palvelin, ennen katkoa haetut {id: laji}, katkon jälkeen kodissa syntyneet rivit, uusi rengas)"""
    polku, pal = str(tmp_path / f"k-{vaihe}.json"), _Palvelin()
    r = rengas()
    r.palvelimen_aika(T0, 0.0)
    for i in range(5):
        r.lisaa({"l": "yhteys", "mika": "poikki", "syy": "aikakatkaisu"}, T0 + i, 1.0 + i)
    assert K.kirjoita(polku, r)
    pal.hae(r, T0 + 10)
    for i in range(20):                                               # ennen katkoa: palvelin ehtii hakea nämä
        r.lisaa({"l": "netti", "lahde": "reititin", "mika": "poikki"}, T0 + 100 + i, 100.0 + i)
    if vaihe == "jalkeen":                                            # kirjoitus ehti valmiiksi ennen katkoa
        assert K.kirjoita(polku, r)
    pal.hae(r, T0 + 200)
    ennen = {k: e["l"] for k, e in pal.rivit.items()}
    if vaihe == "kesken":                                             # katko kesken kirjoituksen: väliaikainen tiedosto jäi puolitiehen, varsinainen on vanha
        open(polku + ".tmp", "w").write(json.dumps(r.talteen())[:300])
    r2 = K.avaa(polku, T0 + 4000)                                     # vaihe «ennen»: viimeisintä ei ehditty kirjoittaa lainkaan
    r2.palvelimen_aika(T0 + 4000, 0.0)
    uudet = [r2.lisaa({"l": "ha", "mika": "kaynnistys", "t": T0 + 4000 + i}, T0 + 4000 + i, 1.0 + i) for i in range(12)]
    uudet += [r2.lisaa({"l": "laite", "laite": LAITE, "mika": "palasi", "lk": "paikallinen"}, T0 + 4100 + i, 100.0 + i) for i in range(30)]
    pal.hae(r2, T0 + 5000)
    return pal, ennen, uudet, r2


@pytest.mark.parametrize("vaihe", ["ennen", "kesken", "jalkeen"])
def test_sahkokatko_ei_havita_eika_ylikirjoita_riveja(tmp_path, vaihe):
    """🔴 Uusintakatselmus 2.1.2027 (koe5): katkon ympäristö on juuri se tieto, jota tarvitaan. Muutosnumerot, joita ei ehditty kirjoittaa levylle, annetaan
    katkon jälkeen uusille riveille; palvelimen vanha kohta ei saa jättää niitä väliin, eikä uusi rivi saa osua palvelimella olevan rivin tunnisteeseen."""
    pal, ennen, uudet, r2 = _katkokoe(tmp_path, vaihe)
    idt = {f"{r2.sarja}-{p['i']}-{p['n_']}": p["l"] for p in uudet}
    assert len(idt) == 42 and not [k for k, l in idt.items() if pal.rivit.get(k, {}).get("l") != l]      # jokainen katkon jälkeinen rivi on palvelimella
    assert not [k for k, l in ennen.items() if pal.rivit[k]["l"] != l] and len(ennen) == 25              # ennen katkoa haettu ei ylikirjoittunut
    assert not (set(idt) & set(ennen)) and len(pal.rivit) >= 25 + 42
    assert pal.tila["kerta"] == r2.istunto == 2 and pal.tila["kohta"] == r2.muutos
    # Sama käynnistyskerta: seuraava haku tuo vain uudet.
    r2.lisaa({"l": "yhteys", "mika": "palasi", "kesto_s": 5}, T0 + 5100, 1100.0)
    assert [e["l"] for e in pal.hae(r2, T0 + 5200)["tapahtumat"]] == ["yhteys"]


def test_kaynnistyskerta_on_levylla_ennen_kuin_mitaan_lahetetaan(tmp_path, monkeypatch):
    """🔴 koe5b: jos käynnistys ei kirjoita tiedostoa, katko ennen ensimmäistä kirjoitusta antaa seuraavalle käynnistykselle SAMAN käynnistyskerran numeron,
    ja sen rivit ylikirjoittavat palvelimella edellisen kerran rivit."""
    polku, pal = str(tmp_path / "k.json"), _Palvelin()
    r = rengas()
    r.lisaa({"l": "keruu", "mika": "alkoi"}, T0, 1.0)
    assert K.kirjoita(polku, r)
    a = K.avaa(polku, T0 + 1000)                                      # käynnistys A
    assert a.levylla is True and K.lue(polku)["istunto"] == a.istunto == 2
    for i in range(10):
        a.lisaa({"l": "netti", "lahde": "antenni", "mika": "poikki"}, T0 + 1000 + i, 1.0 + i)
    pal.hae(a, T0 + 1100)
    ennen = {k: e["l"] for k, e in pal.rivit.items()}
    b = K.avaa(polku, T0 + 5000)                                      # sähkökatko ennen A:n ensimmäistä kirjoitusta → käynnistys B
    for i in range(4):
        b.lisaa({"l": "ha", "mika": "kaynnistys", "t": T0 + 5000 + i}, T0 + 5000 + i, 1.0 + i)
    pal.hae(b, T0 + 5100)
    assert b.istunto == 3 and not [k for k, l in ennen.items() if pal.rivit[k]["l"] != l] and len(pal.rivit) == len(ennen) + 4
    # Levy ei ota kirjoitusta vastaan käynnistyksessä: mitään ei lähetetä ennen kuin kirjoitus onnistuu.
    oikea = K.kirjoita
    monkeypatch.setattr(K, "kirjoita", lambda polku, r: 0)
    c = K.avaa(polku, T0 + 9000)
    c.lisaa({"l": "ha", "mika": "kaynnistys", "t": T0 + 9000}, T0 + 9000, 1.0)
    v = c.raportti(T0 + 9100, dict(pal.tila))
    assert c.levylla is False and v["tapahtumat"] == [] and v["sarja"] is None and v["jatkuu"] is False and v["odottaa_levya"] is True
    monkeypatch.setattr(K, "kirjoita", oikea)
    assert K.kirjoita(polku, c) and c.levylla is True and [e["l"] for e in c.raportti(T0 + 9200, dict(pal.tila))["tapahtumat"]] == ["ha"]
    # Pyyntö ilman käynnistyskertaa (tai väärällä) rajataan levyltä ladattuun kohtaan: mieluummin uudestaan kuin väliin jäänyt rivi.
    assert len(c.raportti(T0 + 9200, {"sarja": c.sarja, "kohta": c.muutos})["tapahtumat"]) == 1
    assert len(c.raportti(T0 + 9200, {"sarja": c.sarja, "kohta": c.muutos, "kerta": True})["tapahtumat"]) == 1
    assert c.raportti(T0 + 9200, {"sarja": c.sarja, "kohta": c.muutos, "kerta": c.istunto})["tapahtumat"] == []


def test_vioittunut_puskuri_ei_kayta_vanhoja_tunnisteita_uudestaan(tmp_path):
    """🔴 Palvelin päivittää rivin tunnisteella: jos tyhjästä alkanut puskuri aloittaisi numeroinnin alusta, palvelimen vanhat rivit ylikirjoittuisivat."""
    polku = str(tmp_path / "k.json")
    r = rengas()
    for i in range(5):
        r.lisaa({"l": "yhteys", "mika": "poikki"}, T0 + i, float(i))
    vanhat = {e["id"] for e in r.raportti(T0 + 10)["tapahtumat"]}
    assert K.kirjoita(polku, r)
    open(polku, "w").write(open(polku).read()[:40])                            # sähkökatko kesken kirjoituksen
    r2 = K.avaa(polku, T0 + 100)
    for i in range(5):
        r2.lisaa({"l": "yhteys", "mika": "palasi"}, T0 + 100 + i, float(i))
    uudet = {e["id"] for e in r2.raportti(T0 + 200)["tapahtumat"]}
    assert r2.sarja != r.sarja and not (vanhat & uudet) and [x["mika"] for x in r2.rivit][0] == "puskuri_vioittunut"
    assert all(re.match(r"^[0-9a-f]{8}-\d+-\d+$", x) for x in vanhat | uudet)
    # Palvelimen vanha kohta ei päde uuteen sarjaan: kaikki uudet rivit tulevat.
    assert len(r2.raportti(T0 + 200, {"sarja": r.sarja, "kohta": 5})["tapahtumat"]) == len(r2.rivit)
    assert K.avaa(str(tmp_path / "ei.json"), T0) is None


def test_lokin_summaus_ei_kuormita_silmukkaa():
    """🔴 Katselmus 2.1.2027: 15 000 osumaa vei 5,0 s tapahtumasilmukassa. Summaus tehdään säikeessä (`summaa`), ja silmukassa on yksi hakemistohaku avainta kohti."""
    import random
    import time

    random.seed(1)
    r = rengas()
    doms = [f"dom{i}" for i in range(18)]
    t = T0 - 6 * 86400
    while t < T0:                                                              # viikon tuntisummat valmiina
        r.loki([(t, d, lu, "warning") for d in doms[:6] for lu in K.LUOKKANIMET[:3]], T0, 1.0)
        t += 3600
    osumat = [(T0 - random.random() * 600, random.choice(doms), random.choice(K.LUOKKANIMET), random.choice(K.TASOT)) for _ in range(15_000)]
    summat = K.summaa(osumat)                                                   # säikeessä
    assert sum(x[4] for x in summat) == 15_000 and len(summat) <= 18 * len(K.LUOKKANIMET) * 3 * 2
    a = time.perf_counter()
    r.loki(summat, T0, 2.0)
    kesto = time.perf_counter() - a
    assert kesto < 0.05, kesto                                                   # oli 5,0 s
    assert sum(x["n"] for x in r.rivit if x["l"] == "loki" and x["t"] >= T0 - 3600) >= 8_000      # lokin kiintiö pudottaa osan lähes tuhannesta eri avaimesta
    assert r.lajit["loki"] <= K.KIINTIOT["loki"] and r.tavua == sum(K._koko(x) for x in r.rivit) and sum(r.lajit.values()) == r.tavua
    # Yksittäinen lisäys ja sivu täydestä puskurista pysyvät millisekunneissa.
    for i in range(4000):
        r.lisaa({"l": "laite", "laite": LAITE, "mika": "katosi", "lk": "radio"}, T0 + i, float(i))
    a = time.perf_counter()
    for i in range(200):
        r.lisaa({"l": "laite", "laite": LAITE, "mika": "palasi", "lk": "radio"}, T0 + 4000 + i, 4000.0 + i)
    assert (time.perf_counter() - a) / 200 < 0.005
    a = time.perf_counter()
    r.raportti(T0 + 5000)
    assert time.perf_counter() - a < 0.25


def test_hallintatehtavista_kirjataan_vain_suljettu_tekninen_luettelo():
    """🔴 Katselmus 2.1.2027: tehtävän nimi (halytin_pura_faceid, kotipoissa_aseta, lasnaolo_tarkista, kamera_kuva, musiikki_haku) sekunnin tarkkuudella kertoo,
    mitä kotona tehdään ja milloin. Käydään läpi KOKO HALLINTA_TOIMINNOT: jokainen nimi, jota ei ole alla olevassa luettelossa, on oletuksena pois."""
    SALLITUT = {"kuorma_hallinta", "kuorma_hallinta_poista", "kuorma_hallinta_tila", "lataus_aikataulu", "lataus_aikataulu_poista", "lataus_aikataulu_tila",
                "alylataus_aseta", "porssi_saannot", "porssi_tila", "itsepaivita", "itsepaivita_palauta"}
    const = (KANSIO / "const.py").read_text(encoding="utf-8")
    nimet = set(re.findall(r'"([a-z0-9_]+)"', re.search(r"HALLINTA_TOIMINNOT = \((.*?)\n\)", const, re.S).group(1)))
    assert len(nimet) > 300 and SALLITUT <= nimet and set(K.HALLINTA_KIRJATAAN) == SALLITUT
    r = rengas()
    LUKU = {"kuorma_hallinta_tila", "lataus_aikataulu_tila", "porssi_tila"}
    assert set(K.HALLINTA_VAIN_VIRHE) == LUKU == {n for n in SALLITUT if n.endswith("_tila")}
    for n in sorted(nimet):
        p = r.lisaa({"l": "hallinta", "toiminto": n, "ok": True, "ms": 40}, T0, 1.0)
        assert (p is not None) == (n in SALLITUT - LUKU), n            # 🔴 onnistunut lukutehtävä kertoisi, milloin sovellus avattiin
        p = r.lisaa({"l": "hallinta", "toiminto": n, "ok": False, "ms": 40}, T0, 2.0)
        assert (p is not None) == (n in SALLITUT), n
    assert {x["toiminto"] for x in r.rivit} == SALLITUT and not [x for x in r.rivit if x["ok"] and x["toiminto"] in LUKU]
    for n in ("halytin_pura_faceid", "kotipoissa_aseta", "lasnaolo_tarkista", "kamera_kuva", "suihkuaani_tee", "kaiutin_ohjaa", "musiikki_haku", "kayttaja_luo", "kotiloki"):
        assert n in nimet and n not in SALLITUT
    # Yksikään sallittu nimi ei kerro läsnäolosta, hälyttimestä, kamerasta, mediasta tai käyttäjistä.
    assert not [n for n in SALLITUT if re.search(r"halytin|lasna|kotipoissa|kamera|media|musiikki|kaiutin|kayttaja|sijainti|lukko|ajokirja|sauna|suihku|avain", n)]


def test_kayttajan_komennoista_vain_epaonnistuneiden_tuntisumma_ilman_laitetta():
    """🔴 Valon, kytkimen, lämmön, median, lukon tai kameran komento kertoo, että joku on kotona. Ajalla kirjataan vain laturin virta ja kytkin."""
    r = rengas()
    assert r.kayttajakomento("ok", T0 + 100, 1.0) is None                       # onnistunutta ei kirjata lainkaan
    for i in range(3):
        r.kayttajakomento("virhe", T0 + 100 + i * 600, 2.0 + i)
    r.kayttajakomento("suojattu", T0 + 200, 5.0)
    r.kayttajakomento("virhe", T0 + 4000, 6.0)
    tunti = T0 // 3600 * 3600
    assert [(x["t"], x["tulos"], x["n"]) for x in r.rivit] == [(tunti, "virhe", 3), (tunti, "suojattu", 1), (tunti + 3600, "virhe", 1)]
    assert all(set(x) <= {"l", "t", "i", "n_", "m_", "lahde", "laji", "tulos", "n"} and x["laji"] == "muu" for x in r.rivit)
    ulos = r.raportti(T0 + 5000)["tapahtumat"]
    assert all(e["t"] % 3600 == 0 and "laite" not in e and "arvo" not in e for e in ulos)
    # Suljettu muoto ei päästä käyttäjän komentoa läpi muussa muodossa, vaikka kutsuja yrittäisi.
    assert r.lisaa({"l": "komento", "lahde": "kayttaja", "laji": "muu", "tulos": "ok", "t": tunti + 7200}, T0, 7.0) is None      # onnistunut, vaikka tasatunnille
    p = r.lisaa({"l": "komento", "lahde": "kayttaja", "laji": "kytkin", "tulos": "virhe", "t": tunti + 7200, "laite": LAITE, "arvo": "on"}, T0, 7.0)
    assert p["laji"] == "muu" and "laite" not in p and "arvo" not in p                                                    # laite, laji ja arvo putoavat aina
    assert r.lisaa({"l": "komento", "lahde": "kayttaja", "laji": "muu", "tulos": "virhe"}, T0 + 1, 7.0) is None               # tarkka aika
    assert r.lisaa({"l": "komento", "lahde": "palvelin", "laji": "light", "tulos": "ok", "laite": LAITE}, T0, 7.0) is None     # laji ei ole luettelossa
    assert r.lisaa({"l": "komento", "lahde": "porssi", "laji": "kytkin", "tulos": "ok"}, T0, 7.0) is None
    p = r.lisaa({"l": "komento", "lahde": "kuorma", "laji": "virta", "arvo": 10, "tulos": "ok", "laite": LAITE}, T0 + 7, 8.0)
    assert p["arvo"] == 10 and p["laite"] == LAITE and p["t"] == T0 + 7


def test_lajin_kiintio_vilkas_kuorma_ei_syrjayta_katkoja_ja_viikko_mahtuu():
    """🔴 Viikko vilkasta kuormanhallintaa: raja heiluu joka kierroksella (40 s). Katkot säilyvät koko viikolta, kuormarivejä on harvassa ja puskuri pysyy katossa."""
    r = rengas(T0 - 7 * 86400 + 600)
    r.palvelimen_aika(T0 - 7 * 86400 + 600, 0.0)
    kt, t, k, i, katkoja = K.Kuormatiivis(), T0 - 7 * 86400 + 600, 0.0, 0, 0
    while t < T0:
        t, k, i = t + 40, k + 40, i + 1
        e = {"syy": "lasku" if i % 2 else "nosto", "raja_a": 16 if i % 2 == 0 else 8 + i % 3, "laturi_a": [9.8, 9.9, 10.1], "mittari_a": [12.1, 8.2, -3.3], "muu_a": 3.3, "vaihe": 1}
        kt.kirjaa(r, "number.laturi", LAITE, e, t, k)
        if i % 540 == 0:                                                        # katko kuuden tunnin välein
            katkoja += 1
            r.lisaa({"l": "netti", "lahde": "antenni", "mika": "poikki"}, t, k)
            r.lisaa({"l": "netti", "lahde": "antenni", "mika": "palasi", "kesto_s": 60}, t + 1, k + 1)
            kt.kirjaa(r, "number.laturi", LAITE, {**e, "syy": "mittari_ei_vastaa", "raja_a": 6, "ika_s": 400}, t, k)
    ku = [x for x in r.rivit if x["l"] == "kuorma"]
    assert len([x for x in r.rivit if x["l"] == "netti"]) == 2 * katkoja == 54      # jokainen katko koko viikolta
    assert len([x for x in ku if x["syy"] == "mittari_ei_vastaa"]) >= katkoja - 1   # ja jokainen katkon aiheuttama lasku omana rivinään
    assert len(ku) <= 3 * (K.KUORMA_PURSKE + 7 * 86400 // K.KUORMA_TAYTTO_S) and (T0 - r.oikea_aika(ku[0])[0]) > 6.9 * 86400      # kuormarivit harvassa ja koko viikolta
    assert sum(x.get("n", 1) for x in ku) >= 15_000 and any(x.get("ala_a") == 8 and x.get("yla_a") == 16 for x in ku)      # yhdistetyt näkyvät määränä ja vaihteluvälinä
    assert r.tavua <= K.MAX_TAVUA and r.lajit["kuorma"] <= K.KIINTIOT["kuorma"] and r.pudotettu == 0
    t_, koot, _v = kaikki_sivut(r, T0)
    assert max(koot) <= 250_000 and len(t_) == len(r.rivit)
    # Kaksi yhtä vilkasta laturia ja tiheät laitekatkot: laji pudottaa vain omiaan.
    for j in range(3000):
        r.lisaa({"l": "laite", "laite": LAITE2, "mika": "katosi", "lk": "radio"}, T0, k + j)
    assert r.lajit["laite"] <= K.KIINTIOT["laite"] and len([x for x in r.rivit if x["l"] == "netti"]) == 54 and len([x for x in r.rivit if x["l"] == "kuorma"]) == len(ku)
    assert sum(K.KIINTIOT.values()) <= K.MAX_TAVUA and set(K.KIINTIOT) == set(K.KENTAT)


def test_levykirjoitukset_enintaan_viisi_megatavua_vuorokaudessa():
    """💾 SD-kortti: täysi puskuri (MAX_TAVUA) ja jatkuvasti uusia tärkeitä tapahtumia → silti enintään LEVY_VRK_TAVUA vuorokaudessa."""
    levy, kirjoitettu, ajat = K.Levy(), 0, []
    for minuutti in range(3 * 1440):
        nyt = minuutti * 60.0
        if levy.saako(nyt, K.MAX_TAVUA + 2000, tarkea=True):
            levy.kirjattu(nyt, K.MAX_TAVUA + 2000)
            ajat.append(nyt)
    assert K.LEVY_VRK_TAVUA == 5_000_000 and K.MAX_TAVUA <= 450_000
    for alku in range(0, 2 * 86400, 3600):
        assert sum(K.MAX_TAVUA + 2000 for a in ajat if alku <= a < alku + 86400) <= K.LEVY_VRK_TAVUA
    assert min(b - a for a, b in zip(ajat, ajat[1:])) >= K.TARKEA_S
    # Ilman tärkeää tapahtumaa kolmen tunnin välein.
    levy2, ajat2 = K.Levy(), []
    for minuutti in range(1440):
        if levy2.saako(minuutti * 60.0, 100_000, tarkea=False):
            levy2.kirjattu(minuutti * 60.0, 100_000)
            ajat2.append(minuutti)
    assert len(ajat2) == 8


# ── 4. Lupa: oletus pois ───────────────────────────────────────────────────────────────────────

def test_lupa_oletus_pois_ja_vanha_palvelin_ei_kaynnista():
    l = K.Lupa()
    assert l.paalla is False
    assert [l.vastaus(None, t) for t in (0, 100, 90_000)] == [None, None, "poista"]      # vanha palvelin: ei koskaan päälle
    assert l.paalla is False


def test_lupa_paalle_pois_ja_puuttuva_kentta():
    l = K.Lupa()
    assert l.vastaus(True, 0) == "kaynnista" and l.vastaus(True, 5) is None and l.paalla
    assert l.vastaus(None, 10) is None and l.paalla                       # yksi puuttuva vastaus ei pysäytä
    assert l.vastaus(True, 20) is None
    assert l.vastaus(None, 30) is None and l.vastaus(None, 30 + K.PUUTTUU_PYSAYTYS_S) == "pysayta" and not l.paalla
    assert l.vastaus(None, 30 + K.POISTO_S) == "poista"
    assert l.vastaus(True, 200_000) == "kaynnista"
    assert l.vastaus(False, 200_010) == "poista" and not l.paalla         # omistaja kytki pois: puskuri pois heti
    assert l.vastaus(False, 200_020) is None                              # ei poisteta joka vastauksella uudestaan
    assert l.vastaus("true", 200_030) is None and not l.paalla            # vain tosi `true` kytkee


# ── 5. Salliva laiteluettelo ───────────────────────────────────────────────────────────────────

def _e(e, lid, integraatio="shelly", laji="", nimi="Rele", malli="Shelly Plus 1PM", iot="local_push"):
    return {"e": e, "laite_id": lid, "integraatio": integraatio, "laji": laji, "nimi": nimi, "malli": malli, "iot_class": iot}


def _id(n):
    return f"{n:032x}"


def test_salliva_luettelo_ottaa_releen_valon_pistokkeen_termostaatin_mittarin_ja_yhdyslaitteen():
    v = K.valitse([
        _e("switch.rele", _id(1)), _e("sensor.rele_teho", _id(1), laji="power"),
        _e("light.valo", _id(2), nimi="Valo"), _e("switch.pistoke", _id(3), nimi="Pistoke", integraatio="tuya", iot="cloud_push"),
        _e("climate.termostaatti", _id(4), nimi="Termostaatti", integraatio="zha", iot="local_polling"),
        _e("sensor.mittari_teho", _id(5), laji="power", nimi="Sähkömittari", integraatio="p1_monitor"),
        _e("binary_sensor.antenni_yhteys", _id(6), laji="connectivity", integraatio="starlink", nimi="MokkiVerkko_5G", malli=""),
        _e("binary_sensor.deco_wan", _id(7), laji="connectivity", integraatio="tplink_deco", nimi="MokkiVerkko_5G", malli="TP-Link Deco X50"),
    ])
    assert {x["laite"] for x in v.values()} == {_id(i) for i in range(1, 8)}
    assert v["switch.rele"] == {"laite": _id(1), "lk": "paikallinen", "verkko": False} and "sensor.rele_teho" not in v      # yksi edustaja laitetta kohden
    assert v["climate.termostaatti"]["lk"] == "radio" and v["switch.pistoke"]["lk"] == "pilvi" and v["binary_sensor.deco_wan"]["verkko"] is True
    ei_salaisuuksia(json.dumps(v))


@pytest.mark.parametrize("rivit", [
    [_e("binary_sensor.eteinen_liike", _id(1), laji="motion", nimi="Eteinen")],
    [_e("switch.anturi", _id(1)), _e("binary_sensor.anturi_lasna", _id(1), laji="occupancy")],           # yksikin läsnäoloentiteetti vie koko laitteen
    [_e("binary_sensor.ovi", _id(1), laji="door", nimi="Ulko-ovi")],
    [_e("lock.ovi", _id(1), nimi="Lukko")], [_e("alarm_control_panel.koti", _id(1))], [_e("camera.piha", _id(1))],
    [_e("switch.kamera_ir", _id(1), nimi="Pihakamera")],                                                   # nimi kertoo kamerasta
    [_e("device_tracker.maija", _id(1), integraatio="mobile_app", nimi="Maijan puhelin")],
    [_e("sensor.akku", _id(1), integraatio="mobile_app", laji="battery", nimi="Maijan puhelin")],
    [_e("media_player.olohuone", _id(1), integraatio="sonos")], [_e("switch.sonos_yotila", _id(1), integraatio="sonos")],
    [_e("switch.asiakas", _id(1), integraatio="tplink_deco", nimi="Maijan puhelin", malli="iPhone")],   # verkon asiakas ei ole yhdyslaite
    [_e("binary_sensor.outo", _id(1), laji="")],                                                           # epäselvä jää pois
    [_e("vacuum.imuri", _id(1))],                                                                          # tuntematon laji
    [_e("switch.rele", "ei-tunniste")],
])
def test_salliva_luettelo_jattaa_pois(rivit):
    assert K.valitse(rivit) == {}


# ── 6. Netti, antenni ja palvelinyhteys muutoskohtina ──────────────────────────────────────────

def test_netin_katko_alku_loppu_kesto_ja_antennin_tila():
    n = K.Netti()
    assert n.nayte(0, {"antenni": True, "reititin": True}, {"viive_ms": 35, "havikki_pros": 0.0, "liput": [], "kaynnistetty": T0}) == [
        {"l": "antenni", "mika": "tila", "viive": "alle_50", "havikki": "0", "liput": []}]
    assert n.nayte(60, {"antenni": True, "reititin": True}, {"viive_ms": 41, "havikki_pros": 0.01, "liput": [], "kaynnistetty": T0 + 3}) == []     # sama luokka: ei riviä
    assert n.nayte(120, {"antenni": False, "reititin": None}, {"viive_ms": None, "havikki_pros": 30, "liput": ["este", "sijainti_x"]}) == [
        {"l": "netti", "lahde": "antenni", "mika": "poikki"}, {"l": "antenni", "mika": "tila", "viive": None, "havikki": "yli_20", "liput": ["este"]}]
    assert n.nayte(180, {"antenni": None}, None) == []                                   # puuttuva tieto ei päätä katkoa
    ulos = n.nayte(420, {"antenni": True, "reititin": True}, {"viive_ms": 250, "havikki_pros": 2, "liput": ["paivitys"], "kaynnistetty": T0 + 400})
    assert ulos[0] == {"l": "netti", "lahde": "antenni", "mika": "palasi", "kesto_s": 300}
    assert {"l": "antenni", "mika": "uudelleenkaynnistys"} in ulos and ulos[1]["liput"] == ["paivitys"] and ulos[1]["viive"] == "yli_200"
    r = rengas()
    for e in ulos:
        assert r.lisaa(e, T0, 1.0) is not None


def test_palvelinyhteys_vain_muutoskohdat_ja_syy_luokasta():
    p = K.Palvelinyhteys()
    assert p.onnistui(0) is None
    assert p.virhe(10, K.yhteyssyy(asyncio.TimeoutError())) == {"l": "yhteys", "mika": "poikki", "syy": "aikakatkaisu"}
    assert p.virhe(20, "yhteysvirhe") is None
    assert p.onnistui(130) == {"l": "yhteys", "mika": "palasi", "kesto_s": 120}
    assert K.yhteyssyy(RuntimeError("HTTP 503")) == "palvelinvirhe" and K.yhteyssyy(ConnectionResetError("10.0.0.117")) == "yhteysvirhe"
    assert K.yhteyssyy(ValueError("maija.esimerkki@example.com")) == "muu"


def test_kaynnistykset_ja_pysahdykset_tallentimesta():
    a = datetime(2027, 1, 1, 12, 0, 0)
    ulos = K.ajot([(a, datetime(2027, 1, 1, 15, 8, 0), False), (datetime(2027, 1, 1, 15, 30, 0), datetime(2027, 1, 2, 9, 0, 0), True),
                   (datetime(2027, 1, 2, 9, 0, 0, tzinfo=timezone.utc), None, False), ("roskaa",)])
    assert [(e["mika"], e.get("siisti")) for e in ulos] == [("kaynnistys", None), ("pysahdys", True), ("kaynnistys", None), ("pysahdys", False), ("kaynnistys", None)]
    assert ulos[0]["t"] == a.replace(tzinfo=timezone.utc).timestamp()


# ── 7. Kuormanhallinnan jälki: 2.1.2027 latausvian toisto ──────────────────────────────────────

class Keraaja:
    """Sama kuin kotiloki_ha.KotilokiHa.kuorma, ilman Home Assistantia: jälki Maailman kierroksista."""

    def __init__(self, w):
        self.w, self.r, self.kt = w, rengas(), K.Kuormatiivis()

    def kierros(self, dt=11):
        toimet = self.w.kierros(dt)
        for eid, r in self.w.k.a.items():
            e = K.kuormajalki(r, self.w.k._lukemat(r, self.w.lukema), self.w.virta(), self.w.kp())
            self.kt.kirjaa(self.r, eid, LAITE, e, self.w.t, float(self.w.t - P.T))
        return toimet

    def jalki(self):
        return [e for e in self.r.raportti(self.w.t)["tapahtumat"] if e["l"] == "kuorma"]


def test_latausvika_0201_vaara_tehoanturi_nakyy_jaljesta_suoraan():
    """Laturin tehoksi oli valittu yhden vaiheen anturi: laturin oma lukema on kolmasosa todellisesta, joten «muu koti» näyttää suurelta ja raja jää alle 16 A:n,
    vaikka talossa ei ole muuta kuormaa. Jäljen yhdestä rivistä näkee kaiken: asetus, laturin oma lukema, päämittari ja muu koti."""
    k, d = P.uusi()
    w = P.Maailma(k, d, muu=(1, 1, 1))
    alku = w.lukema
    w.lukema = lambda e, laji=None: (alku(e)[0] / 3, alku(e)[1]) if e == "sensor.eve_power" else alku(e, laji)      # vain vaiheen A teho
    d[P.V]["arvo"], d[P.V]["tila"] = 6.0, "6"
    ke = Keraaja(w)
    for _ in range(80):
        ke.kierros()
    j = ke.jalki()
    vika = j[-1]
    assert w.virta() < 16 and vika["raja_a"] < 16                                   # lataus jäi rajoitetuksi, kuten mökillä
    # Laturin oma lukema vastaa vain kolmasosaa asetetusta virrasta: 230 V × 3 vaihetta × asetus olisi oikea.
    asetus = vika.get("asetus_a", vika["raja_a"])                                   # tiivis rivi: asetus on mukana vain, kun se eroaa rajasta
    oikea_w = 230 * 3 * asetus
    assert abs(vika["laturi_w"] - oikea_w / 3) < 50
    # Päämittari näyttää laturin koko virran, joten «muu koti» on suuri, vaikka talossa on 1 A.
    assert vika["muu_a"] > 5 * 1 and max(vika["mittari_a"]) - asetus < 1.5
    assert vika["laturi"] == LAITE and vika["syy"] in K.KUORMASYYT and not {"sulake_a", "vara_a", "vapaa_a", "katto_a"} & set(vika)
    # Sama ajo oikealla anturilla nousee 16 A:iin, ja jäljessä laturin lukema vastaa asetusta.
    k2, d2 = P.uusi()
    w2 = P.Maailma(k2, d2, muu=(1, 1, 1))
    d2[P.V]["arvo"], d2[P.V]["tila"] = 6.0, "6"
    ke2 = Keraaja(w2)
    for _ in range(80):
        ke2.kierros()
    hyva = ke2.jalki()[-1]
    assert w2.virta() == 16 and abs(hyva["laturi_w"] - 230 * 3 * 16) < 50 and hyva["muu_a"] <= 1.5
    assert "nosto" in [e["syy"] for e in ke2.jalki()] and len(ke2.jalki()) <= 6       # vain muutoskohdat: nousun askeleet eivät tee omia rivejään


def test_lataus_0201_nousi_16_netti_katkesi_raja_putosi_syy_nakyy():
    """Lataus nousi 16 A:iin, netti katkesi hetkeksi (päämittarin lukema vanheni) ja raja putosi. Jäljessä on katkon alku ja loppu sekä päätöksen syy samalla aikajanalla."""
    k, d = P.uusi()
    w = P.Maailma(k, d, muu=(2, 2, 2))
    ke, yht = Keraaja(w), K.Palvelinyhteys()
    for _ in range(30):
        ke.kierros()
    assert w.virta() == 16
    ke.r.lisaa(yht.virhe(float(w.t - P.T), "aikakatkaisu"), w.t, float(w.t - P.T))
    w.ika = 400.0                                    # mittarin lukema ei päivity katkon aikana
    for _ in range(6):
        ke.kierros()
    assert w.virta() == 6
    w.ika = 1.0
    ke.r.lisaa(yht.onnistui(float(w.t - P.T)), w.t, float(w.t - P.T))
    for _ in range(3):
        ke.kierros()
    t = ke.r.raportti(w.t)["tapahtumat"]
    lajit = [(e["l"], e.get("mika") or e.get("syy")) for e in t]
    i = lajit.index(("yhteys", "poikki"))
    assert lajit[i + 1] == ("kuorma", "mittari_ei_vastaa") and t[i + 1]["t"] - t[i]["t"] <= 15 and t[i + 1]["ika_s"] >= 400
    assert ("yhteys", "palasi") in lajit[i:] and [e for e in t if e["l"] == "yhteys" and e["mika"] == "palasi"][0]["kesto_s"] == 66
    jalkeen = [e for e in t[lajit.index(("yhteys", "palasi")):] if e["l"] == "kuorma"]
    assert jalkeen and jalkeen[0]["syy"] in ("nousu_odottaa", "nosto") and 6 <= w.virta() <= 12       # nousee takaisin askelittain: raja «noin 10 A» hetken


def test_kuorma_muutoskohdat_eivat_tayta_puskuria():
    k, d = P.uusi()
    w = P.Maailma(k, d, muu=(3, 3, 3))
    ke = Keraaja(w)
    for i in range(2000):
        w.muu = [3 + (i % 5) * 0.1] * 3          # muun kuorman heilunta ei ole muutoskohta
        ke.kierros()
    assert len(ke.jalki()) < 40


def test_kuorma_palvelin_poissa_nakyy():
    k, d = P.uusi()
    k.a[P.V]["voimassa_asti"] = P.T + 100
    w = P.Maailma(k, d)
    ke = Keraaja(w)
    for _ in range(30):
        ke.kierros()
    assert ke.jalki()[-1]["palvelin"] == "poissa" and "palvelin" not in ke.jalki()[0]


# ── 8. HA-kerros keksityllä hassilla: oletus pois, päälle, pois → puskuri poistetaan ────────────

class _Tila:
    def __init__(self, state, attributes=None):
        self.state, self.attributes = state, attributes or {}


class _Hass:
    def __init__(self, juuri):
        self.juuri, self.data, self.kuuntelijat, self.ajastimet = juuri, {}, [], []
        os.makedirs(os.path.join(juuri, ".storage"), exist_ok=True)
        self.config = types.SimpleNamespace(path=lambda p: os.path.join(juuri, p), components={"shelly", "shelly.sensor", "recorder"}, time_zone="Europe/Helsinki")
        self.bus = types.SimpleNamespace(async_listen_once=lambda nimi, f: (self.kuuntelijat.append((nimi, f)), lambda: None)[1])
        self.states = types.SimpleNamespace(get=lambda e: None)

    async def async_add_executor_job(self, f, *a):
        return f(*a)

    def async_create_background_task(self, koru, nimi):
        return asyncio.ensure_future(koru)


@pytest.fixture
def ha(tmp_path, monkeypatch):
    """kotiloki_ha ladattuna keksittyjen homeassistant-moduulien kanssa."""
    tyhja_rekisteri = types.SimpleNamespace(entities={}, async_get=lambda e: None)
    mallit = {
        "homeassistant": types.ModuleType("homeassistant"), "homeassistant.const": types.SimpleNamespace(EVENT_HOMEASSISTANT_STOP="homeassistant_stop"),
        "homeassistant.helpers": types.ModuleType("homeassistant.helpers"),
        "homeassistant.helpers.event": types.SimpleNamespace(async_track_time_interval=lambda hass, f, vali: (hass.ajastimet.append(f), lambda: None)[1],
                                                             async_track_state_change_event=lambda hass, l, f: (lambda: None)),
        "homeassistant.helpers.entity_registry": types.SimpleNamespace(async_get=lambda hass: tyhja_rekisteri),
        "homeassistant.helpers.device_registry": types.SimpleNamespace(async_get=lambda hass: types.SimpleNamespace(async_get=lambda i: None)),
    }
    mallit["homeassistant.helpers"].entity_registry = mallit["homeassistant.helpers.entity_registry"]
    mallit["homeassistant.helpers"].device_registry = mallit["homeassistant.helpers.device_registry"]
    for n, m in mallit.items():
        monkeypatch.setitem(sys.modules, n, m)
    monkeypatch.setitem(sys.modules, "klevra_t.yhteysketju", types.SimpleNamespace(lahteet=lambda hass: {}))
    spec = P.importlib.util.spec_from_file_location("klevra_t.kotiloki_ha", KANSIO / "kotiloki_ha.py")
    mod = P.importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, "klevra_t.kotiloki_ha", mod)
    spec.loader.exec_module(mod)
    return mod, _Hass(str(tmp_path))


def _aja(koru):
    async def kaikki():
        tulos = await koru
        await asyncio.sleep(0.05)       # taustalle jätetty ensimmäinen kierros ehtii loppuun
        return tulos
    return asyncio.run(kaikki())


def test_ha_oletus_pois_ei_tiedostoa_ei_kuuntelijoita_ei_tapahtumia(ha):
    H, hass = ha
    _aja(H.kaynnista(hass))
    o = H.hae(hass)
    polku = hass.config.path(H.TIEDOSTO)
    _aja(H.vastaus(hass, {"ok": True}))                         # vanha palvelin: ei kenttää
    H.komento(hass, "kuorma", "virta", 10, "ok", "number.x")
    H.yhteys(hass, RuntimeError("HTTP 500"))
    H.hallinta(hass, "kuorma_hallinta", True, 12)
    assert o.r is None and not os.path.exists(polku) and hass.ajastimet == [] and hass.kuuntelijat == []
    assert o.raportti({}) == {"versio": 2, "paalla": False, "tapahtumat": []}


def test_ha_paalle_kerataan_pois_puskuri_poistetaan(ha):
    H, hass = ha
    open(hass.config.path("home-assistant.log"), "w").write("\n".join(LOKI) + "\n")
    _aja(H.kaynnista(hass))
    o, polku = H.hae(hass), hass.config.path(H.TIEDOSTO)
    _aja(H.vastaus(hass, {"kotiloki": True}))
    assert o.r is not None and os.path.exists(polku) and len(hass.ajastimet) == 1
    H.kello(hass, "Sat, 02 Jan 2027 12:00:00 GMT")
    H.yhteys(hass, asyncio.TimeoutError())
    H.yhteys(hass, asyncio.TimeoutError())
    H.yhteys(hass)
    H.hallinta(hass, "kuorma_hallinta", True, 12)
    H.hallinta(hass, "kuorma_hallinta", True, 15)
    H.hallinta(hass, "maija.esimerkki@example.com", False)      # tuntematon toiminnon nimi ei mene lokiin
    H.hallinta(hass, "kotiloki", True)                          # oma luku ei täytä lokia
    H.hallinta(hass, "halytin_pura_faceid", True, 40)           # 🔴 muu kuin tekninen tehtävä ei jätä mitään
    H.hallinta(hass, "lasnaolo_tarkista", True, 40)
    # 🔴 Sillan komennot: lukko, valo ja media eivät jätä riviä onnistuessaan; epäonnistuneesta jää vain tuntisumma. Laturin virta kirjataan ajalla.
    hass.data["klevra_kuorma"] = types.SimpleNamespace(k=types.SimpleNamespace(a={"number.laturin_virta": {"kytkin": "switch.laturi"}}))
    H.siltakomento(hass, "lock.ovi", None, "ok")
    H.siltakomento(hass, "light.olohuone", "on", "ok")
    H.siltakomento(hass, "media_player.keittio", None, "virhe")
    H.siltakomento(hass, "light.olohuone", "off", "virhe")
    H.siltakomento(hass, "number.laturin_virta", 10, "ok")
    H.siltakomento(hass, "switch.laturi", "off", "virhe")
    H.komento(hass, "porssi", "kytkin", "on", "ok", "switch.varaaja")      # muu lähde kuin lataus ei kirjaudu
    H.merkitse(hass, {"l": "lataus", "mika": "asetettu", "jaksoja": 3, "versio": 7, "kh": "Maijan puhelin"})
    v = o.raportti({})
    lajit = [(e["l"], e.get("mika") or e.get("toiminto") or e.get("luokka")) for e in v["tapahtumat"]]
    assert v["paalla"] is True and v["loki"] == "loki_tiedostosta" and v["kello_varmistettu"] is True
    assert ("yhteys", "poikki") in lajit and ("yhteys", "palasi") in lajit and lajit.count(("yhteys", "poikki")) == 1
    assert [(e["toiminto"], e["n"]) for e in v["tapahtumat"] if e["l"] == "hallinta"] == [("kuorma_hallinta", 2)]
    ko = sorted(((e["lahde"], e["laji"], e.get("arvo"), e["tulos"], e.get("n"), "laite" in e) for e in v["tapahtumat"] if e["l"] == "komento"), key=str)
    assert ko == [("kayttaja", "muu", None, "virhe", 2, False), ("palvelin", "kytkin", "off", "virhe", None, False), ("palvelin", "virta", 10, "ok", None, False)]
    assert all(e["t"] % 3600 == 0 and "kello" not in e for e in v["tapahtumat"] if e["l"] == "komento" and e["lahde"] == "kayttaja")
    assert not re.search(r"lock|light|media|halytin|lasna|olohuone|keittio", json.dumps(v))
    assert ("loki", "tallennin") in lajit and ("keruu", "alkoi") in lajit
    ei_salaisuuksia(json.dumps(v, ensure_ascii=False))
    _aja(o._kirjoita(pakko=True))
    ei_salaisuuksia(open(polku, encoding="utf-8").read())
    assert not re.search(r"lock|light|media|halytin|lasna|olohuone|keittio", open(polku, encoding="utf-8").read())
    # Uudelleenkäynnistys: puskuri on levyllä → keruu jatkuu ilman palvelinta (nettikatkon aika talteen).
    hass2 = _Hass(hass.juuri)
    _aja(H.kaynnista(hass2))
    assert H.hae(hass2).r is not None and any(e["l"] == "yhteys" for e in H.hae(hass2).raportti({})["tapahtumat"])
    # Omistaja kytkee pois: puskuri poistetaan levyltä ja muistista.
    _aja(H.vastaus(hass2, {"kotiloki": False}))
    assert H.hae(hass2).r is None and not os.path.exists(polku) and H.hae(hass2).raportti({})["tapahtumat"] == []
    H.yhteys(hass2, RuntimeError("HTTP 500"))
    assert not os.path.exists(polku)


def test_ha_levy_taynna_merkitaan_ja_keruu_jatkuu(ha, monkeypatch):
    H, hass = ha
    _aja(H.kaynnista(hass))
    _aja(H.vastaus(hass, {"kotiloki": True}))
    o = H.hae(hass)
    monkeypatch.setattr(H.K, "kirjoita", lambda polku, r: 0)
    H.yhteys(hass, RuntimeError("HTTP 500"))
    _aja(o._kirjoita(pakko=True))
    _aja(o._kirjoita(pakko=True))
    monkeypatch.undo()
    mitka = [e["mika"] for e in o.raportti({})["tapahtumat"] if e["l"] == "keruu"]
    assert mitka.count("levy_taynna") == 1 and o.r.muuttunut is True and o.raportti({})["levy"] is False


def test_ha_kuorman_jalki_ja_ohjaajan_vaihto(ha):
    H, hass = ha
    _aja(H.kaynnista(hass))
    _aja(H.vastaus(hass, {"kotiloki": True}))
    o = H.hae(hass)
    k, d = P.uusi()
    w = P.Maailma(k, d)
    kh = types.SimpleNamespace(k=k, laite=lambda e: d.get(e), lukema=w.lukema, katto=lambda e: {})
    H.kuorma(hass, kh, "asetukset")
    for _ in range(40):
        w.kierros()
        H.kuorma(hass, kh)
    k.poista(P.V)
    H.kuorma(hass, kh, "poistettu")
    t = o.raportti({})["tapahtumat"]
    oh = [(e["mika"], e["syy"]) for e in t if e["l"] == "ohjaaja"]
    assert oh == [("alkoi", "asetukset"), ("loppui", "poistettu")]
    ku = [e for e in t if e["l"] == "kuorma"]
    assert [e for e in t if e["l"] == "ohjaaja"][0]["sulake_a"] == 25 and [e for e in t if e["l"] == "ohjaaja"][0]["vara_a"] == 2      # asetukset kerran ohjaajan rivillä
    assert 2 <= len(ku) < 20 and ku[-1]["raja_a"] == 16 and ku[-1]["syy"] == "tasapaino" and "laturi" not in ku[-1]      # rekisteriä ei ole: tunnusta ei keksitä
    assert "number.eve_current_limit" not in json.dumps(t)                                                            # entiteetin tunnus ei ole tuloksessa


def test_rekisterointi_ja_oletus():
    const = (KANSIO / "const.py").read_text(encoding="utf-8")
    assert '"kotiloki",            #' in const and '"kotiloki",         #' in const
    assert '"kotiloki"' in (KANSIO / "rinnakkain.py").read_text(encoding="utf-8")
    assert "async def _kotiloki" in (KANSIO / "hallinta.py").read_text(encoding="utf-8")
    alku = (KANSIO / "__init__.py").read_text(encoding="utf-8")
    assert 'await kotiloki_ha.vastaus(self.hass, data, getattr(getattr(self, "entry", None), "entry_id", None))' in alku and "await kotiloki_ha.kaynnista(hass)" in alku
    assert 'await kotiloki_ha.hylatty(self.hass, getattr(getattr(self, "entry", None), "entry_id", None))' in alku and "await kotiloki_ha.merkinta_poistettu(hass, entry.entry_id, not muita)" in alku
    assert 'kotiloki_ha.komento(self.hass, "palvelin"' not in alku and alku.count("kotiloki_ha.siltakomento(self.hass, entiteetti, arvo,") == 3
    # 🔴 Kutsujien funktiot eivät tee mitään ilman käynnistettyä keruuta: yksikään niistä ei luo puskuria.
    ha = (KANSIO / "kotiloki_ha.py").read_text(encoding="utf-8")
    assert "if o is not None and o.r is not None:" in ha


def test_ha_tunnus_hylatty_tai_merkinta_poistettu_keruu_loppuu_ja_puskuri_poistuu(ha):
    """🔴 401 (paikka poistettu, tunnus hylätty): omistajan valinta ei ole enää voimassa. Toisen kodin merkintä samassa Home Assistantissa ei pysäytä eikä poista."""
    H, hass = ha
    _aja(H.kaynnista(hass))
    o, polku = H.hae(hass), hass.config.path(H.TIEDOSTO)
    _aja(H.vastaus(hass, {"kotiloki": True}, "merkinta_a"))
    assert o.r is not None and o.r.merkinta == "merkinta_a" and K.lue(polku)["merkinta"] == "merkinta_a"
    _aja(H.vastaus(hass, {"kotiloki": False}, "merkinta_b"))     # toinen koti ei ole kytkenyt: ei vaikuta
    _aja(H.vastaus(hass, {"ok": True}, "merkinta_b"))
    _aja(H.hylatty(hass, "merkinta_b"))
    assert o.r is not None and os.path.exists(polku) and o.lupa.puuttunut is None
    _aja(H.hylatty(hass, "merkinta_a"))
    assert o.r is None and not os.path.exists(polku) and hass.data[H.AVAIN].lupa.paalla is False
    H.yhteys(hass, RuntimeError("HTTP 500"))
    assert not os.path.exists(polku)
    # Uudelleen päälle; merkintä poistetaan Home Assistantista, toinen jää → keruu loppuu ja tiedosto poistuu.
    _aja(H.vastaus(hass, {"kotiloki": True}, "merkinta_a"))
    assert os.path.exists(polku)
    _aja(H.merkinta_poistettu(hass, "merkinta_b", False))
    assert H.hae(hass).r is not None and os.path.exists(polku)
    _aja(H.merkinta_poistettu(hass, "merkinta_a", False))
    assert H.hae(hass).r is None and not os.path.exists(polku)
    # Viimeisen merkinnän poisto vie tiedoston, vaikka keruu ei olisi käynnissä (pysäytetty, puskuri levyllä).
    _aja(H.vastaus(hass, {"kotiloki": True}, "merkinta_b"))
    _aja(H.hae(hass)._pysayta(kirjoita=True))
    assert os.path.exists(polku)
    _aja(H.merkinta_poistettu(hass, "merkinta_c", True))
    assert not os.path.exists(polku) and not os.path.exists(polku + ".tmp") and H.hae(hass) is None


def test_ha_poistetun_merkinnan_tunnus_ei_esta_sammutusta(ha):
    """🔴 Kaksi Klevra-merkintää samassa Home Assistantissa: keruun kytkenyt merkintä A poistetaan, kun keruu ei ole muistissa (merkintä purettu ensin).
    Puskuriin jäänyt A:n tunnus ei saa estää B:n kieltoa: muuten keruu ei sammuisi koskaan."""
    H, hass = ha
    elossa = {"merkinta_a", "merkinta_b"}
    hass.config_entries = types.SimpleNamespace(async_get_entry=lambda tunnus: object() if tunnus in elossa else None)
    polku = hass.config.path(".storage/klevra_kotiloki.json")
    _aja(H.kaynnista(hass))
    _aja(H.vastaus(hass, {"kotiloki": True}, "merkinta_a"))
    _aja(H.vastaus(hass, {"kotiloki": False}, "merkinta_b"))            # A on elossa: B:n kielto ei koske A:n keruuta
    assert H.hae(hass).r is not None and H.hae(hass).r.merkinta == "merkinta_a"
    # A poistetaan niin, ettei poisto tavoita keruuta (tunnus jää puskuriin): B:n kielto sammuttaa silti.
    elossa.discard("merkinta_a")
    _aja(H.vastaus(hass, {"ok": True}, "merkinta_b"))                   # puuttuva kenttä ei ole kielto
    assert H.hae(hass).r is not None
    _aja(H.vastaus(hass, {"kotiloki": False}, "merkinta_b"))
    assert H.hae(hass).r is None and not os.path.exists(polku)
    # Sama 401:llä: poistetun merkinnän tunnus ei suojaa puskuria toisen merkinnän hylkäykseltä.
    elossa.add("merkinta_a")
    _aja(H.vastaus(hass, {"kotiloki": True}, "merkinta_a"))
    elossa.discard("merkinta_a")
    _aja(H.hylatty(hass, "merkinta_b"))
    assert H.hae(hass).r is None and not os.path.exists(polku)
    # Keruu ei ole käynnissä (merkintä purettu), puskuri levyllä A:n nimissä: A:n poisto vie tiedoston, B:n poisto ei.
    elossa.add("merkinta_a")
    _aja(H.vastaus(hass, {"kotiloki": True}, "merkinta_a"))
    _aja(H.pura(hass))
    assert H.hae(hass) is None and H.K.tiedoston_merkinta(polku) == "merkinta_a"
    _aja(H.merkinta_poistettu(hass, "merkinta_b", False))
    assert os.path.exists(polku)
    _aja(H.merkinta_poistettu(hass, "merkinta_a", False))
    assert not os.path.exists(polku)


def test_ha_jumiin_jaava_levy_ei_viivasta_kaynnistysta(ha, monkeypatch):
    """🔴 Puskurin avaus ja käynnistyskirjoitus ovat levytyötä ennen suojattuja laitteita, lämpöpiirejä, kuormanhallintaa ja siltaa. Jumiin jäävä levy
    saa viivästyttää niitä enintään KAYNNISTYS_S; työ jatkuu taustalla, ja siihen asti mitään ei kerätä eikä lähetetä."""
    H, hass = ha
    _aja(H.kaynnista(hass))
    _aja(H.vastaus(hass, {"kotiloki": True}))
    polku = H.hae(hass).polku
    _aja(H.pura(hass))
    assert H.K.lue(polku)["istunto"] == 1
    hass2, avauksia = _Hass(hass.juuri), []

    async def _silmukka():
        jumi, oikea = asyncio.Event(), hass2.async_add_executor_job

        async def hidas(f, *a):
            if f is H.K.avaa:
                avauksia.append(1)
                await jumi.wait()                                  # levy ei vastaa
            return await oikea(f, *a)

        hass2.async_add_executor_job = hidas
        monkeypatch.setattr(H, "KAYNNISTYS_S", 0.05)
        alku = asyncio.get_event_loop().time()
        await asyncio.wait_for(H.kaynnista(hass2), 2)              # ilman aikarajaa käynnistys jäisi tähän
        kesti, o = asyncio.get_event_loop().time() - alku, H.hae(hass2)
        assert kesti < 1.0 and o is not None and o.r is None and not o._lataus.done()
        assert o.raportti({}) == {"versio": H.K.VERSIO, "paalla": False, "tapahtumat": []}      # mitään ei lähetetä
        await asyncio.wait_for(H.vastaus(hass2, {"kotiloki": True}), 2)      # sillan vastaus avauksen aikana ei aloita toista avausta
        await H.vastaus(hass2, {"kotiloki": False})                # eikä kesken oleva avaus hävitä valintaa
        assert avauksia == [1] and o.r is None and os.path.exists(polku) and H.K.lue(polku)["istunto"] == 1
        jumi.set()                                                 # levy vastaa: keruu jatkuu, käynnistyskerta on levyllä ennen ensimmäistä lähetystä
        await o._lataus
        assert o.r is not None and o.r.levylla is True and o.r.istunto == 2 and H.K.lue(polku)["istunto"] == 2 and o.raportti({})["kerta"] == 2
        # Merkintä puretaan avauksen aikana: kesken jäänyt avaus perutaan eikä jätä kuuntelijoita.
        await H.pura(hass2)
        jumi.clear()
        await H.kaynnista(hass2)
        o3 = H.hae(hass2)
        await H.pura(hass2)
        jumi.set()
        await asyncio.sleep(0.05)
        assert o3._lataus.cancelled() and o3.r is None and o3._purut == []

    _aja(_silmukka())


def test_ha_levylle_vain_budjetin_mukaan_ja_kaynnistys_kirjoittaa_kerran(ha, monkeypatch):
    H, hass = ha
    _aja(H.kaynnista(hass))
    _aja(H.vastaus(hass, {"kotiloki": True}))
    o, kerrat = H.hae(hass), []
    oikea = H.K.kirjoita
    monkeypatch.setattr(H.K, "kirjoita", lambda polku, r: (kerrat.append(1), oikea(polku, r))[1])
    H.yhteys(hass, RuntimeError("HTTP 500"))                     # tärkeä tapahtuma, mutta edellisestä kirjoituksesta on alle puoli tuntia
    _aja(o._kirjoita())
    assert kerrat == [] and o.r.muuttunut is True
    o._levy.viime -= H.K.TARKEA_S + 1
    _aja(o._kirjoita())
    assert kerrat == [1] and o.r.muuttunut is False and o.r.tarkea is False
    H.merkitse(hass, {"l": "lataus", "mika": "asetettu", "jaksoja": 1})      # ei tärkeä: kolmen tunnin väli
    o._levy.viime -= H.K.TARKEA_S + 1
    _aja(o._kirjoita())
    assert kerrat == [1]
    o._levy.viime -= H.K.KIRJOITUS_S
    _aja(o._kirjoita())
    assert kerrat == [1, 1]
    # ⚡ Uudelleenkäynnistys: uusi käynnistyskerta kirjoitetaan levylle täsmälleen kerran, ennen kuin mitään lähetetään.
    hass2 = _Hass(hass.juuri)
    _aja(H.kaynnista(hass2))
    o2 = H.hae(hass2)
    assert o2.r is not None and kerrat == [1, 1, 1] and o2.r.levylla is True and H.K.lue(o2.polku)["istunto"] == o2.r.istunto == o.r.istunto + 1
    # Kirjoitus ei onnistu käynnistyksessä (levy täynnä): mitään ei lähetetä, ja kirjoitusta yritetään joka kierroksella.
    monkeypatch.setattr(H.K, "kirjoita", lambda polku, r: 0)
    hass3 = _Hass(hass.juuri)
    _aja(H.kaynnista(hass3))
    o3 = H.hae(hass3)
    v = o3.raportti({})
    assert o3.r.levylla is False and v["paalla"] is True and v["tapahtumat"] == [] and v["sarja"] is None and v["odottaa_levya"] is True and len(o3.r.rivit) > 0
    monkeypatch.setattr(H.K, "kirjoita", oikea)
    _aja(o3._minuutti())
    assert o3.r.levylla is True and len(o3.raportti({})["tapahtumat"]) > 0
