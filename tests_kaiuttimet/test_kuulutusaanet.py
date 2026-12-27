"""Valmiit kuulutukset: luettelo, tiedoston haku, tekijätyökalu (tynkä-ElevenLabs, oikea ffmpeg) ja repon omat äänet."""

import array
import importlib.util
import json
import math
import shutil
import threading
import wave
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from kaiuttimet import kuulutusaanet as K
from kaiuttimet.kuulutus import LAJIT, lue_wav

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


def wav(polku, data, taajuus=16000, kanavat=1):
    polku.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(polku), "wb") as w:
        w.setnchannels(kanavat)
        w.setsampwidth(2)
        w.setframerate(taajuus)
        w.writeframes(data)


@pytest.fixture
def kansio(tmp_path):
    """Oikea luettelo ja jokaiselle suomen tiedostolle oma ääni (pituus = järjestys), jotta järjestys näkyy tuloksesta."""
    k = tmp_path / "aanet"
    k.mkdir()
    shutil.copy(AANET / "kuulutukset.json", k)
    for _kieli, _a, t in T.patkat(L, ("fi",)):
        wav(k / t["tiedosto"], pcm(0.5, taajuus=16000))
    return k


# ── Luettelo ──

def test_luettelo_on_ehea():
    tiedostot = [t["tiedosto"] for _k, _a, t in T.patkat(L)]
    assert len(tiedostot) == len(set(tiedostot))
    for a, k in {**L["kuulutukset"], **L["huoneet"]}.items():
        if "osat" in k:
            assert set(k["osat"]) - {"*huone"} <= set(L["kuulutukset"]), a
            continue
        assert set(k["tekstit"]) == set(K.KIELET) == set(L["kielet"]), a
        for kieli, t in k["tekstit"].items():
            assert t["tiiviste"] == T.tiiviste(kieli, t["teksti"]), (a, kieli)
            assert t["teksti"] == t["teksti"].strip() and t["teksti"][-1] in ".!", (a, kieli)
    for a, k in L["kuulutukset"].items():
        assert k["laji"] in ("palo", "sauna", "vesi", "muu") and k["tila"] in ("kaytossa", "tapahtuma", "ehdotus") and k["lahde"], a
        assert k["laji"] in LAJIT or k["laji"] == "vesi", a
    assert set(K.PALO.values()) == {a for a, k in L["kuulutukset"].items() if k["laji"] == "palo"}


def test_huoneen_nimi_kuuluu_yhdelle_huoneelle():
    nimet = [K._siisti(n) for h in L["huoneet"].values() for n in h["nimet"]]
    assert len(nimet) == len(set(nimet))


def test_palokuulutus_mahtuu_lyhimpaan_toistovaliin():
    # Paloturvan lyhin toistoväli on 15 s: merkkiääni 3,4 s, puhe noin 13 merkkiä sekunnissa.
    for kieli in K.KIELET:
        huone = max(len(h["tekstit"][kieli]["teksti"]) for h in L["huoneet"].values())
        for a in K.PALO.values():
            assert 3.4 + (len(L["kuulutukset"][a]["tekstit"][kieli]["teksti"]) + huone) / 13 < 15, (a, kieli)


def test_moduuli_on_sama_lisaosassa_ja_integraatiossa():
    assert (JUURI / "custom_components/klevra/kuulutusaanet.py").read_bytes() == (JUURI / "klevra_kaiuttimet/kaiuttimet/kuulutusaanet.py").read_bytes()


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
    assert h("palo_testi", "fi", ["Sauna"]) == ["testi_alku", "palo_savu", "huone_sauna", "testi_loppu"]
    assert h("palo_testi", "fi") == ["testi_alku", "palo_savu", "testi_loppu"]


def test_puuttuva_on_none_eika_virhe(kansio, tmp_path):
    assert K.hae("palo_savu", "sv", kansio=kansio) is None            # kielen ääniä ei ole
    assert K.hae("palo_savu", "de", kansio=kansio) is None
    assert K.hae("palo_savu", None, kansio=kansio) is None
    assert K.hae("ei_ole", "fi", kansio=kansio) is None
    assert K.hae("palo_savu", "fi", kansio=tmp_path / "ei") is None
    (kansio / "fi/huone_keittio.wav").unlink()                        # huoneen ääni puuttuu: yleinen hälytys riittää
    assert nimet(K.hae("palo_savu", "fi", ["Keittiö"], kansio=kansio)) == ["palo_savu"]
    (kansio / "fi/testi_loppu.wav").write_bytes(b"x" * 44)            # tyhjä pätkä: koko kooste puheella
    assert K.hae("palo_testi", "fi", kansio=kansio) is None
    (kansio / "fi/palo_savu.wav").write_bytes(b"x" * 100)
    assert K.aani("palo_savu", "fi", kansio=kansio) is None
    (kansio / "kuulutukset.json").write_text("{")
    assert K.hae("palo_haka", "fi", kansio=kansio) is None and K.avain_tekstista("Sauna on lämmin", kansio) is None


def test_kielet():
    assert [K.kieli_koodi(x) for x in ("fi-FI", "sv_SE", "no", "nn-NO", "NB", "en-GB", "et", "", None)] == \
        ["fi", "sv", "nb", "nb", "nb", "en", None, None, None]


def test_aani_kelpaa_lisaosan_kuulutukseen(kansio):
    a = lue_wav(K.aani("palo_savu", "fi", ["Keittiö"], kansio=kansio))
    assert (a.taajuus, a.kanavat) == (16000, 1)
    assert len(a.data) / 32000 == pytest.approx(0.5 + K.TAUKO_S + 0.5, abs=0.01)
    wav(kansio / "fi/huone_keittio.wav", pcm(0.5), 24000)             # eri taajuus: ei soiteta väärällä nopeudella
    assert K.aani("palo_savu", "fi", ["Keittiö"], kansio=kansio) is None
    wav(kansio / "fi/kokeilu.wav", pcm(61, taajuus=16000))
    assert K.aani("kokeilu", "fi", kansio=kansio) is None


def test_teksti_ja_avain_kulkevat_mukana(kansio):
    assert K.avain_tekstista(" sauna on LÄMMIN ", kansio) == "sauna_lammin"
    assert K.avain_tekstista("Bastun är varm.", kansio) == "sauna_lammin"
    assert K.avain_tekstista("Sauna on lämmin, 72 astetta", kansio) is None
    assert K.avain_tekstista("", kansio) is None
    url = K.osoite("http://koti:8123/klevra_aanet/", "sauna_lammin", "fi", kansio)
    assert url == "http://koti:8123/klevra_aanet/fi/sauna_lammin.wav?klevra_kuulutus=sauna_lammin"
    assert K.avain_osoitteesta(url, kansio) == "sauna_lammin" and K.laji("sauna_lammin", kansio) == "sauna"
    assert K.teksti("sauna_lammin", "fi", kansio) == "Sauna on lämmin."
    for vieras in ("http://koti/sauna_lammin.wav", "http://koti/a.wav?klevra_kuulutus=keksitty", "http://[", None):
        assert K.avain_osoitteesta(vieras, kansio) is None
    assert K.osoite("http://koti", "palo_testi", "fi", kansio) is None and K.osoite("http://koti", "sauna_lammin", "sv", kansio) is None


# ── Tekijätyökalu ──

@pytest.fixture
def palvelu(monkeypatch):
    """Tynkä ElevenLabs: kirjaa pyynnöt, `vastaukset` on jono virheitä ennen onnistumista."""
    class P:
        pyynnot, vastaukset, aani = [], [], pcm(3.0, hiljaa=1.0)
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
        return {"teksti": teksti, "tiedosto": f"{kieli}/{a}.wav", "tiiviste": T.tiiviste(kieli, teksti)}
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
    assert pieni.aja("--tarkista") == 1
    assert pieni.aja() == 0
    assert [(r["language_code"], r["model_id"]) for r in puheet(palvelu)] == [("fi", "m-kaikki"), ("no", "m-kaikki")]
    assert {k for _p, k, _r in palvelu.pyynnot} == {"salainen-avain"}
    assert pieni.aja("--tarkista") == 0
    kesto, huippu, muoto = T.mittaa(pieni.kansio / "fi/palo_savu.wav")
    assert muoto == (1, 2, 16000) and 3.0 <= kesto <= 3.4 and -20 < huippu <= T.HUIPPU_MAX_DB      # sekunnin hiljaisuudet leikattiin
    lue_wav((pieni.kansio / "fi/palo_savu.wav").read_bytes())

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
        T.viimeistele(pcm(2, taso=taso), tmp_path / f"{i}.wav")
        tasot.append(T.mittaa(tmp_path / f"{i}.wav")[1])
    assert abs(tasot[0] - tasot[1]) < 0.5
    for huono in (b"", bytes(48000 * 2)):
        with pytest.raises(T.Virhe):
            T.viimeistele(huono, tmp_path / "x.wav")
    assert not (tmp_path / "x.wav").exists()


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
    assert len(list((tmp_path / "n").glob("*.wav"))) == len(puheet(palvelu)) == 4
    assert not (pieni.kansio / "fi").exists()                                # näyte ei mene kuulutuksiin
    with pytest.raises(T.Virhe, match="ei tue"):
        pieni.aja("--nayte", "nb", "--aanet", "A", "--mallit", "m-ei-norjaa", "--ulos", str(tmp_path / "n"))
    with pytest.raises(T.Virhe, match="Enintään"):
        pieni.aja("--nayte", "fi", "--aanet", "A,B,C,D,E", "--mallit", "m-kaikki,m-ei-norjaa")


def test_tarkistus_loytaa_viat(palvelu, pieni, capsys):
    assert pieni.aja() == 0
    polku, teksti = pieni.kansio / "fi/palo_savu.wav", "Palohälytys! Poistu heti asunnosta!"
    ehja = polku.read_bytes()
    assert T.aanivirhe(polku, teksti) is None
    for tee, sana in ((lambda: polku.write_bytes(b""), "tyhjä"), (lambda: polku.write_bytes(b"x" * 99), "WAV"),
                      (lambda: wav(polku, pcm(3, taso=1.0, taajuus=16000)), "leikkaa"), (lambda: wav(polku, pcm(3, taso=0.01, taajuus=16000)), "hiljaa"),
                      (lambda: wav(polku, pcm(0.2, taso=0.5, taajuus=16000)), "kesto"), (lambda: wav(polku, pcm(30, taso=0.5, taajuus=16000)), "kesto"),
                      (lambda: wav(polku, pcm(3, taso=0.5), 24000), "muoto")):
        tee()
        assert sana in T.aanivirhe(polku, teksti), sana
        assert pieni.aja("--tarkista") == 1
    wav(polku, pcm(3, taso=0.5, taajuus=16000))                              # kelpaa ääneksi, mutta työkalu ei ole tehnyt sitä
    capsys.readouterr()
    assert pieni.aja("--tarkista") == 1 and "ei ole se, jonka työkalu teki" in capsys.readouterr().out
    polku.write_bytes(ehja)
    assert pieni.aja("--tarkista") == 0
    wav(pieni.kansio / "fi/vanha.wav", b"\0\0")
    assert pieni.aja("--tarkista") == 1 and "ei ole luettelossa" in capsys.readouterr().out


# ── Repon omat tiedostot ──

def test_repon_aanet_ovat_kunnossa_tai_niita_ei_ole():
    tehdyt = T.lue(AANET / "tehdyt.json", {})
    virheet, puuttuvat = T.tarkista(L, tehdyt, AANET)
    assert not virheet
    kielet = {p.parent.name for p in AANET.rglob("*.wav")}
    assert not [p for p in puuttuvat if p.split("/")[0] in kielet], "kieli on kesken"


def test_asetuksia_eika_tunnuksia_ei_ole_repossa():
    kansio = JUURI / "klevra_kaiuttimet" / "tyokalut"
    assert "aanet_asetukset.json" in (kansio / ".gitignore").read_text().split()
    e = json.loads((kansio / "aanet_asetukset.esimerkki.json").read_text())
    assert not any(x.get("aani") or x.get("malli") for x in (e["oletus"], *e["kielet"].values()))
