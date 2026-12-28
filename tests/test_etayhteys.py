"""Etäyhteyden kulku (1.28.0, hallinta 18) ilman Home Assistantia: Supervisor, Aula ja HA-tarkistus korvataan
testikappaleilla. Varmistaa järjestyksen (asetus → lisäosa → koodi → token), palautuksen ja ettei token vuoda."""
import asyncio
import importlib.util
import pathlib
import sys
import types

import pytest

POLKU = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra"
TOKEN = "eyJ" + "a" * 120


class Tila:
    check_virhe = None
    aula_status = 200
    aula_token = TOKEN
    kauppa = []          # lisäosat kaupassa (slugit)
    varastot = []
    lisaosa_tila = "not_installed"
    loki = []


def _moduuli(nimi, **attr):
    m = types.ModuleType(nimi)
    m.__dict__.update(attr)
    sys.modules[nimi] = m
    return m


class _ClientError(Exception):
    pass


class _Vastaus:
    def __init__(self):
        self.status = Tila.aula_status

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def json(self, content_type=None):
        return {"tunnel_token": Tila.aula_token, "osoite": "https://abcd1234-koti.owella.io"}


class _Istunto:
    def post(self, url, json=None, timeout=None):
        Tila.loki.append(("aula", url, json["nouto_koodi"]))
        return _Vastaus()


async def _check(hass):
    Tila.loki.append(("check",))
    return Tila.check_virhe


class _Store:
    async def addons_list(self):
        return [types.SimpleNamespace(slug=s) for s in Tila.kauppa]

    async def repositories_list(self):
        return [types.SimpleNamespace(source=v) for v in Tila.varastot]

    async def add_repository(self, opt):
        Tila.loki.append(("varasto", opt.repository))
        Tila.varastot.append(opt.repository)
        Tila.kauppa.append("a1b2c3_klevra_etayhteys")

    async def reload(self):
        Tila.loki.append(("reload",))


class _AddonManager:
    def __init__(self, hass, logger, nimi, slug):
        self.slug = slug

    async def async_get_addon_info(self):
        return types.SimpleNamespace(state=Tila.lisaosa_tila, version="1.0.0")

    async def async_install_addon(self):
        Tila.loki.append(("asenna", self.slug))
        Tila.lisaosa_tila = "not_running"

    async def async_set_addon_options(self, o):
        Tila.loki.append(("asetukset", "token" if o.get("tunnel_token") else "tyhja"))

    async def async_start_addon(self):
        Tila.loki.append(("kaynnista",))
        Tila.lisaosa_tila = "running"

    async def async_restart_addon(self):
        Tila.loki.append(("uudelleen",))

    async def async_stop_addon(self):
        Tila.loki.append(("pysayta",))
        Tila.lisaosa_tila = "not_running"


_moduuli("aiohttp", ClientTimeout=lambda total=None: None, ClientError=_ClientError)
_moduuli("homeassistant")
_moduuli("homeassistant.config", async_check_ha_config_file=_check)
_moduuli("homeassistant.helpers")
_moduuli("homeassistant.helpers.aiohttp_client", async_get_clientsession=lambda hass: _Istunto())
_moduuli("homeassistant.components")
_moduuli("homeassistant.components.hassio", AddonManager=_AddonManager)
_moduuli("homeassistant.components.hassio.handler", get_supervisor_client=lambda hass: types.SimpleNamespace(store=_Store()))
_moduuli("aiohasupervisor")
_moduuli("aiohasupervisor.models", StoreAddRepository=lambda repository: types.SimpleNamespace(repository=repository))

paketti = sys.modules.setdefault("klevra", types.ModuleType("klevra"))
paketti.__path__ = [str(POLKU)]
for nimi in ("etayhteysasetus", "etayhteys"):
    spec = importlib.util.spec_from_file_location(f"klevra.{nimi}", POLKU / f"{nimi}.py")
    m = importlib.util.module_from_spec(spec)
    sys.modules[f"klevra.{nimi}"] = m
    spec.loader.exec_module(m)
E = sys.modules["klevra.etayhteys"]


class _Hass:
    def __init__(self, hakemisto, supervisor=True):
        self.hakemisto = hakemisto
        self.config = types.SimpleNamespace(components={"hassio"} if supervisor else set(),
                                            path=lambda *p: str(hakemisto.joinpath(*p)))
        self.ajastetut = []
        self.loop = types.SimpleNamespace(call_later=lambda s, f: self.ajastetut.append(s))

    async def async_add_executor_job(self, f, *a):
        return f(*a)


@pytest.fixture(autouse=True)
def _nollaa():
    Tila.check_virhe, Tila.aula_status, Tila.aula_token = None, 200, TOKEN
    Tila.kauppa, Tila.varastot, Tila.lisaosa_tila, Tila.loki = [], [], "not_installed", []
    E.UUDELLEENKAYNNISTYS_VIIVE_S = 8


PYYNTO = {"nouto_koodi": "k" * 43, "osoite": "https://abcd1234-koti.owella.io", "sovellus": "klevra-home"}


def _aja(c):
    return asyncio.run(c)


def test_koko_kulku_jarjestyksessa_eika_token_vuoda(tmp_path):
    (tmp_path / "configuration.yaml").write_text("default_config:\n")
    h = _Hass(tmp_path)
    tulos = _aja(E.kaynnista(h, dict(PYYNTO)))
    assert tulos == {"osoite": PYYNTO["osoite"], "lisaosa": "a1b2c3_klevra_etayhteys", "http_muutettu": True,
                     "uudelleenkaynnistys": True}
    assert TOKEN not in repr(tulos) and TOKEN not in repr(Tila.loki)
    vaiheet = [x[0] for x in Tila.loki]
    assert vaiheet == ["check", "varasto", "reload", "asenna", "aula", "asetukset", "kaynnista"]
    assert Tila.loki[4][1] == "https://owella-hub-api-ps4a.onrender.com/alusta/v1/klevra-home/etayhteys/nouto"
    assert h.ajastetut == [8]  # yksi uudelleenkäynnistys, kuittauksen jälkeen
    assert "ip_ban_enabled: true" in (tmp_path / "configuration.yaml").read_text()
    assert len(list(tmp_path.glob("configuration.yaml.klevra-*.bak"))) == 1


def test_toinen_kerta_ei_muuta_asetusta_eika_kaynnista_ha_uudelleen(tmp_path):
    (tmp_path / "configuration.yaml").write_text("default_config:\n")
    _aja(E.kaynnista(_Hass(tmp_path), dict(PYYNTO)))
    Tila.loki = []
    h = _Hass(tmp_path)
    t = _aja(E.kaynnista(h, dict(PYYNTO)))
    assert t["http_muutettu"] is False and h.ajastetut == []
    assert ("check",) not in Tila.loki and ("uudelleen",) in Tila.loki  # käynnissä oleva lisäosa uudelleen uudella tokenilla


def test_tarkistus_epaonnistuu_palautetaan_eika_koodia_kayteta(tmp_path):
    alku = "default_config:\nhttp:\n  server_port: 8123\n"
    (tmp_path / "configuration.yaml").write_text(alku)
    Tila.check_virhe = "Invalid config for 'http'"
    with pytest.raises(E.EtayhteysVirhe) as e:
        _aja(E.kaynnista(_Hass(tmp_path), dict(PYYNTO)))
    assert str(e.value) == "ha_asetus_puuttuu"
    assert (tmp_path / "configuration.yaml").read_text() == alku
    assert not any(x[0] == "aula" for x in Tila.loki)


def test_ristiriita_ei_muuta_tiedostoa(tmp_path):
    alku = "http:\n  use_x_forwarded_for: false\n"
    (tmp_path / "configuration.yaml").write_text(alku)
    with pytest.raises(E.EtayhteysVirhe):
        _aja(E.kaynnista(_Hass(tmp_path), dict(PYYNTO)))
    assert (tmp_path / "configuration.yaml").read_text() == alku and not list(tmp_path.glob("*.bak"))


@pytest.mark.parametrize("muutos,syy", [
    ({"osoite": "https://evil.example.com"}, "osoite_ei_kelpaa"),
    ({"osoite": "https://abcd1234.home.owella.io"}, "osoite_ei_kelpaa"),
    ({"osoite": "https://abcd1234-koti.klevra.io.evil.com"}, "osoite_ei_kelpaa"),
    ({"osoite": "https://abcd1234-koti.klevraXio"}, "osoite_ei_kelpaa"),
    ({"osoite": "https://abcd1234-koti.toinen.io"}, "osoite_ei_kelpaa"),
    ({"nouto_koodi": "lyhyt"}, "koodi_vanhentunut"),
    ({"sovellus": "../muu"}, "sovellus_ei_kelpaa"),
])
def test_pyynto_tarkistetaan(tmp_path, muutos, syy):
    with pytest.raises(E.EtayhteysVirhe) as e:
        _aja(E.kaynnista(_Hass(tmp_path), {**PYYNTO, **muutos}))
    assert str(e.value) == syy and Tila.loki == []


def test_vanhentunut_koodi_aulassa(tmp_path):
    (tmp_path / "configuration.yaml").write_text("default_config:\n")
    Tila.aula_status = 410
    with pytest.raises(E.EtayhteysVirhe) as e:
        _aja(E.kaynnista(_Hass(tmp_path), dict(PYYNTO)))
    assert str(e.value) == "koodi_vanhentunut" and not any(x[0] == "asetukset" for x in Tila.loki)


def test_ilman_supervisoria(tmp_path):
    with pytest.raises(E.EtayhteysVirhe) as e:
        _aja(E.kaynnista(_Hass(tmp_path, supervisor=False), dict(PYYNTO)))
    assert str(e.value) == "ei_supervisoria"


def test_purku_pysayttaa_ja_tyhjentaa_tokenin(tmp_path):
    Tila.kauppa, Tila.lisaosa_tila = ["a1b2c3_klevra_etayhteys"], "running"
    t = _aja(E.pura(_Hass(tmp_path), {}))
    assert t == {"purettu": True, "lisaosa": "a1b2c3_klevra_etayhteys"}
    assert Tila.loki == [("pysayta",), ("asetukset", "tyhja")]


def test_purku_ilman_lisaosaa_on_idempotentti(tmp_path):
    assert _aja(E.pura(_Hass(tmp_path), {})) == {"purettu": True, "lisaosa": None} and Tila.loki == []


def test_tila_ei_sisalla_tokenia(tmp_path):
    (tmp_path / "configuration.yaml").write_text("default_config:\n")
    Tila.kauppa, Tila.lisaosa_tila = ["a1b2c3_klevra_etayhteys"], "running"
    t = _aja(E.tila(_Hass(tmp_path), {}))
    assert t == {"http_kunnossa": False, "http_vaihe": "vanha_malli", "lisaosa": "a1b2c3_klevra_etayhteys", "lisaosa_tila": "running",
                 "lisaosa_versio": "1.0.0", "supervisor": True}


def test_supervisorin_virhe_palautuu_syyna_ja_koodi_sailyy_ja_http_kaynnistys_silti(tmp_path):
    """1.30.2: asennus epäonnistuu → syy + teksti, noutokoodia ei käytetä, ja muutettu http-asetus otetaan käyttöön."""
    (tmp_path / "configuration.yaml").write_text("default_config:\n")

    async def kaatuu(self):
        raise RuntimeError("Supervisor build failed")
    alkup = _AddonManager.async_install_addon
    _AddonManager.async_install_addon = kaatuu
    try:
        h = _Hass(tmp_path)
        with pytest.raises(E.EtayhteysVirhe) as e:
            _aja(E.kaynnista(h, dict(PYYNTO)))
    finally:
        _AddonManager.async_install_addon = alkup
    assert str(e.value) == "lisaosa_ei_kaynnisty" and "Supervisor build failed" in e.value.tiedot["viesti"]
    assert not any(x[0] == "aula" for x in Tila.loki)
    assert h.ajastetut == [8]


def test_uusi_ha_malli_ei_kirjoita_yamlia_ja_poistaa_vanhan_lohkon(tmp_path, monkeypatch):
    """1.33.0 [Rukotie, HA 2026.12.2]: uusi malli → asetus koekäyttöön tallennukseen, YAML-lohko pois, uudelleenkäynnistys."""
    import klevra.http_tallennus as HT

    async def varmista(hass, osoite=None):
        return "odottaa"

    async def kunnossa(hass):
        return True
    monkeypatch.setattr(HT, "varmista", varmista)
    monkeypatch.setattr(HT, "kunnossa", kunnossa)
    vanha = "default_config:\n\n" + "\n".join(E.asetus._uusi_lohko()) + "\n"
    (tmp_path / "configuration.yaml").write_text(vanha)
    h = _Hass(tmp_path)
    tulos = _aja(E.kaynnista(h, dict(PYYNTO)))
    assert tulos["http_muutettu"] is True and tulos["uudelleenkaynnistys"] is True and h.ajastetut == [8]
    assert "http:" not in (tmp_path / "configuration.yaml").read_text()
    assert ("check",) not in Tila.loki  # YAML-tarkistusta ei tarvita
    assert len(list(tmp_path.glob("configuration.yaml.klevra-*.bak"))) == 1


def test_kauppa_paivitetaan_ennen_asennusta(tmp_path):
    """1.33.2 [Rukotie]: asennus rakensi Supervisorin muistissa olleen vanhan version. Kauppa päivitetään ensin."""
    (tmp_path / "configuration.yaml").write_text("default_config:\n")
    Tila.kauppa = ["a1b2c3_klevra_etayhteys"]
    Tila.varastot = ["https://github.com/nikokuikka-sys/klevra-homeassistant"]
    _aja(E.kaynnista(_Hass(tmp_path), dict(PYYNTO)))
    vaiheet = [x[0] for x in Tila.loki]
    assert "reload" in vaiheet and vaiheet.index("reload") < vaiheet.index("asenna")


def test_varasto_tunnistetaan_kummallakin_repon_nimella_ei_lisata_kahdesti(tmp_path):
    """🔁 Repon siirto R7media-organisaatioon: jo lisätty varasto (vanha tai uusi nimi, kirjainkoolla ei väliä) → vain reload, ei uutta lisäystä."""
    for varasto in ("https://github.com/nikokuikka-sys/klevra-homeassistant", "https://github.com/R7media/klevra-homeassistant/",
                    "https://github.com/r7media/Klevra-HomeAssistant"):
        (tmp_path / "configuration.yaml").write_text("default_config:\n")
        Tila.kauppa = ["a1b2c3_klevra_etayhteys"]
        Tila.varastot = [varasto]
        _aja(E.kaynnista(_Hass(tmp_path), dict(PYYNTO)))
        vaiheet = [x[0] for x in Tila.loki]
        assert "reload" in vaiheet and "varasto" not in vaiheet, varasto


def test_toinen_klevran_lisaosa_samasta_kaupasta(tmp_path):
    """🔊 Kaiutinlisäosa löytyy samasta varastosta eikä sekoitu etäyhteyteen."""
    Tila.varastot = ["https://github.com/nikokuikka-sys/klevra-homeassistant"]
    Tila.kauppa = ["a1b2c3_klevra_etayhteys", "a1b2c3_klevra_kaiuttimet"]
    h = _Hass(tmp_path)
    assert _aja(E.lisaosan_slug(h, False)) == "a1b2c3_klevra_etayhteys"
    assert _aja(E.lisaosan_slug(h, False, lisaosa="klevra_kaiuttimet")) == "a1b2c3_klevra_kaiuttimet"
    Tila.kauppa = ["a1b2c3_klevra_etayhteys"]
    assert _aja(E.lisaosan_slug(h, True, lisaosa="klevra_kaiuttimet")) is None


def test_varasto_puuttuu_lisataan_vanha_osoite_kunnes_siirto_vahvistettu(tmp_path):
    (tmp_path / "configuration.yaml").write_text("default_config:\n")
    Tila.kauppa = []
    Tila.varastot = ["https://github.com/joku/muu-repo"]
    _aja(E.kaynnista(_Hass(tmp_path), dict(PYYNTO)))
    assert ("varasto", E.VARASTO) in Tila.loki and E.VARASTO.endswith("nikokuikka-sys/klevra-homeassistant")


# ── 1.33.3: tunnelin kohde = HA:n todellinen portti [Rukotie 15.12.2026: HA portissa 80 → Cloudflare 502] ──

def _api_hass(port=None, use_ssl=None, http_port=None):
    h = types.SimpleNamespace(config=types.SimpleNamespace(api=types.SimpleNamespace(port=port, use_ssl=use_ssl)))
    if http_port is not None:
        h.http = types.SimpleNamespace(server_port=http_port)
    return h


def test_kohde_lukee_portin_ja_ssl_n():
    assert E.ha_kohde(_api_hass(80, False)) == {"portti": 80, "ssl": False}
    assert E.ha_kohde(_api_hass(8443, True)) == {"portti": 8443, "ssl": True}


def test_kohde_varalla_http_portti_ja_tuntematon_jaa_pois():
    assert E.ha_kohde(_api_hass(None, None, http_port=8123)) == {"portti": 8123}
    assert E.ha_kohde(types.SimpleNamespace()) == {}
    assert E.ha_kohde(_api_hass(0, "kylla")) == {}
    assert E.ha_kohde(_api_hass(True, None)) == {}
    assert E.ha_kohde(_api_hass(70000, None)) == {}


def test_nouto_lahettaa_portin(monkeypatch):
    lahetetty = {}

    class _V:
        status = 200
        async def json(self, content_type=None):
            return {"tunnel_token": "eyJ" + "a" * 60}
        async def __aenter__(self):
            return self
        async def __aexit__(self, *a):
            return False

    class _Istunto:
        def post(self, url, json=None, timeout=None):
            lahetetty.update(json)
            return _V()

    aio = sys.modules.get("homeassistant.helpers.aiohttp_client")
    monkeypatch.setattr(aio, "async_get_clientsession", lambda hass: _Istunto(), raising=False)
    token = asyncio.run(E.nouda_token(_api_hass(80, False), "k" * 43, "klevra-home"))
    assert token.startswith("eyJ")
    assert lahetetty == {"nouto_koodi": "k" * 43, "portti": 80, "ssl": False}


def test_klevra_io_osoite_kelpaa():
    """1.103.0: <tunnus>-koti.klevra.io hyväksytään, owella.io edelleen."""
    e = E
    assert e.OSOITE.match("https://abcd1234-koti.klevra.io")
    assert e.OSOITE.match("https://abcd1234-koti.owella.io")
    assert not e.OSOITE.match("https://abcd1234-koti.klevra.io/x")
