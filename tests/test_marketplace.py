"""🛒 1.85.0 (HALLINTA 64, Home 1 17.12.2026): hacs_lataa ja hacs_tila HA:n sisäänrakennetulla Marketplacella.

Marketplace (HA 2026.11+) pitää hallintansa `config_entry.runtime_data`:ssa, ei `hass.data["hacs"]`:ssa. Rajapinta luettu
home-assistant/core-lähteestä (components/marketplace: base.py, repositories/base.py, websocket/repository.py)."""
import asyncio
import importlib.util
import pathlib
import sys
import types

POLKU = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra"
paketti = sys.modules.setdefault("klevra", types.ModuleType("klevra"))
paketti.__path__ = [str(POLKU)]
for nimi in ("const", "hallinta"):
    if f"klevra.{nimi}" not in sys.modules:
        spec = importlib.util.spec_from_file_location(f"klevra.{nimi}", POLKU / f"{nimi}.py")
        m = importlib.util.module_from_spec(spec); sys.modules[f"klevra.{nimi}"] = m; spec.loader.exec_module(m)
C, Hm = sys.modules["klevra.const"], sys.modules["klevra.hallinta"]
REPO = "angoyd/ha-lksystems"
PV = (POLKU / "paivitysvahti.py").read_text()


class MpRepo:
    def __init__(self, asennettu=False):
        self.loki = []
        self.data = types.SimpleNamespace(installed_version=None, last_version="1.1.0", installed=asennettu)

    async def update_repository(self, ignore_issues=False, force=False):
        self.loki.append(("paivita", ignore_issues, force))

    async def async_install_repository(self, *, ref=None, confirm_replace_built_in=False):
        self.loki.append(("asenna", ref, confirm_replace_built_in))
        self.data.installed = True; self.data.installed_version = self.data.last_version


def marketplace(repo, hyvaksytty=True, pois=False, rekisteroity=True):
    tila = {"repo": repo if rekisteroity else None}

    async def rekisteroi(repository_full_name, category, **_):
        tila["rek"] = (repository_full_name, category); tila["repo"] = repo

    return types.SimpleNamespace(
        repositories=types.SimpleNamespace(get_by_full_name=lambda n: tila["repo"] if n == REPO else None),
        async_register_repository=rekisteroi, warning_acceptances={"admin": "2026-12-17"} if hyvaksytty else {},
        system=types.SimpleNamespace(disabled=pois), tila=tila)


def hallinta(mp=None, hacs=None, ladatut=True):
    merkinta = types.SimpleNamespace(runtime_data=mp, state="ConfigEntryState.LOADED")
    h = Hm.Hallinta.__new__(Hm.Hallinta)
    h.hass = types.SimpleNamespace(
        data={"hacs": hacs} if hacs is not None else {}, config=types.SimpleNamespace(components=set()),
        config_entries=types.SimpleNamespace(
            async_loaded_entries=lambda d: [merkinta] if (d == "marketplace" and mp is not None and ladatut) else [],
            async_entries=lambda d: []))
    return h


def test_lataus_marketplacella():
    r = MpRepo(); h = hallinta(marketplace(r))
    ok, tulos = asyncio.run(h.suorita("hacs_lataa", {"repo": REPO}))
    assert ok, tulos
    assert r.loki == [("paivita", True, True), ("asenna", None, False)]      # ei korvata sisäänrakennettua integraatiota
    assert tulos["domain"] == "lksystems" and tulos["vaatii_uudelleenkaynnistyksen"] is True and tulos["versio"] == "1.1.0"


def test_rekisteroidaan_jos_marketplace_ei_tunne():
    r = MpRepo(); mp = marketplace(r, rekisteroity=False); h = hallinta(mp)
    ok, tulos = asyncio.run(h.suorita("hacs_lataa", {"repo": REPO}))
    assert ok, tulos and mp.tila["rek"] == (REPO, "integration")


def test_varoitus_hyvaksyttava_ja_pois_kaytosta():
    ok, tulos = asyncio.run(hallinta(marketplace(MpRepo(), hyvaksytty=False)).suorita("hacs_lataa", {"repo": REPO}))
    assert not ok and tulos["syy"] == "marketplace_varoitus"
    ok, tulos = asyncio.run(hallinta(marketplace(MpRepo(), pois=True)).suorita("hacs_lataa", {"repo": REPO}))
    assert not ok and tulos["syy"] == "marketplace_pois_kaytosta"


def test_ei_hacsia_eika_marketplacea():
    ok, tulos = asyncio.run(hallinta().suorita("hacs_lataa", {"repo": REPO}))
    assert not ok and tulos["syy"] == "hacs_puuttuu"
    ok, tulos = asyncio.run(hallinta(marketplace(MpRepo()), ladatut=False).suorita("hacs_lataa", {"repo": REPO}))
    assert not ok and tulos["syy"] == "hacs_puuttuu"                          # Marketplace ei ladattu


def test_vanha_hacs_voittaa():
    """hass.data["hacs"] olemassa → vanha polku (async_download_repository), Marketplacea ei kosketa."""
    vanha = types.SimpleNamespace(loki=[], data=types.SimpleNamespace(installed_version="1", last_version="1", installed=True))

    async def lataa(**_):
        vanha.loki.append("lataa")
    vanha.async_download_repository = lataa
    hacs = types.SimpleNamespace(repositories=types.SimpleNamespace(get_by_full_name=lambda n: vanha),
                                 data=types.SimpleNamespace(async_write=lambda: asyncio.sleep(0)))
    r = MpRepo(); h = hallinta(marketplace(r), hacs=hacs)
    ok, tulos = asyncio.run(h.suorita("hacs_lataa", {"repo": REPO}))
    assert ok, tulos
    assert vanha.loki == ["lataa"] and r.loki == []


def test_tila_kertoo_lahteen_ja_hyvaksynnan():
    r = MpRepo(asennettu=True); r.data.installed_version = "1.1.0"
    ok, tulos = asyncio.run(hallinta(marketplace(r, hyvaksytty=False)).suorita("hacs_tila", {}))
    assert ok and tulos["hacs"] is True and tulos["lahde"] == "marketplace" and tulos["marketplace_hyvaksytty"] is False
    assert any(x["repo"] == REPO and x["ladattu"] and x["versio"] == "1.1.0" for x in tulos["repot"])
    ok, tulos = asyncio.run(hallinta().suorita("hacs_tila", {}))
    assert ok and tulos["hacs"] is False and tulos["lahde"] is None


def test_marketplacen_paivitys_vaatii_uudelleenkaynnistyksen():
    assert 'alusta in ("hacs", "marketplace")' in (POLKU / "hallinta.py").read_text()
    assert 'if a in ("hacs", "marketplace"):' in PV


def _hyv_hallinta(mp, omistaja=True):
    h = hallinta(mp)

    async def owner():
        return types.SimpleNamespace(id="u-omistaja", name="Niko") if omistaja else None
    h.hass.auth = types.SimpleNamespace(async_get_owner=owner)
    return h


def test_varoituksen_hyvaksynta_omistajalle():
    mp = marketplace(MpRepo(), hyvaksytty=False)
    mp.warning_acceptances = {}
    mp.async_accept_warning = lambda uid: mp.warning_acceptances.__setitem__(uid, "nyt")
    ok, tulos = asyncio.run(_hyv_hallinta(mp).suorita("marketplace_hyvaksy", {"hyvaksyn": True}))
    assert ok, tulos
    assert mp.warning_acceptances == {"u-omistaja": "nyt"} and tulos["hyvaksytty"] is True and tulos["kayttaja"] == "Niko"
    ok, tulos = asyncio.run(hallinta(mp).suorita("hacs_lataa", {"repo": REPO}))     # nyt lataus sallittu
    assert ok, tulos


def test_hyvaksynta_vaatii_napin_ja_marketplacen_ja_omistajan():
    mp = marketplace(MpRepo(), hyvaksytty=False); mp.async_accept_warning = lambda uid: None
    ok, t = asyncio.run(_hyv_hallinta(mp).suorita("marketplace_hyvaksy", {}))
    assert not ok and t["syy"] == "hyvaksynta_puuttuu"
    ok, t = asyncio.run(_hyv_hallinta(mp).suorita("marketplace_hyvaksy", {"hyvaksyn": "true"}))   # vain True kelpaa
    assert not ok and t["syy"] == "hyvaksynta_puuttuu"
    h = hallinta(); h.hass.auth = None
    ok, t = asyncio.run(h.suorita("marketplace_hyvaksy", {"hyvaksyn": True}))
    assert not ok and t["syy"] == "marketplace_puuttuu"
    ok, t = asyncio.run(_hyv_hallinta(mp, omistaja=False).suorita("marketplace_hyvaksy", {"hyvaksyn": True}))
    assert not ok and t["syy"] == "omistaja_puuttuu"
    assert '"marketplace_hyvaksy",' in (POLKU / "const.py").read_text()


# 💧 HALLINTA 88: Klevran LK-haara hyväksytään, tuntematon repo ei.
HAARA = "R7media/klevra-lksystems"


def _mp_nimella(nimi, repo):
    tila = {"repo": None}

    async def rekisteroi(repository_full_name, category, **_):
        tila["rek"] = (repository_full_name, category); tila["repo"] = repo

    return types.SimpleNamespace(
        repositories=types.SimpleNamespace(get_by_full_name=lambda n: tila["repo"] if n == nimi else None),
        async_register_repository=rekisteroi, warning_acceptances={"admin": "2026-12-19"},
        system=types.SimpleNamespace(disabled=False), tila=tila)


def test_lk_haara_ladataan():
    r = MpRepo(); mp = _mp_nimella(HAARA, r)
    ok, tulos = asyncio.run(hallinta(mp).suorita("hacs_lataa", {"repo": HAARA}))
    assert ok, tulos
    assert mp.tila["rek"] == (HAARA, "integration") and tulos["domain"] == "lksystems" and tulos["ladattu"] == HAARA


def test_tuntematon_repo_hylataan_yha():
    for nimi in ("R7media/joku-muu", "evil/klevra-lksystems", "r7media/klevra-lksystems-x"):
        r = MpRepo(); mp = _mp_nimella(nimi, r)
        ok, tulos = asyncio.run(hallinta(mp).suorita("hacs_lataa", {"repo": nimi}))
        assert not ok and tulos["syy"] == "repo_ei_luettelossa" and r.loki == [], nimi


def test_tila_listaa_molemmat_lk_repot():
    ok, tulos = asyncio.run(hallinta(marketplace(MpRepo())).suorita("hacs_tila", {}))
    lk = [x["repo"] for x in tulos["repot"] if x["domain"] == "lksystems"]
    assert ok and lk == [REPO, HAARA]
