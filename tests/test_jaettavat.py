"""1.44.0: «Jaettavat laitteet» -rajaus poistettu (Niko 15.12.2026: «Ota tuo ominaisuus pois joka rajoittaa!!!!»)."""
import asyncio
import pathlib
import types

from test_silta import hallinta  # sama lataus kuin muissa testeissä (ilman Home Assistantia)

JUURI = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra"


def _h(suodatin):
    paivitykset = []
    hass = types.SimpleNamespace(
        config_entries=types.SimpleNamespace(async_update_entry=lambda e, options: paivitykset.append(options)),
        loop=types.SimpleNamespace(call_later=lambda s, f: f()),
    )
    h = hallinta.Hallinta(hass)
    h.entry = types.SimpleNamespace(options={"entiteetit": list(suodatin), "tehot": {"light.a": 9}})
    return h, paivitykset


def test_jaetut_aina_kaikki():
    h, _ = _h(["light.a"])
    assert asyncio.run(h._jaetut({})) == {"jaettavat": {"rajattu": False, "jaetut": 0, "ehdokkaat": []}}


def test_jaa_tyhjentaa_vanhan_valinnan_ja_sailyttaa_tehot():
    h, paiv = _h(["light.a"])
    r = asyncio.run(h._jaa({"entiteetit": ["switch.joulukuusi"]}))["jaettavat"]
    assert r["rajattu"] is False and paiv[-1]["entiteetit"] == [] and paiv[-1]["tehot"] == {"light.a": 9}
    h2, paiv2 = _h([])
    asyncio.run(h2._jaa({"kaikki": True}))
    assert paiv2 == []


def test_silta_ei_rajaa_eika_valikossa_ole_rajausta():
    init = (JUURI / "__init__.py").read_text()
    assert 'entiteetit=entry.options.get("entiteetit")' not in init and 'entiteetit=asetukset.get("entiteetit")' not in init
    assert init.count("entiteetit=[],") == 2
    cf = (JUURI / "config_flow.py").read_text()
    assert 'menu_options=["tehot"]' in cf
