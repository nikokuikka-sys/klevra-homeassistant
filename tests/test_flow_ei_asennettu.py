"""🧩 flow_aloita, kun integraatiota ei ole levyllä (koti 10, 19.12.2026): HA nostaa UnknownHandlerin ilman viestiä, ja
sovellus näytti «Palvelimella tapahtui virhe». Nyt syy on integraatio_ei_asennettu; muut virheet pysyvät ennallaan."""
import asyncio
import types

from test_silta import hallinta


class UnknownHandler(Exception):
    """Sama nimi kuin homeassistant.data_entry_flow.UnknownHandler."""


def _hallinta(virhe):
    async def init(domain, context=None):
        raise virhe

    flow = types.SimpleNamespace(async_init=init, async_progress=lambda: [])
    hass = types.SimpleNamespace(data={}, config_entries=types.SimpleNamespace(flow=flow))
    return hallinta.Hallinta(hass)


def test_puuttuva_integraatio_on_oma_syy():
    ok, t = asyncio.run(_hallinta(UnknownHandler()).suorita("flow_aloita", {"domain": "lksystems"}))
    assert not ok and t["syy"] == "integraatio_ei_asennettu"


def test_muu_virhe_pysyy_virheena():
    ok, t = asyncio.run(_hallinta(RuntimeError("rikki")).suorita("flow_aloita", {"domain": "lksystems"}))
    assert not ok and t["syy"] == "virhe" and "rikki" in t["viesti"]


def test_luettelon_ulkopuolinen_hylataan_ennen_ha_kutsua():
    ok, t = asyncio.run(_hallinta(UnknownHandler()).suorita("flow_aloita", {"domain": "ei_tallainen"}))
    assert not ok and t["syy"] == "integraatio_ei_luettelossa"
