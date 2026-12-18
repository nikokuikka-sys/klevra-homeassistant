"""🔁 IP-vaihdon seuranta (ipvahti.py, HALLINTA 73): puhtaat säännöt. Oikeaa Valloxia ei pilvessä ole; ensimmäinen oikea käyttö on kotona."""
from test_silta import _lataa

V = _lataa("ipvahti")

ARP = ("IP address       HW type     Flags       HW address            Mask     Device\n"
       "192.168.1.20     0x1         0x2         AA:BB:CC:DD:EE:01     *        eth0\n"
       "192.168.1.21     0x1         0x0         aa:bb:cc:dd:ee:02     *        eth0\n"
       "192.168.1.22     0x1         0x2         00:00:00:00:00:00     *        eth0\n"
       "192.168.1.23     0x1         0x2         rikki                 *        eth0\n")


def test_arp_vain_valmiit_oikeat_rivit():
    assert V.lue_arp(ARP) == {"192.168.1.20": "aa:bb:cc:dd:ee:01"}
    assert V.lue_arp("") == {} and V.lue_arp(None) == {}


def test_haku_vain_kirjatulle_ja_pitkaan_poissa_olleelle():
    k = {"host": "192.168.1.20", "mac": "aa:bb:cc:dd:ee:01"}
    pitka = V.EI_KAYNNISSA_MIN * 60
    assert V.tarvitaanko_haku(k, "setup_retry", pitka, None, 1000)
    assert not V.tarvitaanko_haku(k, "setup_retry", pitka - 1, None, 1000)      # ei vielä tarpeeksi pitkään
    assert not V.tarvitaanko_haku(k, "loaded", pitka, None, 1000)               # käynnissä
    assert not V.tarvitaanko_haku(None, "setup_retry", pitka, None, 1000)       # ei tunnistetta → ei arvata
    assert not V.tarvitaanko_haku({"host": "x"}, "setup_retry", pitka, None, 1000)
    assert not V.tarvitaanko_haku(k, "setup_retry", pitka, 1000 - 60, 1000)     # haettu juuri
    assert V.tarvitaanko_haku(k, "setup_retry", pitka, 1000 - V.HAUN_VALI_MIN * 60, 1000)


def test_uusi_osoite_vain_samalla_mac_tunnisteella():
    k = {"host": "192.168.1.20", "mac": "aa:bb:cc:dd:ee:01"}
    arp = {"192.168.1.40": "aa:bb:cc:dd:ee:01", "192.168.1.41": "aa:bb:cc:dd:ee:99"}
    assert V.valitse_uusi_osoite(k, ["192.168.1.41", "192.168.1.40"], arp) == "192.168.1.40"
    assert V.valitse_uusi_osoite(k, ["192.168.1.41"], arp) is None              # toinen laite → ei vaihdeta
    assert V.valitse_uusi_osoite(k, ["192.168.1.20"], {"192.168.1.20": "aa:bb:cc:dd:ee:01"}) is None   # sama osoite = ei muutosta
    assert V.valitse_uusi_osoite(k, ["192.168.1.40", "192.168.1.50"], {**arp, "192.168.1.50": "aa:bb:cc:dd:ee:01"}) is None  # kaksi osumaa → ei arvata
    assert V.valitse_uusi_osoite({"host": "x"}, ["192.168.1.40"], arp) is None
