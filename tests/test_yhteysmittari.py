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


def mittari(vaihdot=lambda: 3, vastaa=True):
    k = Kello()

    async def ajo(f):
        return f()

    async def reititin(ip):
        assert ip == "192.168.4.1"
        return vastaa() if callable(vastaa) else vastaa

    m = Y.Yhteysmittari(ajo=ajo, linkki=lambda: ({"vaihdot": vaihdot(), "nopeus": 1000}, "192.168.4.1"), vastaa=reititin, kello=k, alku=-1000.0, aika=lambda: 1_800_000_000 + k.t)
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


def test_pysahdykset_tunnissa_ja_etapysaytys():
    m, k = mittari()
    for v in (3, 7.24, 4):
        asyncio.run(m.kierros(v))
    assert m.tiedot()["laite"] == {"pysahdyksia_h": 3, "pysahdyksia_vrk": 3, "pysahdys_pisin_s": 7.2, "verkko_katkot_vrk": 0}
    k.t += 3700
    assert m.tiedot()["laite"] == {"pysahdyksia_h": 0, "pysahdyksia_vrk": 3, "verkko_katkot_vrk": 0}
    k.t += 86400
    assert m.tiedot()["laite"] == {"pysahdyksia_h": 0, "pysahdyksia_vrk": 0, "verkko_katkot_vrk": 0}
    m.aseta_pois(True)
    asyncio.run(m.kierros(9))
    m._lisaa("virhe", 5)
    assert m.tiedot()["hairiot"] == [] and m.tiedot()["laite"]["pysahdyksia_vrk"] == 0
    m.aseta_pois(False)
    asyncio.run(m.kierros(9))
    assert m.tiedot()["laite"]["pysahdyksia_h"] == 1


def test_verkon_katkot_vuorokaudessa():
    luvut = iter([9, 11, 11, 14, 14])
    m, k = mittari(vaihdot=lambda: next(luvut))
    katkot = []
    for _ in range(4):
        asyncio.run(m._paivita_linkki())
        katkot.append(m.tiedot()["laite"]["verkko_katkot_vrk"])
        k.t += 3600
    assert katkot == [0, 1, 1, 3]          # 9 oli ennen mittausta; 5 muutosta = kolmas katko on kesken
    k.t += 86400
    assert m.tiedot()["laite"]["verkko_katkot_vrk"] == 0
