"""🩺 MA-käyttöönoton diagnostiikka (HALLINTA N, Home 1 antaa; Home 3 / Niko 20.12.2026): `musiikki_tila` kertoo, MIKÄ puuttuu.
Vain luku: flow {step_id, tyyppi, lahde}, ma {saavutettavissa, onboard_done, versio}, odottaa_syy. Ei tunnuksia, osoitteita eikä tokeneita."""
import asyncio
import json

from test_silta import _lataa
from test_musiikki_liitos import Asiakas, Hass, Merkinta, _mallit, _nollaa
import test_musiikki_liitos as T

M = None


def _m():
    global M
    _mallit()
    M = T.M
    return M


def _tila(hass, c, ma):
    m = _m()
    _nollaa()

    async def info(_h):
        return ma
    m.ma_info = info
    return asyncio.run(m.tila(hass, {}, c=c))["musiikki"]


MA_OB_EI = {"saavutettavissa": True, "onboard_done": False, "versio": "2.7"}
MA_OB_KYLLA = {"saavutettavissa": True, "onboard_done": True, "versio": "2.7"}
KAYNNISSA = dict(varasto=True, asennettu=True, tila="started")


def test_syy_puhdas_kaikki_haarat():
    m = _m()
    f = m.odottaa_syy
    assert f("valmis", MA_OB_EI, None, True, True, True) is None
    assert f("kayttoonotto", None, None, True, False, None) == "ma_onboarding"                 # ladattu integraatio kertoo
    assert f("integraatio", MA_OB_EI, None, False, None, None) == "ma_onboarding"              # MA:n /info kertoo, integraatio ei lataudu
    assert f("integraatio", MA_OB_KYLLA, None, False, None, None) == "ma_kirjautuminen"
    assert f("integraatio", {"saavutettavissa": None, "onboard_done": None}, {"step_id": "x"}, False, None, None) == "ma_kirjautuminen"
    assert f("spotify", MA_OB_KYLLA, None, True, True, False) == "spotify"
    assert f("integraatio", {"saavutettavissa": False, "onboard_done": None}, None, False, None, None) is None   # ei arvata
    assert f("asentamatta", None, None, False, None, None) is None


def test_tila_sisaltaa_kentat_ja_vanhat_sailyvat():
    hass = Hass()
    hass.config_entries.flow.kesken = [{"flow_id": "SALAINEN-ID", "step_id": "user", "context": {"source": "hassio", "token": "x"}}]
    l = _tila(hass, Asiakas(**KAYNNISSA), MA_OB_KYLLA)
    assert l["flow"] == {"step_id": "user", "tyyppi": None, "lahde": "hassio"}
    assert l["ma"] == MA_OB_KYLLA and l["odottaa_syy"] == "ma_kirjautuminen"
    assert "SALAINEN-ID" not in json.dumps(l) and "token" not in json.dumps(l)                # flow_id ja konteksti eivät vuoda
    for vanha in ("vaihe", "tyo", "virhe", "asennettu", "tila", "integraatio", "kayttoonotto", "spotify", "slug", "odottaa"):
        assert vanha in l


def test_ei_flowta_on_none_ja_valmis_ei_syyta():
    l = _tila(Hass(merkinnat=[Merkinta()]), Asiakas(**KAYNNISSA), MA_OB_KYLLA)
    assert l["flow"] is None and l["vaihe"] == "valmis" and l["odottaa_syy"] is None


def test_ma_info_haetaan_vain_kun_lisaosa_kaynnissa():
    m = _m(); _nollaa()
    kutsuttu = []

    async def info(_h):
        kutsuttu.append(1)
        return MA_OB_EI
    m.ma_info = info
    l = asyncio.run(m.tila(Hass(), {}, c=Asiakas(varasto=True, asennettu=True, tila="stopped")))["musiikki"]
    assert kutsuttu == [] and l["ma"] == {"saavutettavissa": None, "onboard_done": None, "versio": None}


def test_ma_info_rajaa_kentat_ja_ei_lokita(monkeypatch):
    """Oikea ma_info: vain kolme kenttää, tuntematon sisältö (tunnukset) ei pääse läpi; virhe → saavutettavissa False."""
    import sys
    import types
    m = _m()
    # `ma_info` on voitu korvata edellisessä testissä: lataa moduuli uudelleen
    m = _lataa("musiikki")

    class Vastaus:
        def __init__(self, status, data):
            self.status, self.data = status, data

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def json(self, content_type=None):
            return self.data

    class Istunto:
        def __init__(self, v):
            self.v = v
            self.urlit = []

        def get(self, url):
            self.urlit.append(url)
            if isinstance(self.v, Exception):
                raise self.v
            return self.v

    def asenna(istunto):
        mod = types.ModuleType("homeassistant.helpers.aiohttp_client")
        mod.async_get_clientsession = lambda hass: istunto
        monkeypatch.setitem(sys.modules, "homeassistant", types.ModuleType("homeassistant"))
        monkeypatch.setitem(sys.modules, "homeassistant.helpers", types.ModuleType("homeassistant.helpers"))
        monkeypatch.setitem(sys.modules, "homeassistant.helpers.aiohttp_client", mod)

    i = Istunto(Vastaus(200, {"onboard_done": False, "server_version": "2.7.1", "token": "SALAINEN", "base_url": "http://10.0.0.5"}))
    asenna(i)
    r = asyncio.run(m.ma_info(None))
    assert r == {"saavutettavissa": True, "onboard_done": False, "versio": "2.7.1"} and "SALAINEN" not in json.dumps(r)
    assert i.urlit == [m.MA_INFO_URL] and m.MA_INFO_URL.startswith("http://d5369777-music-assistant:")
    asenna(Istunto(Vastaus(503, {"onboard_done": False, "server_version": "x"})))
    assert asyncio.run(m.ma_info(None)) == {"saavutettavissa": True, "onboard_done": None, "versio": None}
    asenna(Istunto(OSError("ei yhteyttä")))
    assert asyncio.run(m.ma_info(None))["saavutettavissa"] is False
    asenna(Istunto(Vastaus(200, {"onboard_done": "kyllä", "server_version": True})))
    assert asyncio.run(m.ma_info(None)) == {"saavutettavissa": True, "onboard_done": None, "versio": None}   # väärä tyyppi ei mene läpi
    asenna(Istunto(Vastaus(200, ["ei", "sanakirja"])))
    assert asyncio.run(m.ma_info(None)) == {"saavutettavissa": True, "onboard_done": None, "versio": None}
