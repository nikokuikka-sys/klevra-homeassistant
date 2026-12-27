"""Paketin rakenne: kuva rakentuu gitissä olevista tiedostoista, oikeudet eivät kasva huomaamatta, lisenssit ja kiinnitykset ovat kunnossa."""

import importlib.metadata
import re
import subprocess
from pathlib import Path

import yaml

JUURI = Path(__file__).parent.parent
LISAOSA = JUURI / "klevra_kaiuttimet"
CONFIG = yaml.safe_load((LISAOSA / "config.yaml").read_text())


def gitissa():
    ulos = subprocess.run(["git", "ls-files", "klevra_kaiuttimet"], cwd=JUURI, capture_output=True, text=True, check=True).stdout.split()
    return {x.removeprefix("klevra_kaiuttimet/") for x in ulos}


def test_dockerfilen_lahteet_ja_sivu_ovat_gitissa():
    tiedostot = gitissa()
    lahteet = [x for r in re.findall(r"^COPY +(.+)$", (LISAOSA / "Dockerfile").read_text(), re.M) for x in r.split()[:-1]]
    assert len(lahteet) >= 4
    ohita = (LISAOSA / ".dockerignore").read_text().split()
    for x in [*lahteet, "kaiuttimet/sivu/index.html", "kaiuttimet/__main__.py", "DOCS.md", "CHANGELOG.md", "docs/RAJAT.md", "docs/RAJAPINTA.md"]:
        assert x in tiedostot or any(t.startswith(x + "/") for t in tiedostot), f"{x} ei ole gitissä"
    assert not set(lahteet) & set(ohita)


def test_run_sh_on_ajettava():
    tila = subprocess.run(["git", "ls-files", "-s", "klevra_kaiuttimet/run.sh"], cwd=JUURI, capture_output=True, text=True, check=True).stdout
    assert tila.startswith("100755")


def test_oikeudet_eivat_kasva():
    oikeudet = {"host_dbus", "audio", "host_network"}
    vaaralliset = {"privileged", "full_access", "docker_api", "auth_api", "devices", "usb", "uart", "gpio", "host_pid", "host_ipc", "host_uts", "kernel_modules",
                   "map", "ports", "services", "discovery", "hassio_role", "apparmor", "udev", "video", "stdin", "tmpfs"}
    assert all(CONFIG[o] is True for o in oikeudet)
    assert not vaaralliset & set(CONFIG)
    assert CONFIG["hassio_api"] is False and CONFIG["homeassistant_api"] is False
    assert CONFIG["ingress"] is True and CONFIG["panel_admin"] is True and CONFIG["stage"] == "experimental"
    ohje = (LISAOSA / "DOCS.md").read_text()
    assert all(f"| `{o}` |" in ohje for o in oikeudet)


def test_versio_on_sama_kaikkialla():
    from kaiuttimet import VERSIO
    assert VERSIO == CONFIG["version"]
    assert f"## {VERSIO} " in (LISAOSA / "CHANGELOG.md").read_text()


def test_riippuvuudet_kiinnitetty_ja_lisenssi_kirjattu():
    rivit = [r for r in (LISAOSA / "requirements.txt").read_text().splitlines() if r and not r.startswith("#")]
    taulu = (LISAOSA / "KOLMANNET-OSAPUOLET.md").read_text()
    nimet = set()
    for r in rivit:
        m = re.fullmatch(r"([A-Za-z0-9_-]+)==([0-9.]+)", r)
        assert m, f"ei kiinnitetty: {r}"
        assert f"| {m[1]} | " in taulu, f"lisenssi puuttuu: {m[1]}"
        assert importlib.metadata.version(m[1]) == m[2]
        nimet.add(m[1].lower().replace("_", "-"))
    # Riippuvuuksien riippuvuudet: --no-deps asentaa vain listatut, joten puuttuva kaataisi lisäosan käynnistyksessä.
    from packaging.requirements import Requirement
    for n in nimet:
        for x in importlib.metadata.requires(n) or []:
            v = Requirement(x)
            if not v.marker or v.marker.evaluate({"extra": "", "python_version": "3.13", "python_full_version": "3.13.0"}):
                assert v.name.lower().replace("_", "-") in nimet, f"{n} tarvitsee: {v.name}"


def test_ei_salaisuuksia_eika_oikeita_osoitteita():
    sallitut = re.compile(r"^(AA:BB:CC|00:00:5E:00:53)", re.I)
    for t in subprocess.run(["git", "ls-files", "klevra_kaiuttimet", "tests_kaiuttimet"], cwd=JUURI, capture_output=True, text=True, check=True).stdout.split():
        teksti = (JUURI / t).read_text("utf-8")
        for osoite in re.findall(r"\b(?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}\b", teksti):
            assert sallitut.match(osoite), f"{t}: {osoite}"
        assert not re.search(r"\b192\.168\.\d+\.\d+|\beyJ[\w-]{20,}|ghp_\w{20,}", teksti), t


def test_virhetekstit_ovat_selkokielta():
    from kaiuttimet.virheet import VIRHEET
    for koodi, (_h, viesti, ohje) in VIRHEET.items():
        assert not re.search(r"bluez|org\.|br-|a2dp|hci|dbus|pulse|sink", f"{viesti} {ohje}", re.I), koodi
        assert "–" not in viesti and "—" not in viesti
