"""🧵 Matter-laitteen verkko (matterverkko.py, HALLINTA 80): puhtaat säännöt ja kytkentä lähteestä. Oikea solmu vaatii kodin (ei pilvessä)."""
import pathlib

from test_silta import _lataa

M = _lataa("matterverkko")
const = _lataa("const")
JUURI = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra"
HALLINTA = (JUURI / "hallinta.py").read_text()


def test_solmu_tunnisteesta():
    t = {("matter", "deviceid_ABCDEF0123456789-000000000000002A-MatterNodeDevice"), ("zha", "x")}
    assert M.solmu_id_tunnisteesta(t) == 0x2A
    assert M.solmu_id_tunnisteesta({("zha", "00:11")}) is None
    assert M.solmu_id_tunnisteesta(None) is None
    assert M.solmu_id_tunnisteesta({("matter", "ei-tunnistetta")}) is None


def test_thread_verkko_nimella():
    a = {"0/53/2": "Homey Pro", "0/53/1": 3, "0/51/0": [{"1": True, "7": 4}]}
    assert M.verkko_tiedot(a) == {"tyyppi": "thread", "verkko_nimi": "Homey Pro", "rooli": "end_device"}


def test_tyyppi_liitannasta_ja_varalta():
    assert M.verkko_tiedot({"0/51/0": [{"1": True, "7": 1}]}) == {"tyyppi": "wifi"}
    assert M.verkko_tiedot({"0/51/0": [{"1": False, "7": 1}, {"1": True, "7": 2}]}) == {"tyyppi": "ethernet"}
    assert M.verkko_tiedot({"0/53/2": "Oma"}) == {"tyyppi": "thread", "verkko_nimi": "Oma"}


def test_ei_arvata_tyhjasta():
    assert M.verkko_tiedot(None) == {} and M.verkko_tiedot({}) == {}
    assert M.verkko_tiedot({"0/53/2": "  ", "0/53/1": 1}) == {}
    assert "verkko_nimi" not in M.verkko_tiedot({"0/53/2": 123})


def test_toiminto_kytketty():
    assert "matter_verkko" in const.HALLINTA_TOIMINNOT
    assert "async def _matter_verkko" in HALLINTA and "matterverkko" in HALLINTA
