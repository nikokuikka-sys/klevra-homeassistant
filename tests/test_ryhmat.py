"""Laiteryhmien säännöt (1.17.0). Ilman Home Assistantia."""
import importlib.util
import pathlib

import pytest

POLKU = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra" / "ryhmat.py"
spec = importlib.util.spec_from_file_location("ryhmat", POLKU)
R = importlib.util.module_from_spec(spec)
spec.loader.exec_module(R)

OLEMASSA = {"light.terassi", "switch.piha", "light.pihatie", "fan.huippuimuri", "sensor.ulko", "switch.ilta"}


def test_tunniste_nimesta():
    assert R.ryhma_id("Ilta") == "ilta"
    assert R.ryhma_id("Yö ulko") == "yo_ulko"
    assert R.ryhma_id("  !!  ") == ""


def test_kelpo_ryhma_siistitaan():
    nimi, j = R.tarkista(" Ilta ", ["light.terassi", "switch.piha", "light.terassi", ""], OLEMASSA)
    assert nimi == "Ilta" and j == ["light.terassi", "switch.piha"]


@pytest.mark.parametrize("jasenet,syy", [
    ([], "jasenet_puuttuvat"),
    ("light.terassi", "jasenet_puuttuvat"),
    (["sensor.ulko"], "jasen_ei_kelpaa"),
    (["light.olematon"], "jasenta_ei_loydy"),
    (["switch.ilta"], "ryhma_ryhmassa"),
])
def test_hylatyt_jasenet(jasenet, syy):
    with pytest.raises(R.RyhmaVirhe) as e:
        R.tarkista("Ilta", jasenet, OLEMASSA, ryhmat_entiteetit={"switch.ilta"})
    assert str(e.value) == syy


def test_nimi_pakollinen():
    with pytest.raises(R.RyhmaVirhe, match="ryhman_nimi_puuttuu"):
        R.tarkista("  ", ["light.terassi"], OLEMASSA)


def test_jakamaton_jasen_hylataan():
    with pytest.raises(R.RyhmaVirhe, match="jasen_ei_jaettu"):
        R.tarkista("Ilta", ["light.terassi", "switch.piha"], OLEMASSA, jaettu=lambda e: e == "light.terassi")


def test_jasenkatto():
    paljon = {f"light.v{i}" for i in range(25)}
    with pytest.raises(R.RyhmaVirhe, match="liikaa_jasenia"):
        R.tarkista("Iso", sorted(paljon), paljon)


def test_tila_jasenista():
    assert R.onko_paalla(["off", "on"]) is True
    assert R.onko_paalla(["off", "off", "unavailable"]) is False
    assert R.onko_paalla(["unavailable", None]) is None
