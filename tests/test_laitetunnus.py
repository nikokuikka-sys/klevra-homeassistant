"""Laitteen MAC/IEEE laitehakuun (Niko 16.12.2026: Shelly BLU H&T «BTHome sensor ADFC» ei löytynyt)."""
import importlib.util
import pathlib

JUURI = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra"
spec = importlib.util.spec_from_file_location("laitetunnus", JUURI / "laitetunnus.py")
T = importlib.util.module_from_spec(spec)
spec.loader.exec_module(T)


def test_bthome_mac_yhteyksista():
    assert T.laitetunnus({("bluetooth", "7c:c6:b6:75:ad:fc")}, {("bthome", "7C:C6:B6:75:AD:FC")}) == "7C:C6:B6:75:AD:FC"


def test_mac_ennen_zigbeeta_ja_zha_ieee_tunnisteista():
    assert T.laitetunnus({("zigbee", "00:15:8d:00:07:7d:c3:f3"), ("mac", "aa:bb:cc:dd:ee:ff")}, set()) == "AA:BB:CC:DD:EE:FF"
    assert T.laitetunnus(set(), {("zha", "00:15:8d:00:07:7d:c3:f3")}) == "00:15:8D:00:07:7D:C3:F3"


def test_normalisointi_ja_tuntematon():
    assert T.normalisoi("7cc6b675adfc") == "7C:C6:B6:75:AD:FC" and T.normalisoi("7C-C6-B6-75-AD-FC") == "7C:C6:B6:75:AD:FC"
    assert T.normalisoi("3735928559-7") is None and T.normalisoi("") is None and T.normalisoi("zz:zz:zz:zz:zz:zz") is None
    assert T.laitetunnus(set(), {("zwave_js", "3735928559-7")}) is None and T.laitetunnus(None, None) is None


def test_silta_lahettaa_tunnuksen_ja_integraation():
    src = (JUURI / "__init__.py").read_text()
    assert '"laite_tunnus": laite_tunnus,' in src and '"integraatio": integraatio,' in src
    assert "laite_tunnus, integraatio, laite_nimi_oma = self._laitetunnus(eid)" in src  # 1.88.2: kolmas arvo
    assert 'getattr(merkinta, "platform", None)' in src
