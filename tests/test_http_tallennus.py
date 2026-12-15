"""1.33.0: etäyhteyden http-asetus Home Assistantin uudessa mallissa (HA 2026.12: stable/pending, 5 min palautus).
Mitattu Rukotiessa: YAML-lohko siirtyi koekäyttöön, kukaan ei vahvistanut, HA palautti vanhan → tunneli «Ei yhteyttä»."""
import asyncio
import importlib.util
import pathlib
import sys
import types

import pytest

POLKU = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra"
paketti = sys.modules.setdefault("klevra", types.ModuleType("klevra"))
paketti.__path__ = [str(POLKU)]
for nimi in ("http_tallennus", "etayhteysasetus"):
    spec = importlib.util.spec_from_file_location(f"klevra.{nimi}", POLKU / f"{nimi}.py")
    m = importlib.util.module_from_spec(spec)
    sys.modules[f"klevra.{nimi}"] = m
    spec.loader.exec_module(m)
H = sys.modules["klevra.http_tallennus"]
Y = sys.modules["klevra.etayhteysasetus"]

STABLE = {"server_port": 8123, "cors_allowed_origins": ["https://cast.home-assistant.io"], "ip_ban_enabled": True,
          "login_attempts_threshold": -1, "ssl_profile": "modern", "use_x_frame_options": True,
          "ssl_peer_certificate_remote": False, "created_at": "2026-12-01T00:00:00", "error": None, "error_message": None}


class _Kauppa:
    def __init__(self, stable, pending=None, aktiivinen="stable"):
        self.stable, self.pending, self.active_config_type = dict(stable), pending, aktiivinen
        self.loki = []

    async def async_set_pending(self, c):
        self.loki.append(("pending", H.ilman_meta(c)))
        self.pending = {**c, "error": None}

    async def async_promote_pending(self):
        self.loki.append(("promote",))
        self.stable, self.pending, self.active_config_type = self.pending, None, "stable"


def _kayta(monkeypatch, kauppa):
    async def hae(hass):
        return kauppa
    monkeypatch.setattr(H, "_kauppa_hakija", lambda: hae)
    # HTTP_STORAGE_SCHEMA: testissä läpäisevä (oikea HA validoi)
    m = types.ModuleType("homeassistant.components.http.config")
    m.HTTP_STORAGE_SCHEMA = lambda c: dict(c)
    for n in ("homeassistant", "homeassistant.components", "homeassistant.components.http"):
        sys.modules.setdefault(n, types.ModuleType(n))
    monkeypatch.setitem(sys.modules, "homeassistant.components.http.config", m)


def _aja(c):
    return asyncio.run(c)


def test_vanha_ha_ilman_uutta_mallia_kayttaa_yamlia(monkeypatch):
    monkeypatch.setattr(H, "_kauppa_hakija", lambda: None)
    assert _aja(H.varmista(None)) is None and _aja(H.kunnossa(None)) is None and _aja(H.vahvista(None)) is False


def test_tavoite_lisaa_vain_etayhteyden_kentat():
    t = H.tavoite(STABLE)
    assert t["use_x_forwarded_for"] is True and t["trusted_proxies"] == ["172.30.33.0/24"]
    assert t["login_attempts_threshold"] == 5 and t["server_port"] == 8123 and t["cors_allowed_origins"] == STABLE["cors_allowed_origins"]
    assert "created_at" not in t
    oma = H.tavoite({**STABLE, "trusted_proxies": ["10.0.0.0/8"], "login_attempts_threshold": 3})
    assert oma["trusted_proxies"] == ["10.0.0.0/8", "172.30.33.0/24"] and oma["login_attempts_threshold"] == 3
    assert H.tavoite({**STABLE, "trusted_proxies": ["172.30.0.0/16"]})["trusted_proxies"] == ["172.30.0.0/16"]
    with pytest.raises(H.Ristiriita):
        H.tavoite({**STABLE, "use_x_forwarded_for": False, "trusted_proxies": ["10.0.0.1"]})


def test_koekayttoon_ja_vahvistus_kaynnistyksen_jalkeen(monkeypatch):
    k = _Kauppa(STABLE)
    _kayta(monkeypatch, k)
    assert _aja(H.varmista(None)) == "odottaa"
    assert k.loki[0][0] == "pending" and k.loki[0][1]["use_x_forwarded_for"] is True
    assert _aja(H.kunnossa(None)) is False                 # ei vielä käytössä ennen uudelleenkäynnistystä
    assert _aja(H.vahvista(None)) is False                 # ei vahvisteta ennen kuin se on käytössä
    k.active_config_type = "pending"                       # HA käynnistyi koekäytöllä
    assert _aja(H.kunnossa(None)) is True
    assert _aja(H.vahvista(None)) is True and k.loki[-1] == ("promote",)
    assert H.riittaa(k.stable) and k.pending is None
    assert _aja(H.varmista(None)) == "ok"                  # toinen kerta: ei mitään


def test_kayttajan_omaa_koekayttoa_ei_vahvisteta(monkeypatch):
    oma = {**STABLE, "server_port": 8124, "error": None}
    k = _Kauppa(STABLE, pending=oma, aktiivinen="pending")
    _kayta(monkeypatch, k)
    assert _aja(H.vahvista(None)) is False and ("promote",) not in k.loki
    sekoitus = {**H.tavoite(STABLE), "server_port": 8124, "error": None}
    k2 = _Kauppa(STABLE, pending=sekoitus, aktiivinen="pending")
    _kayta(monkeypatch, k2)
    assert _aja(H.vahvista(None)) is False


def test_rukotien_tilanne_epaonnistunut_koekaytto_yritetaan_uudelleen(monkeypatch):
    """YAML siirtyi koekäyttöön, jäi vahvistamatta, HA palautti: pending virheellä, stable ilman välityspalvelinta."""
    epaonnistunut = {**H.tavoite(STABLE), "error": "not_promoted"}
    k = _Kauppa(STABLE, pending=epaonnistunut, aktiivinen="stable")
    _kayta(monkeypatch, k)
    assert _aja(H.vahvista(None)) is False                 # virheellistä ei vahvisteta
    assert _aja(H.varmista(None)) == "odottaa" and k.loki[0][0] == "pending"


def test_jo_kaytossa_oleva_klevran_koekaytto_vahvistetaan_varmistuksessa(monkeypatch):
    k = _Kauppa(STABLE, pending={**H.tavoite(STABLE), "error": None}, aktiivinen="pending")
    _kayta(monkeypatch, k)
    assert _aja(H.varmista(None)) == "ok" and k.loki == [("promote",)]


def test_oma_yaml_lohko_poistetaan_vain_muuttamattomana():
    teksti = "default_config:\n\n" + "\n".join(Y._uusi_lohko()) + "\n\nautomation: !include automations.yaml\n"
    uusi = Y.poista_oma(teksti)
    assert "http:" not in uusi and "default_config:" in uusi and "automation: !include automations.yaml" in uusi
    muokattu = teksti.replace("  login_attempts_threshold: 5", "  login_attempts_threshold: 5\n  cors_allowed_origins: x")
    assert Y.poista_oma(muokattu) is None
    assert Y.poista_oma("http:\n  use_x_forwarded_for: true\n") is None
