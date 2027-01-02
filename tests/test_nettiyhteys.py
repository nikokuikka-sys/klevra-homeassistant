"""🌐 Nettiyhteys reitittimestä (nettiyhteys.py) ja katkojen kirja (yhteysketju.py). Aidoilla rekistereillä: tests_ha/test_nettiyhteys_ha.py."""
import json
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


# ── Kirja levyllä: sähkökatko ──
def _sammui(k, hetki, seina, hallittu=False):
    return json.loads(json.dumps(k.talteen(hetki, seina, hallittu)))      # levyn kautta


def test_sahkokatko_kirjataan_kun_laite_kaynnistyy():
    d = _sammui(K.Ketju(), 50_000, 1_000_000)
    k = K.Ketju()
    k.palauta(d, 40)                                       # laite käynnistyi 40 s sitten
    assert k.raportti(700, None) is None                   # oikeaa aikaa ei tiedetä ennen palvelimen vastausta: ei kerrota vielä
    assert k.raportti(700, 999_000) is None                # aika ennen katkon alkua: ei kerrota, mutta rivi ei katoa
    r = k.raportti(700, 1_004_300)["katkot"]               # käynnistys 1 003 600
    assert [(x["lahde"], x["alkoi_s"], x["kesti_s"], x["syyt"]) for x in r] == [("koti", 4300, 3600, [])]
    assert "loppu_tuntematon" not in r[0]
    assert k.raportti(1000, 1_004_600)["katkot"][0] == {**r[0], "alkoi_s": 4600}      # kesto ei elä, tunnus pysyy


def test_hallittu_sammutus_ja_pelkka_ohjelman_kaatuminen_eivat_ole_sahkokatko():
    for d, hetki in ((_sammui(K.Ketju(), 50_000, 1_000_000, True), 40), (_sammui(K.Ketju(), 50_000, 1_000_000), 50_100), ({}, 40), (None, 40), ({"elossa": "x", "rivit": 5}, 40), ([], 40)):
        k = K.Ketju()
        k.palauta(d, hetki)
        assert k.raportti(60_000, 1_010_000) is None, d


def test_katkot_sailyvat_uudelleenkaynnistyksen_yli():
    k = K.Ketju()
    k.nayte(1000, {"reititin": {"yhteys": False, "syyt": []}, "antenni": {"yhteys": False, "syyt": ["stowed"]}})
    k.nayte(1300, {"reititin": {"yhteys": True, "syyt": []}, "antenni": {"yhteys": False, "syyt": []}})
    tunnukset = {x["lahde"]: x["tunnus"] for x in k.raportti(1300)["katkot"]}
    u = K.Ketju()
    u.palauta(_sammui(k, 1400, 2_000_000), 30)
    r = {x["lahde"]: x for x in u.raportti(600, 2_005_000)["katkot"]}
    assert {x: r[x]["tunnus"] for x in tunnukset} == tunnukset and set(r) == {"antenni", "reititin", "koti"}
    assert (r["reititin"]["alkoi_s"], r["reititin"]["kesti_s"]) == (5400, 300)
    assert r["antenni"]["kesti_s"] is None and r["antenni"]["loppu_tuntematon"] is True and r["antenni"]["syyt"] == ["stowed"]
    # toinen katko ennen kuin ensimmäinen ehdittiin laskea: molemmat säilyvät, ensimmäisen loppua ei arvata
    a = K.Ketju()
    a.palauta(_sammui(K.Ketju(), 9000, 3_000_000), 30)
    b = K.Ketju()
    b.palauta(_sammui(a, 300, 3_001_000), 30)
    virta = [x for x in b.raportti(600, 3_003_000)["katkot"] if x["lahde"] == "koti"]
    assert [x["kesti_s"] for x in virta] == [None, 1400] and virta[0]["loppu_tuntematon"] is True      # ensimmäisen loppua ei lasketa toisesta käynnistyksestä
    # oikeaa aikaa ei tiedetä: vanhat rivit säilyvät, uusia aikoja ei kirjoiteta
    c = a.talteen(400, None)
    assert c["elossa"] is None and [x["lahde"] for x in c["rivit"]] == ["koti"]


def test_levyn_kelvottomat_ja_vanhat_rivit_jaavat_pois():
    hyva = {"tunnus": "a" * 16, "lahde": "reititin", "alku": 100, "loppu": 200, "syyt": ["outo"]}
    k = K.Ketju()
    k.palauta({"elossa": 1, "hallittu": True, "rivit": [hyva, {**hyva, "tunnus": "x"}, {**hyva, "lahde": "muu"}, {**hyva, "loppu": 50}, {**hyva, "alku": True}, None, 5]}, 5000)
    assert [(x["tunnus"], x["syyt"]) for x in k.raportti(6000, 1000)["katkot"]] == [("a" * 16, [])]
    assert k.raportti(6000, 200 + K.VANHAT_SAILYY_S) is not None and k.raportti(6000, 201 + K.VANHAT_SAILYY_S) is None


def test_levylle_ei_mene_osoitteita():
    k = K.Ketju()
    k.nayte(0, {"reititin": {"yhteys": False, "syyt": ["203.0.113.77"]}})
    assert "203.0.113" not in json.dumps(k.talteen(1, 2)) and set(k.talteen(1, 2)["rivit"][0]) == {"tunnus", "lahde", "alku", "loppu", "syyt"}
