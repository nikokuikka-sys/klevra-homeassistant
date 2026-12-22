"""⚡ Easee ja Zaptec HACSista (TARKISTETTAVAT 791): vain nämä repot, oikea domain."""
from pathlib import Path

CONST = (Path(__file__).resolve().parent.parent / "custom_components" / "klevra" / "const.py").read_text()


def test_laturirepot_katalogissa():
    k = CONST.split("HACS_KATALOGI = {")[1].split("\n}")[0]
    assert '"nordicopen/easee_hass": "easee",' in k
    assert '"custom-components/zaptec": "zaptec",' in k
