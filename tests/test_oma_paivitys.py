"""1.30.1: Klevran oma lisäosa etäpäivitykseen (Rukotie 15.12.2026: «Repo ei ole Klevran tarkistetussa luettelossa»).
HACS korvataan testikappaleella; varmistetaan, että oma repo kelpaa, tiedot haetaan ennen latausta ja muu repo hylätään."""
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


class Repo:
    def __init__(self):
        self.loki = []
        self.data = types.SimpleNamespace(installed_version="1.22.0", last_version="1.22.0", installed=True)

    async def update_repository(self, ignore_issues=False, force=False):
        self.loki.append(("paivita", force)); self.data.last_version = "1.30.1"

    async def async_download_repository(self, **_):
        self.loki.append(("lataa",)); self.data.installed_version = self.data.last_version


def hallinta(repo):
    hacs = types.SimpleNamespace(repositories=types.SimpleNamespace(get_by_full_name=lambda n: repo if n == C.HACS_OMA[0] else None),
                                 data=types.SimpleNamespace(async_write=lambda: asyncio.sleep(0)))
    h = Hm.Hallinta.__new__(Hm.Hallinta)
    h.hass = types.SimpleNamespace(data={"hacs": hacs}, config=types.SimpleNamespace(components={"hacs"}),
                                   config_entries=types.SimpleNamespace(async_entries=lambda d: [1] if d == "klevra" else []))
    h._hacs = lambda: hacs
    return h


def test_oma_repo_kelpaa_ja_tiedot_haetaan_ennen_latausta():
    r = Repo(); h = hallinta(r)
    ok, tulos = asyncio.run(h.suorita("hacs_lataa", {"repo": C.HACS_OMA[0]}))
    assert ok, tulos
    assert r.loki == [("paivita", True), ("lataa",)]
    assert tulos["domain"] == "klevra" and tulos["versio"] == "1.30.1" and tulos["uusin"] == "1.30.1"


def test_tuntematon_repo_hylataan_edelleen():
    ok, tulos = asyncio.run(hallinta(Repo()).suorita("hacs_lataa", {"repo": "joku/muu"}))
    assert not ok and tulos["syy"] == "repo_ei_luettelossa"


def test_oma_repo_ei_ole_selattavassa_luettelossa_mutta_nakyy_tilassa():
    assert C.HACS_OMA[0] not in C.HACS_KATALOGI
    ok, tulos = asyncio.run(hallinta(Repo()).suorita("hacs_tila", {}))
    assert ok and any(x["repo"] == C.HACS_OMA[0] and x["versio"] == "1.22.0" for x in tulos["repot"])


def _hallinta_nimella(repo, nimi):
    """HACS tuntee repon vain annetulla nimellä (esim. vanha nimi siirron jälkeen tai uusi nimi, kun HACS on päivittänyt sen)."""
    hacs = types.SimpleNamespace(repositories=types.SimpleNamespace(get_by_full_name=lambda n: repo if n == nimi else None),
                                 data=types.SimpleNamespace(async_write=lambda: asyncio.sleep(0)))
    h = Hm.Hallinta.__new__(Hm.Hallinta)
    h.hass = types.SimpleNamespace(data={"hacs": hacs}, config=types.SimpleNamespace(components={"hacs"}),
                                   config_entries=types.SimpleNamespace(async_entries=lambda d: [1] if d == "klevra" else []))
    h._hacs = lambda: hacs
    return h


def test_oma_repo_kelpaa_kummallakin_nimella_ja_loytyy_kummalla_nimella_hacs_sen_tuntee():
    """🔁 Repon siirto R7media-organisaatioon: pyyntö vanhalla TAI uudella nimellä (myös eri kirjainkoolla) löytää repon, jonka HACS tuntee
    kummalla nimellä tahansa."""
    for pyynto in ("nikokuikka-sys/klevra-homeassistant", "R7media/klevra-homeassistant", "r7media/Klevra-HomeAssistant"):
        for hacs_nimi in ("nikokuikka-sys/klevra-homeassistant", "R7media/klevra-homeassistant"):
            r = Repo()
            ok, tulos = asyncio.run(_hallinta_nimella(r, hacs_nimi).suorita("hacs_lataa", {"repo": pyynto}))
            assert ok, (pyynto, hacs_nimi, tulos)
            assert r.loki == [("paivita", True), ("lataa",)] and tulos["domain"] == "klevra"


def test_vieras_repo_samalla_repon_nimella_hylataan_edelleen():
    """🔴 Vain kaksi nimeä: sama repon nimi toisen omistajan alla ei kelpaa."""
    for nimi in ("joku/klevra-homeassistant", "R7media/muu-repo", "R7media-fake/klevra-homeassistant"):
        ok, tulos = asyncio.run(hallinta(Repo()).suorita("hacs_lataa", {"repo": nimi}))
        assert not ok
