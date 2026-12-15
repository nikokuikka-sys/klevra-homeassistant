"""1.33.1: lisäosan kuvake Home Assistantin Marketplace- ja integraationäkymään (HA 2026.12 lukee `brand/`-kansion)."""
import pathlib

from PIL import Image

K = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra" / "brand"


def test_kuvakkeet_oikean_kokoisina_brand_kansiossa():
    for nimi, koko in (("icon.png", 256), ("icon@2x.png", 512)):
        i = Image.open(K / nimi)
        assert i.size == (koko, koko) and i.format == "PNG", nimi
