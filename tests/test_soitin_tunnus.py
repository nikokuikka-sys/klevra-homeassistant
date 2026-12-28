"""🔊 Ohjauspaneelin soittimen tunnus (Niko 28.12.2026): sama tiiviste kuin paneelin sovelluksessa (laskuhelposti test/tabletti-soitin.mjs)."""
from test_silta import _lataa

lt = _lataa("laitetunnus")
A, B = "A" * 43, "b-_" + "C" * 40


def test_sama_tiiviste_kuin_paneelissa():
    assert lt.soitin_tunnus(["pl0123", A, "aa:bb:cc:dd:ee:ff"]) == "08678901e2da5366a8b9080daaea7dd4"
    assert lt.soitin_tunnus([A, A]) == lt.soitin_tunnus([A]) != lt.soitin_tunnus([B])


def test_ei_arvata():
    for x in ([], None, ["pl0123"], [A, B], [A + "A"], [A[:-1]], [A + "\n"], [None, 5], ["=" * 43]):
        assert lt.soitin_tunnus(x) is None, x
