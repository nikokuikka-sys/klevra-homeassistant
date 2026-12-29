"""Musiikin tahdistettu toisto yhteen kaiuttimeen.

Music Assistant antaa jokaiselle äänipalalle hetken, jolloin sen pitää kuulua. Ehjä ääni on tärkeämpi kuin tarkka tahti:
kaiuttimen ilmoittama viive heiluu Bluetoothilla kymmeniä millisekunteja, joten yksittäiseen mittaukseen ei reagoida.
Aikajana on mittausten mediaani, pieni ero korjataan muuttamalla toiston nopeutta enintään 0,2 % (PulseAudio muuntaa taajuuden)
ja vasta iso, pysyvä ero kerralla, häivytettynä. Poikkeus on pyydetty viiveen muutos: se kohdistetaan heti, koska muuten 60 ms
kuroutuisi yli puoli minuuttia eikä säätöä voisi tehdä korvalla. Näytteitä ei koskaan lisätä eikä poisteta yksitellen: se kuuluu rutinana.
"""

from __future__ import annotations

import logging
import threading
import time
from array import array
from collections import deque
from statistics import median

from .aani import AaniVirhe, Virta
from .kunto import Mittari
from .loki import harvaan, kunnossa
from .sointi import HISTORIA, ristihaivyta

_LOKI = logging.getLogger(__name__)

PALA_MS = 20
PUSKURI_MS = 400         # kestää Bluetoothin ryöpyt ja Pythonin tauot; soittimen ilmoittama ennakko (700 ms) on tätä pidempi
JUMI_S = 0.05            # näin kauan täynnä pysynyt puskuri: mitataan, onko radio jumissa
VARA_MS = 40             # näin läheltä soivaa kohtaa puskuria ei enää kirjoiteta uudelleen
HAIVYTYS_MS = 10
PORRAS_MS = 5             # liu'un askel. 0,6 sekunnissa 32 dB on alle 0,3 dB askelta kohden, eikä sitä kuule
MITTAUS_US = 3_000_000   # aikajana on tämän mittaisen ikkunan mediaani
HYPPY_US = 80_000        # tätä isompi ero korjataan kerralla
ALKU_HYPPY_US = 30_000   # soiton alussa mittaus on epätarkka, joten kohdistus tarkistetaan kerran tiukemmin
ALKU_US = (500_000, 3_000_000)
HYPPYVALI_US = 5_000_000
KASIN_US = 1_500         # pyydetty muutos kohdistetaan heti, jos ero on vähintään tämän
KORJAUS_US = 8_000_000   # ero kurotaan umpeen tässä ajassa
NOPEUS_MAX = 0.002       # 0,2 % on alle neljä senttiä, ei kuulu sävelkorkeudessa
NOPEUS_ASKEL = 3         # Hz: pienempää muutosta ei viedä PulseAudiolle asti
AUKKO_US = 5_000         # palojen välissä oleva aukko tai päällekkäisyys, joka on Music Assistantin tekemä
LOPPU_US = 400_000       # virran päättyessä soitetaan vielä tämän verran, jotta puheen viimeinen sana ei leikkaudu
JONO_MAX_US = 20_000_000 # jonossa enintään näin pitkä pätkä: ilman kaiutinta muisti ei saa kasvaa
JONO_MAX_KPL = 4000
SULJE_S = 3.0            # hiljainen virta suljetaan, ettei tyhjää ääntä lasketa ja lähetetä turhaan


def vaimenna(data, kerroin):
    """16-bittiset näytteet kertoimella. Ei muuteta PulseAudion virran voimakkuutta: se voisi muuttaa koko kaiuttimen tasoa."""
    if kerroin >= 1:
        return data
    if kerroin <= 0:
        return bytes(len(data))
    return array("h", [int(x * kerroin) for x in array("h", data)]).tobytes()


def haivyta(data, kanavat, kehyksia, alusta, loppuun):
    """Siirry tasosta `alusta` tasoon `loppuun` ensimmäisten `kehyksia` kehyksen aikana, loput tasolla `loppuun`."""
    a = array("h", data)
    n = min(kehyksia, len(a) // kanavat)
    for i in range(n):
        k = alusta + (loppuun - alusta) * (i + 1) / n
        for j in range(i * kanavat, (i + 1) * kanavat):
            a[j] = int(a[j] * k)
    return a[:n * kanavat].tobytes() + vaimenna(a[n * kanavat:].tobytes(), loppuun)


class Liuku:
    """Musiikin taso muuttuu hitaasti. Tasaiset 5 ms:n askeleet, koska näytteittäinen laskenta veisi hitaalta koneelta liikaa aikaa."""

    def __init__(self, alku, loppu, kehyksia, taajuus):
        self.alku, self.loppu, self.kehyksia, self.kohta = alku, loppu, max(1, kehyksia), 0
        self._porras = max(1, taajuus * PORRAS_MS // 1000)

    def taso(self, kohta):
        x = max(0.0, min(1.0, kohta / self.kehyksia))
        if self.alku > 0 and self.loppu > 0:
            return self.alku * (self.loppu / self.alku) ** x       # tasainen desibeleinä
        return self.alku + (self.loppu - self.alku) * x

    @property
    def ohi(self):
        return self.kohta >= self.kehyksia

    def tee(self, data, kanavat, kohta):
        """Ääni, jonka ensimmäinen kehys on liu'un kehys `kohta`."""
        kehys, ulos, i = 2 * kanavat, [], 0
        maara = len(data) // kehys
        while i < maara:
            if kohta + i >= self.kehyksia:
                ulos.append(vaimenna(data[i * kehys:], self.loppu))
                break
            n = min(maara - i, self._porras - (kohta + i) % self._porras)
            ulos.append(vaimenna(data[i * kehys:(i + n) * kehys], self.taso(kohta + i + n / 2)))
            i += n
        return b"".join(ulos)


class Aikajana:
    """Milloin seuraavaksi kirjoitettava näyte kuuluu. Virta kulkee kaiuttimen kellossa tasaisesti, joten
    `kuulumishetki − kirjoitettu määrä` on vakio, ja sen heilunta on mittausvirhettä, joka poistuu mediaanilla."""

    def __init__(self):
        self.mitatut = deque()            # (hetki, kuulumishetki − kirjoitettu)
        self.kirjoitettu = 0.0            # µs
        self._alku = None

    def mittaa(self, nyt, viive):
        if viive is None or (self.mitatut and nyt - self.mitatut[-1][0] < PALA_MS * 500):
            return
        self.mitatut.append((nyt, nyt + viive - self.kirjoitettu))
        self._alku = nyt if self._alku is None else self._alku
        # Virran alussa kaiutin vasta herää: ensimmäinen puolikas mittauksista ei kerro, missä ääni oikeasti kulkee.
        while self.mitatut[0][0] < max(nyt - MITTAUS_US, (self._alku + nyt) / 2):
            self.mitatut.popleft()

    def seuraava(self):
        return median(x for _t, x in self.mitatut) + self.kirjoitettu if self.mitatut else None

    def vaihtelu_us(self):
        """Mittausten heilunta (5.–95. prosenttipiste)."""
        x = sorted(x for _t, x in tuple(self.mitatut))
        return x[int(len(x) * 0.95)] - x[int(len(x) * 0.05)] if x else None


class Jono:
    """Soittojono ilman laitteistoa: `ota` palauttaa seuraavat näytteet hetkelle, jolloin ne kuuluvat."""

    def __init__(self, soittoaika, taajuus, kanavat):
        self.soittoaika = soittoaika      # palvelimen aika → paikallinen kuulumisaika (µs)
        self.taajuus, self.kanavat, self.kehys = taajuus, kanavat, 2 * kanavat
        self.palat = deque()              # [palvelimen aika, data, ohitettu tavuina]
        self.virhe_us = None              # ero: positiivinen = ääni on edellä
        self.kaynnissa = False
        self.hypyt = 0                    # montako kertaa soiva ääni on kohdistettu uudelleen
        self._alkoi = self._hyppy = None
        self._kohdista = False            # viivettä muutettiin: soittoaika siirtyi tarkoituksella
        self._hv = taajuus * HAIVYTYS_MS // 1000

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

    def kohdista(self):
        """Käyttäjä tai Music Assistant muutti viivettä: seuraava pala häivytetään pois ja jatko alkaa uudesta kohdasta."""
        self._kohdista = True

    def uusi_virta(self):
        """Virta avattiin uudelleen: kohdistus alkaa alusta."""
        self.kaynnissa, self._alkoi, self._hyppy = False, None, None

    @property
    def nopeus(self):
        """Toiston taajuus, jolla ero kuroutuu umpeen huomaamatta."""
        ero = self.virhe_us if self.kaynnissa and self.virhe_us is not None else 0
        return round(self.taajuus * (1 - max(-NOPEUS_MAX, min(NOPEUS_MAX, ero / KORJAUS_US))))

    def _ero(self, kuuluu):
        aika, _data, ohi = self.palat[0]
        return round(self.soittoaika(aika) + self._us(ohi) - kuuluu)

    def _liian_iso(self, ero, kuuluu):
        soinut = kuuluu - self._alkoi
        raja = ALKU_HYPPY_US if ALKU_US[0] < soinut < ALKU_US[1] else HYPPY_US
        return abs(ero) > raja and (self._hyppy is None or kuuluu - self._hyppy > HYPPYVALI_US)

    def ota(self, tavut, kuuluu):
        """Enintään `tavut` näytteitä, joista ensimmäinen kuuluu hetkellä `kuuluu` (µs, None = ei vielä tiedossa)."""
        if kuuluu is None:
            return bytes(tavut)
        if not self.kaynnissa:
            while self.palat and (ero := self._ero(kuuluu)) < 0:
                eka = self.palat[0]
                eka[2] += max(1, -ero * self.taajuus // 1_000_000) * self.kehys
                if eka[2] >= len(eka[1]):
                    self.palat.popleft()
            if not self.palat:
                return bytes(tavut)
            if hiljaa := ero * self.taajuus // 1_000_000 * self.kehys:
                return bytes(min(tavut, hiljaa))
            self.kaynnissa = True
            self._alkoi = kuuluu if self._alkoi is None else self._alkoi
            self._kohdista = False
            self.virhe_us = ero
            ulos, _ehja = self._lue(tavut)
            return haivyta(ulos, self.kanavat, self._hv, 0.0, 1.0)
        if not self.palat:
            self.kaynnissa = False
            return bytes(tavut)
        self.virhe_us = ero = self._ero(kuuluu)
        ulos, ehja = self._lue(tavut)
        pyydetty, self._kohdista = self._kohdista and abs(ero) >= KASIN_US, False
        if pyydetty:
            pass                          # tarkoituksella: ei hyppy, joka kertoisi pätkivästä äänestä
        elif self._liian_iso(ero, kuuluu):
            self.hypyt += 1
            self._hyppy = kuuluu
        elif ehja:
            return ulos
        # Ääni katkeaa tähän: häivytä se, ja kohdista jatko alusta.
        self.kaynnissa = False
        alku = max(0, len(ulos) - self._hv * self.kehys)
        return ulos[:alku] + haivyta(ulos[alku:], self.kanavat, self._hv, 1.0, 0.0)

    def _lue(self, tavut):
        """(näytteet, jatkuuko ääni niiden jälkeen katkotta)."""
        ulos = bytearray()
        while self.palat and len(ulos) < tavut:
            aika, data, ohi = self.palat[0]
            osa = data[ohi:ohi + tavut - len(ulos)]
            ulos += osa
            self.palat[0][2] += len(osa)
            if self.palat[0][2] >= len(data):
                self.palat.popleft()
                if self.palat and abs(self.palat[0][0] - aika - self._us(len(data))) > AUKKO_US:
                    return bytes(ulos), False
        return bytes(ulos), bool(self.palat)


class Toistin:
    def __init__(self, nimi, nyt, soittoaika, virta=Virta, mittari=None, sointi=None, viite=None):
        self.nimi, self.nyt, self.soittoaika, self._avaa = nimi, nyt, soittoaika, virta
        self.mittari = mittari or Mittari()
        self._viite = viite or (lambda: None)      # nielun nykyinen viive ja lohko (kunto.Laatu.viite)
        self.sointi = sointi              # sointi.py, None = ei säätöä
        self.nielu = None
        self.vaimennus = 1.0              # musiikin taso. Suora asetus tulee voimaan heti, `liu_uta` hitaasti
        self._liuku_s = 0.0
        self.virhe = None
        self._jono = None
        self._muoto = None
        self._loppunut = True
        self._lukko = threading.Lock()
        self._heraa = threading.Event()
        self._seis = False
        self._saie = None
        self._leikkaa = False             # tauko: puskurissa oleva ääni hiljennetään
        self._aikajana = None
        self._nopeus = None
        self._haitat = deque(maxlen=600)  # (hetki, "hyppy" | "tyhjeni")

    # ── Kutsutaan tapahtumasilmukasta ──

    def aloita(self, taajuus, kanavat):
        with self._lukko:
            if self._muoto != (taajuus, kanavat) or self._jono is None:
                self._muoto = (taajuus, kanavat)
                self._jono = Jono(self.soittoaika, taajuus, kanavat)
            self._loppunut, self.virhe = False, None
        if self._saie is None or not self._saie.is_alive():
            self._seis = False
            self._saie = threading.Thread(target=self._aja, name=f"toisto {self.nimi}", daemon=True)
            self._saie.start()
        self._heraa.set()

    def lisaa(self, aika, data):
        with self._lukko:
            if self._jono is not None and not self._loppunut:
                self._jono.lisaa(aika, data)
                ennakko = (self.soittoaika(aika) - self.nyt()) / 1000
                self.mittari.pienin("ennakko", ennakko)
                if ennakko < PUSKURI_MS:
                    self.mittari.laske("myohassa")
        self._heraa.set()

    def tyhjenna(self, alkaen=None):
        with self._lukko:
            if self._jono is not None:
                self._jono.tyhjenna(alkaen)
                self._leikkaa = self._leikkaa or alkaen is None

    def kohdista(self):
        """Viive muuttui: uusi soittohetki voimaan heti eikä hitaasti kuroen."""
        with self._lukko:
            if self._jono is not None:
                self._jono.kohdista()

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

    def _haittoja(self, laji=None, ikkuna_s=60):
        raja = time.monotonic() - ikkuna_s
        return sum(1 for t, x in tuple(self._haitat) if t > raja and laji in (None, x))

    def patkii(self, raja=5, ikkuna_s=60):
        """Onko ääni katkennut toistuvasti viime minuutin aikana (radio tai laite ei ehdi)."""
        return self._haittoja(None, ikkuna_s) >= raja

    def mittaus(self):
        """Miten toisto sujuu, viimeisen minuutin ajalta. Vain lukuja: ei osoitteita eikä nimiä."""
        j, a = self._jono, self._aikajana
        def ms(us):
            return None if us is None else round(us / 1000, 1)
        return {"virhe": self.virhe, "hypyt_min": self._haittoja("hyppy"), "tyhjenemiset_min": self._haittoja("tyhjeni"),
                "viiveen_vaihtelu_ms": ms(a.vaihtelu_us()) if a else None,
                "ero_ms": ms(j.virhe_us) if j and j.kaynnissa else None,
                "nopeus_ppm": round((self._nopeus / self._muoto[0] - 1) * 1e6) if a and self._nopeus else None}

    def liu_uta(self, taso, sekuntia):
        """Musiikki tasolle `taso` ajassa `sekuntia`. Vain tasoon vaikuttaa: soittohetket ja tahdistus eivät muutu."""
        with self._lukko:
            self._liuku_s, self.vaimennus = (sekuntia if taso != self.vaimennus else self._liuku_s), taso

    def aseta_vaimennus(self, taso):
        with self._lukko:
            self._liuku_s, self.vaimennus = 0.0, taso

    # ── Säie ──

    @property
    def muoto(self):
        return self._muoto

    @property
    def kaynnissa(self):
        """Kuuluuko musiikkia juuri nyt."""
        j = self._jono
        return bool(self._aikajana and j and j.kaynnissa)

    def _haitta(self, laji):
        self.mittari.laske(laji)
        self._haitat.append((time.monotonic(), laji))
        if self.patkii():
            harvaan(_LOKI, logging.WARNING, ("patkii", self.nimi), "Ääni pätkii (%s): %s", self.nimi, self.mittaus())

    def _suodata(self, suodin, historia, data, muoto):
        """Ääni soinnilla. Virheessä ja ilman suodinta sama ääni takaisin."""
        if suodin is None:
            return data
        alku = time.perf_counter()
        try:
            ulos = suodin(historia, data, *muoto)
        except Exception as e:  # noqa: BLE001 — 🔴 suotimen virhe ei saa hiljentää ääntä
            self.sointi.vika(e)
            return data
        self.sointi.kului(time.perf_counter() - alku, len(data) / (2 * muoto[1] * muoto[0]))
        return ulos

    def _vaihda_suodin(self, vanha, uusi, historia, data, muoto, kehyksia):
        """Puskurissa oleva ääni uudella soinnilla, alku ristihäivytettynä vanhasta."""
        ulos = self._suodata(uusi, historia, data, muoto)
        if vanha is uusi:
            return ulos
        alku = self._suodata(vanha, historia, data[:kehyksia * 2 * muoto[1]], muoto)
        try:
            return ristihaivyta(alku, ulos, muoto[1], kehyksia)
        except Exception as e:  # noqa: BLE001 — vaihto saa napsahtaa, mutta ei katketa
            self.sointi.vika(e)
            return ulos

    def _aja(self):
        virta = auki = None
        hiljaa_alkaen = None

        def sulje():
            nonlocal virta
            if virta is not None:
                _LOKI.info("Musiikin toisto päättyi (%s): %s", self.nimi, self.mittaus())
                virta.sulje()
            virta = self._aikajana = None
        try:
            while not self._seis:
                with self._lukko:
                    muoto, nielu, tyhja = self._muoto, self.nielu, not self._jono.palat
                if not nielu or (tyhja and virta is None):
                    sulje()
                    self._heraa.wait(0.5)
                    self._heraa.clear()
                    continue
                try:
                    if virta is None or auki != (nielu, muoto):
                        sulje()
                        virta = self._avaa(nielu, muoto[0], muoto[1], f"{self.nimi}: musiikki", PUSKURI_MS, PALA_MS, True)
                        auki = (nielu, muoto)
                        self.virhe = None
                        kunnossa(("virta", self.nimi))
                        self._aikajana, self._nopeus, saadetty = Aikajana(), muoto[0], 0
                        kierros, mitattu = None, 0.0
                        muisti, taso, vajaa = bytearray(), self.vaimennus, False      # puskurissa oleva ääni vaimentamatta ja ilman sointia
                        liuku = None
                        suodin = self.sointi.nykyinen if self.sointi else None
                        historia = HISTORIA * 2 * muoto[1]
                        with self._lukko:
                            self._leikkaa = False
                            self._jono.uusi_virta()
                    kehys = 2 * muoto[1]
                    pala = muoto[0] * PALA_MS // 1000 * kehys
                    vapaata = virta.vapaata()
                    hetki = time.monotonic()
                    if self._jono.kaynnissa:
                        self.mittari.soi(max(0, virta.tavoite - vapaata) / kehys / muoto[0] * 1000)
                        if kierros is not None:
                            self.mittari.suurin("tauko", (hetki - kierros) * 1000)
                    kierros = hetki
                    oma = self.sointi.nykyinen if self.sointi else None
                    if self._leikkaa or self.vaimennus != taso or oma is not suodin:
                        # Muutos kuuluu heti eikä vasta pitkän puskurin jälkeen: muuten kuulutus alkaisi täyden musiikin päälle.
                        with self._lukko:
                            leikkaa, self._leikkaa = self._leikkaa, False
                            uusi, liuku_s = self.vaimennus, 0.0 if leikkaa else self._liuku_s
                        n = virta.tavoite - vapaata - muoto[0] * VARA_MS // 1000 * kehys
                        n = max(0, min(n - n % kehys, len(muisti), virta.tavoite))
                        if n:
                            hv = muoto[0] * HAIVYTYS_MS // 1000
                            loppu = self._vaihda_suodin(suodin, oma, muisti[-n - historia:-n], muisti[-n:], muoto, hv)
                            kehyksia = n // kehys
                            nyt_taso = liuku.taso(liuku.kohta - kehyksia) if liuku else taso
                            if uusi != taso and liuku_s:
                                liuku = Liuku(nyt_taso, uusi, int(muoto[0] * liuku_s), muoto[0])
                                liuku.kohta = kehyksia
                                virta.korvaa(liuku.tee(loppu, muoto[1], 0))
                            elif liuku and uusi == taso and not leikkaa:       # vain sointi vaihtui: liuku jatkuu
                                virta.korvaa(liuku.tee(loppu, muoto[1], liuku.kohta - kehyksia))
                            else:
                                liuku = None
                                virta.korvaa(haivyta(loppu, muoto[1], hv, nyt_taso, 0.0 if leikkaa else uusi))
                        elif uusi != taso:
                            liuku = Liuku(liuku.taso(liuku.kohta) if liuku else taso, uusi, int(muoto[0] * liuku_s), muoto[0]) if liuku_s else None
                        if leikkaa:
                            muisti = bytearray(len(muisti))
                        taso, suodin = uusi, oma
                    nyt, aika = self.nyt(), self._aikajana
                    tilaa = vapaata >= pala
                    # Tahdistus mittaa vain kirjoittaessaan, aina samassa kohdassa kaiuttimen lukurytmiä. Jos puskuri pysyy täynnä,
                    # radio voi olla jumissa: silloin mitataan vain radiota.
                    if tilaa or (self._jono.kaynnissa and hetki - mitattu > JUMI_S):
                        viive, mitattu = virta.uusi_viive_us(tilaa), hetki
                        if virta.mitattu_tahtiin:
                            aika.mittaa(nyt, viive)
                        if viive is not None and self._jono.kaynnissa:
                            # 🔴 Virran oma tieto sovitusta viiveestä on virran avaushetkeltä. PulseAudio muuttaa sitä laadun mukana, joten huonolla
                            # hetkellä avattu virta näyttäisi takkuavan koko ajan, vaikka ääni on ehjä.
                            v = self._viite()
                            self.mittari.nielu(*((virta.vajaus_us,) if v is None or virta.nielu_us is None else (v[0] - virta.nielu_us, v[1])))
                    if not tilaa:
                        time.sleep(0.004)
                        continue
                    with self._lukko:
                        j = self._jono
                        oli, vajaa = vajaa, j.kaynnissa and vapaata >= virta.tavoite
                        if vajaa and not oli:
                            self._haitta("tyhjeni")
                            if suodin is not None:
                                self.sointi.tyhjeni()
                        hypyt, soi = j.hypyt, j.kaynnissa
                        data = j.ota(pala, aika.seuraava())
                        tyhja, nopeus = not j.palat, j.nopeus
                        if j.hypyt != hypyt:
                            self._haitta("hyppy")
                        elif soi and not j.kaynnissa and tyhja and not self._loppunut:
                            self.mittari.laske("loppui")
                    aani = self._suodata(suodin, muisti[-historia:] if suodin else None, data, muoto)
                    if liuku:
                        aani = liuku.tee(aani, muoto[1], liuku.kohta)
                        liuku.kohta += len(data) // kehys
                        if liuku.ohi:
                            liuku = None
                    else:
                        aani = vaimenna(aani, taso)
                    virta.kirjoita(aani)
                    aika.kirjoitettu += len(data) / kehys * 1e6 / self._nopeus
                    muisti += data
                    del muisti[:-virta.tavoite - historia]
                    if abs(nopeus - self._nopeus) >= NOPEUS_ASKEL and nyt - saadetty > 1_000_000:
                        saadetty = nyt
                        # Paluu täsmälleen kaiuttimen taajuuteen vaihtaa PulseAudion muuntimen tilaa ja napsahtaa. 1 Hz:n päässä ei.
                        nopeus += nopeus == muoto[0]
                        if virta.nopeudeksi(nopeus):
                            self._nopeus = nopeus
                except AaniVirhe as e:
                    self.virhe = str(e)
                    harvaan(_LOKI, logging.WARNING, ("virta", self.nimi), "Musiikkia ei voitu soittaa (%s): %s", self.nimi, e)
                    sulje()
                    time.sleep(0.5)
                    continue
                if not tyhja:
                    hiljaa_alkaen = None
                elif hiljaa_alkaen is None:
                    hiljaa_alkaen = time.monotonic()
                elif time.monotonic() - hiljaa_alkaen > SULJE_S:
                    hiljaa_alkaen = None
                    sulje()
        finally:
            sulje()
