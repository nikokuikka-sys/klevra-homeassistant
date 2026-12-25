"""🌡 Laitteen mittarit: oikeat luvut, ei tunnisteita, harva lähetys ja etäpysäytys."""
import asyncio
import importlib.util
import json
import pathlib
import time

_J = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra"
_s = importlib.util.spec_from_file_location("laitemittari", _J / "laitemittari.py")
L = importlib.util.module_from_spec(_s)
_s.loader.exec_module(L)

CPUINFO = "processor\t: 0\nmodel name\t: ARMv7\nHardware\t: BCM2711\nRevision\t: c03114\nSerial\t\t: 10000000abcdef99\nModel\t\t: Raspberry Pi 4 Model B Rev 1.4\n"
PI = {"sys/class/thermal/thermal_zone0/type": "cpu-thermal", "sys/class/thermal/thermal_zone0/temp": "83276", "sys/devices/platform/soc/soc:firmware/get_throttled": "80008",
      "proc/cpuinfo": CPUINFO, "proc/meminfo": "MemTotal:        4000000 kB\nMemFree: 1 kB\nMemAvailable:    1000000 kB\n", "proc/loadavg": "1.00 2.00 3.00 1/200 999", "proc/stat": "cpu 1 2 3\nbtime 1766600000\n"}
OK = {"alijannite": False, "alijannite_ollut": False, "hidastettu": False, "hidastettu_ollut": False}


def laite(juuri, tiedostot):
    for p, a in tiedostot.items():
        (juuri / p).parent.mkdir(parents=True, exist_ok=True)
        (juuri / p).write_text(a + "\n")
    return juuri


def test_raspberry(tmp_path, monkeypatch):
    monkeypatch.setattr(L.os, "cpu_count", lambda: 4)
    t = L.lue(None, laite(tmp_path, PI))
    assert t == {"lampo_c": 83.3, **OK, "hidastettu": True, "hidastettu_ollut": True, "muisti_pros": 75, "muisti_gt": 4.1, "kuorma_5min": 0.5, "kaynnistyi": 1766599980, "malli": "Raspberry Pi 4 Model B"}
    assert "abcdef99" not in json.dumps(t) and "c03114" not in json.dumps(t)


def test_mallit(tmp_path):
    for i, (a, b) in enumerate((("Raspberry Pi 4 Model B Rev 1.4\0", "Raspberry Pi 4 Model B"), ("Raspberry Pi Compute Module 4 Rev 1.1", "Raspberry Pi Compute Module 4"), ("Raspberry Pi 400 Rev 1.0", "Raspberry Pi 400"),
                               ("Raspberry Pi 5 Model B Rev 1.0", "Raspberry Pi 5 Model B"), ("Oma kone sarja 123", None), ("Raspberry Pi 4 Serial: 1000-99", None), ("", None))):
        assert L.malli(laite(tmp_path / str(i), {"proc/device-tree/model": a})) == b, a


def test_virran_bitit(tmp_path):
    def v(n, b):
        return L.lue(None, laite(tmp_path / n, {"sys/devices/platform/soc/soc:firmware/get_throttled": b}))
    assert v("a", "50005") == {k: True for k in OK} and v("b", "10000") == {**OK, "alijannite_ollut": True} and v("c", "20002") == OK
    assert L.lue(None, laite(tmp_path / "d", {"sys/class/hwmon/hwmon1/name": "rpi_volt", "sys/class/hwmon/hwmon1/in0_lcrit_alarm": "1"})) == {"alijannite": True}


def test_muu_laite_ja_rikkinaiset_tiedostot(tmp_path):
    assert L.lue(None, tmp_path) == {}
    assert L.lue(None, laite(tmp_path / "x86", {"sys/class/thermal/thermal_zone0/type": "acpitz", "sys/class/thermal/thermal_zone0/temp": "27800", "sys/class/thermal/thermal_zone1/type": "x86_pkg_temp",
                                                "sys/class/thermal/thermal_zone1/temp": "51000"})) == {"lampo_c": 51.0}
    assert L.lue("/ei/ole", laite(tmp_path / "r", {k: "roskaa:x" for k in PI})) == {}
    assert set(L.lue(str(tmp_path), tmp_path)) == {"levy_vapaa_pros", "levy_vapaa_gt"}


def mittari(luvut):
    k = {"t": 1_766_660_000.0}

    async def ajo(f, *a):
        return f(*a)

    return L.Laitemittari(ajo, "/", 1_766_650_000, lue=lambda _k: dict(luvut), aika=lambda: k["t"]), k


def test_vuorokauden_korkein_liukuu():
    luvut = {"lampo_c": 84.0}
    m, k = mittari(luvut)
    alku = k["t"]
    asyncio.run(m.kierros())
    luvut["lampo_c"] = 60.0
    for _ in range(140):
        k["t"] += 600
        asyncio.run(m.kierros())
    assert m.arvot["lampo_vrk_max_c"] == 84.0 and m.arvot["vrk_alku"] == int(alku) and m.arvot["luettu"] == int(k["t"]) and m.arvot["ha_kaynnistyi"] == 1_766_650_000
    for _ in range(10):
        k["t"] += 600
        asyncio.run(m.kierros())
    assert m.arvot["lampo_vrk_max_c"] == 60.0 and m.arvot["vrk_alku"] == int(k["t"] - 86400) and len(m._lokerot) <= 146


def test_lahetys_vain_muutoksesta_tai_viiden_minuutin_valein():
    luvut = {"lampo_c": 60.0, "alijannite": False, "muisti_pros": 40}
    m, k = mittari(luvut)
    y = {"linkki": {"vaihdot": 1, "virheet": 0}, "hairiot": [], "laite": {"pysahdyksia_h": 0}}
    asyncio.run(m.kierros())
    s = m.lahteva("a", y)
    assert s["laite"]["lampo_c"] == 60.0 and s["laite"]["pysahdyksia_h"] == 0 and s["linkki"]["vaihdot"] == 1
    assert m.lahteva("a", y) is None and m.lahteva("b", y) is not None          # toinen silta saa omansa
    luvut.update(lampo_c=61.9, muisti_pros=49)
    asyncio.run(m.kierros())
    assert m.lahteva("a", {**y, "linkki": {"vaihdot": 1, "virheet": 9}}) is None
    for muutos in ({"lampo_c": 62.1}, {"alijannite": True}, {"muisti_pros": 60}):
        luvut.update(muutos)
        asyncio.run(m.kierros())
        assert m.lahteva("a", y) is not None and m.lahteva("a", y) is None, muutos
    assert m.lahteva("a", {**y, "linkki": {"vaihdot": 2, "virheet": 0}}) is not None
    y["linkki"]["vaihdot"] = 2
    assert m.lahteva("a", {**y, "hairiot": [{"t": 1, "laji": "virhe"}]}) is not None
    k["t"] += 299
    assert m.lahteva("a", {**y, "hairiot": [{"t": 1, "laji": "virhe"}]}) is None
    k["t"] += 1
    assert m.lahteva("a", {**y, "hairiot": [{"t": 1, "laji": "virhe"}]}) is not None
    m.unohda("a")
    assert m.lahteva("a", y) is not None


def test_etapysaytys():
    m, _ = mittari({"lampo_c": 60.0})
    kutsuja = []
    m.kuuntelijat.append(lambda: kutsuja.append(1))
    asyncio.run(m.kierros())
    m.aseta_pois(True)
    luku, lukuja = m._lue, []
    m._lue = lambda k: lukuja.append(1) or luku(k)
    asyncio.run(m.kierros())
    assert not lukuja and m.arvot == {} and m.lahteva("a", {"linkki": {}}) is None and len(kutsuja) == 2
    m.aseta_pois(False)
    asyncio.run(m.kierros())
    assert m.lahteva("a")["laite"]["lampo_c"] == 60.0


def test_oma_kuorma_alle_puoli_prosenttia():
    t = time.process_time()
    for _ in range(50):
        L.lue("/")
    assert (time.process_time() - t) / 50 / L.LUKUVALI_S < 0.0005      # kymmenesosa tavoitteesta: Raspberry on hitaampi


def test_vain_luvatut_kentat(tmp_path):
    luvatut = {"lampo_c", "lampo_vrk_max_c", "vrk_alku", "luettu", *OK, "malli", "muisti_pros", "muisti_gt", "levy_vapaa_pros", "levy_vapaa_gt", "kuorma_5min", "kaynnistyi", "ha_kaynnistyi"}

    async def ajo(f, *a):
        return f(*a)

    m = L.Laitemittari(ajo, str(tmp_path), 1, lue=lambda k: L.lue(k, laite(tmp_path, PI)))
    asyncio.run(m.kierros())
    assert set(m.arvot) == luvatut


def test_levyn_tyyppi(tmp_path):
    def tyyppi(n, lahde, **tiedostot):
        rivi = f"1 0 8:1 / / rw - overlay overlay rw\n36 25 179:8 /supervisor/homeassistant /config rw,noatime - ext4 {lahde} rw\n40 25 0:1 / /config/x rw - tmpfs tmpfs rw"
        return L._levytyyppi(laite(tmp_path / n, {"proc/self/mountinfo": rivi, **tiedostot}), "/config")
    assert tyyppi("a", "/dev/mmcblk0p8", **{"sys/class/block/mmcblk0/device/type": "SD"}) == {"levy_tyyppi": "sd"}
    assert tyyppi("b", "/dev/mmcblk0p8", **{"sys/class/block/mmcblk0/device/type": "MMC"}) == {"levy_tyyppi": "emmc"}
    assert tyyppi("c", "/dev/nvme0n1p8") == {"levy_tyyppi": "nvme"} and tyyppi("d", "/dev/sda8") == {} and tyyppi("e", "overlay") == {}
    (tmp_path / "f/sys/class/block").mkdir(parents=True)
    (tmp_path / "f/sys/devices/usb1/sda").mkdir(parents=True)
    (tmp_path / "f/sys/class/block/sda").symlink_to(tmp_path / "f/sys/devices/usb1/sda")
    assert tyyppi("f", "/dev/sda8") == {"levy_tyyppi": "usb"}


def test_jumiutunut_levy_varaa_yhden_saikeen(monkeypatch):
    import concurrent.futures
    import threading
    auki, lukuja = threading.Event(), []
    monkeypatch.setattr(L, "lue", lambda _k: (lukuja.append(1), auki.wait(5), {"lampo_c": 50.0})[2])

    async def aja():
        silmukka = asyncio.get_running_loop()
        with concurrent.futures.ThreadPoolExecutor(8) as p:
            m = L.Laitemittari(lambda f, *a: silmukka.run_in_executor(p, f, *a), "/")
            eka = asyncio.ensure_future(m.kierros())
            await asyncio.sleep(0.05)
            for _ in range(6):
                await asyncio.wait_for(m.kierros(), 1)          # palaa heti
            assert len(lukuja) == 1 and m.arvot == {}
            auki.set()
            await eka
            assert m.arvot["lampo_c"] == 50.0
            await m.kierros()
            assert len(lukuja) == 2
    asyncio.run(aja())


def test_prosessorin_kaytto_kahden_luvun_erotuksesta(tmp_path):
    assert L._prosessori(laite(tmp_path / "a", {"stat": "cpu  100 0 50 800 50 0 0 0 999 999\ncpu0 1 1 1 1 1\n"})) == {"_suoritin": (150, 1000)}
    assert L._prosessori(laite(tmp_path / "b", {"stat": "cpu 1 2 3\n"})) == {} and L._prosessori(tmp_path / "c") == {}
    luvut = {}
    m, _k = mittari(luvut)
    saatu = []
    for uusi in ({"_suoritin": (150, 1000)}, {"_suoritin": (400, 2000)}, {"_suoritin": (10, 100)}, {}, {"_suoritin": (20, 200)}):
        luvut.clear()
        luvut.update(uusi)
        asyncio.run(m.kierros())
        saatu.append(m.arvot.get("prosessori_pros"))
        assert "_suoritin" not in m.arvot
    assert saatu == [None, 25, None, None, None]      # laite käynnistyi tai luku puuttui: ei arvata
