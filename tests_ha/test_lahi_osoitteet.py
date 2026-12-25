"""🏠 Lähiverkon osoitteet verkon vaihduttua (KOTI B 25.12.2026): Home Assistant muistaa käynnistyshetken osoitteen, sovellus tarvitsee nykyisen."""
import pathlib
import subprocess
import sys
from types import SimpleNamespace

import pytest

from custom_components.klevra import lahi

VANHA, UUSI = "192.168.1.20", "192.168.50.31"


@pytest.fixture
def koti(hass, monkeypatch):
    """HA käynnistyi vanhalla osoitteella; verkko on nyt `nyt["verkko"]`."""
    hass.config.api = SimpleNamespace(local_ip=VANHA, port=8123, use_ssl=False)
    hass.http = SimpleNamespace(server_port=8123)
    hass.config.internal_url = None
    nyt = {"verkko": ([("lo", "127.0.0.1"), ("end0", UUSI), ("docker0", "172.30.232.1"), ("hassio", "172.30.32.1")], UUSI)}

    def lue():
        if nyt["verkko"] is None:
            raise OSError("ei saatu")
        return nyt["verkko"]

    monkeypatch.setattr(lahi, "_lue_verkko", lue)

    async def adapterit(_):
        return [{"enabled": True, "ipv4": [{"address": VANHA}]}]

    monkeypatch.setattr("homeassistant.components.network.async_get_adapters", adapterit)
    return hass, nyt


async def test_nykyinen_osoite_ilman_uudelleenkaynnistysta(koti):
    hass, _ = koti
    assert await lahi.osoitteet(hass) == [f"http://{UUSI}:8123"]      # ei vanhaa eikä sisäisiä verkkoja


async def test_kaksi_sovitinta_oletusreitti_ensin(koti):
    hass, nyt = koti
    nyt["verkko"] = ([("wlan0", "192.168.50.40"), ("end0", UUSI)], UUSI)
    assert await lahi.osoitteet(hass) == [f"http://{UUSI}:8123", "http://192.168.50.40:8123"]


async def test_kayttajan_oma_osoite_sailyy_nykyisen_jalkeen(koti):
    hass, nyt = koti
    hass.config.internal_url = "http://homeassistant.local:8123"
    nyt["verkko"] = ([("a", "10.0.0.2"), ("b", "10.0.0.3"), ("c", "10.0.0.4"), ("end0", UUSI)], UUSI)
    assert await lahi.osoitteet(hass) == [f"http://{UUSI}:8123", "http://10.0.0.2:8123", "http://homeassistant.local:8123"]


async def test_ha_tieto_varalla_jos_verkkoa_ei_saada(koti):
    hass, nyt = koti
    nyt["verkko"] = None
    assert await lahi.osoitteet(hass) == [f"http://{VANHA}:8123"]


def test_vain_yksityiset_osoitteet():
    s = [("end0", "84.20.1.2"), ("end0", "169.254.3.4"), ("end0", "10.1.1.1"), ("end0", "10.1.1.1"), ("end0", "x"), ("veth1", "10.9.9.9"), ("br-1", "172.18.0.1")]
    assert lahi.nykyiset_ipt(s, "84.20.1.2") == ["10.1.1.1"]


def test_oikea_verkko_luetaan():
    """Oma prosessi: testikehys estää verkkoyhteydet. Moduuli ladataan tiedostosta eikä polun kautta: lisäosan select.py
    peittäisi muuten Pythonin oman select-moduulin (Python 3.13). Home Assistant lataa lisäosan pakettina, joten siellä nimet eivät kohtaa."""
    koodi = (
        "import importlib.util as u; m = u.spec_from_file_location('klevra_lahi', 'custom_components/klevra/lahi.py'); "
        "lahi = u.module_from_spec(m); m.loader.exec_module(lahi); "
        "s, _ = lahi._lue_verkko(); assert '127.0.0.1' in [ip for _, ip in s], s"
    )
    subprocess.run([sys.executable, "-c", koodi], check=True, cwd=pathlib.Path(__file__).resolve().parents[1])
