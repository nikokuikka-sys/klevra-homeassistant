"""Niko 24.12.2026: käsin käynnistetty puhallin saa käydä hiljaisena aikana 30 min (0 = kuten ennen); jäätymisraja voittaa."""
import importlib.util
import pathlib
from datetime import datetime, timezone

_spec = importlib.util.spec_from_file_location("oppiva", pathlib.Path(__file__).resolve().parents[1] / "custom_components/klevra/oppiva.py")
O = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(O)

YO = datetime(2026, 12, 24, 23, 30, tzinfo=timezone.utc).timestamp()


def oppiva(**aset):
    o = O.Oppiva({"hiljainen_alku": 22 * 60, "hiljainen_loppu": 7 * 60, **aset})
    o.vyohyke = timezone.utc
    o.lokerot = [[YO - i * 300, 40.0] for i in range(200, 0, -1)]
    o.havainto(YO - 60, 40.0, 21.0)
    return o


def aja(o, alku_min, loppu_min, kosteus=60.0, lampo=21.0):
    """Palauttaa minuutin, jolla puhallin sammutettiin, tai None."""
    for m in range(alku_min, loppu_min + 1):
        if o.havainto(YO + m * 60, kosteus - m * 0.3, lampo) == "pois":
            return m
    return None


def test_kasin_kaynnistetty_kay_yolla_30_min():
    o = oppiva()
    assert o.kasin_kaynnissa(YO)
    assert "hiljainen aika" in o.sammuu_selite(YO + 60)
    assert aja(o, 1, 90) == 30 and o.syy == "hiljainen_aika" and o.kasin_yo_asti is None


def test_nolla_minuuttia_kuten_ennen():
    o = oppiva(kasin_hiljainen_min=0)
    assert o.kasin_kaynnissa(YO)
    assert aja(o, 1, 10) == 1


def test_valmiiksi_paalla_ollut_ei_saa_lupaa():
    o = oppiva()
    o.kasin_kaynnissa(YO)
    o.kasin_yo_asti = None   # puhallin.py: puhallin oli valmiiksi päällä
    assert aja(o, 1, 10) == 1


def test_asetettu_aika_ja_uudelleenkaynnistys():
    o = oppiva(kasin_hiljainen_min=45)
    o.kasin_kaynnissa(YO)
    u = O.Oppiva(o.aset, o.talteen())
    u.vyohyke = timezone.utc
    assert aja(u, 1, 90) == 45


def test_jaatymisraja_voittaa():
    o = oppiva(lampo_min=5)
    o.kasin_kaynnissa(YO)
    assert aja(o, 1, 10, lampo=2.0) == 1 and o.syy == "jaatymisraja"


def test_klevran_oma_kaynti_ei_saa_lupaa():
    o = oppiva()
    o._aloita(YO, "kay", "yli_rajan", 60.0)
    assert aja(o, 1, 10) == 1


def test_sovelluksen_komennot_saavat_oman_kontekstin():
    """Kumpikin komentopolku (palvelimen kautta ja kotiverkossa) merkitsee komennon, muuten puhallin näkee sen muuna ohjauksena."""
    k = pathlib.Path(__file__).resolve().parents[1] / "custom_components/klevra"
    silta = (k / "__init__.py").read_text()      # 1.182.0: komento ajetaan laitteen omassa jonossa, ja konteksti luodaan ennen jonoa
    assert "konteksti = komentokonteksti.uusi(self.hass)" in silta and "blocking=True, context=konteksti)" in silta
    assert "blocking=True, context=komentokonteksti.uusi(h))" in (k / "lahi.py").read_text()
