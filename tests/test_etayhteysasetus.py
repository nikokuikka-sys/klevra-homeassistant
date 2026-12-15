"""Etäyhteyden http-asetus configuration.yaml:iin (1.28.0). Ilman Home Assistantia."""
import importlib.util
import sys
from pathlib import Path

import pytest

_p = Path(__file__).parent.parent / "custom_components/klevra/etayhteysasetus.py"
_spec = importlib.util.spec_from_file_location("etayhteysasetus", _p)
E = importlib.util.module_from_spec(_spec)
sys.modules["etayhteysasetus"] = E
_spec.loader.exec_module(E)

PERUS = """default_config:

frontend:
  themes: !include_dir_merge_named themes

automation: !include automations.yaml
"""


def _yaml(t):
    import yaml

    class L(yaml.SafeLoader):
        pass

    L.add_multi_constructor("!", lambda l, s, n: None)
    return yaml.load(t, Loader=L)


def test_ei_http_lohkoa_lisataan_loppuun_ja_muu_sailyy():
    u = E.suunnittele(PERUS)
    assert u.startswith(PERUS.rstrip("\n"))
    h = _yaml(u)["http"]
    assert h == {"use_x_forwarded_for": True, "trusted_proxies": ["172.30.33.0/24"], "ip_ban_enabled": True,
                 "login_attempts_threshold": 5}
    assert "!include automations.yaml" in u and E.MERKKI in u


def test_toinen_kerta_ei_muuta_mitaan():
    u = E.suunnittele(PERUS)
    assert E.suunnittele(u) is None and E.kunnossa(u)


def test_olemassa_oleva_lohko_taydennetaan_eika_kayttajan_arvoja_muuteta():
    t = PERUS + "http:\n  server_port: 8123\n  login_attempts_threshold: 10  # oma\n  ip_ban_enabled: false\n\nlogger:\n  default: info\n"
    u = E.suunnittele(t)
    d = _yaml(u)
    assert d["http"]["server_port"] == 8123 and d["http"]["login_attempts_threshold"] == 10
    assert d["http"]["ip_ban_enabled"] is False  # käyttäjän valinta säilyy
    assert d["http"]["use_x_forwarded_for"] is True and d["http"]["trusted_proxies"] == ["172.30.33.0/24"]
    assert d["logger"] == {"default": "info"}
    assert E.suunnittele(u) is None


def test_trusted_proxies_lohkolistaan_lisataan_rivi():
    t = "http:\n    use_x_forwarded_for: true\n    trusted_proxies:\n      - 10.0.0.5\n    ip_ban_enabled: true\n    login_attempts_threshold: 5\n"
    u = E.suunnittele(t)
    assert _yaml(u)["http"]["trusted_proxies"] == ["10.0.0.5", "172.30.33.0/24"]
    assert "      - 172.30.33.0/24" in u and E.suunnittele(u) is None


def test_trusted_proxies_rivilista_ja_yksittainen():
    u = E.suunnittele("http:\n  trusted_proxies: [10.0.0.5]\n")
    assert _yaml(u)["http"]["trusted_proxies"] == ["10.0.0.5", "172.30.33.0/24"]
    u = E.suunnittele("http:\n  trusted_proxies: 10.0.0.5\n")
    assert _yaml(u)["http"]["trusted_proxies"] == ["10.0.0.5", "172.30.33.0/24"]


def test_jo_kunnossa_palauttaa_none():
    t = "http:\n  use_x_forwarded_for: true\n  trusted_proxies: 172.30.33.0/24\n  ip_ban_enabled: true\n  login_attempts_threshold: 3\n"
    assert E.suunnittele(t) is None


@pytest.mark.parametrize("t,syy", [
    ("http: !include http.yaml\n", "http_asetus_muualla"),
    ("http: {server_port: 8123}\n", "http_asetus_muualla"),
    ("http:\n  use_x_forwarded_for: false\n", "http_ristiriita"),
    ("http:\n  trusted_proxies: !secret proxit\n", "http_asetus_muualla"),
    ("http:\n  a: 1\nhttp:\n  b: 2\n", "http_ristiriita"),
])
def test_ristiriidassa_ei_muuteta(t, syy):
    with pytest.raises(E.Ristiriita) as e:
        E.suunnittele(t)
    assert e.value.syy == syy


def test_kommentit_ja_lohkon_jalkeiset_rivit_sailyvat():
    t = "http:\n  # oma kommentti\n  server_port: 8123\n\n# ylätason kommentti\nsensor: !include sensors.yaml\n"
    u = E.suunnittele(t)
    assert "  # oma kommentti" in u and "# ylätason kommentti\nsensor: !include sensors.yaml" in u
    assert u.index("login_attempts_threshold") < u.index("# ylätason kommentti")
