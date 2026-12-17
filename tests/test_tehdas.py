"""🏭 Vuokralaitteen valmistelu (levykuva/tehdas/): simulaatiotestit ilman Raspberryä ja ilman rootia.

- tehdas_kirjoita.py: «levy» on tavallinen tiedosto ja data-osio oikea ext4-kuva (mke2fs -d, nimiö hassos-data).
  Kirjoitus debugfs:llä kuten laitteella. Ohitetaan, jos e2fsprogs puuttuu.
- tehdas_onboarding.py: vale-HA-palvelin (http.server), joka jäljittelee onboarding-rajapintaa (403 toiseen user-
  vaiheeseen, 307-ohjaus) ja kirjaa kutsut. Aulan vienti annetaan testifunktiona.
"""
import hashlib
import importlib.util
import json
import os
import pathlib
import shutil
import subprocess
import threading
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

TEHDAS = pathlib.Path(__file__).resolve().parents[1] / "levykuva" / "tehdas"


def _lataa(nimi):
    spec = importlib.util.spec_from_file_location(nimi, TEHDAS / f"{nimi}.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


kirj = _lataa("tehdas_kirjoita")
onb = _lataa("tehdas_onboarding")

LAITE = "KL0123456789AB"
SALAISUUS = "s" * 43
E2FS = all(shutil.which(x) for x in ("mke2fs", "debugfs", "e2fsck", "e2label"))
e2fs = pytest.mark.skipif(not E2FS, reason="e2fsprogs puuttuu")


# ── tehdas_kirjoita: puhtaat osat ────────────────────────────────────────────

def test_eeprom_nvme_ensin_muut_rivit_ennallaan():
    uusi = kirj.eeprom_asetukset("[all]\nBOOT_UART=1\nBOOT_ORDER=0xf41\nPOWER_OFF_ON_HALT=0\n")
    rivit = uusi.splitlines()
    assert "BOOT_ORDER=0xf416" in rivit and "PCIE_PROBE=1" in rivit
    assert "BOOT_UART=1" in rivit and "POWER_OFF_ON_HALT=0" in rivit and "BOOT_ORDER=0xf41" not in rivit
    assert kirj.eeprom_asetukset(uusi) == uusi  # toinen ajo ei muuta


@pytest.mark.parametrize("kohde,syy", [
    ("/dev/sda", "ei ole NVMe"), ("/dev/mmcblk0", "ei ole NVMe"), ("/dev/nvme0n1p8", "ei ole NVMe"),
])
def test_kohde_vain_nvme_levy(kohde, syy):
    with pytest.raises(kirj.Virhe, match=syy):
        kirj.tarkista_kohde(kohde, "", None)


def test_kohde_ei_juurilevy_eika_liitetty():
    with pytest.raises(kirj.Virhe, match="käynnistyi"):
        kirj.tarkista_kohde("/dev/nvme0n1", "", "/dev/nvme0n1")
    with pytest.raises(kirj.Virhe, match="liitettynä"):
        kirj.tarkista_kohde("/dev/nvme0n1", "/dev/nvme0n1p8 /mnt/data ext4 rw 0 0\n", "/dev/mmcblk0")
    kirj.tarkista_kohde("/dev/nvme0n1", "/dev/mmcblk0p2 / ext4 rw 0 0\n", "/dev/mmcblk0")


@pytest.mark.parametrize("d,syy", [
    ({"laite": "KL0123", "salaisuus": SALAISUUS, "palvelin": "https://laskuposti.com"}, "laitetunnus"),
    ({"laite": "KL0123456789AI", "salaisuus": SALAISUUS, "palvelin": "https://laskuposti.com"}, "laitetunnus"),
    ({"laite": LAITE, "salaisuus": "", "palvelin": "https://laskuposti.com"}, "salaisuus"),
    ({"laite": LAITE, "salaisuus": SALAISUUS, "palvelin": "http://laskuposti.com"}, "palvelin"),
])
def test_eran_tiedosto_tarkistetaan(tmp_path, d, syy):
    p = tmp_path / "a.json"
    p.write_text(json.dumps(d))
    with pytest.raises(kirj.Virhe, match=syy):
        kirj.lue_eran_tiedosto(str(p))


# ── tehdas_kirjoita: simulaatio ──────────────────────────────────────────────

def _ymparisto(tmp_path, klevra=True, laitetiedosto=False, nimio="hassos-data"):
    puu = tmp_path / "puu"
    ha = puu / "supervisor" / "homeassistant"
    if klevra:
        (ha / "custom_components" / "klevra").mkdir(parents=True)
        (ha / "custom_components" / "klevra" / "manifest.json").write_text('{"domain":"klevra"}')
    else:
        ha.mkdir(parents=True)
    if laitetiedosto:
        (ha / "klevra-laite.json").write_text("{}")
    osio = tmp_path / "data.ext4"
    subprocess.run(["mke2fs", "-q", "-F", "-t", "ext4", "-L", nimio, "-d", str(puu), str(osio), "8M"], check=True)
    kuva = tmp_path / "kuva.img"
    kuva.write_bytes(os.urandom(256 * 1024) + b"KLEVRA" * 1000)
    zp = tmp_path / "klevra-home-os_rpi5-64_1.0.0.zip"
    with zipfile.ZipFile(zp, "w") as z:
        z.write(kuva, "klevra-home-os_rpi5-64_1.0.0.img")
    era = tmp_path / "era"
    era.mkdir()
    (era / f"{LAITE}.json").write_text(json.dumps({"laite": LAITE, "salaisuus": SALAISUUS,
                                                    "palvelin": "https://laskuposti.com"}))
    kohde = tmp_path / "nvme.bin"
    kohde.write_bytes(b"\0" * (300 * 1024))
    return {"osio": osio, "kuva": kuva, "zip": zp, "era": era, "kohde": kohde,
            "sha": hashlib.sha256(kuva.read_bytes()).hexdigest()}


def _aja(y, sha=None, kuva=None, extra=()):
    return kirj.main(["--kuva", str(kuva or y["zip"]), "--sha256", sha or y["sha"], "--era", str(y["era"]),
                      "--kohde", str(y["kohde"]), "--osio", str(y["osio"]), "--testi", *extra])


def _debugfs(osio, komento):
    return subprocess.run(["debugfs", "-R", komento, str(osio)], capture_output=True, text=True).stdout


@e2fs
def test_kirjoitus_onnistuu(tmp_path, capsys):
    y = _ymparisto(tmp_path)
    assert _aja(y) == 0
    ulos = capsys.readouterr()
    assert SALAISUUS not in ulos.out + ulos.err
    assert json.loads(ulos.out)["laite"] == LAITE
    assert y["kohde"].read_bytes()[:len(y["kuva"].read_bytes())] == y["kuva"].read_bytes()
    sisalto = json.loads(_debugfs(y["osio"], "cat /supervisor/homeassistant/klevra-laite.json"))
    assert sisalto["laite"] == LAITE and sisalto["salaisuus"] == SALAISUUS and sisalto["palvelin"] == "https://laskuposti.com"
    stat = _debugfs(y["osio"], "stat /supervisor/homeassistant/klevra-laite.json")
    assert "Mode:  0600" in stat or "Mode: 0600" in stat
    assert "User:     0" in stat and "Group:     0" in stat
    assert not (y["era"] / f"{LAITE}.json").exists()
    loki = (y["era"] / "kaytetyt.log").read_text()
    assert LAITE in loki and SALAISUUS not in loki
    assert subprocess.run(["e2fsck", "-fn", str(y["osio"])], capture_output=True).returncode == 0


@e2fs
def test_raakakuva_kelpaa(tmp_path):
    y = _ymparisto(tmp_path)
    assert _aja(y, kuva=y["kuva"]) == 0


@e2fs
def test_vaara_tiiviste_ei_kirjoita_mitaan(tmp_path, capsys):
    y = _ymparisto(tmp_path)
    ennen = y["kohde"].read_bytes()
    assert _aja(y, sha="0" * 64) == 1
    assert "SHA256" in capsys.readouterr().err
    assert y["kohde"].read_bytes() == ennen
    assert (y["era"] / f"{LAITE}.json").exists()
    assert "Inode:" not in _debugfs(y["osio"], "stat /supervisor/homeassistant/klevra-laite.json")


@e2fs
def test_ei_ylikirjoita_olemassa_olevaa_laitetiedostoa(tmp_path, capsys):
    y = _ymparisto(tmp_path, laitetiedosto=True)
    assert _aja(y) == 1
    assert "jo klevra-laite.json" in capsys.readouterr().err
    assert (y["era"] / f"{LAITE}.json").exists()
    assert _debugfs(y["osio"], "cat /supervisor/homeassistant/klevra-laite.json").strip() == "{}"


@e2fs
def test_vaara_kuva_ilman_klevraa(tmp_path, capsys):
    y = _ymparisto(tmp_path, klevra=False)
    assert _aja(y) == 1
    assert "klevra-integraatiota" in capsys.readouterr().err
    assert (y["era"] / f"{LAITE}.json").exists()


@e2fs
def test_vaara_nimio(tmp_path, capsys):
    y = _ymparisto(tmp_path, nimio="muu")
    assert _aja(y) == 1
    assert "nimiö" in capsys.readouterr().err


@e2fs
def test_kuiva_ei_kirjoita(tmp_path):
    y = _ymparisto(tmp_path)
    ennen = y["kohde"].read_bytes()
    assert _aja(y, extra=("--kuiva",)) == 0
    assert y["kohde"].read_bytes() == ennen and (y["era"] / f"{LAITE}.json").exists()


def test_tyhja_era_ja_osio_vain_testissa(tmp_path, capsys):
    (tmp_path / "era").mkdir()
    k = tmp_path / "k.bin"
    k.write_bytes(b"\0")
    assert kirj.main(["--kuva", "x.zip", "--sha256", "0", "--era", str(tmp_path / "era"), "--kohde", str(k), "--testi"]) == 1
    assert "ei ole enää" in capsys.readouterr().err
    assert kirj.main(["--kuva", "x", "--sha256", "0", "--era", "e", "--osio", "o"]) == 2


# ── tehdas_onboarding: vale-HA ───────────────────────────────────────────────

class ValeHA:
    def __init__(self, omistaja=False, ohjaa=False, kaksi_ensin=False):
        self.kutsut, self.omistaja, self.ohjaa = [], omistaja, ohjaa
        self.kilpailija = kaksi_ensin
        self.salasana = None
        ha = self

        class K(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _vastaa(self, tila, data=None):
                b = json.dumps(data).encode() if data is not None else b""
                self.send_response(tila)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)

            def _runko(self):
                n = int(self.headers.get("Content-Length") or 0)
                return self.rfile.read(n).decode() if n else ""

            def do_GET(self):
                ha.kutsut.append(("GET", self.path, self.headers.get("Authorization")))
                if self.path == "/api/onboarding":
                    return self._vastaa(200, [{"step": "user", "done": ha.omistaja}, {"step": "core_config", "done": False}])
                if self.path == "/api/config":
                    return self._vastaa(200, {"version": "2026.12.2", "components": ["klevra", "hassio"]})
                if self.path == "/api/hassio/os/info":
                    return self._vastaa(200, {"result": "ok", "data": {"board": "rpi5-64", "data_disk": "/dev/nvme0n1", "version": "18.5"}})
                return self._vastaa(404)

            def do_POST(self):
                runko = self._runko()
                ha.kutsut.append(("POST", self.path, self.headers.get("Authorization")))
                if self.path == "/api/onboarding/users" and ha.ohjaa:
                    self.send_response(307)
                    self.send_header("Location", f"http://127.0.0.1:{ha.portti}/siirretty/api/onboarding/users")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return None
                if self.path.endswith("/api/onboarding/users"):
                    if ha.omistaja or ha.kilpailija:
                        return self._vastaa(403, {"message": "User step already done"})
                    d = json.loads(runko)
                    ha.salasana = d["password"]
                    ha.kayttaja = d["username"]
                    ha.omistaja = True
                    return self._vastaa(200, {"auth_code": "koodi123"})
                if self.path == "/auth/token":
                    assert "grant_type=authorization_code" in runko and "code=koodi123" in runko
                    return self._vastaa(200, {"access_token": "tok", "refresh_token": "r"})
                if self.path.startswith("/api/onboarding/"):
                    return self._vastaa(200, {})
                return self._vastaa(404)

        self.palvelin = ThreadingHTTPServer(("127.0.0.1", 0), K)
        self.portti = self.palvelin.server_address[1]
        threading.Thread(target=self.palvelin.serve_forever, daemon=True).start()

    @property
    def osoite(self):
        return f"http://127.0.0.1:{self.portti}"

    def polut(self, metodi="POST"):
        return [p for m, p, _ in self.kutsut if m == metodi]

    def lopeta(self):
        self.palvelin.shutdown()


@pytest.fixture
def vale():
    luodut = []

    def tee(**kw):
        v = ValeHA(**kw)
        luodut.append(v)
        return v

    yield tee
    for v in luodut:
        v.lopeta()


def test_onboarding_onnistuu_ja_salasana_aulaan_ennen_omistajaa(vale, capsys):
    ha = vale()
    viedyt = []

    def vienti(laite, salasana):
        assert ha.polut() == []  # 🔴 Aula ennen yhtäkään POSTia
        viedyt.append((laite, salasana))
        return "kuittaus-1"

    t = onb.aja(ha.osoite, LAITE, vienti=vienti, aikaraja=5, vali=0.1)
    assert viedyt and viedyt[0][0] == LAITE and viedyt[0][1] == ha.salasana and len(ha.salasana) >= 40
    assert ha.kayttaja == "klevra-yllapito"
    assert ha.polut() == ["/api/onboarding/users", "/auth/token", "/api/onboarding/core_config",
                          "/api/onboarding/analytics", "/api/onboarding/integration"]
    assert t["vaiheet"] == ["core_config", "analytics", "integration"]
    assert t["tarkistukset"] == {"ha_versio": "2026.12.2", "klevra_ladattu": True, "lauta": "rpi5-64",
                                 "datalevy": "/dev/nvme0n1", "os_versio": "18.5"}
    assert ha.salasana not in json.dumps(t) + capsys.readouterr().out


def test_ilman_aulaa_ei_onboardingia(vale, capsys):
    """Rajapinta sopimatta: oletusvienti heittää AulaEiKaytossa → pysähdys ennen omistajaa."""
    ha = vale()
    with pytest.raises(onb.Pysahdys) as e:
        onb.aja(ha.osoite, LAITE, aikaraja=5, vali=0.1)
    assert e.value.koodi == 4 and "Onboardingia ei tehty" in str(e.value)
    assert ha.polut() == [] and not ha.omistaja


@pytest.mark.parametrize("vienti", [lambda l, s: (_ for _ in ()).throw(OSError("verkko")), lambda l, s: None])
def test_aulan_virhe_tai_kuittauksen_puute_pysayttaa(vale, vienti):
    ha = vale()
    with pytest.raises(onb.Pysahdys) as e:
        onb.aja(ha.osoite, LAITE, vienti=vienti, aikaraja=5, vali=0.1)
    assert e.value.koodi == 4 and ha.polut() == []


def test_omistaja_jo_olemassa_ei_kosketa(vale):
    ha = vale(omistaja=True)
    kutsuttu = []
    with pytest.raises(onb.Pysahdys) as e:
        onb.aja(ha.osoite, LAITE, vienti=lambda l, s: kutsuttu.append(1) or "k", aikaraja=5, vali=0.1)
    assert e.value.koodi == 3 and not kutsuttu and ha.polut() == []


def test_joku_ehti_ensin_403(vale):
    ha = vale(kaksi_ensin=True)
    with pytest.raises(onb.Pysahdys) as e:
        onb.aja(ha.osoite, LAITE, vienti=lambda l, s: "k", aikaraja=5, vali=0.1)
    assert e.value.koodi == 5
    assert ha.polut() == ["/api/onboarding/users"]


def test_307_samaan_isantaan_seurataan_metodi_ja_runko_sailyvat(vale):
    ha = vale(ohjaa=True)
    onb.aja(ha.osoite, LAITE, vienti=lambda l, s: "k", aikaraja=5, vali=0.1)
    assert ha.polut()[:2] == ["/api/onboarding/users", "/siirretty/api/onboarding/users"]
    assert ha.kayttaja == "klevra-yllapito"


def test_307_toiseen_isantaan_ei_seurata():
    h = onb._SamaIsanta307()
    import urllib.request
    req = urllib.request.Request("http://127.0.0.1:8123/api/onboarding/users", data=b"{}", method="POST")
    assert h.redirect_request(req, None, 307, "", {}, "http://pahis.example/api/onboarding/users") is None
    assert h.redirect_request(req, None, 302, "", {}, "http://127.0.0.1/") is None
    uusi = h.redirect_request(req, None, 307, "", {}, "http://127.0.0.1/api/onboarding/users")
    assert uusi.get_method() == "POST" and uusi.data == b"{}"


def test_aikaraja():
    with pytest.raises(onb.Pysahdys) as e:
        onb.aja("http://127.0.0.1:9", LAITE, vienti=lambda l, s: "k", aikaraja=0.3, vali=0.1)
    assert e.value.koodi == 2
