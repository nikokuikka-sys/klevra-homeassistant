"""📏 Yhteysmittari: erottaako se nimen, yhdistämisen, vastauksen, reitittimen, linkin ja Home Assistantin pysähdyksen?"""
import asyncio
import importlib.util
import json
import pathlib

_p = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra" / "yhteysmittari.py"
_s = importlib.util.spec_from_file_location("yhteysmittari", _p)
Y = importlib.util.module_from_spec(_s)
_s.loader.exec_module(Y)

ROUTE = "Iface\tDestination\tGateway \tFlags\tRefCnt\tUse\tMetric\tMask\nhassio\t00201EAC\t00000000\t0001\t0\t0\t0\t00FEFFFF\nend0\t00000000\t0104A8C0\t0003\t0\t0\t100\t00000000\n"


class Kello:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def mittari(vaihdot=lambda: 3, vastaa=True, laite=dict):
    k = Kello()

    async def ajo(f):
        return f()

    async def reititin(ip):
        assert ip == "192.168.4.1"
        return vastaa() if callable(vastaa) else vastaa

    m = Y.Yhteysmittari(ajo=ajo, linkki=lambda: ({"vaihdot": vaihdot(), "nopeus": 1000}, "192.168.4.1"), vastaa=reititin, kello=k, aika=lambda: 1_800_000_000 + k.t, laite=laite)
    return m, k


async def hiljaa(m, k, s, viive=0.0):
    """Kysely on auki ja sykkii, sitten `s` sekuntia hiljaa, sitten merkki."""
    m._sykkii = True
    m.merkki()
    await m.kierros()
    for _ in range(s):
        k.t += 1
        await m.kierros(viive)
    m.merkki()
    await m.kierros()


def test_reitti():
    assert Y.reitti(ROUTE) == ("end0", "192.168.4.1")
    assert Y.reitti("Iface\n") == (None, None)


def test_linkki_luetaan_kortin_laskureista(tmp_path):
    (tmp_path / "proc/net").mkdir(parents=True)
    (tmp_path / "proc/net/route").write_text(ROUTE)
    k = tmp_path / "sys/class/net/end0"
    (k / "statistics").mkdir(parents=True)
    for n, a in (("carrier_changes", "7"), ("speed", "100"), ("duplex", "half"), ("statistics/rx_crc_errors", "12"), ("statistics/rx_errors", "13")):
        (k / n).write_text(a + "\n")
    assert Y.lue_linkki(tmp_path) == ({"langaton": False, "vaihdot": 7, "nopeus": 100, "duplex": "half", "vialliset": 12, "virheet": 13}, "192.168.4.1")
    assert Y.lue_linkki(tmp_path / "ei") == ({}, None)


def test_netti_poikki_reititin_vastaa():
    m, k = mittari()
    asyncio.run(hiljaa(m, k, 15))
    h, = m.hairiot
    assert (h["laji"], h["kesto_s"], h["reititin"], h["linkki_katkesi"], h["pysahdys_s"]) == ("hiljaa", 15.0, True, False, 0.0)


def test_kodin_linkki_poikki():
    luvut = iter([3, 5, 5, 5])
    m, k = mittari(vaihdot=lambda: next(luvut), vastaa=False)
    asyncio.run(hiljaa(m, k, 15))
    h, = m.hairiot
    assert h["reititin"] is False and h["linkki_katkesi"] is True


def test_yksikin_vastaamaton_koe_nakyy():
    v = iter([True, False, True, True, True, True, True, True, True, True])
    m, k = mittari(vastaa=lambda: next(v))
    asyncio.run(hiljaa(m, k, 15))
    assert m.hairiot[0]["reititin"] is False


def test_lyhyt_hiljaisuus_ja_suljettu_kysely_eivat_ole_hairio():
    m, k = mittari()
    asyncio.run(hiljaa(m, k, 7))
    assert not m.hairiot
    m.valmis()
    k.t += 100
    asyncio.run(m.kierros())
    assert not m.hairiot


def test_palvelin_ilman_syketta_ei_nayta_hairiolta():
    m, k = mittari()
    m.merkki()
    k.t += 50
    asyncio.run(m.kierros())
    assert not m.hairiot and m._hiljaa is None


def test_home_assistantin_pysahdys():
    m, k = mittari()
    asyncio.run(m.kierros(12.3))
    asyncio.run(m.kierros(0.4))
    assert [(h["laji"], h["kesto_s"]) for h in m.hairiot] == [("pysahdys", 12.3)]


class Vastaus:
    def __init__(self, palat):
        self.content = self
        self.palat = palat

    async def iter_any(self):
        for p in self.palat:
            if isinstance(p, Exception):
                raise p
            yield p


def test_runko_luetaan_kokonaan_ja_syke_nakyy():
    m, _ = mittari()
    assert asyncio.run(m.json(Vastaus([b" ", b" ", b'{"komen', b'not":[1]}']))) == {"komennot": [1]}
    assert m._sykkii and m._viimeksi is None


def test_katkennut_vastaus_nousee_kutsujalle():
    m, _ = mittari()
    try:
        asyncio.run(m.json(Vastaus([b" ", ConnectionResetError()])))
    except ConnectionResetError:
        assert m._viimeksi is None
        return
    raise AssertionError("virhe katosi")


def test_vastaus_ilman_virtaa_kuten_ennen():
    class Vanha:
        async def json(self):
            return {"ok": 1}

    assert asyncio.run(mittari()[0].json(Vanha())) == {"ok": 1}


def test_palvelimelle_vain_lukuja_ja_tunnin_ajalta():
    m, k = mittari()
    asyncio.run(m.kierros(5))
    k.t += 3000
    for _ in range(12):
        asyncio.run(m.kierros(3))
    k.t += 700
    t = m.tiedot()
    assert len(t["hairiot"]) == Y.LAHTEE and all(h["kesto_s"] == 3 for h in t["hairiot"])
    k.t += 3000
    asyncio.run(m.kierros(4))
    assert [h["kesto_s"] for h in m.tiedot()["hairiot"]] == [4]      # yli tunnin vanhat jäävät pois
    assert t["linkki"] == {"vaihdot": 3, "nopeus": 1000} and "192.168" not in json.dumps(t)


def _laite(juuri, lampo=None, bitit=None, hwmon=None, laji="cpu-thermal"):
    for polku, a in ((("class/thermal/thermal_zone0/type", laji), ("class/thermal/thermal_zone0/temp", lampo)) if lampo else ()) + \
            ((("devices/platform/soc/soc:firmware/get_throttled", bitit),) if bitit else ()) + ((("class/hwmon/hwmon1/name", "rpi_volt"), ("class/hwmon/hwmon1/in0_lcrit_alarm", hwmon)) if hwmon else ()):
        p = juuri / "sys" / polku
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(a + "\n")
    return Y.lue_laite(juuri)


def test_laitteen_lampo_ja_virta(tmp_path):
    ok = {"alijannite": False, "alijannite_ollut": False, "hidastettu": False, "hidastettu_ollut": False}
    assert _laite(tmp_path / "a", "83276", "0") == {"lampo_c": 83.3, **ok}
    assert _laite(tmp_path / "b", bitit="50005") == {k: True for k in ok}               # alijännite ja hidastus, nyt ja aiemmin
    assert _laite(tmp_path / "c", bitit="10000") == {**ok, "alijannite_ollut": True}
    assert _laite(tmp_path / "d", bitit="80008") == {**ok, "hidastettu": True, "hidastettu_ollut": True}
    assert _laite(tmp_path / "e", bitit="20002") == ok                                  # pelkkä taajuuden raja ei ole hidastus
    assert _laite(tmp_path / "f", hwmon="1") == {"alijannite": True}


def test_laite_joka_ei_kerro_mitaan(tmp_path):
    assert Y.lue_laite(tmp_path) == {}
    assert _laite(tmp_path / "a", "45000", laji="iwlwifi_1") == {}                      # muun osan lämpö ei ole suorittimen
    assert _laite(tmp_path / "b", "virhe", "ei") == {}
    m, _ = mittari()
    asyncio.run(m.kierros())
    assert "laite" not in m.tiedot()


def test_tunnin_korkein_lampo():
    lammot = iter([84.0, 61.0, 60.0])
    m, k = mittari(laite=lambda: {"lampo_c": next(lammot), "hidastettu": False})
    asyncio.run(m.kierros())
    k.t += 60
    asyncio.run(m.kierros())
    assert m.tiedot()["laite"] == {"lampo_c": 61.0, "lampo_max_c": 84.0, "hidastettu": False}
    k.t += 3600
    asyncio.run(m.kierros())
    assert m.tiedot()["laite"]["lampo_max_c"] == 60.0


def test_virhesivusta_jaa_http_koodi_mutta_ei_sisaltoa():
    for runko, status, odotus in (([b"<html>salainen ", b"502</html>"], 502, "HTTP 502, vastaus ei ole JSONia"), ([], 200, "HTTP 200, vastaus on tyhjä"),
                                  ([b" ", b" "], 200, "HTTP 200, vastaus on tyhjä"), ([b"\xff\xfe{"], 200, "HTTP 200, vastaus ei ole JSONia")):
        v = Vastaus(runko)
        v.status = status
        try:
            asyncio.run(mittari()[0].json(v))
        except Y.VastausVirhe as e:
            assert str(e) == odotus and e.__suppress_context__
        else:
            raise AssertionError("virhe katosi")
