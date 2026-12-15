"""Ohjattu Zigbee-liitos (1.34.0): ZHA:n viestit → liittyvien laitteiden vaiheet."""
import importlib.util
import pathlib
import sys

POLKU = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra"
spec = importlib.util.spec_from_file_location("klevra_zigbee_testi", POLKU / "zigbee.py")
Z = importlib.util.module_from_spec(spec)
sys.modules["klevra_zigbee_testi"] = Z
spec.loader.exec_module(Z)

IEEE = "94:a0:81:ff:fe:57:e6:f5"


def _v(tyyppi, **info):
    return {"type": tyyppi, "device_info": {"ieee": IEEE, **info}}


def test_kolme_vaihetta_kuten_ha():
    s = Z.ZigbeeSeuranta()
    s.aloita(254, 1000)
    assert s.viesti(_v("device_joined", nwk=8518, pairing_status="PAIRED"), 1001)
    assert s.julkinen(1001)["liittyvat"][0]["vaihe"] == "liittyi"
    assert s.viesti(_v("raw_device_initialized", manufacturer="IKEA of Sweden", model="VALLHORN Wireless Motion Sensor"), 1005)
    r = s.julkinen(1005)["liittyvat"][0]
    assert r["vaihe"] == "haastatellaan" and r["valmistaja"] == "IKEA of Sweden" and r["malli"].startswith("VALLHORN")
    assert s.viesti(_v("device_fully_initialized", manufacturer="IKEA of Sweden", model="VALLHORN Wireless Motion Sensor",
                       user_given_name="Eteisen liike", device_reg_id="abc123"), 1020)
    r = s.julkinen(1020)["liittyvat"][0]
    assert r["vaihe"] == "valmis" and r["nimi"] == "Eteisen liike" and r["laite_id"] == "abc123" and r["sekuntia"] == 19


def test_vaihe_ei_palaa_taaksepain():
    s = Z.ZigbeeSeuranta()
    s.aloita(254, 0)
    s.viesti(_v("device_fully_initialized"), 5)
    assert not s.viesti(_v("device_joined"), 6)
    assert s.julkinen(6)["liittyvat"][0]["vaihe"] == "valmis"


def test_tuntemattomat_ja_vaarat_ohitetaan():
    s = Z.ZigbeeSeuranta()
    s.aloita(254, 0)
    assert not s.viesti({"type": "log_output"}, 1)
    assert not s.viesti({"type": "device_joined", "device_info": {"ieee": "ei-ieee"}}, 1)
    assert not s.viesti("roskaa", 1)
    s.viesti(_v("raw_device_initialized", manufacturer="unknown", model="unk_model"), 2)
    r = s.julkinen(2)["liittyvat"][0]
    assert "valmistaja" not in r and "malli" not in r


def test_kuuntelee_vain_liitoksen_ajan_ja_jalkiajan():
    s = Z.ZigbeeSeuranta()
    assert not s.viesti(_v("device_joined"), 1)          # ei liitosta käynnissä
    s.aloita(60, 0)
    assert s.julkinen(30) == {"auki": True, "jaljella_s": 30, "liittyvat": []}
    assert s.viesti(_v("device_joined"), 60 + Z.JALKIAIKA_S - 1)   # haastattelu verkon sulkeuduttua
    assert not s.viesti(_v("raw_device_initialized"), 60 + Z.JALKIAIKA_S + 1)
    assert s.julkinen(61)["auki"] is False


def test_jatka_sailyttaa_laitteet_uusi_tyhjentaa():
    s = Z.ZigbeeSeuranta()
    s.aloita(60, 0)
    s.viesti(_v("device_joined"), 1)
    s.aloita(60, 100, jatka=True)
    assert len(s.julkinen(100)["liittyvat"]) == 1
    s.aloita(60, 200)
    assert s.julkinen(200)["liittyvat"] == []


def test_katto_ja_rekisterin_tunnus():
    s = Z.ZigbeeSeuranta()
    s.aloita(254, 0)
    for i in range(Z.KATTO + 5):
        s.viesti({"type": "device_joined", "device_info": {"ieee": "00:00:00:00:00:00:00:%02x" % i}}, 1)
    assert len(s.laitteet) == Z.KATTO
    r = s.julkinen(2, laite_id=lambda ieee: "reg-" + ieee[-2:])["liittyvat"]
    assert all(x["laite_id"].startswith("reg-") for x in r)


def test_toiminto_listassa_ja_metodi_olemassa():
    teksti = (POLKU / "const.py").read_text()
    assert '"zigbee_seuranta"' in teksti and "HALLINTA_VERSIO = 22" in teksti
    h = (POLKU / "hallinta.py").read_text()
    assert "async def _zigbee_seuranta(self, _tiedot)" in h
    assert 'return {"liitos_zigbee": self._zigbee_seuranta_tila()["seuranta"].julkinen(time.time(), _laite_id)}' in h
    assert "self._zigbee_kuuntele(s, jatka=bool(tiedot.get(\"jatka\")))" in h
