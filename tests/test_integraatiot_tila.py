"""🔌 HALLINTA 67 (Home 1 17.12.2026, Vallox): `tila` kertoo integraation (config entryn) tilan ja HA:n virhesyyn (`reason`).

HA luo entryn ENNEN kuin sen lataus onnistuu: «Valmis» ei tarkoita, että integraatio on käynnissä. Syy tulee vain, kun entry ei ole `loaded`."""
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
Hm = sys.modules["klevra.hallinta"]


class Tila:
    def __init__(self, v): self.value = v


def entry(domain, tila, reason=None, pois=None):
    e = types.SimpleNamespace(entry_id="e_" + domain, domain=domain, title=domain.capitalize(), state=Tila(tila), disabled_by=pois)
    if reason is not None:
        e.reason = reason
    return e


def tila(merkinnat):
    h = Hm.Hallinta.__new__(Hm.Hallinta)
    h.hass = types.SimpleNamespace(config=types.SimpleNamespace(components=set(), language="fi"),
                                   config_entries=types.SimpleNamespace(async_entries=lambda *a: merkinnat, flow=types.SimpleNamespace(async_progress=lambda: [])))
    return asyncio.run(h._tila({}))


def rivi(t, domain):
    return next(x for x in t["integraatiot"] if x["domain"] == domain)


def test_tila_ja_syy_kulkevat_integraatiolistassa():
    t = tila([entry("vallox", "setup_retry", "Cannot connect to 192.168.1.5"), entry("hue", "loaded"), entry("sensibo", "setup_error", "Invalid auth")])
    v = rivi(t, "vallox")
    assert v["tila"] == "setup_retry" and v["syy"] == "Cannot connect to 192.168.1.5"
    assert rivi(t, "sensibo")["tila"] == "setup_error" and rivi(t, "sensibo")["syy"] == "Invalid auth"
    assert rivi(t, "hue")["tila"] == "loaded"


def test_ladatulla_entryllä_ei_syytä_eikä_tyhjää_syytä():
    # reason voi jäädä edelliseltä yritykseltä: loaded-entryn syytä ei näytetä
    t = tila([entry("hue", "loaded", "vanha virhe"), entry("vallox", "setup_retry", "   "), entry("zha", "not_loaded", None)])
    assert "syy" not in rivi(t, "hue")
    assert "syy" not in rivi(t, "vallox") and "syy" not in rivi(t, "zha")


def test_syy_katkaistaan_ja_vain_tekstina():
    t = tila([entry("vallox", "setup_retry", "x" * 500), entry("a", "setup_error", 123)])
    assert len(rivi(t, "vallox")["syy"]) == 200
    assert "syy" not in rivi(t, "a")                                        # ei-merkkijono ei kulje eteenpäin


def test_vanha_ha_ilman_reason_kenttaa_toimii():
    t = tila([entry("vallox", "setup_retry")])
    assert rivi(t, "vallox")["tila"] == "setup_retry" and "syy" not in rivi(t, "vallox")
