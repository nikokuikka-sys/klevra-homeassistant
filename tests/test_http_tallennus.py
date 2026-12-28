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
        self.leima = getattr(self, "leima", 0) + 1
        self.pending = {**c, "error": None, "created_at": f"leima-{self.leima}"}

    async def async_promote_pending(self):
        self.loki.append(("promote",))
        self.stable, self.pending, self.active_config_type = self.pending, None, "stable"


class _Hass:
    """Sama levy (merkki) yli käynnistyksen, muisti tyhjenee."""

    def __init__(self):
        self.data = {}
        self.config = types.SimpleNamespace(external_url=None)


HASS = _Hass()


class _Varasto:
    levy: dict | None = {}

    async def async_load(self):
        return None if self.levy is None else dict(self.levy)

    async def async_save(self, d):
        type(self).levy = dict(d)


@pytest.fixture(autouse=True)
def _tyhja_levy(monkeypatch):
    _Varasto.levy = {}
    HASS.data.clear()
    monkeypatch.setattr(H, "_merkkivarasto", lambda hass: _Varasto())
    monkeypatch.setattr(H, "aloita_vahvistus", lambda hass: HASS.data.setdefault("vahti", True))


def _vahvista(toimii=True):
    async def koe(_h, _m):
        return toimii

    async def odota(_s):
        raise TimeoutError
    try:
        return _aja(H.vahvista_kun_toimii(HASS, toimii=koe, odota=odota))
    except TimeoutError:
        return "odottaa"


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
    assert _aja(H.varmista(HASS)) is None and _aja(H.kunnossa(HASS)) is None and _vahvista() is False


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
    assert _aja(H.varmista(HASS)) == "odottaa"
    assert k.loki[0][0] == "pending" and k.loki[0][1]["use_x_forwarded_for"] is True
    assert _aja(H.kunnossa(HASS)) is False                 # ei vielä käytössä ennen uudelleenkäynnistystä
    assert _vahvista() is False                 # ei vahvisteta ennen kuin se on käytössä
    k.active_config_type = "pending"                       # HA käynnistyi koekäytöllä
    HASS.data.clear()
    assert _aja(H.kunnossa(HASS)) is True
    assert _vahvista(toimii=False) == "odottaa" and k.pending is not None   # yhteys ei toimi: ei vahvisteta
    assert _vahvista() is True and k.loki[-1] == ("promote",)
    assert H.riittaa(k.stable) and k.pending is None
    assert _aja(H.varmista(HASS)) == "ok"                  # toinen kerta: ei mitään


def test_kayttajan_omaa_koekayttoa_ei_vahvisteta(monkeypatch):
    oma = {**STABLE, "server_port": 8124, "error": None}
    k = _Kauppa(STABLE, pending=oma, aktiivinen="pending")
    _kayta(monkeypatch, k)
    assert _vahvista() is False and ("promote",) not in k.loki
    sekoitus = {**H.tavoite(STABLE), "server_port": 8124, "error": None}
    k2 = _Kauppa(STABLE, pending=sekoitus, aktiivinen="pending")
    _kayta(monkeypatch, k2)
    assert _vahvista() is False


def test_rukotien_tilanne_epaonnistunut_koekaytto_yritetaan_uudelleen(monkeypatch):
    """YAML siirtyi koekäyttöön, jäi vahvistamatta, HA palautti: pending virheellä, stable ilman välityspalvelinta."""
    epaonnistunut = {**H.tavoite(STABLE), "error": "not_promoted"}
    k = _Kauppa(STABLE, pending=epaonnistunut, aktiivinen="stable")
    _kayta(monkeypatch, k)
    assert _vahvista() is False                 # virheellistä ei vahvisteta
    assert _aja(H.varmista(HASS)) == "odottaa" and k.loki[0][0] == "pending"


def test_jo_kaytossa_oleva_sama_asetus_vahvistetaan_vasta_kun_yhteys_toimii(monkeypatch):
    k = _Kauppa(STABLE, pending={**H.tavoite(STABLE), "error": None, "created_at": "vanha"}, aktiivinen="pending")
    _kayta(monkeypatch, k)
    assert _vahvista() is False and k.loki == []            # ei Klevran merkkiä: ei kosketa
    assert _aja(H.varmista(HASS)) == "ok" and k.loki == [] and HASS.data.get("vahti") is True
    assert _vahvista() is True and k.loki == [("promote",)]


def test_merkiton_on_ehdokas_vain_kun_merkkia_ei_ole_koskaan_ollut(monkeypatch):
    k = _Kauppa(STABLE, pending={**H.tavoite(STABLE), "error": None, "created_at": "vanha"}, aktiivinen="pending")
    _kayta(monkeypatch, k)
    _Varasto.levy = None
    m = _aja(H._koekayton_merkki(HASS, k))
    assert m["merkiton"] is True and m["osoite"] is None and m["kaytot"] == ["etayhteys"]
    assert _aja(H._toimii(HASS, m)) is False                # osoite puuttuu
    k.pending["server_port"] = 8124
    assert _aja(H._koekayton_merkki(HASS, k)) is None


def test_tila_kertoo_saman_kuin_vahvistus(monkeypatch):
    """Vanhan lisäosan merkitön koekäyttö: vahti vahvistaa sen, joten tila ei saa sanoa sitä toisen tekemäksi. Ja toisin päin."""
    k = _Kauppa(STABLE, pending={**H.tavoite(STABLE), "error": None, "created_at": "vanha"}, aktiivinen="pending")
    _kayta(monkeypatch, k)

    def vaihe(kaytto=H.ETAYHTEYS):
        return _aja(H.asetuksen_tila(HASS, kaytto))["http_vaihe"]
    _Varasto.levy = None
    assert _aja(H._koekayton_merkki(HASS, k)) is not None and vaihe() == "odottaa_vahvistusta"
    _Varasto.levy = {}                                      # merkki on joskus ollut: muutos on käyttäjän oma
    assert _aja(H._koekayton_merkki(HASS, k)) is None and vaihe() == "muu_muutos_odottaa"
    _Varasto.levy = {"luotu": "vanha", "kaytot": [H.PORTTI]}
    assert vaihe() == "muu_muutos_odottaa"                   # oma, mutta toiseen käyttöön
    _Varasto.levy = {"luotu": "vanha", "kaytot": [H.ETAYHTEYS]}
    assert vaihe() == "odottaa_vahvistusta"
    k.active_config_type = "stable"
    assert vaihe() == "odottaa_kaynnistysta"
    _Varasto.levy = None
    k.active_config_type, k.pending["server_port"] = "pending", 8124
    assert vaihe() == "muu_muutos_odottaa"


def test_uudet_http_testit_ajetaan_uudella_home_assistantilla():
    """Vanha HA ohittaa ne: CI:ssä on oltava ajo, joka kaatuu, jos uutta mallia ei ole."""
    juuri = POLKU.parents[1]
    ci = (juuri / ".github/workflows/testit.yml").read_text(encoding="utf-8")
    assert "homeassistant==2026.12." in ci and "pytest tests_ha/test_http_vahvistus_ha.py -p tests_ha.ha_uusi" in ci
    assert "from homeassistant.components.http.config import HTTPConfigStore" in (juuri / "tests_ha/ha_uusi.py").read_text(encoding="utf-8")


def test_oma_yaml_lohko_poistetaan_vain_muuttamattomana():
    teksti = "default_config:\n\n" + "\n".join(Y._uusi_lohko()) + "\n\nautomation: !include automations.yaml\n"
    uusi = Y.poista_oma(teksti)
    assert "http:" not in uusi and "default_config:" in uusi and "automation: !include automations.yaml" in uusi
    muokattu = teksti.replace("  login_attempts_threshold: 5", "  login_attempts_threshold: 5\n  cors_allowed_origins: x")
    assert Y.poista_oma(muokattu) is None
    assert Y.poista_oma("http:\n  use_x_forwarded_for: true\n") is None


def test_vahti_kaynnistyy_heti_eika_odota_kaynnistyksen_loppua():
    """Hidas koti voi käynnistyä yli viisi minuuttia: homeassistant_started tulisi HA:n palautuksen jälkeen."""
    lahde = (POLKU / "__init__.py").read_text(encoding="utf-8")
    assert lahde.count("http_tallennus.aloita_vahvistus(hass)") == 1 and "_vahvista_http" not in lahde


def test_epaonnistunut_kaytto_perii_vain_oman_kayttamattoman_muutoksen(monkeypatch):
    k = _Kauppa(STABLE)
    _kayta(monkeypatch, k)

    async def aseta(c):
        k.pending = {**c, "created_at": "l", "error": None} if c else None
    k.async_set_pending = aseta
    _aja(H.varmista(HASS))
    assert _aja(H.peru_oma(HASS)) is True and k.pending is None
    k.pending = {**STABLE, "server_port": 8124, "created_at": "oma"}
    assert _aja(H.peru_oma(HASS)) is True and k.pending is not None
    monkeypatch.setattr(H, "_kauppa_hakija", lambda: None)
    assert _aja(H.peru_oma(HASS)) is False                  # vanha HA: YAML-muutos tarvitsee uudelleenkäynnistyksen
