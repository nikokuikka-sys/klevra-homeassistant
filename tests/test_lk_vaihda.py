"""💧 lk_vaihda (HALLINTA 90, Home 1 19.12.2026): LK Systems angoyd → Klevran haara yhdellä painalluksella.

HACSin poisto poistaa vain kansion ja HACSin oman merkinnän (config entry säilyy). Epäonnistunut lataus palauttaa varmuuskopion ja
angoydin HACS-merkinnän: koti ei jää ilman LK:ta."""
import asyncio
import importlib.util
import os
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
VANHA, HAARA = "angoyd/ha-lksystems", "R7media/klevra-lksystems"


def kirjoita(kansio, sisalto):
    os.makedirs(kansio, exist_ok=True)
    with open(os.path.join(kansio, "manifest.json"), "w") as f:
        f.write(sisalto)


def lue(kansio):
    with open(os.path.join(kansio, "manifest.json")) as f:
        return f.read()


class Repo:
    def __init__(self, nimi, kansio, asennettu=False, lataus_kaatuu=False, uninstall=True):
        self.nimi, self.kansio, self.loki, self.lataus_kaatuu = nimi, kansio, [], lataus_kaatuu
        self.data = types.SimpleNamespace(installed=asennettu, installed_version="1.1.0" if asennettu else None, last_version="1.1.0")
        if uninstall:
            self.uninstall = self._uninstall

    async def _uninstall(self):
        self.loki.append("poista")
        import shutil
        shutil.rmtree(self.kansio, ignore_errors=True)
        self.data.installed = False

    async def update_repository(self, ignore_issues=False, force=False):
        self.loki.append("paivita")

    async def async_download_repository(self):
        self.loki.append("lataa")
        if self.lataus_kaatuu:
            os.makedirs(self.kansio, exist_ok=True)   # puolikas lataus: kansio ilman manifestia
            raise RuntimeError("verkko")
        kirjoita(self.kansio, self.nimi)
        self.data.installed = True

    async def async_install_repository(self, *, ref=None, confirm_replace_built_in=False):
        await self.async_download_repository()


def koti(tmp, vanha_asennettu=True, haara_rekisteroity=False, lataus_kaatuu=False, marketplace=False, uninstall=True,
         haara_asennettu=False, vanha_lataus_kaatuu=False):
    kansio = os.path.join(tmp, "custom_components", "lksystems")
    if vanha_asennettu:
        kirjoita(kansio, VANHA)
    repot = {VANHA: Repo(VANHA, kansio, vanha_asennettu, uninstall=uninstall, lataus_kaatuu=vanha_lataus_kaatuu)}
    haara = Repo(HAARA, kansio, haara_asennettu, lataus_kaatuu=lataus_kaatuu)
    if haara_rekisteroity or haara_asennettu:
        repot[HAARA] = haara
    tila = {"kirjoitettu": 0}

    async def rekisteroi(repository_full_name, category, **_):
        repot[repository_full_name] = haara

    async def kirjoita_hacs():
        tila["kirjoitettu"] += 1

    olio = types.SimpleNamespace(repositories=types.SimpleNamespace(get_by_full_name=lambda n: repot.get(n)),
                                 async_register_repository=rekisteroi, data=types.SimpleNamespace(async_write=kirjoita_hacs),
                                 warning_acceptances={"a": 1}, system=types.SimpleNamespace(disabled=False))
    merkinta = types.SimpleNamespace(runtime_data=olio, state="ConfigEntryState.LOADED")

    async def executor(f, *a):
        return f(*a)

    h = Hm.Hallinta.__new__(Hm.Hallinta)
    h.hass = types.SimpleNamespace(
        data={} if marketplace else {"hacs": olio},
        config=types.SimpleNamespace(components=set(), path=lambda *p: os.path.join(tmp, *p)),
        config_entries=types.SimpleNamespace(async_loaded_entries=lambda d: [merkinta] if (d == "marketplace" and marketplace) else [],
                                             async_entries=lambda d: []),
        async_add_executor_job=executor)
    return h, repot, haara, kansio, tila


def aja(h):
    return asyncio.run(h.suorita("lk_vaihda", {}))


def test_toiminto_on_luettelossa():
    assert "lk_vaihda" in C.HALLINTA_TOIMINNOT


def test_vaihto_onnistuu_ja_varmuuskopio_jaa(tmp_path):
    h, repot, haara, kansio, tila = koti(str(tmp_path))
    ok, t = aja(h)
    assert ok, t
    assert t["vaihdettu"] is True and t["vaatii_uudelleenkaynnistyksen"] is True and t["repo"] == HAARA
    assert lue(kansio) == HAARA                                      # haara levyllä
    assert repots_poistettu(repot) and haara.data.installed is True
    assert lue(os.path.join(str(tmp_path), ".klevra_varmistus", t["varmistus"])) == VANHA
    assert tila["kirjoitettu"] == 1


def repots_poistettu(repot):
    return repot[VANHA].loki == ["poista"] and repot[VANHA].data.installed is False


def test_jarjestys_rekisterointi_ennen_poistoa(tmp_path):
    h, repot, haara, kansio, _ = koti(str(tmp_path))
    ok, _t = aja(h)
    assert ok and haara.loki == ["paivita", "lataa"] and repot[VANHA].loki == ["poista"]


def test_lataus_kaatuu_palauttaa_vanhan(tmp_path):
    h, repot, haara, kansio, _ = koti(str(tmp_path), lataus_kaatuu=True)
    ok, t = aja(h)
    assert not ok and t["syy"] == "lk_vaihto_palautettu" and t["virhe"] == "RuntimeError"
    assert lue(kansio) in (VANHA,)                                   # tiedostot palautettu (ja angoyd ladattu uudelleen)
    assert repots_palautettu(repots=repot) and t["hacs_merkinta_palautettu"] is True


def repots_palautettu(repots):
    return repots[VANHA].loki == ["poista", "lataa"] and repots[VANHA].data.installed is True


def test_palautus_varmuuskopiosta_vaikka_hacs_ei_lataa(tmp_path):
    h, repot, haara, kansio, _ = koti(str(tmp_path), lataus_kaatuu=True, vanha_lataus_kaatuu=True)
    ok, t = aja(h)
    assert not ok and t["syy"] == "lk_vaihto_palautettu" and t["hacs_merkinta_palautettu"] is False
    assert lue(kansio) == VANHA                                      # vain varmuuskopio voi palauttaa tämän


def test_ei_uninstallia_hylataan_ennen_muutoksia(tmp_path):
    h, repot, haara, kansio, tila = koti(str(tmp_path), marketplace=True, uninstall=False)
    ok, t = aja(h)
    assert not ok and t["syy"] == "lk_vaihto_ei_tuettu"
    assert lue(kansio) == VANHA and haara.loki == [] and not os.path.exists(os.path.join(str(tmp_path), ".klevra_varmistus"))


def test_marketplacella_sama_kulku(tmp_path):
    h, repot, haara, kansio, _ = koti(str(tmp_path), marketplace=True)
    ok, t = aja(h)
    assert ok, t
    assert lue(kansio) == HAARA


def test_selkeat_hylkaykset(tmp_path):
    h, *_ = koti(str(tmp_path / "a"), vanha_asennettu=False)
    assert aja(h)[1]["syy"] == "lk_vanha_ei_asennettu"
    h, *_ = koti(str(tmp_path / "b"), haara_asennettu=True)
    assert aja(h)[1]["syy"] == "lk_haara_jo_asennettu"
    h, *_ = koti(str(tmp_path / "c"))
    h.hass.data = {}
    assert aja(h)[1]["syy"] == "hacs_puuttuu"


def test_varmistuksia_enintaan_kolme(tmp_path):
    juuri = tmp_path / ".klevra_varmistus"
    for i in range(5):
        (juuri / f"lksystems-2026010{i}-000000").mkdir(parents=True)
    Hm.Hallinta._siivoa_varmistukset(str(juuri), 3)
    assert sorted(os.listdir(juuri)) == [f"lksystems-2026010{i}-000000" for i in (2, 3, 4)]
