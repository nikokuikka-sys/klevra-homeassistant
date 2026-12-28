"""Valmiit kuulutukset: luettelo, tiedoston haku, tekijätyökalu (tynkä-ElevenLabs, oikea ffmpeg) ja repon omat äänet."""

import array
import importlib.util
import json
import math
import re
import shutil
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest

from kaiuttimet import kuulutus as km
from kaiuttimet import kuulutusaanet as K
from kaiuttimet.kuulutus import LAJIT
from kaiuttimet.purku import lue_aani

JUURI = Path(__file__).resolve().parent.parent
AANET = JUURI / "klevra_kaiuttimet" / "aanet"
_s = importlib.util.spec_from_file_location("tee_aanet", JUURI / "klevra_kaiuttimet" / "tyokalut" / "tee_aanet.py")
T = importlib.util.module_from_spec(_s)
_s.loader.exec_module(T)
L = json.loads((AANET / "kuulutukset.json").read_text("utf-8"))


def pcm(s=1.6, hz=300, taso=0.1, taajuus=24000, hiljaa=0.0):
    n = array.array("h", bytes(int(taajuus * hiljaa) * 2))
    n.extend(int(32767 * taso * math.sin(2 * math.pi * hz * i / taajuus)) for i in range(int(taajuus * s)))
    n.extend(array.array("h", bytes(int(taajuus * hiljaa) * 2)))
    return n.tobytes()


def pakkaa(data, taajuus, *muoto):
    return subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "s16le", "-ar", str(taajuus), "-ac", "1", "-i", "pipe:0", *muoto, "pipe:1"], input=data,
                          capture_output=True, check=True).stdout


def ogg(polku, data, taajuus=44100, kanavat=1):
    polku.parent.mkdir(parents=True, exist_ok=True)
    polku.write_bytes(pakkaa(data, taajuus, "-ac", str(kanavat), "-c:a", "libvorbis", "-f", "ogg"))


@pytest.fixture
def kansio(tmp_path):
    """Oikea luettelo ja jokaiselle suomen tiedostolle ääni."""
    k = tmp_path / "aanet"
    k.mkdir()
    shutil.copy(AANET / "kuulutukset.json", k)
    (k / "fi").mkdir()
    ogg(k / "malli.ogg", pcm(0.5, taajuus=44100))
    for _kieli, _a, t in T.patkat(L, ("fi",)):
        shutil.copy(k / "malli.ogg", k / t["tiedosto"])
    return k


# ── Luettelo ──

def test_luettelo_on_ehea():
    tiedostot = [t["tiedosto"] for _k, _a, t in T.patkat(L)]
    assert len(tiedostot) == len(set(tiedostot))
    for a, k in {**L["kuulutukset"], **L["huoneet"]}.items():
        if "osat" in k:
            assert set(k["osat"]) - {"*huone"} <= set(L["kuulutukset"]), a
            continue
        assert set(k["tekstit"]) == ({"en"} if a == K.EVAC else set(K.KIELET)) and set(K.KIELET) == set(L["kielet"]), a
        for kieli, t in k["tekstit"].items():
            assert t["tiiviste"] == T.tiiviste(kieli, t["teksti"]), (a, kieli)
            assert t["teksti"] == t["teksti"].strip() and t["teksti"][-1] in ".!", (a, kieli)
    for a, k in L["kuulutukset"].items():
        assert k["laji"] in ("palo", "sauna", "vesi", "rauhallinen", "muu") and k["tila"] in ("kaytossa", "tapahtuma", "ehdotus") and k["lahde"], a
        assert k["laji"] in (*LAJIT, "rauhallinen"), a
        assert ("ryhma" in k) == ("nimi" in k) and k.get("ryhma", "muut") in L["ryhmat"], a
    assert {a for a, k in L["kuulutukset"].items() if "ryhma" not in k} == {"evac", "hissi", "koekaytto", "palo_ohi", "testi_alku", "testi_loppu", "palo_testi",
                                                                                   "sahko_muista_pesukone", "sahko_muista_astianpesukone", "sahko_muista_auto", "sahko_siirra",
                                                                                   "sauna_yksi", "sauna_arvio_yli", *(f"sauna_{x}_{m}" for x in ("arvio", "yleensa") for m in range(10, 61, 5) if m != 30)}
    assert list(L["ryhmat"].values()) == ["Sauna", "Kodinkoneet", "Sähkön hinta", "Hälytykset", "Muut"]


def test_huoneen_nimi_kuuluu_yhdelle_huoneelle():
    nimet = [K._siisti(n) for h in L["huoneet"].values() for n in h["nimet"]]
    assert len(nimet) == len(set(nimet))


def test_halytys_kolmella_kielella_mahtuu_kestoon():
    # Merkkiääni 3,4 s, puhe noin 13 merkkiä sekunnissa ja kolme huonetta joka kielellä.
    for a in ("palo_savu", "palo_haka", "palo_kaasu", "vesivuoto"):
        merkit = sum(len(L["kuulutukset"][a]["tekstit"][k]["teksti"]) + 3 * max(len(h["tekstit"][k]["teksti"]) for h in L["huoneet"].values()) for k in K.KRIITTISET_KIELET)
        assert 7 + merkit / 13 < km.KESTO_MAX_S, a


# ── Haku ──

def nimet(polut):
    return None if polut is None else [p.stem for p in polut]


def test_haku_huoneella_ja_ilman(kansio):
    def h(*a, **k):
        return nimet(K.hae(*a, **k, kansio=kansio))
    assert h("palo_savu", "fi") == ["palo_savu"]
    assert h("palo_savu", "fi-FI", ["  KEITTIÖ "]) == ["palo_savu", "huone_keittio"]
    assert h("palo_haka", "fi", ["Keittiö", None, "Köket", "Olohuone"]) == ["palo_haka", "huone_keittio", "huone_olohuone"]
    # Oma huonenimi, myös tunnetun rinnalla → yleinen kuulutus, ei puolikasta tietoa.
    assert h("palo_savu", "fi", ["Makuuhuone 2"]) == h("palo_savu", "fi", ["Keittiö", "Papan verstas"]) == ["palo_savu"]
    assert h("palo_savu", "fi", ["Keittiö", "Olohuone", "Sauna", "WC"]) == ["palo_savu"]
    assert h("sauna_lammin", "fi", ["Sauna"]) == ["sauna_lammin"]
    assert h("palo_testi", "fi", ["Sauna"]) == ["koekaytto", "palo_savu", "huone_sauna", "testi_loppu"]
    assert h("palo_testi", "fi") == ["koekaytto", "palo_savu", "testi_loppu"]


def test_puuttuva_on_none_eika_virhe(kansio, tmp_path):
    assert K.hae("palo_savu", "sv", kansio=kansio) is None            # kielen ääniä ei ole
    assert K.hae("palo_savu", "de", kansio=kansio) is None
    assert K.hae("palo_savu", None, kansio=kansio) is None
    assert K.hae("ei_ole", "fi", kansio=kansio) is None
    assert K.hae("palo_savu", "fi", kansio=tmp_path / "ei") is None
    (kansio / "fi/huone_keittio.ogg").unlink()                        # huoneen ääni puuttuu: yleinen hälytys riittää
    assert nimet(K.hae("palo_savu", "fi", ["Keittiö"], kansio=kansio)) == ["palo_savu"]
    (kansio / "fi/testi_loppu.ogg").write_bytes(b"")            # tyhjä pätkä: koko kooste puheella
    assert K.hae("palo_testi", "fi", kansio=kansio) is None
    (kansio / "fi/palo_savu.ogg").write_bytes(b"x" * 100)
    assert K.aani("palo_savu", "fi", kansio=kansio) is None
    (kansio / "kuulutukset.json").write_text("{")
    assert K.hae("palo_haka", "fi", kansio=kansio) is None and K.luettelo_ulos("fi", kansio) == []


def test_kielet():
    assert [K.kieli_koodi(x) for x in ("fi-FI", "sv_SE", "no", "nn-NO", "NB", "en-GB", "et", "", None)] == \
        ["fi", "sv", "nb", "nb", "nb", "en", None, None, None]


def test_aani_kelpaa_lisaosan_kuulutukseen(kansio):
    a = K.aani("palo_savu", "fi", ["Keittiö"], kansio=kansio)
    assert (a.taajuus, a.kanavat) == (44100, 1)
    assert a.kesto_s == pytest.approx(0.5 + K.TAUKO_S + 0.5, abs=0.02)
    huippu = max(abs(x) for x in array.array("h", a.data))
    assert huippu == pytest.approx(3277, rel=0.15)                    # purku ei muuta tasoa
    ogg(kansio / "fi/huone_keittio.ogg", pcm(0.5), 24000)             # eri taajuus: ei soiteta väärällä nopeudella
    assert K.aani("palo_savu", "fi", ["Keittiö"], kansio=kansio) is None
    ogg(kansio / "fi/kokeilu.ogg", pcm(61, taajuus=16000), 16000)
    assert K.aani("kokeilu", "fi", kansio=kansio) is None


def test_ilman_purkukirjastoa_ei_kaadu(kansio, monkeypatch):
    def ei():
        raise OSError("ei löydy")
    monkeypatch.setattr("kaiuttimet.purku._sf", ei)
    monkeypatch.setattr("kaiuttimet.purku._toimii", None)             # tulos on muistissa: se ei saa jäädä seuraaville testeille
    assert K.aani("sauna_lammin", "fi", kansio=kansio) is None


def test_luettelo_sovellukselle(kansio):
    rivit = {r["avain"]: r for r in K.luettelo_ulos("fi", kansio)}
    assert rivit["sauna_lammin"] == {"avain": "sauna_lammin", "ryhma": "sauna", "ryhman_nimi": "Sauna", "nimi": "Sauna on lämmin", "laji": "sauna",
                                     "teksti": "Sauna on lämmin.", "puhuttava": "Sauna on lämmin.", "valmis": True, "kriittinen": False, "kielet": ["fi"]}
    p = rivit["palo_haka"]                                            # puhepalvelu lukee koko testin, sivulla näkyy vain kuulutus
    assert p["teksti"].startswith("Huomio! Huomio! Kiinteistössä on häkähälytys!") and p["puhuttava"].startswith("Huomio. Tämä on kuulutusten koekäyttö.") and p["teksti"] in p["puhuttava"] and p["puhuttava"].endswith("vain testi.")
    assert "koekaytto" not in rivit and all(r["valmis"] for r in rivit.values())
    assert p["kriittinen"] is True and p["kielet"] == ["fi"]
    # Kriittinen soi samoilla kielillä valinnasta riippumatta, joten rauhallinen on valmis suomen äänellä. Hälytyksen testin loppu tarvitaan omalla kielellä.
    assert [r["avain"] for r in K.luettelo_ulos("sv", kansio) if r["valmis"]] == ["halytys_kuitattu", "halytys_ohi"] and K.luettelo_ulos("de", kansio) == []
    (kansio / "fi/koekaytto.ogg").unlink()                            # hälytystä ei voi kuunnella ilman testin alkua
    assert {r["avain"] for r in K.luettelo_ulos("fi", kansio) if not r["valmis"]} == {"palo_savu", "palo_haka", "palo_kaasu", "vesivuoto"}


def test_saunasta_naytetaan_vain_edustavat_ja_loput_ovat_piilossa(kansio):
    assert [r["avain"] for r in K.luettelo_ulos("fi", kansio) if r["ryhma"] == "sauna"] == ["sauna_lampenee", "sauna_lammin", "sauna_sammui", "sauna_arvio_30", "sauna_yleensa_30", "sauna_viisi"]
    (kansio / "fi/sauna_arvio_10.ogg").unlink()
    p = {r["avain"]: r for r in K.piilossa_ulos("fi", kansio)}
    assert p["sahko_siirra"] == {"avain": "sahko_siirra", "laji": "muu", "teksti": L["kuulutukset"]["sahko_siirra"]["tekstit"]["fi"]["teksti"], "valmis": True}
    assert p["sauna_arvio_10"]["valmis"] is False and p["sauna_arvio_yli"]["valmis"] is True
    assert not {"palo_savu", "vesivuoto", "koekaytto", "sauna_arvio_30", "palo_testi"} & set(p) and K.piilossa_ulos("de", kansio) == []


def test_palohalytys_kuunnellaan_aina_testina(kansio):
    assert K.kokeilun_osat("palo_haka", kansio) == K.kokeilun_osat("vesivuoto", kansio)[:1] + ["palo_haka", "testi_loppu"]
    assert K.kokeilun_osat("vesivuoto", kansio) == ["koekaytto", "vesivuoto", "testi_loppu"]
    assert K.kokeilun_osat("sauna_lammin", kansio) == ["sauna_lammin"]
    assert [K.kokeilun_osat(x, kansio) for x in ("koekaytto", "keksitty", None, ["a"])] == [None] * 4


# ── Tekijätyökalu ──

@pytest.fixture
def palvelu(monkeypatch):
    """Tynkä ElevenLabs: kirjaa pyynnöt, `vastaukset` on jono virheitä ennen onnistumista."""
    class P:
        pyynnot, vastaukset, aani = [], [], pakkaa(pcm(3.0, hiljaa=1.0), 24000, "-ar", "44100", "-c:a", "libmp3lame", "-f", "mp3")
        mallit = [{"model_id": "m-kaikki", "can_do_text_to_speech": True, "languages": [{"language_id": x} for x in ("fi", "sv", "da", "no", "en")]},
                  {"model_id": "m-ei-norjaa", "can_do_text_to_speech": True, "languages": [{"language_id": x} for x in ("fi", "sv", "da", "en")]},
                  {"model_id": "m-ei-puhetta", "can_do_text_to_speech": False, "languages": [{"language_id": "fi"}]}]

    class Kasittelija(BaseHTTPRequestHandler):
        def log_message(self, *_a):
            pass

        def _vastaa(self, koodi, data, otsakkeet=()):
            self.send_response(koodi)
            for x in otsakkeet:
                self.send_header(*x)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            P.pyynnot.append((self.path, self.headers.get("xi-api-key"), None))
            self._vastaa(200, json.dumps(P.mallit if self.path == "/v1/models" else {"voices": []}).encode())

        def do_POST(self):
            runko = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            P.pyynnot.append((self.path, self.headers.get("xi-api-key"), runko))
            if P.vastaukset:
                return self._vastaa(*P.vastaukset.pop(0))
            self._vastaa(200, P.aani)

    s = HTTPServer(("127.0.0.1", 0), Kasittelija)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    monkeypatch.setattr(T, "RAJAPINTA", f"http://127.0.0.1:{s.server_port}")
    monkeypatch.setattr(T.pyyda, "__defaults__", (None, lambda _s: None))
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    monkeypatch.setenv("ELEVENLABS_API_KEY", "salainen-avain")
    P.pyynnot, P.vastaukset = [], []
    yield P
    s.shutdown()
    s.server_close()


@pytest.fixture
def pieni(tmp_path):
    """Kahden kuulutuksen luettelo, asetukset ja ajofunktio."""
    def t(kieli, a, teksti):
        return {"teksti": teksti, "tiedosto": f"{kieli}/{a}.ogg", "tiiviste": T.tiiviste(kieli, teksti)}
    d = {"kuulutukset": {"palo_savu": {"laji": "palo", "tekstit": {"fi": t("fi", "palo_savu", "Palohälytys! Poistu heti asunnosta!"),
                                                               "nb": t("nb", "palo_savu", "Brannalarm! Forlat boligen med en gang!")}}}, "huoneet": {}}

    class A:
        kansio, asetukset, luettelo = tmp_path / "aanet", tmp_path / "asetukset.json", d

        def tallenna(self, malli="m-kaikki", aani="aani1"):
            self.kansio.mkdir(exist_ok=True)
            (self.kansio / "kuulutukset.json").write_text(json.dumps(d))
            self.asetukset.write_text(json.dumps({"oletus": {"aani": aani, "malli": malli}}))

        def aja(self, *argit):
            return T.main(["--kansio", str(self.kansio), "--asetukset", str(self.asetukset), *argit])
    a = A()
    a.tallenna()
    return a


def puheet(palvelu):
    return [r for p, _k, r in palvelu.pyynnot if "text-to-speech" in p]


def test_tekee_kelvolliset_tiedostot_ja_vain_muuttuneet(palvelu, pieni, capsys):
    assert pieni.aja("--kuiva") == 0 and not palvelu.pyynnot
    assert "2 tiedostoa, 74 merkkiä" in capsys.readouterr().out
    assert pieni.aja("--tarkista") == 0 and "PUUTTUU 2" in capsys.readouterr().out
    assert pieni.aja() == 0
    assert [(r["language_code"], r["model_id"]) for r in puheet(palvelu)] == [("fi", "m-kaikki"), ("no", "m-kaikki")]
    assert {k for _p, k, _r in palvelu.pyynnot} == {"salainen-avain"}
    assert pieni.aja("--tarkista") == 0
    kesto, huippu, muoto = T.mittaa(pieni.kansio / "fi/palo_savu.ogg")
    assert muoto == (1, 44100) and 3.0 <= kesto <= 3.4 and -20 < huippu <= T.HUIPPU_MAX_DB      # sekunnin hiljaisuudet leikattiin
    a = lue_aani(pieni.kansio / "fi/palo_savu.ogg")
    assert (a.taajuus, a.kanavat) == (44100, 1) and a.kesto_s == pytest.approx(kesto, abs=0.01)
    assert {p.split("=")[-1] for p, _k, r in palvelu.pyynnot if r} == {"mp3_44100_128"}

    n = len(palvelu.pyynnot)
    assert pieni.aja() == 0 and len(palvelu.pyynnot) == n                    # mikään ei muuttunut
    pieni.luettelo["kuulutukset"]["palo_savu"]["tekstit"]["fi"]["teksti"] = "Palohälytys! Ulos asunnosta heti!"
    pieni.tallenna()
    assert pieni.aja("--tarkista") == 1 and "eri tekstistä" in capsys.readouterr().out
    assert pieni.aja("--tiivisteet") == 0 and pieni.aja() == 0 and pieni.aja("--tarkista") == 0
    assert [r["text"] for r in puheet(palvelu)][2:] == ["Palohälytys! Ulos asunnosta heti!"]
    pieni.tallenna(aani="aani2")                                             # tekstin tiiviste on nyt vanha, ääni uusi
    assert pieni.aja("--tiivisteet") == 0 and pieni.aja() == 0 and len(puheet(palvelu)) == 5
    # Repoon ei jää avainta, ääntä eikä mallia.
    assert not any(x in (pieni.kansio / "tehdyt.json").read_text() for x in ("salainen", "aani2", "m-kaikki"))


def test_aanekkyys_on_sama_hiljaisesta_ja_kovasta(tmp_path):
    tasot = []
    for i, taso in enumerate((0.02, 0.9)):
        T.viimeistele(pcm(2, taso=taso), tmp_path / f"{i}.ogg", "pcm_24000")
        tasot.append(T.mittaa(tmp_path / f"{i}.ogg")[1])
    assert abs(tasot[0] - tasot[1]) < 0.5
    for huono in (b"", bytes(48000 * 2)):
        with pytest.raises(T.Virhe):
            T.viimeistele(huono, tmp_path / "x.ogg", "pcm_24000")
    assert not (tmp_path / "x.ogg").exists()


def test_malli_joka_ei_osaa_kielta_pysayttaa_ennen_maksullista(palvelu, pieni):
    for malli, sana in (("m-ei-norjaa", "ei tue kieltä nb"), ("m-ei-puhetta", "ei ole tilillä")):
        pieni.tallenna(malli=malli)
        with pytest.raises(T.Virhe, match=sana):
            pieni.aja()
    pieni.tallenna(aani="")
    with pytest.raises(T.Virhe, match="puuttuu ääni"):
        pieni.aja()
    assert not puheet(palvelu)
    pieni.tallenna(malli="m-ei-norjaa")
    assert pieni.aja("--kieli", "fi") == 0 and len(puheet(palvelu)) == 1     # muut kielet saa tehdä sillä


def test_virheet_uusinta_ja_avaimen_paikkamerkki(palvelu, pieni, monkeypatch):
    monkeypatch.delenv("ELEVENLABS_API_KEY")
    palvelu.vastaukset = [(429, b"{}"), (503, b"x")]
    assert pieni.aja("--kieli", "fi") == 0 and len(puheet(palvelu)) == 3
    assert {k for _p, k, _r in palvelu.pyynnot} == {"paikkamerkki"}
    palvelu.vastaukset = [(429, b'{"detail":{"status":"quota_exceeded","message":"tili x@y.z"}}')]
    with pytest.raises(T.Virhe) as e:
        pieni.aja("--kieli", "nb")
    assert "quota_exceeded" in str(e.value) and "x@y.z" not in str(e.value) and len(puheet(palvelu)) == 4
    # Avain ei seuraa uudelleenohjausta toiseen osoitteeseen.
    palvelu.vastaukset = [(302, b"", [("Location", T.RAJAPINTA + "/muualle")])]
    with pytest.raises(T.Virhe):
        pieni.aja("--kieli", "nb")
    assert not any("muualle" in p for p, _k, _r in palvelu.pyynnot)


def test_nayte_eri_aanilla_ja_malleilla(palvelu, pieni, tmp_path, capsys):
    argit = ("--nayte", "fi", "--aanet", "A,B", "--mallit", "m-kaikki,m-ei-norjaa", "--ulos", str(tmp_path / "n"))
    assert pieni.aja(*argit, "--kuiva") == 0 and not palvelu.pyynnot
    assert "4 näytettä, 140 merkkiä" in capsys.readouterr().out
    assert pieni.aja(*argit) == 0
    assert len(list((tmp_path / "n").glob("*.ogg"))) == len(puheet(palvelu)) == 4
    assert not (pieni.kansio / "fi").exists()                                # näyte ei mene kuulutuksiin
    with pytest.raises(T.Virhe, match="ei tue"):
        pieni.aja("--nayte", "nb", "--aanet", "A", "--mallit", "m-ei-norjaa", "--ulos", str(tmp_path / "n"))
    with pytest.raises(T.Virhe, match="Enintään"):
        pieni.aja("--nayte", "fi", "--aanet", "A,B,C,D,E", "--mallit", "m-kaikki,m-ei-norjaa")


def test_tarkistus_loytaa_viat(palvelu, pieni, capsys):
    assert pieni.aja() == 0
    polku, teksti = pieni.kansio / "fi/palo_savu.ogg", "Palohälytys! Poistu heti asunnosta!"
    ehja = polku.read_bytes()
    assert T.aanivirhe(polku, teksti) is None
    for tee, sana in ((lambda: polku.write_bytes(b""), "tyhjä"), (lambda: polku.write_bytes(b"x" * 99), "Ogg"),
                      (lambda: ogg(polku, pcm(3, taso=1.0, taajuus=44100)), "leikkaa"), (lambda: ogg(polku, pcm(3, taso=0.01, taajuus=44100)), "hiljaa"),
                      (lambda: ogg(polku, pcm(0.2, taso=0.5, taajuus=44100)), "kesto"), (lambda: ogg(polku, pcm(30, taso=0.5, taajuus=44100)), "kesto"),
                      (lambda: ogg(polku, pcm(3, taso=0.5), 24000), "muoto")):
        tee()
        assert sana in T.aanivirhe(polku, teksti), sana
        assert pieni.aja("--tarkista") == 1
    ogg(polku, pcm(3, taso=0.5, taajuus=44100))                              # kelpaa ääneksi, mutta työkalu ei ole tehnyt sitä
    capsys.readouterr()
    assert pieni.aja("--tarkista") == 1 and "ei ole se, jonka työkalu teki" in capsys.readouterr().out
    polku.write_bytes(ehja)
    assert pieni.aja("--tarkista") == 0
    ogg(pieni.kansio / "fi/vanha.ogg", pcm(0.1), 24000)
    assert pieni.aja("--tarkista") == 1 and "ei ole luettelossa" in capsys.readouterr().out


# ── Repon omat tiedostot ──

def test_repon_aanet_ovat_kunnossa_tai_niita_ei_ole():
    tehdyt = T.lue(AANET / "tehdyt.json", {})
    virheet, puuttuvat = T.tarkista(L, tehdyt, AANET)
    assert not virheet
    kielet = {p.parent.name for p in AANET.rglob("*.ogg")}
    assert not [p for p in puuttuvat if p.split("/")[0] in kielet], "kieli on kesken"


def test_asetuksia_eika_tunnuksia_ei_ole_repossa():
    kansio = JUURI / "klevra_kaiuttimet" / "tyokalut"
    assert "aanet_asetukset.json" in (kansio / ".gitignore").read_text().split()
    e = json.loads((kansio / "aanet_asetukset.esimerkki.json").read_text())
    assert not any(x.get("aani") or x.get("malli") for x in (e["oletus"], *e["kielet"].values()))


# ── Valmiit äänet palvelimelta ──

#: Sama luku on laskuhelpostin testissä test/kuulutustekstit.mjs. 🔴 Muuta teksti ja tämä kumpaankin repoon: muuten valmista ääntä ei löydy.
TEKSTIT = "503ee45f3a8ca4d2"


def test_tekstit_ovat_samat_kuin_palvelimella():
    assert T.tekstien_tiiviste(T.tekstit(L)) == TEKSTIT
    d = T.tekstit(L)
    d["sauna_lammin"]["sv"] += " "
    assert T.tekstien_tiiviste(d) != TEKSTIT and T.tekstierot(L, {"tekstit": d}) == ["sauna_lammin (sv)"]
    del d["huone_sauna"]
    assert len(T.tekstierot(L, {"tekstit": d})) == 6 and len(T.tekstierot(L, {})) == 416


def test_saunan_ja_hinnan_sarjat_ovat_samat_kuin_palvelimella():
    """Palvelimen SARJAT (laskuhelposti, src/services/kuulutusaanet.js): hinta 9 × 5 = 45 ja sauna 25 × 5 = 125 tiedostoa. Avaimet ovat ne, joita integraatio pyytää."""
    minuutit = range(10, 61, 5)
    sauna = {"sauna_viisi", "sauna_yksi", "sauna_arvio_yli", *(f"sauna_{x}_{m}" for x in ("arvio", "yleensa") for m in minuutit)}
    hinta = {"sahko_halpa_pian", "sahko_halpa_nyt", "sahko_kallis_pian", "sahko_kallis_nyt", "sahko_halpa_yo",
             "sahko_muista_pesukone", "sahko_muista_astianpesukone", "sahko_muista_auto", "sahko_siirra"}
    for kuvio, avaimet, maara in ((r"sahko_", hinta, 45), (r"sauna_(?:viisi|yksi|arvio_(?:yli|\d\d)|yleensa_\d\d)$", sauna, 125)):
        assert {a for a in L["kuulutukset"] if re.match(kuvio, a)} == avaimet
        tiedostot = [t["tiedosto"] for _k, a, t in T.patkat(L) if a in avaimet]
        assert len(tiedostot) == maara and set(tiedostot) == {f"{k}/{a}.ogg" for k in K.KIELET for a in avaimet}
    assert all(L["kuulutukset"][a]["laji"] == "sauna" for a in sauna) and all(L["kuulutukset"][a]["laji"] == "muu" for a in hinta)
    integraatio = JUURI / "custom_components" / "klevra"
    assert hinta == set(re.findall(r'"(sahko_[a-z_]+)"', (integraatio / "kaiuttimet.py").read_text("utf-8")))
    # Integraation puhuma teksti on sama kuin äänitteen, eikä se pyydä avainta, jota luettelossa ei ole.
    s = importlib.util.spec_from_file_location("saunaoppi", integraatio / "saunaoppi.py")
    O = importlib.util.module_from_spec(s)
    s.loader.exec_module(O)
    pyydetyt = {}
    for m in (*minuutit, 90):
        O.yleensa = lambda *_a, m=m, **_k: m * 60
        koe = SimpleNamespace(a={"kuulutukset": {"alku": True, "viisi": True, "yksi": True, "lammin": True, "yleensa": True}, "tavoite": 60}, kerrat=[],
                              arvio=lambda *_a, m=m, **_k: {"jaljella_s": m * 60})
        for vaihe in ("alku", "viisi", "yksi", "lammin"):
            teksti, avaimet = O.lause(vaihe, koe, 0)
            assert teksti == " ".join(L["kuulutukset"][a]["tekstit"]["fi"]["teksti"] for a in avaimet), avaimet
            pyydetyt |= dict.fromkeys(avaimet)
    assert set(pyydetyt) == sauna | {"sauna_lampenee", "sauna_lammin"}


def test_palvelimen_tiiviste_on_sama_kaava():
    """Arvot on laskettu laskuhelpostin omalla funktiolla (Node)."""
    assert T.palvelintiiviste("Sauna.", "fi", "Aani1", "eleven_v4", {}) == "ccc7a74e78a09c2c168584bab941e7eb"
    assert T.palvelintiiviste("A.", "fi", "X", "m", {"s": 1.0}) == T.palvelintiiviste("A.", "fi", "X", "m", {"s": 1})      # JavaScript: 1
    assert T.palvelintiiviste("Kök «a»: 5 °C", "sv", "Aani1", "eleven_v4", {"stability": 0.5, "a": True}) == "d8a37a0c3931ce300ebe6946e674423a"


KRIITTISEN_ASETUKSET = {"ohjaus": "[firm]", "stability": 1.0}


@pytest.fixture
def lp(monkeypatch, pieni, tmp_path):
    """Tynkä laskuposti.com. `tiedostot` = {tiiviste: mp3}, `jono` = virheet ennen oikeaa vastausta."""
    class P:
        tiedostot, jono, haut = {}, [], []
        d = {"vaihe": 2, "valinta": {"kriittinen": "a", "muut": "a"}, "kriittiset": ["palo_savu"], "mallit": ["m1", "m2"], "asetukset": {}, "asetukset_kriittinen": KRIITTISEN_ASETUKSET, "aanet": [{"tunnus": "a", "id": "ID1", "vara_id": "ID2"}, {"tunnus": "b", "id": "ID3", "vara_id": "ID4"}]}
        mp3 = pakkaa(pcm(3.0, hiljaa=1.0), 24000, "-ar", "44100", "-c:a", "libmp3lame", "-f", "mp3")

        @classmethod
        def aja(cls, *argit):
            cls.d.setdefault("tekstit", T.tekstit(pieni.luettelo))
            (tmp_path / "lp.json").write_text(json.dumps(cls.d))
            return pieni.aja("--palvelimelta", str(tmp_path / "lp.json"), *argit)

        @classmethod
        def lisaa(cls, kieli, aani="ID1", malli="m1", data=None):
            cls.tiedostot[T.palvelintiiviste(T.tekstit(pieni.luettelo)["palo_savu"][kieli], kieli, aani, malli, KRIITTISEN_ASETUKSET)] = data or cls.mp3

    class Kasittelija(BaseHTTPRequestHandler):
        def log_message(self, *_a):
            pass

        def do_GET(self):
            P.haut.append(self.path)
            koodi, data = P.jono.pop(0) if P.jono else (200, P.tiedostot.get(Path(self.path).stem)) if self.path.startswith("/aanet/kuulutus/") else (404, None)
            self.send_response(koodi if data is not None else 404)
            if koodi == 302:
                self.send_header("Location", "/muualle")
            self.send_header("Content-Length", str(len(data or b"")))
            self.end_headers()
            self.wfile.write(data or b"")

    s = HTTPServer(("127.0.0.1", 0), Kasittelija)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    monkeypatch.setattr(T, "PALVELIN", f"http://127.0.0.1:{s.server_port}")
    monkeypatch.setattr(T.hae_mp3, "__defaults__", (lambda _s: None,))
    monkeypatch.setattr(T, "pyyda", lambda *_a, **_k: pytest.fail("maksullinen pyyntö"))
    for n in ("NO_PROXY", "no_proxy"):
        monkeypatch.setenv(n, "127.0.0.1")
    P.tiedostot, P.jono, P.haut, P.d = {}, [], [], dict(P.d)
    P.d.pop("tekstit", None)
    yield P
    s.shutdown()
    s.server_close()


def test_yksi_aani_ja_saadot_lajeittain():
    d = {"vaihe": 2, "valinta": {"kriittinen": "a", "muut": "a"}, "kriittiset": ["palo_savu"], "rauhalliset": ["halytys_ohi"], "mallit": ["m"], "aanet": [{"tunnus": "a", "id": "A"}, {"tunnus": "b", "id": "B"}],
         "asetukset": {"s": 1}, "asetukset_kriittinen": {"s": 2}, "asetukset_rauhallinen": {"s": 3}}
    assert [(x["aani"], x["asetukset"]["s"]) for a in ("palo_savu", "halytys_ohi", "sauna_lammin") for x in T.palvelimen_aanet(d, T.aanilaji(d, a))] == [("A", 2), ("A", 3), ("A", 1)]
    assert T.palvelimen_aanet(d | {"valinta": "b"}, "muut")[0]["aani"] == "B"


def test_haku_palvelimelta(lp, pieni, capsys):
    lp.lisaa("fi", "ID2", "m2")                                              # palvelin joutui ottamaan varaäänen ja toisen mallin
    assert lp.aja() == 0 and "ei ole vielä 1 ääntä, esim. nb/palo_savu.ogg" in capsys.readouterr().out
    assert T.mittaa(pieni.kansio / "fi/palo_savu.ogg")[2] == (1, 44100) and not (pieni.kansio / "nb").exists()
    assert pieni.aja("--tarkista") == 0 and "Puuttuvat puhutaan" in capsys.readouterr().out      # vajaa valikoima kelpaa
    lp.lisaa("nb", "ID2", "m2")
    lp.haut.clear()
    lp.jono[:] = [(503, b"x")]
    assert lp.aja() == 0 and all(T.palvelintiiviste(pieni.luettelo["kuulutukset"]["palo_savu"]["tekstit"]["fi"]["teksti"], "fi", "ID2", "m2", KRIITTISEN_ASETUKSET) not in x for x in lp.haut)
    assert pieni.aja("--tarkista") == 0
    lp.haut.clear()
    assert lp.aja() == 0 and not lp.haut                                     # mikään ei muuttunut
    (pieni.kansio / "fi/palo_savu.ogg").write_bytes(b"OggS")                 # rikkoutunut haetaan uudelleen
    assert lp.aja() == 0 and pieni.aja("--tarkista") == 0
    lp.d["valinta"] = {"kriittinen": "b", "muut": "b"}                       # ääni vaihtui
    lp.lisaa("fi", "ID3")
    lp.lisaa("nb", "ID3")
    lp.haut.clear()
    assert lp.aja() == 0 and len(lp.haut) == 2
    assert not any(x in (pieni.kansio / "tehdyt.json").read_text() for x in ("ID2", "ID3", "m2"))


def test_haku_palvelimelta_pysahtyy_ajoissa(lp, pieni):
    lp.d["vaihe"] = 1
    with pytest.raises(T.Virhe, match="ei ole vielä valittu"):
        lp.aja()
    lp.d |= {"vaihe": 2, "valinta": None}
    with pytest.raises(T.Virhe, match="ei ole vielä valittu"):
        lp.aja()
    lp.d |= {"valinta": {"kriittinen": "a", "muut": None}, "tekstit": {"palo_savu": {"fi": "Muu teksti."}}}
    with pytest.raises(T.Virhe, match="Tekstit eivät ole samat"):
        lp.aja()
    assert not lp.haut
    lp.d.pop("tekstit")
    with pytest.raises(T.Virhe, match="ei ole vielä valittu"):               # vain osalla on ääni
        lp.aja()
    lp.d["valinta"] = {"kriittinen": "a", "muut": "b"}
    with pytest.raises(T.Virhe, match="yhtä ääntä kaikille"):                # kaksi ääntä ei ole enää sallittu
        lp.aja()
    lp.d |= {"valinta": {"kriittinen": "a", "muut": "a"}, "kriittiset": []}
    with pytest.raises(T.Virhe, match="eivät ole kriittisiä: palo_savu"):
        lp.aja()
    assert not lp.haut
    lp.d["kriittiset"] = ["palo_savu"]
    for vastaus, sana in (((200, b"<html>" + bytes(4000)), "ei ole mp3"), ((302, b""), "vastasi 302"), ((403, b""), "vastasi 403"), ((200, b"\xff\xfb" + bytes(T.MP3_MAX)), "ei ole mp3")):
        lp.jono[:] = [vastaus]
        with pytest.raises(T.Virhe, match=sana):
            lp.aja()
    assert "/muualle" not in lp.haut and not (pieni.kansio / "fi").exists() and not (pieni.kansio / "tehdyt.json").exists()


# ── Purku kuvassa ──

def test_purku_toimii_tai_kuulutus_puhutaan(kansio, monkeypatch, caplog):
    from kaiuttimet import purku
    assert purku.toimii() is True and K.hae("sauna_lammin", "fi", kansio=kansio)

    class EiOggia:
        @staticmethod
        def sf_command(_k, mika, p, _n):
            if mika == purku._MUOTOJA:
                p._obj.value = 2
            else:
                p._obj.muoto = 0x010000                                       # vain WAV
            return 0

    def ei():
        raise OSError("ei löydy")
    for sf in (ei, lambda: EiOggia):
        monkeypatch.setattr(purku, "_toimii", None)
        monkeypatch.setattr(purku, "_sf", sf)
        caplog.clear()
        assert K.hae("sauna_lammin", "fi", kansio=kansio) is None and K.aani("palo_savu", "fi", kansio=kansio) is None
        assert not any(r["valmis"] for r in K.luettelo_ulos("fi", kansio)) and len(caplog.records) == 1


def test_kuvaan_ei_lisata_pakettia():
    """Puuttuva Alpine-paketti kaataisi asennuksen jokaisessa kodissa. Uusi paketti vasta, kun kuva on rakennettu oikeasti."""
    rivit = [r for r in (JUURI / "klevra_kaiuttimet" / "Dockerfile").read_text().splitlines() if "apk add" in r and not r.startswith("#")]
    assert rivit == ["RUN apk add --no-cache libpulse"]


def test_kuvan_tarkistus_varoittaa_mutta_ei_kaada(tmp_path):
    """Dockerfilen oma komento ajetaan sellaisenaan: toimivana hiljaa, rikkinäisenä varoitus ja paluukoodi 0."""
    d = (JUURI / "klevra_kaiuttimet" / "Dockerfile").read_text()
    rivi = next(r for r in d.splitlines() if "purku" in r and r.startswith("RUN"))
    assert d.index("COPY kaiuttimet") < d.index(rivi) and d.index("COPY aanet") < d.index(rivi)
    komento = rivi[4:].replace("/opt/klevra", str(tmp_path)).replace("python3", sys.executable)
    shutil.copytree(JUURI / "klevra_kaiuttimet" / "kaiuttimet", tmp_path / "kaiuttimet")
    for rikki in (False, True):
        if rikki:
            (tmp_path / "kaiuttimet" / "purku.py").write_text("raise OSError")
        r = subprocess.run(["sh", "-c", komento], capture_output=True, text=True)
        assert r.returncode == 0 and ("VAROITUS" in r.stdout) is rikki


def test_evakuointikehotus_on_aina_kriittinen(monkeypatch):
    monkeypatch.setattr(T, "tekstierot", lambda *_a: [])
    with pytest.raises(T.Virhe, match="eivät ole kriittisiä: evac"):
        T.palvelimelta({"kuulutukset": {"evac": {"laji": "muu"}}}, {"kriittiset": []}, {}, None, ["en"], "")


def test_luettelo_ilman_yhtaan_aanitetta(tmp_path, capsys):
    """Lisäosa julkaistaan ennen äänitteitä: tarkistus on vihreä, luettelo toimii ja jokainen kuulutus puhutaan."""
    k = tmp_path / "aanet"
    k.mkdir()
    shutil.copy(AANET / "kuulutukset.json", k)
    assert T.tarkista(L, {}, k) == ([], [t["tiedosto"] for _k, _a, t in T.patkat(L)])
    assert T.main(["--kansio", str(k), "--tarkista"]) == 0 and "PUUTTUU" in capsys.readouterr().out
    for kieli in K.KIELET:
        rivit = [*K.luettelo_ulos(kieli, k), *K.piilossa_ulos(kieli, k)]
        assert len(rivit) == 63 + ("evac" in {r["avain"] for r in rivit}) and not any(r["valmis"] for r in rivit) and all(r["teksti"] for r in rivit)
    for a in L["kuulutukset"]:
        assert K.hae(a, "fi", kansio=k) is None and K.aani(a, "fi", kansio=k) is None and K.sarja(a, kansio=k) is None and K.wav([a], "fi", k) is None
