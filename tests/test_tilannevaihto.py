from types import SimpleNamespace as N

from test_silta import _lataa

T = _lataa("tilannevaihto")

LAJIT = ("light", "switch", "fan")
A, B = "light.a", "light.b"


def s(tila, **a):
    return N(state=tila, attributes=a)


def test_tavoitteet():
    t = T.tavoitteet([("light", "turn_on", {"entity_id": A, "brightness_pct": 20}), ("switch", "turn_off", {"entity_id": "switch.x"}), ("media_player", "turn_on", {"entity_id": "media_player.y"})], LAJIT)
    assert t == {A: {"tila": "on", "kirkkaus": 51, "vari": None, "varma": True}, "switch.x": {"tila": "off", "kirkkaus": None, "vari": None, "varma": True}}
    t = T.tavoitteet([("turn_on", A), ("toggle", B), ("turn_on", "switch.x")], LAJIT)
    assert list(t) == [A, "switch.x"] and not t[A]["varma"] and t["switch.x"]["varma"]
    assert T.tavoitteet([("turn_on", A)], LAJIT, {A: s("on", brightness=90)})[A] == {"tila": "on", "kirkkaus": 90, "vari": None, "varma": True}
    def vari(**a):
        t = T.tavoitteet([("turn_on", A)], LAJIT, {A: s("on", brightness=200, **a)})[A]
        return t["vari"], t["varma"]
    assert vari(color_mode="color_temp", color_temp_kelvin=2200, hs_color=[30, 60]) == (["color_temp_kelvin", 2200], True) and vari(rgb_color=[255, 0, 0]) == (["rgb_color", [255, 0, 0]], True)
    assert vari(color_mode="hs") == (None, False) and vari(color_temp=400) == (None, False) and vari(color_mode="brightness") == (None, True)
    assert T.tavoitteet([("turn_on", A), ("turn_off", A)], LAJIT)[A]["tila"] == "off"


def test_voimassa_ilman_muistia_vaatii_kirkkauden_ja_varin():
    t = T.tavoitteet([("light", "turn_on", {"entity_id": A, "brightness_pct": 20}), ("light", "turn_on", {"entity_id": B, "color_temp_kelvin": 2700})], LAJIT)
    def v(a, b, m=None, heti=False):
        return T.voimassa(t, {A: a, B: b}.get, m, heti)
    assert v(s("on", brightness=55), s("on", color_temp_kelvin=2710))
    assert not v(s("on", brightness=255), s("on", color_temp_kelvin=2710)) and not v(s("on", brightness=51), s("on", color_temp_kelvin=4000)) and not v(s("on", brightness=51), s("on"))
    assert v(s("on", brightness=255), s("on"), {}) and not v(s("off"), s("on"), {}) and v(s("off"), s("on"), {"vaiti": [A]}) and v(s("off"), s("off"), {}, True)
    assert v(s("unavailable"), s("on", color_temp_kelvin=2700)) and not v(s("unavailable"), None) and not v(None, None, {})


def test_eroaa_ja_oma_tila():
    k = {"tila": "on", "kirkkaus": 100, "vari": ["color_temp_kelvin", 2700]}
    assert not T.eroaa(k, {**k, "kirkkaus": 108}) and T.eroaa(k, {**k, "kirkkaus": 130}) and T.eroaa(k, {**k, "tila": "off"}) and T.eroaa(k, {**k, "vari": ["color_temp_kelvin", 4000]}) and T.eroaa(k, {**k, "vari": ["hs_color", [1, 2]]})
    assert not T.eroaa({"tila": "off", "kirkkaus": None}, {"tila": "off", "kirkkaus": 5})
    t = T.tavoitteet([("light", "turn_on", {"entity_id": A})], LAJIT)
    assert T.oma_tila(t, [{"id": A, "tila": "on", "kirkkaus": 9}]) and not T.oma_tila(t, [{"id": A, "tila": "off"}]) and not T.oma_tila(t, [])
    assert not T.oma_tila(T.tavoitteet([("turn_on", A)], LAJIT), [{"id": A, "tila": "on"}])


def test_voimassa_ilman_muistia_sietaa_vahemmiston_kirkkauseron():
    """Niko 30.12.2026: yksi muualla himmennetty valo ei tee tilanteesta «ei voimassa». Enemmistön pitää silti olla tilanteen kirkkaudessa."""
    idt = [f"light.v{i}" for i in range(6)]
    t = T.tavoitteet([("light", "turn_on", {"entity_id": e, "brightness_pct": 50}) for e in idt], LAJIT)
    def v(*kirkkaudet):
        return T.voimassa(t, dict(zip(idt, (s("on", brightness=k) if k else s("off") for k in kirkkaudet))).get, None, False)
    assert v(128, 128, 128, 128, 128, 128) and v(128, 128, 128, 128, 128, 40) and v(128, 128, 128, 128, 30, 40)
    assert not v(128, 128, 128, 20, 30, 40), "puolet ei riitä"
    assert not v(255, 255, 255, 255, 255, 255), "täysillä palavat: himmeä tilanne ajetaan"
    assert not v(128, 128, 128, 128, 128, 0), "sammunut valo: tilanne ei ole voimassa"


def test_palautus_nakyy():
    on, pois = (lambda k: {"tila": "on", "kirkkaus": k}), {"tila": "off", "kirkkaus": None}
    assert T.palautus_nakyy([pois, on(128)], [on(128), on(128)], 2), "valo sammuu"
    assert not T.palautus_nakyy([on(40), on(128), on(128)], [on(128), on(128), on(128)], 3), "yhden valon kirkkaus kolmesta"
    assert not T.palautus_nakyy([on(40), on(128)], [on(128), on(128)], 2), "puolet ei riitä"
    assert T.palautus_nakyy([on(255), on(255), on(128)], [on(51), on(51), on(128)], 3), "enemmistö kirkastuu"
    assert not T.palautus_nakyy([], [], 3) and not T.palautus_nakyy([on(128)], [on(130)], 1)
