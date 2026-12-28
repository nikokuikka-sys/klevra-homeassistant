"""Oikea D-Bus, oikea PulseAudio (samat moduulit kuin Home Assistantin plugin-audio) ja oikea aiosendspin-palvelin.
Vain Bluetooth-radio on tynkä."""

import asyncio
import array
import fcntl
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import aiohttp
import pytest
from aiohttp import web

sys.path.insert(0, str(Path(__file__).parent.parent / "klevra_kaiuttimet"))
sys.path.insert(0, str(Path(__file__).parent))

from tynka_bluez import TynkaBluez  # noqa: E402

from kaiuttimet import palvelu as palvelu_moduuli  # noqa: E402
from kaiuttimet.palvelu import Asetukset, Palvelu  # noqa: E402
from kaiuttimet.rajapinta import sovellus  # noqa: E402

AVAIN = "testiavain-" + "x" * 32


def vapaa_portti():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(autouse=True)
def vuoro(request):
    """Äänen ehjyyttä mittaavat testit saavat koneen yksin. Testin Bluetooth-malli on säie: kun rinnakkaiset testit vievät suorittimen,
    se jää itse jälkeen, ja ehjä ääni näyttää rikkinäiseltä. Lukko on yhteinen myös erikseen käynnistetyille ajoille."""
    with open(Path(tempfile.gettempdir()) / "kaiuttimet-testit.lock", "a") as f:
        fcntl.flock(f, fcntl.LOCK_EX if request.node.get_closest_marker("yksin") else fcntl.LOCK_SH)
        yield


@pytest.fixture(scope="session", autouse=True)
def palvelimet(tmp_path_factory):
    for ohjelma in ("dbus-daemon", "pulseaudio", "pactl", "parec"):
        if not shutil.which(ohjelma):
            pytest.exit(f"{ohjelma} puuttuu: apt-get install dbus pulseaudio pulseaudio-utils", 1)
    k = tmp_path_factory.mktemp("palvelimet")
    (k / "vayla.conf").write_text(f"""<!DOCTYPE busconfig PUBLIC "-//freedesktop//DTD D-Bus Bus Configuration 1.0//EN"
 "http://www.freedesktop.org/standards/dbus/1.0/busconfig.dtd"><busconfig><listen>unix:path={k}/dbus</listen>
 <policy context="default"><allow send_destination="*" eavesdrop="true"/><allow eavesdrop="true"/><allow own="*"/><allow user="*"/></policy></busconfig>""")
    dbus = subprocess.Popen(["dbus-daemon", f"--config-file={k}/vayla.conf", "--nofork"])
    ymp = {**os.environ, "HOME": str(k), "XDG_RUNTIME_DIR": str(k), "PULSE_RUNTIME_PATH": str(k / "pulse"), "DBUS_SYSTEM_BUS_ADDRESS": "unix:path=/ei"}
    moduulit = [f"module-native-protocol-unix auth-anonymous=1 socket={k}/pulse.sock", "module-device-restore", "module-stream-restore",
                "module-switch-on-connect", "module-always-sink"]
    pulse = subprocess.Popen(["pulseaudio", "-n", "--daemonize=no", "--exit-idle-time=-1", "--log-level=error",
                              *[x for m in moduulit for x in ("-L", m)]], env=ymp, stderr=subprocess.DEVNULL)
    os.environ["DBUS_SYSTEM_BUS_ADDRESS"] = f"unix:path={k}/dbus"
    os.environ["PULSE_SERVER"] = f"unix:{k}/pulse.sock"
    for _ in range(100):
        if (k / "dbus").exists() and subprocess.run(["pactl", "info"], capture_output=True).returncode == 0:
            break
        time.sleep(0.1)
    yield
    pulse.terminate()
    dbus.terminate()


@pytest.fixture
async def bluez():
    b = await TynkaBluez().kaynnista()
    yield b
    b.sulje()


class Talo:
    """Käynnissä oleva lisäosa HTTP:n takana."""

    def __init__(self, data, ma, **a):
        self.asetukset = Asetukset(data=data, ma_osoite=ma, avain=AVAIN, isanta="127.0.0.1", portti=vapaa_portti(),
                                   **{"ingress": ("127.0.0.1",), "sisaverkko": "127.0.0.0/30", "omat": ("127.0.0.1",), **a})
        self.osoite = f"http://127.0.0.1:{self.asetukset.portti}"

    async def auki(self):
        self.p = Palvelu(self.asetukset)
        await self.p.kaynnista()
        self.ajaja = web.AppRunner(sovellus(self.p), access_log=None)
        await self.ajaja.setup()
        await web.TCPSite(self.ajaja, "127.0.0.1", self.asetukset.portti).start()
        self.http = aiohttp.ClientSession()
        return self

    async def kiinni(self):
        await self.http.close()
        await self.ajaja.cleanup()
        await self.p.sulje()

    async def __call__(self, tapa, polku, json=None, **kw):
        if tapa != "GET" and json is None and "data" not in kw:
            json = {}
        async with self.http.request(tapa, f"{self.osoite}/api/v1/{polku}", json=json, **kw) as v:
            return v.status, await v.json()

    async def valmis(self, vastaus, aikaraja=25):
        koodi, o = vastaus
        assert koodi == 202, o
        for _ in range(int(aikaraja * 10)):
            _k, o = await self("GET", f"tehtavat/{o['tehtava']['id']}")
            if o["tehtava"]["tila"] != "kaynnissa":
                return o["tehtava"]
            await asyncio.sleep(0.1)
        raise AssertionError("tehtävä ei valmistunut")

    async def lisaa(self, k, nimi, huone="", sovitin=None, **o):
        # Haku lyhennetään testissä: sama koodi, vähemmän sekunteja.
        t = self.p.hae(1, sovitin)
        await t.ajo
        t = await self.valmis(await self("POST", "kaiuttimet", {"osoite": k.osoite, "nimi": nimi, "huone": huone, **o}))
        assert t["tila"] == "valmis", t
        return t["tulos"]["kaiutin"]

    async def kaiutin(self, tunnus):
        return (await self("GET", f"kaiuttimet/{tunnus}"))[1]["kaiutin"]


async def odota(ehto, aikaraja=15, mita="ehto"):
    loppu = time.monotonic() + aikaraja
    while time.monotonic() < loppu:
        r = ehto()
        if asyncio.iscoroutine(r):
            r = await r
        if r:
            return r
        await asyncio.sleep(0.05)
    raise AssertionError(f"ei toteutunut: {mita}")


@pytest.fixture
async def talo(tmp_path, bluez):
    t = await Talo(tmp_path / "data", f"ws://127.0.0.1:{vapaa_portti()}/sendspin").auki()
    yield t
    await t.kiinni()


class Kuuntelija:
    """Nauhoittaa, mitä kaiuttimesta oikeasti tulee (nielun monitori)."""

    def __init__(self, k):
        self.nielu, self.moduuli = k.nielu, k.moduuli

    async def __aenter__(self):
        self.pros = await asyncio.create_subprocess_exec("parec", "-d", f"{self.nielu}.monitor", "--format=s16le", "--rate=48000", "--channels=1",
                                                         "--latency-msec=20", stdout=asyncio.subprocess.PIPE)
        self.data = bytearray()
        self.luku = asyncio.create_task(self._lue())
        await odota(lambda: len(self.data) > 0, 5, "nauhoitus alkaa")
        return self

    async def _lue(self):
        while pala := await self.pros.stdout.read(4096):
            self.data += pala

    async def __aexit__(self, *_):
        if self.pros.returncode is None:
            self.pros.terminate()
        await self.pros.wait()
        await self.luku

    def huippu(self, alku=0):
        d = self.data[alku:]
        d = d[:len(d) - len(d) % 2]
        return max((abs(x) for x in array.array("h", bytes(d))), default=0)

    def kesto_yli(self, taso, alku=0):
        """Sekuntia, joiden aikana 10 ms ikkunan huippu ylittää tason."""
        a = array.array("h", bytes(self.data[alku:len(self.data) - len(self.data) % 2]))
        return sum(0.01 for i in range(0, len(a) - 480, 480) if max(abs(x) for x in a[i:i + 480]) > taso)


@pytest.fixture(autouse=True)
def nopeat_yritykset(monkeypatch):
    monkeypatch.setattr(palvelu_moduuli, "YRITYSVALIT", (1, 2, 4))


@pytest.fixture(autouse=True)
def paiva(monkeypatch):
    """Kuulutuksen oletustaso riippuu kellosta: testit ajetaan päivällä, ellei testi sano muuta."""
    from kaiuttimet import kuulutus

    monkeypatch.setattr(kuulutus, "_tunti", lambda: 12)
