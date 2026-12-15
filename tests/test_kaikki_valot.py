"""1.46.0: kaikkien valojen sammutus (Niko 15.12.2026 «kaikki valot pitää pystyä sammuttamaan ja aika määrittelemään»)."""
import types

from test_silta import hallinta


def test_askel_kaikki_valot_ja_selite():
    h = hallinta.Hallinta(types.SimpleNamespace())
    a = h._askel({"laji": "kaikki_valot_pois"})
    assert a == {"service": "light.turn_off", "target": {"entity_id": "all"}, "data": {}}
    from importlib import import_module
    import pathlib, importlib.util
    polku = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra" / "automaatioselite.py"
    spec = importlib.util.spec_from_file_location("selite_kv", polku)
    S = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(S)
    assert S.toiminto(a) == "Sammuta kaikki valot"
    # Muut palvelut kulkevat yhä tavallisen portin läpi.
    try:
        h._askel({"entity_id": "all", "palvelu": "light.turn_off"})
        assert False
    except hallinta.Hylatty:
        pass
