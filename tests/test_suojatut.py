"""🧊 HALLINTA 127: suojatun laitteen virtaa ei katkaista (suojatut.py, puhtaat säännöt ja kytkennät). Oikea HA: tests_ha/test_suojatut_ha.py."""
import importlib.util
import pathlib
import re

import pytest

KOTI = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra"
_s = importlib.util.spec_from_file_location("suojatut", KOTI / "suojatut.py")
S = importlib.util.module_from_spec(_s)
_s.loader.exec_module(S)
L = {"switch.jk": "kodinkone", "switch.vallox_pistoke": "energiamittari"}
R = {"group.talo": ["switch.kaikki"], "switch.kaikki": ["switch.jk", "switch.valo"], "group.a": ["group.b"], "group.b": ["group.a"]}


def j(e):
    return R.get(e, ())


def test_kodinkone_vain_paalle():
    assert not S.estetty(L, "switch.jk", "turn_on", j)
    for p in ("turn_off", "toggle", "set_temperature"):
        assert S.estetty(L, "switch.jk", p, j)


def test_mittari_ei_kumpaankaan_suuntaan():
    assert S.estetty(L, "switch.vallox_pistoke", "turn_on", j) and S.estetty(L, "switch.vallox_pistoke", "turn_off", j)


def test_saman_laitteen_osa_muttei_toinen_pistoke():
    assert S.estetty(L, "switch.jk_rele", "turn_off", j)
    assert not S.estetty(L, "switch.jkx", "turn_off", j)


def test_nimi_ei_yhdista_kahta_eri_laitetta():
    idt = {"switch.vallox_pistoke": "p1", "switch.vallox_pistoke_led": "p1", "fan.vallox": "v1"}
    assert not S.estetty(L, "fan.vallox", "turn_off", j, idt.get)
    assert S.estetty(L, "switch.vallox_pistoke_led", "turn_off", j, idt.get)
    assert S.estetty(L, "fan.vallox", "turn_off", j)      # laitteita ei tunneta: varovainen


def test_ryhman_ryhma_ja_keha():
    assert S.estetty(L, "group.talo", "turn_off", j)
    assert not S.estetty(L, "group.talo", "turn_on", j)
    assert not S.estetty(L, "group.a", "turn_off", j)


def test_suodata_jattaa_muut():
    assert S.suodata(lambda e: S.estetty(L, e, "turn_off", j), {"entity_id": ["switch.jk", "switch.valo"]}) == ({"entity_id": ["switch.valo"]}, ["switch.jk"])
    assert S.suodata(lambda e: S.estetty(L, e, "turn_off", j), {"entity_id": "switch.jk"}) == (None, ["switch.jk"])
    d = {"entity_id": "switch.valo", "x": 1}
    assert S.suodata(lambda e: S.estetty(L, e, "turn_off", j), d) == (d, [])


@pytest.mark.parametrize("x", [None, "a", [{"id": "switch.jk"}], [{"id": "Switch.JK", "laji": "kodinkone"}], [{"id": "switch.jk", "laji": "muu"}], ["switch.jk"], [{"id": "switch.a", "laji": "kodinkone"}] * 201])
def test_kelvoton_luettelo_hylataan(x):
    with pytest.raises(ValueError):
        S.puhdista(x)


def test_tunniste_ei_riipu_jarjestyksesta():
    assert S.tunniste(L) == S.tunniste(dict(reversed(L.items()))) != S.tunniste({**L, "switch.jk": "energiamittari"})


def test_askeleet_haaroineen():
    a = [{"service": "switch.turn_off", "target": {"entity_id": "switch.jk"}},
         {"choose": [{"conditions": [{"entity_id": "switch.ehto"}], "sequence": [{"action": "switch.turn_on", "target": {"entity_id": ["switch.a", "switch.b"]}}]}], "default": [{"action": "light.turn_on", "entity_id": "light.x"}]},
         {"if": [{"entity_id": "switch.ehto"}], "then": [{"action": "switch.toggle", "data": {"entity_id": "switch.c"}}]}, {"delay": 5}, {"wait_template": "{{ is_state('switch.ehto', 'on') }}"},
         {"repeat": {"count": 2, "sequence": [{"parallel": [{"action": "switch.turn_off", "target": {"entity_id": "switch.d"}}]}]}}]
    assert S.askelten_kohteet(a) == [("turn_off", "switch.jk"), ("turn_on", "switch.a"), ("turn_on", "switch.b"), ("turn_on", "light.x"), ("toggle", "switch.c"), ("turn_off", "switch.d")]


def test_kaikki_klevran_kytkennat_kulkevat_eston_lapi():
    """🔴 Uusi `switch.turn_off` suoraan `async_call`illa ohittaisi eston. Paloturva on ainoa poikkeus."""
    suora = re.compile(r'services\.async_call\((?:dom|domain|"switch"|"homeassistant", palvelu)\b')
    osumat = [(p.name, i) for p in sorted(KOTI.glob("*.py")) for i, r in enumerate(p.read_text().split("\n"), 1) if suora.search(r)]
    assert {n for n, _ in osumat} == {"lahi.py", "paloturva.py", "suojatut.py"}, osumat
    h = (KOTI / "lahi.py").read_text()
    assert h.index("suojatut.estaa(h, eid, pal)") < h.index("await h.services.async_call(dom, pal, data")
    i = (KOTI / "__init__.py").read_text()
    assert i.index("await suojatut.lataa()") < i.index("await lampopiirit.lataa()")


def test_virta_asetuksista_avaa_vain_yhden_kodinkoneen():
    d = {"entity_id": "switch.jk"}
    assert S.virta_luvattu(L, "turn_off", d, True)
    for laite, palvelu, lupa in (("switch.jk", "toggle", True), ("switch.jk", "turn_off", "true"), ("switch.jk", "turn_off", False), ("switch.vallox_pistoke", "turn_off", True), ("switch.jk_rele", "turn_off", True), ("switch.kaikki", "turn_off", True)):
        assert not S.virta_luvattu(L, palvelu, {"entity_id": laite}, lupa), (laite, palvelu, lupa)
    assert not S.virta_luvattu(L, "turn_off", {"entity_id": ["switch.jk", "switch.vallox_pistoke"]}, True)
    # 🔴 Lupa luetaan vain palvelimen komennosta: mikään muu tiedosto ei tunne sitä.
    assert {p.name for p in KOTI.glob("*.py") if "VIRTA_KENTTA" in p.read_text() or "virta_asetuksista" in p.read_text()} == {"__init__.py", "suojatut.py"}


@pytest.mark.parametrize("x,odotus", [
    ({"action": "switch.turn_off", "target": {"entity_id": "light.a, Switch.JK"}}, [("turn_off", "light.a"), ("turn_off", "switch.jk")]),
    ({"action": "switch.turn_off", "target": {"entity_id": "all"}}, [("turn_off", "switch.*")]),
    ({"action": "switch.turn_off", "target": "{{ x }}"}, [("turn_off", "switch.*")]),
    ({"service": "switch.turn_off", "data_template": {"entity_id": "{{ x }}"}}, [("turn_off", "switch.{{ x }}")]),
    ({"action": "{{ x }}", "target": {"entity_id": "light.a"}}, [("turn_off", "homeassistant.*")]),
    ({"action": "notify.x", "data": {"message": "Lämpö {{ x }}, sali"}}, []),
])
def test_kohde_jota_ei_voi_lukea(x, odotus):
    assert S.askelten_kohteet([x]) == odotus
