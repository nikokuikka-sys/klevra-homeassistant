"""HACS-tila: ladatun integraation versio, kun HACS ei tunne asennettua versiota (haarasta/commitista asennettu): luetaan levyn manifest.json."""
import asyncio
import json
import types

from test_silta import const, hallinta


def _hallinta(tmp_path, installed_version, manifestin_versio=None, ladattu=True):
    h = object.__new__(hallinta.Hallinta)
    data = types.SimpleNamespace(installed=ladattu, installed_version=installed_version, last_version="1.2.3")
    repo = types.SimpleNamespace(data=data)
    kansio = tmp_path / "custom_components" / "lksystems"
    kansio.mkdir(parents=True)
    if manifestin_versio is not None:
        (kansio / "manifest.json").write_text(json.dumps({"domain": "lksystems", "version": manifestin_versio}))

    async def suorita(f, *a):
        return f(*a)
    h.hass = types.SimpleNamespace(
        config=types.SimpleNamespace(components={"lksystems"}, path=lambda *p: str(tmp_path.joinpath(*p))),
        config_entries=types.SimpleNamespace(async_entries=lambda d=None: []),
        async_add_executor_job=suorita)
    h._hacs_lahde = lambda: ("hacs", object())
    h._hacs_repo = lambda hacs, nimi: repo
    return h


def _lk(tulos):
    return next(r for r in tulos["repot"] if r["domain"] == "lksystems")


def test_versio_manifestista_kun_hacs_ei_tunne(tmp_path):
    h = _hallinta(tmp_path, None, "0.9.4")
    assert _lk(asyncio.run(h._hacs_tila({})))["versio"] == "0.9.4"


def test_hacsin_oma_versio_ensin(tmp_path):
    h = _hallinta(tmp_path, "1.0.0", "0.9.4")
    assert _lk(asyncio.run(h._hacs_tila({})))["versio"] == "1.0.0"


def test_ei_ladattu_ei_versiota_levylta(tmp_path):
    h = _hallinta(tmp_path, None, "0.9.4", ladattu=False)
    assert _lk(asyncio.run(h._hacs_tila({})))["versio"] is None


def test_manifestin_puute_tai_rikkinainen_ei_kaada(tmp_path):
    h = _hallinta(tmp_path, None, None)
    assert _lk(asyncio.run(h._hacs_tila({})))["versio"] is None
    (tmp_path / "custom_components" / "lksystems" / "manifest.json").write_text("{rikki")
    assert _lk(asyncio.run(h._hacs_tila({})))["versio"] is None
