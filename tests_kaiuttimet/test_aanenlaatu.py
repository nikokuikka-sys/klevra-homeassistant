"""Musiikki on ehjä, vaikka Bluetooth lukee ääntä ryöppyinä ja sen viive heiluu (0.1.4: 0.1.3 rutisi 40 kertaa sekunnissa)."""

import array
import asyncio
import ctypes
import fcntl
import math
import os
import random
import re
import threading
import time

import pytest
from conftest import odota
from kaiuttimet import toisto
from kaiuttimet.aani import AaniVirhe, Virta
from kaiuttimet.pito import Pito
from kaiuttimet.toisto import Aikajana, Jono, Toistin
from test_soitin import koti, liitetty  # noqa: F401
from tynka_bluez import Kaiutin, pactl

HZ, T = 997, 48000
pytestmark = pytest.mark.yksin


def nyt():
    return time.monotonic_ns() // 1000


class BtMalli:
    """Bluetooth-nielun malli: PulseAudio kirjoittaa putkeen, ja kaiutin lukee sitä omassa kellossaan epätasaisina ryöppyinä.
    `putki` tavuina = kaiuttimen oma puskuri, `ryoppy` = lukuväli ms, `ppm` = kellon virhe, `katko` = (hetki s, kesto ms)."""

    def __init__(self, kansio, nimi, putki=32768, ryoppy=(5, 60), ppm=0, katko=None):
        self.nimi, self.ryoppy, self.nopeus, self.katko = nimi, ryoppy, 1 + ppm / 1e6, katko
        self.moduuli = pactl("load-module", "module-pipe-sink", f"sink_name={nimi}", f"file={kansio}/{nimi}", f"rate={T}", "channels=2", "format=s16le")
        self.fd = os.open(f"{kansio}/{nimi}", os.O_RDONLY | os.O_NONBLOCK)
        fcntl.fcntl(self.fd, 1031, putki)          # F_SETPIPE_SZ
        self.nauha, self.seis = bytearray(), False
        self.saie = threading.Thread(target=self._lue, daemon=True)
        self.saie.start()

    def _lue(self):
        sattuma, luettu = random.Random(self.nimi), 0
        self.alku = time.monotonic()
        while not self.seis:
            time.sleep(sattuma.uniform(*self.ryoppy) / 1000)
            if self.katko and time.monotonic() - self.alku > self.katko[0]:
                time.sleep(self.katko[1] / 1000)
                self.katko = None
            pitaa = int((time.monotonic() - self.alku) * T * self.nopeus) * 4 - luettu
            osat, raja = b"", time.monotonic() + 0.05
            while len(osat) < pitaa and time.monotonic() < raja:
                try:
                    osat += os.read(self.fd, pitaa - len(osat))
                except BlockingIOError:
                    time.sleep(0.001)
            self.nauha += osat + bytes(pitaa - len(osat))
            luettu += pitaa

    def sulje(self):
        self.seis = True
        self.saie.join()
        os.close(self.fd)
        pactl("unload-module", self.moduuli)

    def naytteet(self, alkaen=None):
        a = array.array("h", bytes(self.nauha[:len(self.nauha) // 4 * 4]))[::2]
        return a[int((alkaen - self.alku) * T):] if alkaen else a

    def viive_ms(self, alku, ehto):
        """Montako millisekuntia hetkestä `alku` siihen, kun 10 ms ikkunan huippu täyttää ehdon."""
        x = self.naytteet(alku)
        return next((i // 48 for i in range(0, len(x) - 480, 48) if ehto(max(map(abs, x[i:i + 480])))), 9999)


def napsahdukset(x, raja=600):
    """Kohdat, joissa siniaalto ei jatku ehjänä. Puhdas sini toteuttaa x[n] = 2cos(w)·x[n−1] − x[n−2]."""
    k, n, viim = 2 * math.cos(2 * math.pi * HZ / T), 0, -T
    for i in range(2, len(x)):
        if abs(x[i] - k * x[i - 1] + x[i - 2]) > raja:
            if i - viim > 96:
                n += 1
            viim = i
    return n


@pytest.fixture
def soita(tmp_path):
    """Soittaa samaa ääntä kaikkiin nieluihin oikealla Toistimella ja oikealla PulseAudiolla."""
    kaikki = []

    async def soita(*nielut, pulssit=False, ennen=None):
        ns = [BtMalli(tmp_path, f"bt_{os.getpid()}_{i}_{time.monotonic_ns()}", **n) for i, n in enumerate(nielut)]
        ts = [Toistin(n.nimi, nyt, lambda a: a) for n in ns]
        if ennen:
            ennen(ns)
            await asyncio.sleep(2)
        t0 = nyt() + 900_000
        for n, t in zip(ns, ts):
            t.nielu = n.nimi
            t.aloita(T, 2)

        async def syota():
            k = 0
            while True:
                while t0 + k * 25_000 < nyt() + 1_500_000:
                    pala = array.array("h")
                    for i in range(k * 1200, (k + 1) * 1200):
                        v = 16000 * (i % T < 240) if pulssit else int(16000 * math.sin(2 * math.pi * HZ * i / T))
                        pala.extend((v, v))
                    for t in ts:
                        t.lisaa(t0 + k * 25_000, pala.tobytes())
                    k += 1
                await asyncio.sleep(0.02)
        kaikki.append((ns, ts, asyncio.create_task(syota())))
        return ns, ts, t0
    yield soita
    for ns, ts, tyo in kaikki:
        tyo.cancel()
        for t in ts:
            t.sulje()
            t._saie.join(2)
        for n in ns:
            n.sulje()


async def test_kaksi_kaiutinta_soi_rutisematta(soita):
    ns, ts, _ = await soita(dict(putki=16384, ryoppy=(5, 45), ppm=80), dict(putki=65536, ryoppy=(10, 110), ppm=-80))
    await asyncio.sleep(4)
    alku = time.monotonic()
    await asyncio.sleep(6)
    for n, t in zip(ns, ts):
        x = n.naytteet(alku)
        assert max(map(abs, x)) > 15000
        assert napsahdukset(x) <= 3, "ääni rutisee"
        m = t.mittaus()
        assert (m["hypyt_min"] <= 1, m["tyhjenemiset_min"], t.patkii()) == (True, 0, False), m
        assert abs(m["ero_ms"]) < 10 and 0 < m["viiveen_vaihtelu_ms"] < 200, m


@pytest.mark.parametrize("ensin", [True, False], ids=["pito-ensin", "musiikki-ensin"])
async def test_pidetty_kaiutin_soi_musiikin_ehjana(soita, ensin):
    """Pitoääni on samassa nielussa pitkällä puskurilla. Se ei saa viivästyttää, katkoa eikä siirtää musiikkia."""
    pidot = []

    def pida(ns):
        for n in ns:
            pidot.append(p := Pito(n.nimi))
            p.aseta(n.nimi, 35)
    try:
        ns, ts, t0 = await soita(dict(putki=16384, ryoppy=(5, 45), ppm=80), dict(putki=32768, ppm=-80), ennen=pida if ensin else None)
        if not ensin:
            await asyncio.sleep(2)
            pida(ns)
        await asyncio.sleep(4)
        assert all(p.soi for p in pidot)
        alku = time.monotonic()
        await asyncio.sleep(5)
        for n, t in zip(ns, ts):
            x, m = n.naytteet(alku), t.mittaus()
            assert max(map(abs, x)) > 15000 and napsahdukset(x) <= 3, "musiikki rutisee"
            assert (m["hypyt_min"] <= 1, m["tyhjenemiset_min"], m["virhe"]) == (True, 0, None) and abs(m["ero_ms"]) < 10, m
            kaikki = n.naytteet()
            eka = next(i for i, v in enumerate(kaikki) if abs(v) > 8000)
            assert (n.alku + eka / T) * 1e6 - t0 < 250_000, "musiikki alkoi myöhässä"
    finally:
        for p in pidot:
            p.aseta(None, 0)


async def test_pitoaani_ei_nay_aanen_kunnossa(soita):
    """Pitoääni alkaa ja loppuu musiikin aikana (kuulutus, haku, asetus). Se ei saa näyttää häiriöltä.

    Radion takkuilua tämä nielu ei ilmoita koskaan. Oikealla Bluetooth-nielulla sovittu viive on kiinteä (PulseAudio 17,
    module-bluez5-device.c, pa_sink_set_fixed_latency), joten toinen virta ei muuta sitä."""
    p = Pito("t")
    try:
        (n,), (t,), _ = await soita(dict(putki=32768, ryoppy=(5, 10)))
        await asyncio.sleep(3)
        t.mittari.korit.clear()
        ilman = []
        for kierros in range(4):
            p.aseta(n.nimi if kierros % 2 else None, 35)
            await odota(lambda: p.soi is bool(kierros % 2))
            await asyncio.sleep(2.5)
            m = t.mittari.yhteenveto()
            ilman.append((m["hairioita_s"], m["tyhjeni"], m["hyppy"], m["loppui"]))
        assert ilman[-1] == (0, 0, 0, 0), ilman
        assert 9 <= m["soitto_s"] <= 13
    finally:
        p.aseta(None, 0)


async def test_kuulutus_alkaa_heti_pitoaanen_jalkeen(tmp_path):
    """Kuulutus lopettaa pitoäänen ja avaa oman virtansa: pitoäänen sekunnin puskuri ei saa jäädä sen eteen."""
    viiveet, pala = {}, b"".join(int(16000 * math.sin(2 * math.pi * HZ * i / T)).to_bytes(2, "little", signed=True) * 2 for i in range(T // 2))
    for pitoa in (False, True):
        n, p = BtMalli(tmp_path, f"bt_{os.getpid()}_{pitoa}", putki=16384, ryoppy=(5, 20)), Pito("t")
        try:
            if pitoa:
                p.aseta(n.nimi, 35)
                await odota(lambda: p.soi)
            await asyncio.sleep(2)
            alku = time.monotonic()
            p.aseta(None, 0)
            v = Virta(n.nimi, T, 2, "kuulutus")
            loput = pala
            while loput or time.monotonic() - alku < 0.8:
                if osa := loput[:v.vapaata() // 4 * 4]:
                    v.kirjoita(osa)
                    loput = loput[len(osa):]
                await asyncio.sleep(0.005)
            v.sulje()
            viiveet[pitoa] = n.viive_ms(alku, lambda h: h > 8000)
        finally:
            p.aseta(None, 0)
            await asyncio.sleep(0.2)
            n.sulje()
    print("kuulutuksen alku ms", viiveet)
    assert viiveet[True] < 400 and viiveet[True] - viiveet[False] < 150, viiveet


async def test_kaksi_kaiutinta_pysyy_samassa_tahdissa(soita):
    """Mitattu kaiuttimien nauhoista, ei soittimen omasta arviosta. Toisessa on lisäksi 200 ms katko."""
    ns, _ts, t0 = await soita(dict(putki=16384, ryoppy=(5, 45), ppm=80, katko=(6, 200)), dict(putki=32768, ppm=-80), pulssit=True)
    await asyncio.sleep(12)
    erot = []
    for n in ns:
        x, hetket, i = n.naytteet(), [], 0
        while i < len(x):
            if x[i] > 6000:
                hetket.append((n.alku + i / (T * n.nopeus)) * 1000 - t0 / 1000)
                i += T // 2
            i += 1
        erot.append({round(h / 1000): h - round(h / 1000) * 1000 for h in hetket[-7:]})
    yhteiset = set(erot[0]) & set(erot[1])
    assert len(yhteiset) >= 5
    for s in yhteiset:
        assert abs(erot[0][s] - erot[1][s]) < 15 and abs(erot[0][s]) < 20, erot


async def test_pythonin_tauko_ei_katkaise_aanta(soita):
    (n,), (t,), _ = await soita(dict(putki=16384, ryoppy=(5, 20)))
    await asyncio.sleep(4)
    alku = time.monotonic()
    for _ in range(3):
        ctypes.PyDLL(None).usleep(180_000)          # koko Python pysähtyy, myös toistosäie
        await asyncio.sleep(1)
    assert napsahdukset(n.naytteet(alku)) <= 2 and t.mittaus()["tyhjenemiset_min"] == 0


async def test_nopeuden_paluu_ei_napsahda(soita, monkeypatch):
    """PulseAudion muunnin napsahtaa, jos taajuudeksi palautetaan täsmälleen kaiuttimen oma taajuus."""
    from itertools import cycle
    from kaiuttimet.toisto import Jono as J
    arvot = cycle((T, T + 40, T, T - 40))
    tila = {"t": 0.0, "n": T}

    def nopeus(_j):
        if time.monotonic() - tila["t"] > 1.1:
            tila.update(t=time.monotonic(), n=next(arvot))
        return tila["n"]
    monkeypatch.setattr(J, "nopeus", property(nopeus))
    (n,), (t,), _ = await soita(dict(putki=32768, ryoppy=(5, 10)))
    await asyncio.sleep(3)
    alku = time.monotonic()
    await asyncio.sleep(9)
    assert napsahdukset(n.naytteet(alku), 100) == 0


async def test_kuulutus_ja_tauko_eivat_odota_pitkaa_puskuria(soita):
    (n,), (t,), _ = await soita(dict(putki=16384, ryoppy=(5, 20)))
    await asyncio.sleep(3)
    for tee, ehto in ((lambda: setattr(t, "vaimennus", 0.1), lambda h: h < 2000), (lambda: setattr(t, "vaimennus", 0.0), lambda h: h == 0)):
        t.vaimennus = 1.0
        await asyncio.sleep(1)
        alku = time.monotonic()
        tee()
        await asyncio.sleep(0.8)
        assert n.viive_ms(alku, ehto) < 200, "kuuluttaja nostaa tason 200 ms:n kuluttua"
    t.vaimennus = 1.0
    await asyncio.sleep(1)
    alku = time.monotonic()
    t.tyhjenna()
    await asyncio.sleep(0.8)
    assert n.viive_ms(alku, lambda h: h == 0) < 250


def _verho(n, alku, kesto_s):
    """Huiput 20 ms:n ikkunoina hetkestä `alku`."""
    x = n.naytteet(alku)
    return [max(map(abs, x[i:i + 960])) for i in range(0, int(kesto_s * T), 960)]


async def test_liuku_on_tasainen_ja_samaan_aikaan_kaikissa(soita):
    """Kuulutuksen liuku: ei napsahda, ei hyppää, ja kaksi kaiutinta hiljenee ja palaa yhdessä. Tahti ei muutu."""
    ns, ts, _ = await soita(dict(putki=16384, ryoppy=(5, 20)), dict(putki=16384, ryoppy=(5, 20)))
    await asyncio.sleep(4)
    hypyt = [t._jono.hypyt for t in ts]
    for taso, kesto in ((0.2, 0.6), (1.0, 1.5)):
        alku = time.monotonic()
        for t in ts:
            t.liu_uta(taso, kesto)
        await asyncio.sleep(kesto + 0.8)
        verhot = [_verho(n, alku, kesto + 0.5) for n in ns]
        for n, v in zip(ns, verhot):
            assert v[-1] == pytest.approx(16000 * taso, rel=0.03), "liuku ei päässyt perille"
            assert all(0.8 < b / a < 1.25 for a, b in zip(v, v[1:])), "taso hyppäsi"
            puolivali = next(i for i, h in enumerate(v) if (h < 7155) == (taso < 1)) * 0.02
            assert kesto * 0.35 < puolivali < kesto * 0.5 + 0.3
            assert napsahdukset(n.naytteet(alku), 200) == 0
        assert max(abs(20 * math.log10(a / b)) for a, b in zip(*verhot)) < 3, "kaiuttimet liukuvat eri aikaan"
    assert [t._jono.hypyt for t in ts] == hypyt


async def test_halytys_katkaisee_liu_un_heti(soita):
    (n,), (t,), _ = await soita(dict(putki=16384, ryoppy=(5, 20)))
    await asyncio.sleep(3)
    for ensin, kesto in ((0.2, 0.6), (1.0, 1.5)):
        t.aseta_vaimennus(1.2 - ensin)
        await asyncio.sleep(0.8)
        t.liu_uta(ensin, kesto)
        await asyncio.sleep(0.2)
        alku = time.monotonic()
        t.aseta_vaimennus(0.0)
        await asyncio.sleep(0.8)
        assert n.viive_ms(alku, lambda h: h == 0) < 200


# ── Ilman laitteistoa ──

def _sini(k, n=960):
    a = array.array("h")
    for i in range(k * n, (k + 1) * n):
        v = int(16000 * math.sin(2 * math.pi * HZ * i / T))
        a.extend((v, v))
    return a.tobytes()


def _aja(viive, sekuntia=20):
    """Jono ja aikajana ilman PulseAudiota: `viive(s)` = mitattu virhe. Palauttaa äänen, jonon ja nopeudet."""
    j, a, ulos, nopeudet = Jono(lambda t: t, T, 2), Aikajana(), bytearray(), []
    for k in range(sekuntia * 50 + 100):
        j.lisaa(1_000_000 + k * 20_000, _sini(k))
    for k in range(sekuntia * 50):
        a.mittaa(k * 20_000, 400_000 + viive(k / 50) + a.kirjoitettu - k * 20_000)
        d = j.ota(3840, a.seuraava())
        ulos += d
        nopeudet.append(j.nopeus)
        a.kirjoitettu += len(d) / 4 / T * 1e6
    return array.array("h", bytes(ulos))[::2], j, nopeudet


def test_heiluva_viive_ei_kosketa_aanta():
    s = random.Random(1)
    x, j, nopeudet = _aja(lambda _t: s.uniform(-100_000, 100_000))
    assert j.hypyt == 0 and napsahdukset(x[T * 2:]) == 0
    assert all(abs(n / T - 1) <= 0.0021 for n in nopeudet)


def test_yksittainen_piikki_ei_kosketa_aanta():
    x, j, _ = _aja(lambda t: 600_000 if 8 < t < 9 else 0)
    assert j.hypyt == 0 and napsahdukset(x[T * 2:]) == 0


@pytest.mark.parametrize("siirto", (250_000, -250_000))
def test_pysyva_siirto_korjataan_kerran_ja_haivytettyna(siirto):
    x, j, _ = _aja(lambda t: siirto if t > 8 else 0)
    assert j.hypyt == 1 and abs(j.virhe_us) < 5_000
    assert max(abs(b - a) for a, b in zip(x, x[1:])) < 2200, "korjaus napsahtaa"       # sini itse: enintään 2087


@pytest.mark.parametrize("siirto,nopeammin", ((20_000, True), (-20_000, False)))
def test_pieni_ero_kurotaan_nopeudella_oikeaan_suuntaan(siirto, nopeammin):
    """Viive kasvoi → ääni on jäljessä → toisto nopeutuu."""
    _x, j, nopeudet = _aja(lambda t: siirto if t > 8 else 0, 12)
    assert j.hypyt == 0
    assert (nopeudet[-1] > T) is nopeammin and abs(nopeudet[-1] / T - 1) == pytest.approx(0.002, abs=0.0001)


def _pyydetty(siirto_us, sekuntia=12, muutos_s=8):
    """Viive muuttuu kesken soiton: soittoajat siirtyvät. Palauttaa äänen, jonon ja jäljellä olevan eron muutoksen jälkeen (µs)."""
    s = [0]
    j, a, ulos, erot = Jono(lambda t: t - s[0], T, 2), Aikajana(), bytearray(), []
    for k in range(sekuntia * 50 + 100):
        j.lisaa(1_000_000 + k * 20_000, _sini(k))
    for k in range(sekuntia * 50):
        if k == muutos_s * 50:
            s[0] = siirto_us
            j.kohdista()
        a.mittaa(k * 20_000, 400_000 + a.kirjoitettu - k * 20_000)
        d = j.ota(3840, a.seuraava())
        ulos += d
        a.kirjoitettu += len(d) / 4 / T * 1e6
        if k > muutos_s * 50 + 15:
            erot.append(j.virhe_us)
    return array.array("h", bytes(ulos))[::2], j, erot


@pytest.mark.parametrize("siirto", (60_000, -60_000, 5_000, -5_000, 250_000))
def test_pyydetty_viive_heti_voimaan_ja_haivytettyna(siirto):
    """🔴 Ilman tätä 60 ms kuroutui 2 ms sekunnissa: korvalla säätävä ei kuullut muutosta eikä osunut oikeaan (Niko 29.12.2026)."""
    x, j, erot = _pyydetty(siirto)
    assert j.kaynnissa and max(map(abs, erot)) < 100
    assert j.hypyt == 0, "pyydetty muutos ei ole häiriö"
    assert max(abs(b - a) for a, b in zip(x, x[1:])) < 2200, "muutos napsahtaa"            # sini itse: enintään 2087
    hiljaa = max(len(o) for o in re.findall(r"0+", "".join("0" if abs(max(x[i:i + 48], key=abs)) < 200 else "1" for i in range(T * 8, T * 9, 48))) or [""])
    assert hiljaa <= max(0, -siirto) / 1000 + 4, "katko on enintään muutoksen mittainen"


def test_olematon_muutos_ei_katkaise_aanta():
    x, j, _ = _pyydetty(0)
    assert napsahdukset(x[T * 2:], 60) == 0 and j.hypyt == 0


async def test_pyydetty_viive_kuuluu_kaiuttimesta_sekunnissa(soita):
    """Mitattu nauhalta: pulssit siirtyvät 60 ms aiemmaksi seuraavaan pulssiin mennessä."""
    ns, ts, t0 = await soita(dict(putki=16384, ryoppy=(5, 45)), pulssit=True)
    s, n = [0], ns[0]
    ts[0].soittoaika = ts[0]._jono.soittoaika = lambda a: a - s[0]
    await asyncio.sleep(6)
    s[0] = 60_000
    ts[0].kohdista()
    muutos = time.monotonic()
    await asyncio.sleep(5)
    x, ennen, jalkeen, i = n.naytteet(), [], [], 0
    while i < len(x):
        if x[i] > 6000:
            h = n.alku + i / T
            ero = (h * 1000 - t0 / 1000 + 500) % 1000 - 500
            if muutos - 4 < h < muutos:
                ennen.append(ero)
            elif h > muutos + 1:
                jalkeen.append(ero)
            i += T // 2
        i += 1
    assert len(ennen) >= 3 and len(jalkeen) >= 3
    pohja = sum(ennen) / len(ennen)
    assert all(abs(pohja - e - 60) < 12 for e in jalkeen), (ennen, jalkeen)


def test_aukko_musiikissa_pitaa_ajan():
    """Music Assistant jätti 0,5 s väliin: jatko soi omalla hetkellään, ei etuajassa."""
    j, a = Jono(lambda t: t, T, 2), Aikajana()
    for k in range(200):
        j.lisaa(k * 20_000 + (500_000 if k >= 100 else 0), _sini(k))
    ulos = bytearray()
    a.mittaa(0, 0)
    while len(ulos) < 4 * T * 3:
        d = j.ota(3840, a.seuraava())
        ulos += d
        a.kirjoitettu += len(d) / 4 / T * 1e6
    x = array.array("h", bytes(ulos))[::2]
    assert max(map(abs, x[int(T * 2.01):int(T * 2.49)])) == 0 and max(map(abs, x[int(T * 2.49):int(T * 2.53)])) > 10000


async def test_mittaus_nakyy_tilassa_ilman_osoitteita(talo, bluez):
    x = await talo.lisaa(bluez.lisaa(Kaiutin("00:00:5E:00:53:A1", "Esimerkki 3")), "Kylpyhuone")
    m = await odota(lambda: _aani(talo, x["tunnus"]), mita="mittaus näkyy")
    assert set(m) == {"virhe", "hypyt_min", "tyhjenemiset_min", "viiveen_vaihtelu_ms", "ero_ms", "nopeus_ppm"}
    assert not re.search(r"53|Kylpy|Esim|k_", str(m))


async def _aani(talo, tunnus):
    return (await talo.kaiutin(tunnus))["aani"]


def test_toistuvat_katkot_nakyvat_ja_poistuvat():
    t = Toistin("k", nyt, lambda a: a)
    assert not t.patkii() and t.mittaus()["hypyt_min"] == 0
    for laji in ("hyppy", "tyhjeni", "hyppy", "hyppy", "tyhjeni"):
        t._haitta(laji)
    assert t.patkii() and (t.mittaus()["hypyt_min"], t.mittaus()["tyhjenemiset_min"]) == (3, 2)
    vanhat = [(a - 61, b) for a, b in t._haitat]
    t._haitat.clear()
    t._haitat.extend(vanhat)
    assert not t.patkii() and t.mittaus()["hypyt_min"] == 0


async def test_puhelutilaan_jaanyt_kaiutin_vaihdetaan_musiikkitilaan(talo, bluez, monkeypatch):
    """Puheluprofiilillakin on nielu, joten kaiutin näytti olevan valmis, eikä profiilia vaihdettu koskaan."""
    monkeypatch.setattr(Kaiutin, "nielu", property(lambda k: f"bluez_sink.{k.osoite.replace(':', '_')}.headset_head_unit"))
    kutsut = []

    async def varmista(osoite):
        kutsut.append(osoite)
    monkeypatch.setattr(talo.p.ohjaus, "varmista_a2dp", varmista)
    await talo.lisaa(bluez.lisaa(Kaiutin("00:00:5E:00:53:A1", "Esimerkki 3")), "Eteinen")
    await odota(lambda: kutsut, 5, "musiikkiprofiilia pyydettiin")
    await asyncio.sleep(3)
    assert len(kutsut) <= 4, "yritykset harvenevat"


async def test_pitoaani_ei_varaa_puhelutilaa(talo, bluez, monkeypatch):
    """Kaiutin käy puhelutilassa: pitoääni väistää, jotta vaihto musiikkitilaan onnistuu, ja palaa sen jälkeen."""
    k = bluez.lisaa(Kaiutin("00:00:5E:00:53:A1", "Esimerkki 3"))
    x = await talo.lisaa(k, "Eteinen")
    t, avatut = x["tunnus"], []
    await talo("PATCH", f"kaiuttimet/{t}", {"pida_hereilla": True})
    pito = talo.p.kaiuttimet[t].pito
    await odota(lambda: pito.soi)
    musiikki, aseta = talo.p.kaiuttimet[t].nielu, pito.aseta
    monkeypatch.setattr(pito, "aseta", lambda nielu, taso: (avatut.append(nielu), aseta(nielu, taso)))
    puhelu, nielut, oikea = musiikki.rsplit(".", 1)[0] + ".headset_head_unit", talo.p.ohjaus.nielut, []

    async def puhelussa(omat=()):
        return {o: {**n, "nimi": puhelu} for o, n in (await nielut(omat)).items()}

    async def varmista(osoite):
        oikea.append(pito.soi)
    async def aseta_taso(nielu, *a):
        await taso(musiikki, *a)              # puhelunielua ei ole tässä PulseAudiossa
    taso = talo.p.ohjaus.aseta
    monkeypatch.setattr(talo.p.ohjaus, "aseta", aseta_taso)
    monkeypatch.setattr(talo.p.ohjaus, "varmista_a2dp", varmista)
    monkeypatch.setattr(talo.p.ohjaus, "nielut", puhelussa)
    await odota(lambda: talo.p.kaiuttimet[t].nielu == puhelu and not pito.soi, 4, "pitoääni väistää")
    assert (await talo.kaiutin(t))["hereilla"]["tila"] == "odottaa"
    await odota(lambda: len(oikea) >= 2, 6)
    assert puhelu not in avatut and not any(oikea[1:])
    monkeypatch.setattr(talo.p.ohjaus, "nielut", nielut)
    await odota(lambda: pito.soi, 4, "pitoääni palaa musiikkitilassa")


async def test_avaamaton_virta_nakyy(caplog):
    t = Toistin("k_1", nyt, lambda a: a)
    t.nielu = "ei_olemassa"
    t.aloita(T, 2)
    try:
        t.lisaa(nyt() + 700_000, bytes(3840))
        await odota(lambda: t.mittaus()["virhe"], 5, "virhe tilassa")
        assert "Musiikkia ei voitu soittaa (k_1)" in caplog.text
    finally:
        t.sulje()


async def test_avaamaton_virta_nakyy_kaiuttimen_virheena(koti, bluez, monkeypatch):  # noqa: F811
    _k, x = await liitetty(koti, bluez)

    async def koodi():
        return ((await koti.kaiutin(x["tunnus"]))["virhe"] or {}).get("koodi")

    def ei(*_a):
        raise AaniVirhe("virtaa ei saatu auki")
    t = koti.p.kaiuttimet[x["tunnus"]].soitin.toistin
    oikea, t._avaa = t._avaa, ei
    soitto = asyncio.create_task(koti.ma.soita(x["soitin"]["tunnus"], 20))

    async def on(mika):
        return await koodi() == mika
    await odota(lambda: on("musiikki_ei_soi"), 8, "virhe näkyy")
    t._avaa = oikea
    await odota(lambda: on(None), 8, "virhe poistuu, kun musiikki soi")
    soitto.cancel()


def test_puskuri_mahtuu_ilmoitettuun_ennakkoon():
    lahde = (toisto.__spec__.origin).replace("toisto.py", "soitin.py")
    ennakko = int(re.search(r"required_lead_time_ms=(\d+)", open(lahde, encoding="utf-8").read())[1])
    assert toisto.PUSKURI_MS + 200 <= ennakko, "ääni ehtisi myöhästyä jo ennen kaiutinta"
