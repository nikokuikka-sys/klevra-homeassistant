"""Historiahaut: `state_changes_during_period`in argumentit HA:n järjestyksessä [Niko 16.12.2026, puhaltimen käyrät suoria viivoja].

HA: (hass, start_time, end_time, entity_id, no_attributes, descending, limit, include_start_time_state). Aiempi kutsu
`(…, eid, False, None, True)` asetti descending=None ja limit=True (= LIMIT 1): vain yksi tila palautui, joten kosteus- ja lämpökäyrä olivat
alkuarvossa suoria, puhallin näytti käyneen koko jakson ja koko kaavio oli punainen. Sama virhe laite_historiassa (liikehistoria tyhjä).
Testi tarkistaa kutsujen argumenttien paikat lähdekoodista (HA ei ole testiympäristössä).
"""
import ast
import pathlib

JUURI = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra"


def _kutsut(tiedosto):
    puu = ast.parse((JUURI / tiedosto).read_text())
    ulos = []
    for n in ast.walk(puu):
        if isinstance(n, ast.Call) and any(
                isinstance(a, ast.Attribute) and a.attr == "state_changes_during_period" for a in n.args):
            ulos.append([a for a in n.args if not (isinstance(a, ast.Attribute) and a.attr == "state_changes_during_period")])
    return ulos


def test_kutsuja_loytyy():
    for t in ("puhallin.py", "laitehistoria.py", "kiuastakautuva_ha.py"):
        assert _kutsut(t), t


def test_argumentit_ha_n_jarjestyksessa():
    for t in ("puhallin.py", "laitehistoria.py", "kiuastakautuva_ha.py"):
        for args in _kutsut(t):
            # args: hass, start, end, entity_id, [no_attributes, descending, limit, include_start_time_state]
            if len(args) <= 4:
                continue
            na, desc, limit = args[4], args[5], args[6]
            assert isinstance(na, ast.Constant) and isinstance(na.value, bool), (t, "no_attributes")
            assert isinstance(desc, ast.Constant) and desc.value is False, (t, "descending pitää olla False")
            assert isinstance(limit, ast.Constant) and limit.value is None, (t, "limit pitää olla None (ei True = LIMIT 1)")


def test_puhallin_ja_laitehistoria_antavat_koko_jakson():
    for t in ("puhallin.py", "laitehistoria.py"):
        pitkat = [a for a in _kutsut(t) if len(a) > 4]
        assert pitkat, t
        for a in pitkat:
            assert len(a) == 8, (t, "kahdeksan argumenttia: hass, alku, loppu, eid + neljä asetusta")
