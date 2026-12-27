"""Musiikin tahdistettu toisto yhteen kaiuttimeen.

Music Assistant antaa jokaiselle äänipalalle hetken, jolloin sen pitää kuulua. Säie vertaa sitä PulseAudion ilmoittamaan
viiveeseen: iso ero korjataan hiljaisuudella tai hyppäämällä, pieni lisäämällä tai jättämällä pois yksittäisiä näytteitä.
"""

from __future__ import annotations

import logging
import threading
import time
from array import array
from collections import deque

from .aani import AaniVirhe, Virta

_LOKI = logging.getLogger(__name__)

PALA_MS = 20
HYPPY_US = 30_000        # tätä isompi ero korjataan kerralla
HIENO_US = 2_000         # tätä pienempää ei korjata
LOPPU_US = 400_000       # virran päättyessä soitetaan vielä tämän verran, jotta puheen viimeinen sana ei leikkaudu
JONO_MAX_US = 20_000_000 # jonossa enintään näin pitkä pätkä: ilman kaiutinta muisti ei saa kasvaa
JONO_MAX_KPL = 4000
SULJE_S = 3.0            # hiljainen virta suljetaan, jotta Bluetooth lepää eikä häiritse BLE-antureita


def vaimenna(data, kerroin):
    """16-bittiset näytteet kertoimella. Ei muuteta PulseAudion virran voimakkuutta: se voisi muuttaa koko kaiuttimen tasoa."""
    if kerroin >= 1:
        return data
    if kerroin <= 0:
        return bytes(len(data))
    return array("h", [int(x * kerroin) for x in array("h", data)]).tobytes()


class Jono:
    """Soittojono ilman laitteistoa: `ota` palauttaa seuraavat näytteet hetkelle, jolloin ne kuuluvat."""

    def __init__(self, soittoaika, taajuus, kanavat):
        self.soittoaika = soittoaika      # palvelimen aika → paikallinen kuulumisaika (µs)
        self.taajuus, self.kehys = taajuus, 2 * kanavat
        self.palat = deque()              # [palvelimen aika, data, ohitettu tavuina]
        self.virhe_us = None              # tasoitettu ero
        self.kaynnissa = False
        self.hypyt = 0                    # montako kertaa ääni on myöhästynyt ja sitä on jätetty väliin

    def _us(self, tavut):
        return tavut // self.kehys * 1_000_000 // self.taajuus

    def lisaa(self, aika, data):
        data = data[:len(data) - len(data) % self.kehys]
        if data:
            self.palat.append([aika, data, 0])
            while len(self.palat) > JONO_MAX_KPL or aika - self.palat[0][0] > JONO_MAX_US:
                self.palat.popleft()

    def tyhjenna(self, alkaen=None):
        """Poista kaikki tai hetkestä `alkaen` (palvelimen aikaa) eteenpäin."""
        if alkaen is None:
            self.palat.clear()
            self.kaynnissa = False
            return
        while self.palat and self.palat[-1][0] >= alkaen:
            self.palat.pop()
        if self.palat:
            viimeinen = self.palat[-1]
            raja = max(0, alkaen - viimeinen[0]) * self.taajuus // 1_000_000 * self.kehys
            viimeinen[1] = viimeinen[1][:raja]
            if len(viimeinen[1]) <= viimeinen[2]:
                self.palat.pop()

    def jata(self, nyt, us):
        """Virta päättyi: jätä vain hetken `nyt + us` alkuun mennessä alkavat palat."""
        self.palat = deque(p for p in self.palat if self.soittoaika(p[0]) < nyt + us)

    def ota(self, tavut, kuuluu):
        """Enintään `tavut` näytteitä, joista ensimmäinen kuuluu hetkellä `kuuluu` (µs)."""
        while self.palat:
            aika, data, ohi = self.palat[0]
            ero = self.soittoaika(aika) + self._us(ohi) - kuuluu
            if ero < -HYPPY_US:
                hyppy = -ero * self.taajuus // 1_000_000 * self.kehys
                if self.kaynnissa:
                    self.hypyt += 1
                self.virhe_us, self.kaynnissa = None, False
                if ohi + hyppy >= len(data):
                    self.palat.popleft()
                    continue
                self.palat[0][2] += hyppy
                continue
            break
        if not self.palat:
            self.kaynnissa = False
            return bytes(tavut)
        if ero > HYPPY_US or (not self.kaynnissa and ero > 0):
            self.virhe_us = None
            hiljaa = min(tavut, max(1, ero * self.taajuus // 1_000_000) * self.kehys)
            self.kaynnissa = hiljaa < tavut
            return bytes(hiljaa)
        self.kaynnissa = True
        self.virhe_us = ero if self.virhe_us is None else self.virhe_us + (ero - self.virhe_us) * 0.05
        ulos = bytearray()
        while self.palat and len(ulos) < tavut:
            _aika, data, ohi = self.palat[0]
            osa = data[ohi:ohi + tavut - len(ulos)]
            ulos += osa
            self.palat[0][2] += len(osa)
            if self.palat[0][2] >= len(data):
                self.palat.popleft()
        if self.virhe_us > HIENO_US and len(ulos) >= self.kehys:
            ulos += ulos[-self.kehys:]            # ääni on edellä: yksi näyte lisää
        elif self.virhe_us < -HIENO_US and len(ulos) > self.kehys:
            del ulos[-self.kehys:]                # ääni on jäljessä: yksi näyte pois
        return bytes(ulos)


class Toistin:
    def __init__(self, nimi, nyt, soittoaika, virta=Virta):
        self.nimi, self.nyt, self.soittoaika, self._avaa = nimi, nyt, soittoaika, virta
        self.nielu = None
        self.vaimennus = 1.0
        self.virhe = None
        self._jono = None
        self._muoto = None
        self._loppunut = True
        self._lukko = threading.Lock()
        self._heraa = threading.Event()
        self._seis = False
        self._saie = None
        self._hypyt = []

    # ── Kutsutaan tapahtumasilmukasta ──

    def aloita(self, taajuus, kanavat):
        with self._lukko:
            if self._muoto != (taajuus, kanavat) or self._jono is None:
                self._muoto = (taajuus, kanavat)
                self._jono = Jono(self.soittoaika, taajuus, kanavat)
            self._loppunut = False
        if self._saie is None or not self._saie.is_alive():
            self._seis = False
            self._saie = threading.Thread(target=self._aja, name=f"toisto {self.nimi}", daemon=True)
            self._saie.start()
        self._heraa.set()

    def lisaa(self, aika, data):
        with self._lukko:
            if self._jono is not None and not self._loppunut:
                self._jono.lisaa(aika, data)
        self._heraa.set()

    def tyhjenna(self, alkaen=None):
        with self._lukko:
            if self._jono is not None:
                self._jono.tyhjenna(alkaen)

    def lopeta(self):
        with self._lukko:
            self._loppunut = True
            if self._jono is not None:
                self._jono.jata(self.nyt(), LOPPU_US)

    def sulje(self):
        self._seis = True
        self._heraa.set()

    @property
    def tahdistusvirhe_us(self):
        j = self._jono
        return j.virhe_us if j else None

    def patkii(self, raja=5, ikkuna_s=60):
        """Onko ääni myöhästynyt toistuvasti viime minuutin aikana (radio tai laite ei ehdi)."""
        nyt = time.monotonic()
        yht = self._jono.hypyt if self._jono else 0
        self._hypyt = [(t, n) for t, n in self._hypyt if nyt - t < ikkuna_s] + [(nyt, yht)]
        return yht - self._hypyt[0][1] >= raja

    # ── Säie ──

    def _aja(self):
        virta = auki = None
        hiljaa_alkaen = None
        try:
            while not self._seis:
                with self._lukko:
                    muoto, nielu, tyhja = self._muoto, self.nielu, not self._jono.palat
                if not nielu or (tyhja and virta is None):
                    if virta is not None:
                        virta.sulje()
                        virta = None
                    self._heraa.wait(0.5)
                    self._heraa.clear()
                    continue
                try:
                    if virta is None or auki != (nielu, muoto):
                        if virta is not None:
                            virta.sulje()
                            virta = None
                        virta = self._avaa(nielu, muoto[0], muoto[1], f"{self.nimi}: musiikki")
                        auki = (nielu, muoto)
                        self.virhe = None
                    pala = muoto[0] * PALA_MS // 1000 * 2 * muoto[1]
                    if virta.vapaata() < pala:
                        time.sleep(0.004)
                        continue
                    viive = virta.viive_us()
                    with self._lukko:
                        data = bytes(pala) if viive is None else self._jono.ota(pala, self.nyt() + viive)
                        tyhja = not self._jono.palat
                    virta.kirjoita(vaimenna(data, self.vaimennus))
                except AaniVirhe as e:
                    self.virhe = str(e)
                    if virta is not None:
                        virta.sulje()
                        virta = None
                    time.sleep(0.5)
                    continue
                if not tyhja:
                    hiljaa_alkaen = None
                elif hiljaa_alkaen is None:
                    hiljaa_alkaen = time.monotonic()
                elif time.monotonic() - hiljaa_alkaen > SULJE_S:
                    virta.sulje()
                    virta = hiljaa_alkaen = None
        finally:
            if virta is not None:
                virta.sulje()
