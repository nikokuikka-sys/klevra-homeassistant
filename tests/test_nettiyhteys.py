"""🌐 Nettiyhteys reitittimestä (nettiyhteys.py) ja katkojen kirja (yhteysketju.py). Aidoilla rekistereillä: tests_ha/test_nettiyhteys_ha.py."""
from types import SimpleNamespace as N

import pytest

from test_silta import hallinta, const, _lataa

S = hallinta.nettiyhteys
K = _lataa("yhteysketju")


def test_lomake_kertoo_mita_valitaan_ja_mita_ei_lueta():
    u = S.lomake({"tyyppi": "form", "domain": "upnp", "vaihe": "user", "kentat": [{"name": "unique_id", "options": [["uuid:1::igd", "Deco X50"]], "otsikko": "Device"}]})
    assert u["otsikko"] == "Nettiyhteys reitittimestä" and "Salasanaa ei tarvita" in u["kuvaus"] and "julkista IP-osoitetta" in u["kuvaus"]
    assert u["kentat"] == [{"name": "unique_id", "options": [["uuid:1::igd", "Deco X50"]], "otsikko": "Reititin"}]


def test_reititinta_ei_loydy_kertoo_upnpsta_ja_valinnasta():
    u = S.lomake({"tyyppi": "abort", "domain": "upnp", "syy": "no_devices_found", "syy_teksti": "No devices found on the network"})
    assert u["syy_teksti"] == S.EI_LOYTYNYT and all(x in S.EI_LOYTYNYT for x in ("UPnP päällä", "Deco", "päätä itse"))
    assert S.lomake({"tyyppi": "abort", "domain": "upnp", "syy": "already_configured"})["syy_teksti"] == S.JO_LISATTY
    muu = {"tyyppi": "abort", "domain": "shelly", "syy": "no_devices_found", "syy_teksti": "x"}
    assert S.lomake(dict(muu)) == muu


def test_osoiteanturi_tunnistetaan_tunnisteesta():
    assert S.osoite("uuid:11111111-2222::urn:schemas-upnp-org:device:InternetGatewayDevice:1_ip")
    for muu in ("uuid:1_wan_status", "uuid:1_KiB/sec_received", "uuid:1_uptime", "uuid:1_zip", "", None):
        assert not S.osoite(muu), muu


@pytest.fixture
def koti(monkeypatch):
    rek = {"sensor.deco_external_ip": "uuid:1_ip", "sensor.deco_download_speed": "uuid:1_KiB/sec_received", "binary_sensor.deco_wan_status": "uuid:1_wan_status"}
    monkeypatch.setattr(S, "_rivi", lambda hass, eid: N(unique_id=rek[eid.lower()]) if eid.lower() in rek else None)
    return N(config_entries=N(async_entries=lambda d: [N(domain="upnp")] if d == "upnp" else []))


def test_vain_osoite_on_piilossa(koti):
    assert S.piilossa(koti, "sensor.deco_external_ip") and S.piilossa(koti, "Sensor.Deco_External_IP")
    assert not S.piilossa(koti, "sensor.deco_download_speed") and not S.piilossa(koti, "binary_sensor.deco_wan_status") and not S.piilossa(koti, "sensor.muu")
    assert not S.piilossa(N(config_entries=N(async_entries=lambda d: [])), "sensor.deco_external_ip")


def test_pyynto_joka_viittaa_osoitteeseen_tunnistetaan(koti):
    for pyynto in ({"entiteetit": ["sensor.a", "sensor.deco_external_ip"]}, {"malli": "{{ states('sensor.deco_external_ip') }}"}, {"a": {"b": [{"sensor.deco_external_ip": 1}]}}, "sensor.deco_external_ip"):
        assert S.koskee(koti, pyynto), pyynto
    assert not S.koskee(koti, {"entiteetit": ["sensor.deco_download_speed"], "x": 5, "y": None})


def test_katko_kirjataan_ja_kerrotaan_kun_yhteys_palaa():
    k = K.Ketju()
    k.nayte(0, {"antenni": {"yhteys": True, "syyt": []}, "reititin": {"yhteys": True, "syyt": []}})
    assert k.raportti(0) == {"nyt": {"antenni": True, "reititin": True}, "katkot": []}
    k.nayte(100, {"antenni": {"yhteys": False, "syyt": ["currently_obstructed"]}, "reititin": {"yhteys": True, "syyt": []}})
    k.nayte(160, {"antenni": {"yhteys": False, "syyt": ["currently_obstructed", "motors_stuck", "outo"]}, "reititin": {"yhteys": False, "syyt": []}})
    kesken = k.raportti(200)["katkot"]
    assert [(x["lahde"], x["alkoi_s"], x["kesti_s"], x["syyt"]) for x in kesken] == [("antenni", 100, None, ["currently_obstructed", "motors_stuck"]), ("reititin", 40, None, [])]
    k.nayte(400, {"antenni": {"yhteys": True, "syyt": []}, "reititin": {"yhteys": True, "syyt": []}})
    valmis = k.raportti(460)["katkot"]
    assert [(x["lahde"], x["alkoi_s"], x["kesti_s"]) for x in valmis] == [("antenni", 360, 300), ("reititin", 300, 240)]
    assert {x["tunnus"] for x in valmis} == {x["tunnus"] for x in kesken} and len({x["tunnus"] for x in valmis}) == 2      # sama katko, sama tunnus: palvelin ei kirjaa kahdesti


def test_puuttuva_tieto_ei_ole_katko():
    k = K.Ketju()
    k.nayte(0, {"antenni": {"yhteys": None, "syyt": []}})
    k.nayte(50, {"antenni": {"yhteys": None, "syyt": ["currently_obstructed"]}})
    assert k.raportti(60) == {"nyt": {"antenni": None}, "katkot": []}
    k.nayte(100, {"antenni": {"yhteys": False, "syyt": []}})
    k.nayte(200, {"antenni": {"yhteys": None, "syyt": []}})      # tieto katosi kesken katkon: katko ei pääty
    k.nayte(250, {})                                              # lähde katosi kokonaan
    assert [(x["alkoi_s"], x["kesti_s"]) for x in k.raportti(300)["katkot"]] == [(200, None)]
    assert K.Ketju().raportti(5) is None


def test_vanha_katko_poistuu_ja_kirja_on_rajattu():
    k = K.Ketju()
    for i in range(30):
        k.nayte(i * 10, {"reititin": {"yhteys": False, "syyt": []}})
        k.nayte(i * 10 + 5, {"reititin": {"yhteys": True, "syyt": []}})
    assert len(k.raportti(300)["katkot"]) == K.ENINTAAN
    k.nayte(300 + K.SAILYY_S, {"reititin": {"yhteys": True, "syyt": []}})
    assert k.raportti(300 + K.SAILYY_S)["katkot"] == []


def test_luettelossa_ja_nimena():
    assert "upnp" in const.HALLINTA_KATALOGI and "nettiyhteys" in const.OMINAISUUDET
