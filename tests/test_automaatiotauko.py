"""⏸ HALLINTA 134: paketin askel ja syötteen tarkistus. Oikealla HA-ytimellä: tests_ha/test_automaatiotauko_ha.py."""
import pytest
from test_silta import hallinta

HYVA = {"laji": "automaatio_tauko", "avain": "psaunatila", "tunnukset": ["pkosteusvahti1", "lvkph"], "tauko": True}


def test_askel_on_palvelukutsu_joka_ei_katkaise_automaatiota():
    assert hallinta.Hallinta(None)._askel(HYVA) == {
        "service": "klevra.automaatio_tauko", "data": {"avain": "psaunatila", "tunnukset": ["pkosteusvahti1", "lvkph"], "tauko": True}, "continue_on_error": True}


@pytest.mark.parametrize("muutos,syy", [
    ({"avain": "a b"}, "avain_ei_kelpaa"), ({"avain": None}, "avain_ei_kelpaa"), ({"tauko": "true"}, "tauko_ei_kelpaa"), ({"tauko": None}, "tauko_ei_kelpaa"),
    ({"tunnukset": []}, "tunnukset_ei_kelpaa"), ({"tunnukset": ["{{ x }}"]}, "tunnukset_ei_kelpaa"), ({"tunnukset": "lvkph"}, "tunnukset_ei_kelpaa"),
    ({"tunnukset": ["a%d" % i for i in range(21)]}, "tunnukset_ei_kelpaa")])
def test_kelvoton_hylataan(muutos, syy):
    with pytest.raises(hallinta.Hylatty) as e:
        hallinta.Hallinta(None)._askel({**HYVA, **muutos})
    assert str(e.value) == syy
