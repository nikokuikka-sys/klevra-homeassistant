"""🏠 Alalaite perii emolaitteen alueen vain kun omaa ei ole (Niko 21.12.2026, Shelly 2PM Gen3 Output 0/1)."""
import types

from test_silta import _lataa

lt = _lataa("laitetunnus")
INIT = (__import__("pathlib").Path(__file__).resolve().parents[1] / "custom_components" / "klevra" / "__init__.py").read_text()


def L(id, area=None, via=None):
    return types.SimpleNamespace(id=id, area_id=area, via_device_id=via)


REK = {"emo": L("emo", "mh1"), "tyhja": L("tyhja"), "lapsi": L("lapsi", None, "emo")}


def test_oma_alue_voittaa_aina():
    assert lt.laitteen_alue_id(L("a", "oma", "emo"), REK.get) == "oma"


def test_alalaite_perii_emon_alueen_kun_oma_puuttuu():
    assert lt.laitteen_alue_id(L("a", None, "emo"), REK.get) == "mh1"


def test_ei_aluetta_kun_ei_emoa_tai_emolla_ei_ole():
    assert lt.laitteen_alue_id(L("a"), REK.get) is None
    assert lt.laitteen_alue_id(L("a", None, "tyhja"), REK.get) is None
    assert lt.laitteen_alue_id(L("a", None, "puuttuu"), REK.get) is None
    assert lt.laitteen_alue_id(None, REK.get) is None


def test_ei_kulje_kahta_tasoa_eika_silmukoi():
    assert lt.laitteen_alue_id(L("a", None, "lapsi"), REK.get) is None
    assert lt.laitteen_alue_id(L("x", None, "x"), REK.get) is None


def test_rekisteri_kayttaa_varaperiytysta():
    assert "alue_id = laitteen_alue_id(laite, dr.async_get)" in INIT
    assert "alue_id = laite.area_id if laite else None" not in INIT
