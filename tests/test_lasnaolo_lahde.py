"""📍 Läsnäolon analyysin tiedot kodista (Niko 28.12.2026): edellinen Kotona/Poissa-vaihto ja henkilön lähteen laji."""
import pathlib
from types import SimpleNamespace as NS

from test_silta import _lataa

KP, AT = _lataa("kotipoissasaannot"), _lataa("attribuutit")


def test_paluu_kertoo_milloin_koti_siirtyi_poissa_tilaan():
    k = KP.KotiPoissa()
    k.jasen("p1", "A", "kotona", 100)
    assert k.kuvaus()["edellinen"] is None
    k.jasen("p1", "A", "poissa", 1000)
    k.aika(1000 + 600)
    k.jasen("p1", "A", "kotona", 5000)
    e = k.kuvaus()["edellinen"]
    assert e == {"tila": "poissa", "muutettu": KP.iso(1600)} and k.kuvaus()["muutettu"] == KP.iso(5000)


def test_edellinen_kestaa_uudelleenkaynnistyksen_eika_rikkinainen_kaada():
    k = KP.KotiPoissa()
    k.jasen("p1", "A", "poissa", 0)
    k.aika(700)
    k.jasen("p1", "A", "kotona", 900)
    assert KP.KotiPoissa(k.talteen()).kuvaus()["edellinen"]["tila"] == "poissa"
    for rikki in ("x", {"tila": "muu", "muutettu": 1}, {"tila": "poissa"}, None):
        assert KP.KotiPoissa({"edellinen": rikki}).kuvaus()["edellinen"] is None


def test_vain_lahteen_laji_lahtee_kotoa():
    tilat = {"device_tracker.verkko": NS(attributes={"source_type": "router", "ip": "10.0.0.2"}), "device_tracker.gps": NS(attributes={"source_type": NS(value="gps"), "latitude": 60.1}),
             "device_tracker.outo": NS(attributes={"source_type": "Matin puhelin"}), "sensor.x": NS(attributes={"source_type": "gps"})}
    f = lambda e: AT.henkilon_lahde(e, tilat.get)  # noqa: E731
    assert [f(e) for e in ("device_tracker.verkko", "device_tracker.gps", "device_tracker.outo", "device_tracker.puuttuu", "sensor.x", None)] == ["router", "gps", None, None, None, None]


def test_seuraajan_tunnus_ei_lahde_kun_laji_on_mukana():
    lahde = (pathlib.Path(__file__).resolve().parent.parent / "custom_components" / "klevra" / "__init__.py").read_text(encoding="utf-8")
    ehto = lahde.index("if laji:\n                ulos[\"klevra_lahde\"] = laji")
    assert 'ulos.pop("source", None)' in lahde[ehto:ehto + 160] and lahde.count('ulos.pop("source"') == 1


def test_lahde_liitetaan_vain_henkiloon():
    lahde = (pathlib.Path(__file__).resolve().parent.parent / "custom_components" / "klevra" / "__init__.py").read_text(encoding="utf-8")
    kohta = lahde.index('ulos["klevra_lahde"]')
    assert 'startswith("person.")' in lahde[kohta - 300:kohta] and lahde.count("klevra_lahde") == 1
