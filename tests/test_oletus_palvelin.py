"""🌐 Domainsiirto (Niko 18.12.2026): uusi asennus käyttää osoitetta api.klevra.io; tallennettu palvelin säilyy."""
import importlib.util, pathlib, re

POLKU = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra"


def test_oletus_on_api_klevra_io():
    teksti = (POLKU / "const.py").read_text(encoding="utf-8")
    assert re.search(r'^OLETUS_PALVELIN = "https://api\.klevra\.io"$', teksti, re.M)


def test_tallennettu_palvelin_voittaa_oletuksen():
    # liitos.py: tiedoston palvelin käytetään sellaisenaan, oletus vain puuttuvalle.
    teksti = (POLKU / "liitos.py").read_text(encoding="utf-8")
    assert 'siisti_palvelin(d.get("palvelin") or d.get("server")) or OLETUS_PALVELIN' in teksti
    # config_flow ja __init__: entry.data:n palvelin ennen oletusta.
    assert 'entry.data.get("palvelin", OLETUS_PALVELIN)' in (POLKU / "__init__.py").read_text(encoding="utf-8")


def test_ohjelinkki_on_klevra_io():
    """HA:n integraatiosivun «Dokumentaatio» ja «Tunnetut ongelmat»: vanha osoite laskuposti.com/ohje/home-assistant vastasi 404 (24.12.2026)."""
    import json
    import pathlib

    m = json.loads((pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra" / "manifest.json").read_text(encoding="utf-8"))
    assert m["documentation"] == m["issue_tracker"] == "https://klevra.io/ohjeet/"
