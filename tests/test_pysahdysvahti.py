"""🧊 Pysähdyksen syy: integraatio, funktio ja odotuksen laji kutsupinosta. Aito säie ja aito silmukka."""
import asyncio
import importlib.util
import pathlib
import sys
import threading
import time
import types

JUURI = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra"


def lataa(nimi):
    s = importlib.util.spec_from_file_location(nimi, JUURI / f"{nimi}.py")
    m = importlib.util.module_from_spec(s)
    s.loader.exec_module(m)
    return m


P = lataa("pysahdysvahti")
Y = lataa("yhteysmittari")


def test_tekija_on_lahin_integraatio_ei_ydin():
    T = P.tekija
    assert T([("ssl", "read"), ("urllib3.connection", "recv"), ("PyViCare.PyViCareService", "getProperty"), ("homeassistant.components.vicare.sensor", "update"), ("homeassistant.core", "x")]) == {"integraatio": "vicare", "moduuli": "ssl", "funktio": "update"}
    assert T([("time", "sleep"), ("custom_components.lksystems.pylksystems", "login"), ("asyncio.events", "_run")])["integraatio"] == "lksystems"
    assert T([("sqlalchemy.engine.default", "do_execute"), ("threading", "run")]) == {"integraatio": None, "moduuli": "sqlalchemy", "funktio": "do_execute"}
    assert T([("asyncio.base_events", "_run_once")]) == {"integraatio": None, "moduuli": "asyncio.base_events", "funktio": "_run_once"} and T([]) is None
    # Vain koodin nimiä: ei polkuja, osoitteita eikä muuta tekstiä
    assert T([("custom_components.x", "f 192.168.1.2/å")])["funktio"] == "f192.168.1.2" and len(T([("a" * 200, "b" * 200)])["funktio"]) == 60


def test_odotuksen_laji():
    L, ssl, tyhja = P.odotuksen_laji, [("ssl", "read")], [("jokin", "f")]
    assert L("R", 0.9, ssl) == "suoritin" and L("D", 0.1, tyhja) == "levy" and L("S", 0.0, ssl) == "verkko"
    assert L("S", 0.0, [("sqlalchemy.engine.default", "do_execute")]) == "levy" and L("S", 0.0, [("threading", "wait")]) == "lukko"
    assert L("S", 0.0, tyhja) == "odotus" and L(None, None, tyhja) == "odotus" and L("R", None, tyhja) == "suoritin"


def moduuli(nimi, koodi):
    m = types.ModuleType(nimi)
    exec(compile(koodi, "x", "exec"), m.__dict__)  # noqa: S102 — testin oma koodi
    return m


VIEKAS = moduuli("custom_components.viekas.api", "import time\ndef nuku(s):\n    time.sleep(s)\ndef laske(s):\n    a = time.monotonic()\n    while time.monotonic() - a < s:\n        sum(range(200))\n")


def aja(teko, muualla=None):
    """Aito silmukka, joka tukkeutuu `teko`on."""
    async def koe():
        m = Y.Yhteysmittari(linkki=lambda: ({}, None), alku=-1000.0, vahti=P.Pysahdysvahti())
        t = asyncio.create_task(m.seuraa())
        await asyncio.sleep(1.2)
        if muualla:
            threading.Thread(target=muualla, daemon=True).start()
        teko()
        await asyncio.sleep(1.6)
        d, saie = m.tiedot(), m.vahti._saie
        t.cancel()
        await asyncio.gather(t, return_exceptions=True)
        saie.join(3)
        assert not saie.is_alive()      # purku pysäyttää säikeen
        return d
    return asyncio.run(koe())


def test_nukkuva_integraatio_loytyy():
    d = aja(lambda: VIEKAS.nuku(4.5))
    assert d["laite"]["pysahdyksia_h"] == 1 and len(d["syyt"]) == 1
    s = d["syyt"][0]
    assert (s["integraatio"], s["funktio"], s["laji"], s["saie"], s["kpl"]) == ("viekas", "nuku", "odotus", "silmukka", 1) and 4 < s["pisin_s"] < 6
    assert d["hairiot"][-1]["syy"]["osuus"] == 100


def test_laskeva_integraatio_loytyy():
    s = aja(lambda: VIEKAS.laske(5))["syyt"][0]
    assert (s["integraatio"], s["funktio"], s["laji"]) == ("viekas", "laske", "suoritin")


def test_terve_silmukka_ei_kerro_mitaan_eika_ota_pinoja():
    def kielletty():
        raise AssertionError("pinoja ei lueta, kun silmukka etenee")

    async def koe():
        v = P.Pysahdysvahti(pinot=kielletty)
        m = Y.Yhteysmittari(linkki=lambda: ({}, None), alku=-1000.0, vahti=v)
        t = asyncio.create_task(m.seuraa())
        await asyncio.sleep(3.2)
        v.katso()
        t.cancel()
        await asyncio.gather(t, return_exceptions=True)
        return m.tiedot()
    d = asyncio.run(koe())
    assert "syyt" not in d and d["laite"]["pysahdyksia_h"] == 0


def test_taustasaie_joka_vie_suorittimen():
    """Silmukka odottaa vuoroaan, koska toinen säie laskee: syy on toinen säie."""
    k = {"t": 0.0}
    tid, ident = 77, threading.get_ident()
    kay, loppu = threading.Event(), threading.Event()
    tausta = threading.Thread(target=lambda: (kay.set(), loppu.wait(5)), daemon=True)
    tausta.start()
    kay.wait(2)
    luvut = {threading.get_native_id(): ["S", 0], tausta.native_id: ["R", 0]}
    v = P.Pysahdysvahti(kello=lambda: k["t"], saikeet=lambda: {a: tuple(b) for a, b in luvut.items()}, pinot=sys._current_frames)
    v.syke()
    v._native = tid
    luvut[tid] = ["S", 0]
    assert v._ident == ident
    for _ in range(4):
        k["t"] += 2.5
        luvut[tausta.native_id][1] += 240
        v.katso()
    loppu.set()
    assert v.ota()["saie"] == "tausta" and v.ota() is None


def test_koko_ohjelma_seisoi():
    v = P.Pysahdysvahti()
    v._jumi = (20.0, 0.05)
    assert v.ota()["laji"] == "kone"
    v._jumi = (20.0, 0.97)
    y = v.ota()
    assert y["laji"] == "suoritin" and y["saie"] == "kaikki" and y["integraatio"] is None


def test_kaynnistys_erikseen_ja_ryhmittely():
    k = {"t": 1000.0}
    syy = {"integraatio": "vicare", "moduuli": "ssl", "funktio": "update", "laji": "verkko", "saie": "silmukka", "osuus": 90, "naytteita": 10}

    async def ajo(f, *a):
        return f(*a)

    vahti = types.SimpleNamespace(ota=lambda: syy, pois=False)
    m = Y.Yhteysmittari(ajo, lambda: ({}, None), kello=lambda: k["t"], aika=lambda: k["t"] + 1.7e9, alku=1000.0, vahti=vahti)
    k["t"] = 1100.0
    asyncio.run(m.kierros(12.0))
    d = m.tiedot()
    assert d["laite"] == {"pysahdyksia_h": 0, "pysahdyksia_vrk": 0, "pysahdyksia_alussa": 1} and "syyt" not in d and d["hairiot"][-1]["kaynnistys"] is True
    for t, v in ((1400.0, 20.0), (1800.0, 28.0)):
        k["t"] = t
        asyncio.run(m.kierros(v))
    vahti.ota = lambda: None
    k["t"] = 1900.0
    asyncio.run(m.kierros(3.0))
    d = m.tiedot()
    assert d["laite"]["pysahdyksia_h"] == 3 and d["syyt"][0] == {"integraatio": "vicare", "moduuli": "ssl", "funktio": "update", "laji": "verkko", "saie": "silmukka", "kpl": 2, "yht_s": 48.0, "pisin_s": 28.0, "viimeksi": 1700001800}
    assert "integraatio" not in d["syyt"][1] and d["syyt"][1]["kpl"] == 1


def test_oma_kuorma_on_olematon():
    v = P.Pysahdysvahti()
    v.syke()
    a = time.process_time()
    for _ in range(1000):
        v._viime = v._kello()
        v.katso()
    assert (time.process_time() - a) / 1000 < 0.0005      # sekunnin välein: alle 0,05 % yhdestä ytimestä


def test_sama_mittari_uudelleen():
    """Pääkoodari 2 25.12.2026: tauko käynnistysten välissä ei ole pysähdys, ja uusi säie käynnistyy, vaikka vanha on vasta lopettamassa."""
    async def koe():
        m = Y.Yhteysmittari(linkki=lambda: ({}, None), alku=-1000.0, vahti=P.Pysahdysvahti())
        t = asyncio.create_task(m.seuraa())
        await asyncio.sleep(0.2)
        t.cancel()
        await asyncio.gather(t, return_exceptions=True)
        await asyncio.sleep(2.6)
        t = asyncio.create_task(m.seuraa())
        await asyncio.sleep(1.3)
        tauko = m.tiedot()["laite"]["pysahdyksia_h"]
        t.cancel()
        await asyncio.gather(t, return_exceptions=True)
        t = asyncio.create_task(m.seuraa())      # heti perään
        await asyncio.sleep(1.2)
        VIEKAS.nuku(4.5)
        await asyncio.sleep(1.3)
        d = m.tiedot()
        t.cancel()
        await asyncio.gather(t, return_exceptions=True)
        return tauko, d
    tauko, d = asyncio.run(koe())
    assert tauko == 0 and d["laite"]["pysahdyksia_h"] == 1 and d["syyt"][0]["integraatio"] == "viekas"
