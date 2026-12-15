"""1.46.1: kaikkien OIKEIDEN valojen sammutus (Niko 15.12.2026 «erottele tekniikan valoista ettei mikään laite sammu»)."""
import types

from test_silta import hallinta


class Tila:
    def __init__(self, eid, **a):
        self.entity_id = eid
        self.attributes = a


def test_vain_oikeat_valot_ei_tekniikkaa_eika_ryhmia():
    tilat = [Tila("light.olohuone"), Tila("light.keittio"), Tila("light.ryhma", entity_id=["light.olohuone"])]
    hass = types.SimpleNamespace(states=types.SimpleNamespace(async_all=lambda d=None: tilat))
    h = hallinta.Hallinta(hass)
    a = h._askel({"laji": "kaikki_valot_pois"})
    assert a == {"service": "light.turn_off", "target": {"entity_id": ["light.keittio", "light.olohuone"]}, "data": {}}
    assert "all" not in str(a["target"])


def test_ei_valoja_hylataan():
    hass = types.SimpleNamespace(states=types.SimpleNamespace(async_all=lambda d=None: []))
    try:
        hallinta.Hallinta(hass)._askel({"laji": "kaikki_valot_pois"})
        assert False
    except hallinta.Hylatty as e:
        assert str(e) == "ei_valoja"


def test_tekniikka_rajataan_lahteessa():
    import pathlib
    l = (pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra" / "hallinta.py").read_text()
    assert "if r is not None and (r.entity_category or r.hidden_by or r.disabled_by):" in l
