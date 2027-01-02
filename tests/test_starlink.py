"""🛰 Starlink (starlink.py): lomakkeen ohje, sijainti jää kotiin, antennin ohjaukset eivät kulje Klevran kautta. Aidoilla rekistereillä: tests_ha/test_starlink_ha.py."""
from types import SimpleNamespace as N

import pytest

from test_silta import hallinta, const

S = hallinta.starlink

REK = {
    "device_tracker.starlink_device_location": "starlink", "switch.starlink_stowed": "starlink", "button.starlink_restart": "starlink",
    "time.starlink_sleep_start": "starlink", "sensor.starlink_ping": "starlink", "binary_sensor.starlink_obstructed": "starlink",
    "switch.keittio": "shelly", "device_tracker.puhelin": "mobile_app",
}


@pytest.fixture
def koti(monkeypatch):
    monkeypatch.setattr(S, "_alusta", lambda hass, eid: (REK.get(eid.lower()), eid.lower()) if eid.lower() in REK else (None, None))
    monkeypatch.setattr(S, "_kaikki_osuu", lambda hass, domain: domain in ("switch", "button", "time", "homeassistant"))
    return N(config_entries=N(async_entries=lambda d: [N(domain="starlink")] if d == "starlink" else []))


def _lomake(**lisa):
    return {"tyyppi": "form", "domain": "starlink", "vaihe": "user", "otsikko": None, "kuvaus": None, "virheet": {},
            "kentat": [{"name": "ip_address", "default": "192.168.100.1:9200", "otsikko": "IP address"}], **lisa}


def test_lomakkeessa_on_ohje_ja_valmis_osoite():
    u = S.lomake(_lomake())
    assert u["otsikko"] == "Starlink" and "192.168.100.1" in u["kuvaus"] and "ohitustilassa" in u["kuvaus"] and "ei tarvita" in u["kuvaus"]
    assert u["kentat"] == [{"name": "ip_address", "default": S.OLETUSOSOITE, "otsikko": "Antennin osoite", "ohje": S.KENTAN_OHJE}]
    assert S.OLETUSOSOITE == "192.168.100.1:9200"      # sama kuin Home Assistantin integraation oletus (config_flow.py)


def test_antenni_ei_vastaa_kertoo_mita_tarkistaa():
    u = S.lomake(_lomake(virheet={"ip_address": "Failed to connect"}), {"ip_address": "cannot_connect"})
    assert u["virheet"] == {"ip_address": S.VIRHE} and all(x in S.VIRHE for x in ("virta", "kaapeli", "ohitustila", "192.168.100.1"))
    muu = S.lomake(_lomake(virheet={"base": "Outo"}), {"base": "unknown"})
    assert muu["virheet"] == {"base": "Outo"}


def test_jo_lisatty_ja_muu_integraatio():
    assert S.lomake({"tyyppi": "abort", "domain": "starlink", "syy": "already_configured", "syy_teksti": "x"})["syy_teksti"] == S.JO_LISATTY
    muu = {"tyyppi": "form", "domain": "vallox", "kuvaus": None, "kentat": [{"name": "ip_address"}]}
    assert S.lomake(dict(muu), {"ip_address": "cannot_connect"}) == muu


def test_sijainti_piilossa_ja_ohjaukset_tunnistetaan(koti):
    assert S.piilossa(koti, "device_tracker.starlink_device_location") and not S.piilossa(koti, "device_tracker.puhelin")
    assert not S.piilossa(koti, "sensor.starlink_ping") and not S.on_ohjaus(koti, "sensor.starlink_ping") and not S.on_ohjaus(koti, "binary_sensor.starlink_obstructed")
    for e in ("switch.starlink_stowed", "button.starlink_restart", "time.starlink_sleep_start", "SWITCH.Starlink_Stowed", " switch.starlink_stowed",
              "switch.keittio,switch.starlink_stowed", "switch.keittio, button.starlink_restart"):
        assert S.on_ohjaus(koti, e), e
    assert not S.on_ohjaus(koti, "switch.keittio") and not S.on_ohjaus(koti, "switch.keittio,switch.keittio")


def test_ilman_starlinkia_ei_kysyta_rekisteria(koti):
    tyhja = N(config_entries=N(async_entries=lambda d: []))
    assert not S.on_ohjaus(tyhja, "switch.starlink_stowed") and not S.piilossa(tyhja, "device_tracker.starlink_device_location")


def test_kutsusta_jaa_antenni_pois(koti):
    assert S.ilman_ohjausta(koti, {"entity_id": "switch.keittio"}, "switch") == ({"entity_id": "switch.keittio"}, [])
    assert S.ilman_ohjausta(koti, {"entity_id": ["switch.keittio", "switch.starlink_stowed"], "x": 1}, "switch") == ({"entity_id": ["switch.keittio"], "x": 1}, ["switch.starlink_stowed"])
    assert S.ilman_ohjausta(koti, {"entity_id": "button.starlink_restart"}, "button") == (None, ["button.starlink_restart"])
    assert S.ilman_ohjausta(koti, {"entity_id": "switch.keittio,switch.starlink_stowed"}, "switch")[0] is None
    assert S.ilman_ohjausta(koti, {"entity_id": "all"}, "switch") == (None, ["all"]) and S.ilman_ohjausta(koti, {"entity_id": "all"}, "light")[0] == {"entity_id": "all"}


def test_luettelossa_ja_nimena():
    assert "starlink" in const.HALLINTA_KATALOGI and "starlink" in const.OMINAISUUDET and "starlink" not in const.HACS_KATALOGI.values()
