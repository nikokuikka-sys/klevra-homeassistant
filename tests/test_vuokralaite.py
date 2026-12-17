"""🏷️ Vuokralaitteen tunnistus haltuunotolle (1.84.0): kirjautumaton GET /api/klevra/laite.

Vastaus kertoo vain, onko laite tarkoitettu lunastettavaksi QR-koodilla ja onko se jo lunastettu. Ei laitetunnusta, ei
salaisuutta. __init__.py:n kytkentä tarkistetaan lähteestä, koska paketin __init__ vaatii Home Assistantin.
"""
import json
import pathlib
import types

from test_silta import _lataa

v = _lataa("vuokralaite")
liitos = _lataa("liitos")
const = _lataa("const")
JUURI = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra"
INIT = (JUURI / "__init__.py").read_text()
LAHDE = (JUURI / "vuokralaite.py").read_text()


def _tiedot(tmp_path, d):
    p = tmp_path / "klevra-laite.json"
    p.write_text(json.dumps(d))
    return liitos.lue_laitetiedot(tiedostot=[str(p)], ymparisto={})


def test_lunastettava_kun_laitetiedosto_on(tmp_path):
    t = v.tila(_tiedot(tmp_path, {"laite": "KL123", "salaisuus": "s" * 40, "palvelin": "https://laskuposti.com"}), False)
    assert t == {"ok": True, "klevra_laite": True, "lunastettava": True, "lunastettu": False}


def test_ei_lunastettava_ilman_tiedostoa_tai_osittaisella(tmp_path):
    assert v.tila(None, False)["lunastettava"] is False
    assert v.tila(_tiedot(tmp_path, {"laite": "KL123"}), False)["lunastettava"] is False


def test_vastauksessa_ei_tunnistetta_eika_salaisuutta(tmp_path):
    tiedot = _tiedot(tmp_path, {"laite": "KL987654", "salaisuus": "huippusalainen" * 3, "palvelin": "https://laskuposti.com"})
    teksti = json.dumps(v.tila(tiedot, True))
    assert "KL987654" not in teksti and "huippusalainen" not in teksti and "laskuposti" not in teksti
    assert set(v.tila(tiedot, True)) == {"ok", "klevra_laite", "lunastettava", "lunastettu"}


def test_lunastettu_vain_kun_entryssa_on_tunnus():
    def hass(*datat):
        return types.SimpleNamespace(config_entries=types.SimpleNamespace(
            async_entries=lambda d: [types.SimpleNamespace(data=x) for x in datat] if d == "klevra" else []))
    assert v.liitetty(hass({"tunnus": "klv_x"}), "klevra") is True
    assert v.liitetty(hass({}, {"tunnus": ""}), "klevra") is False
    assert v.liitetty(hass(), "klevra") is False


def test_nakyma_kirjautumaton_luku_executorissa_ja_kerran():
    assert 'url = POLKU' in LAHDE and 'POLKU = "/api/klevra/laite"' in LAHDE
    assert "requires_auth = False" in LAHDE
    assert "async_add_executor_job(lue_laitetiedot)" in LAHDE
    assert "if hass.data.get(NAKYMA_AVAIN):" in LAHDE


def test_rekisteroidaan_ennen_yaml_tarkistusta():
    i = INIT.index("rekisteroi_vuokralaite(hass, DOMAIN)")
    assert i < INIT.index("    if DOMAIN not in config:\n        return True")


def test_versio_ja_http_riippuvuus():
    m = json.loads((JUURI / "manifest.json").read_text())
    assert m["version"] == const.LISAOSA_VERSIO and tuple(map(int, const.LISAOSA_VERSIO.split("."))) >= (1, 84, 0) and const.HALLINTA_VERSIO >= 63
    assert "http" in m["dependencies"]
