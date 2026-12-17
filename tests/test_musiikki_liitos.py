"""🎵 HALLINTA 57 (Niko 17.12.2026 klo 7.49): Music Assistant -liitos sovelluksesta. Supervisor ja Home Assistantin
config flow korvataan testiolioilla; taustatyö ajetaan loppuun ennen tarkistusta."""
import asyncio
import sys
import types

from test_silta import _lataa, const

K = _lataa("kauppa")
M = _lataa("musiikki")
URL = "https://github.com/music-assistant/home-assistant-addon"


def _mallit():
    # aiohttp.ClientTimeout tunnistettavaksi (test_etayhteys korvaa sen None-palauttavalla keruuvaiheessa).
    a = sys.modules.setdefault("aiohttp", types.ModuleType("aiohttp"))
    a.ClientTimeout = lambda total=None: ("aika", total)
    sys.modules.setdefault("aiohasupervisor", types.ModuleType("aiohasupervisor"))
    m = sys.modules.setdefault("aiohasupervisor.models", types.ModuleType("aiohasupervisor.models"))
    m.AddonBoot = types.SimpleNamespace(AUTO="auto", MANUAL="manual")
    m.AddonsOptions = lambda **kw: dict(kw)


class Asiakas:
    """Supervisor: varasto puuttuu aluksi; `post store/repositories` lisää sen (osoite `url`)."""

    def __init__(self, varasto=False, asennettu=False, tila="stopped", url=URL, asennus_virhe=None):
        self.kutsut, self.varasto, self.asennettu, self.tila, self.url = [], varasto, asennettu, tila, url
        c = self

        class Store:
            async def addon_info(self, slug):
                if not c.varasto:
                    raise RuntimeError("Addon d5369777_music_assistant does not exist")
                return {"slug": slug, "repository": "d5369777", "installed": c.asennettu}

            async def repositories_list(self):
                return [{"slug": "core", "url": "https://github.com/home-assistant/addons"}] + (
                    [{"slug": "d5369777", "url": c.url}] if c.varasto else [])

            async def reload(self):
                c.kutsut.append(("reload",))

            async def install_addon(self, slug):
                c.kutsut.append(("asenna", slug))
                if asennus_virhe:
                    raise asennus_virhe
                c.asennettu = True

            async def add_repository(self, _o):
                raise AssertionError("10 s aikaraja: ei saa käyttää")

        class Addons:
            async def addon_info(self, slug):
                return {"slug": slug, "state": c.tila}

            async def start_addon(self, slug):
                c.kutsut.append(("kaynnista", slug)); c.tila = "started"

            async def set_addon_options(self, slug, o):
                c.kutsut.append(("asetus", slug, o))

        class Client:
            async def post(self, uri, json=None, timeout=None):
                c.kutsut.append(("post", uri, json, timeout)); c.varasto = True

        self.store, self.addons, self._client = Store(), Addons(), Client()


class Merkinta:
    def __init__(self, state="loaded", onboard=True, providers=("spotify",), disabled_by=None, mass=True):
        self.state, self.disabled_by = state, disabled_by
        prov = [types.SimpleNamespace(domain=d) for d in providers]
        self.runtime_data = types.SimpleNamespace(mass=types.SimpleNamespace(
            server_info=types.SimpleNamespace(onboard_done=onboard), providers=prov)) if mass else None


class Flow:
    def __init__(self, hass, kesken=None, user_tulos=None):
        self.hass, self.kesken, self.user_tulos, self.kutsut = hass, list(kesken or []), user_tulos, []

    def async_progress_by_handler(self, handler):
        assert handler == "music_assistant"
        return list(self.kesken)

    async def async_configure(self, flow_id, data=None):
        self.kutsut.append(("configure", flow_id, data))
        if flow_id == "loyto":
            self.kesken = [f for f in self.kesken if f["flow_id"] != "loyto"]
            self.hass.merkinnat.append(Merkinta())
            return {"type": "create_entry"}
        if flow_id == "user":
            return self.user_tulos or {"type": "create_entry"}
        raise AssertionError(flow_id)

    async def async_init(self, domain, context=None):
        self.kutsut.append(("init", domain, context))
        return {"type": "form", "step_id": "on_supervisor", "flow_id": "user"}

    def async_abort(self, flow_id):
        self.kutsut.append(("abort", flow_id))


class Hass:
    def __init__(self, merkinnat=None, **flow):
        self.merkinnat = list(merkinnat or [])
        self.tehtavat = []
        self.config_entries = types.SimpleNamespace(async_entries=lambda d: list(self.merkinnat) if d == "music_assistant" else [],
                                                   flow=Flow(self, **flow))

    def async_create_background_task(self, coro, nimi):
        t = asyncio.ensure_future(coro); self.tehtavat.append((nimi, t)); return t


def _nollaa():
    M._TYO.update(vaihe=None, virhe=None, alku=None, tehtava=None)


def aja_liitos(hass, c):
    """liita → odota taustatyö → tila."""
    _mallit(); _nollaa()

    async def k():
        alku = await M.liita(hass, {}, c=c, odota_s=0.02, vali_s=0.01)
        for _n, t in hass.tehtavat:
            await t
        return alku, await M.tila(hass, {}, c=c)
    return asyncio.run(k())


def test_versio_ja_toiminnot():
    assert const.HALLINTA_VERSIO >= 57
    assert {"musiikki_liita", "musiikki_tila"} <= set(const.HALLINTA_TOIMINNOT)


def test_vaihe_puhdas():
    V = M.vaihe
    assert V(False, None, False, None, None) == "asentamatta"
    assert V(False, None, False, None, None, "asennetaan") == "asennetaan"
    assert V(True, "stopped", False, None, None) == "pysaytetty"
    assert V(True, "stopped", False, None, None, "kaynnistyy") == "kaynnistyy"
    assert V(True, "started", False, None, None) == "integraatio"
    assert V(True, "started", True, False, None) == "kayttoonotto"
    assert V(True, "started", True, True, False) == "spotify"
    assert V(True, "started", True, None, None) == "spotify"   # ei tiedossa → ei väitetä valmiiksi
    assert V(True, "started", True, True, True) == "valmis"


def test_koko_ketju_varastosta_integraatioon():
    """🔴 Varasto pitkällä aikarajalla (ei add_repository), asennus, automaattinen käynnistys, HA:n löytö vahvistetaan."""
    hass = Hass(kesken=[{"flow_id": "loyto", "step_id": "hassio_confirm", "context": {"source": "hassio"}}])
    c = Asiakas()
    alku, loppu = aja_liitos(hass, c)
    assert alku["musiikki"]["tyo"] is True                       # palaa heti, työ taustalla
    post = [k for k in c.kutsut if k[0] == "post"][0]
    assert post[1] == "store/repositories" and post[2] == {"repository": URL} and post[3] == ("aika", K.VARASTO_AIKARAJA_S) and K.VARASTO_AIKARAJA_S >= 120
    assert ("asenna", M.MA_SLUG) in c.kutsut and ("kaynnista", M.MA_SLUG) in c.kutsut
    assert ("asetus", M.MA_SLUG, {"boot": "auto"}) in c.kutsut
    assert ("configure", "loyto", {}) in hass.config_entries.flow.kutsut
    m = loppu["musiikki"]
    assert m["vaihe"] == "valmis" and m["virhe"] is None and m["tyo"] is False and m["integraatio"] is True


def test_ilman_loytoa_user_flow_sovelluksella():
    hass = Hass()
    c = Asiakas(varasto=True, asennettu=True, tila="started")
    hass.config_entries.flow.user_tulos = {"type": "show_progress", "flow_id": "user", "step_id": "start_app"}
    _alku, loppu = aja_liitos(hass, c)
    f = hass.config_entries.flow.kutsut
    assert ("init", "music_assistant", {"source": "user"}) in f and ("configure", "user", {"use_app": True}) in f
    assert ("asenna", M.MA_SLUG) not in c.kutsut and ("kaynnista", M.MA_SLUG) not in c.kutsut
    assert loppu["musiikki"]["vaihe"] == "integraatio" and loppu["musiikki"]["virhe"] is None


def test_kesken_oleva_user_flow_ei_toista():
    hass = Hass(kesken=[{"flow_id": "user", "step_id": "onboarding", "context": {"source": "user"}}])
    aja_liitos(hass, Asiakas(varasto=True, asennettu=True, tila="started"))
    assert not [k for k in hass.config_entries.flow.kutsut if k[0] == "init"]


def test_tuntematon_lomake_perutaan_ja_syy():
    hass = Hass()
    hass.config_entries.flow.user_tulos = {"type": "form", "flow_id": "user", "step_id": "manual"}
    _a, loppu = aja_liitos(hass, Asiakas(varasto=True, asennettu=True, tila="started"))
    assert ("abort", "user") in hass.config_entries.flow.kutsut
    assert loppu["musiikki"]["virhe"] == {"syy": "musiikki_integraatio_kasin", "vaihe": "manual"}


def test_asennusvirhe_nakyy_selkokielisena():
    _a, loppu = aja_liitos(Hass(), Asiakas(varasto=True, asennus_virhe=RuntimeError("Not enough free space on disk")))
    m = loppu["musiikki"]
    assert m["vaihe"] == "asentamatta" and m["virhe"] == {"syy": "musiikki_virhe", "viesti": "Not enough free space on disk"}
    assert M.selko(asyncio.TimeoutError()) == {"syy": "musiikki_aikaraja"}
    assert M.selko(RuntimeError())["viesti"] == "RuntimeError"


def test_vaara_varasto_ei_asenneta():
    """🔴 Sama slug väärästä varastosta (sha1[:8]-törmäys, #96): ei asennusta."""
    c = Asiakas(varasto=True, url="https://github.com/pahis/home-assistant-addon")
    _a, loppu = aja_liitos(Hass(), c)
    assert ("asenna", M.MA_SLUG) not in c.kutsut and loppu["musiikki"]["virhe"] == {"syy": "musiikki_varasto_ei_tasmaa"}


def test_valmis_ei_kaynnista_tyota_ja_vaiheet():
    for merkinta, odotettu in ((Merkinta(), "valmis"), (Merkinta(onboard=False), "kayttoonotto"),
                               (Merkinta(providers=("filesystem_local",)), "spotify"), (Merkinta(state="setup_retry"), "integraatio"),
                               (Merkinta(disabled_by="user"), "integraatio"), (Merkinta(mass=False), "spotify")):
        hass = Hass(merkinnat=[merkinta])
        c = Asiakas(varasto=True, asennettu=True, tila="started")
        alku, loppu = aja_liitos(hass, c)
        assert loppu["musiikki"]["vaihe"] == odotettu, (odotettu, loppu)
        if odotettu != "integraatio":
            assert hass.tehtavat == [] and alku["musiikki"]["tyo"] is False


def test_kauppa_asenna_kayttaa_pitkaa_aikarajaa():
    """Sama korjaus kaupan `sovellus_asenna`-polulle (varasto puuttuu)."""
    _mallit()
    c = Asiakas()
    t = asyncio.run(K.asenna(None, {"slug": M.MA_SLUG}, c=c))
    assert t["sovellus"]["asennettiin"] and [k for k in c.kutsut if k[0] == "post"][0][3] == ("aika", K.VARASTO_AIKARAJA_S)


def test_hallinta_muuntaa_virheen():
    import importlib
    H = _lataa("hallinta")
    h = H.Hallinta.__new__(H.Hallinta)
    h.hass = None

    async def k():
        return await h.suorita("musiikki_tila", {})
    ok, tulos = asyncio.run(k())
    assert ok is False and tulos["syy"] in ("ei_supervisoria", "virhe")
    importlib.invalidate_caches()
