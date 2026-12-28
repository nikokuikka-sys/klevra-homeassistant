"""🌐 Verkko-osoitteet (Niko 28.12.2026): puhtaat osat. Epävarmaa ei väitetä, eri osoitealue ei ole vika."""
from test_silta import _lataa, hallinta

const = _lataa("const")
_lataa("laitehaku")
_lataa("shellyip")
VO = _lataa("verkkoosoitteet")
A, B = "AABBCC000010", "AABBCC000080"


def rivi(ip="192.168.1.20", mac=A, **kw):
    return {"ip": ip, "mac": mac, "laji": "shelly", "vastaa": None, "uusi_ip": None, "huone": None, "ongelmat": [], **kw}


def test_osoite_kentasta():
    for x in ("192.168.1.20", "192.168.1.20:8080", "http://192.168.1.20/api", "rtsp://a:b@192.168.1.20:554/x"):
        assert VO.osoite(x) == "192.168.1.20", x
    for x in (None, "", "laite.local", "8.8.8.8", "http://8.8.8.8/?x=192.168.1.20", "192.168.1.999", "127.0.0.1", "169.254.1.1", "172.30.32.1"):
        assert VO.osoite(x) is None, x
    assert VO.entryn_osoite({"host": "laite.local", "url": "http://10.0.0.5/"}) == "10.0.0.5" and VO.entryn_osoite(None) is None


def test_eri_alue_on_tieto_eika_vika():
    v = VO.verkot([("192.168.1.5", 24), ("172.30.32.1", 23)])
    assert v == ["192.168.1.0/24"]
    assert VO.ha_alueella("192.168.1.9", v) is True and VO.ha_alueella("192.168.0.9", v) is False and VO.ha_alueella("192.168.0.9", []) is None
    assert VO.ha_alueella("192.168.0.9", VO.verkot([("192.168.1.5", 23)])) is True
    r = rivi("192.168.0.9")
    assert VO.arvioi(r, vastaajat=[A]) == [] and r["vastaa"] is True


def test_kiintea_vai_automaattinen_luetaan_kaytossa_olevasta_verkosta():
    t = {"sta_ip": "192.168.1.20", "ssid": "Verkko", "rssi": -61}
    f = lambda sta, sta1=None: VO.rpc_tiedot(t, {"sta": sta, "sta1": sta1 or {}})  # noqa: E731
    assert f({"ssid": "Verkko", "ipv4mode": "static"})["kiintea"] is True
    d = f({"ssid": "Verkko", "ipv4mode": "dhcp"})
    assert (d["kiintea"], d["kiinnitettavissa"], d["wifi"], d["rssi"]) == (False, True, "Verkko", -61)
    vara = f({"ssid": "Eka", "ipv4mode": "static"}, {"ssid": "Verkko", "ipv4mode": "dhcp", "enable": True})
    assert vara["kiintea"] is False and vara["kiinnitettavissa"] is False
    assert f({"ssid": "Eka", "ipv4mode": "static"})["kiintea"] is None and f({"ssid": "Verkko", "ipv4mode": "outo"})["kiintea"] is None
    assert VO.rpc_tiedot(None, None) == {} and VO.rpc_tiedot({"sta_ip": "192.168.1.20", "rssi": True}, None)["rssi"] is None
    lan = VO.rpc_tiedot({"sta_ip": None}, {}, {"ip": "192.168.1.30"}, {"ipv4mode": "static"}, "192.168.1.30")
    assert lan["liitanta"] == "lan" and lan["kiintea"] is True and lan["kiinnitettavissa"] is False


def test_gen1():
    d = VO.block_tiedot({"wifi_sta": {"ip": "192.168.1.7", "ssid": "Verkko", "rssi": -70}}, {"wifi_sta": {"ipv4_method": "static"}})
    assert d["kiintea"] is True and d["kiinnitettavissa"] is False and VO.block_tiedot({}, {}) == {}


def test_havainnot():
    r = rivi()
    assert VO.arvioi(r, vastaajat=[B, B]) == [VO.TOINEN_LAITE] and r["vastaa"] is False
    r = rivi()
    assert VO.arvioi(r, vastaajat=[B, A]) == [VO.TOINEN_LAITE] and r["vastaa"] is True, "kaksi laitetta vastaa vuorotellen"
    r = rivi()
    assert VO.arvioi(r, vastaajat=[B], uusi="192.168.0.44") == [VO.TOINEN_LAITE, VO.OSOITE_MUUTTUNUT] and r["uusi_ip"] == "192.168.0.44"
    assert VO.arvioi(rivi(), vastaajat=[None]) == [VO.EI_VASTAA]
    assert VO.arvioi(rivi(), vastaajat=[None], arp_mac="aa:bb:cc:00:00:80") == [VO.TOINEN_LAITE_EHKA]
    assert VO.arvioi(rivi(), vastaajat=[None], arp_mac="aa:bb:cc:00:00:13") == [VO.EI_VASTAA], "saman laitteen langallinen MAC"
    assert VO.arvioi(rivi(), vastaajat=[B], arp_mac="aa:bb:cc:00:00:80") == [VO.TOINEN_LAITE], "varma havainto voittaa epävarman"
    # Laite vastaa: verkon MAC (toistin) ei tee siitä ristiriitaa.
    assert VO.arvioi(rivi(), vastaajat=[A], arp_mac="aa:bb:cc:00:00:80") == []
    assert VO.arvioi(rivi(vastaa=True), vastaajat=[None]) == []


def test_sama_osoite_vain_varmasti_eri_laitteilla():
    assert VO.samat_osoitteet([rivi(), rivi(mac=B), rivi("192.168.1.21")]) == {0, 1}
    assert VO.samat_osoitteet([rivi(), rivi()]) == set() and VO.samat_osoitteet([rivi(), rivi(mac=None)]) == set()
    muu = rivi(mac=None, laji="muu", vastaa=True)
    assert VO.yhdista_samat([muu, rivi()]) == [rivi()]
    assert len(VO.yhdista_samat([rivi(mac=B, laji="muu"), rivi()])) == 2 and len(VO.yhdista_samat([rivi(), rivi(mac=B)])) == 2


def test_rekisteroity_lukutoimintona_eika_muuta_mitaan():
    import pathlib

    r = _lataa("rinnakkain")
    assert "verkko_osoitteet" in const.HALLINTA_TOIMINNOT and "verkko_osoitteet" in r.LUKUTOIMINNOT and hasattr(hallinta.Hallinta, "_verkko_osoitteet")
    koodi = pathlib.Path(VO.__file__).read_text()
    for x in ("SetConfig", "async_update_entry", "async_reload", "_LOGGER", "Store("):
        assert x not in koodi, x
